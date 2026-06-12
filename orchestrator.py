"""
orchestrator.py — Multi-agent Threads content pipeline

Usage:
    python orchestrator.py --niche accounting_kz
    python orchestrator.py --niche accounting_kz --dry-run
    python orchestrator.py --niche accounting_kz --skip-publish
    python orchestrator.py --niche accounting_kz --only news,trends
"""

import argparse
import asyncio
import json
import logging
import os
import sys
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

ROOT = Path(__file__).parent
CONFIG_DIR = ROOT / "config"
RUNS_DIR = ROOT / "runs"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-8s %(name)s — %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("orchestrator")


def load_config(niche: str) -> tuple[dict, list[dict]]:
    profiles_path = CONFIG_DIR / "niche_profiles.json"
    sources_path = CONFIG_DIR / "news_sources.json"

    profiles = json.loads(profiles_path.read_text(encoding="utf-8"))
    if niche not in profiles:
        raise SystemExit(f"Unknown niche '{niche}'. Available: {list(profiles)}")

    sources = json.loads(sources_path.read_text(encoding="utf-8"))
    return profiles[niche], sources


def make_run_dir() -> Path:
    stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    run_dir = RUNS_DIR / stamp
    run_dir.mkdir(parents=True, exist_ok=True)
    return run_dir


def save(run_dir: Path, name: str, data) -> None:
    path = run_dir / f"{name}.json"
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    log.info("Saved %s", path.name)


def validate_env() -> None:
    missing = [v for v in ["ANTHROPIC_API_KEY", "THREADS_ACCESS_TOKEN"] if not os.environ.get(v)]
    if missing:
        raise SystemExit(f"Missing required env vars: {', '.join(missing)}\nSet them in .env or environment.")


async def run_pipeline(niche_profile: dict, news_sources: list[dict], args: argparse.Namespace, run_dir: Path) -> dict:
    only = set(args.only.split(",")) if args.only else None

    # -- Phase 1: News + Trends in parallel --
    articles, trending = [], []

    async def fetch_news():
        if only and "news" not in only:
            return
        log.info("[1/5] NewsReaderAgent starting...")
        from agents.news_reader import run as news_run
        result = await asyncio.to_thread(news_run, news_sources, niche_profile)
        save(run_dir, "articles", result)
        return result

    async def fetch_trends():
        if only and "trends" not in only:
            return
        log.info("[2/5] TrendAnalyzerAgent starting...")
        from agents.trend_analyzer import run as trends_run
        result = await asyncio.to_thread(trends_run, niche_profile)
        save(run_dir, "trending", result)
        return result

    articles_result, trending_result = await asyncio.gather(fetch_news(), fetch_trends())
    if articles_result:
        articles = articles_result
    if trending_result:
        trending = trending_result

    # Only abort on empty inputs if phase 1 was actually supposed to run.
    if not articles and not trending and (not only or {"news", "trends"} & only):
        raise SystemExit("Both news and trends returned empty — aborting.")

    # -- Phase 2: Content Strategy --
    if only and "strategy" not in only:
        carousel_spec = None
    else:
        log.info("[3/5] ContentStrategistAgent starting...")
        from agents.content_strategist import run as strategy_run
        carousel_spec = await asyncio.to_thread(strategy_run, articles, trending, niche_profile)
        save(run_dir, "carousel_spec", carousel_spec)

    # -- Phase 3: Carousel Generate + Publish --
    publish_result = None
    if carousel_spec and (not only or "carousel" in only):
        log.info("[4/5] CarouselGeneratorAgent starting...")
        from agents.carousel_generator import run as carousel_run
        publish_result = await asyncio.to_thread(
            carousel_run, carousel_spec, run_dir, dry_run=args.dry_run or args.skip_publish
        )
        save(run_dir, "carousel_publish", publish_result)

    # -- Phase 4: Engagement --
    if trending and (not only or "engage" in only):
        log.info("[5/5] EngagementAgent starting...")
        from agents.engagement_agent import run as engage_run
        engage_result = await asyncio.to_thread(
            engage_run, trending, niche_profile, dry_run=args.dry_run or args.skip_publish
        )
        save(run_dir, "engagement", engage_result)

    result = {
        "run_dir": str(run_dir),
        "articles_count": len(articles),
        "trending_count": len(trending),
        "carousel_published": bool(publish_result and publish_result.get("published")),
        "publish_result": publish_result,
    }
    save(run_dir, "result", result)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="Multi-agent Threads content pipeline")
    parser.add_argument("--niche", default="accounting_kz", help="Niche profile key from config/niche_profiles.json")
    parser.add_argument("--dry-run", action="store_true", help="Run full pipeline but skip all Threads publishes")
    parser.add_argument("--skip-publish", action="store_true", help="Alias for --dry-run")
    parser.add_argument("--only", default=None, help="Comma-separated subset: news,trends,strategy,carousel,engage")
    args = parser.parse_args()

    validate_env()
    niche_profile, news_sources = load_config(args.niche)
    run_dir = make_run_dir()

    log.info("Pipeline start — niche=%s run_dir=%s dry_run=%s", args.niche, run_dir.name, args.dry_run or args.skip_publish)

    result = asyncio.run(run_pipeline(niche_profile, news_sources, args, run_dir))

    print("\n--- Pipeline Complete ---")
    print(f"Run dir  : {result['run_dir']}")
    print(f"Articles : {result['articles_count']}")
    print(f"Trending : {result['trending_count']}")
    print(f"Published: {result['carousel_published']}")
    if result.get("publish_result"):
        pr = result["publish_result"]
        if pr.get("media_id"):
            print(f"Media ID : {pr['media_id']}")


if __name__ == "__main__":
    main()
