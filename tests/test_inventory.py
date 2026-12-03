"""Инвентарь: покупка, надевание, износ в боях и починка."""

import random

import pytest
from aiohttp.test_utils import TestClient, TestServer

from bot.config import Config
from bot.game.classes import Stats, get_class
from bot.game.locations import Service
from bot.game.mastery import HoldType, WeaponFamily
from bot.game.modes import FightMode
from bot.game.equipment import (
    ALL_SLOTS,
    CATALOGUE,
    MAX_WEAR,
    Equipment,
    OwnedItem,
    Slot,
    apply_fight_wear,
    can_equip,
    describe_requirements,
    repair,
    shop_sections,
)
from bot.inventory_service import InventoryError, buy, equip, repair_item, unequip
from bot.inventory_service import wear_after_fight
from bot.models import Player
from bot.webapp.card import build_card, build_shop
from bot.webapp.server import create_app
from tests.test_webapp import TOKEN, make_init_data

ARMED = FightMode.ARMED
PIERCING = WeaponFamily.PIERCING.value
CRUSHING = WeaponFamily.CRUSHING.value
SLASHING = WeaponFamily.SLASHING.value
OFFHAND = HoldType.OFFHAND.value
KNUCKLES = CATALOGUE["knuckles"]
# Кеды и бинты пак сетов сменил на «Кеды плута» и байкерские перчатки:
# покупать здесь нужно то, что сейчас лежит на прилавке
BOOTS = CATALOGUE["set_plut_boots"]
GLOVES = CATALOGUE["set_biker_gloves"]


class Dice:
    """Кости с заранее известным исходом: сколько значений задали, столько и выпадет."""

    def __init__(self, *values: float) -> None:
        self.values = list(values)

    def random(self) -> float:
        return self.values.pop(0) if self.values else 1.0


def make_player(user_id: int = 1, credits: int = 500, **kwargs) -> Player:
    fclass = get_class(kwargs.pop("class_code", "warrior"))
    stats = kwargs.pop("stats", Stats(strength=8, agility=8, intuition=8, endurance=8))
    return Player(
        user_id=user_id,
        nickname=kwargs.pop("nickname", "Тайлер"),
        class_code=fclass.code,
        strength=stats.strength,
        agility=stats.agility,
        intuition=stats.intuition,
        endurance=stats.endurance,
        level=kwargs.pop("level", 5),
        credits=credits,
        # Владение под оружие этих проверок. Они про другое — про
        # клетки, опору, износ и требования роста, — и без очков каждая
        # упиралась бы в отказ по владению, до которого дело не должно
        # доходить. Четыре очка в ножах и кастетах на пятом уровне
        # законны: очков в пуле столько, сколько уровней
        mastery=kwargs.pop("mastery", {PIERCING: 4}),
        holds=kwargs.pop("holds", {OFFHAND: 4}),
        **kwargs,
    )


# ---------- правила износа ----------


def test_new_item_is_pristine():
    owned = OwnedItem(item=BOOTS)
    assert owned.describe_wear() == f"0/{MAX_WEAR}"
    assert owned.repair_price == 0
    assert not owned.is_worn_out


def test_only_a_lost_fight_wears_the_gear():
    """Платит проигравший: победа и ничья вещей не трогают вовсе.

    Ничья — отдельный исход, а не поражение: раньше она шла по строке
    поражения, и двое равных уходили с ринга с потрёпанной экипировкой
    за бой, в котором никто никому не уступил.
    """
    rng = random.Random(7)

    def wears(won, times=2000):
        return sum(
            apply_fight_wear([OwnedItem(item=BOOTS)], won, rng)[0] != []
            for _ in range(times)
        )

    assert 0.45 < wears(False) / 2000 < 0.55, "поражение — половина боёв"
    assert wears(True) == 0, "победа сносила вещи"
    assert wears(None) == 0, "ничья сносила вещи"


def test_the_last_point_of_wear_turns_the_item_into_dust():
    owned = OwnedItem(item=BOOTS, wear=MAX_WEAR - 1)
    damaged, broken = apply_fight_wear([owned], won=False, rng=Dice(0.0))
    assert damaged == [owned] and broken == [owned]
    assert owned.wear == MAX_WEAR
    assert owned.is_worn_out


def test_repair_costs_a_credit_per_point():
    owned = OwnedItem(item=BOOTS, wear=19)
    assert owned.repair_price == 19
    result = repair(owned, 19, Dice(0.99))  # прочность уцелела
    assert (result.points, result.price) == (19, 19)
    assert owned.wear == 0
    assert owned.max_wear == MAX_WEAR
    assert not result.degraded


def test_each_repair_risks_a_point_of_durability():
    owned = OwnedItem(item=BOOTS, wear=19)
    result = repair(owned, 19, Dice(0.0))
    assert result.degraded
    assert owned.max_wear == MAX_WEAR - 1


def test_repairing_bit_by_bit_kills_the_item_faster():
    """Пять походов к мастеру — пять бросков на прочность, один поход — один."""
    at_once = OwnedItem(item=BOOTS, wear=5)
    repair(at_once, 5, Dice(0.0))
    piecemeal = OwnedItem(item=BOOTS, wear=5)
    for _ in range(5):
        repair(piecemeal, 1, Dice(0.0))

    assert at_once.max_wear == MAX_WEAR - 1
    assert piecemeal.max_wear == MAX_WEAR - 5
    assert at_once.wear == piecemeal.wear == 0


def test_item_crumbles_when_durability_runs_out():
    owned = OwnedItem(item=BOOTS, wear=1, max_wear=1)
    result = repair(owned, 1, Dice(0.0))
    assert result.destroyed
    assert owned.max_wear == 0


# ---------- требования ----------


def test_requirements_are_counted_by_own_stats():
    """Сила и уровень спрашиваются порознь, и оба обязательны.

    Кастет — первая ступень лестницы: уровня он не спрашивает совсем,
    зато шесть проворства спрашивает сразу — колющее это вид трикстера,
    и живёт оно его характеристикой. Бита стоит на четвёртой: силы на
    неё хватит задолго до того, как город её продаст. Берём обе, чтобы
    в проверке было видно и то требование, что упирается в статы, и то,
    что упирается в уровень.
    """
    weak = Stats(strength=5, agility=5, intuition=5, endurance=5)
    strong = Stats(strength=5, agility=6, intuition=5, endurance=5)
    assert not can_equip(KNUCKLES, level=5, stats=weak)  # не хватает проворства
    assert can_equip(KNUCKLES, level=1, stats=strong)
    assert describe_requirements(KNUCKLES) == "уровень 1, проворство 6"

    # Бита — дробящее, то есть вид танка, и спрашивает она его
    # характеристику: выносливость
    bat = CATALOGUE["bat"]
    hardy = Stats(strength=5, agility=5, intuition=5, endurance=15)
    assert not can_equip(bat, level=2, stats=hardy)  # не хватает уровня
    assert can_equip(bat, level=4, stats=hardy)
    assert describe_requirements(bat) == "уровень 4, выносливость 15"


# ---------- лавка и инвентарь ----------


