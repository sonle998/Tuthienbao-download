// Run in browser DevTools on forumdisplay page
(() => {
  const out = [];
  const seen = new Set();

  document
    .querySelectorAll('td.alt1 a[id^="thread_title"][href*="showthread.php"]')
    .forEach((a) => {
      const u = new URL(a.getAttribute('href'), location.href);
      const t = u.searchParams.get('t');

      if (!t || !/^\d+$/.test(t)) return;
      if (!/(^|\.)tuthienbao\.com$/i.test(u.hostname)) return;
      if (!u.pathname.endsWith('/showthread.php')) return;

      const link = `http://tuthienbao.com/forum/showthread.php?t=${t}`;
      if (seen.has(link)) return;
      seen.add(link);

      out.push({
        title: a.textContent.trim().replace(/\s+/g, ' '),
        link,
      });
    });

  return out;
})();
