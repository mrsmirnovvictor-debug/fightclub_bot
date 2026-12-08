"""Очки владения в карточке бойца: откуда берутся и как ложатся.

Запас обоих пулов считается от уровня, а не копится в базе, и этим
закрыт весь контракт про начисление: перескок уровней ничего не теряет,
повторный запрос ничего не создаёт, а начислить дважды попросту нечего.
Проверяется здесь именно это — плюс то, что пулы не смешиваются и что
вложенное переживает сохранение.
"""

import pytest

from bot.game.mastery import HoldType, WeaponFamily, points_at
from bot.mastery_service import MasteryError, invest, pool_of, spend
from bot.models import Player

SLASHING = WeaponFamily.SLASHING.value
CRUSHING = WeaponFamily.CRUSHING.value
PIERCING = WeaponFamily.PIERCING.value
SHIELD = HoldType.SHIELD.value
TWO_HANDED = HoldType.TWO_HANDED.value
OFFHAND = HoldType.OFFHAND.value


def a_fighter(level: int = 5, class_code: str = "warrior", **kwargs) -> Player:
    # Воин по умолчанию нарочно: ему не закрыт ни один навык боя, и
    # проверки про пулы не упираются в классовый запрет
    return Player(
        user_id=42,
        nickname="Тайлер",
        class_code=class_code,
        level=level,
        strength=12,
        agility=8,
        intuition=3,
        endurance=12,
        **kwargs,
    )


async def test_the_pools_come_from_the_level_and_not_from_the_base(db):
    """У нового бойца очки есть сразу, и ровно по уровню.

    Начислять их нечем и незачем: запас — это уровень минус вложенное.
    Поэтому и у заведённого до этой системы бойца они появляются сами.
    """
    one = a_fighter(level=7)
    await db.save_player(one)

    saved = await db.get_player(42)
    assert saved.mastery_free == points_at(7) == 7
    assert saved.holds_free == 7
    assert saved.mastery == {} and saved.holds == {}


async def test_a_level_jump_grants_both_pools_exactly_once(db):
    """Перескок через несколько уровней не теряет и не удваивает очки."""
    one = a_fighter(level=1)
    await db.save_player(one)
    await invest(db, one, SLASHING)
    assert one.mastery_free == 0

    # Крупная победа может поднять сразу несколько уровней
    one.level = 5
    await db.save_player(one)

    saved = await db.get_player(42)
    assert saved.mastery_in(SLASHING) == 1
    assert saved.mastery_free == 4, "четыре новых уровня — четыре очка"
    assert saved.holds_free == 5, "в хватах не вложено ничего"


async def test_a_point_goes_where_it_was_asked_and_stays_there(db):
    """Вложенное очко сохраняется и читается обратно тем же."""
    one = a_fighter(level=5)
    await db.save_player(one)

    assert await invest(db, one, SLASHING, 3) == 3
    assert await invest(db, one, SHIELD, 2) == 2

    saved = await db.get_player(42)
    assert saved.mastery == {SLASHING: 3}
    assert saved.holds == {SHIELD: 2}
    assert saved.mastery_free == 2 and saved.holds_free == 3


async def test_nobody_spends_more_than_the_level_gave(db):
    """Больше свободного остатка не вложить, и отказ говорит сколько осталось."""
    one = a_fighter(level=3)
    await db.save_player(one)
    await invest(db, one, SLASHING, 3)

    with pytest.raises(MasteryError) as oops:
        await invest(db, one, CRUSHING)
    assert "0" in str(oops.value)

    # И повторный запрос ничего не создаёт: остаток считается заново
    saved = await db.get_player(42)
    assert saved.mastery_free == 0
    assert saved.mastery == {SLASHING: 3}


async def test_the_two_pools_never_lend_each_other_a_point(db):
    """Очко вида не уходит в хват, даже если в хватах пусто.

    Пул выбирает сервер по коду направления: приезжай он с нажатием, его
    можно было бы подменить и перелить очко из пула в пул.
    """
    one = a_fighter(level=2)
    await db.save_player(one)
    await invest(db, one, TWO_HANDED, 2)

    assert one.holds_free == 0
    assert one.mastery_free == 2, "вид не тронут"
    assert pool_of(TWO_HANDED) == "hold"
    assert pool_of(SLASHING) == "family"
    assert pool_of("нет такого") == ""


