# Firestore MCP Server

The server permits reads by default. It lists `query_collection`, `get_document`
and `list_collections`. Both write tools require a server policy. Direct calls
and calls from clients with a cached tool list use the same policy.

## Authentication

This server supports multiple authentication methods for Google Cloud Firestore:

1. **Nango OAuth2**: Seamless authentication through Nango services
2. **Service Account Key**: Download a JSON key file from Google Cloud Console
3. **Application Default Credentials**: Use `gcloud auth application-default login`
4. **Environment Variables**: Set `GOOGLE_APPLICATION_CREDENTIALS` to point to your service account key

The server automatically extracts project ID from authentication metadata when using Nango OAuth2.

## Write policy

Leave `FIRESTORE_WRITE_POLICY` unset for read-only access. Give the read
connection a read-only Google identity. Use a separate connection for writes.
Check its effective IAM permissions before you enable it.

To enable writes on a restricted server, set `FIRESTORE_WRITE_POLICY` to a
JSON object. This example contains a placeholder for the key digest.

```json
{
  "connection_id": "dedicated-writer",
  "api_key_sha256": "<64 lowercase hexadecimal characters>",
  "project_id": "demo-test",
  "documents": {
    "users/user123": {
      "allow_create": true,
      "update_fields": ["profile.city"]
    }
  }
}
```

- Set the connection ID to the server session's user ID. Use the SHA-256
  digest of the session API key in UTF-8. Protect the original key as a secret.
  Keep the policy and the key out of tool arguments.
- Use a dedicated, high-entropy key. Sessions without a matching key cannot
  write. An absent or invalid policy disables writes.
- Set `projectId` or `project_id` in the connection metadata. It must match
  the policy. Writes cannot use a fallback project. Only the default database
  is supported. The server rejects the `use_emulator` argument.
- Specify each document path in full. There are no wildcards. Grant creation
  and field updates independently. Both permissions default to off.
  Creation permits all initial fields at that path. Update permissions apply
  only to the listed fields on an existing document.
- To revoke all writes, remove the policy and restart the server. Check
  `tools/list` and verify that a direct write call fails.

## Tools

### query_collection

Query a Firestore collection with filters, ordering, and limits.

**Parameters:**
- `collection_path` (required): Path to the collection (e.g., "users", "projects/123/tasks")
- `filters` (optional): Array of filter objects with:
  - `field`: Field name to filter on
  - `op`: Operator (EQUAL, NOT_EQUAL, LESS_THAN, etc.)
  - `compare_value`: Value to compare against (with type-specific properties)
- `order` (optional): Ordering specification with `orderBy` field and `orderByDirection`
- `limit` (optional): Maximum number of documents to return (default: 10)
- `select_fields` (optional): Comma-separated document field paths to return (e.g. `code,name,accountName,sourceData.code`). When set, only these fields are fetched from Firestore; each document still includes `_id` with the document id. Omit to return full documents.
- `database` (optional): Only `(default)` is supported

**Example:**
```json
{
  "collection_path": "users",
  "filters": [
    {
      "field": "age",
      "op": "GREATER_THAN",
      "compare_value": {"integer_value": 18}
    }
  ],
  "order": {
    "orderBy": "name",
    "orderByDirection": "ASCENDING"
  },
  "limit": 50
}
```

**Field projection example:**
```json
{
  "collection_path": "companies/acme-corp/accounts",
  "filters": [
    {
      "field": "parentCompanyId",
      "op": "EQUAL",
      "compare_value": {"string_value": "acme-corp"}
    }
  ],
  "select_fields": "code,name,accountName,sourceData.code",
  "limit": 2000
}
```

### get_document

Retrieve a single document by its path. Set `include_version` to `true` to
receive `document` and `update_time` separately. Omit it to keep the original
response format.

**Parameters:**
- `document_path` (required): Full path to the document (e.g., "users/user123")
- `database` (optional): Only `(default)` is supported

**Example:**
```json
{
  "document_path": "users/user123"
}
```

### create_document

Supply the approved collection path, a stable document ID and a nonempty
object. Firestore checks that the document does not exist during the write.

```json
{
  "collection_path": "users",
  "document_id": "user123",
  "document_data": {"profile": {"city": "Oslo", "language": "en"}}
}
```

If the ID exists, the tool returns `ALREADY_EXISTS`. Stop and check the
existing document. Do not use a new ID or switch to an update automatically.

### update_document

