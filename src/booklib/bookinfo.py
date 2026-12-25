"""Сведения о книге из самих файлов: издательство, язык, жанр, описание, ISBN.

EPUB и FB2 несут готовые метаданные. У PDF и DJVU берём только то, что можно
проверить по тексту первых страниц: язык, ISBN и наличие текстового слоя.
Author и Title из свойств PDF не используем намеренно: на живой библиотеке там
чаще имя пользователя или программы («Nick», «S120134»), чем автор.

Библиотека только читается, результат живёт в таблице book_info.
"""

from __future__ import annotations

import html
import json
import re
import sqlite3
import subprocess
import time
import xml.etree.ElementTree as ET
import zipfile
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import astuple, dataclass, fields
from pathlib import Path

from booklib.config.settings import get_settings
from booklib.db import connect
from booklib.errors import LibraryUnavailable
from booklib.genres import genre_label
from booklib.paths import library_root

SOURCE_PREFERENCE = (".epub", ".fb2", ".pdf", ".djvu", ".djv")

# Сколько страниц PDF/DJVU читать: выходные данные стоят в начале книги.
TEXT_PAGES = 10
# Меньше букв на первых страницах — это скан без текстового слоя.
MIN_TEXT_LETTERS = 300
MAX_DESCRIPTION_CHARS = 5000
MAX_OPF_BYTES = 4 * 1024 * 1024
MAX_FB2_HEAD_BYTES = 1024 * 1024

FB2_HEAD_END = b"</description>"
TAG_RE = re.compile(r"<[^>]+>")
BLOCK_END_RE = re.compile(r"</(?:p|div|li|h\d)>|<br\s*/?>", re.IGNORECASE)
YEAR_RE = re.compile(r"(?<!\d)(1[5-9]\d{2}|20[0-4]\d)(?!\d)")
ISBN_RE = re.compile(
    r"ISBN(?:-1[03])?[\s:№]*((?:97[89][\s\-‐–]?)?\d(?:[\s\-‐–]?\d){8}[\s\-‐–]?[\dXxХх])"
)
# В части книг стоит трёхбуквенный код вместо двухбуквенного.
LANGUAGE_ALIASES = {"rus": "ru", "eng": "en", "ukr": "uk"}
ISBN_VALUE_RE = re.compile(r"(?:97[89])?\d{9}[\dX]")


class InfoError(RuntimeError):
    """Сведения получить не удалось — причина уходит в book_info.error."""


@dataclass
class BookInfo:
    author: str | None = None
    year: int | None = None
    publisher: str | None = None
    language: str | None = None
    genre: str | None = None
    isbn: str | None = None
    description: str | None = None
    # 1 — есть текст, 0 — скан без текстового слоя, None — неизвестно
    has_text: int | None = None

    def fill_from(self, other: BookInfo) -> None:
        """Дополнить пустые поля: первый по предпочтению файл главнее."""
        for item in fields(self):
            if getattr(self, item.name) is None:
                setattr(self, item.name, getattr(other, item.name))


INFO_COLUMNS = tuple(item.name for item in fields(BookInfo))


def _line(value: str | None) -> str | None:
    return " ".join(html.unescape(value or "").split()) or None


def _plain_text(value: str) -> str | None:
    """HTML аннотации → абзацы простого текста."""
    text = TAG_RE.sub("", BLOCK_END_RE.sub("\n", html.unescape(value)))
    lines = [" ".join(line.split()) for line in html.unescape(text).splitlines()]
    return "\n".join(line for line in lines if line)[:MAX_DESCRIPTION_CHARS] or None


def _year(value: str | None) -> int | None:
    match = YEAR_RE.search(value or "")
    return int(match[1]) if match else None


def _language(value: str | None) -> str | None:
    """«ru-RU», «RU» → «ru»."""
    code = re.split(r"[-_]", (value or "").strip().lower())[0]
    code = LANGUAGE_ALIASES.get(code, code)
    return code if re.fullmatch(r"[a-z]{2,3}", code) and code != "und" else None


def normalize_isbn(value: str) -> str | None:
    """Оставить цифры и проверить контрольную сумму: в тексте много похожих чисел."""
    digits = re.sub(r"[\s\-‐–]", "", value).upper().replace("Х", "X")
    if not ISBN_VALUE_RE.fullmatch(digits):
        return None
    if len(digits) == 10:
        total = sum((10 - i) * (10 if c == "X" else int(c)) for i, c in enumerate(digits))
        return digits if total % 11 == 0 else None
    if "X" in digits:
        return None
    total = sum((3 if i % 2 else 1) * int(c) for i, c in enumerate(digits))
    return digits if total % 10 == 0 else None


def detect_language(text: str) -> str | None:
    """Язык по тексту. Уверенно различаем русский, украинский и английский."""
    letters = [c for c in text.lower() if c.isalpha()]
    if len(letters) < MIN_TEXT_LETTERS:
        return None
    cyrillic = sum("а" <= c <= "я" or c in "ёіїєґѣ" for c in letters) / len(letters)
    if cyrillic > 0.5:
        return "uk" if sum(c in "їєґ" for c in letters) / len(letters) > 0.003 else "ru"
    words = re.findall(r"[a-z]+", text.lower())
    english = sum(w in {"the", "and", "of", "to", "in", "is"} for w in words)
    return "en" if cyrillic < 0.1 and words and english / len(words) > 0.08 else None


