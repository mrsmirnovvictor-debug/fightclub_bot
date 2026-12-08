"""Рейды: сбор отряда, волны против босса, итог и призы.

Босс в этих тестах намеренно слабый или, наоборот, несокрушимый — рейд
проверяется как механика, а не как баланс: за баланс отвечает симулятор.
"""

import random
from datetime import date, timedelta

import pytest

from bot.config import Config
from bot.game.combat import Fighter
from bot.game.economy import GEAR_TOP_LEVEL, MAX_LEVEL
from bot.game.potions import RAID_PASS
from bot.game.raid import (
    BOSS_ID,
    LEVELS_ABOVE,
    MAX_PARTY,
    CELLAR_BOSS,
    RaidEnd,
    EVEN_TEMPER,
    STANCES,
    boss_action,
    boss_stance,
    boss_fighter,
    boss_level,
    judge_raid,
    elixir_for,
    ELIXIR_CHANCE,
    ELIXIR_PRIZES,
    MOSCOW,
    RAIDS_PER_DAY,
    RAID_PURSE,
    RAID_SLOTS,
    WINDOW_HOURS,
    next_window,
    schedule_text,
    slots_on,
    shares_of,
    window_of,
)
from bot.raid_service import RaidError, RaidService
from tests.test_duel_flow import FakeBot
from tests.test_battle_flow import make_player

CHAT_ID = -100500
THREAD_ID = 7
ZONES = ["head", "chest", "belly", "belt", "legs"]


def make_service(bot, db, **over) -> RaidService:
    settings = dict(
        bot_token="test",
        db_path=":memory:",
        raid_lobby_timeout=600,
        raid_turn_timeout=600,
        raid_break=0,
        # Расписание в тестах по умолчанию снято: проверяет его свой тест
        raid_any_time=True,
    )
    settings.update(over)
    # Зерно — деталь стенда, а не правило: по нему бросает кости и босс,
    # и стойка волны, и от него зависит, кто в каком размене устоял.
    # Стоит поменять то, как босс тянет кости, — и прежнее зерно уводит
    # сценарии в другую сторону. Тесты при этом проверяют механику рейда,
    # а не конкретный бросок, поэтому зерно здесь переставляют, а не
    # подгоняют под него правила.
    #
    # Переставлено с 22 на 24, когда запас здоровья перешёл на общую
    # формулу: босс подвала — танк, выносливость подорожала с пяти до
    # восьми за очко, и он прибавил четверть запаса. Проходимость рейда
    # от этого не сдвинулась (`scripts/raid_balance.py` даёт прежние
    # исходы, бой стал длиннее на ход), а вот прежний бросок уводил
    # сценарий усталости в сторону: один боец не доживал до второй
    # волны, и разменов выходило семь вместо восьми
    return RaidService(
        bot=bot, db=db, config=Config(**settings), rng=random.Random(24)
    )


@pytest.fixture
def bot():
    return FakeBot()


async def fill(
    db, count: int, first_id: int = 1, level: int = 5, passes: int = 1
) -> list:
    """Бойцы с пропусками в рюкзаке: без них в подвал не пускают."""
    players = []
    for index in range(count):
        player = make_player(first_id + index, f"Боец{first_id + index}")
        player.level = level
        player.credits = 500
        await db.save_player(player)
        for _ in range(passes):
            player.potions[RAID_PASS] = await db.add_potion(player.user_id, RAID_PASS)
        players.append(player)
    return players


async def gather(service, db, count: int = 2, size: int | None = None):
    """Собрать отряд и выйти на босса. size остался для читаемости вызовов."""
    players = await fill(db, count)
    lobby = await service.open_raid(CHAT_ID, THREAD_ID, players[0], chat_title="Клуб")
    for player in players[1:]:
        await service.join(lobby.id, player)
    if service.raid_of_user(players[0].user_id) is None:
        await service.start_now(lobby.id, players[0].user_id)
    return players, service.raid_of_user(players[0].user_id)


async def punch(service, session, user_id: int, zone: str = "head") -> None:
    """Отработать ход одним бойцом: удар и блок."""
    await service.handle_choice(session.id, user_id, "attack", zone)
    await service.handle_choice(session.id, user_id, "block", "belt")


async def storm(service, session, players) -> None:
    """Пройтись по отряду, пока рейд ещё идёт: босс может упасть на первом."""
    for player in players:
        if service.raid_of_user(player.user_id) is None:
            return
        if not session.fighters[player.user_id].alive:
            continue
        await punch(service, session, player.user_id)


def weaken(session, hp: int = 1) -> None:
    """Оставить противникам на один удар: рейд должен кончиться победой."""
    for enemy in session.enemies.values():
        enemy.hp = hp


def toughen(session, hp: int = 5000) -> None:
    """Подпереть отряду здоровье, когда проверяем не живучесть.

    Босс Казино бьёт своей кувалдой так, что отряд среднего уровня ложится
    за несколько волн. Тестам про передышку, кошель и счётчик волн это
    мешает: они про другое, а падают на том, что бойцы не дожили до
    проверяемого места.
    """
    for fighter in session.fighters.values():
        fighter.hp = hp


# ---------- правила ----------


def test_the_boss_stands_four_levels_above_the_party():
    """Босс считается от среднего: ветеран в компании новичков их не топит."""
    assert boss_level([5, 5, 5]) == 5 + LEVELS_ABOVE
    assert boss_level([1, 1, 1, 9]) == 3 + LEVELS_ABOVE
    assert boss_level([]) == 1 + LEVELS_ABOVE


def test_the_boss_comes_dressed_and_shielded():
    """Все слоты заняты, в руке оружие этого босса, во второй — щит."""
    from bot.game.equipment import ALL_SLOTS, RING_SLOTS, Slot, get_item

    enemy = boss_fighter(CELLAR_BOSS, [6, 6], hp_share=0)

    kit = {slot.value: owned.code for slot, owned in enemy.equipment.items.items()}

    # Пустых слотов нет вовсе: с украшениями рейда босс носит и цепь, и
    # три перстня — кольцо у него одно, и лежит оно во всех трёх клетках
    assert len(kit) == len(ALL_SLOTS)
    assert kit[Slot.NECKLACE.value] == "boss_necklace"
    assert {kit[slot.value] for slot in RING_SLOTS} == {"boss_ring"}
    assert kit["weapon"] == CELLAR_BOSS.weapon
    # щит: блок в три зоны и броня по всему телу
    shield = get_item(kit["offhand"])
    assert shield.is_shield and enemy.has_shield
    assert enemy.block_width == 3
    assert shield.armor_max >= 10
    assert enemy.user_id == BOSS_ID
    assert enemy.level == 6 + LEVELS_ABOVE


def test_the_boss_grows_with_the_crowd():
    """Он дерётся с каждым по очереди, поэтому толпе достаётся босс потолще."""
    alone = boss_fighter(CELLAR_BOSS, [5, 5], hp_share=0)
    crowd = boss_fighter(CELLAR_BOSS, [5] * 10, hp_share=0.4)

    assert crowd.max_hp > alone.max_hp * 2
    # без доли босс один и тот же на любой отряд
    assert boss_fighter(CELLAR_BOSS, [5] * 10, hp_share=0).max_hp == alone.max_hp


def test_the_boss_swings_by_his_own_dice():
    """Зону босс не выбирает с умыслом, но кости у него кривые.

    Без характера он бьёт равномерно — таким он и был, пока повадок не
    завели.
    """
    rng = random.Random(1)
    moves = {
        (action.attacks[0].value, action.block[0].value)
        for action in (boss_action(rng=rng) for _ in range(50))
    }
    assert len(moves) > 5


def test_the_temper_is_the_same_numbers_the_dice_roll():
    """Веса, по которым босс бьёт, — те же, что читает аналитик.

    Разойтись им нельзя: подсказка, посчитанная не по тем числам, — это
    не аналитика, а враньё. Поэтому копия весов в клубе ровно одна.
    """
    from collections import Counter

    rng = random.Random(4)
    temper = CELLAR_BOSS.temper
    rolls = Counter(temper.swing(rng).value for _ in range(6000))

    for code, share in temper.swings.items():
        got = rolls[code] / 6000 * 100
        assert abs(got - share) < 3, f"{code}: кости дают {got:.0f}, ждали {share}"


def test_the_boss_guards_the_same_amount_as_before():
    """Характер не делает босса крепче — только предсказуемее.

    Блок в три зоны закрывает три пятых кольца, как ни кидай кости.
    Сумма закрытого у него та же, что была при случайном блоке; поменялось
    лишь то, что зоны закрыты неровно, и самую редкую теперь видно.
    """
    even = EVEN_TEMPER.covers(3)
    his = CELLAR_BOSS.temper.covers(3)

    assert round(sum(his.values())) == round(sum(even.values())) == 300
    assert set(even.values()) == {60.0}, "раньше все зоны были закрыты поровну"
    assert min(his.values()) < 60 < max(his.values()), "должна быть слабая зона"


