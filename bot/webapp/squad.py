"""Отряд глазами мини-аппа: вкладка, карточка бойца и витрина найма.

Правил тут нет — их держат `bot.game.squad` и `bot.squad_service`.
Здесь перевод в json.

**Карточка бойца — это карточка игрока.** Боец лежит в `players`, и
`build_card` рисует его тем же кодом, что и человека: те же
характеристики, тот же инвентарь, те же слоты. Своя карточка для NPC
означала бы вторую вёрстку, которая отстаёт от первой на одну правку.

Сверху к ней дописано то, чего у игрока не бывает: звёздность, лицо из
пула, хозяин и где боец сейчас — на точке, в больнице или свободен.

**Витрина найма ничего не решает.** Она показывает то, что уже лежит в
базе; бросок, цены и пересмотры — в службе. Поэтому открыть вкладку
можно сколько угодно раз, и это ничего не стоит и ничего не меняет.
"""

from __future__ import annotations

from typing import Any

from bot.database import Database
from bot.game.art import recruit_face
from bot.game.classes import FIGHTER_CLASSES
from bot.game.gear import RING_SLOTS
from bot.game.health import now_ts
from bot.game.locations import Service
from bot.game.squad import SQUAD_LIMIT, hire_price
from bot.models import Player
from bot.squad_service import fighters, showcase
from bot.webapp.bank import purse_payload
from bot.webapp.card import build_card, item_payload, slot_payload


# Что написано под пустым отрядом. Строка вынесена сюда, потому что её
# читают в двух местах: экран и проверка экрана. Переписанная в одном
# из них, она разошлась бы молча
EMPTY_NOTE = (
    "В вашем отряде пока нет бойцов. Нанять их можно в Школе боевых искусств."
)


def where_is(row: dict) -> tuple[str, str]:
    """Где боец и что об этом написать: код состояния и слова.

    Три состояния, и у каждого своя кнопка на экране: лежачего
    забирают, стоящего на точке снимают, свободного ставят.
    """
    if row["hospital_at"]:
        return "hospital", "В больнице"
    if row["spot"]:
        return "spot", "Держит точку"
    return "free", "Свободен"


def fighter_row(row: dict, npc: Player, now: int | None = None) -> dict[str, Any]:
    """Боец строкой во вкладке «Отряды»: лицо, класс, уровень, звёзды."""
    moment = now_ts() if now is None else now
    fclass = FIGHTER_CLASSES[npc.class_code]
    state, said = where_is(row)
    hp = npc.current_hp(moment)
    return {
        "id": npc.user_id,
        "name": npc.nickname,
        "level": npc.level,
        "stars": row["stars"],
        "face": recruit_face(row["face"]),
        "fclass": npc.class_code,
        "class_title": fclass.title,
        "class_emoji": fclass.emoji,
        "hp": hp,
        "max_hp": npc.max_hp,
        "state": state,
        "state_text": said,
        "spot": row["spot"],
        # Идёт ли с хозяином в групповой бой и в рейд
        "in_party": bool(row["in_party"]),
        # Приём пятизвёздочного: без этой строки звёздность снова
        # читалась бы одними бонусными очками характеристик
        "trick": trick_of(npc),
    }


def trick_of(npc: Player) -> dict[str, Any] | None:
    """Приём бойца для экрана. Пусто — приёма у него нет.

    Приём у бойца один, и выбирать из слотов не приходится: берём
    первый, какой есть. Появись у бойцов второй — правило придётся
    написать здесь же, а не раздать по экранам.
    """
    from bot.content.abilities import get_ability

    for code in npc.loadout.slots:
        ability = get_ability(code)
        if ability is None:  # pragma: no cover - приём стёрли из каталога
            continue
        return {
            "code": ability.code,
            "title": ability.title,
            "icon": ability.icon,
            "note": ability.note,
        }
    return None


async def build_squad(
    db: Database, owner: Player, now: int | None = None
) -> dict[str, Any]:
    """Вкладка «Отряды»: кто есть и сколько мест осталось."""
    moment = now_ts() if now is None else now
    held = await fighters(db, owner.user_id)
    return {
        "limit": SQUAD_LIMIT,
        "rows": [fighter_row(row, npc, moment) for row, npc in held],
        # Пустой отряд — не ошибка, а начало: про это и пишут словами
        "note": "" if held else EMPTY_NOTE,
    }


def wear_hired_face(card: dict[str, Any], npc: Player, number: int) -> str:
    """Поставить бойцу в рамку то лицо, с которым его наняли.

    `build_card` его не знает: у игрока лицо берётся от образа, а у
    бойца образа нет вовсе — его лицо лежит в строке отряда. Без этой
    правки в рамке стоял бы классовый аватар, и купленный боец
    оказывался бы другим человеком — в отряде одним, в клубе другим.

    Правка нужна всюду, где карточку бойца собирают, а собирают её в
    двух местах: в разделе «Отряд» и под значком ℹ️ в клубе. Поэтому
    она живёт здесь, а не в каждом из них своей копией.

    Возвращает адрес лица: он нужен и самой карточке, отдельным полем.
    """
    face = recruit_face(number)
    card["avatar"] = dict(
        card.get("avatar") or {},
        url=face,
        look="",
        look_title=npc.fclass.title,
        photo=False,
    )
    return face


