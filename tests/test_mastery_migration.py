"""Миграция владения: живому бойцу вкладывают минимум под надетое.

Владение пришло в клуб, когда город уже дрался. Очки обоих пулов у
живых бойцов появились сами — они считаются от уровня, — но лежали бы
нераспределёнными, а оружие в руках их требует: первый же взгляд на
рюкзак говорил бы «нужно владение» про меч, которым боец дерётся третий
месяц.

Работа разовая и живёт среди таких же (`bot/chores.py`). Опасностей у
неё две, и обе проверяются здесь: раздеть бойца и повториться при
перезапуске.
"""

from __future__ import annotations

import logging

from bot import chores
from bot.game.equipment import Slot
from bot.game.health import now_ts
from bot.game.mastery import HoldType, WeaponFamily
from bot.mastery_service import invest, needed_for, plan_for, settle_worn
from tests.test_robbery import make_player

SLASHING = WeaponFamily.SLASHING.value
PIERCING = WeaponFamily.PIERCING.value
CHOPPING = WeaponFamily.CHOPPING.value
OFFHAND = HoldType.OFFHAND.value
SHIELD = HoldType.SHIELD.value
TWO_HANDED = HoldType.TWO_HANDED.value


async def without_the_reset(db):
    """Прогнать разовые работы, не задев сброса владения.

    Сброс идёт после вкладывания минимума и стирает вложенное — на
    живой базе это и нужно, там вкладывание прошло двумя днями раньше.
    А проверки ниже про саму прежнюю работу, поэтому сброс помечаем
    сделанным: отметка и проверка у разовых работ — один запрос.
    """
    await db.mark_chore(chores.MASTERY_RESET, now_ts())
    return await chores.run(db, now_ts())


async def armed(db, user_id: int, level: int, **hands: str):
    """Боец с вещами в руках: клетка — ключ, код вещи — значение."""
    player = make_player(user_id, f"Боец-{user_id}", level=level)
    await db.save_player(player)
    for cell, code in hands.items():
        owned = await db.add_gear(user_id, code)
        owned.slot = Slot(cell)
        await db.save_gear(owned)
    return player


# ---------- правила ----------


def test_the_cell_decides_whether_a_hold_is_needed():
    """Нож в основной руке требует вида, во второй — ещё и хвата."""
    assert needed_for([("knife", "weapon")]) == ({PIERCING: 4}, {})
    assert needed_for([("knife", "offhand")]) == ({PIERCING: 4}, {OFFHAND: 4})
    # Щит — хват без вида, где бы он ни лежал
    assert needed_for([("riot_shield", "offhand")]) == ({}, {SHIELD: 8})
    # Одежда и огнестрел владения не требуют
    assert needed_for([("club_tee", "body")]) == ({}, {})


def test_the_same_direction_asks_for_the_maximum_and_not_the_sum():
    """Два меча — это не два требования: очки лежат в направлении.

    Владение восьмого уровня держит и катану восьмого, и вакидзаси
    пониже; складывать пороги значило бы требовать за одно направление
    дважды.
    """
    families, _ = needed_for(
        [("katana", "weapon"), ("machete", "offhand")]
    )

    assert families == {SLASHING: 8}, "катана восьмого, мачете шестого"


def test_only_whole_thresholds_are_invested():
    """Половина порога не держит ничего, и очки в неё не кладут.

    Положенное уже не переложить: лучше оставить очко свободным, чем
    закопать его в направление, которое всё равно не открылось.
    """
    # На девятый порог девяти очков хватает, на второе направление нет
    assert plan_for(9, {}, {CHOPPING: 9, PIERCING: 4}) == {CHOPPING: 9}
    # Самое дорогое не влезло — меньшее за ним всё равно кладём
    assert plan_for(5, {}, {CHOPPING: 9, PIERCING: 4}) == {PIERCING: 4}
    # Вложенное зачитывается: доложить нужно только недостающее
    assert plan_for(9, {SLASHING: 6}, {SLASHING: 8}) == {SLASHING: 2}
    # И второй раз докладывать нечего
    assert plan_for(9, {SLASHING: 8}, {SLASHING: 8}) == {}


