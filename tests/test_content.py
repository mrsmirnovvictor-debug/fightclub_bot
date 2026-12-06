"""Договор о содержимом лавки: что должно быть верно про любую вещь.

Вещи живут в `bot/content/items.py`, и правит их не движок. Этот файл —
граница, за которую содержимому выходить нельзя: потолок процентов,
лестница урона и плоских прибавок, выносливости на вещах нет, картинка у
каждой своя. Прошла новая вещь этот тест — значит, она не ломает баланс
классов; не прошла — числа надо править, а не тест.

Баланс тестом не заменить: круг классов считает `tests/test_combat.py`,
и после каждого пака вещей его стоит прогнать целиком.
"""


from bot.game.classes import FIGHTER_CLASSES, Zone
from bot.game.economy import credits_per_level
from bot.game.equipment import (
    ALL_SLOTS,
    ART,
    CATALOGUE,
    EARLY_LEVELS,
    EARLY_SHARE_CAP,
    ITEMS,
    LATE_SHARE_CAP,
    MAGIC_ITEMS,
    RING_SLOTS,
    SHOWCASE,
    Item,
    Slot,
    WeaponHand,
    gear_share_cap,
    items_unlocked_at,
    weapon_share_cap,
    weapon_share_floor,
)


# ---------- чем вещь вообще может быть ----------


def test_catalogue_items_know_their_slot_and_price():
    for item in CATALOGUE.values():
        # За что вещь берут: кредиты в лавке клуба, звёзды у мага — или
        # никак, если это награда: её выдают, а не продают.
        assert item.price > 0 or item.stars > 0 or item.reward
        assert not (item.price and item.stars), f"{item.title}: и кредиты, и звёзды"
        assert not (item.reward and (item.price or item.stars)), (
            f"{item.title}: награда с ценником"
        )
        assert isinstance(item, Item)
        # Место у вещи одно, и у оружия его решает хват: основное и
        # двуручное — основная рука, второе — вторая. Два места
        # остались только у кольца: оно ложится в любую из трёх клеток
        if item.is_weapon:
            # Лёгкое оружие годится в обе руки: нож остаётся ножом в
            # любой. Тяжёлое и двуручное — только основная рука
            places = (
                (Slot.WEAPON, Slot.OFFHAND)
                if item.hand is WeaponHand.OFFHAND
                else (Slot.WEAPON,)
            )
        elif item.is_ring:
            places = RING_SLOTS
        else:
            places = (item.slot,)
        assert item.slots == places, item.code
        # Записан предмет в ту же клетку, в какую и надевается
        assert item.slot in item.slots, item.code


def test_no_two_items_share_a_code():
    """Код — ключ вещи и в каталоге, и в базе у каждого, кто её купил.

    Каталог собирается словарём, и двойник не ссорится, а молча затирает
    первую запись: у купленной вещи меняются числа, картинка и название,
    а в лавке одной вещи просто не оказывается. Коды у новых паков
    считаются от набора и слота (`set_<набор>_<слот>`), так что столкнуть
    два набора — дело одной опечатки.
    """
    codes = [item.code for item in ITEMS]
    doubles = sorted({code for code in codes if codes.count(code) > 1})
    assert not doubles, f"код на две вещи: {doubles}"
    assert len(CATALOGUE) == len(ITEMS)


def test_the_magic_counter_is_kept_out_of_the_club_shop():
    """Звёздный товар не лежит на прилавке за кредиты и не путается с ним."""
    assert MAGIC_ITEMS, "у мага пусто"
    for item in MAGIC_ITEMS:
        assert item.stars > 0 and item.price == 0
        assert item not in SHOWCASE
    assert all(not item.is_magic for item in SHOWCASE)


def test_the_whole_catalogue_lives_in_one_bucket():
    """Первого бакета больше нет: всё лежит в общем, включая кеды."""
    from bot.game.equipment import ART

    for item in CATALOGUE.values():
        assert item.picture.startswith(ART), f"{item.code}: не из общего бакета"


def test_percent_bonuses_stay_within_their_caps():
    """Проценты идут лестницей, и у одежды с оружием она разная.

    Главные доли живут на оружии: 30% на пятой ступени, 75% на
    десятой. Числа крупные намеренно — в бою они вычитаются парами, и
    решает разница, а не величина. Мелкая доля тонула в характеристиках:
    у трикстера с ассасином уворот и крит и без вещей упирались в свой
    потолок, и написанное на оружии в бой просто не доходило.

    Потолок у каждой ступени свой и стоит столбцом в
    `bot/content/ladder.py`: ровной формулы в нём нет — на восьмой
    ступени владелец осадил его обратно до сорока.

    У одежды полоса своя и держит сумму долей на одной вещи, а не каждую
    по отдельности: набор воина размазывает проценты по всем четырём
    парам, и мелкими долями из него собралась бы вещь сильнее крупной.
    Полоса идёт по уровню, от 5% на втором до 80% на девятом, — это и
    есть лестница сетов.

    Товар мага живёт по своим правилам: он и должен быть заметно сильнее,
    иначе за него не платили бы звёздами. Вещи с ручными числами помечены
    наградой и на прилавок не попадают — витрина проверяется целиком.
    """
    for item in SHOWCASE:
        shares = (item.accuracy, item.dodge, item.crit, item.anticrit, item.counter)
        if item.is_weapon:
            cap = weapon_share_cap(item.level_required)
            assert max(shares) <= cap + 1e-9, (
                f"{item.title}: {max(shares):.0%} > {cap:.0%}"
            )
            continue
        cap = gear_share_cap(item.level_required)
        assert sum(shares) <= cap + 1e-9, (
            f"{item.title}: всего {sum(shares):.0%} > {cap:.0%}"
        )


def test_every_weapon_of_its_tier_carries_the_share_of_its_tier():
    """Оружие своей ступени прибавляет заметно — иначе доля ничего не решает.

    Низ полосы — половина потолка своей ступени, и главная доля вещи
    обязана до него дотянуть. Вторая доля — ответ той паре, которой этот
    класс держит удар, — может быть и меньше: у трикстера контрудар
    вполовину уворота, потому что гасить крит — дело танка, и в этом весь
    круг.

    Половина, а не «пять пунктов»: с правок 30 ноября вещь несёт две-четыре
    доли, и у каждой ступени свой потолок. «Топор героя» девятой ступени
    стоит ровно на половине (25% против потолка 50%) — ниже него не
    опускается никто.
    """
    for item in SHOWCASE:
        if not item.is_weapon or item.level_required < EARLY_LEVELS:
            continue
        shares = (item.accuracy, item.dodge, item.crit, item.anticrit, item.counter)
        # Катана с двуручником долей не дают вовсе: они меняют проценты на
        # урон, и это честный выбор. А вот половина полосы — это уже
        # обещание, которого вещь не держит
        if not max(shares):
            continue
        floor = weapon_share_floor(item.level_required)
        assert max(shares) >= floor - 1e-9, (
            f"{item.title}: {max(shares):.0%} — ниже полосы {floor:.0%}"
        )


def test_the_pair_of_a_share_grows_along_with_it():
    """У каждой доли есть пара, и она идёт по той же лестнице.

    Уворот сбивается точностью, крит — антикритом. Если одна сторона
    выросла, а вторая осталась внизу, потолок и класс решают бой сами:
    трикстер становится неуязвимым, ассасин — неостановимым. Поэтому на
    каждой ступени оружия обе стороны обеих пар есть у кого-то из
    четверых, и в одной полосе.
    """
    from bot.game.equipment import CATALOGUE

    tiers: dict[int, list] = {}
    for item in CATALOGUE.values():
        if item.is_weapon and not item.is_magic and item.level_required >= EARLY_LEVELS:
            tiers.setdefault(item.level_required, []).append(item)

    for level, items in sorted(tiers.items()):
        floor = weapon_share_floor(level)
        for one, other in (("dodge", "accuracy"), ("crit", "anticrit")):
            mine = max(getattr(item, one) for item in items)
            answer = max(getattr(item, other) for item in items)
            if mine < floor:
                continue  # этой стороны на ступени нет вовсе — спорить не с чем
            assert answer >= floor - 1e-9, (
                f"{level} уровень: {one} на {mine:.0%}, а {other} только на "
                f"{answer:.0%} — пара разъехалась"
            )


def test_items_never_hand_out_endurance():
    """Выносливость растят только руками — вещи дают лишь запас здоровья."""
    for item in CATALOGUE.values():
        assert item.bonus.endurance == 0, item.title
    assert any(item.hp for item in CATALOGUE.values())


