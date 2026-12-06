"""Лестница ступеней: страница, выдача и то, что она обязана называть.

Страница нужна владельцу, а не игре: по ней видно, сошлись ли числа со
столом ступеней и не осталось ли ступени, на которой классу нечего
купить. Сверочный лист оружейной показывает вещи списком, и дыра в нём
не видна — ступень пустует молча. Здесь порядок обратный: сперва
ступень, потом её вещи, а чего нет, то названо прямо.
"""

import pytest
from aiohttp.test_utils import TestClient, TestServer

from bot.config import Config
from bot.content.ladder import (
    HEAVY_TIMES,
    PRIZE_STEPS,
    STEPS,
    share_cap,
    share_floor,
)
from bot.game.equipment import CATALOGUE, ItemKind
from bot.webapp.server import STATIC_DIR, create_app
from bot.webapp.steps import apart_reason, off_the_step, steps_payload
from tests.test_webapp import FakeBot, TOKEN

IN_HANDS = (ItemKind.WEAPON, ItemKind.SHIELD, ItemKind.FIREARM)


@pytest.fixture
async def client(db):
    config = Config(bot_token=TOKEN, webapp_url="https://club.example")
    async with TestClient(TestServer(create_app(FakeBot(), db, config))) as one:
        yield one


def test_the_sheet_holds_every_step_of_the_table():
    """Ступеней ровно столько, сколько их в столе, и числа те же.

    Стол ступеней — один на всю игру (`bot/content/ladder.py`), и
    страница обязана показывать его, а не свою копию: копия разойдётся
    на первой же правке, и владелец будет настраивать по ней то, чего
    в игре нет.
    """
    payload = steps_payload()
    steps = {step["level"]: step for step in payload["steps"]}

    assert sorted(steps) == sorted(STEPS)
    assert payload["heavy_times"] == HEAVY_TIMES
    for level, step in STEPS.items():
        mine = steps[level]
        assert mine["damage"] == step.damage
        assert mine["heavy_damage"] == round(step.damage * HEAVY_TIMES, 1)
        assert mine["gain"] == step.gain
        assert mine["requires"] == step.requires
        assert mine["price"] == (step.set_price or step.club_price)
        # Выше десятой лавка не торгует: ступень призовая, и полосу
        # долей стол на ней не держит — писать её значило бы обещать
        # потолок, которого нет. Трофеям числа назначает владелец
        if level in PRIZE_STEPS:
            assert mine["kind"] == "призовая", level
            assert mine["cap"] is None and mine["floor"] is None, level
            continue
        assert mine["cap"] == round(share_cap(level) * 100)
        assert mine["floor"] == round(share_floor(level) * 100)
        # Чья ступень — по тому, чья цена на ней стоит: клубная лавка
        # торгует через ступень, между ними стоят наборы
        assert mine["kind"] == ("наборная" if step.set_price else "клубная")


def test_every_thing_in_hand_stands_either_on_a_step_or_apart():
    """Каждая вещь в руках попала на страницу ровно один раз.

    Делятся они надвое: те, чьи числа считает стол, стоят на ступенях,
    остальные — своим разделом. Потеряться не должна ни одна: вещь,
    которой нет ни там, ни там, исчезает из настройки молча, и заметить
    это нечем.
    """
    payload = steps_payload()
    on_steps = [row for step in payload["steps"] for row in step["items"]]
    codes = [row["code"] for row in on_steps] + [
        row["code"] for row in payload["apart"]
    ]
    mine = {item.code for item in CATALOGUE.values() if item.kind in IN_HANDS}

    assert len(codes) == len(set(codes)), "вещь попала на страницу дважды"
    assert set(codes) == mine
    # На ступени вещь стоит на своей, а не на соседней
    for step in payload["steps"]:
        for row in step["items"]:
            assert row["level"] == step["level"], row["code"]
            assert not row["apart"], row["code"]


def test_a_thing_whose_numbers_the_owner_sets_stands_apart():
    """Вне стола — наградное, звёздное, полки и форма, и у каждого причина.

    Числа им назначает владелец, и на лестнице они стояли бы ложью:
    электрошокер первой ступени бьёт как вещь одиннадцатой, и ступень
    рядом с ним читалась бы как сломанная. Прятать их тоже нельзя —
    игрок встречает их наравне с прилавочными.
    """
    payload = steps_payload()
    apart = {row["code"]: row for row in payload["apart"]}

    # Слова у прилавков одни на обе страницы: лист оружейной пишет их
    # в карточке, лестница — в разделе «вне стола»
    # Шокер патрульного теперь выдаёт должность: его берут со склада
    # участка, а не покупают и не выигрывают
    assert apart["vcpd_stun_device"]["apart"] == "выдаёт должность"
    assert apart["lightsaber"]["apart"] == "за звёзды"
    assert apart["chief_baton"]["apart"] == "выдаёт должность"
    assert apart["fan_boss_bat"]["apart"] == "добыча: фанаты"
    assert apart["tank_energy_maul"]["apart"] == "добыча: база"
    for row in payload["apart"]:
        assert row["apart"], row["code"]
        assert apart_reason(CATALOGUE[row["code"]]) == row["apart"]
    # И у всего, что на ступенях, причины нет: его числа со стола
    for step in payload["steps"]:
        for row in step["items"]:
            assert not apart_reason(CATALOGUE[row["code"]]), row["code"]


