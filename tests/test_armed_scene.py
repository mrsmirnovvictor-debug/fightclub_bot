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
from bot.webapp.armed import (
    CELL_WIDTH,
    STRIP_HEIGHT,
    STRIP_WIDTH,
    build_armed,
    kit_payload,
    read_book,
)
from bot.webapp.server import STATIC_DIR


# ---------- договор ----------


def test_no_kit_is_drawn_for_a_hold_its_class_is_closed():
    """Нарисованные снаряжения не спорят с классовыми запретами.

    Один навык боя у класса закрыт наглухо (`CLOSED_HOLDS`): трикстеру
    двуручное, танку второе оружие, ассасину щит. Снаряжение на такой
    хват было бы картинкой, которую этому классу не собрать: вещь, с
    которой он выйдет на сцену, ему не надеть.

    Выяснилось это задним числом — владелец заказывал линии до правила,
    — и совпало до одного снаряжения: у воина нарисованы все три хвата,
    и он же единственный, кому ничего не закрыто. Проверка держит это
    совпадение правилом: новое снаряжение на закрытый хват не пройдёт.
    """
    from bot.game.armed import (
        ASSASSIN_KITS,
        TANK_KITS,
        TRICKSTER_KITS,
        WARRIOR_KITS,
    )
    from bot.game.mastery import ALL_HOLDS, closed_hold

    by_class = {
        "warrior": WARRIOR_KITS,
        "tank": TANK_KITS,
        "assassin": ASSASSIN_KITS,
        "rogue": TRICKSTER_KITS,
    }
    for code, kits in by_class.items():
        shut = closed_hold(code)
        if shut is not None:
            assert all(kit.hold is not shut for kit in kits), code
        else:
            # Воину открыто всё, и нарисованы у него все три хвата —
            # плюс одноручный без второй руки, у которого хвата нет
            assert set(ALL_HOLDS) <= {kit.hold for kit in kits}, code

    assert sum(len(kits) for kits in by_class.values()) == len(ARMED_KITS)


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
     ("warrior-axe-offhand", 18), ("tank-bat", 15),
     ("tank-bat-shield", 15), ("tank-hammer-two", 15),
     ("assassin-sword", 15), ("assassin-sword-offhand", 18), ("assassin-sword-two", 15),
     ("trickster-knife", 15), ("trickster-knife-offhand", 18),
     ("trickster-knife-shield", 15)],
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
    # Остальные на экране: три топора воина и три дубины танка. У танка
    # одноручный как раз нарисован — одного вида без другого не судят
    assert len(shown) == len(ARMED_KITS) - 1
    assert "tank-bat" in shown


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
    """Размеченные кадры берутся из манифеста, и макет это говорит.

    Манифест у макета и у боя один и тот же файл: разойдись они —
    макет показывал бы не то, что видит игрок.
    """
    kit = armed_kit("warrior-axe-two")
    book = {
        "exact": True,
        "rowMap": {"move": ["stance_reference", "step", "ko"]},
        "sets": {
            "move": {
                "frames": [
                    {"row": 2, "frame": 0,
                     "rect": {"x": 7, "y": 3, "w": 400, "h": 700}},
                ]
            }
        },
    }
    body = kit_payload(kit, book)
    assert body["exact"] is True
    assert body["sets"]["move"]["rows"]["ko"]["frames"][0]["rect"]["w"] == 400
    # Ряды, которых в манифесте нет, остаются сеткой: полосы правят по
    # одной, и три сотни кадров разом никто не размечает
    assert len(body["sets"]["attack"]["rows"]["right.legs"]["frames"]) == 6


def test_the_mockup_and_the_fight_read_the_same_manifest():
    """Макет берёт кадры из того же файла, что и бой.

    Лежащий рядом со статикой манифест сцены — один на обоих: у
    макета нет своей копии разметки, и сверять его с боем не нужно.
    """
    kit = armed_kit("warrior-axe-two")
    book = read_book(STATIC_DIR, kit)
    assert book.get("kit") == kit.code, "манифест сцены на месте"
    body = kit_payload(kit, book)
    # Удар основной рукой лежит в манифесте под именем зоны, а у макета
    # под рукой: перевод один на игру, и он в правилах
    row = body["sets"]["attack"]["rows"]["right.head-chest"]
    number = book["rowMap"]["attack"].index("head-chest")
    assert row["url"] == book["sets"]["attack"]["urls"][number]
    theirs = [
        one for one in book["sets"]["attack"]["frames"]
        if one["row"] == number
    ]
    assert [one["rect"] for one in row["frames"]] == [one["rect"] for one in theirs]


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


# ---------- вооружённый боец в настоящем бою ----------


