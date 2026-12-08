"""Разметка полос по силуэтам: разрезы, прямоугольники и опора.

Полоса — шесть поз в одной картинке, и ровная нарезка по 362 точки
режет оружие: на широком замахе топор уходит в соседнюю ячейку, на
падении тело лежит поперёк границы. Здесь проверяется то, что считает
разметку, — и проверяется без картинок: геометрия работает с профилем
прозрачности (столбец за столбцом), а его в проверке легко нарисовать
руками.

Картинка нужна ровно одной проверке — той, что держит договор с
декодером: он читает настоящий PNG и отдаёт тот же профиль.
"""

from __future__ import annotations

import subprocess
import zlib
from pathlib import Path

import pytest

from scripts.stripmeasure import (
    MeasureError,
    cuts_of,
    floor_of,
    frame_body,
    read_profiles,
    shots_of,
)

ROOT = Path(__file__).resolve().parent.parent


def strip_profile(
    width: int, height: int, blobs: list[tuple[int, int, int, int]]
) -> dict:
    """Профиль полосы с прямоугольными «фигурами».

    Каждая фигура — (x0, x1, y0, y1) в точках полосы. Этого хватает:
    геометрия смотрит только на столбцы, и настоящий силуэт от
    прямоугольника отличается лишь тем, что у него края рваные.
    """
    top = [-1] * width
    bot = [-1] * width
    ink = [0] * width
    feet = [0] * width
    sole_from = int(height * 0.9)
    for x0, x1, y0, y1 in blobs:
        for x in range(x0, x1 + 1):
            top[x] = y0 if top[x] < 0 else min(top[x], y0)
            bot[x] = max(bot[x], y1)
            ink[x] += y1 - y0 + 1
            feet[x] += max(0, y1 - max(y0, sole_from) + 1)
    return {
        "file": "проба.png",
        "width": width,
        "height": height,
        "top": top,
        "bot": bot,
        "ink": ink,
        "feet": feet,
    }


# Шесть фигур по 120 точек шириной, по центру своих ячеек 200×400,
# стоящих на полу в 360-й строке
EVEN = [(number * 200 + 40, number * 200 + 159, 60, 360) for number in range(6)]


def test_the_cuts_land_in_the_gaps_and_not_on_the_grid():
    """Режем там, где между позами просвет, а не по ровной сетке.

    Художник рисует фигуру там, где ей удобно; ровная граница — только
    подсказка, где искать. Пустой просвет берём серединой: прилипнув к
    краю фигуры, разрез отрезал бы ей руку.
    """
    book = strip_profile(1200, 400, EVEN)

    assert cuts_of(book["ink"], 6) == [199, 399, 599, 799, 999]

    # Сдвинем третью фигуру вправо, в чужую ячейку: разрез уйдёт за ней
    moved = strip_profile(
        1200, 400,
        [one if i != 2 else (470, 589, 60, 360) for i, one in enumerate(EVEN)],
    )
    cuts = cuts_of(moved["ink"], 6)
    assert cuts[1] == 414, cuts
    assert cuts[2] == 614, cuts
    assert all(moved["ink"][one] == 0 for one in cuts), "режем по пустому"


def test_the_cut_falls_on_the_thinnest_place_when_poses_touch():
    """Просвета нет — режем там, где точек меньше всего.

    Две позы могут соприкоснуться краями: замах длинный, и кончик
    топора заходит на соседа. Резать всё равно надо, и честнее всего
    по самому тонкому месту.
    """
    width = 400
    ink = [10] * width
    ink[150] = 3  # перемычка между позами
    ink[200] = 7  # а ровная граница стоит здесь

    assert cuts_of(ink, 2) == [150]


def test_a_frame_is_measured_tight_and_crops_nothing():
    """Прямоугольник кадра — плотная обводка силуэта, без полей.

    Ровная ячейка резала оружие на широком замахе: топор уходил в
    соседнюю, и половина его не попадала в кадр. Плотный прямоугольник
    берёт фигуру целиком — ту, что лежит между разрезами.
    """
    book = strip_profile(1200, 400, EVEN)

    shots = shots_of(book, 6)

    assert len(shots) == 6
    first = shots[0]
    assert (first.x, first.y, first.w, first.h) == (40, 60, 120, 301)
    assert all(one.w == 120 and one.h == 301 for one in shots)
    # Кадр не вылезает за свой разрез и не залезает в соседний
    assert shots[1].x > cuts_of(book["ink"], 6)[0]


