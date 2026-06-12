"""
agents/content_strategist.py — ContentStrategistAgent

Synthesizes recent news articles and trending own-posts into a single
carousel_spec dict matching carousel_tool.py's expected JSON schema.

Pipeline:
  1. Build a prompt summarizing top articles + trending posts + topic analysis
  2. Claude Sonnet drafts a full carousel_spec (caption, theme, hashtags, slides[])
  3. Validate against agents.schemas.CarouselSpec (Pydantic, ADR-005)
  4. On validation failure, retry once with the error message appended

Returns carousel_spec dict (model_dump), or None if both attempts fail validation.
"""

import logging

from pydantic import ValidationError

from agents.base import claude_call, extract_json, extract_text
from agents.schemas import CarouselSpec

log = logging.getLogger(__name__)

MODEL = "claude-sonnet-4-6"
TOP_ARTICLES = 6
TOP_TRENDING = 5


_SYSTEM = """\
You are a content strategist for the Threads account {username} ({display_name}), \
a Kazakhstan accounting/tax niche account writing in Russian.

Your job: design ONE Threads carousel post (4-8 square slides) from the news \
articles and trending posts you're given. Return ONLY valid JSON — no markdown \
fences, no explanation — matching this exact schema:

{{
  "caption": "Post caption text (Russian, hook + 1-2 sentences, no hashtags)",
  "theme": "teal|gold|red|blue",
  "hashtags": "#тег1 #тег2 ...",
  "slides": [
    {{ "type": "cover", "pill": "...", "headline": "Line1\\nLine2", "subheadline": "...", "cta": "...", "footer_note": "..." }},
    {{ "type": "comparison", "title": "...", "subtitle": "...",
       "left": {{"label":"...","value":"...","detail":"...","detail2":"..."}},
       "right": {{"label":"...","value":"...","detail":"...","detail2":"..."}},
       "warning": "..." }},
    {{ "type": "list", "title": "...", "subtitle": "...", "subtitle_color": "red|teal|gold|blue|accent",
       "items": [{{"icon":"❌","name":"...","desc":"...","color":"red|teal|gold|blue|accent"}}], "note": "..." }},
    {{ "type": "table", "title": "...", "subtitle": "...", "subtext": "...",
       "rows": [{{"num":"1","name":"...","detail":"...","badge":"...","color":"teal|gold|red|blue|accent"}}], "note": "..." }},
    {{ "type": "checklist", "title": "...", "subtitle": "...", "subtext": "...",
       "items": [{{"main":"...","sub":"..."}}] }},
    {{ "type": "banned", "pill": "...", "title": "...", "highlight": "...",
       "rows": [{{"icon":"📊","name":"...","code":"..."}}], "footer": "..." }},
    {{ "type": "cta", "emoji": "💬", "headline": "...", "headline2": "...",
       "subtext": "...", "subtext2": "...", "cta_box": "...", "footer": "..." }}
  ]
}}

Rules:
- 4-8 slides total. The FIRST slide MUST be type "cover". The LAST slide MUST be type "cta".
- Pick slide types (comparison/list/table/checklist/banned) that fit the content — \
don't force all of them.
- Base content on the most relevant articles and trending topics provided. \
Be specific: real numbers, dates, regime names, tax rates.
- Write in Russian. Keep headlines short and punchy.
- "hashtags" should reuse the account's hashtags below, optionally trimmed to the most relevant ones.
- "footer"/"footer_note" fields should reference the brand footer below.
"""


_USER_TMPL = """\
ACCOUNT: {display_name} ({username})
THEME: {theme}
HASHTAGS: {hashtags}
BRAND FOOTER: {brand_footer}

=== TOP NEWS ARTICLES ===
{articles_block}

=== TRENDING OWN POSTS (what resonates with our audience) ===
{trending_block}

=== TOPIC ANALYSIS ===
{topic_block}

Design one carousel post that turns the most newsworthy / relevant item above \
into a square infographic carousel for this account's audience.
"""


def _format_articles(articles: list[dict]) -> str:
    if not articles:
        return "(none)"
    lines = []
    for i, a in enumerate(articles[:TOP_ARTICLES], 1):
        lines.append(
            f"{i}. [{a.get('source', '')}] {a.get('title', '')}\n"
            f"   {a.get('summary', '')}\n"
            f"   relevance={a.get('relevance', 0)}  url={a.get('url', '')}"
        )
    return "\n".join(lines)


def _format_trending(trending: list[dict]) -> str:
    if not trending:
        return "(none)"
    lines = []
    for i, p in enumerate(trending[:TOP_TRENDING], 1):
        snippet = (p.get("text") or "")[:160].replace("\n", " ")
        lines.append(
            f"{i}. score={p.get('score', 0)}  likes={p.get('likes', 0)}  replies={p.get('replies', 0)}\n"
            f'   "{snippet}"'
        )
    return "\n".join(lines)


def _format_topic_analysis(trending: list[dict]) -> str:
    if not trending:
        return "(none)"
    analysis = trending[0].get("_meta", {}).get("topic_analysis", {})
    if not analysis:
        return "(none)"
    return (
        f"Top topics: {', '.join(analysis.get('top_topics', []))}\n"
        f"Content gaps: {', '.join(analysis.get('content_gaps', []))}\n"
        f"Best format: {analysis.get('best_format', '')}\n"
        f"Insight: {analysis.get('engagement_insight', '')}"
    )


def _build_prompt(articles: list[dict], trending: list[dict], niche_profile: dict) -> str:
    return _USER_TMPL.format(
        display_name=niche_profile.get("display_name", ""),
        username=niche_profile.get("threads_username", ""),
        theme=niche_profile.get("carousel_theme", "teal"),
        hashtags=niche_profile.get("hashtags", ""),
        brand_footer=niche_profile.get("brand_footer", ""),
        articles_block=_format_articles(articles),
        trending_block=_format_trending(trending),
        topic_block=_format_topic_analysis(trending),
    )


MAX_ATTEMPTS = 2


def run(articles: list[dict], trending: list[dict], niche_profile: dict) -> dict | None:
    """
    Called by orchestrator.
    Returns a carousel_spec dict (validated against schemas.CarouselSpec),
    or None if both attempts fail validation.
    """
    system = _SYSTEM.format(
        username=niche_profile.get("threads_username", ""),
        display_name=niche_profile.get("display_name", ""),
    )
    messages = [{"role": "user", "content": _build_prompt(articles, trending, niche_profile)}]

    for attempt in range(1, MAX_ATTEMPTS + 1):
        response = claude_call(model=MODEL, system=system, messages=messages, max_tokens=3000)
        raw_text = extract_text(response)
        try:
            spec = CarouselSpec.model_validate(extract_json(response))
        except (ValueError, ValidationError) as e:
            if attempt < MAX_ATTEMPTS:
                log.warning("  carousel_spec failed validation, retrying: %s", e)
                # Show Claude its own failed output so the correction request has context.
                messages.append({"role": "assistant", "content": raw_text or "(empty response)"})
                messages.append({
                    "role": "user",
                    "content": (
                        "Your previous JSON failed schema validation:\n"
                        f"{e}\n\n"
                        "Return corrected JSON only, matching the schema exactly."
                    ),
                })
                continue
            log.error("  carousel_spec failed validation again — giving up: %s", e)
            return None

        label = "" if attempt == 1 else " (retry)"
        log.info("ContentStrategistAgent done%s — %d slides, theme=%s", label, len(spec.slides), spec.theme)
        return spec.model_dump()

    return None
