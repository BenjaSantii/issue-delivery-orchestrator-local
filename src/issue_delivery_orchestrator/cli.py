from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Any

from .cloud_launch import (
    build_launch,
    conductor_cli,
    conductor_project_id,
    RESUME_AGENT,
    RESUME_MODEL,
    create_delivery_session,
    create_resume_session,
    create_workspace,
    active_workspaces,
    find_issue_workspace,
    recover_message,
    recovery_plan,
    resume_message,
    working_sessions,
    delivery_readiness,
    drop_merged_blockers,
    first_session_id,
    launch_section_name,
    move_to_section,
    stack_parent_for,
    wait_for_bootstrap,
    workspace_id_from,
)
from .config import DEFAULT_CONFIG_HOME, Settings, settings
from .credentials import CredentialProvider
from .errors import IdentityMismatch, OrchestrationError, RunBlocked
from .evidence import prepare_evidence, publish_evidence, repair_github_evidence
from .git_workspace import GitWorkspace
from .run_evidence import ui_manifest, validation_dir
from .github import GitHubClient
from .spec_lint import approved_lane, assert_express_tickets, assert_spec_publishable
from .slicing import assert_size_accepted, record_decision, record_estimate, size_check
from .stack import (
    link_stack,
    pr_target,
    require_parent_pr,
    restack,
    slice_extract,
    stack_cut,
)
from .pr_quality import (
    assert_validation_current,
    publish_validation,
    record_pre_review,
)
from .qa_script import (
    approved_qa_cases,
    qa_comment_body,
    qa_github_comment_body,
    qa_comment_marker,
    validate_qa_results,
)
from .linear import (
    LinearClient,
    extract_marker_block,
    linear_markdown_equivalent,
    normalize_issue_identifier,
    normalize_linear_markdown,
    upsert_marker_block,
)
from .review import (
    acknowledge_processed_blocker,
    assert_review_converged,
    express_merge,
    publish_skip_summary,
    wait_for_quiet_review,
)
from .runtime import (
    cleanup_runtimes,
    initialize_runtime,
    launch_browser,
    register_owned_process,
    stop_owned_processes,
)
from .state import (
    DEVELOPMENT_MODES,
    MODE_REVIEWERS,
    PHASES,
    REVIEW_METHODS,
    block_run,
    complete_phase,
    create_state,
    find_runs,
    new_run_id,
    resumable_run,
    review_method,
    resume_run,
    run_mode,
    mode_allows_reviewer,
    run_root,
    save_state,
    select_review_method,
    now,
)
from .util import ensure_within, read_json, run
from . import implement_worker, observability_cli, project_checks, runtime_recipe, waits
from .superset_launch import (
    DEFAULT_AGENT as SUPERSET_DEFAULT_AGENT,
    build_superset_launch,
    create_superset_workspace,
    accept_folder_trust,
    existing_issue_workspace,
    launched_terminal,
    superset_agent_id,
    superset_cli,
    superset_host,
    superset_project_id,
)
from .paseo_launch import (
    DEFAULT_PROVIDER as PASEO_DEFAULT_PROVIDER,
    build_paseo_launch,
    create_paseo_agent,
)
from .t3_launch import (
    DEFAULT_PROVIDER as T3_DEFAULT_PROVIDER,
    build_t3_launch,
    create_t3_thread,
    needs_grill,
)