def test_the_figure_stands_on_its_own_floor():
    """Опора — пол под подошвами, а не край полосы и не край кадра.

    Прежде опора считалась от нижнего края полосы с общим запасом в
    37 точек: число снято с двух экранов и среднее по больнице. Теперь
    у каждого кадра своя мерка, и запас не нужен вовсе.
    """
    book = strip_profile(1200, 400, EVEN)

    shots = shots_of(book, 6)

    assert shots[0].floor == 360, "пол там, где кончаются подошвы"
    assert shots[0].pivot_y == 301, "и он же нижний край плотного кадра"
    assert shots[0].pivot_x == 60, "а середина — по подошвам"


def test_a_blade_hanging_below_the_soles_is_not_the_floor():
    """Кончик клинка ниже ног полом не считается.

    Иначе боец повис бы над полом ровно на длину свесившегося клинка —
    и тем выше, чем шире замах. Пол держат подошвы: они широкие, а
    кончик узкий.
    """
    book = strip_profile(
        400, 400,
        [
            (100, 219, 60, 360),  # фигура
            (238, 239, 300, 395),  # клинок свесился на два столбца
        ],
    )

    shots = shots_of(book, 1)

    assert shots[0].h == 336, "в кадр клинок входит целиком"
    assert shots[0].floor == 360, "а полом остаются подошвы"
    assert shots[0].pivot_y == 301


def test_an_empty_frame_is_an_error_and_not_a_guess():
    """Пустой кадр — это не кадр, и выдумывать ему прямоугольник нельзя.

    Пустая ячейка означает, что полоса не та или поз в ней меньше
    шести. Молча отдать ноль значило бы положить в манифест кадр,
    которого нет, и сцена замерла бы на нём.
    """
    book = strip_profile(1200, 400, EVEN[:5])

    with pytest.raises(MeasureError, match="пуст"):
        shots_of(book, 6)


def test_the_frame_of_the_manifest_carries_the_measured_numbers():
    """В манифест едут обмеренные числа, а не пересчитанные заново."""
    book = strip_profile(1200, 400, EVEN)
    shot = shots_of(book, 6)[2]

    body = frame_body(shot, number=1, step=2, scale=0.5, hold=63)

    assert body["row"] == 1 and body["frame"] == 2
    assert body["rect"] == {"x": shot.x, "y": shot.y, "w": shot.w, "h": shot.h}
    assert body["drawSize"] == {"w": 60.0, "h": 150.5}
    assert body["pivot"] == {"x": 30.0, "y": 150.5}
    assert body["ms"] == 63


def test_a_floor_needs_more_than_one_column():
    """Пол держат несколько столбцов, иначе это не пол, а прядь волос."""
    bot = [-1] * 20
    for x in range(5, 15):
        bot[x] = 100
    bot[17] = 180

    assert floor_of(bot, 0, 20) == 100
    # А если широкой строки нет вовсе — берём самую нижнюю, какая есть
    assert floor_of(bot, 16, 20) == 180
    assert floor_of(bot, 0, 3) == -1, "в пустом куске пола нет"


# ---------- договор с декодером ----------


def png(width: int, height: int, blobs: list[tuple[int, int, int, int]]) -> bytes:
    """Настоящий PNG RGBA: белые фигуры на прозрачном фоне.

    Пишется руками, потому что Pillow в этом окружении сломан, а
    картинка нужна ровно одна — та, на которой проверяется, что
    декодер и геометрия говорят об одном и том же.
    """
    rows = bytearray()
    for y in range(height):
        rows.append(0)  # фильтр строки: никакого
        line = bytearray(width * 4)
        for x0, x1, y0, y1 in blobs:
            if not y0 <= y <= y1:
                continue
            for x in range(x0, x1 + 1):
                line[x * 4: x * 4 + 4] = b"\xff\xff\xff\xff"
        rows.extend(line)

    def chunk(name: bytes, body: bytes) -> bytes:
        head = len(body).to_bytes(4, "big") + name
        return head + body + zlib.crc32(name + body).to_bytes(4, "big")

    head = (
        width.to_bytes(4, "big") + height.to_bytes(4, "big")
        + bytes([8, 6, 0, 0, 0])
    )
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", head)
        + chunk(b"IDAT", zlib.compress(bytes(rows), 6))
        + chunk(b"IEND", b"")
    )


