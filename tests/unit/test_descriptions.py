"""Написанные описания: важнее описаний из файлов и переживают их перечитывание."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from typer.testing import CliRunner

from booklib import bookinfo
from booklib.cli.app import app
from booklib.grouping import collect_groups
from booklib.scanner import sync
from tests.conftest import make_book

KEY = "a/Лем - Эдем - 1959"
FB2 = (
    "<FictionBook><description><title-info><annotation><p>Из файла</p></annotation>"
    "</title-info></description></FictionBook>"
).encode()


def shown(db: sqlite3.Connection) -> object:
    details = bookinfo.details(db, KEY)
    assert details is not None
    return details["description"]


def test_written_description_wins_and_survives_reading_files(
    library: Path, db: sqlite3.Connection, tmp_path: Path
) -> None:
    make_book(library, f"{KEY}.fb2", FB2)
    sync(db, collect_groups())
    db.commit()
    bookinfo.generate()
    assert shown(db) == "Из файла"

    source = tmp_path / "texts.json"
    source.write_text(json.dumps({KEY: " Написанное ", "нет": "x"}), encoding="utf-8")
    result = CliRunner().invoke(app, ["describe", str(source)])
    assert result.exit_code == 0, result.output
    assert "загружено: 1, книг без описания: 0" in result.output
    assert "нет такой карточки: нет" in result.output

    bookinfo.generate(force=True)
    assert shown(db) == "Написанное"
