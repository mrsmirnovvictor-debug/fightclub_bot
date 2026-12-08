"""Отряд: звёздность, витрина найма, рост бойца и увольнение.

Проверяется то, на чём стоит вся вкладка: что звёзды платят уровнями, а
не силой на старте; что витрина держится неделей и не пересобирается
перезаходом; что боец не обгоняет хозяина, но и опыта не теряет; что
уволенный возвращает вещи.
"""

import random

import pytest

from bot.content.recruits import make_name, pick_face
from bot.game.art import RECRUIT_FACES, recruit_face
from bot.game.classes import Stats, get_class
from bot.game.squad import (
    HIRE_PRICE,
    REROLL_LIMIT,
    REROLL_PRICES,
    SHOWCASE_SIZE,
    SQUAD_LIMIT,
    STAR_CHANCE,
    bonus_points,
    npc_stats,
    reroll_price,
    rerolls_left,
    roll_stars,
    squad_ability,
)
from bot.game.work import week_of
from bot.models import Player
from bot.webapp.card import build_card
from bot.squad_service import (
    SquadError,
    add_exp,
    companions,
    discharge,
    dismiss,
    fighters,
    hire,
    leave_behind,
    reroll,
    showcase,
    restat,
    take_along,
    to_hospital,
)

WEEK = 1_800_000_000


def a_player(level: int = 5, credits: int = 5_000, user_id: int = 42) -> Player:
    return Player(
        user_id=user_id,
        nickname="Тайлер",
        class_code="warrior",
        level=level,
        credits=credits,
        **Stats(strength=10, agility=10, intuition=10, endurance=10).as_dict(),
    )


async def enlist(db, player: Player | None = None) -> Player:
    player = player or a_player()
    await db.save_player(player)
    return player


# ---------- звёздность ----------


def test_the_star_odds_add_up_to_a_hundred():
    """Доли витрины — это доли, а не пожелания."""
    assert sum(STAR_CHANCE.values()) == 100
    assert sorted(STAR_CHANCE) == [1, 2, 3, 4, 5]
    # Чем реже боец, тем он дороже: иначе звёзды не значили бы ничего
    prices = [HIRE_PRICE[one] for one in sorted(HIRE_PRICE)]
    assert prices == sorted(prices)


def test_a_candidate_of_any_star_looks_the_same_at_the_counter():
    """На первом уровне 1⭐ и 5⭐ неразличимы, и это честно.

    Звёздность — не сила сегодня, а скорость роста. Если бы 5⭐ выходил
    сильнее уже на витрине, цена в 500 кредитов покупала бы готового
    бойца, а не будущее.
    """
    one = npc_stats(get_class("tank"), 1, 1)
    five = npc_stats(get_class("tank"), 5, 1)
    assert one == five
    assert bonus_points(5, 1) == 0, "создание бойца само по себе бонуса не даёт"


def test_stars_pay_off_in_levels_and_by_the_table():
    """Бонус приходит ровно на тех уровнях, что названы в постановке."""
    # 2⭐ — на третьем, шестом, девятом
    assert [bonus_points(2, one) for one in (1, 2, 3, 5, 6, 9)] == [0, 0, 1, 1, 2, 3]
    # 3⭐ — на каждом втором
    assert [bonus_points(3, one) for one in (1, 2, 3, 4, 8)] == [0, 1, 1, 2, 4]
    # 4⭐ — на каждом со второго, 5⭐ — по два
    assert [bonus_points(4, one) for one in (1, 2, 5)] == [0, 1, 4]
    assert [bonus_points(5, one) for one in (1, 2, 5)] == [0, 2, 8]
    # Обычный боец не получает ничего и остаётся меркой для остальных
    assert all(bonus_points(1, one) == 0 for one in range(1, 20))


def test_the_same_three_numbers_always_give_the_same_fighter():
    """Класс, звёздность и уровень — и больше ничего.

    Характеристики не хранятся в базе, а считаются: разойтись формуле и
    записи негде, потому что записи нет. Поэтому модель обязана быть
    чистой — ни броска, ни часа внутри.
    """
    first = npc_stats(get_class("assassin"), 4, 7)
    second = npc_stats(get_class("assassin"), 4, 7)
    assert first == second
    # И бонус ложится в тот же круг, которым класс качается сам
    plain = npc_stats(get_class("assassin"), 1, 7)
    assert sum(first.as_dict().values()) - sum(plain.as_dict().values()) == bonus_points(
        4, 7
    )


def test_a_fighter_stands_with_the_points_of_his_level_spent():
    """У бойца нет апов: очки своего уровня у него уже вложены.

    Игрок добирает их по три на уровень и до следующего ходит
    недокачанным — а бойцу раздавать их некому: своей воли у него нет,
    а хозяин распоряжается отрядом, не характеристиками. Без этого
    правила боец был бы слабее одноуровневого игрока на три очка
    только потому, что у него нет руки, которой очко берут.
    """
    from bot.game.economy import MICRO_UPS_PER_LEVEL
    from bot.game.reference import developed_stats

    for level in (1, 2, 7):
        mine = developed_stats(get_class("tank"), level)
        his = npc_stats(get_class("tank"), 1, level)
        spent = sum(his.as_dict().values()) - sum(mine.as_dict().values())
        assert spent == MICRO_UPS_PER_LEVEL - 1, level

    # Шаг уровня: четвёртый ап (сам уровень), три апа нового уровня и
    # очко выносливости, которое уровень даёт сам
    one = sum(npc_stats(get_class("tank"), 1, 1).as_dict().values())
    two = sum(npc_stats(get_class("tank"), 1, 2).as_dict().values())
    assert two - one == MICRO_UPS_PER_LEVEL + 1


def test_a_fighter_never_has_points_in_hand():
    """Свободных очков у бойца не бывает — ни при найме, ни при росте."""
    assert npc_stats(get_class("tank"), 5, 4)  # формула вообще считается
    player = Player(user_id=-101, nickname="Громила", class_code="tank", level=1)
    player.free_points = 7

    from bot.squad_service import restat

    assert restat(player, 3).free_points == 0


def test_the_rolled_star_is_always_one_of_the_five():
    """Бросок витрины не выдаёт звёздности, которой нет в таблице."""
    dice = random.Random(1)
    seen = {roll_stars(dice) for _ in range(500)}
    assert seen <= set(STAR_CHANCE)
    assert len(seen) == 5, "за пятьсот бросков должны встретиться все"


# ---------- пересмотры ----------


def test_a_reroll_costs_more_each_time_and_then_runs_out():
    """Цена растёт парами, а девятого пересмотра нет вовсе."""
    assert [reroll_price(one) for one in range(REROLL_LIMIT)] == list(REROLL_PRICES)
    assert reroll_price(REROLL_LIMIT) == 0, "больше восьми нельзя"
    assert rerolls_left(0) == REROLL_LIMIT and rerolls_left(REROLL_LIMIT) == 0
    # К восьмому разу пересмотр стоит дороже обычного бойца: первый —
    # мелочь, последний — решение
    assert REROLL_PRICES[0] < HIRE_PRICE[1] < REROLL_PRICES[-1]


