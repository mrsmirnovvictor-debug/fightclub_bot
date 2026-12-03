"""Бои, где дерутся больше двух: команда на команду и королевская битва.

Сначала лобби: бойцы записываются кнопками, пока не наберётся состав или не
выйдет время. Потом бой раундами — на каждом ходу бойцы разбиты по парам, и
каждая пара считается тем же движком, что и обычная дуэль. Кто упал, тот
больше не жмёт кнопки; остальные продолжают, пока не останется одна сторона.
"""

from __future__ import annotations

import asyncio
import contextlib
import itertools
import logging
import random
import time
from dataclasses import dataclass, field
from uuid import uuid4

from aiogram import Bot
from aiogram.types import InlineKeyboardMarkup

from bot.autofight import AutoFight
from bot.config import Config
from bot.database import Database
from bot.game.battle import (
    BATTLE_FATIGUE_ROUNDS,
    BLUE,
    MAX_ROYALE,
    MAX_TEAM_SIZE,
    MIN_ROYALE,
    MIN_TEAM_SIZE,
    RED,
    BattleKind,
    BattleOutcome,
    in_fight,
    judge,
    pair_up,
    team_name,
)
from bot.game.classes import Zone, block_combo, block_title
from bot.game.injuries import Injury
from bot.game.combat import (
    NO_GONG,
    Action,
    Fighter,
    group_aftermath,
    heal_line,
    random_action,
    resolve_round,
    spread_heal,
)
from bot.game.economy import (
    rating_delta,
    win_exp,
)
from bot.game.health import now_ts
from bot.game.modes import FightMode
from bot.game.narrator import (
    echo_lines,
    battle_intro,
    battle_result,
    battle_rewards_report,
    fallen_line,
    winners_line,
    battle_round_report,
    esc,
    fight_board,
    health_warning,
    lobby_card,
    plain,
    ready_mark,
    strike_lines,
)
from bot.game.fightlog import turn_payload
from bot.injury_service import record_injuries
from bot.dojo_service import count_deeds
from bot.inventory_service import wear_after_fight
from bot.keyboards import LobbyCB, lobby_keyboard
from bot.messaging import Announcer
from bot.models import Player, ProgressReport

logger = logging.getLogger(__name__)

ChatKey = tuple[int, int | None]

# На сколько уровней вверх и вниз пускают в бой, если рамки не задали
DEFAULT_LEVEL_SPREAD = 2


class BattleError(Exception):
    """Ошибка, которую можно показать игроку как есть."""


@dataclass
class Choice:
    """Незавершённый выбор бойца на раунд: удар каждой рукой и один блок."""

    attacks: dict[int, Zone] = field(default_factory=dict)
    block: tuple[Zone, ...] = ()

    def ready_for(self, weapons: int = 1) -> bool:
        chosen = [self.attacks.get(hand) for hand in range(weapons)]
        return all(zone is not None for zone in chosen) and bool(self.block)

    def to_action(self, weapons: int = 1) -> Action:
        return Action(
            attacks=tuple(self.attacks.get(hand) for hand in range(weapons)),
            block=self.block,
        )

    @property
    def attack(self) -> Zone | None:
        return self.attacks.get(0)

    @property
    def is_empty(self) -> bool:
        return not self.attacks and not self.block


@dataclass
class Lobby:
    """Сбор состава: кто записался и за какую сторону."""

    id: int
    # Сбор может жить и без ветки: лобби, открытое из карточки, у чата нет
    chat_id: int | None
    thread_id: int | None
    kind: BattleKind
    mode: FightMode
    size: int  # сколько бойцов в стороне (команда) или всего (мясорубка)
    min_level: int
    max_level: int
    opener_id: int
    # Сколько секунд ждут состав. Срок у каждого сбора свой: его
    # выбирает тот, кто собирает, — ему и решать, ждать ли своих
    wait: int = 0
    chat_title: str = ""
    members: dict[int, int] = field(default_factory=dict)  # боец → сторона
    names: dict[int, str] = field(default_factory=dict)
    # Бойцы отряда, с которыми человек записался: хозяин → номера его
    # бойцов. Это снимок на миг записи, а не взгляд в отряд: место на
    # стороне занято с этой секунды, и переиграть состав отряда после
    # записи нельзя — с кем записался, с тем и выйдешь
    parties: dict[int, tuple[int, ...]] = field(default_factory=dict)
    message_id: int | None = None
    task: asyncio.Task | None = None
    # Когда объявили сбор: по этой метке считается обратный отсчёт до
    # начала. Часы монотонные — перевод системного времени сбор не
    # сломает, как и у сбора в рейд
    opened_at: float = field(default_factory=time.monotonic)

    @property
    def key(self) -> ChatKey | None:
        return None if self.chat_id is None else (self.chat_id, self.thread_id)

    @property
    def total(self) -> int:
        """Сколько мест занято: люди и бойцы, которых они привели.

        Боец отряда выходит в бой наравне с человеком и место в составе
        занимает своё: сторона из двоих с четырьмя бойцами против
        стороны из двоих — это не бой, а избиение.
        """
        return sum(1 + len(self.parties.get(one, ())) for one in self.members)

    @property
    def people(self) -> int:
        """Сколько живых людей записалось. Кнопки считают по ним."""
        return len(self.members)

    def seconds_left(self) -> int:
        """Сколько ещё ждут состав. Время вышло — ноль, не отрицательное.

        Срок у каждого сбора свой: его выбирает тот, кто собирает. По
        этому числу тикают часы на экране — сервер поправляет их на
        каждом опросе, и секунда у всех одна.
        """
        return max(0, round(self.wait - (time.monotonic() - self.opened_at)))

    @property
    def capacity(self) -> int:
        return self.size * 2 if self.kind is BattleKind.TEAM else self.size

    def side(self, team: int) -> list[int]:
        return [user_id for user_id, value in self.members.items() if value == team]

    def side_total(self, team: int) -> int:
        """Сколько мест занято на этой стороне: люди и их бойцы."""
        return sum(
            1 + len(self.parties.get(user_id, ())) for user_id in self.side(team)
        )

    def free_in(self, team: int) -> int:
        """Сколько мест на стороне ещё свободно."""
        return max(0, self.size - self.side_total(team))

    @property
    def is_full(self) -> bool:
        if self.kind is BattleKind.TEAM:
            return not self.free_in(RED) and not self.free_in(BLUE)
        return self.total >= self.size

    @property
    def can_start(self) -> bool:
        """Состав, при котором бой имеет смысл, даже если время вышло."""
        if self.kind is BattleKind.TEAM:
            return bool(self.side(RED)) and bool(self.side(BLUE))
        return self.total >= 2

    def fits(self, player: Player) -> bool:
        return self.min_level <= player.level <= self.max_level


