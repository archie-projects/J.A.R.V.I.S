"""General-purpose, stdlib-only web search and readable page fetch capabilities."""

from .extractor import ExtractedPage, extract_readable_page
from .research import DEFAULT_RESEARCH_DIR, web_fetch, web_save_report, web_search
from .security import UnsafeUrlError, validate_public_http_url

__all__ = [
    "DEFAULT_RESEARCH_DIR",
    "ExtractedPage",
    "UnsafeUrlError",
    "extract_readable_page",
    "validate_public_http_url",
    "web_fetch",
    "web_save_report",
    "web_search",
]