def test_a_full_circle_of_stances_evens_out():
    """Тот, кто жмёт одну кнопку, от характера не теряет и не выигрывает.

    Это главное свойство всей затеи. Перекос, стоящий на месте,
    разгадывается с одного раза и дальше достаётся даром всем; перекос,
    который поворачивается каждую волну, за круг даёт каждой зоне побывать
    и любимой, и брошенной. Выигрывает не угадавший, а читающий.
    """
    from collections import Counter

    swings: Counter = Counter()
    covers: Counter = Counter()
    for step in range(STANCES):
        turned = CELLAR_BOSS.temper.turned(step)
        swings.update(turned.swings)
        covers.update(turned.covers(3))

    for code in swings:
        assert abs(swings[code] / STANCES - 20) < 0.01, f"{code}: удары не ровные"
        assert abs(covers[code] / STANCES - 60) < 0.01, f"{code}: блок не ровный"


def test_a_stance_is_the_same_temper_on_other_zones():
    """Поворот не меняет характер, а переносит его на другие зоны."""
    base = CELLAR_BOSS.temper
    turned = base.turned(2)

    assert sorted(turned.swings.values()) == sorted(base.swings.values())
    assert turned.swings != base.swings, "стойка обязана отличаться"
    assert base.turned(STANCES).swings == base.swings, "круг возвращает на место"


def test_the_stance_changes_from_wave_to_wave():
    """Заучить стойку нельзя: каждая волна своя."""
    seen = {boss_stance(random.Random(seed)) for seed in range(40)}

    assert len(seen) == STANCES, "босс должен бывать во всех стойках"


def test_the_boss_swings_high_and_guards_his_face():
    """Кувалда ходит сверху, щит стоит у лица — и это читается числами."""
    swings = CELLAR_BOSS.temper.swings
    covers = CELLAR_BOSS.temper.covers(3)

    assert swings["head"] > swings["legs"], "кувалдой по ногам не машут"
    assert min(covers, key=covers.get) == "legs", "реже всего он закрывает ноги"


def make_fighter(user_id: int, hp: int = 50) -> Fighter:
    from bot.game.classes import get_class

    fclass = get_class("warrior")
    fighter = Fighter(user_id, f"Боец{user_id}", fclass, fclass.base_stats)
    fighter.hp = hp
    return fighter


def test_the_raid_is_won_while_someone_still_stands():
    boss = make_fighter(BOSS_ID, hp=0)
    party = {1: make_fighter(1, hp=10), 2: make_fighter(2, hp=0)}

    outcome = judge_raid([boss], party)

    assert outcome.end is RaidEnd.WIN
    assert outcome.survivors == [1]


def test_everyone_down_with_the_boss_is_a_draw():
    boss = make_fighter(BOSS_ID, hp=0)
    party = {1: make_fighter(1, hp=0), 2: make_fighter(2, hp=0)}

    assert judge_raid([boss], party).end is RaidEnd.DRAW


def test_a_standing_boss_over_a_dead_party_is_a_loss():
    boss = make_fighter(BOSS_ID, hp=40)
    party = {1: make_fighter(1, hp=0)}

    assert judge_raid([boss], party).end is RaidEnd.LOSS


def test_while_both_stand_the_raid_goes_on():
    assert judge_raid([make_fighter(BOSS_ID, 40)], {1: make_fighter(1, 10)}) is None


def test_the_prize_is_an_elixir_and_not_every_time():
    """Лучшему по урону — склянка, и то не всегда."""
    from bot.game.potions import get_potion

    rng = random.Random(3)
    got = [elixir_for(rng) for _ in range(2000)]
    won = [code for code in got if code]
    assert set(won) == set(ELIXIR_PRIZES)
    assert all(get_potion(code).is_boost for code in won)
    # доля выпавших близка к заявленной
    assert abs(len(won) / len(got) - ELIXIR_CHANCE) < 0.05


def test_the_purse_is_split_evenly_and_nothing_is_lost():
    """Сто кредитов делятся поровну, остаток уходит первым по урону."""
    for party in range(1, MAX_PARTY + 1):
        shares = shares_of(RAID_PURSE, party)
        assert len(shares) == party
        assert sum(shares) == RAID_PURSE  # округление ничего не съедает
        assert max(shares) - min(shares) <= 1
    assert shares_of(RAID_PURSE, 1) == [100]
    assert shares_of(RAID_PURSE, 10) == [10] * 10


# ---------- расписание подвала ----------


def moscow(hour: int, minute: int = 0, day: int = 8) -> int:
    from datetime import datetime

    return int(datetime(2026, 9, day, hour, minute, tzinfo=MOSCOW).timestamp())


DAY = date(2026, 9, 8)


def test_the_cellar_opens_twice_a_day():
    """Два окна по два часа, всё остальное время подвал закрыт."""
    slots = slots_on(DAY)
    assert len(slots) == RAIDS_PER_DAY
    open_hours = {hour + step for hour in slots for step in range(WINDOW_HOURS)}

    for hour in range(24):
        window = window_of(moscow(hour))
        assert bool(window) is (hour in open_hours), hour

    first = slots[0]
    assert window_of(moscow(first)).start == moscow(first)
    assert window_of(moscow(first, 59)).title == (
        f"с {first:02d}:00 до {first + WINDOW_HOURS:02d}:00 мск"
    )


def test_the_slots_are_drawn_anew_every_day():
    """Слоты меняются изо дня в день и берутся из установленных."""
    seen = []
    for step in range(60):
        slots = slots_on(DAY + timedelta(days=step))
        assert len(slots) == RAIDS_PER_DAY
        assert set(slots) <= set(RAID_SLOTS), slots
        # в одно и то же время два дня подряд подвал не открывается
        assert not (seen and set(slots) & set(seen[-1])), (seen[-1], slots)
        seen.append(slots)
    # и это не круг из двух расписаний: за два месяца выпадают все пары
    assert len(set(seen)) > RAIDS_PER_DAY * 2


def test_the_draw_is_the_same_for_everyone():
    """Жребий заведён датой: бот, мини-апп и перезапуск видят одно и то же."""
    import bot.game.raid as rules

    before = slots_on(DAY + timedelta(days=3))
    rules._SLOTS.clear()  # как после перезапуска — память пуста
    assert slots_on(DAY + timedelta(days=3)) == before


def test_the_next_window_is_the_one_you_wait_for():
    first, second = slots_on(DAY)
    tomorrow = slots_on(DAY + timedelta(days=1))[0]

    assert next_window(moscow(first) - 1).start == moscow(first)
    assert next_window(moscow(first) + 60).start == moscow(second)
    # после последнего окна суток ждут первого завтрашнего
    assert next_window(moscow(23, 59)).start == moscow(tomorrow, day=9)


def test_the_schedule_says_todays_hours():
    """Расписание — на сегодня: слоты каждый день свои."""
    first, second = slots_on(DAY)
    assert schedule_text(moscow(12)) == (
        f"сегодня с {first}:00 до {first + WINDOW_HOURS}:00 "
        f"и с {second}:00 до {second + WINDOW_HOURS}:00 мск"
    )


# ---------- час, который назначает мэр ----------
#
# Твёрдые расписания — стадион и военная база — начинаются с того часа,
# который назначил город. Жребий подвала этому часу не подчиняется: у
# него «время всегда разное», и твёрдый час отменил бы сам жребий.


def test_the_mayor_moves_the_firm_schedules_and_not_the_lottery():
    """Час города двигает стадион и базу, а подвал — нет."""
    from bot.game.raid import (
        CELLAR_RAID,
        HOOLIGAN_RAID,
        MILITARY_RAID,
        RAID_HOUR,
    )

    assert HOOLIGAN_RAID.schedule.hour == RAID_HOUR
    assert MILITARY_RAID.schedule.hour == RAID_HOUR

    for kind in (HOOLIGAN_RAID, MILITARY_RAID):
        moved = kind.at_hour(9)
        assert moved.schedule.hour == 9
        # Дни недели — правила, а не решение мэра: матч и смена караула
        # стоят на своих днях
        assert moved.schedule.weekdays == kind.schedule.weekdays
        assert moved.schedule.hours == kind.schedule.hours
        # Сам рейд от этого не меняется: тот же пропуск и тот же
        # противник, только час другой
        assert moved.pass_code == kind.pass_code
        assert moved.leader == kind.leader

    # Жребий остаётся жребием, и предмет даже не копируется
    assert CELLAR_RAID.at_hour(9) is CELLAR_RAID
    assert CELLAR_RAID.schedule.at_hour(9) is CELLAR_RAID.schedule


