"""Что лежит в лавке клуба: сами вещи, по одной записи на предмет.

Здесь только содержимое — числа, названия и картинки. Правила, по которым
предмет работает в бою, живут в `bot.game.gear`, а всё остальное берёт и
то и другое из `bot.game.equipment`: добавляя вещь, править нужно только
этот файл.

Товар открывается уровнем: с 4-го идёт оружие, с 5-го — куртки, штаны,
наручи и пояса, с 6-го обновляется оружие и приходят головные уборы с
обувью, с 7-го — оружие, перчатки и щиты, с 8-го — последнее оружие.
В каждом наборе есть вещь под каждый класс, но кредитов на всё не хватит:
на уровень капает около сотни, а набор стоит втрое дороже — в этом и
развилка.

Границы, за которые содержимому выходить нельзя, держит
`tests/test_content.py`: полоса процентов, лестница урона и плоских
прибавок, выносливости на вещах нет. Новая вещь проходит этот тест —
значит, она не ломает баланс классов.

Проценты живут на оружии, и у каждой ступени свой потолок: 5, 10, 10,
20, 30, 30, 50, 40, 50, 75 — столбцом в `bot/content/ladder.py`, потому
что ровной формулы в нём нет. Главная доля вещи стоит между половиной
потолка и потолком. Каждое оружие несёт свою долю и ответ той паре,
которой его класс держит удар: уворот сбивается точностью, крит —
антикритом, и в бою они вычитаются. С правок владельца от 30 ноября
вещь несёт не одну долю, а две-четыре: главная — по своему классу,
остальные пониже.

Картинка обычно не указывается: вещь получает адрес от своего кода —
`items/<code>.jpeg`. Строка `image=` осталась у старых файлов, чьи имена
под это правило не подходят.
"""

from __future__ import annotations

from dataclasses import replace

from bot.game import art
from bot.game.classes import Stats
from bot.content.arming import family_of, hand_of
from bot.game.gear import ALL_SLOTS, RING_SLOTS, Item, ItemKind, Slot

# Папки картинок в R2: у старых файлов адрес задан явно
ART = art.BUCKET
WEAPON_ART = art.WEAPONS
ADDED_ART = art.ADDED
ITEM_ART = art.ITEMS
MAGIC_ART = art.MAGIC

WARRIOR, ROGUE, ASSASSIN, TANK = "warrior", "rogue", "assassin", "tank"

# Прилавок фанатского магазина на Северном Валу: свой товар, своя цена и
# своя лестница. Пустой `shelf` — товар клубной лавки
FAN_SHELF = "fan"

# ---------- сеты клубной лавки: шестнадцать наборов на четыре класса ----------
#
# Второй заход по одежде: вместо россыпи отдельных вещей — наборы. Четыре
# линии по классам (`avenger/boxer/army/bouncer` у танка, `plut/croupier/
# lovkach/cardsharp` у трикстера, `mercenary/strangler/camouflage/killer` у
# ассасина, `sport/biker/fighter/hero` у воина), в каждой линии четыре
# ступени, в ступени — вещи на свои слоты.
#
# Лестница у пака своя и идёт слотами: на втором уровне открываются голова,
# куртка и обувь, на третьем — футболка и штаны, на четвёртом — пояс,
# перчатки и обувь, и так до девятого. Цена растёт с уровнем: 60 кредитов
# на втором, 500 на девятом — пять уровней дохода за вещь.
#
# Проценты здесь крупные и это главное, что вещь даёт: полосу по уровню
# держит `gear_share_cap`. Пары разведены по классам, как и на оружии:
# танку антикрит, трикстеру уворот с контрударом, ассасину крит с
# точностью, воину — всё по чуть-чуть, потому что воин в круге не стоит.
#
# Одно число из присланного пака здесь изменено, и вот какое: танку в нём
# была написана ещё и точность — 25% на девятой ступени, по 5–10% ниже.
# Точность сбивает уворот, то есть она и есть ответ трикстеру, а трикстер
# в круге бьёт танка. С ней круг переворачивался: трикстер брал у танка
# 17% вместо 96%, и ломало его именно это, а не запас здоровья танка
# (с урезанным на 40% запасом те же 18%). Поэтому точность с девяти
# танковых вещей снята, остальные числа пака — как присланы. Танку
# взамен не добавлено ничего: его набор и так самый тяжёлый в лавке —
# 310 единиц запаса против 135 у трикстера.
#
# Старую одежду пак обошёл по всем слотам, поэтому с витрины она ушла
# (`RETIRED_GEAR` ниже). Из каталога она не ушла: у кого куплена, у того и
# осталась.

# Линия класса в бакете зовётся по-своему: трикстер лежит в
# `trickster`, хотя класс в коде — `rogue`. Само соответствие переехало
# к адресам картинок (`bot.game.art`): тем же соответствием считаются
# атласы сцены боя, и двух копий у него быть не должно
SET_LINES = art.ART_LINES


# Как набор зовётся по-человечески: это название видно в карточке вещи и
# в строке комплекта («Набор «Вышибала»: 8 вещей»). Коды наборов —
# латиницей, потому что по ним считается адрес картинки в бакете
SET_TITLES: dict[str, str] = {
    "avenger": "Мститель",
    "boxer": "Боксёр",
    "army": "Армейский",
    "bouncer": "Вышибала",
    "sport": "Спортсмен",
    "biker": "Байкер",
    "fighter": "Боец",
    "hero": "Герой",
    "plut": "Плут",
    "croupier": "Крупье",
    "lovkach": "Ловкач",
    "cardsharp": "Шулер",
    "mercenary": "Наёмник",
    "strangler": "Душитель",
    "camouflage": "Камуфляж",
    "killer": "Убийца",
    "chief": "Форма начальника",
}


def _piece(
    kit: str,
    slot: Slot,
    icon: str,
    title: str,
    fclass: str,
    level: int,
    price: int,
    requires: Stats,
    **gives: int | float,
) -> Item:
    """Вещь из набора: код и картинка считаются от набора и слота.

    Код с приставкой `set_` нарочно: половина наборов названа так же, как
    старые вещи лавки (`bouncer`, `cardsharp`, `army`, `biker`), а код
    вещи лежит в базе у каждого, кто её купил. Приставка разводит новое
    со старым, не трогая ни одной купленной вещи.
    """
    return Item(
        f"set_{kit}_{slot.value}",
        title,
        slot,
        icon,
        image=art.set_piece(SET_LINES[fclass], kit, slot.value),
        level_required=level,
        requires=requires,
        price=price,
        for_classes=(fclass,),
        kit=kit,
        **gives,
    )


SET_PIECES: tuple[Item, ...] = (
    # head
    _piece(
        'avenger', Slot.HEAD, '🧢', 'Бандана мстителя',
        TANK, 2, 60, Stats(endurance=6),
        strength=1, armor_min=2, armor_max=3, anticrit=0.05,
    ),
    _piece(
        'mercenary', Slot.HEAD, '🧢', 'Бандана наёмника',
        ASSASSIN, 2, 60, Stats(intuition=6),
        intuition=1, armor_min=2, armor_max=3, crit=0.05,
    ),
    _piece(
        'plut', Slot.HEAD, '🧢', 'Бандана плута',
        ROGUE, 2, 60, Stats(agility=6),
        agility=1, armor_min=2, armor_max=3, dodge=0.05,
    ),
    _piece(
        'sport', Slot.HEAD, '🧢', 'Спортивная бандана',
        WARRIOR, 2, 60, Stats(strength=6),
        strength=1, hp=15, armor_min=2, armor_max=3,
    ),
    _piece(
        'biker', Slot.HEAD, '🧢', 'Байкерский мотошлем',
        WARRIOR, 5, 100, Stats(strength=15),
        strength=1, hp=15, armor_min=5, armor_max=7, dodge=0.05, crit=0.05, anticrit=0.05,
    ),
    _piece(
        'boxer', Slot.HEAD, '🧢', 'Боксёрский шлем',
        TANK, 5, 100, Stats(endurance=15),
        strength=1, hp=15, armor_min=5, armor_max=7, anticrit=0.15,
    ),
    _piece(
        'croupier', Slot.HEAD, '🧢', 'Козырёк крупье',
        ROGUE, 5, 100, Stats(agility=15),
        agility=1, hp=10, armor_min=4, armor_max=6, dodge=0.15,
    ),
    _piece(
        'strangler', Slot.HEAD, '🧢', 'Балаклава душителя',
        ASSASSIN, 5, 100, Stats(intuition=15),
        intuition=1, hp=10, armor_min=4, armor_max=6, crit=0.15,
    ),
    _piece(
        'army', Slot.HEAD, '🧢', 'Армейская каска',
        TANK, 7, 300, Stats(endurance=20),
        strength=2, hp=30, armor_min=8, armor_max=10, anticrit=0.2,
    ),
    _piece(
        'camouflage', Slot.HEAD, '🧢', 'Камуфляжная каска',
        ASSASSIN, 7, 300, Stats(intuition=20),
        intuition=2, hp=15, armor_min=7, armor_max=9, crit=0.2,
    ),
    _piece(
        'fighter', Slot.HEAD, '🧢', 'Укреплённый шлем бойца',
        WARRIOR, 7, 300, Stats(strength=20),
        strength=2, hp=25, armor_min=8, armor_max=10, dodge=0.1, crit=0.1, anticrit=0.1,
    ),
    _piece(
        'lovkach', Slot.HEAD, '🧢', 'Лёгкий шлем ловкача',
        ROGUE, 7, 300, Stats(agility=20),
        agility=2, hp=15, armor_min=7, armor_max=9, dodge=0.2,
    ),
    _piece(
        'bouncer', Slot.HEAD, '🧢', 'Усиленный шлем вышибалы',
        TANK, 9, 500, Stats(endurance=25),
        strength=4, hp=60, armor_min=11, armor_max=13, anticrit=0.4,
    ),
    _piece(
        'cardsharp', Slot.HEAD, '🧢', 'Шлем шулера',
        ROGUE, 9, 500, Stats(agility=25),
        agility=4, hp=20, armor_min=9, armor_max=11, dodge=0.4, counter=0.25,
    ),
    _piece(
        'hero', Slot.HEAD, '🧢', 'Шлем героя',
        WARRIOR, 9, 500, Stats(strength=25, endurance=20),
        strength=2, agility=1, intuition=1, hp=45, armor_min=10, armor_max=12, accuracy=0.2, dodge=0.2, crit=0.2, anticrit=0.2,
    ),
    _piece(
        'killer', Slot.HEAD, '🧢', 'Шлем убийцы',
        ASSASSIN, 9, 500, Stats(intuition=25),
        intuition=4, hp=20, armor_min=9, armor_max=11, accuracy=0.25, crit=0.4,
    ),
    # shirt
    _piece(
        'avenger', Slot.SHIRT, '👕', 'Футболка мстителя',
        TANK, 3, 70, Stats(endurance=12),
        strength=2, agility=1, intuition=1, hp=15,
    ),
    _piece(
        'mercenary', Slot.SHIRT, '👕', 'Футболка наёмника',
        ASSASSIN, 3, 70, Stats(intuition=12),
        strength=1, agility=1, intuition=2, hp=10,
    ),
    _piece(
        'plut', Slot.SHIRT, '👕', 'Футболка плута',
        ROGUE, 3, 70, Stats(agility=12),
        strength=1, agility=2, intuition=1, hp=10,
    ),
    _piece(
        'sport', Slot.SHIRT, '👕', 'Спортивная футболка',
        WARRIOR, 3, 70, Stats(strength=12),
        strength=2, agility=1, intuition=1, hp=10,
    ),
    _piece(
        'army', Slot.SHIRT, '👕', 'Кевларовая армейская футболка',
        TANK, 6, 200, Stats(endurance=17),
        strength=2, agility=2, intuition=2, hp=60,
    ),
    _piece(
        'camouflage', Slot.SHIRT, '👕', 'Камуфляжная футболка',
        ASSASSIN, 6, 200, Stats(intuition=17),
        strength=2, agility=2, intuition=4, hp=20,
    ),
    _piece(
        'fighter', Slot.SHIRT, '👕', 'Компрессионная футболка бойца',
        WARRIOR, 6, 200, Stats(strength=17),
        strength=4, agility=2, intuition=2, hp=20,
    ),
    _piece(
        'lovkach', Slot.SHIRT, '👕', 'Футболка ловкача',
        ROGUE, 6, 200, Stats(agility=17),
        strength=2, agility=4, intuition=2, hp=20,
    ),
    # belt
    _piece(
        'biker', Slot.BELT, '🥋', 'Байкерский пояс',
        WARRIOR, 4, 80, Stats(strength=13),
        strength=1, armor_min=4, armor_max=6, crit=0.1, anticrit=0.05,
    ),
    _piece(
        'boxer', Slot.BELT, '🥋', 'Боксёрский пояс',
        TANK, 4, 80, Stats(endurance=13),
        hp=10, armor_min=4, armor_max=6, anticrit=0.1,
    ),
    _piece(
        'croupier', Slot.BELT, '🥋', 'Строгий пояс крупье',
        ROGUE, 4, 80, Stats(agility=13),
        agility=1, armor_min=3, armor_max=5, dodge=0.1, anticrit=0.05,
    ),
    _piece(
        'strangler', Slot.BELT, '🥋', 'Пояс душителя',
        ASSASSIN, 4, 80, Stats(intuition=13),
        intuition=1, armor_min=3, armor_max=5, accuracy=0.05, crit=0.1,
    ),
    _piece(
        'bouncer', Slot.BELT, '🥋', 'Усиленный пояс вышибалы',
        TANK, 8, 400, Stats(endurance=22),
        strength=2, agility=1, intuition=1, hp=25, armor_min=10, armor_max=12, anticrit=0.3,
    ),
    _piece(
        'cardsharp', Slot.BELT, '🥋', 'Пояс шулера',
        ROGUE, 8, 400, Stats(agility=22),
        strength=1, agility=3, hp=15, armor_min=8, armor_max=10, dodge=0.3, anticrit=0.2,
    ),
    _piece(
        'hero', Slot.BELT, '🥋', 'Пояс героя',
        WARRIOR, 8, 400, Stats(strength=22),
        strength=2, agility=1, intuition=1, hp=20, armor_min=9, armor_max=11, accuracy=0.15, dodge=0.15, crit=0.15, anticrit=0.05,
    ),
    _piece(
        'killer', Slot.BELT, '🥋', 'Пояс убийцы',
        ASSASSIN, 8, 400, Stats(intuition=22),
        strength=1, intuition=3, hp=15, armor_min=8, armor_max=10, accuracy=0.2, crit=0.3,
    ),
    # gloves
    _piece(
        'biker', Slot.GLOVES, '🧤', 'Байкерские перчатки',
        WARRIOR, 4, 80, Stats(strength=13),
        strength=1, dodge=0.05, crit=0.05, anticrit=0.05,
    ),
    _piece(
        'boxer', Slot.GLOVES, '🧤', 'Боксёрские перчатки',
        TANK, 4, 80, Stats(endurance=13),
        strength=1, hp=15, anticrit=0.15,
    ),
    _piece(
        'croupier', Slot.GLOVES, '🧤', 'Перчатки крупье',
        ROGUE, 4, 80, Stats(agility=13),
        agility=1, dodge=0.15,
    ),
    _piece(
        'strangler', Slot.GLOVES, '🧤', 'Перчатки душителя',
        ASSASSIN, 4, 80, Stats(intuition=13),
        intuition=1, crit=0.15,
    ),
    _piece(
        'bouncer', Slot.GLOVES, '🧤', 'Боевые перчатки вышибалы',
        TANK, 9, 500, Stats(endurance=25),
        strength=4, agility=1, intuition=1, hp=20, anticrit=0.4,
    ),
    _piece(
        'cardsharp', Slot.GLOVES, '🧤', 'Перчатки шулера',
        ROGUE, 9, 500, Stats(agility=25),
        strength=2, agility=4, hp=10, accuracy=0.2, dodge=0.4,
    ),
    _piece(
        'hero', Slot.GLOVES, '🧤', 'Перчатки героя',
        WARRIOR, 9, 500, Stats(strength=25, endurance=20),
        strength=2, agility=2, intuition=2, hp=15, accuracy=0.2, dodge=0.2, crit=0.2,
    ),
    _piece(
        'killer', Slot.GLOVES, '🧤', 'Перчатки убийцы',
        ASSASSIN, 9, 500, Stats(intuition=25),
        strength=2, intuition=4, hp=10, accuracy=0.2, crit=0.4,
    ),
    # jacket
    _piece(
        'avenger', Slot.JACKET, '🧥', 'Куртка мстителя',
        TANK, 2, 60, Stats(endurance=6),
        strength=1, armor_min=2, armor_max=3, anticrit=0.05,
    ),
    _piece(
        'mercenary', Slot.JACKET, '🧥', 'Куртка наёмника',
        ASSASSIN, 2, 60, Stats(intuition=6),
        intuition=1, armor_min=2, armor_max=3, crit=0.05,
    ),
    _piece(
        'plut', Slot.JACKET, '🧥', 'Куртка плута',
        ROGUE, 2, 60, Stats(agility=6),
        agility=1, armor_min=2, armor_max=3, dodge=0.05,
    ),
    _piece(
        'sport', Slot.JACKET, '🧥', 'Спортивная куртка',
        WARRIOR, 2, 60, Stats(strength=6),
        strength=1, hp=15, armor_min=2, armor_max=3,
    ),
    _piece(
        'biker', Slot.JACKET, '🧥', 'Байкерская куртка',
        WARRIOR, 5, 100, Stats(strength=15),
        strength=1, hp=15, armor_min=5, armor_max=7, dodge=0.05, crit=0.05, anticrit=0.05,
    ),
    _piece(
        'boxer', Slot.JACKET, '🧥', 'Боксёрская защитная куртка',
        TANK, 5, 100, Stats(endurance=15),
        strength=1, hp=30, armor_min=5, armor_max=7, anticrit=0.15,
    ),
    _piece(
        'croupier', Slot.JACKET, '🧥', 'Куртка крупье',
        ROGUE, 5, 100, Stats(agility=15),
        agility=1, hp=10, armor_min=4, armor_max=6, dodge=0.15,
    ),
    _piece(
        'strangler', Slot.JACKET, '🧥', 'Плащ душителя',
        ASSASSIN, 5, 100, Stats(intuition=15),
        intuition=1, hp=10, armor_min=4, armor_max=6, crit=0.15,
    ),
    _piece(
        'army', Slot.JACKET, '🧥', 'Армейская куртка',
        TANK, 7, 200, Stats(endurance=20),
        strength=2, hp=60, armor_min=8, armor_max=10, anticrit=0.2,
    ),
    _piece(
        'camouflage', Slot.JACKET, '🧥', 'Камуфляжная куртка',
        ASSASSIN, 7, 200, Stats(intuition=20),
        intuition=2, hp=30, armor_min=7, armor_max=9, crit=0.2,
    ),
    _piece(
        'fighter', Slot.JACKET, '🧥', 'Кожаная куртка бойца',
        WARRIOR, 7, 200, Stats(strength=20),
        strength=2, hp=50, armor_min=8, armor_max=10, dodge=0.1, crit=0.1, anticrit=0.1,
    ),
    _piece(
        'lovkach', Slot.JACKET, '🧥', 'Лёгкая куртка ловкача',
        ROGUE, 7, 200, Stats(agility=20),
        agility=2, hp=30, armor_min=7, armor_max=9, dodge=0.2,
    ),
    _piece(
        'bouncer', Slot.JACKET, '🧥', 'Бронекуртка вышибалы',
        TANK, 9, 500, Stats(endurance=25),
        strength=4, agility=2, intuition=2, hp=75, armor_min=12, armor_max=14, anticrit=0.4,
    ),
    _piece(
        'cardsharp', Slot.JACKET, '🧥', 'Куртка шулера',
        ROGUE, 9, 500, Stats(agility=25),
        strength=2, agility=4, intuition=2, hp=40, armor_min=10, armor_max=12, dodge=0.4, counter=0.25,
    ),
    _piece(
        'hero', Slot.JACKET, '🧥', 'Куртка героя',
        WARRIOR, 9, 500, Stats(strength=25, endurance=20),
        strength=4, agility=2, intuition=2, hp=60, armor_min=11, armor_max=13, accuracy=0.2, dodge=0.2, crit=0.2, anticrit=0.2,
    ),
    _piece(
        'killer', Slot.JACKET, '🧥', 'Куртка убийцы',
        ASSASSIN, 9, 500, Stats(intuition=25),
        strength=2, agility=2, intuition=4, hp=40, armor_min=10, armor_max=12, accuracy=0.25, crit=0.4,
    ),
    # pants
    _piece(
        'avenger', Slot.PANTS, '👖', 'Штаны мстителя',
        TANK, 3, 70, Stats(endurance=12),
        hp=15, armor_min=3, armor_max=4, anticrit=0.1,
    ),
    _piece(
        'mercenary', Slot.PANTS, '👖', 'Штаны наёмника',
        ASSASSIN, 3, 70, Stats(intuition=12),
        intuition=1, armor_min=3, armor_max=4, crit=0.05, anticrit=0.05,
    ),
    _piece(
        'plut', Slot.PANTS, '👖', 'Штаны плута',
        ROGUE, 3, 70, Stats(agility=12),
        agility=1, armor_min=3, armor_max=4, accuracy=0.05, dodge=0.05,
    ),
    _piece(
        'sport', Slot.PANTS, '👖', 'Спортивные штаны',
        WARRIOR, 3, 70, Stats(strength=12),
        armor_min=3, armor_max=4, accuracy=0.05, dodge=0.05, crit=0.05, anticrit=0.05,
    ),
    _piece(
        'biker', Slot.PANTS, '👖', 'Байкерские штаны',
        WARRIOR, 5, 100, Stats(strength=15),
        strength=1, hp=15, armor_min=5, armor_max=7, dodge=0.05, crit=0.05, anticrit=0.05,
    ),
    _piece(
        'boxer', Slot.PANTS, '👖', 'Боксёрские тренировочные штаны',
        TANK, 5, 100, Stats(endurance=15),
        strength=1, hp=15, armor_min=5, armor_max=7, anticrit=0.15,
    ),
    _piece(
        'croupier', Slot.PANTS, '👖', 'Штаны крупье',
        ROGUE, 5, 100, Stats(agility=15),
        agility=1, hp=10, armor_min=4, armor_max=6, dodge=0.15,
    ),
    _piece(
        'strangler', Slot.PANTS, '👖', 'Брюки душителя',
        ASSASSIN, 5, 100, Stats(intuition=15),
        intuition=1, hp=10, armor_min=4, armor_max=6, crit=0.15,
    ),
    _piece(
        'bouncer', Slot.PANTS, '👖', 'Усиленные штаны вышибалы',
        TANK, 8, 400, Stats(endurance=22),
        strength=2, agility=2, intuition=2, hp=40, armor_min=10, armor_max=12, anticrit=0.3,
    ),
    _piece(
        'cardsharp', Slot.PANTS, '👖', 'Брюки шулера',
        ROGUE, 8, 400, Stats(agility=22),
        strength=3, agility=3, hp=20, armor_min=8, armor_max=10, dodge=0.3, anticrit=0.2,
    ),
    _piece(
        'hero', Slot.PANTS, '👖', 'Брюки героя',
        WARRIOR, 8, 400, Stats(strength=22),
        strength=3, agility=1, intuition=1, hp=30, armor_min=9, armor_max=11, accuracy=0.15, dodge=0.15, crit=0.15, anticrit=0.05,
    ),
    _piece(
        'killer', Slot.PANTS, '👖', 'Штаны убийцы',
        ASSASSIN, 8, 400, Stats(intuition=22),
        strength=3, intuition=3, hp=20, armor_min=8, armor_max=10, accuracy=0.2, crit=0.3,
    ),
    # boots
    _piece(
        'avenger', Slot.BOOTS, '👟', 'Кеды мстителя',
        TANK, 2, 60, Stats(endurance=6),
        strength=1, armor_min=2, armor_max=3, anticrit=0.05,
    ),
    _piece(
        'mercenary', Slot.BOOTS, '👟', 'Кеды наёмника',
        ASSASSIN, 2, 60, Stats(intuition=6),
        intuition=1, armor_min=2, armor_max=3, crit=0.05,
    ),
    _piece(
        'plut', Slot.BOOTS, '👟', 'Кеды плута',
        ROGUE, 2, 60, Stats(agility=6),
        agility=1, armor_min=2, armor_max=3, dodge=0.05,
    ),
    _piece(
        'sport', Slot.BOOTS, '👟', 'Спортивные кеды',
        WARRIOR, 2, 60, Stats(strength=6),
        strength=1, hp=15, armor_min=2, armor_max=3,
    ),
    _piece(
        'biker', Slot.BOOTS, '👟', 'Байкерские кроссовки',
        WARRIOR, 4, 80, Stats(strength=13),
        strength=1, hp=10, armor_min=4, armor_max=6, crit=0.1, anticrit=0.05,
    ),
    _piece(
        'boxer', Slot.BOOTS, '👟', 'Боксёрские кроссовки',
        TANK, 4, 80, Stats(endurance=13),
        hp=10, armor_min=4, armor_max=6, anticrit=0.05,
    ),
    _piece(
        'croupier', Slot.BOOTS, '👟', 'Лёгкие ботинки крупье',
        ROGUE, 4, 80, Stats(agility=13),
        agility=1, hp=10, armor_min=3, armor_max=5, dodge=0.1, anticrit=0.05,
    ),
    _piece(
        'strangler', Slot.BOOTS, '👟', 'Кроссовки душителя',
        ASSASSIN, 4, 80, Stats(intuition=13),
        intuition=1, hp=10, armor_min=3, armor_max=5, accuracy=0.05, crit=0.1,
    ),
    _piece(
        'army', Slot.BOOTS, '👟', 'Армейские ботинки',
        TANK, 6, 200, Stats(endurance=17),
        strength=1, hp=20, armor_min=7, armor_max=9, anticrit=0.15,
    ),
    _piece(
        'camouflage', Slot.BOOTS, '👟', 'Камуфляжные берцы',
        ASSASSIN, 6, 200, Stats(intuition=17),
        intuition=1, hp=10, armor_min=6, armor_max=8, crit=0.15, anticrit=0.05,
    ),
    _piece(
        'fighter', Slot.BOOTS, '👟', 'Кожаные берцы бойца',
        WARRIOR, 6, 200, Stats(strength=17),
        strength=1, hp=15, armor_min=7, armor_max=9, accuracy=0.05, dodge=0.05, crit=0.05, anticrit=0.05,
    ),
    _piece(
        'lovkach', Slot.BOOTS, '👟', 'Лёгкие берцы ловкача',
        ROGUE, 6, 200, Stats(agility=17),
        agility=1, hp=10, armor_min=6, armor_max=8, accuracy=0.05, dodge=0.15,
    ),
    _piece(
        'bouncer', Slot.BOOTS, '👟', 'Усиленные ботинки вышибалы',
        TANK, 9, 500, Stats(endurance=25),
        strength=4, hp=30, armor_min=11, armor_max=13, anticrit=0.4,
    ),
    _piece(
        'cardsharp', Slot.BOOTS, '👟', 'Лёгкие сапоги шулера',
        ROGUE, 9, 500, Stats(agility=25),
        agility=4, hp=10, armor_min=9, armor_max=11, accuracy=0.25, dodge=0.4,
    ),
    _piece(
        'hero', Slot.BOOTS, '👟', 'Берцы героя',
        WARRIOR, 9, 500, Stats(strength=25, endurance=20),
        strength=2, agility=1, intuition=1, hp=25, armor_min=10, armor_max=12, accuracy=0.2, dodge=0.2, crit=0.2, anticrit=0.2,
    ),
    _piece(
        'killer', Slot.BOOTS, '👟', 'Камуфляжные ботинки убийцы',
        ASSASSIN, 9, 500, Stats(intuition=25),
        intuition=4, hp=10, armor_min=9, armor_max=11, crit=0.4, anticrit=0.25,
    ),
)


