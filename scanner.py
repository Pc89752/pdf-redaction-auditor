import argparse
import hashlib
import os
import queue
import re
import threading
import time
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, TimeoutError as FuturesTimeoutError
from email.header import decode_header
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import unquote, urldefrag, urljoin, urlparse

import fitz  # PyMuPDF
import requests
import urllib3
import xray
from bs4 import BeautifulSoup

import db

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

OUTPUT_DIR = Path("output")
FLAGGED_PDF_DIR = OUTPUT_DIR / "flagged_pdfs"
SCREENSHOT_DIR = OUTPUT_DIR / "screenshots"

# Skip obvious non-HTML/non-PDF static assets to save HTTP requests
SKIP_EXTENSIONS = {
    ".jpg", ".jpeg", ".png", ".gif", ".bmp", ".svg", ".ico", ".webp",
    ".css", ".js", ".woff", ".woff2", ".ttf", ".eot", ".map",
    ".zip", ".rar", ".7z", ".tar", ".gz",
    ".mp4", ".mp3", ".avi", ".mov", ".wmv",
    ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".csv",
}


def sanitize_filename(name: str, max_len: int = 80) -> str:
    name = re.sub(r'[\\/:*?"<>|\r\n]+', "_", name).strip()
    if len(name) > max_len:
        stem, ext = os.path.splitext(name)
        name = stem[: max_len - len(ext)] + ext
    return name or "document.pdf"


def _decode_bytes_fallback(raw_bytes: bytes) -> str:
    for enc in ("utf-8", "cp950", "big5", "gb18030"):
        try:
            return raw_bytes.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw_bytes.decode("utf-8", errors="replace")


def _unquote_smart(text: str) -> str:
    if "%" not in text:
        return text
    for enc in ("utf-8", "cp950", "big5"):
        try:
            decoded = unquote(text, encoding=enc, errors="strict")
            if decoded != text:
                return decoded
        except UnicodeDecodeError:
            continue
    return unquote(text, errors="replace")


def extract_filename_from_response(url: str, headers: Dict[str, str]) -> str:
    cd = headers.get("Content-Disposition", "") or headers.get("content-disposition", "")
    if cd:
        # 1. RFC 5987: filename*=charset''...
        m_star = re.search(r"filename\*\s*=\s*([^'\s]+)'[^']*'([^;\r\n]+)", cd, re.IGNORECASE)
        if m_star:
            charset = m_star.group(1).strip().lower() or "utf-8"
            raw_val = m_star.group(2).strip().strip('"')
            try:
                return unquote(raw_val, encoding=charset, errors="strict")
            except Exception:
                return _unquote_smart(raw_val)

        # 2. Standard filename="..." or filename=...
        m = re.search(r'filename\s*=\s*"([^"]+)"|filename\s*=\s*([^;\r\n]+)', cd, re.IGNORECASE)
        if m:
            raw = (m.group(1) or m.group(2)).strip().strip('"')
            # MIME encoded-word: =?utf-8?B?...?= or =?big5?B?...?=
            if "=?" in raw and "?=" in raw:
                try:
                    parts = decode_header(raw)
                    decoded = "".join(
                        p.decode(enc or "utf-8", errors="replace") if isinstance(p, bytes) else p
                        for p, enc in parts
                    )
                    if decoded:
                        return decoded
                except Exception:
                    pass
            # Some servers send raw UTF-8 or Big5/CP950 bytes mis-decoded as latin-1
            try:
                raw_bytes = raw.encode("latin-1")
                return _unquote_smart(_decode_bytes_fallback(raw_bytes))
            except UnicodeEncodeError:
                return _unquote_smart(raw)

    path_part = urlparse(url).path
    name = _unquote_smart(Path(path_part).name)
    return name if name else "unknown.pdf"


def normalize_url(base_url: str, href: str) -> Optional[str]:
    if not href:
        return None
    href = href.strip()
    if href.startswith(("javascript:", "mailto:", "tel:", "#")):
        return None
    joined = urljoin(base_url, href)
    clean, _ = urldefrag(joined)
    parsed = urlparse(clean)
    if parsed.scheme not in ("http", "https"):
        return None
    return clean


def _is_invisible_ocr_rect(texttraces: List[Dict[str, Any]], rect: fitz.Rect) -> bool:
    """Return True if all text traces intersecting rect are invisible OCR text (render mode 3)."""
    saw_invisible = False
    for tr in texttraces:
        tb = tr.get("bbox")
        if not tb:
            continue
        if rect.intersects(fitz.Rect(tb)):
            if tr.get("type") == 3:
                saw_invisible = True
            else:
                return False
    return saw_invisible