async def test_buying_moves_credits_into_the_backpack(db):
    player = make_player(credits=100)
    await db.save_player(player)

    owned = await buy(db, player, "set_plut_boots")
    assert player.credits == 100 - BOOTS.price
    assert owned.id > 0

    saved = await db.get_player(player.user_id)
    assert [item.code for item in saved.backpack] == ["set_plut_boots"]
    assert saved.credits == 100 - BOOTS.price
    assert saved.equipment.bonus == Stats()  # лежит в рюкзаке, статов не даёт


async def test_the_shop_does_not_sell_what_it_took_off_the_counter(db):
    """Снятую вещь не купить даже по коду: кнопки на неё нет, а код — есть.

    Старая кнопка живёт в чужой переписке сколько угодно, и нажать её
    можно через год. Кредиты за это списываться не должны.
    """
    player = make_player(credits=500)
    await db.save_player(player)

    assert CATALOGUE["sneakers"].retired
    with pytest.raises(InventoryError, match="Такого товара в лавке нет"):
        await buy(db, player, "sneakers")
    assert player.credits == 500
    assert (await db.get_player(player.user_id)).gear == []


async def test_shop_refuses_when_credits_run_short(db):
    player = make_player(credits=10)
    await db.save_player(player)
    with pytest.raises(InventoryError, match="Не хватает кредитов"):
        await buy(db, player, "set_plut_boots")
    assert player.credits == 10
    assert (await db.get_player(player.user_id)).gear == []


async def test_gear_must_be_earned_before_it_is_worn(db):
    player = make_player(level=3, stats=Stats(strength=4, agility=4, intuition=4, endurance=4))
    await db.save_player(player)
    owned = await buy(db, player, "knuckles")  # купить можно, надеть — пока нет

    with pytest.raises(InventoryError, match="Пока не по плечу"):
        await equip(db, player, owned.id)
    assert (await db.get_player(player.user_id)).equipped == []


async def test_equipping_moves_the_item_from_the_backpack_into_the_slot(db):
    player = make_player()
    await db.save_player(player)
    owned = await buy(db, player, "knuckles")
    before = player.max_hp

    await equip(db, player, owned.id)

    saved = await db.get_player(player.user_id)
    assert saved.backpack == []
    assert saved.gear_in_slot(Slot.WEAPON).code == "knuckles"
    assert saved.stats.strength == player.base_stats.strength + KNUCKLES.strength
    assert saved.equipment.weapon_name == "кастетом"
    assert saved.max_hp >= before


async def test_the_slot_holds_one_thing_at_a_time(db):
    player = make_player()
    await db.save_player(player)
    first = await buy(db, player, "knuckles")
    second = await buy(db, player, "knuckles")

    await equip(db, player, first.id)
    await equip(db, player, second.id)

    saved = await db.get_player(player.user_id)
    assert saved.gear_in_slot(Slot.WEAPON).id == second.id
    assert [item.id for item in saved.backpack] == [first.id]


async def test_a_second_weapon_has_nowhere_to_go(db):
    """Рука одна: второй кастет вытесняет первый, а не встаёт рядом."""
    player = make_player()
    await db.save_player(player)
    weapon = await buy(db, player, "knuckles")
    offhand = await buy(db, player, "knuckles")

    await equip(db, player, weapon.id)
    await equip(db, player, offhand.id)

    saved = await db.get_player(player.user_id)
    assert saved.gear_in_slot(Slot.WEAPON).id == offhand.id
    assert [item.id for item in saved.backpack] == [weapon.id]

    boots = await buy(db, player, "set_plut_boots")
    with pytest.raises(InventoryError, match="в этот слот не надевается"):
        await equip(db, player, boots.id, Slot.HEAD)


async def test_taking_the_item_off_returns_it_to_the_backpack(db):
    player = make_player()
    await db.save_player(player)
    owned = await buy(db, player, "set_plut_boots")
    await equip(db, player, owned.id)

    await unequip(db, player, Slot.BOOTS)

    saved = await db.get_player(player.user_id)
    assert [item.id for item in saved.backpack] == [owned.id]
    assert saved.equipment.bonus == Stats()
    with pytest.raises(InventoryError, match="Слот и так пуст"):
        await unequip(db, player, Slot.BOOTS)


async def test_repair_charges_the_credits_and_saves_the_result(db):
    player = make_player(credits=100)
    await db.save_player(player)
    owned = await buy(db, player, "set_plut_boots")
    owned.wear = 7
    await db.save_gear(owned)
    paid = player.credits

    result = await repair_item(db, player, owned.id, rng=Dice(0.99))

    assert (result.points, result.price) == (7, 7)
    saved = await db.get_player(player.user_id)
    assert saved.credits == paid - 7
    assert saved.backpack[0].wear == 0


async def test_repair_needs_credits_and_something_to_repair(db):
    player = make_player(credits=100)
    await db.save_player(player)
    owned = await buy(db, player, "set_biker_gloves")
    player.credits = 3  # кредиты кончились после покупки
    await db.save_player(player)

    with pytest.raises(InventoryError, match="и так как новая"):
        await repair_item(db, player, owned.id)

    owned.wear = 10
    await db.save_gear(owned)
    with pytest.raises(InventoryError, match="Не хватает кредитов"):
        await repair_item(db, player, owned.id)
    # частичная починка на то, что есть, проходит
    result = await repair_item(db, player, owned.id, points=3, rng=Dice(0.99))
    assert (result.points, result.price) == (3, 3)
    assert player.credits == 0


# ---------- сдать вещь обратно в лавку ----------


async def test_a_worn_item_is_taken_back_at_the_same_price(db):
    """Лавка платит долю от прилавка, и износ на неё не влияет."""
    from bot.game.market import buyback
    from bot.inventory_service import hand_in

    player = make_player(credits=500, level=8)
    await db.save_player(player)
    whole = await buy(db, player, "bat")
    broken = await buy(db, player, "bat")
    broken.wear = broken.max_wear - 1  # 19 из 20 — почти труха
    await db.save_gear(broken)
    purse = player.credits
    paid_for = buyback(CATALOGUE["bat"])

    title, paid = await hand_in(db, player, broken.id)

    assert (title, paid) == ("Бита", paid_for)
    assert player.credits == purse + paid_for
    assert (await db.get_player(player.user_id)).credits == purse + paid_for
    # сдали именно разбитую, целая осталась
    assert [row.id for row in player.gear] == [whole.id]

    # и за целую дают ровно столько же
    _, again = await hand_in(db, player, whole.id)
    assert again == paid_for
    assert not player.gear


async def test_what_is_worn_is_not_taken_back(db):
    """Иначе вещь исчезала бы прямо со слота, утаскивая соседнюю."""
    from bot.inventory_service import hand_in

    player = make_player(
        credits=500, level=8, mastery={CRUSHING: 6},
        stats=Stats(strength=8, agility=8, intuition=8, endurance=20),
    )
    await db.save_player(player)
    owned = await buy(db, player, "bat")
    await equip(db, player, owned.id)

    with pytest.raises(InventoryError, match="надета"):
        await hand_in(db, player, owned.id)
    assert player.find_gear(owned.id) is not None


