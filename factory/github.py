"""Small, testable adapter for the GitHub REST and GraphQL APIs."""

import base64
import io
import json
import subprocess
import zipfile
from urllib.parse import quote


class GitHub:
    def __init__(self, repository):
        self.repository = repository
        self.root = f"repos/{repository}"

    def api(self, endpoint, method="GET", data=None, accept=None):
        args = ["gh", "api", "--method", method, endpoint]
        if accept:
            args += ["-H", f"Accept: {accept}"]
        if data is not None:
            args += ["--input", "-"]
        result = subprocess.run(
            args, input=json.dumps(data) if data is not None else None,
            text=True, capture_output=True,
        )
        if result.returncode:
            detail = result.stderr.strip() or "GitHub API request failed"
            raise RuntimeError(f"{method} {endpoint}: {detail}")
        if result.stdout:
            return result.stdout if accept == "application/vnd.github.diff" else json.loads(result.stdout)
        return None

    def repo(self, endpoint, **kwargs):
        return self.api(f"{self.root}/{endpoint}", **kwargs)

    def pages(self, endpoint):
        separator = "&" if "?" in endpoint else "?"
        for page in range(1, 101):
            items = self.repo(f"{endpoint}{separator}per_page=100&page={page}")
            yield from items
            if len(items) < 100:
                return
        raise RuntimeError("Too many GitHub API pages")

    def ref(self, branch):
        # matching-refs returns an empty array for a branch that does not exist.
        ref = f"refs/heads/{branch}"
        entries = self.repo(f"git/matching-refs/heads/{quote(branch, safe='/')}")
        return next((item["object"]["sha"] for item in entries if item["ref"] == ref), None)

    def pull(self, branch, default):
        owner = self.repository.split("/")[0]
        endpoint = f"pulls?state=all&head={quote(f'{owner}:{branch}')}&base={quote(default)}"
        return next(self.pages(endpoint), None)

    def run_artifact(self, run_id, name, filenames):
        response = self.repo(f"actions/runs/{int(run_id)}/artifacts?name={quote(name)}")
        artifacts = [item for item in response["artifacts"] if not item["expired"] and item["name"] == name]
        if not artifacts:
            return None
        artifact = max(artifacts, key=lambda item: item["id"])
        if artifact["size_in_bytes"] > 250_000:
            raise ValueError("Repair evidence archive is too large")
        endpoint = f"{self.root}/actions/artifacts/{artifact['id']}/zip"
        result = subprocess.run(["gh", "api", "--allow-escape-sequences", endpoint], capture_output=True)
        if result.returncode:
            raise RuntimeError(f"GET {endpoint}: {result.stderr.decode(errors='replace').strip()}")
        try:
            with zipfile.ZipFile(io.BytesIO(result.stdout)) as archive:
                if sorted(archive.namelist()) != sorted(filenames):
                    raise ValueError("Unexpected files in repair evidence archive")
                if any(archive.getinfo(name).file_size > 200_000 for name in filenames):
                    raise ValueError("Uncompressed repair evidence is too large")
                return {name: archive.read(name).decode(errors="replace") for name in filenames}
        except zipfile.BadZipFile as error:
            raise ValueError("Invalid repair evidence archive") from error

    def commit_files(self, branch, expected, files, message):
        query = """
        mutation($input: CreateCommitOnBranchInput!) {
          createCommitOnBranch(input: $input) { commit { oid } }
        }
        """
        additions = [
            {"path": item["path"], "contents": base64.b64encode(item["content"].encode()).decode()}
            for item in files
        ]
        response = self.api("graphql", method="POST", data={"query": query, "variables": {"input": {
            "branch": {"repositoryNameWithOwner": self.repository, "branchName": branch},
            "expectedHeadOid": expected,
            "message": {"headline": message},
            "fileChanges": {"additions": additions},
        }}})
        if response.get("errors") or not response.get("data", {}).get("createCommitOnBranch"):
            raise RuntimeError("GitHub rejected the commit. Check the branch head and token permissions.")