def _local(tag: object) -> str:
    return tag.rsplit("}", 1)[-1].lower() if isinstance(tag, str) else ""


def _from_epub(source: Path) -> BookInfo:
    with zipfile.ZipFile(source) as archive:
        name = next((n for n in archive.namelist() if n.lower().endswith(".opf")), None)
        if name is None:
            raise InfoError("в epub нет описания (opf)")
        if archive.getinfo(name).file_size > MAX_OPF_BYTES:
            raise InfoError("описание epub слишком большое")
        root = ET.fromstring(archive.read(name))

    found: dict[str, list[str]] = {}
    for node in root.iter():
        if isinstance(node.tag, str) and node.tag.startswith("{http://purl.org/dc/"):
            value = "".join(node.itertext()).strip()
            if value:
                found.setdefault(_local(node.tag), []).append(value)

    def first(tag: str) -> str | None:
        return next(iter(found.get(tag, [])), None)

    isbns = (
        normalize_isbn(re.sub(r"(?i)^(urn:)?isbn:?", "", v)) for v in found.get("identifier", [])
    )
    return BookInfo(
        author=_line(", ".join(found.get("creator", []))),
        year=_year(first("date")),
        publisher=_line(first("publisher")),
        language=_language(first("language")),
        genre=_line(", ".join(found.get("subject", []))),
        isbn=next((i for i in isbns if i), None),
        description=_plain_text(first("description") or ""),
        has_text=1,
    )


def _from_fb2(source: Path) -> BookInfo:
    with source.open("rb") as stream:
        raw = stream.read(MAX_FB2_HEAD_BYTES)
    end = raw.find(FB2_HEAD_END)
    if end < 0:
        raise InfoError("в fb2 нет раздела description")
    # Дальше идёт текст и картинки: закрываем корень сами и книгу не разбираем.
    root = ET.fromstring(raw[: end + len(FB2_HEAD_END)] + b"</FictionBook>")

    def child(node: ET.Element | None, tag: str) -> ET.Element | None:
        return next((n for n in node if _local(n.tag) == tag), None) if node is not None else None

    def text(node: ET.Element | None, tag: str) -> str | None:
        found = child(node, tag)
        return _line("".join(found.itertext())) if found is not None else None

    description = child(root, "description")
    title = child(description, "title-info")
    publish = child(description, "publish-info")
    if title is None:
        raise InfoError("в fb2 нет title-info")

    authors = []
    for node in title:
        if _local(node.tag) == "author":
            parts = (text(node, tag) for tag in ("first-name", "middle-name", "last-name"))
            authors.append(" ".join(p for p in parts if p) or text(node, "nickname") or "")
    genres = [_line(n.text) for n in title if _local(n.tag) == "genre"]
    annotation = child(title, "annotation")
    return BookInfo(
        author=", ".join(a for a in authors if a) or None,
        year=_year(text(publish, "year")),
        publisher=text(publish, "publisher"),
        language=_language(text(title, "lang")),
        genre=", ".join(g for g in genres if g) or None,
        isbn=normalize_isbn(text(publish, "isbn") or ""),
        description=(
            "\n".join(line for n in annotation if (line := _line("".join(n.itertext()))))[
                :MAX_DESCRIPTION_CHARS
            ]
            or _line(annotation.text)
            if annotation is not None
            else None
        ),
        has_text=1,
    )


def _from_pages(cmd: list[str]) -> BookInfo:
    timeout = get_settings().render_timeout_s
    try:
        result = subprocess.run(cmd, capture_output=True, timeout=timeout, check=False)
    except subprocess.TimeoutExpired as exc:
        raise InfoError(f"таймаут {timeout} с: {cmd[0]}") from exc
    except FileNotFoundError as exc:
        raise InfoError(f"утилита не найдена: {cmd[0]}") from exc
    if result.returncode != 0:
        stderr = result.stderr.decode("utf-8", "replace").strip()
        raise InfoError(f"{cmd[0]}: {stderr[:200] or f'код {result.returncode}'}")
    text = result.stdout.decode("utf-8", "replace")
    isbns = (normalize_isbn(m[1]) for m in ISBN_RE.finditer(text))
    return BookInfo(
        language=detect_language(text),
        isbn=next((i for i in isbns if i), None),
        has_text=int(sum(c.isalpha() for c in text) >= MIN_TEXT_LETTERS),
    )


def _from_pdf(source: Path) -> BookInfo:
    return _from_pages(["pdftotext", "-l", str(TEXT_PAGES), str(source), "-"])


def _from_djvu(source: Path) -> BookInfo:
    return _from_pages(["djvutxt", f"--page=1-{TEXT_PAGES}", str(source)])


EXTRACTORS: dict[str, Callable[[Path], BookInfo]] = {
    ".epub": _from_epub,
    ".fb2": _from_fb2,
    ".pdf": _from_pdf,
    ".djvu": _from_djvu,
    ".djv": _from_djvu,
}


