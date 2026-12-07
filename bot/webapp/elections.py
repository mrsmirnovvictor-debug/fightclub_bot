"""Выборы глазами мини-аппа: экран администрации и бюллетень.

Экранов тут два, и живут они в разных местах. Первый — администрация:
туда приходят ногами, чтобы выдвинуться, и там же видно весь список
кандидатов с программами. Второй — бюллетень: он не экран, а лист
поверх всего, и приходит сам, потому что голосуют не в доме, а везде.

**Бюллетень приходит ко всем и сразу.** Город выбирает мэра, а не
приходит за этим в окно. Поэтому голосование лежит в карточке — первом
запросе, который делает каждый, — а не за дверью администрации.

**Голосовавшему показываем его отметку, а не бланк.** Голос один и
необратим, и второй бланк был бы обещанием, которого никто не
выполнит.
"""

from __future__ import annotations

from typing import Any

from bot.game.city import CITY_VAULT, MAYOR_SALARY
from bot.game.city import MAYOR_ID as CITY_MAYOR
from bot.game.city import MAYOR_NAME
from bot.game.elections import (
    COUNTING,
    NOMINATION,
    PHASE_TITLES,
    QUIET,
    VOTING,
)
from bot.game.health import now_ts
from bot.models import Player


def ballot_payload(state: dict[str, Any]) -> dict[str, Any]:
    """Бюллетень для карточки: лист, отметка или ничего.

    Отдаётся всегда — и в тишине между выборами тоже. Пустой `shown`
    значит ровно одно: показывать нечего, и страница не рисует ничего.
    """
    phase = state["phase"]
    voting = phase == VOTING
    return {
        # Лист показываем только пока идёт голосование: в остальное
        # время ни бланка, ни отметки
        "shown": bool(voting and state["candidates"]),
        "phase": phase,
        "title": PHASE_TITLES.get(phase, ""),
        "day": state["day"],
        "seconds_left": state["seconds_left"],
        "mine": state["mine"],
        "candidates": [
            {"user_id": one["user_id"], "name": one["name"],
             "program": one["program"]}
            for one in state["candidates"]
        ],
        "mayor": state["mayor"],
    }


async def seats_payload(db, player: Player, now: int) -> list[dict[str, Any]]:
    """Кресла начальников: кто сидит, кто подал и в какой вилке платят.

    Отдаётся только мэру: назначает он, и список кандидатов со всего
    города — его рабочая бумага, а не общая. Чужому экрану он не нужен,
    а лишний список людей на экране — это лишний список людей.
    """
    from bot.game.locations import get_location
    from bot.game.work import VACANCIES
    from bot.work_service import candidates_for

    out: list[dict[str, Any]] = []
    taken = await db.taken_jobs()
    for one in VACANCIES:
        if not one.appointed:
            continue
        holder: dict[str, Any] = {}
        for row in taken.get(one.code, []):
            sitting = await db.get_player(int(row["user_id"]))
            if sitting is not None:
                holder = {
                    "user_id": sitting.user_id,
                    "name": sitting.nickname,
                    "salary": sitting.job_salary or one.salary,
                }
        place = get_location(one.place)
        out.append(
            {
                "code": one.code,
                "title": one.title,
                "emoji": one.emoji,
                "place_title": place.title if place else one.place,
                "education": one.education,
                "pay_min": one.salary,
                "pay_max": one.salary_max,
                "pay_text": one.pay_text,
                "holder": holder,
                "candidates": await candidates_for(db, one.code, now),
            }
        )
    return out


def build_elections(
    player: Player, state: dict[str, Any], now: int | None = None,
    said: str = "",
) -> dict[str, Any]:
    """Экран администрации: кандидаты, свой голос и что сейчас можно."""
    moment = now_ts() if now is None else now
    phase = state["phase"]
    return {
        "title": "Администрация города",
        "day": state["day"],
        "phase": phase,
        "phase_title": PHASE_TITLES.get(phase, ""),
        "seconds_left": state["seconds_left"],
        "candidates": state["candidates"],
        "total": len(state["candidates"]),
        "mine": state["mine"],
        "standing": state["standing"],
        "mayor": state["mayor"],
        "program_max": state["program_max"],
        "can_nominate": bool(phase == NOMINATION and not state["standing"]),
        "can_vote": bool(phase == VOTING and not state["mine"]),
        "counting": phase == COUNTING,
        # Текущий расклад голосов: видно и пока голосуют, а не только
        # когда считают. До конца голосования это именно расклад, а не
        # итог, и экран так его и подписывает
        "tally_shown": phase in (VOTING, COUNTING),
        "said": said,
        "note": _note(state),
        # Кресла начальников: кладёт их сюда сервер, и только мэру
        "seats": [],
        "is_mayor": bool(state["mayor"]["user_id"] == player.user_id),
    }