async def test_a_nonsense_request_changes_nothing(db):
    """Чужой код и нулевое вложение — отказ, а не тихая запись."""
    one = a_fighter(level=5)
    await db.save_player(one)

    for code, amount in ((SLASHING, 0), (SLASHING, -2), ("лазерный меч", 1)):
        with pytest.raises(MasteryError):
            await invest(db, one, code, amount)

    saved = await db.get_player(42)
    assert saved.mastery == {} and saved.mastery_free == 5


async def test_a_broken_line_in_the_base_does_not_break_the_card(db):
    """Строка владения из чужой версии не роняет карточку.

    Разбор отбрасывает коды, которых нет, и мусор: иначе одна кривая
    запись закрывала бы бойцу вход в игру.
    """
    one = a_fighter(level=5)
    await db.save_player(one)
    await db.conn.execute(
        "UPDATE players SET mastery = ?, holds = ? WHERE user_id = 42",
        ("slashing:3,лом:9,slashing,crushing:-1", "shield:x,two_handed:2"),
    )
    await db.conn.commit()

    saved = await db.get_player(42)
    assert saved.mastery == {SLASHING: 3}
    assert saved.holds == {TWO_HANDED: 2}

    # Коды прежней версии — такой же мусор, как «лом»: виды переехали
    # на тип урона, и строка «swords:7» теперь ничья
    await db.conn.execute(
        "UPDATE players SET mastery = ? WHERE user_id = 42",
        ("swords:7,hammers_axes:3",),
    )
    await db.conn.commit()
    assert (await db.get_player(42)).mastery == {}


# ---------- закрытый классу навык боя ----------


async def test_a_closed_skill_takes_no_point_from_its_class(db):
    """В закрытый классу навык боя очко не ложится ни по одному, ни пачкой.

    Трикстеру двуручное, танку второе оружие, ассасину щит — и считает
    это сервер, а не страница: нажатие приходит из браузера, и
    закрытую кнопку подменили бы первой.
    """
    shut = {"rogue": TWO_HANDED, "tank": OFFHAND, "assassin": SHIELD}
    for code, hold in shut.items():
        one = a_fighter(level=5, class_code=code)
        await db.save_player(one)

        with pytest.raises(MasteryError) as oops:
            await invest(db, one, hold)
        assert "закрыто" in str(oops.value), code

        with pytest.raises(MasteryError) as batch:
            await spend(db, one, {PIERCING: 1, hold: 2})
        assert "закрыто" in str(batch.value), code

        saved = await db.get_player(42)
        assert saved.holds == {}, code
        # Заявка не прошла целиком: вид оружия тоже не записался, —
        # иначе боец не понял бы, что именно легло
        assert saved.mastery == {}, code
        assert saved.holds_free == 5, "очки остались свободными"


async def test_the_refusal_names_the_class_and_the_skill(db):
    """Отказ говорит, кто и чем не владеет, и что очки не пропали.

    «Нельзя» без имени класса читается как поломка экрана, а не как
    правило; про очки сказать надо потому, что пул у навыков боя общий
    и закрытое направление из него ничего не съедает.
    """
    one = a_fighter(level=4, class_code="tank")
    await db.save_player(one)

    with pytest.raises(MasteryError) as oops:
        await invest(db, one, OFFHAND, 2)
    said = str(oops.value)

    assert "Танк" in said
    assert "Второе оружие" in said
    assert "свободны" in said
    # А открытые классу навыки боя кладутся как обычно
    assert await invest(db, one, SHIELD, 2) == 2
    assert (await db.get_player(42)).holds == {SHIELD: 2}


async def test_the_warrior_is_closed_nothing(db):
    """Воину открыты все три навыка боя: закрытого у него нет вовсе."""
    one = a_fighter(level=9, class_code="warrior")
    await db.save_player(one)

    assert await spend(db, one, {OFFHAND: 3, TWO_HANDED: 3, SHIELD: 3}) == {
        OFFHAND: 3, TWO_HANDED: 3, SHIELD: 3
    }
    saved = await db.get_player(42)
    assert saved.holds == {OFFHAND: 3, TWO_HANDED: 3, SHIELD: 3}
    assert saved.holds_free == 0
