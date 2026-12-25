"""Художественные книги: раздел по жанру файла и без технических тегов."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from booklib import autotags, service
from booklib.api.app import app
from booklib.genres import genre_section
from booklib.grouping import collect_groups
from booklib.scanner import sync
from booklib.taxonomy import apply as apply_sections
from tests.conftest import make_book

DRAGONS = "lem/Вероятностные драконы"
FB2 = (
    "<FictionBook><description><title-info><genre>{}</genre><book-title>x</book-title>"
    "</title-info></description><body><p>текст</p></body></FictionBook>"
)


@pytest.mark.parametrize(
    ("raw", "section"),
    [
        ("sf", "Научная фантастика"),
        ("prose_contemporary, sf_social", "Научная фантастика"),
        ("Зарубежная фантастика", "Научная фантастика"),
        ("romance_sf", "Научная фантастика"),
        ("prose_rus_classic", "Художественная литература"),
        ("poetry", "Художественная литература"),
        ("sci_philosophy, Философия", None),
        ("computers", None),
        ("", None),
        (None, None),
    ],
)
def test_genre_section(raw: str | None, section: str | None) -> None:
    assert genre_section(raw) == section


def test_rescan_puts_a_new_book_by_genre_at_once(library: Path, db: sqlite3.Connection) -> None:
    path = make_book(library, f"{DRAGONS}.fb2")
    path.write_text(FB2.format("sf"), encoding="utf-8")

    service.rescan()

    row = db.execute("SELECT section, section_source FROM books").fetchone()
    assert tuple(row) == ("Научная фантастика", "genre")
    assert db.execute("SELECT COUNT(*) FROM book_tags").fetchone()[0] == 0


def test_same_title_without_genre_still_uses_rules(library: Path, db: sqlite3.Connection) -> None:
    make_book(library, f"{DRAGONS}.pdf")
    sync(db, collect_groups())
    apply_sections(db)
    autotags.apply(db)

    assert db.execute("SELECT section FROM books").fetchone()[0] == "Математика"
    tags = db.execute("SELECT t.name FROM tags t JOIN book_tags b ON b.tag_id = t.id").fetchall()
    assert [tag[0] for tag in tags] == ["теория вероятностей"]


def test_small_book_keeps_its_size(library: Path, db: sqlite3.Connection) -> None:
    make_book(library, "a/Рассказ.fb2").write_bytes(b"x" * 32002)
    sync(db, collect_groups())
    client = TestClient(app, client=("127.0.0.1", 51200))

    size_mb = client.get("/api/books").json()["books"][0]["size_mb"]

    assert round(size_mb * 1024) == 31