# ---------- имена и лица ----------


def test_names_and_faces_do_not_repeat_where_they_are_seen_together():
    """Девять имён на экране — девять разных имён."""
    dice = random.Random(5)
    names: set[str] = set()
    faces: set[int] = set()
    for _ in range(SQUAD_LIMIT + SHOWCASE_SIZE):
        name = make_name(names, dice)
        face = pick_face(faces, dice)
        assert name not in names and face not in faces
        names.add(name)
        faces.add(face)
    assert all(1 <= one <= RECRUIT_FACES for one in faces)


def test_every_face_in_the_pool_has_an_address():
    """Тридцать два лица — тридцать два адреса в бакете."""
    seen = {recruit_face(one) for one in range(1, RECRUIT_FACES + 1)}
    assert len(seen) == RECRUIT_FACES
    assert recruit_face(7).endswith("/npc_recruits/npc_male_07.png")


# ---------- витрина ----------


async def test_the_showcase_holds_until_the_week_turns(db):
    """Перезаход не меняет кандидатов, а новая неделя меняет.

    Иначе витрина перестала бы быть ограничением: закрыл вкладку,
    открыл — и вот тебе новая тройка даром.
    """
    player = await enlist(db)
    first = await showcase(db, player, WEEK, random.Random(1))
    again = await showcase(db, player, WEEK + 3_600, random.Random(2))
    assert [one["name"] for one in first["cards"]] == [
        one["name"] for one in again["cards"]
    ]

    later = await showcase(db, player, WEEK + 8 * 24 * 3_600, random.Random(3))
    assert later["week"] != first["week"], "неделя должна смениться"
    assert [one["name"] for one in later["cards"]] != [
        one["name"] for one in first["cards"]
    ]


async def test_the_showcase_shows_three_first_level_candidates(db):
    """Трое, все первого уровня, у каждого своя цена по звёздам."""
    player = await enlist(db)
    shop = await showcase(db, player, WEEK, random.Random(4))
    assert len(shop["cards"]) == SHOWCASE_SIZE
    for card in shop["cards"]:
        assert card["price"] == HIRE_PRICE[card["stars"]]
        assert card["stars"] in STAR_CHANCE
    assert shop["rolls_left"] == REROLL_LIMIT
    assert shop["squad"] == 0 and shop["limit"] == SQUAD_LIMIT


async def test_a_reroll_takes_money_and_brings_other_people(db):
    """Заплатил — витрина другая, и следующий пересмотр дороже."""
    player = await enlist(db)
    before = await showcase(db, player, WEEK, random.Random(1))
    purse = player.credits

    after = await reroll(db, player, WEEK, random.Random(9))
    assert player.credits == purse - REROLL_PRICES[0]
    assert [one["name"] for one in after["cards"]] != [
        one["name"] for one in before["cards"]
    ]
    assert after["rolls_done"] == 1
    assert after["roll_price"] == REROLL_PRICES[1]


async def test_the_rerolls_run_out_for_the_week(db):
    """Восемь пересмотров — и до понедельника всё."""
    player = await enlist(db, a_player(credits=100_000))
    await showcase(db, player, WEEK, random.Random(1))
    for step in range(REROLL_LIMIT):
        state = await reroll(db, player, WEEK, random.Random(step))
    assert state["rolls_left"] == 0
    with pytest.raises(SquadError):
        await reroll(db, player, WEEK, random.Random(99))


async def test_a_poor_fighter_cannot_reroll(db):
    """Без денег пересмотра нет, и витрина остаётся прежней."""
    player = await enlist(db, a_player(credits=10))
    before = await showcase(db, player, WEEK, random.Random(1))
    with pytest.raises(SquadError):
        await reroll(db, player, WEEK, random.Random(2))
    after = await showcase(db, player, WEEK, random.Random(3))
    assert [one["name"] for one in after["cards"]] == [
        one["name"] for one in before["cards"]
    ]
    assert player.credits == 10, "за отказ денег не берут"


# ---------- найм ----------


async def with_card(db, player):
    """Боец со счётом и картой: платить ею он может где угодно."""
    from bot.bank_service import deposit, issue_card, open_account
    from bot.game.bank import CARD

    await open_account(db, player, WEEK)
    await issue_card(db, player, WEEK)
    await deposit(db, player, player.credits, WEEK)
    player.pay_from = CARD
    await db.save_player(player)
    return player


async def test_the_school_takes_the_card_and_not_only_cash(db):
    """Наём платят тем кошельком, который выбрал игрок.

    Школа берёт карту, как лавка и зал. Пока найм лез прямо в
    наличные, деньги на счету для неё не существовали: игрок с полным
    счётом и пустым карманом читал «у тебя меньше» и платить не мог
    ничем.
    """
    player = await with_card(db, await enlist(db, a_player(credits=5_000)))
    assert player.credits == 0, "все деньги на счету, в кармане пусто"
    shop = await showcase(db, player, WEEK, random.Random(1))
    card = shop["cards"][0]
    on_card = player.account_balance

    npc = await hire(db, player, card["slot"], WEEK)
    assert npc.nickname == card["name"]
    assert player.account_balance == on_card - card["price"], "списали со счёта"
    assert player.credits == 0, "наличных не трогали — их и нет"

    # Картой платят через выписку: по ней видно, где и за что ушли
    # деньги. Дом в строке — школа, а не «Учиться приёмам»: служба у
    # неё про уроки, а наём идёт там же
    moves = await db.card_log(player.user_id)
    mine = [one for one in moves if npc.nickname in one.about]
    assert mine, [one.about for one in moves]
    assert mine[0].note == "Школа боевых искусств", mine[0].note


async def test_a_reroll_is_paid_from_the_same_purse(db):
    """Пересмотр витрины — та же касса: выбрал карту, платишь картой."""
    player = await with_card(db, await enlist(db, a_player(credits=5_000)))
    on_card = player.account_balance

    await reroll(db, player, WEEK, random.Random(9))
    assert player.account_balance == on_card - REROLL_PRICES[0]
    assert player.credits == 0


async def test_an_empty_account_is_refused_by_its_own_name(db):
    """Отказ называет тот кошелёк, из которого здесь платят.

    Иначе игрок с пятью тысячами наличными, выбравший карту, читает
    «у тебя меньше» и ищет деньги, которые у него есть.
    """
    from bot.bank_service import withdraw

    player = await with_card(db, await enlist(db, a_player(credits=5_000)))
    await withdraw(db, player, player.account_balance, WEEK)
    # Деньги в кармане есть, а платит он картой — и на ней пусто
    assert player.credits > 0 and player.account_balance == 0
    shop = await showcase(db, player, WEEK, random.Random(1))

    with pytest.raises(SquadError) as refused:
        await hire(db, player, shop["cards"][0]["slot"], WEEK)
    assert "на счету" in str(refused.value), str(refused.value)
    assert not await fighters(db, player.user_id), "в отказе бойца не дают"