# ---------- щиты наборов: двенадцать, по одному на набор ----------
#
# Пак доехал до второй руки: двенадцать щитов, по одному на набор трёх
# линий. Ассасинских в нём нет — их не рисовали вовсе, и это честно:
# ассасин бьёт первым и насмерть, щит ему не по роли.
#
# Трём остальным щит достался по весу линии: танку тяжёлый, воину
# средний, трикстеру лёгкий — так их и прислали. Броня с запасом
# здоровья у танка самые толстые, а доля — антикрит, потому что крит по
# кругу гасит он; у трикстера брони меньше, зато щит прибавляет уворот,
# который обычно щитом теряют; воину, как везде в паке, по чуть-чуть от
# каждой пары.
#
# Вторая ступень вышла нарочно лёгкой, и вот почему. `for_classes` —
# подсказка витрины, а не замок: щит наденет кто угодно, и эталонный
# ассасин в слоте без своей вещи берёт чужую. Тяжёлый щит на второй
# ступени доставался и ему — а брони у ассасина нет вовсе, и прибавка
# ему шла впрок больше, чем танку: клетка «танк бьёт ассасина»
# проваливалась с 56% до 51%. С лёгким щитом круг стоит, как стоял.
#
# Лестница у щитов та же, что у наборов: вторая ступень, пятая, седьмая
# и девятая. А вот цена идёт не по набору, а по слоту: в этой руке уже
# стоят крышка от бочки, щиток, дорожный знак и штурмовой щит за
# 70–220 кредитов, и лестница цен считается внутри слота. Поэтому щит
# седьмой ступени стоит 220, а не 300, как остальная седьмая ступень:
# дороже штурмового щита восьмого уровня ему быть нельзя.
#
# Старые щиты с прилавка не ушли. Одежду пак снял, потому что закрыл все
# слоты всем классам, — а здесь у ассасина своей вещи так и нет, и
# крышка от бочки со щитком остаются тем, что ему предлагает витрина.


def _shield(
    kit: str,
    title: str,
    fclass: str,
    level: int,
    price: int,
    requires: Stats,
    **gives: int | float,
) -> Item:
    """Щит из набора: та же папка, что у одежды, и файл `shield.png`.

    Код считается от набора, как у одежды, но по слову `shield`, а не по
    имени слота: слот зовётся второй рукой, а в бакете лежит щит.
    """
    return Item(
        f"set_{kit}_shield",
        title,
        Slot.OFFHAND,
        "🛡",
        kind=ItemKind.SHIELD,
        image=art.set_piece(SET_LINES[fclass], kit, "shield"),
        level_required=level,
        requires=requires,
        price=price,
        for_classes=(fclass,),
        kit=kit,
        **gives,
    )


SET_SHIELDS: tuple[Item, ...] = (
    # ---------- 2 ступень ----------
    _shield(
        'avenger', 'Щит мстителя',
        TANK, 2, 60, Stats(endurance=6),
        strength=1, hp=10, armor_min=3, armor_max=4, anticrit=0.05,
    ),
    _shield(
        'sport', 'Спортивный щит',
        WARRIOR, 2, 60, Stats(strength=6),
        strength=1, hp=10, armor_min=3, armor_max=4,
    ),
    _shield(
        'plut', 'Щит плута',
        ROGUE, 2, 60, Stats(agility=6),
        agility=1, hp=5, armor_min=2, armor_max=3, dodge=0.05,
    ),
    # ---------- 5 ступень ----------
    _shield(
        'boxer', 'Боксёрский щит',
        TANK, 5, 100, Stats(endurance=15),
        strength=1, hp=25, armor_min=6, armor_max=8, anticrit=0.2,
    ),
    _shield(
        'biker', 'Байкерский щит',
        WARRIOR, 5, 100, Stats(strength=15),
        strength=1, hp=20, armor_min=6, armor_max=8, dodge=0.05, crit=0.05, anticrit=0.05,
    ),
    _shield(
        'croupier', 'Щит крупье',
        ROGUE, 5, 100, Stats(agility=15),
        agility=1, hp=10, armor_min=5, armor_max=7, dodge=0.2,
    ),
    # ---------- 7 ступень ----------
    _shield(
        'army', 'Армейский щит',
        TANK, 7, 220, Stats(endurance=20),
        strength=2, hp=40, armor_min=9, armor_max=12, anticrit=0.3,
    ),
    _shield(
        'fighter', 'Укреплённый щит бойца',
        WARRIOR, 7, 220, Stats(strength=20),
        strength=2, hp=35, armor_min=9, armor_max=12, dodge=0.1, crit=0.1, anticrit=0.1,
    ),
    _shield(
        'lovkach', 'Лёгкий щит ловкача',
        ROGUE, 7, 220, Stats(agility=20),
        agility=2, hp=20, armor_min=8, armor_max=10, dodge=0.3,
    ),
    # ---------- 9 ступень ----------
    _shield(
        'bouncer', 'Усиленный щит вышибалы',
        TANK, 9, 500, Stats(endurance=25),
        strength=4, hp=70, armor_min=13, armor_max=16, anticrit=0.5,
    ),
    _shield(
        'hero', 'Щит героя',
        WARRIOR, 9, 500, Stats(strength=25, endurance=20),
        strength=2, agility=1, intuition=1, hp=55, armor_min=12, armor_max=15, accuracy=0.15, dodge=0.15, crit=0.15, anticrit=0.15,
    ),
    _shield(
        'cardsharp', 'Щит шулера',
        ROGUE, 9, 500, Stats(agility=25),
        agility=4, hp=30, armor_min=11, armor_max=14, dodge=0.45, counter=0.25,
    ),
)


# ---------- оружие наборов: шестнадцать, по одному на набор ----------
#
# Последняя клетка пака — рука. Оружие есть у всех шестнадцати наборов,
# включая ассасинские: прикрываться ассасину нечем, а бить есть чем.
#
# Уровень у оружия — по старшей вещи набора: третий, пятый, седьмой и
# девятый. Разброс — по характеру класса, как и на остальном оружии
# лавки: у ассасина рвано́е, у танка ровное, у воина с трикстером
# середина. Средний урон внутри ступени у всех четверых один: разводим
# разброс, а не силу.
#
# **В одиночку сетовое оружие клубного не обходит.** Наборная ступень
# стоит между клубными: средний урон у неё выше лавки уровнем ниже и
# ниже лавки уровнем выше, и так же стоит доля. Платят за комплект, а не
# за вещь. Третья ступень — на полступени выше единственного клубного
# соседа (3.5 против 3 у кастета): на сумме в шесть единиц четырёх
# разных разбросов не выходит, нижний упирается в «3–3».
#
# Собранный комплект возвращает это с лихвой: на полутора ставках 38%
# превращаются в 57%, а 19–23 — в 29–35, и такого в лавке не купить ни за
# какие деньги. Потолок удара босса подвала при этом остаётся выше
# потолка одетого по прилавку игрока — эталон собирает комплект на
# 135%, и кувалда его перебивает. С полным комплектом и украшениями
# (150%) игрок босса обгоняет, и это решение владельца: девятая ступень
# пака — вершина лавки, а снаряжение босса стоит на месте с самого
# первого рейда.
#
# **А вот сила оружия зависит от комплекта.** До трёх вещей набора оно
# работает как написано, с четвёртой — на 120%, с седьмой — на 135%, с
# девятой — на 150%; само оружие в счёт входит. Лестницу считает
# `bot/game/sets.py`, а складывает её в бой `Equipment.grown` — через
# него же она попадает и в карточку.
#
# Цена: 120, 180, 300 и 500 кредитов. Как и у щитов, она считается по
# слоту, а не по паку: в руке уже стоит лестница клубного оружия, и
# седьмая ступень сетового упирается в тесак восьмого уровня за 300.


def _weapon(
    kit: str,
    title: str,
    icon: str,
    instrumental: str,
    fclass: str,
    level: int,
    price: int,
    requires: Stats,
    **gives: int | float,
) -> Item:
    """Оружие набора: картинка из папки набора, файл `weapon.png`."""
    return Item(
        f"set_{kit}_weapon",
        title,
        Slot.WEAPON,
        icon,
        kind=ItemKind.WEAPON,
        instrumental=instrumental,
        image=art.set_piece(SET_LINES[fclass], kit, "weapon"),
        level_required=level,
        requires=requires,
        price=price,
        for_classes=(fclass,),
        kit=kit,
        **gives,
    )


# Оружие комплектов. Каждому классу — его вид, то есть его тип урона:
# трикстеру колющее (ножи, кинжалы, кастеты, трости), воину рубящее
# (топоры и секиры), танку дробящее (дубины и молоты), ассасину режущее
# (мечи). Боец, одетый в свой набор, не должен оказываться с оружием
# чужого вида: вкладывать очки пришлось бы не туда, куда ведёт класс.
#
# Воинские четыре вещи переехали дважды, и это видно по коду. Сперва
# воину советовали дубины, и топор байкера стал булавой; потом виды
# разъехались по типу удара, дробящее ушло танку, рубящее воину — и
# булава снова стала топором, а меч героя секирой. Числа при обеих
# правках не трогали: менялось то, чем удар нанесён, а не его сила.
SET_WEAPONS: tuple[Item, ...] = (
    # ---------- 3 ступень: средний урон 4 ----------
    _weapon(
        'avenger', 'Бита с фениксом', '🔨', 'битой с фениксом',
        TANK, 3, 120, Stats(endurance=12),
        strength=1, damage_min=6, damage_max=7, anticrit=0.1,
        crit=0.05,
        ),
    _weapon(
        'sport', 'Серебристо-синий топор', '🪓', 'серебристо-синим топором',
        WARRIOR, 3, 120, Stats(strength=12),
        anticrit=0.05,
        crit=0.1,
        strength=1, damage_min=4, damage_max=9, ),
    _weapon(
        'plut', 'Кастет с маской шута', '🔩', 'кастетом с маской шута',
        ROGUE, 3, 120, Stats(agility=12),
        agility=1, damage_min=4, damage_max=9, dodge=0.1,
        accuracy=0.05,
    ),
    _weapon(
        'mercenary', 'Короткий меч с волком', '⚔️', 'коротким мечом с волком',
        ASSASSIN, 3, 120, Stats(intuition=12),
        intuition=1, damage_min=2, damage_max=11, crit=0.1,
        accuracy=0.05,
    ),
    # ---------- 5 ступень: средний урон 8 ----------
    _weapon(
        'boxer', 'Бронзовая бита', '🔨', 'бронзовой битой',
        TANK, 5, 180, Stats(endurance=18),
        strength=1, damage_min=7, damage_max=9, anticrit=0.3,
        ),
    _weapon(
        'biker', 'Топор с крылатым черепом', '🪓', 'топором с крылатым черепом',
        WARRIOR, 5, 180, Stats(strength=18),
        crit=0.2,
        dodge=0.1,
        strength=1, damage_min=6, damage_max=10, ),
    # Нож-кастет, а не кастет: так его нарисовали, и название идёт за
    # картинкой. Вид от этого не меняется — и нож, и кастет колют
    _weapon(
        'croupier', 'Нож-кастет крупье', '🔩', 'ножом-кастетом крупье',
        ROGUE, 5, 180, Stats(agility=18),
        agility=1, damage_min=6, damage_max=10, dodge=0.3, ),
    _weapon(
        'strangler', 'Клинок душителя', '⚔️', 'клинком душителя',
        ASSASSIN, 5, 180, Stats(intuition=18),
        intuition=1, damage_min=3, damage_max=13, crit=0.3,
        accuracy=0.15,
    ),
    # ---------- 7 ступень: средний урон 14 ----------
    _weapon(
        'army', 'Армейская бита', '🔨', 'армейской битой',
        TANK, 7, 300, Stats(endurance=22),
        strength=3, damage_min=14, damage_max=19, accuracy=0.1, anticrit=0.5,
        crit=0.3,
    ),
    _weapon(
        'fighter', 'Стальной топор', '🪓', 'стальным топором',
        WARRIOR, 7, 300, Stats(strength=22),
        crit=0.3,
        dodge=0.15,
        strength=2, damage_min=8, damage_max=14, ),
    _weapon(
        'lovkach', 'Складной нож с лисой', '🔪', 'складным ножом с лисой',
        ROGUE, 7, 300, Stats(agility=22),
        agility=2, damage_min=8, damage_max=14, dodge=0.45, ),
    _weapon(
        'camouflage', 'Сабля со змеёй', '⚔️', 'саблей со змеёй',
        ASSASSIN, 7, 300, Stats(intuition=22),
        intuition=2, damage_min=4, damage_max=18, accuracy=0.25, crit=0.3,
    ),
    # ---------- 9 ступень: средний урон 23 ----------
    _weapon(
        'bouncer', 'Молот с бульдогом', '🔨', 'молотом с бульдогом',
        TANK, 9, 500, Stats(endurance=27),
        strength=3, damage_min=14, damage_max=16, anticrit=0.5,
        crit=0.25,
        ),
    _weapon(
        'hero', 'Секира героя', '🪓', 'секирой героя',
        WARRIOR, 9, 500, Stats(strength=19, endurance=27),
        strength=4, damage_min=18, damage_max=27, accuracy=0.25, anticrit=0.25,
        crit=0.5,
        dodge=0.5,
    ),
    _weapon(
        'cardsharp', 'Кинжал с пикой', '🗡', 'кинжалом с пикой',
        ROGUE, 9, 500, Stats(agility=27),
        crit=0.25,
        agility=3, damage_min=12, damage_max=18, dodge=0.5, ),
    _weapon(
        'killer', 'Рубиновый меч', '⚔️', 'рубиновым мечом',
        ASSASSIN, 9, 500, Stats(intuition=27),
        intuition=3, damage_min=8, damage_max=22, accuracy=0.25, crit=0.5,
    ),
)