# ---------- работа по живой базе ----------


async def test_the_minimum_for_what_is_worn_is_invested(db):
    """Что надето, то и оплачено: остаток остаётся бойцу.

    Катана с ножом стоит двенадцати очков вида — восемь и четыре, — и
    бойцу двенадцатого уровня они впору ровно в край: пара разных видов
    и есть то самое распыление, за которое платят верхними ступенями.
    """
    await armed(db, 71, 12, weapon="katana", offhand="knife")

    done = await without_the_reset(db)

    assert any("владение по надетому" in line for line in done), done
    saved = await db.get_player(71)
    assert saved.mastery == {SLASHING: 8, PIERCING: 4}
    assert saved.holds == {OFFHAND: 4}
    # Остаток считается от уровня: в видах не осталось ничего, в хватах
    # ушли четыре очка из двенадцати
    assert saved.mastery_free == 0 and saved.holds_free == 8


async def test_a_shield_asks_only_for_its_hold(db):
    """Щиту вид не назначают: он требует хвата и ничего больше."""
    await armed(db, 72, 10, weapon="katana", offhand="riot_shield")

    await without_the_reset(db)

    saved = await db.get_player(72)
    assert saved.mastery == {SLASHING: 8}
    assert saved.holds == {SHIELD: 8}


async def test_the_migration_undresses_nobody(db):
    """Ни одна вещь не снята и не пропала: правила спрашивают при надевании."""
    await armed(db, 73, 10, weapon="katana", offhand="knife")

    await without_the_reset(db)

    worn = {
        owned.slot: owned.code
        for owned in await db.list_gear(73)
        if owned.slot is not None
    }
    assert worn == {Slot.WEAPON: "katana", Slot.OFFHAND: "knife"}


async def test_a_second_run_invests_nothing_more(db):
    """Бот перезапускается часто, и второй заход ничего не добавляет."""
    await armed(db, 74, 10, weapon="katana")
    await without_the_reset(db)
    before = await db.get_player(74)

    assert await without_the_reset(db) == []

    # И само правило идемпотентно, без отметки о работе: считает заново
    again, short = await settle_worn(db, before, [("katana", "weapon")])
    assert again == {} and short == []
    assert (await db.get_player(74)).mastery == {SLASHING: 8}


async def test_what_does_not_fit_stays_short_and_goes_to_the_log(db, caplog):
    """Очков может не хватить по-настоящему — и это случай для журнала.

    В пуле столько очков, сколько уровней, а надетого в руках бывает
    два: топор героя девятого уровня с ножом четвёртого — это
    тринадцать очков вида на девять имеющихся. Сборка остаётся на
    бойце, а очки он раскладывает заново к следующей смене оружия.

    Берём именно эту пару: когда владелец переложил уровни, секира
    викинга съехала на четвёртую ступень, и вместе с ножом она стала
    укладываться в пул — случай «не хватило» перестал быть случаем.
    """
    await armed(db, 75, 9, weapon="set_hero_pair", offhand="knife")

    with caplog.at_level(logging.WARNING, logger="bot.chores"):
        done = await without_the_reset(db)

    saved = await db.get_player(75)
    # Самое дорогое закрыто, на второе направление очков не осталось
    assert saved.mastery == {CHOPPING: 9}
    assert saved.mastery_free == 0
    assert any("не хватило у 1" in line for line in done), done
    assert "не хватает очков под надетое" in caplog.text
    assert "Ножи и кастеты" in caplog.text
    # Нож при этом в руке и остался
    assert any(one.code == "knife" and one.slot for one in await db.list_gear(75))


