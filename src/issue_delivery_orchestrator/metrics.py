"""Per-attempt measurements saved in the ignored run, not in product commits."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from . import waits
from .errors import OrchestrationError, RunBlocked
from .metrics_receipt import observations, timestamp
from .slicing import classify
from .stack import integration_ref
from .state import now, run_root
from .usage import token_totals
from .util import atomic_write_json, read_json, run

STATUSES = ("PASS", "FAIL", "BLOCKED", "NO_OP")


def metrics_root(state: dict[str, Any]) -> Path:
    return run_root(Path(state["worktree"]), state["runId"]) / "metrics"


def record_path(state: dict[str, Any], unit: str, attempt: int) -> Path:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}", unit) or attempt < 1:
        raise OrchestrationError("Use a safe unit ID and a positive attempt")
    return metrics_root(state) / f"{unit}.{attempt}.json"


def records(state: dict[str, Any]) -> list[dict[str, Any]]:
    return [read_json(path) for path in sorted(metrics_root(state).glob("*.json"))]


def _head(state: dict[str, Any]) -> str:
    worktree = Path(state["worktree"])
    if run(["git", "status", "--porcelain", "--untracked-files=no"], cwd=worktree).stdout.strip():
        raise RunBlocked("Record metrics at a clean tracked commit boundary")
    return run(["git", "rev-parse", "HEAD"], cwd=worktree).stdout.strip()


def line_delta(state: dict[str, Any], base: str, head: str) -> dict[str, Any]:
    worktree = Path(state["worktree"])
    # Resolve to commit IDs before passing ranges to git; no revision option injection.
    revisions = [run(["git", "rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}"],
                     cwd=worktree).stdout.strip() for ref in (base, head)]
    if run(["git", "merge-base", "--is-ancestor", *revisions], cwd=worktree, check=False).returncode:
        raise RunBlocked("Metrics end commit must descend from its start commit")
    output = run(["git", "diff", "--numstat", "-z", "--no-renames", *revisions, "--"],
                 cwd=worktree).stdout
    result = {kind: {"added": 0, "deleted": 0} for kind in ("product", "test", "excluded")}
    for row in output.split("\0"):
        if not row:
            continue
        added, deleted, path = row.split("\t", 2)
        if added == "-":
            continue
        bucket = result[classify(path)]
        bucket["added"] += int(added)
        bucket["deleted"] += int(deleted)
    return result


def start(state: dict[str, Any], unit: str, kind: str, attempt: int,
          model: str, effort: str) -> dict[str, Any]:
    if not state.get("observabilityVersion"):
        raise RunBlocked("Metrics are enabled only for new runs; do not retrofit active runs")
    path = record_path(state, unit, attempt)
    previous = read_json(path)
    if previous:
        return previous
    if kind not in {"ticket", "phase"}:
        raise OrchestrationError("Metric kind must be ticket or phase")
    if any(r["unit"] == unit and not r.get("finishedAt") for r in records(state)):
        raise RunBlocked("The previous attempt of this unit is still running")
    record = {"unit": unit, "kind": kind, "attempt": attempt, "startedAt": now(),
              "startCommit": _head(state), "model": model, "effort": effort,
              "usage": None, "status": "RUNNING"}
    atomic_write_json(path, record)
    return record


def finish(state: dict[str, Any], unit: str, attempt: int, status: str,
           receipt: Any = None) -> dict[str, Any]:
    path = record_path(state, unit, attempt)
    record = read_json(path)
    if not record:
        raise RunBlocked("Start this metric unit before finishing it")
    if record.get("finishedAt"):
        if record["status"] != status:
            raise RunBlocked("An attempt is immutable; use a new attempt for a repair")
        return record
    if status not in STATUSES:
        raise OrchestrationError("Invalid metric completion status")
    end = now()
    dirty = bool(run(["git", "status", "--porcelain", "--untracked-files=no"],
                     cwd=Path(state["worktree"])).stdout.strip())
    head = (_head(state) if status in {"PASS", "NO_OP"} else run(
        ["git", "rev-parse", "HEAD"], cwd=Path(state["worktree"])).stdout.strip())
    elapsed = (timestamp(end) - timestamp(record["startedAt"])).total_seconds()
    if elapsed < 0:
        raise OrchestrationError("Metrics clock moved backwards")
    record.update(observations(receipt, record["startedAt"], end))
    record["executionSeconds"] = (elapsed - sum(record["waitSeconds"].values())
                                  if record["waitSeconds"] is not None else None)
    record.update({"finishedAt": end, "endCommit": head, "wallSeconds": elapsed,
                   "lines": None if dirty else line_delta(state, record["startCommit"], head),
                   "uncommittedChanges": dirty, "status": status})
    atomic_write_json(path, record)
    return record


def attach_usage(state: dict[str, Any], unit: str, attempt: int,
                 usage: dict[str, Any], attribution: str) -> dict[str, Any]:
    path = record_path(state, unit, attempt)
    record = read_json(path)
    if not record or not record.get("finishedAt"):
        raise RunBlocked("Finish the metric unit before importing complete turn usage")
    if attribution not in {"dedicated", "shared"}:
        raise OrchestrationError("Usage attribution must be dedicated or shared")
    if attribution == "dedicated" and usage["availability"] == "reported":
        left, right = usage.get("firstEventAt"), usage.get("lastEventAt")
        if not left or not right or not (timestamp(record["startedAt"]) <= timestamp(left)
                <= timestamp(right) <= timestamp(record["finishedAt"])):
            raise RunBlocked("Session spans beyond this unit; import it as shared usage")
        for other in records(state):
            prior = other.get("usage") or {}
            if (other["unit"], other["attempt"]) != (unit, attempt) and (
                prior.get("attribution") == "dedicated" and
                set(prior.get("requests", {})) & set(usage["requests"])
            ):
                raise RunBlocked("These requests already belong to a different unit")
    sources = record.setdefault("usageSources", {})
    source = {**usage, "attribution": attribution}
    prior_requests = (sources.get(usage["sessionId"]) or {}).get("requests", {})
    if any(prior_requests[k] != v for k, v in usage["requests"].items() if k in prior_requests):
        raise OrchestrationError("Conflicting previously imported usage report")
    source["requests"] = {**prior_requests, **usage["requests"]}
    sources[usage["sessionId"]] = source
    requests = {key: value for s in sources.values() for key, value in s["requests"].items()}
    record["usage"] = {"requests": requests, "sessionId": ", ".join(sources),
                       "availability": "reported" if requests else "unavailable",
                       "incomplete": any(s["availability"] != "reported" or s.get("incomplete")
                                         for s in sources.values()),
                       "attribution": "shared" if any(s["attribution"] == "shared" for s in sources.values()) else "dedicated"}
    for field in ("provider", "model", "effort"):
        observed = sorted({str(_value(r, field)) for r in requests.values() if _value(r, field)})
        if observed:
            record[field] = ", ".join(observed)
    atomic_write_json(path, record)
    return record


def record_session(state: dict[str, Any], label: str, usage: dict[str, Any]) -> dict[str, Any]:
    """Keep a whole chat's usage in its own row instead of splitting it across tickets."""
    path = record_path(state, f"session-{label}", 1)
    previous = read_json(path) or {}
    prior = previous.get("usage", {}).get("requests", {}) if previous else {}
    if any(prior[k] != v for k, v in usage["requests"].items() if k in prior):
        raise OrchestrationError("Conflicting previously imported usage report")
    requests = {**prior, **usage["requests"]}
    times = {**(previous.get("usage") or {}).get("requestTimes", {}), **usage.get("requestTimes", {})}
    start, end = usage.get("firstEventAt"), usage.get("lastEventAt")
    record = {"unit": f"session-{label}", "kind": "session", "attempt": 1,
              "startedAt": start, "finishedAt": end, "status": "DONE" if requests else "N/D",
              "wallSeconds": ((timestamp(end) - timestamp(start)).total_seconds()
                              if start and end else None),
              "lines": None, "model": "N/D", "effort": "N/D",
              "usage": {"requests": requests, "requestTimes": times, "sessionId": usage["sessionId"],
                        "availability": "reported" if requests else "unavailable",
                        "incomplete": bool(usage.get("incomplete")) or not requests,
                        "attribution": "shared"}}
    for field in ("provider", "model", "effort"):
        observed = sorted({str(_value(r, field)) for r in requests.values() if _value(r, field)})
        if observed:
            record[field] = ", ".join(observed)
    atomic_write_json(path, record)
    return record


