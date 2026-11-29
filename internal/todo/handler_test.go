package todo

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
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