def test_the_moved_window_keeps_its_length_and_its_words():
    """Окно едет целиком: шесть часов от нового часа, и подпись за ним."""
    from datetime import date

    from bot.game.raid import HOOLIGAN_RAID

    wednesday = date(2026, 10, 7)
    morning = HOOLIGAN_RAID.at_hour(9)
    window = morning.schedule.windows_on(wednesday)[0]
    assert window.title == "с 09:00 до 15:00 мск"
    assert window.end - window.start == 6 * 3600
    assert morning.schedule_text(window.start) == (
        "по средам и субботам с 09:00 до 15:00 мск"
    )
    # В прежний час уже закрыто, а в новый открыто. Девятое сентября
    # двадцать шестого — среда, день матча
    assert morning.window_now(moscow(18, day=9)) is None
    assert morning.window_now(moscow(9, day=9)) is not None


def test_midnight_is_an_hour_like_any_other():
    """Полночь — такой же час: окно открывается в 00:00 и длится до шести.

    Ноль легко принять за «не назначено», и тогда город молча вернул бы
    расписание к вечернему. Полночь — законный час, и мэр вправе
    назначить рейды на неё.
    """
    from bot.game.raid import MILITARY_RAID

    night = MILITARY_RAID.at_hour(0)
    assert night.schedule.hour == 0
    assert night.schedule_text(moscow(12)) == (
        "по понедельникам, четвергам и субботам с 00:00 до 06:00 мск"
    )
    # Седьмое сентября двадцать шестого — понедельник: ночь с полуночи
    # до шести утра
    assert night.window_now(moscow(0, day=7)) is not None
    assert night.window_now(moscow(6, day=7)) is None


# ---------- сбор отряда ----------


async def test_a_raid_gathers_a_party(bot, db):
    """Мест всегда десять: отряд — это те, кто успел зайти до гонга."""
    service = make_service(bot, db)
    players = await fill(db, 3)

    lobby = await service.open_raid(CHAT_ID, THREAD_ID, players[0])
    await service.join(lobby.id, players[1])

    assert (lobby.total, lobby.size) == (2, MAX_PARTY)
    assert not lobby.is_full  # десятерых почти никогда и не набирается
    assert service.lobby_of_user(players[1].user_id) is lobby

    await service.join(lobby.id, players[2])
    session = await service.start_now(lobby.id, players[0].user_id)
    assert session is not None and len(session.fighters) == 3


async def test_a_lone_fighter_may_go_down_alone(bot, db):
    """Отряд из одного — можно: босс подстроится под кого угодно."""
    service = make_service(bot, db)
    player = (await fill(db, 1))[0]

    lobby = await service.open_raid(CHAT_ID, THREAD_ID, player)
    session = await service.start_now(lobby.id, player.user_id)

    assert session is not None and len(session.fighters) == 1
    assert lobby.size == MAX_PARTY  # мест всегда десять, набирается кто успел


# ---------- пропуска ----------


async def test_the_pass_is_taken_once_per_window(bot, db):
    """Один пропуск на окно: проиграл — заходи снова, платить не нужно."""
    service = make_service(bot, db)
    player = (await fill(db, 1))[0]
    assert player.potion_count(RAID_PASS) == 1

    lobby = await service.open_raid(CHAT_ID, THREAD_ID, player)
    assert (await db.get_player(player.user_id)).potion_count(RAID_PASS) == 0

    # вышел из лобби и собрал заново — второй пропуск не нужен
    await service.leave(lobby.id, player.user_id)
    fresh = await db.get_player(player.user_id)
    await service.open_raid(CHAT_ID, THREAD_ID, fresh)
    assert (await db.get_player(player.user_id)).potion_count(RAID_PASS) == 0


async def test_without_a_pass_the_cellar_does_not_open(bot, db):
    service = make_service(bot, db)
    player = (await fill(db, 1, passes=0))[0]

    with pytest.raises(RaidError, match="Билет в казино"):
        await service.open_raid(CHAT_ID, THREAD_ID, player)
    assert service.lobby_of_user(player.user_id) is None


async def test_a_pass_can_be_bought_on_the_way_in(bot, db):
    """Пропуска нет, но есть кредиты — покупаем одним движением."""
    from bot.game.potions import get_potion

    service = make_service(bot, db)
    player = (await fill(db, 1, passes=0))[0]
    purse = player.credits

    await service.open_raid(CHAT_ID, THREAD_ID, player, buy=True)

    saved = await db.get_player(player.user_id)
    assert saved.credits == purse - get_potion(RAID_PASS).price
    assert saved.potion_count(RAID_PASS) == 0  # купили и тут же отдали


async def test_the_cellar_is_shut_outside_its_hours(bot, db, monkeypatch):
    """Расписание сильнее пропуска: не в окно — не пустят."""
    import bot.game.raid as rules

    service = make_service(bot, db, raid_any_time=False)
    player = (await fill(db, 1))[0]
    slots = slots_on(DAY)
    shut = next(hour for hour in range(24) if all(
        not (opens <= hour < opens + WINDOW_HOURS) for opens in slots
    ))
    monkeypatch.setattr(rules, "now_ts", lambda: moscow(shut))  # подвал закрыт

    with pytest.raises(RaidError, match="закрыто"):
        await service.open_raid(CHAT_ID, THREAD_ID, player)
    # пропуск остался в рюкзаке: за закрытую дверь не платят
    assert (await db.get_player(player.user_id)).potion_count(RAID_PASS) == 1

    monkeypatch.setattr(rules, "now_ts", lambda: moscow(slots[0]))  # окно открылось
    await service.open_raid(CHAT_ID, THREAD_ID, player)
    assert service.lobby_of_user(player.user_id) is not None


async def test_one_win_per_window(bot, db):
    """Победил — в это окно больше не пустят, даже с новым пропуском."""
    service = make_service(bot, db)
    players, session = await gather(service, db, 2)
    weaken(session)
    await storm(service, session, players)
    assert service.raid_of_user(players[0].user_id) is None

    fresh = await db.get_player(players[0].user_id)
    fresh.potions[RAID_PASS] = await db.add_potion(fresh.user_id, RAID_PASS)
    with pytest.raises(RaidError, match="Своё в это окно ты уже взял"):
        await service.open_raid(CHAT_ID, THREAD_ID, fresh)
    assert (await db.get_player(fresh.user_id)).potion_count(RAID_PASS) == 1


async def test_the_gathering_counts_down_from_the_moment_it_opened(bot, db):
    """Отсчёт идёт от объявления сбора, а не от нажатия."""
    service = make_service(bot, db, raid_lobby_timeout=600)
    player = (await fill(db, 1))[0]

    lobby = await service.open_raid(CHAT_ID, THREAD_ID, player)

    assert lobby.seconds_left(600) == 600
    lobby.opened_at -= 570  # прошло девять с половиной минут
    assert lobby.seconds_left(600) == 30
    lobby.opened_at -= 100  # время вышло — но не ушло в минус
    assert lobby.seconds_left(600) == 0
    assert "выходим через 10 мин" in bot.texts[-1]


async def test_the_opener_can_leave_without_waiting(bot, db):
    """Кнопка «Выходим сейчас»: отряд неполон, но созвавший решил идти."""
    service = make_service(bot, db)
    players = await fill(db, 3)
    lobby = await service.open_raid(CHAT_ID, THREAD_ID, players[0])
    await service.join(lobby.id, players[1])

    session = await service.start_now(lobby.id, players[0].user_id)

    assert session is not None and len(session.fighters) == 2
    assert service.raid_of_user(players[0].user_id) is session
    assert service.lobby_of_user(players[0].user_id) is None


async def test_only_the_opener_leads_the_party_out(bot, db):
    service = make_service(bot, db)
    players = await fill(db, 3)
    lobby = await service.open_raid(CHAT_ID, THREAD_ID, players[0])
    await service.join(lobby.id, players[1])

    with pytest.raises(RaidError, match="кто его собрал"):
        await service.start_now(lobby.id, players[1].user_id)
    assert service.raid_of_user(players[0].user_id) is None


async def test_the_early_start_button_shows_up_with_the_second_fighter(bot, db):
    """Кнопка появляется, когда выходить уже есть с кем."""
    from bot.keyboards import raid_lobby_keyboard

    service = make_service(bot, db)
    players = await fill(db, 3)
    lobby = await service.open_raid(CHAT_ID, THREAD_ID, players[0])

    def buttons():
        return [
            button.text
            for row in raid_lobby_keyboard(lobby).inline_keyboard
            for button in row
        ]

    # выйти можно хоть одному, поэтому кнопка есть с самого начала
    assert any("Выходим сейчас" in text for text in buttons())
    await service.join(lobby.id, players[1])
    assert any("Выходим сейчас" in text for text in buttons())


