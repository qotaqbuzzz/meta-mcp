"""
agents/trend_analyzer.py — TrendAnalyzerAgent

Queries the Threads REST API to find which of the account's own posts
are getting the most engagement, and what topics are resonating.

Pipeline:
  1. Fetch recent posts  — GET /{user_id}/threads
  2. Fetch insights      — GET /{media_id}/insights  (capped at 20 posts)
  3. Score & rank        — likes + replies*2 + reposts*1.5 + quotes*1.2
  4. Label topics        — Claude Haiku summarises patterns in top posts
  5. Check rate limits   — so downstream agents know how much budget remains

Returns trending[{post_id, text, likes, replies, reposts, quotes, score, permalink, timestamp}]
"""

import logging
import os
import time

import requests

from agents.base import claude_call, extract_json

log = logging.getLogger(__name__)

MODEL         = "claude-haiku-4-5-20251001"
BASE_URL      = "https://graph.threads.net/v1.0"
FETCH_LIMIT   = 30
INSIGHT_CAP   = 20
TOP_N         = 10
INSIGHT_PAUSE = 0.3

MEDIA_FIELDS     = "id,text,timestamp,permalink,media_type,is_quote_post"
INSIGHT_METRICS  = "likes,replies,reposts,quotes"


# ── Threads REST helpers ──────────────────────────────────────────────────────

def _token() -> str:
    t = os.environ.get("THREADS_ACCESS_TOKEN", "")
    if not t:
        raise RuntimeError("THREADS_ACCESS_TOKEN not set")
    return t


def _get(path: str, params: dict | None = None) -> dict:
    url = f"{BASE_URL}{path}"
    headers = {"Authorization": f"Bearer {_token()}"}
    r = requests.get(url, params=params or {}, headers=headers, timeout=15)
    if not r.ok:
        log.warning("Threads API %d %s — %s", r.status_code, path, r.text[:200])
    r.raise_for_status()
    return r.json()


# ── Step 1: fetch recent posts ────────────────────────────────────────────────

def _get_recent_posts(user_id: str) -> list[dict]:
    try:
        data = _get(f"/{user_id}/threads", {"fields": MEDIA_FIELDS, "limit": FETCH_LIMIT})
    except Exception as e:
        log.warning("  Could not fetch posts: %s", e)
        return []

    posts = []
    for item in data.get("data", []):
        posts.append({
            "post_id":    item.get("id", ""),
            "text":       (item.get("text") or "").strip(),
            "timestamp":  item.get("timestamp", ""),
            "permalink":  item.get("permalink", ""),
            "media_type": item.get("media_type", ""),
            "likes": 0, "replies": 0, "reposts": 0, "quotes": 0, "score": 0.0,
        })
    log.info("  Fetched %d recent posts", len(posts))
    return posts


# ── Step 2: enrich with insights ─────────────────────────────────────────────

def _get_insights(media_id: str) -> dict:
    try:
        data = _get(f"/{media_id}/insights", {"metric": INSIGHT_METRICS})
        metrics = {}
        for item in data.get("data", []):
            vals = item.get("values", [])
            metrics[item.get("name", "")] = int(vals[0].get("value", 0)) if vals else 0
        return metrics
    except Exception as e:
        log.debug("  Insights failed %s: %s", media_id, e)
        return {}


def _enrich_with_insights(posts: list[dict]) -> list[dict]:
    cap = min(len(posts), INSIGHT_CAP)
    log.info("  Fetching insights for %d posts...", cap)
    for i, post in enumerate(posts[:cap]):
        m = _get_insights(post["post_id"])
        post["likes"]   = m.get("likes",   0)
        post["replies"] = m.get("replies", 0)
        post["reposts"] = m.get("reposts", 0)
        post["quotes"]  = m.get("quotes",  0)
        if i < cap - 1:
            time.sleep(INSIGHT_PAUSE)
    return posts


# ── Step 3: score & rank ──────────────────────────────────────────────────────

