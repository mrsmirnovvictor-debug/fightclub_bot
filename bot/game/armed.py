"""Бой с оружием: во что боец одет на сцене и откуда это брать.

Сцена показывает не класс, а **снаряжение**. Кулачная дуэль обходилась
одной папкой образов на класс, потому что руки у всех одинаковы:
воин бьёт кулаком так же, как бил бы ножом, — только ножа в кадре нет.
С оружием так нельзя. Топор меняет и замах, и стойку, и то, чем боец
закрывается: у щита своя защита, у двуручной секиры нет второй руки
вовсе. Поэтому вооружённый боец — это **своя линия образов**, а не
класс с довеском.

**Линия — это папка с манифестом, как у безоружных.** Сцена читает
`fighter.art_line`, грузит `static/fight/<линия>/manifest.json` и
складывает его пути с адресом бакета. Вооружённые линии устроены
ровно так же: ни загрузчик, ни раскадровка, ни адаптер событий о них
ничего не знают и знать не должны — для них это очередная папка.

**Снаряжение, а не вещь.** В игре семьдесят с лишним видов оружия, и
рисовать каждый отдельно никто не станет. Рисуют снаряжение: вид
оружия (`WeaponFamily`) и хват (`HoldType`). Топор в руке — одна
линия, топор со щитом — другая; какой именно топор в руках, решают
числа боя, а не кадры.

**Нарисованы все четыре вида.** Рубящее вышло воином с топором,
дробящее — танком с битой и молотом, режущее — ассасином с мечом,
колющее — трикстером с ножом. Хваты при этом не все: одноручного
топора без второй руки, пары бит и меча со щитом не
рисовали, а двуручного ножа не бывает вовсе. Чего нет — того сцена не
подменяет похожим: такой боец выходит безоружной фигурой своего
класса.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from bot.game.mastery import HoldType, WeaponFamily


# ---------- что рисует художник ----------
#
# **Зон на сцене три, а в бою пять.** Голова и корпус показываются
# одним замахом, живот и пояс — другим, ноги — третьим: рука идёт по
# одной дуге, и разводить её на пять значило бы рисовать вдвое больше
# ради разницы, которой на глаз нет. Бой при этом остаётся
# пятизонным — сцена показывает группу, а не зону.
GROUPS: tuple[str, ...] = ("head-chest", "belly-belt", "legs")

# Какая зона боя какой группой показывается. Пишется один раз здесь:
# вторая такая таблица на стороне страницы однажды разошлась бы с
# первой, и удар в пояс показывался бы ударом в голову
ZONE_GROUP: dict[str, str] = {
    "head": "head-chest",
    "chest": "head-chest",
    "belly": "belly-belt",
    "belt": "belly-belt",
    "legs": "legs",
}

# Наборы кадров. Те же пять, что у кулачной сцены, и по той же причине:
# сцена одна, и второго набора правил у неё нет
SETS: tuple[str, ...] = ("move", "attack", "block", "hit", "dodge")

# Ряды набора `move`: стойка, шаг и падение. Стойка качается на месте,
# шаг играется туда и обратно, падение доигрывается и замирает
MOVE_ROWS: tuple[str, ...] = ("idle", "step", "ko")

# Сколько кадров в полосе. Шесть слева направо — так их и рисуют
FRAMES_PER_STRIP = 6

# В какую сторону смотрит боец на полосе. Это не решение, а факт о
# присланной графике: куда художник развернул фигуру, туда она и
# смотрит. Сцена разворачивает бойца к сопернику — и ошибка здесь
# видна сразу: бойцы встают спиной друг к другу.
#
# **Вправо, как и кулачные.** Полосы с оружием рисовала та же рука и в
# ту же сторону; проверено на экране боя — со «left» оба бойца
# отворачивались. Число здесь одно на всю вооружённую графику, и если
# когда-нибудь пришлют полосы, нарисованные влево, менять придётся
# только его: сцена спрашивает сторону у манифеста, а не у стороны
# экрана
ART_FACES = "right"

# Насколько боец подаётся к сопернику на замахе и на шаге, в логических
# единицах сцены. Без этого удар выглядит ударом по воздуху: бойцы
# стоят на своих местах и машут, не сближаясь
APPROACH = 90


@dataclass(frozen=True)
class ArmedKit:
    """Снаряжение на сцене: что в руках и какая у него папка образов."""

    code: str
    title: str
    family: WeaponFamily
    # Пусто — одна рука и ничего во второй. Остальное: второе оружие,
    # двуручное, щит. Хваты те же, что в правилах владения, и четвёртого
    # не бывает: список снаряжений — это они и есть
    hold: HoldType | None
    note: str
    # Папка в бакете, куда художник выложил полосы. Пусто — полос ещё
    # нет: одноручный топор рисуют последним
    folder: str = ""
    # Чем бьёт. Две руки у парного хвата: удар правой и удар левой
    # нарисованы отдельно, и выбирать между ними должен тот, кто
    # показывает бой, а не тот, кто его считает
    hands: tuple[str, ...] = ("right",)
    # Имена полос: ряд набора → файл. Версии у рядов разные, и выбирал
    # их владелец по тому, что лучше вышло, — поэтому имена написаны
    # руками, а не собраны по шаблону
    strips: dict[str, str] = field(default_factory=dict)

    @property
    def line(self) -> str:
        """Папка образов. Зовётся кодом: второго имени у неё нет."""
        return self.code

    @property
    def shielded(self) -> bool:
        """Закрывается щитом. У такой защиты своя раскадровка."""
        return self.hold is HoldType.SHIELD

    @property
    def two_handed(self) -> bool:
        """Держит в двух руках. Второй руки для вещи у него нет."""
        return self.hold is HoldType.TWO_HANDED


# Воин с топором. Первая линия, которую рисуют: у неё все четыре
# положения рук разом, и по ней видно, сходится ли договор с
# художником. Остальные виды оружия пойдут тем же лекалом — отдельной
# линией на каждое положение рук, а не новым набором правил
WARRIOR_KITS: tuple[ArmedKit, ...] = (
    ArmedKit(
        "warrior-axe",
        "Топор в одной руке",
        WeaponFamily.CHOPPING,
        None,
        "Вторая рука пуста и работает на равновесие.",
    ),
    ArmedKit(
        "warrior-axe-offhand",
        "Топор и второй топор",
        WeaponFamily.CHOPPING,
        HoldType.OFFHAND,
        "Второй удар идёт второй рукой, и он слабее первого.",
        folder="warrior/dual_axes",
        hands=("right", "left"),
        strips={
            "idle": "idle-strip-v2.png",
            "step": "step-strip-v2.png",
            "ko": "knockout-back-strip-v1.png",
            "block.head-chest": "block-head-chest-strip-v1.png",
            "block.belly-belt": "block-belly-belt-strip-v1.png",
            "block.legs": "block-legs-strip-v1.png",
            "hit.head-chest": "hit-head-chest-strip-v1.png",
            "hit.belly-belt": "hit-belly-belt-strip-v1.png",
            "hit.legs": "hit-legs-strip-v1.png",
            "dodge.head-chest": "dodge-head-chest-strip-v1.png",
            "dodge.belly-belt": "dodge-belly-belt-strip-v1.png",
            "dodge.legs": "dodge-legs-strip-v1.png",
            "attack.right.head-chest": "attack-right-head-chest-strip-v2.png",
            "attack.right.belly-belt": "attack-right-belly-belt-strip-v2.png",
            "attack.right.legs": "attack-right-legs-strip-v3.png",
            "attack.left.head-chest": "attack-left-head-chest-strip-v3.png",
            "attack.left.belly-belt": "attack-left-belly-belt-strip-v2.png",
            "attack.left.legs": "attack-left-legs-strip-v2.png",
        },
    ),
    ArmedKit(
        "warrior-axe-two",
        "Двуручная секира",
        WeaponFamily.CHOPPING,
        HoldType.TWO_HANDED,
        "Замах шире, а второй руки для щита или ножа нет вовсе.",
        folder="warrior/two_handed_axe",
        strips={
            "idle": "idle-strip-v1.png",
            "step": "step-strip-v1.png",
            "ko": "knockout-back-strip-v1.png",
            "block.head-chest": "block-head-chest-strip-v1.png",
            "block.belly-belt": "block-belly-belt-strip-v1.png",
            "block.legs": "block-legs-strip-v1.png",
            "hit.head-chest": "hit-head-chest-strip-v1.png",
            "hit.belly-belt": "hit-belly-belt-strip-v1.png",
            "hit.legs": "hit-legs-strip-v1.png",
            "dodge.head-chest": "dodge-head-chest-strip-v1.png",
            "dodge.belly-belt": "dodge-belly-belt-strip-v1.png",
            "dodge.legs": "dodge-legs-strip-v1.png",
            "attack.right.head-chest": "attack-head-chest-strip-v1.png",
            "attack.right.belly-belt": "attack-belly-belt-strip-v1.png",
            "attack.right.legs": "attack-legs-strip-v1.png",
        },
    ),
    ArmedKit(
        "warrior-axe-shield",
        "Топор и щит",
        WeaponFamily.CHOPPING,
        HoldType.SHIELD,
        "Закрывается щитом: защита у него своя, а не предплечьями.",
        folder="warrior/axe_and_shield",
        strips={
            "idle": "idle-strip-v1.png",
            "step": "step-strip-v1.png",
            "ko": "knockout-back-strip-v1.png",
            "block.head-chest": "block-head-chest-strip-v1.png",
            "block.belly-belt": "block-belly-belt-strip-v1.png",
            "block.legs": "block-legs-strip-v1.png",
            "hit.head-chest": "hit-head-chest-strip-v1.png",
            "hit.belly-belt": "hit-belly-belt-strip-v1.png",
            "hit.legs": "hit-legs-strip-v1.png",
            "dodge.head-chest": "dodge-head-chest-strip-v1.png",
            "dodge.belly-belt": "dodge-belly-belt-strip-v1.png",
            "dodge.legs": "dodge-legs-strip-v1.png",
            "attack.right.head-chest": "attack-head-chest-strip-v1.png",
            "attack.right.belly-belt": "attack-belly-belt-strip-v1.png",
            "attack.right.legs": "attack-legs-strip-v1.png",
        },
    ),
)

# Танк с дубиной. Второй нарисованный вид и первый, у которого есть
# одноручный хват без второй руки: у воина его рисуют последним.
# Парного хвата у танка нет вовсе — две биты никто не рисовал
TANK_KITS: tuple[ArmedKit, ...] = (
    ArmedKit(
        "tank-bat",
        "Бита в одной руке",
        WeaponFamily.CRUSHING,
        None,
        "Вторая рука пуста и работает на равновесие.",
        folder="tank/one_handed_bat",
        strips={
            "idle": "idle-strip-v2.png",
            "step": "step-strip-v1.png",
            "ko": "knockout-back-strip-v1.png",
            "block.head-chest": "block-head-chest-strip-v1.png",
            "block.belly-belt": "block-belly-belt-strip-v1.png",
            "block.legs": "block-legs-strip-v1.png",
            "hit.head-chest": "hit-head-chest-strip-v1.png",
            "hit.belly-belt": "hit-belly-belt-strip-v1.png",
            "hit.legs": "hit-legs-strip-v1.png",
            "dodge.head-chest": "dodge-head-chest-strip-v1.png",
            "dodge.belly-belt": "dodge-belly-belt-strip-v1.png",
            "dodge.legs": "dodge-legs-strip-v1.png",
            "attack.right.head-chest": "attack-head-chest-strip-v1.png",
            "attack.right.belly-belt": "attack-belly-belt-strip-v1.png",
            "attack.right.legs": "attack-legs-strip-v1.png",
        },
    ),
    ArmedKit(
        "tank-bat-shield",
        "Бита и щит",
        WeaponFamily.CRUSHING,
        HoldType.SHIELD,
        "Закрывается щитом: защита у него своя, а не предплечьями.",
        folder="tank/bat_and_shield",
        strips={
            "idle": "idle-strip-v1.png",
            "step": "step-strip-v1.png",
            "ko": "knockout-back-strip-v1.png",
            "block.head-chest": "block-head-chest-strip-v1.png",
            "block.belly-belt": "block-belly-belt-strip-v1.png",
            "block.legs": "block-legs-strip-v1.png",
            "hit.head-chest": "hit-head-chest-strip-v1.png",
            "hit.belly-belt": "hit-belly-belt-strip-v1.png",
            "hit.legs": "hit-legs-strip-v1.png",
            "dodge.head-chest": "dodge-head-chest-strip-v1.png",
            "dodge.belly-belt": "dodge-belly-belt-strip-v1.png",
            "dodge.legs": "dodge-legs-strip-v1.png",
            "attack.right.head-chest": "attack-head-chest-strip-v1.png",
            "attack.right.belly-belt": "attack-belly-belt-strip-v1.png",
            "attack.right.legs": "attack-legs-strip-v1.png",
        },
    ),
    ArmedKit(
        "tank-hammer-two",
        "Двуручный молот",
        WeaponFamily.CRUSHING,
        HoldType.TWO_HANDED,
        "Замах тяжёлый, а второй руки для щита или ножа нет вовсе.",
        folder="tank/two_handed_hammer",
        strips={
            "idle": "idle-strip-v1.png",
            "step": "step-strip-v1.png",
            "ko": "knockout-back-strip-v1.png",
            "block.head-chest": "block-head-chest-strip-v1.png",
            "block.belly-belt": "block-belly-belt-strip-v1.png",
            "block.legs": "block-legs-strip-v1.png",
            "hit.head-chest": "hit-head-chest-strip-v1.png",
            "hit.belly-belt": "hit-belly-belt-strip-v1.png",
            "hit.legs": "hit-legs-strip-v1.png",
            "dodge.head-chest": "dodge-head-chest-strip-v1.png",
            "dodge.belly-belt": "dodge-belly-belt-strip-v1.png",
            "dodge.legs": "dodge-legs-strip-v1.png",
            "attack.right.head-chest": "attack-head-chest-strip-v1.png",
            "attack.right.belly-belt": "attack-belly-belt-strip-v1.png",
            "attack.right.legs": "attack-legs-strip-v1.png",
        },
    ),
)

# Ассасин с мечом. Отдельные линии для одного, двух и двуручного меча.
ASSASSIN_KITS: tuple[ArmedKit, ...] = (
    ArmedKit(
        "assassin-sword",
        "Меч в одной руке",
        WeaponFamily.SLASHING,
        None,
        "Вторая рука пуста и работает на равновесие.",
        folder="assassin/one_handed_sword",
        strips={
            "idle": "idle-strip-v1.png",
            "step": "step-strip-v1.png",
            "ko": "knockout-back-strip-v1.png",
            "block.head-chest": "block-head-chest-strip-v1.png",
            "block.belly-belt": "block-belly-belt-strip-v1.png",
            "block.legs": "block-legs-strip-v1.png",
            "hit.head-chest": "hit-head-chest-strip-v1.png",
            "hit.belly-belt": "hit-belly-belt-strip-v1.png",
            "hit.legs": "hit-legs-strip-v1.png",
            "dodge.head-chest": "dodge-head-chest-strip-v1.png",
            "dodge.belly-belt": "dodge-belly-belt-strip-v1.png",
            "dodge.legs": "dodge-legs-strip-v1.png",
            "attack.right.head-chest": "attack-head-chest-strip-v1.png",
            "attack.right.belly-belt": "attack-belly-belt-strip-v1.png",
            "attack.right.legs": "attack-legs-strip-v1.png",
        },
    ),
    ArmedKit(
        "assassin-sword-offhand",
        "Два меча",
        WeaponFamily.SLASHING,
        HoldType.OFFHAND,
        "Для каждой руки свой замах.",
        folder="assassin/dual_swords",
        hands=("right", "left"),
        strips={
            "attack.left.belly-belt": "attack-left-belly-belt-strip-v1.png",
            "attack.left.head-chest": "attack-left-head-chest-strip-v2.png",
            "attack.left.legs": "attack-left-legs-strip-v4.png",
            "attack.right.belly-belt": "attack-right-belly-belt-strip-v1.png",
            "attack.right.head-chest": "attack-right-head-chest-strip-v5.png",
            "attack.right.legs": "attack-right-legs-strip-v1.png",
            "block.belly-belt": "block-belly-belt-strip-v1.png",
            "block.head-chest": "block-head-chest-strip-v1.png",
            "block.legs": "block-legs-strip-v1.png",
            "dodge.belly-belt": "dodge-belly-belt-strip-v1.png",
            "dodge.head-chest": "dodge-head-chest-strip-v1.png",
            "dodge.legs": "dodge-legs-strip-v1.png",
            "hit.belly-belt": "hit-belly-belt-strip-v1.png",
            "hit.head-chest": "hit-head-chest-strip-v1.png",
            "hit.legs": "hit-legs-strip-v1.png",
            "idle": "idle-strip-v3.png",
            "ko": "knockout-back-strip-v1.png",
            "step": "step-strip-v1.png",
        },
    ),
    ArmedKit(
        "assassin-sword-two",
        "Двуручный меч",
        WeaponFamily.SLASHING,
        HoldType.TWO_HANDED,
        "Клинок идёт широко, а второй руки для щита или ножа нет вовсе.",
        folder="assassin/two_handed_sword",
        strips={
            "idle": "idle-strip-v1.png",
            "step": "step-strip-v1.png",
            "ko": "knockout-back-strip-v1.png",
            "block.head-chest": "block-head-chest-strip-v1.png",
            "block.belly-belt": "block-belly-belt-strip-v1.png",
            "block.legs": "block-legs-strip-v1.png",
            "hit.head-chest": "hit-head-chest-strip-v1.png",
            "hit.belly-belt": "hit-belly-belt-strip-v1.png",
            "hit.legs": "hit-legs-strip-v1.png",
            "dodge.head-chest": "dodge-head-chest-strip-v1.png",
            "dodge.belly-belt": "dodge-belly-belt-strip-v1.png",
            "dodge.legs": "dodge-legs-strip-v1.png",
            "attack.right.head-chest": "attack-head-chest-strip-v1.png",
            "attack.right.belly-belt": "attack-belly-belt-strip-v1.png",
            "attack.right.legs": "attack-legs-strip-v1.png",
        },
    ),
)

# Трикстер с ножом. Двуручного у колющего не бывает вовсе — нож
# остаётся ножом в любой руке (`bot.game.mastery`), и рисовать его
# было бы нечем: вместо него у трикстера парный хват
TRICKSTER_KITS: tuple[ArmedKit, ...] = (
    ArmedKit(
        "trickster-knife",
        "Нож в одной руке",
        WeaponFamily.PIERCING,
        None,
        "Вторая рука пуста и работает на равновесие.",
        folder="trickster/one_handed_knife",
        strips={
            "idle": "idle-strip-v1.png",
            "step": "step-strip-v1.png",
            "ko": "knockout-back-strip-v1.png",
            "block.head-chest": "block-head-chest-strip-v1.png",
            "block.belly-belt": "block-belly-belt-strip-v1.png",
            "block.legs": "block-legs-strip-v1.png",
            "hit.head-chest": "hit-head-chest-strip-v1.png",
            "hit.belly-belt": "hit-belly-belt-strip-v1.png",
            "hit.legs": "hit-legs-strip-v1.png",
            "dodge.head-chest": "dodge-head-chest-strip-v1.png",
            "dodge.belly-belt": "dodge-belly-belt-strip-v1.png",
            "dodge.legs": "dodge-legs-strip-v1.png",
            "attack.right.head-chest": "attack-head-chest-strip-v2.png",
            "attack.right.belly-belt": "attack-belly-belt-strip-v2.png",
            "attack.right.legs": "attack-legs-strip-v2.png",
        },
    ),
    ArmedKit(
        "trickster-knife-offhand",
        "Нож и второй нож",
        WeaponFamily.PIERCING,
        HoldType.OFFHAND,
        "Второй удар идёт второй рукой, и он слабее первого.",
        folder="trickster/dual_knives",
        hands=("right", "left"),
        strips={
            "idle": "idle-strip-v1.png",
            "step": "step-strip-v1.png",
            "ko": "knockout-back-strip-v1.png",
            "block.head-chest": "block-head-chest-strip-v1.png",
            "block.belly-belt": "block-belly-belt-strip-v1.png",
            "block.legs": "block-legs-strip-v1.png",
            "hit.head-chest": "hit-head-chest-strip-v1.png",
            "hit.belly-belt": "hit-belly-belt-strip-v1.png",
            "hit.legs": "hit-legs-strip-v1.png",
            "dodge.head-chest": "dodge-head-chest-strip-v1.png",
            "dodge.belly-belt": "dodge-belly-belt-strip-v1.png",
            "dodge.legs": "dodge-legs-strip-v1.png",
            "attack.right.head-chest": "attack-right-head-chest-strip-v2.png",
            "attack.right.belly-belt": "attack-right-belly-belt-strip-v2.png",
            "attack.right.legs": "attack-right-legs-strip-v2.png",
            "attack.left.head-chest": "attack-left-head-chest-strip-v2.png",
            "attack.left.belly-belt": "attack-left-belly-belt-strip-v2.png",
            "attack.left.legs": "attack-left-legs-strip-v2.png",
        },
    ),
    ArmedKit(
        "trickster-knife-shield",
        "Нож и лёгкий щит",
        WeaponFamily.PIERCING,
        HoldType.SHIELD,
        "Закрывается щитом: защита у него своя, а не предплечьями.",
        folder="trickster/knife_and_shield",
        strips={
            "idle": "idle-strip-v1.png",
            "step": "step-strip-v1.png",
            "ko": "knockout-back-strip-v1.png",
            "block.head-chest": "block-head-chest-strip-v1.png",
            "block.belly-belt": "block-belly-belt-strip-v1.png",
            "block.legs": "block-legs-strip-v1.png",
            "hit.head-chest": "hit-head-chest-strip-v1.png",
            "hit.belly-belt": "hit-belly-belt-strip-v1.png",
            "hit.legs": "hit-legs-strip-v1.png",
            "dodge.head-chest": "dodge-head-chest-strip-v1.png",
            "dodge.belly-belt": "dodge-belly-belt-strip-v1.png",
            "dodge.legs": "dodge-legs-strip-v1.png",
            "attack.right.head-chest": "attack-head-chest-strip-v2.png",
            "attack.right.belly-belt": "attack-belly-belt-strip-v2.png",
            "attack.right.legs": "attack-legs-strip-v2.png",
        },
    ),
)

ARMED_KITS: tuple[ArmedKit, ...] = (
    WARRIOR_KITS + TANK_KITS + ASSASSIN_KITS + TRICKSTER_KITS
)

# Все вооружённые линии разом. По этому списку их и проверяют: папка,
# кадры, ряды — у каждой, как у безоружных
ALL_ARMED_LINES: tuple[str, ...] = tuple(one.line for one in ARMED_KITS)


def rows_of(kit: ArmedKit) -> tuple[tuple[str, str], ...]:
    """Все ряды снаряжения: (набор, ряд), по порядку.

    Считается, а не выписывается: ряды — это наборы, умноженные на
    зоны и руки, и выписанный список однажды разошёлся бы с тем, что
    просит сцена. По нему же сверяют присланное художником.
    """
    out: list[tuple[str, str]] = [("move", one) for one in MOVE_ROWS]
    for hand in kit.hands:
        out.extend(("attack", f"{hand}.{group}") for group in GROUPS)
    for what in ("block", "hit", "dodge"):
        out.extend((what, group) for group in GROUPS)
    return tuple(out)


def scene_row(row: str) -> str:
    """Как ряд зовётся в манифесте, который читает сцена боя.

    Стойка у сцены зовётся `stance_reference`, а удар основной рукой —
    просто зоной: про руки сцена не знает, и для неё «удар в голову» —
    это удар той рукой, которой бьют. Второй руке остаётся своё имя:
    её показывает макет, а игре она достанется, когда до неё доедет
    номер руки.
    """
    if row == "idle":
        return "stance_reference"
    if row.startswith("right."):
        return row[len("right."):]
    return row


def strip_key(name: str, row: str) -> str:
    """Ключ полосы в таблице снаряжения: ряд движения — просто имя."""
    return row if name == "move" else f"{name}.{row}"


def strip_url(kit: ArmedKit, name: str, row: str) -> str:
    """Адрес полосы в бакете. Пусто — такой полосы снаряжению не рисовали."""
    from bot.game.art import armed_base

    file = kit.strips.get(strip_key(name, row), "")
    if not file or not kit.folder:
        return ""
    return f"{armed_base()}{kit.folder}/{file}"


def missing_strips(kit: ArmedKit) -> tuple[str, ...]:
    """Чего художник ещё не прислал. Пусто — комплект полон."""
    return tuple(
        strip_key(name, row)
        for name, row in rows_of(kit)
        if strip_key(name, row) not in kit.strips
    )


# ---------- кого показывать в бою ----------
#
# **Линию выбирают вид оружия и хват, а не класс бойца.** Топоров в
# игре десяток, и рисовать каждый отдельно никто не станет: сцена
# показывает, **чем** и **как** боец бьёт, а какой именно топор у него
# в руках — говорят числа боя и подпись удара.
#
# **Фигура идёт за оружием.** Рубящее нарисовано воином, дробящее —
# танком, режущее — ассасином, колющее — трикстером: танк с топором
# выйдет фигурой воина, а воин с ножом — фигурой трикстера. Это не
# ошибка, а то же правило: на сцене видно снаряжение, и оружие в
# кадре важнее телосложения.


def hold_of_hands(shield: bool, second: bool, two_handed: bool) -> HoldType | None:
    """Как боец держит оружие. Пусто — одна рука и ничего во второй.

    Порядок проверок важен: двуручное занимает обе руки, и щита при
    нём быть не может; щит важнее второго оружия, потому что вторая
    рука у бойца одна.
    """
    if two_handed:
        return HoldType.TWO_HANDED
    if shield:
        return HoldType.SHIELD
    if second:
        return HoldType.OFFHAND
    return None


def kit_of(family: str, hold: HoldType | None) -> ArmedKit | None:
    """Снаряжение сцены по виду оружия и хвату. None — не рисовали.

    **Ищем точное совпадение, и только его.** Топор в одной руке и
    топор со щитом — разные линии, и подменять одну другой нельзя: со
    щитом боец вышел бы со щитом, которого у него нет. Чего не
    нарисовали, того на сцене и не будет — такой выйдет безоружной
    фигурой своего класса.
    """
    for one in ARMED_KITS:
        if one.folder and one.family.value == family and one.hold is hold:
            return one
    return None


def armed_line_of(fighter) -> str:
    """Вооружённая линия образов бойца. Пусто — показывать безоружным.

    Пусто бывает по двум причинам, и обе честные: боец дерётся голыми
    руками или держит одноручное без второй руки — такого снаряжения
    ещё не рисовали. Выдумывать ему чужую фигуру нельзя: со щитом он
    вышел бы со щитом, которого у него нет.
    """
    gear = getattr(fighter, "equipment", None)
    weapon = gear.weapon if gear is not None else None
    if weapon is None:
        return ""
    kit = kit_of(
        weapon.item.family,
        hold_of_hands(
            shield=bool(gear.has_shield),
            second=bool(gear.second_weapon),
            two_handed=bool(gear.two_handed),
        ),
    )
    return kit.line if kit is not None else ""


def armed_kit(code: str) -> ArmedKit | None:
    """Снаряжение по коду. Пусто — такого в игре не рисовали."""
    for one in ARMED_KITS:
        if one.code == code:
            return one
    return None


def is_armed_line(line: str) -> bool:
    """Это вооружённая линия образов, а не класс и не женский боец."""
    return line in ALL_ARMED_LINES


__all__ = [
    "ALL_ARMED_LINES",
    "ASSASSIN_KITS",
    "APPROACH",
    "ART_FACES",
    "ARMED_KITS",
    "ArmedKit",
    "FRAMES_PER_STRIP",
    "GROUPS",
    "MOVE_ROWS",
    "SETS",
    "TANK_KITS",
    "TRICKSTER_KITS",
    "WARRIOR_KITS",
    "ZONE_GROUP",
    "armed_kit",
    "armed_line_of",
    "is_armed_line",
    "hold_of_hands",
    "kit_of",
    "missing_strips",
    "rows_of",
    "scene_row",
    "strip_key",
    "strip_url",
]
