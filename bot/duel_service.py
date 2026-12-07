"""Проведение дуэлей в ветке группы: вызовы, раунды, таймеры, итоги."""

from __future__ import annotations

import asyncio
import contextlib
import itertools
import logging
import math
import random
from dataclasses import dataclass, field
from uuid import uuid4

from aiogram import Bot
from aiogram.types import InlineKeyboardMarkup

from bot.autofight import AutoFight
from bot.board_service import ARMED, FIST, Board, Pin
from bot.config import Config
from bot.database import Database
from bot.game.classes import Zone, block_combo, block_title
from bot.game.clock import day_opens
from bot.game.combat import heal_line
from bot.game.equipment import BARE_HANDS_ICON
from bot.game.health import now_ts
from bot.game.modes import FightMode
from bot.game.scout import SCOUT_FIGHTS, Habits, read_habits
from bot.game.squad import spar_exp
from bot.game.trainer import TRAINER_ID, lesson_exp, trainer_moves
from bot.trainer_service import calls, ensure_trainer, refuse, shaped_for
from bot.game.combat import (
    MAX_MISSED_TURNS,
    NO_GONG,
    TURNS_PER_ROUND,
    Action,
    Fighter,
    Outcome,
    RoundResult,
    boxing_round,
    resolve_round,
    round_is_over,
    turn_in_round,
)
from bot.game.fightlog import turn_payload
from bot.game.economy import (
    DRAW_EXP_SHARE,
    base_exp,
    LOSS_EXP_SHARE,
    REPEAT_WINDOW_HOURS,
    apply_share,
    consolation_exp,
    rating_delta,
    repeat_share,
    win_exp,
)
from bot.game.narrator import (
    board_call,
    board_call_over,
    corner_break,
    duel_intro,
    fight_board,
    mention,
    player_link,
    standoff_card,
    esc,
    fight_verdict,
    finish_text,
    health_warning,
    ready_mark,
    fallen_line,
    rewards_report,
    screen_rewards,
    winners_line,
    plain,
    round_report,
    strike_lines,
)
from bot.injury_service import record_injuries
from bot.dojo_service import count_deeds
from bot.inventory_service import wear_after_fight
from bot.keyboards import challenge_keyboard, fight_keyboard, standoff_keyboard
from bot.messaging import Announcer
from bot.models import Player, ProgressReport
# Квесты слушают город: службы зовут `notice` и больше о них
# ничего не знают
from bot.game.quests import ring_mark
from bot.quest_service import notice, notice_blocks

logger = logging.getLogger(__name__)

class DuelError(Exception):
    """Ошибка, которую можно показать игроку как есть."""


ChatKey = tuple[int, int | None]


@dataclass
class Challenge:
    id: int
    # Чата может не быть: вызов, брошенный в мини-аппе, не привязан к ветке.
    # Тогда судья молчит, а всё остальное идёт своим чередом.
    chat_id: int | None
    thread_id: int | None
    challenger: Player
    target_id: int | None = None
    message_id: int | None = None
    task: asyncio.Task | None = None
    chat_title: str = ""
    mode: FightMode = FightMode.FIST
    # Объявления о вызове, развешанные по веткам клуба: их снимают, когда
    # звать больше некуда
    pins: list[Pin] = field(default_factory=list)

    @property
    def key(self) -> ChatKey | None:
        return None if self.chat_id is None else (self.chat_id, self.thread_id)


@dataclass
class Choice:
    """Незавершённый выбор бойца на ход: удар каждой рукой и один блок."""

    # Рука → зона. Рук одна или две: вторая появляется со вторым оружием.
    attacks: dict[int, Zone] = field(default_factory=dict)
    block: tuple[Zone, ...] = ()

    def ready_for(self, weapons: int = 1) -> bool:
        """Выбрано всё: удар каждой рукой и блок."""
        chosen = [self.attacks.get(hand) for hand in range(weapons)]
        return all(zone is not None for zone in chosen) and bool(self.block)

    def to_action(self, weapons: int = 1) -> Action:
        """Что боец успел нажать, то и уходит в ход."""
        return Action(
            attacks=tuple(self.attacks.get(hand) for hand in range(weapons)),
            block=self.block,
        )

    @property
    def attack(self) -> Zone | None:
        """Удар основной руки — им подписывают подсказку."""
        return self.attacks.get(0)

    @property
    def is_empty(self) -> bool:
        return not self.attacks and not self.block

    def describe(self, fighter: Fighter) -> str:
        icons = fighter.weapon_icons
        lines = [
            f"{icons[hand] if hand < len(icons) else '👊'} "
            f"{self.attacks[hand].title if hand in self.attacks else '—'}"
            for hand in range(fighter.attacks_per_round)
        ]
        lines.append(f"🛡 {block_title(self.block) if self.block else '—'}")
        return "\n".join(lines)


@dataclass(frozen=True)
class Rewards:
    """Итоги боя в двух видах: для ветки и для экрана.

    Считаются они один раз — внутри сидит начисление, — а показываются
    по-разному: в ветке под итогом стоит строка про отлёживание, на
    экране её нет. Поэтому не строка, а пара.
    """

    report: str = ""  # в ветку, целиком
    screen: str = ""  # на экран, без строки про отлёживание

    def __bool__(self) -> bool:
        return bool(self.report or self.screen)


@dataclass
class DuelSession:
    id: int
    # Ключ боя для журнала ELO: один на бой и на обе его стороны.
    # Случайный, а не номер боя: номера раздаёт счётчик в памяти и после
    # каждого перезапуска начинает с единицы, а ключ должен быть разным
    # всегда — на нём держится обещание «бой учитывается один раз»
    fight_key: str = field(default_factory=lambda: uuid4().hex, kw_only=True)
    chat_id: int | None
    thread_id: int | None
    fighters: dict[int, Fighter]
    order: tuple[int, int]
    chat_title: str = ""  # название группы — станет местом рождения новичка
    mode: FightMode = FightMode.FIST
    round_number: int = 0
    choices: dict[int, Choice] = field(default_factory=dict)
    # Кто раньше закончил выбирать. Номер по порядку, а не час: важен
    # только порядок, и считать его часами значило бы зависеть от того,
    # как быстро идёт сеть. Пустой у того, кто ход пропустил
    pressed_at: dict[int, int] = field(default_factory=dict)
    players: dict[int, Player] = field(default_factory=dict)
    prompt_message_id: int | None = None
    # Кого позвать, когда бой кончится: турнир так узнаёт победителя пары
    on_finish: object | None = None
    standoff_message_id: int | None = None
    started: bool = False  # гонг прозвучал
    timer: asyncio.Task | None = None
    resolving: bool = False
    # Бойцы разведены по углам и ждут гонга: панели в этот момент нет
    resting: bool = False
    # Сколько бойцы отдыхают между раундами. У боя в мини-аппе — нисколько:
    # там некого ждать, обе стороны уже смотрят на экран.
    round_break: int = 0
    # Ходы боя как их посчитал движок. В ветке они уходят словами судьи, а
    # мини-апп рисует по ним разбор сам — и тем же списком потом ляжет лог
    # в историю боёв.
    rounds: list[dict] = field(default_factory=list)
    # Привычки бойца по его прошлым боям — для аналитика подписчика. Ключ
    # тот, чьи это привычки: разбирают ведь соперника. Пусто — подписки
    # нет ни у кого, и разбор никто не заказывал
    habits: dict[int, Habits] = field(default_factory=dict)
    # Что случилось между разменами и о чём судья обязан сказать. Пока
    # это лечение: оно не ждёт удара, случается в момент нажатия, и без
    # своей строки исчезает бесследно — здоровье просто оказывается
    # другим, чем было. Слова копятся здесь и уходят в журнал вместе с
    # ближайшим разменом, первыми строками: лечились-то до него
    notes: list[str] = field(default_factory=list)
    # Слова судьи в конце боя — уже без разметки. В ветке они остаются
    # сообщением, а в мини-аппе показывать нечего: бой из списка исчезает
    # ровно в тот момент, когда игроку и надо прочитать итог.
    summary: list[str] = field(default_factory=list)
    finished: bool = False
    # Кто в этом бою дерётся сам, без игрока за кнопками. Пока такой
    # один — Тренер, и ходит он наугад. Пусто — обе стороны живые
    npc: int | None = None
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    @property
    def key(self) -> ChatKey | None:
        """Ветка, которую занял бой. None — бой идёт в мини-аппе."""
        return None if self.chat_id is None else (self.chat_id, self.thread_id)

    @property
    def in_app(self) -> bool:
        return self.chat_id is None

    def opponent_of(self, user_id: int) -> Fighter:
        other_id = next(uid for uid in self.order if uid != user_id)
        return self.fighters[other_id]

    def choice_of(self, user_id: int) -> Choice:
        return self.choices.setdefault(user_id, Choice())

    def note_press(self, user_id: int) -> None:
        """Запомнить, что этот боец закончил выбирать.

        Второй раз за ход не переписываем: передумавший бьёт в другую
        зону, но очередь он уже занял. Иначе менять решение значило бы
        отдавать ход сопернику.
        """
        self.pressed_at.setdefault(user_id, len(self.pressed_at) + 1)

    def struck_first(self) -> int | None:
        """Кто нажал раньше. None — не нажал никто.

        По этому решается очередь удара, когда проворство вровень: на
        равных ногах первым бьёт тот, кто раньше решился.
        """
        pressed = [uid for uid in self.order if uid in self.pressed_at]
        if not pressed:
            return None
        return min(pressed, key=lambda uid: self.pressed_at[uid])

    @property
    def challenger_id(self) -> int:
        """Тот, кто бросил вызов: ему и решать, выходить ли на ринг."""
        return self.order[0]

    def is_ready(self, user_id: int) -> bool:
        fighter = self.fighters[user_id]
        return self.choice_of(user_id).ready_for(fighter.attacks_per_round)

    @property
    def panel(self) -> str:
        """Значок удара на кнопках — один на двоих.

        Оружие у бойцов может быть разное, а панель одна: если значки не
        сошлись, показываем кулак, а бьёт каждый тем, что у него в руке.
        """
        sides = [self.fighters[user_id] for user_id in self.order]
        icon = sides[0].weapon_icon
        return icon if all(side.weapon_icon == icon for side in sides) else BARE_HANDS_ICON


