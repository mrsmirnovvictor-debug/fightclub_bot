"""Макет вооружённой дуэли: договор с художником и выдача макету.

Полосы рисует человек и выкладывает в бакет, а читает их страница, у
которой нет ни глаз, ни догадки. Разойдись список рядов с тем, что
прислали, — макет покажет пустой экран или чужую позу, и понять это
будет нечем.

Поэтому здесь сверяется ровно то, на что страница опирается: сколько
рядов у снаряжения, как зона боя ложится на группу кадров, откуда
берётся адрес полосы и что видно, пока точной разметки нет.
"""

from __future__ import annotations

import pytest

from bot.game.armed import (
    ARMED_KITS,
    FRAMES_PER_STRIP,
    GROUPS,
    SETS,
    ZONE_GROUP,
    armed_kit,
    missing_strips,
    rows_of,
    strip_key,
    strip_url,
)
from bot.webapp.armed import CELL_WIDTH, STRIP_WIDTH, build_armed, kit_payload
from bot.webapp.server import STATIC_DIR


# ---------- договор ----------


def test_three_groups_cover_all_five_zones_of_the_fight():
    """Зон в бою пять, а замахов три: голова с корпусом, живот с поясом.

    Рука идёт по одной дуге, и разводить её на пять значило бы рисовать
    вдвое больше ради разницы, которой на глаз нет. Бой при этом
    остаётся пятизонным: сцена показывает группу, а не зону.
    """
    from bot.game.classes import ALL_ZONES

    assert set(ZONE_GROUP) == {one.value for one in ALL_ZONES}
    assert set(ZONE_GROUP.values()) == set(GROUPS)
    assert ZONE_GROUP["head"] == ZONE_GROUP["chest"] == "head-chest"
    assert ZONE_GROUP["belly"] == ZONE_GROUP["belt"] == "belly-belt"
    assert ZONE_GROUP["legs"] == "legs"


@pytest.mark.parametrize(
    "code,rows",
    [("warrior-axe-two", 15), ("warrior-axe-shield", 15),
     ("warrior-axe-offhand", 18)],
)
def test_every_kit_asks_for_exactly_the_strips_that_were_drawn(code, rows):
    """Рядов у снаряжения столько же, сколько полос прислал художник.

    Пятнадцать у одной руки: стойка, шаг, падение и четыре набора по
    три группы. Восемнадцать у парного хвата: удар правой и удар левой
    нарисованы отдельно, и выбирать между ними должен тот, кто
    показывает бой.
    """
    kit = armed_kit(code)
    assert kit is not None
    assert len(rows_of(kit)) == rows
    assert len(kit.strips) == rows
    assert missing_strips(kit) == (), "комплект полон"


def test_the_one_handed_axe_is_declared_and_not_yet_drawn():
    """Одноручный топор в списке есть, а полос у него ещё нет.

    Молчать о нём нельзя: снаряжений четыре, и пропавшее четвёртое
    читалось бы как забытое. Но и на экран его не выносим — выбрать
    значило бы смотреть в пустоту.
    """
    kit = armed_kit("warrior-axe")
    assert kit is not None and not kit.folder
    assert len(missing_strips(kit)) == len(rows_of(kit))
    shown = [one["code"] for one in build_armed(STATIC_DIR)["kits"]]
    assert "warrior-axe" not in shown
    assert len(shown) == 3


def test_the_strip_address_is_built_from_the_bucket_and_the_folder():
    """Адрес полосы считается, а не пишется руками."""
    kit = armed_kit("warrior-axe-offhand")
    assert strip_url(kit, "attack", "left.head-chest").endswith(
        "/combat/armed-duel/warrior/dual_axes/attack-left-head-chest-strip-v3.png"
    )
    # Версии рядов разные, и выбирал их владелец: правый нижний удар v3,
    # левый верхний v3, стойка и шаг v2, остальное v1 или v2
    assert kit.strips[strip_key("attack", "right.legs")].endswith("v3.png")
    assert kit.strips["idle"].endswith("v2.png")
    assert kit.strips["ko"].endswith("v1.png")
    # Чего нет, того и адреса нет: выдумывать его нельзя
    assert strip_url(armed_kit("warrior-axe"), "move", "idle") == ""


