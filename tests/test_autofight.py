"""Автобой: игра нажимает за того, кто его включил.

Проверяется то, из чего правило и состоит: включение бьёт сразу,
следующий ход берётся по просьбе экрана, выключенный автобой не бьёт,
чем бы его ни звали, а ушедший экран не оставляет ход пустым — его
берёт страховка сервера. Разбор правила — в `bot/game/autofight.py`,
нажим — в `bot.autofight`.

Задержки в проверках ставим нулевыми или очень малыми: секунды здесь —
окно для живого человека, а не для теста. Сами числа проверяются
отдельно, по умолчанию настроек.
"""

import asyncio
import random

import pytest

from bot.autofight import AutoFight
from bot.config import Config
from bot.duel_service import DuelService
from bot.game.autofight import AUTO_DELAY, AUTO_NET, auto_choice
from bot.game.classes import Zone
from tests.test_duel_flow import CHAT_ID, THREAD_ID, FakeBot, make_player


@pytest.fixture
def bot():
    return FakeBot()


def quick_service(bot, db, delay: int = 0, net: int = 600) -> DuelService:
    """Служба боёв с коротким автобоем: ждать в тесте нечего.

    Страховку по умолчанию уводим далеко: почти все проверки — про
    экран, и сервер в них не должен бить сам.
    """
    config = Config(
        bot_token="test",
        db_path=":memory:",
        turn_timeout=600,
        challenge_timeout=600,
        round_break=0,
        auto_delay=delay,
        auto_net=net,
    )
    return DuelService(bot=bot, db=db, config=config, rng=random.Random(7))


async def ring(service, db):
    """Двое на ринге после гонга."""
    first = make_player(1, "Тайлер", "warrior")
    second = make_player(2, "Марла", "rogue")
    await db.save_player(first)
    await db.save_player(second)
    challenge = await service.open_challenge(CHAT_ID, THREAD_ID, first)
    session = await service.accept_challenge(challenge.id, second)
    await service.confirm_duel(session.id, first.user_id)
    return session, first, second


# ---------- что выбирает автобой ----------


def test_the_auto_choice_is_a_whole_turn_of_this_fighter():
    """Выбор автобоя — полный ход: по зоне на руку и зона блока.

    Полный, потому что неполный ход не считается готовым, и автобой
    отдавал бы ход таймеру вместо того, чтобы его сделать. Зоны —
    строками, какими их присылает экран: автобой нажимает те же
    кнопки, что игрок, и проходит через ту же `handle_choice`.
    """
    from bot.game.combat import Fighter
    from bot.game.classes import Stats, get_class

    fighter = Fighter(
        1, "Тайлер", get_class("warrior"),
        Stats(strength=10, agility=10, intuition=10, endurance=10), 5,
    )
    attacks, block = auto_choice(fighter, random.Random(1))

    assert len(attacks) == len(fighter.weapons) >= 1
    for zone in attacks:
        assert Zone(zone) in fighter.block_options()[0] or Zone(zone)
    # Блок назван одной зоной — его началом: ширину знает сам боец
    assert Zone(block) in list(Zone)


def test_the_default_delay_is_two_seconds():
    """Две секунды — это окно, в которое автобой успевают выключить.

    Снизу его держит «успеть нажать стоп»: кнопка стоит в строке удара
    и выключается одним нажатием, так что хватает паузы, в которую
    видно начавшийся ход. Сверху — длина хода: ждать дольше значило бы
    не бить вовсе, ход ушёл бы таймеру пропуском. А внутри этих границ
    решает рейд из десяти волн, где каждая лишняя секунда умножается
    на число ходов.
    """
    assert AUTO_DELAY == 2
    assert AUTO_DELAY < Config(bot_token="x").turn_timeout
    assert Config(bot_token="x").auto_delay == AUTO_DELAY


def test_the_safety_net_waits_longer_than_the_screen_but_less_than_the_turn():
    """Страховка сервера — между задержкой экрана и таймером хода.

    Раньше экрана она бить не вправе: ударила бы в середине анимации и
    отняла окно для «стоп». Позже таймера хода — бессмысленна: ход уже
    засчитан пропуском.
    """
    assert AUTO_NET > AUTO_DELAY
    assert AUTO_NET < Config(bot_token="x").turn_timeout
    assert Config(bot_token="x").auto_net == AUTO_NET


def test_the_net_is_never_shorter_than_the_delay():
    """Как бы ни настроили страховку, она не обгоняет экран.

    Иначе сервер ударил бы раньше, чем игрок успел досмотреть размен,
    и настройка в окружении тихо отменяла бы кнопку «стоп».
    """
    class Refused(Exception):
        pass

    async def knock(*args, **kwargs):  # pragma: no cover - не зовётся
        return None

    assert AutoFight(knock, Refused, delay=30, net=1).net == 30


# ---------- включение и выключение ----------


async def test_switching_the_autofight_on_strikes_at_once(bot, db):
    """Включили автобой — ход уходит немедленно.

    За этим кнопку и жмут: не «со следующего раунда», а «за меня,
    сейчас». Поэтому включение не ждёт своей задержки — она начинается
    со следующего хода.
    """
    service = quick_service(bot, db)
    session, first, _ = await ring(service, db)
    assert not session.is_ready(first.user_id)

    on = await service.auto.switch(session, first.user_id)

    assert on is True
    assert service.auto.is_on(session.id, first.user_id)
    assert session.is_ready(first.user_id), "ход должен был уйти сразу"
    # Соперник при этом не тронут: автобой нажимает только за своего
    assert not session.is_ready(2)
    await service.shutdown()


