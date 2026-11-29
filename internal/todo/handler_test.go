package todo

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"slices"
	"strings"
	"sync"
	"testing"
)

func request(t *testing.T, handler http.Handler, method, path, body string, want int) *httptest.ResponseRecorder {
	t.Helper()
	response := httptest.NewRecorder()
	handler.ServeHTTP(response, httptest.NewRequest(method, path, strings.NewReader(body)))
	if response.Code != want {
		t.Fatalf("%s %s returned %d, want %d. Body %s", method, path, response.Code, want, response.Body)
	}
	return response
}

func TestLifecycle(t *testing.T) {
	handler := NewHandler()
	request(t, handler, "GET", "/healthz", "", 200)
	empty := request(t, handler, "GET", "/todos", "", 200)
	if strings.TrimSpace(empty.Body.String()) != "[]" {
		t.Fatalf("expected an empty JSON array, got %s", empty.Body)
	}
	created := request(t, handler, "POST", "/todos", `{"title":" Write tests "}`, 201)
	if created.Header().Get("Location") != "/todos/1" {
		t.Fatalf("unexpected Location header: %s", created.Header().Get("Location"))
	}
	request(t, handler, "PATCH", "/todos/1", `{"completed":true}`, 200)
	response := request(t, handler, "GET", "/todos/1", "", 200)
	var item Todo
	if err := json.Unmarshal(response.Body.Bytes(), &item); err != nil {
		t.Fatal(err)
	}
	if item != (Todo{ID: 1, Title: "Write tests", Completed: true}) {
		t.Fatalf("unexpected todo: %+v", item)
	}
	request(t, handler, "DELETE", "/todos/1", "", 204)
	request(t, handler, "GET", "/todos/1", "", 404)
	request(t, handler, "DELETE", "/todos/1", "", 404)
}

func TestListByCompletion(t *testing.T) {
	handler := NewHandler()
	request(t, handler, "POST", "/todos", `{"title":"First"}`, 201)
	request(t, handler, "POST", "/todos", `{"title":"Second"}`, 201)
	request(t, handler, "POST", "/todos", `{"title":"Third"}`, 201)
	request(t, handler, "PATCH", "/todos/2", `{"completed":true}`, 200)
	first := Todo{ID: 1, Title: "First"}
	second := Todo{ID: 2, Title: "Second", Completed: true}
	third := Todo{ID: 3, Title: "Third"}

	for _, tc := range []struct {
		name string
		path string
		want []Todo
	}{
		{"unfiltered", "/todos", []Todo{first, second, third}},
		{"completed", "/todos?completed=true", []Todo{second}},
		{"pending", "/todos?completed=false", []Todo{first, third}},
		{"limited in ID order", "/todos?limit=2", []Todo{first, second}},
		{"completed before limit", "/todos?limit=1&completed=true", []Todo{second}},
		{"pending before limit", "/todos?completed=false&limit=2", []Todo{first, third}},
		{"maximum limit", "/todos?limit=100", []Todo{first, second, third}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			response := request(t, handler, "GET", tc.path, "", 200)
			var items []Todo
			if err := json.Unmarshal(response.Body.Bytes(), &items); err != nil {
				t.Fatal(err)
			}
			if !slices.Equal(items, tc.want) {
				t.Fatalf("got %+v, want %+v", items, tc.want)
			}
		})
	}

	for _, query := range []string{
		"completed=",
		"completed",
		"completed=true&completed=true",
		"completed=true&completed=false",
		"completed=yes",
		"completed=1",
		"completed=%zz",
		"limit=",
		"limit",
		"limit=1&limit=1",
		"limit=1&%6Cimit=2",
		"limit=%zz",
		"limit=abc",
		"limit=1.5",
		"limit=%2B1",
		"limit=-1",
		"limit=%201",
		"limit=0",
		"limit=101",
		"limit=999999999999999999999",
	} {
		t.Run(query, func(t *testing.T) {
			response := request(t, handler, "GET", "/todos?"+query, "", 400)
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
		})
	}
}

func TestListWithLimitAndNoMatches(t *testing.T) {
	handler := NewHandler()
	request(t, handler, "POST", "/todos", `{"title":"Pending"}`, 201)
	response := request(t, handler, "GET", "/todos?completed=true&limit=1", "", 200)
	if strings.TrimSpace(response.Body.String()) != "[]" {
		t.Fatalf("expected an empty JSON array, got %s", response.Body)
	}
}

func TestInvalidInput(t *testing.T) {
	handler := NewHandler()
	request(t, handler, "POST", "/todos", `{"title":" "}`, 400)
	request(t, handler, "POST", "/todos", `{"title":"x"} {}`, 400)
	request(t, handler, "POST", "/todos", `{"title":"x","extra":1}`, 400)
	request(t, handler, "GET", "/todos/bad", "", 400)
	request(t, handler, "PATCH", "/todos/1", `{}`, 400)
	request(t, handler, "PATCH", "/todos/1", `{"title":"x"}`, 404)
}

func TestConcurrentCreates(t *testing.T) {
	handler := NewHandler()
	var workers sync.WaitGroup
	for range 16 {
		workers.Add(1)
		go func() {
			defer workers.Done()
			response := httptest.NewRecorder()
			handler.ServeHTTP(response, httptest.NewRequest("POST", "/todos", strings.NewReader(`{"title":"Task"}`)))
			if response.Code != 201 {
				t.Errorf("create returned %d", response.Code)
			}
		}()
	}
	workers.Wait()
	response := request(t, handler, "GET", "/todos", "", 200)
	var items []Todo
	if err := json.Unmarshal(response.Body.Bytes(), &items); err != nil {
		t.Fatal(err)
	}
	if len(items) != 16 {
		t.Fatalf("got %d todos, want 16", len(items))
	}
	for index, item := range items {
		if item.ID != uint64(index+1) {
			t.Fatalf("unexpected ID %d at position %d", item.ID, index)
		}
	}
}
