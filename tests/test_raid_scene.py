"""Рейдовая сцена: договор с художником на босса и охрану базы.

Против отряда стоит не игрок, и кадры у него свои: босс казино бьёт
кувалдой со щитом, охрана военной базы — пистолетом, а потом мечом.
Полосы рисует человек и выкладывает в бакет, читает их сцена, у
которой нет ни глаз, ни догадки. Разойдись таблица с тем, что
прислали, — экран покажет пустую клетку или чужую позу, и понять это
будет нечем.

Поэтому здесь сверяется ровно то, на что сцена опирается: сколько у
линии рядов, каким рядом показывается какая зона, откуда берётся
адрес полосы и сходится ли манифест сам с собой.
"""

from __future__ import annotations

import json

import pytest

from bot.game.armed import FRAMES_PER_STRIP, GROUPS, SETS
from bot.webapp.armed import CELL_WIDTH
from bot.game.raidart import (
    ALL_RAID_LINES,
    CELLAR_BOSS,
    GUARD_PISTOL,
    GUARD_SWORD,
    RAID_LINES,
    ZONES,
    is_raid_line,
    missing_strips,
    raid_line,
    rows_of,
    strip_key,
    strip_url,
    zone_row,
)
from bot.webapp.server import STATIC_DIR


# ---------- договор ----------


def test_the_artist_sent_every_row_each_line_asks_for():
    """Полос ровно столько, сколько рядов, и ни одной лишней.

    Числа из карточек художника: у босса 23 полосы на 138 кадров, у
    охраны по 14 на каждый из двух наборов. Лишняя полоса в таблице —
    это ряд, которого сцена не попросит, и мёртвый адрес в манифесте.
    """
    counts = {one.code: len(rows_of(one)) for one in RAID_LINES}
    assert counts == {
        "cellar_boss": 23,
        "military_guard-pistol": 14,
        "military_guard-sword": 14,
        # Фанаты: четыре облика на тринадцать человек банды. У
        # ассасина рядов больше — он бьёт двумя ножами, и удар левой
        # нарисован своей полосой
        "fan-tank": 14,
        "fan-warrior": 14,
        "fan-assassin": 17,
        "fan-rogue": 14,
    }
    assert sum(counts[one] for one in counts if one.startswith("fan-")) == 59
    for line in RAID_LINES:
        assert missing_strips(line) == (), line.code
        asked = {strip_key(name, row) for name, row in rows_of(line)}
        assert set(line.strips) == asked, line.code
    assert len(CELLAR_BOSS.strips) * FRAMES_PER_STRIP == 138


def test_the_boss_draws_five_zones_apart_and_the_guard_three_groups():
    """Сколько рядов у замаха — свойство линии, а не сцены.

    Боссу кувалду нарисовали по всем пяти зонам: замах в голову и
    замах в ноги у неё разные дуги, и сводить их в группы значило бы
    выбросить половину присланного. Охране — те же три группы, что
    игроку: голова с корпусом, живот с поясом, ноги.
    """
    assert CELLAR_BOSS.rows == ZONES
    assert GUARD_PISTOL.rows == GROUPS == GUARD_SWORD.rows

    # Зона боя находит свой ряд у обоих, но ряды эти разные
    assert zone_row(CELLAR_BOSS, "belt") == "belt"
    assert zone_row(CELLAR_BOSS, "head") == "head"
    assert zone_row(GUARD_PISTOL, "belt") == "belly-belt"
    assert zone_row(GUARD_PISTOL, "head") == "head-chest"
    for zone in ZONES:
        for line in RAID_LINES:
            assert zone_row(line, zone) in line.rows, (line.code, zone)