def parser() -> argparse.ArgumentParser:
    configuration = settings()
    result = argparse.ArgumentParser(
        description="Portable, resumable issue delivery orchestrator"
    )
    result.add_argument("issue", help="Linear issue ID or URL")
    result.add_argument(
        "--base",
        default=configuration.default_base_branch,
        help="Base branch for a new issue branch",
    )
    result.add_argument("--new-run", action="store_true", help="Create a distinct run")
    result.add_argument("--run-id", help="Select an existing run explicitly")
    result.add_argument(
        "--mode",
        choices=DEVELOPMENT_MODES,
        help="Development workspace mode for a new run",
    )
    result.add_argument(
        "--stack-parent",
        metavar="BRANCH",
        help="Start a new run as a stack child on top of this slice branch",
    )
    result.add_argument("--implement-model", help="Model for the fresh worker of each ticket")
    result.add_argument("--qa-model", help="Conductor model for this run's fresh QA chat")
    result.add_argument("--qa-effort", help="Effort for --qa-model; defaults to the agent's")
    result.add_argument("--qa-agent", help="Superset agent for this run's QA chat (preset, UUID or label)")
    result.add_argument(
        "--reviewer",
        choices=REVIEW_METHODS,
        help="Override the UI reviewer of a new run when its mode allows it, "
        "e.g. playwright for superset",
    )
    result.add_argument(
        "--worktree",
        type=Path,
        help="Existing checkout or worktree to adopt for this run",
    )
    actions = result.add_subparsers(dest="action")

    actions.add_parser(
        "read-linear-issue",
        help="Read the live Linear issue and all comments with the personal API key",
    )
    actions.add_parser("status")
    cloud = actions.add_parser(
        "cloud-launch",
        help="Check that the issue has approved spec/tickets and start it in Conductor Cloud",
    )
    cloud.add_argument(
        "--toolbox-profile",
        default=os.environ.get("ISSUE_DELIVERY_TOOLBOX_PROFILE", ""),
        help="software-skills profile the cloud workspace installs",
    )
    cloud.add_argument("--agent", default="claude", choices=("claude", "codex"))
    cloud.add_argument("--model", help="Model for the Conductor sessions (default per agent)")
    cloud.add_argument("--conductor-project", help="Conductor project ID")
    grill_lane = cloud.add_mutually_exclusive_group()
    grill_lane.add_argument(
        "--express",
        action="store_true",
        help="Without approved spec and tickets, run the express Grill in the Conductor chat",
    )
    grill_lane.add_argument(
        "--grill",
        action="store_true",
        help="Without approved spec and tickets, run the normal Grill in the Conductor chat",
    )
    cloud.add_argument(
        "--confirm",
        action="store_true",
        help="Create the workspace; without it the command only prints the plan",
    )
    superset_parser = actions.add_parser(
        "superset-launch",
        help="Check that the issue has approved spec/tickets and start it on a Superset host",
    )
    superset_parser.add_argument(
        "--host",
        default=os.environ.get("ISSUE_DELIVERY_SUPERSET_HOST", ""),
        help="Superset host (machine ID or name) that runs the delivery",
    )
    superset_parser.add_argument(
        "--agent",
        default=os.environ.get("ISSUE_DELIVERY_SUPERSET_AGENT", SUPERSET_DEFAULT_AGENT),
        help="Agent preset or HostAgentConfig UUID on that host",
    )
    superset_parser.add_argument(
        "--model",
        default=os.environ.get("ISSUE_DELIVERY_SUPERSET_MODEL", ""),
        help="Model for the delivery agent (default opus)",
    )
    superset_parser.add_argument(
        "--effort",
        default=os.environ.get("ISSUE_DELIVERY_SUPERSET_EFFORT", ""),
        help="Reasoning effort for the delivery agent",
    )
    superset_parser.add_argument("--superset-project", help="Superset project ID")
    superset_parser.add_argument(
        "--confirm",
        action="store_true",
        help="Create the workspace and start the agent; without it the command only prints the plan",
    )
    t3_parser = actions.add_parser(
        "t3-launch",
        help="Start the issue in a T3 Code thread on this host: the Grill when spec or tickets are "
        "missing, delivery when both are approved",
    )
    t3_parser.add_argument(
        "--provider",
        default=os.environ.get("ISSUE_DELIVERY_T3_PROVIDER", T3_DEFAULT_PROVIDER),
        help="T3 provider instance for the thread, such as claudeAgent or claude-dev4",
    )
    t3_parser.add_argument(
        "--model",
        default=os.environ.get("ISSUE_DELIVERY_T3_MODEL", ""),
        help="Model for the thread (default opus); aliases become T3 slugs",
    )
    t3_parser.add_argument(
        "--confirm",
        action="store_true",
        help="Create the thread; without it the command only prints the plan",
    )
    paseo_parser = actions.add_parser(
        "paseo-launch",
        help="Start the issue as a Paseo agent in a new worktree on a Paseo host: the Grill when "
        "spec or tickets are missing, delivery when both are approved",
    )
    paseo_parser.add_argument("--paseo-host", default="",
                              help="Paseo daemon endpoint, such as ssh://root@host "
                              "(ISSUE_DELIVERY_PASEO_HOST)")
    paseo_parser.add_argument("--paseo-repo", default="",
                              help="Repository checkout on the Paseo host that the new worktree "
                              "branches from (ISSUE_DELIVERY_PASEO_REPO)")
    paseo_parser.add_argument("--provider", default="",
                              help="Paseo provider for the agent (ISSUE_DELIVERY_PASEO_PROVIDER, "
                              "default claude-dev5)")
    paseo_parser.add_argument("--model", default="",
                              help="Model for the agent (ISSUE_DELIVERY_PASEO_MODEL, default opus)")
    paseo_parser.add_argument("--effort", default="",
                              help="Thinking option for the agent (ISSUE_DELIVERY_PASEO_EFFORT)")
    paseo_parser.add_argument("--setup", default="",
                              help="Command the agent runs first to prepare the new worktree "
                              "(ISSUE_DELIVERY_PASEO_SETUP)")
    paseo_parser.add_argument(
        "--confirm",
        action="store_true",
        help="Create the agent; without it the command only prints the plan",
    )
    proto_serve = actions.add_parser(
        "prototype-serve",
        help="Serve the issue's HTML prototype as a Paseo service and print the URL to open",
    )
    proto_serve.add_argument("--dir", type=Path, help="Prototype directory (default: the issue's)")
    proto_publish = actions.add_parser(
        "prototype-publish",
        help="Record the user's approval and anchor the prototype and its screenshots in Linear",
    )
    proto_publish.add_argument("--dir", type=Path, help="Prototype directory (default: the issue's)")
    proto_publish.add_argument("--approval", required=True, help="The user's approval, in their words")
    recover = actions.add_parser(
        "cloud-recover",
        help="Wake the implementation chats a usage limit stopped (issue ID, or `all`)",
    )
    recover.add_argument(
        "--confirm",
        action="store_true",
        help="Send the messages; without it the command only prints the plan",
    )
    resume_cloud = actions.add_parser(
        "cloud-resume",
        help="Start a fresh session in the issue's Conductor workspace that resumes its run",
    )
    resume_cloud.add_argument("--workspace", help="Conductor workspace ID")
    resume_cloud.add_argument("--agent", default=RESUME_AGENT, choices=("claude", "codex"))
    resume_cloud.add_argument("--model", default=RESUME_MODEL)
    resume_cloud.add_argument(
        "--confirm",
        action="store_true",
        help="Create the session; without it the command only prints the plan",
    )
    cloud.add_argument(
        "--workspace",
        help="Resume a launch: wait for this workspace's bootstrap and start delivery",
    )
    cloud.add_argument(
        "--wait-minutes",
        type=float,
        default=25,
        help="How long to wait for the bootstrap session before giving up",
    )

    reviewer = actions.add_parser(
        "reviewer-select",
        help="Legacy runs only; new runs fix the reviewer through --mode",
    )
    reviewer.add_argument("--method", required=True, choices=REVIEW_METHODS)

    checkpoint = actions.add_parser("checkpoint")
    checkpoint.add_argument("--phase", required=True, choices=PHASES)
    checkpoint.add_argument("--artifact", action="append", default=[], metavar="KEY=PATH")
    checkpoint.add_argument("--metrics-receipt", type=Path)
    observability_cli.configure(actions)

    blocked = actions.add_parser("block")
    blocked.add_argument("--reason", required=True)
    blocked.add_argument("--decision", action="store_true")

    resume = actions.add_parser("resume")
    resume.add_argument("--phase", choices=PHASES)

    runtime = actions.add_parser("runtime-init")
    runtime.add_argument("--fresh", action="store_true")

    recipe = actions.add_parser(
        "runtime-recipe",
        help="Register the run's start-up recipe for its Local Runtime services",
    )
    recipe.add_argument("--file", type=Path, required=True)
    actions.add_parser(
        "runtime-restore",
        help="Bring the recorded runtime services back after a VM restart or a lost binding",
    )

    process = actions.add_parser("register-process")
    process.add_argument("--pid", type=int, required=True)
    process.add_argument("--kind", required=True)
    process.add_argument("--command", default="")

    browser = actions.add_parser("launch-browser")
    browser.add_argument("--url", required=True)

    actions.add_parser("stop-processes")

    pre_review = actions.add_parser("record-pre-review")
    pre_review.add_argument("--receipt", type=Path, required=True)

    ensure_pr = actions.add_parser("ensure-pr")
    ensure_pr.add_argument("--body-file", type=Path, required=True)
    ensure_pr.add_argument("--title")

    linear_block = actions.add_parser("publish-linear-block")
    linear_block.add_argument("--block", required=True, choices=("spec", "tickets"))
    linear_block.add_argument("--body-file", type=Path, required=True)

    qa = actions.add_parser(
        "publish-qa-results",
        help="Validate QA results against the approved QA Script and publish them",
    )
    qa.add_argument("--results", type=Path, required=True)

    publish_run_parser = actions.add_parser(
        "publish-run",
        help="Publish the run's validation folder: UI evidence, QA results and PR validation",
    )
    publish_run_parser.add_argument("--runtime")

    evidence = actions.add_parser("publish-evidence")
    evidence.add_argument("--manifest", type=Path, required=True)

    prepare = actions.add_parser("prepare-evidence")
    prepare.add_argument("--manifest", type=Path, required=True)

    actions.add_parser("repair-evidence-links")

    review = actions.add_parser("wait-review")
    review.add_argument("--quiet-seconds", type=int, default=configuration.quiet_seconds)
    review.add_argument("--max-seconds", type=int, default=configuration.maximum_wait_seconds)
    review.add_argument("--poll-seconds", type=int, default=configuration.poll_seconds)

    acknowledgement = actions.add_parser("acknowledge-blocker")
    acknowledgement.add_argument("--comment-id", type=int, required=True)
    acknowledgement.add_argument("--decision", choices=("FIX", "SKIP"), required=True)

    worker = actions.add_parser(
        "implement-package",
        help="Write the context package for a fresh worker that implements or repairs one ticket",
    )
    worker.add_argument("--ticket", help="Approved ticket; omit only for a review or CI repair")
    worker.add_argument("--finding", type=Path, help="Run file with the finding to repair")
    worker.add_argument("--model", help="Worker model for this call; defaults to the run's")
    refactor = actions.add_parser(
        "refactor-package",
        help="Write the context package for a fresh worker that runs the Refactor review",
    )
    refactor.add_argument("--model", help="Worker model for this call; defaults to the run's")

    estimate = actions.add_parser("size-estimate")
    estimate.add_argument("--lines", type=int, required=True)

    actions.add_parser("size-check")

    size_decision = actions.add_parser("size-decision")
    size_decision.add_argument("--decision", choices=("single-pr", "split"), required=True)
    size_decision.add_argument("--reason", required=True)

    link = actions.add_parser("stack-link")
    link.add_argument("--parent-branch", required=True)
    link.add_argument("--tip")

    cut = actions.add_parser("stack-cut")
    cut.add_argument("--sha", required=True)
    cut.add_argument("--branch", required=True)

    extract = actions.add_parser("slice-extract")
    extract.add_argument("--commit", action="append", required=True, dest="commits")
    extract.add_argument("--branch", required=True)

    actions.add_parser("restack")

    sub_issue = actions.add_parser("create-sub-issue")
    sub_issue.add_argument("--title", required=True)
    sub_issue.add_argument("--body-file", type=Path, required=True)
    sub_issue.add_argument(
        "--assignee",
        help="Linear user ID, me, or none; otherwise use the profile's app-specific default",
    )
    sub_issue.add_argument(
        "--relation",
        choices=("none", "blocks-current", "blocked-by-current"),
        default="none",
        help="blocks-current for a lower stack slice; blocked-by-current for a higher one",
    )

    validation = actions.add_parser("publish-validation")
    validation.add_argument("--receipt", type=Path, required=True)

    skip_summary = actions.add_parser("publish-skip-summary")
    skip_summary.add_argument("--input", type=Path, required=True)

    actions.add_parser("review-gate")
    actions.add_parser(
        "express-merge",
        help="Squash-merge an express PR once every gate passes",
    )

    actions.add_parser(
        "project-checks",
        help="Run the profile's project checks against the run's diff",
    )
    accept_check = actions.add_parser(
        "accept-check",
        help="Record an exception, with its reason, for a project check finding that allows one",
    )
    accept_check.add_argument("--check", required=True)
    accept_check.add_argument("--id", required=True, dest="finding_id")
    accept_check.add_argument("--reason", required=True)

    cleanup = actions.add_parser("cleanup")
    cleanup.add_argument("--force", action="store_true")
    return result


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    if raw_argv == ["config"]:
        print(json.dumps(settings().public_dict(), indent=2, sort_keys=True))
        return 0
    args = parser().parse_args(raw_argv)
    try:
        payload = dispatch(args)
    except (IdentityMismatch, RunBlocked, OrchestrationError) as error:
        print(f"BLOCKED: {error}", file=sys.stderr)
        return 2
    print(json.dumps(payload, indent=2, sort_keys=True))
    return 0


