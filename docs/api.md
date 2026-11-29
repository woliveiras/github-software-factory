# Todo API

Start the server with `go run ./cmd/todo`. It listens on `127.0.0.1:8080` by default and starts with an empty list. The list resets when the server restarts.

| Method and path | Result |
| --- | --- |
| `GET /healthz` | `200` with `{"status":"ok"}` |
| `POST /todos` | `201` with the new todo and its `Location` header |
| `GET /todos` | `200` with a JSON array ordered by ID |
| `GET /todos/{id}` | `200` with the selected todo |
| `PATCH /todos/{id}` | `200` with the updated todo |
| `DELETE /todos/{id}` | `204` with an empty body |

A todo has a numeric `id`, a `title`, and a boolean `completed` field. Creating a todo requires a nonempty title and starts it in the pending state. A patch can supply a new title, a completion state, or both. Invalid input returns `400`. A valid ID with no matching todo returns `404`. API errors have an `error` string in the JSON body.

```sh
curl -fsS http://127.0.0.1:8080/healthz
curl -fsS -H 'Content-Type: application/json' -d '{"title":"Write a test"}' http://127.0.0.1:8080/todos
curl -fsS -X PATCH -H 'Content-Type: application/json' -d '{"completed":true}' http://127.0.0.1:8080/todos/1
curl -fsS http://127.0.0.1:8080/todos
```