def test_the_guard_has_no_step_and_the_boss_has_one():
    """Охрана стреляет с места: полосы шага в пачке нет вовсе.

    Это не недосмотр художника, а поведение: боец с пистолетом не
    сближается. Подменить шаг стойкой нельзя — вышло бы, что он
    телепортируется; поэтому ряд просто не заявлен, и сцена покажет
    бой с места.
    """
    assert "step" in CELLAR_BOSS.moves
    assert "step" not in GUARD_PISTOL.moves
    assert "step" not in GUARD_SWORD.moves
    # Стойка и падение есть у всех: без них нечего показать ни до
    # первого размена, ни после последнего
    for line in RAID_LINES:
        assert "idle" in line.moves and "ko" in line.moves


def test_the_guard_changes_the_pistol_for_the_sword_and_keeps_the_shield():
    """Смена оружия — это второй набор той же фигуры, а не вторая линия.

    Щит на обеих пачках тот же, фигура та же; меняются полосы.
    """
    assert GUARD_PISTOL.switches_to == GUARD_SWORD.code
    assert GUARD_SWORD.switches_to == "", "меч — последний набор"
    assert CELLAR_BOSS.switches_to == "", "у босса оружие одно"
    assert raid_line(GUARD_PISTOL.switches_to) is GUARD_SWORD


def test_the_clip_is_counted_by_the_engine_and_not_by_the_scene():
    """Восьмой выстрел последний — и это правило каталога, а не сцены.

    Обойма записана у самого пистолета (`shots`), и меч, который
    берут взамен, — там же (`spent_into`). Второй счётчик на стороне
    картинки разошёлся бы с первым на первой же правке обоймы, и боец
    махал бы мечом, продолжая стрелять.
    """
    from bot.game.equipment import get_item

    gun = get_item(GUARD_PISTOL.weapon)
    assert gun.shots == 8
    assert gun.spent_into == GUARD_SWORD.weapon
    assert get_item(CELLAR_BOSS.weapon).shots == 0, "кувалда не стреляет"


def test_the_set_follows_the_weapon_that_is_in_his_hand():
    """Пока в руке пистолет — пистолетный набор, с мечом — мечевой.

    Перекладывает оружие движок, когда кончается обойма. Сцена только
    смотрит, что в руке сейчас: так она не может разойтись с боем.
    """
    from bot.game.raid import MILITARY_GUARDS, boss_fighter
    from bot.game.raidart import raid_line_of

    guard = MILITARY_GUARDS[0]
    foe = boss_fighter(guard, [12, 12])

    assert raid_line_of(guard.code, foe) == GUARD_PISTOL.code
    for _ in range(8):
        foe.spend_shot(0)
    assert foe.equipment.weapon.item.code == GUARD_SWORD.weapon
    assert raid_line_of(guard.code, foe) == GUARD_SWORD.code


def test_only_a_raid_foe_is_drawn_by_a_raid_line():
    """Линию выбирает то, кем противник пришёл в бой, а не его оружие.

    Армейский меч лежит в добыче, и ассасин двенадцатого уровня
    дерётся им законно. Выйди он на сцену солдатом охраны — игрок
    решил бы, что сломалась игра.
    """
    from bot.game.equipment import get_item
    from bot.game.raid import GANG, MILITARY_GUARDS
    from bot.game.raidart import lines_by_foe, raid_line_of

    assert get_item(GUARD_SWORD.weapon).for_classes == ("assassin",)
    assert raid_line_of("", None) == ""
    assert raid_line_of("нет такого") == ""

    # А все, кто в рейде, свою линию находят
    known = lines_by_foe()
    assert known[CELLAR_BOSS.code] == CELLAR_BOSS.code
    assert all(known[one.code] == GUARD_PISTOL.code for one in MILITARY_GUARDS)
    assert len(known) == 1 + len(MILITARY_GUARDS) + len(GANG), "вся банда одета"


