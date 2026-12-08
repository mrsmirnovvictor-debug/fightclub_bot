"""Рейдовый бой на сцене: кто стоит против отряда и откуда его кадры.

Дуэль на ринге показывает двух игроков, и обе фигуры берутся из одного
места: класс или снаряжение (`bot.game.armed`). В рейде напротив стоит
не игрок. Босс казино дерётся кувалдой со щитом, охрана военной базы —
пистолетом, а с какого-то выстрела мечом; ни того, ни другого в
снаряжениях игрока нет и не будет: это чужие комплекты, нарисованные
своими пачками.

**Линия рейда устроена как вооружённая.** Та же полоса на шесть поз,
тот же манифест рядом со статикой, те же наборы кадров. Разница в
двух вещах, и обе записаны у самой линии:

* **Сколько рядов у замаха.** Игроку рисуют три группы — голову с
  корпусом, живот с поясом и ноги. Боссу казино нарисовали все пять
  зон порознь: кувалда ходит по разным дугам, и сводить их в группы
  значило бы выбросить половину присланного. Охране базы — те же три
  группы, что игроку.
* **Чем он дерётся сейчас.** У охраны два набора на одну фигуру:
  пистолет и меч. Смена набора — это событие боя, а не другая линия:
  щит остаётся тем же, фигура той же, меняются полосы.

**Шага нет у охраны, и это не недосмотр.** Боец с пистолетом стреляет
с места — художник так и прислал, без полосы шага. Сцена, которой
нечем шагнуть, стоит на месте и бьёт с места; подменять шаг стойкой
нельзя — получилось бы, что боец телепортируется.

Сами кадры и прямоугольники лежат в манифесте
(`static/fight/<линия>/manifest.json`), собирает его
`scripts/raid_manifest.py`. Здесь только договор: какие линии бывают,
какие у них ряды и какой файл за каким рядом стоит.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from bot.game.armed import FRAMES_PER_STRIP, GROUPS, MOVE_ROWS, SETS

# Пять зон боя порознь. Так прислали босса казино: у кувалды замах в
# голову и замах в ноги — разные дуги, и группировать их не за чем
ZONES: tuple[str, ...] = ("head", "chest", "belly", "belt", "legs")

# Куда смотрит фигура на полосе. Это факт о присланной графике, а не
# решение, — и у двух пачек он разный, поэтому сторона стоит у самой
# линии, а не общей константой.
#
# Босса рисовали сразу под его место: игрок слева, босс справа, —
# значит на полосе он смотрит влево, и разворачивать его на сцене не
# надо. Охрану рисовали в полоборота вправо, как и всё остальное.
# Ошибка здесь видна на первом же экране: бойцы встают спиной друг к
# другу
FACES_RIGHT = "right"
FACES_LEFT = "left"


@dataclass(frozen=True)
class RaidLine:
    """Линия образов рейдового противника: папка, ряды и полосы."""

    code: str
    title: str
    note: str
    # Папка в бакете от `combat/raid/`: у охраны она двухуровневая,
    # потому что наборов два на одну фигуру
    folder: str
    # Чем размечен замах: пятью зонами порознь или тремя группами.
    # Спрашивают это у линии, а не у сцены: у одного противника так, у
    # другого иначе, и общее правило здесь соврало бы про обоих
    rows: tuple[str, ...] = GROUPS
    # Ряды набора `move`. У кого нет шага — у того его и не будет:
    # сцена покажет бой с места
    moves: tuple[str, ...] = MOVE_ROWS
    # Имена полос: ряд набора → файл. Версии у рядов разные, и выбирал
    # их художник по тому, что лучше вышло, — поэтому имена написаны
    # руками, а не собраны по шаблону
    strips: dict[str, str] = field(default_factory=dict)
    # Следующий набор той же фигуры: охрана меняет пистолет на меч.
    # Пусто — менять не на что
    switches_to: str = ""
    # Куда смотрит фигура на полосе этой линии
    facing: str = FACES_RIGHT
    # Что у него в основной руке на этих полосах. По нему и узнают,
    # какой набор показывать: движок сам перекладывает оружие
    # (`Fighter.spend_shot`), и считать выстрелы второй раз здесь
    # значило бы завести второе правило про ту же обойму
    weapon: str = ""

    @property
    def line(self) -> str:
        """Папка манифеста. Зовётся кодом: второго имени у неё нет."""
        return self.code


# Босс казино. Пять зон порознь, шаг есть, нокаут падает назад.
# Постоянная экипировка на всех полосах: кувалда `boss_sledge` в
# правой, щит `boss_shield` на левой, — та же, что лежит у него в
# карточке (`bot.game.raid`), иначе на сцене он дрался бы не тем, что
# у него отберут после победы
CELLAR_BOSS = RaidLine(
    code="cellar_boss",
    title="Босс Казино",
    note="кувалда и щит, пять зон порознь",
    folder="cellar_boss",
    rows=ZONES,
    weapon="boss_sledge",
    # Нарисован сразу под своё место: игрок слева, босс справа, —
    # и смотрит он уже влево. Зеркалить его на сцене не надо
    facing=FACES_LEFT,
    strips={
        "idle": "idle-strip-v1.png",
        "step": "step-strip-v1.png",
        "ko": "knockout-back-strip-v1.png",
        "attack.head": "attack-head-strip-v1.png",
        "attack.chest": "attack-chest-strip-v1.png",
        "attack.belly": "attack-belly-strip-v1.png",
        "attack.belt": "attack-belt-strip-v1.png",
        "attack.legs": "attack-legs-strip-v1.png",
        "block.head": "block-head-strip-v1.png",
        "block.chest": "block-chest-strip-v1.png",
        "block.belly": "block-belly-strip-v1.png",
        "block.belt": "block-belt-strip-v1.png",
        "block.legs": "block-legs-strip-v1.png",
        "hit.head": "hit-head-strip-v1.png",
        "hit.chest": "hit-chest-strip-v1.png",
        "hit.belly": "hit-belly-strip-v1.png",
        "hit.belt": "hit-belt-strip-v1.png",
        "hit.legs": "hit-legs-strip-v1.png",
        "dodge.head": "dodge-head-strip-v1.png",
        "dodge.chest": "dodge-chest-strip-v1.png",
        "dodge.belly": "dodge-belly-strip-v1.png",
        "dodge.belt": "dodge-belt-strip-v1.png",
        "dodge.legs": "dodge-legs-strip-v1.png",
    },
)

# Охрана военной базы с пистолетом. Стреляет с места — шага в пачке
# нет вовсе, и выдумывать его нечем. Вспышка выстрела нарисована в
# третьем кадре самой полосы: ни пули, ни трассера сцена не
# дорисовывает. Ноги — выстрел с колена, своя полоса
GUARD_PISTOL = RaidLine(
    code="military_guard-pistol",
    title="Охрана базы: пистолет и щит",
    note="стреляет с места, вспышка в третьем кадре",
    folder="military_guard/pistol",
    moves=("idle", "ko"),
    weapon="soldier_pistol",
    strips={
        "idle": "idle-strip-v3.png",
        "ko": "knockout-back-strip-v2.png",
        "attack.head-chest": "attack-head-chest-strip-v1.png",
        "attack.belly-belt": "attack-belly-belt-strip-v1.png",
        "attack.legs": "attack-legs-strip-v6.png",
        "block.head-chest": "block-head-chest-strip-v1.png",
        "block.belly-belt": "block-belly-belt-strip-v1.png",
        "block.legs": "block-legs-strip-v1.png",
        "hit.head-chest": "hit-head-chest-strip-v1.png",
        "hit.belly-belt": "hit-belly-belt-strip-v1.png",
        "hit.legs": "hit-legs-strip-v1.png",
        "dodge.head-chest": "dodge-head-chest-strip-v1.png",
        "dodge.belly-belt": "dodge-belly-belt-strip-v1.png",
        "dodge.legs": "dodge-legs-strip-v1.png",
    },
    switches_to="military_guard-sword",
)

# Та же охрана, но с армейским мечом. Щит остаётся тот же, фигура та
# же — меняются только полосы. Отдельной полосы «меняет оружие»
# художник не рисовал: смена происходит между разменами, и показывать
# её нечем
GUARD_SWORD = RaidLine(
    code="military_guard-sword",
    title="Охрана базы: меч и щит",
    note="после восьмого выстрела, щит тот же",
    folder="military_guard/sword",
    moves=("idle", "ko"),
    weapon="military_sword",
    strips={
        "idle": "idle-strip-v5.png",
        "ko": "knockout-back-strip-v2.png",
        "attack.head-chest": "attack-head-chest-strip-v1.png",
        "attack.belly-belt": "attack-belly-belt-strip-v2.png",
        "attack.legs": "attack-legs-strip-v1.png",
        "block.head-chest": "block-head-chest-strip-v2.png",
        "block.belly-belt": "block-belly-belt-strip-v1.png",
        "block.legs": "block-legs-strip-v2.png",
        "hit.head-chest": "hit-head-chest-strip-v1.png",
        "hit.belly-belt": "hit-belly-belt-strip-v2.png",
        "hit.legs": "hit-legs-strip-v2.png",
        "dodge.head-chest": "dodge-head-chest-strip-v2.png",
        "dodge.belly-belt": "dodge-belly-belt-strip-v1.png",
        "dodge.legs": "dodge-legs-strip-v1.png",
    },
)

RAID_LINES: tuple[RaidLine, ...] = (CELLAR_BOSS, GUARD_PISTOL, GUARD_SWORD)

ALL_RAID_LINES: tuple[str, ...] = tuple(one.code for one in RAID_LINES)

def raid_line(code: str) -> RaidLine | None:
    """Линия по коду. Пусто — такой в игре не рисовали."""
    for one in RAID_LINES:
        if one.code == code:
            return one
    return None


def rows_of(line: RaidLine) -> tuple[tuple[str, str], ...]:
    """Все ряды линии: (набор, ряд), по порядку.

    Считается, а не выписывается: ряды — это наборы, умноженные на
    зоны линии, и выписанный список однажды разошёлся бы с тем, что
    просит сцена. По нему же сверяют присланное художником.
    """
    out: list[tuple[str, str]] = [("move", one) for one in line.moves]
    for what in ("attack", "block", "hit", "dodge"):
        out.extend((what, row) for row in line.rows)
    return tuple(out)


def strip_key(name: str, row: str) -> str:
    """Ключ полосы в таблице линии: ряд движения — просто имя."""
    return row if name == "move" else f"{name}.{row}"


def strip_url(line: RaidLine, name: str, row: str) -> str:
    """Адрес полосы в бакете. Пусто — такой полосы линии не рисовали."""
    from bot.game.art import raid_base

    file = line.strips.get(strip_key(name, row), "")
    if not file or not line.folder:
        return ""
    return f"{raid_base()}{line.folder}/{file}"


def missing_strips(line: RaidLine) -> tuple[str, ...]:
    """Чего художник ещё не прислал. Пусто — комплект полон."""
    return tuple(
        strip_key(name, row)
        for name, row in rows_of(line)
        if strip_key(name, row) not in line.strips
    )


def zone_row(line: RaidLine, zone: str) -> str:
    """Каким рядом линия показывает удар в эту зону.

    У босса зоны нарисованы порознь, и ряд зовётся самой зоной. У
    охраны их три группы, и голова с корпусом идут одним рядом. Знает
    это линия, а не сцена: иначе таблица зон лежала бы в двух местах и
    однажды разошлась бы — удар в пояс показывался бы ударом в голову.
    """
    from bot.game.armed import ZONE_GROUP

    if zone in line.rows:
        return zone
    return ZONE_GROUP.get(zone, zone)


def lines_by_foe() -> dict[str, str]:
    """Каким противникам какая линия. Ключ — код шаблона из рейда.

    Код шаблона, а не оружие в руке: армейский меч лежит и в добыче,
    и ассасин двенадцатого уровня дерётся им законно — выйди он на
    сцену солдатом охраны, игрок решил бы, что сломалась игра. Кто
    рисуется рейдовой линией, решает то, кем он пришёл в бой.

    Список солдат берём у самого рейда: он там и заводится
    (`MILITARY_GUARDS`), и переписывать десять фамилий сюда значило бы
    завести второй состав караула.
    """
    from bot.game.raid import MILITARY_GUARDS

    out = {CELLAR_BOSS.code: CELLAR_BOSS.code}
    out.update({one.code: GUARD_PISTOL.code for one in MILITARY_GUARDS})
    return out


def raid_line_of(code: str, fighter=None) -> str:
    """Какой линией рисуется этот противник. Пусто — такого не рисовали.

    **Набор выбирает оружие в руке, а не счётчик выстрелов.** Обойма
    солдатского пистолета — восемь патронов, и кончается она в движке
    (`Fighter.spend_shot`), который сам перекладывает в руку армейский
    меч. Сцене остаётся посмотреть, что в руке сейчас: второй счётчик
    здесь разошёлся бы с первым на первой же правке обоймы, и боец
    махал бы мечом, продолжая стрелять.
    """
    line = raid_line(lines_by_foe().get(code, ""))
    if line is None:
        return ""
    held = _in_hand(fighter)
    while line.switches_to:
        later = raid_line(line.switches_to)
        if later is None or not later.weapon or held != later.weapon:
            break
        line = later
    return line.code


def _in_hand(fighter) -> str:
    """Код оружия в основной руке. Пусто — руки пусты или бойца нет."""
    gear = getattr(fighter, "equipment", None)
    weapon = gear.weapon if gear is not None else None
    return weapon.item.code if weapon is not None else ""


def is_raid_line(line: str) -> bool:
    """Это рейдовая линия образов, а не класс и не снаряжение игрока."""
    return line in ALL_RAID_LINES


__all__ = [
    "ALL_RAID_LINES",
    "FACES_LEFT",
    "FACES_RIGHT",
    "CELLAR_BOSS",
    "FRAMES_PER_STRIP",
    "GUARD_PISTOL",
    "GUARD_SWORD",
    "RAID_LINES",
    "RaidLine",
    "SETS",
    "ZONES",
    "is_raid_line",
    "lines_by_foe",
    "raid_line_of",
    "missing_strips",
    "raid_line",
    "rows_of",
    "strip_key",
    "strip_url",
    "zone_row",
]