async def build_fighter(
    db: Database,
    owner: Player,
    npc_id: int,
    bot_token: str,
    now: int | None = None,
) -> dict[str, Any] | None:
    """Карточка бойца: всё, что у игрока, плюс звёзды и место службы.

    Смотреть её может только хозяин: чужой отряд — это чужая сила, и
    разглядывать её до боя незачем. Пусто — боец не его или его нет.
    """
    moment = now_ts() if now is None else now
    row = await db.squad_row(npc_id)
    if row is None or row["owner_id"] != owner.user_id:
        return None
    npc = await db.get_player(npc_id)
    if npc is None:
        return None
    state, said = where_is(row)
    lot = await db.transfer_of(npc_id)
    # Смотрит хозяин, и карточка должна быть «своей»: иначе страница
    # спрячет инвентарь, который он как раз и пришёл менять
    card = build_card(npc, bot_token, viewer_id=npc_id, now=moment)
    face = wear_hired_face(card, npc, row["face"])
    card.update(
        {
            "squad": True,
            "stars": row["stars"],
            "face": face,
            "owner_id": row["owner_id"],
            "state": state,
            "state_text": said,
            "spot": row["spot"],
            "in_party": bool(row["in_party"]),
            # Выставлен ли на трансферном рынке и почём
            "listed": bool(lot),
            "price": int(lot["price"]) if lot else 0,
        }
    )
    return card


async def build_gear(
    db: Database,
    owner: Player,
    npc_id: int,
    now: int | None = None,
) -> dict[str, Any] | None:
    """Вещи бойца: что на нём, что при нём и что можно выдать из своего.

    **Требования считаем по бойцу, а не по хозяину** — и для его
    рюкзака, и для хозяйского. Хозяину важно одно: наденет ли это
    боец. Своя мерка в списке «выдать» означала бы, что вещь, которая
    у хозяина светится зелёным, у бойца не надевается, и понять это
    можно было бы только нажатием.

    Владения у бойца не спрашивают вовсе (`Player.mastery_gaps`), а
    уровень и статы спрашивают — поэтому в строках стоят обычные
    требования, и красными в них бывают ровно эти две причины.

    Пусто — боец не этого хозяина или его уже нет.
    """
    moment = now_ts() if now is None else now
    row = await db.squad_row(npc_id)
    if row is None or row["owner_id"] != owner.user_id:
        return None
    npc = await db.get_player(npc_id)
    if npc is None:  # pragma: no cover - сломанная база
        return None
    state, said = where_is(row)
    return {
        "npc": npc_id,
        "name": npc.nickname,
        "level": npc.level,
        "stars": row["stars"],
        "face": recruit_face(int(row["face"])),
        "state": state,
        "state_text": said,
        "trick": trick_of(npc),
        # На бойце, при бойце и у хозяина. Третий список — то, что
        # можно выдать: надетое с себя хозяин снимает сам
        "worn": [item_payload(npc, owned) for owned in npc.equipped],
        "bag": [item_payload(npc, owned) for owned in npc.backpack],
        "mine": [item_payload(npc, owned) for owned in owner.backpack],
        # Три клетки колец бойца. У кольца мест три, и они равноправны:
        # в какое класть — решает хозяин, а решить он может, только
        # видя, какое свободно и какое кольцо новое сменит. Клетки
        # описаны тем же `slot_payload`, что и на карточке: окно
        # выбора одно на себя и на бойца
        "rings": [
            slot_payload(npc.equipment, slot, npc.fclass)
            for slot in RING_SLOTS
        ],
        "at": moment,
    }


async def build_hire(
    db: Database, player: Player, now: int | None = None
) -> dict[str, Any]:
    """Вкладка «Найм бойцов» в школе: трое на неделю и цена пересмотра."""
    moment = now_ts() if now is None else now
    shop = await showcase(db, player, moment)
    cards = []
    for one in shop["cards"]:
        fclass = FIGHTER_CLASSES[one["class_code"]]
        price = player.price_here(hire_price(one["stars"]), moment, Service.DOJO)
        cards.append(
            {
                "slot": one["slot"],
                "name": one["name"],
                "stars": one["stars"],
                "price": price,
                # Хватает ли денег в том кошельке, которым здесь платят.
                # Считает сервер: у страницы кошелька два, и решать по
                # наличным она не вправе — счёт для школы такие же деньги
                "affordable": player.can_afford(price, moment, Service.DOJO),
                "face": recruit_face(one["face"]),
                "fclass": one["class_code"],
                "class_title": fclass.title,
                "class_emoji": fclass.emoji,
                "taken": bool(one["taken"]),
            }
        )
    roll_price = player.price_here(shop["roll_price"], moment, Service.DOJO)
    return {
        "cards": cards,
        "squad": shop["squad"],
        "limit": shop["limit"],
        "rolls_left": shop["rolls_left"],
        "roll_price": roll_price,
        "roll_affordable": player.can_afford(roll_price, moment, Service.DOJO),
        "credits": player.credits,
        # Чем здесь платят и чем ещё можно: над витриной стоит тот же
        # переключатель, что в лавке и в зале. Школа берёт карту, и
        # счёт для неё — такие же деньги, как наличные в кармане
        "purse": purse_payload(player, moment, Service.DOJO),
        # Все кандидаты выходят первым уровнем: про это написано на
        # экране, иначе звёздность читалась бы как сила сегодня
        "note": (
            "Все кандидаты приходят первого уровня. Звёзды — это не сила "
            "сейчас, а то, насколько быстро боец растёт."
        ),
    }


