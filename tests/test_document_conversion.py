from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from autonomous_ai.document_conversion import (DocumentConversionError,
    MARKITDOWN_VERSION, MarkItDownConverter)


class DocumentConversionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.private = self.root / "private"
        self.scratch = self.root / "scratch"
        self.private.mkdir()
        self.scratch.mkdir()
        self.executable = self.root / "python.exe"
        self.executable.write_bytes(b"fixture")

    def tearDown(self):
        self.temp.cleanup()

    def converter(self, runner, **kwargs):
        return MarkItDownConverter(self.executable, self.private, self.scratch,
            process_runner=runner, **kwargs)

    def test_pinned_isolated_conversion_returns_hashes_and_bounded_markdown(self):
        source = self.private / "report.docx"
        source.write_bytes(b"FAKE DOCX BYTES")
        observed = {}

        def runner(args, **kwargs):
            observed.update(args=args, kwargs=kwargs)
            self.assertEqual(b"FAKE DOCX BYTES", Path(args[-3]).read_bytes())
            Path(args[-2]).write_text("# Converted\n\nUseful text.\n", encoding="utf-8",
                                      newline="\n")
            return subprocess.CompletedProcess(args, 0, b"", b"")

        result = self.converter(runner).convert(source)
        self.assertEqual(("docx", "markitdown", MARKITDOWN_VERSION),
                         (result.format, result.engine, result.engine_version))
        self.assertEqual("# Converted\n\nUseful text.\n", result.markdown)
        self.assertEqual(len(b"FAKE DOCX BYTES"), result.source_bytes)
        self.assertEqual(len(result.markdown.encode()), result.markdown_bytes)
        self.assertEqual(["-I", "-c"], observed["args"][1:3])
        self.assertEqual(MARKITDOWN_VERSION, observed["args"][-1])
        self.assertEqual(subprocess.DEVNULL, observed["kwargs"]["stdin"])
        self.assertEqual("*", observed["kwargs"]["env"]["NO_PROXY"])
        self.assertNotIn("OPENAI_API_KEY", observed["kwargs"]["env"])

    def test_rejects_unsupported_outside_empty_and_oversize_sources(self):
        calls = []
        runner = lambda *args, **kwargs: calls.append((args, kwargs))
        unsupported = self.private / "source.exe"
        unsupported.write_bytes(b"x")
        outside = self.root / "outside.pdf"
        outside.write_bytes(b"x")
        empty = self.private / "empty.pdf"
        empty.write_bytes(b"")
        large = self.private / "large.pdf"
        large.write_bytes(b"12345")
        for source, expected, options in (
                (unsupported, "document_format_unsupported", {}),
                (outside, "document_source_invalid", {}),
                (empty, "document_source_invalid", {}),
                (large, "document_input_too_large", {"max_input_bytes": 4})):
            with self.subTest(source=source.name):
                with self.assertRaises(DocumentConversionError) as caught:
                    self.converter(runner, **options).convert(source)
                self.assertEqual(expected, caught.exception.code)
        self.assertEqual([], calls)

    def test_maps_timeout_failure_missing_and_oversize_output_to_fixed_codes(self):
        source = self.private / "source.pdf"
        source.write_bytes(b"pdf")

        def timeout(*_args, **_kwargs):
            raise subprocess.TimeoutExpired("markitdown", 1)

        def failure(args, **_kwargs):
            return subprocess.CompletedProcess(args, 9, b"PRIVATE OUT", b"PRIVATE ERROR")

        def missing(args, **_kwargs):
            return subprocess.CompletedProcess(args, 0, b"", b"")

        def oversized(args, **_kwargs):
            Path(args[-2]).write_bytes(b"12345")
            return subprocess.CompletedProcess(args, 0, b"", b"")

        for runner, expected, options in (
                (timeout, "document_conversion_timeout", {}),
                (failure, "document_conversion_failed", {}),
                (missing, "document_output_invalid", {}),
                (oversized, "document_output_too_large", {"max_output_bytes": 4})):
            with self.subTest(expected=expected):
                with self.assertRaises(DocumentConversionError) as caught:
                    self.converter(runner, **options).convert(source)
                self.assertEqual(expected, caught.exception.code)

    @unittest.skipUnless(os.name == "nt", "Windows reparse behavior")
    def test_reparse_source_is_rejected_when_symlink_creation_is_available(self):
        target = self.private / "target.pdf"
        link = self.private / "link.pdf"
        target.write_bytes(b"pdf")
        try:
            link.symlink_to(target)
        except OSError:
            self.skipTest("symlink privilege unavailable")
        with self.assertRaises(DocumentConversionError) as caught:
            self.converter(lambda *_args, **_kwargs: None).convert(link)
        self.assertEqual("document_source_invalid", caught.exception.code)


if __name__ == "__main__":
    unittest.main()
