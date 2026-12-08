"""Владение оружием: лестница очков, пороги вещей и рекомендации классов.

Проверяется то, на чём держится вся система: что очков у бойца ровно
столько, сколько уровней, что порог вещи равен её уровню — и, значит,
специалист носит оружие своего уровня, а распылившийся платит за широту
верхними ступенями, — что рекомендация вида ничего не запрещает и что
классовый запрет ровно один: по одному закрытому навыку боя у трёх
классов из четырёх.
"""

from bot.game.classes import FIGHTER_CLASSES
from bot.game.mastery import (
    ALL_FAMILIES,
    ALL_HOLDS,
    CLOSED_HOLDS,
    HoldType,
    START_POINTS,
    WeaponFamily,
    advice_for,
    closed_hold,
    closed_phrase,
    enough,
    hold_closed,
    free_points,
    may_spend,
    points_at,
    required_for,
    spent,
)


def test_the_pool_grows_by_one_point_a_level():
    """Очков в пуле ровно столько, сколько уровней у бойца.

    На этом держится порог вещей: специалист носит оружие своего уровня
    потому, что вложить ему есть ровно столько, сколько оно требует.
    """
    assert START_POINTS == 1
    assert [points_at(level) for level in (1, 2, 7, 10)] == [1, 2, 7, 10]
    # Ниже первого уровня бойцов не бывает, и пустого пула тоже
    assert points_at(0) == 1


def test_the_first_level_already_has_a_point_in_each_pool():
    """Новичок начинает с очком вида и очком хвата.

    Без него стартовый персонаж не мог бы взять даже дубинку первого
    уровня — она требует владения в единицу, — и развивать владение
    было бы нечем до второго уровня.
    """
    assert points_at(1) == 1
    assert free_points(1, {}) == 1
    assert free_points(1, {WeaponFamily.CRUSHING.value: 1}) == 0


def test_a_weapon_asks_for_mastery_equal_to_its_level():
    """Порог равен уровню вещи — и ничему другому.

    Меч седьмого уровня требует семи очков в мечах. Игрок видит уровень
    на прилавке и сразу знает, сколько в него вложить.
    """
    assert [required_for(level) for level in (1, 3, 7, 10)] == [1, 3, 7, 10]
    assert enough(7, 7) and not enough(6, 7)
    # Чужое владение не помогает: считают вложенное в нужное направление
    assert not enough(0, 1)
    assert enough(10, 7), "сверх порога — тоже можно"


def test_a_specialist_wears_his_level_and_a_scatterer_does_not():
    """Вся цена распыления: два направления — оружие пониже.

    Седьмой уровень даёт семь очков. Вложил все в мечи — носит меч
    седьмого. Разложил поровну — носит по четвёртому, зато обе ветки.
    """
    whole = {WeaponFamily.SLASHING.value: 7}
    split = {WeaponFamily.SLASHING.value: 4, WeaponFamily.CRUSHING.value: 3}

    assert spent(whole) == spent(split) == points_at(7)
    assert enough(whole[WeaponFamily.SLASHING.value], 7)
    assert not enough(split[WeaponFamily.SLASHING.value], 7)
    assert enough(split[WeaponFamily.SLASHING.value], 4)
    assert enough(split[WeaponFamily.CRUSHING.value], 3)


def test_nobody_spends_more_than_he_has():
    """Больше свободного остатка не вложить, и очки не берутся из воздуха."""
    points = {WeaponFamily.CRUSHING.value: 3}

    assert free_points(5, points) == 2
    assert may_spend(5, points, 1) and may_spend(5, points, 2)
    assert not may_spend(5, points, 3)
    assert not may_spend(5, points, 0), "нулевое вложение — не вложение"
    assert not may_spend(5, points, -1)
    # Перебор в базе остатка не рождает: минус не бывает
    assert free_points(5, {WeaponFamily.CRUSHING.value: 9}) == 0