def in_hands(
    two_handed: bool = False,
    shield: bool = False,
    second: bool = False,
    family: str = "chopping",
):
    """Экипировка с оружием в руках: важны вид оружия и хват.

    Какая именно вещь — неважно: сцена показывает снаряжение, а не
    вещь. А вот вид важен: рубящее нарисовано воином, дробящее танком.
    """
    from bot.content.items import CATALOGUE
    from bot.game.equipment import Equipment, OwnedItem, Slot

    def pick(**what):
        for one in CATALOGUE.values():
            if all(getattr(one, key, None) == value for key, value in what.items()):
                return one
        raise AssertionError(f"в каталоге нет вещи {what}")

    weapon = pick(is_weapon=True, two_handed=two_handed, family=family)
    worn = {Slot.WEAPON: OwnedItem(item=weapon, slot=Slot.WEAPON)}
    if shield:
        worn[Slot.OFFHAND] = OwnedItem(
            item=pick(is_shield=True), slot=Slot.OFFHAND
        )
    elif second:
        worn[Slot.OFFHAND] = OwnedItem(
            item=pick(is_weapon=True, two_handed=False), slot=Slot.OFFHAND
        )
    return Equipment(items=worn)


@pytest.mark.parametrize(
    "hands,hold",
    [
        ((False, False, True), "TWO_HANDED"),
        ((True, False, False), "SHIELD"),
        ((False, True, False), "OFFHAND"),
        ((False, False, False), None),
    ],
)
def test_the_hold_is_read_off_the_hands(hands, hold):
    """Хват считается по рукам, и порядок проверок важен.

    Двуручное занимает обе руки, и щита при нём быть не может; щит
    важнее второго оружия, потому что вторая рука у бойца одна.
    """
    from bot.game.armed import hold_of_hands
    from bot.game.mastery import HoldType

    shield, second, two_handed = hands
    want = getattr(HoldType, hold) if hold else None
    assert hold_of_hands(shield, second, two_handed) is want


@pytest.mark.parametrize(
    "family,hold,want",
    [
        ("chopping", "TWO_HANDED", "warrior-axe-two"),
        ("chopping", "SHIELD", "warrior-axe-shield"),
        ("chopping", "OFFHAND", "warrior-axe-offhand"),
        # Одноручный топор объявлен, но не нарисован — и подменять его
        # соседним снаряжением нельзя
        ("chopping", None, ""),
        ("crushing", "TWO_HANDED", "tank-hammer-two"),
        ("crushing", "SHIELD", "tank-bat-shield"),
        ("crushing", None, "tank-bat"),
        ("slashing", "TWO_HANDED", "assassin-sword-two"),
        ("slashing", "OFFHAND", "assassin-sword-offhand"),
        ("slashing", None, "assassin-sword"),
        ("piercing", None, "trickster-knife"),
        ("piercing", "OFFHAND", "trickster-knife-offhand"),
        ("piercing", "SHIELD", "trickster-knife-shield"),
        # Пары бит и меча со щитом не рисовали, а
        # двуручного ножа не бывает вовсе: такой боец выйдет
        # безоружной фигурой своего класса
        ("crushing", "OFFHAND", ""),
        ("slashing", "SHIELD", ""),
        ("piercing", "TWO_HANDED", ""),
        ("", None, ""),
    ],
)
def test_the_scene_picks_the_kit_by_the_family_and_the_hold(family, hold, want):
    """Линию выбирают вид оружия и хват, а не класс бойца.

    Топоров в игре десяток, и рисовать каждый отдельно никто не
    станет: сцена показывает, **чем** и **как** боец бьёт, а какой
    именно топор у него в руках — говорят числа боя и подпись удара.
    Чего не нарисовали, то и не подменяют похожим.
    """
    from bot.game.armed import kit_of
    from bot.game.mastery import HoldType

    kit = kit_of(family, getattr(HoldType, hold) if hold else None)
    assert (kit.code if kit else "") == want


def test_an_armed_fighter_goes_to_the_scene_by_his_weapon():
    """Вооружённый выходит линией своего оружия, а не своего класса.

    Фигура идёт за оружием: рубящее нарисовано воином, дробящее
    танком. Трикстер с секирой выйдет воином, а воин с молотом —
    танком: на сцене видно снаряжение, и оружие в кадре важнее
    телосложения.
    """
    from bot.game.classes import get_class
    from bot.game.combat import Fighter
    from bot.webapp.fight import art_line_of

    one = get_class("rogue")
    bare = Fighter(user_id=1, name="Трикстер", fclass=one, stats=one.base_stats)
    assert art_line_of(bare) == "trickster", "без оружия — свой класс"

    armed = Fighter(
        user_id=2, name="Трикстер", fclass=one, stats=one.base_stats,
        equipment=in_hands(two_handed=True, family="chopping"),
    )
    assert art_line_of(armed) == "warrior-axe-two"

    warrior = get_class("warrior")
    heavy = Fighter(
        user_id=3, name="Воин", fclass=warrior, stats=warrior.base_stats,
        equipment=in_hands(two_handed=True, family="crushing"),
    )
    assert art_line_of(heavy) == "tank-hammer-two", "молот — дубина танка"


