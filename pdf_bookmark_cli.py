"""Headless PDF bookmark CLI. Levels and physical PDF pages are one-based."""
from __future__ import annotations

import argparse
import csv
import io
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

import pymupdf

VERSION = "0.1.0"


class ToolError(Exception):
    def __init__(self, code: str, message: str, **details):
        super().__init__(message)
        self.code = code
        self.details = details


def emit(value, stream=None):
    print(json.dumps(value, ensure_ascii=False), file=stream or sys.stdout)


def load_bookmarks(path: str, format_: str) -> list[dict]:
    if format_ == "auto":
        if path == "-":
            raise ToolError("format_required", "Use --format json or csv with stdin")
        format_ = Path(path).suffix.lower().lstrip(".")
    if format_ not in ("json", "csv"):
        raise ToolError("invalid_format", "Bookmark input must be JSON or CSV")
    text = sys.stdin.read() if path == "-" else Path(path).read_text(encoding="utf-8-sig")
    text = text.removeprefix("\ufeff")
    if format_ == "json":
        data = json.loads(text)
        if isinstance(data, dict):
            for field in ("schema_version", "page_base", "level_base"):
                if field in data and (type(data[field]) is not int or data[field] != 1):
                    raise ToolError("invalid_input", f"{field} must be 1")
            data = data.get("bookmarks")
        if not isinstance(data, list):
            raise ToolError("invalid_input", "Expected an array or an object with a bookmarks array")
        return data
    rows = csv.reader(io.StringIO(text, newline=""), strict=True)
    header = next(rows, None)
    if header not in (["level", "title", "page"], ["层级", "标题", "页码"]):
        raise ToolError("invalid_csv", "CSV header must be level,title,page or 层级,标题,页码")
    data = []
    for row in rows:
        if not row:
            continue
        if len(row) != 3:
            raise ToolError("invalid_csv", "Expected exactly three columns", line=rows.line_num)
        try:
            level, page = int(row[0]), int(row[2])
        except ValueError as exc:
            raise ToolError("invalid_csv", "Level and page must be integers", line=rows.line_num) from exc
        data.append({"level": level, "title": row[1], "page": page})
    return data


def validate(bookmarks: list, pages: int, offset: int = 0, allow_empty: bool = False) -> list[dict]:
    if not bookmarks and not allow_empty:
        raise ToolError("empty_bookmarks", "Refusing to erase all bookmarks; use --allow-empty")
    result = []
    previous_level = 0
    for index, item in enumerate(bookmarks, 1):
        if not isinstance(item, dict) or set(item) != {"level", "title", "page"}:
            raise ToolError("invalid_bookmark", "Each bookmark requires exactly level, title and page", index=index)
        level, title, page = item["level"], item["title"], item["page"]
        if type(level) is not int or level < 1 or level > previous_level + 1:
            raise ToolError("invalid_level", "First level must be 1; levels may increase by at most 1", index=index, level=level)
        if not isinstance(title, str) or not title.strip() or any(ord(c) < 32 for c in title):
            raise ToolError("invalid_title", "Title must be nonblank text without control characters", index=index)
        if type(page) is not int or not 1 <= page + offset <= pages:
            raise ToolError("invalid_page", "Physical PDF page is out of range", index=index, page=page, offset=offset, pages=pages)
        result.append({"level": level, "title": title, "page": page + offset})
        previous_level = level
    return result


def open_pdf(path: Path, password: str | None):
    doc = pymupdf.open(path)
    if not doc.is_pdf:
        doc.close()
        raise ToolError("not_pdf", "Input is not a PDF")
    if doc.needs_pass and (not password or not doc.authenticate(password)):
        doc.close()
        raise ToolError("password_required", "Set the environment variable named by --password-env")
    return doc


def read_toc(doc) -> list[dict]:
    bookmarks = []
    for index, (level, title, page, destination) in enumerate(doc.get_toc(simple=False), 1):
        if destination.get("kind") != pymupdf.LINK_GOTO or page < 1:
            raise ToolError("unsupported_destination", "Only internal page bookmarks can be exported", index=index)
        bookmarks.append({"level": level, "title": title, "page": page})
    return bookmarks


def summary(bookmarks: list[dict], pages: int) -> dict:
    return {"pages": pages, "bookmark_count": len(bookmarks), "max_level": max((b["level"] for b in bookmarks), default=0)}