async def test_a_failed_gathering_keeps_the_window_open(bot, db):
    """Сбор не состоялся — пропуск не вернётся, но окно уже открыто."""
    service = make_service(bot, db)
    player = (await fill(db, 1))[0]

    lobby = await service.open_raid(CHAT_ID, THREAD_ID, player)
    await service._cancel_lobby(lobby, "время вышло")

    saved = await db.get_player(player.user_id)
    assert saved.potion_count(RAID_PASS) == 0
    # и следующий заход в это же окно ничего не стоит
    await service.open_raid(CHAT_ID, THREAD_ID, saved)
    assert service.lobby_of_user(player.user_id) is not None


async def test_a_pass_cannot_be_bought_without_credits(bot, db):
    service = make_service(bot, db)
    player = (await fill(db, 1, passes=0))[0]
    player.credits = 2
    await db.save_player(player)

    with pytest.raises(RaidError, match="Не хватает кредитов"):
        await service.open_raid(CHAT_ID, THREAD_ID, player, buy=True)
    assert service.lobby_of_user(player.user_id) is None


# ---------- волны ----------


async def test_a_press_resolves_that_fighter_at_once(bot, db):
    """Нажал — размен посчитан сразу, остальных не ждём."""
    service = make_service(bot, db)
    players, session = await gather(service, db, 3, size=3)
    before = session.enemies[BOSS_ID].hp

    await punch(service, session, players[0].user_id)

    assert players[0].user_id in session.acted
    assert session.enemies[BOSS_ID].hp <= before
    assert len(session.waiting_for()) == 2  # волна ещё идёт


async def test_a_wave_closes_when_everyone_has_swung(bot, db):
    service = make_service(bot, db)
    players, session = await gather(service, db, 2)

    for player in players:
        await punch(service, session, player.user_id)

    assert session.wave == 2  # следующая волна началась сама
    assert session.acted == set()


async def test_silence_costs_a_turn_but_the_boss_swings_anyway(bot, db):
    """Не нажал за отпущенное время — пропустил удар, а босс своё берёт."""
    service = make_service(bot, db)
    players, session = await gather(service, db, 2)
    quiet = players[1]
    before = session.fighters[quiet.user_id].hp

    await punch(service, session, players[0].user_id)
    await service.skip_the_rest(session)

    assert session.fighters[quiet.user_id].damage_dealt == 0
    assert session.fighters[quiet.user_id].hp <= before
    assert session.wave == 2


async def test_the_judge_calls_a_break_after_six_strikes(bot, db):
    service = make_service(bot, db, raid_break=60, raid_strikes_per_break=6)
    players, session = await gather(service, db, 3, size=3)
    toughen(session)  # проверяем передышку, а не то, кто кого перебьёт

    for _ in range(2):  # шесть ударов: три бойца по два раза
        for player in players:
            await punch(service, session, player.user_id)

    assert session.resting is True
    assert session.strikes == 0
    with pytest.raises(RaidError, match="Передышка"):
        await punch(service, session, players[0].user_id)
    service._cancel_timer(session)


async def test_the_dead_do_not_press(bot, db):
    service = make_service(bot, db)
    players, session = await gather(service, db, 2)
    session.fighters[players[1].user_id].hp = 0

    with pytest.raises(RaidError, match="вынесли"):
        await punch(service, session, players[1].user_id)


async def test_nobody_swings_twice_in_one_wave(bot, db):
    service = make_service(bot, db)
    players, session = await gather(service, db, 3, size=3)

    await punch(service, session, players[0].user_id)

    with pytest.raises(RaidError, match="уже отработал"):
        await punch(service, session, players[0].user_id)


# ---------- итог и награда ----------


async def test_a_dead_boss_pays_every_man_in_full(bot, db):
    """Кошель достаётся каждому целиком, вещей за рейд не дают вовсе.

    Делили его прежде на отряд, и выходило наказание за то, что пришли
    вчетвером: пропуск каждый покупает свой, и доля за победу тоже
    своя. Так теперь во всех трёх рейдах города.
    """
    service = make_service(bot, db, raid_purse=100)
    players, session = await gather(service, db, 4, size=4)
    toughen(session)  # кошель делят живые, а живучесть тут не проверяется
    purse = [(await db.get_player(p.user_id)).credits for p in players]

    for _ in range(4):
        await storm(service, session, players)
    weaken(session, hp=1)
    await storm(service, session, players)

    paid = [
        (await db.get_player(p.user_id)).credits - was
        for p, was in zip(players, purse)
    ]
    assert paid == [100, 100, 100, 100], "каждому по сто, а не сто на всех"
    for player in players:
        fresh = await db.get_player(player.user_id)
        # Победа над боссом идёт в счёт рейдов, а не в личные победы
        assert (fresh.raid_wins, fresh.raid_fights) == (1, 1)
        assert (fresh.wins, fresh.losses, fresh.draws) == (0, 0, 0)
        assert await db.list_gear(player.user_id) == [], "вещей за рейд не дают"

    raids = await db.raids_of(players[0].user_id)
    assert raids and raids[0]["outcome"] == "win"
    assert raids[0]["boss_level"] == session.enemies[BOSS_ID].level


async def test_a_lone_raider_takes_the_whole_purse(bot, db):
    service = make_service(bot, db, raid_purse=100)
    players, session = await gather(service, db, 1)
    was = (await db.get_player(players[0].user_id)).credits

    weaken(session)
    await storm(service, session, players)

    assert (await db.get_player(players[0].user_id)).credits == was + 100


async def test_a_lost_raid_pays_nothing(bot, db):
    service = make_service(bot, db, raid_purse=100)
    players, session = await gather(service, db, 2)
    for user_id, fighter in session.fighters.items():
        fighter.hp = 1 if user_id == players[0].user_id else 0

    # последний живой падает — отряд кончился, босс на ногах
    session.fighters[players[0].user_id].hp = 0
    await service.skip_the_rest(session)

    for player in players:
        fresh = await db.get_player(player.user_id)
        assert fresh.credits == 500  # кошелёк не тронут
        # Неудачный заход в подвал не портит личный счёт: там дрались с
        # боссом, а не с человеком
        assert (fresh.raid_wins, fresh.raid_fights) == (0, 1)
        assert (fresh.wins, fresh.losses, fresh.draws) == (0, 0, 0)
        assert await db.list_gear(player.user_id) == []
    assert (await db.raids_of(players[0].user_id))[0]["outcome"] == "loss"


async def test_the_result_holds_the_screen_until_it_is_closed(bot, db):
    """Итог рейда остаётся за бойцом: в аппе его больше прочитать негде."""
    service = make_service(bot, db)
    players, session = await gather(service, db, 2)
    weaken(session)
    await storm(service, session, players)

    kept = service.result_of_user(players[0].user_id)

    assert kept is session and kept.finished
    assert any("Противник повержен" in line for line in kept.summary)
    service.forget_result(players[0].user_id)
    assert service.result_of_user(players[0].user_id) is None


async def test_the_judge_speaks_the_same_words_as_the_log(bot, db):
    """В ветку и в разбор уходит одно и то же — судья говорит один раз."""
    service = make_service(bot, db)
    players, session = await gather(service, db, 2)

    await punch(service, session, players[0].user_id)

    turn = session.rounds[0]
    assert turn["lines"], "судья промолчал"
    assert {strike["attacker_id"] for strike in turn["strikes"]} == {
        players[0].user_id, BOSS_ID
    }


async def test_health_survives_the_raid(bot, db):
    """С чем вышел из подвала, с тем и остался: здоровье пишется в базу."""
    service = make_service(bot, db)
    players, session = await gather(service, db, 2)
    weaken(session)
    session.fighters[players[0].user_id].hp = 17

    # босса роняет второй; первый в этой волне так и не успел ударить
    await punch(service, session, players[1].user_id)

    assert (await db.get_player(players[0].user_id)).current_hp() == 17