def test_every_weapon_adds_damage_and_it_grows_with_the_tier():
    """Лестница ступеней — про лавку клуба: у мага своя цена и свой отсчёт.

    Лестниц две, по весу: одноручное сравнивается с одноручным,
    двуручное с двуручным. Двуручное стоит на половину выше своей
    ступени (`test_two_handed_weapons_are_half_again_stronger`), и в
    одной лестнице с одноручным оно перекрывало бы следующую ступень:
    двуручный меч третьего уровня бьёт как одноручный четвёртого, и это
    не промах, а правило хвата.

    Внутри своего веса исключений нет: всё, что лежит на прилавке, в
    лестницу встаёт. Вещи с ручными числами торгуются не здесь — их
    выдают.
    """
    weapons = [item for item in SHOWCASE if item.is_weapon]
    assert weapons
    for heavy in (False, True):
        by_level: dict[int, list[float]] = {}
        for item in weapons:
            if item.two_handed is not heavy:
                continue
            assert item.damage_min > 0 and item.damage_max >= item.damage_min
            by_level.setdefault(item.level_required, []).append(
                (item.damage_min + item.damage_max) / 2
            )
        assert by_level, "вес без оружия вовсе"
        levels = sorted(by_level)
        for lower, upper in zip(levels, levels[1:]):
            assert max(by_level[lower]) < min(by_level[upper]), (
                f"{'двуручное' if heavy else 'одноручное'}: "
                f"оружие {upper} уровня не сильнее оружия {lower}"
            )


def test_weapon_spread_matches_the_character_of_its_class():
    """У ассасина оружие рвано́е, у танка ровное, у воина с трикстером середина.

    Ступени считаются по живому каталогу, а не по списку кодов: владелец
    разложил оружие по всем двенадцати уровням, и держать в проверке
    четвёрку кодов на ступень значило бы править её после каждого
    переноса. Берём уровень, смотрим, какие классы на нём стоят, и
    сверяем порядок разбросов среди тех, кто есть.

    Считается по видам, а не по классам: вид и есть класс, и повадку
    несёт он. Ножи с мечами рвано́е — ими колют и режут на выбор; дубины
    ровное — ими бьют; топоры середина. Прежде проверка шла по классам,
    и сломалась, когда владелец отдал трикстеру ножи, что прежде
    советовались ассасину: рваные ножи стали трикстерскими, а у ассасина
    на той же ступени остался меч поспокойнее.

    Двуручное в сравнение не идёт: у него своя лестница, на половину
    выше.
    """
    live = [
        item
        for item in CATALOGUE.values()
        if item.is_weapon
        and not item.retired
        and not item.two_handed
        and not item.reward
        and not item.stars
        and item.shelf != "cyber"
    ]

    def spread(item) -> float:
        return (item.damage_max - item.damage_min) / (item.damage_min + item.damage_max)

    checked = 0
    for level in range(1, 13):
        step = [item for item in live if item.level_required == level]
        if len(step) < 2:
            continue
        widest: dict[str, float] = {}
        for item in step:
            widest[item.family] = max(widest.get(item.family, 0.0), spread(item))
        sharp = max(
            (widest[name] for name in ("piercing", "slashing") if name in widest),
            default=None,
        )
        even = widest.get("crushing")
        middle = widest.get("chopping")
        if sharp is None or even is None:
            continue
        checked += 1
        assert sharp >= even, (level, widest)
        if middle is not None:
            assert sharp >= middle >= even, (level, widest)

    assert checked >= 6, f"ступеней с обоими краями нашлось {checked}"


def test_armour_covers_the_zone_it_is_worn_on():
    coverage = {
        "moto_helmet": (Zone.HEAD,),
        "biker_jacket": (Zone.CHEST, Zone.BELLY),
        "buckle_belt": (Zone.BELT,),
        "padded_pants": (Zone.BELT, Zone.LEGS),
        "army_boots": (Zone.LEGS,),
    }
    for code, zones in coverage.items():
        assert CATALOGUE[code].zones == zones, code
    # перчатки и оружие брони не дают вовсе
    assert CATALOGUE["battered_gloves"].zones == ()
    assert CATALOGUE["cleaver"].zones == ()


def test_every_tier_has_something_for_every_class():
    """В каждой партии товара есть вещь под каждый класс."""
    for level in (4, 5, 6, 7, 8, 9):
        covered = {code for item in items_unlocked_at(level) for code in item.for_classes}
        assert covered == set(FIGHTER_CLASSES), f"{level} уровень обошли: {covered}"


def test_a_tier_never_fits_into_one_level_of_income():
    """Развилка: за уровень партию не выкупить, но что-то из неё по карману."""
    income = credits_per_level()
    for level in (4, 5, 6, 7, 8):
        items = items_unlocked_at(level)
        cheapest_per_slot: dict = {}
        for item in items:
            best = cheapest_per_slot.get(item.slot)
            if best is None or item.price < best.price:
                cheapest_per_slot[item.slot] = item
        full_set = sum(item.price for item in cheapest_per_slot.values())
        assert full_set > income, f"{level} уровень: партия за {full_set} — не выбор"
        assert min(item.price for item in items) <= income * 4, (
            f"{level} уровень: даже самое дешёвое копить вечность"
        )


def test_pictures_are_wired_to_the_right_bucket():
    """Картинки предметов лежат в R2 и не повторяются у разных вещей."""
    from bot.game.equipment import ART, SHOWCASE

    pictures = [item.picture for item in SHOWCASE]
    assert pictures, "картинок нет вовсе"
    assert len(set(pictures)) == len(pictures), "две вещи делят одну картинку"
    assert all(picture.startswith("https://") for picture in pictures)

    for item in SHOWCASE:
        # Адрес обычно считается по коду; явный `image=` остался у старых
        # файлов, чьи имена под это правило не подходят
        assert item.picture.startswith(ART), f"{item.code}: не из бакета клуба"


def test_the_whole_catalogue_is_drawn():
    """Каждая вещь на прилавке нарисована — значков-заглушек не осталось."""
    from bot.game.equipment import SHOWCASE

    naked = [item.code for item in SHOWCASE if not item.picture]
    assert not naked, f"без картинки: {naked}"


def test_pictures_are_not_shared_between_items():
    """Одна картинка на две вещи — почти всегда промах при раскладке файлов."""
    from bot.game.equipment import SHOWCASE

    seen: dict[str, str] = {}
    for item in SHOWCASE:
        twin = seen.setdefault(item.picture, item.code)
        assert twin == item.code, f"{item.code} и {twin} делят картинку"


def test_the_boosted_gear_is_what_the_owner_asked_for():
    """Числа этих четырёх заданы вручную — держим их под присмотром."""
    from bot.game.equipment import get_item

    bandana = get_item("test_bandana")
    assert (bandana.intuition, bandana.crit, bandana.anticrit) == (5, 0.35, 0.25)

    wraps = get_item("test_wraps")
    assert (wraps.strength, wraps.dodge, wraps.counter, wraps.accuracy) == (
        5, 0.15, 0.15, 0.05
    )

    sneakers = get_item("test_sneakers")
    assert (sneakers.agility, sneakers.dodge, sneakers.crit) == (5, 0.15, 0.15)

    shirt = get_item("test_shirt")
    assert (shirt.strength, shirt.agility, shirt.intuition, shirt.hp) == (3, 3, 3, 60)


def test_the_reward_gear_never_reaches_the_counter():
    """Наградные вещи не купить и в эталонный комплект не взять.

    Это и есть шов между наградой и балансом: числа выше потолка не
    должны попадать ни на прилавок, ни в расчёт, по которому меряют
    силу класса. Список берём из самого каталога (`reward=True`), а не
    из отдельного перечня: перечень разошёлся бы с каталогом молча.
    """
    from bot.game.equipment import CATALOGUE, SHOWCASE
    from bot.game.reference import best_kit

    rewards = {code for code, item in CATALOGUE.items() if item.reward}
    assert rewards, "наградных вещей в каталоге не осталось вовсе"

    shelf = {item.code for item in SHOWCASE}
    assert not rewards & shelf, sorted(rewards & shelf)

    for fclass in FIGHTER_CLASSES.values():
        for level in range(1, 11):
            kit = {item.code for item in best_kit(fclass, level).values()}
            assert not kit & rewards, (fclass.code, sorted(kit & rewards))


def test_the_reference_kit_is_one_a_fighter_could_actually_wear():
    """Эталонная сборка носима: двуручного меча со щитом в ней не бывает.

    По этой сборке меряется баланс и по ней одевают городских — зомби
    станции, охрану, патруль. Пока двуручного хвата не было, щит и
    двуручный меч уживались в ней молча; с хватом такая сборка стала
    описывать бойца, которого не бывает, — и мерила бы она его же.

    Эталон при этом берёт оружие в одну руку: из двух одинаково хороших
    вещей ту, рядом с которой встаёт щит. Двуручное — выбор игрока со
    своей ценой, а эталон должен быть серединой, а не крайностью.
    """
    from bot.game.equipment import SHOWCASE, Slot
    from bot.game.reference import best_kit

    for fclass in FIGHTER_CLASSES.values():
        for level in range(1, 16):
            kit = best_kit(fclass, level)
            weapon = kit.get(Slot.WEAPON)
            if weapon is None:
                continue
            one_handed = [
                item
                for item in SHOWCASE
                if item.slot is Slot.WEAPON
                and item.level_required <= level
                and not item.two_handed
            ]
            if one_handed:
                assert not weapon.two_handed, (fclass.code, level, weapon.code)
            else:  # pragma: no cover - одноручное есть на всех уровнях
                assert Slot.OFFHAND not in kit, (fclass.code, level)
            # Щит рядом с двуручным не стоит никогда
            assert not (weapon.two_handed and Slot.OFFHAND in kit)


# ---------- лестницы: чем выше уровень, тем крупнее числа ----------


