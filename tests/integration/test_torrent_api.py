"""POST /api/torrent: торрент для файла карточки, те же guard'ы, что у скачивания."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

from booklib.api.app import app
from booklib.config.settings import get_settings
from booklib.grouping import collect_groups
from booklib.scanner import sync
from tests.conftest import make_book
from tests.fake_qbittorrent import FakeQbittorrent

OWN_PAGE = {"X-Booklib": "1"}


@pytest.fixture
def client(library: Path, db: sqlite3.Connection) -> TestClient:
    make_book(library, "math/Анализ.pdf")
    make_book(library, "other.pdf")
    sync(db, collect_groups())
    return TestClient(app, client=("127.0.0.1", 52000))


def test_returns_the_torrent_of_the_chosen_file(
    client: TestClient, qbittorrent: FakeQbittorrent
) -> None:
    response = client.post(
        "/api/torrent", json={"key": "math/Анализ", "file": "math/Анализ.pdf"}, headers=OWN_PAGE
    )
    assert response.status_code == 200
    assert response.content.decode() == "torrent of Анализ.pdf"
    assert quote("Анализ.pdf.torrent") in response.headers["content-disposition"]


def test_library_is_left_untouched(
    client: TestClient, qbittorrent: FakeQbittorrent, library: Path
) -> None:
    def snapshot() -> dict[Path, bytes]:
        return {path: path.read_bytes() for path in library.rglob("*") if path.is_file()}

    before = snapshot()
    client.post("/api/torrent", json={"key": "other", "file": "other.pdf"}, headers=OWN_PAGE)
    assert len(qbittorrent.added) == 1
    assert snapshot() == before


def test_requires_own_page_header(client: TestClient, qbittorrent: FakeQbittorrent) -> None:
    response = client.post("/api/torrent", json={"key": "other", "file": "other.pdf"})
    assert response.status_code == 403
    assert qbittorrent.added == []


def test_file_of_another_card_is_403(client: TestClient, qbittorrent: FakeQbittorrent) -> None:
    response = client.post(
        "/api/torrent", json={"key": "other", "file": "math/Анализ.pdf"}, headers=OWN_PAGE
    )
    assert response.status_code == 403
    assert qbittorrent.added == []


def test_path_outside_library_is_403(
    client: TestClient, qbittorrent: FakeQbittorrent, db: sqlite3.Connection, tmp_path: Path
) -> None:
    (tmp_path / "secret.pdf").write_bytes(b"x")
    evil = "../secret.pdf"
    db.execute("UPDATE books SET files_json = ? WHERE key = 'other'", (json.dumps([evil]),))
    db.commit()
    response = client.post("/api/torrent", json={"key": "other", "file": evil}, headers=OWN_PAGE)
    assert response.status_code == 403
    assert qbittorrent.added == []


def test_qbittorrent_problem_reaches_the_user(client: TestClient) -> None:
    response = client.post(
        "/api/torrent", json={"key": "other", "file": "other.pdf"}, headers=OWN_PAGE
    )
    assert response.status_code == 502
    assert str(get_settings().qbittorrent_key_file) in response.json()["detail"]
