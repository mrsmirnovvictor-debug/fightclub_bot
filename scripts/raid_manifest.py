"""Собрать манифесты рейдовых линий из таблицы полос.

То же, что `scripts/armed_manifest.py`, но для тех, кто стоит против
отряда: босса казино и охраны военной базы. Манифест — договор между
художником и сценой: какой файл, какой кадр, какой прямоугольник и
куда ставить ногу.

Числа берутся из вооружённого сборщика и не повторяются здесь:
масштаб, рост эталонного тела, тайминги и сетка кадров у всех линий
сцены одни. Разойдись они — боец и босс встали бы в одном кадре
разного роста.

**Кадры пока режутся ровной сеткой.** Полоса — шесть поз в картинке
2172×724, и ровная нарезка по 362 точки режет кувалду на широком
замахе: в карточке художника сказано, что плотные пиксели пересекают
границы ячеек на всех 23 полосах босса. Точную разметку по силуэтам
даёт `--measure`, но для неё нужны сами полосы, а до бакета
дотягивается не всякая машина. Поэтому сетка честно помечена в
манифесте (`exact: false`).

Запуск:

    python3 scripts/raid_manifest.py              # сеткой, из таблицы
    python3 scripts/raid_manifest.py --measure ./strips   # по силуэтам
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
    STATIC,
    TIMING_MS,
    grid_frames,
)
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
    словом ей нечем. Остальные ряды уже названы так, как их просят.
    """
    return "stance_reference" if row == "idle" else row


def alias_of(line: RaidLine) -> dict[str, str]:
    """Перевод имён рядов для этой линии.

    У линии с пятью зонами переводить нечего: ряд зовётся самой зоной,
    и перевод «пояс → живот-пояс» подсунул бы сцене чужой ряд. У линии
    с тремя группами перевод тот же, что у вооружённых снаряжений.
    """
    if tuple(line.rows) == ZONES:
        out = {zone: zone for zone in ZONES}
        out["upper"] = "chest"
        out["body"] = "belly"
        out["stance_reference"] = "idle"
        return out
    return dict(ROW_ALIAS)


def build(line: RaidLine) -> dict:
    """Манифест линии: наборы, ряды, кадры и адреса полос."""
    sets: dict[str, dict] = {}
    row_map: dict[str, list[str]] = {}
    for name, row in rows_of(line):
        set_body = sets.setdefault(
            name, {"rows": 0, "columns": FRAMES_PER_STRIP, "urls": [], "frames": []}
        )
        names = row_map.setdefault(name, [])
        names.append(scene_row(row))
        set_body["urls"].append(strip_url(line, name, row))
        set_body["frames"].extend(grid_frames(len(names) - 1))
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
        # по этому полю видно, можно ли верить прямоугольникам
        "exact": False,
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


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--measure", metavar="DIR",
        help="папка со скачанными полосами: размечать по силуэтам",
    )
    asked = parser.parse_args()
    if asked.measure:
        print(
            "Разметка по силуэтам ещё не написана: для неё нужны сами "
            "полосы, а до бакета дотягивается не всякая машина.",
            file=sys.stderr,
        )
        return 2

    for line in RAID_LINES:
        where = STATIC / line.code
        where.mkdir(parents=True, exist_ok=True)
        book = build(line)
        (where / "manifest.json").write_text(
            json.dumps(book, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        rows = sum(one["rows"] for one in book["sets"].values())
        walks = "шаг есть" if "step" in line.moves else "бьёт с места"
        print(
            f"{line.code}: рядов {rows}, "
            f"кадров {rows * FRAMES_PER_STRIP}, {walks}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