async def test_the_shop_takes_back_only_what_it_sells(db):
    """Награду и товар мага лавка не принимает: сравнить не с чем."""
    from bot.game.market import buyback
    from bot.inventory_service import hand_in

    player = make_player(credits=500)
    await db.save_player(player)
    relic = next(
        (item for item in CATALOGUE.values() if buyback(item) == 0), None
    )
    assert relic is not None, "в каталоге не осталось вещей вне прилавка"
    owned = await db.add_gear(player.user_id, relic.code)
    player.gear.append(owned)

    with pytest.raises(InventoryError, match="не принимает"):
        await hand_in(db, player, owned.id)


async def test_the_shelf_price_and_the_buyback_agree(db):
    """Пятнадцать процентов от прилавка, но не меньше кредита."""
    from bot.game.market import BUYBACK_SHARE, buyback

    for code in ("bat", "riot_shield", "moto_helmet"):
        item = CATALOGUE[code]
        assert buyback(item) == round(item.price * BUYBACK_SHARE)
        assert 0 < buyback(item) < item.price


async def test_handing_in_goes_through_the_app(client, db):
    from bot.game.market import buyback

    # Оружие сдают оружейнику: где купил, туда и принёс
    player = make_player(credits=500, level=8, location="weapon_shop")
    await db.save_player(player)
    owned = await buy(db, player, "bat")
    purse = player.credits

    response = await client.post(
        "/api/handin", json={"item_id": owned.id}, headers=headers(player.user_id)
    )

    assert response.status == 200
    body = await response.json()
    assert body["handin"] == {
        "title": "Бита",
        "paid": buyback(CATALOGUE["bat"]),
        "credits": purse + buyback(CATALOGUE["bat"]),
    }
    assert not (await db.get_player(player.user_id)).backpack
    assert body["card"]["record"]["credits"] == purse + buyback(CATALOGUE["bat"])


async def test_the_bag_says_what_the_shop_would_pay(db):
    """У каждой вещи в рюкзаке своя цена сдачи — её и показывает кнопка."""
    from bot.game.market import buyback

    player = make_player(credits=500, level=8)
    await db.save_player(player)
    owned = await buy(db, player, "bat")
    owned.wear = 19
    await db.save_gear(owned)

    card = build_card(player, TOKEN, viewer_id=player.user_id)
    row = card["inventory"][0]

    assert row["buyback"] == buyback(CATALOGUE["bat"]) == 22
    assert row["wear"] == 19  # износ на цену сдачи не влияет


async def test_a_finished_item_disappears_from_the_bag_for_good(db):
    player = make_player()
    await db.save_player(player)
    owned = await buy(db, player, "set_plut_boots")
    owned.wear, owned.max_wear = 1, 1
    await db.save_gear(owned)

    result = await repair_item(db, player, owned.id, rng=Dice(0.0))

    assert result.destroyed
    assert (await db.get_player(player.user_id)).gear == []


async def test_wear_after_the_fight_reaches_the_database(db):
    player = make_player()
    await db.save_player(player)
    owned = await buy(db, player, "set_plut_boots")
    await equip(db, player, owned.id)

    broken = await wear_after_fight(db, player, won=False, rng=Dice(0.0))

    assert broken == []
    assert (await db.get_player(player.user_id)).equipped[0].wear == 1


async def test_gear_worn_to_dust_leaves_both_the_slot_and_the_bag(db):
    player = make_player()
    await db.save_player(player)
    owned = await buy(db, player, "set_plut_boots")
    await equip(db, player, owned.id)
    owned.wear = MAX_WEAR - 1
    await db.save_gear(owned)

    broken = await wear_after_fight(db, player, won=False, rng=Dice(0.0))

    assert [item.code for item in broken] == ["set_plut_boots"]
    saved = await db.get_player(player.user_id)
    assert saved.gear == []
    assert saved.equipment.get(Slot.BOOTS) is None


async def test_deleting_a_fighter_takes_the_inventory_with_him(db):
    player = make_player()
    await db.save_player(player)
    await buy(db, player, "set_plut_boots")

    await db.delete_player(player.user_id)

    assert await db.list_gear(player.user_id) == []


# ---------- карточка ----------


def test_inventory_rows_carry_everything_the_screen_draws():
    # Очков владения у него тоже нет: эта строка требований — про
    # бойца, который не дотягивается до вещи ничем. Вещь для этого
    # нужна не с первой ступени: кастет уровня не спрашивает совсем, а
    # бита открывается на четвёртом — на ней и видно все три недостачи
    player = make_player(
        level=1, mastery={}, holds={},
        stats=Stats(strength=4, agility=4, intuition=4, endurance=4),
    )
    player.gear = [OwnedItem(item=CATALOGUE["bat"], id=11, wear=3)]

    card = build_card(player, TOKEN, viewer_id=player.user_id)
    row = card["inventory"][0]

    assert row["title"] == "Бита"
    assert row["slot_title"] == "Оружие"
    assert row["wear_text"] == f"3/{MAX_WEAR}"
    assert row["repair_price"] == 3
    assert row["can_equip"] is False
    gain = {line["title"]: line for line in row["bonuses"]}
    assert gain["Сила"]["value"] == CATALOGUE["bat"].strength
    # Прибавку бита даёт в силу — выносливости вещи не дают вовсе, — а
    # спрашивает выносливость: это характеристика танка, чей это вид
    # у оружия в свойствах стоит диапазон урона, а не прибавка со знаком плюс
    assert gain["Урон"]["text"] == CATALOGUE["bat"].describe_damage()
    # Уровень, сила и владение дубинами — три строки требований, и все
    # красные. Строк именно три: недостачу перечисляют порознь, иначе
    # по одному «нельзя» не понять, что докупать
    assert [need["code"] for need in row["requirements"]] == [
        "level",
        "endurance",
        "family",
    ]
    assert [need["ok"] for need in row["requirements"]] == [False, False, False]
    # Места у оружия решает хват: бита лёгкая, и её берут любой
    # рукой. Прежде карточка показывала обе руки у всякого оружия, и
    # кувалда уживалась со щитом
    assert [slot["slot"] for slot in row["slots"]] == ["weapon", "offhand"]


def test_strangers_do_not_see_the_backpack():
    player = make_player()
    player.gear = [OwnedItem(item=KNUCKLES, id=11)]
    assert build_card(player, TOKEN, viewer_id=999)["inventory"] == []
    assert build_card(player, TOKEN, viewer_id=player.user_id)["inventory"]


def test_worn_gear_shows_its_wear_in_the_slot():
    player = make_player()
    player.gear = [OwnedItem(item=BOOTS, id=11, wear=4, slot=Slot.BOOTS)]
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    boots = next(s for s in card["slots"]["right"] if s["slot"] == "boots")
    assert boots["item"]["wear"] == 4
    assert boots["item"]["image"] == BOOTS.picture


# ---------- ручки мини-аппа ----------


class FakeBot:
    async def get_file(self, file_id):  # pragma: no cover - аватар тут не трогаем
        raise AssertionError

    async def download_file(self, path):  # pragma: no cover
        raise AssertionError


@pytest.fixture
async def client(db):
    config = Config(bot_token=TOKEN, webapp_url="https://club.example")
    app = create_app(FakeBot(), db, config)
    async with TestClient(TestServer(app)) as client:
        yield client


@pytest.fixture
def bot_and_db(db):
    """Фейковый бот дуэльных тестов вместе со свежей базой."""
    from tests.test_duel_flow import FakeBot

    return FakeBot(), db


