# GitHub Software Factory

A Go Todo API with Codex roles that run through GitHub Actions. Issue to Code proposes a change, Review and QA return evidence on the pull request, and Documentation proposes a contract update after a maintainer merges. A separate smoke-test run exercises Incident Response. A maintainer can also opt a draft into one automatic repair attempt.

## Run the API and tests

Use Go 1.27, Python 3.11 or later, and Git. The API, fixture tests, and regular GitHub CI run without a model key.

```sh
go run ./cmd/todo
```

In a separate terminal, run `curl -fsS http://127.0.0.1:8080/healthz`. It returns `{"status":"ok"}`. See [the API reference](docs/api.md) for the other endpoints.

```sh
test -z "$(gofmt -l cmd internal)"
go vet ./...
go test -race ./...
python3 -m unittest discover -s factory/tests -v
go run github.com/rhysd/actionlint/cmd/actionlint@v1.7.11
```

The fixture suite applies a sample agent proposal, checks that the same QA test passes on the correct implementation and fails on a seeded regression, and tests feedback and incident deduplication with a fake GitHub adapter. The seeded failure is expected within the test suite.

To replay the original five role prompts with Codex locally, install and authenticate Codex CLI, then run the rehearsal with a new output directory. The original completion filter is already in the current API, so its Issue to Code run may propose no changes.

```sh
python3 factory/live_demo.py .factory/live-demo
```

This writes local prompts, results, and a report. It uses synthetic task content and makes no GitHub writes. Model output varies across runs. Inspect review findings and the two QA outcomes in `.factory/live-demo/evidence.json`.

## Set up a GitHub copy

1. Create a repository from this template, or push a copy into a repository you administer. In the source repository, a repository administrator can enable **Template repository** in **Settings → General**. Use a repository where you can run the experiment and merge a demo PR.
2. Enable Actions and Issues. Create the `agent-ready` label. Add a branch rule for the default branch that requires the CI `test` check after its first run, restricts direct pushes, and uses the review policy for your team.
3. Create a GitHub App, install it only on the laboratory repository, and grant repository permissions **Contents: read and write**, **Pull requests: read and write**, and **Issues: read**. Disable the webhook on the app if unused. Leave the app out of branch-rule bypass lists.
4. In **Settings → Secrets and variables → Actions**, create the entries below. Set `FACTORY_ENABLED` after the other setup steps.

| Kind | Name | Value |
| --- | --- | --- |
| Secret | `OPENAI_API_KEY` | API key used by the Codex Action |
| Secret | `FACTORY_APP_PRIVATE_KEY` | PEM key for the installed GitHub App |
| Variable | `FACTORY_APP_ID` | Numeric app ID |
| Variable | `FACTORY_BOT_LOGIN` | App actor, for example `example-factory[bot]` |
| Variable | `FACTORY_ENABLED` | `true` to enable agent workflows |

Each copy needs its own configuration, including app installation access, secrets, variables, labels, and branch rules. The conventional CI checks run while the agents are disabled. The App opens the draft PRs so that normal PR events can start CI, Review, and QA. Review and QA run on issue branches opened by the configured App in the same repository. The App or a maintainer with write access can trigger another run on that pull request.

## Follow one change through the factory

1. Create an issue using [the list limit brief](examples/todo-limit.md). Apply `agent-ready` with a maintainer account.
2. Open the **Issue to Code** run. A successful proposal opens a draft PR with a link to verification. Check that CI starts and that Review and QA post feedback for the proposed commit. If QA has additional tests, download the `qa-patch` artifact from **Review and QA** and inspect its check result.
3. Review the implementation and evidence. When ready, mark the draft ready for review and merge it under your branch rules. Open the **Documentation** run. If the public contract changed and the existing reference lacks that change, expect a docs-only draft PR.
4. In Actions, manually run **Laboratory smoke** on the default branch with **Simulate a 503** enabled. The fixture starts a loopback-only server and returns a controlled `503` for `GET /healthz`. The failed run hands a small, structured report to **Incident Response**. Check the issue it creates, then rerun **Incident Response** to check that it reuses the same issue.

## Try automatic repair on a draft PR

Create the `agent-repair` label. A maintainer with write access can apply it to an App-owned draft on a `factory/issue-*` branch before its next CI or review run. Use separate fresh drafts to exercise both triggers because each PR records one completed repair attempt.

- **Failed CI.** On an opted-in draft, change the status returned by `GET /healthz` from `http.StatusOK` to `http.StatusCreated` in `internal/todo/handler.go`. After you push, the existing HTTP test should fail. Repair PR reads the failed Go check artifact and tries to restore the expected behavior.
- **Review finding.** On a different opted-in draft, leave the health status code at `200` and change only its JSON body from `{"status":"ok"}` to `{"status":"error"}`. The existing health test checks the HTTP code. CI should pass, and a review finding about the changed response can trigger Repair PR.

The workflow records the attempt on the draft. If the candidate passes the Go checks, the GitHub App adds a commit to the same branch and starts fresh CI, Review, and QA. Failed verification or a request for clarification leaves the branch ready for a maintainer to continue.

## Adapt the factory

Edit the role instructions in [factory/prompts](factory/prompts), the app paths and test commands in [factory/workflow.py](factory/workflow.py), and the write boundaries in [factory/contract.py](factory/contract.py). Update the path filter in the Documentation workflow. The Codex Action returns a structured JSON proposal from a read-only workspace. A separate verification job applies proposed files and runs Go checks in a read-only, network-disabled container. A publisher receives the original result and the verified paths. It checks the current GitHub state before posting feedback or committing files.

An agent result can ask for clarification or contain no changes. An invalid result fails validation. A failed Issue to Code check prevents PR creation. A failed generated QA test is reported on the existing PR for a maintainer to investigate. A rerun can reuse an unchanged draft or recover a bot commit that landed before a failed PR creation. If a maintainer has changed the generated branch, the workflow stops so that work can be reconciled.

See [the verification record](docs/verification.md) for the observed results and the GitHub-hosted steps still to verify.