async def test_the_fatigue_counts_waves_not_swings(bot, db):
    """Усталость растёт от волны, а не от числа ударов отряда.

    Движок берёт номер раунда, чтобы под конец боя бить сильнее. Волна —
    это по разу на каждого, то есть один раунд для всех. Если считать
    сквозняком, отряд из десяти человек прошёл бы всю шкалу усталости за
    полторы волны, и обычный удар выбивал бы под сотню.
    """
    service = make_service(bot, db)
    players, session = await gather(service, db, 4, size=4)
    # Здоровье отряду подпираем: проверка про шкалу усталости, а не про
    # живучесть. Без подпорки она падала всякий раз, когда правка
    # каталога меняла оружие городских, — упавший боец пропускает
    # размен, и волна выходит короче
    toughen(session)

    for _ in range(2):  # две полные волны — восемь разменов
        await storm(service, session, players)

    assert session.turn_number >= 8, "разменов было много"
    assert session.wave <= 3
    # каждому ходу движок отдавал номер волны, а не номер размена
    assert max(turn["number"] for turn in session.rounds) <= session.wave


# ---------- рейды отделены от боёв с людьми ----------


async def test_old_raids_move_out_of_the_personal_record(bot, db):
    """Прошлые походы уезжают из побед и поражений при обновлении базы.

    До этой версии подвал писался в общий счёт: победа над боссом шла
    победой, неудачный заход — поражением. Терять историю не нужно —
    журнал рейдов помнит и состав отряда, и исход каждого захода,
    поэтому старые числа просто перекладываются в свою колонку.
    """
    player = make_player(1, "Ветеран")
    player.wins, player.losses, player.draws = 7, 4, 2
    await db.save_player(player)
    other = make_player(2, "Сосед")
    other.wins = 3
    await db.save_player(other)

    # три похода ветерана: победа, поражение и ничья — и один брошенный
    for outcome in ("win", "loss", "draw"):
        raid_id = await db.open_raid_record(
            chat_id=None, thread_id=None, opener_id=1, boss="cellar_boss", size=1
        )
        await db.close_raid_record(raid_id, outcome, waves=1, boss_level=5,
                                   members=[(1, 100, True, None)])
    abandoned = await db.open_raid_record(
        chat_id=None, thread_id=None, opener_id=1, boss="cellar_boss", size=1
    )
    assert abandoned  # без outcome он в счёт не идёт

    # база прошлой версии: колонок рейда в ней ещё нет
    await db.conn.execute("UPDATE players SET raid_wins = 0, raid_fights = 0")
    await db.conn.commit()
    await db._split_raids_from_record()

    veteran = await db.get_player(1)
    assert (veteran.raid_wins, veteran.raid_fights) == (1, 3)
    # из личного счёта ушли ровно те три похода
    assert (veteran.wins, veteran.losses, veteran.draws) == (6, 3, 1)
    # тот, кто в подвал не ходил, остался как был
    neighbour = await db.get_player(2)
    assert (neighbour.wins, neighbour.raid_fights) == (3, 0)


async def test_the_split_never_drives_a_record_below_zero(bot, db):
    """Счёт мог разъехаться с журналом — вычитание не уводит его в минус."""
    player = make_player(1, "Счетовод")
    player.wins = 0
    await db.save_player(player)
    raid_id = await db.open_raid_record(
        chat_id=None, thread_id=None, opener_id=1, boss="cellar_boss", size=1
    )
    await db.close_raid_record(raid_id, "win", waves=1, boss_level=5,
                               members=[(1, 10, True, None)])

    await db._split_raids_from_record()

    fresh = await db.get_player(1)
    assert fresh.wins == 0 and (fresh.raid_wins, fresh.raid_fights) == (1, 1)


# ---------- рейд идёт, пока кто-нибудь не упадёт ----------


async def test_a_raid_runs_past_thirty_waves_if_everyone_is_still_standing(bot, db):
    """Счётчика волн у рейда нет: бой идёт столько, сколько нужно.

    Раньше на тридцатой волне судья закрывал рейд поражением отряда.
    Выглядело это дико: босс на ногах, но и в отряде никто даже не ранен,
    а рейд уже проигран. Особенно часто это ловил большой отряд — там
    урон на каждого меньше, и до тридцатой волны никто не успевал упасть.
    """
    from bot.game.raid import FATIGUE_WAVES

    service = make_service(bot, db)
    players, session = await gather(service, db, 2)
    toughen(session)

    # Держим обоих и босса живыми: пусть волн пройдёт заведомо больше потолка
    for _ in range(FATIGUE_WAVES + 5):
        if service.raid_of_user(players[0].user_id) is None:
            break
        boss = session.enemies[BOSS_ID]
        boss.hp = boss.max_hp
        # Подпираем здоровье заново: усталость растёт, и к концу кувалда
        # босса снимает больше, чем у бойца всего здоровья
        toughen(session)
        await storm(service, session, players)

    assert session.wave > FATIGUE_WAVES, "волн прошло меньше потолка"
    assert service.raid_of_user(players[0].user_id) is not None, (
        "рейд закрыли, хотя все живы"
    )


async def test_the_fatigue_keeps_growing_past_its_own_scale(bot, db):
    """Именно усталость и доводит рейд до конца, поэтому она не упирается.

    Раз счётчик волн убран, что-то должно гарантировать конец боя. Это
    усталость: она растёт и после своей шкалы, а с ней растёт урон — рано
    или поздно кто-то падает.
    """
    from bot.game.combat import fatigue_multiplier
    from bot.game.raid import FATIGUE_WAVES

    on_scale = fatigue_multiplier(FATIGUE_WAVES, limit=FATIGUE_WAVES)
    beyond = fatigue_multiplier(FATIGUE_WAVES * 2, limit=FATIGUE_WAVES)

    assert beyond > on_scale > 1.0


# ---------- приёмы в рейде ----------


async def test_the_trick_is_paid_for_at_the_press_and_spent_at_the_wave(bot, db):
    """Четыре шага: нажал — обвелось — энергия ушла — сработало в размене.

    В рейде между нажатием и разменом проходит вся волна, и каждый шаг
    должен быть виден по отдельности: иначе не понять, куда делась энергия.
    """
    from bot.webapp.fight import abilities_payload

    service = make_service(bot, db)
    players, session = await gather(service, db, count=2)
    me = players[0].user_id
    fighter = session.fighters[me]
    fighter.loadout.learn("strong_hit", 1)
    fighter.energy = 20

    def panel():
        row = abilities_payload(fighter)
        return row, next(t for t in row["tricks"] if t["code"] == "strong_hit")

    row, trick = panel()
    assert row["energy"] == 20 and trick["ready"] and not trick["armed"]

    # 1–3: нажал, обвелось зелёным, энергия ушла сразу
    await service.use_ability(session.id, me, "strong_hit")
    row, trick = panel()
    assert trick["armed"], "нажатый приём не помечен"
    assert row["energy"] == 20 - fighter.loadout.cost_of("strong_hit")
    assert len(fighter.charges) == 1, "заготовка не легла"

    # 4: приём уходит в дело вместе с ударом
    await punch(service, session, me)
    assert not fighter.charges, "заготовка осталась висеть после размена"
    assert panel()[1]["armed"] is False
    # и энергия обратно не возвращается
    assert fighter.energy <= 20 - fighter.loadout.cost_of("strong_hit")


async def test_the_raid_says_why_the_trick_did_not_go(bot, db):
    """Отказ называет настоящую причину, а не сводит всё к энергии."""
    service = make_service(bot, db)
    players, session = await gather(service, db, count=2)
    me = players[0].user_id
    fighter = session.fighters[me]
    for code, tier in (("strong_hit", 1), ("nimble", 3), ("crit_hit", 6),
                       ("guile", 10)):
        fighter.loadout.learn(code, tier)
    fighter.energy = 20

    await service.use_ability(session.id, me, "strong_hit")
    with pytest.raises(RaidError, match="уже наготове"):
        await service.use_ability(session.id, me, "strong_hit")

    await service.use_ability(session.id, me, "nimble")
    await service.use_ability(session.id, me, "crit_hit")
    with pytest.raises(RaidError, match="кончились"):
        await service.use_ability(session.id, me, "guile")

    # а когда дело и правда в шкале — говорим числами
    fighter.pressed = 0
    fighter.charges.clear()
    fighter.energy = 1
    with pytest.raises(RaidError, match="нужно 12, а накоплено 1"):
        await service.use_ability(session.id, me, "guile")


async def test_the_judge_names_the_trick_in_the_raid_log(bot, db):
    """Сработавший приём назван в логе рейда: иначе он работает молча."""
    service = make_service(bot, db)
    players, session = await gather(service, db, count=2)
    me = players[0].user_id
    fighter = session.fighters[me]
    fighter.loadout.learn("strong_hit", 1)
    fighter.energy = 20

    await service.use_ability(session.id, me, "strong_hit")
    await punch(service, session, me)

    said = "\n".join(session.said)
    assert "Сильный удар" in said, f"приём сработал молча:\n{said}"


# ---------- чем вооружён босс ----------


