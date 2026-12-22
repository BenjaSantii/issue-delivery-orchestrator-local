"""PreToolUse guard: the QA chat judges the product, so it cannot edit, commit or publish it."""
from __future__ import annotations

import json
import re
import sys
import tempfile
from pathlib import Path

# Both come from fresh_qa.qa_prompt; tests/test_qa_guard.py fails if that text changes.
QA_MARKER = "Eres el evaluador independiente de QA para "
RUN_ROOT = re.compile(r"Escribe (/.+?)/validation/qa-results\.json")
FIRST_MESSAGES = 3

# Matched anywhere in the command, so it also covers `cd x && git push` and `bash -c "git push"`.
_GIT = r"(?:^|[\s;&|()\"'`/])git(?:\s+(?:-[Cc]\s+\S+|-\S+))*\s+"
FORBIDDEN = (
    (re.compile(_GIT + r"(?:push|commit|merge|rebase|reset|checkout|switch|restore|cherry-pick|revert"
                       r"|am|apply|clean|rm|mv|add)(?![\w-])"), "cambia el repositorio"),
    (re.compile(_GIT + r"stash(?!\s+(?:list|show)\b)"), "cambia el repositorio"),
    (re.compile(r"(?:^|[\s;&|()\"'`/])gh\s+(?:pr|issue|release|repo|workflow|run)\s+(?:create|edit|merge"
                r"|close|reopen|comment|review|ready|delete|run|rerun|cancel)\b"), "publica en GitHub"),
    (re.compile(r"scripts/issue-delivery\s.*?(?<![\w-])(?:publish-[\w-]+|checkpoint|express-merge"
                r"|acknowledge-blocker|implement-package|refactor-package|qa-session|qa-carry|qa-rebase)"
                r"(?![\w-])", re.S), "es del controlador"),
)


def first_user_texts(transcript: Path) -> list[str]:
    texts = []
    with transcript.open() as lines:
        for line in lines:
            if len(texts) == FIRST_MESSAGES:
                break
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if not isinstance(row, dict) or row.get("type") != "user":
                continue
            content = (row.get("message") or {}).get("content")
            # Tool results are user rows too, and may quote a QA prompt without being one.
            parts = [content] if isinstance(content, str) else [
                part.get("text") or "" for part in content or []
                if isinstance(part, dict) and part.get("type") == "text"]
            if any(parts):
                texts.append("\n".join(parts))
    return texts


def qa_run_root(transcript: Path) -> Path | None:
    """The run folder of this QA chat, or None when the chat is not a QA."""
    # A sub-agent keeps its own transcript in <session>/subagents/; the chat that launched it decides.
    if transcript.parent.name == "subagents":
        transcript = transcript.parent.parent.with_suffix(".jsonl")
    for text in first_user_texts(transcript):
        match = RUN_ROOT.search(text) if QA_MARKER in text else None
        if match:
            return Path(match.group(1)).resolve()
    return None


def violation(event: dict, root: Path) -> str | None:
    values = event.get("tool_input") or {}
    if event.get("tool_name") == "Bash":
        command = str(values.get("command") or "")
        return next((f"ese comando {reason}" for pattern, reason in FORBIDDEN if pattern.search(command)), None)
    raw = values.get("file_path") or values.get("notebook_path")
    if not raw:
        return None
    path = (Path(event.get("cwd") or ".") / raw).resolve()
    allowed = (root, Path(tempfile.gettempdir()).resolve(), Path("/tmp").resolve())
    if any(path == folder or folder in path.parents for folder in allowed):
        return None
    return f"{path} está fuera de la carpeta del run"


def main() -> None:
    try:
        event = json.load(sys.stdin)
        root = qa_run_root(Path(event["transcript_path"]))
        reason = violation(event, root) if root else None
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return  # Without a readable chat there is no evidence that this is a QA.
    if reason:
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse", "permissionDecision": "deny",
            "permissionDecisionReason": (
                f"Bloqueado en el chat de QA: {reason}. El QA sólo escribe scripts y evidencia en {root}. "
                "Si el producto falla, declara el caso FAIL o BLOCKED con su evidencia; el controlador "
                "lo repara y publica.")}}, ensure_ascii=False))


if __name__ == "__main__":
    main()
