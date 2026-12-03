"""Сквозной прогон дуэли через DuelService с поддельным ботом."""

import asyncio
import random
from dataclasses import replace
from dataclasses import dataclass, field

import pytest
from aiogram.exceptions import TelegramRetryAfter
from aiogram.methods import SendMessage

from bot.config import Config
from bot.duel_service import DuelError, DuelService
from bot.game.combat import MAX_MISSED_TURNS
from bot.game.classes import get_class
from bot.game.classes import Zone
from bot.game.combat import Fighter
from bot.game.equipment import Slot
from bot.game.health import FULL_REGEN_SECONDS, now_ts
from bot.game.modes import FightMode
from bot.game.economy import (
    LEVEL_CREDITS,
    MICRO_UPS_PER_LEVEL,
    RATING_START,
    UP_CREDITS,
    exp_at_up,
    exp_to_next_level,
    win_exp,
)
from bot.models import Player

CHAT_ID = -1001
THREAD_ID = 7


@dataclass
class SentMessage:
    message_id: int
    chat_id: int
    text: str
    thread_id: int | None = None
    reply_markup: object | None = None


@dataclass
class FakeBot:
    """Минимальная замена aiogram.Bot: копит отправленное и правки."""

    sent: list[SentMessage] = field(default_factory=list)
    edits: list[SentMessage] = field(default_factory=list)
    # Всё сказанное подряд: итог раунда приходит правкой панели, а не новым
    # сообщением, и по одному списку sent его уже не видно
    said: list[SentMessage] = field(default_factory=list)
    # Закрепы объявлений: (чат, сообщение)
    pinned: list[tuple[int, int]] = field(default_factory=list)
    # Тихо ли закрепляли: Telegram на закреп шлёт своё уведомление, и
    # вместе с самим объявлением их приходило два
    pins_quiet: list[bool] = field(default_factory=list)
    unpinned: list[tuple[int, int]] = field(default_factory=list)
    _next_id: int = 100

    async def send_message(self, chat_id, text, message_thread_id=None, **kwargs):
        self._next_id += 1
        message = SentMessage(
            message_id=self._next_id,
            chat_id=chat_id,
            text=text,
            thread_id=message_thread_id,
            reply_markup=kwargs.get("reply_markup"),
        )
        self.sent.append(message)
        self.said.append(message)
        return message

    # Подпись повторяет настоящую: `business_connection_id` стоит
    # третьим, и позиционный вызов уехал бы в него
    async def pin_chat_message(
        self, chat_id, message_id, business_connection_id=None,
        disable_notification=None, **kwargs
    ):
        assert business_connection_id is None, (
            "в business_connection_id уехало лишнее: закреп зовут по именам"
        )
        self.pinned.append((chat_id, message_id))
        self.pins_quiet.append(bool(disable_notification))

    # Подпись повторяет настоящую из aiogram 3, включая порядок: там на
    # втором месте `business_connection_id`, а не `message_id`. Пока
    # двойник принимал номер сообщения вторым позиционным, он
    # подтверждал вызов, который Telegram отвергал
    async def unpin_chat_message(
        self, chat_id, business_connection_id=None, message_id=None, **kwargs
    ):
        assert business_connection_id is None, (
            "номер сообщения уехал в business_connection_id: "
            "снятие закрепа зовут по именам"
        )
        self.unpinned.append((chat_id, message_id))

    async def edit_message_text(self, text, chat_id=None, message_id=None, **kwargs):
        message = SentMessage(
            message_id=message_id,
            chat_id=chat_id,
            text=text,
            reply_markup=kwargs.get("reply_markup"),
        )
        self.edits.append(message)
        self.said.append(message)
        return message

    @property
    def texts(self) -> list[str]:
        return [m.text for m in self.sent]

    @property
    def log(self) -> list[str]:
        """Лог боя целиком — и новые сообщения, и правки, по порядку."""
        return [m.text for m in self.said]


def make_player(user_id: int, nickname: str, class_code: str = "warrior") -> Player:
    fclass = get_class(class_code)
    stats = fclass.base_stats
    return Player(
        user_id=user_id,
        nickname=nickname,
        class_code=class_code,
        strength=stats.strength,
        agility=stats.agility,
        intuition=stats.intuition,
        endurance=stats.endurance,
    )


@pytest.fixture
def bot():
    return FakeBot()


def make_service(bot, db, turn_timeout: int = 600, round_break: int = 0) -> DuelService:
    """Бой без перерывов между раундами: тесты гоняют ходы подряд.

    Перерыв — это ожидание по часам, а в тестах часов нет. Отдых проверяют
    отдельные тесты, которые заводят его явно.
    """
    config = Config(
        bot_token="test",
        db_path=":memory:",
        turn_timeout=turn_timeout,
        challenge_timeout=600,
        round_break=round_break,
    )
    return DuelService(bot=bot, db=db, config=config, rng=random.Random(2024))


ZONES = ["head", "chest", "belly", "belt", "legs"]


async def choose(service: DuelService, session, user_id: int, index: int = 0) -> None:
    """Полный выбор бойца: один удар и один блок."""
    await service.handle_choice(
        session.id, user_id, "attack", ZONES[index % len(ZONES)]
    )
    await service.handle_choice(
        session.id, user_id, "block", ZONES[(index + 1) % len(ZONES)]
    )


async def play_round(service: DuelService, session) -> None:
    """Обе стороны честно выбирают удар и блок."""
    for index, user_id in enumerate(session.order):
        await choose(service, session, user_id, index)


async def force_round(service: DuelService, session) -> None:
    """Досчитать раунд принудительно — ровно это делает таймер, когда время вышло."""
    await service._resolve(session)


async def test_full_duel_from_challenge_to_result(bot, db):
    service = make_service(bot, db)
    first = make_player(1, "Тайлер", "warrior")
    second = make_player(2, "Марла", "rogue")
    await db.save_player(first)
    await db.save_player(second)

    challenge = await service.open_challenge(CHAT_ID, THREAD_ID, first)
    assert "вызывает любого желающего" in bot.texts[0]
    assert bot.sent[0].thread_id == THREAD_ID

    session = await service.accept_challenge(challenge.id, second)
    assert service.duel_in_chat(CHAT_ID, THREAD_ID) is session
    assert service.is_busy(1) and service.is_busy(2)
    assert not session.started
    assert "Вызов принят" in bot.texts[-1]

    # без подтверждения вызвавшего бой не начинается
    with pytest.raises(DuelError):
        await service.handle_choice(session.id, 1, "attack", "head")
    await service.confirm_duel(session.id, first.user_id)
    assert session.started
    assert any("Кулачный бой" in text for text in bot.texts)

    for _ in range(40):
        if service.duel_in_chat(CHAT_ID, THREAD_ID) is None:
            break
        await play_round(service, session)
    else:  # pragma: no cover
        pytest.fail("бой не закончился за 40 раундов")

    assert service.duel_in_chat(CHAT_ID, THREAD_ID) is None
    assert not service.is_busy(1) and not service.is_busy(2)

    final = bot.texts[-1]
    assert "🏆" in final or "Ничья" in final
    assert any("Раунд 1" in text for text in bot.texts)

    winner = await db.get_player(1)
    loser = await db.get_player(2)
    assert {winner.wins, loser.wins} == {0, 1}
    assert winner.wins + loser.wins == 1
    assert winner.exp + loser.exp > 0

    history = await db.recent_duels(CHAT_ID)
    assert len(history) == 1
    assert history[0]["winner_id"] in {1, 2}
    assert history[0]["rounds"] >= 1


async def test_silence_on_both_sides_ends_in_technical_draw(bot, db):
    """Молчат оба — три пропуска подряд, и судья закрывает бой ничьёй."""
    service = make_service(bot, db)
    await db.save_player(make_player(1, "Тайлер", "assassin"))
    await db.save_player(make_player(2, "Марла", "tank"))
    session = await service.start_duel(
        CHAT_ID, THREAD_ID, await db.get_player(1), await db.get_player(2)
    )

    for _ in range(MAX_MISSED_TURNS):
        await force_round(service, session)

    assert service.duel_in_chat(CHAT_ID, THREAD_ID) is None
    assert session.round_number == MAX_MISSED_TURNS
    assert any("пропуск хода" in text for text in bot.log)
    assert "перестали отвечать" in bot.texts[-1]
    # никто никого не бил — здоровье целое
    assert all(f.hp == f.max_hp for f in session.fighters.values())
    assert (await db.get_player(1)).draws == 1
    assert (await db.get_player(2)).draws == 1


async def test_silent_fighter_loses_by_technical_decision(bot, db):
    """Один бьёт, второй молчит — техпоражение молчуну."""
    service = make_service(bot, db)
    await db.save_player(make_player(1, "Тайлер", "warrior"))
    await db.save_player(make_player(2, "Марла", "warrior"))
    session = await service.start_duel(
        CHAT_ID, THREAD_ID, await db.get_player(1), await db.get_player(2)
    )

    for _ in range(MAX_MISSED_TURNS):
        await service.handle_choice(session.id, 1, "attack", "head")
        await service.handle_choice(session.id, 1, "block", "chest")
        await service.handle_choice(session.id, 1, "block", "belly")
        await force_round(service, session)

    assert service.duel_in_chat(CHAT_ID, THREAD_ID) is None
    assert session.fighters[1].missed_turns == 0
    assert session.fighters[2].missed_turns == MAX_MISSED_TURNS
    assert "Техническая победа" in bot.texts[-1]
    assert (await db.get_player(1)).wins == 1
    assert (await db.get_player(2)).losses == 1