async def test_a_townsman_is_left_alone(db):
    """Городским очков не вкладывают: их оружие приходит вместе с ними."""
    npc = make_player(-77, "Охрана", level=9)
    await db.save_player(npc)
    owned = await db.add_gear(-77, "katana")
    owned.slot = Slot.WEAPON
    await db.save_gear(owned)

    await without_the_reset(db)

    assert (await db.get_player(-77)).mastery == {}


async def test_the_backpack_is_not_paid_for(db):
    """За лежащее в рюкзаке очков не вкладывают: владения требуют руки.

    База и отдаёт только руки: рюкзаки всего города ради владений
    перебирать незачем, и лишняя секира в мешке не должна становиться
    девятью очками, которых боец не просил.
    """
    await armed(db, 76, 10, weapon="katana")
    spare = await db.add_gear(76, "viking_axe")
    assert spare.slot is None

    assert await db.worn_in_hands() == {76: [("katana", "weapon")]}

    await without_the_reset(db)

    assert (await db.get_player(76)).mastery == {SLASHING: 8}


# ---------- сброс после переезда видов ----------


async def test_the_reset_empties_both_pools_and_returns_the_points(db):
    """Сброс владения: вложенное снято, очки снова по уровню.

    Виды оружия переехали на тип урона, и прежние коды стали ничьими:
    делить вложенное между новыми видами пришлось бы гаданием, а у
    воина с танком вид сменился целиком. Поэтому раскладывают заново —
    и запас для этого не начисляют, а считают от уровня.
    """
    one = await armed(db, 81, 9, weapon="katana")
    await invest(db, one, SLASHING, 8)
    await invest(db, one, SHIELD, 1)
    assert (await db.get_player(81)).mastery == {SLASHING: 8}

    done = await chores.run(db, now_ts())

    assert any("владение сброшено" in line for line in done), done
    saved = await db.get_player(81)
    assert saved.mastery == {} and saved.holds == {}
    assert saved.mastery_free == 9 and saved.holds_free == 9


async def test_the_reset_does_not_undress_anyone(db):
    """Оружие остаётся в руках: владение спрашивают при надевании."""
    await armed(db, 82, 10, weapon="katana", offhand="knife")

    await chores.run(db, now_ts())

    worn = {
        owned.slot: owned.code
        for owned in await db.list_gear(82)
        if owned.slot is not None
    }
    assert worn == {Slot.WEAPON: "katana", Slot.OFFHAND: "knife"}


async def test_the_reset_runs_once_and_not_again(db):
    """Второй заход не трогает то, что боец успел разложить заново."""
    one = await armed(db, 83, 7, weapon="katana")
    await chores.run(db, now_ts())

    await invest(db, one, CHOPPING, 5)
    assert await chores.run(db, now_ts()) == []
    assert (await db.get_player(83)).mastery == {CHOPPING: 5}


async def test_a_townsman_has_nothing_to_reset(db):
    """Городского сброс не касается: очков владения у него не бывает."""
    npc = make_player(-91, "Охрана", level=9)
    await db.save_player(npc)

    await chores.run(db, now_ts())

    assert (await db.get_player(-91)).mastery == {}


# ---------- возврат за закрытый классу навык ----------


async def only_the_refund(db):
    """Прогнать разовые работы так, чтобы дело дошло до возврата.

    Сброс владения стирает вложенное всем, и до возврата после него
    возвращать было бы нечего. На живой базе так и было: сброс прошёл
    неделями раньше, а очки с тех пор разложили заново.
    """
    await db.mark_chore(chores.MASTERY_RESET, now_ts())
    return await chores.run(db, now_ts())


async def invested_before_the_rule(db, user_id: int, **points: int):
    """Положить очки навыков боя прямо в базу, минуя проверку класса.

    Так и выглядит живая база до правила: очки в закрытый навык там
    лежат, потому что вкладывали их, когда он был открыт. Через
    `invest` это уже не записать — он отказывает, — а работа про
    возврат проверяется именно на таких записях.
    """
    from bot.game.mastery import pack

    await db.conn.execute(
        "UPDATE players SET holds = ? WHERE user_id = ?",
        (pack(points), user_id),
    )
    await db.conn.commit()