# ---------- вторая рука наборов: двуручное и парное ----------
#
# У каждого набора теперь два ответа на вопрос «чем бить»: одноручным,
# рядом с которым встаёт щит или второе оружие, и двуручным, которое
# занимает обе руки и бьёт за них обе. Прежде
# ответ был один, и выбор хвата упирался в лавку: воин в наборе героя
# брал щит героя и шёл с прилавочным тесаком, потому что секира героя
# двуручная, а другого оружия в наборе не было.
#
# **Трикстерским наборам ничего не добавлено, и это правило, а не
# нехватка.** Колющего двуручного не бывает (`bot/content/arming.py`), и
# отдача колющего — парный хват, а собирается он без всякой особой
# вещи: боец покупает то же оружие второй раз и берёт его во вторую
# руку. Набор считает две одинаковые вещи двумя (`bot/game/sets.py`),
# обе руки бьют одним и тем же числом, и рисовать для этого второй нож
# незачем. Платит трикстер дважды — деньгами за вторую вещь и очками
# навыка «Второе оружие», — и этого довольно.
#
# **Два набора пришли с другой стороны.** У героя и у армейского
# основное оружие само двуручное — секира и кувалда со звездой, — и им
# не хватало как раз одноручного: без него щит набора и оружие набора
# нельзя было надеть вместе. Им оно и добавлено, под кодом `pair`:
# лёгкое оружие набора, которое берут любой рукой.
#
# **Числа — ступени, а не хвата.** Каждая вещь повторяет основное оружие
# своего набора: тот же урон, тот же уровень, те же требования, та же
# цена. Так устроена вся лавка — цена и урон идут по ступени и по слоту,
# а не по вещи, — и лестницу эту держат проверки: оружие уровня выше
# обязано быть и сильнее, и дороже всего, что лежит ступенью ниже
# (`tests/test_content.py`). Отдельная цена за хват в эту лестницу не
# встаёт, а разницу между хватами и так делает бой: двуручное на бойце
# бьёт в 2,4 раза против написанного, и платит за это игрок второй
# рукой, а не кредитами.
#
# **Картинок пока нет.** Файлы `heavy.png` и `pair.png` ещё не
# нарисованы, и до тех пор на их месте стоит значок вещи — так ведёт
# себя `picture` в `card.js` с любой недоехавшей картинкой. Список для
# художника лежит в `bot/webapp/arsenal.py`.


def _hand(
    kit: str,
    suffix: str,
    title: str,
    icon: str,
    instrumental: str,
    fclass: str,
    level: int,
    price: int,
    requires: Stats,
    **gives: int | float,
) -> Item:
    """Вторая вещь в руки из набора: `heavy` — двуручная, `pair` — лёгкая.

    Картинка лежит по своему имени — `heavy.png` или `pair.png` рядом с
    остальным набором. Файлов ещё нет: пока их не нарисуют, на месте
    картинки стоит значок вещи, и так во всех экранах (`picture` в
    `card.js` подменяет недоехавшую картинку значком). Общий файл с
    основным оружием был бы хуже: каталог держит правило «у каждой вещи
    своя картинка», и обойти его значило бы потерять две проверки
    раскладки.
    """
    return Item(
        f"set_{kit}_{suffix}",
        title,
        Slot.WEAPON,
        icon,
        kind=ItemKind.WEAPON,
        instrumental=instrumental,
        image=art.set_piece(SET_LINES[fclass], kit, suffix),
        level_required=level,
        requires=requires,
        price=price,
        for_classes=(fclass,),
        kit=kit,
        **gives,
    )


SET_HANDS: tuple[Item, ...] = (
    # ---------- 3 ступень ----------
    _hand(
        'avenger', 'heavy', 'Кувалда с фениксом', '🔨', 'кувалдой с фениксом',
        TANK, 3, 120, Stats(endurance=12),
        strength=2, damage_min=8, damage_max=12, anticrit=0.1,
        accuracy=0.1,
        crit=0.1,
    ),
    _hand(
        'sport', 'heavy', 'Серебристо-синяя секира', '🪓', 'серебристо-синей секирой',
        WARRIOR, 3, 120, Stats(strength=12),
        strength=2, damage_min=5, damage_max=14, accuracy=0.1,
        crit=0.1,
        dodge=0.1,
    ),
    _hand(
        'mercenary', 'heavy', 'Двуручный меч с волком', '⚔️', 'двуручным мечом с волком',
        ASSASSIN, 3, 120, Stats(intuition=12),
        intuition=2, damage_min=4, damage_max=16, crit=0.1,
        accuracy=0.05,
        dodge=0.1,
    ),
    # ---------- 5 ступень ----------
    _hand(
        'boxer', 'heavy', 'Бронзовая кувалда', '🔨', 'бронзовой кувалдой',
        TANK, 5, 180, Stats(endurance=18),
        strength=2, damage_min=10, damage_max=14, anticrit=0.3,
        crit=0.3,
        ),
    _hand(
        'biker', 'heavy', 'Секира с крылатым черепом', '🪓', 'секирой с крылатым черепом',
        WARRIOR, 5, 180, Stats(strength=18),
        strength=2, damage_min=9, damage_max=15, accuracy=0.1, anticrit=0.1,
        crit=0.2,
        dodge=0.2,
    ),
    _hand(
        'strangler', 'heavy', 'Палаш душителя', '⚔️', 'палашом душителя',
        ASSASSIN, 5, 180, Stats(intuition=18),
        intuition=2, damage_min=5, damage_max=19, accuracy=0.15, crit=0.3,
    ),
    # ---------- 7 ступень ----------
    _hand(
        'army', 'pair', 'Армейский молот', '🔨', 'армейским молотом',
        TANK, 7, 300, Stats(endurance=22),
        strength=2, damage_min=10, damage_max=12, anticrit=0.3,
        crit=0.15,
        ),
    _hand(
        'fighter', 'heavy', 'Стальная секира', '🪓', 'стальной секирой',
        WARRIOR, 7, 300, Stats(strength=22),
        strength=3, damage_min=12, damage_max=21, accuracy=0.15, anticrit=0.15,
        crit=0.3,
        dodge=0.3,
    ),
    _hand(
        'camouflage', 'heavy', 'Двуручная сабля со змеёй', '⚔️', 'двуручной саблей со змеёй',
        ASSASSIN, 7, 300, Stats(intuition=22),
        intuition=3, damage_min=7, damage_max=26, accuracy=0.25, crit=0.5,
        anticrit=0.1,
    ),
    # ---------- 9 ступень ----------
    _hand(
        'bouncer', 'heavy', 'Кувалда с бульдогом', '🔨', 'кувалдой с бульдогом',
        TANK, 9, 500, Stats(endurance=27),
        strength=4, damage_min=20, damage_max=25, accuracy=0.25, anticrit=0.5,
        crit=0.5,
        dodge=0.25,
    ),
    _hand(
        'hero', 'pair', 'Топор героя', '🪓', 'топором героя',
        WARRIOR, 9, 500, Stats(strength=19, endurance=27),
        strength=3, damage_min=12, damage_max=18, anticrit=0.25,
        crit=0.25,
        dodge=0.25,
    ),
    _hand(
        'killer', 'heavy', 'Двуручный рубиновый меч', '⚔️', 'двуручным рубиновым мечом',
        ASSASSIN, 9, 500, Stats(intuition=27),
        intuition=4, damage_min=12, damage_max=33, accuracy=0.25, crit=0.5,
        anticrit=0.25,
        dodge=0.25,
    ),
)


# ---------- достройка лестницы: рубящее и режущее вне наборов ----------
#
# После переезда видов по типу удара два вида остались почти пустыми. У
# воина рубящего на прилавке было четыре вещи, и первая — только с
# седьмого уровня: до седьмого ему нечего было купить своего вида
# вообще, а на девятом оба топора оказались двуручными, то есть щит с
# ними не встаёт. У ассасина режущего было столько же: шестой, восьмой
# и двуручный восьмой. У танка с трикстером при этом по одиннадцать и
# тринадцать вещей, со ступенями подряд.
#
# Разница была не в замысле, а в истории: прежде топоры лежали в одном
# виде с молотами, а мечи с ножами, и каждый вид смотрелся полным.
# Виды разъехались — и стало видно, что половина лестницы держалась на
# чужих вещах. Своего вида у бойца должно хватать на всю игру: очки
# владения кладут в один вид, и «вырасти и купить» не должно означать
# «вырасти и ждать до седьмого».
#
# Что добавлено: рубящее на четвёртом, пятом и шестом, плюс одноручный
# топор девятого (чтобы на девятом был выбор между щитом и обеими
# руками) и двуручная секира шестого; режущее на четвёртом, пятом,
# седьмом и девятом, плюс двуручная сабля шестого.
#
# Третьей ступени среди них нет, и это не забывчивость. В лавке на ней
# стоит один кастет со средним уроном 3, а оружие наборов — на
# полступени выше, 3,5: четырёх разных разбросов на сумму в шесть
# единиц не выходит, и эта разница записана отдельным правилом
# (`test_a_set_weapon_alone_does_not_beat_the_club_one`). Новая вещь на
# третьей ступени сломала бы его. Своё оружие третьего уровня у каждого
# класса и так есть — в его наборе.
#
# **Числа не придуманы, а взяты с лестницы.** Средний урон внутри
# ступени у всех видов один (3,5 — 5,5 — 7 — 9 — 12,5 — 17 — 21), и
# различает их только разброс: у танка ровный, у ассасина рваный, у
# воина с трикстером середина. Главная доля стоит в полосе своей
# ступени — между половиной её потолка и потолком, — а прибавка к
# характеристике и требование повторяют соседей по ступени, цена тоже.
# Любое отступление здесь ловится проверками каталога
# (`tests/test_content.py`): лестница в них записана целиком.
#
# **Картинок нет.** Десять файлов ещё не нарисованы, и до тех пор на их
# месте стоит значок вещи. Список для художника — в
# `bot/webapp/arsenal.py`.


def _ladder(
    code: str,
    title: str,
    icon: str,
    instrumental: str,
    fclass: str,
    level: int,
    price: int,
    requires: Stats,
    **gives: int | float,
) -> Item:
    """Вещь достроенной ступени: картинка по коду, остальное как у соседей.

    Адрес картинки не пишется вовсе — он считается от кода вещи, и файл
    лежит в общей папке `items/` под своим именем. Прилавочное оружие
    постарше лежит в `weapons/` с именами из генератора, но это
    наследство, а не правило: новые вещи зовут файл по коду
    (`test_new_items_take_their_picture_from_their_code`).
    """
    return Item(
        code,
        title,
        Slot.WEAPON,
        icon,
        kind=ItemKind.WEAPON,
        instrumental=instrumental,
        level_required=level,
        requires=requires,
        price=price,
        for_classes=(fclass,),
        **gives,
    )


LADDER_WEAPONS: tuple[Item, ...] = (
    # ---------- рубящее: воину ----------
    _ladder(
        "carpenter_axe", "Плотницкий топор", "🪓", "плотницким топором",
        WARRIOR, 1, 80, Stats(strength=6),
        strength=1, damage_min=3, damage_max=4, accuracy=0.05, anticrit=0.05,
    ),
    _ladder(
        "butcher_axe", "Разделочный топор мясника", "🪓", "разделочным топором мясника",
        WARRIOR, 1, 80, Stats(strength=6),
        crit=0.05,
        dodge=0.05,
        strength=1, damage_min=2, damage_max=4, ),
    _ladder(
        "logger_axe", "Секира дровосека", "🪓", "секирой дровосека",
        WARRIOR, 2, 100, Stats(strength=10),
        strength=2, damage_min=6, damage_max=10, accuracy=0.1, anticrit=0.1,
        crit=0.1,
    ),
    _ladder(
        "woodsman_axe", "Топор лесоруба", "🪓", "топором лесоруба",
        WARRIOR, 2, 100, Stats(strength=10),
        strength=1, damage_min=4, damage_max=7, anticrit=0.1,
        crit=0.05,
    ),
    _ladder(
        "battle_axe", "Боевой топор", "🪓", "боевым топором",
        WARRIOR, 8, 350, Stats(strength=25),
        strength=2, damage_min=10, damage_max=15, accuracy=0.1, anticrit=0.1,
        crit=0.4,
    ),
    # ---------- режущее: ассасину ----------
    _ladder(
        "dirk", "Кортик", "🗡", "кортиком",
        ASSASSIN, 1, 80, Stats(intuition=6),
        intuition=1, damage_min=1, damage_max=6, accuracy=0.03, crit=0.05,
    ),
    _ladder(
        "shashka", "Шашка", "⚔", "шашкой",
        ASSASSIN, 2, 100, Stats(intuition=10),
        intuition=1, damage_min=2, damage_max=9, accuracy=0.05, crit=0.1,
    ),
    _ladder(
        "twohand_sabre", "Двуручная сабля", "⚔", "двуручной саблей",
        ASSASSIN, 2, 100, Stats(intuition=10),
        intuition=2, damage_min=5, damage_max=12, accuracy=0.05, crit=0.1,
        dodge=0.1,
    ),
    _ladder(
        "broadsword", "Палаш", "⚔", "палашом",
        ASSASSIN, 6, 200, Stats(intuition=20),
        intuition=2, damage_min=4, damage_max=14, accuracy=0.15, crit=0.3,
    ),
    _ladder(
        "falchion", "Фальшион", "⚔", "фальшионом",
        ASSASSIN, 4, 150, Stats(intuition=15),
        intuition=1, damage_min=4, damage_max=10, accuracy=0.1, crit=0.2,
    ),
    _ladder(
        "cutlass", "Абордажная сабля", "⚔", "абордажной саблей",
        ASSASSIN, 8, 350, Stats(intuition=25),
        intuition=2, damage_min=6, damage_max=19, accuracy=0.2, crit=0.4,
    ),
    # Имя и картинка — от владельца: на рисунке длинный китайский
    # двуручный меч (мяо дао). Код остался прежним, чтобы адрес
    # картинки считался от него, как у всех. Двуручная она потому, что
    # так нарисована: написанный урон и прибавка на половину выше своей
    # ступени, цена та же, а вторая рука занята
    _ladder(
        "scimitar", "Катана", "⚔", "катаной",
        ASSASSIN, 10, 550, Stats(intuition=30),
        intuition=4, damage_min=18, damage_max=33, accuracy=0.38, crit=0.75,
        anticrit=0.25,
        dodge=0.5,
    ),
    # ---------- дробящее: танку ----------
    _ladder(
        "fan_warrior_bat", "Бейсбольная бита", "🏏", "бейсбольной битой",
        TANK, 8, 350, Stats(endurance=25),
        strength=2, damage_min=11, damage_max=14, accuracy=0.1, anticrit=0.4,
        crit=0.1,
    ),
    # Тяжёлое дробящее зовётся кувалдой, лёгкое — молотом: это правило
    # имён владельца, и картинка его подтвердила — на ней двуручный
    # молот с длинным древком. Числа поэтому двуручные: на половину
    # выше ступени, требование — выносливость, как у прочих кувалд
    _ladder(
        "pipe_wrench", "Кувалда «Обсидиан»", "🔨", "кувалдой «Обсидиан»",
        TANK, 10, 550, Stats(endurance=30),
        strength=4, damage_min=24, damage_max=27, accuracy=0.25, anticrit=0.75,
        crit=0.5,
        dodge=0.5,
    ),
    # ---------- колющее: трикстеру ----------
    _ladder(
        "docker_hook", "Тактический штык-нож", "🔪", "тактическим штык-ножом",
        ROGUE, 10, 550, Stats(agility=30),
        agility=3, damage_min=9, damage_max=25, dodge=0.5, anticrit=0.25,
        accuracy=0.25,
    ),
)

# ---------- прилавок ювелира: кольца и ожерелья ----------
#
# Украшения продаются только здесь: ни в клубной лавке, ни у одёжника их
# не бывает — слоты под них у бойца есть с самого начала, а товара не
# было вовсе. Прилавок свой, как у «Северного Вала»: в витрину клуба он
# не входит и эталонного бойца за собой не тянет — круг классов считается
# по клубной лестнице, и украшения его не перекашивают.
#
# Товар двух видов, и это те самые две полки: ожерелья и кольца.
#
# Ожерелье идёт линиями наборов — по вещи на ступень на каждый класс, от
# третьего уровня до девятого, цена от 70 до 500 кредитов. Проценты на
# нём крупные, как у сетов, и держит их та же полоса `gear_share_cap`:
# 20% на третьем уровне, 80% на девятом. Броня есть на старших кулонах —
# и прикрывает она, как у щита, все зоны сразу.
#
# Кольца тоже идут линиями, но мельче: одна доля на вещь. Зато носить их
# можно сразу три, и в этом вся их цена: 20 кредитов за простое кольцо
# первого уровня, 200 — за кольцо девятого. Четыре простых кольца
# открывают игру (сила, проворство, интуиция, жизни), три сильных её
# закрывают. У «кольца защиты» есть и броня — тоже на все зоны, и в три
# клетки она складывается втрое. Так решил владелец; удар броня всё
# равно гасит не больше чем на `MAX_ARMOR_SHARE`, и бесконечным бой от
# трёх колец не становится.
#
# Числа у всех украшений — как присланы.
JEWEL_SHELF = "jewel"


def _jewel(
    kit: str,
    slot: Slot,
    title: str,
    fclass: str,
    level: int,
    price: int,
    requires: Stats,
    **gives: int | float,
) -> Item:
    """Украшение из линии набора: своя клетка, свой прилавок.

    Картинка лежит рядом с остальным набором, но под именем украшения, а
    не под кодом клетки: кольцо в линии одно, а клеток под него три, и
    `ring_right.png` в бакете никто не рисовал.
    """
    worn = "ring" if slot in RING_SLOTS else slot.value
    return Item(
        f"set_{kit}_{worn}",
        title,
        slot,
        image=art.set_piece(SET_LINES[fclass], kit, worn),
        level_required=level,
        requires=requires,
        price=price,
        for_classes=(fclass,),
        shelf=JEWEL_SHELF,
        kit=kit,
        **gives,
    )


def _plain_ring(
    code: str,
    kit: str,
    picture: str,
    title: str,
    level: int,
    price: int,
    requires: Stats,
    for_classes: tuple[str, ...],
    **gives: int | float,
) -> Item:
    """Кольцо вне линий: простое с первого уровня или сильное с девятого.

    Картинка приходит именем файла: партия назвала их по тому, что
    кольцо даёт (`strength.png`, `health.png`), и у «кольца баланса»
    название своё, а файл общий с партией.
    """
    return Item(
        code,
        title,
        Slot.RING_RIGHT,
        image=art.plain_ring(kit, picture),
        level_required=level,
        requires=requires,
        price=price,
        for_classes=for_classes,
        shelf=JEWEL_SHELF,
        **gives,
    )


