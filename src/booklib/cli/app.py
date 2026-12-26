"""CLI booklib (Typer). Точка входа: `booklib`."""

from __future__ import annotations

import glob as glob_module
import json
import shutil
import sys
import time
from contextlib import closing
from pathlib import Path
from typing import Annotated

import typer
import uvicorn

from booklib import autotags, bookinfo, covers, editions, opener, torrent
from booklib.api.app import app as fastapi_app
from booklib.config.settings import Settings, field_source, get_settings
from booklib.db import connect, init_state
from booklib.editions import Card, find_editions, find_unsure, load_cards
from booklib.errors import LibraryUnavailable
from booklib.grouping import AUDIO_EXTS, BOOK_EXTS, collect_groups, stats_report
from booklib.meta import normalize_basename
from booklib.paths import library_root, relative_to_root
from booklib.rootcheck import InvalidRoot
from booklib.scanner import sync
from booklib.service import apply_root, rescan
from booklib.taxonomy import apply as apply_sections
from booklib.taxonomy import classify_new
from booklib.tools import REQUIRED_TOOLS

app = typer.Typer(help="Локальный веб-каталог библиотеки", no_args_is_help=True)


@app.callback()
def prepare_state() -> None:
    """Старт любого CLI-вызова: одноразовая подготовка слота состояния.

    Пока корень ещё «до переключения» (активный на момент запуска), переносим
    legacy-состояние и пишем root.txt в слот. Дальше migrations/marker в connect()
    не выполняются — см. db.init_state.
    """
    init_state()


@app.command()
def scan(
    dry_run: bool = typer.Option(False, "--dry-run", help="только статистика, без записи в СУБД"),
    show: str | None = typer.Option(None, "--show", help="показать карточки по подстроке ключа"),
    limit: int = typer.Option(20, help="сколько карточек печатать для --show"),
) -> None:
    """Просканировать библиотеку и обновить каталог."""
    try:
        groups = collect_groups()
    except LibraryUnavailable as exc:
        typer.secho(f"ОШИБКА: {exc}", fg="red", err=True)
        raise typer.Exit(2) from exc

    if show:
        needle = show.casefold()
        matched = [g for k, g in groups.items() if needle in k.casefold()]
        typer.echo(f"совпадений: {len(matched)}")
        for group in matched[:limit]:
            title, author, year = group.title, group.author, group.year
            typer.echo(f"\n[{group.key}]")
            typer.echo(f"  название: {title}")
            typer.echo(f"  автор:    {author or '—'}   год: {year or '—'}")
            typer.echo(f"  форматы:  {', '.join(group.formats)} → {group.primary_file.name}")
            for path in group.files:
                typer.echo(f"    - {path.name}  ({path.stat().st_size / 1048576:.1f} MB)")
        return

    report = stats_report(groups)
    typer.echo(f"корень:        {get_settings().root}")
    typer.echo(f"файлов:        {report['files']}")
    typer.echo(
        f"карточек:      {report['cards']} (книг {report['books']}, аудио {report['audio']})"
    )
    typer.echo(f"мультиформат:  {report['multi_format']}, склеено: {report['merged_stems']}")
    typer.echo("расширения:    " + ", ".join(f"{k}:{v}" for k, v in report["by_ext"].items()))

    if dry_run:
        typer.echo("\n--dry-run: каталог не изменён")
        return

    conn = connect()
    try:
        stats = sync(conn, groups)
        sections = apply_sections(conn)
        tag_stats = autotags.apply(conn)
        edition_stats = editions.apply(conn)
    except LibraryUnavailable as exc:
        typer.secho(f"ОШИБКА: {exc}", fg="red", err=True)
        raise typer.Exit(2) from exc
    finally:
        conn.close()

    typer.echo("\n" + "  ".join(f"{k}={v}" for k, v in stats.items()))
    typer.echo("разделы: " + "  ".join(f"{k}={v}" for k, v in sections.items()))
    typer.echo("автотеги: " + "  ".join(f"{k}={v}" for k, v in tag_stats.items()))
    typer.echo("издания: " + "  ".join(f"{k}={v}" for k, v in edition_stats.items()))