def test_the_strips_live_under_the_raid_folder_of_the_bucket():
    """Адрес полосы считается от папки рейдов, а не от вооружённой.

    Папки разные нарочно: полосы перевыпускают пачками, и общий выкат
    заставил бы перекладывать те, что не трогали.
    """
    url = strip_url(CELLAR_BOSS, "attack", "head")
    assert url.endswith("/combat/raid/cellar_boss/attack-head-strip-v1.png")
    assert strip_url(GUARD_PISTOL, "attack", "legs").endswith(
        "/combat/raid/military_guard/pistol/attack-legs-strip-v6.png"
    )
    # Версия стоит в имени файла: полосы перерисовывают по одной
    for line in RAID_LINES:
        for file in line.strips.values():
            assert file.endswith(".png") and "-strip-v" in file, file


def test_the_boss_is_drawn_facing_his_own_place_and_the_guard_is_not():
    """Сторона — свойство линии: босса нарисовали влево, охрану вправо.

    Босс стоит справа, игрок слева — и художник нарисовал его уже
    смотрящим на игрока, разворачивать его не надо. Охрану рисовали в
    полоборота вправо, как и всю остальную графику. Один общий ответ
    на двоих развернул бы спиной кого-то одного, и видно это с первого
    взгляда на экран.
    """
    from bot.game.armed import ART_FACES as PLAYER_FACES
    from bot.game.raidart import FACES_LEFT, FACES_RIGHT

    assert CELLAR_BOSS.facing == FACES_LEFT
    assert GUARD_PISTOL.facing == GUARD_SWORD.facing == FACES_RIGHT
    # У снаряжений игрока сторона своя и прежняя: правая
    assert PLAYER_FACES == FACES_RIGHT
    for line in RAID_LINES:
        assert line.facing in (FACES_LEFT, FACES_RIGHT), line.code


def test_a_raid_line_is_not_a_class_and_not_a_kit():
    """Линию рейда узнают по коду, и чужой код ею не считается."""
    from bot.game.armed import ALL_ARMED_LINES

    assert set(ALL_RAID_LINES) == {one.code for one in RAID_LINES}
    assert not set(ALL_RAID_LINES) & set(ALL_ARMED_LINES)
    assert is_raid_line("cellar_boss")
    assert not is_raid_line("tank") and not is_raid_line("tank-bat")
    assert raid_line("нет такого") is None


def test_the_boss_fights_with_what_his_card_says_he_carries():
    """На полосах у босса та же кувалда и тот же щит, что в карточке.

    Сцена показывает бой, а не рекламу: выйди босс на экран с другим
    оружием — победитель снял бы с него не то, чем его били.
    """
    from bot.game.raid import BOSSES

    boss = next(one for one in BOSSES if one.code == CELLAR_BOSS.code)
    assert boss.weapon == "boss_sledge"
    assert "boss_shield" in boss.gear
    assert boss.title == CELLAR_BOSS.title


# ---------- манифесты, которые читает сцена ----------


def manifest(code: str) -> dict:
    path = STATIC_DIR / "fight" / code / "manifest.json"
    assert path.exists(), f"{code}: манифеста нет, сцена его не найдёт"
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.mark.parametrize("code", list(ALL_RAID_LINES))
def test_the_raid_manifest_holds_together(code):
    """Манифест сходится сам с собой: ряды, адреса и кадры.

    Читает его сцена, у которой нет ни глаз, ни догадки: ряд без
    картинки — пустая клетка на экране, кадр без длительности —
    замерший боец.
    """
    book = manifest(code)
    line = raid_line(code)

    assert book["facing"] == line.facing
    assert book["line"] == code
    # Манифест не врёт про свою разметку: сказано «по силуэтам» —
    # значит кадры разные, сказано «сеткой» — значит ровные ячейки.
    # Какие линии уже обмерены, проверка не закрепляет: обмер требует
    # самих полос, и машина без доступа к бакету соберёт сеткой
    kinds = {
        (one["rect"]["x"], one["rect"]["w"])
        for body in book["sets"].values()
        for one in body["frames"]
    }
    grid = {(step * CELL_WIDTH, CELL_WIDTH) for step in range(FRAMES_PER_STRIP)}
    if book["exact"]:
        assert kinds - grid, f"{code}: сказано «по силуэтам», а кадры ровные"
    else:
        assert kinds == grid, f"{code}: сказано «сеткой», а кадры не ровные"
    assert set(book["sets"]) == set(SETS) - {"move"} | {"move"}
    for name, one in book["sets"].items():
        assert len(one["urls"]) == one["rows"] == len(book["rowMap"][name])
        assert all(url.startswith("https://") for url in one["urls"]), name
        assert len(one["frames"]) == one["rows"] * one["columns"]
        for frame in one["frames"]:
            assert 0 <= frame["row"] < one["rows"]
            assert frame["rect"]["w"] > 0 and frame["rect"]["h"] > 0
            assert frame["drawSize"]["h"] > 0
            # Опора стоит на полу под подошвами этого кадра. У
            # обмеренного это его нижний край или чуть выше — там, где
            # ниже ног свесилось оружие
            below = frame["drawSize"]["h"] - frame["pivot"]["y"]
            assert 0 <= below <= frame["drawSize"]["h"] * 0.1
            assert frame["pivot"]["y"] > 0
    assert sum(one["rows"] for one in book["sets"].values()) == len(rows_of(line))
    assert book["moveRows"] == list(line.moves)
    assert book["switchesTo"] == line.switches_to


