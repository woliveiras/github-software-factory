"""Prepare GitHub event context, verify offline, and publish typed results."""

import argparse
import html
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from contract import ROLES, apply_files, read_result, sha
from github import GitHub
from prompt import render
from repair import MARKER, has_maintainer_approval, is_current_pull, prepare_repair


def load(path):
    return json.loads(Path(path).read_text())


def save(path, data):
    Path(path).write_text(json.dumps(data, ensure_ascii=False) + "\n")


def step_output(key, value):
    with Path(os.environ["GITHUB_OUTPUT"]).open("a") as output:
        print(f"{key}={value}", file=output)


def app_changes(files, path_key):
    return any(
        item.get(key, "").startswith(("cmd/todo/", "internal/todo/"))
        for item in files for key in (path_key, "previous_filename")
    )


def smoke_report(file):
    data = load(file)
    if (
        not isinstance(data, dict)
        or set(data) != {"path", "expected_status", "observed_status", "simulation"}
        or data["path"] != "/healthz"
        or data["expected_status"] != 200
        or type(data["observed_status"]) is not int
        or not 100 <= data["observed_status"] <= 599
        or data["observed_status"] == 200
        or type(data["simulation"]) is not bool
    ):
        raise ValueError("Invalid laboratory smoke report")
    return data


def prepare(role, event, api, report=None):
    repository = event["repository"]
    default = repository["default_branch"]
    bot = os.environ.get("FACTORY_BOT_LOGIN", "")
    if role == "repair":
        repair = prepare_repair(event, api, bot)
        if repair:
            repair["task"] = issue_data(api.repo(f"issues/{repair.pop('issue_number')}"))
        return repair
    context = {"role": role, "default": default}
    if role == "issue":
        actor = event["sender"]["login"]
        if event.get("action") != "labeled" or event["label"]["name"] != "agent-ready":
            return None
        number = event["issue"]["number"]
        permission = api.repo(f"collaborators/{actor}/permission")["permission"]
        if permission not in ("admin", "maintain", "write"):
            return None
        issue = api.repo(f"issues/{number}")
        if issue["state"] != "open" or "agent-ready" not in {label["name"] for label in issue["labels"]}:
            return None
        context.update(number=number, branch=f"factory/issue-{number}", task=issue_data(issue))
    elif role in ("review", "qa"):
        pull = event["pull_request"]
        if (
            not bot or pull["user"]["login"] != bot
            or not pull["head"].get("repo")
            or pull["head"]["repo"]["full_name"] != repository["full_name"]
            or pull["base"]["ref"] != default
        ):
            return None
        match = re.fullmatch(r"factory/issue-([1-9][0-9]*)", pull["head"]["ref"])
        if not match:
            return None
        actor = event["sender"]["login"]
        if actor != bot and api.repo(f"collaborators/{actor}/permission")["permission"] not in (
            "admin", "maintain", "write",
        ):
            return None
        number = pull["number"]
        current = api.repo(f"pulls/{number}")
        if current["state"] != "open" or current["head"]["sha"] != pull["head"]["sha"]:
            return None
        if not app_changes(api.pages(f"pulls/{number}/files"), "filename"):
            return None
        diff = api.repo(f"pulls/{number}", accept="application/vnd.github.diff")
        if len(diff.encode()) > 80_000:
            raise ValueError("PR diff is too large for this example")
        issue = api.repo(f"issues/{int(match[1])}")
        context.update(number=number, source=sha(pull["head"]["sha"]), base=sha(pull["base"]["sha"]),
                       diff=diff, task=issue_data(issue))
        return context
    elif role == "incident":
        run = event["workflow_run"]
        if (
            run["conclusion"] != "failure" or run["event"] != "workflow_dispatch"
            or run["name"] != "Laboratory smoke" or run["path"] != ".github/workflows/smoke.yml"
            or run["head_branch"] != default
            or run["head_repository"]["full_name"] != repository["full_name"]
        ):
            return None
        context.update(number=run["id"], source=sha(run["head_sha"]), report=smoke_report(report),
                       url=f"{event['repository']['html_url']}/actions/runs/{run['id']}")
        return context
    elif role == "docs":
        if event["ref"] != f"refs/heads/{default}" or event.get("deleted"):
            return None
        source = sha(event["after"])
        if api.ref(default) != source:
            return None
        context.update(source=source, branch=f"factory/docs-{source}")

    context["base"] = sha(api.ref(default))
    if role == "docs" and context["base"] != context["source"]:
        return None
    previous = api.pull(context["branch"], default)
    if previous and previous["state"] != "open":
        return None
    head = api.ref(context["branch"])
    if head and head != context["base"]:
        commit = api.repo(f"commits/{sha(head)}")
        if not bot or (commit.get("author") or {}).get("login") != bot or not commit["commit"]["message"].startswith("Factory: "):
            raise ValueError("Factory branch contains work that requires maintainer review")
    if previous and (not head or previous["head"]["sha"] != head):
        raise ValueError("Factory PR head changed while preparing the run")
    context["source"] = head or context["base"]
    context["existing"] = head is not None
    context["has_pull"] = previous is not None
    return context


