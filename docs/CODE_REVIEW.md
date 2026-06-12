# Codebase Review — Threads MCP (multi-agent content pipeline)

## Context

The project is a multi-agent Threads content pipeline for the @tax.aii Kazakhstan accounting account: `orchestrator.py` runs NewsReader → TrendAnalyzer → ContentStrategist → CarouselGenerator → Engagement, with `carousel_tool.py` doing Pillow rendering + catbox.moe upload + Threads publish. The user asked for a codebase review. This file records the findings and a prioritized fix plan (to apply if the user approves).

**Overall:** the architecture is sound — clean agent separation, a shared Claude foundation (`agents/base.py`), Pydantic validation of LLM output (ADR-005), dry-run support, and per-run artifact directories. But there are 2 bugs that break advertised behavior, one reporting bug, and notable hygiene/security gaps.

---

## Findings

### Critical — broken behavior

**C1. `NameError` kills the validation-retry path** — `agents/content_strategist.py:186`
`except ValidationError as e:` unbinds `e` when the except block ends (Python 3 semantics). Line 186 (`error_feedback=str(e)`) executes *after* the block, so the first validation failure raises `NameError: name 'e' is not defined` instead of retrying. The documented "retry once with the error message" never works.
**Fix:** capture the error inside the except block (`last_error = str(e)`) and use that, or restructure as a `for attempt in range(2)` loop.

**C2. `extract_json` cannot parse top-level JSON arrays containing objects** — `agents/base.py:71-79`
It checks `text.find("{")` *first*; for a response like `[{"title": ...}, {...}]` it finds the inner `{` and slices `{...},{...}` (invalid JSON → `JSONDecodeError`, a `ValueError` caught by the caller) or, for a single-element array, parses just the dict (then `isinstance(items, list)` fails). Net effect: `news_reader._extract_via_claude` (agents/news_reader.py:148) **silently returns `[]` for essentially every Claude HTML-extraction response**, so tier-2 acquisition never yields articles and everything falls through to the DDG fallback.
**Fix:** pick whichever of `{` / `[` occurs *earlier* in the text as the start delimiter, and match its closing counterpart.

**C3. Retry prompt never shows Claude its failed output** — `agents/content_strategist.py:151-160`
The retry appends a second consecutive `user` message saying "Your previous JSON failed schema validation" — but the assistant's failed JSON is never added to `messages`, so the model is told to fix output it can't see. (Masked today by C1.)
**Fix:** append `{"role": "assistant", "content": raw_json_text}` before the correction message.

### High — wrong results / operational risk

**H1. `carousel_published` reported wrongly with `--skip-publish`** — `orchestrator.py:132`
`"carousel_published": publish_result is not None and not args.dry_run` ignores `args.skip_publish` (the alias) and ignores the actual outcome. With `--skip-publish` it prints `Published: True` for a run that published nothing; it also reports `True` when the subprocess failed to publish.
**Fix:** use `bool(publish_result and publish_result.get("published"))`.

**H2. `--only` subsets downstream of phase 1 can never run** — `orchestrator.py:97-98, 111`
`--only carousel` (or `engage`, `strategy`) skips news+trends, so `articles`/`trending` are empty and line 97 aborts (`Both news and trends returned empty`). Even past that, `carousel_spec` is `None` unless strategy ran. There is no mechanism to load a previous run's artifacts, so the advertised partial-stage CLI is only usable for prefixes (`news,trends`, `news,trends,strategy`, …).
**Fix (smallest):** skip the emptiness abort when `--only` excludes news/trends; optionally add `--from-run <dir>` to load prior `articles.json`/`trending.json`/`carousel_spec.json`.

**H3. Prompt-injection → autonomous publishing chain** — design-level
Untrusted scraped web text (news pages, DDG results) flows into Claude prompts whose output is **published to a real Threads account with no human gate** (carousel caption/slides, and replies). A hostile or compromised page could steer published content. For an autonomous publisher this is the main security exposure.
**Mitigation options:** make `--dry-run` the default and require `--publish`; or add a lightweight moderation/allowlist check on the generated caption+slides before publish.