class AlwaysWears(random.Random):
    """Кости, на которых срабатывает любой шанс.

    Износ — дело случая, и проверять его настоящими костями значит
    проверять удачу: у четырёх вещей при шансе в половину все четыре
    уцелеют в одном бою из шестнадцати. Здесь исход задан, и тест
    отвечает за правило, а не за везение.
    """

    def random(self) -> float:
        return 0.0


async def dress(db, user_id: int, *codes: str) -> list[int]:
    """Надеть на бойца вещи и вернуть их номера в инвентаре."""
    ids = []
    for code in codes:
        owned = await db.add_gear(user_id, code)
        owned.slot = owned.item.slot
        await db.save_gear(owned)
        ids.append(owned.id)
    return ids


async def wear_of(db, user_id: int) -> list[int]:
    player = await db.get_player(user_id)
    return sorted(owned.wear for owned in player.equipped)


async def test_a_draw_leaves_the_gear_alone(bot, db):
    """Ничья вещей не трогает: никто не уступил — платить не за что.

    Правило износа знает про ничью, но знать про неё должен и ринг:
    сюда исход приходил победой или поражением, ничья считалась
    поражением обоим, и двое равных уходили с потрёпанной экипировкой.
    """
    service = make_service(bot, db)
    service.rng = AlwaysWears()  # если износ и случится, то со всеми вещами
    await db.save_player(make_player(1, "Тайлер", "warrior"))
    await db.save_player(make_player(2, "Марла", "warrior"))
    await dress(db, 1, "wife_beater", "wraps")
    await dress(db, 2, "wife_beater", "wraps")
    session = await service.start_duel(
        CHAT_ID, THREAD_ID, await db.get_player(1), await db.get_player(2),
        mode=FightMode.ARMED,
    )

    for _ in range(MAX_MISSED_TURNS):  # оба молчат — техническая ничья
        await force_round(service, session)

    assert (await db.get_player(1)).draws == 1
    assert await wear_of(db, 1) == [0, 0], "ничья сносила вещи"
    assert await wear_of(db, 2) == [0, 0], "ничья сносила вещи"


async def test_the_loser_pays_with_his_gear_and_the_winner_does_not(bot, db):
    """Износ снимает поражение — и только с проигравшего."""
    service = make_service(bot, db)
    service.rng = AlwaysWears()
    await db.save_player(make_player(1, "Тайлер", "warrior"))
    await db.save_player(make_player(2, "Марла", "warrior"))
    await dress(db, 1, "wife_beater", "wraps")
    await dress(db, 2, "wife_beater", "wraps")
    session = await service.start_duel(
        CHAT_ID, THREAD_ID, await db.get_player(1), await db.get_player(2),
        mode=FightMode.ARMED,
    )

    for _ in range(MAX_MISSED_TURNS):  # второй молчит — техпоражение молчуну
        await service.handle_choice(session.id, 1, "attack", "head")
        await service.handle_choice(session.id, 1, "block", "chest")
        await force_round(service, session)

    assert (await db.get_player(1)).wins == 1
    assert await wear_of(db, 1) == [0, 0], "победа сносила вещи"
    assert await wear_of(db, 2) == [1, 1], "поражение вещей не тронуло"


async def test_a_finishing_crit_can_break_something(bot, db, monkeypatch):
    """Добивающий крит калечит: травма ложится в базу и звучит в логе.

    Бросок на травму подменяем — иначе тест проверял бы везение. Всё
    остальное настоящее: и то, что травма достаётся проигравшему, и то,
    что вместе с ней слетает экипировка.
    """
    from bot.game.classes import Zone
    from bot.game.injuries import Hurt, injury_for

    broken = injury_for(Zone.CHEST, Hurt.HEAVY)  # перелом руки, сила −20
    monkeypatch.setattr(
        "bot.game.combat.roll_injury", lambda zone, rng=None: broken
    )
    # Каждый дошедший удар — крит: иначе добивание выходит обычным, и
    # проверять было бы нечего. Сам бросок на крит настоящий
    monkeypatch.setattr("bot.game.stats.MAX_CRIT_CHANCE", 1.0)
    monkeypatch.setattr("bot.game.stats.BASE_CRIT_CHANCE", 1.0)

    service = make_service(bot, db)
    await db.save_player(make_player(1, "Тайлер", "warrior"))
    await db.save_player(make_player(2, "Марла", "warrior"))
    await dress(db, 2, "wraps")  # бинты держатся на четырёх силы
    session = await service.start_duel(
        CHAT_ID, THREAD_ID, await db.get_player(1), await db.get_player(2),
        mode=FightMode.ARMED,
    )
    # На ринг выходят здоровыми, но Марле остаётся один удар: бой должен
    # кончиться нокаутом, а не решением судьи
    session.fighters[2].hp = 4
    await fight_to_the_end(service, session)

    hurt = [
        user_id for user_id in (1, 2)
        if (await db.get_player(user_id)).injury is not None
    ]
    assert len(hurt) == 1, "травму получили оба или никто"
    loser = await db.get_player(hurt[0])
    assert loser.injury.code == "broken_arm"
    assert loser.injury.seconds_left() > 11 * 3600
    # Судья сказал об этом вслух
    assert any("перелом руки" in text for text in bot.log)
    # А выигравший цел
    winner = await db.get_player(3 - hurt[0])
    assert winner.injury is None


async def test_a_broken_fighter_loses_what_he_cannot_hold(bot, db, monkeypatch):
    """Сломанная рука не держит вещь: она уходит в рюкзак сама."""
    from bot.game.classes import Zone
    from bot.game.injuries import Hurt, injury_for

    monkeypatch.setattr(
        "bot.game.combat.roll_injury",
        lambda zone, rng=None: injury_for(Zone.CHEST, Hurt.HEAVY),
    )
    monkeypatch.setattr("bot.game.stats.MAX_CRIT_CHANCE", 1.0)
    monkeypatch.setattr("bot.game.stats.BASE_CRIT_CHANCE", 1.0)

    service = make_service(bot, db)
    for user_id, name in ((1, "Тайлер"), (2, "Марла")):
        player = make_player(user_id, name, "warrior")
        player.strength = 14  # хватает на бинты, но не после перелома
        await db.save_player(player)
        await dress(db, user_id, "wraps")
    session = await service.start_duel(
        CHAT_ID, THREAD_ID, await db.get_player(1), await db.get_player(2),
        mode=FightMode.ARMED,
    )
    session.fighters[2].hp = 4  # чтобы бой кончился нокаутом
    await fight_to_the_end(service, session)

    hurt = [
        await db.get_player(user_id)
        for user_id in (1, 2)
        if (await db.get_player(user_id)).injury is not None
    ]
    assert len(hurt) == 1, "травму получили оба или никто"
    for player in hurt:
        assert player.stats.strength < 0
        assert player.equipped == [], "бинты остались на сломанной руке"
        assert not player.can_fight(), "с минусовой силой драться нельзя"


async def test_missed_turn_counter_resets_after_any_press(bot, db):
    service = make_service(bot, db)
    await db.save_player(make_player(1, "Тайлер", "warrior"))
    await db.save_player(make_player(2, "Марла", "warrior"))
    session = await service.start_duel(
        CHAT_ID, THREAD_ID, await db.get_player(1), await db.get_player(2)
    )

    # соперник каждый раунд что-то нажимает, молчит только первый боец
    for _ in range(2):
        await service.handle_choice(session.id, 2, "block", "head")
        await force_round(service, session)
    assert session.fighters[1].missed_turns == 2
    assert session.fighters[2].missed_turns == 0
    assert "пропусков подряд 2" in bot.texts[-1]  # предупреждение под табло

    await service.handle_choice(session.id, 1, "block", "head")
    await service.handle_choice(session.id, 2, "block", "head")
    await force_round(service, session)
    assert session.fighters[1].missed_turns == 0
    assert service.duel_in_chat(CHAT_ID, THREAD_ID) is not None


async def test_partial_choice_goes_into_the_round_as_is(bot, db):
    """Выбрал только блоки — не бьёшь, но и пропуска хода нет."""
    service = make_service(bot, db)
    await db.save_player(make_player(1, "Тайлер", "warrior"))
    await db.save_player(make_player(2, "Марла", "warrior"))
    session = await service.start_duel(
        CHAT_ID, THREAD_ID, await db.get_player(1), await db.get_player(2)
    )
    opponent_hp = session.fighters[2].hp

    await service.handle_choice(session.id, 1, "block", "head")
    await force_round(service, session)

    assert session.fighters[1].missed_turns == 0
    assert session.fighters[2].hp == opponent_hp  # удара не было
    assert any(
        "бить не стал" in text or "глухую оборону" in text or "только защищается" in text
        for text in bot.log
    )


