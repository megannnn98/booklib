"""Создание торрента через WebUI API qBittorrent: настоящий HTTP, поддельный сервер."""

from __future__ import annotations

import traceback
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
            "torrentFilePath": qbittorrent.added[0]["torrentFilePath"],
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


@pytest.mark.parametrize(
    ("method", "headers", "body"),
    [
        ("addTask", {}, b"<html>login</html>"),
        ("addTask", {}, b"{}"),
        ("addTask", {}, b"[]"),
        ("status", {}, b"<html>login</html>"),
        ("status", {}, b"[]"),
        ("status", {}, b"[{}]"),
        ("status", {}, b"\xff\xfe"),
        ("status", {"Content-Length": "500"}, b"[{"),
    ],
)
def test_unusable_reply_is_a_readable_error(
    qbittorrent: FakeQbittorrent, book: Path, method: str, headers: dict[str, str], body: bytes
) -> None:
    qbittorrent.replies[method] = (200, headers, body)
    with pytest.raises(torrent.TorrentError, match="qBittorrent"):
        torrent.make_torrent(book)


def test_broken_cleanup_keeps_the_original_error(qbittorrent: FakeQbittorrent, book: Path) -> None:
    qbittorrent.outcome = "Failed"
    qbittorrent.replies["deleteTask"] = (200, {"Content-Length": "500"}, b"x")
    with pytest.raises(torrent.TorrentError, match="диск полон"):
        torrent.make_torrent(book)


def test_failed_cleanup_is_logged(
    qbittorrent: FakeQbittorrent, book: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    qbittorrent.delete_status = 500
    torrent.make_torrent(book)
    assert "task-1" in capsys.readouterr().err


def test_finished_without_a_file(qbittorrent: FakeQbittorrent, book: Path) -> None:
    torrent.make_torrent(book)
    qbittorrent.replies["addTask"] = (200, {}, b'{"taskID": "task-1"}')
    qbittorrent.tasks["task-1"] = {"taskID": "task-1", "status": "Finished"}
    with pytest.raises(torrent.TorrentError):
        torrent.make_torrent(book)


def test_cache_not_writable(qbittorrent: FakeQbittorrent, book: Path) -> None:
    get_settings().cache_dir.mkdir(parents=True, exist_ok=True)
    (get_settings().cache_dir / "torrents").write_text("не каталог")
    with pytest.raises(torrent.TorrentError):
        torrent.make_torrent(book)


def test_key_is_not_sent_after_a_redirect(qbittorrent: FakeQbittorrent, book: Path) -> None:
    with FakeQbittorrent() as other:
        location = f"{other.url}/api/v2/torrentcreator/status"
        qbittorrent.replies["status"] = (302, {"Location": location}, b"")
        other.replies["status"] = (200, {}, b'[{"status": "Failed", "errorMessage": "LEAKED"}]')
        with pytest.raises(torrent.TorrentError) as caught:
            torrent.make_torrent(book)
    assert "LEAKED" not in str(caught.value)


@pytest.mark.parametrize("key", [b"SECRET\nsecond", "SECRET ключ".encode(), b"SECRET\xff", b""])
def test_malformed_key_never_shows_up_in_the_error(
    qbittorrent: FakeQbittorrent, book: Path, key: bytes
) -> None:
    get_settings().qbittorrent_key_file.write_bytes(key)
    with pytest.raises(torrent.TorrentError) as caught:
        torrent.make_torrent(book)
    assert "SECRET" not in "".join(traceback.format_exception(caught.value))


def test_result_link_does_not_lead_into_a_book(qbittorrent: FakeQbittorrent, book: Path) -> None:
    result = torrent.make_torrent(book)
    result.unlink()
    result.symlink_to(book)
    torrent.make_torrent(book)
    assert book.read_bytes() == b"book"


def test_cache_inside_the_library_is_refused(
    qbittorrent: FakeQbittorrent, book: Path, library: Path
) -> None:
    get_settings().cache_dir.mkdir(parents=True, exist_ok=True)
    (get_settings().cache_dir / "torrents").symlink_to(library)
    with pytest.raises(torrent.TorrentError, match="внутри библиотеки"):
        torrent.make_torrent(book)
    assert list(library.iterdir()) == []


def test_each_task_writes_its_own_file(qbittorrent: FakeQbittorrent, book: Path) -> None:
    first, second = torrent.make_torrent(book), torrent.make_torrent(book)
    assert first == second
    assert len({task["torrentFilePath"] for task in qbittorrent.added}) == 2
    assert list(first.parent.iterdir()) == [first]