async def test_hiring_takes_the_money_and_puts_the_man_in_the_squad(db):
    """Боец появляется в отряде, деньги уходят, кандидат гаснет."""
    player = await enlist(db)
    shop = await showcase(db, player, WEEK, random.Random(1))
    card = shop["cards"][0]
    purse = player.credits

    npc = await hire(db, player, card["slot"], WEEK)
    assert npc.nickname == card["name"] and npc.level == 1
    assert player.credits == purse - card["price"]

    held = await fighters(db, player.user_id)
    assert len(held) == 1
    row, mine = held[0]
    assert row["stars"] == card["stars"] and row["face"] == card["face"]
    assert mine.user_id < 0, "боец живёт отрицательным номером, как Тренер"
    assert mine.free_points == 0, "раздавать очки ему некому"


async def test_the_same_candidate_is_not_hired_twice(db):
    """Два нажатия подряд не дают двух бойцов по одной цене."""
    player = await enlist(db)
    shop = await showcase(db, player, WEEK, random.Random(1))
    slot = shop["cards"][0]["slot"]

    await hire(db, player, slot, WEEK)
    with pytest.raises(SquadError):
        await hire(db, player, slot, WEEK)
    assert len(await db.squad_of(player.user_id)) == 1


async def test_a_squad_never_grows_past_six(db):
    """Шесть мест — шесть бойцов, седьмого не берут."""
    player = await enlist(db, a_player(credits=100_000))
    for step in range(SQUAD_LIMIT):
        shop = await showcase(db, player, WEEK + step * 7 * 24 * 3_600, random.Random(step))
        await hire(db, player, shop["cards"][0]["slot"], WEEK + step * 7 * 24 * 3_600)
    assert len(await db.squad_of(player.user_id)) == SQUAD_LIMIT

    moment = WEEK + SQUAD_LIMIT * 7 * 24 * 3_600
    shop = await showcase(db, player, moment, random.Random(77))
    with pytest.raises(SquadError):
        await hire(db, player, shop["cards"][0]["slot"], moment)


async def test_a_poor_fighter_cannot_hire(db):
    """Денег нет — и кандидат остаётся на витрине непогашенным."""
    player = await enlist(db, a_player(credits=100))
    shop = await showcase(db, player, WEEK, random.Random(1))
    with pytest.raises(SquadError):
        await hire(db, player, shop["cards"][0]["slot"], WEEK)
    again = await showcase(db, player, WEEK, random.Random(1))
    assert not any(one["taken"] for one in again["cards"])


# ---------- рост ----------


async def test_a_fighter_never_outgrows_his_owner(db):
    """Потолок — уровень хозяина, и опыт сверх него не сгорает."""
    player = await enlist(db, a_player(level=3))
    shop = await showcase(db, player, WEEK, random.Random(1))
    npc = await hire(db, player, shop["cards"][0]["slot"], WEEK)
    row = (await db.squad_of(player.user_id))[0]

    await add_exp(db, npc, row["stars"], player, 1_000_000)
    assert npc.level == player.level, "дорос ровно до хозяина"
    banked = npc.exp
    assert banked > 0, "лишний опыт должен лежать, а не пропадать"

    # Хозяин подрос — и боец догоняет на том же опыте, без новых боёв
    player.level += 2
    levels = await add_exp(db, npc, row["stars"], player, 0)
    assert levels == 0, "без опыта уровень не даётся даже под потолком"
    levels = await add_exp(db, npc, row["stars"], player, 1)
    assert levels > 0 and npc.level > 3


async def test_growing_up_recounts_the_stats_by_the_stars(db):
    """После повышения характеристики пересчитаны, а не дописаны."""
    player = await enlist(db, a_player(level=6))
    shop = await showcase(db, player, WEEK, random.Random(2))
    npc = await hire(db, player, shop["cards"][0]["slot"], WEEK)
    row = (await db.squad_of(player.user_id))[0]

    await add_exp(db, npc, row["stars"], player, 1_000_000)
    wanted = npc_stats(get_class(npc.class_code), row["stars"], npc.level)
    assert npc.strength == wanted.strength
    assert npc.agility == wanted.agility
    assert npc.intuition == wanted.intuition
    assert npc.endurance == wanted.endurance


async def test_a_fighter_hired_under_the_old_rule_gets_his_points_on_start(db, tmp_path):
    """Нанятому раньше слепок дописывают на запуске, а не при повышении.

    Характеристики бойца — вывод из трёх чисел, и в строке они лежат
    слепком. Пересчитывало его только повышение, и боец, нанятый до
    того, как бойцу вложили апы его уровня, так и стоял недоложенным:
    повышения он с тех пор не брал, а на первом уровне и не возьмёт —
    выше хозяина боец не растёт.
    """
    from bot.database import Database

    player = await enlist(db, a_player(level=1))
    shop = await showcase(db, player, WEEK, random.Random(3))
    npc = await hire(db, player, shop["cards"][0]["slot"], WEEK)
    row = (await db.squad_of(player.user_id))[0]
    wanted = npc_stats(get_class(npc.class_code), row["stars"], npc.level)

    # Слепок по старому правилу: три очка уровня не вложены, да ещё и
    # очки на руках, которых у бойца не бывает
    await db.conn.execute(
        "UPDATE players SET strength = ?, agility = ?, intuition = ?,"
        "       endurance = ?, free_points = 3 WHERE user_id = ?",
        (wanted.strength - 2, wanted.agility - 1, wanted.intuition,
         wanted.endurance, npc.user_id),
    )
    await db.conn.commit()
    stale = await db.get_player(npc.user_id)
    assert stale is not None and stale.strength == wanted.strength - 2

    # Тот же файл, открытый заново: на запуске слепок сверяется с
    # правилом и переписывается
    again = Database(str(tmp_path / "test.db"))
    await again.connect()
    try:
        fixed = await again.get_player(npc.user_id)
    finally:
        await again.close()

    assert fixed is not None
    assert fixed.strength == wanted.strength
    assert fixed.agility == wanted.agility
    assert fixed.intuition == wanted.intuition
    assert fixed.endurance == wanted.endurance
    assert fixed.level == 1, "уровень доливка очков не трогает"
    assert fixed.free_points == 0, "раздавать их бойцу некому"


