#!/usr/bin/env python3
"""Crawl forumdisplay pages, extract chapters, then download chapter images.

Features:
- Crawl forum pages from last to first.
- Extract chapter title + link.
- Download images in div.quotecontent into per-chapter folders.
- Fallback between URL variants (http/https + www/non-www) when blocked/errors.
- Persist completed chapters so reruns resume without re-downloading.
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from html.parser import HTMLParser
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urljoin, urlparse, urlunparse
from urllib.request import Request, urlopen

THREAD_ID_RE = re.compile(r"^\d+$")
DEFAULT_START_URL = "http://tuthienbao.com/forum/forumdisplay.php?f=891&order=desc"
INVALID_NAME_RE = re.compile(r"[\\/:*?\"<>|\x00-\x1F]")
DEFAULT_CHAPTER_WORKERS = 4
DEFAULT_IMAGE_WORKERS = 8
DEFAULT_RETRY_PER_URL = 2
STATE_FILE_NAME = ".download_state.json"


def normalize_thread_url(href: str, base_url: str) -> str | None:
    absolute = urljoin(base_url, href)
    parsed = urlparse(absolute)

    host = (parsed.netloc or "").lower()
    if host not in {"tuthienbao.com", "www.tuthienbao.com"}:
        return None

    path = parsed.path.rstrip("/")
    if not path.endswith("/showthread.php"):
        return None

    thread_id = parse_qs(parsed.query).get("t", [None])[0]
    if not thread_id or not THREAD_ID_RE.fullmatch(thread_id):
        return None

    return f"http://tuthienbao.com/forum/showthread.php?t={thread_id}"


def sanitize_name(name: str) -> str:
    cleaned = INVALID_NAME_RE.sub("_", name).strip().strip(".")
    return cleaned or "untitled"


def extension_from_url(url: str) -> str:
    path = urlparse(url).path.lower()
    _, ext = os.path.splitext(path)
    if ext in {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp"}:
        return ext
    return ".jpg"


def candidate_urls(url: str) -> list[str]:
    parsed = urlparse(url)
    host = parsed.netloc.lower()
    if host.startswith("www."):
        host_variants = [host, host[4:]]
    else:
        host_variants = [host, f"www.{host}"]

    out: list[str] = []
    for scheme in [parsed.scheme or "http", "https", "http"]:
        for h in host_variants:
            v = urlunparse((scheme, h, parsed.path, parsed.params, parsed.query, parsed.fragment))
            if v not in out:
                out.append(v)
    return out


class Alt1ThreadLinkParser(HTMLParser):
    def __init__(self, page_url: str):
        super().__init__()
        self.page_url = page_url
        self._alt1_depth = 0
        self._current_link: str | None = None
        self._current_text_parts: list[str] = []
        self.items: list[tuple[str, str]] = []
        self._seen_links: set[str] = set()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attrs_dict = dict(attrs)

        if tag == "td":
            classes = (attrs_dict.get("class") or "").split()
            if "alt1" in classes:
                self._alt1_depth += 1

        if tag == "a" and self._alt1_depth > 0:
            anchor_id = attrs_dict.get("id") or ""
            if not anchor_id.startswith("thread_title"):
                return
            href = attrs_dict.get("href")
            if not href:
                return

            normalized = normalize_thread_url(href=href, base_url=self.page_url)
            if not normalized or normalized in self._seen_links:
                return

            self._current_link = normalized
            self._current_text_parts = []

    def handle_data(self, data: str) -> None:
        if self._current_link is not None:
            self._current_text_parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self._current_link is not None:
            title = " ".join("".join(self._current_text_parts).split())
            if title:
                self.items.append((title, self._current_link))
                self._seen_links.add(self._current_link)
            self._current_link = None
            self._current_text_parts = []
        if tag == "td" and self._alt1_depth > 0:
            self._alt1_depth -= 1


class QuoteContentImageParser(HTMLParser):
    def __init__(self, page_url: str):
        super().__init__()
        self.page_url = page_url
        self._quote_depth = 0
        self.image_urls: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attrs_dict = dict(attrs)

        if tag == "div":
            classes = (attrs_dict.get("class") or "").split()
            if "quotecontent" in classes:
                self._quote_depth += 1

        if tag == "img" and self._quote_depth > 0:
            src = attrs_dict.get("src")
            if not src:
                return
            absolute = urljoin(self.page_url, src)
            if absolute not in self.image_urls:
                self.image_urls.append(absolute)

    def handle_endtag(self, tag: str) -> None:
        if tag == "div" and self._quote_depth > 0:
            self._quote_depth -= 1


def build_page_url(start_url: str, page: int) -> str:
    parsed = urlparse(start_url)
    base = f"{parsed.scheme}://{parsed.netloc}{parsed.path}"
    query_map = parse_qs(parsed.query, keep_blank_values=True)
    query_map.pop("page", None)
    if page > 1:
        query_map["page"] = [str(page)]

    flat_query: list[tuple[str, str]] = []
    for key, values in query_map.items():
        for value in values:
            flat_query.append((key, value))
    return f"{base}?{urlencode(flat_query)}" if flat_query else base


def fetch_bytes_with_fallback(url: str, retry_per_url: int = DEFAULT_RETRY_PER_URL) -> bytes:
    last_exc: Exception | None = None
    for candidate in candidate_urls(url):
        for attempt in range(1, retry_per_url + 1):
            try:
                req = Request(candidate, headers={"User-Agent": "Mozilla/5.0"})
                with urlopen(req, timeout=30) as resp:
                    return resp.read()
            except HTTPError as exc:
                last_exc = exc
                if exc.code in {403, 429, 503}:
                    time.sleep(min(2 * attempt, 6))
                    continue
                break
            except URLError as exc:
                last_exc = exc
                time.sleep(min(attempt, 3))
                continue
    if last_exc:
        raise last_exc
    raise URLError("Unknown fetch error")


def fetch_html(url: str) -> str:
    data = fetch_bytes_with_fallback(url)
    return data.decode("utf-8", errors="replace")


def download_binary(url: str) -> bytes:
    return fetch_bytes_with_fallback(url)


def extract_page_items(html: str, page_url: str) -> list[tuple[str, str]]:
    parser = Alt1ThreadLinkParser(page_url=page_url)
    parser.feed(html)
    return parser.items


def extract_quotecontent_images(html: str, page_url: str) -> list[str]:
    parser = QuoteContentImageParser(page_url=page_url)
    parser.feed(html)
    return parser.image_urls


def load_state(state_file: Path) -> set[str]:
    if not state_file.exists():
        return set()
    try:
        data = json.loads(state_file.read_text(encoding="utf-8"))
        items = data.get("completed_chapters", [])
        return {str(x) for x in items}
    except (json.JSONDecodeError, OSError, AttributeError):
        return set()


def save_state(state_file: Path, completed_links: set[str]) -> None:
    payload = {"completed_chapters": sorted(completed_links)}
    state_file.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def download_one_image(image_url: str, out_path: Path) -> tuple[bool, str]:
    try:
        data = download_binary(image_url)
    except (HTTPError, URLError) as exc:
        return False, f"Lỗi tải ảnh {image_url}: {exc}"
    out_path.write_bytes(data)
    return True, f"Đã tải: {out_path}"


def download_chapter_images(
    title: str, link: str, root_dir: Path, image_workers: int
) -> tuple[str, bool, str]:
    folder = root_dir / sanitize_name(title)
    folder.mkdir(parents=True, exist_ok=True)

    try:
        chapter_html = fetch_html(link)
    except (HTTPError, URLError) as exc:
        return link, False, f"Không tải được chapter {link}: {exc}"

    image_urls = extract_quotecontent_images(chapter_html, page_url=link)
    if not image_urls:
        return link, True, f"Không có ảnh quotecontent: {title}"

    ok_count = 0
    with ThreadPoolExecutor(max_workers=image_workers) as pool:
        futures = []
        for idx, image_url in enumerate(image_urls, start=1):
            ext = extension_from_url(image_url)
            out_path = folder / f"{idx:03d}{ext}"
            if out_path.exists() and out_path.stat().st_size > 0:
                ok_count += 1
                continue
            futures.append(pool.submit(download_one_image, image_url, out_path))

        for future in as_completed(futures):
            ok, _ = future.result()
            if ok:
                ok_count += 1

    return link, ok_count == len(image_urls), f"{title}: {ok_count}/{len(image_urls)} ảnh"


def ask_start_url() -> str:
    raw = input(f"Nhập link trang đầu (Enter để dùng mặc định {DEFAULT_START_URL}): ").strip()
    url = raw or DEFAULT_START_URL
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc or not parsed.path:
        raise ValueError("Link không hợp lệ.")
    return url


def ask_total_pages() -> int:
    raw = input("Nhập số trang cuối (vd 6): ").strip()
    if not raw.isdigit() or int(raw) <= 0:
        raise ValueError("Số trang phải là số nguyên dương.")
    return int(raw)


def ask_workers(prompt: str, default_value: int) -> int:
    raw = input(f"{prompt} (Enter để dùng {default_value}): ").strip()
    if not raw:
        return default_value
    if not raw.isdigit() or int(raw) <= 0:
        raise ValueError("Số luồng phải là số nguyên dương.")
    return int(raw)


def main() -> int:
    try:
        start_url = ask_start_url()
        total_pages = ask_total_pages()
        chapter_workers = ask_workers("Số luồng tải chapter", DEFAULT_CHAPTER_WORKERS)
        image_workers = ask_workers("Số luồng tải ảnh mỗi chapter", DEFAULT_IMAGE_WORKERS)
    except ValueError as exc:
        print(f"Lỗi input: {exc}", file=sys.stderr)
        return 1

    global_seen: set[str] = set()
    chapter_items: list[tuple[str, str]] = []

    for page in range(total_pages, 0, -1):
        page_url = build_page_url(start_url, page)
        print(f"Đang lấy trang {page}: {page_url}", file=sys.stderr)
        try:
            html = fetch_html(page_url)
        except (HTTPError, URLError) as exc:
            print(f"Lỗi trang {page}: {exc}", file=sys.stderr)
            continue

        for title, link in extract_page_items(html=html, page_url=page_url):
            if link in global_seen:
                continue
            global_seen.add(link)
            chapter_items.append((title, link))
            print(f"{title}\t{link}")

    output_root = Path("downloaded_chapters")
    output_root.mkdir(exist_ok=True)
    state_file = output_root / STATE_FILE_NAME
    completed_links = load_state(state_file)

    pending = [(t, l) for t, l in chapter_items if l not in completed_links]
    if completed_links:
        print(f"Bỏ qua {len(chapter_items) - len(pending)} chap đã tải trước đó", file=sys.stderr)

    with ThreadPoolExecutor(max_workers=chapter_workers) as pool:
        futures = [
            pool.submit(
                download_chapter_images,
                title=title,
                link=link,
                root_dir=output_root,
                image_workers=image_workers,
            )
            for title, link in pending
        ]
        for future in as_completed(futures):
            link, success, msg = future.result()
            print(msg, file=sys.stderr)
            if success:
                completed_links.add(link)
                save_state(state_file, completed_links)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
