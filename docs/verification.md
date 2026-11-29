# Verification record

Local rehearsal on November 29, 2026, using Codex CLI 0.171.0. The workflow logic was tested with fixture inputs and a fake GitHub adapter. The five role prompts were also exercised with real Codex sessions using local checkouts.

| Role | Observed in the local rehearsal |
| --- | --- |
| Issue to Code | Proposed changes to the list handler and HTTP tests. Formatting, Go vet, and the Go tests passed after application. |
| Code Review | Identified that the seeded predicate returned completed items for `completed=false`. The run also raised missing tests and malformed-query handling in that fixture. A separate run on the corrected diff with tests reported zero findings. |
| QA | Generated HTTP tests with two completed and two pending tasks. The same test passed against the correct handler and failed on the seeded pending-filter regression. |
| Incident Response | Read the controlled `503` report, identified the expected `200`, called out the simulation, and proposed a reproduction. The fixture adapter reused one issue on replay. |
| Documentation | Proposed only `docs/api.md`. All eight generated `curl` commands executed against the proposed API. The lists returned IDs `[1, 2]`, `[1]`, and `[2]` for the unfiltered, completed, and pending cases. Repeating the parameter returned JSON `400`. |

Run the local fixture suite with `python3 -m unittest discover -s factory/tests -v`. Its QA regression case intentionally runs one failing Go test and asserts that the failure came from the pending-filter test. A healthy smoke run returns `200`. A run with `SIMULATE=true` returns `503` and exits with status 1.

Use `python3 factory/live_demo.py .factory/live-demo` to repeat the model rehearsal. The directory contains each prompt and validated output, the QA patches, the smoke report, and summarized evidence. Model findings vary. Inspect the findings and the actual test results separately.

## GitHub-hosted acceptance

The local fixture adapter exercised publication and rerun logic. The GitHub-hosted handoffs still need an authorized laboratory repository configured with a GitHub App and an Actions API key. Verify that labeling the issue creates one draft PR, the App-triggered PR starts CI and agent feedback, a maintainer merge starts Documentation, and an injected smoke failure creates one incident issue across replays. Record the resulting GitHub links and immutable commit IDs.