def test_the_two_pools_never_mix():
    """Вид и хват считаются порознь: очко из одного в другой не переносится.

    Пул общий сделал бы выбор ложным: взял щит — остался без оружия
    своего уровня, и все ходили бы одинаково.
    """
    families = {WeaponFamily.SLASHING.value: 7}
    holds = {HoldType.SHIELD.value: 2}

    # Семь в мечах не мешают держать щит второго уровня и не помогают
    # держать щит седьмого
    assert free_points(7, families) == 0
    assert free_points(7, holds) == 5
    assert enough(holds[HoldType.SHIELD.value], 2)
    assert not enough(holds[HoldType.SHIELD.value], 7)


def test_every_class_is_advised_something_and_no_family_is_forbidden():
    """У каждого класса есть свой вид и свой хват, а виды не запрещены.

    Рекомендация вида — подсказка экрана. Любой класс вкладывает очки
    вида в любой вид: танк с мечами законен, просто непривычен. Запрет
    в игре один, и он про навыки боя, — он ниже, своей проверкой.
    """
    for code in FIGHTER_CLASSES:
        families, holds = advice_for(code)
        assert families, code
        assert holds, code

    # Каждый вид кому-то рекомендован, и каждый — ровно одному классу:
    # четыре вида на четыре класса, без любимчиков
    advised = [one.advised for one in ALL_FAMILIES]
    assert sorted(sum(advised, ())) == sorted(FIGHTER_CLASSES)
    # А хваты пересекаются: второе оружие и щит сподручны не одному
    assert all(one.advised for one in ALL_HOLDS)
    # Ни один вид оружия не закрыт никому: закрывают только навыки боя
    assert all(
        not hold_closed(code, one.value)
        for code in FIGHTER_CLASSES
        for one in ALL_FAMILIES
    )


def test_each_class_but_the_warrior_is_closed_one_fighting_skill():
    """Классовая особенность: один навык боя закрыт наглухо.

    Так просил владелец: трикстеру не качать двуручное, танку — два
    оружия в руках, ассасину — щит. Воин не закрыт ни в чём: он тот,
    кто берёт любое оружие, и этим отличается от остальных трёх так же,
    как они от него — своим запретом.

    По одному на класс и не больше: два закрытых навыка из трёх — это
    уже не особенность, а отрезанная половина выбора.
    """
    assert closed_hold("rogue") is HoldType.TWO_HANDED
    assert closed_hold("tank") is HoldType.OFFHAND
    assert closed_hold("assassin") is HoldType.SHIELD
    assert closed_hold("warrior") is None
    # Класса из будущей версии запрет не касается: нет записи — нет и
    # запрета, а не «закрыто всё на всякий случай»
    assert closed_hold("мутант") is None

    assert set(CLOSED_HOLDS) == set(FIGHTER_CLASSES) - {"warrior"}
    assert len(set(CLOSED_HOLDS.values())) == len(ALL_HOLDS) == 3
    assert HoldType.OFFHAND.closed_for == ("tank",)
    assert HoldType.TWO_HANDED.closed_for == ("rogue",)
    assert HoldType.SHIELD.closed_for == ("assassin",)


def test_the_ban_lands_on_its_class_and_on_nobody_else():
    """Закрыт навык классу, а не всем: у остальных он открыт.

    Вопрос один на всю игру, и спрашивают его строкой — из базы, с
    нажатия, из требований вещи. Чужой код не закрыт ничему: его просто
    нет среди навыков боя, и отказывать по нему не за что.
    """
    for hold in ALL_HOLDS:
        shut = hold.closed_for
        assert len(shut) == 1, hold
        assert hold_closed(shut[0], hold)
        assert hold_closed(shut[0], hold.value)
        others = set(FIGHTER_CLASSES) - set(shut)
        assert all(not hold_closed(code, hold) for code in others), hold

    assert not hold_closed("tank", "")
    assert not hold_closed("tank", "лазерный щит")
    assert not hold_closed("tank", WeaponFamily.CRUSHING.value)