async def test_surrender_is_gone(bot, db):
    """Сдаться больше нельзя: ни кнопки, ни метода."""
    service = make_service(bot, db)
    await db.save_player(make_player(1, "Тайлер"))
    await db.save_player(make_player(2, "Марла"))
    session = await service.start_duel(
        CHAT_ID, THREAD_ID, await db.get_player(1), await db.get_player(2)
    )
    assert not hasattr(service, "give_up")
    with pytest.raises(DuelError):
        await service.handle_choice(session.id, 1, "giveup", "")
    with pytest.raises(DuelError):  # мусорная зона из старой кнопки
        await service.handle_choice(session.id, 1, "attack", "nose")
    assert service.duel_in_chat(CHAT_ID, THREAD_ID) is session


async def test_choice_is_private_and_toggleable(bot, db):
    service = make_service(bot, db)
    await db.save_player(make_player(1, "Тайлер", "warrior"))
    await db.save_player(make_player(2, "Марла", "warrior"))
    session = await service.start_duel(
        CHAT_ID, THREAD_ID, await db.get_player(1), await db.get_player(2)
    )

    hint = await service.handle_choice(session.id, 1, "attack", "head")
    assert "голова" in hint
    assert "Осталось выбрать блок" in hint

    hint = await service.handle_choice(session.id, 1, "block", "chest")
    assert "Корпус + живот" in hint  # блок закрывает смежные зоны
    assert session.is_ready(1)

    # новый блок заменяет прежний целиком
    hint = await service.handle_choice(session.id, 1, "block", "legs")
    assert "Ноги + голова" in hint
    assert session.choice_of(1).block == (Zone.LEGS, Zone.HEAD)


async def test_outsider_cannot_press_buttons(bot, db):
    service = make_service(bot, db)
    await db.save_player(make_player(1, "Тайлер"))
    await db.save_player(make_player(2, "Марла"))
    session = await service.start_duel(
        CHAT_ID, THREAD_ID, await db.get_player(1), await db.get_player(2)
    )
    with pytest.raises(DuelError):
        await service.handle_choice(session.id, 999, "attack", "head")


async def test_one_ring_one_pair(bot, db):
    service = make_service(bot, db)
    await db.save_player(make_player(1, "Тайлер"))
    await db.save_player(make_player(2, "Марла"))
    await db.save_player(make_player(3, "Боб"))
    await service.start_duel(
        CHAT_ID, THREAD_ID, await db.get_player(1), await db.get_player(2)
    )
    with pytest.raises(DuelError):
        await service.open_challenge(CHAT_ID, THREAD_ID, await db.get_player(3))


async def test_cannot_accept_own_challenge(bot, db):
    service = make_service(bot, db)
    await db.save_player(make_player(1, "Тайлер"))
    challenge = await service.open_challenge(
        CHAT_ID, THREAD_ID, await db.get_player(1)
    )
    with pytest.raises(DuelError):
        await service.accept_challenge(challenge.id, await db.get_player(1))
    await service.shutdown()


async def test_targeted_challenge_rejects_strangers(bot, db):
    service = make_service(bot, db)
    await db.save_player(make_player(1, "Тайлер"))
    await db.save_player(make_player(2, "Марла"))
    await db.save_player(make_player(3, "Боб"))
    challenge = await service.open_challenge(
        CHAT_ID, THREAD_ID, await db.get_player(1), await db.get_player(2)
    )
    with pytest.raises(DuelError):
        await service.accept_challenge(challenge.id, await db.get_player(3))
    session = await service.accept_challenge(challenge.id, await db.get_player(2))
    assert set(session.fighters) == {1, 2}


async def test_challenge_can_be_cancelled(bot, db):
    service = make_service(bot, db)
    await db.save_player(make_player(1, "Тайлер"))
    challenge = await service.open_challenge(CHAT_ID, THREAD_ID, await db.get_player(1))
    with pytest.raises(DuelError):
        await service.cancel_challenge(challenge.id, 2)
    await service.cancel_challenge(challenge.id, 1)
    assert not service.is_busy(1)
    assert "передумал" in bot.edits[-1].text


async def test_accepting_while_having_own_challenge_withdraws_it(bot, db):
    """Двое кинули вызов одновременно — один принимает, свой вызов снимается."""
    service = make_service(bot, db)
    await db.save_player(make_player(1, "Тайлер"))
    await db.save_player(make_player(2, "Марла"))

    first = await service.open_challenge(CHAT_ID, THREAD_ID, await db.get_player(1))
    second = await service.open_challenge(CHAT_ID, None, await db.get_player(2))

    session = await service.accept_challenge(first.id, await db.get_player(2))
    assert set(session.fighters) == {1, 2}
    assert any("снят" in edit.text for edit in bot.edits)
    with pytest.raises(DuelError):
        await service.accept_challenge(second.id, await db.get_player(1))


# ---------- экономика ----------


async def heal_everyone(db, *user_ids: int) -> None:
    """Отмотать восстановление: боец выходит на следующий бой свежим.

    Запас восстанавливаем и травму снимаем. Травму — потому, что
    `heal_full` её не трогает, а на ринг с ней не выпускают вовсе: если
    травма увела характеристику в минус, боец «калека»
    (`Player.crippled`), и `start_duel` отказывает. Помощник для того и
    есть, чтобы следующий бой начался, и без снятия травмы серия из
    трёх боёв разваливалась на третьем — ровно это и случилось, когда
    правило доли добавило критов, а с ними и травм.
    """
    for user_id in user_ids:
        player = await db.get_player(user_id)
        player.heal_full()
        await db.save_player(player)
        # Травма живёт своей таблицей, и `save_player` её не пишет:
        # снять её можно только так
        await db.drop_injury(user_id)


async def fight_to_the_end(service: DuelService, session) -> None:
    for _ in range(40):
        if service.duel_in_chat(session.chat_id, session.thread_id) is None:
            return
        await play_round(service, session)
    raise AssertionError("бой не закончился за 40 раундов")


def earned_credits(player) -> int:
    """Сколько кредитов боец должен был получить за апы и уровни — и только."""
    ups = (player.level - 1) * MICRO_UPS_PER_LEVEL + player.micro_ups
    return ups * UP_CREDITS + (player.level - 1) * LEVEL_CREDITS


async def test_only_the_winner_gets_exp_and_the_ring_pays_no_credits(bot, db):
    service = make_service(bot, db)
    await db.save_player(make_player(1, "Тайлер", "warrior"))
    await db.save_player(make_player(2, "Марла", "rogue"))
    session = await service.start_duel(
        CHAT_ID, THREAD_ID, await db.get_player(1), await db.get_player(2)
    )
    await fight_to_the_end(service, session)

    first, second = await db.get_player(1), await db.get_player(2)
    winner, loser = (first, second) if first.wins else (second, first)

    assert winner.total_exp > 0
    # за сам бой денег нет: кредиты только те, что дали апы и уровни
    assert winner.credits == earned_credits(winner)
    assert winner.rating > RATING_START
    # проигравшему — ни опыта, ни кредитов, только минус в рейтинге
    assert loser.total_exp == 0
    assert loser.credits == 0
    assert loser.rating < RATING_START
    assert winner.rating - RATING_START == RATING_START - loser.rating


async def test_exp_depends_on_how_tough_the_opponent_was(bot, db):
    """Прибавку за урон в дуэли даёт запас здоровья соперника, а не удар.

    Победа означает, что боец снял с соперника все его ХП, поэтому
    отношение упирается в сами ХП: пять процентов сверху достаются тому,
    чей соперник был крепче, и ничего — тому, кто бил слабейшего. Сколько
    раз при этом махнули рукой, значения не имеет.
    """
    await db.save_player(make_player(1, "Тайлер", "warrior"))
    fighter = Fighter.from_player(await db.get_player(1))
    mine = fighter.max_hp

    # Соперник слабее — ровно ставка, даже если урона насыпали вдвое
    assert win_exp(mine * 2, 1, 1, mine + mine // 2, 2) == win_exp(
        mine, 1, 1, mine + mine // 2, 2
    )
    # Соперник крепче — прибавка, но не больше пяти процентов
    tough = win_exp(mine * 2, 1, 1, mine + mine * 2, 2)
    assert tough > win_exp(mine, 1, 1, mine + mine, 2)


async def test_the_rate_follows_the_older_of_the_two(bot, db):
    """Ставка берётся по старшему, но не ниже своей и не выше плюс двух."""
    # Соперник старше — платят по его ставке, пока дотягиваемся
    assert win_exp(60, 1, 3, 200, 2) > win_exp(60, 1, 1, 200, 2)
    # Дальше двух ступеней ставка не растёт
    assert win_exp(60, 1, 14, 200, 2) == win_exp(60, 1, 3, 200, 2)
    # А над младшим платят по своей, а не по его: наказывать за вызов
    # слабого не за что, но и приплачивать не за что тоже
    assert win_exp(60, 5, 1, 200, 2) == win_exp(60, 5, 5, 200, 2)