# ---------- выдача макету ----------


def test_the_mockup_gets_every_row_with_its_strip_and_frames():
    """Каждому ряду — адрес полосы и шесть кадров."""
    kit = armed_kit("warrior-axe-two")
    body = kit_payload(kit)
    assert body["hands"] == ["right"]
    for name, row in rows_of(kit):
        one = body["sets"][name]["rows"][row]
        assert one["url"].startswith("https://"), (name, row)
        assert len(one["frames"]) == FRAMES_PER_STRIP


def test_without_a_manifest_the_frames_are_an_even_grid_and_say_so():
    """Пока разметки нет, кадры режутся ровной сеткой — и это написано.

    Равная нарезка режет оружие на широких замахах и на падении: на
    полосе нокаута все пять границ пересекают видимые пиксели. Молчать
    об этом нельзя — макет выглядел бы готовым.
    """
    body = kit_payload(armed_kit("warrior-axe-shield"))
    assert body["exact"] is False
    frames = body["sets"]["move"]["rows"]["ko"]["frames"]
    assert [one["rect"]["x"] for one in frames] == [
        step * CELL_WIDTH for step in range(FRAMES_PER_STRIP)
    ]
    assert frames[-1]["rect"]["x"] + CELL_WIDTH == STRIP_WIDTH
    assert all(one["ms"] > 0 for one in frames), "кадр без длительности не держат"


def test_a_manifest_replaces_the_grid_with_measured_rectangles():
    """Появился манифест — кадры берутся из него, и макет это говорит."""
    kit = armed_kit("warrior-axe-two")
    book = {
        "sets": {
            "move": {
                "rows": {
                    "ko": {
                        "frames": [
                            {"rect": {"x": 7, "y": 3, "w": 400, "h": 700}, "ms": 95}
                        ]
                    }
                }
            }
        }
    }
    body = kit_payload(kit, book)
    assert body["exact"] is True
    assert body["sets"]["move"]["rows"]["ko"]["frames"][0]["rect"]["w"] == 400
    # Ряды, которых в манифесте нет, остаются сеткой: полосы правят по
    # одной, и полмиллиона кадров разом никто не размечает
    assert len(body["sets"]["attack"]["rows"]["right.legs"]["frames"]) == 6


def test_the_mockup_knows_the_sets_and_the_shape_of_a_strip():
    """Страница не выписывает ни наборов, ни размера полосы."""
    body = build_armed(STATIC_DIR)
    assert body["sets"] == list(SETS)
    assert body["groups"] == list(GROUPS)
    assert body["strip"]["cell"] * body["strip"]["frames"] == body["strip"]["width"]
    # Повтор ряда — тоже правило, а не выдумка страницы
    assert body["loops"]["ko"] == "hold"
    assert body["loops"]["idle"] == "pingpong"


# ---------- разворот и сближение ----------


def test_the_scene_knows_which_way_the_figure_looks():
    """Куда смотрит фигура на полосе — факт о графике, а не решение.

    Сцена разворачивает бойца к сопернику, и ошибка здесь видна сразу:
    оружие оказывается не с той стороны. Поэтому сторона записана один
    раз в правилах, а не угадывается страницей.
    """
    from bot.game.armed import APPROACH, ART_FACES

    assert ART_FACES in ("left", "right")
    body = build_armed(STATIC_DIR)
    assert body["facing"] == ART_FACES
    # И подача вперёд: без неё удар выглядит ударом по воздуху
    assert body["approach"] == APPROACH > 0


def test_every_row_carries_its_own_name():
    """Ряд знает, как он зовётся: по имени считают подачу вперёд."""
    kit = armed_kit("warrior-axe-offhand")
    body = kit_payload(kit)
    for name, row in rows_of(kit):
        assert body["sets"][name]["rows"][row]["name"] == row