async def test_the_start_leaves_a_correct_fighter_alone(db, tmp_path):
    """Сошёлся слепок с правилом — строку не трогают вовсе."""
    from bot.database import Database

    player = await enlist(db, a_player(level=4))
    shop = await showcase(db, player, WEEK, random.Random(4))
    npc = await hire(db, player, shop["cards"][0]["slot"], WEEK)
    # Что-то, чего пересчёт касаться не должен: деньги бойца и его опыт
    await db.conn.execute(
        "UPDATE players SET credits = 777, total_exp = 99 WHERE user_id = ?",
        (npc.user_id,),
    )
    await db.conn.commit()

    again = Database(str(tmp_path / "test.db"))
    await again.connect()
    try:
        after = await again.get_player(npc.user_id)
    finally:
        await again.close()

    assert after is not None
    assert after.credits == 777 and after.total_exp == 99


# ---------- вещи бойца ----------


async def a_fighter(db, level: int = 9, stars_seed: int = 1):
    """Хозяин десятого уровня и один наёмный боец при нём."""
    owner = await enlist(db, a_player(level=level + 1, credits=50_000))
    shop = await showcase(db, owner, WEEK, random.Random(stars_seed))
    npc = await hire(db, owner, shop["cards"][0]["slot"], WEEK)
    # Боец выходит первым уровнем; поднимаем его до нужного и
    # пересчитываем характеристики тем же `restat`, которым их считает
    # повышение. Без пересчёта вышел бы боец девятого уровня со
    # статами первого — и не надел бы ничего
    from bot.squad_service import restat

    row = await db.squad_row(npc.user_id)
    npc.level = level
    restat(npc, int(row["stars"]))
    npc.heal_full()
    await db.save_player(npc)
    owner = await db.get_player(owner.user_id)
    return owner, await db.get_player(npc.user_id)


async def test_the_owner_hands_a_weapon_over_to_his_fighter_and_takes_it_back(db):
    """Вещь едет от хозяина к бойцу, надевается и возвращается назад.

    Это и есть «кнопка инвентарь» у бойца: прежде отдать ему оружие
    было нечем вовсе — `api/equip` работает только со своим
    персонажем, а вещи бойца появлялись только при увольнении, когда
    возвращались хозяину.

    Рюкзак у бойца не новый: он лежит в том же `inventory` на его
    отрицательный номер, поэтому выдача — это передача вещи
    (`hand_over_gear`), а надевание — обычный `equip` по его карточке.
    """
    from bot.game.equipment import Slot
    from bot.squad_service import hand_over, strip, take_back, wear

    owner, npc = await a_fighter(db)
    mine = (await db.add_gear(owner.user_id, "bat")).id
    owner = await db.get_player(owner.user_id)

    # Выдали — вещь в рюкзаке бойца и больше не у хозяина
    npc, title = await hand_over(db, owner, npc.user_id, mine)
    assert title == "Бита"
    owner = await db.get_player(owner.user_id)
    npc = await db.get_player(npc.user_id)
    assert [one.id for one in npc.backpack] == [mine]
    assert not owner.gear

    # Надели — вещь в руке бойца
    npc, _ = await wear(db, owner, npc.user_id, mine)
    npc = await db.get_player(npc.user_id)
    assert npc.gear_in_slot(Slot.WEAPON).id == mine

    # Сняли — она в его рюкзаке, а не у хозяина
    npc, _ = await strip(db, owner, npc.user_id, Slot.WEAPON)
    npc = await db.get_player(npc.user_id)
    assert npc.gear_in_slot(Slot.WEAPON) is None
    assert [one.id for one in npc.backpack] == [mine]

    # Забрали — она снова у хозяина
    npc, _ = await take_back(db, owner, npc.user_id, mine)
    owner = await db.get_player(owner.user_id)
    assert [one.id for one in owner.backpack] == [mine]
    assert not (await db.get_player(npc.user_id)).gear


async def test_taking_a_weapon_back_strips_the_fighter_first(db):
    """Надетую вещь забирают, не заставляя сперва снимать.

    Вещь хозяйская, и держать её на бойце против воли хозяина боец не
    вправе. Отказ «сначала сними» заставлял бы жать две кнопки ради
    одного.
    """
    from bot.squad_service import take_back, wear

    owner, npc = await a_fighter(db)
    mine = (await db.add_gear(owner.user_id, "bat")).id
    owner = await db.get_player(owner.user_id)
    await wear(db, owner, npc.user_id, mine)

    await take_back(db, owner, npc.user_id, mine)
    owner = await db.get_player(owner.user_id)
    npc = await db.get_player(npc.user_id)
    assert [one.id for one in owner.backpack] == [mine]
    assert not npc.gear


async def test_a_weapon_that_does_not_fit_stays_in_the_owners_bag(db):
    """Не надевшаяся вещь не остаётся у бойца.

    Надевание из хозяйского рюкзака идёт одним нажатием — вещь
    передаётся и тут же надевается. Если надеть её бойцу не по плечу,
    выдача откатывается: иначе вещь уезжала бы из рюкзака хозяина
    насовсем за одну неудачную попытку.
    """
    from bot.squad_service import wear

    owner, npc = await a_fighter(db, level=2)
    mine = (await db.add_gear(owner.user_id, "pipe_wrench")).id  # десятая ступень
    owner = await db.get_player(owner.user_id)

    with pytest.raises(SquadError):
        await wear(db, owner, npc.user_id, mine)

    owner = await db.get_player(owner.user_id)
    assert [one.id for one in owner.backpack] == [mine]
    assert not (await db.get_player(npc.user_id)).gear


async def test_a_fighter_wears_what_he_has_no_mastery_for(db):
    """Боец берёт двуручное, парное и щит без очков владения.

    Очков владения у бойца нет и не бывает: апов ему не раздают, и
    требовать с него то, чего не выдают, значило бы оставить отряд
    голоруким. Поэтому вид оружия и хват с него не спрашивают вовсе —
    правило живёт в `Player.mastery_gaps`.

    А уровень и статы спрашивают как с человека: это проверяет
    соседний тест, и вместе они и есть всё правило.
    """
    from bot.game.equipment import CATALOGUE, Slot
    from bot.squad_service import wear

    owner, npc = await a_fighter(db, level=10)
    # Человеку на всё это нужны очки: вид оружия на катану, хват на
    # двуручный, второй хват на щит
    katana = CATALOGUE["scimitar"]
    assert katana.two_handed and katana.family
    assert owner.mastery_gaps(katana, Slot.WEAPON), "человеку катана без очков"

    first = (await db.add_gear(owner.user_id, "twohand_sabre")).id
    owner = await db.get_player(owner.user_id)
    await wear(db, owner, npc.user_id, first)
    npc = await db.get_player(npc.user_id)
    assert npc.gear_in_slot(Slot.WEAPON).code == "twohand_sabre"
    assert not npc.mastery and not npc.holds, "очков владения бойцу не выдают"

    # Щит рядом с двуручным не встаёт — но это правило рук, а не
    # владения: оно одно на всех, и бойца оно тоже держит
    shield = (await db.add_gear(owner.user_id, "chief_shield")).id
    owner = await db.get_player(owner.user_id)
    with pytest.raises(SquadError):
        await wear(db, owner, npc.user_id, shield, Slot.OFFHAND)


