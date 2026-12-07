"""Город как хозяин: казна, сборы и то, что решает мэр.

У города до сих пор не было своих денег. Сборы — штрафы, стоянка,
выдача со склада, залог — падали в копилки служб и до копейки делились
между теми, кто в этой службе работает; мэр распоряжался только
креслами, то есть властью без кошелька.

**Казна наполняется десятиной.** С каждого сбора, который город берёт
с человека, десятая часть уходит в казну, девять десятых остаются
службе (`collect`). Служащие этого почти не замечают, а у города за
неделю набегает на жалованье мэру и на премию участку.

**Чужих денег десятина не трогает.** Награбленное, которое участок
держит до прихода жертвы, — не доход города, а кошелёк на хранении, и
через `collect` оно не идёт.

**Казна не делится.** Копилку службы в понедельник растаскивают по
служащим, казну — нет: город один, и делить её не между кем.
"""

from __future__ import annotations

import logging

from bot.database import Database
from bot.game.city import CITY_VAULT, MAYOR_SALARY, lever, tithe
from bot.game.health import now_ts
from bot.game.work import week_of
from bot.models import Player

logger = logging.getLogger(__name__)


class CityError(Exception):
    """Отказ по городским делам — показывают игроку как есть."""


async def collect(db: Database, service: str, amount: int) -> int:
    """Городской сбор: девять частей службе, десятая казне.

    Отдаёт то, что ушло городу. Ноль — сбор был мелким настолько, что
    десятой части в нём нет: мелочь остаётся службе целиком, а не
    округляется в пользу города.
    """
    if amount <= 0:  # pragma: no cover - сборов в минус не бывает
        return 0
    share = tithe(amount)
    await db.add_to_service_vault(service, amount - share)
    if share:
        await db.add_to_service_vault(CITY_VAULT, share)
    return share


async def treasury(db: Database) -> int:
    """Сколько сейчас в казне города."""
    return await db.service_vault(CITY_VAULT)


async def spend(db: Database, amount: int) -> int:
    """Потратить из казны. Отдаёт, сколько вышло.

    Город платит тем, что собрал, и в долг не живёт: не хватило —
    заплатит сколько есть, а не запишет себе минус.
    """
    if amount <= 0:
        return 0
    have = await treasury(db)
    paid = min(amount, max(0, have))
    if paid:
        await db.add_to_service_vault(CITY_VAULT, -paid)
    return paid


