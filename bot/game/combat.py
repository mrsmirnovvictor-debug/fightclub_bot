"""Боевой движок: раунд = размен ударами, и очередь решает проворство.

Каждый боец выбирает зону удара для каждого своего оружия и один блок.
Блок закрывает только смежные зоны: две обычно, три со щитом.

Выбор может быть неполным — что боец успел нажать, то и работает: не выбрал
зону удара, значит не бьёт; не выбрал блок, значит стоит открытым. Кто не
нажал ничего, пропускает ход целиком, а три пропуска подряд означают
техническое поражение.

**Первым бьёт проворный.** Его удар считается по живому сопернику, и,
если добил, ответа уже не будет: лежащий не бьёт. В логе его удар стоит
раньше по той же причине — что посчитано раньше, то раньше и рассказано.

**Вровень — бьют одновременно**, обе стороны от состояния на начало
раунда. Это единственный случай, когда оба могут упасть одним разменом,
и единственный, когда бой кончается вничью.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from enum import Enum

from bot.game.injuries import Injury, roll_injury
from bot.game.classes import (
    ALL_ZONES,
    BLOCK_WIDTH,
    SHIELD_BLOCK_WIDTH,
    FighterClass,
    Stats,
    Zone,
    block_combo,
    block_combos,
    get_class,
)
from bot.game.abilities import (
    MAX_ENERGY,
    MAX_PER_TURN,
    Ability,
    Charge,
    Effect,
    Loadout,
    Source,
    energy_gain,
)
from bot.game.equipment import BARE_HANDS, BARE_HANDS_ICON, Equipment, OwnedItem
from bot.game.looks import FEMALE
from bot.game.stats import (
    NO_LIMITS,
    BLOCK_BREAK_CHANCE,
    BLOCK_BREAK_DAMAGE_SHARE,
    COUNTER_DAMAGE_MULT,
    MAX_ACCURACY_TOTAL,
    MAX_ANTICRIT_TOTAL,
    MAX_BLOCK_HOLD,
    MAX_COUNTER_CHANCE,
    MAX_CRIT_CHANCE,
    MAX_CRIT_TOTAL,
    MAX_DODGE_TOTAL,
    MIN_BLOCK_BREAK,
    DerivedStats,
    derive,
)

# С трети боя бойцы начинают уставать и бьют всё больнее — чтобы дуэль не
# превращалась в бесконечное перетягивание блоков. Кривая не абсолютная, а
# растянутая на длину боя: к финальному гонгу удар тяжелее ровно вот на
# столько, а где именно начнётся разгон, считается от лимита ходов. Иначе
# длинный бой к последнему ходу выбивал бы втрое — ту же беду мы уже ловили
# в рейде, когда усталость считали по ударам отряда, а не по волнам.
# Прибавка к финальному гонгу. Была 1.44 — удар к концу боя тяжелел в
# два с половиной раза, и бой сходился на усталости, а не на умении.
# Теперь впятеро медленнее: к последнему ходу удар тяжелее на четверть с
# небольшим, и решает всё-таки размен, а не часы
FATIGUE_TOP = 0.288
# Доля боя, которую бойцы держатся ровно
FATIGUE_CALM_SHARE = 3

# Бой идёт по-боксёрски: ходы собраны в раунды, между раундами перерыв.
# Три хода на раунд — это и есть те самые три минуты, за которые в боксе
# успевают размяться и устать, а заодно ровно столько сообщений, сколько
# Telegram разрешает сказать в группу без пауз посреди боя.
TURNS_PER_ROUND = 3
#
# Дальше два числа, и это больше не потолок боя, а **длина разгона
# усталости**: за столько ходов удар тяжелеет на свои двадцать восемь
# процентов. Дуэль теперь идёт до победы и на этих ходах не кончается —
# но разгон после них не останавливается, а продолжает расти тем же
# шагом. Поэтому бой всё равно конечен: сколько бы ни было брони,
# множитель однажды её перерастёт, и чем дольше бойцы не могут друг
# друга достать, тем быстрее это кончится.
#
# Кулачный бой разгоняется быстрее: он идёт в ветке группы, где Telegram
# считает каждое сообщение, и затягивать его нечем.
MATCH_ROUNDS = 6
# Бой с оружием идёт в карточке: сообщений там нет, зато есть снаряжение
# и способности, которым нужно время, чтобы себя показать.
LONG_ROUNDS = 9
MAX_TURNS = TURNS_PER_ROUND * MATCH_ROUNDS
LONG_TURNS = TURNS_PER_ROUND * LONG_ROUNDS
# Ход, после которого считает судья. Ноль — судьи нет, дерутся до
# победы: так идут все дуэли. Групповой бой и рейд своё число оставили
# (`MAX_BATTLE_ROUNDS`) — там бой прекращает не усталость, а ушедший
# из-за стола боец, и ждать его вечно не станет никто
NO_GONG = 0
# Прежнее имя того же числа — на него смотрит справка и групповой бой
MAX_ROUNDS = MAX_TURNS
# Столько пропусков подряд, и судья засчитывает техническое поражение.
MAX_MISSED_TURNS = 3
# Уворот нельзя сбить точностью в ноль: сколько бы ни было точности,
# у защищающегося остаётся эта надежда уйти с линии удара.
MIN_DODGE_CHANCE = 0.02
# И потолок сверху, чтобы бой не превращался в танцы вокруг трикстера.
# Снимается он тем же выключателем, что и остальные, — NO_LIMITS.
#
# Это последний предохранитель во всей механике, и поднимать его к сотне
# нельзя: уворот здесь считается уже как разница пары, и сотня процентов
# означает бойца, в которого нельзя попасть вовсе. Бой с таким не
# кончается ничем — ни победой, ни поражением.
MAX_DODGE_CHANCE = 1.0 if NO_LIMITS else 0.8
# Броня не может съесть больше этой доли удара: иначе комплект брони делает
# лёгкие классы безвредными, а бой — бесконечным.
MAX_ARMOR_SHARE = 0.6

# Какую долю урона от силы приносит удар второй рукой. Урон своего
# оружия она приносит целиком, а вот силу — вполовину: бьют-то одни и
# те же руки и одно и то же тело, и полный замах во второй руке — это
# второй такой же боец рядом.
#
# Прежде доля была полной, и парный хват давал к выходу за ход почти
# вдвое (+97% на эталонных бойцах): второй удар приносил не только своё
# оружие, но и весь урон от силы по второму разу. Выбора хвата при этом
# не было — парно брали все, кому хватало очков.
#
# Половина — не из головы: с ней парный хват даёт к ходу около +67%, а
# двуручный около +40% (половина сверху написана прямо на вещи). Так и
# стоит лестница: щит прикрывает и урона не даёт, двуручное прибавляет
# половину одной вещью, парно бьёт больше всех и стоит двух вещей в
# руках, очков обоих пулов и щита.
OFFHAND_STRENGTH_SHARE = 0.5


class Outcome(str, Enum):
    SKIP = "skip"  # боец не выбрал зону удара
    BLOCK = "block"  # защитник закрыл зону
    BREAK = "break"  # крит проломил блок
    DODGE = "dodge"  # ушёл с линии удара
    COUNTER = "counter"  # ушёл и ответил
    HIT = "hit"
    CRIT = "crit"


# Какой приём сильнее внутри своей ветки. Нажатых за ход может быть
# несколько, и тогда решает сильнейший — слабые не пропадают даром, они
# просто уступают место
_CRIT_RANK: dict[Effect, int] = {Effect.CRIT: 0, Effect.BREAK: 1, Effect.DOUBLE: 2}


def _DODGE_RANK(ability: Ability) -> int:
    """Уворот с критическим ответом сильнее ответа, ответ — простого ухода."""
    return (1 if ability.counter else 0) + (1 if ability.crit_counter else 0)


class DuelEnd(str, Enum):
    KO = "ko"  # кто-то упал
    DOUBLE_KO = "double_ko"  # упали оба, ничья
    JUDGE = "judge"  # лимит раундов, решение судьи
    TECHNICAL = "technical"  # пропустил слишком много ходов подряд


@dataclass(frozen=True)
class Action:
    """Выбор бойца на ход: куда бьёт каждой рукой и чем закрылся.

    Ударов столько, сколько рук с оружием: одна — один, второе оружие во
    второй руке — два. Блок один на все руки, шириной в две зоны, а со
    щитом — в три.
    """

    attacks: tuple[Zone | None, ...] = ()
    block: tuple[Zone, ...] = ()

    def __post_init__(self) -> None:
        # Одиночный удар пишут и кортежем, и голой зоной: приводим к кортежу
        if isinstance(self.attacks, Zone) or self.attacks is None:
            object.__setattr__(self, "attacks", (self.attacks,))

    @property
    def attack(self) -> Zone | None:
        """Удар основной руки — тот, что был единственным до второй руки."""
        return self.attacks[0] if self.attacks else None

    @property
    def is_empty(self) -> bool:
        """Боец не нажал вообще ничего — пропуск хода."""
        return not any(self.attacks) and not self.block

    def is_complete(self, weapons: int = 1) -> bool:
        chosen = [zone for zone in self.attacks[:weapons] if zone is not None]
        return len(chosen) == weapons and bool(self.block)


# ---------- итоговые доли: своё плюс вещи ----------
#
# Потолки здесь свои, не те, что внутри derive(): там прижимается то, что
# боец набрал характеристиками, а тут — вместе с надетым. Считать это должны
# и карточка, и профиль, и сам ринг, поэтому арифметика лежит в одном месте:
# стоит её продублировать, и карточка начинает обещать одно, а бой — другое.


def total_accuracy(base: float, gear: float) -> float:
    return min(MAX_ACCURACY_TOTAL, base + gear)


def total_anticrit(base: float, gear: float) -> float:
    return min(MAX_ANTICRIT_TOTAL, base + gear)


def total_dodge(base: float, gear: float) -> float:
    return min(MAX_DODGE_TOTAL, base + gear)


def total_crit(base: float, gear: float) -> float:
    return min(MAX_CRIT_TOTAL, base + gear)


def total_counter(base: float, gear: float) -> float:
    return min(MAX_COUNTER_CHANCE, base + gear)


def dodge_through(dodge: float, accuracy: float) -> float:
    """Шанс уйти от удара: доля своего уворота, которую не сбила точность.

    Та же беда, что была у крита, и даже злее. Правило было вычитанием
    (`уворот − точность`), а итоги обеих долей живут на шкале до 400%
    при потолке броска 80%, — и разрыв между ними нигде не опускался
    под потолок. Замер эталонных сборок:

        ступень | уворот трикстера | точность танка | ассасина
             4  |      150%        |      24%       |    49%
             8  |      275%        |      38%       |   108%
            10  |      390%        |      54%       |   213%

    Во всех девяти встречах `уворот − точность` выходило больше 0.8, и
    бросок всегда давал потолок: трикстер уходил от каждого на 80%,
    кто бы перед ним ни стоял. Точность была мертва целиком — 213% у
    ассасина не покупали ему ни одного попадания сверх, ровно как 54% у
    танка. А его нога круга («интуиция ловит уворот точностью») должна
    держаться именно на ней.

    Доля это лечит тем же способом, что и крит:

        уворот × уворот / (уворот + точность)

    На десятой ступени трикстер уходит от ассасина 52%, от воина 60%, от
    танка 70% — круг наконец виден в числах, и вложенное не сгорает ни у
    кого. На первых ступенях разница с прежним правилом в пункты: 7%
    уворота против 5% точности дают 4% вместо нижнего порога 2%.

    Порог и потолок остались на месте: уйти совсем без шанса нельзя
    (`MIN_DODGE_CHANCE`), и гарантированного уворота не бывает.
    """
    if dodge <= 0:
        return MIN_DODGE_CHANCE
    share = min(MAX_DODGE_CHANCE, dodge) * dodge / (dodge + accuracy)
    return min(MAX_DODGE_CHANCE, max(MIN_DODGE_CHANCE, share))


def crit_through(crit: float, anticrit: float) -> float:
    """Шанс крита по сопернику: доля своего крита, которую не съел антикрит.

    **Почему доля, а не вычитание.** Прежде правило было простым:
    `крит − антикрит`. Пока доли были мелкими, оно и работало — на
    первых ступенях 12% против 5% дают 7%, и это честный наклон. Но
    итоги долей живут на шкале до 400% (`MAX_CRIT_TOTAL`), а сам шанс
    крита ограничен 75% (`MAX_CRIT_CHANCE`), и наверху вычитание
    перестаёт быть наклоном:

    * крит 400% против антикрита 400% даёт ноль — ассасин не критует
      танка вовсе, и всё, что танк набрал сверх, не делает ничего;
    * крит 400% против антикрита 65% даёт 335% — бросок проходит
      всегда, то есть ассасин критует трикстера каждым ударом;
    * один предмет с 50% крита двигает разницу на 50 пунктов — две
      трети всей шкалы шанса.

    Это не наклон, а обрыв: правка одной биты переворачивала ногу круга
    с 57% на 13%. Доля обрыв убирает — больше антикрита всегда лучше,
    больше крита всегда лучше, и ни одна сторона не упирается в ноль
    или в гарантию:

        крит × крит / (крит + антикрит)

    Множитель перед долей — свой крит, прижатый потолком шанса: доля
    решает, какую часть своего крита удалось пронести, а потолок — что
    гарантированных критов в игре нет. На первых ступенях новое правило
    почти совпадает с прежним (12% против 5% дают 8,5% вместо 7%), а
    наверху начинает работать: 400% против 400% — 37,5%, против
    восьмисот — 25%, против 65% трикстера — 64,5%.

    Антикрита без крита не бывает: нечего делить, и ответ ноль.
    """
    if crit <= 0:
        return 0.0
    return min(MAX_CRIT_CHANCE, crit) * crit / (crit + anticrit)


def total_block_hold(base: float, gear: float = 0.0) -> float:
    return min(MAX_BLOCK_HOLD, base + gear)


@dataclass
class Fighter:
    """Боец внутри дуэли."""

    user_id: int
    name: str
    fclass: FighterClass
    stats: Stats
    level: int = 1
    hp: int = 0
    missed_turns: int = 0  # пропусков подряд
    damage_dealt: int = 0  # всего нанесено за бой — от этого считается опыт
    equipment: Equipment = field(default_factory=Equipment)
    # Запас здоровья сверх своего: от вещей и от выпитых эликсиров
    extra_hp: int = 0
    # Подписчик: значок у имени судья ставит по этому полю. Хранится сам
    # значок, а не признак подписки: у ступеней он разный — кристалл у
    # PRO, корона у PREMIUM, — и признаком их не различить
    badge: str = ""
    # Лицо — только у нанятых и городской охраны. У игрока его нет: его
    # карточка и так рядом, а в шкалах боя место одно на строку
    picture: str = ""
    # Женский боец. Нужно сцене: женское тело нарисовано одним
    # комплектом на все классы, и выбрать его по классу нельзя
    female: bool = False
    # Приёмы: что выучено, сколько энергии накоплено и что уже нажато.
    # Энергия живёт только внутри боя — в базу она не уходит
    loadout: Loadout = field(default_factory=Loadout)
    # Шкала одна, а кормится тем, в чём силён класс — см. ENERGY_SOURCES
    energy: int = 0
    charges: list[Charge] = field(default_factory=list)
    # Сколько приёмов пущено в дело в этом ходу: больше трёх не дают
    pressed: int = 0
    # Патроны в руках: номер руки → сколько осталось в магазине. Пусто —
    # ещё не стреляли, и магазин полон. Живёт это только внутри боя: в
    # базу патроны не уходят, как и энергия
    ammo: dict[int, int] = field(default_factory=dict)
    # Боевые дела: что боец сделал своими руками — для школы боевых
    # искусств. Копятся по ходу боя, а служба боя их отсюда сливает в
    # базу (`dojo_service.count_deeds`) и этим забирает
    deeds: dict[Source, int] = field(default_factory=dict)
    derived: DerivedStats = field(init=False)

    def __post_init__(self) -> None:
        self.derived = derive(
            self.fclass, self.stats, self.equipment.hp_bonus + self.extra_hp
        )
        if self.hp <= 0:
            self.hp = self.derived.max_hp

    @property
    def max_hp(self) -> int:
        return self.derived.max_hp

    @property
    def alive(self) -> bool:
        return self.hp > 0

    @property
    def hp_percent(self) -> float:
        return self.hp / self.max_hp if self.max_hp else 0.0

    @property
    def gave_up(self) -> bool:
        """Боец молчит столько ходов, что судья вправе остановить бой."""
        return self.missed_turns >= MAX_MISSED_TURNS

    @property
    def accuracy(self) -> float:
        """Точность: проворство плюс проценты с вещей. Сбивает чужой уворот."""
        return total_accuracy(self.derived.accuracy, self.equipment.accuracy)

    @property
    def anticrit(self) -> float:
        """Антикрит: интуиция плюс проценты с вещей. Сбивает чужой крит."""
        return total_anticrit(self.derived.anticrit, self.equipment.anticrit)

    @property
    def resist(self) -> float:
        """Сопротивление урону от выносливости: доля, которую снимает с удара."""
        return self.derived.resist

    @property
    def penetration(self) -> float:
        """Пробивание от проворства: срезает чужое сопротивление."""
        return self.derived.penetration

    def resist_against(self, attacker: "Fighter") -> float:
        """Сколько удастся снять с удара этого соперника: резист минус пробой."""
        return max(0.0, self.resist - attacker.penetration)

    @property
    def dodge(self) -> float:
        """Уворот: проворство плюс проценты с вещей."""
        return total_dodge(self.derived.dodge_chance, self.equipment.dodge)

    @property
    def crit(self) -> float:
        """Шанс крита: интуиция плюс проценты с вещей."""
        return total_crit(self.derived.crit_chance, self.equipment.crit)

    @property
    def counter(self) -> float:
        """Шанс контрудара: проворство плюс проценты с вещей."""
        return total_counter(self.derived.counter_chance, self.equipment.counter)

    @property
    def block_hold(self) -> float:
        """Насколько крепко держится блок под критом. Это свойство класса."""
        return total_block_hold(self.derived.block_hold)

    def block_break_against(self, attacker: "Fighter") -> float:
        """Шанс, что крит этого соперника проломит мой блок."""
        return max(MIN_BLOCK_BREAK, BLOCK_BREAK_CHANCE - self.block_hold)

    def dodge_against(self, attacker: "Fighter") -> float:
        """Шанс увернуться от этого соперника: своя доля против его точности."""
        return dodge_through(self.dodge, attacker.accuracy)

    def crit_against(self, defender: "Fighter") -> float:
        """Шанс крита по этому сопернику: своя доля против его антикрита."""
        return crit_through(self.crit, defender.anticrit)

    def armor_range(self, zone: Zone) -> tuple[int, int]:
        return self.equipment.armor_range(zone)

    @property
    def has_shield(self) -> bool:
        return self.equipment.has_shield

    @property
    def weapons(self) -> tuple[str, ...]:
        """Чем бьёт: по названию на каждую руку с оружием."""
        return self.equipment.weapon_names or (BARE_HANDS,)

    @property
    def attacks_per_round(self) -> int:
        return len(self.weapons)

    @property
    def block_width(self) -> int:
        """Сколько смежных зон закрывает блок.

        Своими руками — две, и класс на это не влияет: разница между
        классами живёт в характеристиках. Третью зону даёт только щит.
        """
        return SHIELD_BLOCK_WIDTH if self.has_shield else BLOCK_WIDTH

    def block_options(self) -> tuple[tuple[Zone, ...], ...]:
        return block_combos(self.block_width)

    @property
    def weapon(self) -> str:
        """Чем бьёт основной рукой. Без оружия — кулаком."""
        return self.equipment.weapon_name or BARE_HANDS

    @property
    def weapon_icon(self) -> str:
        return self.equipment.weapon_icon or BARE_HANDS_ICON

    @property
    def weapon_icons(self) -> tuple[str, ...]:
        """Значки рук — по столбцу ударов на каждую."""
        return self.equipment.weapon_icons or (BARE_HANDS_ICON,)

    # ---------- приёмы ----------

    def gain_energy(self, amount: int) -> None:
        """Накопить энергию. Выше потолка шкала не растёт."""
        self.energy = min(MAX_ENERGY, self.energy + amount)

    def earn(self, source: Source) -> None:
        """Начислить за событие по рецепту своего класса."""
        self.gain_energy(energy_gain(self.fclass.code, source, self.has_shield))

    def did(self, source: Source) -> None:
        """Записать дело в память боя — для школы боевых искусств.

        Энергию класс получает только за своё (`ENERGY_SOURCES`), а дело
        записывается любое: воин, который учится увороту трикстера, иначе
        не набрал бы на него ни одного.
        """
        self.deeds[source] = self.deeds.get(source, 0) + 1

    @property
    def out_of_turns(self) -> bool:
        """Норма приёмов на ход выбрана."""
        return self.pressed >= MAX_PER_TURN

    def shots_left(self, hand: int = 0) -> int:
        """Сколько патронов в этой руке. Ноль — или пусто, или не оружие."""
        owned = self.equipment.hand(hand)
        if owned is None or not owned.item.is_firearm:
            return 0
        return self.ammo.get(hand, owned.item.shots)

    def firearm(self, hand: int = 0):
        """Огнестрел в этой руке, пока в нём есть патроны. Иначе None."""
        owned = self.equipment.hand(hand)
        if owned is None or not owned.item.is_firearm:
            return None
        return owned.item if self.shots_left(hand) > 0 else None

    def spend_shot(self, hand: int = 0) -> str:
        """Потратить патрон. Вернёт название взятого взамен оружия.

        Патрон уходит на всякую попытку выстрела — и на промах тоже:
        пуля вылетела. Кончился магазин — боец берёт то, что записано у
        оружия в `spent_into`, и дальше дерётся им. Возвращается при
        этом название нового оружия, чтобы судья мог об этом сказать;
        пустая строка — ничего не изменилось.
        """
        gun = self.firearm(hand)
        if gun is None:
            return ""
        left = self.shots_left(hand) - 1
        self.ammo[hand] = max(0, left)
        if left > 0:
            return ""
        return self._draw_instead(hand, gun)

    def _draw_instead(self, hand: int, gun) -> str:
        """Переложить в руку то, чем боец дерётся после последнего патрона."""
        from bot.content.items import CATALOGUE

        owned = self.equipment.hand(hand)
        drawn = CATALOGUE.get(gun.spent_into) if gun.spent_into else None
        if owned is None or owned.slot is None or drawn is None:
            return ""
        self.equipment.items[owned.slot] = OwnedItem(
            item=drawn, id=owned.id, slot=owned.slot, wear=owned.wear
        )
        # Запас здоровья пересчитывать нельзя: боец не лечится и не
        # калечится от того, что переложил оружие. Поэтому доли и урон
        # берутся заново, а здоровье остаётся тем, какое было
        was = self.hp
        self.derived = derive(
            self.fclass, self.stats, self.equipment.hp_bonus + self.extra_hp,
        )
        self.hp = min(was, self.max_hp)
        return drawn.title

    def can_use(self, code: str) -> bool:
        """Хватает ли энергии и выучен ли приём. Мёртвый не может ничего."""
        if not self.alive or code not in self.loadout or self.out_of_turns:
            return False
        if any(charge.ability.code == code for charge in self.charges):
            return False  # эта заготовка уже лежит и ждёт своего момента
        return self.energy >= self.loadout.cost_of(code)

    def use(self, code: str) -> Charge:
        """Нажать приём: списать энергию и положить заготовку.

        Мгновенные приёмы (лечение) заготовкой тоже становятся — их
        разбирает тот, кто знает про союзников: в дуэли это раунд, в
        групповом бою служба боя.
        """
        if code not in self.loadout:
            raise ValueError(f"Приём {code} не выучен")
        # Порядок проверок — от общего к частному: норма на ход и смерть
        # отменяют приём целиком, и говорить про энергию тогда незачем
        if not self.alive:
            raise ValueError("Мёртвый боец приёмов не применяет.")
        if self.out_of_turns:
            raise ValueError(
                f"Приёмы на этот ход кончились: их пускают в дело "
                f"не больше {MAX_PER_TURN} за ход."
            )
        if any(charge.ability.code == code for charge in self.charges):
            raise ValueError("Этот приём уже наготове и ждёт своего момента.")
        cost = self.loadout.cost_of(code)
        if self.energy < cost:
            raise ValueError(
                f"Не хватает энергии: нужно {cost}, а накоплено {self.energy}."
            )
        from bot.content.abilities import CATALOGUE

        self.energy -= cost
        self.pressed += 1
        charge = Charge(ability=CATALOGUE[code], tier=self.loadout.tier_of(code))
        self.charges.append(charge)
        return charge

    def charged(self, *effects: Effect) -> Charge | None:
        """Есть ли нажатая заготовка с одним из этих эффектов."""
        for charge in self.charges:
            if charge.ability.effect in effects:
                return charge
        return None

    def charged_all(self, *effects: Effect) -> list[Charge]:
        """Все заготовки этих видов — их эффекты складываются."""
        return [
            charge for charge in self.charges if charge.ability.effect in effects
        ]

    def spend_charge(self, charge: Charge) -> Ability:
        """Снять заготовку: она сработала и больше не ждёт."""
        self.charges.remove(charge)
        return charge.ability

    def heal_by(self, share: float) -> int:
        """Вернуть себе долю запаса. Отдаёт, на сколько поднялось здоровье."""
        if not self.alive:
            return 0
        before = self.hp
        self.hp = min(self.max_hp, self.hp + int(round(self.max_hp * share)))
        return self.hp - before

    @classmethod
    def from_player(cls, player, armed: bool = True) -> "Fighter":
        """Собрать бойца из записи игрока: здоровье — то, что успело затянуться.

        В кулачном бою вещи остаются в раздевалке: ни оружия, ни брони, ни
        прибавок — спорят голые характеристики. Здоровье при этом урезается
        по новому потолку, иначе боец вышел бы на ринг с чужим запасом.

        Выпитое — другое дело: эликсир в раздевалке не оставишь, поэтому его
        прибавка идёт с бойцом на ринг в любом режиме.
        """
        equipment = player.equipment if armed else Equipment()
        effect_stats = getattr(player, "effect_stats", None) or Stats()
        stats = player.stats if armed else player.base_stats.merge(effect_stats)
        fighter = cls(
            user_id=player.user_id,
            name=player.nickname,
            fclass=get_class(player.class_code),
            stats=stats,
            level=player.level,
            equipment=equipment,
            extra_hp=getattr(player, "effect_hp", 0),
            badge=str(getattr(player, "badge", "") or ""),
            female=str(getattr(player, "sex", "") or "") == FEMALE,
        )
        fighter.hp = max(1, min(player.current_hp(), fighter.max_hp))
        # Приёмы боец приносит с собой, а энергию — нет: она копится с нуля
        # в каждом бою. Слоты копируем, чтобы бой не менял запись игрока
        learned = getattr(player, "loadout", None)
        if learned is not None:
            fighter.loadout = Loadout(slots=dict(learned.slots))
        return fighter


@dataclass
class Strike:
    """Результат одного удара."""

    attacker_id: int
    defender_id: int
    zone: Zone | None
    outcome: Outcome
    # Что защищающийся закрывал в этот ход. Нужно не бою, а разбору: по
    # логу видно, куда били, но не видно, чего ждали, — а привычки бойца
    # читаются именно по блокам
    block: tuple[Zone, ...] = ()
    weapon: str = BARE_HANDS
    damage: int = 0
    counter_damage: int = 0
    armor: int = 0  # сколько сняла броня зоны
    absorbed: int = 0  # сколько всего съели выносливость и броня
    missed_turn: bool = False  # боец не нажал вообще ничего
    # Приёмы, сработавшие на этом ударе: свой у атакующего, чужой у
    # защищающегося. По ним судья и рассказывает, что произошло
    ability: str = ""  # приём атакующего
    defence_ability: str = ""  # приём защищающегося
    # Все приёмы этого удара — боец и код. В строке судьи приём один:
    # крит занимает её собой, и прибавка к урону в неё уже не попадает.
    # А вторая половина приёма десятой ступени не должна зависеть от
    # того, нашлось ли ему место в строке, — она считается отсюда
    fired: tuple[tuple[int, str], ...] = ()
    defender_hp_after: int = 0
    attacker_hp_after: int = 0


@dataclass
class RoundResult:
    number: int
    strikes: list[Strike]
    hp_after: dict[int, int]
    # Здоровье на начало хода. Обратно из остатка его не восстановить:
    # остаток обрезан нулём, и добитому бойцу сложение вернуло бы
    # здоровье, которого у него не было. Нужно тому, кто показывает ход
    # по шагам, — а не одним итогом
    hp_before: dict[int, int] = field(default_factory=dict)
    # Как считался размен: «подряд» — проворный бил первым, «разом» —
    # проворство вровень и оба удара считались от начала хода. Решает
    # это движок, и пересчитывать очередь на стороне экрана нельзя:
    # у проворства тут единственный источник правды
    simultaneous: bool = False
    finished: bool = False
    winner_id: int | None = None
    end_reason: DuelEnd | None = None
    # Кого и как покалечило этим раундом: боец → травма. Бросок делает
    # сам движок — у него и кости, и добивающий удар, — а хранит травму
    # уже служба боя
    injuries: dict[int, Injury] = field(default_factory=dict)


def boxing_round(turn: int) -> int:
    """В каком раунде идёт этот ход. Ходы считаются с единицы."""
    return (turn - 1) // TURNS_PER_ROUND + 1


def turn_in_round(turn: int) -> int:
    """Который это удар внутри своего раунда: первый, второй или третий."""
    return (turn - 1) % TURNS_PER_ROUND + 1


def round_is_over(turn: int) -> bool:
    """Последний ход раунда — после него бойцов разводят по углам."""
    return turn % TURNS_PER_ROUND == 0


def fatigue_calm(limit: int = MAX_TURNS) -> int:
    """До какого хода бойцы держатся ровно — треть отпущенного боя."""
    return max(1, limit // FATIGUE_CALM_SHARE)


def fatigue_multiplier(turn: int, limit: int = MAX_TURNS) -> float:
    """Множитель урона на этом ходу: под конец боя бойцы «раскрываются».

    Разгон растянут на длину боя, поэтому и короткая дуэль, и длинный бой с
    оружием приходят к финальному гонгу с одинаково тяжёлым ударом.
    """
    calm = fatigue_calm(limit)
    step = FATIGUE_TOP / max(1, limit - calm)
    return 1.0 + max(0, turn - calm) * step


def random_action(fighter: Fighter, rng: random.Random | None = None) -> Action:
    """Полный случайный выбор — для симуляций и тестов."""
    rng = rng or random
    return Action(
        attacks=tuple(rng.choice(ALL_ZONES) for _ in fighter.weapons),
        block=rng.choice(fighter.block_options()),
    )


# Пока здоровье выше этой доли, лечебный приём боец не трогает. Нажатый
# на полном здоровье, он вылечил бы ноль и сгорел зря: цена списывается
# нажатием, а не исцелением
HEAL_FLOOR = 0.9


def npc_press(fighter: Fighter) -> list[str]:
    """Какие приёмы нажимает боец без кнопок. Отдаёт нажатое.

    **Жмёт при первой возможности.** У бойца нет ни глаз, ни расчёта:
    своего ума ему не пишут нарочно — отряд должен помогать хозяину, а
    не играть за него. Накопилось на приём — пускает в дело.

    **Кроме лечения.** Его он бережёт, пока здоровье почти целое:
    нажатый на полном, оно вылечило бы ноль и сгорело бы впустую.
    Правило идёт от действия приёма, а не от класса: лечит у танка
    классовый, но завтра лечебный может достаться кому угодно, и
    второе такое же правило разошлось бы с первым.
    """
    from bot.content.abilities import CATALOGUE

    pressed: list[str] = []
    for code in list(fighter.loadout.slots):
        if not fighter.can_use(code):
            continue
        ability = CATALOGUE.get(code)
        if ability is None:  # pragma: no cover - приём стёрли из каталога
            continue
        if ability.heal and fighter.hp > fighter.max_hp * HEAL_FLOOR:
            continue
        fighter.use(code)
        pressed.append(code)
    return pressed


def npc_action(fighter: Fighter, rng: random.Random | None = None) -> Action:
    """Ход того, у кого нет кнопок: сперва приём, потом удар и блок.

    Один вход на все службы, где ходят не игроки: рейд, групповой бой,
    ограбление и точки города. Разойдись они — боец отряда в рейде
    дрался бы иначе, чем на точке, и объяснить это было бы нечем.
    """
    npc_press(fighter)
    return random_action(fighter, rng)


def validate_action(action: Action, fighter: Fighter) -> None:
    """Неполный выбор допустим, чужие блоки — нет."""
    if action.block and action.block not in fighter.block_options():
        raise ValueError(
            f"Блок должен закрывать {fighter.block_width} смежные зоны"
        )


def by_quickness(
    first: Fighter, second: Fighter, tiebreak: int | None = None
) -> tuple[Fighter | None, Fighter | None]:
    """Кто бьёт первым: у кого проворство выше. Вровень — решает `tiebreak`.

    Проворство решает не только уворот и контрудар, но и очередь: в
    размене первым считается удар проворного, и, если он добил, ответа
    уже не будет — лежащий не бьёт.

    `tiebreak` — номер бойца, который бьёт первым при равном проворстве.
    Его приносит служба боя: на равных ногах очередь решает тот, кто
    раньше нажал. Прежде такой размен считался одновременным, и боец,
    упавший от первого удара, всё равно успевал ответить — на экране это
    выглядело так, будто мёртвый встал и ударил.

    Никого не названо — бьют одновременно, обе стороны от состояния на
    начало раунда: так считают бои, где нажимать некому (рейд, босс,
    прогон баланса). Это единственный случай, когда оба могут упасть
    одним разменом, а бой — кончиться вничью.
    """
    if first.stats.agility == second.stats.agility:
        if tiebreak == first.user_id:
            return first, second
        if tiebreak == second.user_id:
            return second, first
        return None, None
    if first.stats.agility > second.stats.agility:
        return first, second
    return second, first


def _one_side(
    attacker: Fighter,
    defender: Fighter,
    action: Action,
    defender_action: Action,
    round_number: int,
    rng: random.Random,
    limit: int,
) -> list[Strike]:
    """Удары одного бойца — и их урон, применённый сразу.

    Сразу — потому что следующим считается ответ, и считать его надо
    по тому, что от бойца осталось, а не по тому, с чем он входил в
    раунд. Отсюда же и очередь в логе: что посчитано раньше, то раньше
    и рассказано.
    """
    strikes = strikes_of(
        attacker, defender, action, defender_action, round_number, rng, limit
    )
    dealt = sum(one.damage for one in strikes)
    back = sum(one.counter_damage for one in strikes)
    defender.hp = max(0, defender.hp - dealt)
    attacker.hp = max(0, attacker.hp - back)
    attacker.damage_dealt += dealt
    defender.damage_dealt += back
    return strikes


def strikes_of(
    attacker: Fighter,
    defender: Fighter,
    action: Action,
    defender_action: Action,
    round_number: int,
    rng: random.Random,
    limit: int = MAX_TURNS,
) -> list[Strike]:
    """Все удары одного бойца за ход — по одному на руку с оружием."""
    weapons = attacker.weapons
    zones = list(action.attacks) + [None] * (len(weapons) - len(action.attacks))
    strikes = [
        strike_of(
            attacker,
            defender,
            zones[index],
            weapon,
            index,
            defender_action,
            round_number,
            rng,
            missed_turn=action.is_empty and index == 0,
            limit=limit,
        )
        for index, weapon in enumerate(weapons)
    ]
    # Пропуск хода судья отмечает одной строкой, а не по разу на каждую руку
    return strikes[:1] if action.is_empty else strikes


def strike_of(
    attacker: Fighter,
    defender: Fighter,
    zone: Zone | None,
    weapon: str,
    hand: int,
    defender_action: Action,
    round_number: int,
    rng: random.Random,
    missed_turn: bool = False,
    limit: int = MAX_TURNS,
) -> Strike:
    """Один удар одной рукой — и, если это был выстрел, минус патрон.

    Патрон тратится на любую попытку: дошло, ушло в блок, ушло в уворот —
    пуля всё равно вылетела. Считается он после удара, а не до: урон
    выстрела берётся с того же оружия, и, списав патрон раньше, мы
    стреляли бы уже из пустого.
    """
    strike = _resolve_strike(
        attacker, defender, zone, weapon, hand, defender_action,
        round_number, rng, missed_turn, limit,
    )
    if zone is not None:
        attacker.spend_shot(hand)
    return strike


def _resolve_strike(
    attacker: Fighter,
    defender: Fighter,
    zone: Zone | None,
    weapon: str,
    hand: int,
    defender_action: Action,
    round_number: int,
    rng: random.Random,
    missed_turn: bool = False,
    limit: int = MAX_TURNS,
) -> Strike:
    """Один удар одной рукой."""
    strike = Strike(
        attacker_id=attacker.user_id,
        defender_id=defender.user_id,
        zone=zone,
        outcome=Outcome.SKIP,
        block=tuple(defender_action.block),
        weapon=weapon,
        missed_turn=missed_turn,
    )
    if zone is None:
        return strike

    # Порядок, в котором приёмы вмешиваются в удар, важен, и потому он
    # здесь один на всех и написан явно:
    #
    #   1. блок — «Пролом» ломает его наверняка;
    #   2. уворот — «Проворность» уводит с линии удара наверняка;
    #   3. крит — «Критический удар» и родня делают его без броска;
    #   4. урон — «Сильный удар» и родня добавляют своё;
    #   5. «Парирование» обнуляет то, что всё-таки дошло.
    #
    # Заготовка, чей момент не настал, остаётся висеть: ушедший в блок удар
    # не тратит «Проворность», а непрошедший — «Сильный удар».
    # За ход можно пустить в дело до трёх приёмов, и работают они вместе:
    # прибавки к урону складываются, а из приёмов одной ветки срабатывает
    # сильнейший — и снимаются все, за них уже заплачено
    breaker = attacker.charged(Effect.BREAK)

    if zone in defender_action.block:
        strike.outcome = Outcome.BLOCK
        # Классический порядок: сначала блок, потом крит, потом пробитие.
        # Удар, который должен был стать критическим, упирается в блок не
        # насмерть — с какой-то вероятностью он этот блок проламывает.
        crit = rng.random() < attacker.crit_against(defender)
        broke = crit and rng.random() < defender.block_break_against(attacker)
        if breaker is not None:
            # «Пролом» на то и придуман, чтобы не спрашивать бросок
            strike.ability = attacker.spend_charge(breaker).code
            strike.fired += ((attacker.user_id, strike.ability),)
            broke = True
        if broke:
            strike.outcome = Outcome.BREAK
            # Проходит ровно половина потолка — и всё. Ни выносливость, ни
            # броня зоны её больше не режут: свою долю защита уже отработала
            # тем, что блок вообще был. Иначе «половина максимального урона»
            # доходила бы до тела слабее обычного попадания.
            broken = (
                _max_damage(attacker, round_number, hand, limit)
                * BLOCK_BREAK_DAMAGE_SHARE
            )
            strike.damage = max(1, int(round(broken)))
            _apply_parry(strike, defender)
        return strike

    # Уворот: та же логика, что у крита. «Коварство» сильнее «Хитрости»,
    # «Хитрость» сильнее «Проворности» — работает лучшее, снимается всё
    evasions = defender.charged_all(Effect.DODGE, Effect.COUNTER)
    evasion = (
        max(evasions, key=lambda one: _DODGE_RANK(one.ability)) if evasions else None
    )
    dodged = rng.random() < defender.dodge_against(attacker)
    if evasion is not None:
        for charge in evasions:
            defender.spend_charge(charge)
            strike.fired += ((defender.user_id, charge.ability.code),)
        strike.defence_ability = evasion.ability.code
        dodged = True
    if dodged:
        strike.outcome = Outcome.DODGE
        # Контрудар: своим броском или обещанный приёмом
        promised = evasion.ability if evasion is not None else None
        answers = (promised is not None and promised.counter) or (
            rng.random() < defender.counter
        )
        if answers:
            counter = (
                _roll_damage(defender, round_number, rng, hand=0, limit=limit)
                * COUNTER_DAMAGE_MULT
            )
            if promised is not None and promised.crit_counter:
                counter *= defender.derived.crit_power
            # Контрудар прилетает не в выбранную зону, поэтому броню не трогает —
            # только сопротивление от выносливости.
            counter *= 1.0 - attacker.resist_against(defender)
            strike.counter_damage = max(1, int(round(counter)))
            strike.outcome = Outcome.COUNTER
        return strike

    damage = _roll_damage(attacker, round_number, rng, hand, limit)

    # Крит: свой бросок или обещанный приёмом. «Пролом» дожил сюда, если
    # соперник эту зону не закрывал, — тогда он работает как крит.
    # Нажатых приёмов этой ветки может быть несколько: снимаем все, а
    # работает сильнейший — удвоение сильнее пролома, пролом сильнее крита
    sharp = attacker.charged_all(Effect.CRIT, Effect.DOUBLE)
    if breaker is not None and breaker not in sharp:
        sharp.append(breaker)
    if sharp:
        best = max(sharp, key=lambda one: _CRIT_RANK[one.ability.effect])
        for charge in sharp:
            attacker.spend_charge(charge)
            strike.fired += ((attacker.user_id, charge.ability.code),)
        strike.ability = best.ability.code
        strike.outcome = Outcome.CRIT
        damage *= attacker.derived.crit_power
        if best.ability.effect is Effect.DOUBLE:
            damage *= 2
    elif rng.random() < attacker.crit_against(defender):
        strike.outcome = Outcome.CRIT
        damage *= attacker.derived.crit_power
    else:
        strike.outcome = Outcome.HIT

    # Пуля в упор: броня и выносливость её не держат. Доля записана на
    # самом оружии (`crit_pierce`), и работает она только на крите —
    # обычное попадание защита режет как всегда
    gun = attacker.firearm(hand)
    pierce = (
        gun.crit_pierce
        if gun is not None and strike.outcome is Outcome.CRIT
        else 0.0
    )

    # Прибавки складываются: три удара по нарастающей дадут сумму, а не
    # самый крупный из них. Ложатся они до брони и выносливости — как
    # обычный урон, а не поверх защиты: иначе «плюс пятнадцать» доходил бы
    # до тела целее, чем сам удар
    bonuses = attacker.charged_all(Effect.DAMAGE)
    for charge in bonuses:
        damage += attacker.spend_charge(charge).damage
        strike.fired += ((attacker.user_id, charge.ability.code),)
    if bonuses:
        # Приём в строке удара один, и крит её уже занял: тогда называем
        # самую крупную прибавку — она заметнее
        strike.ability = strike.ability or max(
            bonuses, key=lambda one: one.ability.damage
        ).ability.code

    _land_damage(strike, damage, attacker, defender, zone, rng, pierce)
    _apply_parry(strike, defender)
    return strike


def _apply_parry(strike: Strike, defender: Fighter) -> None:
    """«Парирование»: дошедший удар не наносит урона вовсе.

    Стоит последним и после брони не случайно: приём обещает ноль урона
    независимо от того, крит это или пробитый блок, — значит и снимать он
    должен уже посчитанное, а не влезать в середину расчёта.
    """
    if not strike.damage:
        return
    shield = defender.charged(Effect.PARRY)
    if shield is None:
        return
    strike.defence_ability = defender.spend_charge(shield).code
    strike.fired += ((defender.user_id, strike.defence_ability),)
    strike.absorbed += strike.damage
    strike.damage = 0


def _land_damage(
    strike: Strike,
    damage: float,
    attacker: Fighter,
    defender: Fighter,
    zone: Zone,
    rng: random.Random,
    pierce: float = 0.0,
) -> None:
    """Довести удар до тела: выносливость и броня той зоны, куда пришёлся.

    Пробитый блок идёт этой же дорогой: он проломил защиту рук, но не
    доспех на зоне и не выносливость соперника.
    """
    before = damage
    # Пробитие: доля, которую защита не держит вовсе. У обычного удара
    # его нет, у выстрела в упор — есть, и на эту долю броня с
    # выносливостью просто не считаются. Иначе крит из пистолета
    # доходил бы до тела слабее, чем обещано: потолки защиты (половина
    # от выносливости и три пятых от остатка — бронёй) срезают любой
    # урон на четыре пятых, какой бы крупный он ни был
    share = max(0.0, min(1.0, pierce))
    through = damage * share
    damage -= through
    damage *= 1.0 - defender.resist_against(attacker)
    armor = min(defender.equipment.roll_armor(zone, rng), damage * MAX_ARMOR_SHARE)
    strike.armor = int(round(armor))
    damage -= armor
    strike.damage = max(1, int(round(damage + through)))
    strike.absorbed = max(0, int(round(before)) - strike.damage)


def _roll_damage(
    fighter: Fighter,
    round_number: int,
    rng: random.Random,
    hand: int = 0,
    limit: int = MAX_TURNS,
) -> float:
    """Урон от силы плюс урон оружия, всё вместе растёт от усталости.

    Класс влияет и на оружие: одну и ту же биту воин проворачивает лучше,
    чем танк. Иначе плоский урон оружия стирал бы разницу между классами —
    у того, кто бьёт слабо, прибавка весит вдвое больше.
    """
    gun = fighter.firearm(hand)
    if gun is not None:
        # Выстрел считается сам по себе: силой пулю не разгоняют, и
        # класс её не «проворачивает» лучше. На оружии написано
        # 150–200 — столько и прилетает, и ничего сверху
        raw = float(fighter.equipment.roll_weapon_damage(hand, rng))
    else:
        own = rng.randint(fighter.derived.damage_min, fighter.derived.damage_max)
        if hand:
            own *= OFFHAND_STRENGTH_SHARE
        weapon = fighter.equipment.roll_weapon_damage(hand, rng)
        raw = own + weapon * fighter.fclass.damage_mult
    return raw * fatigue_multiplier(round_number, limit)


def _max_damage(
    fighter: Fighter, round_number: int, hand: int = 0, limit: int = MAX_TURNS
) -> float:
    """Самое большое, что этот боец может выбить этим оружием в этом раунде.

    От него берётся половина, когда крит проламывает блок: пробитие не
    бросок, а фиксированная доля потолка — иначе редкое событие ещё и
    рулеткой решало бы, стоило ли оно того.
    """
    weapon = fighter.equipment.weapon_damage_max(hand)
    if fighter.firearm(hand) is not None:
        raw = float(weapon)
    else:
        own = fighter.derived.damage_max
        if hand:
            own *= OFFHAND_STRENGTH_SHARE
        raw = own + weapon * fighter.fclass.damage_mult
    return raw * fatigue_multiplier(round_number, limit)


def resolve_round(
    first: Fighter,
    first_action: Action,
    second: Fighter,
    second_action: Action,
    round_number: int,
    rng: random.Random | None = None,
    limit: int = MAX_TURNS,
    gong: int | None = None,
    tiebreak: int | None = None,
) -> RoundResult:
    """Посчитать раунд и применить урон. Меняет hp и счётчики пропусков.

    `limit` — длина разгона усталости: за столько ходов удар тяжелеет на
    свои двадцать восемь процентов. Кулачный бой разгоняется быстрее боя
    с оружием, поэтому число идёт сюда, а не берётся из модуля. Разгон
    на нём не кончается: дальше множитель растёт тем же шагом.

    `gong` — ход, после которого считает судья. `NO_GONG` (ноль) значит,
    что судьи нет и дерутся до победы: так идут все дуэли. Не названный
    вовсе — старое поведение, когда разгон и потолок были одним числом;
    на нём держится групповой бой и рейд.

    `tiebreak` — кто бьёт первым, если проворство вровень. Это номер
    того, кто раньше нажал: очередь в таком размене решает рука, а не
    кость. Без него равный размен считается одновременным — см.
    `by_quickness`.
    """
    rng = rng or random

    for fighter, action in ((first, first_action), (second, second_action)):
        if action.is_empty:
            fighter.missed_turns += 1
        else:
            fighter.missed_turns = 0

    fighters = {first.user_id: first, second.user_id: second}
    # Здоровье на начало раунда запоминаем до того, как применим урон:
    # по нему судья и рассказывает ход. Обратно из остатка его не
    # восстановить — остаток обрезан нулём
    before = {user_id: fighter.hp for user_id, fighter in fighters.items()}

    quick, slow = by_quickness(first, second, tiebreak)
    if quick is None:
        # Проворство вровень — бьют одновременно, обе стороны от
        # состояния на начало раунда. Это единственный случай, когда
        # возможен взаимный нокаут, а значит и ничья
        strikes = strikes_of(
            first, second, first_action, second_action,
            round_number, rng, limit,
        ) + strikes_of(
            second, first, second_action, first_action,
            round_number, rng, limit,
        )
        damage_taken = {first.user_id: 0, second.user_id: 0}
        for strike in strikes:
            damage_taken[strike.defender_id] += strike.damage
            damage_taken[strike.attacker_id] += strike.counter_damage
        for user_id, damage in damage_taken.items():
            fighters[user_id].hp = max(0, fighters[user_id].hp - damage)
        first.damage_dealt += damage_taken[second.user_id]
        second.damage_dealt += damage_taken[first.user_id]
    else:
        # Проворный бьёт первым, и бьёт по живому. Вырубил — ответа нет:
        # лежащий не отвечает, и в логе его удара не появится
        moves = {first.user_id: first_action, second.user_id: second_action}
        strikes = _one_side(
            quick, slow, moves[quick.user_id], moves[slow.user_id],
            round_number, rng, limit,
        )
        if slow.alive:
            strikes += _one_side(
                slow, quick, moves[slow.user_id], moves[quick.user_id],
                round_number, rng, limit,
            )

    _fill_running_hp(strikes, before)
    _fill_energy(strikes, fighters)
    # Норма приёмов на ход выбирается заново каждый раунд. Заготовки при
    # этом остаются: они ждут своего момента, а не конца раунда
    first.pressed = second.pressed = 0

    result = RoundResult(
        number=round_number,
        strikes=strikes,
        hp_after={first.user_id: first.hp, second.user_id: second.hp},
        hp_before=dict(before),
        simultaneous=quick is None,
        injuries=_fill_injuries(strikes, fighters, rng),
    )
    _apply_ending(result, first, second, limit if gong is None else gong)
    return result


@dataclass
class GroupEcho:
    """Вторая половина приёма десятой ступени: то, что летит мимо пары.

    Приём этой ступени бьёт не только по сопернику: «Массовый удар»
    достаёт остальных противников, «Бог обмана» и «Призыв к крови» кладут
    заготовку союзникам, «Мастер жизни» их лечит. Сам движок про состав
    отряда не знает — стороны ему приносит служба боя, а он отвечает, кого
    и на сколько задело.

    Служб этих четыре, и зовут движок все: групповой бой, рейд,
    ограбление и штурм точки. Приём покупали один раз, а не отдельно на
    каждую драку, — значит, и работать он обязан во всех.
    """

    owner_id: int
    ability: Ability
    splashed: dict[int, int] = field(default_factory=dict)  # id → урон
    healed: dict[int, int] = field(default_factory=dict)  # id → сколько вернулось
    blessed: tuple[int, ...] = ()  # кому легла заготовка
    fallen: tuple[int, ...] = ()  # кто от этого упал

    @property
    def empty(self) -> bool:
        return not (self.splashed or self.healed or self.blessed)


def lay_charge(fighter: Fighter, code: str) -> bool:
    """Положить бойцу чужую заготовку даром. False — она у него уже есть.

    Даром — потому что платит за неё тот, кто нажал приём. Дважды одна и
    та же заготовка не кладётся: две «Проворности» уводят от одного удара
    ровно так же, как одна, и вторая просто сгорела бы.
    """
    from bot.content.abilities import CATALOGUE

    ability = CATALOGUE.get(code)
    if ability is None or not fighter.alive:
        return False
    if any(charge.ability.code == code for charge in fighter.charges):
        return False
    fighter.charges.append(Charge(ability=ability, tier=ability.tier))
    return True


def spread_heal(
    ability: Ability, owner: Fighter, allies: list[Fighter]
) -> dict[int, int]:
    """Лечение союзников — та часть приёма, что срабатывает сразу.

    Мёртвого не поднимают: приём лечит, а не воскрешает.
    """
    if not ability.ally_heal:
        return {}
    healed: dict[int, int] = {}
    for mate in allies:
        if mate.user_id == owner.user_id or not mate.alive:
            continue
        gained = mate.heal_by(ability.ally_heal)
        if gained:
            healed[mate.user_id] = gained
    return healed


def heal_line(ability: Ability, gained: int, mates: int = 0) -> str:
    """Строка о лечении: себе столько, и ещё столько-то бойцам отряда.

    Склонение считается, а не пишется: «ещё 1 бойцам отряда» читается
    как опечатка, а лечение на одного союзника — обычное дело.
    """
    from bot.game.presence import plural

    line = f"{ability.icon} {ability.title}: +{gained} ❤️"
    if mates:
        who = plural(mates, "бойцу", "бойцам", "бойцам")
        line += f", и ещё {mates} {who} отряда"
    return line


def group_aftermath(
    strikes: list[Strike],
    fighters: dict[int, Fighter],
    sides: dict[int, int],
) -> list[GroupEcho]:
    """Разнести по отряду то, что приёмы этого раунда сделали сверх удара.

    `sides` — кто с кем: одинаковое число значит союзники. Босс рейда
    стоит своей стороной, в мясорубке каждый сам себе сторона, и тогда
    союзников нет ни у кого — приём срабатывает своей первой половиной и
    молчит второй.

    Считается после раунда, а не внутри удара, и намеренно: удар знает
    только двоих, а эта половина приёма — про всех остальных.
    """
    echoes: list[GroupEcho] = []
    for strike in strikes:
        # Читаем все приёмы удара, а не только названный в строке судьи:
        # строка одна, и крит занимает её собой — а вторая половина
        # приёма десятой ступени от этого зависеть не должна
        for owner_id, code in strike.fired:
            if not code:
                continue
            from bot.content.abilities import CATALOGUE

            ability = CATALOGUE.get(code)
            if ability is None or not ability.group:
                continue
            owner = fighters.get(owner_id)
            if owner is None:
                continue
            echo = GroupEcho(owner_id=owner_id, ability=ability)
            mine = sides.get(owner_id)

            if ability.splash:
                # «Остальные противники» — все чужие, кроме того, кто уже
                # получил этим ударом: ему досталось и так
                struck = strike.defender_id if owner_id == strike.attacker_id else None
                fallen = []
                for other_id, other in fighters.items():
                    if (
                        other_id in (owner_id, struck)
                        or not other.alive
                        or sides.get(other_id) == mine
                    ):
                        continue
                    other.hp = max(0, other.hp - ability.splash)
                    owner.damage_dealt += ability.splash
                    echo.splashed[other_id] = ability.splash
                    if not other.alive:
                        fallen.append(other_id)
                echo.fallen = tuple(fallen)

            allies = [
                one
                for other_id, one in fighters.items()
                if other_id != owner_id and sides.get(other_id) == mine
            ]
            if ability.aura:
                echo.blessed = tuple(
                    one.user_id for one in allies if lay_charge(one, ability.aura)
                )
            if ability.ally_heal:
                echo.healed = spread_heal(ability, owner, allies)

            if not echo.empty:
                echoes.append(echo)
    return echoes


def _fill_energy(strikes: list[Strike], fighters: dict[int, Fighter]) -> None:
    """Начислить энергию за раунд: за точные удары и удержанные блоки.

    Считается по каждому удару отдельно, поэтому боец с двумя оружиями
    копит вдвое быстрее, а щит вдвое ускоряет шкалу блоков — та же плата
    за слот второй руки, что и везде.

    Шкала одна, а цена события — своя у каждого класса: воин копит ударами,
    танк блоками, ассасин критами, трикстер уворотами. Событие, которое
    классу не свойственно, приносит ему ноль, и это не забывчивость, а
    рычаг — см. `ENERGY_SOURCES`.

    Этим же событием считаются боевые дела для школы боевых искусств
    (`bot.game.dojo`): одно событие — две ведомости. Разница одна и она
    в том, кому писать: энергию класс получает только за своё, дело
    записывается любое.

    Пробитый блок (`BREAK`) атакующему засчитывается как удар, защитнику —
    никак: он не удержался.

    **Приём себя не кормит.** Исход, устроенный приёмом, энергии не
    приносит — ни уворот от «Проворности», ни крит от «Пролома». Без
    этого правила система идёт вразнос: гарантированный уворот начисляет
    за уворот, этого хватает на следующую «Проворность», и трикстер
    уворачивается вечно. Ровно так круг и переворачивался, и никакая цена
    события этого не лечила — петлю не закрыть, её можно только разорвать.
    """
    for strike in strikes:
        if strike.outcome in (Outcome.HIT, Outcome.CRIT, Outcome.BREAK):
            if strike.ability:
                continue  # удар устроил приём — платить за него не за что
            attacker = fighters[strike.attacker_id]
            attacker.earn(Source.HIT)
            attacker.did(Source.HIT)
            if strike.outcome is Outcome.CRIT:
                attacker.earn(Source.CRIT)
                attacker.did(Source.CRIT)
        elif strike.outcome is Outcome.BLOCK:
            fighters[strike.defender_id].earn(Source.BLOCK)
            fighters[strike.defender_id].did(Source.BLOCK)
        elif strike.outcome in (Outcome.DODGE, Outcome.COUNTER):
            if strike.defence_ability:
                continue  # ушёл не сам, а приёмом
            fighters[strike.defender_id].earn(Source.DODGE)
            fighters[strike.defender_id].did(Source.DODGE)


def _fill_running_hp(strikes: list[Strike], before: dict[int, int]) -> None:
    """Проставить остаток здоровья на момент каждого удара — для рассказа судьи.

    `before` — здоровье на начало раунда. Раньше его считали обратно: к
    остатку прибавляли весь урон раунда. На добитом бойце это врало, и
    тем сильнее, чем крепче его добили: остаток обрезан нулём, и лишний
    урон возвращался ему как здоровье, которого не было. Босс с 33
    здоровья, получивший 70 и 13, начинал в логе раунд с 83 — и первый
    удар, тот самый крит, оставлял его живым с 13.

    Удар по уже упавшему при этом остаётся в логе как есть: в раунде
    бьют одновременно, и второе оружие не знает, что первое уже решило
    дело.
    """
    running = dict(before)
    for strike in strikes:
        running[strike.defender_id] = max(0, running[strike.defender_id] - strike.damage)
        running[strike.attacker_id] = max(
            0, running[strike.attacker_id] - strike.counter_damage
        )
        strike.defender_hp_after = running[strike.defender_id]
        strike.attacker_hp_after = running[strike.attacker_id]


def _final_blow(strikes: list[Strike], victim_id: int) -> Strike | None:
    """Удар, от которого боец лёг: последний дошедший до него в этом раунде."""
    landed = [
        strike
        for strike in strikes
        if strike.defender_id == victim_id and strike.damage > 0
    ]
    return landed[-1] if landed else None


def _fill_injuries(
    strikes: list[Strike],
    fighters: dict[int, Fighter],
    rng: random.Random | None = None,
) -> dict[int, Injury]:
    """Кого покалечило. Травму даёт только добивающий крит.

    Крит, проломивший блок, считается наравне с обычным: блок его не
    удержал, и до бойца он дошёл тем же критом.
    """
    hurt: dict[int, Injury] = {}
    for user_id, fighter in fighters.items():
        if fighter.alive:
            continue
        blow = _final_blow(strikes, user_id)
        if blow is None or blow.outcome not in (Outcome.CRIT, Outcome.BREAK):
            continue
        injury = roll_injury(blow.zone, rng)
        if injury is not None:
            hurt[user_id] = injury
    return hurt


def _apply_ending(
    result: RoundResult,
    first: Fighter,
    second: Fighter,
    gong: int = MAX_TURNS,
) -> None:
    """Проставить исход боя, если раунд оказался последним.

    `gong` — ход, после которого считает судья. Ноль (`NO_GONG`) значит,
    что судьи нет и бой идёт до победы: так дерутся все дуэли.
    """
    if not first.alive and not second.alive:
        result.finished = True
        result.end_reason = DuelEnd.DOUBLE_KO  # добили друг друга — ничья
    elif not first.alive:
        result.finished = True
        result.winner_id = second.user_id
        result.end_reason = DuelEnd.KO
    elif not second.alive:
        result.finished = True
        result.winner_id = first.user_id
        result.end_reason = DuelEnd.KO
    elif first.gave_up or second.gave_up:
        result.finished = True
        result.end_reason = DuelEnd.TECHNICAL
        if first.gave_up and not second.gave_up:
            result.winner_id = second.user_id
        elif second.gave_up and not first.gave_up:
            result.winner_id = first.user_id
    elif gong and result.number >= gong:
        result.finished = True
        result.end_reason = DuelEnd.JUDGE
        result.winner_id = judge_decision(first, second)


def judge_decision(first: Fighter, second: Fighter) -> int | None:
    """Решение судьи, когда шесть раундов отбоксировали без нокаута.

    Считаем по нанесённому урону, а не по остатку здоровья: победа должна
    достаться тому, кто дрался, а не тому, у кого запас больше. У танка
    здоровья изначально вдвое против ассасина — по остатку он выигрывал бы
    судейские решения, ни разу толком не попав.

    Урон вровень — смотрим, кто меньше пропустил. Вровень и это — ничья, но
    случается такое примерно никогда: ничья в клубе бывает, когда бойцы
    роняют друг друга одним разменом.
    """
    if first.damage_dealt != second.damage_dealt:
        return (
            first.user_id
            if first.damage_dealt > second.damage_dealt
            else second.user_id
        )
    if first.hp_percent != second.hp_percent:
        return first.user_id if first.hp_percent > second.hp_percent else second.user_id
    return None


__all__ = [
    "LONG_ROUNDS",
    "LONG_TURNS",
    "MATCH_ROUNDS",
    "MAX_MISSED_TURNS",
    "MAX_ROUNDS",
    "MAX_TURNS",
    "NO_GONG",
    "TURNS_PER_ROUND",
    "Action",
    "DuelEnd",
    "Fighter",
    "Outcome",
    "RoundResult",
    "Strike",
    "block_combo",
    "boxing_round",
    "by_quickness",
    "fatigue_multiplier",
    "group_aftermath",
    "heal_line",
    "judge_decision",
    "random_action",
    "round_is_over",
    "spread_heal",
    "resolve_round",
    "turn_in_round",
    "validate_action",
]
