"""Сведения о книге из файлов: разбор форматов, повторный проход, битые файлы."""

from __future__ import annotations

import shutil
import sqlite3
import subprocess
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from booklib import bookinfo, service
from booklib.api.app import app
from booklib.errors import LibraryUnavailable
from booklib.genres import genre_label
from booklib.grouping import collect_groups
from booklib.scanner import sync
from tests.conftest import make_book

OPF = """<?xml version="1.0"?>
<package xmlns="http://www.idpf.org/2007/opf"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
<dc:creator>Иван Примеров</dc:creator><dc:creator>Пётр Образцов</dc:creator>
<dc:publisher>Пример-Пресс</dc:publisher><dc:date>2011-05-01</dc:date>
<dc:language>ru-RU</dc:language><dc:subject>Проза</dc:subject>
<dc:identifier>urn:isbn:978-0-306-40615-7</dc:identifier>
<dc:description>&lt;p&gt;Первый &amp;amp; главный.&lt;/p&gt;&lt;p&gt;Второй.&lt;/p&gt;</dc:description>
</metadata></package>"""

FB2 = """<?xml version="1.0" encoding="windows-1251"?>
<FictionBook xmlns="http://www.gribuser.ru/xml/fictionbook/2.0" xmlns:l="http://www.w3.org/1999/xlink">
<description><title-info><genre>prose_classic</genre>
<author><first-name>Анна</first-name><last-name>Тестова</last-name></author>
<annotation><p>Абзац <strong>один</strong>.</p><p>Абзац два.</p></annotation>
<coverpage><image l:href="#c.jpg"/></coverpage><lang>ru</lang></title-info>
<publish-info><publisher>Издатель</publisher><year>1999</year><isbn>0-306-40615-2</isbn></publish-info>
</description><body><p>незакрытый текст"""


def add_epub(root: Path, relative: str, opf: str = OPF) -> None:
    path = root / relative
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("content.opf", opf)


def info_row(conn: sqlite3.Connection) -> sqlite3.Row:
    return conn.execute("SELECT * FROM book_info").fetchone()


def fill(conn: sqlite3.Connection) -> None:
    sync(conn, collect_groups())
    conn.commit()


def test_epub_metadata(library: Path) -> None:
    add_epub(library, "a.epub")
    info, error = bookinfo.extract(["a.epub"])
    assert error is None
    assert info == bookinfo.BookInfo(
        author="Иван Примеров, Пётр Образцов",
        year=2011,
        publisher="Пример-Пресс",
        language="ru",
        genre="Проза",
        isbn="9780306406157",
        description="Первый & главный.\nВторой.",
        has_text=1,
    )


def test_fb2_reads_only_header_in_declared_encoding(library: Path) -> None:
    make_book(library, "a.fb2", FB2.encode("cp1251"))
    info, error = bookinfo.extract(["a.fb2"])
    assert error is None
    assert info == bookinfo.BookInfo(
        author="Анна Тестова",
        year=1999,
        publisher="Издатель",
        language="ru",
        genre="prose_classic",
        isbn="0306406152",
        description="Абзац один.\nАбзац два.",
        has_text=1,
    )


def test_formats_complement_each_other(library: Path) -> None:
    add_epub(library, "a.epub", OPF.replace("Пример-Пресс", ""))
    make_book(library, "a.fb2", FB2.encode("cp1251"))
    info, _ = bookinfo.extract(["a.fb2", "a.epub"])
    assert info.year == 2011
    assert info.publisher == "Издатель"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Это обычный русский текст про книги. " * 20, "ru"),
        ("Це звичайний український текст, її зміст є цікавим. " * 20, "uk"),
        ("The history of the book is told in this part. " * 20, "en"),
        ("Der Text ist auf Deutsch und handelt von Büchern. " * 20, None),
        ("коротко", None),
    ],
)
def test_detect_language(text: str, expected: str | None) -> None:
    assert bookinfo.detect_language(text) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("ru-RU", "ru"), ("EN", "en"), ("rus", "ru"), ("und", None), ("русский", None), (None, None)],
)
def test_language_code(raw: str | None, expected: str | None) -> None:
    assert bookinfo._language(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("978-0-306-40615-7", "9780306406157"),
        ("0-8044-2957-X", "080442957X"),
        ("978-0-306-40615-8", None),
        ("0-306-40615-3", None),
        ("", None),
    ],
)
def test_isbn_checksum(raw: str, expected: str | None) -> None:
    assert bookinfo.normalize_isbn(raw) == expected