def dispatch(args: argparse.Namespace) -> dict[str, Any]:
    if args.action == "read-linear-issue":
        return read_linear_issue(args.issue)
    if args.action == "cloud-launch":
        return cloud_launch(args)
    if args.action == "superset-launch":
        return superset_launch(args)
    if args.action == "t3-launch":
        return t3_launch(args)
    if args.action == "paseo-launch":
        return paseo_launch(args)
    if args.action in ("prototype-serve", "prototype-publish"):
        return prototype_action(args)
    if args.action == "cloud-resume":
        return cloud_resume(args)
    if args.action == "cloud-recover":
        return cloud_recover(args)

    configuration = settings()
    repository = _repository(args.worktree, configuration.repository)
    worktrees = Path(
        os.environ.get(
            "ISSUE_DELIVERY_WORKTREES",
            str(DEFAULT_CONFIG_HOME / "worktrees"),
        )
    ).expanduser().resolve()
    workspace = GitWorkspace(repository)
    registered_worktrees = workspace.paths()
    if args.action is None:
        return bootstrap(
            args,
            repository,
            worktrees,
            workspace,
            registered_worktrees,
        )

    try:
        state = _select_state(
            args.issue,
            worktrees,
            args.run_id,
            registered_worktrees,
        )
    except RunBlocked:
        if args.action != "publish-linear-block" or args.run_id:
            raise
        return publish_linear_block(None, args.block, args.body_file, issue_identifier=args.issue)
    if args.action == "status":
        return _public_state(state)
    if args.action in observability_cli.ACTIONS:
        return observability_cli.dispatch(state, args, _verified_linear, configuration)
    if args.action == "reviewer-select":
        selection = select_review_method(state, args.method)
        return {"reviewer": selection, "state": _public_state(state)}
    if args.action == "checkpoint":
        artifacts = _parse_artifacts(args.artifact, Path(state["worktree"]))
        if args.phase == "grill" and artifacts.get("spec") and artifacts.get("tickets"):
            worktree = Path(state["worktree"])
            assert_express_tickets((worktree / artifacts["spec"]).read_text(),
                                   (worktree / artifacts["tickets"]).read_text())
        if args.phase == "manual-revision":
            manifest = artifacts.get("ui-manifest")
            if manifest:
                prepare_evidence(
                    state,
                    Path(state["worktree"]) / manifest,
                )
            elif _qa_has_ui_cases(state):
                raise RunBlocked(
                    "Manual revision requires the ui-manifest artifact"
                )
            _require_published_qa(state, artifacts.get("qa-results"))
        if args.phase in {"pr-creation", "review-convergence"}:
            assert_validation_current(state)
        if args.phase == "review-convergence":
            assert_review_converged(state)
        checks = project_checks.assert_project_checks(state, args.phase)
        measurement = state.get("phaseMeasurement")
        complete_phase(state, args.phase, artifacts)
        metric = observability_cli.phase_completed(
            state, args.phase, measurement, args.metrics_receipt, _verified_linear, configuration)
        stopped: list[int] = []
        if state["status"] == "completed_preserved":
            stopped = stop_owned_processes(state)
        return {
            "state": _public_state(state),
            "stoppedPids": stopped,
            "metrics": metric,
            "projectChecks": checks,
        }
    if args.action == "project-checks":
        return project_checks.evaluate(state)
    if args.action == "accept-check":
        return project_checks.accept(state, args.check, args.finding_id, args.reason)
    if args.action == "block":
        stopped = stop_owned_processes(state)
        block_run(state, args.reason, args.decision)
        return {"state": _public_state(state), "stoppedPids": stopped}
    if args.action == "resume":
        if args.phase:
            state["currentPhase"] = args.phase
        elif state.get("currentPhase") is None:
            state["currentPhase"] = "review-convergence"
        resume_run(state)
        return _public_state(state)
    if args.action == "runtime-init":
        return initialize_runtime(state, fresh=args.fresh)
    if args.action == "runtime-recipe":
        return runtime_recipe.register_recipe(state, args.file)
    if args.action == "runtime-restore":
        return runtime_recipe.restore(state)
    if args.action == "register-process":
        register_owned_process(
            state,
            args.pid,
            kind=args.kind,
            command=args.command,
        )
        return _public_state(state)
    if args.action == "launch-browser":
        if review_method(state) == "playwright":
            raise RunBlocked(
                "Dedicated Chrome is disabled for the playwright reviewer; "
                "verify the UI with issue-delivery-playwright-review"
            )
        if review_method(state) != "cua-driver":
            raise RunBlocked(
                "Dedicated Chrome is disabled in codex mode; "
                "resume manual revision in the Codex app with Browser available"
            )
        return launch_browser(state, args.url)
    if args.action == "stop-processes":
        return {"stoppedPids": stop_owned_processes(state), "state": _public_state(state)}
    if args.action == "implement-package":
        return implement_worker.package(state, args.ticket, finding=args.finding, model=args.model)
    if args.action == "refactor-package":
        return implement_worker.refactor_package(state, model=args.model)
    if args.action == "size-estimate":
        return {"size": record_estimate(state, args.lines)}
    if args.action == "size-check":
        return size_check(state)
    if args.action == "size-decision":
        return record_decision(state, args.decision, args.reason)
    if args.action == "stack-link":
        return {"stack": link_stack(state, args.parent_branch, parent_tip=args.tip)}
    if args.action == "stack-cut":
        return {"cut": stack_cut(state, args.sha, args.branch)}
    if args.action == "slice-extract":
        return {"extraction": slice_extract(state, args.commits, args.branch)}
    if args.action == "restack":
        github = GitHubClient(Path(state["worktree"]))
        github.verify_identity()
        return restack(state, github)
    if args.action == "create-sub-issue":
        return create_sub_issue(state, args.title, args.body_file, args.relation, args.assignee)
    if args.action == "record-pre-review":
        return {"preReview": record_pre_review(state, args.receipt)}
    if args.action == "publish-validation":
        github = GitHubClient(Path(state["worktree"]))
        github.verify_identity()
        return {"validationBlock": publish_validation(state, args.receipt, github)}
    if args.action == "ensure-pr":
        return ensure_pull_request(state, args.body_file, args.title)
    if args.action == "publish-linear-block":
        return publish_linear_block(state, args.block, args.body_file)
    if args.action == "publish-qa-results":
        return publish_qa_results(state, args.results)
    if args.action == "publish-run":
        return publish_run(state, args.runtime)
    if args.action == "publish-evidence":
        linear, _ = _verified_linear()
        github = GitHubClient(Path(state["worktree"]))
        github.verify_identity()
        return publish_evidence(
            state,
            _resolve_in_worktree(args.manifest, Path(state["worktree"])),
            linear=linear,
            github=github if state.get("pr") else None,
            comments_enabled=configuration.linear_comments_enabled,
        )
    if args.action == "prepare-evidence":
        return prepare_evidence(
            state,
            _resolve_in_worktree(args.manifest, Path(state["worktree"])),
        )
    if args.action == "repair-evidence-links":
        github = GitHubClient(Path(state["worktree"]))
        github.verify_identity()
        return repair_github_evidence(state, github=github)
    if args.action == "wait-review":
        if not state.get("pr"):
            raise RunBlocked("Cannot wait for review before a PR has been recorded")
        if not 0 < args.quiet_seconds <= args.max_seconds:
            raise OrchestrationError("quiet-seconds must be positive and no greater than max-seconds")
        started = now()
        try:
            return wait_for_quiet_review(
                state,
                quiet_seconds=args.quiet_seconds,
                max_seconds=args.max_seconds,
                poll_seconds=args.poll_seconds,
            )
        finally:
            waits.record(state, "infrastructure", "wait-review", started, now())
            save_state(state)
    if args.action == "acknowledge-blocker":
        if not state.get("pr"):
            raise RunBlocked("Cannot acknowledge a blocker before a PR has been recorded")
        return acknowledge_processed_blocker(
            state,
            comment_id=args.comment_id,
            decision=args.decision,
        )
    if args.action == "publish-skip-summary":
        return publish_skip_summary(
            state,
            input_path=_resolve_in_worktree(args.input, Path(state["worktree"])),
        )
    if args.action == "review-gate":
        return assert_review_converged(state)
    if args.action == "express-merge":
        return express_merge(state)
    if args.action == "cleanup":
        return final_cleanup(state, force=args.force)
    raise OrchestrationError(f"Unknown action: {args.action}")