PROVIDERS = {"claude": "Claude", "codex": "Codex"}


def _value(request: dict[str, Any], field: str) -> Any:
    # Usage imported before Claude support came only from Codex.
    if field == "provider":
        return PROVIDERS.get(request.get("provider") or "codex", request.get("provider"))
    return request.get(field)


def _wait_cells(state: dict[str, Any], item: dict[str, Any]) -> list[str]:
    if item["kind"] == "session" or not item.get("startedAt") or not item.get("finishedAt"):
        return ["N/D"] * 4
    split = waits.breakdown(state, item["startedAt"], item["finishedAt"])
    human = str(split["humanWaitSeconds"])
    if not split["conversationCovered"]:
        human += " (sin chat)"
    return [human, str(split["infrastructureWaitSeconds"]),
            *("N/D" if split[key] is None else str(split[key])
              for key in ("checkSeconds", "executionSeconds"))]


def _phase_usage(item: dict[str, Any], sessions: list[dict[str, Any]]) -> dict[str, Any] | None:
    """What the imported chats spent while this phase was open, by the time of each request."""
    if item["kind"] != "phase" or not item.get("startedAt") or not item.get("finishedAt"):
        return None
    start, end = timestamp(item["startedAt"]), timestamp(item["finishedAt"])
    requests: dict[str, Any] = {}
    covered = False
    for session in sessions:
        usage = session["usage"]
        for key, at in (usage.get("requestTimes") or {}).items():
            covered = covered or timestamp(at) > end
            if start <= timestamp(at) <= end:
                requests[key] = usage["requests"][key]
    return {"requests": requests, "complete": covered} if requests else None