1. Call `get_document` with `include_version: true`.
2. Check the current value. Copy the exact `update_time` into `expected_update_time`.
3. Supply one existing scalar field of the same type. Use a dotted path for
   a nested field. This example preserves `profile.language`.

```json
{
  "document_path": "users/user123",
  "expected_update_time": "2026-01-01T00:00:00.123456+00:00",
  "document_data": {"profile.city": "Rome"}
}
```

The tool rejects maps, arrays, nulls, missing fields, multiple fields and
type changes. Field segments must start with a letter or underscore and
contain only ASCII letters, digits and underscores. The tool has no merge
switch. It cannot create a missing document.

Write errors set `isError` to `true`. A missing document returns `NOT_FOUND`.
A changed version returns `FAILED_PRECONDITION`. Review the current document
before another attempt. If a write returns `WRITE_FAILED`, check the stored
data before you retry.

### list_collections

List all collections in the database.

**Parameters:**
- `database` (optional): Only `(default)` is supported

## Filter Operators

The following operators are supported for filtering:

- `EQUAL`: Field equals value
- `NOT_EQUAL`: Field does not equal value
- `LESS_THAN`: Field is less than value
- `LESS_THAN_OR_EQUAL`: Field is less than or equal to value
- `GREATER_THAN`: Field is greater than value
- `GREATER_THAN_OR_EQUAL`: Field is greater than or equal to value
- `ARRAY_CONTAINS`: Array field contains value
- `ARRAY_CONTAINS_ANY`: Array field contains any of the values
- `IN`: Field value is in the provided array
- `NOT_IN`: Field value is not in the provided array

## Value Types

### Query Filter Values

When specifying `compare_value` in filters, use the appropriate type property:

- `string_value`: For string comparisons
- `boolean_value`: For boolean comparisons
- `integer_value`: For integer comparisons
- `double_value`: For floating-point comparisons
- `string_array_value`: For array of strings
- `date_value`: For timestamp comparisons (ISO 8601 format)

### Complex Field Types in Documents

Only `create_document` accepts these complex values.

#### Timestamps
```json
{
  "created_at": {
    "_type": "timestamp",
    "_value": "2023-10-23T19:30:16Z"
  }
}
```

#### Document References
```json
{
  "user_id": {
    "_type": "reference",
    "_value": "users/123"
  }
}
```

#### Nested Objects
```json
{
  "profile": {
    "name": "John Doe",
    "settings": {
      "theme": "dark",
      "notifications": true
    }
  }
}
```

## Error Handling

The server includes comprehensive error handling and will return detailed error messages for:

- Authentication failures
- Invalid collection/document paths
- Query syntax errors
- Network connectivity issues
- Permission errors

## Tests

Run `python -m pytest tests/servers/firestore`. The emulator test runs only
when `FIRESTORE_EMULATOR_HOST` is `127.0.0.1:<port>`. It uses anonymous
credentials, project `demo-test` and a unique collection path.

## Development

To run the server locally for development:

```bash
# Install dependencies
pip install google-cloud-firestore

# Run authentication
python main.py auth

# The server will be available through the pfMCP framework
```

## Security Notes

- Always use least-privilege service accounts
- Never commit service account keys to version control
- Use environment variables for sensitive configuration
- Consider using Workload Identity for production deployments

## Examples

### Query users by age and status
```json
{
  "collection_path": "users",
  "filters": [
    {
      "field": "age",
      "op": "GREATER_THAN_OR_EQUAL",
      "compare_value": {"integer_value": 21}
    },
    {
      "field": "status",
      "op": "EQUAL",
      "compare_value": {"string_value": "active"}
    }
  ],
  "order": {
    "orderBy": "created_at",
    "orderByDirection": "DESCENDING"
  },
  "limit": 100
}
```

### Query with timestamp filtering
```json
{
  "collection_path": "orders",
  "filters": [
    {
      "field": "created_at",
      "op": "GREATER_THAN",
      "compare_value": {"date_value": "2023-10-23T00:00:00Z"}
    }
  ],
  "order": {
    "orderBy": "created_at",
    "orderByDirection": "DESCENDING"
  }
}
```

### Get a specific document
```json
{
  "document_path": "projects/project123/tasks/task456"
}
```

### List all collections
```json
{}
```

## Best Practices

### Query Optimization
- **Use appropriate limits**: Set reasonable limits (10-100) for performance
- **Index your fields**: Ensure queried fields have Firestore indexes
- **Filter early**: Apply filters before ordering for better performance