@pytest.mark.parametrize("code", list(ALL_RAID_LINES))
def test_every_zone_of_the_fight_finds_its_row_in_the_raid(code):
    """Любая зона удара и любой ряд сцены находят свой у рейдовой линии.

    Сцена просит ряд именами, которые знает она: зоны удара,
    «upper/body/legs» у уворота и «stance_reference» у стойки. Не
    найдись перевод — противник замрёт в стойке посреди размена.
    """
    from bot.game.classes import ALL_ZONES

    book = manifest(code)

    def finds(name: str, what: str) -> bool:
        rows = book["rowMap"][name]
        return what in rows or book["rowAlias"].get(what) in rows

    for zone in (one.value for one in ALL_ZONES):
        for name in ("attack", "block", "hit", "dodge"):
            assert finds(name, zone), (code, name, zone)
    for what in ("upper", "body", "legs"):
        assert finds("dodge", what), (code, what)
    assert finds("move", "stance_reference"), code


def test_the_boss_manifest_keeps_the_five_zones_apart():
    """У босса пять рядов замаха, и перевод их не склеивает.

    Соседний ряд вместо своего — это удар в пояс, показанный ударом в
    голову: кувалда ходит по разным дугам, и на глаз это видно.
    """
    book = manifest("cellar_boss")

    assert book["rowMap"]["attack"] == list(ZONES)
    assert len(set(book["rowMap"]["attack"])) == 5
    for zone in ZONES:
        assert book["rowAlias"][zone] == zone

    # А у охраны те же пять зон ложатся на три ряда
    guard = manifest("military_guard-pistol")
    assert guard["rowMap"]["attack"] == list(GROUPS)
    assert guard["rowAlias"]["belt"] == "belly-belt"


# ---------- стенд ----------


def test_the_raid_lines_stand_on_the_same_bench_as_the_player_kits():
    """Рейдовые линии приезжают на тот же стенд, но своим списком.

    Полосы у них те же 2172×724 на шесть поз, и смотреть их надо тем
    же глазом. А список свой: выбирать босса казино в ряду с битой
    танка было бы странно, и страница разводит их в две группы.
    """
    from bot.webapp.armed import build_armed

    body = build_armed(STATIC_DIR)
    codes = [one["code"] for one in body["raids"]]

    assert codes == list(ALL_RAID_LINES)
    assert not set(codes) & {one["code"] for one in body["kits"]}
    for one in body["raids"]:
        assert one["kind"] == "raid"
        assert all(row["url"].startswith("https://") for row in
                   one["sets"]["attack"]["rows"].values())
        assert one["missing"] == []
        for name in SETS:
            for row in one["sets"][name]["rows"].values():
                assert len(row["frames"]) == FRAMES_PER_STRIP
                assert all(frame["ms"] > 0 for frame in row["frames"])


