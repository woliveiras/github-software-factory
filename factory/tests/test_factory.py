import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from contract import apply_files, read_result, validate
from fixtures import HANDLER, QA, ROOT, candidate, copy_source, fake, result
from workflow import draft_needed, prepare, publish_changes, publish_feedback, smoke_report, verify

BASE, HEAD = "a" * 40, "b" * 40
RUN = "https://github.com/example/factory/actions/runs/99"
REPO = {"default_branch": "main", "full_name": "example/factory", "html_url": "https://github.com/example/factory"}
ISSUE = {"number": 1, "state": "open", "title": "Filter todos", "body": "Accept true and false.",
         "labels": [{"name": "agent-ready"}]}


class FakeGitHub:
    def __init__(self):
        self.refs = {"main": BASE}
        self.comments = []
        self.issues = []
        self.pr = None
        self.commits = 0

    def ref(self, branch):
        return self.refs.get(branch)

    def pull(self, branch, default):
        return self.pr

    def repo(self, endpoint, method="GET", data=None, **kwargs):
        if endpoint == "collaborators/maintainer/permission":
            return {"permission": "write"}
        if endpoint == "collaborators/contributor/permission":
            return {"permission": "read"}
        if endpoint == "issues/1":
            return ISSUE
        if endpoint == f"commits/{HEAD}":
            return {"author": {"login": "factory[bot]"}, "commit": {"message": "Factory: propose issue changes"}}
        if endpoint == "git/refs" and method == "POST":
            self.refs[data["ref"].removeprefix("refs/heads/")] = data["sha"]
            return
        if endpoint == "pulls" and method == "POST":
            self.pr = {**data, "state": "open", "head": {"sha": HEAD}, "html_url": "draft-pr"}
            return self.pr
        if endpoint == "pulls/2":
            return self.pr or {"state": "open", "head": {"sha": HEAD}}
        if endpoint == "issues/2/comments" and method == "POST":
            self.comments.append({"id": 1, "user": {"login": "github-actions[bot]"}, **data})
            return
        if endpoint == "issues" and method == "POST":
            self.issues.append({"number": 3, **data})
            return
        raise AssertionError((endpoint, method, data))

    def pages(self, endpoint):
        if endpoint == "issues/2/comments":
            return iter(self.comments)
        if endpoint.startswith("issues?"):
            return iter(self.issues)
        raise AssertionError(endpoint)

    def commit_files(self, branch, expected, files, message):
        assert self.refs[branch] == expected
        self.refs[branch] = HEAD
        self.commits += 1


