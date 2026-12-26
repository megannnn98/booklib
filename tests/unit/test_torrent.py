"""Создание торрента через WebUI API qBittorrent: настоящий HTTP, поддельный сервер."""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from booklib import torrent
from booklib.cli.app import app
from booklib.config.settings import get_settings
from tests.fake_qbittorrent import KEY, FakeQbittorrent


@pytest.fixture
def book(tmp_path: Path) -> Path:
    path = tmp_path / "Книга & схемы.pdf"
    path.write_bytes(b"book")
    return path


def test_makes_v1_torrent_in_the_cache_and_removes_the_task(
    qbittorrent: FakeQbittorrent, book: Path
) -> None:
    result = torrent.make_torrent(book)

    assert result.read_text(encoding="utf-8") == "torrent of Книга & схемы.pdf"
    assert result.name == "Книга & схемы.pdf.torrent"
    assert result.is_relative_to(get_settings().cache_dir)
    assert qbittorrent.added == [
        {
            "sourcePath": str(book),
            "torrentFilePath": str(result),
            "format": "v1",
            "ignoreDotfiles": "false",
            "startSeeding": "false",
        }
    ]
    assert qbittorrent.tasks == {}


def test_same_name_in_two_folders_gives_two_torrents(
    qbittorrent: FakeQbittorrent, tmp_path: Path
) -> None:
    results = set()
    for folder in ("a", "b"):
        path = tmp_path / folder / "book.pdf"
        path.parent.mkdir()
        path.write_bytes(b"x")
        results.add(torrent.make_torrent(path))
    assert len(results) == 2


def test_name_at_the_filesystem_limit_still_fits(
    qbittorrent: FakeQbittorrent, tmp_path: Path
) -> None:
    book = tmp_path / ("я" * 125 + ".pdf")
    book.write_bytes(b"x")
    assert torrent.make_torrent(book).is_file()


def test_failed_task_reports_the_reason_and_is_removed(
    qbittorrent: FakeQbittorrent, book: Path
) -> None:
    qbittorrent.outcome = "Failed"
    with pytest.raises(torrent.TorrentError, match="диск полон"):
        torrent.make_torrent(book)
    assert qbittorrent.tasks == {}


def test_slow_task_times_out(
    qbittorrent: FakeQbittorrent, book: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    qbittorrent.outcome = "Running"
    monkeypatch.setattr(get_settings(), "torrent_timeout_s", 0)
    with pytest.raises(torrent.TorrentError, match="не успел"):
        torrent.make_torrent(book)
    assert qbittorrent.tasks == {}


def test_torrent_survives_a_failed_cleanup(qbittorrent: FakeQbittorrent, book: Path) -> None:
    qbittorrent.delete_status = 500
    assert torrent.make_torrent(book).is_file()


def test_wrong_key(qbittorrent: FakeQbittorrent, book: Path) -> None:
    get_settings().qbittorrent_key_file.write_text("qbt_other")
    with pytest.raises(torrent.TorrentError, match="не принял ключ"):
        torrent.make_torrent(book)


def test_missing_key_names_the_file(book: Path) -> None:
    with pytest.raises(torrent.TorrentError, match=r"qbittorrent\.key"):
        torrent.make_torrent(book)


def test_qbittorrent_not_running(book: Path) -> None:
    get_settings().qbittorrent_key_file.write_text(KEY)
    with pytest.raises(torrent.TorrentError, match="не отвечает"):
        torrent.make_torrent(book)


def test_missing_source(qbittorrent: FakeQbittorrent, tmp_path: Path) -> None:
    with pytest.raises(torrent.TorrentError, match="файл не найден"):
        torrent.make_torrent(tmp_path / "нет.pdf")
    assert qbittorrent.added == []


def test_cli_prints_the_path(qbittorrent: FakeQbittorrent, book: Path) -> None:
    result = CliRunner().invoke(app, ["torrent", str(book)])
    assert result.exit_code == 0
    assert Path(result.stdout.strip()).is_file()


def test_cli_reports_an_error(book: Path) -> None:
    result = CliRunner().invoke(app, ["torrent", str(book)])
    assert result.exit_code == 1
    assert "нет ключа" in result.output
