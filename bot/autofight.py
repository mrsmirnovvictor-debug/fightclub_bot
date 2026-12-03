"""Автобой со стороны службы боя: кто на нём и кто за них нажимает.

Один помощник на три службы — дуэль, рейд и групповой бой. Бои у них
разные, а ход один и тот же: выбрать зону каждой руке, выбрать блок,
дождаться соперника. Поэтому автобою хватает одного знания — как
позвать `handle_choice` этой службы, — и три копии одного таймера
игре не нужны.

**Нажимает автобой теми же кнопками, что игрок.** Он зовёт ту же
`handle_choice`, и значит проходит ту же проверку готовности, ту же
очередь нажатий и тот же засов «раунд уже считается». Своя дорога в
обход неё дала бы второй способ сделать ход — и второй способ его
сломать.

**Отказ службы автобой проглатывает.** Пока он ждал свои десять
секунд, ход мог кончиться сам: соперник нажал, таймер досчитал, бой
закончился. Это не ошибка автобоя, а обычная жизнь боя, и падать в
журнал ей незачем.

**Состояние живёт при бое, а не при игроке.** Кончился бой — автобой
забыт: включённый однажды, он не должен молча нажимать за игрока в
следующем бою, на который тот вышел подумать.
"""

from __future__ import annotations

import asyncio
import logging
import random
from typing import Any, Awaitable, Callable, Iterable

from bot.game.autofight import AUTO_DELAY, auto_choice

logger = logging.getLogger(__name__)

# Тип вызова, которым служба принимает нажатие бойца
Choose = Callable[..., Awaitable[Any]]


class AutoFight:
    """Автобой одной службы боёв.

    `choose` — её `handle_choice`; `refused` — её класс отказа, который
    надо проглатывать. `delay` держим параметром, а не константой в
    теле: проверке нужно, чтобы десять секунд не шли десять секунд.
    """

    def __init__(
        self,
        choose: Choose,
        refused: type[Exception],
        delay: int = AUTO_DELAY,
        rng: random.Random | None = None,
    ) -> None:
        self._choose = choose
        self._refused = refused
        self._delay = delay
        self._rng = rng or random.Random()
        # (номер боя, номер бойца) → он на автобое
        self._on: set[tuple[int, int]] = set()
        # Отложенные ходы: по одному на бойца в бою
        self._waiting: dict[tuple[int, int], asyncio.Task] = {}

    # ---------- состояние ----------

    @property
    def delay(self) -> int:
        """Сколько автобой ждёт перед ходом. Экран пишет это число игроку."""
        return self._delay

    def is_on(self, session_id: int, user_id: int) -> bool:
        return (session_id, user_id) in self._on

    def forget(self, session_id: int) -> None:
        """Бой кончился: снять автобой со всех его бойцов."""
        for key in [one for one in self._on if one[0] == session_id]:
            self._on.discard(key)
        for key in [one for one in self._waiting if one[0] == session_id]:
            self._stop(key)

    # ---------- переключение ----------

    async def switch(self, session: Any, user_id: int, on: bool | None = None) -> bool:
        """Включить или выключить автобой. Отдаёт новое состояние.

        Включение бьёт сразу: игрок нажал кнопку затем, чтобы не ждать
        этот ход, а не следующий. Если ход уже не ждёт его выбора,
        служба откажет — и это нормально: автобой останется включённым
        и возьмёт следующий ход.
        """
        key = (session.id, user_id)
        want = (key not in self._on) if on is None else bool(on)
        if not want:
            self._on.discard(key)
            self._stop(key)
            return False
        self._on.add(key)
        self._stop(key)
        await self.play(session, user_id)
        return True

    # ---------- ход ----------

    def arm(self, session: Any, who: Iterable[int] | None = None) -> None:
        """Открылся ход: поставить отложенные ходы всем, кто на автобое.

        Зовётся там же, где служба ставит таймер хода. Отложенный ход
        живёт до конца хода: не дождался — его снимет `forget` или
        следующий `arm`.
        """
        people = list(who) if who is not None else list(session.fighters)
        for user_id in people:
            key = (session.id, user_id)
            if key not in self._on:
                continue
            self._stop(key)
            self._waiting[key] = asyncio.create_task(self._later(session, user_id))

    async def play(self, session: Any, user_id: int) -> bool:
        """Сделать ход за бойца прямо сейчас. False — служба не приняла."""
        fighter = session.fighters.get(user_id)
        if fighter is None:  # pragma: no cover - бойца в бою не стало
            return False
        attacks, block = auto_choice(fighter, self._rng)
        try:
            for hand, zone in enumerate(attacks):
                await self._choose(session.id, user_id, "attack", zone, hand)
            await self._choose(session.id, user_id, "block", block)
        except self._refused as error:
            # Ход кончился сам, пока автобой ждал: соперник нажал,
            # таймер досчитал, бой закончился
            logger.debug("Автобой не успел за %s: %s", user_id, error)
            return False
        return True

    async def _later(self, session: Any, user_id: int) -> None:
        try:
            await asyncio.sleep(self._delay)
        except asyncio.CancelledError:  # pragma: no cover - обычная отмена
            return
        if (session.id, user_id) not in self._on:
            return
        await self.play(session, user_id)

    def _stop(self, key: tuple[int, int]) -> None:
        task = self._waiting.pop(key, None)
        if task and not task.done() and task is not asyncio.current_task():
            task.cancel()


__all__ = ["AutoFight"]