def headers(user_id: int) -> dict:
    return {"X-Telegram-Init-Data": make_init_data(user_id=user_id)}


async def test_mini_app_dresses_and_undresses_the_fighter(client, db):
    player = make_player(user_id=42)
    await db.save_player(player)
    owned = await buy(db, player, "set_plut_boots")

    response = await client.post(
        "/api/equip", json={"item_id": owned.id}, headers=headers(42)
    )
    assert response.status == 200
    card = await response.json()
    assert card["inventory"] == []
    boots = next(s for s in card["slots"]["right"] if s["slot"] == "boots")
    assert boots["item"]["title"] == BOOTS.title

    response = await client.post(
        "/api/unequip", json={"slot": "boots"}, headers=headers(42)
    )
    card = await response.json()
    assert [item["title"] for item in card["inventory"]] == [BOOTS.title]


async def test_mini_app_explains_why_the_button_is_grey(client, db):
    player = make_player(user_id=42, level=3, stats=Stats(strength=4, agility=4, intuition=4, endurance=4))
    await db.save_player(player)
    owned = await buy(db, player, "knuckles")

    response = await client.post(
        "/api/equip", json={"item_id": owned.id}, headers=headers(42)
    )
    assert response.status == 409
    assert "Пока не по плечу" in (await response.json())["error"]


async def test_mini_app_repairs_for_credits(client, db):
    player = make_player(user_id=42, credits=200, location="workshop")
    await db.save_player(player)
    owned = await buy(db, player, "set_plut_boots")
    owned.wear = 5
    await db.save_gear(owned)

    response = await client.post(
        "/api/repair", json={"item_id": owned.id}, headers=headers(42)
    )
    body = await response.json()

    assert body["repair"]["points"] == 5
    assert body["repair"]["price"] == 5
    assert body["card"]["inventory"][0]["wear"] == 0
    assert body["card"]["record"]["credits"] == 200 - BOOTS.price - 5
    # Мастерская приходит тем же ответом, и починенной вещи в ней уже нет:
    # список чинить нечего, потому что всё снятое стало целым
    assert body["workshop"]["repair"] == []
    assert body["workshop"]["credits"] == body["card"]["record"]["credits"]


async def test_nobody_touches_a_stranger_backpack(client, db):
    owner = make_player(user_id=42)
    await db.save_player(owner)
    owned = await buy(db, owner, "set_plut_boots")
    await db.save_player(make_player(user_id=43, nickname="Марла"))

    response = await client.post(
        "/api/equip", json={"item_id": owned.id}, headers=headers(43)
    )
    assert response.status == 409
    assert "Такой вещи в инвентаре нет" in (await response.json())["error"]

    response = await client.post("/api/equip", json={"item_id": owned.id})
    assert response.status == 401


# ---------- износ в настоящем бою ----------


async def test_gear_wears_out_over_real_fights(bot_and_db):
    """Пара боёв подряд — и на экипировке видны следы."""
    from tests.test_duel_flow import fight_to_the_end, heal_everyone, make_service

    fake_bot, db = bot_and_db
    service = make_service(fake_bot, db)
    for user_id, name in ((1, "Тайлер"), (2, "Марла")):
        player = make_player(user_id=user_id, nickname=name, credits=500)
        await db.save_player(player)
        owned = await buy(db, player, "set_plut_boots")
        await equip(db, player, owned.id)

    for _ in range(3):
        await heal_everyone(db, 1, 2)
        session = await service.start_duel(
            -100, 7, await db.get_player(1), await db.get_player(2), mode=ARMED
        )
        await fight_to_the_end(service, session)

    first, second = await db.get_player(1), await db.get_player(2)
    total = sum(item.wear for item in first.gear + second.gear)
    assert total >= 1, "за три боя обувь не получила ни пункта износа"
    assert all(item.max_wear == MAX_WEAR for item in first.gear + second.gear)


async def test_dust_is_announced_in_the_thread(bot_and_db):
    """Вещь на последнем издыхании рассыпается, и судья об этом говорит."""
    from tests.test_duel_flow import fight_to_the_end, heal_everyone, make_service

    fake_bot, db = bot_and_db
    service = make_service(fake_bot, db)
    for user_id, name in ((1, "Тайлер"), (2, "Марла")):
        player = make_player(user_id=user_id, nickname=name, credits=500)
        await db.save_player(player)
        owned = await buy(db, player, "set_plut_boots")
        await equip(db, player, owned.id)
        owned.wear = MAX_WEAR - 1
        await db.save_gear(owned)

    for _ in range(4):
        await heal_everyone(db, 1, 2)
        session = await service.start_duel(
            -100, 7, await db.get_player(1), await db.get_player(2), mode=ARMED
        )
        await fight_to_the_end(service, session)
        if any("рассыпалась в труху" in text for text in fake_bot.texts):
            break
    else:  # pragma: no cover - за четыре боя износ обязан добить обувь
        raise AssertionError("обувь пережила четыре боя на последнем пункте")

    survivors = (await db.get_player(1)).gear + (await db.get_player(2)).gear
    assert len(survivors) < 2


async def test_nobody_changes_clothes_in_the_middle_of_a_fight(db):
    """Снять вещь посреди боя, чтобы уберечь её от износа, не выйдет."""
    from tests.test_duel_flow import FakeBot, make_service

    service = make_service(FakeBot(), db)
    for user_id, name in ((42, "Тайлер"), (43, "Марла")):
        player = make_player(user_id=user_id, nickname=name)
        await db.save_player(player)
        owned = await buy(db, player, "set_plut_boots")
        await equip(db, player, owned.id)

    await service.start_duel(-100, 7, await db.get_player(42), await db.get_player(43))

    config = Config(bot_token=TOKEN, webapp_url="https://club.example")
    app = create_app(FakeBot(), db, config, service)
    async with TestClient(TestServer(app)) as client:
        response = await client.post(
            "/api/unequip", json={"slot": "boots"}, headers=headers(42)
        )
        assert response.status == 409
        assert "Ты на ринге" in (await response.json())["error"]

    assert (await db.get_player(42)).equipped[0].code == "set_plut_boots"
    await service.shutdown()


# ---------- магазин ----------


def test_goods_are_sorted_by_type_and_level():
    sections = shop_sections()
    assert [slot for slot, _ in sections] == list(ALL_SLOTS)
    for _, items in sections:
        levels = [item.level_required for item in items]
        assert levels == sorted(levels)
        assert all(item.slot is items[0].slot for item in items)


