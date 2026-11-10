"""Bounded subprocess adapter for Microsoft MarkItDown document conversion.

The main project currently runs on a newer Python than MarkItDown supports, so
the converter is intentionally an external, version-pinned capability.  It is
not a filesystem browser: callers must provide one regular file beneath the
configured private root.
"""

from __future__ import annotations

import hashlib
import math
import os
import re
import stat
import subprocess
import tempfile
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Callable


MARKITDOWN_VERSION = "0.1.9"
SUPPORTED_DOCUMENT_SUFFIXES = frozenset({
    ".pdf", ".docx", ".pptx", ".xlsx", ".xls", ".html", ".htm",
    ".csv", ".json", ".xml", ".epub",
})
DEFAULT_MAX_INPUT_BYTES = 16 * 1024 * 1024
DEFAULT_MAX_OUTPUT_BYTES = 2 * 1024 * 1024

_CONVERT_SCRIPT = r"""
from importlib.metadata import version
from pathlib import Path
import sys

if version("markitdown") != sys.argv[3]:
    raise RuntimeError("markitdown_version_mismatch")
from markitdown import MarkItDown

result = MarkItDown(enable_plugins=False).convert(sys.argv[1])
if not isinstance(result.markdown, str):
    raise RuntimeError("markitdown_output_invalid")
Path(sys.argv[2]).write_text(result.markdown, encoding="utf-8", newline="\n")
""".strip()