class DuelService:
    """Держит активные вызовы и бои, шлёт судейские сообщения в ветку."""

    def __init__(
        self,
        bot: Bot,
        db: Database,
        config: Config,
        rng: random.Random | None = None,
    ) -> None:
        self.bot = bot
        self.db = db
        self.config = config
        self.voice = Announcer(bot)
        self.board = Board(db, self.voice)
        self.rng = rng or random.Random()
        # Автобой: игра нажимает за того, кто его включил. Разбор — в
        # `bot/game/autofight.py`, сам нажим — в `bot.autofight`
        self.auto = AutoFight(
            self.handle_choice,
            DuelError,
            delay=config.auto_delay,
            net=config.auto_net,
            rng=self.rng,
        )
        self._ids = itertools.count(1)
        self._challenges: dict[int, Challenge] = {}
        self._duels: dict[int, DuelSession] = {}
        self._duel_by_chat: dict[ChatKey, int] = {}
        self._busy: dict[int, str] = {}  # user_id -> "challenge" | "duel"
        # Последний законченный бой каждого бойца: мини-апп показывает по нему
        # итог, пока боец не закроет его сам или не выйдет драться снова.
        self._results: dict[int, DuelSession] = {}

    # ---------- вызовы ----------

    async def open_challenge(
        self,
        chat_id: int | None,
        thread_id: int | None,
        challenger: Player,
        target: Player | None = None,
        chat_title: str = "",
        mode: FightMode = FightMode.FIST,
    ) -> Challenge:
        if self._busy.get(challenger.user_id):
            raise DuelError("Ты уже в бою или у тебя висит незакрытый вызов.")
        if not challenger.can_fight():
            raise DuelError(health_warning(challenger))
        if target is not None:
            if target.user_id == challenger.user_id:
                raise DuelError("С самим собой драться — это уже другой фильм.")
            if self._busy.get(target.user_id) == "duel":
                raise DuelError(f"{target.nickname} сейчас на ринге. Дождись конца боя.")
            if not target.can_fight():
                raise DuelError(health_warning(target, is_self=False))
        if chat_id is not None and (chat_id, thread_id) in self._duel_by_chat:
            raise DuelError("В этой ветке уже идёт бой. Один ринг — одна пара.")

        challenge = Challenge(
            id=next(self._ids),
            chat_id=chat_id,
            thread_id=thread_id,
            challenger=challenger,
            target_id=target.user_id if target else None,
            chat_title=chat_title,
            mode=mode,
        )
        # Каким боем вызвали, таким и объявляем: /fight — это бой с оружием,
        # и написать про кулачный значит соврать ещё до первого удара.
        if target is None:
            text = (
                f"{mode.emoji} <b>{player_link(challenger)}</b> "
                f"({challenger.fclass.label}, {challenger.level} ур.) "
                f"вызывает любого желающего на {mode.title}.\n\n"
                "Кто примет вызов?"
            )
        else:
            text = (
                f"{mode.emoji} <b>{player_link(challenger)}</b> "
                f"({challenger.fclass.label}, {challenger.level} ур.) "
                f"вызывает <b>{player_link(target)}</b> "
                f"({target.fclass.label}, {target.level} ур.) на {mode.title}.\n\n"
                "Слово за вызванным."
            )
        message = await self._send(
            chat_id, thread_id, text, reply_markup=challenge_keyboard(challenge.id)
        )
        challenge.message_id = message.message_id if message else None
        # Тот же вызов — объявлением в клубной ветке своего вида. Вызов из
        # мини-аппа иначе не видит никто: он живёт без ветки, и звать
        # соперника ему нечем
        challenge.pins = await self.board.announce(
            ARMED if mode.armed else FIST,
            board_call(challenge, target),
            skip=(chat_id, thread_id),
            disable_web_page_preview=True,
        )
        challenge.task = asyncio.create_task(self._expire_challenge(challenge))
        self._challenges[challenge.id] = challenge
        self._busy[challenger.user_id] = "challenge"
        # Зовёт драться дальше — итог прошлого боя ему уже не нужен
        self._results.pop(challenger.user_id, None)
        return challenge

    async def _expire_challenge(self, challenge: Challenge) -> None:
        try:
            await asyncio.sleep(self.config.challenge_timeout)
        except asyncio.CancelledError:
            return
        if self._challenges.get(challenge.id) is not challenge:
            return
        self._drop_challenge(challenge, "expired")
        await self._edit(
            challenge.chat_id,
            challenge.message_id,
            f"🥱 Вызов от <b>{esc(challenge.challenger.nickname)}</b> "
            "остался без ответа. Ринг свободен.",
        )

    def _drop_challenge(self, challenge: Challenge, reason: str = "closed") -> None:
        self._challenges.pop(challenge.id, None)
        if self._busy.get(challenge.challenger.user_id) == "challenge":
            self._busy.pop(challenge.challenger.user_id, None)
        if challenge.task and not challenge.task.done():
            challenge.task.cancel()
        # Звать больше некуда — объявление снимаем с закрепа. Отдельной
        # задачей: снимать закрепы посреди синхронного разбора нечем, а
        # ждать этого никому не нужно
        if challenge.pins:
            asyncio.create_task(self._close_call(challenge, reason))

    async def _close_call(self, challenge: Challenge, reason: str) -> None:
        """Снять объявление о вызове и дописать, чем он кончился."""
        await self.board.close(challenge.pins, board_call_over(challenge, reason))

    async def _withdraw_challenges_of(self, user_id: int) -> None:
        for challenge in list(self._challenges.values()):
            if challenge.challenger.user_id != user_id:
                continue
            self._drop_challenge(challenge, "withdrawn")
            await self._edit(
                challenge.chat_id,
                challenge.message_id,
                f"↩️ Вызов от <b>{esc(challenge.challenger.nickname)}</b> снят: "
                "боец ушёл драться в другую пару.",
            )

    async def cancel_challenge(self, challenge_id: int, user_id: int) -> None:
        challenge = self._challenges.get(challenge_id)
        if challenge is None:
            raise DuelError("Этот вызов уже неактуален.")
        if challenge.challenger.user_id != user_id:
            raise DuelError("Отозвать вызов может только тот, кто его бросил.")
        self._drop_challenge(challenge, "withdrawn")
        await self._edit(
            challenge.chat_id,
            challenge.message_id,
            f"🚪 <b>{esc(challenge.challenger.nickname)}</b> передумал(а) драться.",
        )

    async def accept_challenge(self, challenge_id: int, opponent: Player) -> DuelSession:
        challenge = self._challenges.get(challenge_id)
        if challenge is None:
            raise DuelError("Этот вызов уже неактуален.")
        if opponent.user_id == challenge.challenger.user_id:
            raise DuelError("Свой собственный вызов принять нельзя.")
        if challenge.target_id is not None and challenge.target_id != opponent.user_id:
            raise DuelError("Этот вызов адресован другому бойцу.")
        if self._busy.get(opponent.user_id) == "duel":
            raise DuelError("Ты уже на ринге в другом бою.")
        if not opponent.can_fight():
            raise DuelError(health_warning(opponent))
        if self._busy.get(opponent.user_id) == "challenge":
            # у принимающего висел свой вызов — снимаем его, драка важнее
            await self._withdraw_challenges_of(opponent.user_id)
        if challenge.key is not None and challenge.key in self._duel_by_chat:
            raise DuelError("В этой ветке уже идёт бой.")

        self._drop_challenge(challenge, "accepted")
        challenger = await self.db.get_player(challenge.challenger.user_id)
        if challenger is None:  # pragma: no cover - персонажа удалили посреди вызова
            raise DuelError("Соперник куда-то пропал вместе со своим персонажем.")
        if not challenger.can_fight():
            # Подстраховка: здоровье само по себе только растёт, но вызов мог
            # провисеть дольше, чем живут наши записи о том, кто чем занят.
            raise DuelError(health_warning(challenger, is_self=False))

        await self._edit(
            challenge.chat_id,
            challenge.message_id,
            f"🥊 <b>{esc(opponent.nickname)}</b> принимает вызов "
            f"<b>{esc(challenger.nickname)}</b>. Ринг занят!",
        )
        return await self.open_standoff(
            challenge.chat_id,
            challenge.thread_id,
            challenger,
            opponent,
            challenge.chat_title,
            challenge.mode,
        )

    # ---------- бой ----------

    async def open_standoff(
        self,
        chat_id: int | None,
        thread_id: int | None,
        first: Player,
        second: Player,
        chat_title: str = "",
        mode: FightMode = FightMode.FIST,
    ) -> DuelSession:
        """Свести бойцов лицом к лицу и дать вызвавшему посмотреть на соперника.

        В мини-аппе судья молчит, а стойка остаётся: гонг всё равно даёт тот,
        кто бросил вызов, и увидеть соперника до первого удара он должен и там.
        """
        session = self._make_session(chat_id, thread_id, first, second, chat_title, mode)
        await self._hire_scout(session)
        message = await self._send(
            chat_id,
            thread_id,
            standoff_card(first, second, mode=mode),
            reply_markup=standoff_keyboard(session.id),
        )
        session.standoff_message_id = message.message_id if message else None
        session.timer = asyncio.create_task(self._standoff_timer(session))
        return session

    async def confirm_duel(self, duel_id: int, user_id: int) -> DuelSession:
        """Вызвавший посмотрел на соперника и выходит на ринг."""
        session = self._pending(duel_id)
        if user_id != session.challenger_id:
            raise DuelError("Решает тот, кто бросил вызов. Жди.")
        self._cancel_timer(session)
        session.started = True
        await self._repaint_standoff(session, "✅ Бойцы сошлись.")
        await self._send(
            session.chat_id,
            session.thread_id,
            duel_intro(
                *(session.fighters[uid] for uid in session.order), mode=session.mode
            ),
        )
        await self._start_round(session)
        return session

    async def decline_duel(self, duel_id: int, user_id: int) -> None:
        """Разойтись без боя: соперник оказался не по зубам."""
        session = self._pending(duel_id)
        if user_id not in session.fighters:
            raise DuelError("Это не твой бой.")
        self._cancel_timer(session)
        who = session.fighters[user_id].name
        self._forget(session)
        await self._repaint_standoff(
            session, f"🚪 <b>{esc(who)}</b> отказывается от боя. Ринг свободен."
        )

    def _pending(self, duel_id: int) -> DuelSession:
        session = self._duels.get(duel_id)
        if session is None:
            raise DuelError("Этот бой уже неактуален.")
        if session.started:
            raise DuelError("Бой уже идёт.")
        return session

    def _standoff_players(self, session: DuelSession) -> tuple[Player, Player]:
        return tuple(session.players[uid] for uid in session.order)

    async def _repaint_standoff(self, session: DuelSession, decision: str) -> None:
        """Перерисовать карточку стойки — всегда в режиме этого боя.

        Карточка обновляется из трёх мест, и режим у неё в умолчании кулачный:
        забыть его хоть раз значит показать вооружённых бойцов голыми — с
        уроном без оружия и подписью «кулачный бой».
        """
        await self._edit(
            session.chat_id,
            session.standoff_message_id,
            standoff_card(
                *self._standoff_players(session),
                decision=decision,
                mode=session.mode,
            ),
        )

    async def _standoff_timer(self, session: DuelSession) -> None:
        try:
            await asyncio.sleep(self.config.challenge_timeout)
        except asyncio.CancelledError:
            return
        if session.started or session.id not in self._duels:
            return
        self._forget(session)
        await self._repaint_standoff(
            session, "🥱 Никто не вышел на ринг. Бой не состоялся."
        )

    def _make_session(
        self,
        chat_id: int | None,
        thread_id: int | None,
        first: Player,
        second: Player,
        chat_title: str = "",
        mode: FightMode = FightMode.FIST,
    ) -> DuelSession:
        if chat_id is not None and (chat_id, thread_id) in self._duel_by_chat:
            raise DuelError("В этой ветке уже идёт бой.")
        for player in (first, second):
            if not player.can_fight():
                raise DuelError(health_warning(player, is_self=False))

        fighter_a = Fighter.from_player(first, armed=mode.armed)
        fighter_b = Fighter.from_player(second, armed=mode.armed)
        session = DuelSession(
            id=next(self._ids),
            chat_id=chat_id,
            thread_id=thread_id,
            fighters={fighter_a.user_id: fighter_a, fighter_b.user_id: fighter_b},
            order=(fighter_a.user_id, fighter_b.user_id),
            chat_title=chat_title,
            mode=mode,
            players={first.user_id: first, second.user_id: second},
            # В ветке бойцы расходятся по углам, в мини-аппе — нет
            round_break=0 if chat_id is None else self.config.round_break,
        )
        self._duels[session.id] = session
        if session.key is not None:
            self._duel_by_chat[session.key] = session.id
        self._busy[fighter_a.user_id] = "duel"
        self._busy[fighter_b.user_id] = "duel"
        for user_id in session.order:
            # Вышел драться снова — итог прошлого боя прочитан
            self._results.pop(user_id, None)
        return session

    def _forget(self, session: DuelSession) -> None:
        # Автобой живёт при бое: кончился бой — забыт и он. Иначе
        # включённый однажды нажимал бы за игрока и в следующем бою
        self.auto.forget(session.id)
        self._duels.pop(session.id, None)
        if session.key is not None:
            self._duel_by_chat.pop(session.key, None)
        for user_id in session.order:
            self._busy.pop(user_id, None)

    async def _hire_scout(self, session: DuelSession) -> None:
        """Поднять привычки соперника — тем, у кого есть подписка.

        Один раз на бой: десять чужих боёв перечитывать на каждый ход
        незачем, привычки за бой не меняются. Считаем только подписчику и
        только про его соперника — на обычный бой лишней работы не ложится.
        """
        for user_id in session.order:
            player = session.players.get(user_id)
            if player is None or not player.is_pro():
                continue
            rival_id = next(uid for uid in session.order if uid != user_id)
            if rival_id in session.habits:
                continue
            fights = await self.db.recent_duel_logs(rival_id, SCOUT_FIGHTS)
            session.habits[rival_id] = read_habits(fights, rival_id)

    async def start_duel(
        self,
        chat_id: int | None,
        thread_id: int | None,
        first: Player,
        second: Player,
        chat_title: str = "",
        mode: FightMode = FightMode.FIST,
        on_finish=None,
    ) -> DuelSession:
        """Свести бойцов и сразу дать гонг — без стойки."""
        session = self._make_session(chat_id, thread_id, first, second, chat_title, mode)
        session.started = True
        session.on_finish = on_finish
        await self._hire_scout(session)
        await self._send(
            chat_id,
            thread_id,
            duel_intro(*(session.fighters[uid] for uid in session.order), mode=mode),
        )
        await self._start_round(session)
        return session

    async def start_trainer_duel(self, learner: Player) -> DuelSession:
        """Вывести ученика против Тренера.

        Стойки тут нет и гонга ждать не от кого: Тренер принимает бой
        сразу — на то он и висит в клубе заявкой. В чат при этом не
        уходит ни слова: заявка от него не новость, а обстановка, и
        каждый её приём превращал бы ветку в ленту уведомлений.
        """
        said = refuse(learner)
        if said:
            raise DuelError(said)
        if self._busy.get(learner.user_id) == "duel":
            raise DuelError("Ты уже на ринге в другом бою.")
        if not learner.can_fight():
            raise DuelError(health_warning(learner))

        trainer = await ensure_trainer(self.db)
        if not calls(trainer, busy=bool(self._busy.get(TRAINER_ID))):
            raise DuelError("Тренер сейчас занят. Загляни попозже.")
        if self._busy.get(learner.user_id) == "challenge":
            # Висел свой вызов — снимаем: урок начинается сейчас
            await self._withdraw_challenges_of(learner.user_id)

        session = self._make_session(
            None, None, learner, shaped_for(trainer, learner), mode=FightMode.FIST
        )
        session.npc = TRAINER_ID
        session.started = True
        await self._start_round(session)
        return session

    async def start_spar(
        self, owner: Player, npc_id: int, mode: FightMode = FightMode.FIST
    ) -> DuelSession:
        """Вывести хозяина против собственного бойца.

        Это тренировка, а не бой: соперник свой, ставить на кон нечего,
        и потому здесь нет ни рейтинга, ни побед с поражениями, ни
        больницы. Платят только бойцу и только опытом — за это он и
        выходит.

        **Чем драться, решает хозяин.** Кулачный спарринг — спор чистых
        характеристик, оружейный выходит в полной экипировке обоих и
        идёт дольше (`bot.game.modes`). Иначе купленное оружие и
        одетого бойца негде было бы попробовать: живой соперник на
        оружейный ринг выходит не всякий час.

        Боец дерётся как есть: со своими характеристиками и своими
        вещами, ничего не подгоняем под хозяина. Подгонка нужна была
        Тренеру, потому что он один на весь город; свой боец у каждого
        свой, и равнять его не с кем.
        """
        from bot.squad_service import SquadError

        if self._busy.get(owner.user_id) == "duel":
            raise DuelError("Ты уже на ринге в другом бою.")
        if not owner.can_fight():
            raise DuelError(health_warning(owner))

        row = await self.db.squad_row(npc_id)
        if row is None or row["owner_id"] != owner.user_id:
            raise DuelError("Это не твой боец.")
        if row["hospital_at"]:
            raise DuelError("Этот боец в больнице. Сперва забери его.")
        if row["spot"]:
            raise DuelError("Он держит точку. Сперва сними его оттуда.")
        if self._busy.get(npc_id):
            raise DuelError("Он уже на ринге.")
        npc = await self.db.get_player(npc_id)
        if npc is None:  # pragma: no cover - сломанная база
            raise SquadError("Этого бойца уже нет.")
        if not npc.can_fight():
            raise DuelError(f"{npc.nickname} ещё не отдышался.")
        if self._busy.get(owner.user_id) == "challenge":
            await self._withdraw_challenges_of(owner.user_id)

        session = self._make_session(None, None, owner, npc, mode=mode)
        session.npc = npc_id
        session.started = True
        await self._start_round(session)
        return session

    async def _start_round(self, session: DuelSession) -> None:
        session.round_number += 1
        session.choices = {}
        # Очередь нажатий считается заново каждый ход: кто был первым в
        # прошлом, в этом может замешкаться
        session.pressed_at = {}
        session.resolving = False
        session.resting = False
        # За Тренера никто не нажимает: он выбирает сразу, как начался
        # ход, и дальше бой ждёт только живого бойца
        self._move_npc(session)
        message = await self._send(
            session.chat_id,
            session.thread_id,
            self._prompt_text(session),
            reply_markup=fight_keyboard(session.id, session.panel),
        )
        session.prompt_message_id = message.message_id if message else None
        session.timer = asyncio.create_task(
            self._round_timer(session, session.round_number)
        )
        # Ход открыт. Обычный ход автобой берёт с экрана: тот
        # досматривает размен и просит сам. Здесь — только страховка
        # на случай, что экран промолчал
        self.auto.arm(session)

    def _move_npc(self, session: DuelSession) -> None:
        """Сделать ход за того, кто дерётся сам."""
        if session.npc is None:
            return
        fighter = session.fighters.get(session.npc)
        if fighter is None:  # pragma: no cover - бойца в бою не стало
            return
        attacks, block = trainer_moves(
            fighter.attacks_per_round, fighter.block_width
        )
        session.choices[session.npc] = Choice(attacks=attacks, block=block)
        # Тренер выбирает в тот же миг, как открылся ход, — значит, и в
        # очереди он первый. Это не поблажка ему: он и правда не думает
        session.note_press(session.npc)

    def _prompt_text(self, session: DuelSession) -> str:
        first, second = (session.fighters[uid] for uid in session.order)
        lines = [
            f"<b>🔔 Раунд {boxing_round(session.round_number)}"
            f", удар {turn_in_round(session.round_number)}"
            f" из {TURNS_PER_ROUND}. Бойцы, выбирайте.</b>",
            "",
        ]
        board = fight_board(
            [(first, second)], lambda side: ready_mark(session.is_ready(side.user_id))
        )
        lines.append("<pre>" + "\n".join(board) + "</pre>")
        skipping = [side for side in (first, second) if side.missed_turns]
        if skipping:
            lines.append("")
            for side in skipping:
                left = MAX_MISSED_TURNS - side.missed_turns
                lines.append(
                    f"⚠️ {mention(side)}: пропусков подряд {side.missed_turns}, "
                    f"осталось {left}"
                )
        lines += [
            "",
            f"⏱️ {self.config.turn_timeout} сек. Выберите удар и блок.",
        ]
        return "\n".join(lines)

    async def _round_timer(self, session: DuelSession, round_number: int) -> None:
        try:
            await asyncio.sleep(self.config.turn_timeout)
        except asyncio.CancelledError:
            return
        async with session.lock:
            if session.round_number != round_number or session.resolving:
                return
            if session.id not in self._duels:
                return
            session.resolving = True
        await self._resolve(session)

    async def use_ability(self, duel_id: int, user_id: int, code: str) -> str:
        """Нажать приём. Отдаёт строку о том, что произошло.

        Приём жмут до выбора удара и блока — и это не прихоть интерфейса:
        заготовка обязана лечь раньше, чем считается раунд, иначе боец
        выбирал бы приём, уже зная чужой ход.
        """
        session = self._duels.get(duel_id)
        if session is None:
            raise DuelError("Этот бой уже закончился.")
        if user_id not in session.fighters:
            raise DuelError("Ты не участвуешь в этом бою.")
        if not session.started:
            raise DuelError("Гонга ещё не было.")

        async with session.lock:
            if session.resolving:
                raise DuelError("Раунд уже считается, поздно.")
            fighter = session.fighters[user_id]
            if code not in fighter.loadout:
                raise DuelError("Этот приём не выучен.")
            # Причину отказа называет движок: он один знает, что именно
            # не сложилось — норма хода, уже лежащая заготовка или
            # кошелёк. Своя проверка здесь когда-то всё сводила к энергии,
            # и боец с полной шкалой читал «не хватает энергии»
            try:
                ability = fighter.use(code).ability
            except ValueError as error:
                raise DuelError(str(error)) from error
            # Лечение не ждёт удара: оно и есть весь приём
            if ability.heal:
                gained = fighter.heal_by(ability.heal)
                fighter.charges.pop()
                # Нажавшему — личный ответ, бою — событие. Без строки в
                # журнале лечение видел только тот, кто его нажал:
                # соперник, зритель и сцена боя просто находили здоровье
                # не тем, каким оставили
                #
                # В журнале строка идёт голосом судьи и с остатком в
                # скобках, как у удара: это такое же изменение здоровья,
                # и читать его надо так же. Личный ответ остаётся
                # прежним — там имя бойца ни к чему, он и так про себя
                session.notes.append(
                    f"{ability.icon} {fighter.name} переводит дух — "
                    f"{ability.title}, +{gained} "
                    f"[{fighter.hp}/{fighter.max_hp}]"
                )
                return heal_line(ability, gained)
            return f"{ability.icon} {ability.title} наготове."

    async def handle_choice(
        self, duel_id: int, user_id: int, action: str, zone_value: str, hand: int = 0
    ) -> str:
        """Обработать нажатие бойца. Возвращает текст для приватного ответа.

        `hand` — какой рукой бьём: 0 основная, 1 вторая. В ветке рука всегда
        одна: там дерутся на кулаках.
        """
        session = self._duels.get(duel_id)
        if session is None:
            raise DuelError("Этот бой уже закончился.")
        if user_id not in session.fighters:
            raise DuelError("Ты не участвуешь в этом бою. Болей за своих.")
        if not session.started:
            raise DuelError("Гонга ещё не было.")

        async with session.lock:
            if session.resolving:
                raise DuelError("Раунд уже считается, поздно.")
            fighter = session.fighters[user_id]
            choice = session.choice_of(user_id)
            was_ready = session.is_ready(user_id)
            if action not in {"attack", "block"}:
                raise DuelError("Непонятное действие.")
            try:
                zone = Zone(zone_value)
            except ValueError as error:  # устаревшая кнопка из прошлой версии
                raise DuelError("Эта кнопка уже не работает.") from error

            if action == "attack":
                choice.attacks[hand] = zone
            else:
                choice.block = block_combo(zone, fighter.block_width)

            now_ready = session.is_ready(user_id)
            if now_ready:
                session.note_press(user_id)
            both_ready = all(session.is_ready(uid) for uid in session.order)
            if both_ready:
                session.resolving = True

        if both_ready:
            await self._resolve(session)
        elif was_ready != now_ready:
            await self._repaint_prompt(session)

        return f"{choice.describe(fighter)}{self._hint(choice, fighter)}"

    def _hint(self, choice: Choice, fighter: Fighter) -> str:
        if len(choice.attacks) < fighter.attacks_per_round:
            return "\nОсталось выбрать удар."
        if not choice.block:
            return "\nОсталось выбрать блок."
        return "\nГотов. Ждём соперника."

    async def _repaint_prompt(self, session: DuelSession) -> None:
        """Обновить панель: изменилась готовность бойцов.

        Правка косметическая: если Telegram упрётся в лимит, её просто
        не будет, а бой поедет дальше.
        """
        await self._edit(
            session.chat_id,
            session.prompt_message_id,
            self._prompt_text(session),
            reply_markup=fight_keyboard(session.id, session.panel),
            cosmetic=True,
        )

    async def _resolve(self, session: DuelSession) -> None:
        self._cancel_timer(session)
        first_id, second_id = session.order
        first, second = session.fighters[first_id], session.fighters[second_id]
        actions = {
            user_id: session.choices.get(user_id, Choice()).to_action(
                session.fighters[user_id].attacks_per_round
            )
            for user_id in session.order
        }

        result = resolve_round(
            first,
            actions[first_id],
            second,
            actions[second_id],
            session.round_number,
            self.rng,
            limit=session.mode.turns,
            # Судьи у дуэли нет: дерутся до победы. Прежде бой обрывался
            # гонгом на шестом раунде (на кулаках) или девятом (с
            # оружием), и выигрывал тот, кто успел больше нанести, —
            # а не тот, кто довёл дело до конца
            gong=NO_GONG,
            # На равных ногах очередь решает рука, а не кость: первым
            # бьёт тот, кто раньше нажал. Прежде такой размен считался
            # одновременным, и упавший всё равно успевал ответить —
            # на экране это выглядело как удар с пола
            tiebreak=session.struck_first(),
        )

        # Боевые дела этого раунда — в ведомость школы: одной строкой
        # и из каждого боя, потому что школа не делит бои на зачётные
        await count_deeds(self.db, session.fighters)

        # Слова судьи собираются один раз: и в ветку, и в мини-апп, и в лог
        # уходит ровно то, что он сказал. Позвать разбор дважды — значит
        # получить про один и тот же удар два разных описания.
        said = strike_lines(result, session.fighters, self.rng)
        # Что случилось до размена — первыми строками: лечились раньше,
        # чем били. Список снимаем, иначе одна и та же строка повторялась
        # бы в каждом следующем ходу
        if session.notes:
            said = session.notes + said
            session.notes = []
        session.rounds.append(turn_payload(result, said))
        # Итог раунда встаёт на место его же панели: так за раунд уходит
        # два обращения к чату вместо четырёх, и бой не упирается в лимит
        await self._close_panel(
            session, round_report(result, session.fighters, lines=said)
        )

        if result.finished:
            await self._finish(session, result)
        elif round_is_over(session.round_number):
            await self._call_a_break(session)
        else:
            await self._start_round(session)

    async def _call_a_break(self, session: DuelSession) -> None:
        """Раунд отбоксирован — судья разводит бойцов по углам.

        Минута отдыха здесь не только для красоты: за неё успевает
        освободиться минутный запас обращений к чату, и следующий раунд
        начинается без пауз посреди боя.
        """
        finished = boxing_round(session.round_number)
        rest = session.round_break
        session.resting = rest > 0
        await self._send(
            session.chat_id,
            session.thread_id,
            corner_break(
                *(session.fighters[uid] for uid in session.order),
                round_number=finished,
                seconds=rest,
            ),
        )
        if rest <= 0:
            await self._start_round(session)
            return
        session.timer = asyncio.create_task(self._break_timer(session, rest))

    async def _break_timer(self, session: DuelSession, seconds: int) -> None:
        """Отсчитать перерыв и вывести бойцов на новый раунд."""
        turn = session.round_number
        try:
            await asyncio.sleep(seconds)
        except asyncio.CancelledError:
            return
        # За минуту бой мог закончиться иначе — проверяем, что он всё ещё наш
        if self._duels.get(session.id) is not session or session.round_number != turn:
            return
        await self._start_round(session)

    async def _finish(self, session: DuelSession, result: RoundResult) -> None:
        """Закрыть бой: раздать итоги, сказать вслух, записать в историю.

        Каждый шаг развязки отгорожен от остальных. Деньги, травмы,
        сетка турнира, запись в базу — сорвётся одно, остальное всё
        равно случится, и бойцы всё равно выйдут из боя с итогом на
        руках. Висящий бой хуже любой ошибки в нём: из него не выйти,
        по городу не пройти, и чинится это только перезапуском бота.
        """
        self._cancel_timer(session)
        # Обычно панель уже погашена итогом раунда. Осталась висеть — гасим
        # здесь, чтобы под законченным боем не остались живые кнопки.
        if session.prompt_message_id is not None:
            await self._close_panel(session, "🔒 Бой окончен.")
        self._forget(session)

        rewards = Rewards()
        try:
            rewards = await self._apply_results(session, result)
        except Exception:
            logger.exception("Итоги боя %s не посчитались", session.id)

        # Судья говорит это один раз: бросок выбирает слова, и второй
        # заход дал бы про тот же нокаут другой рассказ
        story, verdict = fight_verdict(result, session.fighters, self.rng)

        # В ветку — всё сразу: там итог единственное сообщение о конце боя
        text = finish_text(story, verdict, session.fighters)
        if rewards.report:
            text += "\n\n" + rewards.report
        await self._send(session.chat_id, session.thread_id, text)

        # На экране у рассказа своё место — лента судьи, рядом с ударом,
        # которым всё кончилось. Туда же идёт и строка о том, кто взял
        # бой: лента читается сверху вниз и без неё обрывается ударом
        self._log_the_end(session, result)

        # А на самом экране итога остаётся приговор и то, что бойцы
        # унесли. Шкалы здоровья с него ушли: они стоят на табло того же
        # экрана, строкой выше, и под итогом повторяли сами себя
        self._remember_result(session, self._screen_result(verdict, rewards))
        if session.on_finish is not None:
            try:
                await session.on_finish(session, result)
            except Exception:
                # Чаще всего это турнирная сетка: её круг доедет
                # следующим взглядом, а бой кончать нужно сейчас
                logger.exception("Хозяин боя %s не принял итог", session.id)
        try:
            await self._record(session, result)
        except Exception:
            logger.exception("Бой %s не записался в историю", session.id)

    def _log_the_end(self, session: DuelSession, result: RoundResult) -> None:
        """Дописать конец боя в ленту судьи — к тому ходу, где он случился.


        Лента и в приложении, и в записи боя одна и та же: дописанное
        здесь останется и в разборе старого боя. Хода может и не быть —
        бой, сорвавшийся до первого размена, — и тогда дописывать
        некуда.
        """
        if not session.rounds:
            return
        champions = [
            session.fighters[uid]
            for uid in session.order
            if uid == result.winner_id and uid in session.fighters
        ]
        # Кто остался на полу — отдельной строкой с черепом. В дуэли это
        # видно и по рассказу, но лента читается одинаково во всех боях:
        # в групповом по этой же строке считают, кого уже нет
        down = [
            session.fighters[uid]
            for uid in session.order
            if uid in session.fighters and not session.fighters[uid].alive
        ]
        # Рассказ о нокауте в ленту не идёт: он остаётся в ветке, где
        # итог — единственное сообщение о конце боя. В ленте его место
        # занимают две строки по делу: для кого бой кончился и кто его
        # взял. Лента читается свежим сверху, поэтому в ней они
        # перевернутся: первой встанет победа, под ней — череп
        said = [fallen_line(down), winners_line(champions)]
        lines = session.rounds[-1].setdefault("lines", [])
        lines.extend(plain(one) for one in said if one)

    @staticmethod
    def _screen_result(verdict: str, rewards: Rewards) -> str:
        """Итог боя так, как он стоит на экране бойца."""
        parts = [one for one in (verdict, rewards.screen) if one]
        return "\n\n".join(parts)

    async def _record(self, session: DuelSession, result: RoundResult) -> None:
        """Положить бой в историю: по нему потом читают привычки бойца."""
        await self.db.add_duel(
            chat_id=session.chat_id,
            thread_id=session.thread_id,
            challenger_id=session.order[0],
            opponent_id=session.order[1],
            winner_id=result.winner_id,
            rounds=session.round_number,
            end_reason=result.end_reason.value if result.end_reason else None,
            mode=session.mode,
            # Разбор по ходам ложится в базу целиком: по нему потом видно,
            # куда бил каждый и что судья об этом сказал
            log=session.rounds,
        )

    async def _apply_spar(
        self, session: DuelSession, result: RoundResult
    ) -> Rewards:
        """Итоги спарринга со своим бойцом: опыт обоим, каждому по своему.

        **Бойцу** платят по числу занятий за сутки, а не побед: это
        тренировка, и важно, что он вышел, а не чем кончилось. Третий
        спарринг подряд не даёт ничего, и об этом сказано до боя.

        **Хозяину** платят так же, как за урок у Тренера: опыт только
        за победу, по обычной формуле клуба и с урезанием по счёту
        побед за сутки. Счёт общий на весь отряд — иначе шесть бойцов
        стали бы шестью Тренерами, и качаться об отряд было бы выгоднее,
        чем выходить в город. Уровень хозяина стоит с обеих сторон
        формулы: боец может быть и младше, и платить по старшему из
        двоих значило бы платить за фору, которой хозяин не брал.

        Ни рейтинга, ни побед, ни больницы: проигравший спарринг
        отлёживается здоровьем, как после любого боя, и назавтра снова
        в строю. Задания спарринг тоже не закрывает: они про бои в
        городе, а не про домашнюю тренировку.
        """
        assert session.npc is not None
        npc_id = session.npc
        owner_id = next(
            user_id for user_id in session.order if user_id != npc_id
        )
        owner = await self.db.get_player(owner_id)
        npc = await self.db.get_player(npc_id)
        row = await self.db.squad_row(npc_id)
        if owner is None or npc is None or row is None:
            return Rewards()  # pragma: no cover - бойца убрали по ходу боя

        # Занятия за сутки считаются до того, как этот бой лёг в
        # историю: запись идёт после итогов
        done = await self.db.count_duels_with(
            owner_id, npc_id, day_opens(now_ts())
        )
        # Ставка — по старшему из двоих: хозяин приводит на спарринг
        # себя, и бой с ним стоит столько, сколько стоит он. По уровню
        # бойца выходило бы, что десятый уровень учит первого даром
        full = base_exp(max(npc.level, owner.level))
        got = spar_exp(full, done)
        from bot.squad_service import add_exp

        levels = await add_exp(self.db, npc, int(row["stars"]), owner, got)

        # Хозяину — за победу и по счёту своих же побед за сутки: то же
        # правило, что у Тренера, и считается тем же способом
        mine = session.fighters[owner_id]
        his = session.fighters[npc_id]
        wins_today = await self.db.count_wins_over_squad(
            owner_id, day_opens(now_ts())
        )
        exp = (
            lesson_exp(
                win_exp(
                    mine.damage_dealt,
                    owner.level,
                    owner.level,
                    mine.max_hp + his.max_hp,
                    2,
                    exp_share=owner.exp_share(),
                ),
                wins_today,
            )
            if result.winner_id == owner_id
            else 0
        )
        await record_injuries(self.db, result.injuries, {owner_id: owner})

        # Спарринг идёт в счёт только бойцу: для него это бой, и в его
        # карточке он виден. Хозяину — нет: своя тренировка в
        # статистику не идёт, как не идёт туда и урок у Тренера
        if result.winner_id == npc_id:
            npc.wins += 1
        elif result.winner_id is None:
            npc.draws += 1
        else:
            npc.losses += 1

        # Здоровье обоих — то, с чем вышли из боя
        npc.set_hp(his.hp)
        await self.db.save_player(npc)
        owner.set_hp(mine.hp)
        report = owner.grant_exp(exp)
        await self.db.save_player(owner)

        said = (
            f"{npc.nickname} получает {got} опыта."
            if got
            else f"{npc.nickname} на сегодня отработал: опыта больше нет."
        )
        if levels:
            said += f" Уровень: {npc.level}."
        both = self._two_ways(
            [(owner, report)], damage={owner_id: mine.damage_dealt}
        )
        return Rewards(
            report=f"{both.report}\n\n{said}" if both.report else said,
            screen=f"{both.screen}\n\n{said}" if both.screen else said,
        )

    async def _apply_lesson(
        self, session: DuelSession, result: RoundResult
    ) -> Rewards:
        """Итоги урока у Тренера: опыт за победу и больше ничего.

        Урок считается не по обычным правилам, и потому у него свой
        расчёт, а не ветки внутри общего. Тренера нет: он не копит
        опыт, не берёт уровни, не двигает ничей рейтинг и не получает
        травм. А у ученика бой не попадает ни в победы с поражениями,
        ни в ELO, ни в недельный рейтинг — иначе Тренер стал бы
        бесплатной лестницей наверх, а список игроков заполнили бы те,
        кто дрался только с ним.

        Остаётся опыт — и он урезается по счёту побед за сутки, а не по
        окну повторных боёв: окно считает бои, а сутки считают победы,
        и мерить урок надо тем, за что его дают. Считается опыт от
        уровня ученика с обеих сторон: Тренер выходит старше, и платить
        за его два уровня было бы платой за чужую подачку.

        В рейды бой идёт: это и правда бой против города, а не против
        живого бойца, и в статистике ему место там.
        """
        assert session.npc is not None
        learner_id = next(
            user_id for user_id in session.order if user_id != session.npc
        )
        player = await self.db.get_player(learner_id)
        if player is None:  # pragma: no cover - персонажа удалили по ходу боя
            return Rewards()
        await record_injuries(self.db, result.injuries, {learner_id: player})

        fighter = session.fighters[learner_id]
        teacher = session.fighters[session.npc]
        won = result.winner_id == learner_id
        # Уровень ученика стоит с обеих сторон формулы: Тренер выходит
        # старше, и ставка по старшему из двоих была бы платой за его
        # фору, которой ученик не брал
        full_exp = win_exp(
            fighter.damage_dealt,
            player.level,
            player.level,
            fighter.max_hp + teacher.max_hp,
            2,
            exp_share=player.exp_share(),
        )
        # Победы за сутки считаются до того, как этот бой лёг в историю:
        # запись идёт после итогов, и счёт здесь — счёт прошлых побед
        wins_today = await self.db.count_wins_over(
            learner_id, session.npc, day_opens(now_ts())
        )
        exp = lesson_exp(full_exp, wins_today) if won else 0

        player.raid_fights += 1
        if won:
            player.raid_wins += 1
        player.set_hp(fighter.hp)
        report = player.grant_exp(exp)
        await self.db.save_player(player)

        # Побитый Тренер остаётся побитым: по его здоровью решается, зовёт
        # ли он следующего, и затягивается оно обычными часами клуба.
        # Записываем долю, а не число: на ринге у него было тело ученика,
        # и семьдесят единиц от танка — это совсем не то же, что
        # семьдесят от новичка
        teacher_row = await self.db.get_player(session.npc)
        if teacher_row is not None:
            left = teacher.hp / teacher.max_hp if teacher.max_hp else 0.0
            teacher_row.set_hp(round(teacher_row.max_hp * left))
            # Урок идёт Тренеру в счёт боёв — и только в счёт: опыт ему
            # не нужен, уровней он не берёт и в лестнице не стоит.
            # Побитый Тренер — это видно по его карточке, и видно
            # должно быть
            if result.winner_id == session.npc:
                teacher_row.wins += 1
            elif result.winner_id is None:
                teacher_row.draws += 1
            else:
                teacher_row.losses += 1
            await self.db.save_player(teacher_row)

        # Первый бой у бармена этот урок закрывает: задание про то, чтобы
        # выйти на ринг и дойти до результата, а с кем — не сказано
        await notice(self.db, player, ring_mark(won))
        # Блоки у тренера считаются наравне с обычным боем: задание
        # прямо зовёт учиться защите и у него
        await notice_blocks(self.db, player, self._blocks_of(session, learner_id))
        return self._two_ways(
            [(player, report)],
            damage={learner_id: fighter.damage_dealt},
        )

    @staticmethod
    def _blocks_of(session, user_id: int) -> int:
        """Сколько раз этот боец удержал блок за весь бой.

        Считаем по записанным ходам, а не по ходу боя: журнал ходов и
        так собирается для экрана, и второй счётчик в движке означал бы
        два места, где одно и то же может разойтись.

        Сорванный блок (`break`) не в счёт: защитой он не был — удар
        дошёл до тела.
        """
        return sum(
            1
            for turn in session.rounds
            for strike in turn.get("strikes", ())
            if strike.get("defender_id") == user_id
            and strike.get("outcome") == Outcome.BLOCK.value
        )

    @staticmethod
    def _two_ways(rows, *args, **kwargs) -> Rewards:
        """Один и тот же расчёт двумя текстами: в ветку и на экран.

        Считать итоги дважды нельзя — внутри начисление, — а показывать
        их надо по-разному. В ветке итог единственное сообщение о конце
        боя, и в нём стоит всё: кредиты, апы, свободные очки, урезание
        за повторный бой, отлёживание. На экране у каждого из этих
        чисел своё место в карточке, и под итогом они повторяют сами
        себя — там остаются урон, опыт и рейтинг.
        """
        return Rewards(
            report=rewards_report(rows, *args, **kwargs),
            screen=screen_rewards(rows, damage=kwargs.get("damage")),
        )

    async def _apply_results(
        self, session: DuelSession, result: RoundResult
    ) -> Rewards:
        """Начислить опыт, кредиты и рейтинг. Вернуть итоги двумя текстами."""
        if session.npc == TRAINER_ID:
            return await self._apply_lesson(session, result)
        if session.npc is not None:
            return await self._apply_spar(session, result)
        players: dict[int, Player] = {}
        for user_id in session.order:
            player = await self.db.get_player(user_id)
            if player is not None:
                players[user_id] = player
        if not players:  # pragma: no cover - персонажей удалили по ходу боя
            return Rewards()

        # Травмы этого боя записываем первым делом: снятая травмой
        # экипировка меняет и запас здоровья, и то, что снашивается
        # износом, — а и то и другое считается ниже
        await record_injuries(self.db, result.injuries, players)

        previous_fights = await self.db.count_recent_duels_between(
            session.order[0], session.order[1], REPEAT_WINDOW_HOURS
        )
        share = repeat_share(previous_fights)
        # Уровни фиксируем до начисления: иначе взятый в этом же бою уровень
        # перекосит награду второго бойца.
        levels = {
            user_id: players[user_id].level
            if user_id in players
            else session.fighters[user_id].level
            for user_id in session.order
        }

        rows: list[tuple[Player, ProgressReport]] = []
        broken: list[tuple[Player, list]] = []
        # Миг фиксации итога — один на весь бой, а не по бойцу. От него
        # зависит, в какую неделю рейтинга бой попадёт, и бой, начавшийся
        # в одной неделе и кончившийся в другой, должен попасть в одну:
        # две стороны одного боя в разных неделях разошлись бы навсегда
        stamped = now_ts()
        for user_id, player in players.items():
            fighter = session.fighters[user_id]
            opponent = session.opponent_of(user_id)
            my_level = levels[user_id]
            opponent_level = levels[opponent.user_id]
            won = result.winner_id == user_id

            # Ставка берётся по старшему из двоих, прибавка за урон — по
            # полным ХП обоих, повторный бой урезает её тут же, а подписка
            # множит уже урезанное: округление в формуле одно и последнее
            full_exp = win_exp(
                fighter.damage_dealt,
                my_level,
                opponent_level,
                fighter.max_hp + session.fighters[opponent.user_id].max_hp,
                2,
                previous_fights=previous_fights,
                exp_share=player.exp_share(),
            )
            if won:
                player.wins += 1
                exp = full_exp
            elif result.winner_id is None:
                player.draws += 1
                exp = consolation_exp(full_exp, DRAW_EXP_SHARE)
            else:
                player.losses += 1
                exp = consolation_exp(full_exp, LOSS_EXP_SHARE)

            # Ничья рейтинг не двигает: won=None вместо False
            drawn = result.winner_id is None
            delta = rating_delta(None if drawn else won, my_level, opponent_level)
            if share < 1.0:
                # Опыт повтор уже урезал внутри формулы — второй раз его
                # здесь применять нельзя. Рейтингу урезание всё ещё нужно:
                # в его расчёт повторные бои не входят
                delta = int(math.copysign(apply_share(abs(delta), share), delta))

            if player.birthplace is None and session.chat_title:
                # Место рождения — группа, где боец впервые вышел на ринг
                player.birthplace = session.chat_title
            # Вещи снашиваются до того, как фиксируем здоровье: развалившаяся
            # экипировка уменьшает запас, и HP надо обрезать по новому потолку.
            # На кулаках вещи остались в раздевалке — снашивать нечего.
            ruined = (
                # Ничья идёт ничьёй и здесь: None вместо False, как в
                # рейтинге. Бой, в котором никто не уступил, вещей не трогает
                await wear_after_fight(self.db, player, None if drawn else won, self.rng)
                if session.mode.armed
                else []
            )
            if ruined:
                broken.append((player, ruined))
            player.set_hp(fighter.hp)
            report = player.grant_exp(exp)
            report.rating_delta = delta
            was = player.rating
            player.apply_rating(delta)
            await self.db.save_player(player)
            # Журнал ELO — после сохранения бойца, а не до: по журналу
            # потом восстанавливают рейтинг на любой прошедший миг, и
            # запись, которой нет в `players`, сделала бы это
            # восстановление неправдой. Обратный порядок потерял бы бой
            # для недельного счётчика — это обидно, но честно
            await self.db.log_rating(
                user_id,
                "duel",
                session.fight_key,
                # Ничья — это бой, но не победа и не поражение. По одной
                # нулевой разнице её от ничего не отличить: рейтинг не
                # двигает и проигрыш бойца, стоящего на нуле
                "draw" if drawn else ("win" if won else "loss"),
                # Разница настоящая, а не задуманная: рейтинг не уходит
                # ниже нуля, и у бойца на дне формула считает одно, а
                # случается другое
                player.rating - was,
                player.rating,
                stamped,
            )
            # Ринг — событие для бармена: с него начинается город. В
            # отметке стоит исход, потому что за победу он доплачивает,
            # а зачёт даёт первый завершённый бой — поздняя победа
            # зачтённое поражение не заменяет. Только кулаки и только
            # дуэль: задание про то, чтобы выйти один на один
            if session.mode is FightMode.FIST:
                await notice(self.db, player, ring_mark(None if drawn else won))
            # А блоки считаются в любом бою клуба, хоть на кулаках, хоть
            # с оружием: держать защиту учатся не под один вид боя
            await notice_blocks(self.db, player, self._blocks_of(session, user_id))
            rows.append((player, report))

        return self._two_ways(
            rows,
            share,
            previous_fights,
            broken,
            damage={
                user_id: session.fighters[user_id].damage_dealt
                for user_id in session.order
            },
        )

    def _cancel_timer(self, session: DuelSession) -> None:
        """Снять таймер раунда.

        Раунд может считаться прямо из задачи-таймера (когда время вышло),
        поэтому себя же отменять нельзя — иначе CancelledError оборвёт подсчёт
        итогов на первом же await.
        """
        timer = session.timer
        session.timer = None
        if timer and not timer.done() and timer is not asyncio.current_task():
            timer.cancel()

    # ---------- состояние ----------

    def duel_in_chat(self, chat_id: int, thread_id: int | None) -> DuelSession | None:
        duel_id = self._duel_by_chat.get((chat_id, thread_id))
        return self._duels.get(duel_id) if duel_id else None

    # ---------- то, что нужно мини-аппу ----------

    def open_challenges(self) -> list[Challenge]:
        """Вызовы, ждущие соперника, — свежие сверху.

        Мини-апп показывает их списком: адресный вызов виден только тому,
        кому он брошен, и самому вызвавшему, чтобы было что отозвать.
        """
        return sorted(self._challenges.values(), key=lambda c: c.id, reverse=True)

    def challenge_for(self, user_id: int, challenge: Challenge) -> bool:
        """Видит ли этот боец этот вызов."""
        if challenge.challenger.user_id == user_id:
            return True
        return challenge.target_id in (None, user_id)

    def challenge_of_user(self, user_id: int) -> Challenge | None:
        """Свой вызов, который висит в ожидании ответа."""
        for challenge in self._challenges.values():
            if challenge.challenger.user_id == user_id:
                return challenge
        return None

    def get_challenge(self, challenge_id: int) -> Challenge | None:
        return self._challenges.get(challenge_id)

    async def withdraw_challenge(self, user_id: int) -> bool:
        """Отозвать свой вызов. False — отзывать было нечего."""
        challenge = self.challenge_of_user(user_id)
        if challenge is None:
            return False
        await self._withdraw_challenges_of(user_id)
        return True

    def duel_of_user(self, user_id: int) -> DuelSession | None:
        for session in self._duels.values():
            if user_id in session.fighters:
                return session
        return None

    def _remember_result(self, session: DuelSession, text: str) -> None:
        """Отложить итог боя для мини-аппа.

        В ветке итог остаётся сообщением, а на экране бой исчезает из списка
        сразу после последнего удара — и прочитать, чем он кончился, негде.
        Держим последний бой за каждым бойцом до тех пор, пока он не закроет
        итог сам или не выйдет драться снова.
        """
        session.finished = True
        session.summary = [plain(line) for line in text.split("\n")]
        for user_id in session.order:
            self._results[user_id] = session

    def result_of_user(self, user_id: int) -> DuelSession | None:
        """Законченный бой, итог которого боец ещё не закрыл."""
        return self._results.get(user_id)

    def forget_result(self, user_id: int) -> None:
        self._results.pop(user_id, None)

    def is_busy(self, user_id: int) -> bool:
        return user_id in self._busy

    async def shutdown(self) -> None:
        for session in list(self._duels.values()):
            self._cancel_timer(session)
            with contextlib.suppress(Exception):
                await self._send(
                    session.chat_id,
                    session.thread_id,
                    "⚠️ Судья прерывает бой: бот уходит на перезагрузку. "
                    "Результат не засчитан.",
                )
        for challenge in list(self._challenges.values()):
            if challenge.task and not challenge.task.done():
                challenge.task.cancel()
        self._duels.clear()
        self._duel_by_chat.clear()
        self._challenges.clear()
        self._busy.clear()
        self._results.clear()

    # ---------- отправка ----------

    async def _close_panel(self, session: DuelSession, text: str) -> None:
        """Погасить панель раунда, оставив на её месте итог.

        Кнопки убираем пустой разметкой: без неё Telegram оставит старые, и
        по ним можно будет ходить в уже сыгранном раунде.
        """
        await self._edit(
            session.chat_id,
            session.prompt_message_id,
            text,
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[]),
        )
        session.prompt_message_id = None

    async def _send(self, chat_id: int, thread_id: int | None, text: str, **kwargs):
        return await self.voice.send(chat_id, thread_id, text, **kwargs)

    async def _edit(self, chat_id: int, message_id: int | None, text: str, **kwargs):
        return await self.voice.edit(chat_id, message_id, text, **kwargs)
