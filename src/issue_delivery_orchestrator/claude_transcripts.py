"""Token usage from the Claude Code transcripts on this machine, the same in Paseo and Conductor."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any, Iterable, Iterator

from .metrics_receipt import timestamp

SOURCE = "claude-code-transcript"


def _config_roots() -> list[Path]:
    home = Path.home()
    roots = [Path(os.environ["CLAUDE_CONFIG_DIR"])] if os.environ.get("CLAUDE_CONFIG_DIR") else []
    roots.append(home / ".claude")
    roots += sorted(home.glob(".claude-*"))
    return list(dict.fromkeys(root for root in roots if (root / "projects").is_dir()))


def _paseo_session(agent_id: str) -> str | None:
    # A Paseo agent ID is not the Claude session ID; the agent record keeps the mapping.
    home = Path(os.environ.get("PASEO_HOME") or Path.home() / ".paseo")
    for record in (home / "agents").glob(f"*/{agent_id}.json"):
        try:
            session = (json.loads(record.read_text()).get("persistence") or {}).get("sessionId")
        except (OSError, ValueError):
            continue
        if session:
            return str(session)
    return None


def transcript(session_id: str) -> Path | None:
    if not session_id or "/" in session_id or session_id.startswith("."):
        return None
    for candidate in (session_id, _paseo_session(session_id)):
        for root in _config_roots() if candidate else ():
            found = next((root / "projects").glob(f"*/{candidate}.jsonl"), None)
            if found:
                return found
    return None


def _rows(path: Path) -> Iterator[dict[str, Any]]:
    with path.open() as lines:
        for line in lines:
            try:
                row = json.loads(line)
            except ValueError:
                continue  # The last line can be half written while the chat is running.
            if isinstance(row, dict):
                yield row


def _requests(paths: Iterable[Path],
              times: dict[str, str] | None = None) -> tuple[dict[str, dict[str, Any]], list[str], dict | None]:
    requests: dict[str, dict[str, Any]] = {}
    stamps: list[str] = []
    route = None
    for path in paths:
        effort = None
        for row in _rows(path):
            if row.get("type") == "api-request-route" and route is None:
                route = {"provider": row.get("provider"), "credential": row.get("credential")}
            if row.get("type") == "api-request":
                effort = ((row.get("params") or {}).get("output_config") or {}).get("effort") or effort
            message = row.get("message") or {}
            usage = message.get("usage")
            if row.get("type") != "assistant" or not usage or not message.get("id") or (
                message.get("model") == "<synthetic>"
            ):
                continue
            if row.get("timestamp"):
                stamps.append(row["timestamp"])
            cached = usage.get("cache_read_input_tokens") or 0
            written = usage.get("cache_creation_input_tokens") or 0
            prompt = (usage.get("input_tokens") or 0) + cached + written
            output = usage.get("output_tokens") or 0
            # One API response is written as several rows, one per content block, with the same usage.
            key = hashlib.sha256(json.dumps([SOURCE, message["id"]]).encode()).hexdigest()
            if times is not None and row.get("timestamp"):
                times.setdefault(key, row["timestamp"])
            requests[key] = {"inputTokens": prompt, "outputTokens": output,
                             "cachedInputTokens": cached, "cacheWriteInputTokens": written,
                             "reasoningOutputTokens": (usage.get("output_tokens_details") or {}).get(
                                 "thinking_tokens") or 0,
                             "totalTokens": prompt + output, "provider": "claude",
                             "model": message.get("model"), "effort": effort}
    return requests, sorted(stamps), route


def _usage(session_id: str, paths: list[Path], reason: str) -> dict[str, Any]:
    times: dict[str, str] = {}
    requests, stamps, route = _requests(paths, times)
    return {"source": SOURCE, "sessionId": session_id,
            "availability": "reported" if requests else "unavailable",
            "incomplete": False, "reason": None if requests else reason,
            "firstEventAt": stamps[0] if stamps else None,
            "lastEventAt": stamps[-1] if stamps else None,
            "route": route, "requests": requests, "requestTimes": times}


def _workers(main: Path) -> dict[str, Path]:
    folder = main.with_suffix("") / "subagents"
    found = {}
    for meta in folder.glob("agent-*.meta.json"):
        try:
            tool_use = json.loads(meta.read_text()).get("toolUseId")
        except (OSError, ValueError):
            continue
        log = meta.with_name(meta.name.replace(".meta.json", ".jsonl"))
        if tool_use and log.is_file():
            found[tool_use] = log
    return found


def session_usage(session_id: str) -> dict[str, Any] | None:
    """A whole chat, with the sub-agents it launched; None when this machine has no transcript."""
    main = transcript(session_id)
    if main is None:
        return None
    return _usage(session_id, [main, *_workers(main).values()], "The transcript has no reported usage")


def worker_usage(session_id: str, packages: Iterable[str], started: str,
                 finished: str) -> dict[str, Any] | None:
    """The sub-agents this chat launched between two instants with one of these packages as prompt."""
    main = transcript(session_id)
    if main is None:
        return None
    wanted = [p for p in packages if p]
    launched = set()
    for row in _rows(main):
        content = (row.get("message") or {}).get("content") if row.get("type") == "assistant" else None
        for part in content if isinstance(content, list) else []:
            if not isinstance(part, dict) or part.get("type") != "tool_use":
                continue
            prompt = str((part.get("input") or {}).get("prompt") or "")
            if wanted and any(p in prompt for p in wanted):
                launched.add(part.get("id"))
    inside = []
    for tool_use, log in _workers(main).items():
        _, stamps, _ = _requests([log]) if tool_use in launched else ({}, [], None)
        # A unit can have several worker attempts; only those within this measured attempt count.
        if stamps and timestamp(started) <= timestamp(stamps[0]) and (
            timestamp(stamps[-1]) <= timestamp(finished)
        ):
            inside.append(log)
    return _usage(f"{session_id} workers", inside, "No worker of this unit ran within its interval")
