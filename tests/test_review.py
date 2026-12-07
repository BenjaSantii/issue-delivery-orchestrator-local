import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from issue_delivery_orchestrator.errors import RunBlocked
from issue_delivery_orchestrator.authorship import classify, is_automated
from issue_delivery_orchestrator.review import (
    _is_relevant_bot,
    acknowledge_processed_blocker,
    assert_review_converged,
    express_merge,
    publish_skip_summary,
)


class ReviewFilterTests(unittest.TestCase):
    def test_includes_coderabbit_and_only_x100_blockers(self):
        self.assertTrue(
            _is_relevant_bot(
                {"user": {"login": "coderabbitai[bot]"}, "body": "Concrete issue"}
            )
        )
        self.assertTrue(
            _is_relevant_bot(
                {
                    "user": {"login": "x100-production[bot]"},
                    "body": "🔴 BLOCKERS:\n\n- Broken\n\n🟡 SUGERENCIAS:",
                }
            )
        )
        self.assertFalse(
            _is_relevant_bot(
                {
                    "user": {"login": "x100-production[bot]"},
                    "body": "🔴 BLOCKERS:\n\n- Ninguno.\n\n🟡 SUGERENCIAS:",
                }
            )
        )
        self.assertFalse(
            _is_relevant_bot(
                {
                    "user": {"login": "x100-production[bot]"},
                    "body": (
                        "🔴 BLOCKERS:\n\n"
                        "- No encontré defectos funcionales ni regresiones que "
                        "bloqueen la aprobación.\n\n"
                        "🟡 SUGERENCIAS:"
                    ),
                }
            )
        )
        self.assertFalse(
            _is_relevant_bot(
                {"user": {"login": "x100-production[bot]"}, "body": "Refactor suggestion"}
            )
        )
        self.assertFalse(
            _is_relevant_bot(
                {"user": {"login": "human-reviewer"}, "body": "Please change this"}
            )
        )

    def test_treats_x100_verdict_comments_as_blocker_summaries(self):
        header = (
            "PR #10 — [LOG-1] feat(x): y\n\n## Technical review\n\n"
            "## Review identity\n\n- Intensity: `normal`\n\n"
        )
        self.assertTrue(
            _is_relevant_bot(
                {
                    "user": {"login": "x100-production[bot]"},
                    "body": header
                    + "🔴 BLOCKERS:\n\n- `[a.ts:1]` Broken\n\n"
                    + "🟡 SUGERENCIAS DE DISEÑO Y REFACTOR:\n\n- nit",
                }
            )
        )
        self.assertFalse(
            _is_relevant_bot(
                {
                    "user": {"login": "x100-production[bot]"},
                    "body": header
                    + "🔴 BLOCKERS:\n\n- Ninguno.\n\n"
                    + "🟡 SUGERENCIAS DE DISEÑO Y REFACTOR:\n\n- nit\n\n"
                    + "📝 VEREDICTO FINAL: Aprobar",
                }
            )
        )

    def test_acknowledges_processed_blocker_and_records_decision(self):
        with tempfile.TemporaryDirectory() as raw:
            state = {
                "worktree": raw,
                "runId": "run-1",
                "pr": {"url": "https://github.com/example/repo/pull/10"},
                "reviewAcknowledgements": [],
            }
            client = Mock()
            client.view.return_value = SimpleNamespace(number=10)
            client.issue_comment.return_value = {
                "id": 123,
                "issue_url": "https://api.github.com/repos/example/repo/issues/10",
                "html_url": "https://github.com/example/repo/pull/10#issuecomment-123",
                "user": {"login": "x100-production[bot]"},
                "body": "🔴 BLOCKERS:\n\n- Broken\n\n🟡 SUGERENCIAS:",
            }
            client.add_issue_comment_reaction.return_value = True

            with patch(
                "issue_delivery_orchestrator.review.GitHubClient",
                return_value=client,
            ):
                result = acknowledge_processed_blocker(
                    state,
                    comment_id=123,
                    decision="FIX",
                )
                client.add_issue_comment_reaction.return_value = False
                duplicate = acknowledge_processed_blocker(
                    state,
                    comment_id=123,
                    decision="FIX",
                )
                with self.assertRaises(RunBlocked):
                    acknowledge_processed_blocker(
                        state,
                        comment_id=123,
                        decision="SKIP",
                    )

            self.assertTrue(result["created"])
            self.assertFalse(duplicate["created"])
            self.assertEqual(state["reviewAcknowledgements"][0]["decision"], "FIX")
            self.assertTrue(
                state["reviewAcknowledgements"][0]["reactionCreatedInitially"]
            )
            self.assertTrue(state["reviewAcknowledgements"][0]["reactionPresent"])
            self.assertEqual(client.add_issue_comment_reaction.call_count, 2)
            self.assertTrue(
                (
                    Path(raw)
                    / ".local-runtime/issue-delivery-orchestrator/run-1/state.json"
                ).is_file()
            )

    def test_final_gate_rejects_unresolved_inline_and_unacknowledged_general_blockers(
        self,
    ):
        with tempfile.TemporaryDirectory() as raw:
            state = {
                "worktree": raw,
                "runId": "run-1",
                "pr": {"url": "https://github.com/example/repo/pull/10"},
                "artifacts": {},
            }
            client = Mock()
            client.view.return_value = SimpleNamespace(
                number=10,
                url=state["pr"]["url"],
            )
            client.review_threads.return_value = [
                {
                    "id": "thread-1",
                    "isResolved": False,
                    "comments": {
                        "nodes": [
                            {
                                "databaseId": 456,
                                "url": f"{state['pr']['url']}#discussion_r456",
                                "author": {"login": "coderabbitai[bot]"},
                            }
                        ]
                    },
                }
            ]
            client.has_issue_comment_reaction.return_value = False
            snapshot = {
                "headSha": "abc123",
                "botGeneralComments": [
                    {
                        "id": 123,
                        "html_url": f"{state['pr']['url']}#issuecomment-123",
                        "user": {"login": "x100-production[bot]"},
                    }
                ],
            }

            with (
                patch(
                    "issue_delivery_orchestrator.review.GitHubClient",
                    return_value=client,
                ),
                patch(
                    "issue_delivery_orchestrator.review.review_snapshot",
                    return_value=snapshot,
                ),
            ):
                with self.assertRaisesRegex(
                    RunBlocked,
                    r"1 inline thread\(s\), 1 general blocker\(s\)",
                ):
                    assert_review_converged(state)

            receipt_path = (
                Path(raw)
                / ".local-runtime/issue-delivery-orchestrator/run-1/review/final-gate.json"
            )
            self.assertTrue(receipt_path.is_file())
            self.assertEqual(
                state["artifacts"]["finalReviewGate"],
                ".local-runtime/issue-delivery-orchestrator/run-1/review/final-gate.json",
            )

    def test_final_gate_stops_on_human_threads_and_accepts_acknowledged_general_blocker(
        self,
    ):
        with tempfile.TemporaryDirectory() as raw:
            state = {
                "worktree": raw,
                "runId": "run-1",
                "pr": {"url": "https://github.com/example/repo/pull/10"},
                "artifacts": {},
            }
            client = Mock()
            client.view.return_value = SimpleNamespace(
                number=10,
                url=state["pr"]["url"],
            )
            client.review_threads.return_value = [
                {
                    "id": "thread-human",
                    "isResolved": False,
                    "comments": {
                        "nodes": [
                            {
                                "databaseId": 789,
                                "url": f"{state['pr']['url']}#discussion_r789",
                                "author": {"login": "human-reviewer"},
                            }
                        ]
                    },
                }
            ]
            client.has_issue_comment_reaction.return_value = True
            snapshot = {
                "headSha": "abc123",
                "botGeneralComments": [
                    {
                        "id": 123,
                        "html_url": f"{state['pr']['url']}#issuecomment-123",
                        "user": {"login": "x100-production[bot]"},
                    }
                ],
            }

            with (
                patch(
                    "issue_delivery_orchestrator.review.GitHubClient",
                    return_value=client,
                ),
                patch(
                    "issue_delivery_orchestrator.review.review_snapshot",
                    return_value=snapshot,
                ),
            ):
                with self.assertRaisesRegex(
                    RunBlocked,
                    r"unresolved human feedback .* human-reviewer",
                ):
                    assert_review_converged(state)

            receipt = json.loads(
                (
                    Path(raw)
                    / ".local-runtime/issue-delivery-orchestrator/run-1"
                    / "review/final-gate.json"
                ).read_text()
            )
            self.assertFalse(receipt["passed"])
            self.assertEqual(receipt["pendingInlineThreads"], [])
            self.assertEqual(receipt["pendingGeneralBlockers"], [])
            self.assertEqual(
                [item["author"] for item in receipt["pendingHumanFeedback"]],
                ["human-reviewer"],
            )

    def test_classifies_by_body_marker_not_by_author_login(self):
        codex_under_human_login = {
            "user": {"login": "x100-production"},
            "body": (
                "Codex Code Review\n"
                "Task: SFW-1428 — resolve UI bugs\n\n"
                "🔴 BLOCKERS:\n\n- El contador se rompe al filtrar.\n\n"
                "🟡 SUGERENCIAS:"
            ),
        }
        self.assertTrue(is_automated(codex_under_human_login))
        self.assertEqual(
            classify(codex_under_human_login).signal,
            "body-signature",
        )
        self.assertTrue(_is_relevant_bot(codex_under_human_login))

        codex_under_human_login_without_blockers = {
            "user": {"login": "x100-production"},
            "body": (
                "Codex Code Review\n"
                "Task: SFW-1428 — resolve UI bugs\n\n"
                "🔴 BLOCKERS:\n\n- Ninguno.\n\n🟡 SUGERENCIAS:"
            ),
        }
        self.assertFalse(_is_relevant_bot(codex_under_human_login_without_blockers))

        human_talking_about_bots = {
            "user": {"login": "x100-production"},
            "body": "Ojo que el codex code review de ayer se equivocó acá.",
        }
        self.assertFalse(is_automated(human_talking_about_bots))
        self.assertEqual(classify(human_talking_about_bots).source, "human")

    def test_publishes_summary_only_when_all_pending_feedback_is_skip(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            input_path = root / "skips.json"
            input_path.write_text(
                json.dumps(
                    {
                        "skips": [
                            {
                                "commentId": 123,
                                "title": "Fallback innecesario",
                                "reason": "El flujo vigente ya cubre este caso.",
                            },
                            {
                                "commentId": 456,
                                "title": "Generalización fuera de alcance",
                                "reason": "No existe un requisito actual para soportarla.",
                            },
                        ]
                    }
                )
            )
            state = {
                "worktree": raw,
                "runId": "run-1",
                "pr": {"url": "https://github.com/example/repo/pull/10"},
                "artifacts": {},
                "reviewAcknowledgements": [],
            }
            client = Mock()
            client.view.return_value = SimpleNamespace(
                number=10,
                url=state["pr"]["url"],
            )
            client.review_threads.return_value = [
                {
                    "id": "thread-1",
                    "isResolved": False,
                    "comments": {
                        "nodes": [
                            {
                                "databaseId": 456,
                                "url": f"{state['pr']['url']}#discussion_r456",
                                "author": {"login": "coderabbitai[bot]"},
                            }
                        ]
                    },
                }
            ]
            client.has_issue_comment_reaction.return_value = False
            client.upsert_comment.return_value = (
                f"{state['pr']['url']}#issuecomment-summary"
            )
            snapshot = {
                "headSha": "abc123",
                "botGeneralComments": [
                    {
                        "id": 123,
                        "html_url": f"{state['pr']['url']}#issuecomment-123",
                        "user": {"login": "x100-production[bot]"},
                    }
                ],
            }

            with (
                patch(
                    "issue_delivery_orchestrator.review.GitHubClient",
                    return_value=client,
                ),
                patch(
                    "issue_delivery_orchestrator.review.review_snapshot",
                    return_value=snapshot,
                ),
            ):
                result = publish_skip_summary(state, input_path=input_path)
                client.review_threads.return_value = []
                snapshot["botGeneralComments"] = []
                repeated = publish_skip_summary(state, input_path=input_path)

            self.assertEqual(result["commentIds"], [123, 456])
            self.assertEqual(repeated["commentIds"], [123, 456])
            body = client.upsert_comment.call_args.args[2]
            self.assertIn("Fallback innecesario", body)
            self.assertIn("El flujo vigente ya cubre este caso.", body)
            self.assertIn("issue-delivery-skip-summary:run-1", body)
            self.assertEqual(state["skipSummary"]["commentIds"], [123, 456])
            self.assertEqual(client.upsert_comment.call_count, 2)

    def test_rejects_skip_summary_missing_a_pending_blocker(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            input_path = root / "skips.json"
            input_path.write_text(
                json.dumps(
                    {
                        "skips": [
                            {
                                "commentId": 123,
                                "reason": "No corresponde al alcance.",
                            }
                        ]
                    }
                )
            )
            state = {
                "worktree": raw,
                "runId": "run-1",
                "pr": {"url": "https://github.com/example/repo/pull/10"},
                "artifacts": {},
            }
            client = Mock()
            client.view.return_value = SimpleNamespace(
                number=10,
                url=state["pr"]["url"],
            )
            client.review_threads.return_value = [
                {
                    "id": "thread-1",
                    "isResolved": False,
                    "comments": {
                        "nodes": [
                            {
                                "databaseId": 456,
                                "url": f"{state['pr']['url']}#discussion_r456",
                                "author": {"login": "coderabbitai[bot]"},
                            }
                        ]
                    },
                }
            ]
            client.has_issue_comment_reaction.return_value = False
            snapshot = {
                "headSha": "abc123",
                "botGeneralComments": [
                    {
                        "id": 123,
                        "html_url": f"{state['pr']['url']}#issuecomment-123",
                        "user": {"login": "x100-production[bot]"},
                    }
                ],
            }

            with (
                patch(
                    "issue_delivery_orchestrator.review.GitHubClient",
                    return_value=client,
                ),
                patch(
                    "issue_delivery_orchestrator.review.review_snapshot",
                    return_value=snapshot,
                ),
            ):
                with self.assertRaisesRegex(RunBlocked, r"missing=\[456\]"):
                    publish_skip_summary(state, input_path=input_path)

            client.upsert_comment.assert_not_called()

    def test_rejects_acknowledging_skip_before_public_summary(self):
        with tempfile.TemporaryDirectory() as raw:
            state = {
                "worktree": raw,
                "runId": "run-1",
                "pr": {"url": "https://github.com/example/repo/pull/10"},
                "reviewAcknowledgements": [],
            }
            client = Mock()
            client.view.return_value = SimpleNamespace(number=10)
            client.issue_comment.return_value = {
                "id": 123,
                "issue_url": "https://api.github.com/repos/example/repo/issues/10",
                "html_url": "https://github.com/example/repo/pull/10#issuecomment-123",
                "user": {"login": "x100-production[bot]"},
                "body": "🔴 BLOCKERS:\n\n- Broken\n\n🟡 SUGERENCIAS:",
            }

            with patch(
                "issue_delivery_orchestrator.review.GitHubClient",
                return_value=client,
            ):
                with self.assertRaisesRegex(RunBlocked, "publish-skip-summary"):
                    acknowledge_processed_blocker(
                        state,
                        comment_id=123,
                        decision="SKIP",
                    )

            client.add_issue_comment_reaction.assert_not_called()

    def test_final_gate_rejects_legacy_skip_without_public_summary(self):
        with tempfile.TemporaryDirectory() as raw:
            state = {
                "worktree": raw,
                "runId": "run-1",
                "pr": {"url": "https://github.com/example/repo/pull/10"},
                "artifacts": {},
                "reviewAcknowledgements": [
                    {
                        "commentId": 123,
                        "commentUrl": (
                            "https://github.com/example/repo/pull/10#issuecomment-123"
                        ),
                        "decision": "SKIP",
                    }
                ],
            }
            client = Mock()
            client.view.return_value = SimpleNamespace(
                number=10,
                url=state["pr"]["url"],
            )
            client.review_threads.return_value = []
            snapshot = {"headSha": "abc123", "botGeneralComments": []}

            with (
                patch(
                    "issue_delivery_orchestrator.review.GitHubClient",
                    return_value=client,
                ),
                patch(
                    "issue_delivery_orchestrator.review.review_snapshot",
                    return_value=snapshot,
                ),
            ):
                with self.assertRaisesRegex(
                    RunBlocked,
                    r"1 unpublished SKIP acknowledgement\(s\)",
                ):
                    assert_review_converged(state)


if __name__ == "__main__":
    unittest.main()


class ExpressMergeTests(unittest.TestCase):
    SHA = "a" * 40

    def _state(self, raw: str, lane: str = "express") -> dict:
        spec = Path(raw) / "spec.md"
        spec.write_text(f"Spec ID: SPEC-LOG-1\nLane: {lane}\n\n# Title\n")
        return {
            "worktree": raw,
            "runId": "run-1",
            "status": "completed_preserved",
            "pr": {"url": "https://github.com/example/repo/pull/10"},
            "artifacts": {"spec": "spec.md"},
            "phases": [{"phase": "review-convergence", "status": "completed"}],
        }

    def _pr(self, **changes) -> dict:
        pr = {
            "number": 10,
            "url": "https://github.com/example/repo/pull/10",
            "state": "OPEN",
            "isDraft": False,
            "baseRefName": "test",
            "headRefOid": self.SHA,
            "mergeable": "MERGEABLE",
            "latestReviews": [],
            "statusCheckRollup": [
                {"name": "build", "status": "COMPLETED", "conclusion": "SUCCESS"},
                {"context": "ci/legacy", "state": "SUCCESS"},
            ],
        }
        pr.update(changes)
        return pr

    def _run(self, state: dict, pr: dict, gate: Mock | None = None):
        client = Mock()
        client.pr_target = "test"
        client.merge_readiness.return_value = pr
        with (
            patch("issue_delivery_orchestrator.review.GitHubClient", return_value=client),
            patch("issue_delivery_orchestrator.review.head_sha", return_value=self.SHA),
            patch(
                "issue_delivery_orchestrator.review.assert_review_converged",
                gate or Mock(return_value={"passed": True}),
            ),
        ):
            result = express_merge(state)
        return client, result

    def test_squash_merges_with_every_gate_green_and_records_receipt(self):
        with tempfile.TemporaryDirectory() as raw:
            state = self._state(raw)
            client, receipt = self._run(state, self._pr())
            client.squash_merge.assert_called_once_with(10, self.SHA)
            self.assertEqual(receipt["method"], "squash")
            self.assertEqual(state["expressMerge"]["headSha"], self.SHA)

    def test_blocks_when_lane_is_not_express(self):
        with tempfile.TemporaryDirectory() as raw:
            state = self._state(raw, lane="small")
            with self.assertRaisesRegex(RunBlocked, "Lane: express"):
                self._run(state, self._pr())

    def test_blocks_before_review_convergence_checkpoint(self):
        with tempfile.TemporaryDirectory() as raw:
            state = self._state(raw)
            state["phases"] = []
            with self.assertRaisesRegex(RunBlocked, "review-convergence"):
                self._run(state, self._pr())

    def test_blocks_on_pending_user_decision(self):
        with tempfile.TemporaryDirectory() as raw:
            state = self._state(raw)
            state["status"] = "needs_user_decision"
            with self.assertRaisesRegex(RunBlocked, "NEEDS_USER_DECISION"):
                self._run(state, self._pr())

    def test_blocks_when_live_review_gate_is_dirty(self):
        with tempfile.TemporaryDirectory() as raw:
            state = self._state(raw)
            gate = Mock(side_effect=RunBlocked("Final review gate found unresolved"))
            client = Mock()
            with (
                patch("issue_delivery_orchestrator.review.GitHubClient", return_value=client),
                patch("issue_delivery_orchestrator.review.assert_review_converged", gate),
            ):
                with self.assertRaisesRegex(RunBlocked, "unresolved"):
                    express_merge(state)
            client.squash_merge.assert_not_called()

    def test_blocks_without_merging_on_each_failed_pr_condition(self):
        cases = {
            "concluded FAILURE": {"statusCheckRollup": [
                {"name": "build", "status": "COMPLETED", "conclusion": "FAILURE"}]},
            "is IN_PROGRESS": {"statusCheckRollup": [
                {"name": "build", "status": "IN_PROGRESS", "conclusion": ""}]},
            "no checks": {"statusCheckRollup": []},
            "differs from the verified HEAD": {"headRefOid": "b" * 40},
            "requested changes": {"latestReviews": [
                {"author": {"login": "maria"}, "state": "CHANGES_REQUESTED"}]},
            "draft": {"isDraft": True},
            "not test": {"baseRefName": "main"},
            "mergeable=CONFLICTING": {"mergeable": "CONFLICTING"},
            "not OPEN": {"state": "MERGED"},
        }
        for message, change in cases.items():
            with self.subTest(message), tempfile.TemporaryDirectory() as raw:
                state = self._state(raw)
                client = Mock()
                client.pr_target = "test"
                client.merge_readiness.return_value = self._pr(**change)
                with (
                    patch("issue_delivery_orchestrator.review.GitHubClient", return_value=client),
                    patch("issue_delivery_orchestrator.review.head_sha", return_value=self.SHA),
                    patch(
                        "issue_delivery_orchestrator.review.assert_review_converged",
                        Mock(return_value={"passed": True}),
                    ),
                ):
                    with self.assertRaisesRegex(RunBlocked, message):
                        express_merge(state)
                client.squash_merge.assert_not_called()
                self.assertNotIn("expressMerge", state)

    def test_bot_change_requests_do_not_block(self):
        with tempfile.TemporaryDirectory() as raw:
            state = self._state(raw)
            pr = self._pr(latestReviews=[
                {"author": {"login": "coderabbitai[bot]"}, "state": "CHANGES_REQUESTED"}])
            client, _ = self._run(state, pr)
            client.squash_merge.assert_called_once()
