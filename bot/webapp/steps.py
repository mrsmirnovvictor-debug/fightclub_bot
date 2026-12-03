"""Лестница ступеней: что на какой ступени стоит и где ступень пуста.

Нужна владельцу, а не игре. Сверочный лист оружейной
(`bot/webapp/arsenal.py`) показывает вещи списком — каждую со своими
числами, — и этого хватает, пока вопрос про одну вещь. Вопрос про
перекладку другой: **сошлись ли числа со столом ступеней и не осталось
ли ступени, на которой классу нечего купить.** Глазами по списку из
сотни строк такое не видно: ступень пустует молча.

Поэтому здесь порядок обратный листу. Сперва ступень со своими
числами — урон, прибавка, цена, требование, полоса долей, — потом
вещи, которые на ней стоят, по видам урона. Чего на ступени нет, то
названо прямо: «дробящего нет» — это дыра, и она видна рядом с
числами, которые её ждут.

**Вещи вне стола собраны отдельно.** Наградное, звёздное, фанатская
полка, кибернетика и форма должности числа берут не из стола: их
назначает владелец. На лестнице они стояли бы ложью — вещь первой
ступени с уроном одиннадцатой выглядела бы как сломанная ступень. Но и
прятать их нельзя: уровень у них есть, и игрок встречает их наравне с
прилавочными. Поэтому они идут своим разделом, и у каждой написано, во
сколько раз её урон расходится со ступенью, на которой она стоит.
"""

from __future__ import annotations

from bot.content.ladder import (
    HEAVY_TIMES,
    PRIZE_STEPS,
    STEPS,
    share_cap,
    share_floor,
    step_of,
)
from bot.game.equipment import CATALOGUE, Item, ItemKind
from bot.game.mastery import WeaponFamily
from bot.webapp.arsenal import (
    CLUB_COUNTER,
    FAMILY_ORDER,
    IN_HANDS,
    counter_of,
    item_row,
)

# Сколько ступеней держит стол. Ровно столько, сколько уровней в игре:
# ступень без уровня никому не достанется
TOP_STEP = max(STEPS)


def apart_reason(item: Item) -> str:
    """Почему числа этой вещи не со стола. Пусто — значит со стола.

    Прилавок вещи называет `counter_of` — один на обе страницы: лист
    оружейной пишет его в карточке, лестница по нему же отделяет
    вещи, чьи числа назначены руками. Разойдись они — одна и та же
    вещь звалась бы на двух соседних страницах по-разному.
    """
    counter = counter_of(item)
    return "" if counter == CLUB_COUNTER else counter


def off_the_step(item: Item) -> float | None:
    """Во сколько раз средний урон вещи расходится со своей ступенью.

    Единица — вещь ровно по ступени. Щиты и то, чем не бьют, числа не
    сравнивают: урона у них нет, и делить нечего.
    """
    if not item.damage_max:
        return None
    step = step_of(item.level_required)
    want = step.damage * (HEAVY_TIMES if item.two_handed else 1.0)
    middle = (item.damage_min + item.damage_max) / 2
    return round(middle / want, 2)


def step_row(level: int, items: list[dict]) -> dict:
    """Одна ступень: её числа, её вещи и то, чего на ней нет."""
    step = STEPS[level]
    # Ступень клубная или наборная — по тому, чья цена на ней стоит.
    # Владелец переложил лавку через ступень: клубные вещи на чётных и
    # первой, наборы между ними
    # Призовая ступень — та, до которой лавка не доходит: выше десятой
    # покупать нечего, и доли стол там не держит. Писать на ней полосу
    # значило бы обещать потолок, которого нет: числа трофеям назначает
    # владелец руками
    prize = level in PRIZE_STEPS
    kind = "призовая" if prize else ("наборная" if step.set_price else "клубная")
    # Дыру считаем по живому: снятое с прилавка ступень не закрывает,
    # хоть и лежит на ней. Иначе ступень, с которой владелец убрал
    # последний нож, выглядела бы полной
    families = {
        row["family_code"]
        for row in items
        if row["family_code"] and not row["retired"]
    }
    return {
        "level": level,
        "kind": kind,
        "damage": step.damage,
        "heavy_damage": round(step.damage * HEAVY_TIMES, 1),
        "gain": step.gain,
        "heavy_gain": round(step.gain * HEAVY_TIMES),
        "price": step.set_price or step.club_price,
        "requires": step.requires,
        "cap": None if prize else round(share_cap(level) * 100),
        "floor": None if prize else round(share_floor(level) * 100),
        "items": items,
        # Дыры — только по оружию: щит вида не имеет, и спрашивать с
        # ступени «где дробящий щит» бессмысленно
        "gaps": [
            family.title
            for family in WeaponFamily
            if family.value not in families
        ],
    }


def steps_payload() -> dict:
    """Двенадцать ступеней с их вещами, а вне стола — своим разделом."""
    on_step: dict[int, list[dict]] = {level: [] for level in STEPS}
    apart: list[dict] = []
    for item in CATALOGUE.values():
        if item.kind not in IN_HANDS:
            continue
        row = item_row(item)
        why = apart_reason(item)
        if why:
            row["apart"] = why
            row["off"] = off_the_step(item)
            apart.append(row)
            continue
        # Снятое с прилавка на ступени не стоит: оно убрано из игры, и
        # дыру, которую оно закрывало, оно больше не закрывает. Считаем
        # его отдельно — владельцу видно, сколько ушло
        row["apart"] = ""
        row["off"] = off_the_step(item)
        on_step[min(max(item.level_required, 1), TOP_STEP)].append(row)

    def order(row: dict) -> tuple:
        return (
            FAMILY_ORDER.get(row["family_code"], len(FAMILY_ORDER)),
            row["kind"] != "Оружие",
            row["heavy"],
            row["title"],
        )

    for level in on_step:
        on_step[level].sort(key=order)
    apart.sort(key=lambda row: (row["level"], order(row)))

    steps = [step_row(level, on_step[level]) for level in sorted(STEPS)]
    live = [row for step in steps for row in step["items"] if not row["retired"]]
    return {
        "steps": steps,
        "apart": apart,
        "counts": {
            "steps": len(steps),
            "on_ladder": len(live),
            "retired": sum(
                1 for step in steps for row in step["items"] if row["retired"]
            ),
            "apart": len(apart),
            # Пустых ступеней не бывает «немножко»: ступень без оружия
            # — это уровень, на котором классу нечего купить
            "empty": sum(
                1
                for step in steps
                if not [row for row in step["items"] if not row["retired"]]
            ),
            "gaps": sum(len(step["gaps"]) for step in steps),
        },
        "heavy_times": HEAVY_TIMES,
    }


__all__ = ["steps_payload", "apart_reason", "off_the_step", "TOP_STEP"]