@dataclass
class BattleSession:
    """Идущий бой: бойцы, стороны, пары этого раунда."""

    id: int
    # Ключ боя для журнала ELO: один на бой и на всех, кто в нём был.
    # Случайный, а не номер боя: номера раздаёт счётчик в памяти и после
    # каждого перезапуска начинает с единицы, а ключ должен быть разным
    # всегда — на нём держится обещание «бой учитывается один раз»
    fight_key: str = field(default_factory=lambda: uuid4().hex, kw_only=True)
    chat_id: int | None
    thread_id: int | None
    kind: BattleKind
    mode: FightMode
    fighters: dict[int, Fighter]
    teams: dict[int, int]
    chat_title: str = ""
    round_number: int = 0
    pairs: list[tuple[int, int]] = field(default_factory=list)
    idle: list[int] = field(default_factory=list)
    choices: dict[int, Choice] = field(default_factory=dict)
    prompt_message_id: int | None = None
    timer: asyncio.Task | None = None
    resolving: bool = False
    # О ком судья уже сказал: чтобы не повторять одно и то же каждый раунд
    announced_out: set[int] = field(default_factory=set)
    announced_idle: tuple[int, ...] = ()
    # Бой доигран: панель в карточке держит итог, пока его не закроют
    finished: bool = False
    summary: list[str] = field(default_factory=list)
    # Разбор по ходам для карточки: по размену на каждую пару
    rounds: list[dict] = field(default_factory=list)
    # Кого покалечило за бой: боец → травма. Броски делают размены, а
    # записывается это в конце, когда бойцы подняты из базы
    hurt: dict[int, Injury] = field(default_factory=dict)

    @property
    def key(self) -> ChatKey | None:
        return None if self.chat_id is None else (self.chat_id, self.thread_id)

    @property
    def order(self) -> list[int]:
        return list(self.fighters)

    def opponent_of(self, user_id: int) -> int | None:
        for first, second in self.pairs:
            if first == user_id:
                return second
            if second == user_id:
                return first
        return None

    def is_fighting(self, user_id: int) -> bool:
        return self.opponent_of(user_id) is not None

    def is_ready(self, user_id: int) -> bool:
        # Боец из отряда кнопок не жмёт: он всегда готов, иначе раунд
        # ждал бы его до конца таймера и бой тянулся бы вдвое дольше
        if user_id < 0:
            return True
        choice = self.choices.get(user_id)
        weapons = self.fighters[user_id].attacks_per_round
        return bool(choice and choice.ready_for(weapons))

    @property
    def everyone_ready(self) -> bool:
        """Все, кто в этом ходу дерётся, уже нажали. Упавших не ждём."""
        return all(
            self.is_ready(user_id)
            for pair in self.pairs
            for user_id in pair
            if self.fighters[user_id].alive
        )