JEWEL_PIECES: tuple[Item, ...] = (
    # ---------- кольца: простые, с первого уровня ----------
    _plain_ring(
        'ring_strength', 'starter', 'strength', 'Кольцо силы',
        1, 20, Stats(), (WARRIOR,), strength=1,
    ),
    _plain_ring(
        'ring_agility', 'starter', 'agility', 'Кольцо проворства',
        1, 20, Stats(), (ROGUE,), agility=1,
    ),
    _plain_ring(
        'ring_intuition', 'starter', 'intuition', 'Кольцо интуиции',
        1, 20, Stats(), (ASSASSIN,), intuition=1,
    ),
    _plain_ring(
        'ring_health', 'starter', 'health', 'Кольцо жизней',
        1, 20, Stats(), (TANK,), hp=10,
    ),
    # ---------- кольца: линии наборов, со второго уровня ----------
    _jewel(
        'avenger', Slot.RING_RIGHT, 'Кольцо мстителя',
        TANK, 2, 30, Stats(endurance=6),
        anticrit=0.05,
    ),
    _jewel(
        'plut', Slot.RING_RIGHT, 'Кольцо плута',
        ROGUE, 2, 30, Stats(agility=6),
        dodge=0.05,
    ),
    _jewel(
        'mercenary', Slot.RING_RIGHT, 'Кольцо наёмника',
        ASSASSIN, 2, 30, Stats(intuition=6),
        crit=0.05,
    ),
    _jewel(
        'sport', Slot.RING_RIGHT, 'Спортивное кольцо',
        WARRIOR, 2, 30, Stats(strength=6),
        hp=15,
    ),
    _jewel(
        'boxer', Slot.RING_RIGHT, 'Боксёрское кольцо',
        TANK, 4, 50, Stats(endurance=13),
        hp=10, anticrit=0.1,
    ),
    _jewel(
        'biker', Slot.RING_RIGHT, 'Байкерская печатка',
        WARRIOR, 4, 50, Stats(strength=13),
        crit=0.1,
    ),
    _jewel(
        'croupier', Slot.RING_RIGHT, 'Кольцо крупье',
        ROGUE, 4, 50, Stats(agility=13),
        dodge=0.1,
    ),
    _jewel(
        'strangler', Slot.RING_RIGHT, 'Кольцо душителя',
        ASSASSIN, 4, 50, Stats(intuition=13),
        crit=0.1,
    ),
    _jewel(
        'army', Slot.RING_RIGHT, 'Армейское кольцо',
        TANK, 6, 80, Stats(endurance=17),
        hp=20, anticrit=0.15,
    ),
    _jewel(
        'fighter', Slot.RING_RIGHT, 'Кольцо бойца',
        WARRIOR, 6, 80, Stats(strength=17),
        accuracy=0.05, dodge=0.05, crit=0.05, anticrit=0.05,
    ),
    _jewel(
        'lovkach', Slot.RING_RIGHT, 'Кольцо ловкача',
        ROGUE, 6, 80, Stats(agility=17),
        dodge=0.15,
    ),
    _jewel(
        'camouflage', Slot.RING_RIGHT, 'Камуфляжное кольцо',
        ASSASSIN, 6, 80, Stats(intuition=17),
        crit=0.15,
    ),
    _jewel(
        'bouncer', Slot.RING_RIGHT, 'Кольцо вышибалы',
        TANK, 8, 150, Stats(endurance=22),
        anticrit=0.25,
    ),
    _jewel(
        'hero', Slot.RING_RIGHT, 'Кольцо героя',
        WARRIOR, 8, 150, Stats(strength=22),
        dodge=0.15, crit=0.15,
    ),
    _jewel(
        'cardsharp', Slot.RING_RIGHT, 'Кольцо шулера',
        ROGUE, 8, 150, Stats(agility=22),
        dodge=0.25,
    ),
    _jewel(
        'killer', Slot.RING_RIGHT, 'Кольцо убийцы',
        ASSASSIN, 8, 150, Stats(intuition=22),
        crit=0.25,
    ),
    # ---------- кольца: сильные, с девятого уровня ----------
    _plain_ring(
        'ring_balance', 'advanced', 'intuition', 'Кольцо баланса',
        9, 200, Stats(strength=20, endurance=20), (WARRIOR, TANK),
        strength=2, agility=2, intuition=2, hp=25,
    ),
    _plain_ring(
        'ring_guard', 'advanced', 'health', 'Кольцо защиты',
        9, 200, Stats(strength=20, endurance=20), (WARRIOR, TANK),
        hp=25, armor_min=5, armor_max=10,
    ),
    _plain_ring(
        'ring_luck', 'advanced', 'agility', 'Кольцо удачи',
        9, 200, Stats(intuition=20, agility=20), (ASSASSIN, ROGUE),
        dodge=0.3, crit=0.3,
    ),
    # ---------- ожерелья: линии наборов, с третьего уровня ----------
    _jewel(
        'avenger', Slot.NECKLACE, 'Ожерелье мстителя',
        TANK, 3, 70, Stats(endurance=12),
        hp=15, anticrit=0.1,
    ),
    _jewel(
        'plut', Slot.NECKLACE, 'Ожерелье плута',
        ROGUE, 3, 70, Stats(agility=12),
        agility=1, accuracy=0.05, dodge=0.05,
    ),
    _jewel(
        'mercenary', Slot.NECKLACE, 'Ожерелье наёмника',
        ASSASSIN, 3, 70, Stats(intuition=12),
        intuition=1, crit=0.05, anticrit=0.05,
    ),
    _jewel(
        'sport', Slot.NECKLACE, 'Спортивное ожерелье',
        WARRIOR, 3, 70, Stats(strength=12),
        accuracy=0.05, dodge=0.05, crit=0.05, anticrit=0.05,
    ),
    _jewel(
        'boxer', Slot.NECKLACE, 'Боксёрский кулон',
        TANK, 5, 100, Stats(endurance=15),
        strength=1, hp=15, anticrit=0.15,
    ),
    _jewel(
        'croupier', Slot.NECKLACE, 'Ожерелье крупье',
        ROGUE, 5, 100, Stats(agility=15),
        agility=1, hp=10, dodge=0.15,
    ),
    _jewel(
        'biker', Slot.NECKLACE, 'Байкерский кулон',
        WARRIOR, 5, 100, Stats(strength=15),
        strength=1, hp=15, dodge=0.05, crit=0.05, anticrit=0.05,
    ),
    _jewel(
        'strangler', Slot.NECKLACE, 'Ожерелье душителя',
        ASSASSIN, 5, 100, Stats(intuition=15),
        intuition=1, hp=10, crit=0.15,
    ),
    _jewel(
        'army', Slot.NECKLACE, 'Армейский кулон',
        TANK, 7, 200, Stats(endurance=20),
        strength=2, hp=30, anticrit=0.2,
    ),
    _jewel(
        'lovkach', Slot.NECKLACE, 'Ожерелье ловкача',
        ROGUE, 7, 200, Stats(agility=20),
        agility=2, hp=20, dodge=0.2,
    ),
    _jewel(
        'camouflage', Slot.NECKLACE, 'Камуфляжный кулон',
        ASSASSIN, 7, 200, Stats(intuition=20),
        intuition=2, hp=20, crit=0.2,
    ),
    _jewel(
        'fighter', Slot.NECKLACE, 'Кулон бойца',
        WARRIOR, 7, 200, Stats(strength=20),
        strength=2, hp=25, dodge=0.1, crit=0.1, anticrit=0.1,
    ),
    _jewel(
        'bouncer', Slot.NECKLACE, 'Кулон вышибалы',
        TANK, 9, 500, Stats(endurance=25),
        strength=4, hp=30, armor_min=11, armor_max=13, accuracy=0.25, anticrit=0.4,
    ),
    _jewel(
        'hero', Slot.NECKLACE, 'Кулон героя',
        WARRIOR, 9, 500, Stats(strength=25, endurance=20),
        strength=2, agility=1, intuition=1, hp=25, armor_min=10, armor_max=12, accuracy=0.2, dodge=0.2, crit=0.2, anticrit=0.2,
    ),
    _jewel(
        'cardsharp', Slot.NECKLACE, 'Ожерелье шулера',
        ROGUE, 9, 500, Stats(agility=25),
        agility=4, hp=10, armor_min=9, armor_max=11, accuracy=0.25, dodge=0.4,
    ),
    _jewel(
        'killer', Slot.NECKLACE, 'Кулон убийцы',
        ASSASSIN, 9, 500, Stats(intuition=25),
        intuition=4, hp=10, armor_min=9, armor_max=11, crit=0.4, anticrit=0.25,
    ),
)


# Что пак обошёл: одежда прежней лавки. На витрине её больше нет, в
# каталоге она осталась — купленное не отбирают. Оружие, щиты и майка
# сюда не входят: оружия в паке нет вовсе, щиты он не трогает, а майку
# пак переписал на месте.
RETIRED_GEAR = frozenset(
    {
        # голова
        "bandana", "moto_helmet", "visor_cap",
        # футболки
        "club_tee", "skull_tee", "rashguard", "kevlar_tee",
        # пояса
        "wide_belt", "throwing_belt", "buckle_belt", "sheath_belt",
        "cardsharp_belt", "power_belt", "knuckle_belt",
        # перчатки
        "wraps", "leather_bracers", "dealer_bracers", "battered_gloves",
        "fingerless_gloves", "card_gloves",
        # куртки
        "leather_jacket", "shadow_coat", "biker_jacket", "denim_vest",
        "cardsharp_jacket", "pit_fighter_jacket", "bouncer_armor_jacket",
        # штаны
        "canvas_pants", "sheath_pants", "padded_pants", "track_pants",
        "stash_pants", "bouncer_pants", "assault_fighter_pants",
        # обувь
        "sneakers", "army_boots", "runners",
    }
)


# Снятое с прилавка помечается здесь, одним проходом: иначе про `retired=True`
# пришлось бы помнить у каждой из тридцати семи вещей, а список выше — и так
# полный ответ на вопрос «чего в лавке больше нет».
# ---------- форма начальника полиции ----------
#
# Служебный комплект: его не покупают и не выигрывают — его выдают со
# склада в кабинете начальника, и оно же его забирает, когда боец с
# должности уходит. Отсюда `duty`: вещь принадлежит креслу, а не бойцу.
#
# **Уровня на ней нет.** Начальником становятся по диплому и стажу, а
# не по уровню, и требовать сверх должности ещё и двадцать очков силы
# значило бы выдать форму, которую некому носить. По той же причине
# пусты `requires` и `for_classes`: кресло одно на город, и кто в нём
# сидит — танк или ассасин, — его дело.
#
# **Числа — фанатский «воин» плюс восемнадцать процентов.** Эталон взят
# не с потолка: это лучшее, что в городе покупают за деньги на десятом
# уровне, и форма обязана быть заметно сильнее — иначе должность ничего
# не даёт, — но не вдвое: иначе кроме неё ничего и не нужно. Щит считан
# от фанатского щита «босса»: в линии воина щита нет.
#
# **Комплект у формы считается, как у любого набора.** Вещей в нём
# тринадцать — ровно столько, сколько на бойца надевается, включая все
# три кольца, — и собранная форма поднимает дубинку по общей лестнице:
# четыре вещи, семь, девять и полный комплект. Это и есть награда за
# должность целиком, а не за одну снятую с полки вещь.
CHIEF_JOB = "police_chief"
CHIEF_KIT_CODE = "chief"


def _chief(
    code: str,
    title: str,
    slot: Slot,
    icon: str,
    file: str,
    **gives,
) -> Item:
    """Вещь из формы начальника: картинка и служебность — от должности."""
    kind = gives.pop("kind", ItemKind.GEAR)
    instrumental = str(gives.pop("instrumental", ""))
    return Item(
        code,
        title,
        slot,
        icon,
        image=art.set_piece("police", "chief", file),
        kind=kind,
        instrumental=instrumental,
        duty=CHIEF_JOB,
        kit=CHIEF_KIT_CODE,
        reward=True,
        **gives,
    )


CHIEF_KIT: tuple[Item, ...] = (
    _chief(
        "chief_helmet", "Каска начальника", Slot.HEAD, "🪖", "helmet",
        strength=4, agility=2, intuition=2, hp=65,
        armor_min=15, armor_max=18,
        accuracy=0.41, dodge=0.35, crit=0.35, anticrit=0.35,
    ),
    _chief(
        "chief_baton", "Длинная дубинка с рукоятью", Slot.WEAPON, "🏏", "weapon",
        kind=ItemKind.WEAPON, instrumental="дубинкой",
        # Форма держит зазор в пятую часть над лучшим, что продаётся за
        # деньги. Эталон тут — не фанатская бита воина (владелец увёл её
        # на восьмую ступень), а фанатская бита десятой: 19–25
        strength=5, damage_min=22, damage_max=32,
        accuracy=0.6, anticrit=0.55,
    ),
    _chief(
        "chief_shield", "Массивный щит VCPD", Slot.OFFHAND, "🛡", "shield",
        kind=ItemKind.SHIELD,
        strength=6, hp=94, armor_min=17, armor_max=21, anticrit=0.71,
    ),
    _chief(
        "chief_tshirt", "Форменная футболка", Slot.SHIRT, "🎽", "tshirt",
        strength=6, agility=4, intuition=4, hp=35, counter=0.04,
    ),
    _chief(
        "chief_jacket", "Китель с бронежилетом", Slot.JACKET, "🧥", "jacket",
        strength=6, agility=4, intuition=4, hp=88,
        armor_min=17, armor_max=19,
        accuracy=0.41, dodge=0.35, crit=0.35, anticrit=0.35,
    ),
    _chief(
        "chief_belt", "Служебный пояс", Slot.BELT, "🥋", "belt",
        strength=4, agility=2, intuition=2, hp=35,
        armor_min=14, armor_max=17,
        accuracy=0.35, dodge=0.3, crit=0.3, anticrit=0.18,
    ),
    _chief(
        "chief_gloves", "Белые перчатки", Slot.GLOVES, "🧤", "gloves",
        strength=4, agility=4, intuition=4, hp=24,
        accuracy=0.3, dodge=0.3, crit=0.3, anticrit=0.06,
    ),
    _chief(
        "chief_pants", "Парадные штаны", Slot.PANTS, "👖", "pants",
        strength=5, agility=2, intuition=2, hp=47,
        armor_min=14, armor_max=17,
        accuracy=0.35, dodge=0.3, crit=0.3, anticrit=0.18,
    ),
    _chief(
        "chief_boots", "Укреплённые берцы", Slot.BOOTS, "🥾", "boots",
        strength=4, agility=2, intuition=2, hp=41,
        armor_min=15, armor_max=18,
        accuracy=0.41, dodge=0.35, crit=0.35, anticrit=0.35, counter=0.05,
    ),
    _chief(
        "chief_necklace", "Жетон на цепи", Slot.NECKLACE, "📿", "necklace",
        strength=2, agility=1, intuition=1, hp=30,
        armor_min=12, armor_max=14,
        accuracy=0.24, dodge=0.24, crit=0.24, anticrit=0.24,
    ),
    # Колец три, как и клеток под них: комплект собирается целиком, а
    # не «почти целиком». Числа у всех трёх одни — это одно и то же
    # кольцо, надетое на три пальца
    _chief(
        "chief_ring", "Кольцо правосудия", Slot.RING_RIGHT, "💍", "ring",
        strength=3, agility=2, intuition=2, hp=30,
    ),
    _chief(
        "chief_ring_middle", "Кольцо правосудия", Slot.RING_MIDDLE, "💍", "ring",
        strength=3, agility=2, intuition=2, hp=30,
    ),
    _chief(
        "chief_ring_left", "Кольцо правосудия", Slot.RING_LEFT, "💍", "ring",
        strength=3, agility=2, intuition=2, hp=30,
    ),
)



# ---------- форма охраны военной базы ----------
#
# Двенадцатый уровень, одиннадцать вещей, и носит их только охрана: в
# город этот набор не попадает ни за кредиты, ни призом. Это форма
# противника, и нужна она ровно для того, чтобы солдат на полигоне был
# одет по своему уровню, а не добирал пустые слоты с клубного прилавка.
#
# Числа между комплектом Босса Казино (десятая ступень) и формой
# начальника полиции: на ступень выше прилавка и заметно ниже служебной
# формы, которую выдают за должность. Полоса долей у вещи своя
# (`gear_share_cap`) и упирается в 0.8 — сумма долей каждой вещи ниже.
MILITARY_LEVEL = 12


def _army(
    code: str,
    title: str,
    slot: Slot,
    icon: str,
    file: str,
    **gives,
) -> Item:
    """Вещь из формы охраны: картинка по слоту, уровень и награда — общие."""
    kind = gives.pop("kind", ItemKind.GEAR)
    instrumental = str(gives.pop("instrumental", ""))
    # Картинка обычно считается по слоту из папки формы. Пистолет лежит
    # в своей папке и в другом формате, поэтому адрес можно передать
    # готовым — правило от этого не ломается, а исключение видно
    image = str(gives.pop("image", "")) or art.army_piece(file)
    return Item(
        code,
        title,
        slot,
        icon,
        image=image,
        kind=kind,
        instrumental=instrumental,
        level_required=MILITARY_LEVEL,
        # Набором форма не считается: набор даёт прибавку за число вещей
        # (`bot.game.sets`), а здесь числа и так выставлены под охрану —
        # прибавка сверху сделала бы солдата сильнее, чем задумано
        # Не товар и не приз: форму не продают и не выдают. Она есть
        # только на охране, а в каталоге лежит ради картинки и чисел
        reward=True,
        **gives,
    )


# Числа формы меряются не на глаз, а против лидера банды фанатов: солдат
# обязан стоять на десять-пятнадцать процентов выше него по сводной мощи
# (`scripts/foe_power.py`, `test_the_guard_stands_above_the_gang_leader`).
# Сперва было наоборот: форма двенадцатой ступени держала хуже фанатской
# десятой — 612 здоровья против 848 и броня 42 против 71, — и десять
# солдат выходили слабее пятерых гопников с лидером. Правилось это
# запасом здоровья и бронёй; клинок остался прежним, он и так на уровне
# дубинки начальника полиции.
# ---------- комплект VCPD: форма городского патруля ----------
#
# Четверо городских ходят по городу парами и задерживают по ордеру
# (`bot.game.patrol`). Это их форма: не товар и не приз, купить её
# негде и выдать некому — в каталоге она лежит ради картинок и чисел,
# как армейская форма охраны базы.
#
# **Ступень одиннадцатая: на одну выше прилавка.** Лучшее, что лежит в
# лавке клуба, — девятого уровня (линия вышибалы), и форма обязана
# стоять выше неё: патруль приходит к разыскиваемому на пять уровней
# старше, и вещи должны этому соответствовать. Но ниже армейской
# двенадцатой и ниже формы начальника: солдат на базе и начальник
# участка остаются сильнее городового, иначе должность и рейд ничего
# не стоили бы.
#
# **Числа постоянные.** Набором форма не считается: набор даёт прибавку
# за число вещей (`bot.game.sets`), а здесь числа выставлены под
# задержание — прибавка сверху сделала бы патруль сильнее задуманного.
VCPD_LEVEL = 11


def _vcpd(
    code: str,
    title: str,
    slot: Slot,
    icon: str,
    level: int = VCPD_LEVEL,
    **gives,
) -> Item:
    """Вещь формы VCPD: картинка — по коду, числа — постоянные.

    Уровень у формы один на всю линию, но не у всего: электрошокер
    владелец опустил в начало игры, и уровень у него свой.
    """
    kind = gives.pop("kind", ItemKind.GEAR)
    instrumental = str(gives.pop("instrumental", ""))
    return Item(
        code,
        title,
        slot,
        icon,
        kind=kind,
        instrumental=instrumental,
        level_required=level,
        reward=True,
        **gives,
    )


# Должности, которым участок выдаёт оружие. Служебное оружие устроено
# как форма начальника: оно числится за креслом, а не за бойцом, —
# поэтому у него стоит `duty`, а не цена. Патрульный берёт шокер,
# офицер — дубинку: те же руки, что у городовых на улице, и по тем же
# правилам. Ушёл со службы — оружие вернулось на склад участка.
PATROL_JOB = "police_patrol"
OFFICER_JOB = "police_officer"

VCPD_KIT: tuple[Item, ...] = (
    _vcpd(
        "vcpd_peaked_cap", "Фуражка VCPD", Slot.HEAD, "🧢",
        strength=3, agility=1, intuition=2, hp=62,
        armor_min=12, armor_max=15, anticrit=0.2,
    ),
    # Дубинка сержанта: ровный удар и точность. Против дубинки
    # начальника (22–37) она заметно скромнее — у начальника должность,
    # а у сержанта смена
    _vcpd(
        "vcpd_baton", "Полицейская дубинка", Slot.WEAPON, "🏏",
        kind=ItemKind.WEAPON, instrumental="дубинкой",
        strength=5, damage_min=23, damage_max=28,
        anticrit=0.4,
        crit=0.3,
        level=1,
        duty=OFFICER_JOB,
        for_classes=(WARRIOR, ROGUE, ASSASSIN, TANK),
    ),
    # Электрошокер патрульного: урона меньше, попаданий больше. Он не
    # калечит, а валит — этим патрульный и берёт
    _vcpd(
        "vcpd_stun_device", "Электрошокер", Slot.WEAPON, "⚡",
        kind=ItemKind.WEAPON, instrumental="шокером",
        strength=4, damage_min=19, damage_max=25,
        accuracy=0.45, crit=0.25,
        level=1,
        duty=PATROL_JOB,
        for_classes=(WARRIOR, ROGUE, ASSASSIN, TANK),
    ),
    _vcpd(
        "vcpd_tunic", "Полицейский китель", Slot.JACKET, "🧥",
        strength=4, agility=2, intuition=2, hp=92,
        armor_min=15, armor_max=18, dodge=0.2,
    ),
    _vcpd(
        "vcpd_holster_belt", "Пояс с кобурой", Slot.BELT, "🥋",
        strength=3, agility=1, intuition=1, hp=34,
        armor_min=12, armor_max=14, accuracy=0.25,
    ),
    _vcpd(
        "vcpd_cuff_belt", "Пояс с наручниками", Slot.BELT, "🥋",
        strength=2, agility=2, intuition=1, hp=34,
        armor_min=12, armor_max=14, counter=0.05,
    ),
    _vcpd(
        "vcpd_gloves", "Полицейские перчатки", Slot.GLOVES, "🧤",
        strength=4, agility=2, intuition=1, hp=26, accuracy=0.2,
    ),
    # Щит патрульного: его дело — стоять, пока сержант работает
    _vcpd(
        "vcpd_riot_shield", "Полицейский щит", Slot.OFFHAND, "🛡",
        kind=ItemKind.SHIELD,
        strength=4, hp=90, armor_min=16, armor_max=19, anticrit=0.45,
    ),
    _vcpd(
        "vcpd_uniform_trousers", "Форменные штаны", Slot.PANTS, "👖",
        strength=2, agility=2, intuition=2, hp=48,
        armor_min=12, armor_max=15,
    ),
    _vcpd(
        "vcpd_duty_boots", "Полицейские ботинки", Slot.BOOTS, "🥾",
        strength=4, agility=1, intuition=1, hp=38,
        armor_min=13, armor_max=16, dodge=0.15,
    ),
)


