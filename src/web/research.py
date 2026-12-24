"""General-purpose web search, page fetching, and scoped research report saving."""

from __future__ import annotations

import html
import re
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from src.audit import redact_audit_text

from .extractor import extract_readable_page
from .security import UnsafeUrlError, validate_public_http_url

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_RESEARCH_DIR = PROJECT_ROOT / "cache" / "research"

_USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) JARVIS-Research/0.1"
_MAX_FETCH_BYTES = 1_500_000
_MAX_REDIRECTS = 5
_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")

_DDG_LINK_RE = re.compile(
    r'<a[^>]+class="[^"]*result__a[^"]*"[^>]+href="([^"]+)"[^>]*>(.*?)</a>',
    re.IGNORECASE | re.DOTALL,
)
_DDG_SNIPPET_RE = re.compile(
    r'<a[^>]+class="[^"]*result__snippet[^"]*"[^>]*>(.*?)</a>|'
    r'<div[^>]+class="[^"]*result__snippet[^"]*"[^>]*>(.*?)</div>',
    re.IGNORECASE | re.DOTALL,
)
_TAG_RE = re.compile(r"<[^>]+>")


def _strip_tags(fragment: str) -> str:
    txt = _TAG_RE.sub("", fragment)
    return " ".join(html.unescape(txt).split()).strip()


