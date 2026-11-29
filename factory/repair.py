"""Resolve a completed PR check to one authorized repair attempt."""

import json
import re

from contract import authorized_path, sha, validate

MARKER = "\n\n<!-- factory:repair-attempt -->"


def is_current_pull(pull, repository, default, bot, branch, source):
    return bool(
        pull and bot and pull["state"] == "open"
        and pull["user"]["login"] == bot
        and pull["base"]["ref"] == default
        and (pull["head"].get("repo") or {}).get("full_name") == repository
        and pull["head"]["ref"] == branch and pull["head"]["sha"] == source
        and "agent-repair" in {label["name"] for label in pull["labels"]}
    )


def has_maintainer_approval(api, pull_number):
    events = (
        item for item in api.pages(f"issues/{pull_number}/events")
        if item["event"] in ("labeled", "unlabeled") and item["label"]["name"] == "agent-repair"
    )
    approval = max(events, key=lambda item: item["id"], default=None)
    if not approval or approval["event"] != "labeled" or not approval.get("actor"):
        return False
    actor = approval["actor"]["login"]
    return api.repo(f"collaborators/{actor}/permission")["permission"] in ("write", "maintain", "admin")


def latest_pr_run(api, workflow, source):
    response = api.repo(f"actions/workflows/{workflow}/runs?event=pull_request&head_sha={source}&per_page=1")
    return next(iter(response["workflow_runs"]), None)


def evidence_for(api, run, pull, source):
    is_ci = run["path"] == ".github/workflows/ci.yml" and run["name"] == "CI"
    is_review = run["path"] == ".github/workflows/pr.yml" and run["name"] == "Review and QA"
    if is_ci and run["conclusion"] == "failure":
        data = api.run_artifact(run["id"], "go-check-failure", ("go-checks.log",))
        if data and data["go-checks.log"].strip():
            return {"kind": "ci", "failed_check": data["go-checks.log"][-12_000:], "run_id": run["id"]}
    elif (is_ci or is_review) and run["conclusion"] == "success":
        ci = run if is_ci else latest_pr_run(api, "ci.yml", source)
        review_run = run if is_review else latest_pr_run(api, "pr.yml", source)
        if not ci or ci["conclusion"] != "success" or not review_run or review_run["conclusion"] != "success":
            return None
        data = api.run_artifact(review_run["id"], "agent-review", ("context.json", "result.json"))
        if not data:
            return None
        context = json.loads(data["context.json"])
        if context.get("role") != "review" or context.get("number") != pull["number"] or context.get("source") != source:
            return None
        review = validate("review", json.loads(data["result.json"]))
        findings = [
            {**item, "message": item["message"][:2000]}
            for item in review["findings"] if authorized_path("repair", item["path"])
        ]
        if review["status"] == "ok" and findings:
            return {"kind": "review", "findings": findings, "run_id": review_run["id"]}
    return None


def prepare_repair(event, api, bot):
    run = event["workflow_run"]
    repository = event["repository"]
    branch = run["head_branch"]
    match = re.fullmatch(r"factory/issue-([1-9][0-9]*)", branch or "")
    if not match or run["event"] != "pull_request" or (
        (run.get("head_repository") or {}).get("full_name") != repository["full_name"]
    ):
        return None
    default = repository["default_branch"]
    source = sha(run["head_sha"])
    pull = api.pull(branch, default)
    if not is_current_pull(pull, repository["full_name"], default, bot, branch, source):
        return None
    if not has_maintainer_approval(api, pull["number"]):
        return None
    if any(
        item["user"]["login"] == "github-actions[bot]" and item["body"].endswith(MARKER)
        for item in api.pages(f"issues/{pull['number']}/comments")
    ):
        print("This pull request already used its automatic repair attempt")
        return None
    evidence = evidence_for(api, run, pull, source)
    if evidence is None:
        return None
    issue_number = int(match[1])
    evidence_run = int(evidence.pop("run_id"))
    return {
        "role": "repair", "repository": repository["full_name"], "bot": bot,
        "default": default, "number": pull["number"], "branch": branch,
        "source": source, "base": sha(api.ref(default)), "existing": True, "has_pull": True,
        "issue_number": issue_number, "evidence": evidence,
        "upstream_url": f"{repository['html_url']}/actions/runs/{evidence_run}",
    }
