"""Общие фикстуры. Настоящая библиотека в тестах не участвует.

Все тесты работают на временном корне: библиотека пользователя read-only
(активные раздачи qBittorrent), трогать её из тестов нельзя даже на чтение
структуры — иначе тесты начнут зависеть от того, что там сегодня лежит.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from booklib.config.settings import get_settings
from booklib.db import connect
from tests.fake_qbittorrent import KEY, FakeQbittorrent

MINIMAL_PDF = (
    b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
    b"2 0 obj<</Type/Pages/Kids[]/Count 0>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n"
)


@pytest.fixture(autouse=True)
def isolated_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Изолировать настройки: свой корень, свой кэш, свой config."""
    monkeypatch.setenv("BOOKLIB_ROOT", str(tmp_path / "library"))
    monkeypatch.setenv("BOOKLIB_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("BOOKLIB_CONFIG_DIR", str(tmp_path / "config"))
    # Настоящий qBittorrent из тестов недостижим: ни ключа, ни адреса.
    monkeypatch.setenv("BOOKLIB_QBITTORRENT_KEY_FILE", str(tmp_path / "qbittorrent.key"))
    monkeypatch.setenv("BOOKLIB_QBITTORRENT_URL", "http://127.0.0.1:9")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def qbittorrent(isolated_settings: None) -> Iterator[FakeQbittorrent]:
    """Поддельный WebUI qBittorrent, на который указывают настройки."""
    with FakeQbittorrent() as server:
        settings = get_settings()
        settings.qbittorrent_url = server.url
        settings.qbittorrent_key_file.write_text(KEY)
        yield server


@pytest.fixture
def library(tmp_path: Path) -> Path:
    root = tmp_path / "library"
    root.mkdir(parents=True, exist_ok=True)
    return root


@pytest.fixture
def db(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    """Соединение со слотом текущего корня (как его видит API).

    до F1 тестовая фикстура держала СУБД по legacy-пути cache_dir/library.db,
    а первый запрос TestClient мигрировал её в слот через connect() → db().
    После выноса миграции в init_state() этого не происходит, поэтому фикстура
    работает напрямую со слотом, чтобы API и тест читали одну и ту же СУБД.
    """
    conn = connect()
    yield conn
    conn.close()


def make_book(root: Path, relative: str, content: bytes = MINIMAL_PDF) -> Path:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path