async def test_the_second_hand_of_a_fighter_takes_a_weapon_and_a_shield(db):
    """Вторая рука бойца берёт и второе оружие, и щит.

    Экран бойца сперва надевал всё в основную руку: кнопка была одна и
    слота не передавала, а `equip` без слота берёт слот вещи по
    умолчанию. Вторая рука была недостижима вовсе — при том, что очков
    хвата с бойца не спрашивают, и взять он может что угодно.

    Порядок рук при этом остаётся общим правилом, а не поблажкой:
    второе оружие живёт при первом, и в пустую основную руку его не
    кладут ни бойцу, ни человеку.
    """
    from bot.game.equipment import Slot
    from bot.squad_service import wear

    owner, npc = await a_fighter(db)
    # Бита берётся в любую руку и просит выносливость — её у бойца
    # хватает; нож попросил бы проворство, которое воину идёт медленно
    first = (await db.add_gear(owner.user_id, "bat")).id
    second = (await db.add_gear(owner.user_id, "bat")).id
    shield = (await db.add_gear(owner.user_id, "chief_shield")).id
    owner = await db.get_player(owner.user_id)

    # В пустую основную руку второе оружие не кладут — это правило рук
    with pytest.raises(SquadError) as refused:
        await wear(db, owner, npc.user_id, first, Slot.OFFHAND)
    assert "основная рука пуста" in str(refused.value)
    owner = await db.get_player(owner.user_id)
    assert len(owner.backpack) == 3, "неудачная попытка вещь у хозяина не отняла"

    # Основная, потом вторая — и обе руки заняты ножами
    await wear(db, owner, npc.user_id, first, Slot.WEAPON)
    owner = await db.get_player(owner.user_id)
    await wear(db, owner, npc.user_id, second, Slot.OFFHAND)
    npc = await db.get_player(npc.user_id)
    assert npc.gear_in_slot(Slot.WEAPON).id == first
    assert npc.gear_in_slot(Slot.OFFHAND).id == second
    # Очков хвата «Второе оружие» у бойца нет и не бывает
    assert not npc.holds

    # Щит той же второй рукой — он её и просит
    owner = await db.get_player(owner.user_id)
    await wear(db, owner, npc.user_id, shield, Slot.OFFHAND)
    npc = await db.get_player(npc.user_id)
    assert npc.gear_in_slot(Slot.OFFHAND).id == shield
    assert npc.gear_in_slot(Slot.WEAPON).id == first, "основную руку щит не тронул"


async def test_the_fighters_window_shows_his_three_ring_cells(db):
    """Кольцо бойцу кладут в клетку, а не «в руку».

    У кольца мест три, и они равноправны: в какое класть — решает
    хозяин, а решить он может, только видя, что в них уже стоит.
    Поэтому клетки едут на экран вместе с вещами. Пока их не было,
    экран бойца делал кнопок по числу мест вещи и звал их руками:
    кольцо предлагалось надеть «во вторую руку».
    """
    from bot.game.equipment import RING_SLOTS, Slot
    from bot.squad_service import wear
    from bot.webapp.squad import build_gear

    owner, npc = await a_fighter(db)
    ring = (await db.add_gear(owner.user_id, "ring_strength")).id
    owner = await db.get_player(owner.user_id)
    await wear(db, owner, npc.user_id, ring, Slot.RING_MIDDLE)
    owner = await db.get_player(owner.user_id)

    gear = await build_gear(db, owner, npc.user_id)
    assert [one["slot"] for one in gear["rings"]] == [
        one.value for one in RING_SLOTS
    ], "клетки в том же порядке, что на кукле"
    assert all(one["shape"] == "ring" for one in gear["rings"])
    busy = [one for one in gear["rings"] if one["item"]]
    assert len(busy) == 1, "занята ровно та клетка, в которую клали"
    assert busy[0]["slot"] == Slot.RING_MIDDLE.value
    assert busy[0]["item"]["title"] == "Кольцо силы"


async def test_a_fighter_still_needs_the_level_and_the_stats(db):
    """Уровень и статы с бойца спрашивают — он не всемогущий.

    Без этого отряд первого уровня выходил бы в вещах десятой ступени,
    и сила хозяина считалась бы деньгами, а не ростом.
    """
    from bot.game.equipment import CATALOGUE
    from bot.squad_service import wear

    owner, npc = await a_fighter(db, level=2)
    heavy = CATALOGUE["pipe_wrench"]
    assert heavy.level_required == 10
    assert not npc.can_equip(heavy), "вторым уровнем десятая ступень не по плечу"

    mine = (await db.add_gear(owner.user_id, "pipe_wrench")).id
    owner = await db.get_player(owner.user_id)
    with pytest.raises(SquadError) as refused:
        await wear(db, owner, npc.user_id, mine)
    assert "не по плечу" in str(refused.value)


async def test_another_owners_fighter_is_off_limits(db):
    """В чужой отряд вещи не выдают и из него не забирают."""
    from bot.squad_service import hand_over, take_back

    owner, npc = await a_fighter(db)
    stranger = await enlist(db, a_player(user_id=777, credits=5_000))
    mine = (await db.add_gear(stranger.user_id, "bat")).id
    stranger = await db.get_player(stranger.user_id)

    with pytest.raises(SquadError):
        await hand_over(db, stranger, npc.user_id, mine)
    with pytest.raises(SquadError):
        await take_back(db, stranger, npc.user_id, mine)


# ---------- больница и увольнение ----------


async def test_a_beaten_fighter_waits_in_hospital_until_he_is_taken(db):
    """Вынесли с точки — лежит; забрали — на ногах и здоров."""
    player = await enlist(db)
    shop = await showcase(db, player, WEEK, random.Random(1))
    npc = await hire(db, player, shop["cards"][0]["slot"], WEEK)
    await db.set_squad_spot(npc.user_id, "casino")

    await to_hospital(db, npc.user_id, WEEK + 100)
    row = await db.squad_row(npc.user_id)
    assert row["hospital_at"] == WEEK + 100
    assert row["spot"] == "", "лежачий точку не держит"

    npc.set_hp(1)
    await db.save_player(npc)
    healed = await discharge(db, player, npc.user_id)
    assert (await db.squad_row(npc.user_id))["hospital_at"] == 0
    assert healed.hp == healed.max_hp
    with pytest.raises(SquadError):
        await discharge(db, player, npc.user_id)