async def test_a_draw_leaves_the_rating_where_it_was(bot, db):
    """Ничья не двигает рейтинг: никто не уступил — наказывать не за что.

    Раньше ничья шла поражением обоим, и двое равных бойцов уходили с ринга
    беднее, чем пришли.
    """
    service = make_service(bot, db)
    await db.save_player(make_player(1, "Тайлер", "warrior"))
    await db.save_player(make_player(2, "Марла", "warrior"))
    session = await service.start_duel(
        CHAT_ID, THREAD_ID, await db.get_player(1), await db.get_player(2)
    )
    for _ in range(MAX_MISSED_TURNS):  # оба молчат — техническая ничья
        await force_round(service, session)

    for user_id in (1, 2):
        player = await db.get_player(user_id)
        assert player.draws == 1
        assert player.total_exp == 0
        assert player.credits == 0
        assert player.rating == RATING_START

    rewards = next(text for text in bot.log if "Итоги" in text)
    assert "без изменений" in rewards and "(−" not in rewards


async def test_repeat_fights_pay_less(bot, db):
    """Повторные бои той же пары за сутки: 100%, 80%, 60% и дальше 50%.

    Прежде со второго боя срезали вдвое, а с третьего отдавали пятую
    часть — то есть качаться вдвоём было нельзя вовсе. Теперь спуск
    плавный, и дно у него на половине: фарм одного соперника невыгоден,
    но и обычный вечер с одним спарринг-партнёром не обнуляется.
    """
    from bot.game.economy import REPEAT_SHARES

    service = make_service(bot, db)
    await db.save_player(make_player(1, "Тайлер", "warrior"))
    await db.save_player(make_player(2, "Марла", "warrior"))

    gains = []
    for _ in range(len(REPEAT_SHARES) + 1):
        await heal_everyone(db, 1, 2)  # между боями бойцы успевают отлежаться
        before = await db.get_player(1)
        session = await service.start_duel(
            CHAT_ID, THREAD_ID, await db.get_player(1), await db.get_player(2)
        )
        # первый боец бьёт, второй молчит: исход предсказуем
        for _ in range(MAX_MISSED_TURNS):
            await service.handle_choice(session.id, 1, "attack", "head")
            await service.handle_choice(session.id, 1, "block", "chest")
            await service.handle_choice(session.id, 1, "block", "belly")
            await force_round(service, session)
        after = await db.get_player(1)
        gains.append(after.total_exp - before.total_exp)

    assert (await db.get_player(1)).wins == len(gains)
    # Ставка между боями не меняется — значит, доли видны прямо в опыте
    full = gains[0]
    for index, share in enumerate(REPEAT_SHARES):
        assert gains[index] == pytest.approx(full * share, abs=2), index
    # Пятый бой стоит столько же, сколько четвёртый: ниже дна не падают
    assert gains[-1] == gains[len(REPEAT_SHARES) - 1]


async def test_rewards_block_is_shown_in_the_thread(bot, db):
    service = make_service(bot, db)
    await db.save_player(make_player(1, "Тайлер", "warrior"))
    await db.save_player(make_player(2, "Марла", "rogue"))
    session = await service.start_duel(
        CHAT_ID, THREAD_ID, await db.get_player(1), await db.get_player(2)
    )
    await fight_to_the_end(service, session)

    final = bot.texts[-1]
    assert "📊" in final
    assert "опыта" in final and "рейтинг" in final
    assert "получено 0 опыта" in final  # строка проигравшего
    # Урон — первым: по нему судья и решает бой, дошедший до последнего гонга
    assert "Нанесено урона" in final
    assert "всего" not in final  # кошелёк целиком в итог боя не пишем


async def test_rating_transfer_stays_symmetric_when_the_winner_levels_up(bot, db):
    """Уровень, взятый в этом же бою, не должен менять цену рейтинга."""
    service = make_service(bot, db)
    almost = make_player(1, "Тайлер", "warrior")
    almost.exp = exp_to_next_level(1) - 1  # следующая победа даст уровень
    await db.save_player(almost)
    await db.save_player(make_player(2, "Марла", "warrior"))

    session = await service.start_duel(
        CHAT_ID, THREAD_ID, await db.get_player(1), await db.get_player(2)
    )
    for _ in range(MAX_MISSED_TURNS):
        await service.handle_choice(session.id, 1, "attack", "head")
        await service.handle_choice(session.id, 1, "block", "chest")
        await service.handle_choice(session.id, 1, "block", "belly")
        await force_round(service, session)

    winner, loser = await db.get_player(1), await db.get_player(2)
    assert winner.level == 2  # уровень действительно взят
    assert winner.rating - RATING_START == RATING_START - loser.rating


# ---------- здоровье между боями ----------


async def test_hp_carries_over_to_the_next_fight(bot, db):
    """После боя здоровье сохраняется, а не откатывается к полному."""
    service = make_service(bot, db)
    await db.save_player(make_player(1, "Тайлер", "warrior"))
    await db.save_player(make_player(2, "Марла", "rogue"))
    session = await service.start_duel(
        CHAT_ID, THREAD_ID, await db.get_player(1), await db.get_player(2)
    )
    await fight_to_the_end(service, session)

    for user_id in (1, 2):
        player = await db.get_player(user_id)
        assert player.hp == session.fighters[user_id].hp
        assert player.hp_at > 0
    # проигравший лежит на нуле
    loser = next(f for f in session.fighters.values() if f.hp == 0)
    assert (await db.get_player(loser.user_id)).hp == 0


async def test_beaten_fighter_cannot_start_a_new_duel(bot, db):
    service = make_service(bot, db)
    beaten = make_player(1, "Тайлер", "warrior")
    beaten.set_hp(1)  # только что получил по лицу
    await db.save_player(beaten)
    await db.save_player(make_player(2, "Марла", "rogue"))

    with pytest.raises(DuelError) as error:
        await service.open_challenge(CHAT_ID, THREAD_ID, await db.get_player(1))
    assert "не в форме" in str(error.value)
    assert "🔴" in str(error.value)
    assert not service.is_busy(1)


async def test_beaten_fighter_cannot_be_challenged_or_accept(bot, db):
    service = make_service(bot, db)
    await db.save_player(make_player(1, "Тайлер", "warrior"))
    beaten = make_player(2, "Марла", "rogue")
    beaten.set_hp(int(beaten.max_hp * 0.5))  # жёлтая зона
    await db.save_player(beaten)

    # адресный вызов отклоняется сразу
    with pytest.raises(DuelError) as error:
        await service.open_challenge(
            CHAT_ID, THREAD_ID, await db.get_player(1), await db.get_player(2)
        )
    assert "🟡" in str(error.value)

    # и открытый вызов принять тоже нельзя
    challenge = await service.open_challenge(
        CHAT_ID, THREAD_ID, await db.get_player(1)
    )
    with pytest.raises(DuelError):
        await service.accept_challenge(challenge.id, await db.get_player(2))
    assert service.duel_in_chat(CHAT_ID, THREAD_ID) is None


async def test_scratched_fighter_enters_the_ring_with_what_is_left(bot, db):
    """Зелёная зона пускает в бой, но здоровье в бою — неполное."""
    service = make_service(bot, db)
    scratched = make_player(1, "Тайлер", "warrior")
    partial = int(scratched.max_hp * 0.85)
    scratched.set_hp(partial)
    await db.save_player(scratched)
    await db.save_player(make_player(2, "Марла", "rogue"))

    session = await service.start_duel(
        CHAT_ID, THREAD_ID, await db.get_player(1), await db.get_player(2)
    )
    assert session.fighters[1].hp == partial
    assert session.fighters[1].hp < session.fighters[1].max_hp
    assert session.fighters[2].hp == session.fighters[2].max_hp
    assert any("не долечился" in text for text in bot.texts)  # интро предупреждает


async def test_healed_fighter_is_allowed_again(bot, db):
    service = make_service(bot, db)
    beaten = make_player(1, "Тайлер", "warrior")
    beaten.set_hp(0, now=now_ts() - FULL_REGEN_SECONDS)  # отлежался десять минут
    await db.save_player(beaten)
    await db.save_player(make_player(2, "Марла", "rogue"))

    player = await db.get_player(1)
    assert player.current_hp() == player.max_hp
    challenge = await service.open_challenge(CHAT_ID, THREAD_ID, player)
    session = await service.accept_challenge(challenge.id, await db.get_player(2))
    await service.confirm_duel(session.id, 1)
    assert session.fighters[1].hp == session.fighters[1].max_hp


# ---------- стойка перед боем ----------


async def test_challenger_can_walk_away_after_seeing_the_opponent(bot, db):
    """Посмотрел на соперника, испугался — разошлись без боя."""
    service = make_service(bot, db)
    await db.save_player(make_player(1, "Тайлер", "warrior"))
    await db.save_player(make_player(2, "Марла", "assassin"))

    challenge = await service.open_challenge(
        CHAT_ID, THREAD_ID, await db.get_player(1)
    )
    session = await service.accept_challenge(challenge.id, await db.get_player(2))
    assert not session.started
    # карточка показывает, с кем предстоит драться
    card = bot.texts[-1]
    assert "Марла" in card and "Ассасин" in card and "рейтинг" in card

    await service.decline_duel(session.id, 1)
    assert service.duel_in_chat(CHAT_ID, THREAD_ID) is None
    assert not service.is_busy(1) and not service.is_busy(2)
    assert "отказывается от боя" in bot.edits[-1].text
    # несостоявшийся бой не пишется в статистику
    assert (await db.get_player(1)).fights == 0