def _note(state: dict[str, Any]) -> str:
    phase = state["phase"]
    total = len(state["candidates"])
    seat = state["mayor"]["name"]
    chair = f"Мэр города — {seat}." if seat else "Кресло мэра пустует."
    if state["mayor"]["user_id"] == CITY_MAYOR:
        chair = (
            f"Город ведёт {MAYOR_NAME.lower()}: кресла начальников она "
            "занимает сама, по заявкам и стажу."
        )
    if phase == QUIET:
        return (
            f"{chair} Выдвижение откроется в среду, в девять утра на "
            "неделе выборов."
        )
    if phase == NOMINATION:
        # Управа в бюллетене стоит всегда, и считать её выдвинувшейся
        # нельзя: она не выдвигалась
        live = max(0, total - 1)
        tail = (
            f"Уже выдвинулись: {live}."
            if live
            else "Пока не выдвинулся никто, и город останется за управой."
        )
        return f"Идёт выдвижение. {tail} Приём до субботы, до восьми вечера."
    if phase == VOTING:
        if state["mine"]:
            return f"Ты уже проголосовал. {chair}"
        return f"Идут выборы мэра. Голос один, передумать нельзя."
    if phase == COUNTING:
        return "Голосование закрыто. Новый мэр заступит в понедельник, в девять."
    return f"Список кандидатов закрыт. Голосование — в воскресенье с восьми. {chair}"


async def pardon_list(db, now: int, limit: int = 20) -> list[dict[str, Any]]:
    """Кого мэр может помиловать: кого ищут и кто сидит за полицию.

    Приговоры суда в списке тоже есть, но помечены: мэр увидит, что
    этого человека вытащить нельзя, и не будет гадать, почему кнопка
    отказывает. Прятать их значило бы врать о том, кто в камере.
    """
    from bot.game.police import POLICE_TERM, jail_left

    seen: dict[int, dict[str, Any]] = {}

    def about(user_id: int) -> dict[str, Any]:
        return seen.setdefault(
            user_id,
            {"user_id": user_id, "name": "", "cases": 0, "left": 0,
             "court": False},
        )

    for one in await db.wanted(now):
        row = about(int(one["suspect_id"]))
        row["cases"] = int(one["cases"])
    for one in await db.inmates(now):
        row = about(int(one["user_id"]))
        row["left"] = jail_left(int(one["until"]), now)
        row["court"] = str(one["reason"]) != POLICE_TERM
    # Сперва те, кто сидит: свобода сегодня нужнее снятого ордера. Режем
    # список уже после сортировки — иначе длинный розыск вытеснил бы с
    # экрана того, кто в камере, а он тут главный
    rows = sorted(
        (row for user_id, row in seen.items() if user_id > 0),
        key=lambda one: (-one["left"], -one["cases"]),
    )
    out = []
    for row in rows:
        who = await db.get_player(int(row["user_id"]))
        if who is None:
            continue
        row["name"] = who.nickname
        out.append(row)
        if len(out) >= limit:
            break
    return out


async def city_payload(db, now: int) -> dict[str, Any]:
    """Город глазами администрации: казна, числа и лента решений.

    Видят это все, а не только мэр: власть, которой не видно, не
    власть, а привычка. По ленте решений город и судит, кого выбирать
    в следующий раз, — поэтому в ней лежат и помилования, и переводы
    денег, и каждое назначенное число.
    """
    from bot.city_service import (
        MOVES_PER_WEEK,
        PARDONS_PER_WEEK,
        deeds_this_week,
        price,
        purse_title,
        treasury,
    )
    from bot.game.city import levers
    from bot.game.services import SERVICES
    from bot.game.work import week_of

    rules = await db.city_rules()
    rows = []
    for one in levers():
        set_at = int(rules.get(one.code, {}).get("set_at") or 0)
        rows.append(
            {
                "code": one.code,
                "title": one.title,
                "note": one.note,
                "unit": one.unit,
                "value": await price(db, one.code),
                "base": one.base,
                "low": one.low,
                "high": one.high,
                # Решение держится неделю: пока оно живо, поле закрыто
                "locked": bool(set_at and week_of(set_at) == week_of(now)),
            }
        )
    purses = [
        {"code": code, "title": purse_title(code),
         "vault": await db.service_vault(code)}
        for code in [CITY_VAULT] + [one.code for one in SERVICES]
    ]
    deeds = []
    for one in await db.city_deeds(limit=12):
        who = await db.get_player(int(one["about"])) if one["about"] else None
        deeds.append(
            {
                "kind": str(one["kind"]),
                "amount": int(one["amount"]),
                "note": str(one["note"]),
                "who": who.nickname if who else "",
                # Часов на экранах клуба нет нигде: время всегда «назад»
                "ago": max(0, now - int(one["done_at"])),
            }
        )
    return {
        "vault": await treasury(db),
        "salary": MAYOR_SALARY,
        "levers": rows,
        "purses": purses,
        "deeds": deeds,
        "pardon_list": await pardon_list(db, now),
        "pardons_left": max(
            0, PARDONS_PER_WEEK - len(await deeds_this_week(db, "pardon", now))
        ),
        "moves_left": max(
            0, MOVES_PER_WEEK - len(await deeds_this_week(db, "budget", now))
        ),
    }


__all__ = [
    "ballot_payload",
    "build_elections",
    "city_payload",
    "pardon_list",
    "seats_payload",
]
