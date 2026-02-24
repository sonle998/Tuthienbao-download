# Tuthienbao Chapter Crawler & Image Downloader

Script chính: `scripts/extract_chap_links.py`.

## Chức năng

- Crawl danh sách chap từ forumdisplay theo selector:
  - `td.alt1 a[id^="thread_title"]`
- Duyệt trang từ **trang cuối → trang đầu**.
- In ra stdout theo format:
  - `<title>\t<canonical_link>`
- Truy cập từng chap và tải ảnh trong:
  - `div.quotecontent img`
- Lưu ảnh theo thư mục chapter:
  - `downloaded_chapters/<ten_chap>/001.jpg`, `002.png`, ...
- Tăng tốc bằng tải song song:
  - song song theo chapter
  - song song theo ảnh trong từng chapter
- Có fallback khi bị chặn/lỗi mạng:
  - thử biến thể `http/https`
  - thử host `www`/không `www`
  - retry + backoff cho lỗi như `403/429/503`
- Có resume state:
  - lưu chap đã tải xong vào `downloaded_chapters/.download_state.json`
  - chạy lại sẽ bỏ qua chap đã hoàn tất

---

## Yêu cầu

- Python 3.10+ (không cần cài thư viện ngoài)

## Cách chạy

```bash
python scripts/extract_chap_links.py
```

Script sẽ hỏi lần lượt:

1. `Nhập link trang đầu`  
   - Enter để dùng mặc định:  
   `http://tuthienbao.com/forum/forumdisplay.php?f=891&order=desc`
2. `Nhập số trang cuối` (ví dụ `6`)
3. `Số luồng tải chapter` (Enter dùng mặc định `4`)
4. `Số luồng tải ảnh mỗi chapter` (Enter dùng mặc định `8`)

### Ví dụ input nhanh

```bash
printf '\n6\n4\n8\n' | python scripts/extract_chap_links.py
```

---

## Dữ liệu output

### 1) Stdout

Mỗi dòng là một chap:

```text
<tiêu đề chap>	http://tuthienbao.com/forum/showthread.php?t=<id>
```

### 2) File tải về

- Thư mục gốc: `downloaded_chapters/`
- Mỗi chap là một thư mục đã sanitize tên
- Ảnh đánh số theo thứ tự phát hiện: `001`, `002`, ...
- Trạng thái resume: `downloaded_chapters/.download_state.json`

---

## Fallback & Resume hoạt động thế nào?

### Fallback mạng

Khi truy cập 1 URL, script sẽ thử nhiều biến thể URL (scheme + host) và retry nhiều lần mỗi biến thể.
Nếu một biến thể lỗi, script chuyển sang biến thể tiếp theo.

### Resume

- Nếu chapter đã được đánh dấu hoàn tất trong state file, chapter đó sẽ bị bỏ qua ở lần chạy sau.
- Nếu ảnh đã tồn tại và có dung lượng > 0, ảnh đó cũng được bỏ qua.

---

## Lưu ý

- Nếu môi trường mạng bị chặn hoàn toàn tới `tuthienbao.com` (ví dụ `403` từ tunnel/proxy), script vẫn chạy nhưng không tải được dữ liệu từ site đích.
- Có thể giảm `Số luồng` nếu mạng yếu hoặc bị rate-limit.

