"""Сборка данных карточки персонажа для мини-аппа."""

from __future__ import annotations

import time

from bot.game.clock import club_time
from bot.game.classes import ALL_STATS, ALL_ZONES, FighterClass, Stats, get_class
from bot.game.combat import (
    MAX_ACCURACY_TOTAL,
    MAX_ANTICRIT_TOTAL,
    MAX_BLOCK_HOLD,
    MAX_COUNTER_CHANCE,
    MAX_CRIT_TOTAL,
    MAX_DODGE_TOTAL,
    total_accuracy,
    total_anticrit,
    total_block_hold,
    total_counter,
    total_crit,
    total_dodge,
)
from bot.game.economy import MAX_LEVEL, MICRO_UPS_PER_LEVEL, exp_at_up
from bot.game.equipment import (
    ALL_SLOTS,
    JEWEL_SLOTS,
    LEFT_SLOTS,
    UNDER_SLOTS,
    FAN_SHELF,
    JEWEL_SHELF,
    MAGIC_ITEMS,
    RIGHT_SLOTS,
    SET_TITLES,
    Equipment,
    Item,
    OwnedItem,
    Slot,
    get_item,
    next_step,
    power_percent,
    set_power,
    shop_sections,
)
from bot.game.abilities import MAX_ABILITIES, TIERS, TIER_COST
from bot.game.gear import HAND_TITLES, ModKind, hold_required
from bot.game.market import FEE as MARKET_FEE, buyback
from bot.game.health import (
    FULL_REGEN_SECONDS,
    HealthState,
    format_duration,
    now_ts,
)
from bot.game.locations import Service, get_location
from bot.game.looks import DEFAULT_LOOK, class_look, get_look
from bot.game.trainer import TRAINER_EMOJI, TRAINER_ID, TRAINER_NAME
from bot.game import pro
from bot.game.presence import is_online, plural, presence_text
from bot.game.pro import current_offer
from bot.game.potions import (
    POTIONS,
    effects_bonus,
    PASS_CODE,
    PASS_EMOJI,
    PASS_TITLE,
    SECTION_CODE,
    SECTION_EMOJI,
    SECTION_TITLE,
    ActiveEffect,
    Potion,
    spell_duration,
)
from bot.game.stats import derive
from bot.game.store import PACKS
from bot.models import Player
from bot.webapp.auth import sign_avatar
from bot.webapp.clans import fighter_badges
from bot.webapp.bank import purse_payload
from bot.webapp.cars import driving_payload
from bot.webapp.documents import build_documents
from bot.webapp.services import service_badge

# Ссылка на аватар живёт час — столько же, сколько открытая карточка
AVATAR_TTL = 60 * 60

STATE_COLORS = {
    HealthState.HURT: "red",
    HealthState.RECOVERING: "yellow",
    HealthState.READY: "green",
}


def format_birthday(created_at: str | None) -> str:
    """«2013-10-26 22:31:00» → «27.10.13 01:31»: час рождения московский."""
    if not created_at:
        return "—"
    # Метку из будущей версии показываем как есть: лучше непонятная
    # строка, чем прочерк на месте дня рождения
    return club_time(created_at) or created_at


# Как клетка называется на кукле. Верхняя одежда и футболка делят одну
# клетку — она и называется по месту, а не по вещи.
CELL_TITLES: dict[Slot, str] = {Slot.JACKET: "тело"}


def kit_payload(item: Item, equipment: Equipment | None = None) -> dict:
    """Строка комплекта: сколько вещей набора надето и что это даёт.

    Пусто — вещь не из набора. Лестницу силы тянет только оружие, но
    строка стоит на каждой вещи набора: по ней и видно, сколько собрано
    и сколько осталось до следующей ступени.

    Без экипировки (на прилавке у чужой вещи) счёт нулевой, а ступени
    всё равно показываем: покупатель должен понимать, за что платит.
    """
    if not item.kit:
        return {}
    worn = equipment.kit_worn(item.kit) if equipment is not None else 0
    power = set_power(worn)
    step = next_step(worn)
    title = SET_TITLES.get(item.kit, item.kit)
    whose = "оружие" if item.is_weapon else "оружие набора"
    text = (
        f"Набор «{title}»: надето {worn} "
        f"{plural(worn, 'вещь', 'вещи', 'вещей')} — "
        f"{whose} работает на {power_percent(power)}%."
    )
    if step is not None:
        need = step[0] - worn
        text += (
            f" Ещё {need} {plural(need, 'вещь', 'вещи', 'вещей')} — "
            f"и {power_percent(step[1])}%."
        )
    return {
        "code": item.kit,
        "title": title,
        "worn": worn,
        "power": power_percent(power),
        "weapon": item.is_weapon,
        "next": (
            {"need": step[0], "power": power_percent(step[1])}
            if step is not None
            else {}
        ),
        "text": text,
    }


def worn_payload(
    owned: OwnedItem,
    fclass: FighterClass | None = None,
    equipment: Equipment | None = None,
) -> dict:
    """Надетая вещь так, как её показывает клетка куклы.

    Свойства вещи идут сюда целиком, а не одной строкой: по нажатию на
    клетку куклы их показывают списком, как в рюкзаке. Строка `bonus`
    при этом остаётся — она короткая и годится для подсказки.

    **`slot` — куда вещь надета, а не куда она надевается.** Разница
    видна на оружии во второй руке: сам предмет знает слот `weapon`,
    а лежит он в `offhand`. Страница снимает вещь по этому полю, и пока
    здесь стоял слот предмета, нажатие на вторую руку снимало оружие из
    первой — а второе нажатие отвечало «слот и так пуст», хотя в клетке
    оружие было видно.

    **Числа — те, с которыми вещь работает на этом бойце.** Не только с
    модификацией, но и с комплектом: оружие собранного набора бьёт
    сильнее, чем написано в лавке, и в строке урона внизу карточки стоит
    именно это число. Показывать в клетке лавочное значило бы спорить с
    самим собой — так уже было с ожерельем, которое в кукле лежало
    полосой, а в карточке квадратом.
    """
    # Вещь, как она работает на бойце: с заточкой и с комплектом
    shown = equipment.grown(owned) if equipment is not None else owned.real
    in_hands = weapon_in_hands(shown, fclass)
    return {
        "id": owned.id,
        "slot": (owned.slot or owned.item.slot).value,
        "code": owned.code,
        "title": owned.title,
        "icon": owned.emoji,
        "image": owned.image,
        "bonus": shown.describe_bonus(),
        "bonuses": bonuses_payload(shown, fclass, owned),
        # Чем берут эту вещь: вид, хват и требуемое владение
        "arming": arming_payload(shown),
        # Класс меняет урон оружия — говорим об этом там же, где число
        "in_hands": f"У {fclass.title.lower()}а в руках: {in_hands}"
        if in_hands
        else "",
        "wear": owned.wear,
        "max_wear": owned.max_wear,
        "wear_text": owned.describe_wear(),
        # Форма клетки, в которой вещь надета: по нажатию на клетку её
        # карточку рисует тот же код, что и строку рюкзака, и без этого
        # поля ожерелье в карточке показывалось квадратом, хотя в самой
        # клетке лежало полосой. Берём её у клетки, а не у предмета:
        # кольцо знает свою правую, а надето может быть в любой из трёх
        "shape": (owned.slot or owned.item.slot).shape,
        # Комплект: сколько вещей набора на бойце и во что это
        # превращает его оружие
        "kit": kit_payload(owned.item, equipment),
        "mod": mod_mark(owned),
    }


