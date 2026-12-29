"""Optional live check of gcs_read_object against Google's Cloud Storage MCP.

Skipped unless both variables are set:
  GCS_LIVE_TEST_TOKEN   an OAuth access token that can read the object, for
                        example the output of `gcloud auth print-access-token`
  GCS_LIVE_TEST_OBJECT  `bucket/object` of a small object (8 MiB or less)
It only reads. It never prints the token or the file content.
"""

import base64
import os

import pytest

from src.servers.google_cloud_cli import storage

TOKEN = os.environ.get("GCS_LIVE_TEST_TOKEN")
TARGET = os.environ.get("GCS_LIVE_TEST_OBJECT")

pytestmark = pytest.mark.skipif(
    not (TOKEN and TARGET and "/" in (TARGET or "")),
    reason="Set GCS_LIVE_TEST_TOKEN and GCS_LIVE_TEST_OBJECT to run",
)


def test_live_read_object_reply_has_the_expected_shape():
    bucket, name = TARGET.split("/", 1)
    content = storage.read_object(TOKEN, {"bucket": bucket, "object": name})
    assert len(content) == 1
    item = content[0]
    assert item["type"] in ("resource", "image", "text")
    if item["type"] == "resource" and "blob" in item["resource"]:
        assert item["resource"]["mimeType"]
        raw = base64.b64decode(item["resource"]["blob"], validate=True)
        assert 0 < len(raw) <= storage.MAX_OBJECT_BYTES
        # Print only the size and the first bytes, never the content.
        print("size", len(raw), "first bytes", raw[:8])
    elif item["type"] == "text":
        assert "error" not in item["text"][:20]