def node_reads_png() -> bool:
    """Есть ли на машине node с playwright. Нет — проверку пропускаем.

    Декодер живёт в браузере: Pillow в этом окружении сломан. Машина
    без браузера всё равно соберёт манифесты ровной сеткой, и валить
    из-за этого весь прогон незачем.
    """
    try:
        done = subprocess.run(
            ["node", "-e", "require('playwright')"],
            capture_output=True, check=False, timeout=60,
        )
    except (OSError, subprocess.SubprocessError):  # pragma: no cover - нет node
        return False
    return done.returncode == 0


@pytest.mark.skipif(not node_reads_png(), reason="node с playwright не найден")
def test_the_decoder_and_the_geometry_speak_about_the_same_strip(tmp_path):
    """Декодер читает настоящий PNG и отдаёт тот же профиль, что рисует рука.

    Это и есть договор между браузером и геометрией: разойдись они —
    проверки выше остались бы зелёными, а обмер врал бы на живых
    полосах.
    """
    blobs = [(number * 20 + 4, number * 20 + 15, 6, 36) for number in range(6)]
    where = tmp_path / "полоса.png"
    where.write_bytes(png(120, 40, blobs))

    try:
        books = read_profiles([where])
    except MeasureError as oops:  # pragma: no cover - нет браузера
        pytest.skip(str(oops))

    book = books["полоса.png"]
    assert book["width"] == 120 and book["height"] == 40
    assert book["ink"][0] == 0 and book["ink"][4] == 31
    assert book["top"][4] == 6 and book["bot"][4] == 36

    shots = shots_of(book, 6)
    assert [one.x for one in shots] == [4, 24, 44, 64, 84, 104]
    assert all(one.w == 12 and one.h == 31 for one in shots)
    assert all(one.floor == 36 for one in shots)


# ---------- манифест по обмеренному ----------


@pytest.mark.skipif(not node_reads_png(), reason="node с playwright не найден")
def test_a_measured_line_writes_exact_rectangles_in_the_manifest(tmp_path):
    """Обмеренная линия едет в манифест прямоугольниками, а не сеткой.

    И говорит об этом: `exact` стоит только у линии, обмеренной
    целиком. Обмеряли половину — манифест честно остаётся сеточным,
    потому что верить половине прямоугольников нельзя.
    """
    import sys

    sys.path.insert(0, str(ROOT / "scripts"))
    from bot.game.raidart import CELLAR_BOSS, rows_of, strip_key
    from raid_manifest import build, measure

    # Полосы кладём туда же, где их ждёт обмерщик: папка линии и имена
    # файлов — те же, что в таблице
    blobs = [(number * 20 + 4, number * 20 + 15, 6, 36) for number in range(6)]
    folder = tmp_path / CELLAR_BOSS.folder
    folder.mkdir(parents=True)
    keys = [strip_key(name, row) for name, row in rows_of(CELLAR_BOSS)]
    for key in keys:
        (folder / CELLAR_BOSS.strips[key]).write_bytes(png(120, 40, blobs))

    shots = measure(CELLAR_BOSS, tmp_path, download=False)
    book = build(CELLAR_BOSS, shots)

    assert len(shots) == len(keys) == 23
    assert book["exact"] is True
    frame = book["sets"]["attack"]["frames"][0]
    assert frame["rect"] == {"x": 4, "y": 6, "w": 12, "h": 31}
    # Опора — пол под подошвами, и он же нижний край плотного кадра
    assert frame["pivot"]["y"] == frame["drawSize"]["h"]
    assert 0 < frame["pivot"]["x"] < frame["drawSize"]["w"]
    assert frame["ms"] > 0

    # Убрали одну полосу — и манифест перестал называться точным
    (folder / CELLAR_BOSS.strips[keys[0]]).unlink()
    half = measure(CELLAR_BOSS, tmp_path, download=False)
    assert len(half) == 22
    assert build(CELLAR_BOSS, half)["exact"] is False