def slot_payload(
    equipment: Equipment, slot: Slot, fclass: FighterClass | None = None
) -> dict:
    owned = equipment.get(slot)
    # Что надето под этой вещью: футболка под верхней одеждой
    under_slot = UNDER_SLOTS.get(slot)
    under = equipment.get(under_slot) if under_slot else None
    # Верхняя вещь и нижняя описываются одинаково: раньше верхнюю
    # собирали здесь руками, и стоило добавить вещи свойство, как оно
    # доезжало до футболки и не доезжало до куртки над ней
    return {
        "slot": slot.value,
        "title": slot.title,
        # Название клетки: у тела оно своё, потому что вещей в ней две
        "cell_title": CELL_TITLES.get(slot, slot.title),
        "under_title": under_slot.title if under_slot else "",
        "under": worn_payload(under, fclass, equipment) if under else None,
        "placeholder": slot.emoji,
        "placeholder_image": slot.placeholder,
        # Какой клеткой слот рисуется: квадрат, широкая полоса ожерелья
        # или колечко. Форму решает сервер — см. `Slot.shape`
        "shape": slot.shape,
        "item": worn_payload(owned, fclass, equipment) if owned else None,
    }


def requirements_payload(player: Player, item: Item) -> list[dict]:
    """Что нужно, чтобы надеть вещь, и что из этого у бойца уже есть.

    «Есть» считается по надетому: меч с прибавкой к интуиции открывает нож,
    до которого боец сам не дотягивается, — значит и в требованиях должно
    стоять то число, по которому решает сервер.

    Недостаток перечисляется порознь — уровень, каждая характеристика,
    вид оружия и навык боя отдельными строками: «нельзя» одной строкой
    не говорит, что именно докупать, а вид и навык докупаются
    по-разному, из разных пулов и под разными кнопками.

    Владение считается для основной руки. Лёгкое оружие годится и во
    вторую, но строка о «Втором оружии» в карточке вещи сбивала бы с
    толку: нож прежде всего оружие своего вида, а вторая рука — это
    выбор сборки, а не свойство ножа.
    """
    missing = set(player.missing_for(item))
    rows = [
        {
            "code": "level",
            "title": "Уровень",
            "need": item.level_required,
            "have": player.level,
            "ok": "level" not in missing,
        }
    ]
    for stat in ALL_STATS:
        need = item.requires.get(stat)
        if need:
            rows.append(
                {
                    "code": stat.value,
                    "title": stat.title.capitalize(),
                    "emoji": stat.emoji,
                    "need": need,
                    "have": player.worn_stats.get(stat),
                    "ok": stat.value not in missing,
                }
            )
    return rows + mastery_rows(player, item)


def mastery_rows(player: Player, item: Item) -> list[dict]:
    """Строки владения в требованиях вещи: вид оружия и навык боя.

    Городским этих строк не рисуем вовсе: очков владения у них нет, их
    оружие приходит вместе с ними, — и перечислять городскому недостачу
    значило бы показывать на его карточке долг, которого не бывает.

    Одежде и огнестрелу владения не нужно, и строк у них нет: порог у
    таких вещей нулевой, а требование в ноль — это не требование.

    Хват, закрытый классу, приезжает отметкой `closed` и причиной
    словами: число в такой строке ничего не значит, потому что порога,
    до которого боец дорастёт, у него нет.
    """
    if player.user_id <= 0 or not item.mastery_required:
        return []

    from bot.game.mastery import HoldType, WeaponFamily, closed_phrase

    gaps = set(player.mastery_gaps(item))
    rows: list[dict] = []
    if item.family:
        family = WeaponFamily(item.family)
        rows.append(
            {
                "code": "family",
                "title": family.title,
                "emoji": family.emoji,
                "need": item.mastery_required,
                "have": player.mastery_in(item.family),
                "ok": "family" not in gaps,
            }
        )
    code = hold_required(item)
    if code:
        hold = HoldType(code)
        # Закрытому классу хвату число не нужно: порога, который боец
        # когда-нибудь закроет, у него нет. Вместо «щиты 4» пишем, что
        # это классу закрыто, — иначе строка обещала бы четыре очка,
        # которых не будет никогда
        shut = "closed" in gaps
        rows.append(
            {
                "code": "hold",
                "title": hold.title,
                "emoji": hold.emoji,
                "need": item.mastery_required,
                "have": player.hold_in(code),
                "ok": not shut and "hold" not in gaps,
                "closed": shut,
                "note": closed_phrase(player.fclass.title, hold) if shut else "",
            }
        )
    return rows


def arming_payload(item: Item) -> dict:
    """Чем берут вещь: вид, хват и требуемое владение. Пусто — ничем.

    Это свойство вещи, а не бойца, поэтому строка одна и та же на
    прилавке, в рюкзаке и на рынке. Сколько у бойца вложено, говорят
    требования (`mastery_rows`) — здесь только сама вещь.

    Тип урона едет вместе с видом: вид и тип урона это одно и то же, и
    в карточке вещи игрок читает именно его — «рубящий», а не
    «chopping». Вес приезжает словом, а не признаком: «тяжёлое, обе
    руки» говорит и о весе, и о том, что рядом с ним ничего не встанет.
    """
    if not item.mastery_required:
        return {}

    from bot.game.mastery import HoldType, WeaponFamily

    family = WeaponFamily(item.family) if item.family else None
    hold = hold_required(item)
    return {
        "family": item.family,
        "family_title": family.title if family else "",
        "damage_kind": family.damage if family else "",
        "emoji": family.emoji if family else HoldType(hold).emoji,
        # Хват есть только у оружия. Щит держат второй рукой всегда, и
        # «основная рука» в его строке была бы прямой неправдой
        "hand": item.hand.value if item.is_weapon else "",
        "hand_title": HAND_TITLES[item.hand] if item.is_weapon else "",
        "heavy": bool(item.two_handed),
        "hold": hold,
        "hold_title": HoldType(hold).title if hold else "",
        "mastery": item.mastery_required,
    }


def mod_mark(owned: OwnedItem) -> dict:
    """Звёздочка модификации на вещи. Пусто — вещь не трогали."""
    modifier = owned.modifier
    if modifier is None:
        return {}
    from bot.content.mods import star_of

    return {
        "code": modifier.code,
        "title": modifier.title,
        "level": modifier.level,
        "star": star_of(modifier.level),
        "gain": modifier.describe(owned.mod_value),
    }


def item_payload(player: Player, owned: OwnedItem) -> dict:
    """Строка инвентаря: картинка, тип, износ, требования, свойства, кнопки.

    Числа берутся у модифицированной вещи: боец должен видеть то, с чем
    выйдет на ринг, а не то, что лежало на прилавке.
    """
    item = owned.real
    return {
        "id": owned.id,
        "code": owned.code,
        "title": owned.title,
        "icon": owned.emoji,
        "image": owned.image,
        "kind": item.kind.value,
        "slot": item.slot.value,
        "slot_title": item.slot.section.capitalize(),
        # Какой клеткой вещь рисуется: ожерелье втрое шире квадрата, кольцо
        # втрое у́же. Форму держит слот (`Slot.shape`), и страница берёт её
        # отсюда — и для куклы, и для прилавка, и для рюкзака
        "shape": item.slot.shape,
        "slots": [
            {"slot": slot.value, "title": slot.title} for slot in item.slots
        ],
        "wear": owned.wear,
        "max_wear": owned.max_wear,
        "wear_text": owned.describe_wear(),
        "repair_price": owned.repair_price,
        # Сколько даст лавка, если сдать вещь. Ноль — такое она не берёт
        "buyback": buyback(item),
        "requirements": requirements_payload(player, item),
        "arming": arming_payload(item),
        # «Надеть» гаснет и без владения: сервер вещь не наденет, и живая
        # кнопка обещала бы то, чего не будет. Чего не хватает, разобрано
        # по строкам требований — порознь рост и владение
        "can_equip": player.can_equip(item) and not player.mastery_gaps(item),
        "bonus": item.describe_bonus(),
        "bonuses": bonuses_payload(item, player.fclass, owned),
        "kit": kit_payload(owned.item, player.equipment),
        # Модификация: звёздочка ступени и что она дала
        "mod": mod_mark(owned),
    }