def _score(posts: list[dict]) -> list[dict]:
    for p in posts:
        p["score"] = round(
            p["likes"]
            + p["replies"]  * 2.0
            + p["reposts"]  * 1.5
            + p["quotes"]   * 1.2,
            1,
        )
    return sorted(posts, key=lambda x: x["score"], reverse=True)


# ── Step 4: topic labels via Claude Haiku ────────────────────────────────────

_LABEL_SYSTEM = (
    "You are a social media analyst. Identify engagement patterns in Threads posts. "
    "Return ONLY valid JSON — no markdown, no explanation."
)

_LABEL_TMPL = """\
Top-performing Threads posts for {username} (sorted by engagement score):

{posts_text}

Analyze and return:
{{
  "top_topics": ["topic1", "topic2", "topic3"],
  "content_gaps": ["gap1", "gap2"],
  "best_format": "short|list|comparison|question|checklist",
  "engagement_insight": "One sentence on what drives engagement for this account."
}}
"""


def _label_topics(posts: list[dict], niche_profile: dict) -> dict:
    if not posts:
        return {"top_topics": [], "content_gaps": [], "best_format": "short", "engagement_insight": ""}

    lines = []
    for i, p in enumerate(posts[:8], 1):
        snippet = p["text"][:120].replace("\n", " ")
        lines.append(
            f"{i}. score={p['score']}  likes={p['likes']}  replies={p['replies']}\n"
            f'   "{snippet}"'
        )

    prompt = _LABEL_TMPL.format(
        username=niche_profile.get("threads_username", ""),
        posts_text="\n".join(lines),
    )
    try:
        response = claude_call(
            model=MODEL,
            system=_LABEL_SYSTEM,
            messages=[{"role": "user", "content": prompt}],
            max_tokens=512,
        )
        return extract_json(response)
    except Exception as e:
        log.warning("  Topic labeling failed: %s", e)
        return {}


# ── Step 5: rate limit check ──────────────────────────────────────────────────

def _check_rate_limits(user_id: str) -> dict:
    try:
        data = _get(f"/{user_id}/threads_publishing_limit", {
            "fields": "quota_usage,config,reply_quota_usage,reply_config",
        })
        entry       = (data.get("data") or [{}])[0]
        post_total  = entry.get("config",       {}).get("quota_total",   250)
        post_used   = entry.get("quota_usage",  0)
        reply_total = entry.get("reply_config", {}).get("quota_total",  1000)
        reply_used  = entry.get("reply_quota_usage", 0)
        limits = {
            "posts_used":        post_used,
            "posts_remaining":   post_total  - post_used,
            "replies_used":      reply_used,
            "replies_remaining": reply_total - reply_used,
        }
        log.info(
            "  Rate limits — posts %d/%d  replies %d/%d",
            post_used, post_total, reply_used, reply_total,
        )
        return limits
    except Exception as e:
        log.warning("  Rate limit check failed: %s", e)
        return {"posts_remaining": 250, "replies_remaining": 1000}


# ── Entry point ───────────────────────────────────────────────────────────────

def run(niche_profile: dict) -> list[dict]:
    """
    Called by orchestrator.

    Returns list of up to TOP_N posts sorted by engagement score.
    Each item: {post_id, text, likes, replies, reposts, quotes, score, permalink, timestamp}

    The first item carries _meta: {topic_analysis, rate_limits, total_posts_scanned}
    so the orchestrator can persist it alongside the trending list.
    """
    user_id = niche_profile["threads_user_id"]

    posts    = _get_recent_posts(user_id)
    posts    = _enrich_with_insights(posts)
    posts    = _score(posts)
    analysis = _label_topics(posts, niche_profile)
    limits   = _check_rate_limits(user_id)

    top = posts[:TOP_N]

    if top:
        top[0]["_meta"] = {
            "topic_analysis":      analysis,
            "rate_limits":         limits,
            "total_posts_scanned": len(posts),
        }

    log.info(
        "TrendAnalyzerAgent done — top score=%.1f  posts_remaining=%d",
        top[0]["score"] if top else 0.0,
        limits.get("posts_remaining", "?"),
    )
    return top