async def test_the_hour_zero_lays_a_fighter_down_and_not_up(db):
    """Нулём в строке записана выписка, и часом он быть не может.

    `to_hospital(..., 0)` просилось прочитать ноль как время и тем
    самым выписать бойца вместо того, чтобы уложить. Пустой час тут
    значит «сейчас».
    """
    player = await enlist(db)
    shop = await showcase(db, player, WEEK, random.Random(1))
    npc = await hire(db, player, shop["cards"][0]["slot"], WEEK)

    await to_hospital(db, npc.user_id, 0)
    assert (await db.squad_row(npc.user_id))["hospital_at"] > 0


async def test_dismissal_hands_the_gear_back_and_takes_the_man_away(db):
    """Вещи хозяину, боец из города, место в отряде свободно."""
    player = await enlist(db)
    shop = await showcase(db, player, WEEK, random.Random(1))
    npc = await hire(db, player, shop["cards"][0]["slot"], WEEK)
    await db.add_gear(npc.user_id, "knuckles")

    await dismiss(db, player, npc.user_id)
    assert await db.squad_of(player.user_id) == []
    assert await db.get_player(npc.user_id) is None
    mine = [one.item.code for one in await db.list_gear(player.user_id)]
    assert mine == ["knuckles"], "за экипировку платил хозяин"


async def test_another_mans_fighter_is_not_yours_to_dismiss(db):
    """Чужого бойца не уволить и из больницы не забрать."""
    owner = await enlist(db)
    stranger = await enlist(db, a_player(user_id=43))
    shop = await showcase(db, owner, WEEK, random.Random(1))
    npc = await hire(db, owner, shop["cards"][0]["slot"], WEEK)

    with pytest.raises(SquadError):
        await dismiss(db, stranger, npc.user_id)
    with pytest.raises(SquadError):
        await discharge(db, stranger, npc.user_id)
    assert len(await db.squad_of(owner.user_id)) == 1


async def test_a_fighter_is_never_counted_as_a_live_clan_member(db):
    """Боец отряда не считается человеком в семье.

    Это не правило, которое мы написали, а то, как устроен город:
    в клан вступают записью в `clan_members`, а бойца туда никто не
    вписывает. Проверяем именно это — что найм не раздувает семью и не
    съедает её мест.
    """
    player = await enlist(db)
    shop = await showcase(db, player, WEEK, random.Random(1))
    npc = await hire(db, player, shop["cards"][0]["slot"], WEEK)

    rows = await db.conn.execute_fetchall(
        "SELECT COUNT(*) FROM clan_members WHERE user_id = ?", (npc.user_id,)
    )
    assert rows[0][0] == 0
    # И в списках города его тоже нет: там считают людей
    assert await db.count_players() == 1


def test_the_week_of_the_showcase_is_the_city_week():
    """Витрина обновляется тем же понедельником, что и жалованье."""
    assert week_of(WEEK) == week_of(WEEK + 3_600)
    assert week_of(WEEK) != week_of(WEEK + 8 * 24 * 3_600)


# ---------- кого берут с собой ----------
#
# В групповой бой клуба и в рейд за хозяином идёт один боец, и выбирает
# его хозяин. Занятого не берут: спор двух режимов за одного бойца
# решается здесь, до боя, а не в середине волны.


async def two_fighters(db, player: Player) -> list[Player]:
    """Двое в отряде: на них и проверяют, что идёт только один."""
    shop = await showcase(db, player, WEEK, random.Random(1))
    first = await hire(db, player, shop["cards"][0]["slot"], WEEK)
    second = await hire(db, player, shop["cards"][1]["slot"], WEEK)
    return [first, second]


async def test_the_owner_picks_who_goes_with_him(db):
    """Взятый боец — тот, кого выбрали: до выбора хозяин идёт один."""
    player = await enlist(db)
    first, _ = await two_fighters(db, player)

    assert await companions(db, player.user_id) == []
    await take_along(db, player, first.user_id)
    mine = await companions(db, player.user_id)
    assert [npc.user_id for _, npc in mine] == [first.user_id]


async def test_the_whole_squad_can_go_at_once(db):
    """Взять можно и одного, и весь отряд: выбор у каждого свой.

    Прежде второй выбор снимал первого — за хозяином шёл один боец.
    Теперь идут все взятые, и снимает их только сам хозяин.
    """
    player = await enlist(db)
    first, second = await two_fighters(db, player)

    await take_along(db, player, first.user_id)
    await take_along(db, player, second.user_id)

    mine = await companions(db, player.user_id)
    assert sorted(npc.user_id for _, npc in mine) == sorted(
        [first.user_id, second.user_id]
    )
    rows = {row["npc_id"]: row["in_party"] for row in await db.squad_of(player.user_id)}
    assert rows[first.user_id] == 1 and rows[second.user_id] == 1


async def test_a_fighter_left_behind_stays_home(db):
    """Оставленный дома в бой не идёт, а остальные идут."""
    player = await enlist(db)
    first, second = await two_fighters(db, player)

    await take_along(db, player, first.user_id)
    await take_along(db, player, second.user_id)
    await leave_behind(db, player, first.user_id)

    mine = await companions(db, player.user_id)
    assert [npc.user_id for _, npc in mine] == [second.user_id]


async def test_a_busy_fighter_is_not_taken_along(db):
    """На точке и в больнице бойца не берут: он занят."""
    player = await enlist(db)
    first, second = await two_fighters(db, player)
    await db.set_squad_spot(first.user_id, "bar")
    await to_hospital(db, second.user_id, WEEK)

    with pytest.raises(SquadError):
        await take_along(db, player, first.user_id)
    with pytest.raises(SquadError):
        await take_along(db, player, second.user_id)


async def test_a_fighter_sent_to_a_spot_stops_going_to_fights(db):
    """Поставленный на точку перестаёт быть спутником, а не спорит с ней."""
    player = await enlist(db)
    first, _ = await two_fighters(db, player)
    await take_along(db, player, first.user_id)

    await db.set_squad_spot(first.user_id, "bar")
    assert await companions(db, player.user_id) == []

    # Снятый с точки снова идёт в бой: выбор хозяина никуда не делся
    await db.set_squad_spot(first.user_id, "")
    mine = await companions(db, player.user_id)
    assert [npc.user_id for _, npc in mine] == [first.user_id]


async def test_a_beaten_fighter_is_left_at_home(db):
    """Битого в бой не берут: он лёг бы в первом размене."""
    player = await enlist(db)
    first, _ = await two_fighters(db, player)
    await take_along(db, player, first.user_id)

    # Час побоев — тот же, с которого смотрим: иначе здоровье успеет
    # затянуться само, и проверять будет нечего
    first.set_hp(1, WEEK)
    await db.save_player(first)
    assert not first.can_fight(WEEK)
    assert await companions(db, player.user_id, WEEK) == []