def _wallet_faces(player: Player, is_self: bool) -> dict:
    """Лицо каждого кошелька: код значка, название и запасной смайл.

    Чужую карточку это не касается вовсе: чужие деньги не наше дело,
    и показывать по ним ступень подписки — тем более.
    """
    from bot.game import art
    from bot.game.bank import CASH_FACE, card_face

    if not is_self:
        return {}
    bank = card_face(player.has_card, player.tier_rank())
    return {
        "bank": {
            "code": bank[0],
            "title": bank[1],
            "emoji": bank[2],
            "image": art.wallet_icon(bank[0]),
            # Со счёта в городе не платят: за этим и идут в банк за
            # картой. Страница по этому полю и гасит выбор
            "pays": player.has_card,
        },
        "cash": {
            "code": CASH_FACE[0],
            "title": CASH_FACE[1],
            "emoji": CASH_FACE[2],
            "image": art.wallet_icon(CASH_FACE[0]),
            "pays": True,
        },
    }


def abilities_payload(player: Player) -> dict:
    """Приёмы бойца в карточке: что выучено и что предстоит выбрать."""
    from bot.abilities_service import known, next_tier_after, pending_choice
    from bot.game import art

    choice = pending_choice(player)
    learned = [
        {
            "code": ability.code,
            "title": ability.title,
            "icon": ability.icon,
            "image": ability.picture,
            "note": ability.note,
            "tier": tier,
            "cost": TIER_COST[tier],
        }
        for ability, tier in known(player)
    ]
    by_tier = {row["tier"]: row for row in learned}
    return {
        "known": learned,
        # Ряд из четырёх ступеней, с первого уровня и всегда целиком:
        # место невзятого приёма занимает заглушка с нарисованной на
        # ней ступенью. Так видно не только что взято, но и сколько
        # ещё будет, — а это и есть вопрос, с которым в приёмы заходят
        "tiers": [
            {
                "tier": tier,
                "known": by_tier.get(tier),
                "image": art.ability_placeholder(tier),
            }
            for tier in TIERS
        ],
        "slots": MAX_ABILITIES,
        # Развилка, если боец дорос и ещё не выбрал
        "choice": None if choice is None else {
            "tier": choice.tier,
            "options": [
                {
                    "code": one.code,
                    "title": one.title,
                    "icon": one.icon,
                    "image": one.picture,
                    "note": one.note,
                    "cost": TIER_COST[choice.tier],
                    "own": index == 0,  # классовый приём стоит первым
                }
                for index, one in enumerate(choice.options)
            ],
        },
        # До какой ступени расти дальше. Ноль — учиться больше нечему
        "next_tier": next_tier_after(player.level),
    }


def public_abilities(player: Player) -> dict:
    """То же, но для чужих глаз: приёмы видно, развилку — нет."""
    rows = abilities_payload(player)
    return {"known": rows["known"], "tiers": rows["tiers"],
            "slots": rows["slots"], "choice": None, "next_tier": 0}


def weapon_in_hands(item: Item, fclass: FighterClass | None) -> str:
    """Урон оружия в руках этого класса. Пусто — класс ничего не меняет.

    Одну и ту же биту воин проворачивает хуже ассасина, и боевой движок это
    считает. Значит и вещь должна говорить, во что она превратится: иначе на
    карточке рядом стоят «7–15» у меча и «6–14» в ударе, и это читается как
    ошибка, хотя оба числа верные.
    """
    if fclass is None or not item.damage_max:
        return ""
    low = round(item.damage_min * fclass.damage_mult)
    high = round(item.damage_max * fclass.damage_mult)
    if (low, high) == (item.damage_min, item.damage_max):
        return ""
    return f"{low}–{high}"


def mod_plus(owned: OwnedItem | None) -> tuple[str, str]:
    """Какую строку свойств подписать прибавкой и что в ней написать.

    Числа в карточке уже посчитаны с модификацией, и по ним не видно, что
    из этого дал мастер. Заточка подписывает урон или броню, модификатор —
    ту долю, которую поднял: «уворот 23% (+5%)».
    """
    modifier = owned.modifier if owned is not None else None
    if modifier is None:
        return "", ""
    if modifier.kind is ModKind.WEAPON:
        return "damage", f"+{owned.mod_value}"
    if modifier.kind is ModKind.SHIELD:
        return "armor", f"+{owned.mod_value}"
    return modifier.stat, f"+{owned.mod_value}%"


def bonuses_payload(
    item: Item,
    fclass: FighterClass | None = None,
    owned: OwnedItem | None = None,
) -> list[dict]:
    """Что вещь даёт, когда надета.

    Строка с диапазоном («Урон: 13–21») приходит текстом, прибавка к
    характеристике — числом: на экране они рисуются по-разному.

    `owned` — экземпляр вещи, если строка о конкретной вещи бойца: по нему
    видно, что в числах от модификации.
    """
    marked, plus = mod_plus(owned)
    rows: list[dict] = []
    if item.damage_max:
        row = {
            "code": "damage", "emoji": "👊", "title": "Урон",
            "text": item.describe_damage(),
        }
        in_hands = weapon_in_hands(item, fclass)
        if in_hands:
            row["hint"] = f"у {fclass.title.lower()}а {in_hands}"
        rows.append(row)
    if item.armor_max:
        rows.append({
            "code": "armor", "emoji": "🛡", "title": "Броня",
            "text": item.describe_armor(),
        })
    rows += [
        {
            "code": stat.value, "emoji": stat.emoji,
            "title": stat.title.capitalize(), "value": value,
        }
        for stat, value in ((stat, item.bonus.get(stat)) for stat in ALL_STATS)
        if value
    ]
    if item.hp:
        rows.append({"code": "hp", "emoji": "❤️", "title": "Здоровье", "value": item.hp})
    rows += [
        {"code": code, "emoji": emoji, "title": title, "text": f"{share:.0%}"}
        for code, emoji, title, share in (
            ("accuracy", "🎯", "Точность", item.accuracy),
            ("dodge", "🌀", "Уворот", item.dodge),
            ("crit", "💥", "Крит", item.crit),
            ("anticrit", "🚫", "Антикрит", item.anticrit),
            ("counter", "🔄", "Контрудар", item.counter),
        )
        if share
    ]
    for row in rows:
        if row["code"] == marked:
            row["plus"] = plus
    return rows


def suits_payload(item: Item) -> list[dict]:
    """Кому вещь в первую очередь — подсказка для витрины."""
    return [
        {"code": code, "title": get_class(code).title, "emoji": get_class(code).emoji}
        for code in item.for_classes
    ]


def capped_share(base: float, gear: float, total, cap: float) -> dict:
    """Доля вместе с надетым — и что от неё отрезал потолок.

    Без этого карточка молча съедает лишнее: вещи дают +100% уворота, в
    строке стоит 60%, и выглядит это как ошибка счёта, хотя выше потолка
    уворот просто не растёт — ни в карточке, ни на ринге.
    """
    raw = base + gear
    return {
        "value": round(total(base, gear) * 100),
        "own": round(base * 100),
        "gear": round(gear * 100),
        "raw": round(raw * 100),
        "cap": round(cap * 100),
        "capped": raw > cap + 1e-9,
    }


