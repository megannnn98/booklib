"""Внешние утилиты, без которых часть функциональности отваливается молча.

Определены здесь, а не в cli или api: оба слоя печатают их в справке,
а импортировать друг друга они не могут (cli тянет api наверх).
"""

from __future__ import annotations

REQUIRED_TOOLS = ("pdftocairo", "pdftotext", "ddjvu", "djvutxt", "gdbus")