MILITARY_KIT: tuple[Item, ...] = (
    _army(
        "military_helmet", "Шлем с визором", Slot.HEAD, "🪖", "helmet",
        strength=3, hp=90, armor_min=15, armor_max=19, anticrit=0.25,
    ),
    # Клинок охраны держит уровень дубинки начальника полиции, а не
    # фанатской биты: караул на секретном складе вооружён не хуже, чем
    # кабинет в участке. По урону это тридцать два средним против
    # двадцати девяти у начальника и двадцати пяти у банды, и вторая доля
    # у него та же — антикрит: удар сверху гасит чужой крит
    _army(
        "military_sword", "Армейский клинок", Slot.WEAPON, "⚔️", "weapon",
        kind=ItemKind.WEAPON, instrumental="армейским клинком",
        strength=5, damage_min=26, damage_max=38,
        crit=0.6,
        anticrit=0.6,
        requires=Stats(intuition=40),
        for_classes=(ASSASSIN,),
    ),
    # Табельный пистолет: то, с чего караул начинает бой. Восемь
    # патронов в магазине, и дальше солдат берётся за клинок — он у
    # него на поясе, а не вместо пистолета.
    #
    # Урон выстрела — 150–200, и это не «оружие на пять ступеней выше»,
    # а другая арифметика: пулю не разгоняет ни сила бойца, ни класс,
    # поэтому у солдата она весит столько, сколько написано, и ничего
    # сверху. Клинок рядом с ним даёт 26–38 прибавки к удару от силы —
    # вместе с телом это около девяноста, то есть выстрел бьёт вдвое.
    #
    # Крит пробивает защиту насквозь (`crit_pierce`): броня и
    # выносливость держат удар, а не пулю в упор. Отсюда и смертельность
    # — при 26% крита у караула это примерно два попадания на магазин.
    #
    # Сила та же, что у клинка: иначе запас здоровья солдата менялся бы
    # в тот момент, когда он перекладывает оружие из руки в руку.
    # Точность на потолке своей ступени (0.64), антикрита нет совсем:
    # пистолет не «гасит чужой крит» — он стреляет.
    _army(
        "soldier_pistol", "Табельный пистолет", Slot.WEAPON, "🔫", "pistol",
        image=art.soldier_piece("pistol"),
        kind=ItemKind.FIREARM, instrumental="табельным пистолетом",
        strength=5, damage_min=150, damage_max=200,
        # Точность — ровно на главной доле кибернетической полки (60%),
        # и ни пунктом выше: караул стоит на верхней ступени лестницы, а
        # не над ней. Стол ступеней выше десятой долей не держит —
        # призовой зоне числа назначает владелец
        accuracy=0.6, crit_pierce=1.0,
        shots=8, spent_into="military_sword",
    ),
    _army(
        "military_shield", "Штурмовой щит", Slot.OFFHAND, "🛡", "shield",
        kind=ItemKind.SHIELD,
        strength=4, hp=66, armor_min=18, armor_max=22, anticrit=0.3,
    ),
    _army(
        "military_tshirt", "Футболка под броню", Slot.SHIRT, "🎽", "tshirt",
        strength=4, agility=2, hp=54, counter=0.04,
    ),
    _army(
        "military_armor", "Бронежилет", Slot.JACKET, "🧥", "armor",
        strength=4, hp=106, armor_min=20, armor_max=25, anticrit=0.2,
    ),
    _army(
        "military_belt", "Разгрузочный пояс", Slot.BELT, "🥋", "belt",
        strength=3, hp=58, armor_min=14, armor_max=18, accuracy=0.2,
    ),
    _army(
        "military_gloves", "Тактические перчатки", Slot.GLOVES, "🧤", "gloves",
        strength=3, agility=2, hp=40, accuracy=0.25, crit=0.15,
    ),
    _army(
        "military_pants", "Штаны с наколенниками", Slot.PANTS, "👖", "pants",
        strength=3, hp=62, armor_min=15, armor_max=19, dodge=0.1,
    ),
    _army(
        "military_boots", "Берцы", Slot.BOOTS, "🥾", "boots",
        agility=3, hp=48, armor_min=13, armor_max=16, dodge=0.15,
    ),
    _army(
        "military_necklace", "Жетон на цепочке", Slot.NECKLACE, "📿",
        "necklace",
        intuition=3, hp=44, armor_min=11, armor_max=14, anticrit=0.15,
    ),
    # Колец три, как и клеток под них: форма собирается целиком, а не
    # «почти целиком», иначе два пальца охране добрал бы клубный
    # прилавок. Числа у всех трёх одни — это одно и то же кольцо
    _army(
        "military_ring", "Кольцо части", Slot.RING_RIGHT, "💍", "ring",
        strength=4, hp=44, armor_min=6, armor_max=9, accuracy=0.15,
    ),
    _army(
        "military_ring_middle", "Кольцо части", Slot.RING_MIDDLE, "💍", "ring",
        strength=4, hp=44, armor_min=6, armor_max=9, accuracy=0.15,
    ),
    _army(
        "military_ring_left", "Кольцо части", Slot.RING_LEFT, "💍", "ring",
        strength=4, hp=44, armor_min=6, armor_max=9, accuracy=0.15,
    ),
)

# ---------- кибернетическое оружие ----------
#
# Приз рейда на военную базу и единственный способ его получить: ни в
# лавке, ни у мага, ни за звёзды. Шестнадцать клинков, по четыре на
# класс, и падает из них любой — какой выпал, тот и твой.
#
# **Оружие кросс-классовое, и это не оговорка.** Обычное оружие
# двенадцатого уровня требовало бы главной характеристики своего класса —
# тридцати интуиции на кинжал, тридцати силы на топор, — и воин с
# трофейным кинжалом ассасина остался бы с ним в рюкзаке. Кибернетика
# цепляется к телу, а не к ремеслу: она спрашивает выносливость, и её к
# двенадцатому уровню хватает у всех четырёх классов. Поэтому трофей
# носят все, а бьёт он у каждого по-своему — это считает сам бой
# (`weapon_in_hands`).
#
# Доля у полки своя и назначена владельцем: шесть десятых у главной —
# стол ступеней выше десятой долей не держит. Двум трофеям сделано
# исключение: энергетической кувалде отдан антикрит 100%, а
# энергетическому мечу оставлено 30% на все четыре доли. Пары при этом
# сходятся внутри полки — уворот трикстера отвечает точности воина, крит
# ассасина отвечает антикриту танка, — и круг классов на трофее не
# переворачивается.
CYBER_SHELF = "cyber"
CYBER_LEVEL = MILITARY_LEVEL

# Выносливость, которой кибернетика цепляется к телу. Двадцать пять —
# столько есть у любого класса к двенадцатому уровню, и ни одному из них
# трофей не закрыт
CYBER_ENDURANCE = 25


def _cyber(
    code: str,
    title: str,
    instrumental: str,
    icon: str,
    level: int = CYBER_LEVEL,
    requires: Stats | None = None,
    **gives,
) -> Item:
    """Кибернетический клинок: картинка по коду, полка общая.

    Уровень у трофеев тоже общий, но не у всех: два клинка владелец
    опустил ниже двенадцатого, и уровень у них свой.
    """
    return Item(
        code,
        title,
        Slot.WEAPON,
        icon,
        image=art.energy_weapon(code),
        kind=ItemKind.WEAPON,
        instrumental=instrumental,
        level_required=level,
        # Требование у трофея своё, когда владелец его назначил: сперва
        # все просили выносливости, а теперь каждый просит ту
        # характеристику, которой живёт его класс
        requires=requires or Stats(endurance=CYBER_ENDURANCE),
        # Полка нужна призу: с неё его и берёт бросок рейда. На витрину
        # клуба она не попадает — там полка безымянная
        shelf=CYBER_SHELF,
        reward=True,
        **gives,
    )


CYBER_WEAPONS: tuple[Item, ...] = (
    # Воин: широкий урон и точность — его доля в круге
    _cyber(
        "warrior_energy_sword", "Энергетический меч", "энергетическим мечом",
        "⚔️", strength=5, damage_min=24, damage_max=38, accuracy=0.3,
        anticrit=0.3,
        crit=0.3,
        dodge=0.3,
        requires=Stats(intuition=40),
        for_classes=(ASSASSIN,),
    ),
    _cyber(
        "warrior_energy_axe", "Энергетический топор",
        "энергетическим топором",
        "🪓", strength=5, damage_min=26, damage_max=36,
        dodge=0.6,
        crit=0.6,
        requires=Stats(strength=40),
        for_classes=(WARRIOR,),
    ),
    _cyber(
        "warrior_energy_mace", "Энергетическая булава",
        "энергетической булавой",
        "🔨", strength=6, damage_min=28, damage_max=34, accuracy=0.6,
        retired=True,
    ),
    _cyber(
        "warrior_energy_sabre", "Энергетическая сабля",
        "энергетической саблей",
        "🗡", strength=5, damage_min=22, damage_max=40, accuracy=0.6,
        crit=0.6,
        requires=Stats(intuition=40),
        for_classes=(ASSASSIN,),
    ),
    # Танк: узкий урон и антикрит — он гасит чужой крит
    _cyber(
        "tank_energy_hammer", "Энергетический молот",
        "энергетическим молотом",
        "🔨", strength=6, damage_min=29, damage_max=33, anticrit=0.6,
        crit=0.6,
        requires=Stats(endurance=40),
        for_classes=(TANK,),
    ),
    _cyber(
        "tank_energy_cleaver", "Энергетический тесак",
        "энергетическим тесаком",
        "🪒", strength=5, damage_min=27, damage_max=35,
        accuracy=0.6,
        dodge=0.6,
        requires=Stats(strength=40),
        for_classes=(WARRIOR,),
    ),
    _cyber(
        "tank_energy_greataxe", "Энергетическая секира",
        "энергетической секирой",
        "🪓", strength=6, damage_min=28, damage_max=34, anticrit=0.6,
        accuracy=0.6,
        crit=0.6,
        dodge=0.6,
        requires=Stats(strength=40),
        for_classes=(WARRIOR,),
    ),
    _cyber(
        "tank_energy_maul", "Энергетическая кувалда",
        "энергетической кувалдой",
        "🔨", strength=6, damage_min=30, damage_max=32, anticrit=1.0,
        accuracy=0.2,
        crit=0.6,
        dodge=0.6,
        requires=Stats(endurance=40),
        for_classes=(TANK,),
    ),
    # Трикстер: уворот — его доля, а урон средний
    _cyber(
        "trickster_energy_baton", "Энергетическая тонфа",
        "энергетической тонфой",
        "🏏", agility=5, damage_min=23, damage_max=37, dodge=0.6,
        retired=True,
    ),
    _cyber(
        "trickster_energy_hookblade", "Энергетический крюковый клинок",
        "крюковым клинком",
        "🪝", agility=5, damage_min=24, damage_max=36, dodge=0.6,
        retired=True,
    ),
    _cyber(
        "trickster_energy_staff", "Энергетический посох",
        "энергетическим посохом",
        "🥢", agility=6, damage_min=26, damage_max=34, dodge=0.6,
        anticrit=0.6,
        requires=Stats(endurance=40),
        for_classes=(TANK,),
    ),
    _cyber(
        "trickster_energy_sickle", "Энергетический серп",
        "энергетическим серпом",
        "🌙", agility=5, damage_min=22, damage_max=38, dodge=0.6,
        retired=True,
    ),
    # Ассасин: низкий порог и высокий потолок, и крит — его доля
    _cyber(
        "assassin_energy_dagger", "Энергетический кинжал",
        "энергетическим кинжалом",
        "🗡", intuition=5, damage_min=14, damage_max=46,
        accuracy=0.6,
        dodge=0.6,
        requires=Stats(agility=40),
        for_classes=(ROGUE,),
    ),
    _cyber(
        "assassin_energy_karambit", "Энергетический керамбит",
        "энергетическим керамбитом",
        "🪒", intuition=5, damage_min=16, damage_max=44, crit=0.6,
        dodge=0.6,
        requires=Stats(agility=40),
        for_classes=(ROGUE,),
    ),
    _cyber(
        "assassin_energy_wakizashi", "Энергетический вакидзаси",
        "энергетическим вакидзаси",
        "🔪", intuition=6, damage_min=18, damage_max=42, accuracy=0.6,
        dodge=0.6,
        requires=Stats(intuition=40),
        for_classes=(ASSASSIN,),
    ),
    _cyber(
        "assassin_energy_push_dagger", "Энергетический тычковый нож",
        "тычковым ножом",
        "🔪", intuition=5, damage_min=12, damage_max=48, crit=0.6,
        retired=True,
    ),
)


def _armed(item: Item) -> Item:
    """Дописать вещи её вид оружия и хват.

    Разметка лежит таблицей в `bot.content.arming`, а не полем у каждой
    вещи: размечать пришлось весь каталог разом, и таблицу видно
    целиком — в ней сразу заметно, чего в линейке не хватает. Вещи, у
    которой рук нет вовсе, разметка не нужна: одежда, щиты и огнестрел
    обходятся без вида оружия.
    """
    if not item.is_weapon:
        return item
    return replace(item, family=family_of(item.code), hand=hand_of(item.code))