@app.command("covers")
def covers_cmd(
    force: bool = typer.Option(False, "--force", help="перегенерировать даже готовые"),
    only: str | None = typer.Option(None, "--only", help="только карточки по подстроке ключа"),
    workers: int = typer.Option(0, help="потоков (0 — из настроек)"),
    report: bool = typer.Option(False, "--report", help="книги без обложки и причины"),
) -> None:
    """Сгенерировать превью обложек."""
    if report:
        covers.report()
        return

    started = time.time()
    try:
        stats = covers.generate(
            force=force, only=only, workers=workers or get_settings().cover_workers
        )
    except LibraryUnavailable as exc:
        typer.secho(f"ОШИБКА: {exc}", fg="red", err=True)
        raise typer.Exit(2) from exc
    typer.echo("  ".join(f"{k}={v}" for k, v in stats.items()))
    typer.echo(f"время: {time.time() - started:.1f} с   кэш: {get_settings().cover_dir}")


INFO_LABELS = {
    "author": "автор",
    "year": "год издания",
    "publisher": "издательство",
    "language": "язык",
    "genre": "жанр",
    "isbn": "ISBN",
    "description": "описание",
    "scans": "сканы без текста",
    "errors": "не прочитано",
}


@app.command("cards")
def cards_cmd(
    force: bool = typer.Option(False, "--force", help="перечитать даже готовые"),
    only: str | None = typer.Option(None, "--only", help="только книги по подстроке ключа"),
    workers: int = typer.Option(0, help="потоков (0 — из настроек)"),
    report: bool = typer.Option(False, "--report", help="только отчёт о заполненности"),
) -> None:
    """Прочитать из файлов сведения для карточек: издательство, язык, описание."""
    if not report:

        def progress(done: int, total: int) -> None:
            if done % 200 == 0 or done == total:
                typer.echo(f"  {done}/{total}")

        started = time.time()
        try:
            stats = bookinfo.generate(
                force=force,
                only=only,
                workers=workers or get_settings().cover_workers,
                progress=progress,
            )
        except LibraryUnavailable as exc:
            typer.secho(f"ОШИБКА: {exc}", fg="red", err=True)
            raise typer.Exit(2) from exc
        typer.echo("  ".join(f"{k}={v}" for k, v in stats.items()))
        typer.echo(f"время: {time.time() - started:.1f} с\n")

    with closing(connect()) as conn:
        filled = bookinfo.coverage(conn)
    books = filled["books"]
    typer.echo(f"книг: {books}, прочитано: {filled['processed']}")
    for name, label in INFO_LABELS.items():
        share = filled[name] / books if books else 0.0
        typer.echo(f"{filled[name]:5d}  {share:4.0%}  {label}")


@app.command("describe")
def describe_cmd(
    source: Annotated[Path, typer.Argument(help='JSON вида {"ключ карточки": "описание"}')],
) -> None:
    """Загрузить написанные описания книг. Они важнее описаний из файлов."""
    texts = json.loads(source.read_text(encoding="utf-8"))
    with closing(connect()) as conn:
        unknown = bookinfo.import_descriptions(conn, texts)
        left = conn.execute(
            "SELECT COUNT(*) AS n FROM books b LEFT JOIN book_info i ON i.book_key = b.key "
            "LEFT JOIN descriptions d ON d.book_key = b.key "
            "WHERE b.missing = 0 AND COALESCE(d.text, i.description) IS NULL"
        ).fetchone()["n"]
    typer.echo(f"загружено: {len(texts) - len(unknown)}, книг без описания: {left}")
    for key in unknown:
        typer.secho(f"нет такой карточки: {key}", fg="yellow", err=True)


