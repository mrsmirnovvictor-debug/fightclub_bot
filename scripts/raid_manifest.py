"""Собрать манифесты рейдовых линий из таблицы полос.

То же, что `scripts/armed_manifest.py`, но для тех, кто стоит против
отряда: босса казино и охраны военной базы. Манифест — договор между
художником и сценой: какой файл, какой кадр, какой прямоугольник и
куда ставить ногу.

Числа берутся из вооружённого сборщика и не повторяются здесь:
масштаб, рост эталонного тела, тайминги и сетка кадров у всех линий
сцены одни. Разойдись они — боец и босс встали бы в одном кадре
разного роста.

**Кадры режутся по силуэтам, если есть по чему.** Полоса — шесть поз в
картинке 2172×724, и ровная нарезка по 362 точки режет кувалду на
широком замахе: в карточке художника сказано, что плотные пиксели
пересекают границы ячеек на всех 23 полосах босса. Разметку считает
`scripts/stripmeasure.py`; где полос нет, остаётся сетка, и манифест
честно говорит об этом (`exact: false`).

Запуск:

    python3 scripts/raid_manifest.py              # сеткой, из таблицы
    python3 scripts/raid_manifest.py --measure ./strips   # по силуэтам
    python3 scripts/raid_manifest.py --fetch      # скачать и обмерить

`--measure` берёт полосы из папки, где они лежат по тем же путям, что
в бакете (`<линия>/<файл>`), `--fetch` докачивает недостающие туда же.
Качать их умеет только машина, которой открыт бакет.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from armed_manifest import (  # noqa: E402
    REFERENCE_BODY,
    ROW_ALIAS,
    SCALE,
    STATIC,
    STRIPS,
    TIMING_MS,
    grid_frames,
)
from stripmeasure import frame_body, gather, write_book  # noqa: E402
from bot.game.armed import FRAMES_PER_STRIP  # noqa: E402
from bot.game.raidart import (  # noqa: E402
    RAID_LINES,
    ZONES,
    RaidLine,
    rows_of,
    strip_key,
    strip_url,
)
from bot.webapp.armed import HOLD_MS  # noqa: E402


def scene_row(row: str) -> str:
    """Как ряд зовётся в манифесте, который читает сцена боя.

    Стойка у сцены зовётся `stance_reference` — так же, как у
    вооружённых линий: сцена одна, и спрашивать у босса стойку другим
    словом ей нечем.

    Удар основной рукой зовётся просто зоной: про руки сцена не знает,
    и для неё «удар в голову» — это удар той рукой, которой бьют.
    Второй руке остаётся своё имя: её показывает макет, а игре она
    достанется, когда до неё доедет номер руки.
    """
    if row == "idle":
        return "stance_reference"
    if row.startswith("right."):
        return row[len("right."):]
    return row


def alias_of(line: RaidLine) -> dict[str, str]:
    """Перевод имён рядов для этой линии.

    У линии с пятью зонами переводить нечего: ряд зовётся самой зоной,
    и перевод «пояс → живот-пояс» подсунул бы сцене чужой ряд. У линии
    с тремя группами перевод тот же, что у вооружённых снаряжений.

    Второй удар парного хвата сцена просит как `left.<зона>`: у таких
    линий он нарисован своей полосой. У остальных левых полос нет
    вовсе, и переводить нечего — сцена сама покажет удар основной
    рукой, а выдуманный перевод подсунул бы ей чужой ряд.
    """
    if tuple(line.rows) == ZONES:
        out = {zone: zone for zone in ZONES}
        out["upper"] = "chest"
        out["body"] = "belly"
        out["stance_reference"] = "idle"
        return out
    out = dict(ROW_ALIAS)
    if "left" in line.hands:
        for zone in ZONES:
            out[f"left.{zone}"] = f"left.{ROW_ALIAS[zone]}"
    return out


def build(line: RaidLine, measured: dict[str, list] | None = None) -> dict:
    """Манифест линии: наборы, ряды, кадры и адреса полос.

    `measured` — обмеренные кадры по ключу полосы. Чего в нём нет, то
    уедет ровной сеткой, и манифест скажет об этом честно: `exact`
    стоит только у линии, обмеренной целиком.
    """
    measured = measured or {}
    sets: dict[str, dict] = {}
    row_map: dict[str, list[str]] = {}
    exact = bool(measured)
    for name, row in rows_of(line):
        set_body = sets.setdefault(
            name, {"rows": 0, "columns": FRAMES_PER_STRIP, "urls": [], "frames": []}
        )
        names = row_map.setdefault(name, [])
        names.append(scene_row(row))
        set_body["urls"].append(strip_url(line, name, row))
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
        "line": line.code,
        "title": line.title,
        # Сторона у каждой линии своя: босса нарисовали смотрящим
        # влево, под его место справа, охрану — вправо
        "facing": line.facing,
        "referenceBodyHeight": REFERENCE_BODY,
        # Размечены ли кадры по силуэтам. Ложь здесь дороже пустоты:
        # по этому полю видно, можно ли верить прямоугольникам, — и
        # стоит она только у линии, обмеренной целиком
        "exact": exact,
        "zones": list(ZONES),
        "rowAlias": alias_of(line),
        "rowMap": row_map,
        "sets": sets,
        "timingMs": TIMING_MS,
        "holdMs": HOLD_MS,
        "moveRows": list(line.moves),
        # На что меняется набор по ходу боя. Пусто — не меняется
        "switchesTo": line.switches_to,
    }


def measure(line: RaidLine, into: Path, download: bool) -> dict[str, list]:
    """Обмерить полосы линии по силуэтам."""
    return gather(
        [
            (
                strip_key(name, row),
                line.folder,
                line.strips.get(strip_key(name, row), ""),
                strip_url(line, name, row),
            )
            for name, row in rows_of(line)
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

    for line in RAID_LINES:
        shots = (
            measure(line, into, asked.fetch)
            if (asked.measure or asked.fetch)
            else {}
        )
        book = build(line, shots)
        rows = sum(one["rows"] for one in book["sets"].values())
        how = write_book(STATIC / line.code / "manifest.json", book)
        if how == "ровной сеткой" and shots:
            how = f"сеткой, обмерено {len(shots)} из {rows}"
        walks = "шаг есть" if "step" in line.moves else "бьёт с места"
        print(
            f"{line.code}: рядов {rows}, "
            f"кадров {rows * FRAMES_PER_STRIP}, {walks}, {how}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
