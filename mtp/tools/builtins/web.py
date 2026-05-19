"""Web tools: web_fetch, web_search."""

from __future__ import annotations

from typing import Any

from mtp.core.docgen import namespace, toolset, tool

namespace("mtp")
toolset("web")


@tool()
def web_fetch(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    timeout: float = 30.0,
    max_length: int | None = None,
) -> dict[str, Any]:
    """Fetch a URL and return its content.

    Args:
        url: The URL to fetch.
        headers: Optional request headers.
        timeout: Timeout in seconds (default 30).
        max_length: Truncate response text to this length.

    Returns:
        Dict with keys: status_code, text, content_type.
    """
    import httpx

    resp: httpx.Response = httpx.get(
        url, headers=headers, timeout=timeout, follow_redirects=True,
    )
    text: str = resp.text
    if max_length and len(text) > max_length:
        text = text[:max_length]
    return {
        "status_code": resp.status_code,
        "text": text,
        "content_type": resp.headers.get("content-type", ""),
    }


@tool()
def web_search(
    query: str,
    *,
    max_results: int = 5,
) -> list[dict[str, str]]:
    """Search the web via DuckDuckGo.

    Requires ``duckduckgo-search`` package.

    Args:
        query: Search query.
        max_results: Max results (default 5).

    Returns:
        List of dicts with keys: title, href, body.
    """
    try:
        from duckduckgo_search import DDGS  # type: ignore[import-untyped]
    except ImportError:
        raise ImportError(
            "duckduckgo-search is required: pip install duckduckgo-search"
        )
    with DDGS() as ddgs:
        return [
            {"title": r["title"], "href": r["href"], "body": r["body"]}
            for r in ddgs.text(query, max_results=max_results)
        ]