@app.command("editions")
def editions_cmd() -> None:
    """Показать, какие карточки считаются изданиями одной книги. Ничего не меняет."""
    if not library_root().is_dir():
        typer.secho(f"ОШИБКА: корень недоступен: {library_root()}", fg="red", err=True)
        raise typer.Exit(2)
    with closing(connect()) as conn:
        cards = load_cards(conn)
    groups = find_editions(cards)
    unsure = find_unsure(cards, groups)

    def print_groups(title: str, items: list[tuple[Card, ...]]) -> None:
        typer.echo(f"\n## {title}: {len(items)}")
        for group in sorted(items, key=lambda g: g[0].title.casefold()):
            typer.echo(f"\n### {group[0].title}")
            for card in group:
                typer.echo(
                    f"- {card.author or 'автор?'}, {card.year or 'год?'}, "
                    f"{'/'.join(card.formats)}, {card.size / 1048576:.1f} МБ: {card.key}"
                )

    joined = sum(len(g.cards) for g in groups)
    typer.echo(f"групп: {len(groups)}, карточек: {joined}, станет меньше на {joined - len(groups)}")
    print_groups("Не объединены, решить вручную", unsure)
    print_groups("Объединятся: одинаковый файл", [g.cards for g in groups if g.same_file])
    print_groups("Объединятся: название и автор", [g.cards for g in groups if not g.same_file])


@app.command()
def sections() -> None:
    """Применить разделы к каталогу и показать раскладку."""
    conn = connect()
    stats = apply_sections(conn)
    rows = conn.execute(
        "SELECT section, COUNT(*) AS n FROM books WHERE missing = 0 GROUP BY 1 ORDER BY n DESC"
    ).fetchall()
    conn.close()
    for row in rows:
        typer.echo(f"{row['n']:4d}  {row['section']}")
    typer.echo("\nисточники: " + "  ".join(f"{k}={v}" for k, v in stats.items()))


@app.command("tags")
def tags_cmd(
    dry_run: bool = typer.Option(False, "--dry-run", help="покрытие без записи в СУБД"),
    top: int = typer.Option(30, help="сколько тегов печатать"),
) -> None:
    """Пересобрать автотеги по tag_rules.json и показать покрытие."""
    conn = connect()
    try:
        if dry_run:
            report = autotags.preview(conn)
        else:
            stats = autotags.apply(conn)
            typer.echo("  ".join(f"{k}={v}" for k, v in stats.items()))
            report = autotags.coverage(conn)
    finally:
        conn.close()

    books, tagged = report["books"], report["tagged"]
    share = tagged / books if books else 0.0
    typer.echo(f"с тегами: {tagged}/{books} ({share:.0%}), без тегов: {books - tagged}")
    for name, n in report["tags"][:top]:
        typer.echo(f"{n:4d}  {name}")
    typer.echo("\nбез тегов по разделам:")
    for section, n in report["untagged_by_section"]:
        typer.echo(f"{n:4d}  {section}")
    if dry_run:
        typer.echo("\n--dry-run: каталог не изменён")


@app.command("classify")
def classify_cmd(path: str) -> None:
    """Показать, в какой раздел попадёт новая книга с таким путём."""
    section, source = classify_new(path)
    typer.echo(f"{path}\n  -> {section}  (источник: {source})")


def _resolve_keys(raw: str) -> list[str]:
    """Преобразовать аргумент в список ключей карточек.

    Поддерживает:
    - glob-паттерны с * и ? (раскрываются относительно корня библиотеки);
    - путь к файлу → ключ карточки (reldir/normalized_basename);
    - путь к папке → ключи всех книжных файлов в ней;
    - иначе считается готовым ключом карточки.
    """
    root = library_root()
    keys: list[str] = []

    if any(ch in raw for ch in ("*", "?")):
        pattern = root / raw if not Path(raw).is_absolute() else Path(raw)
        for match in glob_module.glob(str(pattern), recursive=True):
            keys.extend(_resolve_keys(match))
        return keys

    path = Path(raw)
    if not path.is_absolute():
        path = root / path

    all_exts = frozenset(BOOK_EXTS) | frozenset(AUDIO_EXTS)
    if path.is_file():
        ext = path.suffix.lower()
        if ext not in all_exts:
            return []
        parent = path.parent
        reldir = "" if parent == root else relative_to_root(parent)
        stem = "__audio__" if ext in AUDIO_EXTS else normalize_basename(path.stem)
        key = f"{reldir}/{stem}" if reldir else stem
        return [key]

    if path.is_dir():
        for child in sorted(path.rglob("*")):
            if child.is_file() and child.suffix.lower() in all_exts:
                keys.extend(_resolve_keys(str(child)))
        return keys

    return [raw]