def issue_data(issue):
    return {"number": issue["number"], "title": issue["title"][:500], "body": (issue["body"] or "")[:16_000]}


def plain(text):
    return html.escape(text, quote=False).replace("@", "&#64;")


def upsert_comment(api, number, marker, body):
    endpoint = f"issues/{number}/comments"
    for comment in api.pages(endpoint):
        if comment["user"]["login"] == "github-actions[bot]" and comment["body"].endswith(marker):
            if comment["body"] != body + marker:
                api.repo(f"issues/comments/{comment['id']}", method="PATCH", data={"body": body + marker})
            return
    api.repo(endpoint, method="POST", data={"body": body + marker})


def publish_feedback(role, api, context, result, checks, run_url):
    number = context.get("number")
    labels = {"review": "Code Review", "qa": "QA", "issue": "Issue to Code",
              "incident": "Incident Response", "repair": "Automatic PR repair"}
    body = f"## {labels[role]}\n\n"
    body += plain(result["summary"]) + f"\n\n[Workflow run]({run_url})"
    if role in ("review", "qa"):
        current = api.repo(f"pulls/{number}")
        source = context["source"]
        if current["state"] != "open" or current["head"]["sha"] != source:
            print("The PR changed before publication")
            return
        body += f"\n\nReviewed commit `{source}`."
        for finding in result["findings"]:
            location = f"{finding['path']}:{finding['line']}" if finding["line"] else finding["path"]
            body += f"\n\n- **{plain(location)}** — {plain(finding['message'])}"
        if role == "qa" and result["files"]:
            body += f"\n\nGenerated-test verification: **{checks}**. Download the `qa-patch` artifact from the workflow run."
        upsert_comment(api, number, f"\n\n<!-- factory:{role}:{source} -->", body)
    elif role == "repair":
        require_repair_head(api, context)
        body += f"\n\nAttempted commit `{context['source']}`. [Triggering run]({context['upstream_url']})"
        if not result["files"]:
            body += "\n\nNo patch was proposed. A maintainer can continue on this PR."
        elif checks == "success":
            body += "\n\nCandidate checks passed. See the repair workflow for the commit result."
        else:
            body += "\n\nCandidate checks failed. A maintainer can continue on this PR."
        upsert_comment(api, number, MARKER, body)
    elif role == "issue":
        upsert_comment(api, number, "\n\n<!-- factory:issue-feedback -->", body)
    else:
        marker = f"\n\n<!-- factory:incident:{number} -->"
        body += f"\n\n[Failed smoke test]({context['url']})"
        for issue in api.pages("issues?state=all&creator=github-actions%5Bbot%5D"):
            if "pull_request" not in issue and (issue["body"] or "").endswith(marker):
                if issue["body"] != body + marker:
                    api.repo(f"issues/{issue['number']}", method="PATCH", data={"body": body + marker})
                return
        api.repo("issues", method="POST", data={"title": f"Laboratory smoke failure ({number})", "body": body + marker})


def require_repair_head(api, context):
    pull = api.repo(f"pulls/{context['number']}")
    if not is_current_pull(
        pull, context["repository"], context["default"], context["bot"], context["branch"], context["source"],
    ) or not has_maintainer_approval(api, context["number"]):
        raise RuntimeError("The pull request is no longer eligible for automatic repair")
    return pull


def draft_needed(context, result, approved_files):
    paths = {file["path"] for file in result["files"]}
    if not isinstance(approved_files, list) or any(
        not isinstance(path, str) or path not in paths for path in approved_files
    ):
        raise ValueError("Verified paths must match the agent result")
    if context["role"] == "repair":
        return result["status"] == "ok" and bool(approved_files)
    return result["status"] == "ok" and bool(approved_files or (
        context["existing"] and not context["has_pull"] and context["source"] != context["base"]
    ))


