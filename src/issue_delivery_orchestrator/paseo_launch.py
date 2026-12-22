"""Start a Linear issue as a Paseo agent in a new worktree on a Paseo host, from the Grill or delivery."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from .cloud_launch import PLUGIN_ID, _json_output, needs_grill
from .errors import RunBlocked
from .qa_hosts import paseo_cli, paseo_model
from .util import run

DEFAULT_PROVIDER = "claude-dev5"
DEFAULT_MODEL = "opus"


def launch_message(readiness: dict[str, Any], *, grill: bool, base: str,
                   stack_parent: str | None, implement_model: str | None = None,
                   qa: dict[str, str] | None = None, setup: str | None = None) -> str:
    identifier = readiness["identifier"]
    flags = "--mode paseo " + (f"--stack-parent {stack_parent}" if stack_parent else f"--base {base}")
    if implement_model:
        flags += f" --implement-model {implement_model}"
    if qa and qa.get("model"):
        flags += f" --qa-model {qa['model']}" + (f" --qa-effort {qa['effort']}" if qa.get("effort") else "")
    orchestrator = (
        "Inicia el orquestador (Claude Code: "
        "`/issue-delivery-orchestrator-local:issue-delivery-orchestrator`; Codex: "
        f"`$issue-delivery-orchestrator`) para {identifier} con `--worktree` igual a la raíz de "
        f"este checkout y `{flags}`."
    )
    if grill:
        start = (
            "2. Haz el Grill de la issue con `issue-delivery-grill`, una pregunta a la vez y con tu "
            "recomendación en cada una. Cuando apruebe el spec, publícalo con "
            "`issue-delivery-spec-publisher`. Si el spec dice `Prototype: yes` o el usuario lo pide, "
            "haz el prototipo con `issue-delivery-prototype` antes de los tickets, salvo que lo salte. "
            "Arma los tickets con `issue-delivery-ticket-publisher` y publícalos cuando los apruebe.\n"
            f"3. Con spec y tickets publicados y aprobados, {orchestrator[0].lower()}{orchestrator[1:]} "
            "Da por aprobados ese spec y esos tickets y no repitas el Grill.\n"
        )
    else:
        tickets = ", ".join(readiness["ticketIds"])
        start = (
            f"2. {orchestrator}\n"
            f"3. El usuario ya aprobó el spec {readiness['specId']} y los tickets {tickets}, "
            "publicados en Linear. Reconcilia esos bloques con el repositorio; si no hay "
            "diferencias, registra la aprobación vigente y continúa a Implement sin repetir el "
            "Grill. Si la reconciliación cambia el alcance, pide aprobación antes de seguir.\n"
        )
    return (
        f"Entrega {identifier} ({readiness['title']}) con Issue Delivery Orchestrator en este "
        f"agente de Paseo, sobre la rama {readiness['branch']}.\n\n"
        f"1. Si las skills del plugin `{PLUGIN_ID}` no aparecen en esta sesión, detente y dilo: "
        "no las sustituyas leyendo archivos a mano."
        + (f" Antes de seguir, prepara este worktree con `{setup}` y detente si falla." if setup else "")
        + "\n"
        f"{start}"
        "4. Usa el reviewer que decida el motor: en un host sin pantalla es "
        "`issue-delivery-playwright-review`, con `mobile-web-reviewer` para las historias de "
        "teléfono. El QA corre en otro agente de Paseo del mismo workspace: créalo con "
        "`qa-session`, que usa el provider `claude-dev5` salvo que pases `--agent`. Espéralo con "
        "`qa-wait` en segundo plano y, si se detiene, "
        "retómalo con `qa-resume` o `qa-session --replace`. No abras el QA de otra forma.\n"
        "5. Pausa sólo ante tickets HITL, decisiones de tamaño o bloqueos reales; explica la "
        "acción mínima que necesitas. LocalReviewer es opcional: no lo ejecutes ni pidas permiso "
        "para correrlo.\n"
    )


def build_paseo_launch(readiness: dict[str, Any], repository: Path, *, host: str, remote_repository: str,
                       base: str, stack_parent: str | None, provider: str, model: str | None,
                       effort: str | None = None, setup: str | None = None,
                       implement_model: str | None = None,
                       qa_model: str | None = None, qa_effort: str | None = None) -> dict[str, Any]:
    if not host or not remote_repository:
        raise RunBlocked("Set ISSUE_DELIVERY_PASEO_HOST and ISSUE_DELIVERY_PASEO_REPO, or pass "
                         "--paseo-host and --paseo-repo")
    if qa_effort and not qa_model:
        raise RunBlocked("--qa-effort requires --qa-model")
    grill = needs_grill(readiness)
    branch = readiness["branch"]
    if run(["git", "ls-remote", "--exit-code", "--heads", "origin", branch], cwd=repository,
           check=False).returncode == 0:
        raise RunBlocked(f"{readiness['identifier']} branch {branch} already exists on origin; "
                         "continue its Paseo agent instead of launching again")
    cli = paseo_cli()
    model_id, thinking = paseo_model(cli, provider, model or DEFAULT_MODEL, effort, host=host)
    qa = {"model": qa_model or "", "effort": qa_effort or ""}
    message = launch_message(readiness, grill=grill, base=base, stack_parent=stack_parent,
                             implement_model=implement_model, qa=qa, setup=setup)
    title = f"[{readiness['identifier']}] {readiness['title']}"[:80]
    workspace_base = stack_parent or base
    arguments = [cli, "run", "--host", host, "--no-wait", "--json", "--title", title,
                 "--provider", provider, "--model", model_id, "--mode", "bypassPermissions",
                 "--new-workspace", "worktree", "--worktree-mode", "branch-off",
                 "--new-branch", branch, "--base", f"origin/{workspace_base}",
                 "--cwd", remote_repository]
    if thinking:
        arguments += ["--thinking", thinking]
    return {"arguments": arguments, "message": message, "host": host, "provider": provider,
            "model": model_id, "effort": thinking, "title": title,
            "startsAt": "grill" if grill else "implement",
            "workspaceBase": f"origin/{workspace_base}", "qa": qa}


def create_paseo_agent(launch: dict[str, Any]) -> dict[str, Any]:
    created = _json_output(run([*launch["arguments"], launch["message"]]).stdout)
    if not created.get("agentId"):
        raise RunBlocked("Paseo did not return the new agent; check the host before launching again")
    return created