ITEMS: tuple[Item, ...] = tuple(
    _armed(replace(item, retired=True) if item.code in RETIRED_GEAR else item)
    for item in (
    # ---------- витрина клуба ----------
    #
    # **Разделы ниже размечены по одежде, а не по оружию.** Уровни одежды
    # не менялись: раздел «5 уровень» — это куртки, штаны и пояса пятого.
    # Оружие же владелец переложил по всей игре 29–30 ноября, и теперь
    # оно стоит не в том разделе, где лежит в файле: «Стилет» первой
    # ступени сидит в разделе шестого уровня, «Деревянная бита» второй —
    # в разделе четвёртого. Уровень вещи — только в её `level_required`,
    # а числа ступени — в `bot/content/ladder.py`; раздел ничего о них не
    # говорит. Переставлять семьдесят вещей по файлу незачем: порядок в
    # нём не читают, читают лестницу и сверочный лист оружейной.
    #
    # ---------- с чего начинают: одежда 1–3 уровня ----------
    Item(
        "wraps",
        "Бинты",
        Slot.GLOVES,
        "🩹",
        strength=1,
        image=f"{ITEM_ART}/Hand_wraps_game_inventory_icon_202608281513.jpeg",
        accuracy=0.02,
        counter=0.03,
        requires=Stats(strength=4),
        price=40,
        for_classes=(WARRIOR, TANK),
    ),
    Item(
        "bandana",
        "Бандана",
        Slot.HEAD,
        "🧢",
        intuition=1,
        image=f"{ITEM_ART}/bandana.jpeg_202608281514.jpeg",
        armor_min=0,
        armor_max=1,
        anticrit=0.02,
        requires=Stats(intuition=4),
        price=45,
        for_classes=(ASSASSIN,),
    ),
    Item(
        "canvas_pants",
        "Брезентовые штаны",
        Slot.PANTS,
        "👖",
        hp=6,
        image=f"{ITEM_ART}/Folded_work_trousers_game_icon_202608281512.jpeg",
        armor_min=0,
        armor_max=1,
        level_required=2,
        requires=Stats(endurance=5),
        price=45,
        for_classes=(TANK,),
    ),
    Item(
        "wide_belt",
        "Широкий пояс",
        Slot.BELT,
        "🥋",
        hp=6,
        image=f"{ITEM_ART}/Leather_belt_game_icon_202608281513.jpeg",
        armor_min=0,
        armor_max=1,
        level_required=2,
        requires=Stats(endurance=5),
        price=50,
        for_classes=(TANK, WARRIOR),
    ),
    Item(
        "sneakers",
        "Кеды",
        Slot.BOOTS,
        "👟",
        agility=1,
        armor_min=0,
        armor_max=1,
        dodge=0.05,
        level_required=2,
        requires=Stats(agility=5),
        price=45,
        for_classes=(ROGUE,),
    ),
    Item(
        "knuckles",
        "Кастет",
        Slot.WEAPON,
        "🔩",
        kind=ItemKind.WEAPON,
        image=f"{WEAPON_ART}/Brass_knuckle_game_inventory_icon_202608280127.jpeg",
        instrumental="кастетом",
        agility=1,
        damage_min=2,
        damage_max=5,
        # Колющее — вид трикстера, и доли у него трикстерские: уворот
        # на потолке своей ступени, антикрит ответом на крит ассасина.
        # Точности и крита на кастете нет вовсе: ими живут воин с
        # ассасином
        dodge=0.05,
        anticrit=0.05,
        level_required=1,
        requires=Stats(agility=6),
        price=80,
        for_classes=(ROGUE,),
    ),
    Item(
        "leather_jacket",
        "Косуха",
        Slot.JACKET,
        "🧥",
        hp=11,
        image=f"{ITEM_ART}/Battered_leather_biker_jacket_icon_202608281513.jpeg",
        armor_min=1,
        armor_max=3,
        level_required=3,
        requires=Stats(endurance=6),
        price=90,
        for_classes=(TANK, WARRIOR),
    ),
    # Футболки — базовый слой под верхней одеждой. Броня у них меньше, чем
    # у куртки того же уровня: они прикрывают те же корпус и живот, и их
    # брони складываются. Первые две без требований намеренно — слот новый,
    # и на первых уровнях в него должно быть что надеть.
    # Единственная вещь прежней лавки, которую пак не обошёл, а переписал:
    # футболка «всем» в нём одна, и это она. Цена и запас — из пака,
    # картинка и код прежние, поэтому у тех, кто уже носит майку, она просто
    # стала лучше
    Item(
        "wife_beater",
        "Майка-алкоголичка",
        Slot.SHIRT,
        "🎽",
        hp=30,
        image=art.shirt("wife_beater"),
        price=50,
    ),
    Item(
        "club_tee",
        "Клубная футболка",
        Slot.SHIRT,
        "👕",
        hp=5,
        image=art.shirt("club_tee"),
        level_required=2,
        price=50,
    ),
    # Набор ассасина: четыре усиленные вещи под ручные тесты боя, как и
    # первая четвёрка. Занимают слоты, которых у той четвёрки нет, — вместе
    # они собираются в полный комплект.
    Item(
        "throwing_belt",
        "Пояс с метательными",
        Slot.BELT,
        "🥷",
        intuition=1,
        armor_min=0,
        armor_max=1,
        crit=0.05,
        counter=0.05,
        level_required=5,
        price=50,
        for_classes=(ASSASSIN,),
    ),
    Item(
        "shadow_coat",
        "Плащ душителя",
        Slot.JACKET,
        "🧥",
        agility=1,
        intuition=1,
        armor_min=1,
        armor_max=2,
        dodge=0.05,
        crit=0.05,
        level_required=5,
        price=95,
        for_classes=(ASSASSIN,),
    ),
    Item(
        "sheath_pants",
        "Штаны с ножнами",
        Slot.PANTS,
        "👖",
        agility=1,
        armor_min=1,
        armor_max=2,
        dodge=0.05,
        accuracy=0.05,
        level_required=5,
        price=50,
        for_classes=(ASSASSIN,),
    ),
    Item(
        "bar_lid",
        "Крышка от бочки",
        Slot.OFFHAND,
        "🛢",
        kind=ItemKind.SHIELD,
        image=f"{ADDED_ART}/Game_inventory_shield_icon_202608280250.jpeg",
        hp=6,
        armor_min=2,
        armor_max=4,
        anticrit=0.03,
        level_required=3,
        requires=Stats(strength=6, endurance=5),
        price=70,
        for_classes=(TANK,),
    ),
    # ---------- 4 уровень одежды ----------
    Item(
        "pipe",
        "Деревянная бита",
        Slot.WEAPON,
        "🪵",
        image=f"{WEAPON_ART}/Customized_wooden_baseball_bat_icon_202608280128.jpeg",
        kind=ItemKind.WEAPON,
        instrumental="деревянной битой",
        strength=1,
        damage_min=4,
        damage_max=7,
        # Единственное дробящее без антикрита: правкой 30 ноября
        # владелец снял его вовсе и отдал бите крит. Вторая ступень,
        # первая вещь после кастета, — цена ошибки тут невелика, и
        # изъятие названо кодом в
        # `test_a_crushing_weapon_leads_with_its_anticrit`
        crit=0.1,
        dodge=0.05,
        level_required=2,
        requires=Stats(endurance=10),
        price=100,
        # Дробящее — вид танка. Воину дубины предлагали, пока его
        # рубящая лестница была дырявой: своего оружия у него не было
        # до седьмого уровня. Теперь она сплошная с четвёртого
        for_classes=(TANK,),
    ),
    Item(
        "switchblade",
        "Выкидуха",
        Slot.WEAPON,
        "🔪",
        kind=ItemKind.WEAPON,
        image=f"{WEAPON_ART}/Folding_knife_game_inventory_icon_202608280132.jpeg",
        instrumental="выкидухой",
        agility=1,
        damage_min=4,
        damage_max=7,
        dodge=0.04,
        anticrit=0.02,
        level_required=4,
        requires=Stats(agility=12),
        price=150,
        for_classes=(ROGUE,),
        retired=True,
    ),
    Item(
        "awl",
        "Строительный нож",
        Slot.WEAPON,
        "🔪",
        kind=ItemKind.WEAPON,
        image=f"{WEAPON_ART}/Utility_knife_game_inventory_icon_202608280152.jpeg",
        instrumental="строительным ножом",
        agility=1,
        damage_min=3,
        damage_max=11,
        dodge=0.2,
        accuracy=0.1,
        level_required=4,
        requires=Stats(agility=15),
        price=150,
        for_classes=(ROGUE,),
    ),
    Item(
        "crowbar",
        "Монтировка",
        Slot.WEAPON,
        "🔧",
        kind=ItemKind.WEAPON,
        image=f"{WEAPON_ART}/Game_inventory_crowbar_icon_202608280137.jpeg",
        instrumental="монтировкой",
        damage_min=5,
        damage_max=6,
        accuracy=0.08,
        anticrit=0.08,
        level_required=4,
        requires=Stats(endurance=12),
        price=150,
        for_classes=(TANK,),
        retired=True,
    ),
    Item(
        "knife",
        "Нож",
        Slot.WEAPON,
        "🔪",
        kind=ItemKind.WEAPON,
        image=f"{WEAPON_ART}/Open_folding_knife_game_icon_202608280130.jpeg",
        instrumental="ножом",
        damage_min=4,
        damage_max=7,
        level_required=4,
        price=110,
        # Ни процентов, ни требований: первое, что берут, когда не накопил
        # на своё. Дешевле классового оружия ровно потому, что голое.
        retired=True,
    ),
    Item(
        "skull_tee",
        "Футболка с черепом",
        Slot.SHIRT,
        "💀",
        hp=6,
        image=art.shirt("skull_tee"),
        level_required=4,
        requires=Stats(strength=12),
        price=70,
        for_classes=(WARRIOR, TANK),
    ),
    # ---------- 5 уровень одежды: куртки, штаны, наручи, пояса ----------
    Item(
        "biker_jacket",
        "Клёпаная косуха",
        Slot.JACKET,
        "🧥",
        hp=16,
        image=f"{ITEM_ART}/Leather_biker_jacket_game_icon_202608281513.jpeg",
        armor_min=3,
        armor_max=5,
        anticrit=0.03,
        level_required=5,
        requires=Stats(endurance=13),
        price=100,
        for_classes=(TANK, WARRIOR),
    ),
    Item(
        "denim_vest",
        "Джинсовка без рукавов",
        Slot.JACKET,
        "🦺",
        agility=1,
        image=f"{ITEM_ART}/Denim_vest_game_inventory_icon_202608281513.jpeg",
        hp=8,
        armor_min=2,
        armor_max=3,
        dodge=0.03,
        level_required=5,
        requires=Stats(agility=13),
        price=100,
        for_classes=(ROGUE, ASSASSIN),
    ),
    Item(
        "padded_pants",
        "Брезент с накладками",
        Slot.PANTS,
        "👖",
        hp=6,
        image=f"{ITEM_ART}/Canvas_trousers_game_inventory_icon_202608281512.jpeg",
        armor_min=2,
        armor_max=4,
        level_required=5,
        requires=Stats(endurance=13),
        price=80,
        for_classes=(TANK, WARRIOR),
    ),
    Item(
        "track_pants",
        "Спортивки",
        Slot.PANTS,
        "🩳",
        agility=1,
        image=f"{ITEM_ART}/Tracksuit_bottoms_game_icon_202608281512.jpeg",
        hp=4,
        armor_min=1,
        armor_max=2,
        dodge=0.03,
        level_required=5,
        requires=Stats(agility=13),
        price=80,
        for_classes=(ROGUE,),
    ),
    Item(
        "leather_bracers",
        "Кожаные наручи",
        Slot.GLOVES,
        "🦾",
        strength=1,
        image=f"{ITEM_ART}/Leather_forearm_bracers_icon_202608281513.jpeg",
        accuracy=0.04,
        level_required=5,
        requires=Stats(strength=13),
        price=80,
        for_classes=(WARRIOR, TANK),
    ),
    Item(
        "dealer_bracers",
        "Наручи шулера",
        Slot.GLOVES,
        "🃏",
        intuition=1,
        image=f"{ITEM_ART}/Leather_dealer_cuffs_icon_202608281515.jpeg",
        hp=4,
        anticrit=0.04,
        level_required=5,
        requires=Stats(intuition=13),
        price=80,
        for_classes=(ASSASSIN,),
    ),
    Item(
        "buckle_belt",
        "Ремень с бляхой",
        Slot.BELT,
        "🥋",
        strength=1,
        image=f"{ITEM_ART}/Leather_belt_game_inventory_icon_202608281513.jpeg",
        armor_min=2,
        armor_max=3,
        level_required=5,
        requires=Stats(strength=13),
        price=80,
        for_classes=(WARRIOR, TANK),
    ),
    Item(
        "sheath_belt",
        "Пояс с ножнами",
        Slot.BELT,
        "🗡",
        intuition=1,
        image=f"{ITEM_ART}/Leather_belt_game_inventory_icon_202608281513%20(1).jpeg",
        armor_min=1,
        armor_max=2,
        crit=0.03,
        level_required=5,
        requires=Stats(intuition=13),
        price=80,
        for_classes=(ASSASSIN, ROGUE),
    ),
    Item(
        "buckler",
        "Щиток",
        Slot.OFFHAND,
        "🛡",
        kind=ItemKind.SHIELD,
        image=f"{ADDED_ART}/Game_inventory_steel_buckler_icon_202608280250.jpeg",
        agility=1,
        hp=6,
        armor_min=7,
        armor_max=10,
        dodge=0.03,
        level_required=6,
        requires=Stats(agility=16),
        price=150,
        for_classes=(ROGUE, WARRIOR, TANK),
    ),
    # ---------- 6 уровень одежды: головные уборы и обувь ----------
    Item(
        "bat",
        "Бита",
        Slot.WEAPON,
        "🏏",
        kind=ItemKind.WEAPON,
        image=f"{WEAPON_ART}/Bat_game_inventory_icon_202608280129.jpeg",
        instrumental="битой",
        strength=1,
        damage_min=5,
        damage_max=9,
        # Антикрит у дробящего — главная доля, а не вторая: этим танк и
        # держит ассасина
        anticrit=0.2,
        crit=0.1,
        level_required=4,
        requires=Stats(endurance=15),
        price=150,
        # Дробящее — вид танка. Воину дубины предлагали, пока его
        # рубящая лестница была дырявой: своего оружия у него не было
        # до седьмого уровня. Теперь она сплошная с четвёртого
        for_classes=(TANK,),
    ),
    Item(
        "machete",
        "Гладиус",
        Slot.WEAPON,
        "🗡",
        kind=ItemKind.WEAPON,
        image=f"{WEAPON_ART}/Roman_gladius_game_icon_202608280153.jpeg",
        instrumental="гладиусом",
        agility=2,
        damage_min=7,
        damage_max=11,
        dodge=0.18,
        anticrit=0.09,
        level_required=6,
        requires=Stats(agility=16),
        price=180,
        for_classes=(ROGUE, ASSASSIN),
        retired=True,
    ),
    Item(
        "stiletto",
        "Стилет",
        Slot.WEAPON,
        "🪡",
        kind=ItemKind.WEAPON,
        image=f"{WEAPON_ART}/Stiletto_game_inventory_icon_202608280134.jpeg",
        instrumental="стилетом",
        agility=1,
        damage_min=2,
        damage_max=5,
        dodge=0.05,
        crit=0.05,
        level_required=1,
        requires=Stats(agility=6),
        price=80,
        for_classes=(ROGUE,),
    ),
    Item(
        "sledge",
        "Кувалда",
        Slot.WEAPON,
        "🔨",
        kind=ItemKind.WEAPON,
        image=f"{WEAPON_ART}/Sledgehammer_game_inventory_icon_202608280138.jpeg",
        instrumental="кувалдой",
        damage_min=12,
        damage_max=15,
        accuracy=0.3,
        anticrit=0.3,
        crit=0.15,
        dodge=0.15,
        level_required=6,
        requires=Stats(endurance=20),
        price=200,
        for_classes=(TANK,),
    ),
    Item(
        "moto_helmet",
        "Мотошлем",
        Slot.HEAD,
        "🪖",
        hp=14,
        image=f"{ITEM_ART}/Scuffed_motorcycle_helmet_game_icon_202608281513.jpeg",
        armor_min=3,
        armor_max=5,
        anticrit=0.05,
        level_required=6,
        requires=Stats(endurance=15),
        price=100,
        for_classes=(TANK, WARRIOR),
    ),
    Item(
        "visor_cap",
        "Кепка с козырьком",
        Slot.HEAD,
        "🧢",
        intuition=2,
        image=f"{ITEM_ART}/Cap_game_inventory_icon_202608281513.jpeg",
        hp=4,
        armor_min=1,
        armor_max=2,
        crit=0.04,
        level_required=6,
        requires=Stats(intuition=15),
        price=100,
        for_classes=(ASSASSIN, ROGUE),
    ),
    Item(
        "army_boots",
        "Берцы",
        Slot.BOOTS,
        "🥾",
        hp=6,
        image=f"{ITEM_ART}/Combat_boots_game_inventory_icon_202608281512.jpeg",
        armor_min=2,
        armor_max=4,
        level_required=6,
        requires=Stats(endurance=15),
        price=100,
        for_classes=(WARRIOR, TANK),
    ),
    Item(
        "runners",
        "Беговые кроссовки",
        Slot.BOOTS,
        "👟",
        agility=2,
        image=f"{ITEM_ART}/Worn_trainers_game_inventory_icon_202608281511.jpeg",
        hp=4,
        armor_min=1,
        armor_max=2,
        dodge=0.04,
        level_required=6,
        requires=Stats(agility=15),
        price=100,
        for_classes=(ROGUE, ASSASSIN),
    ),
    Item(
        "rashguard",
        "Компрессионная футболка",
        Slot.SHIRT,
        "🥋",
        agility=1,
        image=art.shirt("rashguard"),
        dodge=0.04,
        level_required=6,
        requires=Stats(agility=15),
        price=100,
        for_classes=(ROGUE, ASSASSIN),
    ),
    # ---------- 7 уровень одежды: перчатки и щиты ----------
    Item(
        "fire_axe",
        "Уличный топор",
        Slot.WEAPON,
        "🪓",
        kind=ItemKind.WEAPON,
        image=f"{WEAPON_ART}/Customized_street_axe_game_icon_202608280139.jpeg",
        instrumental="топором",
        strength=2,
        damage_min=6,
        damage_max=12,
        anticrit=0.15,
        crit=0.3,
        level_required=6,
        requires=Stats(strength=20),
        price=200,
        for_classes=(WARRIOR,),
    ),
    Item(
        "balisong",
        "Балисонг",
        Slot.WEAPON,
        "🦋",
        kind=ItemKind.WEAPON,
        image=f"{WEAPON_ART}/Butterfly_knife_game_inventory_icon_202608280133.jpeg",
        instrumental="балисонгом",
        agility=2,
        damage_min=9,
        damage_max=16,
        dodge=0.25,
        anticrit=0.12,
        level_required=7,
        requires=Stats(agility=18),
        price=240,
        for_classes=(ROGUE,),
        retired=True,
    ),
    Item(
        "ice_pick",
        "Керамбит",
        Slot.WEAPON,
        "🪝",
        kind=ItemKind.WEAPON,
        image=f"{WEAPON_ART}/Karambit_knife_game_icon_202608280141.jpeg",
        instrumental="керамбитом",
        agility=1,
        damage_min=3,
        damage_max=11,
        dodge=0.2,
        crit=0.1,
        level_required=4,
        requires=Stats(agility=15),
        price=150,
        for_classes=(ROGUE,),
    ),
    Item(
        "chain",
        "Цепь с замком",
        Slot.WEAPON,
        "⛓",
        kind=ItemKind.WEAPON,
        image=f"{ADDED_ART}/Bicycle_chain_and_padlock_icon_202608280249.jpeg",
        instrumental="цепью",
        damage_min=11,
        damage_max=14,
        accuracy=0.29,
        anticrit=0.29,
        level_required=7,
        requires=Stats(endurance=18),
        price=240,
        for_classes=(TANK,),
        retired=True,
    ),
    Item(
        "battered_gloves",
        "Битые перчатки",
        Slot.GLOVES,
        "🥊",
        strength=2,
        image=f"{ITEM_ART}/Leather_fighting_gloves_game_icon_202608281512.jpeg",
        accuracy=0.06,
        level_required=7,
        requires=Stats(strength=17),
        price=130,
        for_classes=(WARRIOR, TANK),
    ),
    Item(
        "fingerless_gloves",
        "Перчатки без пальцев",
        Slot.GLOVES,
        "🧤",
        agility=2,
        image=f"{ITEM_ART}/Fingerless_gloves_game_icon_202608281512.jpeg",
        hp=4,
        dodge=0.05,
        level_required=7,
        requires=Stats(agility=17),
        price=130,
        for_classes=(ROGUE,),
    ),
    Item(
        "card_gloves",
        "Перчатки крупье",
        Slot.GLOVES,
        "🎴",
        intuition=2,
        image=f"{ITEM_ART}/Croupier_gloves_game_inventory_icon_202608281512.jpeg",
        hp=4,
        crit=0.05,
        level_required=7,
        requires=Stats(intuition=17),
        price=130,
        for_classes=(ASSASSIN,),
    ),
    Item(
        "road_sign",
        "Дорожный знак",
        Slot.OFFHAND,
        "🚧",
        kind=ItemKind.SHIELD,
        image=f"{ADDED_ART}/Shield_made_from_road_sign_202608280250.jpeg",
        hp=22,
        armor_min=4,
        armor_max=7,
        anticrit=0.06,
        level_required=4,
        requires=Stats(strength=12, endurance=13),
        price=90,
        for_classes=(TANK,),
    ),
    # ---------- 8 уровень одежды ----------
    Item(
        "cleaver",
        "Тесак",
        Slot.WEAPON,
        "⚔",
        kind=ItemKind.WEAPON,
        image=f"{WEAPON_ART}/Butcher_cleaver_game_icon_202608280140.jpeg",
        instrumental="тесаком",
        strength=1,
        damage_min=5,
        damage_max=9,
        anticrit=0.1,
        crit=0.2,
        level_required=4,
        requires=Stats(strength=15),
        price=150,
        for_classes=(WARRIOR,),
    ),
    Item(
        "razor",
        "Парные ножи",
        Slot.WEAPON,
        "✂️",
        kind=ItemKind.WEAPON,
        image=f"{WEAPON_ART}/Crossed_street_knives_game_icon_202608280148.jpeg",
        instrumental="парными ножами",
        agility=3,
        damage_min=13,
        damage_max=21,
        dodge=0.32,
        anticrit=0.16,
        level_required=8,
        requires=Stats(agility=20),
        price=300,
        for_classes=(ROGUE,),
        retired=True,
    ),
    Item(
        "needle",
        "Тактический нож",
        Slot.WEAPON,
        "🔪",
        kind=ItemKind.WEAPON,
        image=f"{WEAPON_ART}/Tactical_knife_game_inventory_icon_202608280151.jpeg",
        instrumental="тактическим ножом",
        agility=1,
        damage_min=1,
        damage_max=6,
        dodge=0.05,
        anticrit=0.05,
        level_required=1,
        requires=Stats(agility=6),
        price=80,
        for_classes=(ROGUE,),
    ),
    Item(
        "pry_bar",
        "Лом",
        Slot.WEAPON,
        "🦯",
        kind=ItemKind.WEAPON,
        image=f"{ADDED_ART}/Forged_steel_pry_bar_icon_202608280249.jpeg",
        instrumental="ломом",
        damage_min=15,
        damage_max=19,
        accuracy=0.36,
        anticrit=0.36,
        level_required=8,
        requires=Stats(endurance=20),
        price=300,
        for_classes=(TANK,),
        retired=True,
    ),
    Item(
        "katana",
        "Катана",
        Slot.WEAPON,
        "🗡",
        kind=ItemKind.WEAPON,
        image=f"{WEAPON_ART}/Katana_game_inventory_icon_202608280154.jpeg",
        instrumental="катаной",
        strength=2,
        damage_min=12,
        damage_max=22,
        level_required=8,
        requires=Stats(strength=18),
        price=260,
        for_classes=(WARRIOR, ROGUE, ASSASSIN),
        retired=True,
    ),
    Item(
        "greatsword",
        "Двуручный меч",
        Slot.WEAPON,
        "⚔️",
        kind=ItemKind.WEAPON,
        image=f"{WEAPON_ART}/Two-handed_sword_game_icon_202608280159.jpeg",
        instrumental="двуручным мечом",
        strength=4,
        damage_min=22,
        damage_max=28,
        level_required=8,
        requires=Stats(strength=20),
        price=270,
        for_classes=(WARRIOR, TANK, ASSASSIN),
        retired=True,
    ),
    Item(
        "kevlar_tee",
        "Кевларовая футболка",
        Slot.SHIRT,
        "🦺",
        hp=8,
        image=art.shirt("kevlar_tee"),
        level_required=8,
        anticrit=0.05,
        requires=Stats(endurance=20),
        price=140,
        for_classes=(TANK, WARRIOR),
    ),
    Item(
        "riot_shield",
        "Штурмовой щит",
        Slot.OFFHAND,
        "🛡",
        kind=ItemKind.SHIELD,
        hp=20,
        armor_min=10,
        armor_max=15,
        anticrit=0.08,
        level_required=8,
        requires=Stats(strength=18, endurance=20),
        price=220,
        for_classes=(TANK, WARRIOR),
    ),
    # ---------- оружие верхних ступеней: чем добивают на потолке ----------
    # До этой ступени доходят единицы, поэтому цена кусается, а требования
    # рассчитаны на развитый билд своего класса, а не на универсала.
    Item(
        "viking_axe",
        "Секира викинга",
        Slot.WEAPON,
        "🪓",
        kind=ItemKind.WEAPON,
        image=f"{WEAPON_ART}/Viking_battle_axe_game_icon_202608280222.jpeg",
        instrumental="секирой",
        strength=2,
        damage_min=9,
        damage_max=12,
        accuracy=0.2,
        anticrit=0.1,
        crit=0.2,
        dodge=0.1,
        level_required=4,
        requires=Stats(strength=15),
        price=150,
        for_classes=(WARRIOR,),
    ),
    Item(
        "nail_bat",
        "Бита с гвоздями",
        Slot.WEAPON,
        "🏏",
        kind=ItemKind.WEAPON,
        image=f"{WEAPON_ART}/Game_inventory_icon_of_bat_202608280221.jpeg",
        instrumental="битой",
        strength=2,
        damage_min=7,
        damage_max=11,
        # Бита с гвоздями приехала с девятой ступени с долями
        # трикстера — уворот на потолке, антикрит вполовину. Дробящее
        # же достаётся танку: это его вид урона, и доли у него свои.
        # С уворотом на дробящем танк шестой ступени терял ассасину
        # (29% побед), потому что гасить крит ему было нечем
        anticrit=0.3,
        crit=0.15,
        level_required=6,
        requires=Stats(endurance=20),
        price=200,
        for_classes=(TANK,),
    ),
    Item(
        "shiv",
        "Заточка",
        Slot.WEAPON,
        "📌",
        kind=ItemKind.WEAPON,
        image=f"{ADDED_ART}/Shiv_game_inventory_icon_202608280250.jpeg",
        instrumental="заточкой",
        agility=1,
        damage_min=2,
        damage_max=9,
        dodge=0.1,
        crit=0.05,
        level_required=2,
        requires=Stats(agility=10),
        price=100,
        for_classes=(ROGUE,),
    ),
    Item(
        "splitting_axe",
        "Колун",
        Slot.WEAPON,
        "🪵",
        kind=ItemKind.WEAPON,
        image=f"{WEAPON_ART}/Splitting_axe_game_inventory_icon_202608280223.jpeg",
        instrumental="колуном",
        strength=4,
        damage_min=23,
        damage_max=28,
        accuracy=0.5,
        anticrit=0.5,
        crit=0.5,
        dodge=0.5,
        level_required=10,
        # Рубящее — вид воина, и спрашивает оно его силу, а не чужую
        # выносливость
        requires=Stats(strength=30),
        price=550,
        for_classes=(WARRIOR,),
    ),
    # ---------- награды: их не покупают, их выдают ----------
    # Стилету не нашлось ступени на прилавке: на пятом уровне оружия нет
    # вовсе, а на четвёртом и шестом у ассасина уже есть своё — шило и
    # стилет. Дать ему числа между ступенями значит выдать ассасину целый
    # тир форы над всеми, кто в это время ходит с оружием своего уровня
    # (круг классов на пятом уровне на этом и ломался). Поэтому он не
    # товар, а награда: приходит вместе с подпиской, как и клинок.
    Item(
        "assassin_stiletto",
        "Игла",
        Slot.WEAPON,
        "🗡️",
        kind=ItemKind.WEAPON,
        instrumental="иглой",
        # Игла переехала с наградной полки на прилавок: владелец отдал
        # её трикстеру восьмой ступени, и числа у неё теперь ступени, а
        # не назначенные руками. Колющее рвано́е — этим оно и живёт
        agility=2,
        damage_min=7,
        damage_max=18,
        dodge=0.4,
        crit=0.2,
        level_required=8,
        requires=Stats(agility=25),
        price=350,
        for_classes=(ROGUE,),
    ),
    # Кувалда Босса Казино. Не товар и не награда игроку: её носит один
    # боец на весь клуб, и купить её нельзя. Числа нарочно не похожи на
    # прилавочные — медленная и сокрушительная: замах широкий, точность
    # низкая. Обычная кувалда с прилавка бьёт на 8–10 и ровно, а эта
    # редко доходит и почти сносит, когда доходит. Босс, одетый по
    # прилавку, проигрывал одетому игроку — теперь у него есть своё
    Item(
        "boss_sledge",
        "Кувалда Босса",
        Slot.WEAPON,
        "🔨",
        kind=ItemKind.WEAPON,
        instrumental="кувалдой",
        strength=3,
        # Средний урон — ровно десятой ступени (у фанатской биты 19–25,
        # тут 9–35), а «медленная и сокрушительная» живёт в разбросе, а
        # не в слабой строке. Точность и антикрит стоят в полосе своей
        # ступени (`bot/content/ladder.py`: потолок десятой — 75%), и
        # выбиваться из неё нечему. Требование — то же, что на фанатской
        # бите той же ступени
        damage_min=9,
        damage_max=35,
        accuracy=0.50,
        anticrit=0.50,
        level_required=10,
        requires=Stats(endurance=30),
        reward=True,
        for_classes=(TANK,),
    ),
    # Остальной комплект Босса. Числа скопированы с прилавочных вещей,
    # которые он носил раньше: менялась не сила, а вид. Свои коды нужны
    # ради картинок — общий код означал бы общую картинку, и новый арт
    # перекрасил бы мотошлем половине клуба
    Item(
        "boss_helmet",
        "Шлем Босса",
        Slot.HEAD,
        "🪖",
        strength=2,
        hp=30,
        armor_min=8,
        armor_max=10,
        anticrit=0.2,
        level_required=10,
        requires=Stats(endurance=15),
        reward=True,
        for_classes=(TANK,),
    ),
    Item(
        "boss_shield",
        "Щит Босса",
        Slot.OFFHAND,
        "🛡",
        kind=ItemKind.SHIELD,
        hp=20,
        armor_min=10,
        armor_max=15,
        anticrit=0.08,
        level_required=10,
        requires=Stats(strength=18, endurance=20),
        reward=True,
        for_classes=(TANK,),
    ),
    Item(
        "boss_tee",
        "Поддоспешник Босса",
        Slot.SHIRT,
        "👕",
        strength=2,
        agility=2,
        intuition=2,
        hp=60,
        level_required=10,
        requires=Stats(endurance=20),
        reward=True,
        for_classes=(TANK,),
    ),
    Item(
        "boss_belt",
        "Пояс Босса",
        Slot.BELT,
        "🔗",
        strength=2,
        agility=1,
        intuition=1,
        hp=25,
        armor_min=10,
        armor_max=12,
        anticrit=0.3,
        level_required=10,
        requires=Stats(strength=14),
        reward=True,
        for_classes=(TANK,),
    ),
    Item(
        "boss_gloves",
        "Перчатки Босса",
        Slot.GLOVES,
        "🧤",
        strength=1,
        hp=15,
        anticrit=0.15,
        level_required=10,
        requires=Stats(strength=17),
        reward=True,
        for_classes=(TANK,),
    ),
    Item(
        "boss_jacket",
        "Бронекуртка Босса",
        Slot.JACKET,
        "🧥",
        strength=2,
        hp=60,
        armor_min=8,
        armor_max=10,
        anticrit=0.2,
        level_required=10,
        requires=Stats(endurance=15),
        reward=True,
        for_classes=(TANK,),
    ),
    Item(
        "boss_pants",
        "Штаны Босса",
        Slot.PANTS,
        "👖",
        strength=2,
        agility=2,
        intuition=2,
        hp=40,
        armor_min=10,
        armor_max=12,
        anticrit=0.3,
        level_required=10,
        requires=Stats(endurance=14),
        reward=True,
        for_classes=(TANK,),
    ),
    Item(
        "boss_boots",
        "Берцы Босса",
        Slot.BOOTS,
        "🥾",
        strength=1,
        hp=20,
        armor_min=7,
        armor_max=9,
        anticrit=0.15,
        level_required=10,
        requires=Stats(endurance=15),
        reward=True,
        for_classes=(TANK,),
    ),
    # Украшения Босса Казино: перстень и цепь. Числа — шестая ступень
    # ювелирной лестницы, как просил владелец: на кольце доля и запас
    # здоровья, на цепи то же плюс сила. Брони на них нет — у ювелира её
    # на этой ступени тоже нет, а броня украшений идёт на все зоны сразу
    # и на шестой ступени перевесила бы весь его доспех.
    #
    # Колец у босса три, и перстень у него один: `boss_kit` кладёт его во
    # все три клетки — так одеты все NPC клуба.
    Item(
        "boss_ring",
        "Перстень Босса",
        Slot.RING_RIGHT,
        hp=20,
        anticrit=0.15,
        level_required=10,
        requires=Stats(endurance=15),
        reward=True,
        for_classes=(TANK,),
    ),
    Item(
        "boss_necklace",
        "Цепь Босса",
        Slot.NECKLACE,
        strength=2,
        hp=25,
        anticrit=0.2,
        level_required=10,
        requires=Stats(endurance=15),
        reward=True,
        for_classes=(TANK,),
    ),
    Item(
        "hidden_blade",
        "Клинок ассасина",
        Slot.WEAPON,
        "🗡",
        kind=ItemKind.WEAPON,
        instrumental="скрытым клинком",
        image=f"{WEAPON_ART}/Concealed_blade_game_inventory_icon_202608291031.jpeg",
        intuition=2,
        damage_min=3,
        damage_max=9,
        crit=0.15,
        level_required=1,
        requires=Stats(intuition=7),
        reward=True,
        for_classes=(ASSASSIN, ROGUE),
        retired=True,
    ),
    # ---------- стенд: вещи с ручными числами ----------
    # Их числа нарочно выше потолка — на них руками проверяют, как эффекты
    # ведут себя в бою. Поэтому они награды: на прилавок не попадают, в
    # эталонный комплект не идут и в балансе не участвуют. Выдаются
    # адресно тестовым бойцам (bot.seed).
    Item(
        "test_wraps",
        "Бинты (стенд)",
        Slot.GLOVES,
        "🩹",
        strength=5,
        image=f"{ITEM_ART}/Hand_wraps_game_inventory_icon_202608281513.jpeg",
        accuracy=0.05,
        dodge=0.15,
        counter=0.15,
        requires=Stats(strength=4),
        reward=True,
        for_classes=(WARRIOR, TANK),
    ),
    Item(
        "test_bandana",
        "Бандана (стенд)",
        Slot.HEAD,
        "🧢",
        intuition=5,
        image=f"{ITEM_ART}/bandana.jpeg_202608281514.jpeg",
        armor_min=0,
        armor_max=1,
        crit=0.35,
        anticrit=0.25,
        requires=Stats(intuition=4),
        reward=True,
        for_classes=(ASSASSIN,),
    ),
    Item(
        "test_sneakers",
        "Кеды (стенд)",
        Slot.BOOTS,
        "👟",
        image=f"{ITEM_ART}/sneakers.jpeg",
        agility=5,
        armor_min=0,
        armor_max=1,
        dodge=0.15,
        crit=0.15,
        level_required=2,
        requires=Stats(agility=5),
        reward=True,
        for_classes=(ROGUE,),
    ),
    Item(
        "test_shirt",
        "Майка-алкоголичка (стенд)",
        Slot.SHIRT,
        "🎽",
        strength=3,
        agility=3,
        intuition=3,
        hp=60,
        image=art.shirt("wife_beater"),
        reward=True,
    ),
    # ---------- пятый уровень: шулер, вышибала и кулачный боец ----------
    #
    # Три набора на одну ступень: у трикстера трость и карманы, у танка
    # броня и кувалда, у воина дубинка и штурмовые брюки. Ассасин на этой
    # ступени донашивает своё: его клинок приходит с подпиской, и в
    # эталонный комплект (а значит, и в балансную матрицу) не попадает —
    # оттого на пятом уровне танк держит его увереннее обычного.
    #
    # Доли на оружии — в полосе своей ступени, главная по классу вещи.
    # Трость шулера уворачивается и не подставляется под крит, кувалда
    # бьёт точно и терпит крит, дубинка точная и тоже терпит.
    Item(
        "cardsharp_cane",
        "Трость шулера",
        Slot.WEAPON,
        "🦯",
        kind=ItemKind.WEAPON,
        instrumental="тростью",
        agility=2,
        damage_min=5,
        damage_max=13,
        dodge=0.3,
        anticrit=0.15,
        level_required=6,
        requires=Stats(agility=20),
        price=200,
        for_classes=(ROGUE,),
    ),
    Item(
        "cardsharp_jacket",
        "Куртка шулера",
        Slot.JACKET,
        "🧥",
        agility=1,
        hp=8,
        armor_min=1,
        armor_max=3,
        dodge=0.05,
        level_required=5,
        requires=Stats(agility=13),
        price=130,
        for_classes=(ROGUE,),
    ),
    Item(
        "stash_pants",
        "Брюки с тайниками",
        Slot.PANTS,
        "👖",
        agility=1,
        hp=4,
        armor_min=1,
        armor_max=2,
        dodge=0.04,
        counter=0.04,
        level_required=5,
        requires=Stats(agility=12),
        price=120,
        for_classes=(ROGUE,),
    ),
    Item(
        "cardsharp_belt",
        "Пояс шулера",
        Slot.BELT,
        "🥋",
        intuition=1,
        armor_min=1,
        armor_max=2,
        crit=0.04,
        anticrit=0.03,
        level_required=5,
        requires=Stats(intuition=12),
        price=110,
        for_classes=(ROGUE,),
    ),
    Item(
        "bouncer_sledge",
        "Кувалда вышибалы",
        Slot.WEAPON,
        "🔨",
        kind=ItemKind.WEAPON,
        instrumental="кувалдой",
        damage_min=7,
        damage_max=9,
        accuracy=0.1,
        anticrit=0.1,
        crit=0.1,
        level_required=2,
        requires=Stats(endurance=10),
        price=100,
        for_classes=(TANK,),
    ),
    Item(
        "bouncer_armor_jacket",
        "Бронекуртка вышибалы",
        Slot.JACKET,
        "🧥",
        hp=18,
        armor_min=4,
        armor_max=6,
        anticrit=0.04,
        level_required=5,
        requires=Stats(endurance=15),
        price=140,
        for_classes=(TANK,),
    ),
    Item(
        "bouncer_pants",
        "Усиленные штаны вышибалы",
        Slot.PANTS,
        "👖",
        hp=10,
        armor_min=3,
        armor_max=5,
        level_required=5,
        requires=Stats(endurance=14),
        price=120,
        for_classes=(TANK,),
    ),
    Item(
        "power_belt",
        "Силовой пояс",
        Slot.BELT,
        "🥋",
        strength=2,
        hp=6,
        armor_min=2,
        armor_max=4,
        level_required=5,
        requires=Stats(strength=14),
        price=110,
        for_classes=(TANK, WARRIOR),
    ),
    Item(
        "pit_fighter_baton",
        "Дубинка бойца",
        Slot.WEAPON,
        "🏏",
        kind=ItemKind.WEAPON,
        instrumental="дубинкой",
        # Дробящее — вид танка, и спрашивает оно его характеристику:
        # выносливость. Силу танк не растит вовсе — она у него третья
        # по счёту, — и собственная бита четвёртой ступени оказывалась
        # ему не по росту: сила 14 при его девяти. У наборных дубин
        # требование стояло правильное с самого начала
        strength=1,
        damage_min=2,
        damage_max=4,
        accuracy=0.05,
        anticrit=0.05,
        level_required=1,
        requires=Stats(endurance=6),
        price=80,
        # Дробящее — вид танка. Воину дубины предлагали, пока его
        # рубящая лестница была дырявой: своего оружия у него не было
        # до седьмого уровня. Теперь она сплошная с четвёртого
        for_classes=(TANK,),
    ),
    Item(
        "pit_fighter_jacket",
        "Куртка бойца",
        Slot.JACKET,
        "🧥",
        strength=1,
        hp=14,
        armor_min=3,
        armor_max=5,
        accuracy=0.04,
        level_required=5,
        requires=Stats(strength=14),
        price=130,
        for_classes=(WARRIOR,),
    ),
    Item(
        "assault_fighter_pants",
        "Штурмовые брюки",
        Slot.PANTS,
        "👖",
        strength=1,
        hp=8,
        armor_min=2,
        armor_max=4,
        accuracy=0.03,
        level_required=5,
        requires=Stats(strength=13),
        price=120,
        for_classes=(WARRIOR,),
    ),
    Item(
        "knuckle_belt",
        "Пояс кулачника",
        Slot.BELT,
        "🥋",
        strength=1,
        hp=4,
        armor_min=2,
        armor_max=3,
        counter=0.05,
        level_required=5,
        requires=Stats(strength=13),
        price=110,
        for_classes=(WARRIOR,),
    ),
    # ---------- фанатский магазин «Северный Вал»: экипировка своей команды ----------
    #
    # Отдельный прилавок, а не следующая ступень клубной лавки. Вещи тут
    # десятого уровня и от тысячи кредитов — это десять уровней дохода за
    # одну вещь, поэтому в эталонный комплект они не идут: эталон — это
    # осмысленно одетый боец, а не тот, кто копил семь тысяч. Числа при
    # этом держатся в тех же границах, что и витрина клуба: +4 плоских,
    # 10% на одежде и доли 50–75% на оружии десятой ступени.
    #
    # Линий три, по фанатским ролям: тяжёлая «босса» — танку, средняя
    # «воина» — воину, лёгкая техничная — трикстеру. Правкой 30 ноября
    # владелец развёл их по характеристикам своих классов: тяжёлая просит
    # выносливость, средняя силу, лёгкая проворство. Прежде вся полка
    # цеплялась к выносливости, чтобы одна вещь годилась двоим, — и доли
    # на ней были чужими своему виду.
    Item(
        "fan_boss_bat",
        "Бита с гвоздями",
        Slot.WEAPON,
        "🔨",
        kind=ItemKind.WEAPON,
        instrumental="битой с гвоздями",
        strength=4,
        damage_min=19,
        damage_max=25,
        anticrit=0.5,
        crit=0.5,
        accuracy=0.5,
        level_required=10,
        requires=Stats(endurance=30),
        price=1600,
        for_classes=(TANK,),
        shelf=FAN_SHELF,
    ),
    Item(
        "fan_warrior_axe",
        "Фанатский топор",
        Slot.WEAPON,
        "🪓",
        kind=ItemKind.WEAPON,
        instrumental="фанатским топором",
        # Пришёл на место бейсбольной биты, уехавшей в клубную лавку.
        # Воину в линии положено рубящее — это его вид урона, и в рейде
        # гопник-воин выходит теперь с топором, а не с дробящей битой,
        # которой он не владеет.
        #
        # Стоит он на десятой ступени, как и вся добыча стычки: с неё
        # падает только то, что по её уровню. Числа фанатские — треть
        # сверху над ступенью, — и бьёт гопник-воин ими заметно
        # сильнее, чем прежней битой восьмой ступени
        strength=4,
        damage_min=18,
        damage_max=27,
        accuracy=0.5,
        anticrit=0.25,
        crit=0.25,
        level_required=10,
        requires=Stats(strength=30),
        price=1500,
        for_classes=(WARRIOR,),
        shelf=FAN_SHELF,
    ),
    Item(
        "fan_boss_shield",
        "Щит фанатского сектора",
        Slot.OFFHAND,
        "🛡",
        kind=ItemKind.SHIELD,
        # Числа подняты вместе с приездом сетовых щитов: до них в этой
        # руке лежал штурмовой щит за 220 кредитов, и 24 жизней с
        # девятью процентами антикрита хватало, чтобы приз с рейда был
        # приза достоин. Сетовый щит вышибалы за 500 обходил его
        # вчетверо — а фанатская вещь за 1400 слабее клубной за 500 ломает
        # весь смысл «Северного Вала»
        strength=5,
        hp=80,
        armor_min=14,
        armor_max=18,
        anticrit=0.6,
        level_required=10,
        requires=Stats(strength=15, endurance=24),
        price=1400,
        for_classes=(TANK, WARRIOR),
        shelf=FAN_SHELF,
    ),
    Item(
        "fan_boss_polo",
        "Плотное поло",
        Slot.SHIRT,
        "👕",
        strength=3,
        agility=3,
        intuition=3,
        hp=75,
        anticrit=0.06,
        level_required=10,
        requires=Stats(endurance=24),
        price=1000,
        for_classes=(TANK,),
        shelf=FAN_SHELF,
    ),
    Item(
        "fan_boss_jacket",
        "Тяжёлая полевая куртка",
        Slot.JACKET,
        "🧥",
        strength=5,
        agility=3,
        intuition=3,
        hp=95,
        armor_min=15,
        armor_max=17,
        anticrit=0.55,
        level_required=10,
        requires=Stats(endurance=24),
        price=1500,
        for_classes=(TANK,),
        shelf=FAN_SHELF,
    ),
    Item(
        "fan_boss_track_pants",
        "Плотные спортивные штаны",
        Slot.PANTS,
        "👖",
        strength=3,
        agility=3,
        intuition=3,
        hp=50,
        armor_min=13,
        armor_max=15,
        anticrit=0.45,
        level_required=10,
        requires=Stats(endurance=22),
        price=1100,
        for_classes=(TANK,),
        shelf=FAN_SHELF,
    ),
    Item(
        "fan_boss_sneakers",
        "Замшевые террас-кроссовки",
        Slot.BOOTS,
        "👟",
        strength=5,
        hp=40,
        armor_min=14,
        armor_max=16,
        anticrit=0.55,
        level_required=10,
        requires=Stats(endurance=22),
        price=1100,
        for_classes=(TANK,),
        shelf=FAN_SHELF,
    ),
    Item(
        "fan_boss_cap",
        "Кепка фанатского сектора",
        Slot.HEAD,
        "🧢",
        strength=5,
        hp=75,
        armor_min=14,
        armor_max=16,
        anticrit=0.55,
        level_required=10,
        requires=Stats(endurance=24),
        price=1200,
        for_classes=(TANK,),
        shelf=FAN_SHELF,
    ),
    Item(
        "fan_boss_belt",
        "Широкий кожаный пояс",
        Slot.BELT,
        "🥋",
        strength=3,
        agility=2,
        intuition=2,
        hp=35,
        armor_min=13,
        armor_max=15,
        anticrit=0.45,
        level_required=10,
        requires=Stats(strength=14, endurance=20),
        price=1000,
        for_classes=(TANK,),
        shelf=FAN_SHELF,
    ),
    # Перчатки линии. Их в паке не было вовсе — гопники дрались голыми
    # руками, — и приехали они позже остальной формы, когда бакет стали
    # разбирать по рейдам. Поэтому адрес у них задан строкой: лежат они
    # не в общей папке вещей, а в папке своей линии.
    #
    # Брони на перчатках нет и быть не может: кулак — не зона удара, и
    # число брони на них никуда не пришло бы. Своё они берут статами и
    # долями, на ступень выше клубных перчаток девятого уровня: у танка
    # антикрит, у ассасина крит с точностью, у трикстера уворот с
    # контрударом, у воина всего понемногу.
    Item(
        "fan_boss_gloves",
        "Тяжёлые перчатки",
        Slot.GLOVES,
        "🧤",
        image=art.raid_gear("fan_boss", "fan_boss_gloves"),
        strength=5,
        agility=2,
        intuition=2,
        hp=25,
        anticrit=0.5,
        level_required=10,
        requires=Stats(strength=14, endurance=24),
        price=1200,
        for_classes=(TANK,),
        shelf=FAN_SHELF,
    ),
# ---------- украшения фанатского прилавка ----------
#
# Девятая ступень ювелирной лестницы в фанатском виде: числа у них те
# же, что у украшений ювелира девятого уровня, — так решил владелец. И
# цена поэтому ювелирная, а не валовская: кольцо 200, кулон 500. Платят
# тут не за силу, а за вид — и ещё за то, что это падает с рейда: полка
# «Северного Вала» и есть добыча со стычки.
#
# Броня на кулонах прикрывает все зоны, как щит, а кольцо носится в три
# клетки — поэтому на гопнике кольцо складывается втрое. Это и есть
# главная прибавка банде за этот заход.
    Item(
        "fan_boss_ring",
        "Тяжёлая печатка",
        Slot.RING_RIGHT,
        hp=25,
        armor_min=5,
        armor_max=10,
        level_required=9,
        requires=Stats(strength=20, endurance=20),
        price=200,
        for_classes=(TANK,),
        shelf=FAN_SHELF,
    ),
    Item(
        "fan_boss_necklace",
        "Толстая цепь",
        Slot.NECKLACE,
        strength=4,
        hp=30,
        armor_min=11,
        armor_max=13,
        accuracy=0.25,
        anticrit=0.4,
        level_required=9,
        requires=Stats(endurance=25),
        price=500,
        for_classes=(TANK,),
        shelf=FAN_SHELF,
    ),
    # Бейсбольная бита с фанатской полки ушла в обычную лавку (ниже, в
    # `LADDER_WEAPONS`): владелец поставил её на восьмую ступень
    # прилавка. Код у неё остался фанатский — на коды ссылаются чужие
    # рюкзаки, и переименовать его значит отнять вещь у владельцев. В
    # рейде вместо неё у воина «Фанатский топор», и это правильнее: бита
    # дробящая, а воину положено рубящее
    Item(
        "fan_warrior_tee",
        "Спортивная футболка",
        Slot.SHIRT,
        "🎽",
        strength=5,
        agility=3,
        intuition=3,
        hp=30,
        counter=0.03,
        level_required=10,
        requires=Stats(strength=20),
        price=1000,
        for_classes=(WARRIOR,),
        shelf=FAN_SHELF,
    ),
    Item(
        "fan_warrior_harrington",
        "Куртка-харрингтон",
        Slot.JACKET,
        "🧥",
        strength=5,
        agility=3,
        intuition=3,
        hp=75,
        armor_min=14,
        armor_max=16,
        accuracy=0.35,
        dodge=0.3,
        crit=0.3,
        anticrit=0.3,
        level_required=10,
        requires=Stats(strength=22),
        price=1400,
        for_classes=(WARRIOR,),
        shelf=FAN_SHELF,
    ),
    Item(
        "fan_warrior_track_pants",
        "Спортивные штаны",
        Slot.PANTS,
        "👖",
        strength=4,
        agility=2,
        intuition=2,
        hp=40,
        armor_min=12,
        armor_max=14,
        accuracy=0.3,
        dodge=0.25,
        crit=0.25,
        anticrit=0.15,
        level_required=10,
        requires=Stats(strength=20),
        price=1100,
        for_classes=(WARRIOR,),
        shelf=FAN_SHELF,
    ),
    Item(
        "fan_warrior_sneakers",
        "Массивные ретро-кроссовки",
        Slot.BOOTS,
        "👟",
        strength=3,
        agility=2,
        intuition=2,
        hp=35,
        armor_min=13,
        armor_max=15,
        accuracy=0.35,
        dodge=0.3,
        crit=0.3,
        anticrit=0.3,
        counter=0.04,
        level_required=10,
        requires=Stats(strength=20),
        price=1100,
        for_classes=(WARRIOR,),
        shelf=FAN_SHELF,
    ),
    Item(
        "fan_warrior_cap",
        "Ретро-спортивная кепка",
        Slot.HEAD,
        "🧢",
        strength=3,
        agility=2,
        intuition=2,
        hp=55,
        armor_min=13,
        armor_max=15,
        accuracy=0.35,
        dodge=0.3,
        crit=0.3,
        anticrit=0.3,
        level_required=10,
        requires=Stats(strength=20),
        price=1200,
        for_classes=(WARRIOR,),
        shelf=FAN_SHELF,
    ),
    Item(
        "fan_warrior_belt",
        "Тканевый спортивный пояс",
        Slot.BELT,
        "🥋",
        strength=3,
        agility=2,
        intuition=2,
        hp=30,
        armor_min=12,
        armor_max=14,
        accuracy=0.3,
        dodge=0.25,
        crit=0.25,
        anticrit=0.15,
        level_required=10,
        requires=Stats(strength=20),
        price=1000,
        for_classes=(WARRIOR,),
        shelf=FAN_SHELF,
    ),
    Item(
        "fan_warrior_gloves",
        "Беспалые перчатки",
        Slot.GLOVES,
        "🧤",
        image=art.raid_gear("fan_warrior", "fan_warrior_gloves"),
        strength=3,
        agility=3,
        intuition=3,
        hp=20,
        accuracy=0.25,
        dodge=0.25,
        crit=0.25,
        anticrit=0.05,
        level_required=10,
        requires=Stats(strength=22),
        price=1200,
        for_classes=(WARRIOR,),
        shelf=FAN_SHELF,
    ),
    Item(
        "fan_warrior_ring",
        "Печатка с гербом",
        Slot.RING_RIGHT,
        strength=2,
        agility=2,
        intuition=2,
        hp=25,
        level_required=9,
        requires=Stats(strength=20, endurance=20),
        price=200,
        for_classes=(WARRIOR,),
        shelf=FAN_SHELF,
    ),
    Item(
        "fan_warrior_necklace",
        "Цепь с гербом",
        Slot.NECKLACE,
        strength=2,
        agility=1,
        intuition=1,
        hp=25,
        armor_min=10,
        armor_max=12,
        accuracy=0.2,
        dodge=0.2,
        crit=0.2,
        anticrit=0.2,
        level_required=9,
        requires=Stats(strength=25, endurance=20),
        price=500,
        for_classes=(WARRIOR,),
        shelf=FAN_SHELF,
    ),
    Item(
        "fan_assassin_knife",
        "Складной нож",
        Slot.WEAPON,
        "🔪",
        kind=ItemKind.WEAPON,
        instrumental="складным ножом",
        # Добыча стычки, а стычка десятого уровня: всё, что с неё
        # падает, стоит на её ступени. Числа фанатские — треть сверху
        # над десятой, — а доли трикстерские, как у всего колющего
        agility=4,
        damage_min=14,
        damage_max=31,
        dodge=0.5,
        crit=0.25,
        level_required=10,
        requires=Stats(agility=30),
        price=1500,
        for_classes=(ROGUE,),
        shelf=FAN_SHELF,
    ),
    Item(
        "fan_assassin_polo",
        "Модное поло",
        Slot.SHIRT,
        "👕",
        strength=3,
        agility=3,
        intuition=5,
        hp=30,
        dodge=0.04,
        level_required=10,
        requires=Stats(endurance=18),
        price=1000,
        for_classes=(ASSASSIN, ROGUE),
        shelf=FAN_SHELF,
    ),
    Item(
        "fan_assassin_track_jacket",
        "Лёгкая спортивная куртка",
        Slot.JACKET,
        "🧥",
        strength=3,
        agility=3,
        intuition=5,
        hp=50,
        armor_min=13,
        armor_max=15,
        accuracy=0.35,
        crit=0.55,
        dodge=0.04,
        level_required=10,
        requires=Stats(endurance=18),
        price=1400,
        for_classes=(ASSASSIN, ROGUE),
        shelf=FAN_SHELF,
    ),
    Item(
        "fan_assassin_track_pants",
        "Зауженные модные штаны",
        Slot.PANTS,
        "👖",
        strength=4,
        intuition=4,
        hp=30,
        armor_min=11,
        armor_max=13,
        accuracy=0.3,
        crit=0.45,
        dodge=0.04,
        level_required=10,
        requires=Stats(endurance=18),
        price=1100,
        for_classes=(ASSASSIN, ROGUE),
        shelf=FAN_SHELF,
    ),
    Item(
        "fan_assassin_sneakers",
        "Лёгкие беговые кроссовки",
        Slot.BOOTS,
        "👟",
        intuition=5,
        hp=20,
        armor_min=12,
        armor_max=14,
        crit=0.55,
        anticrit=0.35,
        dodge=0.05,
        level_required=10,
        requires=Stats(endurance=18),
        price=1100,
        for_classes=(ASSASSIN, ROGUE),
        shelf=FAN_SHELF,
    ),
    Item(
        "fan_assassin_cap",
        "Модная кепка",
        Slot.HEAD,
        "🧢",
        intuition=5,
        hp=30,
        armor_min=12,
        armor_max=14,
        accuracy=0.35,
        crit=0.55,
        level_required=10,
        requires=Stats(endurance=18),
        price=1200,
        for_classes=(ASSASSIN, ROGUE),
        shelf=FAN_SHELF,
    ),
    Item(
        "fan_assassin_belt",
        "Компактный тактический пояс",
        Slot.BELT,
        "🥋",
        strength=2,
        intuition=4,
        hp=25,
        armor_min=11,
        armor_max=13,
        accuracy=0.3,
        crit=0.45,
        counter=0.04,
        level_required=10,
        requires=Stats(endurance=18),
        price=1000,
        for_classes=(ASSASSIN, ROGUE),
        shelf=FAN_SHELF,
    ),
    Item(
        "fan_assassin_gloves",
        "Тонкие перчатки",
        Slot.GLOVES,
        "🧤",
        image=art.raid_gear("fan_assassin", "fan_assassin_gloves"),
        strength=3,
        intuition=5,
        hp=15,
        accuracy=0.25,
        crit=0.5,
        level_required=10,
        requires=Stats(endurance=18),
        price=1200,
        for_classes=(ASSASSIN,),
        shelf=FAN_SHELF,
    ),
    Item(
        "fan_assassin_ring",
        "Чёрное кольцо",
        Slot.RING_RIGHT,
        dodge=0.3,
        crit=0.3,
        level_required=9,
        requires=Stats(agility=20, intuition=20),
        price=200,
        for_classes=(ASSASSIN,),
        shelf=FAN_SHELF,
    ),
    Item(
        "fan_assassin_necklace",
        "Шнурок с клыком",
        Slot.NECKLACE,
        intuition=4,
        hp=10,
        armor_min=9,
        armor_max=11,
        crit=0.4,
        anticrit=0.25,
        level_required=9,
        requires=Stats(intuition=25),
        price=500,
        for_classes=(ASSASSIN,),
        shelf=FAN_SHELF,
    ),
    # Линия трикстера: та же лёгкая мода, но собранная под уворот. У
    # ассасина в этом магазине крит, у трикстера — уворот на каждой вещи:
    # оба носят лёгкое, а держат удар по-разному.
    Item(
        "fan_rogue_umbrella",
        "Боевой зонт",
        Slot.WEAPON,
        "☂️",
        kind=ItemKind.WEAPON,
        instrumental="боевым зонтом",
        agility=4,
        damage_min=16,
        damage_max=29,
        dodge=0.5,
        anticrit=0.25,
        level_required=10,
        requires=Stats(agility=30),
        price=1600,
        for_classes=(ROGUE,),
        shelf=FAN_SHELF,
    ),
    Item(
        "fan_rogue_polo",
        "Вязаное поло",
        Slot.SHIRT,
        "👕",
        strength=3,
        agility=5,
        intuition=3,
        hp=30,
        dodge=0.05,
        level_required=10,
        requires=Stats(endurance=18),
        price=1100,
        for_classes=(ROGUE,),
        shelf=FAN_SHELF,
    ),
    Item(
        "fan_rogue_jacket",
        "Лёгкая модная куртка",
        Slot.JACKET,
        "🧥",
        strength=3,
        agility=5,
        intuition=3,
        hp=50,
        armor_min=13,
        armor_max=15,
        dodge=0.55,
        counter=0.35,
        level_required=10,
        requires=Stats(endurance=18),
        price=1500,
        for_classes=(ROGUE,),
        shelf=FAN_SHELF,
    ),
    Item(
        "fan_rogue_track_pants",
        "Спортивные штаны",
        Slot.PANTS,
        "👖",
        strength=4,
        agility=4,
        hp=30,
        armor_min=11,
        armor_max=13,
        dodge=0.45,
        anticrit=0.3,
        level_required=10,
        requires=Stats(endurance=18),
        price=1200,
        for_classes=(ROGUE,),
        shelf=FAN_SHELF,
    ),
    Item(
        "fan_rogue_sneakers",
        "Ретро-кроссовки",
        Slot.BOOTS,
        "👟",
        agility=5,
        hp=20,
        armor_min=12,
        armor_max=14,
        accuracy=0.35,
        dodge=0.55,
        level_required=10,
        requires=Stats(endurance=18),
        price=1200,
        for_classes=(ROGUE,),
        shelf=FAN_SHELF,
    ),
    Item(
        "fan_rogue_cap",
        "Кепка",
        Slot.HEAD,
        "🧢",
        agility=5,
        hp=30,
        armor_min=12,
        armor_max=14,
        dodge=0.55,
        counter=0.35,
        level_required=10,
        requires=Stats(endurance=18),
        price=1300,
        for_classes=(ROGUE,),
        shelf=FAN_SHELF,
    ),
    Item(
        "fan_rogue_belt",
        "Модный пояс",
        Slot.BELT,
        "🥋",
        strength=2,
        agility=4,
        hp=25,
        armor_min=11,
        armor_max=13,
        dodge=0.45,
        anticrit=0.3,
        counter=0.04,
        level_required=10,
        requires=Stats(endurance=18),
        price=1100,
        for_classes=(ROGUE,),
        shelf=FAN_SHELF,
    ),
    Item(
        "fan_rogue_gloves",
        "Модные перчатки",
        Slot.GLOVES,
        "🧤",
        image=art.raid_gear("fan_trickster", "fan_rogue_gloves"),
        strength=3,
        agility=5,
        hp=15,
        accuracy=0.25,
        dodge=0.5,
        counter=0.05,
        level_required=10,
        requires=Stats(endurance=18),
        price=1300,
        for_classes=(ROGUE,),
        shelf=FAN_SHELF,
    ),
    Item(
        "fan_rogue_ring",
        "Узкое кольцо",
        Slot.RING_RIGHT,
        dodge=0.3,
        crit=0.3,
        level_required=9,
        requires=Stats(agility=20, intuition=20),
        price=200,
        for_classes=(ROGUE,),
        shelf=FAN_SHELF,
    ),
    Item(
        "fan_rogue_necklace",
        "Цепочка с подвеской",
        Slot.NECKLACE,
        agility=4,
        hp=10,
        armor_min=9,
        armor_max=11,
        accuracy=0.25,
        dodge=0.4,
        level_required=9,
        requires=Stats(agility=25),
        price=500,
        for_classes=(ROGUE,),
        shelf=FAN_SHELF,
    ),
    # Лёгкий щит трикстера: не доска лидера, а щиток под руку. Брони
    # вдвое меньше, зато он не мешает уворачиваться и сам в уворот
    # добавляет. Блок от него всё равно на три зоны — щит он и есть щит,
    # и этим ценен на гопнике, который иначе дрался с пустой рукой
    Item(
        "fan_rogue_shield",
        "Лёгкий щит",
        Slot.OFFHAND,
        "🛡",
        kind=ItemKind.SHIELD,
        # Подняты по той же причине, что и у доски лидера: щит шулера из
        # клубного сета обходил этот по всем числам, а стоил вдвое меньше
        agility=5,
        hp=35,
        armor_min=12,
        armor_max=15,
        dodge=0.55,
        counter=0.3,
        level_required=10,
        requires=Stats(agility=24),
        price=1300,
        for_classes=(ROGUE,),
        shelf=FAN_SHELF,
    ),
    # ---------- лавка мага: только за звёзды ----------
    Item(
        "lightsaber",
        "Световой меч",
        Slot.WEAPON,
        "🗡",
        kind=ItemKind.WEAPON,
        instrumental="световым мечом",
        # У мага картинка лежит в png: у клинка есть свечение по краям
        image=f"{MAGIC_ART}/lightsaber.png",
        intuition=5,
        damage_min=7,
        damage_max=15,
        dodge=0.35,
        counter=0.25,
        level_required=1,
        requires=Stats(strength=10),
        stars=250,
    ),
    *SET_PIECES,
    *SET_SHIELDS,
    *SET_WEAPONS,
    *SET_HANDS,
    *LADDER_WEAPONS,
    *JEWEL_PIECES,
    *CHIEF_KIT,
    *VCPD_KIT,
    *MILITARY_KIT,
    *CYBER_WEAPONS,
    )
)