def test_the_bench_asks_the_line_how_many_rows_it_has():
    """Сколько рядов у замаха и движения — говорит линия, а не стенд.

    Одна таблица на всех соврала бы про обоих: у босса пять зон и шаг,
    у охраны три группы и бой с места. Страница читает `rows` и
    `moves` у выбранной линии — иначе кнопка «Шаг» показывала бы
    охране пустую клетку.
    """
    from bot.webapp.armed import build_armed

    body = build_armed(STATIC_DIR)
    rows = {one["code"]: one["rows"] for one in body["raids"]}
    moves = {one["code"]: one["moves"] for one in body["raids"]}

    assert rows["cellar_boss"] == list(ZONES)
    assert rows["military_guard-pistol"] == list(GROUPS)
    assert moves["cellar_boss"] == ["idle", "step", "ko"]
    assert moves["military_guard-pistol"] == ["idle", "ko"]
    # А у снаряжений игрока те же поля есть и говорят своё
    first = body["kits"][0]
    assert first["rows"] == list(GROUPS) and "step" in first["moves"]

    page = (STATIC_DIR / "armed.js").read_text(encoding="utf-8")
    assert "kit.moves || ARMED.move_rows" in page
    assert "kit.rows || ARMED.groups" in page
    # И сторону стенд тоже спрашивает у линии, а не у общего поля
    assert "kit.facing" in page
    facings = {one["code"]: one["facing"] for one in body["raids"]}
    assert facings["cellar_boss"] == "left"
    assert facings["military_guard-pistol"] == "right"


def test_only_a_two_handed_line_names_the_hand_in_its_rows():
    """Руку в имени ряда называет только тот, у кого их две.

    У фанатского ассасина два складных ножа, и удар левой нарисован
    своей полосой — ряд зовётся `left.голова-корпус`. У однорукого
    такой полосы нет вовсе, и попроси стенд «right.голова» — он
    получил бы пустую клетку, поэтому ряд там зовётся просто зоной.
    """
    from bot.webapp.armed import build_armed

    body = build_armed(STATIC_DIR)
    shown = {one["code"]: one for one in body["raids"]}

    paired = shown["fan-assassin"]
    assert paired["hands"] == ["right", "left"]
    rows = set(paired["sets"]["attack"]["rows"])
    assert {"right.head-chest", "left.head-chest"} <= rows
    assert len(rows) == 6, "три зоны на две руки"

    for code in ("cellar_boss", "military_guard-pistol", "fan-tank"):
        one = shown[code]
        assert one["hands"] == [], code
        assert all("." not in row for row in one["sets"]["attack"]["rows"]), code

    # А у снаряжений игрока рука в имени ряда есть всегда: там она
    # появилась первой, и однорукие кадры тоже названы правой
    assert all(
        all("." in row for row in one["sets"]["attack"]["rows"])
        for one in body["kits"]
    )


def test_no_frame_of_a_raid_line_walks_off_the_scene():
    """Обмеренный кадр помещается на сцену целиком, где бы боец ни стоял.

    Босс выходит справа и подаётся к сопернику на замахе; его кадр,
    поставленный опорой на пол, не должен ни вылезать за край холста,
    ни упираться головой в его верх. Ровная нарезка этого не
    выдерживала: фигуры на полосе стоят вплотную и шире своей ячейки,
    и каждая поза резалась вместе с соседней — на экране это читалось
    как боец, вылезший за край.
    """
    from bot.game.armed import APPROACH

    where = json.loads(
        (STATIC_DIR / "fight" / "background.json").read_text(encoding="utf-8")
    )
    wide = where["logicalSize"]["width"]
    high = where["logicalSize"]["height"]
    home = where["fighterAnchors"]["right"]
    floor = where["floorY"]

    for code in ALL_RAID_LINES:
        book = manifest(code)
        for name, one in book["sets"].items():
            for frame in one["frames"]:
                # Крайний случай: боец подался к сопернику на всю
                # длину захода
                left = home["x"] - APPROACH - frame["pivot"]["x"]
                right = left + frame["drawSize"]["w"]
                top = floor - frame["pivot"]["y"]
                bottom = top + frame["drawSize"]["h"]
                assert 0 <= left < right <= wide, (code, name, frame["id"])
                assert 0 <= top < bottom <= high, (code, name, frame["id"])


