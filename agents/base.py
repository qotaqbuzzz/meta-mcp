"""
Shared foundation for all agents: Anthropic client, retry wrapper, structured output.
"""

import json
import logging
import os
import time
from typing import Any

import anthropic

log = logging.getLogger(__name__)

_client: anthropic.Anthropic | None = None


def get_client() -> anthropic.Anthropic:
    global _client
    if _client is None:
        api_key = os.environ.get("ANTHROPIC_API_KEY")
        if not api_key:
            raise RuntimeError("ANTHROPIC_API_KEY not set")
        _client = anthropic.Anthropic(api_key=api_key)
    return _client


def claude_call(
    model: str,
    system: str,
    messages: list[dict],
    tools: list[dict] | None = None,
    max_tokens: int = 4096,
    retries: int = 3,
    backoff: float = 2.0,
) -> anthropic.types.Message:
    client = get_client()
    kwargs: dict[str, Any] = {
        "model": model,
        "max_tokens": max_tokens,
        "system": system,
        "messages": messages,
    }
    if tools:
        kwargs["tools"] = tools

    for attempt in range(1, retries + 1):
        try:
            return client.messages.create(**kwargs)
        except anthropic.RateLimitError as e:
            wait = backoff ** attempt
            log.warning("Rate limit on attempt %d/%d — waiting %.1fs: %s", attempt, retries, wait, e)
            time.sleep(wait)
        except anthropic.APIStatusError as e:
            if e.status_code >= 500 and attempt < retries:
                wait = backoff ** attempt
                log.warning("API error %d on attempt %d/%d — retrying in %.1fs", e.status_code, attempt, retries, wait)
                time.sleep(wait)
            else:
                raise
    raise RuntimeError(f"claude_call failed after {retries} attempts")


def extract_text(message: anthropic.types.Message) -> str:
    for block in message.content:
        if block.type == "text":
            return block.text
    return ""


def extract_json(message: anthropic.types.Message) -> Any:
    text = extract_text(message)
    # Use whichever delimiter appears first, so a top-level array of objects
    # isn't sliced at its first inner "{".
    starts = [i for i in (text.find("{"), text.find("[")) if i != -1]
    if not starts:
        raise ValueError(f"No JSON found in response:\n{text}")
    start = min(starts)
    end = text.rfind("}") if text[start] == "{" else text.rfind("]")
    if end <= start:
        raise ValueError(f"No JSON found in response:\n{text}")
    return json.loads(text[start : end + 1])


def run_tool_loop(
    model: str,
    system: str,
    messages: list[dict],
    tools: list[dict],
    tool_handler,
    max_tokens: int = 4096,
    max_rounds: int = 10,
) -> tuple[str, list[dict]]:
    """
    Drives a Claude tool-use loop until stop_reason == "end_turn".
    tool_handler(tool_name, tool_input) -> str (result to return to Claude)
    Returns (final_text, updated_messages).
    """
    msgs = list(messages)
    for _ in range(max_rounds):
        response = claude_call(model, system, msgs, tools=tools, max_tokens=max_tokens)

        assistant_content = response.content
        msgs.append({"role": "assistant", "content": assistant_content})

        if response.stop_reason == "end_turn":
            return extract_text(response), msgs

        tool_results = []
        for block in assistant_content:
            if block.type == "tool_use":
                result = tool_handler(block.name, block.input)
                tool_results.append({
                    "type": "tool_result",
                    "tool_use_id": block.id,
                    "content": str(result),
                })

        if tool_results:
            msgs.append({"role": "user", "content": tool_results})

    raise RuntimeError(f"Tool loop exceeded {max_rounds} rounds without end_turn")