def read_linear_issue(identifier_or_url: str) -> dict[str, Any]:
    linear, credential_source = _verified_linear()
    issue = linear.issue(identifier_or_url)
    comments = linear.issue_comments(issue.id)
    return {
        "credentialSource": credential_source,
        "issue": asdict(issue),
        "comments": [asdict(comment) for comment in comments],
    }


def cloud_recover(args: argparse.Namespace) -> dict[str, Any]:
    # A usage limit stops the implementation chat and its QA together, so neither can wake the
    # other; this runs from outside, on the user's machine.
    if os.environ.get("CONDUCTOR_IS_LOCAL", "").strip() == "0":
        raise RunBlocked("cloud-recover runs from your machine, not inside a cloud workspace")
    cli = conductor_cli()
    identifier = None if args.issue.strip().lower() == "all" else normalize_issue_identifier(args.issue)
    plan = recovery_plan(cli, active_workspaces(cli, identifier))
    sent = 0
    for item in plan:
        if args.confirm and item["wake"]:
            run([cli, "message", "create", "--session", str(item["wake"]["id"]), "--message-file", "-"],
                input_text=recover_message())
            item["sent"] = True
            sent += 1
    return {"plan": plan, "message": recover_message(), "sent": sent, "confirmed": args.confirm}


def cloud_resume(args: argparse.Namespace) -> dict[str, Any]:
    if os.environ.get("CONDUCTOR_IS_LOCAL", "").strip() == "0":
        raise RunBlocked("cloud-resume runs from your machine, not inside a cloud workspace")
    identifier = normalize_issue_identifier(args.issue)
    cli = conductor_cli()
    workspace_id = args.workspace or find_issue_workspace(cli, identifier)["id"]
    busy = working_sessions(cli, workspace_id)
    if busy:
        names = ", ".join(f"{item['name']} ({item['id']})" for item in busy)
        raise RunBlocked(
            f"Workspace {workspace_id} still has working sessions: {names}. Cancel them with "
            "conductor session cancel before resuming, so two agents do not share the worktree."
        )
    message = resume_message(identifier)
    plan = {
        "workspaceId": workspace_id,
        "agent": args.agent,
        "model": args.model,
        "message": message,
        "created": False,
    }
    if not args.confirm:
        return plan
    session = create_resume_session(
        cli, workspace_id, message, agent=args.agent, model=args.model
    )
    return {**plan, "created": True, "session": session}


def superset_launch(args: argparse.Namespace) -> dict[str, Any]:
    configuration = settings()
    repository = _repository(configuration.repository, None)
    linear, credential_source = _verified_linear()
    readiness = delivery_readiness(linear, args.issue, configuration.linear_marker_prefix)
    if readiness["problems"]:
        raise RunBlocked("; ".join(readiness["problems"]))
    if not args.stack_parent:
        drop_merged_blockers(readiness, repository, configuration.pr_target_branch)
    stack_parent = stack_parent_for(readiness, args.stack_parent)
    cli = superset_cli()
    host = superset_host(cli, args.host)
    existing = existing_issue_workspace(cli, str(host["id"]), readiness["branch"])
    if existing:
        raise RunBlocked(
            f"{readiness['identifier']} already has workspace {existing.get('name')} "
            f"({existing.get('id')}) on {host.get('name')}; continue there instead of launching again"
        )
    project_id = args.superset_project or superset_project_id(cli, repository)
    location = ["--host", str(host["id"])]
    agent = superset_agent_id(cli, location, args.agent)
    qa_agent = superset_agent_id(cli, location, args.qa_agent) if args.qa_agent else agent
    launch = build_superset_launch(
        readiness,
        configuration,
        repository,
        host_id=str(host["id"]),
        project_id=project_id,
        base=args.base,
        stack_parent=stack_parent,
        agent=agent,
        model=args.model or None,
        effort=args.effort or None,
        implement_model=args.implement_model,
        qa_agent=qa_agent,
        qa_model=args.qa_model,
        qa_effort=args.qa_effort,
    )
    plan = {
        "credentialSource": credential_source,
        "readiness": readiness,
        "stackParent": stack_parent,
        "host": {"id": host["id"], "name": host.get("name")},
        "projectId": project_id,
        "agent": launch["agent"],
        "model": launch["model"],
        "effort": launch["effort"],
        "qa": launch["qa"],
        "implementModel": launch["implementModel"],
        "message": launch["message"],
        "workspaceBase": launch["workspaceBase"],
        "workspaceBaseBehindPrTarget": launch["behindTarget"],
        "created": False,
    }
    if not args.confirm:
        return plan
    created = create_superset_workspace(cli, launch)
    workspace = created.get("workspace") if isinstance(created.get("workspace"), dict) else created
    terminal = launched_terminal(created)
    if not terminal:
        raise RunBlocked(
            f"Workspace {workspace.get('id')} was created but Superset returned no agent terminal; "
            "open it and start the agent with the plan's message"
        )
    started = accept_folder_trust(cli, location, str(workspace.get("id")), terminal)
    return {**plan, "created": True, "workspace": workspace, "terminal": terminal, **started}


def t3_launch(args: argparse.Namespace) -> dict[str, Any]:
    configuration = settings()
    repository = _repository(configuration.repository, None)
    linear, credential_source = _verified_linear()
    readiness = delivery_readiness(linear, args.issue, configuration.linear_marker_prefix)
    if not args.stack_parent:
        drop_merged_blockers(readiness, repository, configuration.pr_target_branch)
    stack_parent = stack_parent_for(readiness, args.stack_parent)
    launch = build_t3_launch(
        readiness,
        repository,
        base=args.base,
        stack_parent=stack_parent,
        provider=args.provider,
        model=args.model or None,
        implement_model=args.implement_model,
        qa_model=args.qa_model,
        qa_effort=args.qa_effort,
    )
    plan = {
        "credentialSource": credential_source,
        "readiness": readiness,
        "stackParent": stack_parent,
        "startsAt": launch["startsAt"],
        "provider": launch["provider"],
        "model": launch["model"],
        "title": launch["title"],
        "workspaceBase": launch["workspaceBase"],
        "message": launch["message"],
        "created": False,
    }
    if not args.confirm:
        return plan
    created = create_t3_thread(launch)
    return {**plan, "created": True, "threadId": created["threadId"],
            "link": created.get("link") or (created.get("thread") or {}).get("link")}


def prototype_action(args: argparse.Namespace) -> dict[str, Any]:
    from . import prototype
    from .linear import normalize_issue_identifier
    from .qa_hosts import paseo_cli

    configuration = settings()
    start = (args.worktree or Path.cwd()).expanduser().resolve()
    worktree = Path(run(["git", "rev-parse", "--show-toplevel"], cwd=start).stdout.strip())
    identifier = normalize_issue_identifier(args.issue)
    directory = (args.dir.expanduser().resolve() if args.dir else prototype.prototype_dir(
        worktree, identifier, configuration.runtime_root, configuration.runtime_namespace))
    ensure_within(directory, worktree)
    if args.action == "prototype-serve":
        return prototype.serve(worktree, directory, paseo_cli())
    linear, _ = _verified_linear()
    return prototype.publish(linear, identifier, directory, args.approval,
                             configuration.linear_marker_prefix)