class DocumentConversionError(RuntimeError):
    """A fixed-code conversion failure that never exposes parser diagnostics."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class DocumentConversionResult:
    format: str
    engine: str
    engine_version: str
    source_sha256: str
    source_bytes: int
    markdown_sha256: str
    markdown_bytes: int
    markdown_chars: int
    markdown: str


ProcessRunner = Callable[..., subprocess.CompletedProcess[bytes]]


def validate_document_filename(filename: object) -> str:
    if (not isinstance(filename, str) or not 1 <= len(filename) <= 120
            or filename != filename.strip() or Path(filename).name != filename
            or filename.endswith((".", " "))
            or any(character in '<>:"/\\|?*'
                   or unicodedata.category(character).startswith("C")
                   for character in filename)
            or Path(filename).suffix.lower() not in SUPPORTED_DOCUMENT_SUFFIXES
            or filename in {".", ".."}
            or re.match(r"^(CON|PRN|AUX|NUL|CLOCK\$|CONIN\$|CONOUT\$|COM[1-9¹²³]|LPT[1-9¹²³])(?:[ .]|$)",
                        filename, re.IGNORECASE)):
        raise DocumentConversionError("document_source_invalid")
    return filename


def _is_reparse(path_stat: os.stat_result) -> bool:
    return bool(getattr(path_stat, "st_file_attributes", 0)
                & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))


class MarkItDownConverter:
    """Convert one private local document through a pinned isolated runtime."""

    def __init__(self, python_executable: str | Path, allowed_root: str | Path,
                 scratch_root: str | Path, *, timeout_seconds: float = 45.0,
                 max_input_bytes: int = DEFAULT_MAX_INPUT_BYTES,
                 max_output_bytes: int = DEFAULT_MAX_OUTPUT_BYTES,
                 expected_version: str = MARKITDOWN_VERSION,
                 process_runner: ProcessRunner = subprocess.run):
        executable = Path(python_executable).resolve()
        allowed = Path(allowed_root).resolve()
        scratch = Path(scratch_root).resolve()
        if (not executable.is_file() or not allowed.is_dir() or not scratch.is_dir()
                or not math.isfinite(timeout_seconds) or timeout_seconds <= 0
                or type(max_input_bytes) is not int or max_input_bytes < 1
                or type(max_output_bytes) is not int or max_output_bytes < 1
                or not isinstance(expected_version, str) or not expected_version):
            raise ValueError("invalid document converter configuration")
        self.python_executable = executable
        self.allowed_root = allowed
        self.scratch_root = scratch
        self.timeout_seconds = timeout_seconds
        self.max_input_bytes = max_input_bytes
        self.max_output_bytes = max_output_bytes
        self.expected_version = expected_version
        self._process_runner = process_runner

    @staticmethod
    def _environment() -> dict[str, str]:
        environment = {key: os.environ[key] for key in (
            "SystemRoot", "WINDIR", "TEMP", "TMP", "PATH", "PATHEXT")
            if os.environ.get(key)}
        environment.update({
            "PYTHONUTF8": "1",
            "PYTHONNOUSERSITE": "1",
            "NO_PROXY": "*",
            "no_proxy": "*",
        })
        return environment

    def _read_source(self, source: Path) -> bytes:
        try:
            resolved = source.resolve(strict=True)
            resolved.relative_to(self.allowed_root)
            before = resolved.lstat()
        except (OSError, ValueError):
            raise DocumentConversionError("document_source_invalid") from None
        if (source.is_symlink() or _is_reparse(before)
                or not stat.S_ISREG(before.st_mode)):
            raise DocumentConversionError("document_source_invalid")
        try:
            with resolved.open("rb") as stream:
                opened = os.fstat(stream.fileno())
                payload = stream.read(self.max_input_bytes + 1)
            after = resolved.lstat()
        except OSError:
            raise DocumentConversionError("document_source_invalid") from None
        identity_before = (before.st_dev, before.st_ino, before.st_size,
                           before.st_mtime_ns)
        identity_opened = (opened.st_dev, opened.st_ino, opened.st_size,
                           opened.st_mtime_ns)
        identity_after = (after.st_dev, after.st_ino, after.st_size,
                          after.st_mtime_ns)
        if identity_before != identity_opened or identity_opened != identity_after:
            raise DocumentConversionError("document_source_changed")
        if not payload:
            raise DocumentConversionError("document_source_invalid")
        if len(payload) > self.max_input_bytes:
            raise DocumentConversionError("document_input_too_large")
        return payload

    def convert(self, source_path: str | Path) -> DocumentConversionResult:
        source = Path(source_path)
        suffix = source.suffix.lower()
        if suffix not in SUPPORTED_DOCUMENT_SUFFIXES:
            raise DocumentConversionError("document_format_unsupported")
        payload = self._read_source(source)
        source_digest = hashlib.sha256(payload).hexdigest()
        try:
            with tempfile.TemporaryDirectory(prefix="document-convert-",
                                             dir=self.scratch_root) as directory:
                workspace = Path(directory)
                snapshot = workspace / f"input{suffix}"
                output = workspace / "output.md"
                with snapshot.open("xb") as stream:
                    stream.write(payload)
                    stream.flush()
                    os.fsync(stream.fileno())
                args = [str(self.python_executable), "-I", "-c", _CONVERT_SCRIPT,
                        str(snapshot), str(output), self.expected_version]
                try:
                    completed = self._process_runner(args, stdin=subprocess.DEVNULL,
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        cwd=str(workspace), env=self._environment(),
                        timeout=self.timeout_seconds, check=False,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                except subprocess.TimeoutExpired:
                    raise DocumentConversionError("document_conversion_timeout") from None
                except OSError:
                    raise DocumentConversionError("document_converter_unavailable") from None
                if completed.returncode != 0:
                    raise DocumentConversionError("document_conversion_failed")
                try:
                    output_stat = output.lstat()
                    if (_is_reparse(output_stat)
                            or not stat.S_ISREG(output_stat.st_mode)):
                        raise OSError
                    if output_stat.st_size > self.max_output_bytes:
                        raise DocumentConversionError("document_output_too_large")
                    raw_markdown = output.read_bytes()
                except DocumentConversionError:
                    raise
                except OSError:
                    raise DocumentConversionError("document_output_invalid") from None
        except DocumentConversionError:
            raise
        except OSError:
            raise DocumentConversionError("document_conversion_failed") from None
        if not raw_markdown or len(raw_markdown) > self.max_output_bytes:
            code = ("document_output_too_large" if len(raw_markdown) > self.max_output_bytes
                    else "document_output_invalid")
            raise DocumentConversionError(code)
        try:
            markdown = raw_markdown.decode("utf-8", errors="strict")
        except UnicodeError:
            raise DocumentConversionError("document_output_invalid") from None
        if not markdown.strip() or "\0" in markdown:
            raise DocumentConversionError("document_output_invalid")
        return DocumentConversionResult(
            format=suffix.removeprefix("."), engine="markitdown",
            engine_version=self.expected_version,
            source_sha256=source_digest, source_bytes=len(payload),
            markdown_sha256=hashlib.sha256(raw_markdown).hexdigest(),
            markdown_bytes=len(raw_markdown), markdown_chars=len(markdown),
            markdown=markdown)