async def test_opponent_may_also_back_out(bot, db):
    service = make_service(bot, db)
    await db.save_player(make_player(1, "Тайлер"))
    await db.save_player(make_player(2, "Марла"))
    challenge = await service.open_challenge(
        CHAT_ID, THREAD_ID, await db.get_player(1)
    )
    session = await service.accept_challenge(challenge.id, await db.get_player(2))
    await service.decline_duel(session.id, 2)
    assert service.duel_in_chat(CHAT_ID, THREAD_ID) is None


async def test_only_the_challenger_gives_the_gong(bot, db):
    service = make_service(bot, db)
    await db.save_player(make_player(1, "Тайлер"))
    await db.save_player(make_player(2, "Марла"))
    challenge = await service.open_challenge(
        CHAT_ID, THREAD_ID, await db.get_player(1)
    )
    session = await service.accept_challenge(challenge.id, await db.get_player(2))

    with pytest.raises(DuelError):
        await service.confirm_duel(session.id, 2)
    with pytest.raises(DuelError):
        await service.confirm_duel(session.id, 999)
    assert not session.started

    await service.confirm_duel(session.id, 1)
    assert session.started
    with pytest.raises(DuelError):  # второй раз гонга не будет
        await service.confirm_duel(session.id, 1)


async def test_standoff_frees_the_ring_when_nobody_decides(bot, db):
    service = make_service(bot, db)
    service.config = replace(service.config, challenge_timeout=0)
    await db.save_player(make_player(1, "Тайлер"))
    await db.save_player(make_player(2, "Марла"))
    session = await service.open_standoff(
        CHAT_ID, THREAD_ID, await db.get_player(1), await db.get_player(2)
    )
    for _ in range(200):
        if service.duel_in_chat(CHAT_ID, THREAD_ID) is None:
            break
        await asyncio.sleep(0)
    assert not session.started
    assert service.duel_in_chat(CHAT_ID, THREAD_ID) is None
    assert "не состоялся" in bot.edits[-1].text


# ---------- как это читается в ветке ----------


async def test_round_report_speaks_the_new_language(bot, db):
    service = make_service(bot, db)
    await db.save_player(make_player(1, "Victor", "warrior"))
    await db.save_player(make_player(2, "Евгений The One", "warrior"))
    session = await service.start_duel(
        CHAT_ID, THREAD_ID, await db.get_player(1), await db.get_player(2)
    )
    for _ in range(6):
        if service.duel_in_chat(CHAT_ID, THREAD_ID) is None:
            break
        await play_round(service, session)

    rounds = [text for text in bot.log if text.startswith("<b>⚔️ Раунд")]
    assert rounds
    body = "\n".join(rounds)
    assert "кулаком" in body  # без оружия бьют кулаком
    assert any(mark in body for mark in ("👊", "🛡", "🤸", "🥊", "🩸"))
    # полоски здоровья остались в панели, в отчёте только цифры
    assert "▰" not in body
    assert "[" in body and "]" in body


# ---------- лимиты Telegram ----------


class FloodyBot(FakeBot):
    """Telegram, который упирается в флуд-контроль.

    Правки он отвергает всегда, а первую отправку каждого сообщения —
    один раз. Ровно на этом бой раньше вставал намертво.
    """

    def __init__(self) -> None:
        super().__init__()
        self.refused_sends = 0
        self.refused_edits = 0

    def _flood(self):
        return TelegramRetryAfter(
            method=SendMessage(chat_id=1, text="x"),
            message="Flood control exceeded",
            retry_after=0,
        )

    async def send_message(self, chat_id, text, message_thread_id=None, **kwargs):
        if self.refused_sends < 1:
            self.refused_sends += 1
            raise self._flood()
        return await super().send_message(chat_id, text, message_thread_id, **kwargs)

    async def edit_message_text(self, text, chat_id=None, message_id=None, **kwargs):
        self.refused_edits += 1
        raise self._flood()


async def test_flood_control_does_not_freeze_the_duel(db):
    """Раунд должен доигрываться, даже когда Telegram просит подождать."""
    bot = FloodyBot()
    service = make_service(bot, db)
    await db.save_player(make_player(1, "Тайлер", "warrior"))
    await db.save_player(make_player(2, "Марла", "warrior"))

    session = await service.start_duel(
        CHAT_ID, THREAD_ID, await db.get_player(1), await db.get_player(2)
    )
    assert bot.refused_sends == 1  # первую отправку Telegram отверг

    for _ in range(40):
        if service.duel_in_chat(CHAT_ID, THREAD_ID) is None:
            break
        await play_round(service, session)

    assert bot.refused_edits > 0  # правки действительно отвергались
    assert service.duel_in_chat(CHAT_ID, THREAD_ID) is None  # но бой дошёл до конца
    assert any("🏆" in text or "Ничья" in text for text in bot.texts)
    winner = await db.get_player(1)
    loser = await db.get_player(2)
    assert winner.fights == 1 and loser.fights == 1


async def test_panel_is_one_for_both_fighters(bot, db):
    service = make_service(bot, db)
    await db.save_player(make_player(1, "Тайлер", "tank"))
    await db.save_player(make_player(2, "Марла", "rogue"))
    session = await service.start_duel(
        CHAT_ID, THREAD_ID, await db.get_player(1), await db.get_player(2)
    )

    assert session.panel == "👊"  # кулаки у обоих
    # панель одна: за раунд ушло приглашение и ничего больше
    prompts = [m for m in bot.sent if m.reply_markup is not None]
    assert len(prompts) == 1
    assert session.prompt_message_id == prompts[0].message_id


async def test_every_name_in_the_fight_log_opens_the_card(bot, db):
    """Имя бойца кликабельно везде: вызов, стойка, панель раунда, удары, итог."""
    import re

    from bot.game.links import links

    links.configure("vegasfightclub_bot", "card")
    try:
        service = make_service(bot, db)
        await db.save_player(make_player(1, "Тайлер", "warrior"))
        await db.save_player(make_player(2, "Марла", "rogue"))

        await service.open_challenge(CHAT_ID, THREAD_ID, await db.get_player(1))
        session = await service.start_duel(
            CHAT_ID, THREAD_ID, await db.get_player(1), await db.get_player(2)
        )
        await fight_to_the_end(service, session)

        links_by_id = {
            user_id: f'href="https://t.me/vegasfightclub_bot/card?startapp={user_id}"'
            for user_id in (1, 2)
        }
        named = [
            text
            for text in bot.texts
            if "Тайлер" in text or "Марла" in text
        ]
        assert named, "в логе боя вообще нет имён"
        # подсказка про свободные очки ведёт в ту же карточку, но имени в ней
        # нет — иначе счёт ссылок и имён не сойдётся
        hint = re.compile(r"<a href=\"[^\"]+\">карточке бойца</a>")
        # табло раунда идёт моноширинным блоком: ссылке внутри такого блока
        # Telegram жить не даёт, поэтому имена там намеренно без ссылок
        board = re.compile(r"<pre>.*?</pre>", re.S)
        for text in named:
            bare = hint.sub("", board.sub("", text))
            for user_id, name in ((1, "Тайлер"), (2, "Марла")):
                # каждое упоминание имени должно быть завёрнуто в ссылку
                assert bare.count(name) == bare.count(links_by_id[user_id]), (
                    f"имя {name} где-то без ссылки на карточку: {text[:160]}"
                )
    finally:
        links.configure("", "")


# ---------- бой с оружием доходит до ринга боем с оружием ----------


async def armed_pair(db):
    """Двое с оружием в руках, готовые к /fight."""
    from bot.game.classes import Stats
    from bot.inventory_service import buy, equip

    from bot.game.equipment import get_item
    from bot.game.mastery import required_for

    # Вещи живые, с прилавка: снятую купить нельзя, и фикстура на этом
    # падала, когда владелец убрал из игры выкидуху
    players = []
    for user_id, nickname, code in ((1, "Тайлер", "pipe"), (2, "Марла", "awl")):
        player = make_player(user_id, nickname)
        player.level = 6
        player.credits = 800
        # Проворства ровно под требование строительного ножа четвёртой
        # ступени: нож колющий, то есть вид трикстера, и спрашивает
        # проворство — пятнадцать с правок 30 ноября
        player.apply_stats(Stats(strength=16, agility=15, intuition=14, endurance=14))
        # Владение под своё оружие: без очков вещь не наденется вовсе, а
        # проверки ниже про бой с оружием, а не про раздачу очков
        item = get_item(code)
        player.mastery = {item.family: required_for(item.level_required)}
        await db.save_player(player)
        owned = await buy(db, player, code)
        await equip(db, player, owned.id)
        players.append(await db.get_player(user_id))
    return players


async def test_an_armed_challenge_stays_armed_all_the_way_to_the_gong(bot, db):
    """Вызов, стойка и выход на ринг — везде бой с оружием.

    Карточка стойки перерисовывается трижды, и режим у неё в умолчании
    кулачный: стоило забыть его на подтверждении, и бойцы выходили на ринг
    «без вещей» — с уроном без оружия и подписью про раздевалку, хотя дрались
    как раз надетым.
    """
    first, second = await armed_pair(db)

    challenge = await service_armed(bot, db, first, second)
    service, session = challenge
    await service.confirm_duel(session.id, first.user_id)

    call = bot.texts[0]
    assert "на бой с оружием" in call and "кулачный" not in call

    card = bot.edits[-1].text
    assert "Вызов принят. Бой с оружием." in card

    intro = next(text for text in bot.texts if "Бойцовский клуб." in text)
    assert "Бой с оружием" in intro
    assert "Дерутся тем, что надето." in intro
    assert "раздевалке" not in intro

    # и оружие никуда не делось: оно на бойце, а не в рюкзаке
    weapon = (await db.get_player(1)).gear_in_slot(Slot.WEAPON)
    assert weapon is not None and weapon.code == "pipe"


