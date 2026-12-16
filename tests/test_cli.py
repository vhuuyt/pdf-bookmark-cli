import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pymupdf

import pdf_bookmark_cli as cli

SCRIPT = Path(cli.__file__)


class BookmarkTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.pdf = self.root / "教材.pdf"
        with pymupdf.open() as doc:
            for number in range(4):
                page = doc.new_page()
                page.insert_text((72, 72), f"Page {number + 1}")
            doc.set_toc([[1, "Original", 1]])
            doc.save(self.pdf)
        self.input = self.root / "bookmarks.json"
        self.bookmarks = [
            {"level": 1, "title": "前言", "page": 1},
            {"level": 1, "title": "第1章 引言", "page": 2},
            {"level": 2, "title": "1.1 数据视图", "page": 2},
            {"level": 3, "title": "1.1.1 数据抽象", "page": 3},
            {"level": 1, "title": "第一部分 关系数据库", "page": 4},
        ]
        self.save_input(self.bookmarks)

    def save_input(self, data):
        self.input.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    def command(self, *args, input=None, env=None):
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            with patch.object(sys, "stdin", io.StringIO(input or "")), patch.dict(os.environ, env or {}):
                code = cli.main(list(map(str, args)))
        return SimpleNamespace(returncode=code, stdout=stdout.getvalue(), stderr=stderr.getvalue())

    def test_reject_ambiguous_page_base_and_broken_csv(self):
        self.save_input({"page_base": 0, "bookmarks": self.bookmarks})
        self.assert_error(self.apply("--in-place"), "invalid_input")
        result = self.command("validate", self.pdf, "--bookmarks", "-", "--format", "csv",
                              input='level,title,page\n1,"unclosed,1\n')
        self.assert_error(result, "operation_failed")

    def test_process_entrypoint_utf8_json_and_exit_code(self):
        result = subprocess.run([sys.executable, "-B", str(SCRIPT), "export", str(self.pdf)], capture_output=True, text=True, encoding="utf-8", check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["bookmarks"], [{"level": 1, "title": "Original", "page": 1}])

    def assert_error(self, result, code):
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertEqual(result.stdout, "")
        self.assertEqual(json.loads(result.stderr)["error"]["code"], code)

    def apply(self, *extra):
        return self.command("apply", self.pdf, "--bookmarks", self.input, *extra)

    def test_titles_hierarchy_and_pages_survive_without_renumbering(self):
        original = self.pdf.read_bytes()
        output = self.root / "整理.pdf"
        result = self.apply("--output", output)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(json.loads(result.stdout)["verified"])
        self.assertEqual(self.pdf.read_bytes(), original)
        # Incremental update retains every original byte, rather than re-encoding pages.
        self.assertTrue(output.read_bytes().startswith(original))
        exported = self.command("export", output)
        self.assertEqual(json.loads(exported.stdout)["bookmarks"], self.bookmarks)
        with pymupdf.open(output) as edited, pymupdf.open(self.pdf) as source:
            self.assertEqual(edited.page_count, source.page_count)
            for a, b in zip(edited, source):
                self.assertEqual(a.get_text(), b.get_text())
                self.assertEqual(a.get_pixmap().digest, b.get_pixmap().digest)

    def test_csv_bom_chinese_header_and_quoted_title(self):
        csv_path = self.root / "书签.csv"
        csv_path.write_text('\ufeff层级,标题,页码\n1,"1.1 SQL, JOIN",2\n2,  原样保留空格  ,3\n', encoding="utf-8")
        output = self.root / "csv.pdf"
        result = self.command("apply", self.pdf, "--bookmarks", csv_path, "--output", output)
        self.assertEqual(result.returncode, 0, result.stderr)
        exported = self.command("export", output, "--format", "csv")
        self.assertEqual(exported.stdout, 'level,title,page\n1,"1.1 SQL, JOIN",2\n2,  原样保留空格  ,3\n')

    def test_stdin_export_envelope_and_page_offset(self):
        output = self.root / "offset.pdf"
        data = {"schema_version": 1, "bookmarks": [{"level": 1, "title": "1.1 测试", "page": 0}]}
        result = self.command("apply", self.pdf, "--bookmarks", "-", "--format", "json", "--page-offset", "2", "--output", output, input=json.dumps(data))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(self.command("export", output).stdout)["bookmarks"], [{"level": 1, "title": "1.1 测试", "page": 2}])

    def test_invalid_levels_pages_and_titles_do_not_write(self):
        cases = [
            ([{"level": 0, "title": "A", "page": 1}], "invalid_level"),
            ([{"level": 2, "title": "A", "page": 1}], "invalid_level"),
            ([{"level": 1, "title": "A", "page": 1}, {"level": 3, "title": "B", "page": 2}], "invalid_level"),
            ([{"level": True, "title": "A", "page": 1}], "invalid_level"),
            ([{"level": 1, "title": "A", "page": 0}], "invalid_page"),
            ([{"level": 1, "title": "A", "page": 5}], "invalid_page"),
            ([{"level": 1, "title": "A", "page": True}], "invalid_page"),
            ([{"level": 1, "title": " ", "page": 1}], "invalid_title"),
            ([{"level": 1, "title": "A\nB", "page": 1}], "invalid_title"),
            ([{"level": 1, "title": "A"}], "invalid_bookmark"),
        ]
        output = self.root / "invalid.pdf"
        for data, code in cases:
            with self.subTest(data=data):
                self.save_input(data)
                self.assert_error(self.apply("--output", output), code)
                self.assertFalse(output.exists())

    def test_offset_is_range_checked_after_transformation(self):
        self.assert_error(self.apply("--page-offset", "1", "--dry-run", "--in-place"), "invalid_page")
        self.assert_error(self.apply("--page-offset", "-1", "--dry-run", "--in-place"), "invalid_page")

    def test_empty_list_requires_explicit_permission(self):
        self.save_input([])
        self.assert_error(self.apply("--in-place"), "empty_bookmarks")
        result = self.apply("--in-place", "--allow-empty")
        self.assertEqual(result.returncode, 0, result.stderr)
        with pymupdf.open(self.pdf) as doc:
            self.assertEqual(doc.get_toc(), [])

    def test_dry_run_and_validation_never_modify_pdf(self):
        original = self.pdf.read_bytes()
        output = self.root / "dry.pdf"
        result = self.apply("--output", output, "--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(json.loads(result.stdout)["dry_run"])
        self.assertFalse(output.exists())
        self.assertEqual(self.pdf.read_bytes(), original)
        result = self.command("validate", self.pdf, "--bookmarks", self.input)
        self.assertEqual(json.loads(result.stdout)["bookmark_count"], 5)
        self.assertEqual(self.pdf.read_bytes(), original)

    def test_refuses_existing_output_and_implicit_source_overwrite(self):
        output = self.root / "existing.pdf"
        output.write_bytes(b"Do not overwrite")
        self.assert_error(self.apply("--output", output), "output_exists")
        self.assertEqual(output.read_bytes(), b"Do not overwrite")
        self.assert_error(self.apply("--output", self.pdf), "same_path")

    def test_in_place_update(self):
        result = self.apply("--in-place")
        self.assertEqual(result.returncode, 0, result.stderr)
        with pymupdf.open(self.pdf) as doc:
            self.assertEqual(cli.read_toc(doc), self.bookmarks)
        self.assertEqual(list(self.root.glob(".pdf-bookmark-*")), [])

    def test_encrypted_pdf_password_and_preserved_encryption(self):
        encrypted = self.root / "encrypted.pdf"
        with pymupdf.open(self.pdf) as doc:
            doc.save(encrypted, encryption=pymupdf.PDF_ENCRYPT_AES_256, owner_pw="owner", user_pw="reader")
        self.assert_error(self.command("info", encrypted), "password_required")
        env = {**os.environ, "BOOKMARK_TEST_PASSWORD": "reader"}
        result = self.command("apply", encrypted, "--bookmarks", self.input, "--in-place", "--password-env", "BOOKMARK_TEST_PASSWORD", env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        with pymupdf.open(encrypted) as doc:
            self.assertTrue(doc.needs_pass)
            self.assertTrue(doc.authenticate("reader"))
            self.assertEqual(cli.read_toc(doc), self.bookmarks)

    def test_malformed_inputs_and_usage_have_machine_readable_errors(self):
        self.input.write_text("{bad", encoding="utf-8")
        self.assert_error(self.apply("--in-place"), "operation_failed")
        self.assert_error(self.command("apply", self.pdf), "usage")
        self.assert_error(self.command("validate", self.pdf, "--bookmarks", "-", input="[]"), "format_required")
        csv_path = self.root / "bad.csv"
        csv_path.write_text("level,title,page\n1,A,x\n", encoding="utf-8")
        self.assert_error(self.command("validate", self.pdf, "--bookmarks", csv_path), "invalid_csv")


if __name__ == "__main__":
    unittest.main()