CATALOGUE: dict[str, Item] = {item.code: item for item in ITEMS}

# Витрина лавки клуба: по типам вещей в порядке слотов карточки, внутри — от
# простого к дорогому. Вещи из лавки мага сюда не попадают: за кредиты их не
# купить, и висеть на прилавке рядом с кастетом им незачем.
SHOWCASE: tuple[Item, ...] = tuple(
    sorted(
        (
            item
            for item in ITEMS
            if not item.is_magic and item.on_sale and not item.shelf
            and not item.retired
        ),
        key=lambda item: (ALL_SLOTS.index(item.slot), item.level_required, item.price),
    )
)

# Прилавок фанатского магазина: та же раскладка по слотам, но свой товар.
# В витрину клуба он не входит — и потому не тянет за собой ни лестницу
# цен, ни правило «никто не отстаёт больше чем на три уровня»
FAN_ITEMS: tuple[Item, ...] = tuple(
    sorted(
        (item for item in ITEMS if item.shelf == FAN_SHELF and item.on_sale),
        key=lambda item: (ALL_SLOTS.index(item.slot), item.level_required, item.price),
    )
)

# Прилавок ювелира: кольца и ожерелья, и ничего кроме них. Полок здесь
# ровно две — `shop_sections` разложит товар по клеткам сам
JEWEL_ITEMS: tuple[Item, ...] = tuple(
    sorted(
        (item for item in ITEMS if item.shelf == JEWEL_SHELF and item.on_sale),
        key=lambda item: (ALL_SLOTS.index(item.slot), item.level_required, item.price),
    )
)