def test_shop_marks_what_is_locked_owned_and_affordable():
    player = make_player(level=5, credits=90, stats=Stats(strength=13, agility=8, intuition=8, endurance=14))
    player.gear = [OwnedItem(item=CATALOGUE["pipe"], id=1, slot=Slot.WEAPON)]

    shop = build_shop(player, Service.WEAPONS)
    weapons = next(s for s in shop["sections"] if s["slot"] == "weapon")
    goods = {row["code"]: row for row in weapons["items"]}

    assert shop["credits"] == 90
    assert goods["pipe"]["owned"] == 1
    assert goods["pipe"]["unlocked"] is True
    assert goods["pipe"]["affordable"] is False  # бита стоит 100, в кармане 90
    assert goods["knuckles"]["affordable"] is True  # кастет — восемьдесят
    assert goods["fire_axe"]["unlocked"] is False  # уличный топор — с 6 уровня
    assert goods["fire_axe"]["level_required"] == 6
    # Бита дробящая, и предложена она одному танку: дробящее — его вид.
    # Воину её предлагали, пока его рубящая лестница была дырявая, —
    # теперь она сплошная с четвёртого уровня, и совет честный
    assert [c["code"] for c in goods["bat"]["suits"]] == ["tank"]
    # Требования показываются и в лавке. Уровень и сила у деревянной
    # биты уже есть, а очков владения в дубинах боец не вкладывал — и
    # эта строка стоит красной отдельно от роста. Порог владения растёт
    # с уровнем вещи: бита переехала на вторую ступень, и спрашивает
    # теперь два очка вместо четырёх
    shown = {need["code"]: need for need in goods["pipe"]["requirements"]}
    assert shown["level"]["ok"] and shown["endurance"]["ok"]
    assert not shown["family"]["ok"] and shown["family"]["need"] == 2
    assert weapons["open"] < len(weapons["items"])


async def test_the_counter_refuses_goods_above_your_level(db):
    player = make_player(level=3, credits=500, stats=Stats(strength=8, agility=8, intuition=8, endurance=16))
    await db.save_player(player)

    with pytest.raises(InventoryError, match="открывается на 4 уровне"):
        await buy(db, player, "bat")
    assert player.credits == 500

    player.level = 4
    bought = await buy(db, player, "bat")
    assert bought.code == "bat"
    assert player.credits == 500 - CATALOGUE["bat"].price


async def test_mini_app_serves_the_shop_and_takes_the_money(client, db):
    player = make_player(
        user_id=42, level=4, credits=200, location="weapon_shop",
        stats=Stats(strength=8, agility=8, intuition=8, endurance=12),
    )
    await db.save_player(player)

    response = await client.get("/api/shop", headers=headers(42))
    assert response.status == 200
    shop = await response.json()
    # У оружейника на прилавке только то, что берут в руки
    assert [section["slot"] for section in shop["sections"]] == [
        "weapon", "offhand", "tickets"
    ]

    response = await client.post("/api/buy", json={"code": "pipe"}, headers=headers(42))
    body = await response.json()

    assert body["bought"] == {
        "code": "pipe",
        "title": "Деревянная бита",
        "price": 100,
        "can_equip": True,
        "consumable": False,
    }
    assert body["shop"]["credits"] == 100
    assert [item["title"] for item in body["card"]["inventory"]] == ["Деревянная бита"]
    weapons = next(s for s in body["shop"]["sections"] if s["slot"] == "weapon")
    assert next(row for row in weapons["items"] if row["code"] == "pipe")["owned"] == 1


async def test_mini_app_shop_needs_your_own_init_data(client, db):
    await db.save_player(make_player(user_id=42))
    assert (await client.get("/api/shop")).status == 401
    assert (await client.post("/api/buy", json={"code": "pipe"})).status == 401


# ---------- числа предметов ----------


def test_gear_percentages_reach_the_fighter():
    """Проценты с вещей складываются и доходят до бойца целиком."""
    equipment = Equipment.from_codes({"weapon": "razor", "gloves": "fingerless_gloves"})
    assert equipment.dodge == pytest.approx(
        CATALOGUE["razor"].dodge + CATALOGUE["fingerless_gloves"].dodge
    )
    tank = Equipment.from_codes({"weapon": "pry_bar", "head": "moto_helmet"})
    assert tank.accuracy == pytest.approx(CATALOGUE["pry_bar"].accuracy)
    assert tank.anticrit == pytest.approx(
        CATALOGUE["pry_bar"].anticrit + CATALOGUE["moto_helmet"].anticrit
    )


# ---------- образы ----------


async def test_the_wardrobe_shows_only_what_the_fighter_owns(db):
    """Гардероб — это своё, а не витрина.

    Платные образы переехали на полки домов: мужские в барбершоп,
    женские в салон красоты (`tests/test_looks_shop.py`). В карточке
    остались только свои, и докупать там нечего.
    """
    from bot.looks_service import wardrobe

    player = make_player(credits=0)
    await db.save_player(player)

    rows = await wardrobe(db, player)
    # Образ класса и три открытых своего пола: больше у новичка ничего нет
    assert {row["code"] for row in rows} == {
        "warrior_realistic", "rookie", "worker", "racer",
    }
    assert all(row["owned"] for row in rows)
    assert {row["gender"] for row in rows} == {player.sex}

    # пока образ не выбирали, ни один не отмечен: в рамке значок бойца
    assert not any(row["current"] for row in rows)

    player.look = "worker"
    assert [row["code"] for row in await wardrobe(db, player) if row["current"]] == [
        "worker"
    ]

    # Купленное приходит в гардероб и остаётся в нём
    await db.add_look(player.user_id, "veteran")
    assert "veteran" in {row["code"] for row in await wardrobe(db, player)}


async def test_a_free_look_is_just_put_on(db):
    from bot.looks_service import wear_look

    player = make_player(credits=50)
    await db.save_player(player)

    # Образ своего пола: боец без пола считается мужчиной, и гардероб у
    # него мужской. Про сам пол — tests/test_gender.py
    choice = await wear_look(db, player, "worker")

    assert not choice.bought and choice.credits == 50
    assert (await db.get_player(player.user_id)).look == "worker"
    assert not await db.owned_looks(player.user_id)  # платить было не за что


async def test_a_paid_look_is_bought_once_and_stays_forever(db):
    """Платят в барбершопе, переключаются в карточке — и бесплатно."""
    from bot.game.looks import LOOK_PRICE
    from bot.looks_service import buy_look, wear_look

    player = make_player(credits=LOOK_PRICE + 200)
    await db.save_player(player)

    bought = await buy_look(db, player, "veteran", "barbershop")
    assert bought.bought and bought.credits == 200
    assert await db.owned_looks(player.user_id) == {"veteran"}

    # ушёл на бесплатный и вернулся — второй раз не платит
    await wear_look(db, player, "rookie")
    again = await wear_look(db, player, "veteran")
    assert not again.bought
    assert (await db.get_player(player.user_id)).credits == 200


async def test_a_look_that_is_not_yours_is_not_put_on(db):
    """Из карточки чужой образ не наденешь, сколько бы ни было кредитов.

    Деньги тут не при чём: карточка образами не торгует. За новым лицом
    идут в барбершоп, и она об этом говорит.
    """
    from bot.looks_service import LookError, wear_look

    player = make_player(credits=10_000)
    await db.save_player(player)

    with pytest.raises(LookError, match="За ним — в барбершоп"):
        await wear_look(db, player, "ghost")
    with pytest.raises(LookError, match="нет"):
        await wear_look(db, player, "император")

    fresh = await db.get_player(player.user_id)
    assert fresh.credits == 10_000 and not fresh.look
    assert not await db.owned_looks(player.user_id)


async def test_choosing_a_look_takes_the_photo_off(db):
    """Образ и фото — одна рамка: выбрал образ, значит фото убрали."""
    from bot.looks_service import wear_look

    player = make_player()
    player.avatar_file_id = "file-123"
    await db.save_player(player)

    await wear_look(db, player, "racer")

    fresh = await db.get_player(player.user_id)
    assert fresh.look == "racer" and fresh.avatar_file_id is None