**H4. Threads access token sent as a URL query parameter** — `agents/trend_analyzer.py:49`
`_get` puts `access_token` in `params`, so the long-lived token appears in request URLs (proxy/server logs, requests' error messages). `engagement_agent.py` and `carousel_tool.py` already use the `Authorization: Bearer` header — trend_analyzer is the inconsistent one.
**Fix:** switch `_get` to the Bearer header.

### Medium

**M1. Dry-run still uploads images to a public host** — `agents/carousel_generator.py:73-77` + `carousel_tool.py:329`
dry_run withholds the token but still uploads every slide to catbox.moe (public, permanent, anonymous). Draft content leaks publicly on every dry run; catbox is also a ToS/reliability risk as the image CDN backing real posts (Meta fetches `image_url` from it).
**Fix:** add a `--no-upload` mode to carousel_tool (or env flag) for dry runs; longer term, host images somewhere you control.

**M2. Fragile stdout-scraping contract** — `agents/carousel_generator.py:34-62` ↔ `carousel_tool.py` prints
The agent regex-parses `OK <url>` / `POSTED! Media ID:` / `--- Caption ---` from the subprocess stdout. Any wording change silently breaks parsing (ADR-002 says don't modify the tool, but a one-line change — `print(json.dumps(result))` as the last line — would make the contract robust without touching render logic).

**M3. Carousel publish error handling in `carousel_tool.py:392-422`**
No `raise_for_status`; `r.json()` can throw on HTML error pages; if one container fails, the tool prints `Container error` and then *silently does nothing* (no "PUBLISH FAILED" line), so partial carousels are abandoned without a clear error signal or cleanup.

**M4. Subprocess timeout too low for worst case** — `agents/carousel_generator.py:31`
`TIMEOUT = 300`, but uploads alone can take 8 slides × 4 attempts × (60 s timeout + 3 s sleep) ≫ 300 s when catbox is slow. Raise to ~900 s or reduce upload retries.

**M5. Run-dir collisions at minute granularity** — `orchestrator.py:49`
Two runs in the same minute share a directory (`exist_ok=True`) and overwrite each other's artifacts. Include seconds in the stamp.

**M6. No article dedup** — `agents/news_reader.py:256-294`
The same story syndicated across sources (e.g., Zakon.kz + Kapital.kz) is fed to the strategist multiple times. Dedup by normalized URL/title before scoring.

**M7. `run_tool_loop` unhandled stop reasons** — `agents/base.py:97-119`
Only `end_turn` exits; `max_tokens`/`stop_sequence` responses with no tool_use blocks cause re-calls with a dangling assistant message until `max_rounds` burns out (wasted paid calls). Treat any response without tool_use blocks as terminal. Also `extract_text` (base.py:64) returns only the *first* text block — multi-block responses get truncated.

### Low / hygiene

- **No dependency manifest** — `anthropic`, `requests`, `pydantic`, `python-dotenv`, `Pillow` are undeclared. Add `requirements.txt` or `pyproject.toml`.
- **Not a git repo, no README, no tests.** The only test-ish file is `mcp-smoke-test.mjs` for the reference server. At minimum, unit tests for `extract_json` (would have caught C2), `CarouselSpec` validation, and `_parse_output`.
- **Root directory litter:** 13 slide JPG/PNGs, `carousel1/2.html|md`, `carousel2_input.json` — prototype artifacts that belong in an `archive/` folder, plus a `.gitignore` once git is initialized.
- **Account ID hardcoded in 3 places:** `carousel_tool.py:390` (fallback literal), `.env.example`, `config/niche_profiles.json`. The tool ignores the niche profile entirely; single source of truth should be config/env.
- **`get_client()` race** (`agents/base.py:18-25`): not thread-safe under `asyncio.to_thread` parallelism — harmless (worst case two clients) but easy to fix with a lock.
- **`_meta` smuggled on `trending[0]`** (`agents/trend_analyzer.py:225`): documented but fragile — any sorting/filtering upstream of a consumer silently drops it. Returning `(top, meta)` or a dict would be safer.
- **DDG scraping** (`agents/news_reader.py:185-195`): regex over DuckDuckGo HTML is fragile and bot-blocked at volume; expect this tier to decay silently.

---

## What's good (keep as-is)

- Pydantic discriminated-union schema (`agents/schemas.py`) gating LLM output before rendering — right pattern.
- Tiered acquisition (RSS → LLM extraction → search) minimizes LLM spend; Haiku for cheap labeling, Sonnet for generation.
- Rate-limit awareness (`threads_publishing_limit`) feeding the engagement reply budget.
- Per-run artifact directory with every intermediate saved as JSON — great debuggability.
- Subprocess isolation of the proven `carousel_tool.py` (ADR-002) rather than a risky rewrite.

---

## Proposed fix plan (if approved)

Ordered by value; each step is independent.

1. **Fix C1 + C3** in `agents/content_strategist.py` — restructure `run()` as a 2-attempt loop holding the error string; include the failed assistant JSON in the retry messages.
2. **Fix C2** in `agents/base.py:extract_json` — choose the earlier of `{`/`[` as the start delimiter.
3. **Fix H1** in `orchestrator.py:132` — derive `carousel_published` from `publish_result.get("published")`.
4. **Fix H4** in `agents/trend_analyzer.py:_get` — move token to `Authorization: Bearer` header.
5. **Fix H2** in `orchestrator.py` — don't abort on empty news+trends when `--only` excludes both; (optional) `--from-run` to reuse prior artifacts.
6. **Hygiene batch:** add `requirements.txt`, seconds in run-dir stamp (M5), article dedup by URL (M6), raise carousel TIMEOUT to 900 (M4), `git init` + `.gitignore` + move root slide/prototype artifacts to `archive/`.
7. **(Discuss before doing)** H3 publish gating — default to dry-run and require an explicit `--publish` flag; M1 `--no-upload` for dry runs; M2 JSON line contract for carousel_tool (one-line addition, technically touches the ADR-002-protected file).

## Verification

- Unit checks for `extract_json` with `[{...},{...}]`, `[{...}]`, `{...}`, and prose-wrapped JSON.
- Force a `ValidationError` (feed a bad spec) and confirm the retry path executes without `NameError`.
- `python orchestrator.py --niche accounting_kz --skip-publish` end-to-end: confirm `Published: False` is printed, artifacts land in `runs/<stamp>/`, and no Threads post is created.
- `python orchestrator.py --only news --dry-run` and `--only trends --dry-run` to confirm partial-stage behavior.
