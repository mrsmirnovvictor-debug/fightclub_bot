"""Макет вооружённой дуэли: что страница знает о полосах и кадрах.

Страница сама ничего не придумывает: снаряжения, ряды, адреса полос и
разбивка на кадры приходят отсюда, а отсюда — из правил
(`bot.game.armed`). Иначе таблица зон и рук оказалась бы в двух местах
и однажды разошлась бы: удар в пояс показывался бы ударом в голову, и
понять это по экрану было бы нельзя.

**Кадры размечены сеткой, пока нет манифеста.** Полоса — это шесть поз
слева направо в одной картинке 2172×724; ровная нарезка по 362 точки
режет оружие на широких замахах и на падении. Точную разметку по
силуэтам даёт манифест (`static/fight/<снаряжение>/armed.json`), и как
только он появляется рядом с полосами, страница берёт кадры из него.
До тех пор она честно говорит, что показывает сетку, — молчащий макет
выглядел бы готовым.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from bot.game.armed import (
    APPROACH,
    ARMED_KITS,
    ART_FACES,
    FRAMES_PER_STRIP,
    GROUPS,
    MOVE_ROWS,
    SETS,
    ZONE_GROUP,
    ArmedKit,
    missing_strips,
    rows_of,
    scene_row,
    strip_key,
    strip_url,
)

# Размер полосы, как её рисует художник: шесть поз в ряд
STRIP_WIDTH = 2172
STRIP_HEIGHT = 724
CELL_WIDTH = STRIP_WIDTH // FRAMES_PER_STRIP

# Сколько точек под подошвами остаётся пустыми. Нижний край полосы —
# не пол: художник оставляет под ногами прозрачный запас, и кадр,
# поставленный на пол своим нижним краем, вешает бойца в воздухе —
# рядом с безоружным это видно сразу.
#
# **Число снято с экрана, а не из полос.** До бакета из сборки не
# дотянуться, поэтому запас измерен по двум боям: вооружённый висел
# над полом на 12,7 и на 16,7 единицы сцены против безоружного
# соперника, чья опора размечена по силуэту. Среднее — около 14,7
# единицы, то есть 37 точек полосы. Точную величину, свою у каждого
# снаряжения, даст разметка по силуэтам (`scripts/armed_manifest.py
# --measure`); до неё остаток ошибки — пара единиц, около трёх точек
# на экране телефона
FOOT_PAD = 37

# Сколько держать кадр, по наборам. Числа — те же, что у кулачной
# сцены (`timingMs` её манифестов), разделённые на шесть кадров: сцена
# одна, и вооружённый замах не может идти вдвое дольше кулачного
HOLD_MS: dict[str, int] = {
    "move": 170,  # стойка качается медленно
    "attack": 63,  # 380 мс на замах
    "block": 63,
    "hit": 90,  # 540 мс на реакцию
    "dodge": 100,  # 600 мс на уход
}

# Как играется ряд. Стойка и шаг ходят туда-обратно: иначе боец
# дёргался бы в начало на каждом круге. Падение доигрывается и
# замирает — поднимать мёртвого сцена не имеет права
LOOPS: dict[str, str] = {
    "idle": "pingpong",
    "step": "pingpong",
    "ko": "hold",
}


def _frames(kit: ArmedKit, name: str, row: str, book: dict) -> list[dict[str, Any]]:
    """Кадры ряда: из манифеста сцены, если он есть, иначе ровной сеткой.

    Манифест у макета и у боя один и тот же файл: разойдись они —
    макет показывал бы не то, что видит игрок, и смотреть на него было
    бы незачем.
    """
    hold = HOLD_MS.get(name, 100)
    rows = (book.get("rowMap") or {}).get(name) or []
    where = scene_row(row)
    if where in rows:
        number = rows.index(where)
        measured = [
            {"rect": one["rect"], "ms": hold}
            for one in (book.get("sets", {}).get(name, {}).get("frames") or [])
            if one.get("row") == number
        ]
        if measured:
            return measured
    return [
        {
            "rect": {
                "x": step * CELL_WIDTH,
                "y": 0,
                "w": CELL_WIDTH,
                "h": STRIP_HEIGHT,
            },
            "ms": hold,
        }
        for step in range(FRAMES_PER_STRIP)
    ]


def kit_payload(kit: ArmedKit, book: dict | None = None) -> dict[str, Any]:
    """Снаряжение для страницы: ряды, адреса полос и кадры."""
    book = book or {}
    sets: dict[str, Any] = {name: {"rows": {}} for name in SETS}
    for name, row in rows_of(kit):
        url = strip_url(kit, name, row)
        sets[name]["rows"][row] = {
            "name": row,
            "url": url,
            "file": kit.strips.get(strip_key(name, row), ""),
            "frames": _frames(kit, name, row, book),
        }
    return {
        "code": kit.code,
        "title": kit.title,
        "note": kit.note,
        "hands": list(kit.hands),
        "folder": kit.folder,
        # Чего ещё не прислали. Пусто — комплект полон
        "missing": list(missing_strips(kit)),
        # Размечены ли кадры по силуэтам или пока ровной сеткой. Это
        # говорит сам манифест: сетка в нём помечена честно
        "exact": bool(book.get("exact")),
        "sets": sets,
    }


def read_book(static: Path, kit: ArmedKit) -> dict:
    """Манифест снаряжения, если он уже лежит рядом со статикой."""
    path = static / "fight" / kit.code / "manifest.json"
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):  # pragma: no cover - битый манифест
        return {}


def build_armed(static: Path) -> dict[str, Any]:
    """Всё, что нужно макету: снаряжения, зоны, руки и раскадровка."""
    kits = [
        kit_payload(one, read_book(static, one))
        for one in ARMED_KITS
        # Снаряжение без единой полосы на экран не выносим: выбрать его
        # значило бы смотреть на пустую сцену и гадать, что сломалось
        if one.folder
    ]
    return {
        "kits": kits,
        "sets": list(SETS),
        "groups": list(GROUPS),
        "move_rows": list(MOVE_ROWS),
        "zones": ZONE_GROUP,
        "loops": LOOPS,
        # Куда смотрит фигура на полосе и насколько боец подаётся вперёд
        "facing": ART_FACES,
        "approach": APPROACH,
        "strip": {
            "width": STRIP_WIDTH,
            "height": STRIP_HEIGHT,
            "cell": CELL_WIDTH,
            "frames": FRAMES_PER_STRIP,
            # Пустой запас под подошвами: на него страница опускает кадр
            "foot": FOOT_PAD,
        },
    }


__all__ = [
    "CELL_WIDTH",
    "FOOT_PAD",
    "HOLD_MS",
    "LOOPS",
    "STRIP_HEIGHT",
    "STRIP_WIDTH",
    "build_armed",
    "kit_payload",
    "read_book",
]
