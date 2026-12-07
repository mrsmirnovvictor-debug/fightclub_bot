"""Тюрьма глазами мини-аппа: свой срок и те, кто сидит рядом.

Правила — в `bot.game.police`, посадка — в `bot.police_service`. Здесь
перевод в json.

**Срок идёт на экране, а не в голове.** До сих пор сидящий узнавал,
сколько ему осталось, только попытавшись выйти: дорога отвечала
отказом и называла срок. Теперь он стоит часами, как у смены и у
рейда, — и по тем же часам, что у всех: час освобождения приезжает с
сервера, а секунды отсчитывает страница.

**Список сидящих видят все, кто вошёл.** Тюрьма — дом города, в него
заходят и снаружи: по списку видно, кого взяли и когда он выйдет. Это
не секрет полиции, а городская сводка — её же рассказывают в баре.
"""

from __future__ import annotations

from typing import Any

from bot.game.classes import get_class
from bot.game.clock import club_moment
from bot.game.health import now_ts
from bot.game.police import (
    JAIL_TERMS,
    POLICE_TERM,
    bail_price,
    jail_left,
    term_head,
    term_hours,
)
from bot.models import Player


def term_row(
    user_id: int, name: str, until: int, times: int, moment: int,
    mine: bool = False, since: int = 0, reason: str = POLICE_TERM,
    level: int = 0, fclass: str = "",
) -> dict[str, Any]:
    """Строка сидящего: кто, за что, насколько и сколько ему осталось.

    Уровень и класс — для значка ℹ️ у ника: он подписывает всплывашку
    до того, как приедет карточка. Нулевой уровень — бойца в базе уже
    нет, и значка у строки не будет.
    """
    out_text = club_moment(until, "%d.%m %H:%M")
    hours = term_hours(until, since, times)
    who = get_class(fclass) if fclass else None
    return {
        "user_id": user_id,
        "name": name,
        "level": level,
        "emoji": who.emoji if who else "",
        "fclass": who.title if who else "",
        "times": times,
        "until": until,
        "since": since,
        "reason": reason,
        "left": jail_left(until, moment),
        "out_text": out_text,
        "hours": hours,
        # Начало строки под часами готовит сервер: правило о том, когда
        # номера отсидки нет вовсе, живёт здесь, а не на странице
        "head": term_head(times, reason),
        "mine": mine,
    }


def bail_offer(player: Player, mine: dict[str, Any] | None) -> dict[str, Any]:
    """Чего стоит выйти отсюда деньгами. Пусто — выкупать нечего.

    Цена считается по ступени лестницы, а не по остатку часов: платят
    за привод, а не за неудобство. Привод после выкупа остаётся в
    деле — деньгами покупается время, а не чистое имя.
    """
    if not mine or not mine["left"] or str(mine["reason"]) != POLICE_TERM:
        return {}
    price = bail_price(int(mine["times"]))
    purse = player.credits + player.account_balance
    return {"price": price, "purse": purse, "enough": purse >= price}


async def build_prison(
    db, player: Player, now: int | None = None
) -> dict[str, Any]:
    """Экран тюрьмы: свой срок, если он есть, и все, кто сидит."""
    moment = now_ts() if now is None else now
    rows = []
    mine = None
    for one in await db.inmates(moment):
        user_id = int(one["user_id"])
        who = await db.get_player(user_id)
        row = term_row(
            user_id,
            who.nickname if who else "боец",
            int(one["until"]),
            int(one["times"]),
            moment,
            mine=user_id == player.user_id,
            since=int(one["since"]),
            reason=str(one["reason"]),
            level=who.level if who else 0,
            fclass=who.class_code if who else "",
        )
        rows.append(row)
        if row["mine"]:
            mine = row
    return {
        "title": "Тюрьма",
        # Свой срок — первым делом: сидящему всё остальное пока не важно
        "mine": mine,
        # Залог: выкупиться можно из полицейской отсидки, но не из
        # приговора суда — у суда своя мера и свой способ её заплатить
        "bail": bail_offer(player, mine),
        "inmates": rows,
        "total": len(rows),
        # Лестница сроков: по ней видно, чем кончится следующая отсидка
        "terms": list(JAIL_TERMS),
        "note": _note(mine, len(rows)),
    }


def _note(mine: dict[str, Any] | None, total: int) -> str:
    """Строка сверху: про свой срок, а без него — про чужие."""
    if mine:
        # Раз у отсидки считают по задержаниям. Посадил суд — считать
        # нечего: приводов не было, и «сидишь 0-й раз» тут неправда
        head = (
            f"Ты сидишь {mine['times']}-й раз."
            if mine["reason"] != "court" and mine["times"] >= 1
            else "Тебя посадил суд."
        )
        return f"{head} Из тюрьмы не выходят — ждут. Срок идёт даже в сети."
    if not total:
        return "Камеры пусты: сегодня в городе никого не взяли."
    return f"За решёткой {total}. Сроки идут, выйдут сами."


__all__ = ["build_prison", "term_row"]
