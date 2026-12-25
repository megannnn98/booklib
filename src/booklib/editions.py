"""Какие карточки каталога — издания одной книги.

Одного названия мало: «Даосизм» есть у трёх разных авторов. Поэтому карточки
объединяются, если название совпало и автор не противоречит, либо если в них
лежит один и тот же файл. Год не сравниваем: разные годы — издания одной книги.

Модуль только вычисляет группы. Карточки, правки и теги он не меняет.
"""

from __future__ import annotations

import filecmp
import json
import re
import sqlite3
from collections import defaultdict
from dataclasses import dataclass
from itertools import combinations
from pathlib import Path

from booklib.paths import library_root

# «+» и «#» значимы: «Head First C» и «Head First C++» — разные книги.
SEPARATORS_RE = re.compile(r"[^\w+#]+|_+")
# Короче — инициалы, по ним автора не сравнить.
MIN_AUTHOR_WORD = 3
# «Том 4» попадает в автора из имён файлов вида «Том 4 - Название».
# «Том 1» без автора ничего не говорит о книге: он есть и у Канта, и у Шаламова.
VOLUME_ONLY_RE = re.compile(r"(?:(?:том|часть|книга|т|ч|vol|volume|part) )?[\divx]+")
# «3. Сумма технологии» — номер в подборке, а не часть названия.
LIST_NUMBER_RE = re.compile(r"^\d{1,2}\.\s*(?=[^\W\d])")
# Решебник к учебнику: название то же, книга другая.
SOLUTIONS_RE = re.compile(r"\b(?:sm for|solutions? manual|solutions? (?:for|to))\b", re.IGNORECASE)
NOT_AUTHOR_WORDS = frozenset({"том", "часть", "книга", "vol", "volume", "part", "ред", "for"})


@dataclass(frozen=True)
class Card:
    key: str
    title: str
    author: str | None
    year: int | None
    formats: tuple[str, ...]
    files: tuple[str, ...]
    size: int


@dataclass(frozen=True)
class EditionGroup:
    cards: tuple[Card, ...]
    # Есть совпавшие байт в байт файлы
    same_file: bool


def _words(value: str | None) -> list[str]:
    return SEPARATORS_RE.sub(" ", (value or "").casefold().replace("ё", "е")).split()


def title_key(title: str, author: str | None = None) -> str:
    words = _words(LIST_NUMBER_RE.sub("", title))
    if words and SOLUTIONS_RE.search(f"{author or ''} {title}"):
        words.append("#solutions")
    return " ".join(words)


def author_words(author: str | None) -> frozenset[str]:
    """Слова, по которым узнаём автора: «Лем С.» и «Станислав Лем» → общее «лем»."""
    return frozenset(
        w
        for w in _words(author)
        if len(w) >= MIN_AUTHOR_WORD and not w.isdigit() and w not in NOT_AUTHOR_WORDS
    )


class _Union:
    """Система непересекающихся множеств по ключам карточек."""

    def __init__(self) -> None:
        self._parent: dict[str, str] = {}

    def find(self, key: str) -> str:
        while (parent := self._parent.get(key, key)) != key:
            key = parent
        return key

    def join(self, left: str, right: str) -> None:
        self._parent[self.find(right)] = self.find(left)


def _by_title(cards: list[Card]) -> list[list[Card]]:
    groups: dict[str, list[Card]] = defaultdict(list)
    for card in cards:
        if key := title_key(card.title, card.author):
            groups[key].append(card)
    return [group for group in groups.values() if len(group) > 1]


def _join_by_title(cards: list[Card], union: _Union) -> None:
    for same in _by_title(cards):
        known = [c for c in same if author_words(c.author)]
        unknown = [c for c in same if not author_words(c.author)]
        for left, right in combinations(known, 2):
            if author_words(left.author) & author_words(right.author):
                union.join(left.key, right.key)
        if VOLUME_ONLY_RE.fullmatch(title_key(same[0].title)):
            continue
        if known:
            # Автор названия один — книга без автора его же. Иначе неясно, чья она.
            joinable = len({union.find(c.key) for c in known}) == 1
        else:
            # Автора нет ни у кого. Разные форматы — одна книга, разложенная по
            # папкам FB2/PDF/RTF. Один формат с разным содержимым — чаще чужие
            # документы с мусорным названием («TEAM_DDU», «Springer»).
            formats = [f for c in unknown for f in c.formats]
            joinable = len(formats) == len(set(formats))
        if joinable:
            for card in unknown:
                union.join(same[0].key, card.key)
            union.join(same[0].key, (known or unknown)[0].key)


def _join_by_file(cards: list[Card], union: _Union) -> set[str]:
    """Объединить карточки с одинаковым файлом. Возвращает их ключи."""
    root = library_root()
    by_size: dict[int, list[tuple[str, Path]]] = defaultdict(list)
    for card in cards:
        for relative in card.files:
            path = root / relative
            try:
                size = path.stat().st_size
            except OSError:
                continue
            if size:
                by_size[size].append((card.key, path))

    same: set[str] = set()
    for candidates in by_size.values():
        for (left, left_path), (right, right_path) in combinations(candidates, 2):
            if left == right:
                continue
            try:
                equal = filecmp.cmp(left_path, right_path, shallow=False)
            except OSError:
                continue
            if equal:
                union.join(left, right)
                same |= {left, right}
    return same


def load_cards(conn: sqlite3.Connection) -> list[Card]:
    """Живые книги с учётом ручных правок. Аудио не участвует."""
    rows = conn.execute(
        "SELECT b.key, COALESCE(o.title, b.title) AS title, "
        "COALESCE(o.author, b.author, i.author) AS author, COALESCE(b.year, i.year) AS year, "
        "b.formats_json, b.files_json, b.size FROM books b "
        "LEFT JOIN overrides o ON o.key = b.key LEFT JOIN book_info i ON i.book_key = b.key "
        "WHERE b.missing = 0 AND b.kind = 'book' ORDER BY b.key"
    ).fetchall()
    return [
        Card(
            key=r["key"],
            title=r["title"],
            author=r["author"],
            year=r["year"],
            formats=tuple(json.loads(r["formats_json"])),
            files=tuple(json.loads(r["files_json"])),
            size=r["size"],
        )
        for r in rows
    ]


def find_editions(cards: list[Card]) -> list[EditionGroup]:
    """Группы из двух и более карточек одной книги."""
    union = _Union()
    _join_by_title(cards, union)
    same_file = _join_by_file(cards, union)
    groups: dict[str, list[Card]] = defaultdict(list)
    for card in cards:
        groups[union.find(card.key)].append(card)
    return [
        EditionGroup(tuple(group), any(c.key in same_file for c in group))
        for group in groups.values()
        if len(group) > 1
    ]


def find_unsure(cards: list[Card], groups: list[EditionGroup]) -> list[tuple[Card, ...]]:
    """Одинаковое название без единого автора, которое правило не объединило."""
    group_of = {c.key: i for i, group in enumerate(groups) for c in group.cards}
    return [
        tuple(same)
        for same in _by_title(cards)
        if not any(author_words(c.author) for c in same)
        and len({group_of.get(c.key, c.key) for c in same}) > 1
    ]