async def test_mini_app_serves_the_wardrobe_and_puts_on_what_is_yours(client, db):
    """Ручка карточки отдаёт своё и надевает своё. Кассы в ней нет."""
    from bot.game.looks import LOOK_PRICE

    player = make_player(credits=LOOK_PRICE)
    await db.save_player(player)
    await db.add_look(player.user_id, "veteran")

    listing = await client.get("/api/looks", headers=headers(1))
    body = await listing.json()
    # Образ класса, три открытых своего пола и один купленный
    assert listing.status == 200 and len(body["looks"]) == 5

    response = await client.post(
        "/api/look", json={"code": "veteran"}, headers=headers(1)
    )
    result = await response.json()
    assert response.status == 200
    assert not result["chosen"]["bought"]
    assert result["chosen"]["credits"] == LOOK_PRICE, "кредиты не тронуты"
    assert result["card"]["avatar"]["look"] == "veteran"
    assert [row["current"] for row in result["looks"] if row["code"] == "veteran"] == [True]

    # А некупленный из карточки не надеть, и кредиты тут не помогут
    refused = await client.post(
        "/api/look", json={"code": "boss"}, headers=headers(1)
    )
    assert refused.status == 409
    assert "в барбершоп" in (await refused.json())["error"]


async def test_the_wardrobe_is_yours_alone(client):
    assert (await client.get("/api/looks")).status == 401
    assert (await client.post("/api/look", json={"code": "queen"})).status == 401


def test_shop_sections_are_named_after_body_parts():
    """В лавке разделы называются частью тела, а не самой вещью.

    Полка второй руки — исключение: там лежат щиты, и подписана она ими.
    """
    from bot.game.equipment import ALL_SLOTS, Slot

    assert [slot.section for slot in ALL_SLOTS] == [
        "голова",
        "ожерелья",
        "оружие",
        "щиты",
        "футболки",
        "пояс",
        "перчатки",
        "кольца",
        "кольца",
        "кольца",
        "верхняя одежда",
        "ноги",
        "обувь",
    ]
    # в предложении слот называется вещью: «сюда надевается футболка»
    assert Slot.OFFHAND.title == "вторая рука"
    assert Slot.SHIRT.title == "футболка"
    assert Slot.JACKET.title == "верхняя одежда"
    assert Slot.PANTS.title == "штаны"
    assert build_shop(make_player(), Service.CLOTHES)["sections"][0]["title"] == "Голова"


def test_every_look_points_at_its_own_transparent_picture():
    """Картинка образа лежит под его кодом — переименовали, и всё поехало.

    И она png с прозрачным фоном: на карточке образ ложится поверх
    машины, и непрозрачный квадрат её бы закрыл.
    """
    from bot.game.art import AVATARS
    from bot.game.looks import LOOKS

    pictures = [look.picture for look in LOOKS]
    assert len(set(pictures)) == len(LOOKS)
    for look in LOOKS:
        # Классовые рисовали отдельным заходом, и файлы у них лежат под
        # своими именами, без `_transparent`. Прозрачность у них та же:
        # образ ложится поверх машины, и квадрат её бы закрыл
        tail = "" if look.starter else "_transparent"
        assert look.picture == f"{AVATARS}/{look.code}{tail}.png"


def test_a_look_costs_two_hundred_and_not_a_thousand():
    """Внешность — вкус, а не сила: платить за неё как за броню незачем."""
    from bot.game.looks import LOOK_PRICE, paid_looks

    assert LOOK_PRICE == 200
    assert {look.price for look in paid_looks()} == {LOOK_PRICE}


def test_the_second_batch_gave_six_looks_to_each_gender():
    """По шестёрке на пол, и коды у них — имена файлов в бакете."""
    from bot.game.looks import FEMALE, LOOKS, MALE

    second = [
        look for look in LOOKS
        if look.code[:4] in ("male", "fema") and not look.starter
    ]
    assert len(second) == 12
    assert sum(1 for look in second if look.gender == MALE) == 6
    assert sum(1 for look in second if look.gender == FEMALE) == 6
    # Все платные и по одной цене: они не стартовый набор
    assert all(look.paid and not look.pro for look in second)
    # И у каждого своё имя и свой значок — иначе в гардеробе не различить
    assert len({look.title for look in LOOKS}) == len(LOOKS)


def test_a_look_can_override_its_picture():
    """Поле image оставлено на случай файла с другим именем."""
    from bot.game.looks import Look

    custom = Look("x", "Тест", "🥊", "male", image="https://example.com/one.png")
    assert custom.picture == "https://example.com/one.png"


# ---------- украшения: ожерелье и три кольца ----------


def ring(code: str = "test_ring", **extra):
    """Кольцо для проверок: своего товара у ювелира ещё нет.

    Лавка ювелира приедет отдельно, а правила клеток готовы уже сейчас, и
    проверять их на пустом месте нечем. Поэтому кольцо здесь своё — ровно
    такое, каким его заведут в каталоге: слот правой клетки, а дальше
    `Item.slots` сам раздаёт ему все три.
    """
    from bot.game.equipment import Item

    return Item(code, "Кольцо " + code[-1], Slot.RING_RIGHT, "💍", price=100, **extra)


def with_rings(player: Player, how_many: int) -> list[OwnedItem]:
    """Выдать бойцу колец в рюкзак — надетыми они станут сами."""
    owned = []
    for number in range(how_many):
        one = OwnedItem(item=ring(f"test_ring_{number}"), id=100 + number)
        player.gear.append(one)
        owned.append(one)
    return owned


def test_a_ring_fits_any_of_its_three_cells():
    """Клетки колец равноправны: кольцо лежит в любой из трёх."""
    from bot.game.equipment import RING_SLOTS

    one = ring()
    assert one.is_ring
    assert one.slots == RING_SLOTS == (
        Slot.RING_RIGHT, Slot.RING_MIDDLE, Slot.RING_LEFT
    )
    # Прочие вещи своей клеткой и ограничены
    assert not CATALOGUE["set_plut_boots"].is_ring
    assert CATALOGUE["set_plut_boots"].slots == (Slot.BOOTS,)


async def test_rings_fill_up_from_the_right(db):
    """Первое кольцо — в правую клетку, второе в среднюю, третье в левую."""
    player = make_player()
    await db.save_player(player)
    rings = with_rings(player, 3)
    for one in rings:
        await equip(db, player, one.id)
    assert [
        player.gear_in_slot(slot).id
        for slot in (Slot.RING_RIGHT, Slot.RING_MIDDLE, Slot.RING_LEFT)
    ] == [rings[0].id, rings[1].id, rings[2].id]


async def test_a_freed_cell_is_the_one_that_fills_next(db):
    """Сняли среднее — туда и ляжет следующее, а края не трогаются."""
    player = make_player()
    await db.save_player(player)
    rings = with_rings(player, 4)
    for one in rings[:3]:
        await equip(db, player, one.id)

    await unequip(db, player, Slot.RING_MIDDLE)
    assert player.gear_in_slot(Slot.RING_MIDDLE) is None

    await equip(db, player, rings[3].id)
    assert player.gear_in_slot(Slot.RING_MIDDLE).id == rings[3].id
    assert player.gear_in_slot(Slot.RING_RIGHT).id == rings[0].id
    assert player.gear_in_slot(Slot.RING_LEFT).id == rings[2].id