def paseo_launch(args: argparse.Namespace) -> dict[str, Any]:
    configuration = settings()
    # settings() loads the orchestrator .env, so its values are read only now.
    option = lambda value, name, default="": value or os.environ.get(name, "").strip() or default
    repository = _repository(configuration.repository, None)
    linear, credential_source = _verified_linear()
    readiness = delivery_readiness(linear, args.issue, configuration.linear_marker_prefix)
    if not args.stack_parent:
        drop_merged_blockers(readiness, repository, configuration.pr_target_branch)
    stack_parent = stack_parent_for(readiness, args.stack_parent)
    launch = build_paseo_launch(
        readiness,
        repository,
        host=option(args.paseo_host, "ISSUE_DELIVERY_PASEO_HOST"),
        remote_repository=option(args.paseo_repo, "ISSUE_DELIVERY_PASEO_REPO"),
        base=args.base,
        stack_parent=stack_parent,
        provider=option(args.provider, "ISSUE_DELIVERY_PASEO_PROVIDER", PASEO_DEFAULT_PROVIDER),
        model=option(args.model, "ISSUE_DELIVERY_PASEO_MODEL") or None,
        effort=option(args.effort, "ISSUE_DELIVERY_PASEO_EFFORT") or None,
        setup=option(args.setup, "ISSUE_DELIVERY_PASEO_SETUP") or None,
        implement_model=args.implement_model,
        qa_model=args.qa_model,
        qa_effort=args.qa_effort,
    )
    plan = {
        "credentialSource": credential_source,
        "readiness": readiness,
        "stackParent": stack_parent,
        "startsAt": launch["startsAt"],
        "host": launch["host"],
        "provider": launch["provider"],
        "model": launch["model"],
        "effort": launch["effort"],
        "title": launch["title"],
        "workspaceBase": launch["workspaceBase"],
        "message": launch["message"],
        "created": False,
    }
    if not args.confirm:
        return plan
    created = create_paseo_agent(launch)
    return {**plan, "created": True, "agentId": created["agentId"], "cwd": created.get("cwd")}


def cloud_launch(args: argparse.Namespace) -> dict[str, Any]:
    if os.environ.get("CONDUCTOR_IS_LOCAL", "").strip() == "0":
        raise RunBlocked("cloud-launch runs from your machine, not inside a cloud workspace")
    if not args.toolbox_profile:
        raise RunBlocked(
            "Set ISSUE_DELIVERY_TOOLBOX_PROFILE or pass --toolbox-profile so the cloud "
            "workspace installs this plugin"
        )
    configuration = settings()
    # The launcher targets the configured product repository, not whichever workspace
    # (for example a Superset session) the command happens to run from.
    repository = _repository(configuration.repository, None)
    linear, credential_source = _verified_linear()
    readiness = delivery_readiness(linear, args.issue, configuration.linear_marker_prefix)
    if readiness["problems"] and not (args.express or args.grill):
        raise RunBlocked("; ".join(readiness["problems"]))
    grill = needs_grill(readiness)
    if not args.stack_parent:
        drop_merged_blockers(readiness, repository, configuration.pr_target_branch)
    stack_parent = stack_parent_for(readiness, args.stack_parent)
    cli = conductor_cli()
    project_id = args.conductor_project or conductor_project_id(cli, repository)
    express_lane = args.express or readiness.get("lane") == "express"
    launch = build_launch(
        readiness,
        configuration,
        repository,
        base=args.base,
        stack_parent=stack_parent,
        agent=args.agent,
        model=args.model,
        toolbox_profile=args.toolbox_profile,
        project_id=project_id,
        qa_model=args.qa_model,
        qa_effort=args.qa_effort,
        implement_model=args.implement_model,
        grill=grill,
        express=not args.grill,
        express_lane=express_lane,
    )
    plan = {
        "credentialSource": credential_source,
        "readiness": readiness,
        "startsAt": "grill" if grill else "implement",
        "stackParent": stack_parent,
        "qa": launch["qa"],
        "implementModel": launch["implementModel"],
        "conductor": cli,
        "command": [cli, *launch["arguments"]],
        "bootstrapMessage": launch["bootstrapMessage"],
        "message": launch["message"],
        "workspaceBase": launch["workspaceBase"],
        "workspaceBaseBehindPrTarget": launch["behindTarget"],
        "section": launch_section_name(express_lane),
        "created": False,
    }
    if not args.confirm:
        return plan

    # Plugins load when an agent process starts. The first session installs and checks
    # the toolbox; delivery runs in a second session started after it reports READY.
    created = None
    if args.workspace:
        workspace_id = args.workspace
    else:
        created = create_workspace(cli, launch)
        workspace_id = workspace_id_from(created)
    section_warning = (move_to_section(cli, workspace_id, plan["section"])
                       if plan["section"] else None)
    if section_warning:
        print(f"WARNING: {section_warning}", file=sys.stderr)
    bootstrap_session = first_session_id(cli, workspace_id, created)
    outcome = wait_for_bootstrap(
        cli,
        bootstrap_session,
        timeout_seconds=args.wait_minutes * 60,
    )
    resume = (
        f"Resume with: issue-delivery {readiness['identifier']} cloud-launch "
        f"--confirm --workspace {workspace_id}"
    )
    if outcome is None:
        raise RunBlocked(
            f"Workspace {workspace_id} did not finish its bootstrap within "
            f"{args.wait_minutes:g} minutes. {resume}"
        )
    if outcome[0] == "FAILED":
        raise RunBlocked(
            f"Workspace {workspace_id} bootstrap failed: {outcome[1] or 'no cause given'}. "
            f"Fix it in that workspace, then: {resume}"
        )
    delivery = create_delivery_session(cli, workspace_id, launch)
    return {
        **plan,
        "created": True,
        "workspaceId": workspace_id,
        "bootstrapSessionId": bootstrap_session,
        "deliverySession": delivery,
        "sectionWarning": section_warning,
    }


def bootstrap(
    args: argparse.Namespace,
    repository: Path,
    worktrees: Path,
    workspace: GitWorkspace,
    registered_worktrees: tuple[Path, ...],
) -> dict[str, Any]:
    linear, credential_source = _verified_linear()
    issue = linear.issue(args.issue)
    configuration = settings()
    github = GitHubClient(repository)
    github_login = github.verify_identity()

    requested_worktree = _requested_worktree(args.worktree, args.mode)
    previous = resumable_run(worktrees, issue.identifier, registered_worktrees)
    if previous and not args.new_run:
        if args.mode and args.mode != run_mode(previous):
            raise RunBlocked(
                f"Run {previous['runId']} already uses {run_mode(previous)} mode; "
                "development mode cannot change after worktree creation"
            )
        if args.reviewer and args.reviewer != review_method(previous):
            raise RunBlocked(
                f"Run {previous['runId']} already uses {review_method(previous)}; "
                "use reviewer-select before its first manual revision to change it"
            )
        return {
            "resumed": True,
            "credentialSource": credential_source,
            "modeSource": "persisted-run",
            "state": _public_state(previous),
            "modeDecision": _mode_decision(previous, "persisted-run"),
            "nextAction": _next_action(previous),
        }
    if (
        previous
        and requested_worktree
        and Path(previous["worktree"]).resolve() == requested_worktree.expanduser().resolve()
    ):
        raise RunBlocked(
            f"Worktree {requested_worktree} already contains resumable run "
            f"{previous['runId']}; resume it instead of using --new-run"
        )

    if not requested_worktree:
        mode_hint = (
            f"{args.mode} mode"
            if args.mode
            else "Automatic mode detection"
        )
        raise RunBlocked(
            f"{mode_hint} requires --worktree with the checkout or worktree "
            "that the loop must adopt"
        )
    mode, mode_source = _new_run_mode(
        args.mode,
        requested_worktree,
        configuration,
    )
    reviewer, reviewer_source = _new_run_reviewer(mode, args.reviewer)

    if args.stack_parent:
        args.base = args.stack_parent
    run_id = new_run_id()
    workspace.fetch(args.base)
    if mode == "codex":
        worktree = workspace.adopt_codex(
            requested_worktree,
            issue.branch_name,
            args.base,
            issue.identifier,
        )
    elif mode == "conductor":
        worktree = workspace.adopt_conductor(
            requested_worktree,
            issue.branch_name,
            args.base,
            issue.identifier,
        )
    elif mode == "t3":
        worktree = workspace.adopt_t3(
            requested_worktree,
            issue.branch_name,
            args.base,
            issue.identifier,
        )
    elif mode == "paseo":
        worktree = workspace.adopt_paseo(
            requested_worktree,
            issue.branch_name,
            args.base,
            issue.identifier,
        )
    elif mode == "vanilla":
        worktree = workspace.adopt_vanilla(
            requested_worktree,
            issue.branch_name,
            args.base,
            issue.identifier,
            allow_discard=mode_source != "vanilla-fallback",
        )
    else:
        worktree = workspace.adopt(
            requested_worktree,
            issue.branch_name,
            issue.identifier,
        )
    state = create_state(
        worktree=worktree.path,
        run_id=run_id,
        issue=asdict(issue),
        branch=issue.branch_name,
        base=args.base,
        created_from=worktree.created_from,
        adopted_head=worktree.adopted_head,
        adopted_status=worktree.adopted_status,
        discarded_status=worktree.discarded_status,
        identities={
            "linear": configuration.linear_expected_email,
            "github": github_login,
        },
        mode=mode,
        reviewer=reviewer,
        reviewer_source=reviewer_source,
        profile=configuration.public_dict(),
    )
    if args.stack_parent:
        link_stack(state, args.stack_parent)
    if args.implement_model:
        state["implementModel"] = args.implement_model
        save_state(state)
    if args.qa_model or args.qa_agent:
        state["qaConfiguration"] = {"model": args.qa_model or "", "effort": args.qa_effort or "",
                                    "agent": args.qa_agent or ""}
        save_state(state)
    try:
        linear_state = linear.start_issue(issue.id)
    except OrchestrationError as error:
        # The run already exists; a status outage must not block the Grill.
        linear_state = {"changed": False, "error": str(error)}
    return {
        "resumed": False,
        "credentialSource": credential_source,
        "linearState": linear_state,
        "modeSource": mode_source,
        "state": _public_state(state),
        "modeDecision": _mode_decision(state, mode_source),
        "nextAction": _next_action(state),
    }