async def test_the_points_in_a_closed_skill_come_back(db):
    """Вложенное в закрытый классу навык убирают, и очки освобождаются.

    Возврат получается сам: запас пула считается от уровня, а
    вложенное из него вычитается. Убрали запись — те же очки снова
    свободны, и боец раскладывает их куда хочет.
    """
    rogue = make_player(71, "Трикстер", clazz="rogue")
    await db.save_player(rogue)
    await invested_before_the_rule(db, 71, **{TWO_HANDED: 3, OFFHAND: 2})
    assert (await db.get_player(71)).holds_free == 5

    done = await only_the_refund(db)

    assert any("закрытые классу" in one for one in done)
    saved = await db.get_player(71)
    assert saved.holds == {OFFHAND: 2}, "закрытое ушло, открытое осталось"
    assert saved.holds_free == 8, "три очка снова свободны"
    # Вид оружия работа не трогает вовсе: закрывают только навыки боя
    assert saved.mastery == {}


async def test_the_refund_leaves_alone_those_it_does_not_concern(db):
    """Воина и чужое вложенное работа не трогает.

    Воину не закрыто ничего, а у остальных закрыт ровно один навык из
    трёх: работа убирает одну запись, а не чистит пул.
    """
    warrior = make_player(72, "Воин", clazz="warrior")
    await db.save_player(warrior)
    await invest(db, warrior, TWO_HANDED, 2)
    await invest(db, warrior, SHIELD, 2)

    tank = make_player(73, "Танк", clazz="tank")
    await db.save_player(tank)
    await invest(db, tank, SHIELD, 4)
    # Эти вложения законны и сейчас: воину не закрыто ничего, а танку
    # закрыто только второе оружие

    await only_the_refund(db)

    assert (await db.get_player(72)).holds == {TWO_HANDED: 2, SHIELD: 2}
    assert (await db.get_player(73)).holds == {SHIELD: 4}


async def test_the_refund_does_not_undress_anybody(db):
    """Вещь, которая требует закрытого хвата, остаётся на бойце.

    Её надевали по тем правилам, что были, и снимать задним числом то,
    в чём боец вышел на ринг, было бы наказанием за смену правил. Очки
    он вернул, оружие при нём — к следующей смене сборки разберётся.
    """
    tank = await armed(db, 74, 10, weapon="katana", offhand="machete")
    tank.class_code = "tank"
    await db.save_player(tank)
    await invested_before_the_rule(db, 74, **{OFFHAND: 6})

    await only_the_refund(db)

    saved = await db.get_player(74)
    assert saved.holds.get(OFFHAND, 0) == 0, "очки вернули"
    worn = {one.slot for one in await db.list_gear(74) if one.is_equipped}
    assert worn == {Slot.WEAPON, Slot.OFFHAND}, "оружие на месте"


async def test_the_refund_runs_once_and_not_again(db):
    """Второй заход не трогает то, что боец вложил после первого."""
    rogue = make_player(75, "Трикстер", clazz="rogue")
    await db.save_player(rogue)
    await invested_before_the_rule(db, 75, **{TWO_HANDED: 2})

    await only_the_refund(db)
    assert (await db.get_player(75)).holds == {}

    # Отметка стоит: даже если очки каким-то образом снова окажутся в
    # закрытом навыке, работа второй раз не пойдёт
    await db.conn.execute(
        "UPDATE players SET holds = ? WHERE user_id = 75", (f"{TWO_HANDED}:2",)
    )
    await db.conn.commit()
    assert await chores.run(db, now_ts()) == []
    assert (await db.get_player(75)).holds == {TWO_HANDED: 2}