def test_page_text_gives_isbn_language_and_text_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    page = "ISBN 978-0-306-40615-8 ISBN: 978-0-306-40615-7 " + "The end of the book. " * 40

    def fake_run(cmd: list[str], **_: object) -> subprocess.CompletedProcess[bytes]:
        return subprocess.CompletedProcess(cmd, 0, page.encode(), b"")

    monkeypatch.setattr(bookinfo.subprocess, "run", fake_run)
    info = bookinfo._from_pdf(Path("a.pdf"))
    assert (info.isbn, info.language, info.has_text) == ("9780306406157", "en", 1)


@pytest.mark.skipif(shutil.which("pdftotext") is None, reason="нет poppler")
def test_broken_file_is_reported_and_does_not_stop_others(
    library: Path, db: sqlite3.Connection
) -> None:
    make_book(library, "битая.pdf", b"not a pdf")
    make_book(library, "битая книга.epub", b"not a zip")
    add_epub(library, "целая.epub")
    fill(db)
    stats = bookinfo.generate()
    assert (stats["read"], stats["failed"]) == (1, 2)
    assert db.execute("SELECT COUNT(*) FROM book_info WHERE error IS NOT NULL").fetchone()[0] == 2


def test_second_pass_reads_only_changed_books(library: Path, db: sqlite3.Connection) -> None:
    add_epub(library, "a.epub")
    fill(db)
    assert bookinfo.generate()["read"] == 1
    assert bookinfo.generate() == {"read": 0, "skipped": 1, "failed": 0, "vanished": 0}
    add_epub(library, "a.epub", OPF.replace("Пример-Пресс", "Другое издательство"))
    fill(db)
    assert bookinfo.generate()["read"] == 1
    assert info_row(db)["publisher"] == "Другое издательство"


def test_missing_disk_keeps_known_info(library: Path, db: sqlite3.Connection) -> None:
    add_epub(library, "a.epub")
    fill(db)
    bookinfo.generate()
    (library / "a.epub").unlink()
    assert bookinfo.generate(force=True)["vanished"] == 1
    assert info_row(db)["publisher"] == "Пример-Пресс"
    library.rmdir()
    with pytest.raises(LibraryUnavailable):
        bookinfo.generate(force=True)
    assert info_row(db)["publisher"] == "Пример-Пресс"


def test_coverage_counts_live_books(library: Path, db: sqlite3.Connection) -> None:
    add_epub(library, "a.epub")
    make_book(library, "b.rtf", b"{\\rtf1}")
    fill(db)
    bookinfo.generate()
    filled = bookinfo.coverage(db)
    assert (filled["books"], filled["processed"], filled["description"]) == (2, 2, 1)
    assert filled["errors"] == 1


def test_genre_codes_are_translated_once() -> None:
    assert genre_label("sf, sf_etc, sf_social, Моя тема") == (
        "Фантастика, Социальная фантастика, Моя тема"
    )
    assert genre_label(None) is None


def test_rescan_reads_details_of_new_books(library: Path, db: sqlite3.Connection) -> None:
    add_epub(library, "a.epub")
    stats = service.rescan()
    assert (stats["info_read"], stats["info_failed"]) == (1, 0)
    assert info_row(db)["publisher"] == "Пример-Пресс"
    assert service.rescan()["info_read"] == 0


def test_info_endpoint(library: Path, db: sqlite3.Connection) -> None:
    make_book(library, "a.fb2", FB2.encode("cp1251"))
    fill(db)
    api = TestClient(app, client=("127.0.0.1", 5000))
    empty = api.get("/api/info", params={"key": "a"})
    assert empty.status_code == 200
    assert set(empty.json().values()) == {None}
    bookinfo.generate()
    info = api.get("/api/info", params={"key": "a"}).json()
    assert (info["genre"], info["publisher"]) == ("Классическая проза", "Издатель")
    assert api.get("/api/info", params={"key": "нет"}).status_code == 404