def ensure_pull_request(
    state: dict[str, Any],
    body_file: Path,
    title: str | None,
) -> dict[str, Any]:
    worktree = Path(state["worktree"])
    body_file = _resolve_in_worktree(body_file, worktree)
    if not body_file.is_file():
        raise OrchestrationError(f"PR body file not found: {body_file}")
    linear, _ = _verified_linear()
    github = GitHubClient(worktree)
    github.verify_identity()
    branch = run(["git", "branch", "--show-current"], cwd=worktree).stdout.strip()
    if branch != state["branch"]:
        raise RunBlocked(f"Expected branch {state['branch']}, got {branch}")

    target = pr_target(state)
    github = GitHubClient(worktree, pr_target=target)
    run(["git", "push", "-u", "origin", branch], cwd=worktree)
    open_prs = github.find(branch, target, "open")
    created = False
    if open_prs:
        pr = open_prs[0]
    else:
        previous = github.find(branch, target, "all")
        closed = [item for item in previous if item.state != "OPEN"]
        merged = next((item for item in closed if item.merged_at), None)
        if merged:
            block_run(
                state,
                f"PR {merged.url} is already merged; use a follow-up issue and branch",
                decision=False,
            )
            raise RunBlocked(state["blocker"]["reason"])
        if closed:
            block_run(
                state,
                f"PR {closed[0].url} is closed without merge and requires a user decision",
                decision=True,
            )
            raise RunBlocked(state["blocker"]["reason"])
        require_parent_pr(state, github)
        assert_size_accepted(state)
        pr = github.create(
            branch,
            title or f"{state['issue']['identifier']}: {state['issue']['title']}",
            body_file,
        )
        created = True

    if pr.is_draft:
        run(["gh", "pr", "ready", pr.url], cwd=worktree)
        pr = github.view(pr.url)
    if pr.base != target or pr.head != branch:
        raise RunBlocked(
            f"PR routing mismatch: expected {branch} -> {target}, "
            f"got {pr.head} -> {pr.base}"
        )
    state["pr"] = asdict(pr)
    save_state(state)
    if created and settings().linear_comments_enabled:
        linear.post_comment(
            state["issue"]["id"],
            f"Pull request lista hacia `{target}`: {pr.url}",
        )
    return {"created": created, "pr": asdict(pr), "state": _public_state(state)}


def create_sub_issue(
    state: dict[str, Any],
    title: str,
    body_file: Path,
    relation: str,
    assignee: str | None = None,
) -> dict[str, Any]:
    body_path = _resolve_in_worktree(body_file, Path(state["worktree"]))
    if not body_path.is_file():
        raise OrchestrationError(f"Sub-issue body file not found: {body_path}")
    body = body_path.read_text().strip()
    if not body or not title.strip():
        raise OrchestrationError("A sub-issue needs a title and a non-empty description")
    linear, _ = _verified_linear()
    current = linear.issue(state["issue"]["identifier"])
    sub = linear.create_sub_issue(
        current.identifier,
        title.strip(),
        body,
        assignee=assignee,
        self_assignment_labels=settings().linear_self_assignment_labels,
    )
    if relation == "blocks-current":
        linear.add_blocks_relation(sub.id, current.id)
    elif relation == "blocked-by-current":
        linear.add_blocks_relation(current.id, sub.id)
    return {
        "issue": sub.identifier,
        "branch": sub.branch_name,
        "url": sub.url,
        "relation": relation,
    }


def publish_linear_block(
    state: dict[str, Any] | None,
    block: str,
    body_file: Path,
    *,
    issue_identifier: str | None = None,
) -> dict[str, Any]:
    configuration = settings()
    if state is None:
        identifier = normalize_issue_identifier(issue_identifier or "")
        body_path = body_file.expanduser().resolve()
    else:
        identifier = state["issue"]["identifier"]
        body_path = _resolve_in_worktree(body_file, Path(state["worktree"]))
    if not body_path.is_file():
        raise OrchestrationError(f"Linear block body file not found: {body_path}")
    body = body_path.read_text().strip()
    if not body:
        raise OrchestrationError(f"Linear {block} block body must not be empty")
    if block == "spec":
        assert_spec_publishable(body)

    linear, _ = _verified_linear()
    issue = linear.issue(identifier)
    if block == "tickets":
        try:
            spec = extract_marker_block(
                issue.description, marker_prefix=configuration.linear_marker_prefix, block="spec")
        except OrchestrationError:
            spec = ""
        assert_express_tickets(spec, body)
    description = upsert_marker_block(
        issue.description,
        marker_prefix=configuration.linear_marker_prefix,
        block=block,
        body=body,
    )
    if block == "spec" and f"<!-- {configuration.linear_marker_prefix}:tickets:start -->" not in description:
        description = upsert_marker_block(
            description,
            marker_prefix=configuration.linear_marker_prefix,
            block="tickets",
            body="<!-- Tickets pending. Run $issue-delivery-ticket-publisher after approving the breakdown. -->",
        )
    linear.update_description(issue.id, description)

    verified = linear.issue(identifier)
    verified_body = extract_marker_block(
        verified.description,
        marker_prefix=configuration.linear_marker_prefix,
        block=block,
    )
    if not linear_markdown_equivalent(body, verified_body):
        raise OrchestrationError(f"Linear {block} block verification failed")
    artifact = _sync_approved_artifact(state, block, verified_body) if state else None
    if configuration.linear_comments_enabled:
        linear.post_comment(
            issue.id,
            f"Bloque `{block}` actualizado por Issue Delivery Orchestrator.",
        )
    return {
        "issue": verified.identifier,
        "block": block,
        "commentsEnabled": configuration.linear_comments_enabled,
        "updated": True,
        "artifact": artifact,
    }


def _sync_approved_artifact(state: dict[str, Any], block: str, published: str) -> dict[str, Any] | None:
    """Keep the pinned copy QA reads equal to the block Linear now holds, not the text sent to it."""
    relative = (state.get("artifacts") or {}).get(block)
    if not relative:
        return None
    worktree = Path(state["worktree"])
    path = ensure_within(worktree / relative, run_root(worktree, state["runId"]))
    rewritten = not path.is_file() or not linear_markdown_equivalent(path.read_text(), published)
    if rewritten:
        path.write_text(normalize_linear_markdown(published) + "\n")
    record = {"path": relative, "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
              "syncedAt": now(), "rewritten": rewritten}
    state.setdefault("publishedArtifacts", {})[block] = record
    save_state(state)
    return record


