"""Собрать манифесты вооружённых линий из таблицы полос.

Манифест — это договор между художником и сценой: какой файл, какой
кадр, какой прямоугольник и куда ставить ногу. Пишется он не руками, а
этим скриптом: полос сорок восемь, кадров под триста, и выписанный
руками список разошёлся бы с таблицей снаряжений в первый же день.

**Кадры режутся по силуэтам, если есть по чему.** Полоса — шесть поз в
одной картинке 2172×724, и ровная нарезка по 362 точки режет оружие на
широких замахах и на падении: на полосе нокаута все пять границ
пересекают видимые пиксели. Разметку по силуэтам считает
`scripts/stripmeasure.py` — разрезы по просветам между позами, плотные
прямоугольники и опора под подошвами. Для неё нужны сами полосы, а до
бакета дотягивается не всякая машина; где их нет, остаётся сетка, и
манифест честно говорит об этом (`exact: false`).

Запуск:

    python3 scripts/armed_manifest.py              # сеткой, из таблицы
    python3 scripts/armed_manifest.py --measure ./strips   # по силуэтам
    python3 scripts/armed_manifest.py --fetch      # скачать и обмерить

`--measure` берёт полосы из папки, где они лежат по тем же путям, что
в бакете (`<снаряжение>/<файл>`), `--fetch` докачивает недостающие
туда же. Качать их умеет только машина, которой открыт бакет.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from bot.game.armed import (  # noqa: E402
    ARMED_KITS,
    FRAMES_PER_STRIP,
    MOVE_ROWS,
    ART_FACES,
    ArmedKit,
    rows_of,
    scene_row,
    strip_key,
    strip_url,
)
from stripmeasure import frame_body, gather  # noqa: E402
from bot.webapp.armed import (  # noqa: E402
    CELL_WIDTH,
    FOOT_PAD,
    HOLD_MS,
    STRIP_HEIGHT,
)

STATIC = ROOT / "bot" / "webapp" / "static" / "fight"

# Куда складывать скачанные полосы. Отдельная папка и не в репозитории:
# полосы — чужие данные и весят десятки мегабайт, держать их рядом с
# кодом незачем. Путь переопределяется ключом `--measure`
STRIPS = ROOT.parent / "fightclub-strips"

# Рост эталонного тела в логических единицах сцены. То же число, что у
# кулачных линий: боец с топором обязан быть ростом с безоружного,
# иначе две линии нельзя поставить в один бой
REFERENCE_BODY = 230

# Во сколько раз логическая единица меньше точки полосы. Считается от
# роста: фигура занимает примерно четыре пятых высоты кадра
SCALE = REFERENCE_BODY / (STRIP_HEIGHT * 0.8)

# Чем сцена зовёт ряды, которых в вооружённой графике нет под теми же
# именами. Кулачная сцена просит у уворота «upper/body/legs», а стойку
# — «stance_reference»: вооружённые полосы названы иначе, и перевод
# живёт в манифесте, а не в странице
ROW_ALIAS: dict[str, str] = {
    "head": "head-chest",
    "chest": "head-chest",
    "belly": "belly-belt",
    "belt": "belly-belt",
    "legs": "legs",
    "upper": "head-chest",
    "body": "belly-belt",
    "stance_reference": "idle",
}

# Зоны, которые переводятся в группы замаха. Левая рука просит их же,
# но со своей приставкой
ZONE_ALIAS = ("head", "chest", "belly", "belt", "legs")


def alias_of(kit: ArmedKit) -> dict[str, str]:
    """Перевод имён рядов для этого снаряжения.

    Второй удар парного хвата сцена просит как `left.<зона>`: у таких
    снаряжений он нарисован своей полосой. У остальных левых полос
    нет вовсе, и переводить нечего — сцена сама покажет удар основной
    рукой, а выдуманный перевод подсунул бы ей чужой ряд.
    """
    out = dict(ROW_ALIAS)
    if "left" in kit.hands:
        for zone in ZONE_ALIAS:
            out[f"left.{zone}"] = f"left.{ROW_ALIAS[zone]}"
    return out

# Сколько держится каждая фаза. Числа те же, что у кулачной сцены:
# сцена одна, и вооружённый замах не может идти вдвое дольше
TIMING_MS = {
    "approach": 310,
    "attack": 380,
    "contact": 140.6,
    "hitReaction": 540,
    "breakHold": 180,
    "dodge": 600,
    "retreat": 560,
    "counterRetreat": 360,
    "ko": 950,
    "swayPeriod": 1005,
}


def grid_frames(row_number: int) -> list[dict]:
    """Кадры ряда ровной сеткой: шесть ячеек по 362 точки."""
    out = []
    for step in range(FRAMES_PER_STRIP):
        out.append(
            {
                "id": f"{row_number}.{step}",
                "row": row_number,
                "frame": step,
                "rect": {
                    "x": step * CELL_WIDTH,
                    "y": 0,
                    "w": CELL_WIDTH,
                    "h": STRIP_HEIGHT,
                },
                "drawSize": {
                    "w": round(CELL_WIDTH * SCALE, 1),
                    "h": round(STRIP_HEIGHT * SCALE, 1),
                },
                # Фигура по центру ячейки, опора — на линии пола.
                # Нижний край полосы полом не считаем: под подошвами
                # остаётся прозрачный запас, и кадр, поставленный на
                # пол своим краем, вешает бойца в воздухе
                "pivot": {
                    "x": round(CELL_WIDTH * SCALE / 2, 1),
                    "y": round((STRIP_HEIGHT - FOOT_PAD) * SCALE, 1),
                },
            }
        )
    return out


def build(kit: ArmedKit, measured: dict[str, list] | None = None) -> dict:
    """Манифест снаряжения: наборы, ряды, кадры и адреса полос.

    `measured` — обмеренные кадры по ключу полосы. Чего в нём нет, то
    уедет ровной сеткой, и манифест скажет об этом честно: `exact`
    стоит только у снаряжения, обмеренного целиком.
    """
    measured = measured or {}
    sets: dict[str, dict] = {}
    row_map: dict[str, list[str]] = {}
    exact = bool(measured)
    for name, row in rows_of(kit):
        set_body = sets.setdefault(
            name, {"rows": 0, "columns": FRAMES_PER_STRIP, "urls": [], "frames": []}
        )
        names = row_map.setdefault(name, [])
        # Ряды зовутся так, как их просит сцена. Удар правой рукой
        # зовётся просто зоной: сцена о руках не знает, и для неё
        # «удар в голову» — это удар основной рукой. Левая остаётся
        # отдельным рядом: её покажет макет, а игре она достанется,
        # когда до неё доедет номер руки
        names.append(scene_row(row))
        set_body["urls"].append(strip_url(kit, name, row))
        number = len(names) - 1
        shots = measured.get(strip_key(name, row))
        if shots:
            set_body["frames"].extend(
                frame_body(shot, number, step, SCALE, HOLD_MS.get(name, 100))
                for step, shot in enumerate(shots)
            )
        else:
            exact = False
            set_body["frames"].extend(grid_frames(number))
        set_body["rows"] = len(names)

    return {
        "version": 1,
        "kit": kit.code,
        "title": kit.title,
        "facing": ART_FACES,
        "referenceBodyHeight": REFERENCE_BODY,
        # Размечены ли кадры по силуэтам. Ложь здесь дороже пустоты:
        # по этому полю видно, можно ли верить прямоугольникам, — и
        # стоит она только у снаряжения, обмеренного целиком
        "exact": exact,
        "zones": ["head", "chest", "belly", "belt", "legs"],
        "rowAlias": alias_of(kit),
        "rowMap": row_map,
        "sets": sets,
        "timingMs": TIMING_MS,
        "holdMs": HOLD_MS,
        "moveRows": list(MOVE_ROWS),
    }


def measure(kit: ArmedKit, into: Path, download: bool) -> dict[str, list]:
    """Обмерить полосы снаряжения по силуэтам."""
    return gather(
        [
            (
                strip_key(name, row),
                kit.folder,
                kit.strips.get(strip_key(name, row), ""),
                strip_url(kit, name, row),
            )
            for name, row in rows_of(kit)
        ],
        into,
        FRAMES_PER_STRIP,
        download,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--measure", metavar="DIR",
        help="папка с полосами: размечать по силуэтам",
    )
    parser.add_argument(
        "--fetch", action="store_true",
        help="скачать недостающие полосы из бакета и обмерить",
    )
    asked = parser.parse_args()
    into = Path(asked.measure) if asked.measure else STRIPS
    if asked.fetch and not asked.measure:
        into.mkdir(parents=True, exist_ok=True)

    for kit in ARMED_KITS:
        if not kit.folder:
            continue
        shots = (
            measure(kit, into, asked.fetch)
            if (asked.measure or asked.fetch)
            else {}
        )
        where = STATIC / kit.code
        where.mkdir(parents=True, exist_ok=True)
        book = build(kit, shots)
        (where / "manifest.json").write_text(
            json.dumps(book, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        rows = sum(one["rows"] for one in book["sets"].values())
        how = (
            "по силуэтам" if book["exact"]
            else f"сеткой, обмерено {len(shots)} из {rows}"
            if shots else "ровной сеткой"
        )
        print(
            f"{kit.code}: рядов {rows}, "
            f"кадров {rows * FRAMES_PER_STRIP}, {how}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