async def service_armed(bot, db, first, second):
    service = make_service(bot, db)
    challenge = await service.open_challenge(
        CHAT_ID, THREAD_ID, first, second, "Клуб", FightMode.ARMED
    )
    session = await service.accept_challenge(challenge.id, second)
    return service, session


async def test_walking_away_from_an_armed_fight_says_so_too(bot, db):
    """Отказ и просроченная стойка тоже не переобувают бойцов в кулаки."""
    first, second = await armed_pair(db)
    service, session = await service_armed(bot, db, first, second)

    await service.decline_duel(session.id, first.user_id)

    card = bot.edits[-1].text
    assert "Вызов принят. Бой с оружием." in card
    assert "отказывается от боя" in card


async def test_the_ring_sends_the_winner_to_the_card_and_not_to_a_command(bot, db):
    """В ветке боя команды не работают — за очками зовём в карточку.

    Раньше строка кончалась на «— /upgrade», и люди пробовали набрать это
    прямо на ринге: команды бота слушает личка, а не группа.
    """
    from bot.game.links import links
    from bot.game.narrator import upgrade_hint

    service = make_service(bot, db)
    # До первого апа боец не дотягивает одного опыта: любая победа его
    # даст, и в итогах появится строка про очко
    almost = make_player(1, "Тайлер", "warrior")
    almost.exp = exp_at_up(1, 1) - 1
    await db.save_player(almost)
    await db.save_player(make_player(2, "Марла", "rogue"))

    was = (links.bot_username, links.miniapp_name, links.main_app)
    links.configure("vegasfightclub_bot", "card")
    try:
        session = await service.start_duel(CHAT_ID, THREAD_ID, *[
            await db.get_player(uid) for uid in (1, 2)
        ])
        await fight_to_the_end(service, session)

        rewards = next(text for text in bot.texts if "Итоги" in text)
        assert "получает" in rewards or "уровень" in rewards
        assert "/upgrade" not in rewards, "в ветке боя это не наберёшь"
        assert "карточке бойца" in rewards

        # а без настроенного мини-аппа честно зовём в личку
        links.configure("", "", False)
        assert "/upgrade" in upgrade_hint(await db.get_player(1))
    finally:
        links.configure(*was)


# ---------- боксёрские раунды и перерывы ----------


async def three_turns(service, session) -> None:
    """Отбоксировать раунд целиком — три хода."""
    from bot.game.combat import TURNS_PER_ROUND

    for _ in range(TURNS_PER_ROUND):
        await play_round(service, session)


async def test_after_three_turns_the_judge_sends_them_to_the_corners(bot, db):
    """Раунд — три удара, дальше гонг и минута отдыха."""
    service = make_service(bot, db, round_break=60)
    await db.save_player(make_player(1, "Тайлер", "tank"))
    await db.save_player(make_player(2, "Марла", "tank"))
    session = await service.start_duel(
        CHAT_ID, THREAD_ID, await db.get_player(1), await db.get_player(2)
    )

    await three_turns(service, session)

    gong = bot.log[-1]
    # Без «из скольких»: потолка у боя нет, и «Раунд 7 из 6» читалось бы
    # как ошибка, а «из бесконечности» — как шутка
    assert "Раунд 1 окончен" in gong
    assert " из " not in gong.split("окончен")[0]
    assert "Отдых минута" in gong and "на раунд 2" in gong
    # следующий удар не начался: бойцы в углах
    assert session.round_number == 3
    assert session.prompt_message_id is None
    await service.shutdown()


async def test_the_next_round_starts_when_the_rest_is_over(bot, db):
    """Перерыв кончился — судья зовёт на новый раунд сам."""
    service = make_service(bot, db, round_break=60)
    await db.save_player(make_player(1, "Тайлер", "tank"))
    await db.save_player(make_player(2, "Марла", "tank"))
    session = await service.start_duel(
        CHAT_ID, THREAD_ID, await db.get_player(1), await db.get_player(2)
    )
    await three_turns(service, session)

    # прогоняем отдых, не дожидаясь настоящей минуты
    session.timer.cancel()
    await service._start_round(session)

    assert session.round_number == 4
    assert "Раунд 2, удар 1 из 3" in bot.log[-1]
    assert session.prompt_message_id is not None
    await service.shutdown()


async def test_a_knockout_in_the_third_turn_skips_the_break(bot, db):
    """Бой кончился — по углам никого не разводят."""
    service = make_service(bot, db, round_break=60)
    await db.save_player(make_player(1, "Тайлер", "assassin"))
    await db.save_player(make_player(2, "Марла", "assassin"))
    session = await service.start_duel(
        CHAT_ID, THREAD_ID, await db.get_player(1), await db.get_player(2)
    )
    session.fighters[2].hp = 1

    await play_round(service, session)

    assert service.duel_in_chat(CHAT_ID, THREAD_ID) is None
    # Ищем именно гонг в конце раунда: слово «окончен» стоит и в словах
    # судьи о нокауте, и раньше проверка ловила их заодно
    assert not any("Судья разводит по углам" in text for text in bot.log)
    assert not any("Гонг! Раунд" in text for text in bot.log)
    await service.shutdown()


async def test_a_duel_does_not_stop_at_the_old_gong(bot, db):
    """Дуэль идёт до победы: на бывшем финальном гонге она ещё идёт.

    Раньше бой обрывался на шестом раунде (на кулаках) или девятом (с
    оружием), и выигрывал тот, кто успел больше нанести, — а не тот, кто
    довёл дело до конца. Теперь судьи нет.
    """
    from bot.game.combat import MAX_TURNS

    service = make_service(bot, db)
    await db.save_player(make_player(1, "Тайлер", "tank"))
    await db.save_player(make_player(2, "Марла", "tank"))
    session = await service.start_duel(
        CHAT_ID, THREAD_ID, await db.get_player(1), await db.get_player(2)
    )
    # Запас здоровья такой, что нокаута на этом отрезке не случится
    session.fighters[1].hp = session.fighters[2].hp = 100_000
    for _ in range(MAX_TURNS + 6):
        assert service.duel_in_chat(CHAT_ID, THREAD_ID) is not None, (
            f"бой кончился на {session.round_number}-м ходу"
        )
        await service.handle_choice(session.id, 1, "attack", "belly")
        await service.handle_choice(session.id, 1, "block", "legs")
        await service.handle_choice(session.id, 2, "block", "head")
        await service._resolve(session)

    assert session.round_number > MAX_TURNS, "бой встал на бывшем гонге"
    assert not session.finished
    assert not any("Финальный гонг" in text for text in bot.log)
    await service.shutdown()


async def test_fatigue_ends_even_the_longest_duel(bot, db):
    """Бой без судьи всё равно конечен: его заканчивает усталость.

    Разгон усталости на бывшем потолке не останавливается, а растёт тем
    же шагом. Сколько бы ни было брони и запаса, множитель однажды их
    перерастёт — и чем дольше бойцы не могут друг друга достать, тем
    быстрее это кончится. Иначе «до победы» значило бы «никогда».
    """
    service = make_service(bot, db)
    await db.save_player(make_player(1, "Тайлер", "tank"))
    await db.save_player(make_player(2, "Марла", "tank"))
    session = await service.start_duel(
        CHAT_ID, THREAD_ID, await db.get_player(1), await db.get_player(2)
    )
    session.fighters[1].hp = session.fighters[2].hp = 5_000

    # Потолок у проверки свой — иначе сломанная усталость повесила бы
    # весь прогон вместо того, чтобы его провалить
    for _ in range(600):
        if service.duel_in_chat(CHAT_ID, THREAD_ID) is None:
            break
        await service.handle_choice(session.id, 1, "attack", "belly")
        await service.handle_choice(session.id, 1, "block", "legs")
        await service.handle_choice(session.id, 2, "attack", "head")
        await service.handle_choice(session.id, 2, "block", "legs")
        await service._resolve(session)
    else:  # pragma: no cover - усталость перестала расти
        raise AssertionError(
            f"бой не кончился за 600 ходов, здоровье "
            f"{session.fighters[1].hp} и {session.fighters[2].hp}"
        )

    assert session.finished
    # И кончился он нокаутом, а не решением судьи
    assert not any("Финальный гонг" in text for text in bot.log)
    assert min(session.fighters[1].hp, session.fighters[2].hp) <= 0
    await service.shutdown()