def report(state: dict[str, Any]) -> str:
    marker = f"Métricas de entrega — {state['runId']}"
    lines = [f"### {marker}", "", "Tokens reportados; N/D significa no disponible. "
             "Caché es parte de entrada. Los consumos compartidos no se reparten entre tickets. "
             "Una fase suma lo que gastaron los chats importados mientras estuvo abierta, incluidos sus "
             "tickets y workers; ya está contado en las filas de sesión.", "",
             "Espera humana cuenta los bloqueos y el tiempo entre el fin de un turno del chat principal "
             "y el siguiente mensaje; espera de infraestructura cuenta `wait-review`. Tests/lint es el "
             "tiempo de esos comandos en los chats importados y es parte de la ejecución. "
             "Sin chat importado que cubra la unidad, la ejecución queda N/D.", "",
             "| Unidad / intento | Tipo | Proveedor | Modelo / esfuerzo | Estado | Tiempo total (s) | "
             "Espera humana (s) | Espera infraestructura (s) | Tests/lint (s) | Ejecución (s) | "
             "Tokens entrada / salida / caché | Producto + / − | Tests + / − |",
             "| -- | -- | -- | -- | -- | -- | -- | -- | -- | -- | -- | -- | -- |"]
    unique: dict[str, Any] = {}
    all_records = records(state)
    sessions = [r for r in all_records if r["kind"] == "session" and r.get("usage")]
    details = []
    for item in all_records:
        usage = item.get("usage") or {}
        tokens = "N/D"
        if usage.get("availability") == "reported":
            for key, value in usage["requests"].items():
                if key in unique and unique[key] != value:
                    raise OrchestrationError("Conflicting token reports across units")
                unique[key] = value
            totals = token_totals(usage["requests"])
            tokens = f"{totals['inputTokens']} / {totals['outputTokens']} / {totals['cachedInputTokens']}"
            tokens += f" ({usage['attribution']})"
            if usage.get("incomplete"):
                tokens += " parcial: consumo faltante N/D"
        elif phase := _phase_usage(item, sessions):
            totals = token_totals(phase["requests"])
            tokens = f"{totals['inputTokens']} / {totals['outputTokens']} / {totals['cachedInputTokens']}"
            tokens += " (por hora)" + ("" if phase["complete"] else " parcial: el chat se importó antes del cierre")
            observed = {field: ", ".join(sorted({str(_value(r, field)) for r in phase["requests"].values()
                                                 if _value(r, field)})) or "N/D"
                        for field in ("provider", "model", "effort")}
            item = {**item, **observed}
        delta = item.get("lines") or {}
        cells = [f"{item['unit']} / {item['attempt']}", item["kind"], item.get("provider", "N/D"),
                 f"{item['model']} / {item['effort']}", item["status"],
                 str(round(item["wallSeconds"], 1)) if item.get("wallSeconds") is not None else "N/D",
                 *_wait_cells(state, item), tokens]
        cells += [f"{delta[k]['added']} / {delta[k]['deleted']}" if k in delta else "N/D"
                  for k in ("product", "test")]
        lines.append("| " + " | ".join(str(c).replace("|", "\\|").replace("\n", " ") for c in cells) + " |")
        if item.get("finishedAt") and item.get("startCommit"):
            details.append(f"{item['unit']} / {item['attempt']}: `{item['startCommit'][:12]}` → "
                         f"`{item['endCommit'][:12]}`; " + "; ".join(
                             f"{key}={item[key] if item[key] is not None else 'N/D'}"
                             for key in ("executionSeconds", "waitSeconds", "checks", "repairCycles", "findings")) +
                         f"; sesión={(item.get('usage') or {}).get('sessionId', 'N/D')}.")
    lines += ["", *details]
    if unique:
        totals = token_totals(unique)
        lines += ["", f"Total de solicitudes únicas observadas: {totals['totalTokens']} tokens. "
                  "No incluye consumo no disponible; no representa dinero facturado.", ""]
        groups: dict[tuple[str, str], dict[str, Any]] = {}
        for key, request in unique.items():
            group = (_value(request, "provider"), str(request.get("model") or "N/D"))
            groups.setdefault(group, {})[key] = request
        for (provider, model), requests in sorted(groups.items()):
            group = token_totals(requests)
            lines.append(f"- {provider} · {model}: {group['totalTokens']} tokens "
                         f"(entrada {group['inputTokens']}, salida {group['outputTokens']}, "
                         f"caché {group['cachedInputTokens']}).")
    head = run(["git", "rev-parse", "HEAD"], cwd=Path(state["worktree"])).stdout.strip()
    target = integration_ref(state)
    base = run(["git", "merge-base", head, target], cwd=Path(state["worktree"]), check=False)
    baseline = base.stdout.strip() if base.returncode == 0 else state["adoptedHead"]
    label = target if base.returncode == 0 else "adopción; target no disponible"
    final = line_delta(state, baseline, head)
    lines += ["", f"Delta final contra {label} (no suma de intentos): {final}.",
              "Las fases pueden contener tickets: no sumar sus tiempos o deltas como si fueran independientes."]
    return "\n".join(lines) + "\n"
