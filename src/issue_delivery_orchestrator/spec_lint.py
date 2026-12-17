"""Structural checks for a spec before it is published to Linear.

The risk catalog forces every spec to state, with repository evidence, whether each
recurring blocker category applies. Categories come from the blockers that most
often reached PR review: they are cheap to model in the spec and expensive to
discover one review round at a time.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .errors import RunBlocked

RISK_CATEGORIES = (
    "concurrency",
    "external-failure",
    "async-lifecycle",
    "edge-cases",
    "consumers-platforms",
    "roles-authorization",
)
RISK_CATALOG_HEADER = ("Risk category", "Applies", "Evidence", "Coverage")
TESTING_DECISIONS_HEADER = (
    "Risk owner",
    "Existing evidence",
    "Decision",
    "Lowest sufficient seam",
    "Unique signal",
    "Superseded test",
)
RULES_HEADER = ("Source", "Rule or decision", "How this spec complies", "Check")
CONSUMER_INVENTORY_HEADER = ("Changed concept", "Consumer", "Surface", "Handled by")
STATE_MODEL_HEADER = ("State", "Entered when", "User sees", "Allowed actions", "Exit")
_EMPTY = {"", "-", "—", "n/a", "na", "none", "ninguno", "tbd", "por confirmar"}
_UNCERTAIN = re.compile(r"(?i)\b(unknown|uncertain|incierto|desconocido)\b")
_EVIDENCE = re.compile(r"`[^`]+`|\b[\w.-]+/[\w./-]+|\b\w+\.(ts|tsx|js|py|sql|json)\b")
# A small lane trades ceremony for speed, so it is only open to specs with little risk to replay.
SMALL_LANE_MAX_QA_CASES = 4
# Express skips the interview, the Refactor phase and the separate QA chat, so it only takes
# one small ticket whose risks the main chat can verify on its own.
EXPRESS_MAX_QA_CASES = 4
EXPRESS_MAX_PRODUCT_LINES = 150
EXPRESS_EXCLUDED_RISKS = ("concurrency", "roles-authorization")
LANES = ("standard", "small", "express")
_LANE = re.compile(r"(?m)^Lane:[ \t]*(\S+)")
_TICKET_ID = re.compile(r"(?m)^Ticket ID:[ \t]*\S+")
_ESTIMATE = re.compile(r"(?m)^Estimated size:[ \t]*(.*)$")
_CELL_BOUNDARY = re.compile(r"(?<!\\)\|")


def spec_lane(markdown: str) -> str:
    match = _LANE.search(markdown)
    return match.group(1).lower() if match else "standard"


def approved_lane(state: dict[str, Any]) -> str:
    """Lane of the run's approved spec snapshot, so it survives resumes without extra state."""
    relative = (state.get("artifacts") or {}).get("spec")
    path = Path(state["worktree"]) / relative if relative else None
    return spec_lane(path.read_text()) if path and path.is_file() else "standard"


def lint_express_tickets(tickets: str) -> list[str]:
    count = len(_TICKET_ID.findall(tickets))
    if count != 1:
        return [f"Lane express allows exactly one ticket, got {count}; drop the Lane line"]
    match = _ESTIMATE.search(tickets)
    digits = re.match(r"\D*(\d+)", match.group(1)) if match else None
    if not digits:
        return ["Lane express needs a numeric `Estimated size` in its ticket"]
    if int(digits.group(1)) > EXPRESS_MAX_PRODUCT_LINES:
        return [f"Lane express allows at most {EXPRESS_MAX_PRODUCT_LINES} estimated product lines, "
                f"got {digits.group(1)}; drop the Lane line"]
    return []


def assert_express_tickets(spec: str, tickets: str) -> None:
    if spec_lane(spec) != "express":
        return
    errors = lint_express_tickets(tickets)
    if errors:
        raise RunBlocked("Tickets do not fit the express lane:\n- " + "\n- ".join(errors))


def _section(markdown: str, heading: str) -> str | None:
    level = len(heading) - len(heading.lstrip("#"))
    pattern = re.compile(
        rf"(?ms)^{re.escape(heading)}[ \t]*\n(.*?)(?=^#{{1,{level}}}[ \t]+\S|\Z)"
    )
    match = pattern.search(markdown)
    return match.group(1) if match else None


def _cells(line: str) -> tuple[str, ...]:
    """Split a table row like GitHub and Linear do: an escaped `\\|` is a pipe inside its cell."""
    inner = line.strip().removeprefix("|")
    if inner.endswith("|") and not inner.endswith("\\|"):
        inner = inner[:-1]
    return tuple(cell.strip().replace("\\|", "|") for cell in _CELL_BOUNDARY.split(inner))