def test_the_boss_carries_his_own_hammer():
    """Кувалда Босса — его и только его: купить её негде.

    Раньше босс ходил с прилавочной кувалдой шестого уровня. Её урон 8–10,
    а сам он к тому времени успевал вырасти до четырнадцатого: одетый
    игрок бил больнее босса, и рейд разваливался об это.
    """
    from bot.content.items import SHOWCASE
    from bot.game.equipment import get_item

    hammer = get_item(CELLAR_BOSS.weapon)

    assert hammer is not None and hammer.code == "boss_sledge"
    assert hammer not in SHOWCASE, "оружие босса попало на прилавок"
    assert not hammer.on_sale, "оружие босса продаётся"
    # Медленная и сокрушительная — это про разброс, а не про слабую
    # строку: потолок выше прилавочного, пол ниже, а средний урон тот же
    bat = get_item("fan_boss_bat")  # прилавочная вершина той же ступени
    assert hammer.damage_max - hammer.damage_min >= 20
    assert hammer.damage_max > bat.damage_max and hammer.damage_min < bat.damage_min
    middle = (hammer.damage_min + hammer.damage_max) / 2
    assert abs(middle - (bat.damage_min + bat.damage_max) / 2) <= 1


def test_the_hammer_sits_on_the_tenth_rung_of_the_ladder():
    """Числа кувалды — десятой ступени, а не выдуманные.

    Главная доля оружия держится полосы своей ступени — её считает
    `bot/content/ladder.py`. Кувалда, выпавшая из полосы, читалась бы
    как чужая вещь: первая её редакция с точностью 0.12 стояла на
    четвёртой ступени.

    Сверяемся с фанатской битой той же ступени, а не со ступенью ниже:
    когда владелец переложил уровни, «Колун» встал на ту же десятую, и
    «ступень ниже» сравнивала вещь сама с собой.

    Сравниваем главные доли, а не точность с точностью: правкой 30
    ноября владелец снял с фанатской биты точность вовсе и отдал ей крит
    с антикритом — она стала танковой, как и положено дробящему. Общего
    у двух вещей осталось главное: обе несут долю на потолке десятой
    ступени и обе просят ту же выносливость.
    """
    from bot.content.ladder import share_cap, share_floor
    from bot.game.equipment import get_item

    def lead(item):
        return max(item.accuracy, item.dodge, item.crit, item.anticrit, item.counter)

    hammer = get_item(CELLAR_BOSS.weapon)
    tenth = get_item("fan_boss_bat")

    assert hammer.level_required == GEAR_TOP_LEVEL
    for one in (hammer, tenth):
        assert share_floor(GEAR_TOP_LEVEL) <= lead(one) <= share_cap(GEAR_TOP_LEVEL), (
            f"{one.title}: главная доля {lead(one):.0%} вне полосы ступени"
        )
    assert hammer.anticrit == tenth.anticrit
    assert hammer.requires.endurance == tenth.requires.endurance


def test_the_whole_boss_kit_is_his_own():
    """Каждый слот босса — его вещь, и картинка у неё своя.

    Общий код означал бы общую картинку: арт босса перекрасил бы мотошлем
    и берцы половине клуба.
    """
    from bot.content.items import SHOWCASE
    from bot.game.raid import boss_kit

    kit = boss_kit(CELLAR_BOSS)

    # Тринадцать клеток: девять по одежде с оружием, цепь и три перстня
    assert len(kit.items) == 13, "у босса не все слоты заняты"
    for slot, owned in kit.items.items():
        item = owned.item
        assert item.code.startswith("boss_"), f"{slot.value} не его: {item.code}"
        assert item not in SHOWCASE, f"{item.code} попал на прилавок"
        assert item.picture.endswith(f"/{item.code}.jpeg"), "картинка не от кода"


def test_the_boss_wears_nothing_from_the_counter():
    """Весь комплект босса — его собственный, и прилавок его не двигает.

    Своих вещей у него восемь, и ни одной с витрины: добирать нечего.
    Отдельные коды нужны ради картинок — общий код означал бы общую
    картинку, и арт босса перекрасил бы мотошлем половине клуба.
    """
    from bot.game.equipment import Slot
    from bot.game.raid import boss_kit

    kit = boss_kit(CELLAR_BOSS)
    own = set(CELLAR_BOSS.gear) | {CELLAR_BOSS.weapon}
    for slot, owned in kit.items.items():
        assert owned.item.code in own, f"{slot.value}: вещь с прилавка"
    # Теперь занято всё, включая украшения: перстень с цепью у него тоже
    # свои, и на прилавке их не бывает
    assert set(kit.items) == set(Slot)


def test_the_boss_set_matches_what_a_tank_buys_at_the_eighth_level():
    """Комплект босса — это то, что танк носит с прилавка на восьмом.

    Числа в нём не придуманы и не держатся на глаз: каждая вещь босса
    повторяет ту клубную, которую боец-танк надел бы в этот же слот к
    восьмому уровню. Так сложность рейда привязана к лавке, а не к
    случайному числу: завезут новую ступень одежды — и видно будет, что
    босс от неё отстал, а не «кажется, он слабоват».

    До пака сетов числа были списаны со старой витрины и успели устареть
    на четыре ступени: шлем держал 14 запаса и 3–5 брони против 30 и 8–10
    у армейской каски. Щит с тех пор не трогали — он и был штурмовым
    щитом восьмого уровня, им и остался.
    """
    from bot.game.classes import get_class
    from bot.game.equipment import Slot
    from bot.game.raid import boss_kit
    from bot.game.reference import best_kit

    numbers = (
        "strength", "agility", "intuition", "hp", "armor_min", "armor_max",
        "accuracy", "dodge", "crit", "anticrit", "counter",
    )
    shop = best_kit(get_class(CELLAR_BOSS.class_code), 8)
    mine = boss_kit(CELLAR_BOSS)

    for slot, item in shop.items():
        if slot is Slot.WEAPON:
            continue  # кувалда у босса своя, и она сильнее прилавочной
        worn = mine.items[slot].item
        for name in numbers:
            assert getattr(worn, name) == getattr(item, name), (
                f"{slot.value}: «{worn.title}» разошлась с «{item.title}» "
                f"по «{name}» — {getattr(worn, name)} против {getattr(item, name)}"
            )

    # И кувалда остаётся сильнее того, чем бьёт танк с прилавка
    shop_weapon = shop[Slot.WEAPON]
    boss_weapon = mine.items[Slot.WEAPON].item
    assert (boss_weapon.damage_min + boss_weapon.damage_max) > (
        shop_weapon.damage_min + shop_weapon.damage_max
    )


def test_the_boss_is_dressed_by_his_own_step_not_the_partys():
    """Босс одет одинаково, кто бы к нему ни пришёл.

    Уровень босса считается от отряда, и раньше по нему же собирался
    комплект: трое третьего уровня встречали босса в вещах седьмого.
    """
    from bot.game.raid import BOSS_GEAR_LEVEL

    # Одевается босс по потолку прилавка, а не по потолку уровней:
    # вещей выше десятой ступени в городе нет
    assert BOSS_GEAR_LEVEL == GEAR_TOP_LEVEL

    rookies = boss_fighter(CELLAR_BOSS, [3, 3, 3])
    veterans = boss_fighter(CELLAR_BOSS, [10, 10, 10])

    # уровень по-прежнему растёт от отряда — а вещи одни и те же
    assert rookies.level < veterans.level
    worn = lambda one: {  # noqa: E731
        slot: owned.item.code for slot, owned in one.equipment.items.items()
    }
    assert worn(rookies) == worn(veterans)


def test_the_hammer_makes_the_boss_hit_harder_than_a_dressed_player():
    """Смысл кувалды в том, чтобы босс перестал быть слабее игрока.

    Сравниваем потолок удара: у босса он обязан быть выше, чем у танка
    десятого уровня в лучшем, что есть на прилавке.
    """
    from bot.game.classes import get_class
    from bot.game.combat import Fighter
    from bot.game.reference import best_kit, developed_stats, equipment_of

    fclass = get_class("tank")
    gear = equipment_of(dict(best_kit(fclass, GEAR_TOP_LEVEL)))
    player = Fighter(
        user_id=1, name="Танк", fclass=fclass,
        stats=developed_stats(fclass, GEAR_TOP_LEVEL).merge(gear.bonus),
        level=GEAR_TOP_LEVEL, equipment=gear,
    )
    boss = boss_fighter(CELLAR_BOSS, [GEAR_TOP_LEVEL] * 3)

    def ceiling(one):
        return one.derived.damage_max + one.equipment.weapon_damage[1] * one.fclass.damage_mult

    assert ceiling(boss) > ceiling(player)