def test_a_hand_that_was_not_drawn_leaves_the_fighter_bare():
    """Чего не нарисовали, то сцена не подменяет похожим.

    Одноручный топор без второй руки не рисовали, и выдать ему чужие
    полосы нельзя: со щитом он вышел бы со щитом, которого у него нет.
    Такой выходит безоружной фигурой своего класса. У танка этот хват
    как раз нарисован — и он выходит с битой.
    """
    from bot.game.classes import get_class
    from bot.game.combat import Fighter
    from bot.webapp.fight import art_line_of

    warrior = get_class("warrior")
    axe = Fighter(
        user_id=3, name="Воин", fclass=warrior, stats=warrior.base_stats,
        equipment=in_hands(family="chopping"),
    )
    assert art_line_of(axe) == "warrior", "одноручного топора не рисовали"

    tank = get_class("tank")
    bat = Fighter(
        user_id=4, name="Танк", fclass=tank, stats=tank.base_stats,
        equipment=in_hands(family="crushing"),
    )
    assert art_line_of(bat) == "tank-bat", "а бита в одной руке нарисована"

    pair = Fighter(
        user_id=5, name="Танк", fclass=tank, stats=tank.base_stats,
        equipment=in_hands(second=True, family="crushing"),
    )
    assert art_line_of(pair) == "tank", "двух бит в паре не рисовали"


# ---------- манифесты, которые читает сцена ----------


def manifest(code: str) -> dict:
    import json

    path = STATIC_DIR / "fight" / code / "manifest.json"
    assert path.exists(), f"{code}: манифеста нет, сцена его не найдёт"
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.mark.parametrize(
    "code",
    ["warrior-axe-two", "warrior-axe-shield", "warrior-axe-offhand",
     "tank-bat", "tank-bat-shield", "tank-hammer-two",
     "assassin-sword", "assassin-sword-offhand", "assassin-sword-two", "trickster-knife",
     "trickster-knife-offhand", "trickster-knife-shield"],
)
def test_the_armed_manifest_holds_together(code):
    """Манифест сходится сам с собой: ряды, адреса и кадры.

    Читает его сцена, у которой нет ни глаз, ни догадки: ряд без
    картинки — пустая клетка на экране, кадр без длительности —
    замерший боец.
    """
    book = manifest(code)
    kit = armed_kit(code)
    assert book["facing"] in ("left", "right")
    for name, one in book["sets"].items():
        assert len(one["urls"]) == one["rows"] == len(book["rowMap"][name])
        assert all(url.startswith("https://") for url in one["urls"]), name
        assert len(one["frames"]) == one["rows"] * one["columns"]
        for frame in one["frames"]:
            assert 0 <= frame["row"] < one["rows"]
            assert frame["rect"]["w"] > 0 and frame["rect"]["h"] > 0
            assert frame["drawSize"]["h"] > 0
            # Опора стоит на полу под подошвами. У обмеренного кадра
            # это ровно его нижний край: прямоугольник плотный, и
            # пустого запаса под ногами в нём уже нет. У сеточного —
            # выше края на тот самый общий запас
            assert 0 < frame["pivot"]["y"] <= frame["drawSize"]["h"]
            # И кадр не вылезает за полосу: прямоугольник режет
            # картинку, а не соседнюю позу
            assert frame["rect"]["x"] + frame["rect"]["w"] <= STRIP_WIDTH
            assert frame["rect"]["y"] + frame["rect"]["h"] <= STRIP_HEIGHT
    assert sum(one["rows"] for one in book["sets"].values()) == len(rows_of(kit))


