"""Создание .torrent силами запущенного qBittorrent через его WebUI API.

qBittorrent только читает книгу и пишет готовый файл в cache_dir: библиотека
остаётся read-only, раздача не запускается, трекеры не прописываются.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import tempfile
import time
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from booklib.config.settings import get_settings

REQUEST_TIMEOUT_S = 10
POLL_INTERVAL_S = 0.3
# В имени файла не больше 255 байт, а кириллица занимает по два.
MAX_NAME_BYTES = 240


class TorrentError(RuntimeError):
    """Не удалось создать торрент — с человекочитаемой причиной."""


class _NoRedirect(HTTPRedirectHandler):
    """urllib повторяет Authorization и на чужом адресе, поэтому 3xx — ошибка."""

    def redirect_request(self, *_args: object) -> None:
        return None


# Адрес локальный: http_proxy из окружения не должен увидеть ни ключ, ни запрос.
_HTTP = build_opener(ProxyHandler({}), _NoRedirect)


def _api_key() -> str:
    path = get_settings().qbittorrent_key_file
    try:
        key = path.read_bytes().strip()
    except OSError as exc:
        raise TorrentError(f"нет ключа API qBittorrent: положите его в {path}") from exc
    # Непригодный заголовок http.client цитирует в исключении целиком, вместе с ключом.
    if not re.fullmatch(rb"[!-~]+", key):
        raise TorrentError(f"в {path} лежит не ключ API qBittorrent")
    return key.decode("ascii")


def _call(method: str, params: dict[str, str], *, post: bool = False) -> bytes:
    settings = get_settings()
    url = f"{settings.qbittorrent_url.rstrip('/')}/api/v2/torrentcreator/{method}"
    query = urlencode(params)
    request = Request(
        url if post else f"{url}?{query}",
        data=query.encode() if post else None,
        headers={"Authorization": f"Bearer {_api_key()}"},
    )
    try:
        with _HTTP.open(request, timeout=REQUEST_TIMEOUT_S) as response:
            return response.read()
    except HTTPError as exc:
        if exc.code in (401, 403):
            raise TorrentError(
                f"qBittorrent не принял ключ API из {settings.qbittorrent_key_file}"
            ) from exc
        raise TorrentError(f"qBittorrent ответил ошибкой {exc.code}") from exc
    except (OSError, HTTPException) as exc:
        raise TorrentError(
            f"qBittorrent не отвечает на {settings.qbittorrent_url}: "
            "запущен ли он и включён ли веб-интерфейс?"
        ) from exc


def _add_task(source: Path, target: Path) -> str:
    reply = _call(
        "addTask",
        {
            "sourcePath": str(source),
            "torrentFilePath": str(target),
            # По умолчанию qBittorrent делает hybrid, а его принимают не все
            # трекеры и клиенты.
            "format": "v1",
            "ignoreDotfiles": "false",
            "startSeeding": "false",
        },
        post=True,
    )
    try:
        return str(json.loads(reply)["taskID"])
    except (ValueError, LookupError, TypeError) as exc:
        raise TorrentError("непонятный ответ qBittorrent на создание задачи") from exc


def _wait(task_id: str) -> None:
    deadline = time.monotonic() + get_settings().torrent_timeout_s
    while True:
        reply = _call("status", {"taskID": task_id})
        try:
            task = json.loads(reply)[0]
            status, reason = task["status"], task.get("errorMessage")
        except (ValueError, LookupError, TypeError) as exc:
            raise TorrentError("непонятный ответ qBittorrent о состоянии задачи") from exc
        if status == "Finished":
            return
        if status == "Failed":
            raise TorrentError(f"qBittorrent: {reason or 'неизвестная ошибка'}")
        if time.monotonic() > deadline:
            raise TorrentError("qBittorrent не успел создать торрент")
        time.sleep(POLL_INTERVAL_S)


def _delete_task(task_id: str) -> None:
    """Завершённые задачи копятся в qBittorrent до его лимита.

    Сбой уборки не повод терять готовый торрент или настоящую причину ошибки,
    но в журнале он нужен: иначе упор в лимит будет необъясним.
    """
    try:
        _call("deleteTask", {"taskID": task_id}, post=True)
    except TorrentError as exc:
        print(f"torrent: задача {task_id} не удалена: {exc}", file=sys.stderr, flush=True)


def _target(source: Path) -> Path:
    """Каталог на каждый исходный путь: одноимённые книги не затирают друг друга."""
    settings = get_settings()
    digest = hashlib.sha1(str(source).encode("utf-8")).hexdigest()[:12]
    folder = (settings.cache_dir / "torrents" / digest).resolve()
    if folder.is_relative_to(settings.root.resolve()):
        raise TorrentError(f"каталог торрентов оказался внутри библиотеки: {folder}")
    name = source.name.encode("utf-8")[:MAX_NAME_BYTES].decode("utf-8", "ignore")
    return folder / f"{name}.torrent"


def make_torrent(source: Path) -> Path:
    """Создать .torrent для одного файла и вернуть путь к нему."""
    source = source.resolve()
    if not source.is_file():
        raise TorrentError(f"файл не найден: {source}")
    target = _target(source)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        # У каждой задачи свой файл, готовый подменяется целиком: параллельный
        # запрос той же книги не увидит недописанный торрент.
        with tempfile.TemporaryDirectory(dir=target.parent) as workdir:
            draft = Path(workdir) / "result.torrent"
            task_id = _add_task(source, draft)
            try:
                _wait(task_id)
            finally:
                _delete_task(task_id)
            os.replace(draft, target)
    except OSError as exc:
        raise TorrentError(f"не удалось сохранить торрент: {exc}") from exc
    return target