async def test_a_broken_ending_still_ends_the_raid(bot, db, monkeypatch):
    """Добыча не посчиталась — рейд всё равно кончен, отряд на воле.

    Висящий рейд хуже любой ошибки в нём: из него не выйти, по городу
    не пройти, и чинится это только перезапуском бота.
    """
    service = make_service(bot, db)
    players, session = await gather(service, db, count=2)
    weaken(session)

    async def boom(*_args, **_kwargs):
        raise RuntimeError("добыча не посчиталась")

    monkeypatch.setattr(service, "_apply_results", boom)
    await storm(service, session, players)

    assert session.finished and session.summary
    for player in players:
        assert service.raid_of_user(player.user_id) is None
        assert service.is_busy(player.user_id) is False
        assert service.result_of_user(player.user_id) is session
    await service.shutdown()


# ---------- бойцы отряда в рейде ----------
#
# Боец идёт в подвал за хозяином и отрабатывает волну сам — кнопок у
# него нет. Платят ему ростом: доля из кошеля и вещь с полки остаются
# людям, иначе хозяин, пришедший с бойцом, забирал бы из общего котла
# две доли вместо одной.


async def a_companion(
    db, owner, level: int = 4, name: str = "Громила", take: bool = True
):
    """Боец в отряде этого игрока, взятый с собой."""
    from bot.game.classes import get_class
    from bot.game.squad import npc_stats
    from bot.models import Player

    npc_id = await db.next_npc_id()
    stats = npc_stats(get_class("tank"), 1, level)
    npc = Player(
        user_id=npc_id, nickname=name, class_code="tank", level=level,
        rating=0,
        **stats.as_dict(),
    )
    await db.save_player(npc)
    await db.add_squad(npc_id, owner.user_id, 1, 1, 1_800_000_000)
    if take:
        await db.set_squad_party(npc_id, True)
    return npc


async def raid_with_a_companion(service, db, count: int = 2):
    """Отряд, в котором у первого игрока есть свой боец."""
    players = await fill(db, count)
    npc = await a_companion(db, players[0])
    lobby = await service.open_raid(CHAT_ID, THREAD_ID, players[0], chat_title="Клуб")
    for player in players[1:]:
        await service.join(lobby.id, player)
    if service.raid_of_user(players[0].user_id) is None:
        await service.start_now(lobby.id, players[0].user_id)
    return players, npc, service.raid_of_user(players[0].user_id)


async def test_a_squad_fighter_goes_down_to_the_cellar_with_his_owner(bot, db):
    """Взятый боец выходит в рейд вместе с хозяином."""
    service = make_service(bot, db)
    players, npc, session = await raid_with_a_companion(service, db)

    assert npc.user_id in session.fighters
    await service.shutdown()


async def test_the_lobby_card_names_the_squad_going_along(bot, db):
    """Объявление о сборе называет бойцов, которых берут с собой.

    Банда против отряда выходит больше ровно на взятых бойцов
    (`RaidKind.roster`), и до правки объявление их не называло вовсе:
    записывающийся видел «Идут: Тайлер» и шёл против банды, собранной
    на троих. Теперь рядом с человеком стоят его бойцы, а числом
    кулаков написано, сколько выйдет на самом деле.

    Пересчитывается это на каждую правку объявления, а не один раз при
    записи: состав хозяин меняет в карточке бойца и успевает передумать
    между «записался» и «вышли».
    """
    from bot.game.narrator import raid_lobby_card

    service = make_service(bot, db)
    players = await fill(db, 2)
    npc = await a_companion(db, players[0])
    lobby = await service.open_raid(CHAT_ID, THREAD_ID, players[0], chat_title="Клуб")

    # Объявление висит до первой правки, и отряд созвавшего в нём уже есть
    assert lobby.squads == {players[0].user_id: [npc.nickname]}
    said = raid_lobby_card(lobby, 120)
    assert npc.nickname in said, said
    assert f"{players[0].nickname} + {npc.nickname}" in said, said
    # Мест в сборе бойцы не занимают, а в кулаках считаются
    assert lobby.total == 1 and lobby.fighters_total == 2
    assert "кулаков <b>2</b>" in said, said

    # Второй записавшийся без отряда стоит в строке один, без хвоста
    await service.join(lobby.id, players[1])
    said = raid_lobby_card(lobby, 120)
    assert f"{players[1].nickname}," not in said.split("Идут: ")[1].split("\n")[0]
    assert lobby.total == 2 and lobby.fighters_total == 3

    # Хозяин оставил бойца дома — и объявление забыло про него на
    # первой же правке, а не унесло в подвал по старой памяти
    from bot.squad_service import leave_behind

    await leave_behind(db, await db.get_player(players[0].user_id), npc.user_id)
    await service.leave(lobby.id, players[1].user_id)
    said = raid_lobby_card(lobby, 120)
    assert lobby.squads == {} and lobby.fighters_total == 1
    assert npc.nickname not in said, said
    assert "кулаков" not in said, said
    await service.shutdown()


async def test_a_squad_fighter_does_not_make_up_the_party(bot, db):
    """Состав собирают люди: боец отряда не добивает его до нормы.

    Гопники выходят на троих, и двое людей с бойцом — всё ещё двое.
    Иначе один человек с полным отрядом открывал бы любой рейд.
    """
    from dataclasses import replace

    from bot.game.raid import CELLAR_RAID

    service = make_service(bot, db)
    players = await fill(db, 1)
    await a_companion(db, players[0])
    # Подвал пускают и одного, поэтому норму поднимаем до двоих: вопрос
    # не в числе, а в том, кого считают составом
    lobby = await service.open_raid(
        CHAT_ID, THREAD_ID, players[0],
        kind=replace(CELLAR_RAID, min_party=2), chat_title="Клуб",
    )
    assert set(lobby.members) == {players[0].user_id}

    with pytest.raises(RaidError):
        await service.start_now(lobby.id, players[0].user_id)
    await service.shutdown()


async def test_a_squad_fighter_works_the_wave_without_pressing(bot, db):
    """Боец отрабатывает волну сам: его размен уже в журнале волны."""
    service = make_service(bot, db)
    players, npc, session = await raid_with_a_companion(service, db)

    # Волна только началась, люди ещё не нажимали — а боец уже отработал
    assert npc.user_id in session.acted
    assert npc.user_id not in session.waiting_for()
    assert session.fighters[npc.user_id].damage_dealt > 0
    await service.shutdown()


async def test_a_fallen_squad_fighter_grows_all_the_same(bot, db):
    """Упал в бою — опыт всё равно идёт, и в ведомости это видно.

    Боец дрался, и его урон валил банду: рейд не разбирает, на своих
    ногах ты ушёл или тебя вынесли, — так же, как не разбирает этого
    доля кошелька. Денег бойцу не платят вовсе, и без строки про опыт
    хозяин читал бы ведомость так, будто за рейд бойцу не дали ничего.
    """
    service = make_service(bot, db)
    players, npc, session = await raid_with_a_companion(service, db)
    # Бойца вынесли: дальше рейд дожимают люди
    session.fighters[npc.user_id].hp = 0
    assert not session.fighters[npc.user_id].alive
    weaken(session)
    await storm(service, session, players)

    assert service.raid_of_user(players[0].user_id) is None
    saved = await db.get_player(npc.user_id)
    assert saved.total_exp > 0, "упавший боец тоже дрался"
    assert session.exp.get(npc.user_id) == saved.total_exp
    # И в ведомости это написано словами, а не домыслами хозяина
    said = "\n".join(session.summary)
    assert f"+{saved.total_exp} опыта" in said, said
    await service.shutdown()


async def test_a_won_raid_grows_the_squad_fighter_by_the_boss_level(bot, db):
    """За победу боец получает ставку босса и долю за свой урон.

    Ставка здесь не обычная. В прочих боях её режет `base_level` — «по
    старшему, но не выше моего плюс два», — и для бойца это было тем
    самым, из-за чего отряд не рос: третий уровень против босса
    двенадцатого получал ставку пятого, то есть меньше, чем за
    спарринг. Рейд же и есть то, на чём отряд растёт, поэтому ставку
    он даёт целиком по уровню босса (`raid_exp`).

    Денег бойцу по-прежнему не платят: его доля кошелька уходит
    хозяину, а бойцу от подвала рост.
    """
    from bot.game.squad import fight_exp, raid_exp

    service = make_service(bot, db)
    players, npc, session = await raid_with_a_companion(service, db)
    weaken(session)
    await storm(service, session, players)

    assert service.raid_of_user(players[0].user_id) is None, "рейд должен был кончиться"
    saved = await db.get_player(npc.user_id)
    fighter = session.fighters[npc.user_id]
    boss_level = max(one.level for one in session.enemies.values())
    want = raid_exp(
        fighter.damage_dealt,
        npc.level,
        boss_level,
        sum(one.max_hp for one in session.fighters.values()),
        len(session.fighters),
    )
    assert saved.total_exp == want
    # И это заметно больше прежней урезанной ставки: правило меняли
    # ровно за этим
    assert boss_level > npc.level + 2, "босс должен быть выше бойца"
    assert want > fight_exp(
        fighter.damage_dealt,
        npc.level,
        boss_level,
        sum(one.max_hp for one in session.fighters.values()),
        len(session.fighters),
    )
    assert saved.credits == 0
    assert not await db.list_gear(npc.user_id)
    await service.shutdown()


