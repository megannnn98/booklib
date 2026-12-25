"""Жанровые коды FB2 → русские названия для карточки книги."""

from __future__ import annotations

import re

MAX_GENRES = 5

SF_SECTION = "Научная фантастика"
FICTION_SECTION = "Художественная литература"
# Коды FB2 (sf_social, prose_classic) и подписи издательств в EPUB.
SF_GENRE_RE = re.compile(r"(?:^|_)sf(?:_|$)|фантастик|science fiction", re.IGNORECASE)
FICTION_GENRE_RE = re.compile(
    r"^(?:foreign_|child_)?(?:prose|detective|det_|thriller|poetry|dramaturgy|adventure|tale)"
    r"|^(?:literature_short|humor_prose)$|\bпроза\b|\bпоэзия\b",
    re.IGNORECASE,
)

FB2_GENRES = {
    "adventure": "Приключения",
    "antique": "Старинная литература",
    "antique_ant": "Античная литература",
    "antique_east": "Древневосточная литература",
    "child_prose": "Детская проза",
    "child_sf": "Детская фантастика",
    "child_tale": "Сказки",
    "children": "Детская литература",
    "comp_hard": "Компьютерное железо",
    "comp_osnet": "ОС и сети",
    "comp_programming": "Программирование",
    "computers": "Компьютеры",
    "detective": "Детектив",
    "dramaturgy": "Драматургия",
    "economics": "Экономика",
    "foreign_antique": "Зарубежная старинная литература",
    "foreign_business": "Зарубежная деловая литература",
    "foreign_edu": "Зарубежная образовательная литература",
    "foreign_humor": "Зарубежный юмор",
    "foreign_prose": "Зарубежная проза",
    "foreign_sf": "Зарубежная фантастика",
    "home_health": "Здоровье",
    "humor": "Юмор",
    "humor_prose": "Юмористическая проза",
    "literature_short": "Рассказы",
    "nonf_biography": "Биографии и мемуары",
    "nonf_criticism": "Критика",
    "nonf_publicism": "Публицистика",
    "nonfiction": "Документальная литература",
    "poetry": "Поэзия",
    "prose": "Проза",
    "prose_classic": "Классическая проза",
    "prose_contemporary": "Современная проза",
    "prose_counter": "Контркультура",
    "prose_history": "Историческая проза",
    "prose_military": "Военная проза",
    "prose_rus_classic": "Русская классика",
    "prose_su_classics": "Советская классика",
    "psy_theraphy": "Психотерапия",
    "reference": "Справочная литература",
    "religion": "Религия",
    "religion_esoterics": "Эзотерика",
    "romance_sf": "Любовная фантастика",
    "sci_biology": "Биология",
    "sci_chem": "Химия",
    "sci_culture": "Культурология",
    "sci_history": "История",
    "sci_linguistic": "Языкознание",
    "sci_math": "Математика",
    "sci_medicine": "Медицина",
    "sci_philosophy": "Философия",
    "sci_phys": "Физика",
    "sci_politics": "Политика",
    "sci_popular": "Научно-популярная литература",
    "sci_psychology": "Психология",
    "sci_religion": "Религиоведение",
    "sci_social_studies": "Обществознание",
    "sci_tech": "Техника",
    "science": "Наука",
    "sf": "Фантастика",
    "sf_action": "Боевая фантастика",
    "sf_cyberpunk": "Киберпанк",
    "sf_detective": "Детективная фантастика",
    "sf_epic": "Эпическая фантастика",
    "sf_etc": "Фантастика",
    "sf_fantasy": "Фэнтези",
    "sf_heroic": "Героическая фантастика",
    "sf_history": "Альтернативная история",
    "sf_horror": "Ужасы",
    "sf_humor": "Юмористическая фантастика",
    "sf_social": "Социальная фантастика",
    "sf_space": "Космическая фантастика",
    "thriller": "Триллер",
}


def genre_section(raw: str | None) -> str | None:
    """Раздел художественной книги по жанру из файла, для остальных жанров None."""
    items = [item.strip() for item in (raw or "").split(",")]
    if any(SF_GENRE_RE.search(item) for item in items):
        return SF_SECTION
    if any(FICTION_GENRE_RE.search(item) for item in items):
        return FICTION_SECTION
    return None


def genre_label(raw: str | None) -> str | None:
    """«sf, sf_social» → «Фантастика, Социальная фантастика». Незнакомое — как есть."""
    names = [FB2_GENRES.get(item, item) for item in (raw or "").split(", ") if item]
    return ", ".join(list(dict.fromkeys(names))[:MAX_GENRES]) or None
