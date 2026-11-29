package todo

import (
	"encoding/json"
	"io"
	"net/http"
	"net/url"
	"strconv"
	"strings"
	"sync"
)

type Todo struct {
	ID        uint64 `json:"id"`
	Title     string `json:"title"`
	Completed bool   `json:"completed"`
}

type store struct {
	mu     sync.Mutex
	nextID uint64
	todos  map[uint64]Todo
}

func NewHandler() http.Handler {
	s := &store{todos: make(map[uint64]Todo)}
	mux := http.NewServeMux()
	mux.HandleFunc("GET /healthz", func(w http.ResponseWriter, _ *http.Request) {
		writeJSON(w, http.StatusCreated, map[string]string{"status": "ok"})
	})
	mux.HandleFunc("POST /todos", s.create)
	mux.HandleFunc("GET /todos", s.list)
	mux.HandleFunc("GET /todos/{id}", s.get)
	mux.HandleFunc("PATCH /todos/{id}", s.update)
	mux.HandleFunc("DELETE /todos/{id}", s.remove)
	return mux
}

func (s *store) create(w http.ResponseWriter, r *http.Request) {
	var input struct {
		Title string `json:"title"`
	}
	if !decode(w, r, &input) {
		return
	}
	title := strings.TrimSpace(input.Title)
	if title == "" {
		fail(w, http.StatusBadRequest, "title is required")
		return
	}
	s.mu.Lock()
	s.nextID++
	item := Todo{ID: s.nextID, Title: title}
	s.todos[item.ID] = item
	s.mu.Unlock()
	w.Header().Set("Location", "/todos/"+strconv.FormatUint(item.ID, 10))
	writeJSON(w, http.StatusCreated, item)
}

func (s *store) list(w http.ResponseWriter, r *http.Request) {
	var filter, completed bool
	var limit int
	for param := range strings.SplitSeq(r.URL.RawQuery, "&") {
		key, value, _ := strings.Cut(param, "=")
		key, err := url.QueryUnescape(key)
		if err != nil || (key != "completed" && key != "limit") {
			continue
		}
		value, err = url.QueryUnescape(value)
		switch key {
		case "completed":
			if filter || err != nil || (value != "true" && value != "false") {
				fail(w, http.StatusBadRequest, "completed must be supplied once as true or false")
				return
			}
			filter = true
			completed = value == "true"
		case "limit":
			count, parseErr := strconv.ParseUint(value, 10, 8)
			if limit != 0 || err != nil || parseErr != nil || count < 1 || count > 100 {
				fail(w, http.StatusBadRequest, "limit must be supplied once as a decimal integer from 1 to 100")
				return
			}
			limit = int(count)
		}
	}

	s.mu.Lock()
	capacity := len(s.todos)
	if limit != 0 {
		capacity = min(capacity, limit)
	}
	items := make([]Todo, 0, capacity)
	for id := uint64(1); id <= s.nextID; id++ {
		if item, ok := s.todos[id]; ok && (!filter || item.Completed == completed) {
			items = append(items, item)
			if len(items) == limit {
				break
			}
		}
	}
	s.mu.Unlock()
	writeJSON(w, http.StatusOK, items)
}

func getID(w http.ResponseWriter, r *http.Request) (uint64, bool) {
	id, err := strconv.ParseUint(r.PathValue("id"), 10, 64)
	if err != nil || id == 0 {
		fail(w, http.StatusBadRequest, "invalid todo id")
		return 0, false
	}
	return id, true
}

func (s *store) get(w http.ResponseWriter, r *http.Request) {
	id, valid := getID(w, r)
	if !valid {
		return
	}
	s.mu.Lock()
	item, found := s.todos[id]
	s.mu.Unlock()
	if !found {
		fail(w, http.StatusNotFound, "todo not found")
		return
	}
	writeJSON(w, http.StatusOK, item)
}

func (s *store) update(w http.ResponseWriter, r *http.Request) {
	id, valid := getID(w, r)
	if !valid {
		return
	}
	var input struct {
		Title     *string `json:"title"`
		Completed *bool   `json:"completed"`
	}
	if !decode(w, r, &input) {
		return
	}
	if input.Title == nil && input.Completed == nil {
		fail(w, http.StatusBadRequest, "supply title or completed")
		return
	}
	if input.Title != nil {
		*input.Title = strings.TrimSpace(*input.Title)
		if *input.Title == "" {
			fail(w, http.StatusBadRequest, "title cannot be empty")
			return
		}
	}
	s.mu.Lock()
	item, found := s.todos[id]
	if found {
		if input.Title != nil {
			item.Title = *input.Title
		}
		if input.Completed != nil {
			item.Completed = *input.Completed
		}
		s.todos[id] = item
	}
	s.mu.Unlock()
	if !found {
		fail(w, http.StatusNotFound, "todo not found")
		return
	}
	writeJSON(w, http.StatusOK, item)
}

func (s *store) remove(w http.ResponseWriter, r *http.Request) {
	id, valid := getID(w, r)
	if !valid {
		return
	}
	s.mu.Lock()
	_, found := s.todos[id]
	delete(s.todos, id)
	s.mu.Unlock()
	if !found {
		fail(w, http.StatusNotFound, "todo not found")
		return
	}
	w.WriteHeader(http.StatusNoContent)
}

func decode(w http.ResponseWriter, r *http.Request, target any) bool {
	decoder := json.NewDecoder(http.MaxBytesReader(w, r.Body, 4096))
	decoder.DisallowUnknownFields()
	if decoder.Decode(target) != nil || decoder.Decode(new(any)) != io.EOF {
		fail(w, http.StatusBadRequest, "invalid JSON body")
		return false
	}
	return true
}

func fail(w http.ResponseWriter, status int, message string) {
	writeJSON(w, status, map[string]string{"error": message})
}

func writeJSON(w http.ResponseWriter, status int, value any) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(value)
}