def test_the_measured_fighter_stands_on_his_own_soles():
    """У обмеренного кадра опора — его собственный нижний край.

    Прямоугольник обведён плотно по силуэту, и пустого запаса под
    ногами в нём нет: пол там, где кончаются подошвы этого кадра.
    Общий запас (`FOOT_PAD`) остался только для сетки — он был
    средним по двум экранам и каждому кадру всё равно врал.
    """
    from bot.webapp.armed import FOOT_PAD, STRIP_HEIGHT

    assert 0 < FOOT_PAD < STRIP_HEIGHT * 0.2, "запас есть, и он невелик"
    for code in ("tank-bat", "warrior-axe-two"):
        book = manifest(code)
        assert book["exact"], f"{code}: полосы обмерены"
        for frame in book["sets"]["move"]["frames"]:
            below = frame["drawSize"]["h"] - frame["pivot"]["y"]
            # Ноль — подошвы и есть нижний край. Чуть больше нуля —
            # ниже ног свесилось оружие, и полом оно не считается:
            # пол держат подошвы. Много — боец висит в воздухе, и это
            # уже та самая ошибка, из-за которой он висел на сетке
            assert 0 <= below <= frame["drawSize"]["h"] * 0.1, code


def test_the_measured_frames_are_not_an_even_grid():
    """Обмеренные кадры разные, и это главное отличие от сетки.

    Фигуры на полосе стоят вплотную и шире своей ячейки: у босса
    казино кадры стойки от 347 до 389 точек. Ровная нарезка по 362
    резала каждую позу и прихватывала соседнюю — на экране это
    читалось как боец, вылезший за край.
    """
    from bot.webapp.armed import CELL_WIDTH

    for code in ("tank-bat", "warrior-axe-two"):
        frames = manifest(code)["sets"]["move"]["frames"]
        widths = {one["rect"]["w"] for one in frames}
        assert len(widths) > 1, f"{code}: все кадры одной ширины — это сетка"
        assert any(one != CELL_WIDTH for one in widths), code
        # И стоят они не по ровным границам ячеек
        lefts = [one["rect"]["x"] for one in frames]
        assert any(x % CELL_WIDTH for x in lefts), code


def test_the_mockup_is_told_about_the_empty_space_under_the_soles():
    """Макет опускает кадр на тот же запас, что и сцена боя.

    Число одно на обоих: разойдись они — на макете боец стоял бы на
    полу, а в бою висел, и сверять их было бы незачем.
    """
    from bot.webapp.armed import FOOT_PAD

    assert build_armed(STATIC_DIR)["strip"]["foot"] == FOOT_PAD


@pytest.mark.parametrize(
    "code", ["warrior-axe-two", "warrior-axe-shield", "warrior-axe-offhand"]
)
def test_every_zone_of_the_fight_finds_its_row(code):
    """Любая зона удара и любой ряд кулачной сцены находят свой.

    Сцена просит ряд именами, которые знает она, а не художник: зоны
    удара, «upper/body/legs» у уворота и «stance_reference» у стойки.
    Не найдись перевод — боец замрёт в стойке посреди размена.
    """
    from bot.game.classes import ALL_ZONES

    book = manifest(code)

    def finds(name: str, what: str) -> bool:
        rows = book["rowMap"][name]
        return what in rows or book["rowAlias"].get(what) in rows

    # Удар, блок и реакция просят ряд зоной удара
    for zone in (one.value for one in ALL_ZONES):
        for name in ("attack", "block", "hit"):
            assert finds(name, zone), (code, name, zone)
    # Уворот — своими тремя именами: зоны у него в движке нет вовсе
    for what in ("upper", "body", "legs"):
        assert finds("dodge", what), (code, what)
    # Движение — стойкой, шагом и падением
    for what in ("stance_reference", "step", "ko"):
        assert finds("move", what), (code, what)


def test_no_frame_of_a_kit_walks_off_the_scene():
    """Кадр снаряжения помещается на сцену целиком, где бы боец ни стоял.

    Боец выходит слева и подаётся к сопернику на замахе; его кадр,
    поставленный опорой на пол, не должен ни вылезать за край холста,
    ни упираться головой в его верх. Правило простое, а держать его
    некому: прямоугольники считает скрипт по присланным полосам, и
    новая пачка от художника может оказаться какой угодно.
    """
    import json

    from bot.game.armed import APPROACH

    where = json.loads(
        (STATIC_DIR / "fight" / "background.json").read_text(encoding="utf-8")
    )
    wide = where["logicalSize"]["width"]
    high = where["logicalSize"]["height"]
    home = where["fighterAnchors"]["left"]
    floor = where["floorY"]

    for kit in ARMED_KITS:
        if not kit.folder:
            continue
        book = manifest(kit.code)
        for name, one in book["sets"].items():
            for frame in one["frames"]:
                # Крайний случай: боец подался к сопернику на всю
                # длину захода
                left = home["x"] + APPROACH - frame["pivot"]["x"]
                right = left + frame["drawSize"]["w"]
                top = floor - frame["pivot"]["y"]
                bottom = top + frame["drawSize"]["h"]
                assert 0 <= left < right <= wide, (kit.code, name, frame["id"])
                assert 0 <= top < bottom <= high, (kit.code, name, frame["id"])
