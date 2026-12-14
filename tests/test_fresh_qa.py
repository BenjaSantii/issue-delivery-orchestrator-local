import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import test_qa_script as qa_examples
from issue_delivery_orchestrator import fresh_qa
from issue_delivery_orchestrator.errors import OrchestrationError, RunBlocked
from issue_delivery_orchestrator.qa_script import qa_comment_body, validate_qa_results
from issue_delivery_orchestrator.qa_persistence import validate_persistence


class FreshQATests(unittest.TestCase):
    def setUp(self):
        # Reuse the existing QA-result fixture without rerunning its test suite here.
        self.fixture = qa_examples.ResultsTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)
        self.state = self.fixture.state
        self.state.update({"observabilityVersion": 1, "issue": {"identifier": "LOG-1"},
                           "mode": {"name": "conductor"}})
        tickets = self.fixture.root / "planning" / "tickets.md"
        tickets.write_text("Approved tickets")
        self.state["artifacts"]["tickets"] = self.fixture.relative(tickets)
        fresh_qa.register(self.state, "implementation", "review", host_receipt="fixture")

    def results(self):
        path = self.fixture.results()
        data = json.loads(path.read_text())
        data["reviewSessionId"] = "review"
        for case in data["cases"]:
            folder = self.fixture.root / "validation" / case["id"]
            folder.mkdir(exist_ok=True)
            contents = {"before": {"count": 0}, "after": {"count": 1},
                        "readOnlyProof": {"runtimeId": "rt-1", "target": "local-runtime",
                                          "transactionReadOnly": True}}
            artifacts = {}
            for key, value in contents.items():
                file = folder / (key + ".json")
                file.write_text(json.dumps(value))
                artifacts[key] = self.fixture.relative(file)
            query = folder / "query.sql"
            query.write_text("BEGIN READ ONLY; SELECT count(*) FROM seeded_reports; COMMIT;")
            case["persistence"] = {"status": "VERIFIED", "runtimeId": "rt-1",
                "expectation": "One report persisted", "expectedAfter": {"count": 1},
                "query": self.fixture.relative(query), **artifacts}
        path.write_text(json.dumps(data))
        return path

    def test_accepts_independent_review_with_matching_readonly_database_evidence(self):
        result = validate_qa_results(self.state, self.results())
        self.assertEqual(result["reviewSessionId"], "review")
        self.assertTrue(all(c["persistence"]["status"] == "VERIFIED" for c in result["cases"]))

    def test_rejects_wrong_reviewer_and_changed_approved_contract(self):
        path = self.results()
        data = json.loads(path.read_text())
        data["reviewSessionId"] = "implementation"
        path.write_text(json.dumps(data))
        with self.assertRaisesRegex(RunBlocked, "registered reviewer"):
            validate_qa_results(self.state, path)
        path = self.results()
        (self.fixture.worktree / self.state["artifacts"]["tickets"]).write_text("changed scope")
        with self.assertRaisesRegex(RunBlocked, "approved artifacts changed"):
            validate_qa_results(self.state, path)

    def express(self, *, register=False):
        spec = self.fixture.worktree / self.state["artifacts"]["spec"]
        spec.write_text("Lane: express\n" + spec.read_text())
        if not register:
            self.state.pop("qaSession")
        path = self.results()
        data = json.loads(path.read_text())
        data.pop("reviewSessionId")
        data["qaMode"] = "main-session"
        path.write_text(json.dumps(data))
        return path

    def test_express_accepts_qa_results_from_the_main_session(self):
        result = validate_qa_results(self.state, self.express())
        self.assertEqual(result["qaMode"], "main-session")
        self.assertIn("Vía express", qa_comment_body("run-1", result, {}, self.fixture.worktree))
        path = self.fixture.root / "validation" / "qa-results.json"
        data = json.loads(path.read_text())
        data.pop("qaMode")
        path.write_text(json.dumps(data))
        with self.assertRaisesRegex(RunBlocked, '"qaMode": "main-session"'):
            validate_qa_results(self.state, path)

    def test_main_session_qa_is_refused_outside_express_or_after_a_fresh_qa(self):
        path = self.results()
        data = json.loads(path.read_text())
        data["qaMode"] = "main-session"
        path.write_text(json.dumps(data))
        with self.assertRaisesRegex(RunBlocked, "only allowed in express runs"):
            validate_qa_results(self.state, path)
        with self.assertRaisesRegex(RunBlocked, "registered a fresh QA conversation"):
            validate_qa_results(self.state, self.express(register=True))

    def test_rejects_success_with_wrong_db_state_or_writable_connection(self):
        for corrupt in ("after", "readOnlyProof"):
            path = self.results()
            data = json.loads(path.read_text())
            artifact = self.fixture.worktree / data["cases"][0]["persistence"][corrupt]
            artifact.write_text(json.dumps({"count": 2} if corrupt == "after" else {
                "runtimeId": "rt-1", "target": "local-runtime", "transactionReadOnly": False}))
            with self.subTest(corrupt=corrupt), self.assertRaises(RunBlocked):
                validate_qa_results(self.state, path)

    def test_cannot_skip_concurrency_db_checks_or_use_files_outside_run(self):
        with self.assertRaisesRegex(RunBlocked, "cannot skip"):
            validate_persistence({"QA ID": "QA-001", "Type": "happy-path", "Evidence": "DB before/after"},
                {"persistence": {"status": "NOT_APPLICABLE", "reason": "No DB available"}},
                "rt-1", lambda x: x, self.fixture.worktree)
        path = self.results()
        data = json.loads(path.read_text())
        data["cases"][2]["persistence"] = {"status": "NOT_APPLICABLE", "reason": "No DB available"}
        path.write_text(json.dumps(data))
        with self.assertRaisesRegex(RunBlocked, "cannot skip"):
            validate_qa_results(self.state, path)
        path = self.results()
        data = json.loads(path.read_text())
        data["cases"][0]["persistence"]["after"] = "../../outside.json"
        path.write_text(json.dumps(data))
        with self.assertRaisesRegex(OrchestrationError, "inside the worktree"):
            validate_qa_results(self.state, path)

    def test_launch_inherits_calling_chat_configuration_for_claude_and_codex(self):
        from issue_delivery_orchestrator.util import run as actual_run
        for agent, model, effort in (("codex", "gpt-6.1-sol", "high"), ("claude", "opus-5-5-1m", "max")):
            with self.subTest(agent=agent):
                self.state.pop("qaSession", None)
                sessions = [{"id": "implementation", "name": "Generador", "model": model, "effort": effort}]
                catalog = {"agents": [{"agent": agent, "models": [model], "efforts": [effort, "low"]}]}
                created = []
                def fake_run(args, **kwargs):
                    if args[0] != "conductor":
                        return actual_run(args, **kwargs)
                    if args[1] == "model":
                        return SimpleNamespace(stdout=json.dumps(catalog))
                    created.append((args, kwargs["input_text"]))
                    sessions.append({"id": "review", "name": args[args.index("--name") + 1],
                                     "model": model, "effort": effort})
                    return SimpleNamespace(stdout='{"id":"review"}')
                with patch("issue_delivery_orchestrator.fresh_qa.conductor_cli", return_value="conductor"), patch(
                    "issue_delivery_orchestrator.fresh_qa.workspace_sessions", side_effect=lambda *_: sessions.copy()
                ), patch("issue_delivery_orchestrator.fresh_qa.run", side_effect=fake_run):
                    first = fresh_qa.launch(self.state, "workspace", "implementation", ["http://localhost:3000"])
                    second = fresh_qa.launch(self.state, "workspace", "implementation", ["http://localhost:3000"])
                    sessions[0]["effort"] = "low"
                    with self.assertRaisesRegex(RunBlocked, "different agent/model/effort"):
                        fresh_qa.launch(self.state, "workspace", "implementation", ["http://localhost:3000"])
                self.assertEqual(first, second)
                self.assertEqual(len(created), 1)
                args = created[0][0]
                for flag, value in (("--agent", agent), ("--model", model), ("--effort", effort)):
                    self.assertEqual(args[args.index(flag) + 1], value)
                self.assertNotIn("--resume", args)
                self.assertEqual(first["reviewSessionId"], "review")
                self.assertEqual(first["agent"], agent)
                self.assertIn(self.state["artifacts"]["spec"], created[0][1])
        with self.assertRaisesRegex(RunBlocked, "different, fresh"):
            fresh_qa.register(self.state, "implementation", "implementation", host_receipt="fixture")

    def test_does_not_guess_missing_or_unknown_calling_chat_configuration(self):
        catalog = {"agents": [{"agent": "codex", "models": ["gpt-6.1-sol"], "efforts": ["high"]}]}
        with patch("issue_delivery_orchestrator.fresh_qa.run", return_value=SimpleNamespace(stdout=json.dumps(catalog))):
            for caller in ({}, {"model": "gpt-6.1-sol"}, {"effort": "high"}, {"model": "unknown", "effort": "high"},
                           {"model": "gpt-6.1-sol", "effort": "unknown"}):
                with self.subTest(caller=caller), self.assertRaises(RunBlocked):
                    fresh_qa.caller_configuration("conductor", caller)

    def test_unset_effort_uses_the_agent_default_conductor_runs(self):
        catalog = {"agents": [{"agent": "claude", "models": ["opus-5-5-1m"], "efforts": ["high", "max"],
                               "defaultEffort": "high"}]}
        with patch("issue_delivery_orchestrator.fresh_qa.run", return_value=SimpleNamespace(stdout=json.dumps(catalog))):
            for effort in (None, ""):
                with self.subTest(effort=effort):
                    self.assertEqual(fresh_qa.caller_configuration("conductor", {"model": "opus-5-5-1m", "effort": effort}),
                                     {"agent": "claude", "model": "opus-5-5-1m", "effort": "high"})

    def launch_with(self, caller, catalog, **options):
        from issue_delivery_orchestrator.util import run as actual_run
        implementation = options.pop("implementation", "implementation")
        sessions = [{"id": implementation, "name": "Generador", **caller}]
        created = []
        statuses = getattr(self, "statuses", {})
        def fake_run(args, **kwargs):
            if args[0] != "conductor":
                return actual_run(args, **kwargs)
            if args[1] == "model":
                return SimpleNamespace(stdout=json.dumps(catalog))
            if args[1:3] == ["session", "status"]:
                return SimpleNamespace(stdout=json.dumps({"status": statuses.get(args[3], "idle")}))
            created.append(args)
            sessions.append({"id": f"review-{len(created)}", "name": args[args.index("--name") + 1],
                             "model": args[args.index("--model") + 1],
                             "effort": args[args.index("--effort") + 1]})
            return SimpleNamespace(stdout="{}")
        with patch("issue_delivery_orchestrator.fresh_qa.conductor_cli", return_value="conductor"), patch(
            "issue_delivery_orchestrator.fresh_qa.workspace_sessions", side_effect=lambda *_: sessions.copy()
        ), patch("issue_delivery_orchestrator.fresh_qa.run", side_effect=fake_run):
            entry = fresh_qa.launch(self.state, "workspace", implementation, ["http://localhost:3000"], **options)
        return entry, created

    def test_explicit_qa_model_overrides_the_calling_chat_without_duplicating(self):
        self.state.pop("qaSession", None)
        catalog = {"agents": [{"agent": "claude", "models": ["opus-5-5-1m", "sonnet-5-5"],
                               "efforts": ["medium", "high", "max"], "defaultEffort": "high"}]}
        caller = {"model": "opus-5-5-1m", "effort": "max"}
        entry, created = self.launch_with(caller, catalog, model="sonnet-5-5")
        self.assertEqual((entry["model"], entry["effort"], entry["configurationSource"]),
                         ("sonnet-5-5", "high", "explicit"))
        args = created[0]
        self.assertEqual(args[args.index("--model") + 1], "sonnet-5-5")
        again, created = self.launch_with(caller, catalog, model="sonnet-5-5")
        self.assertEqual((again["reviewSessionId"], created), (entry["reviewSessionId"], []))
        with self.assertRaisesRegex(RunBlocked, "different agent/model/effort"):
            self.launch_with(caller, catalog, model="sonnet-5-5", effort="medium")
        self.state.pop("qaSession")
        inherited, _ = self.launch_with(caller, catalog)
        self.assertEqual((inherited["model"], inherited["configurationSource"]), ("opus-5-5-1m", "inherited"))

    def test_explicit_qa_configuration_is_never_guessed(self):
        self.state.pop("qaSession", None)
        catalog = {"agents": [{"agent": "claude", "models": ["sonnet-5-5"], "efforts": ["high"]}]}
        caller = {"model": "sonnet-5-5", "effort": "high"}
        for options in ({"effort": "high"}, {"model": "unknown"}, {"model": "sonnet-5-5", "effort": "max"}):
            with self.subTest(options=options), self.assertRaises(RunBlocked):
                self.launch_with(caller, catalog, **options)
        self.assertNotIn("qaSession", self.state)

    def test_qa_wait_blocks_until_the_reviewer_stops_and_summarizes_results(self):
        from issue_delivery_orchestrator import observability_cli
        self.results()
        statuses = iter(["working", "working", "idle"])
        with patch.object(observability_cli, "conductor_cli", return_value="conductor"), patch.object(
            observability_cli, "_session_status", side_effect=lambda *_: next(statuses)
        ), patch.object(observability_cli.time, "sleep") as sleep:
            outcome = observability_cli.wait_for_qa(self.state, 5)
        self.assertEqual(sleep.call_count, 2)
        self.assertEqual((outcome["reviewSessionId"], outcome["status"]), ("review", "idle"))
        self.assertTrue(outcome["results"]["exists"])
        self.assertEqual(outcome["results"]["reviewSessionId"], "review")
        self.assertGreater(sum(outcome["results"]["statusCounts"].values()), 0)

    def test_qa_wait_times_out_and_requires_a_registered_reviewer(self):
        from issue_delivery_orchestrator import observability_cli
        with patch.object(observability_cli, "conductor_cli", return_value="conductor"), patch.object(
            observability_cli, "_session_status", return_value="working"
        ), patch.object(observability_cli.time, "sleep"), patch.object(
            observability_cli.time, "monotonic", side_effect=[0, 0, 400]
        ):
            with self.assertRaisesRegex(RunBlocked, "run qa-wait again"):
                observability_cli.wait_for_qa(self.state, 5)
        self.state.pop("qaSession")
        with self.assertRaisesRegex(RunBlocked, "qa-session first"):
            observability_cli.wait_for_qa(self.state, 5)
        self.assertEqual(fresh_qa.results_summary(self.state), {"exists": False})

    def test_run_qa_configuration_applies_when_no_model_is_passed(self):
        self.state.pop("qaSession", None)
        self.state["qaConfiguration"] = {"model": "sonnet-5-5-1m", "effort": ""}
        catalog = {"agents": [{"agent": "claude", "models": ["opus-5-5-1m", "sonnet-5-5-1m"],
                               "efforts": ["high", "max"], "defaultEffort": "high"}]}
        entry, created = self.launch_with({"model": "opus-5-5-1m", "effort": "max"}, catalog)
        self.assertEqual((entry["model"], entry["effort"], entry["configurationSource"]),
                         ("sonnet-5-5-1m", "high", "explicit"))
        self.assertEqual(created[0][created[0].index("--model") + 1], "sonnet-5-5-1m")

    def qa_round(self, review, keep, failing=()):
        """Write this round's results for HEAD with only `keep` cases, as a partial rerun does."""
        path = self.results()
        data = json.loads(path.read_text())
        data["reviewSessionId"] = review
        data["verifiedCommit"] = qa_examples.git(self.fixture.worktree, "rev-parse", "HEAD")
        data["cases"] = [dict(case, status="FAIL" if case["id"] in failing else case["status"])
                         for case in data["cases"] if case["id"] in keep]
        path.write_text(json.dumps(data))
        return path

    def repair(self, name):
        worktree = self.fixture.worktree
        (worktree / f"{name}.txt").write_text(name)
        qa_examples.git(worktree, "add", ".")
        qa_examples.git(worktree, "commit", "-m", name)

    def rerun(self, *cases):
        catalog = {"agents": [{"agent": "claude", "models": ["sonnet-5-5-1m"], "efforts": ["high"]}]}
        entry, _ = self.launch_with({"model": "sonnet-5-5-1m", "effort": "high"}, catalog, rerun=list(cases))
        return entry

    def test_partial_rerun_carries_previous_pass_and_reruns_requested_and_failing_cases(self):
        self.qa_round("review", {"QA-001", "QA-002", "QA-003"}, failing={"QA-003"})
        self.repair("fix-1")
        entry = self.rerun("QA-001")
        self.assertEqual(entry["rerun"], ["QA-001", "QA-003"])
        self.assertEqual(list(entry["carried"]), ["QA-002"])
        archive = self.fixture.root / "validation" / f"qa-results-{self.fixture.head[:12]}-review.json"
        self.assertTrue(archive.is_file())
        result = validate_qa_results(self.state, self.qa_round(entry["reviewSessionId"], {"QA-001", "QA-003"}))
        carried = {case["id"]: case for case in result["cases"] if case.get("carried")}
        self.assertEqual(list(carried), ["QA-002"])
        self.assertEqual(carried["QA-002"]["verifiedCommit"], self.fixture.head)
        self.assertEqual(carried["QA-002"]["persistence"]["status"], "VERIFIED")
        self.assertIn("Heredado de", qa_comment_body("run-1", result, {}, self.fixture.worktree))

        # A second repair chains: QA-002 still comes from the first commit, QA-001 from the second.
        second = entry["verifiedCommit"]
        self.repair("fix-2")
        entry = self.rerun("QA-003")
        self.assertEqual(entry["rerun"], ["QA-003"])
        self.assertEqual({k: v["verifiedCommit"] for k, v in entry["carried"].items()},
                         {"QA-001": second, "QA-002": self.fixture.head})
        result = validate_qa_results(self.state, self.qa_round(entry["reviewSessionId"], {"QA-003"}))
        self.assertEqual(sorted(case["id"] for case in result["cases"] if case.get("carried")),
                         ["QA-001", "QA-002"])
        with self.assertRaisesRegex(OrchestrationError, "missing cases: QA-003"):
            validate_qa_results(self.state, self.qa_round(entry["reviewSessionId"], set()))

    def test_partial_rerun_is_refused_without_trustworthy_previous_results(self):
        self.qa_round("other-chat", {"QA-001", "QA-002", "QA-003"})
        self.repair("fix-1")
        with self.assertRaisesRegex(RunBlocked, "another conversation or commit"):
            self.rerun("QA-001")
        self.qa_round("review", {"QA-001", "QA-002", "QA-003"})
        (self.fixture.root / "validation" / "qa-results.json").write_text(json.dumps(
            {**json.loads((self.fixture.root / "validation" / "qa-results.json").read_text()),
             "verifiedCommit": self.fixture.head}))
        self.state["qaSession"]["verifiedCommit"] = "0" * 40
        with self.assertRaisesRegex(RunBlocked, "not an ancestor"):
            self.rerun("QA-001")
        self.state["qaSession"]["verifiedCommit"] = self.fixture.head
        (self.fixture.worktree / self.state["artifacts"]["tickets"]).write_text("changed scope")
        # Runs registered before per-case hashes cannot tell which rows changed.
        self.state["qaSession"].pop("qaCaseSha256")
        with self.assertRaisesRegex(RunBlocked, "spec or tickets changed; QA must rerun every case"):
            self.rerun("QA-001")
        with self.assertRaisesRegex(RunBlocked, "cannot be combined"):
            self.rerun("all", "QA-001")

    def edit_spec(self, *replacements):
        spec = self.fixture.worktree / self.state["artifacts"]["spec"]
        text = spec.read_text()
        for before, after in replacements:
            self.assertIn(before, text)
            text = text.replace(before, after)
        spec.write_text(text)

    def test_rerun_carries_cases_across_a_spec_change_that_left_their_row_alone(self):
        self.qa_round("review", {"QA-001", "QA-002", "QA-003"})
        # A review round edits prose outside the QA Script and no code changes: ERP-408.
        self.edit_spec(("## Out of Scope\n\nNone", "## Out of Scope\n\nReportes históricos"))
        entry = self.rerun("QA-001")
        self.assertEqual(entry["rerun"], ["QA-001"])
        self.assertEqual(sorted(entry["carried"]), ["QA-002", "QA-003"])
        self.assertEqual(entry["carried"]["QA-002"]["artifactsChanged"], ["spec"])
        result = validate_qa_results(self.state, self.qa_round(entry["reviewSessionId"], {"QA-001"}))
        carried = {case["id"]: case for case in result["cases"] if case.get("carried")}
        self.assertEqual(sorted(carried), ["QA-002", "QA-003"])
        self.assertEqual(carried["QA-003"]["artifactsChanged"], ["spec"])
        body = qa_comment_body("run-1", result, {}, self.fixture.worktree)
        self.assertIn("pese al cambio de spec", body)
        self.assertIn("Heredados pese a un cambio del spec o los tickets aprobados", body)

    def test_spec_change_reruns_cases_whose_row_changed_and_new_cases(self):
        self.qa_round("review", {"QA-001", "QA-002", "QA-003"})
        self.repair("fix-1")
        self.edit_spec(("| 200 con paradas |", "| 200 con paradas ordenadas |"),
                       (f"`{qa_examples.RACE_TEST}` |\n", f"`{qa_examples.RACE_TEST}` |\n"
                        "| QA-004 | edge-case | US-002 | API | GET de una ruta vacía | 200 sin paradas | Salida | — |\n"))
        (self.fixture.worktree / self.state["artifacts"]["tickets"]).write_text("changed scope")
        entry = self.rerun("QA-001")
        self.assertEqual(entry["rerun"], ["QA-001", "QA-002", "QA-004"])
        self.assertEqual(list(entry["carried"]), ["QA-003"])
        self.assertEqual(entry["carried"]["QA-003"]["artifactsChanged"], ["spec", "tickets"])
        # The new QA pins the new rows, so the next round compares against them.
        self.assertEqual(entry["qaCaseSha256"], fresh_qa.case_hashes(self.state))

    def test_carrying_across_a_spec_change_after_manual_revision_needs_the_user(self):
        self.qa_round("review", {"QA-001", "QA-002", "QA-003"})
        self.state["phases"] = [{"phase": "manual-revision", "status": "completed"}]
        self.state["currentPhase"] = None
        self.edit_spec(("## Out of Scope\n\nNone", "## Out of Scope\n\nReportes históricos"))
        with self.assertRaisesRegex(RunBlocked, "after manual revision; carrying cases needs the user"):
            self.rerun("QA-001")
        catalog = {"agents": [{"agent": "claude", "models": ["sonnet-5-5-1m"], "efforts": ["high"]}]}
        entry, created = self.launch_with({"model": "sonnet-5-5-1m", "effort": "high"}, catalog,
                                          rerun=["QA-001"], user_approval="sí, sólo QA-001")
        self.assertEqual((entry["rerun"], sorted(entry["carried"]), len(created)),
                         (["QA-001"], ["QA-002", "QA-003"], 1))

    def spec_effort_round(self):
        """The approved spec asks for opus at high effort and its first full QA passed."""
        self.edit_spec(("Spec ID: SPEC-TS-1", "Spec ID: SPEC-TS-1\nQA Model: opus-5-5-1m\nQA Effort: high"))
        fresh_qa.register(self.state, "implementation", "review", host_receipt="fixture")
        self.qa_round("review", {"QA-001", "QA-002", "QA-003"})
        self.repair("fix-1")
        return {"agents": [{"agent": "claude", "models": ["opus-5-5-1m"],
                            "efforts": ["low", "medium", "high"], "defaultEffort": "high"}]}

    def test_partial_rerun_defaults_to_the_lower_rerun_effort(self):
        catalog = self.spec_effort_round()
        caller = {"model": "opus-5-5-1m", "effort": "high"}
        entry, created = self.launch_with(caller, catalog, rerun=["QA-001"])
        self.assertEqual((entry["model"], entry["effort"], entry["effortSource"]),
                         ("opus-5-5-1m", "medium", "qa.rerunEffort"))
        self.assertEqual(created[0][created[0].index("--effort") + 1], "medium")
        again, created = self.launch_with(caller, catalog, rerun=["QA-001"])
        self.assertEqual((again["reviewSessionId"], created), (entry["reviewSessionId"], []))
        # A replacement of that round keeps its lower effort.
        replaced, _ = self.launch_with(caller, catalog, replace=True)
        self.assertEqual((replaced["effort"], replaced["rerunRequest"]), ("medium", ["QA-001"]))

        # An explicit --effort wins; the profile key changes the default.
        self.qa_round(replaced["reviewSessionId"], {"QA-001"})
        self.repair("fix-2")
        entry, _ = self.launch_with(caller, catalog, rerun=["QA-002"], model="opus-5-5-1m", effort="high")
        self.assertEqual(entry["effort"], "high")
        self.assertNotIn("effortSource", entry)
        self.qa_round(entry["reviewSessionId"], {"QA-002"})
        self.repair("fix-3")
        with patch.object(fresh_qa, "settings", return_value=SimpleNamespace(qa_rerun_effort="low")):
            entry, _ = self.launch_with(caller, catalog, rerun=["QA-003"])
        self.assertEqual(entry["effort"], "low")

    def test_full_qa_and_models_without_the_rerun_effort_keep_the_spec_effort(self):
        catalog = self.spec_effort_round()
        caller = {"model": "opus-5-5-1m", "effort": "high"}
        entry, _ = self.launch_with(caller, catalog, rerun=["all"])
        self.assertEqual((entry["effort"], entry.get("effortSource")), ("high", None))
        self.qa_round(entry["reviewSessionId"], {"QA-001", "QA-002", "QA-003"})
        self.repair("fix-2")
        catalog["agents"][0]["efforts"] = ["high"]
        entry, _ = self.launch_with(caller, catalog, rerun=["QA-001"])
        self.assertEqual((entry["effort"], entry.get("effortSource")), ("high", None))

    def test_approved_spec_qa_model_applies_when_launch_named_none(self):
        self.state.pop("qaSession", None)
        spec = self.fixture.root / "planning" / "spec.md"
        spec.write_text("Spec ID: SPEC-1\nQA Model: opus-5-5-1m\nQA Effort: max\n" + spec.read_text())
        catalog = {"agents": [{"agent": "claude", "models": ["opus-5-5-1m", "sonnet-5-5-1m"],
                               "efforts": ["high", "max"], "defaultEffort": "high"}]}
        entry, _ = self.launch_with({"model": "sonnet-5-5-1m", "effort": "high"}, catalog)
        self.assertEqual((entry["model"], entry["effort"], entry["configurationSource"]),
                         ("opus-5-5-1m", "max", "explicit"))

    def test_operational_brief_reaches_the_reviewer_and_must_live_in_the_run(self):
        from pathlib import Path
        self.state.pop("qaSession", None)
        brief = self.fixture.root / "validation" / "qa-brief.md"
        brief.write_text("Manager: manager@test / Ruta sembrada R-1")
        catalog = {"agents": [{"agent": "claude", "models": ["sonnet-5-5-1m"], "efforts": ["high"]}]}
        prompts = []
        original = fresh_qa.qa_prompt
        with patch("issue_delivery_orchestrator.fresh_qa.qa_prompt",
                   side_effect=lambda *a, **k: prompts.append(original(*a, **k)) or prompts[-1]):
            self.launch_with({"model": "sonnet-5-5-1m", "effort": "high"}, catalog, brief=brief)
        self.assertIn(str(brief), prompts[0])
        self.assertIn("caja negra", prompts[0])
        self.state.pop("qaSession", None)
        with self.assertRaisesRegex(OrchestrationError, "inside the worktree"):
            self.launch_with({"model": "sonnet-5-5-1m", "effort": "high"}, catalog,
                             brief=Path("/tmp/outside-brief.md"))

    def replace(self, implementation="resume-chat"):
        catalog = {"agents": [{"agent": "claude", "models": ["sonnet-5-5-1m"], "efforts": ["high"]}]}
        return self.launch_with({"model": "sonnet-5-5-1m", "effort": "high"}, catalog,
                                replace=True, implementation=implementation)

    def test_replace_keeps_what_a_stopped_reviewer_settled_on_the_same_commit(self):
        self.qa_round("review", {"QA-001"})
        entry, created = self.replace()
        self.assertEqual(len(created), 1)
        self.assertEqual((list(entry["carried"]), entry["rerun"]), (["QA-001"], ["QA-002", "QA-003"]))
        self.assertEqual((entry["replaces"], entry["implementationSessionId"]), ("review", "resume-chat"))
        result = validate_qa_results(self.state, self.qa_round(entry["reviewSessionId"], {"QA-002", "QA-003"}))
        # Same commit: the settled case is still verified at HEAD, so it reads as a normal PASS.
        self.assertEqual({case["id"]: case["status"] for case in result["cases"]},
                         {"QA-001": "PASS", "QA-002": "PASS", "QA-003": "PASS"})

    def test_replace_refuses_a_working_reviewer_or_another_commit(self):
        self.statuses = {"review": "working"}
        with self.assertRaisesRegex(RunBlocked, "still working"):
            self.replace()
        self.statuses = {}
        self.repair("fix-1")
        with self.assertRaisesRegex(RunBlocked, "same commit"):
            self.replace()

    def test_replace_without_own_results_keeps_only_what_was_inherited(self):
        entry, created = self.replace()
        self.assertEqual(len(created), 1)
        self.assertNotIn("carried", entry)
        self.assertEqual(entry["replaces"], "review")

    def test_resume_wakes_the_registered_reviewer_instead_of_a_new_one(self):
        note = self.fixture.root / "validation" / "resume-note.md"
        note.write_text("Levanté Postgres y la web en :3004 a las 20:14.")
        from issue_delivery_orchestrator.util import run as actual_run
        sent, statuses = [], {"review": "idle"}
        def fake_run(args, **kwargs):
            if args[0] != "conductor":
                return actual_run(args, **kwargs)
            if args[1:3] == ["session", "status"]:
                return SimpleNamespace(stdout=json.dumps({"status": statuses["review"]}))
            sent.append((args, kwargs.get("input_text", "")))
            return SimpleNamespace(stdout="{}")
        with patch("issue_delivery_orchestrator.fresh_qa.conductor_cli", return_value="conductor"), patch(
            "issue_delivery_orchestrator.fresh_qa.run", side_effect=fake_run
        ):
            outcome = fresh_qa.resume(self.state, note)
            statuses["review"] = "working"
            with self.assertRaisesRegex(RunBlocked, "still working"):
                fresh_qa.resume(self.state)
        args, text = sent[0]
        self.assertEqual(args[1:5], ["message", "create", "--session", "review"])
        self.assertIn(self.fixture.head, text)
        self.assertIn("No repitas casos", text)
        self.assertIn(":3004", text)
        self.assertEqual(outcome["resumes"], 1)
        self.repair("fix-1")
        with self.assertRaisesRegex(RunBlocked, "--rerun"):
            fresh_qa.resume(self.state)

    def test_long_qa_scripts_are_split_into_sequential_subagent_groups(self):
        pinned = fresh_qa.snapshot(self.state)
        prompt = fresh_qa.qa_prompt(self.state, pinned, ["http://localhost:3000"])
        self.assertNotIn("subagente nuevo", prompt)
        self.assertIn("Actualízalo después de cada caso", prompt)
        with patch.object(fresh_qa, "QA_GROUP_THRESHOLD", 2):
            prompt = fresh_qa.qa_prompt(self.state, pinned, ["http://localhost:3000"])
        self.assertIn("subagente nuevo", prompt)
        self.assertIn("UNO A LA VEZ", prompt)

    def test_prompt_asks_for_one_reusable_harness_and_points_at_previous_scripts(self):
        from issue_delivery_orchestrator.state import run_root
        pinned = fresh_qa.snapshot(self.state)
        prompt = fresh_qa.qa_prompt(self.state, pinned, ["http://localhost:3000"])
        for text in ("único arnés de larga vida por app", "stdin o HTTP local",
                     "comparten precondición y setup", "sólo las tablas de la query del caso",
                     f"{self.fixture.root}/validation/qa/scripts/"):
            self.assertIn(text, prompt)
        self.assertNotIn("Una corrida anterior", prompt)
        # Older runs of the same worktree: the newest one with scripts wins, old layout included.
        for run_id, relative in (("20260101-old", "validation/qa/QA-001.mjs"),
                                 ("20260102-new", "validation/qa/scripts/harness.mjs")):
            script = run_root(self.fixture.worktree, run_id) / relative
            script.parent.mkdir(parents=True)
            script.write_text("// harness")
        newest = run_root(self.fixture.worktree, "20260102-new") / "validation" / "qa" / "scripts"
        prompt = fresh_qa.qa_prompt(self.state, pinned, ["http://localhost:3000"])
        self.assertIn(f"Una corrida anterior de este worktree dejó scripts en {newest}", prompt)
        # A previous round of this same run is closer than any other run.
        own = self.fixture.root / "validation" / "qa" / "scripts" / "harness.mjs"
        own.parent.mkdir()
        own.write_text("// harness")
        self.assertEqual(fresh_qa.previous_scripts(self.state), own.parent)

    def rebased_branch(self, *, change_patch=False):
        """QA passes on a feature commit, then the branch is rebased onto a moved base."""
        worktree, git = self.fixture.worktree, qa_examples.git
        git(worktree, "branch", "base")
        (worktree / "feature.txt").write_text("feature\n")
        git(worktree, "add", "."); git(worktree, "commit", "-m", "feature")
        fresh_qa.register(self.state, "implementation", "review", host_receipt="fixture")
        self.state["qaSession"]["baseCommit"] = self.fixture.head
        self.qa_round("review", {"QA-001", "QA-002", "QA-003"})
        old = git(worktree, "rev-parse", "HEAD")
        git(worktree, "checkout", "-q", "base")
        (worktree / "other.txt").write_text("merged parent\n")
        git(worktree, "add", "."); git(worktree, "commit", "-m", "parent merged")
        git(worktree, "checkout", "-q", "test")
        git(worktree, "rebase", "-q", "base")
        if change_patch:
            (worktree / "feature.txt").write_text("feature changed\n")
            git(worktree, "commit", "-qam", "change", "--amend")
        return old

    def test_rebase_with_identical_patch_carries_every_pass_without_new_qa(self):
        old = self.rebased_branch()
        with patch("issue_delivery_orchestrator.fresh_qa.integration_ref", return_value="base"):
            outcome = fresh_qa.rebase(self.state)
        self.assertEqual((outcome["pending"], outcome["next"]), ([], "checkpoint"))
        self.assertEqual(outcome["carried"], ["QA-001", "QA-002", "QA-003"])
        results = self.fixture.root / "validation" / "qa-results.json"
        validated = validate_qa_results(self.state, results)
        self.assertTrue(all(case["carried"] and case["equivalentCommit"] for case in validated["cases"]))
        self.assertEqual({case["verifiedCommit"] for case in validated["cases"]}, {old})
        self.assertIn("mismo parche", qa_comment_body("run-1", validated, {}, self.fixture.worktree))

    def test_rebase_reruns_only_cases_the_new_base_can_affect(self):
        self.rebased_branch()
        with patch("issue_delivery_orchestrator.fresh_qa.integration_ref", return_value="base"):
            outcome = fresh_qa.rebase(self.state, rerun=["QA-002"])
            entry, created = self.replace(implementation="implementation")
        self.assertEqual(outcome["pending"], ["QA-002"])
        self.assertEqual(entry["rerun"], ["QA-002"])
        self.assertEqual(sorted(entry["carried"]), ["QA-001", "QA-003"])
        self.assertEqual(len(created), 1)

    def test_rebase_across_a_spec_change_keeps_unchanged_rows_and_pends_the_rest(self):
        self.rebased_branch()
        self.edit_spec(("| 200 con paradas |", "| 200 con paradas ordenadas |"))
        with patch("issue_delivery_orchestrator.fresh_qa.integration_ref", return_value="base"):
            outcome = fresh_qa.rebase(self.state)
            self.assertEqual((outcome["carried"], outcome["pending"]), (["QA-001", "QA-003"], ["QA-002"]))
            entry, _ = self.replace(implementation="implementation")
        self.assertEqual((entry["rerun"], sorted(entry["carried"])), (["QA-002"], ["QA-001", "QA-003"]))
        self.assertEqual(entry["carried"]["QA-001"]["artifactsChanged"], ["spec"])

    def test_rebase_refuses_a_changed_patch_or_plain_new_commits(self):
        self.rebased_branch(change_patch=True)
        with patch("issue_delivery_orchestrator.fresh_qa.integration_ref", return_value="base"):
            with self.assertRaisesRegex(RunBlocked, "changed the branch's own patch"):
                fresh_qa.rebase(self.state)
        self.state["qaSession"]["verifiedCommit"] = self.fixture.head
        with self.assertRaisesRegex(RunBlocked, "--rerun"):
            fresh_qa.rebase(self.state)

    def results_file(self):
        return self.fixture.root / "validation" / "qa-results.json"

    def publish(self):
        """publish-run as the controller calls it, with Linear faked."""
        from issue_delivery_orchestrator import cli
        linear = qa_examples.FakeLinear()
        with patch.object(cli, "_verified_linear", return_value=(linear, "env")), patch.object(
                cli, "ui_manifest", return_value=None):
            result = cli.publish_run(self.state, None)
        return result, linear.comments[-1][1]

    def checkpoint(self):
        from issue_delivery_orchestrator.cli import _require_published_qa
        _require_published_qa(self.state, self.fixture.relative(self.results_file()))

    def test_qa_carry_repins_the_qa_to_a_spec_change_outside_the_qa_script(self):
        self.qa_round("review", {"QA-001", "QA-002", "QA-003"})
        self.publish()
        self.checkpoint()
        # A small spec republish after the QA, same commit and same rows: ERP-408.
        self.edit_spec(("## Out of Scope\n\nNone", "## Out of Scope\n\nReportes históricos"))
        with self.assertRaisesRegex(RunBlocked, "approved artifacts changed"):
            self.publish()
        with self.assertRaisesRegex(RunBlocked, "approved artifacts changed"):
            self.checkpoint()
        outcome = fresh_qa.carry(self.state)
        self.assertEqual((outcome["status"], outcome["carried"], outcome["artifactsChanged"]),
                         ("carried", ["QA-001", "QA-002", "QA-003"], ["spec"]))
        entry = self.state["qaSession"]
        self.assertEqual(entry["specSha256"], fresh_qa.snapshot(self.state)["specSha256"])
        self.assertEqual(entry["carried"]["QA-001"]["artifactsChanged"], ["spec"])
        self.assertEqual(entry["specCarries"][0]["artifactsChanged"], ["spec"])
        self.assertNotIn("userApproval", entry["specCarries"][0])
        # The checkpoint still sees the comment published for the old spec.
        with self.assertRaisesRegex(RunBlocked, "Publish the QA results"):
            self.checkpoint()
        result, body = self.publish()
        self.assertEqual(result["qa"], {"QA-001": "PASS", "QA-002": "PASS", "QA-003": "PASS"})
        self.checkpoint()
        validated = validate_qa_results(self.state, self.results_file())
        self.assertTrue(all(case["carried"] and case["verifiedCommit"] == self.fixture.head
                            for case in validated["cases"]))
        self.assertEqual(validated["cases"][2]["persistence"]["status"], "VERIFIED")
        for text in ("QA heredado sin repetirse: el cambio de spec aprobados",
                     "verificados en este mismo commit", "pese al cambio de spec"):
            self.assertIn(text, body)
        self.assertNotIn("autorizó el usuario", body)

    def test_qa_carry_is_idempotent_when_the_contract_did_not_change(self):
        self.qa_round("review", {"QA-001", "QA-002", "QA-003"})
        before = self.results_file().read_text()
        self.assertEqual(fresh_qa.carry(self.state)["status"], "unchanged")
        self.assertEqual(self.results_file().read_text(), before)
        self.assertNotIn("specCarries", self.state["qaSession"])
        self.edit_spec(("## Out of Scope\n\nNone", "## Out of Scope\n\nReportes históricos"))
        (self.fixture.worktree / self.state["artifacts"]["tickets"]).write_text("reworded tickets")
        self.assertEqual(fresh_qa.carry(self.state)["artifactsChanged"], ["spec", "tickets"])
        carried = self.results_file().read_text()
        again = fresh_qa.carry(self.state)
        self.assertEqual((again["status"], again["carried"]), ("unchanged", ["QA-001", "QA-002", "QA-003"]))
        self.assertEqual(self.results_file().read_text(), carried)
        self.assertEqual(len(self.state["qaSession"]["specCarries"]), 1)

    def assert_carry_blocked(self, pattern, **options):
        entry = json.loads(json.dumps(self.state["qaSession"]))
        results = self.results_file().read_text()
        with self.assertRaisesRegex(RunBlocked, pattern):
            fresh_qa.carry(self.state, **options)
        self.assertEqual((self.state["qaSession"], self.results_file().read_text()), (entry, results))

    def test_qa_carry_refuses_a_changed_row_or_a_new_case(self):
        self.qa_round("review", {"QA-001", "QA-002", "QA-003"})
        self.edit_spec(("| 200 con paradas |", "| 200 con paradas ordenadas |"))
        self.assert_carry_blocked(r"changed or added QA-002; run qa-session --rerun QA-002 ")
        self.edit_spec(("| 200 con paradas ordenadas |", "| 200 con paradas |"),
                       (f"`{qa_examples.RACE_TEST}` |\n", f"`{qa_examples.RACE_TEST}` |\n"
                        "| QA-004 | edge-case | US-002 | API | GET de una ruta vacía | 200 sin paradas | Salida | — |\n"))
        self.assert_carry_blocked(r"changed or added QA-004; run qa-session --rerun QA-004 ")

    def test_qa_carry_refuses_another_commit_or_a_qa_without_row_hashes(self):
        self.qa_round("review", {"QA-001", "QA-002", "QA-003"})
        self.edit_spec(("## Out of Scope\n\nNone", "## Out of Scope\n\nReportes históricos"))
        self.state["qaSession"].pop("qaCaseSha256")
        self.assert_carry_blocked("without per-case hashes")
        self.state["qaSession"]["qaCaseSha256"] = fresh_qa.case_hashes(self.state)
        self.repair("fix-1")
        self.assert_carry_blocked("Code changed since the QA.*qa-rebase.*qa-session --rerun")

    def test_qa_carry_needs_a_finished_qa_with_only_pass_or_waived_cases(self):
        self.qa_round("review", {"QA-001", "QA-002"})
        self.edit_spec(("## Out of Scope\n\nNone", "## Out of Scope\n\nReportes históricos"))
        self.assert_carry_blocked("has not finished QA-003")
        self.qa_round("review", {"QA-001", "QA-002", "QA-003"}, failing={"QA-003"})
        self.assert_carry_blocked("QA-003 FAIL must rerun with qa-session --rerun")
        self.qa_round("other-chat", {"QA-001", "QA-002", "QA-003"})
        self.assert_carry_blocked("another conversation or commit")

        # A waived case carries on the same commit, with the user's waiver still attached.
        path = self.qa_round("review", {"QA-001", "QA-002", "QA-003"})
        data = json.loads(path.read_text())
        data["cases"][1].update(status="WAIVED", waiver={"reason": "ERP caído",
                                                          "userInstruction": "sáltalo, lo veo yo"})
        path.write_text(json.dumps(data))
        self.assertEqual(fresh_qa.carry(self.state)["carried"], ["QA-001", "QA-002", "QA-003"])
        validated = validate_qa_results(self.state, path)
        self.assertEqual({case["id"]: case["status"] for case in validated["cases"]},
                         {"QA-001": "PASS", "QA-002": "WAIVED", "QA-003": "PASS"})
        self.assertEqual(validated["cases"][1]["waiver"]["userInstruction"], "sáltalo, lo veo yo")
        # Code that changes afterwards reruns the waived case instead of inheriting it.
        self.repair("fix-1")
        self.assertEqual(self.rerun("QA-001")["rerun"], ["QA-001", "QA-002"])

    def test_qa_carry_after_manual_revision_needs_and_records_the_users_words(self):
        self.qa_round("review", {"QA-001", "QA-002", "QA-003"})
        self.state["phases"] = [{"phase": "manual-revision", "status": "completed"}]
        self.state["currentPhase"] = "review-convergence"
        self.edit_spec(("## Out of Scope\n\nNone", "## Out of Scope\n\nReportes históricos"))
        self.assert_carry_blocked("after manual revision.*--user-approved")
        self.assert_carry_blocked("after manual revision.*--user-approved", user_approval="  ")
        outcome = fresh_qa.carry(self.state, user_approval="sí, no repitas el QA")
        self.assertEqual(outcome["status"], "carried")
        entry = self.state["qaSession"]
        self.assertEqual((entry["userApproval"], entry["specCarries"][0]["userApproval"]),
                         ("sí, no repitas el QA", "sí, no repitas el QA"))
        _, body = self.publish()
        self.assertIn("lo autorizó el usuario: «sí, no repitas el QA»", body)
        self.checkpoint()

    def test_qa_after_manual_revision_needs_the_users_round(self):
        self.qa_round("review", {"QA-001", "QA-002", "QA-003"})
        self.repair("blocker-fix")
        self.state["currentPhase"] = "review-convergence"
        with self.assertRaisesRegex(RunBlocked, "user allows a round"):
            self.rerun("QA-002")
        catalog = {"agents": [{"agent": "claude", "models": ["sonnet-5-5-1m"], "efforts": ["high"]}]}
        entry, created = self.launch_with({"model": "sonnet-5-5-1m", "effort": "high"}, catalog,
                                          rerun=["QA-002"], user_approval="sí, repite QA-002")
        self.assertEqual((entry["userApproval"], entry["rerun"], len(created)), ("sí, repite QA-002", ["QA-002"], 1))