def goods_payload(
    player: Player,
    item: Item,
    owned: int,
    service: Service | None = None,
    now: int | None = None,
) -> dict:
    """Строка витрины: цена, требования, свойства и кому подходит.

    Цена приходит уже под выбранный кошелёк: скидку карты считают там,
    где показывают цену, иначе на прилавке стояло бы одно число, а с
    кошелька уходило другое. `full` — цена без скидки, по ней видно, что
    карта даёт.
    """
    moment = now_ts() if now is None else now
    price = player.price_here(item.price, moment, service)
    return {
        "code": item.code,
        "title": item.title,
        "icon": item.emoji,
        "image": item.picture,
        "kind": item.kind.value,
        "slot": item.slot.value,
        "slot_title": item.slot.section.capitalize(),
        "shape": item.slot.shape,
        "price": price,
        "full_price": item.price,
        "off": item.price - price,
        "level_required": item.level_required,
        "unlocked": player.level >= item.level_required,
        "affordable": player.can_afford(price, moment, service),
        "can_equip": player.can_equip(item),
        "owned": owned,
        "requirements": requirements_payload(player, item),
        "arming": arming_payload(item),
        "bonuses": bonuses_payload(item, player.fclass),
        "kit": kit_payload(item, player.equipment),
        "suits": suits_payload(item),
    }


def potion_gains_payload(potion: Potion) -> list[dict]:
    """Что эликсир делает — теми же строчками, что и свойства вещи."""
    rows: list[dict] = []
    if potion.full:
        rows.append(
            {"emoji": "❤️", "title": "Восстановит", "text": "до полного"}
        )
    elif potion.heal:
        rows.append(
            {"emoji": "❤️", "title": "Восстановит", "text": f"до +{potion.heal}"}
        )
    rows += [
        {"emoji": stat.emoji, "title": stat.title.capitalize(), "value": value}
        for stat, value in ((stat, potion.bonus.get(stat)) for stat in ALL_STATS)
        if value
    ]
    if potion.hp:
        rows.append({"emoji": "❤️", "title": "Запас здоровья", "value": potion.hp})
    if potion.seconds:
        rows.append(
            {"emoji": "⏳", "title": "Держится", "text": spell_duration(potion.seconds)}
        )
    return rows


def potion_payload(
    player: Player,
    potion: Potion,
    owned: int,
    service: Service | None = None,
    now: int | None = None,
) -> dict:
    """Склянка на витрине и в рюкзаке. Ключи те же, что у вещи: рисует их
    одна и та же карточка, а `consumable` разводит кнопки."""
    moment = now_ts() if now is None else now
    price = player.price_here(potion.price, moment, service)
    return {
        "code": potion.code,
        "title": potion.title,
        "icon": potion.emoji,
        "image": potion.picture,
        "kind": potion.kind.value,
        # Пропуск рисуется билетом, а не квадратом: см. `Potion.shape`
        "shape": potion.shape,
        # Пропуск лежит в той же стопке, но его не пьют: кнопки «Использовать»
        # у него нет — его тратит подвал на входе
        "consumable": not potion.is_pass,
        # ...и в рюкзаке он лежит своей полкой: билет на рейд и склянка
        # здоровья — разные вещи, и искать билет среди эликсиров незачем
        "is_pass": potion.is_pass,
        # Временный вытесняет другой временный, восстановление — никого
        "boost": potion.is_boost,
        "slot": PASS_CODE if potion.is_pass else SECTION_CODE,
        # Подпись под названием — что это за вещь. У билета это «Билеты»,
        # а не «Прочее»: в «прочем» лежит то, чему не нашлось полки, а у
        # билета полка своя — и у оружейника, и в рюкзаке
        "slot_title": PASS_TITLE if potion.is_pass else SECTION_TITLE,
        # Полоса износа: у пропуска она есть, у склянок её нет. Без этих
        # ключей карточка вещи рисовала пропуску «Износ: undefined» —
        # рисует её одна и та же карточка, а ключей у склянки не было
        "wear": 0,
        "max_wear": potion.max_wear,
        "wear_text": potion.describe_wear(),
        "note": potion.note,
        "price": price,
        "full_price": potion.price,
        "off": potion.price - price,
        "level_required": potion.level_required,
        "unlocked": player.level >= potion.level_required,
        "affordable": player.can_afford(price, moment, service),
        "owned": owned,
        "requirements": [
            {
                "code": "level",
                "title": "Уровень",
                "need": potion.level_required,
                "have": player.level,
                "ok": player.level >= potion.level_required,
            }
        ],
        "bonuses": potion_gains_payload(potion),
        "gain_title": "Что делает",
        "suits": [],
    }


def potions_section(player: Player, service: Service | None = None) -> dict:
    """Раздел «Прочее»: то, что пьют, а не надевают.

    Пропуска сюда не идут: их не пьют, а предъявляют на входе в рейд,
    и стоят они своей полкой у оружейника. В рюкзаке, где раздел один
    на всё непривычное, они по-прежнему рядом со склянками — там
    делить нечего.
    """
    rows = [
        potion_payload(player, potion, player.potion_count(potion.code), service)
        for potion in POTIONS
        if not potion.is_pass or service is None
    ]
    return {
        "slot": SECTION_CODE,
        "title": SECTION_TITLE,
        "emoji": SECTION_EMOJI,
        "open": sum(1 for row in rows if row["unlocked"]),
        "items": rows,
    }


def passes_section(player: Player, service: Service | None = None) -> dict:
    """Полка пропусков у оружейника: три билета на три рейда."""
    rows = [
        potion_payload(player, potion, player.potion_count(potion.code), service)
        for potion in POTIONS
        if potion.is_pass
    ]
    return {
        "slot": PASS_CODE,
        "title": PASS_TITLE,
        "emoji": PASS_EMOJI,
        "open": sum(1 for row in rows if row["unlocked"]),
        "items": rows,
    }


def effect_payload(effect: ActiveEffect, now: int) -> dict:
    """Действующий эффект: чем держится и сколько ему осталось."""
    potion = effect.potion
    left = effect.seconds_left(now)
    return {
        "code": effect.code,
        "boost": bool(potion and potion.is_boost),
        "title": potion.title if potion else effect.code,
        "emoji": potion.emoji if potion else "🧪",
        "gain": potion.describe() if potion else "",
        "seconds_left": left,
        "left_text": spell_duration(left),
    }


def relic_payload(player: Player, item: Item, owned: int) -> dict:
    """Звёздный товар. Ключи те же, что у вещи в лавке, только цена в звёздах."""
    row = goods_payload(player, item, owned)
    row["stars"] = item.stars
    row["price"] = 0
    # За звёзды берут в любой момент: копить не надо, значит и «не по карману»
    # тут не бывает — платит Telegram, а не кошелёк бойца.
    row["affordable"] = True
    row["magic"] = True
    return row


def pro_payload(
    player: Player,
    now: int | None = None,
    promo_claimed: bool = False,
    tier: "pro.Tier | None" = None,
) -> dict:
    """Карточка одной ступени подписки: они стоят первыми на прилавке.

    `promo_claimed` — забирал ли боец бесплатную неделю. Она даётся один
    раз, поэтому кнопка после этого всегда ведёт в счёт: иначе «продлить
    бесплатно» тыкается до бесконечности. Бывает она только у PRO.

    Без ступени собирается карточка PRO: так зовут из тех мест, где
    ступень ещё не завезли.
    """
    moment = int(time.time()) if now is None else now
    one = tier or pro.PRO_TIER
    offer = current_offer(tier=one)
    paid = pro.paid_offer(one)
    free = offer.promo and not promo_claimed
    # Сколько осталось — у этой ступени, а не у старшей: на карточке PRO
    # должен стоять срок PRO, даже если поверх неё взяли PREMIUM
    left = max(
        0,
        (
            player.premium_until
            if one.code == pro.PREMIUM
            else player.pro_until
        )
        - moment,
    )
    return {
        "code": one.code,
        "title": one.title,
        "emoji": one.emoji,
        "badge": one.badge,
        "image": one.image,
        "benefits": list(one.benefits),
        "note": pro.NOTE,
        # Что предлагают этому бойцу: бесплатная неделя или обычный месяц
        "stars": 0 if free else paid.stars,
        "days": offer.days if free else paid.days,
        "free": free,
        "promo": offer.promo,
        "promo_claimed": promo_claimed,
        "promo_note": pro.promo_note(offer, promo_claimed),
        # Цена продления — всегда обычная, даже пока идёт акция
        "renew_stars": paid.stars,
        "renew_days": paid.days,
        "price_text": "бесплатно" if free else paid.price_text,
        "term_text": (offer if free else paid).term_text,
        "active": bool(left),
        "seconds_left": left,
        "left_text": spell_duration(left) if left else "",
    }