async def _lot_face(db: Database, npc_id: int) -> dict[str, Any] | None:
    """Боец в строке рынка: кто он и чем хорош.

    Отдаём то же, что видно в отряде, — лицо, класс, уровень, звёзды.
    Характеристики не показываем: их считает формула по этим же трём
    числам, и строка стала бы вдвое длиннее, не сказав нового.
    """
    row = await db.squad_row(npc_id)
    if row is None:
        return None
    npc = await db.get_player(npc_id)
    if npc is None:  # pragma: no cover - сломанная база
        return None
    fclass = FIGHTER_CLASSES[npc.class_code]
    return {
        "id": npc_id,
        "name": npc.nickname,
        "level": npc.level,
        "stars": int(row["stars"]),
        "face": recruit_face(int(row["face"])),
        "class_title": fclass.title,
        "class_emoji": fclass.emoji,
    }


async def build_market(
    db: Database, player: Player, now: int | None = None
) -> dict[str, Any]:
    """Трансферный рынок: чужие лоты, свои лоты и свои предложения.

    Три полки, потому что три разных вопроса: кого можно взять, кого у
    меня просят и что я сам предложил. Свалить их в одну значило бы
    заставить искать своё среди чужого.
    """
    from bot.transfer_service import MAX_PRICE, MIN_PRICE

    moment = now_ts() if now is None else now
    held = await db.squad_of(player.user_id)
    free = [row for row in held if not row["hospital_at"] and not row["spot"]]
    room = len(held) < SQUAD_LIMIT

    lots: list[dict[str, Any]] = []
    mine: list[dict[str, Any]] = []
    for lot in await db.list_transfers():
        card = await _lot_face(db, int(lot["npc_id"]))
        if card is None:  # pragma: no cover - бойца уже нет
            continue
        owner = await db.get_player(int(lot["owner_id"]))
        price = int(lot["price"])
        card = dict(
            card,
            price=price,
            owner=owner.nickname if owner else "боец",
            owner_id=int(lot["owner_id"]),
        )
        if int(lot["owner_id"]) == player.user_id:
            card["bids"] = [
                {
                    "id": int(bid["id"]),
                    "buyer": (
                        (await db.get_player(int(bid["buyer_id"]))).nickname
                        if await db.get_player(int(bid["buyer_id"]))
                        else "боец"
                    ),
                    "give": await _lot_face(db, int(bid["give_id"]))
                    if bid["give_id"]
                    else None,
                    "extra": int(bid["extra"]),
                }
                for bid in await db.transfer_bids(int(lot["npc_id"]))
            ]
            mine.append(card)
            continue
        # Почему нельзя — словами и до нажатия: цена на кнопке и так
        # видна, а остальное игрок узнавал бы отказом
        why = ""
        if card["level"] > player.level:
            why = f"Он {card['level']} уровня, а ты {player.level}."
        elif not room:
            why = "В отряде нет места."
        elif player.credits < price:
            why = "Не хватает кредитов."
        card["can_buy"] = not why
        card["why"] = why
        lots.append(card)

    offers: list[dict[str, Any]] = []
    for lot in await db.list_transfers():
        for bid in await db.transfer_bids(int(lot["npc_id"])):
            if int(bid["buyer_id"]) != player.user_id:
                continue
            card = await _lot_face(db, int(lot["npc_id"]))
            if card is None:  # pragma: no cover
                continue
            offers.append(
                {
                    "id": int(bid["id"]),
                    "lot": card,
                    "give": await _lot_face(db, int(bid["give_id"]))
                    if bid["give_id"]
                    else None,
                    "extra": int(bid["extra"]),
                }
            )

    return {
        "lots": lots,
        "mine": mine,
        "offers": offers,
        # Кого можно выставить или положить в обмен: занятые не идут
        "free": [
            await _lot_face(db, int(row["npc_id"])) for row in free
        ],
        "squad": len(held),
        "limit": SQUAD_LIMIT,
        "credits": player.credits,
        "min_price": MIN_PRICE,
        "max_price": MAX_PRICE,
        "note": (
            "Боец уходит без вещей: за экипировку платил хозяин, и она "
            "остаётся у него."
        ),
    }


__all__ = [
    "EMPTY_NOTE",
    "build_fighter",
    "build_hire",
    "build_market",
    "build_squad",
    "fighter_row",
    "wear_hired_face",
    "where_is",
]
