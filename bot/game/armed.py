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
"""

from __future__ import annotations

from dataclasses import dataclass

from bot.game.mastery import HoldType, WeaponFamily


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
    ),
    ArmedKit(
        "warrior-axe-two",
        "Двуручная секира",
        WeaponFamily.CHOPPING,
        HoldType.TWO_HANDED,
        "Замах шире, а второй руки для щита или ножа нет вовсе.",
    ),
    ArmedKit(
        "warrior-axe-shield",
        "Топор и щит",
        WeaponFamily.CHOPPING,
        HoldType.SHIELD,
        "Закрывается щитом: защита у него своя, а не предплечьями.",
    ),
)

ARMED_KITS: tuple[ArmedKit, ...] = WARRIOR_KITS

# Все вооружённые линии разом. По этому списку их и проверяют: папка,
# кадры, ряды — у каждой, как у безоружных
ALL_ARMED_LINES: tuple[str, ...] = tuple(one.line for one in ARMED_KITS)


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
    "ARMED_KITS",
    "ArmedKit",
    "WARRIOR_KITS",
    "armed_kit",
    "is_armed_line",
]
