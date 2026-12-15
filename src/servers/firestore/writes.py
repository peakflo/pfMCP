"""Opt-in Firestore writes. Only server configuration can grant access."""

from datetime import datetime
import hashlib
import hmac
import logging
import os
from typing import Annotated, Any, Literal

from google.api_core import exceptions
from pydantic import BaseModel, ConfigDict, Field, ValidationError

logger = logging.getLogger("firestore")

# Accept only unquoted field paths. A literal dot in a key is ambiguous here.
FieldPath = Annotated[
    str, Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*$")
]
Segment = Annotated[str, Field(pattern=r"^[^/\s]+$")]


class StrictModel(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)


class Permissions(StrictModel):
    allow_create: bool = False
    update_fields: list[FieldPath] = Field(default_factory=list)


class WritePolicy(StrictModel):
    connection_id: str = Field(min_length=1)
    api_key_sha256: str = Field(pattern="^[a-f0-9]{64}$")
    project_id: str = Field(min_length=1)
    documents: dict[str, Permissions]


def write_policy(connection_id, api_key) -> WritePolicy | None:
    """Recheck on each call, including calls from clients with cached tools."""
    raw = os.getenv("FIRESTORE_WRITE_POLICY")
    if not raw or not isinstance(api_key, str) or not api_key:
        return None
    try:
        policy = WritePolicy.model_validate_json(raw)
    except ValidationError:
        logger.error("Invalid FIRESTORE_WRITE_POLICY. Writes disabled.")
        return None

    # The session path includes a connection ID. It alone is not proof of access.
    if policy.connection_id != connection_id or not hmac.compare_digest(
        policy.api_key_sha256, hashlib.sha256(api_key.encode()).hexdigest()
    ):
        return None
    return policy


class CreateDocument(StrictModel):
    collection_path: str
    document_id: Segment
    document_data: dict[str, Any] = Field(min_length=1)
    database: Literal["(default)"] = "(default)"

    @property
    def document_path(self):
        return f"{self.collection_path}/{self.document_id}"


class UpdateDocument(StrictModel):
    document_path: str
    document_data: dict[FieldPath, str | bool | int | float] = Field(
        min_length=1, max_length=1
    )
    expected_update_time: str = Field(min_length=1)
    database: Literal["(default)"] = "(default)"


class WriteError(ValueError):
    """Safe to return to the MCP caller."""


def authorize_write(policy, name, arguments):
    if not policy:
        raise WriteError("PERMISSION_DENIED")
    model = CreateDocument if name == "create_document" else UpdateDocument
    try:
        request = model.model_validate(arguments)
    except ValidationError:
        raise WriteError("INVALID_ARGUMENT") from None

    parts = request.document_path.split("/")
    if len(parts) % 2 or any(p in {"", ".", ".."} for p in parts):
        raise WriteError("INVALID_ARGUMENT")
    permissions = policy.documents.get(request.document_path)
    if permissions:
        if isinstance(request, CreateDocument) and permissions.allow_create:
            return request
        if (
            isinstance(request, UpdateDocument)
            and next(iter(request.document_data)) in permissions.update_fields
        ):
            return request
    raise WriteError("PERMISSION_DENIED")


def update_field(client, ref, request: UpdateDocument):
    snapshot = ref.get()
    if not snapshot.exists:
        raise WriteError("NOT_FOUND")
    if snapshot.update_time.isoformat() != request.expected_update_time:
        raise WriteError("FAILED_PRECONDITION")

    path, value = next(iter(request.document_data.items()))
    current = snapshot.to_dict()
    for key in path.split("."):
        if not isinstance(current, dict) or key not in current:
            raise WriteError("INVALID_ARGUMENT")
        current = current[key]
    # Also reject parent maps, arrays, nulls and scalar type changes.
    if type(current) is not type(value):
        raise WriteError("INVALID_ARGUMENT")

    # The document can change between the read and the commit.
    ref.update(
        {path: value}, option=client.write_option(last_update_time=snapshot.update_time)
    )


def process_document_data(data, client):
    """Decode the existing timestamp and reference syntax for creation only."""
    if isinstance(data, list):
        return [process_document_data(item, client) for item in data]
    if not isinstance(data, dict):
        return data
    result = {}
    for key, value in data.items():
        if isinstance(value, dict) and "_type" in value and "_value" in value:
            try:
                if value["_type"] == "timestamp":
                    result[key] = datetime.fromisoformat(
                        value["_value"].replace("Z", "+00:00")
                    )
                elif value["_type"] == "reference":
                    result[key] = client.document(value["_value"])
                else:
                    raise WriteError("INVALID_ARGUMENT")
            except (TypeError, ValueError, AttributeError):
                raise WriteError("INVALID_ARGUMENT") from None
        else:
            result[key] = process_document_data(value, client)
    return result


def write_document(client, request):
    ref = client.document(request.document_path)
    if ref.path != request.document_path:
        raise WriteError("INVALID_ARGUMENT")
    try:
        if isinstance(request, CreateDocument):
            ref.create(process_document_data(request.document_data, client))
            return {"id": ref.id, "path": ref.path, "created": True}
        update_field(client, ref, request)
        return {"id": ref.id, "path": ref.path, "updated": True}
    except exceptions.AlreadyExists:
        raise WriteError("ALREADY_EXISTS") from None
    except exceptions.NotFound:
        raise WriteError("NOT_FOUND") from None
    except exceptions.FailedPrecondition:
        raise WriteError("FAILED_PRECONDITION") from None
    except exceptions.PermissionDenied:
        raise WriteError("PERMISSION_DENIED") from None
