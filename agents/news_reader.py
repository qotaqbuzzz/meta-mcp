"""
agents/news_reader.py — NewsReaderAgent

Strategy per source:
  1. RSS feed (if configured) — parsed with stdlib xml, no dependencies
  2. HTML page + Claude extraction — strips tags, passes cleaned text to Claude
  3. web_search fallback — Claude uses DuckDuckGo-style search query
     to find recent articles when the page fetch fails entirely

Returns articles[] sorted by relevance score.
"""

import json
import logging
import re
import time
import xml.etree.ElementTree as ET
from urllib.parse import urlparse

import requests

from agents.base import claude_call, extract_json, run_tool_loop

log = logging.getLogger(__name__)

MODEL = "claude-sonnet-4-6"
FETCH_TIMEOUT = 15
MAX_PER_SOURCE = 5
PAGE_TEXT_LIMIT = 7000
SEARCH_TOOL_ENABLED = True


# ── HTTP helpers ──────────────────────────────────────────────────────────────

_HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; NewsBot/1.0; +https://tax.ai)"}


def _get(url: str) -> str | None:
    try:
        r = requests.get(url, headers=_HEADERS, timeout=FETCH_TIMEOUT)
        r.raise_for_status()
        return r.text
    except Exception as e:
        log.warning("    fetch failed %s — %s", url, e)
        return None


def _strip_html(html: str) -> str:
    html = re.sub(
        r"<(script|style|nav|footer|header)[^>]*>.*?</(script|style|nav|footer|header)>",
        "", html, flags=re.DOTALL | re.IGNORECASE,
    )
    text = re.sub(r"<[^>]+>", " ", html)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:PAGE_TEXT_LIMIT]


# ── RSS parser ────────────────────────────────────────────────────────────────

def _parse_rss(xml_text: str, source_name: str) -> list[dict]:
    articles = []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as e:
        log.warning("    RSS parse error (%s): %s", source_name, e)
        return []

    # RSS 2.0
    for item in root.findall(".//item")[:MAX_PER_SOURCE]:
        title = (item.findtext("title") or "").strip()
        link  = (item.findtext("link") or "").strip()
        desc  = _strip_html(item.findtext("description") or "")[:400]
        pub   = (item.findtext("pubDate") or "").strip()
        if title and link:
            articles.append({
                "title": title, "summary": desc, "url": link,
                "published_at": pub, "source": source_name, "relevance": 0.5,
            })

    # Atom fallback
    if not articles:
        ns = {"a": "http://www.w3.org/2005/Atom"}
        entries = root.findall("a:entry", ns) or root.findall(".//entry")
        for entry in entries[:MAX_PER_SOURCE]:
            def _t(tag, _e=entry):
                el = _e.find(f"a:{tag}", ns) or _e.find(tag)
                return (el.text or "").strip() if el is not None else ""
            link_el = entry.find("a:link", ns) or entry.find("link")
            href = (link_el.get("href", "") if link_el is not None else "").strip()
            title = _t("title")
            if title and href:
                articles.append({
                    "title": title, "summary": _t("summary"), "url": href,
                    "published_at": _t("updated"), "source": source_name, "relevance": 0.5,
                })

    return articles


# ── Claude-powered HTML extraction ───────────────────────────────────────────

_EXTRACT_SYSTEM = (
    "You are a precise news extraction assistant. "
    "Extract article titles, summaries, and URLs from webpage text. "
    "Return ONLY a valid JSON array — no markdown fences, no explanation."
)

_EXTRACT_TMPL = """\
Source: {source_name}
Focus keywords: {keywords}

Webpage text (truncated):
{page_text}

Return a JSON array of up to {max_n} articles most relevant to the focus keywords:
[
  {{
    "title": "Article title in original language",
    "summary": "1-2 sentence summary",
    "url": "absolute or relative URL",
    "published_at": "date string if visible, else ''",
    "relevance": 0.0
  }}
]

Rules:
- relevance 0.0–1.0: how closely the article matches the focus keywords
- If no relevant articles, return []
- Preserve original Russian/Kazakh text in title and summary
"""


def _extract_via_claude(page_text: str, source: dict) -> list[dict]:
    kw_str = ", ".join(source.get("keywords", []))
    prompt = _EXTRACT_TMPL.format(
        source_name=source["name"],
        keywords=kw_str,
        page_text=page_text,
        max_n=MAX_PER_SOURCE,
    )
    response = claude_call(
        model=MODEL,
        system=_EXTRACT_SYSTEM,
        messages=[{"role": "user", "content": prompt}],
        max_tokens=1500,
    )
    try:
        items = extract_json(response)
    except ValueError as e:
        log.warning("    extraction parse error: %s", e)
        return []

    if not isinstance(items, list):
        return []

    base = urlparse(source["url"])
    base_url = f"{base.scheme}://{base.netloc}"
    for a in items:
        url = a.get("url", "")
        if url.startswith("/"):
            a["url"] = base_url + url
        elif not url.startswith("http"):
            a["url"] = source["url"]
        a["source"] = source["name"]
    return items