# ---------- фанаты ----------


def test_the_gang_is_dressed_by_class_and_not_by_name():
    """Тринадцать фанатов одеваются четырьмя обликами — по классу.

    Рисовать каждому своё лицо никто не станет, а по имени раскладывать
    руками — значит однажды забыть пятнадцатого: добавят в банду
    человека, и он выйдет на сцену без фигуры. Класс спрашиваем у
    самого шаблона рейда.
    """
    from bot.game.raid import GANG
    from bot.game.raidart import FAN_BY_CLASS, raid_line_of

    looks = {}
    for one in GANG:
        looks.setdefault(raid_line_of(one.code), []).append(one.code)

    assert set(looks) == {
        "fan-tank", "fan-warrior", "fan-assassin", "fan-rogue"
    }
    # Майор единственный танк, и он же лидер банды
    assert looks["fan-tank"] == ["gang_major"]
    assert all(len(who) == 4 for code, who in looks.items() if code != "fan-tank")
    # Таблица облика на класс — одна, и в ней ровно четыре класса игры
    from bot.game.classes import FIGHTER_CLASSES

    assert set(FAN_BY_CLASS) == set(FIGHTER_CLASSES)


def test_the_fan_assassin_strikes_with_both_knives():
    """У фанатского ассасина удар левой нарисован своей полосой.

    Два складных ножа — парный хват, и какой рукой он бьёт в этом
    размене, знает бой, а не картинка. У остальных трёх обликов рука
    одна, и ряд у них зовётся просто зоной.
    """
    from bot.game.raidart import (
        FAN_ASSASSIN,
        FAN_ROGUE,
        FAN_TANK,
        FAN_WARRIOR,
        rows_of,
    )

    rows = [row for name, row in rows_of(FAN_ASSASSIN) if name == "attack"]
    assert rows == [
        "right.head-chest", "right.belly-belt", "right.legs",
        "left.head-chest", "left.belly-belt", "left.legs",
    ]
    for line in (FAN_TANK, FAN_WARRIOR, FAN_ROGUE):
        assert line.hands == ("right",), line.code
        plain = [row for name, row in rows_of(line) if name == "attack"]
        assert plain == list(GROUPS), line.code


def test_the_fans_fight_from_where_they_stand():
    """Шага у фанатов нет ни у кого: полос его художник не рисовал.

    Это поведение, а не недосмотр, — то же, что у охраны военной базы.
    Подменить шаг стойкой нельзя: вышло бы, что боец телепортируется.
    """
    from bot.game.raidart import FAN_BY_CLASS

    for line in FAN_BY_CLASS.values():
        assert line.moves == ("idle", "ko"), line.code
        assert line.facing == "right", line.code
        assert line.switches_to == "", line.code


def test_every_fan_strip_lies_under_his_own_folder():
    """Полосы четырёх обликов лежат по своим папкам, а не в одной куче.

    Имена у них повторяются (`idle-strip-v1.png` есть и у воина, и у
    трикстера), и в общей папке они затёрли бы друг друга — и на диске
    при обмере, и в бакете.
    """
    from bot.game.raidart import FAN_BY_CLASS, rows_of, strip_key, strip_url

    seen: set[str] = set()
    for code, line in FAN_BY_CLASS.items():
        assert line.folder == f"football_fans/{code}", code
        for name, row in rows_of(line):
            url = strip_url(line, name, row)
            assert f"/combat/raid/football_fans/{code}/" in url
            assert url not in seen, url
            seen.add(url)
    assert len(seen) == 59, "столько полос и прислали"