async def test_another_mans_fighter_cannot_be_taken_along(db):
    """Чужого бойца с собой не возьмёшь."""
    owner = await enlist(db)
    stranger = await enlist(db, a_player(user_id=43))
    first, _ = await two_fighters(db, owner)

    with pytest.raises(SquadError):
        await take_along(db, stranger, first.user_id)
    with pytest.raises(SquadError):
        await leave_behind(db, stranger, first.user_id)


# ---------- отряд через http ----------


async def test_the_squad_window_takes_a_fighter_along(db):
    """Выбор спутника доходит до службы и виден в строке отряда."""
    from aiohttp.test_utils import TestClient, TestServer

    from bot.config import Config
    from bot.webapp.server import create_app
    from tests.test_inventory import FakeBot
    from tests.test_webapp import TOKEN, make_init_data

    player = await enlist(db)
    first, _ = await two_fighters(db, player)
    app = create_app(FakeBot(), db, Config(bot_token=TOKEN))
    headers = {"X-Telegram-Init-Data": make_init_data(player.user_id)}
    async with TestClient(TestServer(app)) as client:
        body = await (await client.get("/api/squad", headers=headers)).json()
        assert all(not row["in_party"] for row in body["rows"])

        answer = await client.post(
            "/api/squad",
            json={"action": "take_along", "npc": first.user_id},
            headers=headers,
        )
        assert answer.status == 200
        body = await answer.json()
        assert "идёт с тобой" in body["said"]
        taken = [row for row in body["rows"] if row["in_party"]]
        assert [row["id"] for row in taken] == [first.user_id]

        back = await client.post(
            "/api/squad",
            json={"action": "leave_behind", "npc": first.user_id},
            headers=headers,
        )
        body = await back.json()
        assert all(not row["in_party"] for row in body["rows"])


async def test_the_fighter_gear_window_dresses_him_through_http(db):
    """Экран вещей бойца: выдать, надеть, снять, забрать — и всё по бойцу.

    Требования во всех трёх полках считаются по бойцу, а не по
    хозяину: хозяину важно одно — наденет ли это он. Своя мерка
    означала бы вещь, зелёную в его рюкзаке и не надевающуюся на
    бойце, и узнать об этом можно было бы только нажатием.
    """
    from aiohttp.test_utils import TestClient, TestServer

    from bot.config import Config
    from bot.webapp.server import create_app
    from tests.test_inventory import FakeBot
    from tests.test_webapp import TOKEN, make_init_data

    owner, npc = await a_fighter(db)
    mine = (await db.add_gear(owner.user_id, "bat")).id
    app = create_app(FakeBot(), db, Config(bot_token=TOKEN))
    headers = {"X-Telegram-Init-Data": make_init_data(owner.user_id)}
    async with TestClient(TestServer(app)) as client:

        async def squad(payload):
            answer = await client.post("/api/squad", json=payload, headers=headers)
            assert answer.status == 200, await answer.text()
            return (await answer.json())["gear"]

        gear = await squad({"action": "gear", "npc": npc.user_id})
        assert gear["name"] == npc.nickname and gear["npc"] == npc.user_id
        assert not gear["worn"] and not gear["bag"]
        assert [one["id"] for one in gear["mine"]] == [mine]
        # Требование биты — выносливость, и считается оно по бойцу
        assert gear["mine"][0]["can_equip"] is True

        gear = await squad(
            {"action": "wear", "npc": npc.user_id, "item_id": mine}
        )
        assert [one["id"] for one in gear["worn"]] == [mine]
        assert not gear["mine"], "вещь ушла из рюкзака хозяина"

        gear = await squad(
            {"action": "strip", "npc": npc.user_id, "slot": "weapon"}
        )
        assert not gear["worn"] and [one["id"] for one in gear["bag"]] == [mine]

        gear = await squad(
            {"action": "take_back", "npc": npc.user_id, "item_id": mine}
        )
        assert not gear["bag"] and [one["id"] for one in gear["mine"]] == [mine]

        # Чужой боец не отдаёт своих вещей никому
        other = await enlist(db, a_player(user_id=99, credits=100))
        alien = {"X-Telegram-Init-Data": make_init_data(other.user_id)}
        answer = await client.post(
            "/api/squad",
            json={"action": "gear", "npc": npc.user_id},
            headers=alien,
        )
        assert answer.status == 404


# ---------- плата бойцу за бой ----------


def test_a_fighter_is_paid_by_his_level_and_his_damage():
    """Больше набил — больше получил, но ниже ставки плата не падает."""
    from bot.game.squad import fight_exp

    quiet = fight_exp(0, 5, 5, 600, 3)
    busy = fight_exp(400, 5, 5, 600, 3)
    assert busy > quiet, "урон должен платить"
    # Ставка — от уровня: пятый зарабатывает больше второго
    assert fight_exp(0, 5, 5, 600, 3) > fight_exp(0, 2, 2, 600, 3)
    # И старший соперник поднимает ставку, как у людей
    assert fight_exp(0, 5, 9, 600, 3) > quiet
    # Ничего не набил — всё равно платят: вышел и выиграл
    assert quiet > 0


# ---------- лицо, рейтинг и счёт боёв ----------


async def test_the_card_shows_the_face_he_was_hired_with(db):
    """В карточке бойца то лицо, которое стояло на витрине при найме.

    Образа у бойца нет, и `build_card` без подсказки берёт картинку
    класса — купленный боец оказывался в карточке другим человеком.
    """
    from bot.game.art import recruit_face
    from bot.webapp.squad import build_fighter

    player = await enlist(db)
    shop = await showcase(db, player, WEEK, random.Random(1))
    npc = await hire(db, player, shop["cards"][0]["slot"], WEEK)
    row = await db.squad_row(npc.user_id)
    face = recruit_face(row["face"])

    card = await build_fighter(db, player, npc.user_id, "token", WEEK)
    assert card["face"] == face
    assert card["avatar"]["url"] == face
    assert card["avatar"]["photo"] is False
    # Классовый образ в рамку больше не попадает
    assert not card["avatar"]["look"]


async def test_a_fighter_has_no_rating_at_all(db):
    """У бойца нет рейтинга: ELO — лестница живых игроков.

    Ноль в базе и пусто в карточке. Прежде он заводился со стартовой
    тысячей, и карточка показывала место, которого у него нет.
    """
    from bot.webapp.squad import build_fighter

    player = await enlist(db)
    shop = await showcase(db, player, WEEK, random.Random(1))
    npc = await hire(db, player, shop["cards"][0]["slot"], WEEK)

    assert (await db.get_player(npc.user_id)).rating == 0
    card = await build_fighter(db, player, npc.user_id, "token", WEEK)
    assert card["record"]["rating"] is None
    # А у человека рейтинг на месте
    mine = build_card(player, "token", viewer_id=player.user_id)
    assert mine["record"]["rating"] == player.rating