class FactoryTest(unittest.TestCase):
    def test_issue_permission_and_idempotent_draft(self):
        api = FakeGitHub()
        event = {"repository": REPO, "sender": {"login": "maintainer"}, "action": "labeled",
                 "issue": ISSUE, "label": {"name": "triage"}}
        self.assertIsNone(prepare("issue", event, api))
        event["label"]["name"] = "agent-ready"
        with patch.dict(os.environ, {"FACTORY_BOT_LOGIN": "factory[bot]"}):
            context = prepare("issue", event, api)
            proposal = fake("issue")
            publish_changes(api, context, proposal, "success", RUN, [HANDLER, QA])
            self.assertTrue(api.pr["draft"])
            self.assertIn("Closes #1", api.pr["body"])
            next_context = prepare("issue", event, api)
            publish_changes(api, next_context, proposal, "success", RUN, [])
            self.assertEqual(api.commits, 1)
            api.pr = None
            next_context = prepare("issue", event, api)
            self.assertTrue(draft_needed(next_context, proposal, []))
            publish_changes(api, next_context, proposal, "success", RUN, [])
            self.assertEqual(api.commits, 1)
            self.assertTrue(api.pr["draft"])

    def test_review_rechecks_app_pr_after_maintainer_update(self):
        api = FakeGitHub()
        bot = "factory[bot]"
        event = {"repository": REPO, "sender": {"login": "contributor"}, "pull_request": {
            "number": 2, "user": {"login": bot},
            "head": {"repo": REPO, "ref": "factory/issue-1", "sha": HEAD},
            "base": {"ref": "main", "sha": BASE},
        }}
        with patch.dict(os.environ, {"FACTORY_BOT_LOGIN": bot}):
            self.assertIsNone(prepare("review", event, api))
            event["sender"]["login"] = "maintainer"
            with patch.object(api, "pages", return_value=iter([{"filename": HANDLER}])):
                original = api.repo

                def read(endpoint, **kwargs):
                    if kwargs.get("accept") == "application/vnd.github.diff":
                        return "fixture diff"
                    return original(endpoint, **kwargs)

                with patch.object(api, "repo", side_effect=read):
                    self.assertEqual(prepare("review", event, api)["source"], HEAD)

    def test_review_feedback_and_stale_head(self):
        api = FakeGitHub()
        context = {"number": 2, "source": HEAD}
        for _ in range(2):
            publish_feedback("review", api, context, fake("review", broken=True), "success", RUN)
        self.assertEqual(len(api.comments), 1)
        self.assertIn("completed=false includes", api.comments[0]["body"])
        self.assertEqual(fake("review")["findings"], [])
        publish_feedback("review", api, {"number": 2, "source": BASE}, fake("review"), "success", RUN)
        self.assertEqual(len(api.comments), 1)

    def test_smoke_report_and_incident_deduplication(self):
        api = FakeGitHub()
        event = {"repository": REPO, "workflow_run": {
            "id": 99, "head_sha": BASE, "conclusion": "failure", "event": "workflow_dispatch",
            "name": "Laboratory smoke", "path": ".github/workflows/smoke.yml",
            "head_branch": "main", "head_repository": REPO}}
        with tempfile.TemporaryDirectory() as temp:
            report = Path(temp) / "smoke.json"
            command = [sys.executable, "factory/smoke.py", str(report)]
            self.assertEqual(subprocess.run(command, cwd=ROOT, env={**os.environ, "SIMULATE": "true"}).returncode, 1)
            self.assertEqual(smoke_report(report)["observed_status"], 503)
            context = prepare("incident", event, api, report)
            for _ in range(2):
                publish_feedback("incident", api, context, fake("incident"), "success", RUN)
            self.assertEqual(len(api.issues), 1)
            self.assertIn("returned 503", api.issues[0]["body"])
            self.assertIn(RUN, api.issues[0]["body"])

    def test_generated_tests_distinguish_the_regression(self):
        for broken in (False, True):
            with self.subTest(broken=broken), tempfile.TemporaryDirectory() as temp:
                source = copy_source(Path(temp) / "source", regression_fixture=True)
                (source / HANDLER).write_text(candidate(broken))
                output = Path(temp) / "results"
                if broken:
                    with self.assertRaises(subprocess.CalledProcessError) as failure:
                        verify("qa", fake("qa"), source, output)
                    self.assertEqual(failure.exception.cmd[-4:], ["go", "test", "-count=1", "./..."])
                    self.assertIn("TestFactoryFilter", failure.exception.output)
                else:
                    verify("qa", fake("qa"), source, output)
                self.assertIn(QA, (output / "qa.patch").read_text())

    def test_issue_and_docs_output(self):
        with tempfile.TemporaryDirectory() as temp:
            source = copy_source(Path(temp) / "source", regression_fixture=True)
            verify("issue", fake("issue"), source, Path(temp) / "issue")
            verify("docs", fake("docs"), source, Path(temp) / "docs")
            docs = (source / "docs/api.md").read_text()
            self.assertIn("completed=false", docs)
            self.assertIn("`400`", docs)

    def test_invalid_outputs(self):
        for role, path in (("issue", ".github/workflows/ci.yml"), ("qa", HANDLER),
                           ("docs", HANDLER), ("review", QA), ("incident", QA)):
            with self.subTest(role=role), self.assertRaises(ValueError):
                validate(role, result("Invalid scope", [(path, "invalid")]))
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            result_path = root / "result.json"
            result_path.write_text(json.dumps({"status": "ok"}))
            with self.assertRaises(ValueError):
                read_result("issue", result_path)
            (root / "internal").symlink_to(root, target_is_directory=True)
            with self.assertRaises(ValueError):
                apply_files("issue", fake("issue"), root)


if __name__ == "__main__":
    unittest.main()
