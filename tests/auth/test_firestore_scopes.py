import ast
from pathlib import Path

import yaml

FIRESTORE = Path(__file__).resolve().parents[2] / "src/servers/firestore"
DATASTORE = "https://www.googleapis.com/auth/datastore"


def test_firestore_requests_only_datastore():
    source = (FIRESTORE / "main.py").read_text()
    config = (FIRESTORE / "config.yaml").read_text()
    assert "cloud-platform" not in source
    assert "cloud-platform" not in config

    scopes = next(
        node.value
        for node in ast.parse(source).body
        if isinstance(node, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id == "SCOPES" for t in node.targets)
    )
    assert ast.literal_eval(scopes) == [DATASTORE]
    manifest = yaml.safe_load(config)
    for group in ("resources", "tools"):
        assert manifest[group]
        for entry in manifest[group]:
            assert entry["required_scopes"] == [DATASTORE], entry["name"]
