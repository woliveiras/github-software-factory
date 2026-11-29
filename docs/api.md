# Todo API

Start the server with `go run ./cmd/todo`. It listens on `127.0.0.1:8080` by default. Use `-addr` to change the listen address. The server starts with an empty list and stores todos in memory until it restarts.

| Method and path | Result |
| --- | --- |
| `GET /healthz` | `200` with `{"status":"ok"}` |
| `POST /todos` | `201` with the new todo and a `Location` header containing `/todos/{id}` |
| `GET /todos` | `200` with a JSON array ordered by ascending ID. Supports the optional `completed` query parameter. |
| `GET /todos/{id}` | `200` with the selected todo |
| `PATCH /todos/{id}` | `200` with the updated todo |
| `DELETE /todos/{id}` | `204` with an empty body |

The `GET` routes also accept `HEAD`, which returns the corresponding status and headers with an empty body.

## List todos

Omit `completed` to list all todos. Use `completed=true` for completed todos or `completed=false` for pending todos. All three forms return `[]` when there are no matches. Other query parameters are ignored.

Supply `completed` at most once. Its decoded value must be exactly `true` or `false`, in lowercase. Missing or empty values, invalid URL encoding in the value, and repeated occurrences return `400` with `{"error":"completed must be supplied once as true or false"}`. Repeating the same value also returns `400`.

## Create and update todos

A todo has a numeric `id`, a string `title`, and a boolean `completed` field. Creating a todo requires a title and sets `completed` to `false`. A patch requires at least one non-null field, `title` or `completed`. Omitted and null patch fields leave their current values in place. The server trims leading and trailing whitespace from titles and rejects titles that are empty after trimming.

Create and patch requests accept a single JSON object of up to 4,096 bytes. Malformed JSON, unknown fields, and extra JSON values return `400`.

## Errors

An ID must be a positive base-10 integer that fits in an unsigned 64-bit value. Invalid IDs return `400`. Requests with otherwise valid input for an ID that does not exist return `404`. Errors returned by the todo handlers use `Content-Type: application/json` and contain an `error` string.

## Examples

Run these commands in order against a freshly started server so the created todo has ID `1`.

```sh
curl -fsS http://127.0.0.1:8080/healthz
curl -fsS -i -H 'Content-Type: application/json' -d '{"title":"Write a test"}' http://127.0.0.1:8080/todos
curl -fsS 'http://127.0.0.1:8080/todos?completed=false'
curl -fsS -X PATCH -H 'Content-Type: application/json' -d '{"completed":true}' http://127.0.0.1:8080/todos/1
curl -fsS 'http://127.0.0.1:8080/todos?completed=true'
curl -fsS http://127.0.0.1:8080/todos
curl -fsS http://127.0.0.1:8080/todos/1
curl -fsS -X DELETE http://127.0.0.1:8080/todos/1
```
