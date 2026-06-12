"""
agents/engagement_agent.py — EngagementAgent

Drafts and (optionally) posts replies to the account's own top trending posts,
to encourage further conversation.

Pipeline:
  1. Filter trending posts by niche_profile["engagement"]["min_post_score"]
  2. Cap candidates at max_replies_per_run AND the rate limit's replies_remaining
     (from TrendAnalyzerAgent's _meta.rate_limits)
  3. Claude Sonnet drafts one short, on-tone Russian reply per candidate
  4. dry_run=False: post each reply via Threads REST
     (create TEXT container with reply_to_id, then threads_publish)

Returns list[{post_id, permalink, score, reply_text, media_id, posted, error}]
"""

import logging
import os
import time

import requests

from agents.base import claude_call, extract_text

log = logging.getLogger(__name__)

MODEL         = "claude-sonnet-4-6"
BASE_URL      = "https://graph.threads.net/v1.0"
PUBLISH_PAUSE = 2.0


# ── Threads REST helpers ──────────────────────────────────────────────────────

def _token() -> str:
    t = os.environ.get("THREADS_ACCESS_TOKEN", "")
    if not t:
        raise RuntimeError("THREADS_ACCESS_TOKEN not set")
    return t


def _post(path: str, data: dict) -> dict:
    url = f"{BASE_URL}{path}"
    headers = {"Authorization": f"Bearer {_token()}"}
    r = requests.post(url, data=data, headers=headers, timeout=30)
    if not r.ok:
        log.warning("Threads API %d %s — %s", r.status_code, path, r.text[:200])
    r.raise_for_status()
    return r.json()


def _publish_reply(user_id: str, post_id: str, text: str) -> str:
    container = _post(f"/{user_id}/threads", {
        "media_type": "TEXT", "text": text, "reply_to_id": post_id,
    })
    container_id = container.get("id")
    if not container_id:
        raise RuntimeError(f"container creation failed: {container}")

    time.sleep(PUBLISH_PAUSE)

    result = _post(f"/{user_id}/threads_publish", {"creation_id": container_id})
    media_id = result.get("id")
    if not media_id:
        raise RuntimeError(f"publish failed: {result}")
    return media_id


# ── Reply drafting via Claude Sonnet ─────────────────────────────────────────

_REPLY_SYSTEM = (
    "You are responding on Threads as {username} ({display_name}), an AI assistant "
    "for Kazakhstan accounting and tax topics. Tone: {tone}. "
    "Write ONE short, natural reply in Russian (under 400 characters) that adds genuine "
    "value — a clarifying detail, a related tip, or a follow-up question. "
    "Do not be promotional, do not repeat the post verbatim, do not use hashtags. "
    "Return ONLY the reply text — no quotes, no markdown, no explanation."
)

_REPLY_USER_TMPL = """\
Original post (score={score}, likes={likes}, replies={replies}):
"{text}"

Engagement insight for this account: {insight}

Write a reply to this post.
"""


def _draft_reply(post: dict, niche_profile: dict, insight: str) -> str:
    system = _REPLY_SYSTEM.format(
        username=niche_profile.get("threads_username", ""),
        display_name=niche_profile.get("display_name", ""),
        tone=niche_profile.get("engagement", {}).get("reply_tone", "helpful_expert"),
    )
    prompt = _REPLY_USER_TMPL.format(
        score=post.get("score", 0),
        likes=post.get("likes", 0),
        replies=post.get("replies", 0),
        text=(post.get("text") or "")[:300],
        insight=insight,
    )
    response = claude_call(
        model=MODEL,
        system=system,
        messages=[{"role": "user", "content": prompt}],
        max_tokens=300,
    )
    return extract_text(response).strip()[:500]


# ── Entry point ───────────────────────────────────────────────────────────────

def run(trending: list[dict], niche_profile: dict, dry_run: bool = False) -> list[dict]:
    """
    Called by orchestrator.
    Returns list[{post_id, permalink, score, reply_text, media_id, posted, error}]
    for each post replied to (or drafted, if dry_run).
    """
    if not trending:
        log.info("EngagementAgent done — no trending posts")
        return []

    eng_cfg     = niche_profile.get("engagement", {})
    min_score   = eng_cfg.get("min_post_score", 5)
    max_replies = eng_cfg.get("max_replies_per_run", 3)

    meta              = trending[0].get("_meta", {})
    replies_remaining = meta.get("rate_limits", {}).get("replies_remaining", 1000)
    insight           = meta.get("topic_analysis", {}).get("engagement_insight", "")

    candidates = [p for p in trending if p.get("score", 0) >= min_score]
    budget = max_replies if dry_run else min(max_replies, replies_remaining)
    candidates = candidates[:max(budget, 0)]

    if not candidates:
        log.info("EngagementAgent done — no posts above score threshold %.1f", min_score)
        return []

    user_id = niche_profile["threads_user_id"]
    results = []
    for i, post in enumerate(candidates):
        reply_text = _draft_reply(post, niche_profile, insight)
        entry = {
            "post_id":    post.get("post_id", ""),
            "permalink":  post.get("permalink", ""),
            "score":      post.get("score", 0),
            "reply_text": reply_text,
            "media_id":   None,
            "posted":     False,
            "error":      None,
        }

        if dry_run:
            log.info("  [dry-run] would reply to %s: %s", entry["post_id"], reply_text[:60])
        else:
            try:
                entry["media_id"] = _publish_reply(user_id, post["post_id"], reply_text)
                entry["posted"] = True
                log.info("  Replied to %s -> media_id=%s", entry["post_id"], entry["media_id"])
            except Exception as e:
                entry["error"] = str(e)
                log.warning("  Reply failed for %s: %s", entry["post_id"], e)
            if i < len(candidates) - 1:
                time.sleep(PUBLISH_PAUSE)

        results.append(entry)

    log.info("EngagementAgent done — %d replies (dry_run=%s)", len(results), dry_run)
    return results