async def test_the_weapons_duel_heats_up_slower_than_the_fists(bot, db):
    """Разгон усталости у боя с оружием длиннее — он и остался длиннее.

    Потолком это число быть перестало, но смыслом — нет: снаряжению и
    приёмам нужно время, чтобы себя показать, и на том же ходу бой с
    оружием бьёт легче кулачного.
    """
    from bot.game.combat import LONG_TURNS, MAX_TURNS, fatigue_multiplier
    from bot.game.modes import FightMode

    assert FightMode.ARMED.turns == LONG_TURNS > MAX_TURNS == FightMode.FIST.turns
    # На одном и том же ходу кулачный тяжелее: ему отпущено меньше
    for turn in (10, 20, 40):
        assert (
            fatigue_multiplier(turn, MAX_TURNS)
            > fatigue_multiplier(turn, LONG_TURNS)
        ), turn
    # И после бывшего потолка разгон не встаёт
    assert (
        fatigue_multiplier(LONG_TURNS * 4, LONG_TURNS)
        > fatigue_multiplier(LONG_TURNS, LONG_TURNS)
    )


async def test_two_boxing_rounds_fit_one_minute_of_chat_budget(bot, db):
    """Ради этого перерыв и придуман: за минуту в лимит влезают два раунда.

    Отдых по умолчанию — полминуты, значит за минуту чат успевает увидеть
    два раунда. Если раунд станет дороже или отдых короче, здесь и вылезет.
    """
    from bot.config import Config
    from bot.messaging import CHAT_WRITES_PER_MINUTE

    service = make_service(bot, db, round_break=Config.round_break)
    await db.save_player(make_player(1, "Тайлер", "tank"))
    await db.save_player(make_player(2, "Марла", "tank"))
    session = await service.start_duel(
        CHAT_ID, THREAD_ID, await db.get_player(1), await db.get_player(2)
    )

    await three_turns(service, session)
    session.timer.cancel()
    await service._start_round(session)
    await three_turns(service, session)

    assert len(bot.said) <= CHAT_WRITES_PER_MINUTE
    assert service.voice.budget.left(CHAT_ID) > 0
    await service.shutdown()


# ---------- панель и табло ----------


def test_the_panel_is_two_columns_of_full_names():
    """Столбца два — удар и блок, — и зоны помещаются целиком."""
    from bot.keyboards import fight_keyboard

    rows = fight_keyboard(1).inline_keyboard
    assert [[button.text for button in row] for row in rows] == [
        ["👊Голова", "🛡 Голова + Корпус"],
        ["👊Корпус", "🛡 Корпус + Живот"],
        ["👊Живот", "🛡 Живот + Пояс"],
        ["👊Пояс", "🛡 Пояс + Ноги"],
        ["👊Ноги", "🛡 Ноги + Голова"],
    ]
    # значок берётся с оружия: с ножом в руке кнопки подписаны ножом
    armed = fight_keyboard(1, "🔪").inline_keyboard
    assert [row[0].text for row in armed][0] == "🔪Голова"


def test_the_panel_buttons_point_at_the_right_zones():
    """Под надписями — те же зоны, и ни одной лишней кнопки удара."""
    from bot.game.classes import ALL_ZONES
    from bot.keyboards import FightCB, fight_keyboard

    rows = fight_keyboard(7).inline_keyboard
    assert all(len(row) == 2 for row in rows)  # второго удара на панели нет
    for zone, (hit, block) in zip(ALL_ZONES, rows):
        data = FightCB.unpack(hit.callback_data)
        assert (data.action, data.zone) == ("attack", zone.value)
        guard = FightCB.unpack(block.callback_data)
        assert (guard.action, guard.zone, guard.duel_id) == ("block", zone.value, 7)


async def test_the_board_shows_both_fighters_side_by_side(bot, db):
    """Табло: кто с кем, здоровье, цветная полоска и готовность."""
    service = make_service(bot, db)
    await db.save_player(make_player(1, "Victor", "warrior"))
    await db.save_player(make_player(2, "x RED x", "assassin"))
    session = await service.start_duel(
        CHAT_ID, THREAD_ID, await db.get_player(1), await db.get_player(2)
    )
    session.fighters[1].hp = 2  # почти нокаут: полоска должна покраснеть
    await service.handle_choice(session.id, 1, "attack", "head")
    await service.handle_choice(session.id, 1, "block", "legs")

    board = service._prompt_text(session).splitlines()

    assert board[2].startswith("<pre>") and board[5].endswith("</pre>")
    head = board[2].removeprefix("<pre>")
    assert "Victor" in head and "VS." in head and "x RED x" in head
    assert head.endswith("[1]")  # уровень стоит у каждого имени
    assert board[3].startswith("[2/")
    assert board[4].startswith("🟥") and "🟩" in board[4]
    assert board[5].startswith("✅ Готов") and "⏳ Думает" in board[5]
    assert board[-1].endswith("Выберите удар и блок.")

    # и правая колонка на всех четырёх строках начинается с одного места
    from bot.game.narrator import BOARD_COLUMN, cells

    rows = [head] + board[3:5] + [board[5].removesuffix("</pre>")]
    for row in rows:
        left, _, right = row.partition("  ")
        assert cells(left) < BOARD_COLUMN
        assert cells(row) - cells(right.lstrip()) == BOARD_COLUMN
    await service.shutdown()


def test_the_bar_changes_colour_with_the_damage():
    """Зелёный, пока цел, жёлтый на середине, красный под нокаутом."""
    from bot.game.narrator import BOARD_BAR, color_bar

    assert color_bar(100, 100) == "🟩" * BOARD_BAR
    assert color_bar(50, 100).startswith("🟨")
    assert color_bar(5, 100).startswith("🟥")
    assert color_bar(0, 100) == "⬛" * BOARD_BAR
    # живой боец не остаётся с пустой полоской, сколько бы ни пропустил
    assert color_bar(1, 1000) == "🟥" + "⬛" * (BOARD_BAR - 1)


async def test_a_broken_ending_still_ends_the_duel(bot, db, monkeypatch):
    """Итоги не посчитались — бой всё равно кончен, и бойцы на воле.

    Развязка трогает деньги, травмы, износ вещей и турнирную сетку.
    Сорвётся одно — остальное всё равно случится: висящий бой хуже
    любой ошибки в нём, из него не выйти и по городу не пройти.
    """
    service = make_service(bot, db)
    await db.save_player(make_player(1, "Тайлер", "warrior"))
    await db.save_player(make_player(2, "Марла", "rogue"))
    called: list[str] = []

    async def whistle(session, result):
        called.append("сетка")

    session = await service.start_duel(
        CHAT_ID, THREAD_ID, await db.get_player(1), await db.get_player(2),
        on_finish=whistle,
    )

    async def boom(*_args, **_kwargs):
        raise RuntimeError("касса сломалась")

    monkeypatch.setattr(service, "_apply_results", boom)
    for _ in range(40):
        if service.duel_in_chat(CHAT_ID, THREAD_ID) is None:
            break
        await play_round(service, session)
    else:  # pragma: no cover
        pytest.fail("бой не закончился за 40 раундов")

    assert not service.is_busy(1) and not service.is_busy(2)
    assert session.finished and session.summary
    # и хозяина боя — турнирную сетку — всё равно позвали: её круг
    # поедет дальше, даже если наград не досталось никому
    assert called == ["сетка"]
    for user_id in (1, 2):
        assert service.result_of_user(user_id) is session
    await service.shutdown()


async def test_a_finished_duel_lands_in_the_elo_journal(bot, db):
    """Бой записывается в журнал ELO — обеим сторонам и одним мигом.

    По этому журналу считается недельный рейтинг
    (`bot.ladder_service`), и без записи бой в него не попадёт вовсе.
    Миг фиксации у обеих сторон один: бой, начавшийся в одной неделе и
    кончившийся в другой, должен попасть в одну, а не разойтись.
    """
    service = make_service(bot, db)
    await db.save_player(make_player(1, "Тайлер", "warrior"))
    await db.save_player(make_player(2, "Марла", "rogue"))
    session = await service.start_duel(
        CHAT_ID, THREAD_ID, await db.get_player(1), await db.get_player(2)
    )

    for _ in range(40):
        if service.duel_in_chat(CHAT_ID, THREAD_ID) is None:
            break
        await play_round(service, session)
    else:  # pragma: no cover
        pytest.fail("бой не закончился за 40 раундов")

    mine = await db.rating_log_of(1)
    yours = await db.rating_log_of(2)
    assert len(mine) == len(yours) == 1, "бой не попал в журнал"
    assert mine[0]["kind"] == yours[0]["kind"] == "duel"
    assert mine[0]["fight"] == yours[0]["fight"], "ключ боя у сторон разный"
    assert mine[0]["at"] == yours[0]["at"], "стороны зафиксированы разным мигом"

    # Исход у сторон противоположный, а ничья — у обоих ничья
    outcomes = {mine[0]["outcome"], yours[0]["outcome"]}
    assert outcomes in ({"win", "loss"}, {"draw"}), outcomes

    # Записанный рейтинг — тот же, что в карточке бойца: по журналу его
    # потом восстанавливают на любой прошедший миг
    assert mine[0]["rating"] == (await db.get_player(1)).rating
    assert yours[0]["rating"] == (await db.get_player(2)).rating
    # И разница в журнале — та, что и правда случилась
    assert mine[0]["rating"] - mine[0]["delta"] == RATING_START
    assert yours[0]["rating"] - yours[0]["delta"] == RATING_START