def inspect_pdf_worker(pdf_bytes: bytes, file_hash: str, filename: str) -> Dict[str, Any]:
    """
    Runs in a separate CPU worker process.
    Uses x-ray to detect bad redactions, automatically filtering out invisible OCR text layers.
    If flagged, saves PDF & annotated page screenshots.
    """
    try:
        bad_redactions = xray.inspect(pdf_bytes)
    except Exception as exc:
        return {"status": "error", "error_msg": f"x-ray error: {exc}"}

    if not bad_redactions:
        return {"status": "clean"}

    findings: List[Dict[str, Any]] = []
    try:
        doc = fitz.open(stream=pdf_bytes, filetype="pdf")
        for page_num, items in bad_redactions.items():
            # x-ray returns 1-based page numbers
            page_idx = int(page_num) - 1
            if page_idx < 0 or page_idx >= len(doc):
                continue
            page = doc[page_idx]
            texttraces = page.get_texttrace()
            page_texts: List[str] = []
            valid_rects: List[fitz.Rect] = []

            for item in items:
                bbox = item.get("bbox")
                text = (item.get("text") or "").strip()
                if bbox and len(bbox) == 4:
                    rect = fitz.Rect(bbox)
                    if _is_invisible_ocr_rect(texttraces, rect):
                        continue
                    valid_rects.append(rect)
                if text:
                    page_texts.append(text)

            if not valid_rects and not page_texts:
                continue

            SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
            for rect in valid_rects:
                page.draw_rect(rect, color=(1, 0, 0), width=2.0)

            screenshot_path = SCREENSHOT_DIR / f"{file_hash[:10]}_p{page_num}.png"
            if not screenshot_path.exists():
                pix = page.get_pixmap(dpi=150)
                pix.save(str(screenshot_path))

            findings.append(
                {
                    "page": int(page_num),
                    "text": "\n".join(page_texts),
                    "count": len(valid_rects) or len(page_texts),
                    "screenshot": str(screenshot_path),
                }
            )
        doc.close()
    except Exception as exc:
        # Even if screenshot rendering fails, still keep the flagged status & raw text
        for page_num, items in bad_redactions.items():
            findings.append(
                {
                    "page": int(page_num),
                    "text": "\n".join((i.get("text") or "").strip() for i in items),
                    "count": len(items),
                    "screenshot": "",
                    "render_error": str(exc),
                }
            )

    if not findings:
        return {"status": "clean"}

    FLAGGED_PDF_DIR.mkdir(parents=True, exist_ok=True)
    safe_name = sanitize_filename(filename)
    if not safe_name.lower().endswith(".pdf"):
        safe_name += ".pdf"
    saved_pdf_path = FLAGGED_PDF_DIR / f"{file_hash[:10]}_{safe_name}"
    if not saved_pdf_path.exists():
        saved_pdf_path.write_bytes(pdf_bytes)

    return {
        "status": "flagged",
        "findings": findings,
        "saved_pdf_path": str(saved_pdf_path),
    }


