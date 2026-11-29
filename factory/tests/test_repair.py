import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from contract import validate
from fixtures import HANDLER, candidate, copy_source, result
from repair import MARKER
from test_factory import BASE, HEAD, ISSUE, REPO, RUN, FakeGitHub
from workflow import prepare, publish_changes, publish_feedback, verify

BOT = "factory[bot]"
BRANCH = "factory/issue-1"


class GitHubRepairFixture(FakeGitHub):
    def __init__(self):
        super().__init__()
        self.refs[BRANCH] = HEAD
        self.pr = {
            "number": 2, "state": "open", "html_url": "draft-pr",
            "user": {"login": BOT}, "base": {"ref": "main"},
            "head": {"repo": REPO, "ref": BRANCH, "sha": HEAD},
            "labels": [{"name": "agent-repair"}],
        }
        self.events = [{"id": 1, "event": "labeled", "label": {"name": "agent-repair"},
                        "actor": {"login": "maintainer"}}]
        self.ci = {"id": 10, "name": "CI", "path": ".github/workflows/ci.yml", "conclusion": "success"}
        self.review = {"id": 11, "name": "Review and QA", "path": ".github/workflows/pr.yml", "conclusion": "success"}
        self.files = {}

    def repo(self, endpoint, **kwargs):
        if endpoint.startswith("actions/workflows/ci.yml/runs?"):
            return {"workflow_runs": [self.ci]}
        if endpoint.startswith("actions/workflows/pr.yml/runs?"):
            return {"workflow_runs": [self.review]}
        return super().repo(endpoint, **kwargs)

    def pages(self, endpoint):
        if endpoint == "issues/2/events":
            return iter(self.events)
        return super().pages(endpoint)

    def run_artifact(self, run_id, name, filenames):
        return self.files.get((run_id, name))

    def workflow_event(self, upstream):
        return {"repository": REPO, "workflow_run": {
            **upstream, "event": "pull_request", "head_sha": HEAD,
            "head_branch": BRANCH, "head_repository": REPO,
        }}

    def review_finding(self, path=HANDLER):
        self.files[(11, "agent-review")] = {
            "context.json": json.dumps({"role": "review", "number": 2, "source": HEAD}),
            "result.json": json.dumps(result("Found an error.", findings=[
                {"path": path, "line": 1, "message": "The filter returns a completed item."},
            ])),
        }


class RepairTest(unittest.TestCase):
    def setUp(self):
        self.github = GitHubRepairFixture()
        environment = patch.dict(os.environ, {"FACTORY_BOT_LOGIN": BOT})
        environment.start()
        self.addCleanup(environment.stop)

    def prepare(self, upstream):
        return prepare("repair", self.github.workflow_event(upstream), self.github)

    def test_routes_a_failed_pr_go_check(self):
        self.github.ci["conclusion"] = "failure"
        self.github.files[(10, "go-check-failure")] = {"go-checks.log": "FAIL TestLifecycle: expected 200"}
        context = self.prepare(self.github.ci)
        self.assertEqual(context["evidence"]["kind"], "ci")
        self.assertIn("TestLifecycle", context["evidence"]["failed_check"])
        self.assertEqual(context["task"]["number"], ISSUE["number"])

    def test_unrelated_ci_failures_and_push_runs_do_not_start_an_agent(self):
        self.github.ci["conclusion"] = "failure"
        self.assertIsNone(self.prepare(self.github.ci))
        self.github.files[(10, "go-check-failure")] = {"go-checks.log": "FAIL"}
        event = self.github.workflow_event(self.github.ci)
        event["workflow_run"]["event"] = "push"
        self.assertIsNone(prepare("repair", event, self.github))

    def test_waits_for_both_reviews_and_green_ci_in_either_order(self):
        self.github.review_finding()
        for upstream in (self.github.ci, self.github.review):
            with self.subTest(upstream=upstream["name"]):
                context = self.prepare(upstream)
                self.assertEqual(context["evidence"]["kind"], "review")
                self.assertTrue(context["upstream_url"].endswith("/11"))
        self.github.ci["conclusion"] = "failure"
        self.assertIsNone(self.prepare(self.github.review))

    def test_stale_head_unapproved_label_and_out_of_scope_finding_skip(self):
        self.github.review_finding("factory/tests/fixtures.py")
        self.assertIsNone(self.prepare(self.github.review))
        self.github.review_finding()
        self.github.pr["head"]["sha"] = BASE
        self.assertIsNone(self.prepare(self.github.review))
        self.github.pr["head"]["sha"] = HEAD
        self.github.events[0]["actor"]["login"] = "contributor"
        self.assertIsNone(self.prepare(self.github.review))
        self.github.events[0]["actor"]["login"] = "maintainer"
        self.github.pr["labels"] = []
        self.assertIsNone(self.prepare(self.github.review))

    def test_records_the_attempt_before_publishing_to_the_same_pr(self):
        self.github.review_finding()
        context = self.prepare(self.github.review)
        proposal = result("Fixed the filter.", [(HANDLER, candidate())])
        publish_feedback("repair", self.github, context, proposal, "success", RUN)
        self.assertTrue(self.github.comments[0]["body"].endswith(MARKER))
        self.assertIsNone(self.prepare(self.github.ci))
        publish_changes(self.github, context, proposal, "success", RUN, [HANDLER])
        self.assertEqual(self.github.commits, 1)
        self.assertEqual(self.github.pr["number"], 2)

    def test_publication_rejects_failed_verification_and_an_unlabeled_pr(self):
        self.github.review_finding()
        context = self.prepare(self.github.review)
        proposal = result("Fixed the filter.", [(HANDLER, candidate())])
        with self.assertRaisesRegex(RuntimeError, "verification"):
            publish_changes(self.github, context, proposal, "failure", RUN, [HANDLER])
        self.github.pr["labels"] = []
        with self.assertRaisesRegex(RuntimeError, "no longer eligible"):
            publish_changes(self.github, context, proposal, "success", RUN, [HANDLER])
        self.assertEqual(self.github.commits, 0)

    def test_only_existing_application_files_can_be_repaired(self):
        with self.assertRaises(ValueError):
            validate("repair", result("Skip the test.", [("internal/todo/handler_test.go", "package todo")]))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = copy_source(root / "source", regression_fixture=True)
            proposal = result("New file.", [("internal/todo/new.go", "package todo")])
            with self.assertRaisesRegex(ValueError, "existing"):
                verify("repair", proposal, source, root / "output")
            repaired = result("Use the correct filter.", [(HANDLER, candidate())])
            verify("repair", repaired, source, root / "output")
            self.assertEqual(json.loads((root / "output/verified.json").read_text()), [HANDLER])


if __name__ == "__main__":
    unittest.main()