@app.command("set-section")
def set_section_cmd(
    section: str,
    keys: list[str],
) -> None:
    """Перенести одну или много книг в указанный раздел (запись в overrides)."""
    with closing(connect()) as conn:
        resolved: list[str] = []
        for raw in keys:
            resolved.extend(_resolve_keys(raw))
        if not resolved:
            typer.echo("не удалось определить ни одного ключа карточки")
            raise typer.Exit(code=1)

        seen: set[str] = set()
        moved, already, missing = 0, 0, 0
        for key in resolved:
            if key in seen:
                continue
            seen.add(key)
            base = conn.execute("SELECT section FROM books WHERE key = ?", (key,)).fetchone()
            if base is None:
                typer.echo(f"  нет карточки: {key}")
                missing += 1
                continue
            if base["section"] == section:
                already += 1
                continue
            conn.execute(
                "INSERT INTO overrides(key, section, updated_at) VALUES(?,?,?) "
                "ON CONFLICT(key) DO UPDATE SET section=excluded.section, updated_at=excluded.updated_at",
                (key, section, time.time()),
            )
            moved += 1
            typer.echo(f"  ✓ {key}  →  {section}")
        conn.commit()

    typer.echo(f"\nитого: перенесено {moved}, уже в разделе {already}, не найдено {missing}")


@app.command("config")
def config_cmd(
    root: str | None = typer.Option(None, "--root", help="сменить корень библиотеки"),
    reset: bool = typer.Option(
        False, "--reset", help="снять рантайм-конфиг (вернуться к env/умолчанию)"
    ),
) -> None:
    """Рантайм-конфиг: cache_dir/config.json поверх env.

    Без флагов печатает активные настройки и их источники
    (config > env > .env > умолчание).
    """
    if reset:
        path = get_settings().runtime_config_path
        path.unlink(missing_ok=True)
        get_settings.cache_clear()
        typer.echo(f"рантайм-конфиг снят: {path}")
        return

    if root:
        # apply_root из service: валидация → запись конфига → рескан атомарно
        # под замком (как в API). Раньше write_runtime_config звался до rescan(),
        # вне замка, — ровно то, что в API-ветке чинили отдельным коммитом.
        try:
            stats = apply_root(root)
        except (InvalidRoot, LibraryUnavailable) as exc:
            typer.secho(f"ОШИБКА: {exc}", fg="red", err=True)
            raise typer.Exit(2) from exc
        typer.echo(f"корень применён: {get_settings().root}")
        typer.echo("  ".join(f"{k}={v}" for k, v in stats.items()))
        return

    settings = get_settings()
    typer.echo(f"root:          {settings.root}   (источник: {field_source('root')})")
    typer.echo(
        f"scan_on_start: {settings.scan_on_start}   (источник: {field_source('scan_on_start')})"
    )
    typer.echo(f"cache_dir:     {settings.cache_dir}")
    typer.echo(f"слот:          {settings.slot_dir}")
    typer.echo(f"СУБД:          {settings.db_path}")
    typer.echo(f"обложки:       {settings.cover_dir}")
    typer.echo(f"файл конфига:  {settings.runtime_config_path}")