class IntranetScanner:
    def __init__(
        self,
        start_url: str,
        allowed_domain: str,
        download_threads: int = 20,
        cpu_workers: int = max(1, (os.cpu_count() or 4) - 1),
        pdf_timeout: int = 30,
        http_timeout: int = 15,
        max_pdf_mb: int = 80,
        max_pdfs: int = 0,
    ):
        self.start_url = start_url
        self.allowed_domain = allowed_domain.lower()
        self.download_threads = download_threads
        self.cpu_workers = cpu_workers
        self.pdf_timeout = pdf_timeout
        self.http_timeout = http_timeout
        self.max_pdf_bytes = max_pdf_mb * 1024 * 1024
        self.max_pdfs = max_pdfs

        db.init_db()
        self.visited = db.load_visited_urls()
        self.scanned_hashes = db.load_scanned_hashes()
        self.lock = threading.Lock()
        self.url_queue: "queue.Queue[Tuple[str, str]]" = queue.Queue()

        self.pages_crawled = 0
        self.pdfs_processed = 0
        self.pdfs_flagged = 0
        self.pdfs_errors = 0
        self.stop_event = threading.Event()
        self.start_time = time.time()

        self.session = requests.Session()
        adapter = requests.adapters.HTTPAdapter(
            pool_connections=download_threads * 2,
            pool_maxsize=download_threads * 2,
            max_retries=2,
        )
        self.session.mount("http://", adapter)
        self.session.mount("https://", adapter)
        self.session.headers.update({"User-Agent": "IntranetPDFAuditor/1.0"})

    def is_allowed(self, url: str) -> bool:
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        if host != self.allowed_domain and not host.endswith("." + self.allowed_domain):
            return False
        ext = Path(parsed.path.lower()).suffix
        if ext in SKIP_EXTENSIONS:
            return False
        return True

    def enqueue(self, url: str, source_page_url: str = "") -> None:
        if not self.is_allowed(url):
            return
        with self.lock:
            if url in self.visited:
                return
            self.visited.add(url)
        self.url_queue.put((url, source_page_url))

    def handle_pdf(
        self, url: str, source_page_url: str, resp: requests.Response, pool: ProcessPoolExecutor
    ) -> None:
        filename = extract_filename_from_response(url, resp.headers)

        content_length = resp.headers.get("Content-Length")
        if content_length and content_length.isdigit() and int(content_length) > self.max_pdf_bytes:
            db.save_pdf_result(
                url, None, filename, "error", f"File too large: {int(content_length) // (1024*1024)} MB",
                source_page_url=source_page_url,
            )
            with self.lock:
                self.pdfs_errors += 1
            return

        chunks = []
        total = 0
        for chunk in resp.iter_content(chunk_size=65536):
            if chunk:
                total += len(chunk)
                if total > self.max_pdf_bytes:
                    db.save_pdf_result(
                        url, None, filename, "error", f"Exceeded max size ({self.max_pdf_bytes // (1024*1024)} MB)",
                        source_page_url=source_page_url,
                    )
                    with self.lock:
                        self.pdfs_errors += 1
                    return
                chunks.append(chunk)
        pdf_bytes = b"".join(chunks)

        if not pdf_bytes.startswith(b"%PDF"):
            return

        file_hash = hashlib.md5(pdf_bytes).hexdigest()
        with self.lock:
            if file_hash in self.scanned_hashes:
                db.save_pdf_result(url, file_hash, filename, "duplicate", source_page_url=source_page_url)
                return
            self.scanned_hashes.add(file_hash)

        future = pool.submit(inspect_pdf_worker, pdf_bytes, file_hash, filename)
        try:
            result = future.result(timeout=self.pdf_timeout)
        except FuturesTimeoutError:
            future.cancel()
            db.save_pdf_result(
                url, file_hash, filename, "timeout", f"Exceeded {self.pdf_timeout}s timeout",
                source_page_url=source_page_url,
            )
            with self.lock:
                self.pdfs_errors += 1
                self.pdfs_processed += 1
            return
        except Exception as exc:
            db.save_pdf_result(url, file_hash, filename, "error", str(exc), source_page_url=source_page_url)
            with self.lock:
                self.pdfs_errors += 1
                self.pdfs_processed += 1
            return

        status = result["status"]
        db.save_pdf_result(
            url=url,
            file_hash=file_hash,
            filename=filename,
            status=status,
            error_msg=result.get("error_msg"),
            findings=result.get("findings"),
            saved_pdf_path=result.get("saved_pdf_path"),
            source_page_url=source_page_url,
        )
        with self.lock:
            self.pdfs_processed += 1
            if status == "flagged":
                self.pdfs_flagged += 1
            elif status == "error":
                self.pdfs_errors += 1
            if self.max_pdfs > 0 and self.pdfs_processed >= self.max_pdfs:
                self.stop_event.set()

    def process_url(self, url: str, source_page_url: str, pool: ProcessPoolExecutor) -> None:
        if self.stop_event.is_set():
            return
        try:
            with self.session.get(
                url, timeout=self.http_timeout, verify=False, stream=True, allow_redirects=True
            ) as resp:
                if resp.status_code >= 400:
                    db.mark_url_visited(url, f"http_{resp.status_code}")
                    return

                ctype = (resp.headers.get("Content-Type") or "").lower()
                is_pdf_url = urlparse(resp.url).path.lower().endswith(".pdf")

                if "application/pdf" in ctype or is_pdf_url:
                    self.handle_pdf(url, source_page_url, resp, pool)
                    db.mark_url_visited(url, "pdf")
                elif "text/html" in ctype:
                    html = resp.text
                    soup = BeautifulSoup(html, "html.parser")
                    for tag in soup.find_all("a", href=True):
                        next_url = normalize_url(resp.url, tag["href"])
                        if next_url:
                            self.enqueue(next_url, source_page_url=resp.url)
                    with self.lock:
                        self.pages_crawled += 1
                    db.mark_url_visited(url, "html")
                else:
                    db.mark_url_visited(url, f"skipped:{ctype[:30]}")
        except Exception as exc:
            db.mark_url_visited(url, f"err:{str(exc)[:60]}")

    def worker_loop(self, pool: ProcessPoolExecutor) -> None:
        while not self.stop_event.is_set():
            try:
                url, source_page_url = self.url_queue.get(timeout=2.0)
            except queue.Empty:
                return
            try:
                self.process_url(url, source_page_url, pool)
            finally:
                self.url_queue.task_done()

    def progress_reporter(self) -> None:
        while not self.stop_event.is_set():
            time.sleep(5)
            elapsed = time.time() - self.start_time
            rate = self.pdfs_processed / elapsed if elapsed > 0 else 0
            print(
                f"[{elapsed:6.0f}s] 網頁: {self.pages_crawled} | "
                f"PDF已掃: {self.pdfs_processed} ({rate:.1f}/s) | "
                f"疑似外洩: {self.pdfs_flagged} | 錯誤/逾時: {self.pdfs_errors} | "
                f"佇列剩餘: {self.url_queue.qsize()}",
                flush=True,
            )

    def run(self) -> None:
        print(f"開始掃描: {self.start_url} (網域限制: {self.allowed_domain})")
        print(f"下載執行緒: {self.download_threads} | CPU 核心數: {self.cpu_workers} | 單檔逾時: {self.pdf_timeout}s")

        # Always enqueue start_url even if visited before, so resume can rediscover unvisited branches
        with self.lock:
            self.visited.add(self.start_url)
        self.url_queue.put(self.start_url)

        reporter = threading.Thread(target=self.progress_reporter, daemon=True)
        reporter.start()

        try:
            with ProcessPoolExecutor(max_workers=self.cpu_workers) as cpu_pool:
                with ThreadPoolExecutor(max_workers=self.download_threads) as io_pool:
                    futures = [
                        io_pool.submit(self.worker_loop, cpu_pool)
                        for _ in range(self.download_threads)
                    ]
                    for f in futures:
                        f.result()
        except KeyboardInterrupt:
            print("\n收到中斷訊號，已安全保存目前進度（下次執行將自動斷點續傳）。")
        finally:
            self.stop_event.set()
            elapsed = time.time() - self.start_time
            print(
                f"\n掃描結束！耗時 {elapsed:.1f}s | 網頁: {self.pages_crawled} | "
                f"PDF已掃: {self.pdfs_processed} | 疑似外洩: {self.pdfs_flagged} | 錯誤/逾時: {self.pdfs_errors}"
            )