# ── web_search fallback ───────────────────────────────────────────────────────

_SEARCH_TOOLS = [
    {
        "name": "web_search",
        "description": "Search the web for recent news articles on a topic.",
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search query in the source language"},
            },
            "required": ["query"],
        },
    }
]


def _ddg_search(query: str) -> str:
    url = f"https://html.duckduckgo.com/html/?q={requests.utils.quote(query)}"
    html = _get(url) or ""
    titles   = re.findall(r'class="result__title"[^>]*>.*?<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', html, re.DOTALL)
    snippets = re.findall(r'class="result__snippet"[^>]*>(.*?)</div>', html, re.DOTALL)
    lines = []
    for i, (href, title) in enumerate(titles[:5]):
        t = _strip_html(title).strip()
        s = _strip_html(snippets[i]).strip() if i < len(snippets) else ""
        lines.append(f"- [{t}]({href})\n  {s}")
    return "\n".join(lines) if lines else "No results found."


def _search_fallback(source: dict) -> list[dict]:
    if not SEARCH_TOOL_ENABLED:
        return []
    kw = source.get("keywords", [])
    domain = urlparse(source["url"]).netloc

    def tool_handler(name: str, inp: dict) -> str:
        if name == "web_search":
            return _ddg_search(inp.get("query", ""))
        return "Unknown tool"

    system = (
        "Search for recent news articles matching the given keywords. "
        "After searching, return ONLY a JSON array of found articles — no markdown."
    )
    user_msg = (
        f"Find recent articles from {source['name']} (domain: {domain}) "
        f"about: {', '.join(kw)}.\n"
        f"Use web_search, then return:\n"
        f'[{{"title":"...","summary":"...","url":"...","published_at":"...","relevance":0.8}}]'
    )
    try:
        final_text, _ = run_tool_loop(
            model=MODEL,
            system=system,
            messages=[{"role": "user", "content": user_msg}],
            tools=_SEARCH_TOOLS,
            tool_handler=tool_handler,
            max_tokens=1500,
            max_rounds=4,
        )
        start = final_text.find("[")
        if start == -1:
            return []
        end = final_text.rfind("]")
        items = json.loads(final_text[start:end + 1])
        for a in items:
            a["source"] = source["name"]
        return items if isinstance(items, list) else []
    except Exception as e:
        log.warning("    search fallback failed: %s", e)
        return []


# ── Scoring ───────────────────────────────────────────────────────────────────

def _score(articles: list[dict], all_keywords: list[str]) -> list[dict]:
    kw_lower = [k.lower() for k in all_keywords]
    for a in articles:
        text = (a.get("title", "") + " " + a.get("summary", "")).lower()
        hits = sum(1 for kw in kw_lower if kw in text)
        boost = min(hits * 0.12, 0.40)
        a["relevance"] = round(min(float(a.get("relevance", 0.5)) + boost, 1.0), 3)
    return sorted(articles, key=lambda x: x["relevance"], reverse=True)


# ── Entry point ───────────────────────────────────────────────────────────────

def run(news_sources: list[dict], niche_profile: dict) -> list[dict]:
    """
    Called by orchestrator.
    Returns articles[{title, summary, url, published_at, source, relevance}]
    sorted by relevance descending.
    """
    all_keywords = list({kw for src in news_sources for kw in src.get("keywords", [])})
    all_articles: list[dict] = []

    for source in news_sources:
        log.info("  Fetching: %s", source["name"])
        articles: list[dict] = []

        # 1. RSS — free, no LLM call
        if source.get("rss"):
            raw = _get(source["rss"])
            if raw:
                articles = _parse_rss(raw, source["name"])
                log.info("    RSS: %d articles", len(articles))

        # 2. HTML page + Claude extraction
        if not articles:
            raw = _get(source["url"])
            if raw:
                articles = _extract_via_claude(_strip_html(raw), source)
                log.info("    HTML+Claude: %d articles", len(articles))
                time.sleep(0.4)

        # 3. web_search fallback
        if not articles:
            log.info("    trying web_search fallback...")
            articles = _search_fallback(source)
            log.info("    search: %d articles", len(articles))

        all_articles.extend(articles)

    # Dedup syndicated stories that appear in multiple sources.
    seen: set[str] = set()
    deduped = []
    for a in all_articles:
        key = (a.get("url") or "").rstrip("/").lower() or (a.get("title") or "").strip().lower()
        if key and key in seen:
            continue
        seen.add(key)
        deduped.append(a)

    scored = _score(deduped, all_keywords)
    log.info("NewsReaderAgent done — %d total articles from %d sources", len(scored), len(news_sources))
    return scored