async def parking_price(db: Database, code: str) -> int:
    """Почём стоянка у участка и выдача со склада для этой машины.

    Цена живёт в каталоге машин (полдня аренды), а мэр двигает её
    долей: сто процентов — как записано, двести — вдвое. Доля одна на
    обе двери: склад участка — тот же асфальт под фонарём, и считать
    их по разным числам значило бы завести два правила там, где одно.
    """
    from bot.game.cars import parking_fee
    from bot.game.city import PARKING_RATE

    base = parking_fee(code)
    if not base:
        return 0
    share = await price(db, PARKING_RATE)
    return max(1, base * share // 100)


# ---------- числа, которые назначает мэр ----------


async def is_mayor(db: Database, user_id: int) -> bool:
    """Он ли сейчас в кресле мэра. Городской управе кнопок не дают."""
    seat = await db.mayor()
    return bool(user_id) and int(seat.get("user_id") or 0) == int(user_id)


async def price(db: Database, code: str) -> int:
    """Число, по которому город живёт сейчас.

    Назначенное мэром — если оно есть и лежит в вилке; иначе базовое из
    правил. Вилку проверяем и на чтении, а не только при назначении:
    правила меняются, и число, когда-то законное, может оказаться вне
    новых границ — тогда город возвращается к базовому, а не живёт по
    старому решению.

    **Назначено или нет — видно по часу решения, а не по самому числу.**
    Ноль бывает законным числом: полночь — такой же час, как любой
    другой, и мэр вправе назначить рейды на неё. Проверяй мы само
    число, город возвращал бы такое решение к базовому молча.
    """
    one = lever(code)
    if one is None:  # pragma: no cover - код из правил, чужих не бывает
        return 0
    row = await db.city_rule(code)
    value = int(row["value"] or 0)
    named = bool(row["set_at"])
    return value if named and one.fits(value) else one.base


async def raid_hour(db: Database) -> int:
    """Час, с которого в городе открываются твёрдые рейды.

    Стадион и военная база: у них расписание по дням недели, и час у
    него один. Жребий казино этого часа не слушает.
    """
    from bot.game.city import RAID_HOUR

    return await price(db, RAID_HOUR)


async def set_price(
    db: Database, mayor: Player, code: str, value: int,
    now: int | None = None,
) -> str:
    """Назначить число города. Раз в неделю и только в вилке."""
    moment = now_ts() if now is None else now
    if not await is_mayor(db, mayor.user_id):
        raise CityError("Числа города назначает мэр.")
    one = lever(code)
    if one is None:
        raise CityError("Такого числа город не назначает.")
    if not one.fits(int(value)):
        raise CityError(
            f"{one.title}: от {one.low} до {one.high} {one.unit}."
        )
    row = await db.city_rule(code)
    if row["set_at"] and week_of(int(row["set_at"])) == week_of(moment):
        raise CityError(
            "Это число уже меняли на этой неделе. Решение мэра держится."
        )
    await db.set_city_rule(code, int(value), moment, mayor.user_id)
    await db.add_city_deed(
        "rule", mayor.user_id, moment, amount=int(value), note=one.title
    )
    logger.info(
        "Мэр %s назначил %s = %s", mayor.user_id, code, value
    )
    return f"{one.title}: {value} {one.unit}. С этого часа."


# ---------- бюджет, помилование и жалованье ----------
#
# Три решения, которые мэр принимает не числом, а поступком. У каждого
# свой недельный предел: власть, которой можно пользоваться без счёта,
# перестаёт быть решением и становится кнопкой.

# Сколько помилований в неделю. Три — хватает на своих и не хватает на
# всю семью; выбор «кого именно вытащить» сам по себе игра
PARDONS_PER_WEEK = 3

# Переводов между копилками — один в неделю. Деньги служб делятся в
# понедельник, и перекладывать их туда-сюда до самого дележа значило бы
# решать за людей, кто на этой неделе заработал
MOVES_PER_WEEK = 1


async def deeds_this_week(
    db: Database, kind: str, now: int
) -> list[dict]:
    """Решения этого вида, принятые на текущей неделе."""
    return await db.city_deeds(since=week_of(now), kind=kind, limit=50)


async def move_money(
    db: Database, mayor: Player, source: str, target: str, amount: int,
    now: int | None = None,
) -> str:
    """Переложить деньги между копилками служб и казной.

    Копилку службы в понедельник делят между её служащими, а казну —
    нет. Поэтому перевод это не бухгалтерия, а решение: мэр говорит,
    кто в городе на этой неделе заработал. Раз в неделю — чтобы деньги
    не перекладывали туда-сюда до самого дележа.
    """
    moment = now_ts() if now is None else now
    if not await is_mayor(db, mayor.user_id):
        raise CityError("Городские деньги двигает мэр.")
    if source == target:
        raise CityError("Из копилки в неё же не переводят.")
    for code in (source, target):
        if not purse_title(code):
            raise CityError("Такой копилки в городе нет.")
    if amount <= 0:
        raise CityError("Сколько переводить?")
    if await deeds_this_week(db, "budget", moment):
        raise CityError("Перевод на этой неделе уже был. Решение держится.")
    have = await db.service_vault(source)
    if have < amount:
        raise CityError(
            f"В копилке «{purse_title(source)}» только {have} 💰."
        )
    await db.add_to_service_vault(source, -amount)
    await db.add_to_service_vault(target, amount)
    await db.add_city_deed(
        "budget", mayor.user_id, moment, amount=amount,
        note=f"{purse_title(source)} → {purse_title(target)}",
    )
    logger.info(
        "Мэр %s перевёл %s: %s → %s", mayor.user_id, amount, source, target
    )
    return (
        f"{amount} 💰 ушли из копилки «{purse_title(source)}» "
        f"в «{purse_title(target)}»."
    )


def purse_title(code: str) -> str:
    """Имя копилки для экрана. Пусто — такой копилки нет."""
    from bot.game.services import get_service

    if code == CITY_VAULT:
        return "Казна города"
    service = get_service(code)
    return service.title if service else ""


async def pardon(
    db: Database, mayor: Player, user_id: int, now: int | None = None
) -> str:
    """Помиловать: снять ордера и выпустить из камеры.

    **Прощение мэра платит жертва.** Деньги по помилованному делу
    никто не возвращает: дело закрывается не задержанием, а властью, и
    возвращать с него нечего. Поэтому помилование видно всем — оно
    лежит в ленте решений, и по ней город судит мэра.

    **Привод остаётся.** Выпущенный из камеры не становится
    несудимым: следующий срок придёт к нему ступенью выше. Мэр дарит
    свободу, а не чистое имя.

    **Приговор суда мэру не подчиняется.** Суд — своя власть со своей
    мерой; мэр назначает судью, но не пишет приговоров за него.
    """
    from bot.game.police import POLICE_TERM, jail_left

    moment = now_ts() if now is None else now
    if not await is_mayor(db, mayor.user_id):
        raise CityError("Милует мэр города.")
    if user_id == mayor.user_id:
        raise CityError("Себя не милуют: это решение о другом.")
    done = await deeds_this_week(db, "pardon", moment)
    if len(done) >= PARDONS_PER_WEEK:
        raise CityError(
            f"На этой неделе помилований больше нет: их {PARDONS_PER_WEEK}."
        )
    who = await db.get_player(user_id)
    if who is None:
        raise CityError("Такого бойца в городе нет.")

    dropped = await db.pardon_cases(user_id, moment)
    sitting = await db.jail_sitting(user_id)
    freed = False
    if jail_left(int(sitting["until"]), moment):
        if str(sitting["reason"]) != POLICE_TERM:
            raise CityError("Это приговор суда: мэр его не отменяет.")
        await db.put_in_jail(
            user_id,
            moment,
            int(sitting["times"]),
            since=int(sitting["since"]),
            reason=str(sitting["reason"]),
        )
        freed = True
    if not dropped and not freed:
        raise CityError("Его не ищут и он не сидит: миловать не за что.")
    await db.add_city_deed(
        "pardon", mayor.user_id, moment, about=user_id,
        note=who.nickname,
    )
    logger.info(
        "Мэр %s помиловал %s: дел %s, из камеры %s",
        mayor.user_id, user_id, dropped, freed,
    )
    said = f"{who.nickname} помилован."
    if dropped:
        said += f" Снято дел: {dropped}."
    if freed:
        said += " Из камеры выпущен, привод остаётся."
    return said


async def pay_the_mayor(db: Database, now: int | None = None) -> int:
    """Жалованье мэра: раз в неделю, из казны. Отдаёт выплаченное.

    Кресло мэра было почётным: власть есть, денег нет. Теперь город
    платит ему, как платит начальникам, — но из своей казны, а не из
    копилки службы. Пустая казна — пустой карман: мэр, раздавший
    городские деньги, останется без жалованья сам.

    Сводит неделю тот, кто смотрит на администрацию: часов у клуба нет
    нигде, и заводить их ради одной выплаты незачем.
    """
    moment = now_ts() if now is None else now
    seat = await db.mayor()
    user_id = int(seat.get("user_id") or 0)
    if user_id <= 0:
        return 0
    if await deeds_this_week(db, "salary", moment):
        return 0
    paid = await spend(db, MAYOR_SALARY)
    if not paid:
        return 0
    one = await db.get_player(user_id)
    if one is None:  # pragma: no cover - мэра стёрли
        return 0
    one.credits += paid
    await db.save_player(one)
    await db.add_city_deed(
        "salary", user_id, moment, amount=paid, note="Жалованье мэра"
    )
    logger.info("Мэру %s выплачено жалованье %s", user_id, paid)
    return paid


async def city_prices(db: Database) -> dict[str, int]:
    """Все пять чисел разом — экрану и тем, кто считает деньги."""
    return {one.code: await price(db, one.code) for one in levers_of()}


def levers_of():
    from bot.game.city import levers

    return levers()


__all__ = [
    "CityError",
    "MOVES_PER_WEEK",
    "PARDONS_PER_WEEK",
    "city_prices",
    "move_money",
    "pardon",
    "parking_price",
    "pay_the_mayor",
    "purse_title",
    "collect",
    "is_mayor",
    "price",
    "set_price",
    "spend",
    "treasury",
]