def publish_changes(api, context, result, checks, run_url, approved_files):
    role = context["role"]
    default, branch, source = (context[key] for key in ("default", "branch", "source"))
    if not draft_needed(context, result, approved_files):
        return
    if checks != "success":
        raise RuntimeError("Candidate verification did not succeed")
    if api.ref(default) != context["base"]:
        raise RuntimeError("The default branch changed. Rerun the workflow with current context.")
    if role == "issue":
        issue = api.repo(f"issues/{context['number']}")
        if issue["state"] != "open" or "agent-ready" not in {label["name"] for label in issue["labels"]}:
            raise RuntimeError("The issue is no longer approved for delegation")
    expected = source if context["existing"] else None
    if api.ref(branch) != expected:
        raise RuntimeError("The factory branch moved. Rerun the workflow before publishing.")
    pull = require_repair_head(api, context) if role == "repair" else api.pull(branch, default)
    if pull and pull["state"] != "open":
        raise RuntimeError("The factory pull request has been closed")
    if expected is None:
        api.repo("git/refs", method="POST", data={"ref": f"refs/heads/{branch}", "sha": source})
    files = [item for item in result["files"] if item["path"] in approved_files]
    if files:
        message = f"Factory: repair PR #{context['number']}" if role == "repair" else f"Factory: propose {role} changes"
        api.commit_files(branch, source, files, message)
    if pull:
        print(pull["html_url"])
        return
    number = context.get("number")
    title = f"Implement issue #{number}" if role == "issue" else "Update the Todo API documentation"
    body = plain(result["summary"]) + f"\n\n[Workflow verification]({run_url})"
    if role == "issue":
        body += f"\n\nCloses #{number}"
    pull = api.repo("pulls", method="POST", data={
        "title": title, "body": body, "base": default, "head": branch, "draft": True,
    })
    print(pull["html_url"])


def verify(role, output, source, directory):
    root = Path(source).resolve()
    destination = Path(directory)
    destination.mkdir(parents=True, exist_ok=True)
    if role == "qa" and any((root / item["path"]).exists() for item in output["files"]):
        raise ValueError("QA must propose new test files")
    if role == "repair" and any(not (root / item["path"]).is_file() for item in output["files"]):
        raise ValueError("Repair may only change existing implementation files")
    changed = apply_files(role, output, root)
    if role == "qa" and changed:
        subprocess.run(["git", "add", "--intent-to-add", "--", *changed], cwd=root, check=True)
        with (destination / "qa.patch").open("wb") as patch:
            subprocess.run(["git", "diff", "--", *changed], cwd=root, stdout=patch, check=True)
    needs_tests = role == "issue" and output["status"] == "ok" or role in ("qa", "repair") and changed
    if needs_tests:
        container = os.environ.get("FACTORY_CONTAINER")
        runner = [
            "docker", "run", "--rm", "--network", "none", "--read-only",
            "--tmpfs", "/tmp:rw,exec", "-e", "GOCACHE=/tmp/cache", "-e", "GOTOOLCHAIN=local",
            "-v", f"{root}:/src:ro", "-w", "/src", container,
        ] if container else []
        if changed:
            formatted = subprocess.check_output([*runner, "gofmt", "-l", *changed], cwd=root, text=True)
            if formatted:
                raise ValueError("Run gofmt on the proposed files:\n" + formatted)
        for command in (["go", "vet", "./..."], ["go", "test", "-count=1", "./..."]):
            process = subprocess.run([*runner, *command], cwd=root, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            for line in process.stdout.splitlines():
                print("  " + line)
            process.check_returncode()
    save(destination / "verified.json", changed)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("prepare", "verify", "draft", "publish"))
    parser.add_argument("role", choices=ROLES)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--report")
    parser.add_argument("--source")
    args = parser.parse_args()
    role, directory = args.role, args.directory
    directory.mkdir(parents=True, exist_ok=True)
    if args.command == "prepare":
        api = GitHub(os.environ["GITHUB_REPOSITORY"])
        context = prepare(role, load(os.environ["GITHUB_EVENT_PATH"]), api, args.report)
        step_output("eligible", str(context is not None).lower())
        if context is not None:
            save(directory / "context.json", context)
            (directory / "prompt.md").write_text(render(role, context))
            step_output("source", context["source"])
            step_output("agent_source", context.get("base", context["source"]) if role in ("review", "qa") else context["source"])
        return
    result = read_result(role, directory / "result.json")
    if args.command == "verify":
        verify(role, result, args.source, directory)
        return
    context = load(directory / "context.json")
    if context["role"] != role:
        raise ValueError("Agent context belongs to a different role")
    if args.command == "draft":
        step_output("needed", str(draft_needed(context, result, load(directory / "verified.json"))).lower())
        return
    api = GitHub(os.environ["GITHUB_REPOSITORY"])
    run_url = f"{os.environ['GITHUB_SERVER_URL']}/{api.repository}/actions/runs/{os.environ['GITHUB_RUN_ID']}"
    checks = os.environ["FACTORY_CHECKS"]
    if role in ("issue", "docs", "repair") and os.environ.get("FACTORY_PUBLISH_MODE") == "changes":
        approved_files = load(directory / "verified.json")
        publish_changes(api, context, result, checks, run_url, approved_files)
    elif role != "docs" and (role != "issue" or result["status"] == "needs_input"):
        publish_feedback(role, api, context, result, checks, run_url)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as error:
        sys.exit(str(error))