def publish_qa_results(state: dict[str, Any], results_file: Path) -> dict[str, Any]:
    configuration = settings()
    worktree = Path(state["worktree"])
    results = validate_qa_results(state, _resolve_in_worktree(results_file, worktree))
    if results is None:
        raise RunBlocked("The approved spec has no QA Script; there are no QA results to publish")

    linear, _ = _verified_linear()
    issue = linear.issue(state["issue"]["identifier"])
    asset_urls = {
        screenshot: linear.upload_file(worktree / screenshot)
        for case in results["cases"]
        for screenshot in case["screenshots"]
    }
    body = qa_comment_body(state["runId"], results, asset_urls, worktree)
    if configuration.linear_comments_enabled:
        linear_target = {
            "commentId": linear.upsert_comment(issue.id, qa_comment_marker(state["runId"]), body)
        }
    else:
        linear.update_description(
            issue.id,
            upsert_marker_block(
                issue.description,
                marker_prefix=configuration.linear_marker_prefix,
                block="qa-results",
                body=body,
            ),
        )
        linear_target = {"descriptionBlock": "qa-results"}

    github_target = None
    if state.get("pr"):
        github = GitHubClient(worktree)
        github.verify_identity()
        marker = f"<!-- issue-delivery-qa:{state['runId']} -->"
        github_body = qa_github_comment_body(state["runId"], results, worktree, issue.url)
        github_target = {
            "commentId": github.upsert_comment(
                int(state["pr"]["number"]), marker, f"{marker}\n{github_body}"
            )
        }

    session = state.get("qaSession") or {}
    state["qa"] = {
        "verifiedCommit": results["verifiedCommit"],
        # qa-carry keeps the commit, so the checkpoint also compares the contract the comment shows.
        **{key: session[key] for key in ("specSha256", "ticketsSha256") if session.get(key)},
        "publishedAt": now(),
        "cases": {case["id"]: case["status"] for case in results["cases"]},
        "linear": linear_target,
        "github": github_target,
    }
    save_state(state)
    return {"published": True, "qa": state["qa"]}


def _manual_revision_completed(state: dict[str, Any]) -> bool:
    # A finished run has no current phase, but blocker fixes after it still skip QA.
    return any(
        item.get("phase") == "manual-revision" and item.get("status") == "completed"
        for item in state.get("phases") or []
    )


def publish_run(state: dict[str, Any], runtime_id: str | None) -> dict[str, Any]:
    worktree = Path(state["worktree"])
    folder = validation_dir(state)
    result: dict[str, Any] = {"uiManifest": None, "uiImages": 0, "qa": None, "validation": None}
    manifest = ui_manifest(state, runtime_id)
    if manifest:
        linear, _ = _verified_linear()
        github = None
        if state.get("pr"):
            github = GitHubClient(worktree)
            github.verify_identity()
        receipt = publish_evidence(
            state,
            manifest,
            linear=linear,
            github=github,
            comments_enabled=settings().linear_comments_enabled,
        )
        result["uiManifest"] = str(manifest.resolve().relative_to(worktree.resolve()))
        result["uiImages"] = len(receipt["assets"])
        result["linearIssue"] = receipt["linearIssue"]
    qa_results = folder / "qa-results.json"
    if qa_results.is_file() and approved_qa_cases(state) is not None:
        verified = (read_json(qa_results) or {}).get("verifiedCommit")
        head = run(["git", "rev-parse", "HEAD"], cwd=worktree).stdout.strip()
        if _manual_revision_completed(state) and verified != head:
            # Manual revision already accepted this QA; blocker commits after it do not rerun QA.
            result["qa"] = {"skipped": True, "verifiedCommit": verified}
        else:
            result["qa"] = publish_qa_results(state, qa_results)["qa"]["cases"]
    validation = folder / "pr-validation.md"
    if validation.is_file() and state.get("pr"):
        github = GitHubClient(worktree)
        github.verify_identity()
        result["validation"] = publish_validation(state, validation, github)["sha"]
    return result


def _qa_has_ui_cases(state: dict[str, Any]) -> bool:
    # Without an approved QA Script nothing says the change is UI-free, so the manifest stays required.
    cases = approved_qa_cases(state)
    return cases is None or any(case["Surface"] == "UI" for case in cases)


def _require_published_qa(state: dict[str, Any], results_artifact: str | None) -> None:
    if approved_qa_cases(state) is None:
        if state.get("observabilityVersion"):
            raise RunBlocked("New runs require an approved QA Script and fresh QA results")
        return
    if not results_artifact:
        raise RunBlocked("The approved spec has a QA Script; manual revision requires qa-results")
    results = validate_qa_results(state, Path(state["worktree"]) / results_artifact)
    published = state.get("qa") or {}
    session = state.get("qaSession") or {}
    if published.get("verifiedCommit") != results["verifiedCommit"] or any(
        published.get(key) and published[key] != session.get(key)
        for key in ("specSha256", "ticketsSha256")
    ):
        raise RunBlocked(
            "Publish the QA results for the current commit with publish-qa-results "
            "before completing manual revision"
        )


def final_cleanup(state: dict[str, Any], *, force: bool) -> dict[str, Any]:
    worktree = Path(state["worktree"])
    github = GitHubClient(worktree)
    github.verify_identity()
    if not force:
        if not state.get("pr"):
            raise RunBlocked("Final cleanup requires a recorded merged PR; use --force to override")
        pr = github.view(state["pr"]["url"])
        if not pr.merged_at:
            raise RunBlocked(f"PR {pr.url} is not merged; refusing final cleanup")
    stopped = stop_owned_processes(state)
    cleaned = cleanup_runtimes(state)
    profile = run_root(worktree, state["runId"]) / "browser-profile"
    if profile.exists():
        shutil.rmtree(profile)
    state["status"] = "cleaned"
    state["cleanedAt"] = now()
    save_state(state)
    return {
        "stoppedPids": stopped,
        "cleanedRuntimes": cleaned,
        "worktreePreserved": str(worktree),
        "branchPreserved": state["branch"],
    }


def _verified_linear() -> tuple[LinearClient, str]:
    expected_email = settings().linear_expected_email
    if not expected_email:
        raise IdentityMismatch(
            "LINEAR_EXPECTED_EMAIL must be configured before Linear access"
        )
    secret = CredentialProvider().linear_api_key()
    client = LinearClient(secret.value)
    viewer = client.viewer()
    if viewer.email != expected_email:
        raise IdentityMismatch(
            f"Linear identity mismatch: expected {expected_email}, "
            f"got {viewer.email or '<empty>'}"
        )
    return client, secret.source


def _repository(explicit_worktree: Path | None, configured: Path | None) -> Path:
    candidates = [
        explicit_worktree,
        Path(os.environ["SUPERSET_WORKSPACE_PATH"])
        if os.environ.get("SUPERSET_WORKSPACE_PATH")
        else None,
        configured,
        Path.cwd(),
    ]
    for candidate in candidates:
        if candidate is None:
            continue
        path = candidate.expanduser().resolve()
        if not path.is_dir():
            continue
        result = run(
            ["git", "rev-parse", "--show-toplevel"],
            cwd=path,
            check=False,
        )
        if result.returncode == 0 and result.stdout.strip():
            return Path(result.stdout.strip()).resolve()
    raise RunBlocked(
        "Could not locate the target Git repository. Run from a repository worktree "
        "or set ISSUE_DELIVERY_REPOSITORY."
    )


def _select_state(
    issue: str,
    worktrees: Path,
    run_id: str | None,
    registered_worktrees: tuple[Path, ...] = (),
) -> dict[str, Any]:
    identifier = normalize_issue_identifier(issue)
    candidates = find_runs(worktrees, identifier, registered_worktrees)
    if run_id:
        candidates = [state for state in candidates if state.get("runId") == run_id]
    if not candidates:
        raise RunBlocked(f"No orchestration run found for {identifier}")
    return candidates[0]


