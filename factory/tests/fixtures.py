"""Build small, repeatable fixtures from the checked-in application."""

import difflib
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REGRESSION_SOURCE = Path(__file__).resolve().parent / "testdata" / "todo"
HANDLER = "internal/todo/handler.go"
QA = "internal/todo/factory_filter_test.go"
FIX = """func (s *store) list(w http.ResponseWriter, r *http.Request) {
	var filter *bool
	for part := range strings.SplitSeq(r.URL.RawQuery, "&") {
		key, value, _ := strings.Cut(part, "=")
		name, err := url.QueryUnescape(key)
		if err != nil || name != "completed" {
			continue
		}
		value, err = url.QueryUnescape(value)
		if err != nil || filter != nil || (value != "true" && value != "false") {
			fail(w, http.StatusBadRequest, "completed must be true or false")
			return
		}
		checked := value == "true"
		filter = &checked
	}
	s.mu.Lock()
	items := make([]Todo, 0, len(s.todos))
	for id := uint64(1); id <= s.nextID; id++ {
		if item, ok := s.todos[id]; ok && (filter == nil || item.Completed == *filter) {
			items = append(items, item)
		}
	}
	s.mu.Unlock()
	writeJSON(w, http.StatusOK, items)
}

"""
TESTS = '''package todo

import (
	"encoding/json"
	"testing"
)

func TestFactoryFilter(t *testing.T) {
	handler := NewHandler()
	request(t, handler, "POST", "/todos", `{"title":"pending"}`, 201)
	request(t, handler, "POST", "/todos", `{"title":"done"}`, 201)
	request(t, handler, "PATCH", "/todos/2", `{"completed":true}`, 200)
	for _, tc := range []struct {
		path  string
		count int
		first uint64
	}{
		{"/todos", 2, 1},
		{"/todos?ignored=%ZZ", 2, 1},
		{"/todos?completed=true", 1, 2},
		{"/todos?completed=false", 1, 1},
	} {
		response := request(t, handler, "GET", tc.path, "", 200)
		var items []Todo
		if err := json.Unmarshal(response.Body.Bytes(), &items); err != nil {
			t.Fatal(err)
		}
		if len(items) != tc.count || items[0].ID != tc.first {
			t.Errorf("%s returned %+v", tc.path, items)
		}
	}
	for _, query := range []string{"", "invalid", "%ZZ", "true&completed=false"} {
		response := request(t, handler, "GET", "/todos?completed="+query, "", 400)
		var body map[string]string
		if err := json.Unmarshal(response.Body.Bytes(), &body); err != nil || body["error"] == "" {
			t.Fatalf("expected JSON error for %q, got %s", query, response.Body)
		}
	}
}
'''


def candidate(broken=False):
    original = (REGRESSION_SOURCE / HANDLER).read_text()
    start = original.index("func (s *store) list(")
    end = original.index("func getID(", start)
    implementation = FIX
    if broken:
        implementation = implementation.replace("filter == nil || item.Completed == *filter",
                                                    "filter == nil || !*filter || item.Completed")
    fixture = original[:start] + implementation + original[end:]
    if '\t"net/url"\n' not in fixture:
        fixture = fixture.replace('\t"net/http"\n', '\t"net/http"\n\t"net/url"\n', 1)
    return fixture


def copy_source(destination, *, regression_fixture=False):
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=True)
    if regression_fixture:
        shutil.copytree(REGRESSION_SOURCE, destination, dirs_exist_ok=True)
    else:
        for name in ("cmd", "internal", "docs"):
            shutil.copytree(ROOT / name, destination / name)
        shutil.copyfile(ROOT / "go.mod", destination / "go.mod")
    subprocess.run(["git", "init", "-q", destination], check=True)
    subprocess.run(["git", "add", "."], cwd=destination, check=True)
    subprocess.run(["git", "-c", "user.name=Factory fixture", "-c", "user.email=fixture@example.invalid",
                    "-c", "commit.gpgsign=false", "commit", "-qm", "Fixture baseline"], cwd=destination, check=True)
    return destination


def diff(broken=False, include_tests=False):
    original = (REGRESSION_SOURCE / HANDLER).read_text()
    changes = list(difflib.unified_diff(original.splitlines(keepends=True),
                                        candidate(broken).splitlines(keepends=True),
                                        fromfile=f"a/{HANDLER}", tofile=f"b/{HANDLER}"))
    if include_tests:
        changes.extend(difflib.unified_diff([], TESTS.splitlines(keepends=True),
                                            fromfile="/dev/null", tofile=f"b/{QA}"))
    return "".join(changes)


def result(summary, files=(), findings=(), status="ok"):
    return {"status": status, "summary": summary, "findings": list(findings),
            "files": [{"path": path, "content": content} for path, content in files]}


def fake(role, broken=False):
    if role == "issue":
        return result("Added the filter and HTTP tests.", [(HANDLER, candidate()), (QA, TESTS)])
    if role == "qa":
        return result("Exercise pending and completed items through HTTP.", [(QA, TESTS)])
    if role == "review":
        findings = [{"path": HANDLER, "line": 0,
                     "message": "completed=false includes completed tasks as well as pending tasks."}] if broken else []
        return result("Reviewed the filter diff.", findings=findings)
    if role == "incident":
        return result("GET /healthz expected 200 and returned 503. The report identifies a simulated failure. "
                      "High confidence for the laboratory fixture. Run the smoke probe with injection enabled.")
    docs = (ROOT / "docs/api.md").read_text()
    docs += ("\nFilter the list with `GET /todos?completed=true` or `GET /todos?completed=false`. "
             "An empty, repeated, or invalid value returns `400`.\n")
    return result("Documented the filter and its validation.", [("docs/api.md", docs)])