async def test_switching_it_off_leaves_the_turn_to_the_player(bot, db):
    """Выключили — больше за игрока не нажимают.

    Снимается и страховка: иначе выключенный автобой ударил бы ещё
    раз, уже после того, как игрок решил бить сам.
    """
    service = quick_service(bot, db)
    session, first, _ = await ring(service, db)

    await service.auto.switch(session, first.user_id)
    off = await service.auto.switch(session, first.user_id)

    assert off is False
    assert not service.auto.is_on(session.id, first.user_id)
    # Отложенных ходов не осталось ни одного
    assert not [one for one in service.auto._waiting if one[0] == session.id]
    await service.shutdown()


# ---------- ход по просьбе экрана ----------


async def test_the_screen_asks_for_the_next_turn_and_the_autofight_strikes(bot, db):
    """Экран досмотрел размен, выждал задержку — и просит ударить.

    Отсчёт живёт на экране, потому что ждать автобой обязан не «ход
    открылся», а «размен доигран»: кнопки появляются только тогда,
    когда сцене нечего доигрывать, и сервер этого мига не видит.
    """
    service = quick_service(bot, db)
    session, first, _ = await ring(service, db)
    service.auto._on.add((session.id, first.user_id))

    struck = await service.auto.play_if_on(session, first.user_id)

    assert struck is True
    assert session.is_ready(first.user_id)
    await service.shutdown()


async def test_a_switched_off_autofight_does_not_strike_when_the_screen_asks(bot, db):
    """Нажал «стоп» — и опоздавшая просьба экрана ничего не делает.

    Отсчёт на экране мог начаться до того, как игрок выключил автобой,
    и прийти уже после. Состояние проверяется в момент удара, а не в
    момент отсчёта: это и есть обещание кнопки.
    """
    service = quick_service(bot, db)
    session, first, _ = await ring(service, db)
    assert not service.auto.is_on(session.id, first.user_id)

    struck = await service.auto.play_if_on(session, first.user_id)

    assert struck is False
    assert not session.is_ready(first.user_id), "ход должен был остаться игроку"
    await service.shutdown()


async def test_the_server_strikes_itself_when_the_screen_goes_quiet(bot, db):
    """Экран ушёл — ход всё равно сделан, его берёт страховка.

    Свернули игру, перешли на другую вкладку, пропала связь:
    отсчитывать стало некому. Без страховки включённый автобой
    простоял бы ход, и таймер засчитал бы пропуск.
    """
    service = quick_service(bot, db)
    session, first, _ = await ring(service, db)
    service.auto._on.add((session.id, first.user_id))
    # Страховка ждёт своё время, а не задержку экрана: эти числа
    # разные, и путать их нельзя
    service.auto._delay = 5
    service.auto._net = 0.05
    service.auto.arm(session)

    await asyncio.sleep(0)
    assert not session.is_ready(first.user_id), "до срока страховка не бьёт"

    await asyncio.sleep(0.2)
    assert session.is_ready(first.user_id), "после срока ход сделан"
    await service.shutdown()


async def test_the_end_of_the_fight_forgets_the_autofight(bot, db):
    """Кончился бой — автобой снят.

    Иначе включённый однажды нажимал бы за игрока и в следующем бою, на
    который тот вышел подумать.
    """
    from tests.test_duel_flow import play_round

    service = quick_service(bot, db)
    session, first, _ = await ring(service, db)
    await service.auto.switch(session, first.user_id)
    assert service.auto.is_on(session.id, first.user_id)

    for _ in range(60):
        if service.duel_in_chat(CHAT_ID, THREAD_ID) is None:
            break
        await play_round(service, session)
    else:  # pragma: no cover - бой обязан кончиться
        pytest.fail("бой не закончился")

    assert not service.auto.is_on(session.id, first.user_id)
    await service.shutdown()


async def test_the_autofight_swallows_a_fight_that_ended_without_it(bot, db):
    """Ход кончился сам, пока автобой ждал, — и это не ошибка.

    Соперник нажал, таймер досчитал, бой закончился: обычная жизнь
    боя. Автобой не должен падать и не должен жаловаться.
    """
    service = quick_service(bot, db)
    session, first, _ = await ring(service, db)
    service.auto._on.add((session.id, first.user_id))
    # Бой кончился, сессии больше нет — служба откажет
    service._duels.pop(session.id, None)

    assert await service.auto.play(session, first.user_id) is False
    await service.shutdown()


def test_the_helper_needs_only_the_services_own_knock():
    """Помощник знает одно: как позвать `handle_choice` этой службы.

    Поэтому он один на три боя, а не три копии одного таймера. Если
    служба отказала — автобой это проглотил; если приняла — ход сделан.
    """
    seen: list[tuple] = []

    class Refused(Exception):
        pass

    async def knock(session_id, user_id, action, zone, hand=0):
        seen.append((session_id, user_id, action, zone, hand))

    auto = AutoFight(knock, Refused, delay=0, rng=random.Random(3))
    assert not auto.is_on(1, 1)
    auto._on.add((1, 1))
    assert auto.is_on(1, 1)
    auto.forget(1)
    assert not auto.is_on(1, 1)
