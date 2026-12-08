"""Инвентарь: покупка, надевание, починка и износ после боёв.

Здесь собраны все действия с вещами — ими пользуются и мини-апп, и лавка
в личке бота, чтобы правила были одни на всех.
"""

from __future__ import annotations

import random

from bot.database import Database
from bot.game.health import now_ts
from bot.game.locations import Service
from bot.game.market import buyback
from bot.game.equipment import (
    REPAIR_PRICE_PER_POINT,
    RING_SLOTS,
    Item,
    OwnedItem,
    RepairResult,
    Slot,
    apply_fight_wear,
    describe_mastery,
    describe_requirements,
    get_item,
    hold_required,
    repair,
)
from bot.game.mastery import closed_phrase
from bot.models import Player


class InventoryError(Exception):
    """Ошибка, которую можно показать игроку как есть."""


async def buy(
    db: Database,
    player: Player,
    code: str,
    service: Service | None = None,
    now: int | None = None,
) -> OwnedItem:
    """Купить вещь в лавке. Надевать можно потом — хоть через пять уровней.

    Место передаёт тот, кто знает, где боец стоит: от места зависит, какую
    скидку даёт карта. Места нет — платят наличными и по полной цене, и
    это не оплошность: у лавки в личке бота адреса нет.
    """
    item: Item | None = get_item(code)
    if item is None or item.retired:
        # Снятую с прилавка вещь кнопкой не купить — её там нет; но код
        # приходит от игрока, и старая кнопка в чужой переписке осталась
        raise InventoryError("Такого товара в лавке нет.")
    if player.level < item.level_required:
        raise InventoryError(
            f"«{item.title}» открывается на {item.level_required} уровне, "
            f"а у тебя {player.level}."
        )
    moment = now_ts() if now is None else now
    price = player.price_here(item.price, moment, service)
    if not player.can_afford(price, moment, service):
        raise InventoryError(
            f"Не хватает кредитов: «{item.title}» стоит {price} 💰, "
            f"а {player.purse_note(moment, service)}."
        )

    player.pay(price, moment, service, about=f"Покупка {item.title}")
    await db.save_player(player)
    owned = await db.add_gear(player.user_id, item.code)
    player.gear.append(owned)
    return owned


async def settle_gear(db: Database, player: Player) -> list[OwnedItem]:
    """Снять всё, что осталось без опоры, и записать это в базу."""
    dropped = player.settle_gear()
    for owned in dropped:
        await db.save_gear(owned)
    return dropped


def default_slot(player: Player, item: Item) -> Slot:
    """В какую клетку вещь пойдёт, если её не назвали.

    У всех вещей клетка одна, и выбирать не из чего: занята — вещь из неё
    уедет в рюкзак. У кольца клеток три, и это другое дело: кольца носят
    по нескольку, и новое должно ложиться в свободную, а не сбивать
    надетое. Заполняются они справа налево — с мизинца рабочей руки.

    Все три заняты — не снимаем ничего молча: боец выбирает сам, с каким
    кольцом расстаться, а служба говорит, что выбор за ним.
    """
    if not item.is_ring:
        return item.slots[0]
    free = next(
        (one for one in RING_SLOTS if player.gear_in_slot(one) is None), None
    )
    if free is None:
        raise InventoryError(
            "У вас заполнены все слоты колец, сначала снимите одно из них, "
            "чтобы надеть новое."
        )
    return free


def _hands_allow(player: Player, item: Item, target: Slot) -> str:
    """Почему эта рука сейчас занята не тем. Пусто — надевать можно.

    Две руки связаны, и связь у них односторонняя: вторая рука живёт
    при основной. Поэтому проверок две — нож без оружия в основной руке
    и щит рядом с двуручным, — и обе отвечают словами, а не молчанием:
    пустая вторая рука, в которую ничего не кладётся, выглядит поломкой.
    """
    if target is not Slot.OFFHAND:
        return ""
    weapon = player.gear_in_slot(Slot.WEAPON)
    if weapon is not None and weapon.item.two_handed:
        return (
            f"«{weapon.title}» занимает обе руки. Сними его, "
            "если нужна вторая рука."
        )
    if item.is_weapon and weapon is None:
        return "Второе оружие берут в пару к первому: основная рука пуста."
    return ""