def _requested_worktree(explicit: Path | None, mode: str | None) -> Path | None:
    if explicit:
        return explicit
    if mode in {"codex", "vanilla", "conductor"}:
        return None
    if mode in {None, "t3"} and os.environ.get("T3CODE_THREAD_ID", "").strip():
        return Path.cwd()
    if mode in {None, "paseo"} and os.environ.get("PASEO_AGENT_ID", "").strip():
        return Path(os.environ.get("PASEO_AGENT_CWD") or Path.cwd())
    raw = os.environ.get("SUPERSET_WORKSPACE_PATH")
    return Path(raw) if raw else None


def _new_run_mode(
    explicit: str | None,
    worktree: Path,
    configuration: Settings,
) -> tuple[str, str]:
    if explicit:
        return explicit, "explicit"

    if os.environ.get("CONDUCTOR_IS_LOCAL", "").strip() == "0":
        return "conductor", "conductor-cloud-environment"

    if os.environ.get("T3CODE_THREAD_ID", "").strip():
        return "t3", "t3-environment"

    if os.environ.get("PASEO_AGENT_ID", "").strip():
        return "paseo", "paseo-environment"

    candidate = worktree.expanduser().resolve()
    superset_workspace = os.environ.get("SUPERSET_WORKSPACE_PATH", "").strip()
    if superset_workspace and candidate == Path(superset_workspace).expanduser().resolve():
        return "superset", "superset-environment"

    configured_matches = _configured_mode_matches(candidate, configuration)
    if len(configured_matches) > 1:
        raise RunBlocked(
            "Worktree matches both configured Codex and Superset roots. "
            "Fix ISSUE_DELIVERY_*_WORKTREE_ROOTS or pass --mode explicitly."
        )
    if configured_matches:
        return configured_matches.pop(), "configured-root"

    marker_matches = _path_mode_markers(candidate)
    if len(marker_matches) > 1:
        raise RunBlocked(
            f"Worktree path contains both Codex and Superset markers: {candidate}. "
            "Pass --mode explicitly."
        )
    if marker_matches:
        return marker_matches.pop(), "path-marker"

    return "vanilla", "vanilla-fallback"


def _new_run_reviewer(mode: str, explicit: str | None) -> tuple[str, str]:
    if explicit:
        if not mode_allows_reviewer(mode, explicit):
            raise RunBlocked(
                f"{mode} mode cannot use reviewer {explicit}; codex uses codex-browser, "
                "superset, t3 and paseo use cua-driver or playwright, vanilla uses cua-driver and "
                "conductor uses playwright"
            )
        return explicit, "explicit"
    if mode in {"superset", "t3", "paseo"} and _is_headless_host():
        return "playwright", "headless-host"
    return MODE_REVIEWERS[mode], "mode-default"


def _is_headless_host() -> bool:
    if not sys.platform.startswith("linux"):
        return False
    return not (
        os.environ.get("DISPLAY", "").strip()
        or os.environ.get("WAYLAND_DISPLAY", "").strip()
    )


def _configured_mode_matches(
    worktree: Path,
    configuration: Settings,
) -> set[str]:
    matches: set[str] = set()
    roots = {
        "codex": configuration.codex_worktree_roots,
        "superset": configuration.superset_worktree_roots,
    }
    for mode, configured_roots in roots.items():
        for raw_root in configured_roots:
            root = Path(raw_root).expanduser().resolve()
            if worktree == root or root in worktree.parents:
                matches.add(mode)
    return matches


def _path_mode_markers(path: Path) -> set[str]:
    matches: set[str] = set()
    for part in path.parts:
        tokens = {
            token
            for token in re.split(r"[^a-z0-9]+", part.casefold())
            if token
        }
        if "codex" in tokens:
            matches.add("codex")
        if "superset" in tokens:
            matches.add("superset")
    return matches


def _resolve_in_worktree(path: Path, worktree: Path) -> Path:
    candidate = path if path.is_absolute() else worktree / path
    return ensure_within(candidate, worktree)


def _parse_artifacts(items: list[str], worktree: Path) -> dict[str, str]:
    artifacts: dict[str, str] = {}
    for item in items:
        key, separator, raw_path = item.partition("=")
        if not separator or not key.strip() or not raw_path.strip():
            raise OrchestrationError(f"Expected artifact KEY=PATH, got: {item}")
        path = _resolve_in_worktree(Path(raw_path), worktree)
        if not path.exists():
            raise OrchestrationError(f"Artifact does not exist: {path}")
        artifacts[key.strip()] = str(path.relative_to(worktree))
    return artifacts


def _public_state(state: dict[str, Any]) -> dict[str, Any]:
    return {
        "runId": state["runId"],
        "issue": state["issue"]["identifier"],
        "title": state["issue"]["title"],
        "branch": state["branch"],
        "base": state["base"],
        "worktree": state["worktree"],
        "workspaceMode": (
            "adopted"
            if str(state.get("createdFrom", "")).startswith(
                ("adopted:", "codex:", "vanilla:", "conductor:")
            )
            else "private"
        ),
        "developmentMode": run_mode(state),
        "adoptedStatus": state.get("adoptedStatus", []),
        "discardedInitialStatus": state.get("discardedInitialStatus", []),
        "status": state["status"],
        "currentPhase": state.get("currentPhase"),
        "lane": approved_lane(state),
        "reviewerMethod": review_method(state),
        "observabilityVersion": state.get("observabilityVersion"),
        "qaSession": state.get("qaSession"),
        "pr": state.get("pr"),
        "prTarget": pr_target(state),
        "projectCheckExceptions": state.get("projectCheckExceptions", []),
        "stack": state.get("stack"),
        "size": (state.get("size") or {}).get("lastCheck"),
        "blocker": state.get("blocker"),
        "runtimes": [item["runtimeId"] for item in state.get("runtimes", [])],
    }


def _mode_decision(
    state: dict[str, Any],
    source: str,
) -> dict[str, str]:
    decision = {
        "mode": run_mode(state),
        "source": source,
        "reviewer": review_method(state),
        "worktree": str(Path(state["worktree"]).resolve()),
    }
    reviewer_source = (state.get("reviewer") or {}).get("source")
    if reviewer_source and reviewer_source != "mode-default":
        decision["reviewerSource"] = reviewer_source
    return decision


def _next_action(state: dict[str, Any]) -> str:
    if state["status"] == "needs_user_decision":
        return "Ask the user to resolve the recorded decision gate."
    if state["status"] == "blocked":
        return "Resolve the recorded blocker, then run the resume action."
    if state["status"] == "completed_preserved":
        return "Wait for explicit human-review work or final cleanup after merge."
    if state.get("currentPhase") == "manual-revision" and approved_lane(state) == "express":
        return (
            "Express lane: run the QA Script from this chat with the mode's reviewer, verify DB "
            "consequences and write qa-results.json with \"qaMode\": \"main-session\"."
        )
    if state.get("currentPhase") == "manual-revision" and state.get("observabilityVersion"):
        return (
            "Start/register a fresh QA conversation for this candidate using fresh-qa.md; "
            "reuse the runtime and verify database consequences before publishing its results."
        )
    if (
        state.get("currentPhase") == "manual-revision"
        and run_mode(state) == "codex"
    ):
        return (
            "Resume this worktree and run in the Codex app with the Browser plugin; "
            "do not launch dedicated Chrome."
        )
    if (
        state.get("currentPhase") == "manual-revision"
        and run_mode(state) == "vanilla"
    ):
        return (
            "Launch the run-owned dedicated browser and verify the UI with "
            "Cua Driver from this checkout."
        )
    if (
        state.get("currentPhase") == "manual-revision"
        and run_mode(state) in {"superset", "t3", "paseo"}
        and review_method(state) == "playwright"
    ):
        return (
            "Verify the UI with issue-delivery-playwright-review from this headless "
            "host; use mobile-web-reviewer for phone stories."
        )
    if (
        state.get("currentPhase") == "manual-revision"
        and run_mode(state) == "conductor"
    ):
        return (
            "Verify the UI with issue-delivery-playwright-review from this "
            "Conductor Cloud checkout; use mobile-web-reviewer for phone stories."
        )
    return f"Execute phase {state.get('currentPhase')} from the worktree."


if __name__ == "__main__":
    raise SystemExit(main())
