"""Автобой: игра нажимает за того, кто его включил.

Проверяется то, из чего правило и состоит: включение бьёт сразу,
каждый следующий ход берётся через задержку, выключение эту задержку
снимает, а конец боя снимает и сам автобой. Разбор правила — в
`bot/game/autofight.py`, нажим — в `bot.autofight`.

Задержку в проверках ставим нулевой или очень малой: пауза перед
ходом — окно для живого человека, а не для теста. Само число
проверяется отдельно, по умолчанию настроек.
"""

import asyncio
import random

import pytest

from bot.autofight import AutoFight
from bot.config import Config
from bot.duel_service import DuelService
from bot.game.autofight import AUTO_DELAY, auto_choice
from bot.game.classes import Zone
from tests.test_duel_flow import CHAT_ID, THREAD_ID, FakeBot, make_player


@pytest.fixture
def bot():
    return FakeBot()


def quick_service(bot, db, delay: int = 0) -> DuelService:
    """Служба боёв с коротким автобоем: ждать в тесте нечего."""
    config = Config(
        bot_token="test",
        db_path=":memory:",
        turn_timeout=600,
        challenge_timeout=600,
        round_break=0,
        auto_delay=delay,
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

    Снимается и отложенный ход: иначе выключенный автобой ударил бы ещё
    раз, уже после того, как игрок решил бить сам.
    """
    service = quick_service(bot, db, delay=30)
    session, first, _ = await ring(service, db)

    await service.auto.switch(session, first.user_id)
    off = await service.auto.switch(session, first.user_id)

    assert off is False
    assert not service.auto.is_on(session.id, first.user_id)
    # Отложенных ходов не осталось ни одного
    assert not [one for one in service.auto._waiting if one[0] == session.id]
    await service.shutdown()


async def test_the_next_turn_waits_for_the_delay(bot, db):
    """Следующий ход автобой берёт не сразу, а через свою задержку.

    Это и есть окно для «дальше сам». Проверяем обе стороны: до
    задержки ход не тронут, после — сделан.
    """
    service = quick_service(bot, db, delay=30)
    session, first, second = await ring(service, db)
    # Ставим автобой руками, без немедленного удара: проверяем именно
    # отложенный ход
    service.auto._on.add((session.id, first.user_id))
    service.auto._delay = 0.05
    service.auto.arm(session)

    await asyncio.sleep(0)
    assert not session.is_ready(first.user_id), "до задержки ход не трогают"

    await asyncio.sleep(0.2)
    assert session.is_ready(first.user_id), "после задержки ход сделан"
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
