"""Создание .torrent силами запущенного qBittorrent через его WebUI API.

qBittorrent только читает книгу и пишет готовый файл в cache_dir: библиотека
остаётся read-only, раздача не запускается, трекеры не прописываются.
"""

from __future__ import annotations

import hashlib
import json
import time
from contextlib import suppress
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import ProxyHandler, Request, build_opener

from booklib.config.settings import get_settings

REQUEST_TIMEOUT_S = 10
POLL_INTERVAL_S = 0.3
# В имени файла не больше 255 байт, а кириллица занимает по два.
MAX_NAME_BYTES = 240

# Адрес локальный: http_proxy из окружения не должен увидеть ни ключ, ни запрос.
_HTTP = build_opener(ProxyHandler({}))


class TorrentError(RuntimeError):
    """Не удалось создать торрент — с человекочитаемой причиной."""


def _call(method: str, params: dict[str, str], *, post: bool = False) -> str:
    settings = get_settings()
    try:
        key = settings.qbittorrent_key_file.read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise TorrentError(
            f"нет ключа API qBittorrent: положите его в {settings.qbittorrent_key_file}"
        ) from exc

    url = f"{settings.qbittorrent_url.rstrip('/')}/api/v2/torrentcreator/{method}"
    query = urlencode(params)
    request = Request(
        url if post else f"{url}?{query}",
        data=query.encode() if post else None,
        headers={"Authorization": f"Bearer {key}"},
    )
    try:
        with _HTTP.open(request, timeout=REQUEST_TIMEOUT_S) as response:
            return response.read().decode("utf-8")
    except HTTPError as exc:
        if exc.code in (401, 403):
            raise TorrentError(
                f"qBittorrent не принял ключ API из {settings.qbittorrent_key_file}"
            ) from exc
        raise TorrentError(f"qBittorrent ответил ошибкой {exc.code}") from exc
    except (URLError, TimeoutError, ConnectionError) as exc:
        raise TorrentError(
            f"qBittorrent не отвечает на {settings.qbittorrent_url}: "
            "запущен ли он и включён ли веб-интерфейс?"
        ) from exc


def _wait(task_id: str) -> None:
    deadline = time.monotonic() + get_settings().torrent_timeout_s
    while True:
        task = json.loads(_call("status", {"taskID": task_id}))[0]
        if task["status"] == "Finished":
            return
        if task["status"] == "Failed":
            raise TorrentError(f"qBittorrent: {task.get('errorMessage') or 'неизвестная ошибка'}")
        if time.monotonic() > deadline:
            raise TorrentError("qBittorrent не успел создать торрент")
        time.sleep(POLL_INTERVAL_S)


def _target(source: Path) -> Path:
    """Каталог на каждый исходный путь: одноимённые книги не затирают друг друга."""
    digest = hashlib.sha1(str(source).encode("utf-8")).hexdigest()[:12]
    name = source.name.encode("utf-8")[:MAX_NAME_BYTES].decode("utf-8", "ignore")
    return get_settings().cache_dir / "torrents" / digest / f"{name}.torrent"


def make_torrent(source: Path) -> Path:
    """Создать .torrent для одного файла и вернуть путь к нему."""
    source = source.resolve()
    if not source.is_file():
        raise TorrentError(f"файл не найден: {source}")
    target = _target(source)
    target.parent.mkdir(parents=True, exist_ok=True)

    task = json.loads(
        _call(
            "addTask",
            {
                "sourcePath": str(source),
                "torrentFilePath": str(target.resolve()),
                # По умолчанию qBittorrent делает hybrid, а его принимают не все
                # трекеры и клиенты.
                "format": "v1",
                "ignoreDotfiles": "false",
                "startSeeding": "false",
            },
            post=True,
        )
    )
    try:
        _wait(task["taskID"])
    finally:
        # Иначе завершённые задачи копятся в qBittorrent до его лимита. Сбой уборки
        # не повод терять готовый торрент или настоящую причину ошибки.
        with suppress(TorrentError):
            _call("deleteTask", {"taskID": task["taskID"]}, post=True)
    return target
