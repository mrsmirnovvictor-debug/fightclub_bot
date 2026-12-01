"""Классы бойцов, характеристики и зоны удара."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class Zone(str, Enum):
    """Зона удара / блока. Как в классическом бойцовском клубе — пять зон."""

    HEAD = "head"
    CHEST = "chest"
    BELLY = "belly"
    BELT = "belt"
    LEGS = "legs"

    @property
    def title(self) -> str:
        return ZONE_TITLES[self]

    @property
    def emoji(self) -> str:
        return ZONE_EMOJI[self]

    @property
    def label(self) -> str:
        return f"{self.emoji} {self.title}"

    @property
    def short(self) -> str:
        """Одна буква для кнопки: в три столбца названия целиком не влезают."""
        return ZONE_SHORT[self]


ZONE_TITLES: dict[Zone, str] = {
    Zone.HEAD: "голова",
    Zone.CHEST: "корпус",
    Zone.BELLY: "живот",
    Zone.BELT: "пояс",
    Zone.LEGS: "ноги",
}

ZONE_EMOJI: dict[Zone, str] = {
    Zone.HEAD: "🧠",
    Zone.CHEST: "🫁",
    Zone.BELLY: "🍺",
    Zone.BELT: "🥋",
    Zone.LEGS: "🦵",
}

# Буква на кнопке. Голова и грудь обе на «г», поэтому грудь идёт корпусом:
# на панели важнее, чтобы буквы не путались между собой.
ZONE_SHORT: dict[Zone, str] = {
    Zone.HEAD: "Г",
    Zone.CHEST: "К",
    Zone.BELLY: "Ж",
    Zone.BELT: "П",
    Zone.LEGS: "Н",
}

ZONE_PREPOSITIONAL: dict[Zone, str] = {
    Zone.HEAD: "в голову",
    Zone.CHEST: "в корпус",
    Zone.BELLY: "в живот",
    Zone.BELT: "по поясу",
    Zone.LEGS: "по ногам",
}

# Зоны идут кольцом: за ногами снова начинается голова.
# Блок закрывает только смежные зоны, поэтому порядок здесь — часть правил.
ALL_ZONES: tuple[Zone, ...] = tuple(Zone)

# Сколько зон закрывает блок. Больше не бывает: щитов в клубе нет,
# и три зоны разом не закрывает никто.
BLOCK_WIDTH = 2
# Со щитом в руке блок закрывает три смежные зоны вместо двух
SHIELD_BLOCK_WIDTH = 3


def block_combo(start: Zone, width: int = BLOCK_WIDTH) -> tuple[Zone, ...]:
    """Блок, начинающийся с этой зоны: она и соседние по кольцу."""
    zones = ALL_ZONES
    count = len(zones)
    width = max(1, min(width, count))
    first = zones.index(start)
    return tuple(zones[(first + step) % count] for step in range(width))


def block_combos(width: int = BLOCK_WIDTH) -> tuple[tuple[Zone, ...], ...]:
    """Все допустимые блоки заданной ширины — по одному на каждую зону."""
    return tuple(block_combo(zone, width) for zone in ALL_ZONES)


def block_button(combo: tuple[Zone, ...]) -> str:
    """Надпись на кнопке блока: «🛡 Голова + Корпус».

    Третью зону, которую держит щит, выносим в скобки со значком: её
    закрывает не боец, а вещь, и, сняв щит, он её потеряет.
    """
    if not combo:
        return "🛡 —"
    own = " + ".join(zone.title.capitalize() for zone in combo[:BLOCK_WIDTH])
    extra = combo[BLOCK_WIDTH:]
    if not extra:
        return "🛡 " + own
    return f"🛡 {own} (+{' '.join(zone.title for zone in extra)} 🛡)"


def block_title(combo: tuple[Zone, ...]) -> str:
    """«Голова + грудь» — первая зона с большой буквы, остальные с маленькой."""
    if not combo:
        return "—"
    titles = [combo[0].title.capitalize()]
    titles += [zone.title for zone in combo[1:]]
    return " + ".join(titles)


class Stat(str, Enum):
    STRENGTH = "strength"
    AGILITY = "agility"
    INTUITION = "intuition"
    ENDURANCE = "endurance"

    @property
    def title(self) -> str:
        return STAT_TITLES[self]

    @property
    def emoji(self) -> str:
        return STAT_EMOJI[self]

    @property
    def dative(self) -> str:
        """«к силе», «к проворству» — для фраз вида «+1 к силе»."""
        return STAT_DATIVE[self]

    @property
    def label(self) -> str:
        return f"{self.emoji} {self.title}"


STAT_TITLES: dict[Stat, str] = {
    Stat.STRENGTH: "сила",
    Stat.AGILITY: "проворство",
    Stat.INTUITION: "интуиция",
    Stat.ENDURANCE: "выносливость",
}

# Дательный падеж: прибавку называют «+1 к силе», а не «+1 сила»
STAT_DATIVE: dict[Stat, str] = {
    Stat.STRENGTH: "силе",
    Stat.AGILITY: "проворству",
    Stat.INTUITION: "интуиции",
    Stat.ENDURANCE: "выносливости",
}

STAT_EMOJI: dict[Stat, str] = {
    Stat.STRENGTH: "💪",
    Stat.AGILITY: "🤸",
    Stat.INTUITION: "🔮",
    Stat.ENDURANCE: "🫀",
}

ALL_STATS: tuple[Stat, ...] = tuple(Stat)


@dataclass(frozen=True)
class Stats:
    """Первичные характеристики бойца."""

    strength: int = 0
    agility: int = 0
    intuition: int = 0
    endurance: int = 0

    def get(self, stat: Stat) -> int:
        return getattr(self, stat.value)

    def plus(self, stat: Stat, amount: int = 1) -> "Stats":
        return Stats(**{**self.as_dict(), stat.value: self.get(stat) + amount})

    def merge(self, other: "Stats") -> "Stats":
        return Stats(
            strength=self.strength + other.strength,
            agility=self.agility + other.agility,
            intuition=self.intuition + other.intuition,
            endurance=self.endurance + other.endurance,
        )

    def total(self) -> int:
        return self.strength + self.agility + self.intuition + self.endurance

    def as_dict(self) -> dict[str, int]:
        return {
            "strength": self.strength,
            "agility": self.agility,
            "intuition": self.intuition,
            "endurance": self.endurance,
        }


@dataclass(frozen=True)
class FighterClass:
    """Описание класса бойца: стартовые статы и боевые особенности."""

    code: str
    title: str
    emoji: str
    tagline: str
    description: str
    base_stats: Stats
    # Запаса здоровья у класса нет: он весь стоит на выносливости, по
    # общей для всех цене (`HP_PER_ENDURANCE` в `bot.game.stats`).
    # Класс отличается уроном, уворотом, критом и блоком, а живучесть
    # каждый набирает сам — вкладывая очки
    damage_mult: float = 1.0
    crit_bonus: float = 0.0
    crit_power_bonus: float = 0.0
    dodge_bonus: float = 0.0
    counter_bonus: float = 0.0
    # Профильная характеристика приносит своему классу больше, чем чужому:
    # одно и то же очко силы у воина превращается в больший урон, очко
    # проворства у трикстера — в больший уворот, и так далее.
    damage_gain: float = 1.0
    dodge_gain: float = 1.0
    crit_gain: float = 1.0
    resist_gain: float = 1.0
    # Антикрит — профильная защита танка, и множитель ему нужен тот же,
    # что ассасину на крит. Без него пара держалась только потолком: оба
    # упирались в 45%, разница схлопывалась в ноль, и танк выживал не
    # потому, что терпел, а потому, что выше потолка не пускали обоих.
    # Стоило потолок поднять — и ассасин ушёл вперёд на двадцать пунктов
    anticrit_gain: float = 1.0
    # Своё оружие против своей добычи: ассасину точность против уворота,
    # трикстеру пробивание против сопротивления, танку антикрит против крита.
    # Плоская прибавка держит круг и на первых уровнях, где статы ещё малы.
    accuracy_bonus: float = 0.0
    penetration_bonus: float = 0.0
    anticrit_bonus: float = 0.0
    # Насколько крепко класс держит блок под критическим ударом. Крит,
    # упёршийся в блок, всё равно может его проломить — вот эта доля и
    # вычитается из шанса пробития. Танк держит лучше всех, ассасин хуже
    # всех: он этот удар и наносит.
    block_hold: float = 0.0

    @property
    def label(self) -> str:
        return f"{self.emoji} {self.title}"


WARRIOR = FighterClass(
    code="warrior",
    title="Воин",
    emoji="⚔️",
    tagline="из его силы выходит больше урона",
    description=(
        "Крепкий кулачный боец. Сила у него весит больше, чем у остальных, "
        "а в круге камень-ножницы-бумага он не участвует: можно качаться "
        "ровно, можно уходить в любую крайность. Блок держит крепко — "
        "хуже танка, но лучше прочих."
    ),
    base_stats=Stats(strength=4, agility=3, intuition=3, endurance=4),
    damage_mult=0.9,
    damage_gain=1.33,
    crit_bonus=0.02,
    counter_bonus=0.02,
    block_hold=0.22,
)

ROGUE = FighterClass(
    code="rogue",
    title="Трикстер",
    emoji="🤸",
    tagline="уходит от ударов и находит щели в обороне",
    description=(
        "Скользкий тип. Проворство у него весит больше, чем у остальных: "
        "уходит с линии удара чаще всех, отвечает контрударом и пробивает "
        "чужое сопротивление. Бьёт танка, но сам вязнет против ассасина: "
        "блок у него слабый, и крит его проламывает."
    ),
    base_stats=Stats(strength=3, agility=5, intuition=3, endurance=3),
    # Запас трикстера почти не растёт: очко выносливости даёт ему меньше
    # всех. Зато начинает он не с пустого — иначе на первом уровне, где
    # уворот ещё мал, а вещей на прилавке почти нет, танк просто
    # перебивает его вдвое большим запасом, и круг ломается с самого низа.
    damage_mult=0.91,
    dodge_gain=2.05,
    dodge_bonus=0.25,
    counter_bonus=0.19,
    penetration_bonus=0.08,
    block_hold=0.12,
)

ASSASSIN = FighterClass(
    code="assassin",
    title="Ассасин",
    emoji="🗡️",
    tagline="ловит момент и бьёт насмерть",
    description=(
        "Мастер точного удара. Интуиция у него весит больше, чем у остальных: "
        "огромный шанс крита, страшная критическая мощь и точность, от которой "
        "не увернуться. Его крит и чужой блок проламывает чаще всех — а свой "
        "он держит хуже всех. Бьёт трикстера, но ломается о танка."
    ),
    base_stats=Stats(strength=4, agility=4, intuition=4, endurance=2),
    # Выносливости у ассасина меньше всех, и запас ему добираем плоской
    # прибавкой, а не за очко: иначе к десятому уровню он перестаёт быть
    # хрупким вовсе. Задача скромнее — чтобы он доживал до своего крита
    damage_mult=1.15,
    crit_gain=1.93,
    crit_bonus=0.12,
    crit_power_bonus=0.57,
    # Точность — инструмент ассасина против уворота, и его нога круга
    # держится на ней. Плоских восьми сотых хватало, пока пара «уворот —
    # точность» спорила вычитанием: на первом уровне разница решала
    # бросок целиком. С правилом доли (`dodge_through`) вес плоской
    # прибавки изменился — на первом уровне она против уворота 0.25
    # давала трикстеру 15% ухода, и ассасин брал у него 45% вместо
    # положенных по кругу. Двадцать две сотых возвращают ногу (53%) и
    # почти не трогают верх лестницы, где доли считаются сотнями
    # процентов.
    #
    # Резать трикстеру его плоский уворот было бы вторым решением той
    # же задачи, и оно хуже: 0.25 → 0.18 выпрямляло ногу ассасина, но
    # ломало ногу самого трикстера против танка (53% → 49%). Класс
    # лечится своим инструментом, а не изъятием чужого.
    accuracy_bonus=0.22,
    dodge_bonus=0.02,
    block_hold=0.05,
)

TANK = FighterClass(
    code="tank",
    title="Танк",
    emoji="🛡️",
    tagline="держит удар дольше всех",
    description=(
        "Живая стена. Выносливость у него весит больше, чем у остальных: "
        "запас здоровья, сопротивление урону и антикрит. Блок держит крепче "
        "всех: крит его почти не проламывает. Бьёт ассасина, но не успевает "
        "за трикстером."
    ),
    base_stats=Stats(strength=4, agility=2, intuition=2, endurance=6),
    damage_mult=0.98,
    resist_gain=1.52,
    # Профильная защита танка растёт быстрее, чем профильное нападение
    # ассасина: у того на крит 1.93, у этого на антикрит 2.25. Раньше
    # множителя не было вовсе, и пара держалась не терпением танка, а
    # общим потолком — оба упирались в 45%, и разница схлопывалась в
    # ноль. Потолок подняли, и ассасин ушёл вперёд на двадцать пунктов:
    # круг сломался на шестом, восьмом и десятом уровнях.
    #
    # Плоская прибавка при этом срезана с 0.12 до 0.05, и это не
    # придирка. Множитель и прежняя прибавка вместе делали танка на
    # базовых статах неуязвимым для крита совсем: ассасин не пробивал
    # его ни разу за четыре тысячи разменов. Круг значит «танк чаще
    # выигрывает», а не «у ассасина выключили ремесло», — и теперь крит
    # проходит, а танк всё равно берёт своё.
    # Правило доли (`crit_through`) сменило вес этого множителя. Прежде
    # антикрит вычитался из крита, и на середине лестницы 2.25 хватало,
    # чтобы крит ассасина сходился в ноль. Теперь ноль недостижим — доля
    # всегда что-то оставляет, — и на третьей-четвёртой ступени танк
    # сполз к 50-51% при пороге 55%. 3.6 возвращает ему середину (59% и
    # 57%), а наверху множитель упирается в потолок итога и ничего не
    # меняет: там антикрит танка и так на 4.00
    anticrit_gain=3.6,
    anticrit_bonus=0.05,
    # Танк бьёт редко и несильно, и против трикстера это оборачивалось тем,
    # что он вовсе не мог попасть. Немного точности — единственная прибавка,
    # которая помогает ему ровно против уворота и почти не трогает круг
    accuracy_bonus=0.10,
    block_hold=0.35,
)

FIGHTER_CLASSES: dict[str, FighterClass] = {
    c.code: c for c in (WARRIOR, ROGUE, ASSASSIN, TANK)
}

# Сколько очков боец распределяет при создании персонажа
START_POINTS = 6
# Больше этого в один стат при создании не вложить — чтобы не было вырожденных билдов
START_POINTS_PER_STAT_CAP = 4
# Очки характеристик выдаются за апы — см. bot/game/economy.py


def get_class(code: str) -> FighterClass:
    try:
        return FIGHTER_CLASSES[code]
    except KeyError as exc:  # pragma: no cover - защита от битых данных в БД
        raise ValueError(f"Неизвестный класс бойца: {code!r}") from exc
