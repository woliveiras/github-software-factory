"""Exercise real Codex sessions locally with laboratory fixtures and no GitHub writes."""

import argparse
import json
import os
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from contract import read_result
from prompt import ROOT, render
from tests.fixtures import HANDLER, candidate, copy_source, diff
from workflow import smoke_report, verify


def run_agent(role, name, context, source, results):
    destination = results / name
    destination.mkdir()
    prompt = render(role, context)
    (destination / "prompt.md").write_text(prompt)
    with (destination / "codex.log").open("w") as log:
        subprocess.run([
            "codex", "exec", "--ephemeral", "--sandbox", "read-only",
            "--output-schema", str(ROOT / "schema.json"),
            "--output-last-message", str(destination / "result.json"), "-",
        ], input=prompt, cwd=source, text=True, stdout=log, stderr=subprocess.STDOUT, check=True)
    output = read_result(role, destination / "result.json")
    print(f"{name}: {output['status']}, {len(output['findings'])} findings, {len(output['files'])} files", flush=True)
    return output, destination


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", type=Path, help="Unused output directory, for example .factory/live-demo")
    parser.add_argument("--issue-result", type=Path, help="Reuse a saved result from a real Issue to Code run")
    args = parser.parse_args()
    results = args.results.resolve()
    results.mkdir(parents=True)
    repo = ROOT.parent
    task = (repo / "examples/completed-filter.md").read_text()
    base = copy_source(results / "baseline")
    review_base = copy_source(results / "review-baseline", regression_fixture=True)
    smoke_file = results / "smoke.json"
    smoke = subprocess.run(["python3", "factory/smoke.py", str(smoke_file)], cwd=repo,
                           env={**os.environ, "SIMULATE": "true"})
    if smoke.returncode != 1:
        raise RuntimeError("Expected the fixture to fail")
    with ThreadPoolExecutor(max_workers=3) as pool:
        jobs = {
            "review-correct": pool.submit(run_agent, "review", "review-correct",
                                          {"task": task, "diff": diff(include_tests=True)}, review_base, results),
            "review-regression": pool.submit(run_agent, "review", "review-regression",
                                             {"task": task, "diff": diff(broken=True)}, review_base, results),
            "qa": pool.submit(run_agent, "qa", "qa", {"task": task, "diff": diff(broken=True)}, review_base, results),
            "incident": pool.submit(run_agent, "incident", "incident",
                                    {"report": smoke_report(smoke_file)}, base, results),
        }
        if args.issue_result:
            issue_directory = results / "issue"
            issue_directory.mkdir()
            issue = read_result("issue", args.issue_result)
            (issue_directory / "result.json").write_text(json.dumps(issue) + "\n")
        else:
            issue, issue_directory = run_agent("issue", "issue", {"task": task}, base, results)
        implementation = copy_source(results / "implementation")
        verify("issue", issue, implementation, issue_directory)
        jobs["docs"] = pool.submit(run_agent, "docs", "docs", {"task": task}, implementation, results)
        evidence = {"issue": {"status": issue["status"], "files": [file["path"] for file in issue["files"]]}}
        for name, job in jobs.items():
            output, destination = job.result()
            evidence[name] = {"status": output["status"], "findings": len(output["findings"]),
                              "files": [file["path"] for file in output["files"]]}
            if name == "qa" and output["files"]:
                for broken in (False, True):
                    label = "regression" if broken else "correct"
                    source = copy_source(results / f"qa-{label}", regression_fixture=True)
                    (source / HANDLER).write_text(candidate(broken))
                    try:
                        verify("qa", output, source, destination / label)
                    except subprocess.CalledProcessError as error:
                        if not broken or error.cmd[-4:] != ["go", "test", "-count=1", "./..."]:
                            raise
                        evidence[name][label] = "test failed"
                    else:
                        evidence[name][label] = "passed"
            if name == "docs":
                verify("docs", output, implementation, destination)
        (results / "evidence.json").write_text(json.dumps(evidence, indent=2) + "\n")


if __name__ == "__main__":
    main()