async def test_the_trainer_has_no_rating_either(db):
    """И у Тренера его нет: он не игрок и в лестнице не стоит."""
    from bot.trainer_service import ensure_trainer
    from bot.webapp.card import build_card as card_of

    trainer = await ensure_trainer(db)
    assert trainer.rating == 0
    assert card_of(trainer, "token", viewer_id=trainer.user_id)["record"][
        "rating"
    ] is None


async def test_the_old_npc_rating_is_cleared_on_boot(db):
    """Старым городским рейтинг снимают при обновлении базы.

    Заводились они с тысячей, и в живой базе она у них осталась:
    новый ноль сам по себе прошлое не исправит.
    """
    player = await enlist(db)
    shop = await showcase(db, player, WEEK, random.Random(1))
    npc = await hire(db, player, shop["cards"][0]["slot"], WEEK)
    stale = await db.get_player(npc.user_id)
    stale.rating = 1_000
    await db.save_player(stale)

    await db._clear_npc_rating()

    assert (await db.get_player(npc.user_id)).rating == 0
    # Живого игрока это не трогает
    assert (await db.get_player(player.user_id)).rating == player.rating


# ---------- приём пятизвёздочного ----------
#
# Звёздность до сих пор была только скоростью роста: 5⭐ отличался от
# 1⭐ бонусными очками характеристик — числом в карточке и больше
# ничем. Приём делает эту разницу видимой в бою.


async def a_star_fighter(db, stars: int = 5, level: int = 3):
    """Боец этой звёздности и этого уровня в отряде игрока."""
    owner, npc = await a_fighter(db, level=max(level, 1))
    await db.conn.execute(
        "UPDATE squad SET stars = ? WHERE npc_id = ?", (stars, npc.user_id)
    )
    await db.conn.commit()
    npc.level = level
    npc.loadout.slots.clear()
    await db.save_player(npc)
    return owner, await db.get_player(npc.user_id)


def test_the_five_star_fighter_learns_the_trick_of_his_class():
    """На третьем уровне пятёрка берёт классовый приём своей ступени.

    Ровно то, что взял бы на этом уровне человек его класса: третья
    ступень, первый в развилке. Выбора у бойца нет, как нет его и в
    характеристиках — иначе один и тот же боец у двух игроков вышел бы
    разным, и объяснить это было бы нечем.
    """
    from bot.content.abilities import CHOICES
    from bot.game.squad import ABILITY_LEVEL, squad_ability

    for code in ("warrior", "rogue", "assassin", "tank"):
        got = squad_ability(code, 5, ABILITY_LEVEL)
        assert got == CHOICES[code][ABILITY_LEVEL][0], code
    # Названия — чтобы правило читалось глазами, а не только кодами
    assert squad_ability("warrior", 5, 3) == "power_hit"
    assert squad_ability("tank", 5, 3) == "will_to_win"


def test_the_trick_is_the_privilege_of_the_fifth_star():
    """Четвёрка не получает ничего, и второй уровень тоже.

    Приём — привилегия пятёрки, и в ней вся разница: будь он у всех,
    звёзды снова читались бы одними бонусными очками.
    """
    from bot.game.squad import squad_ability

    for stars in (1, 2, 3, 4):
        assert squad_ability("warrior", stars, 10) == "", stars
    for level in (1, 2):
        assert squad_ability("warrior", 5, level) == "", level
    # А дальше третьего уровня приём остаётся: он не отбирается
    assert squad_ability("warrior", 5, 9) == "power_hit"


async def test_a_level_up_hands_the_trick_over(db):
    """Повышение до третьего уровня выдаёт приём само.

    Считается он по тем же трём числам, что и характеристики, и
    выдаётся там же, где они пересчитываются.
    """
    owner, npc = await a_star_fighter(db, stars=5, level=2)
    assert not npc.loadout.slots, "на втором уровне приёма нет"

    row = await db.squad_row(npc.user_id)
    npc.level = 3
    restat(npc, int(row["stars"]))

    # Класс бойца берётся с витрины и каждый раз свой: сверяемся с
    # правилом, а не с одним выписанным кодом
    want = squad_ability(npc.class_code, 5, 3)
    assert want, npc.class_code
    assert npc.loadout.slots == {want: 3}


async def test_the_squad_teaches_those_who_grew_up_before_the_rule(db):
    """Доросшего раньше правила доучивает первый, кто заглянул в отряд.

    Приём выдаёт повышение, но бойцы в отрядах доросли до третьего
    уровня до того, как правило появилось: ждать от них нового
    повышения значило бы не выдать приём вовсе — у хозяйского потолка
    боец может стоять месяцами.
    """
    owner, npc = await a_star_fighter(db, stars=5, level=6)
    assert not npc.loadout.slots, "правила ещё не было"

    want = squad_ability(npc.class_code, 5, npc.level)
    rows = await fighters(db, owner.user_id)
    assert rows[0][1].loadout.slots == {want: 3}
    # И это записано, а не только показано: в бой боец идёт со своим
    saved = await db.get_player(npc.user_id)
    assert saved.loadout.slots == {want: 3}


async def test_the_fighter_goes_to_the_fight_with_his_trick(db):
    """Взятый в бой боец выходит с приёмом в слоте.

    Сам бой читает слоты из карточки (`Fighter.from_player`), и если
    приём не доехал до карточки — в бою его нет вовсе.
    """
    from bot.game.combat import Fighter

    owner, npc = await a_star_fighter(db, stars=5, level=4)
    await take_along(db, owner, npc.user_id)

    party = await companions(db, owner.user_id, WEEK)
    assert [one[1].user_id for one in party] == [npc.user_id]
    fighter = Fighter.from_player(party[0][1])
    assert squad_ability(npc.class_code, 5, npc.level) in fighter.loadout


async def test_the_four_star_fighter_goes_to_the_fight_without_a_trick(db):
    """Четвёрке приёма не выдают ни на каком уровне."""
    owner, npc = await a_star_fighter(db, stars=4, level=9)
    await take_along(db, owner, npc.user_id)

    party = await companions(db, owner.user_id, WEEK)
    assert not party[0][1].loadout.slots


async def test_the_trick_survives_the_level_up_that_gave_it(db):
    """Выданный повышением приём записан, а не остался в памяти.

    Приёмы лежат своей таблицей, и карточкой бойца не сохраняются:
    забудь их записать — в бой он выйдет без приёма, и понять почему
    будет нечем.
    """
    owner, npc = await a_star_fighter(db, stars=5, level=2)
    row = await db.squad_row(npc.user_id)
    owner = await db.get_player(owner.user_id)

    levels = await add_exp(db, npc, int(row["stars"]), owner, 100_000)

    assert levels >= 1, "опыта хватило на уровень"
    want = squad_ability(npc.class_code, 5, npc.level)
    saved = await db.get_player(npc.user_id)
    assert saved.loadout.slots == {want: 3}
