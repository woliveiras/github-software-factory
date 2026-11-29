"""Validate agent output before turning data into repository changes."""

import json
import re
from pathlib import Path

ROLES = ("issue", "review", "qa", "incident", "docs", "repair")
MAX_OUTPUT = 200_000
GO_PATH = re.compile(r"(?:cmd/todo|internal/todo)/[a-zA-Z0-9_]+\.go")
QA_PATH = re.compile(r"internal/todo/factory_[a-zA-Z0-9_]+_test\.go")


def sha(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{40}", value):
        raise ValueError("Expected a full Git commit SHA")
    return value


def authorized_path(role, path):
    if role in ("issue", "repair"):
        if role == "repair" and path.endswith("_test.go"):
            return False
        return GO_PATH.fullmatch(path) is not None
    if role == "qa":
        return QA_PATH.fullmatch(path) is not None
    return role == "docs" and path == "docs/api.md"


def validate(role, output):
    if not isinstance(output, dict) or set(output) != {"status", "summary", "findings", "files"}:
        raise ValueError("Invalid agent result fields")
    status = output["status"]
    summary = output["summary"]
    findings = output["findings"]
    files = output["files"]
    if status not in ("ok", "needs_input") or not isinstance(summary, str) or not summary.strip():
        raise ValueError("A valid status and nonempty summary are required")
    if len(summary) > 8000 or not isinstance(findings, list) or len(findings) > 12:
        raise ValueError("Agent report exceeded its limit")
    if not isinstance(files, list) or len(files) > 12:
        raise ValueError("Invalid file list")
    if (status == "needs_input" or role in ("review", "incident")) and files:
        raise ValueError("This result cannot propose files")
    if role != "review" and findings:
        raise ValueError("Only Code Review can return findings")
    for finding in findings:
        if not isinstance(finding, dict) or set(finding) != {"path", "line", "message"}:
            raise ValueError("Invalid review finding")
        if not all(isinstance(finding[key], str) for key in ("path", "message")):
            raise ValueError("Invalid review detail")
        if not finding["path"].strip() or not finding["message"].strip():
            raise ValueError("Review findings must name a file and describe the problem")
        if type(finding["line"]) is not int or finding["line"] < 0:
            raise ValueError("Expected a nonnegative line number")
    seen = set()
    for file in files:
        if not isinstance(file, dict) or set(file) != {"path", "content"}:
            raise ValueError("Invalid proposed file")
        path, content = file["path"], file["content"]
        if not isinstance(path, str) or path in seen or not authorized_path(role, path):
            raise ValueError(f"Unexpected or duplicate file: {path!r}")
        if not isinstance(content, str) or not content.strip() or "\0" in content:
            raise ValueError(f"Expected nonempty text for {path}")
        seen.add(path)
    return output


def read_result(role, path):
    raw = Path(path).read_bytes()
    if len(raw) > MAX_OUTPUT:
        raise ValueError("Agent result is too large")
    return validate(role, json.loads(raw))


def apply_files(role, output, root):
    root = Path(root).resolve()
    changed = []
    for file in validate(role, output)["files"]:
        path = root / file["path"]
        if not path.is_relative_to(root) or any(
            entry.is_symlink() for entry in (path, *path.parents) if entry.is_relative_to(root)
        ):
            raise ValueError(f"Unsafe destination: {file['path']}")
        current = path.read_bytes() if path.exists() else None
        proposed = file["content"].encode()
        if current != proposed:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(proposed)
            changed.append(file["path"])
    return changed