def mastery_payload(player: Player) -> dict[str, Any]:
    """Владение оружием для экрана: два пула, направления и остаток.

    Рекомендации класса приезжают отметкой `advised`, а не отдельным
    списком: экран их подсвечивает, но ничего не запрещает — вкладывать
    очки вида можно куда угодно, и у танка с мечами свои резоны.

    А отметка `closed` — это запрет: один навык боя классу закрыт, и
    строка стоит серой, без кнопки и без числа. Строку всё равно шлём:
    убрать её значило бы спрятать правило класса, и игрок не узнал бы,
    что щит ассасину не положен, — он решил бы, что экран сломался.
    Причину шлём той же фразой, что скажет отказ (`closed_phrase`):
    кнопка и отказ обязаны говорить одно и то же.

    Значка направления здесь нет: экран рисует два столбца подписью и
    числом, как атаку с защитой, и семь картинок в них читались раньше
    слов, по которым тут и выбирают. Поле, которое никто не читает,
    хуже отсутствующего — его шлют и думают, что оно работает.

    Городским этот блок не собирается вовсе: очков владения у них нет,
    как нет и апгрейдов, — их оружие приходит вместе с ними.
    """
    from bot.game.mastery import (
        ALL_FAMILIES,
        ALL_HOLDS,
        advice_for,
        closed_phrase,
        free_points,
        hold_closed,
    )

    families, holds = advice_for(player.class_code)
    advised = {one.value for one in families} | {one.value for one in holds}
    return {
        "free": {
            "family": free_points(player.level, player.mastery),
            "hold": free_points(player.level, player.holds),
        },
        "families": [
            {
                "code": one.value,
                "title": one.title,
                "level": player.mastery_in(one.value),
                "advised": one.value in advised,
            }
            for one in ALL_FAMILIES
        ],
        "holds": [
            {
                "code": one.value,
                "title": one.title,
                "level": player.hold_in(one.value),
                "advised": one.value in advised,
                "closed": hold_closed(player.class_code, one),
                "note": (
                    closed_phrase(player.fclass.title, one)
                    if hold_closed(player.class_code, one)
                    else ""
                ),
            }
            for one in ALL_HOLDS
        ],
    }


def ups_payload(player: Player) -> list[dict[str, Any]]:
    """Засечки шкалы: по апгрейду на каждый, кроме четвёртого.

    Четвёртый апгрейд — это сам уровень, и на шкале он стоит отдельным
    знаком в самом конце: у него и цвет другой, и число на нём не номер
    апгрейда, а номер следующего уровня.

    На потолке засечек нет вовсе: уровня впереди нет, а значит, нет и
    долей до него.
    """
    if player.at_max_level:
        return []
    return [
        {
            "number": number,
            "at": exp_at_up(player.level, number),
            "taken": number <= player.micro_ups,
        }
        for number in range(1, MICRO_UPS_PER_LEVEL)
    ]


def build_magic(
    player: Player, now: int | None = None, promo_claimed: bool = False
) -> dict:
    """Магазин «Элита»: подписка сверху, за ней товар за звёзды."""
    mine: dict[str, int] = {}
    for owned in player.gear:
        mine[owned.code] = mine.get(owned.code, 0) + 1
    return {
        "credits": player.credits,
        "level": player.level,
        # Карточка PRO осталась отдельным ключом: по нему её берут
        # страницы, которые про вторую ступень ещё не знают
        "pro": pro_payload(player, now, promo_claimed),
        # Обе ступени подряд, младшая первой: выбор между двумя ценами —
        # это и есть то, зачем боец открыл прилавок
        "tiers": [
            pro_payload(player, now, promo_claimed, one) for one in pro.TIERS
        ],
        "items": [
            relic_payload(player, item, mine.get(item.code, 0))
            for item in MAGIC_ITEMS
        ],
    }


# Чем торгует каждый магазин города. Оружейник держит то, что берут в
# руки, — оружие и щиты; в лавке одежды всё остальное носимое; склянки
# стоят в аптеке. Один прилавок на всё был, пока магазин был вкладкой.
WEAPON_SLOTS = (Slot.WEAPON, Slot.OFFHAND)

# Чей прилавок у магазина свой. Остальные торгуют клубной витриной, и
# она же решает, что стои́т на прилавке у одёжника с оружейником
SHELVES: dict[Service, str] = {
    Service.FAN: FAN_SHELF,
    Service.JEWEL: JEWEL_SHELF,
}


def sells(service: Service, slot: Slot) -> bool:
    """Торгует ли этот магазин вещами такого слота.

    Украшения продают двое: ювелир — одни их, и «Северный Вал», где
    фанатская линия лежит целиком, от биты до перстня. У одёжника с
    оружейником украшений не бывает: кольцо не ляжет между штанами и
    кроссовками, хотя оружием оно и не является.
    """
    # Фанатский магазин одевает целиком: там и бита, и кроссовки, и цепь
    # одной команды. Делить его незачем — прилавок и так свой
    if service is Service.FAN:
        return True
    if service is Service.JEWEL:
        return slot in JEWEL_SLOTS
    if slot in JEWEL_SLOTS:
        return False
    if service is Service.WEAPONS:
        return slot in WEAPON_SLOTS
    if service is Service.CLOTHES:
        return slot not in WEAPON_SLOTS
    return False


def build_shop(
    player: Player, service: Service = Service.CLOTHES, now: int | None = None
) -> dict:
    """Прилавок магазина: только то, чем торгуют именно здесь."""
    moment = now_ts() if now is None else now
    mine: dict[str, int] = {}
    for owned in player.gear:
        mine[owned.code] = mine.get(owned.code, 0) + 1

    sections = []
    # У тематического магазина свой прилавок: клубной витрины там нет вовсе
    shelf = SHELVES.get(service, "")
    for slot, items in shop_sections(shelf):
        if not items or not sells(service, slot):
            continue  # пустой раздел — пустая полка: показывать нечего
        rows = [
            goods_payload(player, item, mine.get(item.code, 0), service, moment)
            for item in items
        ]
        sections.append(
            {
                "slot": slot.value,
                "title": slot.section.capitalize(),
                "emoji": slot.emoji,
                "open": sum(1 for row in rows if row["unlocked"]),
                "items": rows,
            }
        )
    # Склянки не надевают, слота у них нет — и стоят они в аптеке
    if service is Service.POTIONS:
        sections.append(potions_section(player, service))
    # А пропуска — у оружейника: их не пьют, их предъявляют на входе
    if service is Service.WEAPONS:
        sections.append(passes_section(player, service))
    return {
        "credits": player.credits,
        "level": player.level,
        "service": service.value,
        # Чем боец здесь платит: по этому прилавок и рисует переключатель
        # кошельков, а цены выше уже посчитаны под выбранный
        "purse": purse_payload(player, moment, service),
        "fclass": {"code": player.fclass.code, "title": player.fclass.title},
        "sections": sections,
    }


def work_badge(player: Player, moment: int) -> dict:
    """Работает ли боец здесь и не на смене ли он прямо сейчас.

    Ровно два признака, и оба нужны шапке: по первому кнопка появляется,
    по второму меняет надпись. Всё остальное о работе лежит на её
    собственном экране — в карточке ему делать нечего.
    """
    from bot.game.work import get_vacancy

    # Не «есть ли тут работа», а «моя ли она»: в банке три места, и
    # кассиру незачем видеть кнопку смены управляющего
    mine = get_vacancy(player.job_code) if player.job_code else None
    return {
        "here": bool(mine is not None and mine.place == player.where(moment)),
        "on_shift": player.on_shift(moment),
        "code": player.job_code,
    }