async def test_a_duel_counts_for_the_week_wherever_it_was_called(bot, db):
    """Дуэль из ветки группы идёт в недельный зачёт наравне с карточкой.

    Так решил заказчик: для игрока ринг в ветке — тот же клуб, хотя
    место бойца сервер в этом случае не проверяет вовсе. Разводить их
    значило бы, что половина боёв в рейтинг не идёт без видимой причины.
    """
    from bot.ladder_service import my_week

    service = make_service(bot, db)
    await db.save_player(make_player(1, "Тайлер", "warrior"))
    await db.save_player(make_player(2, "Марла", "rogue"))

    # Бой из ветки: у него есть чат. Бой из мини-аппа идёт без чата —
    # в журнале они не различаются, и это нарочно
    session = await service.start_duel(
        CHAT_ID, THREAD_ID, await db.get_player(1), await db.get_player(2)
    )
    for _ in range(40):
        if service.duel_in_chat(CHAT_ID, THREAD_ID) is None:
            break
        await play_round(service, session)

    assert await my_week(db, 1) == 1
    assert await my_week(db, 2) == 1


async def test_the_fighter_payload_names_the_class_by_code_not_by_title():
    """Рядом с названием класса едет его код.

    Название локализовано: по нему нельзя выбрать ни комплект образов
    для сцены боя, ни что-либо ещё. Переведут надпись — и выбор молча
    развалится, причём не ошибкой, а неверной картинкой. Для показа
    остаётся `fclass`, для выбора — `class_code`.
    """
    from bot.game.classes import FIGHTER_CLASSES
    from bot.webapp.fight import fighter_payload

    for code, fclass in FIGHTER_CLASSES.items():
        fighter = Fighter(
            user_id=1, name="Боец", fclass=fclass, stats=fclass.base_stats
        )
        body = fighter_payload(fighter, ready=False, you=True)
        assert body["class_code"] == code, code
        assert body["fclass"] == fclass.title, "название тоже на месте"
        assert body["class_code"] != body["fclass"], code


# ---------- лечение говорит о себе ----------


async def test_healing_in_a_duel_goes_into_the_fight_log(bot, db):
    """Лечение не ждёт удара — и без своей строки исчезает бесследно.

    Рейд, блэкаут, бой отрядов и война за район говорили о лечении
    словами, а дуэль молчала: нажавший видел личный ответ, а в журнале
    хода здоровье просто оказывалось другим, чем было. По этому журналу
    рисует сцена боя — и показывала полосу, которую объясняют только
    удары, то есть не поднимала её вовсе.
    """
    from bot.game.abilities import MAX_ENERGY

    service = make_service(bot, db)
    await db.save_player(make_player(1, "Тайлер", "tank"))
    await db.save_player(make_player(2, "Марла", "assassin"))
    session = await service.start_duel(
        CHAT_ID, THREAD_ID, await db.get_player(1), await db.get_player(2)
    )

    healer = session.fighters[1]
    healer.loadout.slots["recovery"] = 1
    healer.energy = MAX_ENERGY
    healer.hp = 3  # на трёх очках за лечение и хватаются

    said = await service.use_ability(session.id, 1, "recovery")
    assert "+" in said and "❤️" in said, said
    assert healer.hp > 3, "здоровье вернулось"

    # Ход ещё не считался: слова ждут ближайшего размена
    assert session.notes, "лечение записано"
    assert not session.rounds

    await play_round(service, session)

    assert session.rounds, "размен посчитан"
    lines = session.rounds[0]["lines"]
    # Голосом судьи и с остатком в скобках, как у удара: это такое же
    # изменение здоровья, и читать его надо так же
    assert any(
        "Тайлер" in line and "переводит дух" in line and "+" in line
        for line in lines
    ), lines
    assert any(f"/{healer.max_hp}]" in line for line in lines), lines
    # Первыми строками: лечились раньше, чем били
    assert "переводит дух" in lines[0], lines
    assert not session.notes, "список снят, иначе строка повторится"

    # И второй ход её уже не повторяет
    await play_round(service, session)
    if len(session.rounds) > 1:
        assert not any(
            "переводит дух" in line for line in session.rounds[1]["lines"]
        )


async def test_the_healing_line_reaches_the_judge_in_the_chat(bot, db):
    """Ту же строку слышит ветка: судья говорит одно и то же везде."""
    from bot.game.abilities import MAX_ENERGY

    service = make_service(bot, db)
    await db.save_player(make_player(1, "Тайлер", "tank"))
    await db.save_player(make_player(2, "Марла", "assassin"))
    session = await service.start_duel(
        CHAT_ID, THREAD_ID, await db.get_player(1), await db.get_player(2)
    )
    healer = session.fighters[1]
    healer.loadout.slots["recovery"] = 1
    healer.energy = MAX_ENERGY
    healer.hp = 3

    await service.use_ability(session.id, 1, "recovery")
    await play_round(service, session)

    everywhere = list(bot.texts) + list(getattr(bot, "log", []))
    assert any("переводит дух" in text for text in everywhere), everywhere[-3:]


# ---------- очередь удара при равном проворстве ----------


async def test_on_equal_feet_the_one_who_pressed_first_strikes_first(bot, db):
    """Проворство вровень — бьёт тот, кто раньше нажал.

    Прежде такой размен считался одновременным, и очередь решала кость.
    На экране это выглядело дико: боец получал удар, падал в ноль — и
    всё равно успевал ответить, уже лёжа.
    """
    service = make_service(bot, db)
    await db.save_player(make_player(1, "Тайлер", "assassin"))
    await db.save_player(make_player(2, "Марла", "assassin"))
    session = await service.start_duel(
        CHAT_ID, THREAD_ID, await db.get_player(1), await db.get_player(2)
    )
    # Ноги равны: иначе очередь решило бы проворство, а не рука
    assert session.fighters[1].stats.agility == session.fighters[2].stats.agility
    session.fighters[2].hp = 1

    # Второй номер нажимает первым — и бьёт первым
    await choose(service, session, 2, 0)
    await choose(service, session, 1, 1)

    last = session.rounds[-1]
    assert last["resolution"] == "sequential", "размен снова одновременный"
    hits = [one["attacker_id"] for one in last["strikes"]]
    assert hits[0] == 2, hits

    # А нажми первым первый номер — и очередь перевернётся
    await service.shutdown()
    service = make_service(bot, db)
    session = await service.start_duel(
        CHAT_ID, THREAD_ID, await db.get_player(1), await db.get_player(2)
    )
    await choose(service, session, 1, 0)
    await choose(service, session, 2, 1)
    assert session.rounds[-1]["strikes"][0]["attacker_id"] == 1


async def test_a_fallen_fighter_does_not_strike_back(bot, db):
    """Добитый не отвечает: ход кончается там, где он упал."""
    service = make_service(bot, db)
    await db.save_player(make_player(1, "Тайлер", "assassin"))
    await db.save_player(make_player(2, "Марла", "assassin"))
    session = await service.start_duel(
        CHAT_ID, THREAD_ID, await db.get_player(1), await db.get_player(2)
    )
    session.fighters[2].hp = 1

    await choose(service, session, 1, 0)
    await choose(service, session, 2, 1)

    last = session.rounds[-1]
    assert last["winner_id"] == 1
    # Удар в журнале один — первого. Ответа нет вовсе
    assert [one["attacker_id"] for one in last["strikes"]] == [1], last["strikes"]
    assert last["hp_after"]["2"] == 0


async def test_without_a_press_the_exchange_stays_simultaneous(bot, db):
    """Нажимать некому — размен прежний, одновременный.

    На этом держатся бои, где руки нет вовсе: рейд, босс, прогон
    баланса. Там очередь по-прежнему решает проворство, а вровень —
    бьют оба.
    """
    from bot.game.classes import get_class
    from bot.game.combat import Action, Fighter, Zone, resolve_round

    stats = get_class("assassin").base_stats
    first = Fighter(1, "А", get_class("assassin"), stats)
    second = Fighter(2, "Б", get_class("assassin"), stats)
    first.hp = second.hp = 1
    blow = Action(attacks=(Zone.HEAD,), block=(Zone.LEGS, Zone.BELT))

    result = resolve_round(first, blow, second, blow, 1, random.Random(1))

    assert result.simultaneous is True
    assert len({one.attacker_id for one in result.strikes}) == 2


async def test_changing_your_mind_does_not_buy_back_the_queue(bot, db):
    """Передумал — бьёшь в другую зону, но очередь уже занята.

    Иначе менять решение значило бы отдавать ход сопернику: нажал,
    передумал — и вот ты уже второй.
    """
    service = make_service(bot, db)
    await db.save_player(make_player(1, "Тайлер", "assassin"))
    await db.save_player(make_player(2, "Марла", "assassin"))
    session = await service.start_duel(
        CHAT_ID, THREAD_ID, await db.get_player(1), await db.get_player(2)
    )

    # Первый выбрал всё — очередь за ним
    await choose(service, session, 1, 0)
    assert session.struck_first() == 1
    # И передумал, уже после второго
    await service.handle_choice(session.id, 2, "attack", "head")
    await service.handle_choice(session.id, 1, "attack", "legs")

    # Номер в очереди у него тот же, первый: передумавший не встаёт в
    # хвост. Сравнивать тут надо сам номер — пока соперник не дожал
    # свой выбор, «кто первый» ответит первым в любом случае
    assert session.pressed_at[1] == 1, session.pressed_at
    assert session.struck_first() == 1, session.pressed_at
    await service.shutdown()
