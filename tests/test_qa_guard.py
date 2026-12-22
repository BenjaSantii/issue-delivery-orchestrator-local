import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import test_fresh_qa
from issue_delivery_orchestrator import fresh_qa

GUARD = Path(__file__).resolve().parents[1] / "hooks" / "qa_guard.py"


class QaGuardTests(unittest.TestCase):
    def setUp(self):
        test_fresh_qa.FreshQATests.setUp(self)
        self.root = self.fixture.root
        self.worktree = self.fixture.worktree
        self.chats = Path(tempfile.mkdtemp())
        prompt = fresh_qa.qa_prompt(self.state, fresh_qa.snapshot(self.state), ["http://localhost:3000"],
                                    host="paseo")
        self.qa = self.chat("qa", [{"type": "text", "text": prompt}])

    def chat(self, name, content):
        path = self.chats / f"{name}.jsonl"
        rows = [{"type": "system"}, {"type": "user", "message": {"role": "user", "content": content}}]
        path.write_text("".join(json.dumps(row) + "\n" for row in rows))
        return path

    def reason(self, tool, values, transcript=None):
        event = {"transcript_path": str(transcript or self.qa), "cwd": str(self.worktree),
                 "tool_name": tool, "tool_input": values}
        result = subprocess.run([sys.executable, "-I", str(GUARD)], input=json.dumps(event),
                                capture_output=True, text=True, check=True)
        if not result.stdout:
            return None
        decision = json.loads(result.stdout)["hookSpecificOutput"]
        self.assertEqual(decision["permissionDecision"], "deny")
        return decision["permissionDecisionReason"]

    def test_qa_cannot_change_the_repository_or_publish(self):
        for command in ("git push", "cd apps && git -C /x push origin HEAD", "bash -c 'git commit -m x'",
                        "git stash", "git checkout -- a.ts", "gh pr comment 4 --body x",
                        "python3 /p/scripts/issue-delivery LOG-1 checkpoint --phase manual-revision",
                        "python3 /p/scripts/issue-delivery LOG-1 publish-run"):
            with self.subTest(command=command):
                self.assertIn("chat de QA", self.reason("Bash", {"command": command}) or "")

    def test_qa_keeps_the_commands_it_needs(self):
        for command in ("git status --short", "git log --oneline -3", "git stash list", "git rev-parse HEAD",
                        "git diff HEAD~1", "gh pr view 4", "node run/validation/qa/scripts/case.mjs",
                        "python3 /p/scripts/issue-delivery LOG-1 status", "ls digit push"):
            with self.subTest(command=command):
                self.assertIsNone(self.reason("Bash", {"command": command}))

    def test_qa_writes_only_inside_its_run(self):
        self.assertIsNone(self.reason("Write", {"file_path": str(self.root / "validation/qa-results.json")}))
        outside = Path.home() / "repo" / "apps" / "a.ts"
        self.assertIn("fuera de la carpeta del run", self.reason("Edit", {"file_path": str(outside)}))
        self.assertIn("fuera de la carpeta", self.reason("NotebookEdit", {"notebook_path": str(outside)}))

    def test_sub_agents_of_the_qa_follow_the_same_limits(self):
        folder = self.chats / "qa" / "subagents"
        folder.mkdir(parents=True)
        child = folder / "agent-1.jsonl"
        child.write_text(json.dumps({"type": "user", "message": {"content": "Ejecuta QA-001"}}) + "\n")
        self.assertIsNotNone(self.reason("Bash", {"command": "git push"}, child))

    def test_other_chats_are_never_limited(self):
        quoted = [{"type": "tool_result", "content": self.qa.read_text()}]
        for chat in (self.chat("impl", "Entrega LOG-1"), self.chat("quoted", quoted), self.chats / "missing.jsonl"):
            with self.subTest(chat=chat.name):
                self.assertIsNone(self.reason("Bash", {"command": "git push"}, chat))


if __name__ == "__main__":
    unittest.main()