@app.command("open")
def open_cmd(
    key: str,
    dry_run: bool = typer.Option(False, "--dry-run", help="проверить путь, не открывая nemo"),
) -> None:
    """Открыть папку с книгой в файловом менеджере."""
    try:
        if dry_run:
            typer.echo(str(opener.resolve_target(key)))
        else:
            typer.echo(json.dumps(opener.open_book(key), ensure_ascii=False))
    except opener.OpenError as exc:
        typer.secho(f"ОШИБКА: {exc}", fg="red", err=True)
        raise typer.Exit(1) from exc


def _check(ok: bool, line: str) -> int:
    """Напечатать строку проверки и вернуть её вклад в счётчик проблем.

    Пять копий `problems += 0 if ok else 1` рядом с пятью f-строками с галочкой
    читались хуже, чем один helper: галочка и счётчик не могут разъехаться.
    """
    typer.echo(f"{'✓' if ok else '✗'} {line}")
    return 0 if ok else 1


def _catalog_line(settings: Settings, mounted: bool) -> tuple[bool, str]:
    """Строка про каталог: 0 карточек при смонтированном корне — это проблема.

    Иначе расхождение «конфиг указывает не на библиотеку» выглядело бы как
    нормальное состояние (✓ и exit 0).
    """
    if not settings.db_path.exists():
        return False, f"каталог      СУБД ещё нет: {settings.db_path}"
    with closing(connect()) as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS n, SUM(missing) AS missing, SUM(has_cover) AS covers FROM books"
        ).fetchone()
    if row["n"] == 0 and mounted:
        return False, "каталог      0 карточек — каталог пуст, проверьте корень (booklib config)"
    return True, (
        f"каталог      {row['n']} карточек, обложек {row['covers'] or 0}, "
        f"пропало {row['missing'] or 0}"
    )


@app.command("torrent")
def torrent_cmd(file: Path) -> None:
    """Создать .torrent из файла через запущенный qBittorrent."""
    try:
        typer.echo(str(torrent.make_torrent(file)))
    except torrent.TorrentError as exc:
        typer.secho(f"ОШИБКА: {exc}", fg="red", err=True)
        raise typer.Exit(1) from exc


@app.command()
def doctor() -> None:
    """Проверить окружение: утилиты, библиотеку, каталог."""
    settings = get_settings()
    problems = 0

    for tool in REQUIRED_TOOLS:
        found = shutil.which(tool)
        problems += _check(bool(found), f"{tool:<12} {found or 'НЕ НАЙДЕН'}")

    mounted = settings.root.is_dir()
    problems += _check(mounted, f"библиотека   {settings.root}")
    typer.echo(f"корень:      источник {field_source('root')}")
    typer.echo(f"слот:        {settings.slot_dir}")

    problems += _check(*_catalog_line(settings, mounted))

    for name in ("taxonomy.json", "rules.json"):
        path, source = settings.resolve_config_file(name)
        problems += _check(path.exists(), f"{name:<13} {path} ({source})")

    raise typer.Exit(1 if problems else 0)


@app.command()
def serve(
    host: str | None = typer.Option(None, help="по умолчанию из настроек (127.0.0.1)"),
    port: int | None = typer.Option(None),
    reload: bool = typer.Option(False, "--reload"),
    scan_on_start: bool | None = typer.Option(None, "--scan/--no-scan"),
) -> None:
    """Поднять веб-витрину."""
    settings = get_settings()
    do_scan = settings.scan_on_start if scan_on_start is None else scan_on_start

    if do_scan:
        try:
            typer.echo(f"скан при старте: {rescan()}")
        except LibraryUnavailable as exc:
            print(f"библиотека недоступна, каталог оставлен как есть: {exc}", file=sys.stderr)

    uvicorn.run(
        "booklib.api.app:app" if reload else fastapi_app,
        host=host or settings.host,
        port=port or settings.port,
        reload=reload,
        log_level="warning",
        # Caddy проставляет X-Forwarded-For автоматически. Права Booklib
        # определяет только по непосредственному peer, поэтому не позволяем
        # Uvicorn заменить loopback-peer значением этого заголовка.
        proxy_headers=False,
    )


def main() -> None:
    app()


if __name__ == "__main__":
    main()