def _table(section: str) -> tuple[tuple[str, ...], list[tuple[str, ...]]]:
    rows: list[tuple[str, ...]] = []
    for line in section.splitlines():
        if line.strip().startswith("|"):
            rows.append(_cells(line))
        elif rows:
            break
    if not rows:
        return (), []
    body = [row for row in rows[1:] if not all(set(cell) <= set("-: ") for cell in row)]
    return rows[0], body


def _require_table(
    markdown: str, heading: str, header: tuple[str, ...], errors: list[str]
) -> list[tuple[str, ...]]:
    section = _section(markdown, heading)
    if section is None:
        errors.append(f"Missing section `{heading}`")
        return []
    found, rows = _table(section)
    if found != header:
        errors.append(f"`{heading}` table header must be: | {' | '.join(header)} |")
        return []
    if not rows:
        errors.append(f"`{heading}` table has no rows")
    return rows


def _blank(value: str) -> bool:
    return value.strip().strip("`*_").lower() in _EMPTY


def lint_spec(markdown: str) -> list[str]:
    from .qa_script import lint_qa_script

    errors: list[str] = []
    for row in _require_table(markdown, "### Applicable rules and ADRs", RULES_HEADER, errors):
        if len(row) != len(RULES_HEADER) or not _EVIDENCE.search(row[0]) or _blank(row[3]):
            errors.append("Each rule or ADR row needs its source path in backticks and a Check: "
                          + " | ".join(row))
    _require_table(markdown, "## Testing Decisions", TESTING_DECISIONS_HEADER, errors)
    rows = _require_table(markdown, "## Risk Catalog", RISK_CATALOG_HEADER, errors)

    applies: dict[str, bool] = {}
    for row in rows:
        if len(row) != len(RISK_CATALOG_HEADER):
            errors.append(f"Risk Catalog row has {len(row)} cells: {' | '.join(row)}")
            continue
        category = row[0].strip("` ").lower()
        if category not in RISK_CATEGORIES:
            errors.append(f"Unknown risk category `{row[0]}`")
            continue
        answer = row[1].strip().lower()
        if answer not in {"yes", "no"}:
            errors.append(f"`{category}` Applies must be Yes or No, got `{row[1]}`")
            continue
        applies[category] = answer == "yes"
        if _blank(row[2]) or not _EVIDENCE.search(row[2]):
            errors.append(
                f"`{category}` needs repository evidence (path, symbol or command in backticks)"
            )
        if applies[category] and _blank(row[3]):
            errors.append(f"`{category}` applies, so Coverage must name its Testing Decisions row")

    missing = [category for category in RISK_CATEGORIES if category not in applies]
    if rows and missing:
        errors.append(f"Risk Catalog is missing categories: {', '.join(missing)}")

    if applies.get("consumers-platforms"):
        _require_table(
            markdown, "### Consumer inventory", CONSUMER_INVENTORY_HEADER, errors
        )
    if applies.get("external-failure") or applies.get("concurrency"):
        state_rows = _require_table(
            markdown, "### State model", STATE_MODEL_HEADER, errors
        )
        if applies.get("external-failure") and state_rows and not any(
            _UNCERTAIN.search(row[0]) for row in state_rows
        ):
            errors.append(
                "`### State model` must include an unknown/uncertain outcome state "
                "because external-failure applies"
            )
    errors += lint_qa_script(markdown)
    errors += _lint_lane(markdown, applies)
    prototype = re.search(r"(?m)^Prototype:[ \t]*(\S*)", markdown)
    if prototype and prototype.group(1) not in ("yes", "no"):
        errors.append(f"Unknown Prototype `{prototype.group(1)}`; use `yes` or `no`")
    return errors


def _lint_lane(markdown: str, applies: dict[str, bool]) -> list[str]:
    from .qa_script import qa_cases

    lane = spec_lane(markdown)
    if lane == "standard":
        return []
    if lane not in LANES:
        return [f"Unknown Lane `{lane}`; use `small`, `express` or omit the line"]
    excluded = EXPRESS_EXCLUDED_RISKS if lane == "express" else ("concurrency",)
    limit = EXPRESS_MAX_QA_CASES if lane == "express" else SMALL_LANE_MAX_QA_CASES
    errors = [f"Lane {lane} cannot apply {risk}; drop the Lane line"
              for risk in excluded if applies.get(risk)]
    cases = qa_cases(markdown) or []
    if len(cases) > limit:
        errors.append(f"Lane {lane} allows at most {limit} QA cases, got {len(cases)}")
    return errors


def assert_spec_publishable(markdown: str) -> None:
    errors = lint_spec(markdown)
    if errors:
        raise RunBlocked(
            "Spec is not publishable:\n- " + "\n- ".join(errors)
        )
