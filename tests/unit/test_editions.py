"""Правило объединения изданий: что склеивается и что обязано остаться отдельным."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from booklib.editions import Card, find_editions, find_unsure, load_cards
from booklib.grouping import collect_groups
from booklib.scanner import sync
from tests.conftest import make_book


def card(
    key: str, title: str, author: str | None = None, year: int | None = None, fmt: str = "pdf"
) -> Card:
    return Card(key, title, author, year, (fmt,), (f"{key}.{fmt}",), 1)


def keys(*cards: Card) -> list[set[str]]:
    return [{c.key for c in group.cards} for group in find_editions(list(cards))]


@pytest.mark.parametrize(
    ("left", "right"),
    [
        (("Маска", "Лем Станислав"), ("Маска", "Станислав Лем")),
        (("Маска", "Лем С."), ("МАСКА.", "Станислав Лем")),
        (("Чёрное и белое", "Лем"), ("Черное_и_белое", "Лем")),
        (("3. Сумма технологии", "Лем"), ("Сумма технологии", "Лем")),
        (("Том 2", "Шаламов"), ("том 2", "Шаламов")),
        (("Феноменология духа", "Том 4"), ("Феноменология духа", "Гегель Г.В.Ф.")),
    ],
)
def test_same_book(left: tuple[str, str | None], right: tuple[str, str | None]) -> None:
    assert keys(card("a", *left), card("b", *right)) == [{"a", "b"}]


@pytest.mark.parametrize(
    ("left", "right"),
    [
        (("Даосизм", "Торчинов Е.А."), ("Даосизм", "Масперо А.")),
        (("Наука логики. Т. 1", "Гегель"), ("Наука логики. Т. 2", "Гегель")),
        (("Head First C", None), ("Head First C++", None)),
        (("...", None), ("---", None)),
        (("Том 1", None), ("Том 1", "Шаламов")),
        (("Biochemistry 5th", "Lehninger"), ("Biochemistry 5th", "SM for Lehninger")),
        (("1984", "Оруэлл"), ("1985", "Оруэлл")),
    ],
)
def test_different_books(left: tuple[str, str | None], right: tuple[str, str | None]) -> None:
    assert keys(card("a", *left), card("b", *right)) == []


def test_years_are_editions_of_one_book() -> None:
    assert keys(card("a", "Федон", "Платон", 1884), card("b", "Федон", "Платон", 1896)) == [
        {"a", "b"}
    ]


def test_unknown_author_joins_only_a_single_known_one() -> None:
    lem, other, unknown = (
        card("a", "Маска", "Лем"),
        card("b", "Маска", "Иванов"),
        card("c", "Маска"),
    )
    assert keys(lem, unknown) == [{"a", "c"}]
    assert keys(lem, other, unknown) == []


def test_without_authors_only_different_formats_join() -> None:
    fb2, pdf = card("a", "Критика", fmt="fb2"), card("b", "Критика", fmt="pdf")
    assert keys(fb2, pdf) == [{"a", "b"}]

    junk = [card("a", "TEAM_DDU"), card("b", "Team DDU"), card("c", "team ddu", fmt="djvu")]
    assert find_editions(junk) == []
    assert [[c.key for c in same] for same in find_unsure(junk, [])] == [["a", "b", "c"]]


def test_unknown_authors_come_before_the_known_one() -> None:
    assert keys(card("a", "Маска"), card("b", "Маска"), card("c", "Маска", "Лем")) == [
        {"a", "b", "c"}
    ]


def test_identical_file_joins_different_titles(library: Path, db: sqlite3.Connection) -> None:
    make_book(library, "x/Powrot_z_gwiazd.pdf", b"same bytes")
    make_book(library, "y/Return from the Stars.pdf", b"same bytes")
    make_book(library, "z/Another.pdf", b"diff bytes")
    sync(db, collect_groups())
    groups = find_editions(load_cards(db))
    assert [{c.key for c in g.cards} for g in groups] == [
        {"x/Powrot_z_gwiazd", "y/Return from the Stars"}
    ]
    assert groups[0].same_file


def test_manual_title_is_respected(library: Path, db: sqlite3.Connection) -> None:
    make_book(library, "a.pdf", b"1")
    make_book(library, "b.pdf", b"22")
    sync(db, collect_groups())
    assert find_editions(load_cards(db)) == []
    db.execute("INSERT INTO overrides(key, title, updated_at) VALUES('a', 'b', 0)")
    assert len(find_unsure(load_cards(db), [])) == 1
