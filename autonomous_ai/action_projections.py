"""Closed, content-free approval projections shared by runtime and Dashboard."""

from __future__ import annotations

import re
from typing import Any


def _digest(value: Any) -> bool:
    return type(value) is str and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def validate_action_projection(tool_name: str, value: Any) -> dict[str, Any] | None:
    """Return a safe copy only for the two explicitly approved tool schemas."""
    if (type(value) is not dict or type(value.get("schema_version")) is not int
            or value.get("schema_version") != 1 or value.get("operation") != tool_name):
        return None
    if tool_name == "desktop_set_value":
        fields = {"schema_version", "operation", "window_fingerprint",
                  "automation_id_sha256", "name_sha256", "value_chars", "value_sha256"}
        if (set(value) != fields
                or type(value.get("window_fingerprint")) is not str
                or not 1 <= len(value["window_fingerprint"]) <= 128
                or type(value.get("value_chars")) is not int
                or not 0 <= value["value_chars"] <= 4096
                or not all(_digest(value.get(field)) for field in
                    ("automation_id_sha256", "name_sha256", "value_sha256"))):
            return None
    elif tool_name == "workspace_create_note":
        fields = {"schema_version", "operation", "directory", "directory_id",
                  "filename", "content_chars", "content_sha256"}
        if (set(value) != fields or value.get("directory") != "project_notes"
                or not _digest(value.get("directory_id"))
                or not _digest(value.get("content_sha256"))
                or type(value.get("content_chars")) is not int
                or not 1 <= value["content_chars"] <= 16000):
            return None
        # The notes module owns filename policy; lazy import avoids startup cycles.
        from .notes import validate_note_filename
        try:
            validate_note_filename(value.get("filename"))
        except (TypeError, ValueError):
            return None
    else:
        return None
    return dict(value)
