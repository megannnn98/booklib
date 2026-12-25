"""Издания одной книги: одна карточка в выдаче, ручные решения переживают рескан."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from booklib import editions
from booklib.api.app import app
from booklib.grouping import collect_groups
from booklib.scanner import sync
from booklib.taxonomy import apply as apply_sections
from tests.conftest import make_book

OWN_PAGE = {"X-Booklib": "1"}
OLD = "math/Фихтенгольц - Анализ - 1948"
NEW = "study/Фихтенгольц - Анализ - 2003"
ALONE = "math/Зорич - Алгебра - 1990"
OTHER = "math/Зорич - Топология - 1991"


@pytest.fixture
def client(library: Path, db: sqlite3.Connection) -> TestClient:
    for key, suffix in ((OLD, "djvu"), (NEW, "pdf"), (ALONE, "pdf"), (OTHER, "pdf")):
        make_book(library, f"{key}.{suffix}", key.encode())
    sync(db, collect_groups())
    apply_sections(db)
    db.commit()
    editions.apply(db)
    return TestClient(app, client=("127.0.0.1", 51200))


def shown(client: TestClient, **params: str) -> dict[str, int]:
    data = client.get("/api/books", params=params).json()
    assert data["total"] == len(data["books"])
    return {b["key"]: b["editions"] for b in data["books"]}


def change(client: TestClient, action: str, **body: str) -> int:
    return client.post(f"/api/editions/{action}", json=body, headers=OWN_PAGE).status_code


def test_editions_are_one_card_led_by_the_newest(client: TestClient) -> None:
    assert shown(client) == {NEW: 2, ALONE: 1, OTHER: 1}
    assert client.get("/api/status").json()["books"] == 3
    assert sum(s["count"] for s in client.get("/api/sections").json()) == 3


def test_filter_finds_the_book_by_any_edition(client: TestClient) -> None:
    assert shown(client, format="djvu") == {OLD: 2}
    assert shown(client, q="1948") == {OLD: 2}


def test_paging_does_not_repeat_or_lose_books(client: TestClient) -> None:
    pages = [client.get("/api/books", params={"limit": 1, "offset": n}).json() for n in range(4)]
    assert [b["key"] for p in pages for b in p["books"]] == [ALONE, NEW, OTHER]


def test_editions_list_starts_with_the_shown_one(client: TestClient) -> None:
    listed = client.get("/api/editions", params={"key": OLD}).json()
    assert [b["key"] for b in listed] == [NEW, OLD]
    assert [b["key"] for b in client.get("/api/editions", params={"key": ALONE}).json()] == [ALONE]
    assert client.get("/api/editions", params={"key": "нет"}).status_code == 404


def test_split_survives_recount(client: TestClient, db: sqlite3.Connection) -> None:
    assert change(client, "split", key=NEW) == 200
    # Отделённое издание не участвует в правиле и не может связать остальные.
    assert editions.apply(db) == {"groups": 0, "cards": 0}
    assert shown(client) == {NEW: 1, OLD: 1, ALONE: 1, OTHER: 1}


def test_split_of_the_card_that_names_the_group_leaves_the_rest_together(
    client: TestClient, library: Path, db: sqlite3.Connection
) -> None:
    third = "a/Фихтенгольц - Анализ - 1960"
    make_book(library, f"{third}.fb2", b"third")
    sync(db, collect_groups())
    db.commit()
    editions.apply(db)
    assert shown(client)[NEW] == 3
    assert change(client, "split", key=third) == 200
    assert shown(client) == {NEW: 2, third: 1, ALONE: 1, OTHER: 1}


def test_join_takes_all_editions_and_survives_recount(
    client: TestClient, db: sqlite3.Connection
) -> None:
    assert change(client, "join", key=ALONE, other=OLD) == 200
    editions.apply(db)
    assert shown(client) == {NEW: 3, OTHER: 1}


def test_missing_edition_is_not_counted(
    client: TestClient, library: Path, db: sqlite3.Connection
) -> None:
    (library / f"{NEW}.pdf").unlink()
    sync(db, collect_groups())
    db.commit()
    assert shown(client) == {OLD: 1, ALONE: 1, OTHER: 1}


def test_impossible_changes_are_refused(client: TestClient) -> None:
    assert change(client, "split", key=ALONE) == 409
    assert change(client, "join", key=OLD, other=NEW) == 409
    assert change(client, "join", key=OLD, other=OLD) == 409
    assert change(client, "join", key=OLD, other="нет") == 409


def test_only_the_owner_changes_editions(client: TestClient) -> None:
    remote = TestClient(app, client=("192.168.0.50", 51200))
    assert change(remote, "split", key=NEW) == 403
    assert client.post("/api/editions/split", json={"key": NEW}).status_code == 403
    assert remote.get("/api/editions", params={"key": NEW}).status_code == 200
    assert shown(client)[NEW] == 2
