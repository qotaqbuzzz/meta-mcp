"""
agents/carousel_generator.py — CarouselGeneratorAgent

Renders, uploads, and (optionally) publishes a carousel by shelling out to
carousel_tool.py (ADR-002: that script is not modified).

Pipeline:
  1. Write carousel_spec to run_dir/carousel_spec.json
  2. subprocess: python carousel_tool.py carousel_spec.json  (cwd=run_dir)
     - renders slides to JPEGs, uploads each to catbox.moe, deletes JPEGs
     - if THREADS_ACCESS_TOKEN is present in the subprocess env, also
       publishes the carousel to Threads
  3. dry_run=True withholds THREADS_ACCESS_TOKEN from the subprocess so
     rendering+upload still happen but nothing is posted to Threads
  4. Parse subprocess stdout for image URLs, caption, media_id

Returns {image_urls, caption, media_id, published, error, dry_run}
"""

import json
import logging
import os
import re
import subprocess
import sys
from pathlib import Path

log = logging.getLogger(__name__)

TOOL_PATH = Path(__file__).resolve().parent.parent / "carousel_tool.py"
# Worst case: 8 slides x 4 upload attempts x (60s timeout + 3s sleep) far exceeds 300s.
TIMEOUT = 900


def _parse_output(stdout: str) -> dict:
    image_urls = re.findall(r"^\s*OK (https?://\S+)$", stdout, re.MULTILINE)

    caption = ""
    m = re.search(r"--- Caption ---\n(.*?)\n\n--- URLs ---", stdout, re.DOTALL)
    if m:
        caption = m.group(1).strip()

    media_id = None
    m = re.search(r"POSTED! Media ID: (\S+)", stdout)
    if m:
        media_id = m.group(1)

    error = None
    m = re.search(r"PUBLISH FAILED: (.+)", stdout)
    if m:
        error = m.group(1).strip()
    elif "Container error:" in stdout:
        m = re.search(r"Container error: (.+)", stdout)
        if m:
            error = m.group(1).strip()

    return {
        "image_urls": image_urls,
        "caption": caption,
        "media_id": media_id,
        "published": media_id is not None,
        "error": error,
    }


def run(carousel_spec: dict, run_dir: Path, dry_run: bool = False) -> dict:
    """
    Called by orchestrator.
    Returns {image_urls, caption, media_id, published, error, dry_run}.
    """
    spec_path = run_dir / "carousel_spec.json"
    spec_path.write_text(json.dumps(carousel_spec, ensure_ascii=False, indent=2), encoding="utf-8")

    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    if dry_run:
        env.pop("THREADS_ACCESS_TOKEN", None)
        log.info("  dry_run=True — rendering + uploading only, skipping Threads publish")

    cmd = [sys.executable, str(TOOL_PATH), str(spec_path)]
    log.info(
        "  Running carousel_tool.py (%d slides, theme=%s)...",
        len(carousel_spec.get("slides", [])), carousel_spec.get("theme", "teal"),
    )

    try:
        proc = subprocess.run(
            cmd, cwd=run_dir, env=env,
            capture_output=True, text=True, encoding="utf-8",
            timeout=TIMEOUT,
        )
    except subprocess.TimeoutExpired:
        log.error("  carousel_tool.py timed out after %ds", TIMEOUT)
        return {
            "image_urls": [], "caption": "", "media_id": None,
            "published": False, "error": "timeout", "dry_run": dry_run,
        }

    if proc.returncode != 0:
        log.error("  carousel_tool.py failed (exit %d): %s", proc.returncode, proc.stderr[-500:])
        return {
            "image_urls": [], "caption": "", "media_id": None,
            "published": False, "error": proc.stderr[-500:], "dry_run": dry_run,
        }

    result = _parse_output(proc.stdout)
    result["dry_run"] = dry_run
    log.info(
        "CarouselGeneratorAgent done — %d images uploaded, published=%s",
        len(result["image_urls"]), result["published"],
    )
    return result