# ---------- где боец ----------


def place_payload(player: Player, now: int | None = None) -> dict:
    """Где боец стоит — и сколько ему ещё идти, если он в пути."""
    place = get_location(player.where(now))
    road = player.road_left(now)
    return {
        "code": place.code if place else "",
        "title": place.title if place else "—",
        "district": place.district if place else "",
        # Вид изнутри: его вешают сверху экрана того дома, в котором
        # боец стоит. С карты видно только дверь, а внутри он проводит
        # всё время — без картинки лавка от аптеки отличается заголовком
        "interior": place.indoors if place else "",
        # Пока идёт, показываем, куда именно: иначе на карточке пусто
        "going_to": (get_location(player.travel_to).title
                     if road and player.travel_to else ""),
        "seconds_left": road,
        "services": [service.value for service in place.services] if place else [],
    }


# ---------- комиссионка ----------


def lot_payload(player: Player, lot: dict, now: int = 0) -> dict:
    """Строка комиссионки: чья вещь, с каким износом и за сколько."""
    from bot.game.equipment import MAX_WEAR
    from bot.game.market import fee_of, payout

    item = get_item(lot["code"])
    owned = OwnedItem(
        item=item, wear=lot["wear"], max_wear=lot["max_wear"] or MAX_WEAR
    )
    price = int(lot["price"])
    return {
        "id": lot["id"],
        "code": item.code,
        "title": item.title,
        "icon": item.emoji,
        "image": item.picture,
        "slot": item.slot.value,
        "slot_title": item.slot.section.capitalize(),
        "shape": item.slot.shape,
        "price": price,
        # Продавцу видно, сколько дойдёт до него, покупателю — сколько отдать
        "payout": payout(price),
        "fee": fee_of(price),
        "seller_id": lot["seller_id"],
        "seller": lot["seller"] or "боец без имени",
        "mine": lot["seller_id"] == player.user_id,
        "wear": owned.wear,
        "max_wear": owned.max_wear,
        "wear_text": owned.describe_wear(),
        "affordable": player.can_afford(price, now, Service.MARKET),
        "can_equip": player.can_equip(item),
        "requirements": requirements_payload(player, item),
        "arming": arming_payload(item),
        "bonuses": bonuses_payload(item, player.fclass),
        "shop_price": item.price if item.on_sale and not item.is_magic else 0,
    }


def sellable_payload(player: Player, owned: OwnedItem) -> dict:
    """Вещь из рюкзака, которую можно выставить: с рамками цены."""
    from bot.game.market import price_range
    from bot.market_service import price_hint

    limits = price_range(owned.item)
    return {
        "id": owned.id,
        "code": owned.code,
        "title": owned.title,
        "icon": owned.emoji,
        "image": owned.image,
        "slot": owned.item.slot.value,
        "slot_title": owned.item.slot.section.capitalize(),
        "shape": owned.item.slot.shape,
        "wear": owned.wear,
        "max_wear": owned.max_wear,
        "wear_text": owned.describe_wear(),
        "min_price": limits[0] if limits else 1,
        "max_price": limits[1] if limits else 0,  # 0 — потолка нет
        "hint": price_hint(owned.item),
        "shop_price": owned.item.price if limits else 0,
    }


def build_market(player: Player, lots: list[dict], now: int | None = None) -> dict:
    """Комиссионка: полки по типам вещей, свои лоты и что можно выставить."""
    moment = now_ts() if now is None else now
    rows = [lot_payload(player, lot, moment) for lot in lots]
    sections = []
    for slot in ALL_SLOTS:
        goods = [row for row in rows if row["slot"] == slot.value]
        if not goods:
            continue
        sections.append(
            {
                "slot": slot.value,
                "title": slot.section.capitalize(),
                "emoji": slot.emoji,
                "open": len(goods),
                "items": goods,
            }
        )
    return {
        "credits": player.credits,
        "fee": round(MARKET_FEE * 100),
        # Картой здесь платить можно, но скидки нет: боец платит не
        # лавке, а другому бойцу, и цену назначил тот
        "purse": purse_payload(player, moment, Service.MARKET),
        "sections": sections,
        "mine": [row for row in rows if row["mine"]],
        # Выставить можно только то, что не надето: надетое сначала снимают
        "sellable": [sellable_payload(player, owned) for owned in player.backpack],
    }


def avatar_payload(player: Player, avatar_url: str) -> dict:
    """Что показать в рамке аватара.

    Загруженное фото важнее образа: боец поставил своё лицо осознанно.
    Нет фото — показываем картинку образа, нет и её — значок образа.
    """
    from bot.game import art

    if player.user_id == TRAINER_ID:
        # У Тренера свой портрет и никакого образа: гардероб — это
        # товар, а он не игрок и купить ничего не может. Значок под
        # портретом свой, не классовый: в бою он выходит в классе
        # ученика, и классовый значок соврал бы про него
        return {
            "emoji": TRAINER_EMOJI,
            "url": art.TRAINER_AVATAR,
            "look": "",
            "look_title": TRAINER_NAME,
            "photo": False,
        }
    # Образ не выбирали — на бойце тот, что положен его классу: выбора
    # на старте больше нет, и пустое поле значит именно это
    look = get_look(player.look) or class_look(player.class_code, player.sex)
    own_face = bool(player.avatar_file_id)
    return {
        "emoji": player.avatar if own_face else look.emoji,
        "url": avatar_url or ("" if own_face else look.picture),
        "look": look.code if look else DEFAULT_LOOK,
        "look_title": look.title if look else "",
        "photo": bool(player.avatar_file_id),
    }


def fighter_row(
    player: Player,
    viewer_id: int | None,
    bot_token: str = "",
    place: int = 0,
) -> dict:
    """Строка списка клуба: только то, что видно в самой строке.

    Карточку по кнопке «i» отдаёт /api/card — там уже есть и аватар, и слоты,
    и счёт. Тянуть всё это в список значило бы читать экипировку каждого
    бойца ради строчки из трёх слов.

    Клан — исключение: его знаки стоят в самой строке, рядом с ником, и
    без них строка списка врала бы, показывая мафиози одиночкой.
    """
    return {
        "user_id": player.user_id,
        "nickname": player.nickname,
        "level": player.level,
        # Рейтинг стоит в самой строке: доску почёта читают по нему, и
        # прятать число, по которому список отсортирован, незачем
        "rating": player.rating,
        "pro": player.is_pro(),
        # Сам значок, а не только признак: у ступеней он разный, и
        # признаком их не различить
        "badge": player.badge,
        "is_self": player.user_id == viewer_id,
        "fclass": {
            "code": player.fclass.code,
            "title": player.fclass.title,
            "emoji": player.fclass.emoji,
        },
        "clan": fighter_badges(player, bot_token),
        "service": service_badge(player),
        # Место в рейтинге. Ноль — строка не из рейтинга, а из поиска:
        # там мест нет, и рисовать «0 место» было бы неправдой
        "place": place,
    }


# Сколько бойцов на странице рейтинга. Пятьдесят — столько, сколько
# называют доской почёта: дальше начинается картотека, и листают её уже
# те, кто ищет себя, а не тех, кто наверху
PAGE = 50