class BattleService:
    """Лобби и бои на много бойцов."""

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
        self.rng = rng or random.Random()
        self.auto = AutoFight(
            self.handle_choice,
            BattleError,
            delay=config.auto_delay,
            net=config.auto_net,
            rng=self.rng,
        )
        self._ids = itertools.count(1)
        self._lobbies: dict[int, Lobby] = {}
        self._battles: dict[int, BattleSession] = {}
        self._by_chat: dict[ChatKey, int] = {}  # ветка → лобби или бой
        self._busy: dict[int, str] = {}  # боец → «lobby» или «battle»
        # Итог последнего боя каждого: карточке есть что показать, пока
        # человек не закроет панель
        self._results: dict[int, BattleSession] = {}

    # ---------- лобби ----------

    async def open_lobby(
        self,
        chat_id: int | None,
        thread_id: int | None,
        opener: Player,
        kind: BattleKind,
        size: int,
        mode: FightMode = FightMode.ARMED,
        levels: tuple[int, int] | None = None,
        chat_title: str = "",
        wait: int = 0,
    ) -> Lobby:
        if chat_id is not None and (chat_id, thread_id) in self._by_chat:
            raise BattleError("В этой ветке уже собирают бой или дерутся.")
        if self._busy.get(opener.user_id):
            raise BattleError("Ты уже записан в бой.")
        if not opener.can_fight():
            raise BattleError(health_warning(opener))

        size = self._check_size(kind, size)
        low, high = levels or (
            max(1, opener.level - DEFAULT_LEVEL_SPREAD),
            opener.level + DEFAULT_LEVEL_SPREAD,
        )
        if low > high:
            low, high = high, low
        if not low <= opener.level <= high:
            raise BattleError(
                f"Сам не проходишь по уровню: рамки {low}–{high}, у тебя "
                f"{opener.level}."
            )

        lobby = Lobby(
            id=next(self._ids),
            chat_id=chat_id,
            thread_id=thread_id,
            kind=kind,
            mode=mode,
            size=size,
            min_level=low,
            max_level=high,
            opener_id=opener.user_id,
            chat_title=chat_title,
            # Срок сбора выбирают при созыве; из чата его не называют —
            # там он общий для клуба, как был
            wait=wait or self.config.lobby_timeout,
        )
        lobby.members[opener.user_id] = RED
        lobby.names[opener.user_id] = opener.nickname
        lobby.parties[opener.user_id] = await self._party_for(lobby, opener, RED)
        self._lobbies[lobby.id] = lobby
        if lobby.key is not None:
            self._by_chat[lobby.key] = lobby.id
        self._busy[opener.user_id] = "lobby"

        message = await self.voice.send(
            chat_id,
            thread_id,
            lobby_card(lobby, lobby.wait),
            reply_markup=lobby_keyboard(lobby),
        )
        lobby.message_id = message.message_id if message else None
        lobby.task = asyncio.create_task(self._lobby_timer(lobby))
        return lobby

    async def _party_for(
        self, lobby: Lobby, player: Player, team: int
    ) -> tuple[int, ...]:
        """Кого человек берёт с собой — столько, сколько влезло на сторону.

        Места на стороне считаются вместе с бойцами, поэтому шесть
        бойцов в бой трое на трое не поместятся: берём сколько влезло,
        остальные остаются дома. Снимок делается один раз, на записи:
        отряд можно переиграть, а занятое место — уже занято.

        В королевской битве не берём никого: там каждый сам за себя, и
        боец вышел бы против собственного хозяина.
        """
        if lobby.kind is not BattleKind.TEAM:
            return ()
        from bot.squad_service import companions

        # Сам человек в составе уже стоит, и его место посчитано
        room = lobby.free_in(team)
        if room <= 0:
            return ()
        held = await companions(self.db, player.user_id)
        return tuple(npc.user_id for _, npc in held[:room])

    def _check_size(self, kind: BattleKind, size: int) -> int:
        if kind is BattleKind.TEAM:
            if not MIN_TEAM_SIZE <= size <= MAX_TEAM_SIZE:
                raise BattleError(
                    f"Сторона — от {MIN_TEAM_SIZE} до {MAX_TEAM_SIZE} бойцов. "
                    "Например: /battle 3"
                )
        elif not MIN_ROYALE <= size <= MAX_ROYALE:
            raise BattleError(
                f"В королевскую битву зовут от {MIN_ROYALE} до {MAX_ROYALE} "
                "бойцов. Например: /royale 6"
            )
        return size

    async def join(self, lobby_id: int, player: Player, team: int = RED) -> Lobby:
        lobby = self._lobbies.get(lobby_id)
        if lobby is None:
            raise BattleError("Этот сбор уже закрыт.")
        if player.user_id in lobby.members:
            raise BattleError("Ты уже записан.")
        if self._busy.get(player.user_id):
            raise BattleError("Ты уже записан в другой бой.")
        if not player.can_fight():
            raise BattleError(health_warning(player))
        if not lobby.fits(player):
            raise BattleError(
                f"Уровень не тот: пускают {lobby.min_level}–{lobby.max_level}, "
                f"у тебя {player.level}."
            )
        if lobby.kind is BattleKind.TEAM:
            if not lobby.free_in(team):
                raise BattleError(f"{team_name(team)} уже в полном составе.")
        elif lobby.total >= lobby.size:
            raise BattleError("Мест больше нет.")

        side = team if lobby.kind is BattleKind.TEAM else RED
        lobby.members[player.user_id] = side
        lobby.names[player.user_id] = player.nickname
        lobby.parties[player.user_id] = await self._party_for(lobby, player, side)
        self._busy[player.user_id] = "lobby"

        if lobby.is_full:
            await self._start_from_lobby(lobby)
        else:
            await self._refresh_lobby(lobby)
        return lobby

    async def set_party(
        self, lobby_id: int, user_id: int, npc_id: int, take: bool
    ) -> Lobby:
        """Взять своего бойца в собираемый состав или оставить его дома.

        Снимок состава делался раз и навсегда, на записи: с кем
        записался, с тем и выйдешь. Правило честное для чужих мест, но
        своё оно запирало тоже — передумать было нельзя, только выйти
        из состава целиком и записаться заново, потеряв место. Пока
        гонга нет, свой столбец хозяин переигрывает: место бойца —
        его место, и освобождает он его у себя же.

        Чужого бойца не трогает никто: распоряжаются только своим.
        """
        lobby = self._lobbies.get(lobby_id)
        if lobby is None:
            raise BattleError("Этот сбор уже закрыт.")
        if user_id not in lobby.members:
            raise BattleError("Тебя нет в этом составе.")
        if lobby.kind is not BattleKind.TEAM:
            raise BattleError("В королевской битве бойцов отряда нет.")

        held = tuple(lobby.parties.get(user_id, ()))
        if not take:
            if npc_id not in held:
                raise BattleError("Этого бойца в составе и нет.")
            lobby.parties[user_id] = tuple(one for one in held if one != npc_id)
            await self._refresh_lobby(lobby)
            return lobby

        if npc_id in held:
            raise BattleError("Он уже в составе.")
        side = lobby.members[user_id]
        if not lobby.free_in(side):
            raise BattleError(f"{team_name(side)} уже в полном составе.")

        from bot.squad_service import companions

        ready = {npc.user_id: npc for _, npc in await companions(self.db, user_id)}
        npc = ready.get(npc_id)
        if npc is None:
            # Либо боец не его, либо лежит, либо стоит на точке —
            # разницы для состава нет: в бой он сейчас не выйдет
            raise BattleError("Этот боец сейчас в бой не выйдет.")
        lobby.parties[user_id] = held + (npc_id,)
        if lobby.is_full:
            await self._start_from_lobby(lobby)
        else:
            await self._refresh_lobby(lobby)
        return lobby

    async def leave(self, lobby_id: int, user_id: int) -> Lobby:
        lobby = self._lobbies.get(lobby_id)
        if lobby is None:
            raise BattleError("Этот сбор уже закрыт.")
        if user_id not in lobby.members:
            raise BattleError("Тебя и так нет в составе.")
        lobby.members.pop(user_id, None)
        # Ушёл сам — уходят и его бойцы: место на стороне освобождается
        # целиком, иначе оно так и держалось бы за ушедшим
        lobby.parties.pop(user_id, None)
        self._busy.pop(user_id, None)
        if not lobby.members:
            await self._cancel_lobby(lobby, "Все разошлись — сбор закрыт.")
        else:
            await self._refresh_lobby(lobby)
        return lobby

    async def _refresh_lobby(self, lobby: Lobby) -> None:
        await self.voice.edit(
            lobby.chat_id,
            lobby.message_id,
            lobby_card(lobby, lobby.wait),
            reply_markup=lobby_keyboard(lobby),
        )

    async def _lobby_timer(self, lobby: Lobby) -> None:
        try:
            await asyncio.sleep(lobby.wait)
        except asyncio.CancelledError:  # pragma: no cover - обычная отмена
            return
        if lobby.id not in self._lobbies:
            return
        if lobby.can_start:
            await self._start_from_lobby(lobby)
        else:
            await self._cancel_lobby(lobby, "Состав не собрался — бой отменён.")

    async def _cancel_lobby(self, lobby: Lobby, why: str) -> None:
        self._forget_lobby(lobby)
        await self.voice.edit(lobby.chat_id, lobby.message_id, f"🚫 {why}")

    def _forget_lobby(self, lobby: Lobby) -> None:
        self._lobbies.pop(lobby.id, None)
        if lobby.key is not None and self._by_chat.get(lobby.key) == lobby.id:
            self._by_chat.pop(lobby.key, None)
        for user_id in lobby.members:
            if self._busy.get(user_id) == "lobby":
                self._busy.pop(user_id, None)
        if lobby.task and not lobby.task.done():
            if lobby.task is not asyncio.current_task():
                lobby.task.cancel()

    # ---------- бой ----------

    async def _start_from_lobby(self, lobby: Lobby) -> BattleSession | None:
        members = dict(lobby.members)
        parties = dict(lobby.parties)
        self._forget_lobby(lobby)

        players: dict[int, Player] = {}
        for user_id in members:
            player = await self.db.get_player(user_id)
            if player is not None and player.can_fight():
                players[user_id] = player
        teams = {user_id: members[user_id] for user_id in players}

        # Бойцы отряда выходят вместе с хозяевами и за их сторону — те
        # самые, с которыми хозяин записался: место на стороне они
        # заняли ещё тогда, и подменять их теми, кого он пометил позже,
        # значило бы менять состав после гонга
        faces: dict[int, str] = {}
        from bot.game.art import recruit_face

        for user_id in list(players):
            for npc_id in parties.get(user_id, ()):
                npc = await self.db.get_player(npc_id)
                row = await self.db.squad_row(npc_id)
                if npc is None or row is None or not npc.can_fight():
                    # Слёг после записи — выходят без него: лечить
                    # бойца хозяин может только до боя
                    continue
                players[npc_id] = npc
                teams[npc_id] = teams[user_id]
                # Лицо — то, которое стояло на витрине при найме:
                # у бойца нет образа, и классовый аватар показал бы
                # в бою не того, кого хозяин покупал
                faces[npc_id] = recruit_face(int(row["face"]))

        if not self._enough(lobby.kind, teams):
            await self.voice.edit(
                lobby.chat_id, lobby.message_id, "🚫 Бойцы разбежались — бой отменён."
            )
            return None

        session = BattleSession(
            id=next(self._ids),
            chat_id=lobby.chat_id,
            thread_id=lobby.thread_id,
            kind=lobby.kind,
            mode=lobby.mode,
            fighters={
                user_id: self._faced(
                    Fighter.from_player(player, armed=lobby.mode.armed),
                    faces.get(user_id, ""),
                )
                for user_id, player in players.items()
            },
            teams=teams,
            chat_title=lobby.chat_title,
        )
        self._battles[session.id] = session
        if session.key is not None:
            self._by_chat[session.key] = session.id
        for user_id in session.fighters:
            # Занятость — про людей: боец отряда занят ровно потому, что
            # занят его хозяин, и своей записи ему не нужно
            if user_id > 0:
                self._busy[user_id] = "battle"

        await self.voice.edit(
            lobby.chat_id, lobby.message_id, "🔔 Состав собран, бой начинается."
        )
        await self.voice.send(session.chat_id, session.thread_id, battle_intro(session))
        await self._start_round(session)
        return session

    @staticmethod
    def _faced(fighter: Fighter, face: str) -> Fighter:
        """Приписать бойцу лицо, если оно у него есть. Игроку — нет."""
        if face:
            fighter.picture = face
        return fighter

    @staticmethod
    def _enough(kind: BattleKind, teams: dict[int, int]) -> bool:
        if kind is BattleKind.TEAM:
            sides = set(teams.values())
            return RED in sides and BLUE in sides
        return len(teams) >= 2

    async def _start_round(self, session: BattleSession) -> None:
        session.round_number += 1
        session.choices = {}
        session.pairs, session.idle = pair_up(
            session.fighters, session.teams, session.kind, session.round_number
        )
        if not session.pairs:  # pragma: no cover - судья закрывает бой раньше
            # Пары не складываются — доигрывать нечем, и это тот
            # единственный случай, когда судью зовут с гонгом
            await self._finish(session, judge(
                session.fighters, session.teams, session.kind,
                session.round_number, gong=session.round_number,
            ))
            return

        text = self._prompt_text(session)
        session.announced_idle = tuple(session.idle)
        message = await self.voice.send(
            session.chat_id,
            session.thread_id,
            text,
        )
        session.prompt_message_id = message.message_id if message else None

        # Раунд, в котором жать кнопки некому, считается сразу: так
        # бывает, когда в парах остались только бойцы отряда — они
        # всегда готовы. Иначе ход стоял бы до конца таймера, хотя все,
        # кто мог выбрать, уже выбрали.
        #
        # Считаем на месте, а не через `_resolve`: сюда приходят из него
        # же, и его собственный засов («раунд уже считается») не дал бы
        # пройти второй раз — ход завис бы именно там, где его некому
        # толкнуть
        if session.everyone_ready:
            await self._play_round(session)
            return

        session.timer = asyncio.create_task(
            self._round_timer(session, session.round_number)
        )
        # Ход открыт. Обычный ход автобой берёт с экрана; здесь —
        # страховка на случай, что экран промолчал. Ставим её только
        # тем, кому в этом ходу достался соперник: остальным нажимать
        # нечего
        self.auto.arm(session, [one for one in session.fighters
                                if session.is_fighting(one)])

    def _prompt_text(self, session: BattleSession) -> str:
        lines = [f"<b>🔔 Раунд {session.round_number}. Пары этого хода:</b>", ""]
        board = fight_board(
            [
                (session.fighters[first], session.fighters[second])
                for first, second in session.pairs
            ],
            lambda side: ready_mark(session.is_ready(side.user_id)),
        )
        lines.append("<pre>" + "\n".join(board) + "</pre>")
        if session.idle and tuple(session.idle) != session.announced_idle:
            names = ", ".join(
                esc(session.fighters[user_id].name) for user_id in session.idle
            )
            lines.append("")
            lines.append(
                f"😐 Без пары в этом ходу: {names} — ход пропускается без потерь."
            )
        lines += [
            "",
            f"⏱️ {self.config.turn_timeout} сек. Удар и блок — в карточке, "
            "вкладка «Клуб».",
        ]
        return "\n".join(lines)

    async def _round_timer(self, session: BattleSession, round_number: int) -> None:
        try:
            await asyncio.sleep(self.config.turn_timeout)
        except asyncio.CancelledError:  # pragma: no cover - обычная отмена
            return
        if session.id in self._battles and session.round_number == round_number:
            await self._resolve(session)

    async def handle_choice(
        self, battle_id: int, user_id: int, action: str, zone: str, slot: int = 0
    ) -> str:
        session = self._battles.get(battle_id)
        if session is None:
            raise BattleError("Этот бой уже закончился.")
        fighter = session.fighters.get(user_id)
        if fighter is None:
            raise BattleError("Ты не в этом бою.")
        if not fighter.alive:
            raise BattleError("Ты уже вне боя — смотри со стороны.")
        if not session.is_fighting(user_id):
            raise BattleError("В этом ходу тебе не досталось соперника.")
        if session.resolving:
            raise BattleError("Раунд уже считается.")

        choice = session.choices.setdefault(user_id, Choice())
        if action == "attack":
            choice.attacks[slot] = Zone(zone)
        else:
            choice.block = block_combo(Zone(zone), fighter.block_width)

        await self.voice.edit(
            session.chat_id,
            session.prompt_message_id,
            self._prompt_text(session),
            cosmetic=True,
        )
        if session.everyone_ready:
            await self._resolve(session)
        return self._hint(session, user_id)

    def _hint(self, session: BattleSession, user_id: int) -> str:
        choice = session.choices.get(user_id, Choice())
        fighter = session.fighters[user_id]
        icons = fighter.weapon_icons
        lines = [
            f"{icons[hand] if hand < len(icons) else '👊'} "
            f"{choice.attacks[hand].title if hand in choice.attacks else '—'}"
            for hand in range(fighter.attacks_per_round)
        ]
        lines.append(f"🛡 {block_title(choice.block) if choice.block else '—'}")
        return "\n".join(lines)

    async def _resolve(self, session: BattleSession) -> None:
        if session.resolving:
            return
        session.resolving = True
        self._cancel_timer(session)
        try:
            await self._play_round(session)
        finally:
            session.resolving = False

    def _sides(self, session: BattleSession) -> dict[int, int]:
        """Кто с кем. В мясорубке каждый сам себе сторона — союзников нет.

        Оттого приёмы десятой ступени там работают только своей первой
        половиной: раздавать «Проворность» некому, а «Массовый удар»,
        наоборот, достаёт вообще всех — в этом и вся мясорубка.
        """
        if session.kind is BattleKind.ROYALE:
            return {user_id: user_id for user_id in session.fighters}
        return dict(session.teams)

    async def use_ability(self, battle_id: int, user_id: int, code: str) -> str:
        """Нажать приём в групповом бою. Жмут до выбора удара и блока."""
        session = self._battles.get(battle_id)
        if session is None:
            raise BattleError("Этого боя уже нет.")
        if user_id not in session.fighters:
            raise BattleError("Ты не участвуешь в этом бою.")
        if session.resolving:
            raise BattleError("Раунд уже считается, поздно.")
        fighter = session.fighters[user_id]
        if code not in fighter.loadout:
            raise BattleError("Этот приём не выучен.")
        # Причину отказа называет движок: он один знает, что именно не
        # сложилось — норма хода, уже лежащая заготовка или кошелёк. Своя
        # проверка здесь когда-то всё сводила к энергии, и боец с полной
        # шкалой читал «не хватает энергии»
        try:
            ability = fighter.use(code).ability
        except ValueError as error:
            raise BattleError(str(error)) from error
        if not ability.heal:
            return f"{ability.icon} {ability.title} наготове."

        # Лечение не ждёт удара — ни своё, ни союзникам
        gained = fighter.heal_by(ability.heal)
        fighter.charges.pop()
        sides = self._sides(session)
        mine = sides.get(user_id)
        allies = [
            one
            for other_id, one in session.fighters.items()
            if other_id != user_id and sides.get(other_id) == mine
        ]
        healed = spread_heal(ability, fighter, allies)
        return heal_line(ability, gained, len(healed))

    async def _play_round(self, session: BattleSession) -> None:
        standing = {
            user_id for user_id, fighter in session.fighters.items() if fighter.alive
        }
        results = []
        # Слова судьи собираются один раз: и в ветку, и в лог для карточки
        said: list[list[str]] = []
        for first_id, second_id in session.pairs:
            first, second = session.fighters[first_id], session.fighters[second_id]
            # Пару могло разнять до её размена: «Массовый удар» из
            # соседней пары достаёт всех чужих, и павший от него в этом
            # же раунде уже не бьёт. Без этой проверки мёртвый успевал
            # закрыться блоком и ответить критом
            if not (first.alive and second.alive):
                continue
            result = resolve_round(
                first,
                self._action_of(session, first_id),
                second,
                self._action_of(session, second_id),
                session.round_number,
                self.rng,
                # Групповой бой длиннее дуэли, и усталость растянута на него:
                # иначе к двадцатому раунду обычный удар выбивал бы втрое.
                # Разгон на этом числе не кончается, и бой кончается сам
                limit=BATTLE_FATIGUE_ROUNDS,
                # Судьи у пары нет: исход боя объявляет `judge` по всем
                # сторонам, а не размен по своим двоим
                gong=NO_GONG,
            )
            results.append(result)
            # Боевые дела этого размена — в ведомость школы
            await count_deeds(self.db, session.fighters)
            session.hurt.update(result.injuries)
            spoken = strike_lines(result, session.fighters, self.rng)
            # Вторая половина приёмов десятой ступени: она летит мимо пары,
            # и разнести её может только тот, кто знает стороны
            spoken.extend(
                echo_lines(
                    group_aftermath(result.strikes, session.fighters, self._sides(session)),
                    session.fighters,
                )
            )
            said.append(spoken)
            session.rounds.append(turn_payload(result, spoken))

        # Выбыл — это и побитый, и ушедший из-за стола: про обоих надо
        # сказать один раз, и обоих больше не ставят в пары
        fallen = [
            user_id
            for user_id in standing
            if not in_fight(session.fighters[user_id])
            and user_id not in session.announced_out
        ]
        session.announced_out.update(fallen)
        # Выбывшие — и в ленту судьи, а не только в панель чата: по
        # ленте читают бой, и без этой строки из неё не понять, кого уже
        # нет. В дуэли то же самое пишет развязка
        if fallen and session.rounds:
            session.rounds[-1].setdefault("lines", []).append(
                plain(fallen_line([session.fighters[uid] for uid in fallen]))
            )
        await self._close_panel(
            session, battle_round_report(session, results, fallen, said)
        )

        outcome = judge(
            session.fighters, session.teams, session.kind, session.round_number
        )
        if outcome.finished:
            await self._finish(session, outcome)
        else:
            await self._start_round(session)

    def _action_of(self, session: BattleSession, user_id: int) -> Action:
        fighter = session.fighters[user_id]
        # Боец из отряда бьёт и закрывается сам — тем же наугад, каким
        # дерётся охрана точки. Своего ума ему не пишем: отряд должен
        # помогать хозяину, а не играть за него
        if user_id < 0:
            return random_action(fighter, self.rng)
        return session.choices.get(user_id, Choice()).to_action(
            fighter.attacks_per_round
        )

    async def _close_panel(self, session: BattleSession, text: str) -> None:
        """Погасить панель раунда, оставив на её месте итог.

        Кнопки убираем пустой разметкой: иначе по ним можно ходить в уже
        сыгранном раунде.
        """
        await self.voice.edit(
            session.chat_id,
            session.prompt_message_id,
            text,
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[]),
        )
        session.prompt_message_id = None

    async def _finish(self, session: BattleSession, outcome: BattleOutcome) -> None:
        """Закрыть бой: раздать итоги и отпустить бойцов.

        Итог может и не посчитаться — травмы, деньги, запись в
        историю, — но бой всё равно кончается, и бойцы всё равно
        выходят. Висящий бой хуже любой ошибки в нём: из него не выйти,
        по городу не пройти, и чинится это только перезапуском бота.
        """
        self._cancel_timer(session)
        try:
            await self._wrap_up(session, outcome)
        except Exception:
            logger.exception("Развязка боя %s сорвалась", session.id)
        finally:
            self._forget_battle(session)
            session.finished = True
            if not session.summary:
                session.summary = ["Бой кончен, но итог посчитать не вышло."]
            for user_id in session.fighters:
                self._results[user_id] = session

    async def _wrap_up(self, session: BattleSession, outcome: BattleOutcome) -> None:
        """Сама развязка: погасить панель, раздать итоги, сказать вслух."""
        # Обычно панель уже погашена итогом раунда. Осталась висеть — гасим
        # здесь, чтобы под законченным боем не остались живые кнопки.
        if session.prompt_message_id is not None:
            await self._close_panel(session, "🔒 Бой окончен.")
        self._forget_battle(session)

        rewards = await self._apply_results(session, outcome)
        text = battle_result(session, outcome)
        if rewards:
            text += "\n\n" + rewards
        await self.voice.send(session.chat_id, session.thread_id, text)
        session.summary = [plain(line) for line in text.split("\n")]
        # Кто взял бой — последней строкой ленты судьи. Лента читается
        # сверху вниз, как разговор, и кончаться должна тем же, чем
        # кончился бой: в групповом победителей бывает несколько, и
        # стоят они через запятую
        self._log_the_winners(session, outcome)
        await self.db.add_battle(session, outcome)

    @staticmethod
    def _log_the_winners(session: BattleSession, outcome: BattleOutcome) -> None:
        """Дописать строку о победителях к последнему размену боя.

        Хода может и не быть — бой, развалившийся до первого размена, —
        и тогда дописывать некуда.
        """
        if not session.rounds:
            return
        said = winners_line(
            [
                session.fighters[user_id]
                for user_id in outcome.winners
                if user_id in session.fighters
            ]
        )
        if said:
            session.rounds[-1].setdefault("lines", []).append(plain(said))

    async def _apply_results(
        self, session: BattleSession, outcome: BattleOutcome
    ) -> str:
        players: dict[int, Player] = {}
        for user_id in session.fighters:
            player = await self.db.get_player(user_id)
            if player is not None:
                players[user_id] = player
        if not players:  # pragma: no cover - персонажей удалили по ходу боя
            return ""

        # Травмы боя: их набрали размены, а записываются они здесь, где
        # бойцы наконец подняты из базы
        await record_injuries(self.db, session.hurt, players)

        levels = {
            user_id: session.fighters[user_id].level for user_id in session.fighters
        }
        # Отряд считается целиком: ставка — по старшему бойцу на ринге,
        # прибавка за урон — по среднему запасу здоровья всех, кто вышел.
        # Полные ХП, а не те, с которыми пришли: иначе побитый отряд стоил
        # бы дешевле целого, и выгоднее было бы ждать, пока все подлечатся
        top_level = max(levels.values(), default=1)
        hp_total = sum(one.max_hp for one in session.fighters.values())
        on_ring = len(session.fighters)
        rows: list[tuple[Player, ProgressReport, Fighter, bool]] = []
        broken: list[tuple[Player, list]] = []
        # Кому из отряда и сколько заплатили: об этом дописывают строку
        # к итогу, иначе опыт бойца виден только в его карточке
        squad_paid: list[tuple[Player, int]] = []
        # Миг фиксации итога — один на весь бой, а не по бойцу: иначе
        # бой, кончившийся на границе недели, разошёлся бы по двум
        stamped = now_ts()

        for user_id, player in players.items():
            fighter = session.fighters[user_id]
            rivals = [other for other in levels if other != user_id]
            rival_level = round(sum(levels[o] for o in rivals) / max(1, len(rivals)))
            won = user_id in outcome.winners

            # Боец отряда идёт своей дорогой: опыт ему считают по той же
            # формуле, но с потолком хозяина, а рейтинг не считают вовсе.
            # ELO — это место среди живых игроков, и приводить на ринг
            # собственного бойца, чтобы поднять себе место, нельзя
            if user_id < 0:
                # Бой идёт бойцу в счёт, как и человеку: победы,
                # поражения и ничьи у него свои, и в карточке их видно.
                # Рейтинга при этом нет — его в лестнице живых игроков
                # не считают вовсе
                if outcome.draw:
                    player.draws += 1
                elif won:
                    player.wins += 1
                else:
                    player.losses += 1
                player.set_hp(fighter.hp)
                await self.db.save_player(player)
                exp = await self._pay_the_squad(
                    session, player, fighter, won, levels, top_level,
                    hp_total, on_ring,
                )
                if exp:
                    squad_paid.append((player, exp))
                continue

            if won:
                player.wins += 1
                exp = win_exp(
                    fighter.damage_dealt,
                    levels[user_id],
                    top_level,
                    hp_total,
                    on_ring,
                    group=True,
                    exp_share=player.exp_share(),
                )
            elif outcome.draw:
                player.draws += 1
                exp = 0
            else:
                player.losses += 1
                exp = 0

            # Ничья рейтинг не двигает: won=None вместо False
            delta = rating_delta(
                None if outcome.draw else won, levels[user_id], rival_level
            )
            if player.birthplace is None and session.chat_title:
                player.birthplace = session.chat_title
            ruined = (
                # Ничья — не поражение: None вместо False, как в рейтинге
                await wear_after_fight(
                    self.db, player, None if outcome.draw else won, self.rng
                )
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
            # Журнал ELO: групповой бой идёт в недельный рейтинг наравне
            # с дуэлью — это такой же бой между живыми игроками. Запись
            # после сохранения бойца: см. ту же развязку в дуэли
            await self.db.log_rating(
                user_id,
                "battle",
                session.fight_key,
                "draw" if outcome.draw else ("win" if won else "loss"),
                player.rating - was,
                player.rating,
                stamped,
            )
            rows.append((player, report, fighter, won))

        report = battle_rewards_report(rows, broken=broken)
        if squad_paid:
            said = ", ".join(
                f"{esc(npc.nickname)} +{exp}" for npc, exp in squad_paid
            )
            report += f"\n\n🫱 Бойцы отряда получили опыт: {said}."
        return report

    async def _pay_the_squad(
        self,
        session: BattleSession,
        npc: Player,
        fighter: Fighter,
        won: bool,
        levels: dict[int, int],
        top_level: int,
        hp_total: int,
        on_ring: int,
    ) -> int:
        """Опыт бойцу отряда за групповой бой. Проигравшему — ничего.

        Считается по той же формуле, что человеку: ставка старшего на
        ринге и доля за набитый урон. Поэтому шестеро за одним хозяином
        зарабатывают по-разному, и больше получает тот, кто больше бил.

        Возвращаем начисленное: по этому числу итог боя говорит, что
        отряд дрался не зря.

        Платит не бой, а служба отряда: она одна знает про потолок
        хозяина и про то, что опыт сверх него не сгорает, а лежит.

        Хозяина поднимаем из базы заново: его только что сохранил этот
        же обход, и взятый раньше снимок перезаписал бы и его опыт, и
        его рейтинг.
        """
        from bot.squad_service import add_exp

        if not won:
            return 0
        row = await self.db.squad_row(npc.user_id)
        if row is None:  # pragma: no cover - бойца уволили по ходу боя
            return 0
        owner = await self.db.get_player(int(row["owner_id"]))
        if owner is None:  # pragma: no cover - хозяина удалили
            return 0
        exp = win_exp(
            fighter.damage_dealt,
            levels[npc.user_id],
            top_level,
            hp_total,
            on_ring,
            group=True,
        )
        await add_exp(self.db, npc, int(row["stars"]), owner, exp)
        return exp

    def _cancel_timer(self, session: BattleSession) -> None:
        timer = session.timer
        session.timer = None
        if timer and not timer.done() and timer is not asyncio.current_task():
            timer.cancel()

    def _forget_battle(self, session: BattleSession) -> None:
        self.auto.forget(session.id)
        self._battles.pop(session.id, None)
        if session.key is not None and self._by_chat.get(session.key) == session.id:
            self._by_chat.pop(session.key, None)
        for user_id in session.fighters:
            if self._busy.get(user_id) == "battle":
                self._busy.pop(user_id, None)

    # ---------- состояние ----------

    def lobby_in_chat(self, chat_id: int, thread_id: int | None) -> Lobby | None:
        room_id = self._by_chat.get((chat_id, thread_id))
        return self._lobbies.get(room_id) if room_id else None

    def battle_in_chat(self, chat_id: int, thread_id: int | None) -> BattleSession | None:
        room_id = self._by_chat.get((chat_id, thread_id))
        return self._battles.get(room_id) if room_id else None

    def lobby_of_user(self, user_id: int) -> Lobby | None:
        for lobby in self._lobbies.values():
            if user_id in lobby.members:
                return lobby
        return None

    def open_lobbies(self) -> list[Lobby]:
        """Сборы, куда ещё можно записаться — для списка в карточке."""
        return list(self._lobbies.values())

    def get_lobby(self, lobby_id: int) -> Lobby | None:
        return self._lobbies.get(lobby_id)

    def battle_of_user(self, user_id: int) -> BattleSession | None:
        for session in self._battles.values():
            if user_id in session.fighters:
                return session
        return None

    def result_of_user(self, user_id: int) -> BattleSession | None:
        return self._results.get(user_id)

    def forget_result(self, user_id: int) -> None:
        self._results.pop(user_id, None)

    def is_busy(self, user_id: int) -> bool:
        return user_id in self._busy

    async def shutdown(self) -> None:
        """Погасить таймеры при остановке бота."""
        tasks = [lobby.task for lobby in self._lobbies.values() if lobby.task]
        tasks += [battle.timer for battle in self._battles.values() if battle.timer]
        for task in tasks:
            if not task.done():
                task.cancel()
        for task in tasks:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task


__all__ = [
    "BattleError",
    "BattleKind",
    "BattleService",
    "BattleSession",
    "Lobby",
    "LobbyCB",
]