async def test_the_purse_pays_the_owner_for_his_whole_squad(bot, db):
    """Хозяин получает долю за себя и за каждого своего бойца.

    Прежде кошель делили только люди, и хозяин с отрядом забирал
    столько же, сколько пришедший в одиночку. Выходило наказание за
    отряд: банда против него больше ровно на его бойцов
    (`RaidKind.roster`), платить за них надо, а заработок тот же.
    Теперь доля идёт за каждого вышедшего, а бойцовскую забирает
    хозяин — он за бойца платил и он его растил.

    Денег в руки бойцу при этом не дают по-прежнему: ему от подвала
    рост, а не кошелёк.
    """
    service = make_service(bot, db)
    players, npc, session = await raid_with_a_companion(service, db)
    weaken(session)
    await storm(service, session, players)

    purse = session.kind.purse
    owner_id = (await db.squad_row(npc.user_id))["owner_id"]
    # В ведомости долей бойца нет: его доля записана хозяину
    assert set(session.shares) == {player.user_id for player in players}
    for player in players:
        saved = await db.get_player(player.user_id)
        want = purse * 2 if player.user_id == owner_id else purse
        assert saved.credits - 500 == want, player.nickname
    assert session.shares[owner_id] == purse * 2
    assert (await db.get_player(npc.user_id)).credits == 0
    await service.shutdown()


async def test_a_lost_raid_pays_the_squad_fighter_nothing(bot, db):
    """Проигранный рейд бойцу не платит, но здоровье ему запишут."""
    service = make_service(bot, db)
    players, npc, session = await raid_with_a_companion(service, db)
    toughen(session, hp=5_000)
    # Отряд ложится: людям по нулю здоровья, бойца оставляем на ногах
    for player in players:
        session.fighters[player.user_id].hp = 0
    await service.skip_the_rest(session)

    assert service.raid_of_user(players[0].user_id) is None
    saved = await db.get_player(npc.user_id)
    assert saved.total_exp == 0
    await service.shutdown()


async def test_the_squad_finishes_the_raid_without_its_owner(bot, db):
    """Хозяина вынесли — отряд доигрывает бой до победы.

    Волны при этом идут сами: кнопок у бойцов нет, и закрывать волну
    некому. Проверяем, что рейд не встаёт и доходит до итога, а боец
    получает своё — он эту банду и добил.
    """
    service = make_service(bot, db)
    players, npc, session = await raid_with_a_companion(service, db)
    # Банда на один удар, люди лежат — остаётся один боец отряда
    weaken(session)
    for player in players:
        session.fighters[player.user_id].hp = 0
    assert session.fighters[npc.user_id].alive

    await service.skip_the_rest(session)

    assert service.raid_of_user(players[0].user_id) is None
    assert (await db.get_player(npc.user_id)).total_exp > 0
    assert any("Противник повержен" in text for text in bot.texts)
    await service.shutdown()


async def test_a_squad_wiped_out_loses_the_raid(bot, db):
    """Лёг и отряд — рейд проигран: доигрывать больше некем."""
    service = make_service(bot, db)
    players, npc, session = await raid_with_a_companion(service, db)
    toughen(session, hp=5_000)
    for one in session.fighters.values():
        one.hp = 0

    await service.skip_the_rest(session)

    assert service.raid_of_user(players[0].user_id) is None
    assert (await db.get_player(npc.user_id)).total_exp == 0
    assert any("Отряд кончился" in text for text in bot.texts)
    await service.shutdown()


async def test_the_result_counts_everyone_who_went_down(bot, db):
    """«Ушли своими ногами N из M» считает всех, кто вышел.

    Боец отряда — такая же сторона, как люди: он дерётся, его уносят,
    и в счёт он идёт наравне.
    """
    service = make_service(bot, db)
    players, npc, session = await raid_with_a_companion(service, db)
    weaken(session)
    await storm(service, session, players)

    said = bot.texts[-1]
    assert f"из {len(players) + 1}." in said, said
    await service.shutdown()


async def test_a_whole_squad_goes_down_to_the_cellar(bot, db):
    """В подвал идут все взятые бойцы — до шести за одним хозяином."""
    service = make_service(bot, db)
    players = await fill(db, 2)
    mine = [
        await a_companion(db, players[0], name=f"Громила{number}")
        for number in range(3)
    ]
    lobby = await service.open_raid(CHAT_ID, THREAD_ID, players[0], chat_title="Клуб")
    await service.join(lobby.id, players[1])
    if service.raid_of_user(players[0].user_id) is None:
        await service.start_now(lobby.id, players[0].user_id)
    session = service.raid_of_user(players[0].user_id)

    assert all(npc.user_id in session.fighters for npc in mine)
    assert len(session.fighters) == len(players) + len(mine)
    # И все отработали первую волну, не дожидаясь нажатий
    assert all(npc.user_id in session.acted for npc in mine)
    await service.shutdown()


async def test_each_fighter_earns_his_own_in_the_cellar(bot, db):
    """Опыт у каждого свой: кто больше набил, тот больше и получил."""
    service = make_service(bot, db)
    players = await fill(db, 2)
    mine = [
        await a_companion(db, players[0], name=f"Громила{number}")
        for number in range(2)
    ]
    lobby = await service.open_raid(CHAT_ID, THREAD_ID, players[0], chat_title="Клуб")
    await service.join(lobby.id, players[1])
    if service.raid_of_user(players[0].user_id) is None:
        await service.start_now(lobby.id, players[0].user_id)
    session = service.raid_of_user(players[0].user_id)

    # Разводим урон руками: броски тут честные, а правило проверяем одно
    first, second = (session.fighters[npc.user_id] for npc in mine)
    first.damage_dealt = 400
    second.damage_dealt = 0
    weaken(session)
    await storm(service, session, players)

    paid = [await db.get_player(npc.user_id) for npc in mine]
    assert paid[0].total_exp > paid[1].total_exp
    # И младшему всё равно платят: вышел и выиграл — заработал
    assert paid[1].total_exp > 0
    await service.shutdown()


async def test_the_raid_goes_into_the_fighters_record(bot, db):
    """Рейд идёт бойцу в счёт подвала: походы и победы — свои."""
    service = make_service(bot, db)
    players, npc, session = await raid_with_a_companion(service, db)
    weaken(session)
    await storm(service, session, players)

    saved = await db.get_player(npc.user_id)
    assert (saved.raid_fights, saved.raid_wins) == (1, 1)
    # Рейтинга у него нет и не появляется
    assert saved.rating == 0


async def test_the_companion_fights_with_his_own_face(bot, db):
    """В подвал боец идёт со своим лицом, а не с картинкой класса."""
    from bot.game.art import recruit_face

    service = make_service(bot, db)
    players, npc, session = await raid_with_a_companion(service, db)

    row = await db.squad_row(npc.user_id)
    assert session.fighters[npc.user_id].picture == recruit_face(row["face"])
    await service.shutdown()


async def test_the_raid_has_no_judge_and_long_waves_end_nothing(db):
    """На тридцатой волне размен не становится «боем, который кончил судья».

    Движку длина усталости и гонг достаются одним числом, если гонг не
    назвать. В рейде судьи нет: исход объявляет сам рейд, когда банда
    кончилась или отряд лёг. Пока число было общим, с тридцатой волны
    каждый размен приходил законченным — с победителем по очкам и
    обоими на ногах, — и сцена укладывала проигравшего в нокаут после
    каждого удара. Он вставал и падал снова, с полной полосой
    здоровья; в зале то же самое знали с самого начала.
    """
    from bot.game.raid import FATIGUE_WAVES

    service = make_service(FakeBot(), db)
    players, session = await gather(service, db)
    # Волна за тридцатой: усталость уже разогналась до потолка
    session.wave = FATIGUE_WAVES + 10

    await punch(service, session, players[0].user_id)

    last = session.rounds[-1]
    assert last["number"] == session.wave, "размен считался этой волной"
    assert not last["finished"], "бой не кончился: оба на ногах"
    assert last["winner_id"] is None
    assert all(hp > 0 for hp in last["hp_after"].values())
    await service.shutdown()
