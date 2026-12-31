# Google Cloud CLI tools (loopback worker)

These tools run in `src/servers/google_worker.py`. This worker listens on
`127.0.0.1` only and is never added to the public router. The parent service
checks the caller, then sends one job with a short-lived access token for the
caller's service account. This package does not look up credentials.

| Tool | Access | What it does |
|---|---|---|
| `gcloud_read` | read | Read-only `gcloud` commands. |
| `bq_read` | read | Read-only `bq` commands. |
| `gcs_read_object` | read | Read one Cloud Storage object. Off by default. |
| `gcloud_run` | write | `gcloud` commands that change resources. |

## `gcs_read_object`

Arguments: `bucket`, `object`, and optional `generation` (a number).

**Off by default.** Set `GCS_READ_OBJECT_ENABLED=true` in the environment of the
worker process to turn it on. Without it, the tool is not listed and a call is
refused (HTTP 400) before any request to Google. Any other value keeps it off.

The tool calls the `read_object` tool of Google's Cloud Storage MCP server
(`https://storage.googleapis.com/storage/mcp`) with the job's access token.

- **Names.** The tool refuses empty names, `..`, `.` or empty path parts,
  wildcards (`*`, `[`, `]`), `?`, `#`, backslash, control characters, and
  ambiguous `%` escapes. It does not read buckets, lists or patterns.
- **Size.** Google's limit is 8 MiB. A larger object returns
  `{"error": "The object is larger than 8 MiB. This tool cannot read it."}`.
  The tool also limits the response it accepts from Google.
- **Result.**
  - Text objects return a `text` content item.
  - A PDF or other file returns an MCP `resource` item with `uri`,
    `mimeType` and a base64 `blob`. An image returns an `image` item.
  - The result has no other fields.
- **Errors.** A refused request returns `{"rejected": true, "reason": ...}`.
  Google messages such as `No such object` return `{"error": ...}`. An
  HTTP error from Google (such as 403) returns `{"error": "Google HTTP 403
  PERMISSION_DENIED: <Google message>"}` (at most 300 characters, token
  removed), and writes one stderr line `gcs_read_object google_error
  status=... reason=... message=...`. A network failure returns `Google request
  failed: <exception name>`. A bad Google reply gives the generic HTTP 400.
- **Access.** Google checks IAM on every call. The service account needs
  `roles/mcp.toolUser` on the project and `storage.objects.get` on the
  bucket. The Cloud Storage API must be on in the project. The token scope
  `cloud-platform` works. Other scopes were not tested.
- **No bucket allowlist here.** This package does not know which buckets a
  caller may read. The caller that sends the job must check this before it
  sends the job. Use IAM on the service account as a second limit.
- **Reply check.** The tool checks Google's reply at run time. It expects a
  `resource` with a base64 `blob` and a `mimeType` (or an `image`, or text). If
  the shape differs, the caller gets `{"error": "... unexpected format ..."}`
  and no data. This protects the caller if Google changes the reply.
- **Timeout.** 50 seconds, like the other tools.
- **Live test.** `tests/servers/google_worker/test_gcs_read_object_live.py`
  runs only when `GCS_LIVE_TEST_TOKEN` (an access token) and
  `GCS_LIVE_TEST_OBJECT` (`bucket/object`) are set. It only reads and never
  prints the token or the content.