def flat_cap(level: int) -> int:
    """Потолок плоской прибавки к силе, проворству или интуиции.

    Прибавка растёт по ступени за два уровня. Потолок нужен именно
    плоским числам: проценты режет `MAX_DODGE_CHANCE` и его соседи уже в
    бою, а +5 к проворству на вещи первого уровня ничем не режется и
    перебивает всю разницу между классами. На этом круг классов и
    ломался, пока усиленные вещи лежали на прилавке.

    Ступеньку сдвинул пак сетов: футболка в нём только статами и торгует
    (брони на ней нет вовсе), и на шестом уровне даёт +4 в профильное.
    Лестница от этого не пропала — просто начинается на ступень выше.
    """
    return max(1, (level + 2) // 2)


def test_flat_bonuses_grow_by_the_ladder():
    """Плоские прибавки не обгоняют свой уровень.

    У двуручного потолок на половину выше: прибавки у него по тому же
    правилу, что и урон, — половина сверху против обычного оружия
    ступени (`test_two_handed_weapons_are_half_again_stronger`).
    """
    for item in SHOWCASE:
        cap = flat_cap(item.level_required)
        if item.two_handed:
            cap = round(cap * 1.5)
        for stat in ("strength", "agility", "intuition"):
            value = getattr(item, stat)
            assert value <= cap, (
                f"{item.title}: +{value} к {stat} на {item.level_required} уровне"
            )


def test_prices_grow_with_the_level_inside_a_slot():
    """В своём слоте вещь дороже предыдущей ступени — иначе выбор пустой."""
    for slot in ALL_SLOTS:
        by_level: dict[int, list[int]] = {}
        for item in SHOWCASE:
            if item.slot is slot:
                by_level.setdefault(item.level_required, []).append(item.price)
        levels = sorted(by_level)
        for lower, upper in zip(levels, levels[1:]):
            assert max(by_level[lower]) <= max(by_level[upper]), (
                f"{slot.value}: {upper} уровень не дороже {lower}"
            )


# ---------- дыры на прилавке ----------


LAG = 3  # на сколько уровней класс может отстать в одном слоте


def test_no_class_is_left_without_a_slot_for_long():
    """У каждого класса в каждом слоте есть что-то не слишком старое.

    Считает не «есть ли вещь вообще», а как далеко она отстала от
    свежайшей в этом же слоте. Танк сидел на поясе второго уровня до
    самого шестого, пока весь пятый уровень поясов разобрали ассасин с
    трикстером, — и проигрывал ассасину там, где должен выигрывать.
    """
    for fclass in FIGHTER_CLASSES.values():
        for level in range(2, 11):
            for slot in ALL_SLOTS:
                shelf = [
                    item
                    for item in SHOWCASE
                    if item.slot is slot and item.level_required <= level
                ]
                if not shelf:
                    continue
                newest = max(item.level_required for item in shelf)
                mine = [item for item in shelf if fclass.code in item.for_classes]
                if not mine:
                    continue  # своего нет вовсе — возьмёт чужое, это честно
                best = max(item.level_required for item in mine)
                assert newest - best <= LAG, (
                    f"{fclass.title}: в слоте {slot.value} на {level} уровне "
                    f"вещь {best} уровня против {newest}"
                )


# ---------- картинки ----------


# Файлы, чьи имена сложились до правила «картинка лежит под кодом вещи».
# Новым вещам сюда не добавляться: их адрес считается из кода.
LEGACY_PICTURES = frozenset(
    item.code for item in ITEMS if item.image and not item.image.endswith(
        f"/items/{item.code}.jpeg"
    )
)


def test_new_items_take_their_picture_from_their_code():
    """Адрес картинки не пишут руками: его даёт код вещи.

    Исключение — старые файлы: их имена сложились раньше правила, и
    список закрыт — он собирается из того, что уже лежит в каталоге.
    Появилась вещь вне списка с явным `image=` — значит, файл назвали не
    по коду, и его проще переименовать, чем заводить второе правило.

    Правило одно на все слоты: и футболки, и оружие новых паков лежат в
    `items/` под своим кодом. Отдельные папки (`shirts/`, `weapons/`,
    `add/`) остались только у старых файлов.
    """
    from bot.game import art

    for item in ITEMS:
        if item.code in LEGACY_PICTURES:
            continue
        assert not item.image, (
            f"{item.code}: адрес картинки задан руками — назовите файл "
            f"{item.code}.jpeg и положите в items/, строка image= не нужна"
        )
        assert item.picture == art.item(item.code)


def test_every_item_has_a_picture_of_its_own():
    """У каждой вещи свой файл: общая картинка — промах при раскладке."""
    seen: dict[str, str] = {}
    for item in SHOWCASE:
        assert item.picture.startswith(ART), f"{item.code}: не из бакета клуба"
        twin = seen.setdefault(item.picture, item.code)
        assert twin == item.code, f"{item.code} и {twin} делят картинку"


# ---------- снятое с прилавка ----------


def test_the_sets_took_over_the_whole_wardrobe():
    """Пак закрыл все семь носимых слотов для всех четырёх классов."""
    from bot.content.items import SET_PIECES
    from bot.game.equipment import Slot

    assert len(SET_PIECES) == 84
    wardrobe = {
        Slot.HEAD, Slot.SHIRT, Slot.BELT, Slot.GLOVES,
        Slot.JACKET, Slot.PANTS, Slot.BOOTS,
    }
    for slot in wardrobe:
        covered = {
            code
            for item in SET_PIECES
            if item.slot is slot
            for code in item.for_classes
        }
        assert covered == set(FIGHTER_CLASSES), f"{slot.value}: {covered}"
    for item in SET_PIECES:
        assert not item.shelf and not item.retired and item.price > 0, item.code
        assert item.code.startswith("set_"), item.code


def test_the_pack_reached_the_second_hand_with_twelve_shields():
    """Двенадцать щитов: по одному на набор трёх линий, по четыре на класс.

    Ассасинских в паке нет, и это не пропуск: ассасин бьёт первым и
    насмерть, щит ему не по роли. Надеть он его всё равно может —
    `for_classes` подсказывает витрине, кому вещь в первую очередь, а не
    запирает её, — поэтому старые щиты лавки с прилавка не ушли: своей
    вещи в этой руке у ассасина так и нет, и витрина предлагает ему
    крышку от бочки со щитком.
    """
    from bot.content.items import SET_SHIELDS
    from bot.game.art import set_piece
    from bot.game.equipment import ItemKind

    # Чей это щит и в какой папке бакета лежит его картинка
    lines = {
        "tank": ("avenger", "boxer", "army", "bouncer"),
        "warrior": ("sport", "biker", "fighter", "hero"),
        "trickster": ("plut", "croupier", "lovkach", "cardsharp"),
    }
    classes = {"tank": "tank", "warrior": "warrior", "trickster": "rogue"}

    assert len(SET_SHIELDS) == 12
    by_kit = {item.code.split("_")[1]: item for item in SET_SHIELDS}
    assert set(by_kit) == {kit for kits in lines.values() for kit in kits}

    for line, kits in lines.items():
        for kit in kits:
            item = by_kit[kit]
            assert item.code == f"set_{kit}_shield"
            assert item.slot is Slot.OFFHAND and item.kind is ItemKind.SHIELD
            assert item.for_classes == (classes[line],), item.code
            assert item.picture == set_piece(line, kit, "shield"), item.code
            # Щит стоит на клубном прилавке и за кредиты
            assert not item.shelf and not item.retired and item.price > 0

    # Ступени те же, что у наборов, и на каждой — все три класса
    tiers: dict[int, set[str]] = {}
    for item in SET_SHIELDS:
        tiers.setdefault(item.level_required, set()).update(item.for_classes)
    assert sorted(tiers) == [2, 5, 7, 9]
    for level, covered in tiers.items():
        assert covered == {"tank", "warrior", "rogue"}, level
    assert "assassin" not in {code for item in SET_SHIELDS for code in item.for_classes}

    # Старые щиты остались на витрине: ассасину витрина предлагает только их
    shelf = {item.code for item in SHOWCASE}
    assert {"bar_lid", "buckler", "road_sign", "riot_shield"} <= shelf


def test_the_shields_weigh_what_their_class_weighs():
    """Танку тяжёлый, воину средний, трикстеру лёгкий — так их и прислали.

    Вес считается бронёй и запасом здоровья: на каждой ступени у танка
    их больше, чем у воина, а у воина — чем у трикстера. Доля у каждого
    своя: танку антикрит (крит по кругу гасит он), трикстеру уворот,
    который щитом обычно теряют, воину — по чуть-чуть от каждой пары.

    Точности на танковом щите нет, как и на остальных танковых вещах: ею
    сбивается уворот, то есть это ответ трикстеру, а трикстер по кругу
    танка и бьёт.
    """
    from bot.content.items import SET_SHIELDS

    mine = {
        level: {
            item.for_classes[0]: item
            for item in SET_SHIELDS
            if item.level_required == level
        }
        for level in (2, 5, 7, 9)
    }
    for level, kit in mine.items():
        tank, warrior, rogue = kit["tank"], kit["warrior"], kit["rogue"]
        for heavy, light in ((tank, warrior), (warrior, rogue)):
            assert heavy.armor_max >= light.armor_max, level
            assert heavy.hp >= light.hp, level
        assert tank.armor_max > rogue.armor_max and tank.hp > rogue.hp, level

        assert tank.anticrit and not tank.accuracy and not tank.dodge, level
        assert rogue.dodge and not rogue.anticrit, level
        # Воину — по чуть-чуть от каждой пары, начиная с пятой ступени:
        # на второй у всего пака доля всего одна, пять процентов
        if level > 2:
            assert warrior.dodge and warrior.crit and warrior.anticrit, level


def test_the_pack_reached_the_hand_with_sixteen_weapons():
    """Шестнадцать оружий: по одному на каждый набор, включая ассасинские.

    Щита ассасину не нарисовали, а оружие нарисовали всем: прикрываться
    ему нечем, а бить есть чем. Уровень у оружия — по старшей вещи
    набора, и это не выдумка теста: по ней набор и собирают.
    """
    from bot.content.items import SET_PIECES, SET_SHIELDS, SET_TITLES, SET_WEAPONS
    from bot.game.art import set_piece
    from bot.game.equipment import ItemKind, JEWEL_ITEMS

    lines = {"tank": "tank", "warrior": "warrior", "rogue": "trickster",
             "assassin": "assassin"}
    assert len(SET_WEAPONS) == 16
    # Форма начальника — набор без прилавка: оружие у неё своё, и в
    # пачку покупных сетовых стволов она не входит
    assert {item.kit for item in SET_WEAPONS} == set(SET_TITLES) - {"chief"}

    # Старшая вещь набора — по ней считается уровень оружия
    top: dict[str, int] = {}
    for item in list(SET_PIECES) + list(SET_SHIELDS) + list(JEWEL_ITEMS):
        if item.kit:
            top[item.kit] = max(top.get(item.kit, 0), item.level_required)

    prices = {3: 120, 5: 180, 7: 300, 9: 500}
    for item in SET_WEAPONS:
        kit = item.kit
        fclass = item.for_classes[0]
        assert item.code == f"set_{kit}_weapon"
        assert item.slot is Slot.WEAPON and item.kind is ItemKind.WEAPON
        assert len(item.for_classes) == 1
        assert item.picture == set_piece(lines[fclass], kit, "weapon"), item.code
        assert item.instrumental, f"{item.code}: нечем бить в тексте боя"
        assert item.level_required == top[kit], (
            f"{item.code}: {item.level_required} уровень при наборе до {top[kit]}"
        )
        assert item.price == prices[item.level_required], item.code
        # Оружие набора лежит на клубном прилавке и за кредиты
        assert not item.shelf and not item.retired and not item.reward

    # Четыре ступени, и на каждой все четыре класса
    tiers: dict[int, set[str]] = {}
    for item in SET_WEAPONS:
        tiers.setdefault(item.level_required, set()).update(item.for_classes)
    assert sorted(tiers) == [3, 5, 7, 9]
    for level, covered in tiers.items():
        assert covered == set(FIGHTER_CLASSES), level


def test_a_set_weapon_alone_does_not_beat_the_club_one():
    """Набор стоит между клубными ступенями — за комплект, а не за вещь.

    Лавка встала на уровни 1, 2, 4, 6, 8, 10 и 12, наборы на 3, 5, 7 и
    9: оружие набора сильнее лавочного уровнем ниже и слабее лавочного
    уровнем выше. Так и платят — за комплект, который поднимает это
    оружие множителем, а не за саму вещь.

    Доля у набора в полосе своей ступени, как и у лавочного оружия:
    наборная ступень стоит выше клубной, и платят за комплект и за
    множитель, который он даёт, а не за долю.
    """
    from bot.content.items import SET_WEAPONS
    from bot.content.ladder import share_cap, share_floor, step_of

    def middle(item):
        return (item.damage_min + item.damage_max) / 2

    shares = lambda item: (  # noqa: E731
        item.accuracy, item.dodge, item.crit, item.anticrit, item.counter
    )

    checked = 0
    for raw in SET_WEAPONS:
        item = CATALOGUE[raw.code]
        level = item.level_required
        step = step_of(level)
        want = step.damage * (1.5 if item.two_handed else 1.0)
        assert abs(middle(item) - want) <= 0.5, (
            f"{item.title}: {middle(item)} против ступени {want}"
        )
        # Соседи по лестнице: лавочное уровнем ниже и уровнем выше
        lower = [
            one
            for one in SHOWCASE
            if one.is_weapon and not one.kit and not one.two_handed
            and one.level_required == level - 1
        ]
        upper = [
            one
            for one in SHOWCASE
            if one.is_weapon and not one.kit and not one.two_handed
            and one.level_required == level + 1
        ]
        if not item.two_handed and lower and upper:
            checked += 1
            assert middle(item) > max(middle(one) for one in lower), item.code
            assert middle(item) < min(middle(one) for one in upper), item.code
        top = max(shares(item))
        if top:
            assert top >= share_floor(level) - 1e-9, (
                f"{item.title}: доля {top:.0%}, низ полосы {share_floor(level):.0%}"
            )
            assert top <= share_cap(level) + 1e-9, (
                f"{item.title}: доля {top:.0%}, потолок {share_cap(level):.0%}"
            )

    assert checked >= 8, f"наборных вещей между ступенями нашлось {checked}"

def test_every_thing_of_a_set_knows_its_set():
    """У вещи набора записан сам набор, а не только приставка в коде.

    По этому полю считается комплект на бойце (`Equipment.kits`), и если
    вещь о своём наборе не знает, она тихо перестаёт в него входить —
    оружие при этом работает на 100%, и заметить это глазом нельзя.
    """
    from bot.content.items import SET_TITLES

    for item in CATALOGUE.values():
        if item.code.startswith("set_"):
            assert item.kit, f"{item.code}: вещь набора без набора"
            assert item.code.startswith(f"set_{item.kit}_"), item.code
            assert item.kit in SET_TITLES, f"{item.kit}: набор без названия"
        elif item.is_duty and item.kit:
            # Служебная форма — тоже набор, но код у неё свой: она не с
            # прилавка, и приставка `set_` разводила бы её с покупными.
            # Набором служебное бывает не всегда: форма начальника — это
            # тринадцать вещей и общая лестница, а патрульному выдают
            # одну вещь, и складывать её не с чем
            assert item.kit in SET_TITLES, f"{item.kit}: набор без названия"
        else:
            assert not item.kit, f"{item.code}: набор у вещи вне наборов"


def test_the_old_wardrobe_left_the_counter_but_not_the_catalogue():
    """Снятая вещь уходит с витрины и остаётся всюду, где она уже есть.

    Цену у неё никто не отбирал: по ней лавка принимает вещь обратно, по
    ней же комиссионка держит рамки. Иначе снятие с прилавка тихо
    превратило бы чужой гардероб в вещи без цены — а их на комиссионке
    можно просить сколько угодно.
    """
    from bot.content.items import RETIRED_GEAR
    from bot.game.equipment import CATALOGUE, SHOWCASE
    from bot.game.market import buyback, has_counter_price

    shelf = {item.code for item in SHOWCASE}
    assert RETIRED_GEAR, "снимать оказалось нечего"
    for code in RETIRED_GEAR:
        item = CATALOGUE[code]
        assert item.retired, code
        assert code not in shelf, f"{code} остался на витрине"
        assert not item.is_weapon and not item.is_shield, f"{code}: оружие не снимали"
        assert has_counter_price(item) and buyback(item) > 0, code

    # Снятого в витрине нет вовсе, и наоборот
    assert not shelf & RETIRED_GEAR
    for item in SHOWCASE:
        assert not item.retired, item.code


def test_the_only_old_shirt_left_is_the_one_the_pack_rewrote():
    """Майку пак не заменил, а переписал: код и картинка прежние."""
    from bot.game.art import shirt
    from bot.game.equipment import CATALOGUE, SHOWCASE

    майка = CATALOGUE["wife_beater"]
    assert майка in SHOWCASE and not майка.retired
    assert (майка.hp, майка.price, майка.level_required) == (30, 50, 1)
    assert майка.picture == shirt("wife_beater")
    assert not майка.for_classes, "майка всем"

    old = [
        item
        for item in SHOWCASE
        if not item.is_weapon and not item.is_shield
        and not item.code.startswith("set_")
    ]
    assert [item.code for item in old] == ["wife_beater"]


# ---------- фанатский магазин: свой прилавок ----------
#
# «Северный Вал» торгует не следующей ступенью клубной лавки, а своей
# линией: десятый уровень, от тысячи кредитов — десять уровней дохода за
# одну вещь. Поэтому в витрину клуба эти вещи не входят и лестницу цен за
# собой не тянут. Но потолки процентов и плоских прибавок на них те же:
# именно они держат круг классов, а круг в фанатских комплектах
# проверяет tests/test_combat.py.


def fan_items():
    from bot.game.equipment import FAN_ITEMS

    return FAN_ITEMS


def test_the_fan_shelf_is_a_counter_of_its_own():
    """Фанатский товар не лежит на витрине клуба и не путается с ней.

    Одежда тут десятого уровня и от тысячи кредитов — ступень выше
    клубной и цена вдвое; оружие стоит столько же, но уровни у него
    свои, как владелец разложил. Украшения — исключение, и оно нарочное:
    числа у них ровно те же, что у ювелира на девятой ступени, поэтому и
    уровень с ценой ювелирные. Платят за вид и за то, что это падает с
    рейда, а не за силу.
    """
    from bot.game.equipment import FAN_SHELF, JEWEL_SLOTS, SHOWCASE

    assert len(fan_items()) == 42, "пак приехал не целиком"
    shelf = {item.code for item in SHOWCASE}
    for item in fan_items():
        assert item.shelf == FAN_SHELF, item.code
        assert item.code not in shelf, f"{item.code} попал на витрину клуба"
        assert not item.stars and not item.reward, item.code
        if item.slot in JEWEL_SLOTS:
            assert item.level_required == 9, item.code
            assert item.price in (200, 500), f"{item.code}: не ювелирная цена"
            continue
        assert item.price >= 1000, f"{item.code}: {item.price} — не фанатская цена"
        if item.is_weapon:
            # Оружие владелец разложил по уровням вместе со всем
            # остальным: фанатский нож опустился на второй, бита на
            # восьмой. Цена при этом осталась призовой — её платят за
            # вид и за то, что это падает с рейда
            assert 1 <= item.level_required <= 10, item.code
            continue
        assert item.level_required == 10, item.code


def test_raid_loot_stands_on_the_level_of_its_raid():
    """С рейда падает только то, что стоит на его ступени.

    Рейд — это уровень: стычка с футбольными фанатами десятого,
    секретная база двенадцатого. Добыча обязана быть той же ступени, и
    держать это правилом, а не памятью, пришлось после двух случаев
    подряд: складной нож уехал на вторую ступень, а энергетический меч
    на десятую, и обе вещи продолжали падать с рейдов, которым они не
    по росту. На листе такое видно только если знать, куда смотреть.

    Украшения — названное исключение: числа у них ровно девятой
    ступени ювелира, так решил владелец, и уровень с ценой у них
    поэтому ювелирные (`test_the_fan_jewels_are_the_jewellers_ninth_step`).
    """
    from bot.game.equipment import JEWEL_SLOTS, shelf_of
    from bot.game.raid import HOOLIGAN_RAID, MILITARY_RAID

    checked = 0
    for raid in (HOOLIGAN_RAID, MILITARY_RAID):
        shelf = raid.spoils.item_shelf
        assert shelf, raid.title
        loot = shelf_of(shelf)
        assert loot, shelf
        for item in loot:
            if item.slot in JEWEL_SLOTS:
                continue
            checked += 1
            assert item.level_required == raid.foe_level, (
                f"{item.title}: {item.level_required} ступень, "
                f"а рейд {raid.foe_level}"
            )
    assert checked >= 45, f"добычи нашлось {checked}"


def test_the_fan_shelf_has_a_ceiling_of_its_own():
    """У фанатской одежды полоса своя и на ступень выше клубной.

    Раньше потолок был общий и маленький — десять процентов на вещь.
    Пока клубная одежда торговала теми же крохами, это держалось; с
    паком сетов клубная вещь девятого уровня стала нести до 80%, и
    фанатская за тысячу с лишним кредитов оказалась слабее сета за
    пятьсот. Приз с рейда превратился в утешительный.

    Полоса потолком и осталась — просто своя: 1.30 против клубных 0.80.
    Плоские прибавки по-прежнему считаются по общей лестнице, и
    выносливости на фанатских вещах нет, как и на всех прочих.
    """
    from bot.game.equipment import FAN_SHARE_CAP

    for item in fan_items():
        shares = (item.accuracy, item.dodge, item.crit, item.anticrit, item.counter)
        if item.is_weapon:
            cap = weapon_share_cap(10)
            assert max(shares) <= cap + 1e-9, f"{item.title}: {max(shares):.0%}"
        else:
            assert sum(shares) <= FAN_SHARE_CAP + 1e-9, (
                f"{item.title}: всего {sum(shares):.0%}"
            )
        for stat in ("strength", "agility", "intuition"):
            assert getattr(item, stat) <= flat_cap(item.level_required), item.title
        assert item.bonus.endurance == 0, item.title


def test_the_fan_shelf_beats_the_club_sets_it_costs_twice_as_much_as():
    """За фанатскую вещь просят вдвое — и она обходит сет девятого.

    Это и есть смысл «Северного Вала»: приз с рейда и цель, ради которой
    копят. Сравниваем по слоту с тем, что боец этого класса надел бы из
    клубной лавки, — ни по одному числу фанатская вещь уступать не может.

    Щиты сюда приехали позже одежды: пока в клубной лавке в этой руке
    лежал штурмовой щит за 220 кредитов, фанатский обходил его и без
    проверки. С сетовыми щитами у него появился соперник за 500, который
    обходил его вчетверо, — и числа фанатских щитов подняли. Оружие
    по-прежнему мимо: своего в паке сетов нет вовсе.
    """
    from bot.game.classes import FIGHTER_CLASSES
    from bot.game.reference import best_kit

    # Чья это линия: ассасинскую вещь носит и трикстер, но мерят её по
    # ассасину — свою линию трикстер и так возьмёт, она дороже
    primary = {
        "fan_assassin": "assassin", "fan_rogue": "rogue",
        "fan_warrior": "warrior", "fan_boss": "tank",
    }
    club = {code: best_kit(fclass, 10) for code, fclass in FIGHTER_CLASSES.items()}
    numbers = (
        "strength", "agility", "intuition", "hp", "armor_min", "armor_max",
        "accuracy", "dodge", "crit", "anticrit", "counter",
    )

    checked = 0
    for item in fan_items():
        if item.is_weapon:
            continue  # оружию клубного соперника в паке нет
        line = next(key for key in primary if item.code.startswith(key))
        if item.slot not in club[primary[line]]:
            continue  # украшения — своя лестница, их проверяет тест ниже
        rival = club[primary[line]][item.slot]
        for name in numbers:
            assert getattr(item, name) >= getattr(rival, name), (
                f"{item.title} слабее, чем «{rival.title}», по «{name}»: "
                f"{getattr(item, name)} против {getattr(rival, name)}"
            )
        assert item.price > rival.price * 2, f"{item.code}: дешевле двух сетовых"
        checked += 1
    assert checked == 30, "фанатская одежда приехала не целиком"


def test_the_fan_jewels_are_the_jewellers_ninth_step():
    """Фанатское украшение — та же девятая ступень, только в своём виде.

    Числа заданы владельцем: «ровно 9-я ступень ювелира». Значит, каждое
    из восьми повторяет украшение ювелира — кулон свой по классу, кольцо
    из трёх сильных, — и сверить это можно числом к числу, а не на глаз.
    Разойдутся — фанатская полка начнёт тихо обгонять ювелира, и приз с
    рейда перестанет быть равным обмену, каким его задумали.
    """
    from bot.game.equipment import JEWEL_ITEMS, JEWEL_SLOTS, Slot

    # Чей кулон и какое из сильных колец повторяет эта линия
    same = {
        "fan_boss_necklace": "set_bouncer_necklace",
        "fan_warrior_necklace": "set_hero_necklace",
        "fan_assassin_necklace": "set_killer_necklace",
        "fan_rogue_necklace": "set_cardsharp_necklace",
        "fan_boss_ring": "ring_guard",
        "fan_warrior_ring": "ring_balance",
        "fan_assassin_ring": "ring_luck",
        "fan_rogue_ring": "ring_luck",
    }
    jeweller = {item.code: item for item in JEWEL_ITEMS}
    numbers = (
        "strength", "agility", "intuition", "hp", "armor_min", "armor_max",
        "accuracy", "dodge", "crit", "anticrit", "counter",
    )

    mine = [item for item in fan_items() if item.slot in JEWEL_SLOTS]
    assert {item.code for item in mine} == set(same), "украшений на полке не восемь"
    for item in mine:
        twin = jeweller[same[item.code]]
        assert twin.level_required == 9, twin.code
        for name in numbers:
            assert getattr(item, name) == getattr(twin, name), (
                f"{item.title}: «{name}» {getattr(item, name)} против "
                f"{getattr(twin, name)} у «{twin.title}»"
            )
        assert item.price == twin.price, f"{item.code}: цена не ювелирная"
        # Кольцо лежит в правой клетке и раздаёт себе остальные две,
        # кулон — в своей: иначе на гопнике оно не наденется втрое
        assert item.slot in (Slot.NECKLACE, Slot.RING_RIGHT), item.code


def test_the_fan_gloves_close_the_last_empty_slot():
    """Перчатки закрыли последний пустой слот линии — по паре на класс.

    Брони на них нет и быть не может: кулак не зона удара, и число брони
    на перчатке никуда не пришло бы. Поэтому берут они статами и долями —
    и, как вся линия, обходят клубные перчатки девятого уровня, иначе за
    них незачем платить вдвое.
    """
    from bot.game.classes import FIGHTER_CLASSES
    from bot.game.equipment import CATALOGUE, Slot

    pairs = {
        "fan_boss_gloves": ("tank", "set_bouncer_gloves"),
        "fan_warrior_gloves": ("warrior", "set_hero_gloves"),
        "fan_assassin_gloves": ("assassin", "set_killer_gloves"),
        "fan_rogue_gloves": ("rogue", "set_cardsharp_gloves"),
    }
    mine = [item for item in fan_items() if item.slot is Slot.GLOVES]
    assert {item.code for item in mine} == set(pairs), "перчаток не четыре"
    assert {code for item in mine for code in item.for_classes} == set(FIGHTER_CLASSES)

    for item in mine:
        fclass, rival_code = pairs[item.code]
        assert item.for_classes == (fclass,), item.code
        assert not item.armor_min and not item.armor_max, (
            f"{item.code}: броня на перчатке никуда не приходит"
        )
        assert not item.zones, item.code
        rival = CATALOGUE[rival_code]
        for name in ("strength", "agility", "intuition", "hp",
                     "accuracy", "dodge", "crit", "anticrit", "counter"):
            assert getattr(item, name) >= getattr(rival, name), (
                f"{item.title}: «{name}» слабее клубных перчаток"
            )
        assert item.price > rival.price * 2, f"{item.code}: дешевле двух клубных"
    # Танку точности не писать: ею сбивается уворот, то есть это ответ
    # трикстеру, который по кругу танка и бьёт. На клубных танковых вещах
    # её нет по той же причине
    assert not CATALOGUE["fan_boss_gloves"].accuracy


def test_the_light_shield_is_the_tricksters_own():
    """Лёгкий щит: брони меньше, чем у доски лидера, зато он даёт уворот.

    Щит в фанатской линии был один — тяжёлый, танковый, и трикстер
    дрался с пустой рукой. Этот его: блок всё равно на все зоны, но
    носить его можно, не теряя уворота, — он сам его и прибавляет.
    """
    from bot.game.equipment import CATALOGUE, ItemKind, Slot

    light, heavy = CATALOGUE["fan_rogue_shield"], CATALOGUE["fan_boss_shield"]

    assert light.kind is ItemKind.SHIELD and light.slot is Slot.OFFHAND
    assert light.for_classes == ("rogue",)
    assert light.dodge > 0 and light.armor_min > 0
    assert light.armor_max < heavy.armor_max, "лёгкий щит не легче тяжёлого"
    assert not heavy.dodge, "у доски лидера уворота не было и нет"
    assert light.zones and light.price < heavy.price


def test_the_fan_shelf_dresses_every_class():
    """Четыре линии, и каждому классу есть что надеть.

    Тяжёлую носит танк, среднюю — воин, лёгких две: у ассасина она под
    крит, у трикстера под уворот. Класс, которому в магазине нечего
    взять, туда и не пойдёт, а вещи оттуда встретит на чужих плечах.
    """
    covered = {code for item in fan_items() for code in item.for_classes}
    assert covered == set(FIGHTER_CLASSES), covered

    for fclass in FIGHTER_CLASSES.values():
        mine = [item for item in fan_items() if fclass.code in item.for_classes]
        assert len(mine) >= 6, f"{fclass.title}: в магазине всего {len(mine)} вещей"


def test_fan_weapons_are_worth_their_price():
    """Фанатское оружие сильнее клубного своей ступени — иначе за него не платят.

    Сравнение по ступени, а не по всей лавке: владелец разложил
    фанатское оружие по уровням, и мерить нож второго уровня секирой
    десятого нечем. Приз держит треть сверху над своей ступенью
    (`FAN_DAMAGE` в пересчёте), и цена у него призовая — дороже всего,
    что лежит в клубной лавке.
    """
    from bot.content.ladder import step_of
    from bot.game.equipment import SHOWCASE

    def average(item):
        return (item.damage_min + item.damage_max) / 2

    fan = [item for item in fan_items() if item.is_weapon]
    assert len(fan) == 4
    club_top = max(item.price for item in SHOWCASE if item.is_weapon)
    for item in fan:
        step = step_of(item.level_required).damage
        step *= 1.5 if item.two_handed else 1.0
        assert average(item) > step, (
            f"{item.code}: {average(item)} против ступени {step}"
        )
        assert average(item) < step * 1.6, (
            f"{item.code}: {average(item)} — больше чем на половину выше ступени"
        )
        assert item.price > club_top, item.code

def test_the_fan_shelf_is_drawn_and_not_shared():
    """У каждой фанатской вещи своя картинка в общем бакете.

    Адрес у фанатской вещи считается от кода — кроме тех, что переехали,
    когда бакет стали разбирать по рейдам: они лежат в папке своей линии
    (`bosses/raid2_items/<линия>/items/`), и файла под старым адресом у
    них нет вовсе. Таким адрес написан строкой, и написан он сюда же:
    переехала вещь — видно, что переехала, а не потерялась.
    """
    from bot.game.art import RAID_ITEMS
    from bot.game.equipment import SHOWCASE

    seen = {item.picture for item in SHOWCASE}
    moved = {item.code for item in fan_items() if item.image}
    assert moved == {
        "fan_boss_gloves", "fan_warrior_gloves",
        "fan_assassin_gloves", "fan_rogue_gloves",
    }, moved
    for item in fan_items():
        if item.code in moved:
            assert item.picture.startswith(f"{RAID_ITEMS}/"), item.code
            assert item.picture.endswith(f"/items/{item.code}.png"), item.code
        else:
            assert not item.image, f"{item.code}: адрес картинки задан руками"
        assert item.picture.startswith(ART), item.code
        assert item.picture not in seen, f"{item.code} делит картинку с витриной"
        seen.add(item.picture)


# ---------- ювелир: кольца и ожерелья ----------
#
# У ювелира свой прилавок, как у «Северного Вала»: в витрину клуба он не
# входит, лестницу цен за собой не тянет и эталонного бойца не трогает —
# круг классов считается по клубной лавке. Потолки процентов и плоских
# прибавок на украшениях при этом клубные: именно они держат круг.


def jewels():
    from bot.game.equipment import JEWEL_ITEMS

    return JEWEL_ITEMS


def test_the_jeweller_is_a_counter_of_its_own():
    """Украшения лежат у ювелира и больше нигде."""
    from bot.game.equipment import JEWEL_SHELF, JEWEL_SLOTS, SHOWCASE

    assert len(jewels()) == 39, "пак приехал не целиком"
    shelf = {item.code for item in SHOWCASE}
    for item in jewels():
        assert item.shelf == JEWEL_SHELF, item.code
        assert item.code not in shelf, f"{item.code} попал на витрину клуба"
        assert item.slot in JEWEL_SLOTS, item.code
        assert item.price > 0 and not item.stars and not item.reward, item.code
        assert not item.retired, item.code


def test_the_jeweller_opens_exactly_two_shelves():
    """Полок ровно две — кольца и ожерелья, как их и просили.

    Клетки под кольца три, а полка одна: кольцо записано в правую и само
    раздаёт себе остальные две. Три полки «Кольца» рядом были бы ошибкой
    раскладки, а не выбором.
    """
    from bot.game.equipment import JEWEL_SHELF, Slot, shop_sections

    full = [(slot, items) for slot, items in shop_sections(JEWEL_SHELF) if items]
    assert [slot for slot, _ in full] == [Slot.NECKLACE, Slot.RING_RIGHT]
    assert [len(items) for _, items in full] == [16, 23]
    assert [slot.section for slot, _ in full] == ["ожерелья", "кольца"]


def test_the_jeweller_keeps_to_the_club_ceilings():
    """Потолки на украшениях клубные: по ним и держится круг классов.

    Полосу процентов пак прошёл как есть: кольцо несёт одну долю, кулон
    девятого уровня — до 80%, ровно столько же, сколько сет того же
    уровня. Выносливости на украшениях нет, как и на всех прочих вещах.
    """
    for item in jewels():
        shares = (item.accuracy, item.dodge, item.crit, item.anticrit, item.counter)
        cap = gear_share_cap(item.level_required)
        assert sum(shares) <= cap + 1e-9, (
            f"{item.title}: всего {sum(shares):.0%} > {cap:.0%}"
        )
        for stat in ("strength", "agility", "intuition"):
            assert getattr(item, stat) <= flat_cap(item.level_required), item.title
        assert item.bonus.endurance == 0, item.title


def test_jewels_hold_a_blow_with_the_whole_body():
    """Броня украшений прикрывает все зоны сразу, как у щита.

    Так решил владелец, и это делает кольцо с бронёй вещью заметной: три
    клетки складывают её втрое и на каждую зону. Удар она всё равно гасит
    не больше чем на свою долю (`MAX_ARMOR_SHARE`), поэтому бой от трёх
    колец не останавливается.
    """
    from bot.game.classes import ALL_ZONES
    from bot.game.equipment import JEWEL_SLOTS, Slot

    armoured = [item for item in jewels() if item.armor_max]
    assert len(armoured) == 5, "броня на старших кулонах и кольце защиты"
    assert {item.slot for item in armoured} == {Slot.NECKLACE, Slot.RING_RIGHT}
    for item in armoured:
        assert item.zones == ALL_ZONES, item.code
        assert item.level_required == 9, item.code
    # И это правило слота, а не вещи: броня на любом украшении пойдёт
    # всем зонам, и наоборот — ни одно из них не прикрывает одну зону
    from bot.game.equipment import SLOT_ZONES

    for slot in JEWEL_SLOTS:
        assert SLOT_ZONES[slot] == ALL_ZONES, slot.value


def test_the_jeweller_dresses_every_class():
    """На каждой ступени есть украшение под каждый класс.

    Иначе полка превращается в полку одного класса: кольца носят сразу по
    три, и класс, которому брать нечего, отстаёт втройне.
    """
    from bot.game.classes import FIGHTER_CLASSES
    from bot.game.equipment import Slot

    for slot in (Slot.NECKLACE, Slot.RING_RIGHT):
        shelf = [item for item in jewels() if item.slot is slot]
        tiers: dict[int, set[str]] = {}
        for item in shelf:
            tiers.setdefault(item.level_required, set()).update(item.for_classes)
        for level, covered in sorted(tiers.items()):
            assert covered == set(FIGHTER_CLASSES), (
                f"{slot.value}, {level} уровень: обошли {set(FIGHTER_CLASSES) - covered}"
            )


def test_the_jewels_are_drawn_and_not_shared():
    """У каждого украшения своя картинка в общем бакете.

    Адрес у них задан строкой, и это не оплошность: кольцо линии лежит
    под именем украшения (`ring.png`), а клеток под кольцо три — по коду
    клетки файла в бакете нет вовсе.
    """
    from bot.game.art import SETS
    from bot.game.equipment import SHOWCASE

    seen = {item.picture for item in SHOWCASE}
    for item in jewels():
        assert item.picture.startswith(f"{SETS}/"), item.code
        assert item.picture not in seen, f"{item.code} делит картинку"
        seen.add(item.picture)


def test_the_jewelled_kit_fills_all_four_cells():
    """Комплект с украшениями надевает ожерелье и три кольца, а не одно.

    Кольцо в нём одно и то же во все три клетки: кольца не уникальны, и
    лучшее своё боец купит трижды. Клубный гардероб при этом остаётся —
    украшения его не вытесняют.
    """
    from bot.game.classes import FIGHTER_CLASSES
    from bot.game.equipment import RING_SLOTS, Slot
    from bot.game.reference import best_kit, jewel_kit

    for fclass in FIGHTER_CLASSES.values():
        bare, dressed = best_kit(fclass, 9), jewel_kit(fclass, 9)
        rings = [dressed[slot] for slot in RING_SLOTS]
        assert len(set(rings)) == 1, fclass.code
        assert rings[0].is_ring and rings[0].level_required == 9, fclass.code
        necklace = dressed[Slot.NECKLACE]
        assert necklace.slot is Slot.NECKLACE and necklace.level_required == 9
        for code in (necklace.code, rings[0].code):
            assert code not in {item.code for item in bare.values()}
        # Клубное на месте: украшения добавились, а не заменили
        for slot, item in bare.items():
            assert dressed[slot] == item, slot.value

    # Фанатский комплект носит свои украшения и тоже в три кольца: на
    # одной клетке он считал бы треть прибавки, и каждый расчёт на нём
    # врал бы в пользу того, кто кольца не надел
    from bot.game.reference import fan_kit

    for fclass in FIGHTER_CLASSES.values():
        kit = fan_kit(fclass, 10)
        rings = {kit[slot].code for slot in RING_SLOTS}
        assert len(rings) == 1 and rings.pop().startswith("fan_"), fclass.code
        assert kit[Slot.NECKLACE].code.startswith("fan_"), fclass.code


def test_a_set_weapon_matches_the_family_of_its_class():
    """Оружие комплекта — из того семейства, что рекомендовано классу.

    Боец, одетый в свой набор, не должен оказываться с оружием чужого
    вида: иначе очки владения приходится вкладывать не туда, куда ведёт
    класс, и комплект спорит сам с собой. Прежде так и было — у
    трикстера булава, у танка кастет.

    Исключение одно, и оно сознательное: меч героя остался мечом в
    воинском наборе. Он показывает, что чужое направление не запрещено,
    а стоит очков.
    """
    from bot.game.mastery import advice_for

    for item in CATALOGUE.values():
        if not item.code.startswith("set_") or not item.is_weapon:
            continue
        if item.code == "set_hero_weapon":
            continue
        for code in item.for_classes:
            advised, _ = advice_for(code)
            assert item.family in [one.value for one in advised], item.code


def test_the_hero_weapon_is_the_two_handed_example_of_its_class():
    """Оружие героя — секира: двуручное рубящее, как и положено воину.

    Он переехал дважды. Сперва был длинным мечом и стал двуручным —
    ранним примером этого навыка; потом виды разъехались по типу удара,
    рубящее досталось воину, и меч в воинском наборе стал секирой.
    Двуручный хват при этом остался: секира двуручна всегда.
    """
    from bot.game.mastery import WeaponFamily

    hero = CATALOGUE["set_hero_weapon"]

    assert hero.title == "Секира героя"
    assert hero.two_handed
    assert hero.family == WeaponFamily.CHOPPING.value
    # И это не единственное двуручное в игре: у каждого вида, где
    # тяжёлое бывает, оно есть
    heavy = {
        item.family for item in CATALOGUE.values() if item.is_weapon and item.two_handed
    }
    assert heavy == {one.value for one in WeaponFamily if one.heavy_allowed}


def test_every_family_has_its_own_weapon_on_every_step():
    """Свой вид есть на каждом уровне с первого по девятый — в лавке или в наборе.

    Очки владения кладут в один вид, и покупать чужой вид бойцу значит
    выбросить их. Поэтому лестница у каждого вида должна быть сплошной.
    Считается она по лавке и наборам вместе: владелец разложил лавку на
    уровни 1, 2, 4, 6, 8 и 10, а наборы встали на 3, 5, 7 и 9 — и
    вместе они закрывают каждую ступень.

    Выше девятого начинается призовая зона: там фанатская полка,
    наградное и кибернетика, и покупать там нечего. Её сплошной никто не
    обещал.

    Дыры, про которые знают, перечислены списком вместе с причиной.
    Проверка следит и за ними: закроют дыру — потребует убрать строку,
    чтобы забытых исключений не осталось.
    """
    from bot.game.mastery import WeaponFamily

    # Дыр не осталось ни одной: восьмую ступень закрыли Игла (ушла с
    # наградной полки на прилавок), Абордажная сабля и Бейсбольная бита
    # (уехала с фанатской полки). Список пуст не навсегда — он нужен
    # ровно для того, чтобы следующая дыра стояла в нём с причиной, а
    # не молчала
    KNOWN_GAPS: dict[tuple[str, int], str] = {}

    live = [
        item
        for item in SHOWCASE
        if item.is_weapon and not item.two_handed
    ]
    assert live
    for family in WeaponFamily:
        mine = [item for item in live if item.family == family.value]
        assert mine, f"{family.title}: в лавке нет ни одной вещи этого вида"
        for level in range(1, 10):
            gap = KNOWN_GAPS.get((family.value, level))
            step = [item for item in mine if item.level_required == level]
            if gap:
                assert not step, (
                    f"{family.title}, {level} ступень: дыра закрыта "
                    f"({gap}) — убери её из KNOWN_GAPS"
                )
                continue
            assert step, f"{family.title}: на {level} ступени нет вещи этого вида"


def test_a_weapon_asks_the_stat_of_the_class_whose_kind_it_is():
    """Оружие спрашивает характеристику своего класса, а не чужую.

    Вид урона и есть класс: колющее — трикстера, рубящее — воина,
    дробящее — танка, режущее — ассасина. Главная характеристика у
    классов своя, и растят они именно её — значит, её и должно
    спрашивать оружие их вида. Иначе выходит вещь, которую её же класс
    надеть не может.

    Так и было дважды подряд. Клубные ножи просили интуицию, хотя
    трикстер растит проворство. А дубины просили силу, которую танк не
    растит вовсе (она у него третья в порядке), — и собственная бита
    четвёртой ступени была ему не по росту: четырнадцать силы при его
    девяти. У наборных дубин требование с самого начала стояло
    правильное, выносливостью, и расхождение это было видно только
    глазами, по двум таблицам сразу.

    Правило про главное требование, а не про все: герой девятой
    ступени просит силу 19 и выносливость 27, и тяжёлую секиру правда
    держат и тем, и другим.

    **Набор героя — единственное изъятие, и оно владельцево.** Правкой
    30 ноября он поднял герою выносливость с 15 до 27 — до требования
    девятой ступени, — а силу оставил на 19. Вышло рубящее оружие, у
    которого главное требование выносливое, и это осознанно: набор
    героя — самый тяжёлый в игре, секиру с топором в нём держат корпусом.
    Изъятие названо кодами, а не видом: заедет на выносливость ещё одно
    рубящее — правило упадёт, и так и надо.
    """
    from bot.game.classes import FIGHTER_CLASSES
    from bot.game.mastery import WeaponFamily
    from bot.game.reference import developed_stats

    # Чей вид и какой характеристикой живёт этот класс
    OWN = {
        WeaponFamily.PIERCING.value: ("rogue", "agility"),
        WeaponFamily.CHOPPING.value: ("warrior", "strength"),
        WeaponFamily.CRUSHING.value: ("tank", "endurance"),
        WeaponFamily.SLASHING.value: ("assassin", "intuition"),
    }
    fields = ("strength", "agility", "intuition", "endurance")
    # Набор героя: выносливость главнее силы по воле владельца
    BY_BODY = {"set_hero_weapon", "set_hero_pair"}

    checked = 0
    for item in CATALOGUE.values():
        if not item.is_weapon or item.retired or not item.family:
            continue
        # Награды, звёзды, полки рейдов и форма числа берут не со стола:
        # их назначает владелец, и требования у них свои
        if item.shelf or item.reward or item.stars or item.duty:
            continue
        need = {name: getattr(item.requires, name) for name in fields}
        need = {name: value for name, value in need.items() if value}
        if not need:
            continue
        checked += 1
        code, stat = OWN[item.family]
        top = max(need, key=lambda name: need[name])
        if item.code in BY_BODY:
            # Герой держит своё корпусом: выносливость на требовании
            # ступени, сила — второй строкой, но она есть
            assert top == "endurance", f"{item.title}: {top} вместо выносливости"
            assert need.get(stat), f"{item.title}: силу у героя не спрашивают вовсе"
            continue
        assert top == stat, (
            f"{item.title}: {item.family} — вид {FIGHTER_CLASSES[code].title}, "
            f"а спрашивает {top}"
        )

    assert checked >= 50, f"оружия с требованием нашлось {checked}"

    # И это не бумажное правило: сильнее всего оно про танка, которому
    # выносливость идёт сама по очку за уровень
    tank = developed_stats(FIGHTER_CLASSES["tank"], 4)
    bat = CATALOGUE["bat"]
    assert tank.endurance >= bat.requires.endurance, "танк не надел свою биту"
    assert tank.strength < 14, "сила у танка всё-таки растёт — правило пересмотреть"


def test_a_crushing_weapon_leads_with_its_anticrit():
    """У дробящего антикрит — главная доля, и не ниже половины ступени.

    Антикрит на дробящем — не вторая доля, а первая. Дробящее — вид
    танка, а танк в круге держит ассасина именно антикритом: нет
    антикрита — нет третьей ноги круга, и выбор между классами
    перестаёт быть выбором.

    Правило пришлось записать, когда владелец переложил лестницу:
    «Бита с гвоздями» переехала с девятой ступени на шестую вместе с
    долями трикстера (уворот на потолке), эталонный танк взял её как
    своё дробящее — и проиграл ассасину шесть боёв из десяти. Глазами
    такое не ловится: доля стоит в полосе, лестница сходится, а круг
    сломан.

    **Проверяем главенство, а не потолок.** Прежде правило требовало
    ровно потолка ступени, и с правками 30 ноября это стало неправдой:
    «Армейский молот» седьмой ступени несёт антикрит 30% при потолке 50%
    — владелец отдал верх полосы «Армейской бите» того же набора. Круг
    держится не от того, что антикрит упёрся в потолок, а от того, что
    на дробящем он крупнее остальных долей и дотягивает до низа полосы.

    **«Деревянная бита» — изъятие, и оно владельцево.** Правкой 30
    ноября он снял с неё антикрит вовсе (10% → 0) и отдал ей крит.
    Вторая ступень, первая вещь после кастета, — цена ошибки там
    невелика; изъятие названо кодом, и заедет на крит ещё одно дробящее
    — правило упадёт.
    """
    from bot.content.ladder import share_floor

    # Единственное дробящее без антикрита: так решил владелец
    NO_ANTICRIT = {"pipe"}
    OTHERS = ("accuracy", "dodge", "crit", "counter")

    checked = 0
    for item in CATALOGUE.values():
        if not item.is_weapon or item.retired or item.family != "crushing":
            continue
        # Фанатская полка, кибернетика, награды и то, чем город одевает
        # своих, числа берут не из стола: их назначает владелец
        if item.shelf or item.reward or item.stars:
            continue
        where = f"{item.title} (ур. {item.level_required})"
        if item.code in NO_ANTICRIT:
            assert not item.anticrit, f"{where}: антикрит вернулся — снять изъятие"
            continue
        checked += 1
        floor = share_floor(item.level_required)
        assert item.anticrit >= floor - 1e-9, (
            f"{where}: антикрит {item.anticrit:.0%} ниже низа полосы {floor:.0%}"
        )
        for field in OTHERS:
            assert getattr(item, field) <= item.anticrit + 1e-9, (
                f"{where}: {field} {getattr(item, field):.0%} выше антикрита "
                f"{item.anticrit:.0%} — дробящее перестало быть танковым"
            )
    assert checked >= 12, f"дробящего по столу нашлось {checked}"


def test_the_requirement_of_a_step_is_reachable_by_a_focused_fighter():
    """Требование ступени берётся вложившимся бойцом — пусть и не эталоном.

    Правкой 30 ноября владелец поднял требования всей лестницы: 6, 10,
    12, 15, 18, 20, 22, 25, 27, 30. Растут они быстрее бойца —
    эталонная сборка (`developed_stats`) добавляет в профильную
    характеристику по два очка за уровень и со второй ступени до
    требования своего оружия не дотягивается: на десятой ступени воину,
    трикстеру и ассасину не хватает четырёх-пяти очков. Танка это не
    касается — выносливость идёт сама по очку за уровень.

    Значит ли это, что верхнее оружие надеть некому? Нет: эталон — боец
    осмысленный, а не крайний, он делит очки между своим статом, силой и
    выносливостью. Боец, вложившийся в одно, приходит на десятом уровне
    к 44–45, и требование 30 — это три пятых его пути. Эта граница и
    проверяется: за ней вещь стала бы мёртвым грузом, как кибернетика с
    требованием выносливости двенадцатой ступени на восьмой.

    Правило держит ровно то, что отличает «требует специализации» от
    «не надеть никому», — и падает, если лестница требований уйдёт выше
    предела прокачки.
    """
    from bot.content.ladder import STEPS
    from bot.game.classes import FIGHTER_CLASSES, Stat
    from bot.game.mastery import WeaponFamily
    from bot.game.reference import developed_stats, focused_stat

    # Чей вид и какой характеристикой живёт этот класс
    OWN = {
        WeaponFamily.PIERCING.value: ("rogue", Stat.AGILITY),
        WeaponFamily.CHOPPING.value: ("warrior", Stat.STRENGTH),
        WeaponFamily.CRUSHING.value: ("tank", Stat.ENDURANCE),
        WeaponFamily.SLASHING.value: ("assassin", Stat.INTUITION),
    }

    for level, step in STEPS.items():
        for code, stat in OWN.values():
            fclass = FIGHTER_CLASSES[code]
            limit = focused_stat(fclass, level, stat)
            assert limit >= step.requires, (
                f"ступень {level}: {code} не доберёт {stat.value} до "
                f"{step.requires} даже вложив всё ({limit})"
            )
        # Танк доходит до своего и эталоном: выносливость ему идёт сама
        tank = developed_stats(FIGHTER_CLASSES["tank"], level)
        assert tank.get(Stat.ENDURANCE) >= step.requires, (
            f"ступень {level}: эталонный танк не надел своё дробящее "
            f"({tank.get(Stat.ENDURANCE)} против {step.requires})"
        )


def test_the_catalogue_follows_the_ladder_of_steps():
    """Числа оружия сходятся со столом ступеней — одним столом на всю лавку.

    Это главная проверка перекладки: урон, прибавка, цена, требование и
    полоса долей у каждой вещи берутся не из головы, а из
    `bot/content/ladder.py`. Пока стол жил в комментариях, семьдесят
    вещей сверялись друг с другом, и каждый перенос уровня приходилось
    проверять глазами.

    Призы по столу не считаются: у фанатской полки своя треть сверху, у
    кибернетики и наградного числа назначает владелец. Стол отвечает за
    то, что продаётся в лавке и выдаётся в наборах.

    Требование — одно число на ступень, и берём у вещи главное из её
    требований: герой девятой просит силу 19 и выносливость 27, и 27 —
    это и есть требование ступени.
    """
    from bot.content.ladder import HEAVY_TIMES, share_cap, share_floor, step_of
    from bot.game.classes import ALL_STATS

    SHARES = ("accuracy", "dodge", "crit", "anticrit", "counter")
    checked = 0
    for item in CATALOGUE.values():
        if not item.is_weapon or item.retired:
            continue
        if item.shelf or item.reward or item.stars:
            continue
        checked += 1
        step = step_of(item.level_required)
        where = f"{item.title} (ур. {item.level_required})"

        want = step.damage * (HEAVY_TIMES if item.two_handed else 1.0)
        middle = (item.damage_min + item.damage_max) / 2
        assert abs(middle - want) <= 0.5, f"{where}: урон {middle} против {want}"

        gain = round(step.gain * (HEAVY_TIMES if item.two_handed else 1.0))
        for field in ("strength", "agility", "intuition"):
            value = getattr(item, field)
            if value:
                assert value == gain, f"{where}: прибавка {value} против {gain}"

        price = step.set_price if item.kit else step.club_price
        if price:
            assert item.price == price, f"{where}: цена {item.price} против {price}"

        top = max((getattr(item, field) for field in SHARES), default=0.0)
        if top:
            floor = share_floor(item.level_required)
            cap = share_cap(item.level_required)
            assert floor - 1e-9 <= top <= cap + 1e-9, (
                f"{where}: доля {top:.0%} вне полосы {floor:.0%}–{cap:.0%}"
            )

        needs = max(
            (item.requires.get(stat) or 0 for stat in ALL_STATS), default=0
        )
        if needs:
            assert needs == step.requires, (
                f"{where}: требование {needs} против {step.requires}"
            )

    assert checked >= 50, f"вещей по столу нашлось {checked}"
