# Filter todos by completion

Add an optional `completed` query parameter to `GET /todos`.

- `completed=true` includes only completed todos.
- `completed=false` includes only pending todos.
- An empty, repeated, or invalid value returns `400` with a JSON error.
- Requests without the parameter preserve the existing response and ordering.
- Cover all four behaviors with HTTP tests, including both completion states in the test data.