async def test_the_fourth_ring_waits_until_one_comes_off(db):
    """Все три клетки заняты — четвёртое кольцо не надевается молча.

    Снять что-нибудь само служба не вправе: какое из трёх колец бойцу
    дороже, знает только он. Поэтому вместо тихой подмены — отказ словами.
    """
    player = make_player()
    await db.save_player(player)
    rings = with_rings(player, 4)
    for one in rings[:3]:
        await equip(db, player, one.id)

    with pytest.raises(InventoryError, match="заполнены все слоты колец"):
        await equip(db, player, rings[3].id)

    # И ни одно из надетых при этом не слетело
    assert all(
        player.gear_in_slot(slot) is not None
        for slot in (Slot.RING_RIGHT, Slot.RING_MIDDLE, Slot.RING_LEFT)
    )
    assert rings[3].slot is None


async def test_a_named_cell_still_wins(db):
    """Клетку можно назвать руками — тогда кольцо ляжет именно в неё."""
    player = make_player()
    await db.save_player(player)
    rings = with_rings(player, 2)

    await equip(db, player, rings[0].id, Slot.RING_LEFT)
    assert player.gear_in_slot(Slot.RING_LEFT).id == rings[0].id
    assert player.gear_in_slot(Slot.RING_RIGHT) is None

    # Названная занятая клетка освобождается, как и у всех прочих вещей
    await equip(db, player, rings[1].id, Slot.RING_LEFT)
    assert player.gear_in_slot(Slot.RING_LEFT).id == rings[1].id
    assert rings[0].slot is None


def test_only_the_jeweller_and_the_fan_shop_sell_jewellery(monkeypatch):
    """Кольцо на прилавок одёжника не ложится: его место у ювелира.

    Правило «одёжник торгует всем, кроме оружия» подхватило бы кольца
    молча: они не оружие. Поэтому украшения продают двое — ювелир, у
    которого только они, и «Северный Вал», где фанатская линия лежит
    целиком, от биты до перстня. У одёжника с оружейником их нет, даже
    если кольцо попадёт на клубную витрину, как здесь, подложенное
    руками.
    """
    from bot.game.locations import Service, service_for, where_to
    from bot.webapp.card import sells
    from bot.game.equipment import JEWEL_SLOTS

    for service in (Service.CLOTHES, Service.WEAPONS):
        for slot in JEWEL_SLOTS:
            assert not sells(service, slot), f"{service.value}: {slot.value}"
    for slot in Slot:
        assert sells(Service.JEWEL, slot) is (slot in JEWEL_SLOTS), slot.value
        assert sells(Service.FAN, slot), f"Вал не торгует {slot.value}"

    # И то же самое на живой витрине, с настоящей вещью на полке
    import bot.content.items as content

    jewel = ring("test_shop_ring")
    monkeypatch.setattr(content, "SHOWCASE", content.SHOWCASE + (jewel,))
    player = make_player(level=10, credits=1000)
    for service in (Service.CLOTHES, Service.WEAPONS):
        shop = build_shop(player, service)
        shown = [row["code"] for one in shop["sections"] for row in one["items"]]
        assert jewel.code not in shown, service.value

    # А настоящее кольцо спрашивают по его прилавку: ювелирное — у
    # ювелира, фанатское — на Валу, и дом у каждого свой
    assert service_for("ring_luck") == Service.JEWEL
    assert service_for("set_hero_necklace") == Service.JEWEL
    assert service_for("fan_rogue_ring") == Service.FAN
    assert service_for("fan_boss_necklace") == Service.FAN
    assert where_to(Service.JEWEL).code == "jewelry_store"


def test_a_worn_thing_carries_the_shape_of_its_cell():
    """Надетая вещь знает форму клетки, в которой лежит.

    По нажатию на клетку куклы её карточку рисует тот же код, что и
    строку рюкзака, и форму он берёт из вещи. Без этого поля ожерелье в
    карточке показывалось квадратом — в самой клетке полосой, а в
    карточке квадратом, и это выглядело двумя разными вещами.

    Форма берётся у клетки, а не у предмета: кольцо записано в правую, а
    надето может быть в любой из трёх.
    """
    player = make_player(level=10)
    player.strength = player.agility = player.intuition = player.endurance = 25
    player.gear.append(
        OwnedItem(item=CATALOGUE["set_bouncer_necklace"], id=5, slot=Slot.NECKLACE)
    )
    player.gear.append(
        OwnedItem(item=CATALOGUE["ring_balance"], id=6, slot=Slot.RING_MIDDLE)
    )
    # Ещё одно ожерелье лежит в рюкзаке, ненадетое
    player.gear.append(OwnedItem(item=CATALOGUE["set_cardsharp_necklace"], id=7))
    player.gear.append(OwnedItem(item=KNUCKLES, id=8))

    card = build_card(player, TOKEN, viewer_id=player.user_id)
    rows = {
        row["slot"]: row for row in card["slots"]["left"] + card["slots"]["right"]
    }

    chain = rows["necklace"]
    assert chain["shape"] == "wide" and chain["item"]["shape"] == "wide"
    ring = rows["ring_middle"]
    assert ring["shape"] == "ring" and ring["item"]["shape"] == "ring"
    # И в рюкзаке у ожерелья форма та же: строку рисует тот же код
    bag = {row["code"]: row for row in card["inventory"]}
    assert bag["set_cardsharp_necklace"]["shape"] == "wide"
    assert bag["knuckles"]["shape"] == "square"


def test_the_jeweller_lays_out_two_shelves():
    """У ювелира на прилавке ровно две полки: ожерелья и кольца."""
    from bot.game.locations import Service

    shop = build_shop(make_player(level=10, credits=5000), Service.JEWEL)
    assert [one["title"] for one in shop["sections"]] == ["Ожерелья", "Кольца"]
    assert [len(one["items"]) for one in shop["sections"]] == [16, 23]
    rings = shop["sections"][1]
    assert rings["slot"] == Slot.RING_RIGHT.value
    # Кольцо первого уровня открыто всем и стоит двадцать кредитов: с него
    # и начинают, а дальше по уровню
    first = rings["items"][0]
    assert (first["title"], first["price"], first["unlocked"]) == (
        "Кольцо силы", 20, True
    )


def test_empty_slots_carry_their_own_placeholder():
    """У пустого слота своя подложка — по коду слота, как у аватаров."""
    from bot.game.art import SLOTS
    from bot.game.equipment import ALL_SLOTS

    from bot.game.equipment import LEFT_SLOTS, RIGHT_SLOTS

    card = build_card(make_player(), TOKEN, viewer_id=1)
    rows = card["slots"]["left"] + card["slots"]["right"]

    # Футболка своей клетки на кукле не занимает: она надевается под верхнюю
    # одежду и живёт в той же клетке «тело»
    assert len(rows) == len(LEFT_SLOTS) + len(RIGHT_SLOTS) == len(ALL_SLOTS) - 1
    for row in rows:
        assert row["placeholder_image"] == Slot(row["slot"]).placeholder
        assert row["placeholder_image"].startswith(f"{SLOTS}/")
        assert row["placeholder"], "значок остаётся запасным вариантом"
    # Подложка у каждой клетки своя — кроме трёх колец: кольцо оно и есть
    # кольцо, и рисовать три одинаковых колечка под разными именами незачем
    pictures = [row["placeholder_image"] for row in rows]
    assert len(set(pictures)) == len(rows) - 2
    rings = [row for row in rows if row["slot"].startswith("ring_")]
    assert len(rings) == 3
    assert len({row["placeholder_image"] for row in rings}) == 1