def apply_bookmarks(source: Path, output: Path, bookmarks: list[dict], password: str | None, in_place: bool) -> dict:
    if not in_place and output.exists():
        raise ToolError("output_exists", "Output already exists; choose another path")
    before = source.stat()
    with open_pdf(source, password) as original:
        if original.get_sigflags() > 0:
            raise ToolError("signed_pdf", "Refusing to modify a PDF containing signature fields")
        if not original.can_save_incrementally():
            raise ToolError("incremental_unavailable", "This PDF cannot be updated incrementally; repair it separately")
        page_count = original.page_count
    fd, temp_name = tempfile.mkstemp(prefix=".pdf-bookmark-", suffix=".pdf", dir=output.parent)
    os.close(fd)
    temporary = Path(temp_name)
    try:
        shutil.copyfile(source, temporary)
        with open_pdf(temporary, password) as doc:
            doc.set_toc([[b["level"], b["title"], b["page"]] for b in bookmarks], collapse=1)
            doc.saveIncr()
        with open_pdf(temporary, password) as saved:
            if saved.page_count != page_count or read_toc(saved) != bookmarks:
                raise ToolError("verification_failed", "Saved bookmarks do not match requested data")
        after = source.stat()
        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise ToolError("source_changed", "Source changed during editing; no output was installed")
        if in_place:
            os.replace(temporary, source)
        else:
            # Atomic, no-clobber installation: never replace a concurrently created output.
            try:
                os.link(temporary, output)
            except FileExistsError as exc:
                raise ToolError("output_exists", "Output was created by another process") from exc
    finally:
        temporary.unlink(missing_ok=True)
    return {"ok": True, "output": str(output), "in_place": in_place, "verified": True, **summary(bookmarks, page_count)}


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ToolError("usage", message)


def parser() -> argparse.ArgumentParser:
    root = Parser(description=__doc__)
    root.add_argument("--version", action="version", version=VERSION)
    commands = root.add_subparsers(dest="command", required=True)
    for name in ("info", "export", "validate", "apply"):
        cmd = commands.add_parser(name)
        cmd.add_argument("pdf", type=Path)
        cmd.add_argument("--password-env", metavar="NAME", help="Read PDF password from this environment variable")
        if name == "export":
            cmd.add_argument("--format", choices=("json", "csv"), default="json")
        if name in ("validate", "apply"):
            cmd.add_argument("--bookmarks", required=True, help="JSON/CSV input path, or - for stdin")
            cmd.add_argument("--format", choices=("auto", "json", "csv"), default="auto")
            cmd.add_argument("--page-offset", type=int, default=0, help="Add to every input page; printed page 1 at PDF page 30 means +29")
            cmd.add_argument("--allow-empty", action="store_true", help="Explicitly allow removing all bookmarks")
        if name == "apply":
            target = cmd.add_mutually_exclusive_group(required=True)
            target.add_argument("--output", type=Path, help="New PDF path; must not exist")
            target.add_argument("--in-place", action="store_true", help="Atomically replace source; keep your own backup")
            cmd.add_argument("--dry-run", action="store_true", help="Validate and describe the operation without writing")
    return root


def run(args) -> None:
    source = args.pdf.resolve(strict=True)
    password = os.environ.get(args.password_env) if args.password_env else None
    with open_pdf(source, password) as doc:
        pages = doc.page_count
        if args.command == "info":
            emit({"ok": True, "pdf": str(source), **summary(read_toc(doc), pages)})
            return
        if args.command == "export":
            bookmarks = read_toc(doc)
            if args.format == "json":
                emit({"schema_version": 1, "page_base": 1, "level_base": 1, "bookmarks": bookmarks})
            else:
                writer = csv.writer(sys.stdout, lineterminator="\n")
                writer.writerow(["level", "title", "page"])
                writer.writerows((b["level"], b["title"], b["page"]) for b in bookmarks)
            return
        bookmarks = validate(load_bookmarks(args.bookmarks, args.format), pages, args.page_offset, args.allow_empty)
    if args.command == "validate":
        emit({"ok": True, **summary(bookmarks, pages), "page_offset": args.page_offset})
        return
    output = source if args.in_place else args.output.absolute()
    if not args.in_place and output == source:
        raise ToolError("same_path", "Use --in-place to replace the original PDF")
    if not args.in_place and (output.is_symlink() or output.exists()):
        raise ToolError("output_exists", "Output already exists; choose another path")
    if args.dry_run:
        emit({"ok": True, "dry_run": True, "source": str(source), "output": str(output), "in_place": args.in_place, **summary(bookmarks, pages)})
        return
    emit(apply_bookmarks(source, output, bookmarks, password, args.in_place))


def main(argv=None) -> int:
    # Windows terminals and redirected pipes must share an unambiguous UTF-8 contract.
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    try:
        run(parser().parse_args(argv))
        return 0
    except ToolError as exc:
        emit({"ok": False, "error": {"code": exc.code, "message": str(exc), **exc.details}}, sys.stderr)
        return 2
    except (ValueError, OSError, RuntimeError, csv.Error, pymupdf.FileDataError) as exc:
        emit({"ok": False, "error": {"code": "operation_failed", "message": str(exc)}}, sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