def test_nobody_is_advised_what_is_closed_to_him():
    """Закрытого классу навыка в советах нет: совет и запрет не спорят.

    Иначе экран подсветил бы звездой то, на что сам же откажет, —
    и игрок пошёл бы вкладывать очки в подсвеченное.
    """
    for code in FIGHTER_CLASSES:
        shut = closed_hold(code)
        if shut is None:
            continue
        assert code not in shut.advised, code
        _, holds = advice_for(code)
        assert shut not in holds, code
        # А остальные два навыка классу доступны — иначе запрет
        # закрыл бы не одно направление, а выбор целиком
        assert len(set(ALL_HOLDS) - {shut}) == 2


def test_the_ban_is_worded_the_same_way_everywhere():
    """Фраза о запрете одна на все экраны: кнопка и отказ не спорят.

    Класс идёт именительным, навык — в кавычках: так фраза собирается
    для всех четырёх классов и трёх навыков без падежей, которых ни у
    кода, ни у названия нет.
    """
    said = closed_phrase("Танк", HoldType.OFFHAND)
    assert said == closed_phrase("Танк", HoldType.OFFHAND.value)
    assert said.startswith("Танк")
    assert "«Второе оружие»" in said
    assert "закрыто" in said
    assert "Щиты" in closed_phrase("Ассасин", HoldType.SHIELD)
    assert "Двуручное оружие" in closed_phrase("Трикстер", HoldType.TWO_HANDED)


def test_the_names_are_the_ones_the_task_asked_for():
    """Коды видов и хватов — те же, что в постановке и в базе.

    По ним считается всё остальное: разметка каталога, колонки базы и
    поля экрана. Код вида — это тип урона, а не перечень вещей: вещи
    переезжают между видами (топоры ушли воину, молоты остались танку),
    и код, который их перечисляет, такую правку не переживает.
    """
    assert [one.value for one in ALL_FAMILIES] == [
        "piercing", "chopping", "crushing", "slashing"
    ]
    assert [one.value for one in ALL_HOLDS] == ["offhand", "two_handed", "shield"]
    assert WeaponFamily.PIERCING.title == "Ножи и кастеты"
    assert HoldType.TWO_HANDED.title == "Двуручное оружие"


def test_each_family_is_a_damage_type_and_a_class():
    """Четыре вида — четыре типа урона, и у каждого свой класс.

    Это вся постановка одной проверкой: колющее трикстеру, рубящее
    воину, дробящее танку, режущее ассасину. Прежде воину советовали
    дубины, а танку топоры — теперь наоборот, и перепутать их заново
    эта проверка не даст.
    """
    assert {one.damage for one in ALL_FAMILIES} == {
        "колющий", "рубящий", "дробящий", "режущий"
    }
    assert WeaponFamily.PIERCING.damage == "колющий"
    assert WeaponFamily.PIERCING.advised == ("rogue",)
    assert WeaponFamily.CHOPPING.damage == "рубящий"
    assert WeaponFamily.CHOPPING.advised == ("warrior",)
    assert WeaponFamily.CRUSHING.damage == "дробящий"
    assert WeaponFamily.CRUSHING.advised == ("tank",)
    assert WeaponFamily.SLASHING.damage == "режущий"
    assert WeaponFamily.SLASHING.advised == ("assassin",)


def test_the_piercing_family_has_no_heavy_weapons():
    """У колющих тяжёлого не бывает: двуручного ножа в клубе нет.

    Отдача колющего — парный хват, и платят за него очками навыка
    «Второе оружие». Поэтому трикстеру и двуручное не советуют: советом
    было бы направление, в котором ему нечего взять.
    """
    assert not WeaponFamily.PIERCING.heavy_allowed
    assert all(
        one.heavy_allowed for one in ALL_FAMILIES if one is not WeaponFamily.PIERCING
    )
    assert "rogue" not in HoldType.TWO_HANDED.advised
    # А парный хват ему советуют первым: это и есть его вторая рука
    assert "rogue" in HoldType.OFFHAND.advised