async def equip(
    db: Database, player: Player, item_id: int, slot: Slot | None = None
) -> OwnedItem:
    """Надеть вещь из инвентаря. Занятый слот освобождается сам."""
    owned = player.find_gear(item_id)
    if owned is None:
        raise InventoryError("Такой вещи в инвентаре нет.")
    if owned.is_equipped:
        raise InventoryError(f"«{owned.title}» уже надета.")

    target = slot or default_slot(player, owned.item)
    if target not in owned.item.slots:
        raise InventoryError(f"«{owned.title}» в этот слот не надевается.")

    hands = _hands_allow(player, owned.item, target)
    if hands:
        raise InventoryError(hands)

    busy = player.gear_in_slot(target)
    # Уходящая из слота вещь в зачёт не идёт: иначе она поддерживала бы
    # сама себя — сняли меч, а требования считаются так, будто он на бойце.
    if not player.can_equip(owned.item, without=busy):
        raise InventoryError(
            f"Пока не по плечу: нужно {describe_requirements(owned.item)}."
        )

    # Владение спрашивается здесь, а не в `can_equip`: по той проверке
    # `settle_gear` снимает с бойца то, что ему больше не по плечу, — и
    # владение сняло бы оружие со всего города задним числом. Правило
    # одно: вещь требует вида и хвата, когда её надевают
    gaps = player.mastery_gaps(owned.item, target)
    # Закрытое классу говорим первым и другими словами: очки тут не
    # помогут, и отправлять бойца «раскладывать очки» было бы отправить
    # его за тем, чего ему не выдадут. Остальные нехватки — это долг,
    # который можно закрыть, и текст у них прежний
    if "closed" in gaps:
        shut = hold_required(owned.item, target)
        raise InventoryError(
            f"{closed_phrase(player.fclass.title, shut)} "
            "Эту вещь ему не надеть."
        )
    if gaps:
        raise InventoryError(
            "Не хватает владения: "
            f"{describe_mastery(owned.item, gaps, target)}. "
            "Очки раскладывают в карточке бойца."
        )

    if busy is not None:
        busy.slot = None
        await db.save_gear(busy)

    # Двуручное занимает и вторую руку: что там стояло, уезжает в
    # рюкзак. Молча отказать было бы хуже — боец выбрал оружие, и
    # выбор надо исполнить, а не объяснять, почему он невозможен
    if owned.item.two_handed and target is Slot.WEAPON:
        second = player.gear_in_slot(Slot.OFFHAND)
        if second is not None:
            second.slot = None
            await db.save_gear(second)

    owned.slot = target
    await db.save_gear(owned)
    # Ушедшая вещь могла держать что-то ещё — проверяем всё надетое
    player.dropped_gear = await settle_gear(db, player)
    return owned


async def unequip(db: Database, player: Player, slot: Slot) -> OwnedItem:
    """Снять вещь со слота — она вернётся в инвентарь.

    Вместе с ней уходит всё, что на ней держалось: нож, надетый под чужую
    прибавку к интуиции, без неё бойцу уже не по плечу.
    """
    owned = player.gear_in_slot(slot)
    if owned is None:
        raise InventoryError("Слот и так пуст.")
    owned.slot = None
    await db.save_gear(owned)
    # Сняли основную руку — второе оружие остаётся без пары: оно живёт
    # при первом, а не само по себе. Уводим его в рюкзак, а не
    # запрещаем снятие: запрет держал бы бойца в чужой сборке
    if slot is Slot.WEAPON:
        second = player.gear_in_slot(Slot.OFFHAND)
        if second is not None and second.item.is_weapon:
            second.slot = None
            await db.save_gear(second)
    player.dropped_gear = await settle_gear(db, player)
    return owned


async def repair_item(
    db: Database,
    player: Player,
    item_id: int,
    points: int | None = None,
    rng: random.Random | None = None,
    service: Service | None = None,
    now: int | None = None,
) -> RepairResult:
    """Починить вещь за кредиты: один пункт износа — один кредит.

    Картой платить можно, а скидки нет: банк её в мастерской не обещал.
    """
    owned = player.find_gear(item_id)
    if owned is None:
        raise InventoryError("Такой вещи в инвентаре нет.")
    if owned.wear <= 0:
        raise InventoryError(f"«{owned.title}» и так как новая.")

    points = owned.wear if points is None else max(0, min(points, owned.wear))
    if points <= 0:
        raise InventoryError("Чинить нужно хотя бы на один пункт.")
    moment = now_ts() if now is None else now
    price = player.price_here(points * REPAIR_PRICE_PER_POINT, moment, service)
    if not player.can_afford(price, moment, service):
        raise InventoryError(
            f"Не хватает кредитов: починка на {points} — это {price} 💰, "
            f"а {player.purse_note(moment, service)}."
        )

    result = repair(owned, points, rng)
    player.pay(
        player.price_here(result.price, moment, service),
        moment,
        service,
        about=f"Починка {owned.title}",
    )
    await db.save_player(player)
    if result.destroyed:
        await db.delete_gear(owned.id)
        player.drop_gear(owned)
    else:
        await db.save_gear(owned)
    return result


async def hand_in(db: Database, player: Player, item_id: int) -> tuple[str, int]:
    """Сдать вещь обратно в лавку. Вернуть её название и что за неё дали.

    Износ на выплату не влияет: лавка берёт вещь как есть, хоть целую, хоть
    в труху. Надетую не принимаем — сними, а потом сдавай: иначе вещь
    исчезала бы прямо со слота, утаскивая за собой соседнюю.
    """
    owned = player.find_gear(item_id)
    if owned is None:
        raise InventoryError("Такой вещи в инвентаре нет.")
    if owned.is_equipped:
        raise InventoryError(
            f"«{owned.title}» на тебе надета. Сними её — тогда и сдавай."
        )
    paid = buyback(owned.item)
    if paid <= 0:
        raise InventoryError(f"«{owned.title}» лавка не принимает.")

    await db.delete_gear(owned.id)
    player.gear = [row for row in player.gear if row.id != owned.id]
    player.credits += paid
    await db.save_player(player)
    return owned.title, paid


async def wear_after_fight(
    db: Database, player: Player, won: bool | None, rng: random.Random | None = None
) -> list[OwnedItem]:
    """Пройтись износом по надетому. Вернуть то, что рассыпалось в труху.

    `won` — исход боя, как в рейтинге: `None` означает ничью, а не
    поражение. Снашивает вещи только поражение.
    """
    damaged, broken = apply_fight_wear(player.equipped, won, rng)
    for owned in damaged:
        if owned.is_worn_out:
            await db.delete_gear(owned.id)
            player.drop_gear(owned)
        else:
            await db.save_gear(owned)
    # Рассыпавшаяся вещь могла держать соседнюю — та уходит в рюкзак
    player.dropped_gear = await settle_gear(db, player)
    return broken