def build_club(
    players: list[Player],
    viewer_id: int | None,
    bot_token: str = "",
    offset: int = 0,
    total: int | None = None,
    page_size: int = PAGE,
    places: bool = True,
) -> dict:
    """Страница списка клуба: кто записан, какого уровня и с каким ELO.

    Место считает сервер и от смещения, а не страница от своего списка:
    на второй странице первая строка — это пятьдесят первое место, и
    страница, считающая места сама, написала бы там единицу.

    `places` — рисовать ли места вовсе. Место даёт ELO по всему клубу, и
    в списке, переставленном по алфавиту или урезанном до одного
    уровня, номер строки означал бы не то, что в нём написано: «пятый»
    читался бы как пятое место в клубе. Поэтому в таком списке мест нет,
    а ELO в строке остаётся — оно свойство бойца, а не порядка строк.

    `total` — сколько бойцов в клубе всего, а не на этой странице: по
    нему рисуются стрелки и подпись «1–50 из 137».
    """
    whole = len(players) if total is None else total
    size = max(1, page_size)
    return {
        "fighters": [
            fighter_row(
                player,
                viewer_id,
                bot_token,
                place=(offset + number) if places else 0,
            )
            for number, player in enumerate(players, start=1)
        ],
        "total": whole,
        "offset": offset,
        "page_size": size,
        # Страницы считаем здесь же: на странице это было бы делением с
        # округлением вверх, написанным во второй раз
        "page": offset // size + 1,
        "pages": max(1, -(-whole // size)),
    }


def build_search(
    players: list[Player], viewer_id: int | None, bot_token: str = ""
) -> dict:
    """Найденные по прозвищу. Мест тут нет: это не рейтинг, а поиск."""
    return {
        "fighters": [
            fighter_row(player, viewer_id, bot_token) for player in players
        ],
        "total": len(players),
    }


def build_topup(player: Player, open_for_business: bool = True) -> dict:
    """Касса: счёт бойца и пачки кредитов, которые можно купить за звёзды."""
    return {
        "credits": player.credits,
        "open": open_for_business,
        "packs": [
            {
                "code": pack.code,
                "title": pack.title,
                "emoji": pack.emoji,
                "credits": pack.credits,
                "bonus": pack.bonus,
                "total": pack.total,
                "stars": pack.stars,
                "note": pack.note,
                # Насколько пачка выгоднее самой маленькой, в процентах
                "profit": round(
                    (1 - pack.stars_per_hundred / PACKS[0].stars_per_hundred) * 100
                ),
            }
            for pack in PACKS
        ],
    }


def injury_payload(player: Player, now: int) -> dict:
    """Травма бойца для карточки. Пустой словарь — боец цел."""
    active = player.injury
    injury = active.injury if active else None
    if active is None or injury is None or not active.is_active(now):
        return {}
    left = active.seconds_left(now)
    return {
        "code": injury.code,
        "title": injury.title,
        "hurt": injury.hurt.value,
        "hurt_title": injury.hurt.title,
        "stat": injury.stat.value,
        "penalty": injury.penalty,
        "seconds_left": left,
        # «Тяжёлая травма: перелом руки. Ещё 10 часов 15 минут.»
        "text": active.describe(now),
        # Драться с минусовой характеристикой нельзя — говорим об этом
        # там же, где о самой травме
        "crippled": player.crippled,
        "price": injury.hurt.price,
    }


def stats_payload(base: Stats, bonus: Stats, loss: Stats | None = None) -> list[dict]:
    return [
        {
            "code": stat.value,
            "title": stat.title.capitalize(),
            # «+1 к силе»: прибавку страница называет по-русски
            "dative": stat.dative,
            "emoji": stat.emoji,
            "base": base.get(stat),
            "bonus": bonus.get(stat),
            # Потеря от травмы идёт отдельным числом, а не в общей
            # прибавке: на экране она красная, и складывать её с
            # прибавкой от вещей значило бы прятать травму внутри плюса
            "loss": (loss or Stats()).get(stat),
            "total": base.get(stat) + bonus.get(stat) + (loss or Stats()).get(stat),
        }
        for stat in ALL_STATS
    ]


def build_card(
    player: Player,
    bot_token: str,
    viewer_id: int | None = None,
    now: int | None = None,
) -> dict:
    """Всё, что рисует карточка: имя, здоровье, слоты, характеристики, история."""
    moment = int(time.time()) if now is None else now
    is_self = viewer_id == player.user_id
    equipment = player.equipment
    fclass = player.fclass
    derived = derive(fclass, player.stats, player.extra_hp)

    current_hp = player.current_hp(moment)
    state = player.health_state(moment)
    ready_in = player.seconds_until_ready(moment)
    full_in = player.seconds_until_full(moment)

    # Апгрейды — дело живого игрока: это он решает, куда вложить очко.
    # У городских — Тренера, бойца отряда, охраны, патруля — их нет
    # вовсе: характеристики считаются от уровня, и очков в запасе у них
    # не бывает. Шкала опыта у них про уровень, а не про апы
    by_ups = player.user_id > 0
    avatar_url = None
    if player.avatar_file_id:
        expires = moment + AVATAR_TTL
        token = sign_avatar(player.user_id, bot_token, expires)
        avatar_url = f"avatar/{player.user_id}?expires={expires}&token={token}"

    return {
        "user_id": player.user_id,
        "name": player.nickname,
        "level": player.level,
        "is_self": is_self,
        # Клан: по нему страница ставит знаки у ника и зажигает вкладку
        # «Клан». Пусто — боец сам по себе, и вкладки у него нет
        "clan": fighter_badges(player, bot_token, moment),
        # Служба: значок у ника рядом со знаком клана. Носить их разом
        # нельзя — служивого в семью не пускают, мафиози на службу не берут
        "service": service_badge(player),
        # Подписка: ступень, её значок и сколько ей осталось. Картинка
        # значка идёт рядом с эмодзи — страница ставит её, где есть место,
        # а эмодзи остаётся для строк, куда картинку не вставить
        "pro": {
            "active": player.is_pro(moment),
            "seconds_left": player.pro_left(moment),
            "left_text": spell_duration(player.pro_left(moment)),
            "badge": player.badge,
            "tier": (player.tier(moment).code if player.tier(moment) else ""),
            "tier_title": (
                player.tier(moment).title if player.tier(moment) else ""
            ),
            "picture": (player.tier(moment).image if player.tier(moment) else ""),
        },
        "fclass": {
            "code": fclass.code,
            "title": fclass.title,
            "emoji": fclass.emoji,
            "tagline": fclass.tagline,
        },
        "avatar": avatar_payload(player, avatar_url),
        # Машина под бойцом: рисуется поверх образа, снизу. Не слот —
        # машина не вещь, и места среди слотов ей нет, а под ногами —
        # ровно её место. Пусто — боец пешком
        "car": driving_payload(player, moment),
        "hp": {
            "current": current_hp,
            "max": derived.max_hp,
            "percent": round(player.hp_percent(moment) * 100),
            "state": state.value,
            "state_title": state.title,
            "color": STATE_COLORS[state],
            "can_fight": state.can_fight,
            "ready_in": ready_in,
            "ready_in_text": format_duration(ready_in) if ready_in else "",
            "full_in": full_in,
            "regen_seconds": FULL_REGEN_SECONDS,
            "full_in_text": format_duration(full_in) if full_in else "",
        },
        # Выпитое идёт в ту же прибавку, что и надетое. Боевые числа его
        # и так считали (движок берёт player.stats), а строка
        # характеристики — нет: эликсир проворства поднимал уворот, но
        # «Проворство» на карточке оставалось прежним, и выходило, что
        # склянка не подействовала
        "stats": stats_payload(
            player.base_stats,
            equipment.bonus.merge(effects_bonus(player.effects, moment)),
            player.injury_loss,
        ),
        # Травма: что сломано, надолго ли и что она отнимает. Пусто —
        # боец цел
        "injury": injury_payload(player, moment),
        "slots": {
            "left": [slot_payload(equipment, slot, fclass) for slot in LEFT_SLOTS],
            "right": [slot_payload(equipment, slot, fclass) for slot in RIGHT_SLOTS],
        },
        # Приёмы видны всем: соперник должен знать, чего от бойца ждать, —
        # как и надетые вещи. Развилку и цены прячем от чужих: это уже не
        # про соперника, а про то, чего у него ещё нет
        "abilities": abilities_payload(player) if is_self else public_abilities(player),
        # Рюкзак показываем только хозяину карточки
        "inventory": [item_payload(player, owned) for owned in player.backpack]
        if is_self
        else [],
        # Склянки лежат там же, но своей стопкой: их пьют, а не надевают
        "potions": [
            potion_payload(player, potion, count)
            for potion, count in player.potions_in_bag()
        ]
        if is_self
        else [],
        # Документы — только хозяину: полис с его именем и сроком чужому
        # знать незачем, это не снаряжение и на бой не влияет
        "documents": build_documents(player, moment)["documents"] if is_self else [],
        # Что сейчас действует — видно всем: эффект уже учтён в характеристиках
        "effects": [
            effect_payload(effect, moment)
            for effect in player.active_effects(moment)
        ],
        "city": player.city,
        # Владение оружием: два пула и семь направлений. У городских его
        # нет — оружие приходит вместе с ними, и раздавать им нечего
        "mastery": mastery_payload(player) if player.user_id > 0 else None,
        "progress": {
            "exp": player.exp,
            "exp_needed": player.exp_needed,
            "total_exp": player.total_exp,
            "micro_ups": player.micro_ups if by_ups else 0,
            "ups_per_level": MICRO_UPS_PER_LEVEL,
            "exp_to_next_up": player.exp_to_next_up,
            "capped": player.at_max_level,
            "max_level": MAX_LEVEL,
            "free_points": player.free_points,
            "level": player.level,
            "next_level": min(player.level + 1, MAX_LEVEL),
            # Раздаёт ли этот боец очки апгрейдами. У городских — нет:
            # характеристики у них считаются от уровня, и шкала не
            # должна обещать очки, которых никто не возьмёт
            "ups_matter": by_ups,
            # Пороги апгрейдов этого уровня — те самые, по которым
            # начисляются очки. Шкала рисует по ним засечки, и считать их
            # на странице было бы вторым местом, где живёт лестница
            "ups": ups_payload(player) if by_ups else [],
        },
        "place": place_payload(player, moment),
        # Работа: по ней в шапке того дома, где боец стоит, встаёт кнопка
        # «Работа». Хозяину карточки — своя работа, чужому — ничего: где
        # человек работает, сопернику знать незачем
        "work": work_badge(player, moment) if is_self else {},
        # Кто сейчас в клубе, а кого давно не видели. Видно всем, кто
        # открыл карточку: по этому и решают, есть ли смысл вызывать
        "seen": {
            "online": is_online(player.seen_at, moment),
            "text": presence_text(player.seen_at, moment),
        },
        "record": {
            "wins": player.wins,
            "losses": player.losses,
            "draws": player.draws,
            # Подвал стоит своей строкой: победы над боссом — не победы
            # над людьми, и складывать их в один счёт нечестно
            "raid_wins": player.raid_wins,
            "raid_fights": player.raid_fights,
            # Рейтинг — место среди живых игроков, и у городских его
            # нет вовсе: ни у Тренера, ни у патруля, ни у бойца отряда.
            # Пусто здесь значит «в лестнице не участвует», и экран
            # прячет строку целиком, а не рисует ноль: ноль читался бы
            # как «последнее место»
            "rating": player.rating if player.user_id > 0 else None,
            # Чужой кошелёк не наше дело: карточку соседа открывают из чата боя
            "credits": player.credits if is_self else 0,
            # Счёт в банке — рядом с наличными: над рюкзаком они стоят
            # парой, и по ним боец и решает, чем платить. Карты нет —
            # нет и строки: показывать ноль на счету, которого не
            # открывали, значит обещать счёт
            "account": player.account_balance if is_self else 0,
            "has_account": bool(is_self and player.has_account),
            "has_card": bool(is_self and player.has_card),
        },
        # Чем выглядят кошельки у этого бойца: счёт, пока карта не
        # выпущена, карта своей ступени после, и наличные рядом.
        # Название и значок решает `bot.game.bank`, адрес — `art`:
        # страница не знает ни про подписки, ни про бакет
        "wallet": _wallet_faces(player, is_self),
        "birthplace": player.home,
        "birthday": format_birthday(player.created_at),
        "combat": {
            "damage_min": derived.damage_min,
            "damage_max": derived.damage_max,
            # Класс проворачивает оружие по-своему, поэтому показываем то,
            # что реально долетит до соперника. Значок оружия рядом нужен,
            # чтобы «6–14» читалось как прибавка от меча, а не как загадка:
            # у самого меча в описании стоит 7–15.
            # По строке на руку с оружием: во второй руке может быть второе
            # оружие, и оно бьёт своим уроном. Числа тут реальные — то, что
            # долетит до соперника в руках этого класса: у меча в описании
            # 7–15, а воин проворачивает его на 6–14.
            "weapon_damage": [
                {
                    "hand": hand,
                    "min": round(low * fclass.damage_mult),
                    "max": round(high * fclass.damage_mult),
                    "icon": icon,
                    "title": title,
                    "base": f"{low}–{high}",
                }
                for hand, ((low, high), icon, title) in enumerate(
                    zip(
                        equipment.weapon_damages,
                        equipment.weapon_icons,
                        equipment.weapon_titles,
                    )
                )
                if high
            ],
            # Проценты считаем той же арифметикой, что и ринг: карточка
            # показывает то, с чем боец действительно выйдет драться.
            "crit_chance": round(
                total_crit(derived.crit_chance, equipment.crit) * 100
            ),
            "crit_power": derived.crit_power,
            "anticrit": round(
                total_anticrit(derived.anticrit, equipment.anticrit) * 100
            ),
            "dodge_chance": round(
                total_dodge(derived.dodge_chance, equipment.dodge) * 100
            ),
            "accuracy": round(
                total_accuracy(derived.accuracy, equipment.accuracy) * 100
            ),
            "counter_chance": round(
                total_counter(derived.counter_chance, equipment.counter) * 100
            ),
            "resist": round(derived.resist * 100),
            "penetration": round(derived.penetration * 100),
            # Устойчивость блока к пробитию критом. Щит держит крепче, поэтому
            # число считается вместе с надетым — как и все остальные проценты.
            "block_hold": round(total_block_hold(derived.block_hold) * 100),
            # Те же числа, но с потолком и слагаемыми: карточка показывает,
            # сколько дали характеристики, сколько вещи и что срезал потолок
            "caps": {
                # Потолок здесь — тот, что режет итог вместе с вещами. Он
                # выше потолка характеристик и почти никогда не срабатывает:
                # доли спорят вычитанием, и резать итог значило бы решать
                # бой потолком
                "crit_chance": capped_share(
                    derived.crit_chance, equipment.crit, total_crit, MAX_CRIT_TOTAL
                ),
                "anticrit": capped_share(
                    derived.anticrit, equipment.anticrit, total_anticrit,
                    MAX_ANTICRIT_TOTAL,
                ),
                "dodge_chance": capped_share(
                    derived.dodge_chance, equipment.dodge, total_dodge,
                    MAX_DODGE_TOTAL,
                ),
                "accuracy": capped_share(
                    derived.accuracy, equipment.accuracy, total_accuracy,
                    MAX_ACCURACY_TOTAL,
                ),
                "counter_chance": capped_share(
                    derived.counter_chance, equipment.counter, total_counter,
                    MAX_COUNTER_CHANCE,
                ),
                "block_hold": capped_share(
                    derived.block_hold, 0.0, total_block_hold, MAX_BLOCK_HOLD
                ),
            },
        },
        "armor": [
            {
                "zone": zone.value,
                "title": zone.title.capitalize(),
                "emoji": zone.emoji,
                "min": low,
                "max": high,
            }
            for zone, (low, high) in (
                (zone, equipment.armor_range(zone)) for zone in ALL_ZONES
            )
        ],
    }