def main() -> None:
    parser = argparse.ArgumentParser(description="內網 PDF 遮蔽不良高速掃描器")
    parser.add_argument("--url", required=True, help="起始網址，例如 http://intranet.company.local/")
    parser.add_argument("--domain", default="", help="限制網域（預設自動取起始網址的網域）")
    parser.add_argument("--download-threads", type=int, default=24, help="HTTP 併發下載數（預設 24）")
    parser.add_argument(
        "--cpu-workers",
        type=int,
        default=max(1, (os.cpu_count() or 4) - 1),
        help="x-ray 多核心數（預設 CPU 核心數 - 1）",
    )
    parser.add_argument("--timeout", type=int, default=30, help="單一 PDF 檢測超時秒數（預設 30）")
    parser.add_argument("--max-pdf-mb", type=int, default=80, help="單一 PDF 最大 MB 數（預設 80）")
    parser.add_argument(
        "--max-pdfs",
        type=int,
        default=0,
        help="測試用：最多掃幾份 PDF 就停止（0 代表無上限）",
    )
    args = parser.parse_args()

    domain = args.domain or (urlparse(args.url).hostname or "")
    if not domain:
        raise SystemExit("無法解析起始網址的網域，請確認 --url 格式正確。")

    scanner = IntranetScanner(
        start_url=args.url,
        allowed_domain=domain,
        download_threads=args.download_threads,
        cpu_workers=args.cpu_workers,
        pdf_timeout=args.timeout,
        max_pdf_mb=args.max_pdf_mb,
        max_pdfs=args.max_pdfs,
    )
    scanner.run()


if __name__ == "__main__":
    main()