def test_two_cells_borrow_a_placeholder_from_a_neighbour():
    """Вторая рука рисуется щитом, клетка «тело» — футболкой.

    Остальным клеткам подложка достаётся по коду слота, и она в png: этому
    силуэту нужна прозрачность, чтобы садиться на фон слота, а не нести с
    собой собственный чёрный квадрат.
    """
    from bot.game.art import SLOTS
    from bot.game.equipment import ALL_SLOTS

    from bot.game.equipment import RING_SLOTS

    assert Slot.OFFHAND.placeholder == f"{SLOTS}/shield.jpeg"
    assert Slot.JACKET.placeholder == f"{SLOTS}/shirt.png"
    for slot in RING_SLOTS:
        assert slot.placeholder == f"{SLOTS}/ring.png"
    for slot in ALL_SLOTS:
        if slot in (Slot.OFFHAND, Slot.JACKET, *RING_SLOTS):
            continue
        assert slot.placeholder == f"{SLOTS}/{slot.value}.png"


def test_the_two_pairs_of_canvas_trousers_do_not_share_a_picture():
    """Брезентовые и накладные разъезжались: у каждой своя картинка."""
    plain = CATALOGUE["canvas_pants"]
    padded = CATALOGUE["padded_pants"]

    assert plain.image != padded.image
    assert plain.image.endswith("Folded_work_trousers_game_icon_202608281512.jpeg")
    assert padded.image.endswith("Canvas_trousers_game_inventory_icon_202608281512.jpeg")


# ---------- требования считаются по надетому ----------


async def test_a_stat_from_gear_opens_the_door_to_the_next_item(db):
    """Меч даёт +5 интуиции, и под него надевается клинок с требованием 7."""
    player = make_player(user_id=1, level=5, mastery={SLASHING: 2}, stats=Stats(
        strength=12, agility=8, intuition=2, endurance=12
    ))
    await db.save_player(player)
    saber = await db.add_gear(1, "lightsaber")
    bandana = await db.add_gear(1, "bandana")
    player.gear += [saber, bandana]

    # своей интуиции не хватает
    with pytest.raises(InventoryError, match="интуиция 4"):
        await equip(db, player, bandana.id, Slot.HEAD)

    await equip(db, player, saber.id, Slot.WEAPON)
    assert player.worn_stats.intuition == 7
    await equip(db, player, bandana.id, Slot.HEAD)

    assert player.gear_in_slot(Slot.HEAD) is bandana


async def test_taking_off_the_support_takes_off_what_stood_on_it(db):
    """Сняли меч — интуиция упала, наручи ушли в рюкзак вслед за ним.

    Опорой берём вещь, которая себя не держит: у наручей прибавка меньше
    их же требования, поэтому без чужой поддержки они не стоят.
    """
    player = make_player(user_id=1, level=5, mastery={SLASHING: 2}, stats=Stats(
        strength=12, agility=8, intuition=9, endurance=12
    ))
    await db.save_player(player)
    saber = await db.add_gear(1, "lightsaber")
    bracers = await db.add_gear(1, "dealer_bracers")
    player.gear += [saber, bracers]
    await equip(db, player, saber.id, Slot.WEAPON)
    await equip(db, player, bracers.id, Slot.GLOVES)

    await unequip(db, player, Slot.WEAPON)

    assert [owned.title for owned in player.dropped_gear] == ["Наручи шулера"]
    assert player.equipped == []
    # и в базе тоже: слоты сняты, вещи целы
    stored = await db.list_gear(1)
    assert all(owned.slot is None for owned in stored)
    assert len(stored) == 2


async def test_an_item_never_props_itself_up_while_being_replaced(db):
    """Меняем меч на вещь, которую держал сам меч, — не выйдет."""
    player = make_player(user_id=1, level=5, mastery={SLASHING: 2}, stats=Stats(
        strength=12, agility=8, intuition=3, endurance=12
    ))
    await db.save_player(player)
    saber = await db.add_gear(1, "lightsaber")
    blade = await db.add_gear(1, "hidden_blade")
    player.gear += [saber, blade]
    await equip(db, player, saber.id, Slot.WEAPON)

    # клинок в тот же слот: меч уходит, и его прибавка уходит вместе с ним
    with pytest.raises(InventoryError, match="интуиция 7"):
        await equip(db, player, blade.id, Slot.WEAPON)

    assert player.gear_in_slot(Slot.WEAPON) is saber


async def test_the_cascade_keeps_going_until_the_gear_stands_on_its_own(db):
    """Снятие идёт не в один заход: за первой вещью может уйти вторая."""
    player = make_player(user_id=1, level=5, mastery={SLASHING: 2}, stats=Stats(
        strength=12, agility=8, intuition=9, endurance=12
    ))
    saber = OwnedItem(item=CATALOGUE["lightsaber"], id=1, slot=Slot.WEAPON)
    bracers = OwnedItem(item=CATALOGUE["dealer_bracers"], id=2, slot=Slot.GLOVES)
    player.gear = [saber, bracers]
    assert player.worn_stats.intuition == 15  # 9 + 5 от меча + 1 от наручей

    saber.slot = None  # сняли руками, как это делает unequip
    dropped = player.settle_gear()

    assert [owned.title for owned in dropped] == ["Наручи шулера"]
    assert player.equipped == []


def test_potions_do_not_count_towards_requirements():
    """Эффект уходит по часам: вещь на нём слетала бы посреди боя."""
    from bot.game.potions import ActiveEffect
    from bot.game.health import now_ts

    player = make_player(stats=Stats(
        strength=12, agility=8, intuition=3, endurance=12
    ))
    player.effects = [ActiveEffect(code="boost_intuition", until=now_ts() + 3600)]

    assert player.stats.intuition == 13  # в бою эффект считается
    assert player.worn_stats.intuition == 3  # а в требованиях — нет
    assert not player.can_equip(CATALOGUE["hidden_blade"])


async def test_a_respec_undresses_what_it_can_no_longer_carry(db):
    """Сбросили характеристики — надетое не по плечу уходит в рюкзак."""
    from bot.inventory_service import settle_gear

    player = make_player(user_id=1, level=5, mastery={PIERCING: 1}, stats=Stats(
        strength=20, agility=8, intuition=20, endurance=12
    ))
    await db.save_player(player)
    blade = await db.add_gear(1, "hidden_blade")
    player.gear.append(blade)
    await equip(db, player, blade.id)
    assert player.equipped

    player.reset_stats()
    await db.save_player(player)
    dropped = await settle_gear(db, player)

    assert [owned.title for owned in dropped] == ["Клинок ассасина"]
    assert (await db.get_player(1)).equipped == []