def _unwrap_ddg_url(raw_href: str) -> str:
    href = html.unescape(raw_href.strip())
    if href.startswith("//"):
        href = "https:" + href
    parsed = urllib.parse.urlparse(href)
    if "duckduckgo.com" in (parsed.hostname or "") and parsed.path.startswith("/l/"):
        qs = urllib.parse.parse_qs(parsed.query)
        target = (qs.get("uddg") or [""])[0]
        if target:
            return target
    return href


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Re-validate every redirect destination against SSRF policy."""

    def __init__(self, *, resolve_dns: bool = True) -> None:
        super().__init__()
        self._resolve_dns = resolve_dns

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        abs_url = urllib.parse.urljoin(req.full_url, newurl)
        validate_public_http_url(abs_url, resolve_dns=self._resolve_dns)
        return super().redirect_request(req, fp, code, msg, headers, abs_url)


def _fetch_raw(
    url: str,
    *,
    timeout: float = 15.0,
    max_bytes: int = _MAX_FETCH_BYTES,
    resolve_dns: bool = True,
) -> tuple[str, int, str, bytes]:
    safe_url = validate_public_http_url(url, resolve_dns=resolve_dns)
    opener = urllib.request.build_opener(_SafeRedirectHandler(resolve_dns=resolve_dns))
    req = urllib.request.Request(
        safe_url,
        headers={
            "User-Agent": _USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,text/plain,application/json;q=0.9,*/*;q=0.5",
        },
    )
    with opener.open(req, timeout=max(2.0, float(timeout))) as resp:
        final_url = str(resp.geturl())
        status = int(getattr(resp, "status", 200))
        ctype = str(resp.headers.get("Content-Type") or "application/octet-stream")
        body = resp.read(max_bytes + 1)
    return final_url, status, ctype, body


def parse_ddg_results(raw_html: str, *, max_results: int = 8) -> list[dict[str, str]]:
    """Parse DuckDuckGo HTML search results into clean title/url/snippet dicts."""
    links = list(_DDG_LINK_RE.finditer(raw_html))
    snippets = [_strip_tags(m.group(1) or m.group(2) or "") for m in _DDG_SNIPPET_RE.finditer(raw_html)]
    results: list[dict[str, str]] = []
    seen: set[str] = set()
    for idx, match in enumerate(links):
        url = _unwrap_ddg_url(match.group(1))
        title = _strip_tags(match.group(2))
        if not url.startswith(("http://", "https://")) or url in seen:
            continue
        seen.add(url)
        snippet = snippets[idx] if idx < len(snippets) else ""
        results.append({"title": title[:180], "url": url, "snippet": snippet[:320]})
        if len(results) >= max(1, min(20, int(max_results))):
            break
    return results


def web_search(
    query: str,
    *,
    max_results: int = 8,
    timeout: float = 15.0,
) -> dict[str, Any]:
    """Perform a general web search returning cited, untrusted-framed results."""
    clean_q = (query or "").strip()
    if not clean_q:
        return {"ok": False, "error": "Search query must not be empty."}

    encoded = urllib.parse.urlencode({"q": clean_q})
    search_url = f"https://html.duckduckgo.com/html/?{encoded}"
    try:
        final_url, status, _ctype, body = _fetch_raw(search_url, timeout=timeout, max_bytes=750_000)
    except (UnsafeUrlError, urllib.error.URLError, TimeoutError, OSError) as exc:
        return {"ok": False, "query": clean_q, "error": f"Web search failed: {exc}"}

    if status == 202:
        return {
            "ok": False,
            "query": clean_q,
            "engine": "duckduckgo_html",
            "status_code": status,
            "error": (
                "Search endpoint returned HTTP 202 (anti-bot challenge/gate). "
                "Do not attempt to bypass it; use Playwright MCP on an open site or configure a search API."
            ),
        }

    raw_html = body.decode("utf-8", errors="replace")
    results = parse_ddg_results(raw_html, max_results=max_results)
    lines = [
        f"{i + 1}. {r['title']}\n   URL: {r['url']}\n   {r['snippet']}"
        for i, r in enumerate(results)
    ]
    from src.mcp.security import wrap_untrusted_output

    framed, truncated = wrap_untrusted_output(
        "web_search",
        "search",
        "\n\n".join(lines),
        max_bytes=24_000,
    )
    return {
        "ok": True,
        "query": clean_q,
        "engine": "duckduckgo_html",
        "status_code": status,
        "source_url": final_url,
        "result_count": len(results),
        "results": results,
        "content": framed,
        "truncated": truncated,
    }


def web_fetch(
    url: str,
    *,
    max_chars: int = 12_000,
    timeout: float = 15.0,
    resolve_dns: bool = True,
) -> dict[str, Any]:
    """Fetch a public HTTP/HTTPS page and return readable, untrusted-framed content."""
    try:
        final_url, status, ctype, body = _fetch_raw(
            url,
            timeout=timeout,
            max_bytes=_MAX_FETCH_BYTES,
            resolve_dns=resolve_dns,
        )
    except (UnsafeUrlError, urllib.error.URLError, TimeoutError, OSError) as exc:
        return {"ok": False, "url": url, "error": f"Failed to fetch URL: {exc}"}

    byte_truncated = len(body) > _MAX_FETCH_BYTES
    body = body[:_MAX_FETCH_BYTES]
    text_raw = body.decode("utf-8", errors="replace")
    low_ctype = ctype.lower()

    if "html" in low_ctype:
        page = extract_readable_page(text_raw, base_url=final_url, max_links=25)
        title = page.title
        body_text = page.text
        headings = list(page.headings)
        links = list(page.links)
    elif any(k in low_ctype for k in ("text/", "json", "xml")):
        title = ""
        body_text = text_raw
        headings = []
        links = []
    else:
        return {
            "ok": False,
            "url": url,
            "final_url": final_url,
            "status_code": status,
            "content_type": ctype,
            "error": f"Unsupported binary content type '{ctype}'.",
        }

    cap = max(500, min(40_000, int(max_chars)))
    char_truncated = len(body_text) > cap
    if char_truncated:
        body_text = body_text[:cap]

    from src.mcp.security import wrap_untrusted_output

    framed, frame_truncated = wrap_untrusted_output(
        "web_fetch",
        "fetch",
        body_text,
        max_bytes=max(2048, cap * 2),
    )
    return {
        "ok": True,
        "url": url,
        "final_url": final_url,
        "status_code": status,
        "content_type": ctype,
        "title": title,
        "headings": headings,
        "links": links,
        "content": framed,
        "truncated": bool(byte_truncated or char_truncated or frame_truncated),
    }


def web_save_report(
    filename: str,
    content: str,
    *,
    output_dir: str | Path = DEFAULT_RESEARCH_DIR,
    secrets: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Save a sanitized research report strictly inside the project-local research dir."""
    raw_name = (filename or "").strip()
    if not raw_name or "/" in raw_name or "\\" in raw_name or ".." in raw_name:
        return {"ok": False, "error": "Filename must be a simple name without path separators or '..'."}
    safe_name = _SAFE_NAME_RE.sub("_", raw_name).strip("._") or "report.md"
    if not safe_name.endswith((".md", ".txt", ".json")):
        safe_name += ".md"

    base = Path(output_dir).resolve()
    base.mkdir(parents=True, exist_ok=True)
    target = (base / safe_name).resolve()
    if target.parent != base:
        return {"ok": False, "error": "Refusing path outside research output directory."}
    if target.is_symlink():
        return {"ok": False, "error": "Refusing to overwrite symlink."}

    clean_content = redact_audit_text(str(content or ""), extra_secrets=secrets)
    raw_bytes = clean_content.encode("utf-8")
    if len(raw_bytes) > 512_000:
        return {"ok": False, "error": "Report exceeds maximum size of 512 KB."}
    target.write_bytes(raw_bytes)
    return {
        "ok": True,
        "path": str(target),
        "bytes": len(raw_bytes),
        "verified": target.is_file() and target.stat().st_size == len(raw_bytes),
    }