# Прилавок мага: только за звёзды
MAGIC_ITEMS: tuple[Item, ...] = tuple(
    sorted(
        (item for item in ITEMS if item.is_magic and item.on_sale),
        key=lambda item: item.stars,
    )
)


# Тематические прилавки по именам: у каждого свой товар и своя лестница
SHELVES: dict[str, tuple[Item, ...]] = {
    FAN_SHELF: FAN_ITEMS,
    JEWEL_SHELF: JEWEL_ITEMS,
    # Полка без магазина: с неё берёт только бросок рейда на военную
    # базу. Дома, который ею торгует, в городе нет и не будет — трофей
    # добывают, а не покупают
    CYBER_SHELF: CYBER_WEAPONS,
}


def shelf_of(shelf: str = "") -> tuple[Item, ...]:
    """Товар названного прилавка: пусто — клубная витрина."""
    return SHELVES.get(shelf, SHOWCASE)


def shop_sections(shelf: str = "") -> list[tuple[Slot, tuple[Item, ...]]]:
    """Товары, разложенные по типам — так магазин и показывает их."""
    goods = shelf_of(shelf)
    return [
        (slot, tuple(item for item in goods if item.slot is slot))
        for slot in ALL_SLOTS
    ]


def items_unlocked_at(level: int) -> tuple[Item, ...]:
    """Что открывается ровно на этом уровне."""
    return tuple(item for item in SHOWCASE if item.level_required == level)


def get_item(code: str) -> Item | None:
    return CATALOGUE.get(code)
