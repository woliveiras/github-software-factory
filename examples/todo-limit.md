# Limit the number of todos returned

Add an optional `limit` query parameter to `GET /todos`.

- Accept one value containing only decimal digits, from 1 to 100 inclusive.
- Return at most that many todos, in their existing ID order. Apply the `completed` filter before counting toward the limit.
- With no `limit`, preserve the existing response. A query with no matches returns an empty JSON array.
- An empty, repeated, malformed, nonnumeric, or out-of-range limit returns HTTP `400` with a JSON `error` field.
- Add HTTP tests that cover the new behavior, including a list with both completed and pending todos.
