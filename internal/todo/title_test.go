package todo

import (
	"encoding/json"
	"net/http"
	"strings"
	"testing"
)

func TestTitleLength(t *testing.T) {
	handler := NewHandler()
	createdTitle := strings.Repeat("界", 120)
	updatedTitle := strings.Repeat("é", 120)
	overlongTitle := strings.Repeat("界", 121)

	for _, tc := range []struct {
		name   string
		method string
		path   string
		body   string
		status int
		want   Todo
	}{
		{"create at limit", "POST", "/todos", `{"title":" ` + createdTitle + ` "}`, http.StatusCreated, Todo{ID: 1, Title: createdTitle}},
		{"create over limit", "POST", "/todos", `{"title":" ` + overlongTitle + ` "}`, http.StatusBadRequest, Todo{}},
		{"patch at limit", "PATCH", "/todos/1", `{"title":" ` + updatedTitle + ` "}`, http.StatusOK, Todo{ID: 1, Title: updatedTitle}},
		{"patch over limit", "PATCH", "/todos/1", `{"title":" ` + overlongTitle + ` ","completed":true}`, http.StatusBadRequest, Todo{}},
		{"read after rejected patch", "GET", "/todos/1", "", http.StatusOK, Todo{ID: 1, Title: updatedTitle}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			response := request(t, handler, tc.method, tc.path, tc.body, tc.status)
			if tc.status == http.StatusBadRequest {
				if got := response.Header().Get("Content-Type"); got != "application/json" {
					t.Fatalf("unexpected Content-Type: %q", got)
				}
				var body map[string]string
				if err := json.Unmarshal(response.Body.Bytes(), &body); err != nil {
					t.Fatal(err)
				}
				if body["error"] == "" {
					t.Fatalf("expected a JSON error message, got %s", response.Body)
				}
				return
			}
			var item Todo
			if err := json.Unmarshal(response.Body.Bytes(), &item); err != nil {
				t.Fatal(err)
			}
			if item != tc.want {
				t.Fatalf("got %+v, want %+v", item, tc.want)
			}
		})
	}
}