def extract(files: list[str]) -> tuple[BookInfo, str | None]:
    """Собрать сведения со всех файлов книги. Второе значение — ошибки чтения."""
    info = BookInfo()
    errors: list[str] = []
    known = [f for f in files if Path(f).suffix.lower() in EXTRACTORS]
    if not known:
        return info, "формат без сведений"
    for relative in sorted(
        known, key=lambda f: (SOURCE_PREFERENCE.index(Path(f).suffix.lower()), f)
    ):
        extension = Path(relative).suffix.lower()
        try:
            info.fill_from(EXTRACTORS[extension](library_root() / relative))
        except Exception as exc:
            # Широко намеренно, как в covers.generate: битые файлы — штатная
            # ситуация, одна книга не должна ронять весь проход.
            errors.append(f"{extension}: {type(exc).__name__}: {exc}")
    return info, "; ".join(errors)[:300] or None


def generate(
    force: bool = False,
    only: str | None = None,
    workers: int = 4,
    progress: Callable[[int, int], None] | None = None,
) -> dict[str, int]:
    """Прочитать сведения о новых и изменившихся книгах."""
    root = library_root()
    if not root.is_dir():
        raise LibraryUnavailable(f"корень библиотеки недоступен: {root}")
    conn = connect()
    try:
        query = (
            "SELECT b.key, b.files_json, b.mtime, b.size, i.mtime AS seen_mtime, "
            "i.size AS seen_size FROM books b LEFT JOIN book_info i ON i.book_key = b.key "
            "WHERE b.missing = 0"
        )
        params: tuple[str, ...] = ()
        if only:
            query += " AND instr(b.key, ?) > 0"
            params = (only,)
        rows = conn.execute(query, params).fetchall()
        todo = [
            r for r in rows if force or (r["mtime"], r["size"]) != (r["seen_mtime"], r["seen_size"])
        ]
        stats = {"read": 0, "skipped": len(rows) - len(todo), "failed": 0, "vanished": 0}

        def work(row: sqlite3.Row) -> tuple[sqlite3.Row, BookInfo | None, str | None]:
            files = json.loads(row["files_json"])
            # Диск могли отключить посреди прохода: прежние сведения не затираем.
            if not all((root / f).exists() for f in files):
                return row, None, None
            return row, *extract(files)

        columns = ("book_key", *INFO_COLUMNS, "error", "mtime", "size", "updated_at")
        insert = (
            f"INSERT OR REPLACE INTO book_info({', '.join(columns)}) "
            f"VALUES({', '.join('?' * len(columns))})"
        )
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for done, (row, info, error) in enumerate(pool.map(work, todo), start=1):
                if info is None:
                    stats["vanished"] += 1
                else:
                    values = (error, row["mtime"], row["size"], time.time())
                    conn.execute(insert, (row["key"], *astuple(info), *values))
                    # Проход длится минуты: не держим блокировку записи СУБД.
                    conn.commit()
                    stats["failed" if error else "read"] += 1
                if progress:
                    progress(done, len(todo))
        return stats
    finally:
        conn.close()


def details(conn: sqlite3.Connection, key: str) -> dict[str, str | int | None] | None:
    """Сведения для карточки книги. None — такой книги нет в каталоге."""
    columns = ", ".join(f"i.{name}" for name in INFO_COLUMNS if name != "description")
    row = conn.execute(
        f"SELECT {columns}, COALESCE(d.text, i.description) AS description "
        "FROM books b LEFT JOIN book_info i ON i.book_key = b.key "
        "LEFT JOIN descriptions d ON d.book_key = b.key WHERE b.key = ?",
        (key,),
    ).fetchone()
    if row is None:
        return None
    return {**dict(row), "genre": genre_label(row["genre"])}


def coverage(conn: sqlite3.Connection) -> dict[str, int]:
    """Сколько живых книг имеют каждое из полей."""
    counts = ", ".join(f"COUNT(i.{name}) AS {name}" for name in INFO_COLUMNS)
    row = conn.execute(
        f"SELECT COUNT(*) AS books, COUNT(i.book_key) AS processed, {counts}, "
        "COALESCE(SUM(i.has_text = 0), 0) AS scans, COUNT(i.error) AS errors "
        "FROM books b LEFT JOIN book_info i ON i.book_key = b.key WHERE b.missing = 0"
    ).fetchone()
    return dict(row)


def import_descriptions(conn: sqlite3.Connection, texts: dict[str, str]) -> list[str]:
    """Сохранить написанные описания. Возвращает ключи, которых нет в каталоге.

    Они лежат отдельно от book_info: ту таблицу перезаписывает чтение файлов.
    """
    known = {row["key"] for row in conn.execute("SELECT key FROM books")}
    now = time.time()
    conn.executemany(
        "INSERT OR REPLACE INTO descriptions(book_key, text, updated_at) VALUES(?, ?, ?)",
        [(key, text.strip(), now) for key, text in texts.items() if key in known and text.strip()],
    )
    conn.commit()
    return [key for key in texts if key not in known]