def test_the_apart_things_say_how_far_from_their_step_they_are():
    """У вещи вне стола написано, во сколько раз она расходится со ступенью.

    Это и есть главное, что страница показывает про такую вещь:
    «×6.29 от ступени» у электрошокера первого уровня — не придирка, а
    то самое, из-за чего боец первого уровня с наградой вылетает из
    всякого баланса.
    """
    payload = steps_payload()
    apart = {row["code"]: row for row in payload["apart"]}

    shocker = CATALOGUE["vcpd_stun_device"]
    middle = (shocker.damage_min + shocker.damage_max) / 2
    assert apart["vcpd_stun_device"]["off"] == round(middle / STEPS[1].damage, 2)
    assert apart["vcpd_stun_device"]["off"] > 5
    # Щиту сравнивать нечего: урона у него нет вовсе
    assert apart["chief_shield"]["off"] is None
    assert off_the_step(CATALOGUE["chief_shield"]) is None


def test_an_empty_step_and_a_missing_family_are_named_outright():
    """Пустая ступень и дыра по виду урона названы, а не выведены глазами.

    Одиннадцатая и двенадцатая ступени стоят в лавке пустыми: выше
    десятой покупать нечего, там призовая зона. Это уровни, на которых
    классу нечего купить, и страница обязана говорить об этом сама:
    считать вещи по карточкам владелец не станет.

    С первой по десятую дыр нет вовсе — владелец закрыл их 29 ноября, —
    и проверка держит это с той же стороны: появится дыра на пройденной
    ступени, и строка ниже упадёт.
    """
    payload = steps_payload()
    steps = {step["level"]: step for step in payload["steps"]}

    assert steps[11]["gaps"] and steps[12]["gaps"]
    assert all(not steps[level]["gaps"] for level in range(1, 11)), [
        (level, steps[level]["gaps"]) for level in range(1, 11)
    ]
    assert payload["counts"]["empty"] == sum(
        1
        for step in payload["steps"]
        if not [row for row in step["items"] if not row["retired"]]
    )
    assert payload["counts"]["gaps"] == sum(
        len(step["gaps"]) for step in payload["steps"]
    )


def test_what_left_the_counter_does_not_close_a_gap():
    """Снятое с прилавка ступень не закрывает, хоть и лежит на ней.

    «Убрано из игры» значит убрано: купить нельзя, в рейде не выпадает.
    Если бы дыры считались вместе со снятым, ступень, с которой
    владелец убрал последний нож, выглядела бы полной — и настраивал бы
    он её, не зная, что покупать там нечего.
    """
    from bot.game.mastery import WeaponFamily

    payload = steps_payload()
    steps = {step["level"]: step for step in payload["steps"]}
    all_families = {family.title for family in WeaponFamily}

    # Дыра — это ровно то, чего на ступени нет живого: не меньше и не
    # больше. Правило писалось по восьмой ступени: на ней лежали снятые
    # парные ножи, лом и катана, и пока дыры считались вместе с ними,
    # ступень с одним боевым топором читалась как полная. Теперь
    # восьмую закрыли живыми вещами, но снятые на ней так и лежат — и
    # равенство ниже следит, чтобы они снова не начали считаться
    for level, step in steps.items():
        live = {
            row["family"]
            for row in step["items"]
            if row["family"] and not row["retired"]
        }
        assert set(step["gaps"]) == all_families - live, level
    eighth = {row["title"] for row in steps[8]["items"] if row["retired"]}
    assert "Катана" in eighth and "Лом" in eighth, eighth

    gone = [
        row
        for step in payload["steps"]
        for row in step["items"]
        if row["retired"]
    ]
    assert gone, "снятые вещи со страницы пропали вовсе"
    assert payload["counts"]["retired"] == len(gone)


async def test_the_page_and_the_payload_are_served_to_anyone(client):
    """Лестница открывается без подписи Telegram: внутри только каталог."""
    page = await client.get("/steps")
    html = await page.text()

    assert page.status == 200
    assert "Лестница ступеней" in html

    answer = await client.get("/api/steps")
    body = await answer.json()

    assert answer.status == 200
    assert len(body["steps"]) == len(STEPS)
    assert body["counts"]["on_ladder"] > 50


async def test_the_sheet_is_never_served_from_the_cache(client):
    """Страница и выдача приезжают с запретом на кеш.

    Та же причина, что у сверочного листа: страница нужна ровно одним —
    показать лестницу этого выката. Прежняя копия из кеша означала бы
    настройку по числам, которых в игре уже нет.
    """
    for where in ("/steps", "/api/steps"):
        answer = await client.get(where)
        rule = answer.headers.get("Cache-Control", "")

        assert answer.status == 200, where
        assert "no-store" in rule, (where, rule)
        assert answer.headers.get("Pragma") == "no-cache", where


def test_the_page_does_not_know_the_bucket():
    """Адрес бакета в вёрстке не пишется: он приходит выдачей."""
    html = (STATIC_DIR / "steps.html").read_text(encoding="utf-8")

    assert "r2.dev" not in html
    assert "api/steps" in html
