"""Рейд в мини-аппе: тот же сервис, второй пульт.

Правил здесь нет — волны считает `RaidService`. Тесты следят за тем, что
апп видит то же состояние, что и ветка, и что рейд, собранный в аппе, идёт
так же, как собранный командой в группе.
"""

import pytest
from aiohttp.test_utils import TestClient, TestServer

from bot.config import Config
from bot.game.potions import RAID_PASS, get_potion
from bot.game.raid import BOSS_ID, CELLAR_BOSS, CELLAR_RAID, MAX_PARTY
from bot.webapp.server import create_app
from tests.test_duel_flow import FakeBot as DuelBot
from tests.test_raid import make_service
from tests.test_fight_app import headers, make_player
from tests.test_webapp import FakeBot, TOKEN


@pytest.fixture
async def cellar(db):
    """Мини-апп и сервис рейдов на одной базе. У всех по пропуску в рюкзаке."""
    raids = make_service(DuelBot(), db)
    config = Config(bot_token=TOKEN, webapp_url="https://club.example")
    for user_id, nickname in ((42, "Тайлер"), (43, "Марла"), (44, "Зевака")):
        player = make_player(user_id, nickname)
        player.credits = 500
        # В подвал спускаются из казино: рейд теперь дом на карте
        player.location = "casino"
        await db.save_player(player)
        await db.add_potion(user_id, RAID_PASS)
    app = create_app(FakeBot(), db, config, raids=raids)
    async with TestClient(TestServer(app)) as client:
        yield client, raids, db
    await raids.shutdown()


# Как аналитик называет зоны в совете: «Бей в Ноги», «Закрывай Голову+Корпус»
ZONE_WORDS = {
    "head": "Голову",
    "chest": "Корпус",
    "belly": "Живот",
    "belt": "Пояс",
    "legs": "Ноги",
}


async def state(client, user_id: int) -> dict:
    response = await client.get("/api/raid", headers=headers(user_id))
    assert response.status == 200
    return await response.json()


async def act(client, user_id: int, **payload) -> tuple[int, dict]:
    response = await client.post("/api/raid", json=payload, headers=headers(user_id))
    return response.status, await response.json()


async def start(client, raids, size: int = 2) -> dict:
    """Собрать рейд в аппе и вывести отряд, не дожидаясь гонга."""
    await act(client, 42, action="open")
    lobby = raids.lobby_of_user(42)
    await act(client, 43, action="join", lobby_id=lobby.id)
    _, body = await act(client, 42, action="go")
    return body


# ---------- сбор ----------


async def test_a_raid_is_gathered_without_leaving_the_app(cellar):
    client, raids, db = cellar

    status, mine = await act(client, 42, action="open")

    assert status == 200
    assert mine["lobby"]["mine"] and mine["lobby"]["total"] == 1
    assert mine["lobby"]["size"] == MAX_PARTY  # мест всегда десять
    assert mine["lobby"]["boss"]["title"] == CELLAR_RAID.title
    assert mine["raid"] is None
    # пропуск ушёл на входе
    assert (await db.get_player(42)).potion_count(RAID_PASS) == 0
    assert mine["gate"]["spent"] is True

    # чужой сбор виден остальным
    theirs = await state(client, 43)
    assert [row["id"] for row in theirs["lobbies"]] == [mine["lobby"]["id"]]

    status, joined = await act(
        client, 43, action="join", lobby_id=mine["lobby"]["id"]
    )

    assert status == 200
    assert joined["lobby"]["total"] == 2
    _, went = await act(client, 42, action="go")
    assert went["raid"]["wave"] == 1
    assert {row["name"] for row in went["raid"]["party"]} == {"Тайлер", "Марла"}


async def test_the_party_can_be_left(cellar):
    client, raids, _ = cellar
    await act(client, 42, action="open")

    status, after = await act(client, 42, action="leave")

    assert status == 200
    assert after["lobby"] is None
    assert raids.lobby_of_user(42) is None


async def test_the_gate_tells_what_it_will_cost(cellar):
    """Экран знает, есть ли пропуск, открыт ли подвал и не побеждён ли босс."""
    client, raids, db = cellar

    gate = (await state(client, 42))["gate"]
    assert gate["passes"] == 1 and gate["spent"] is False
    assert gate["open"] is True and gate["won"] is False
    assert gate["pass_price"] == get_potion(RAID_PASS).price
    # расписание — сегодняшнее: слоты каждый день свои
    from bot.game.raid import schedule_text

    assert gate["schedule"] == schedule_text()

    # без пропуска и без согласия на покупку внутрь не пускают
    await db.take_potion(42, RAID_PASS)
    status, error = await act(client, 42, action="open")
    assert status == 409 and "Билет в казино" in error["error"]

    status, body = await act(client, 42, action="open", buy=True)
    assert status == 200 and body["lobby"] is not None
    assert (await db.get_player(42)).credits == 500 - get_potion(RAID_PASS).price


async def test_the_lobby_carries_the_countdown(cellar):
    """Сколько осталось ждать — приезжает с сервера, а не считается на глаз."""
    client, raids, _ = cellar

    _, mine = await act(client, 42, action="open")

    lobby = mine["lobby"]
    # Срок берётся из настроек сервера — тех же, по которым тикает таймер
    assert lobby["timeout"] > 0
    assert 0 < lobby["seconds_left"] <= lobby["timeout"]
    assert lobby["can_start"] is True  # выйти можно и одному

    raids.lobby_of_user(42).opened_at -= lobby["timeout"] - 5
    later = await state(client, 42)
    assert later["lobby"]["seconds_left"] <= 5


async def test_the_opener_goes_without_waiting(cellar):
    client, raids, _ = cellar
    await act(client, 42, action="open")
    lobby = raids.lobby_of_user(42)
    _, joined = await act(client, 43, action="join", lobby_id=lobby.id)
    assert joined["raid"] is None  # гонга ещё не было

    status, body = await act(client, 42, action="go")

    assert status == 200
    assert body["raid"] is not None and len(body["raid"]["party"]) == 2


async def test_only_the_opener_goes_without_waiting(cellar):
    client, raids, _ = cellar
    await act(client, 42, action="open")
    lobby = raids.lobby_of_user(42)
    await act(client, 43, action="join", lobby_id=lobby.id)

    status, error = await act(client, 43, action="go")

    assert status == 409
    assert "кто его собрал" in error["error"]
    assert raids.raid_of_user(42) is None


# ---------- сам рейд ----------


async def test_a_turn_is_sent_as_one_move(cellar):
    """Кнопка «Вперёд!» шлёт удар и блок разом — как в бою."""
    client, raids, _ = cellar
    await start(client, raids)
    before = raids.raid_of_user(42).enemies[BOSS_ID].hp

    status, body = await act(client, 42, action="turn", attack="head", block="belt")

    assert status == 200
    raid = body["raid"]
    assert raid["acted"] is True
    assert raid["boss"]["hp"] <= before
    # соперник ещё думает: волна не закрыта
    assert [row["acted"] for row in raid["party"]] == [True, False]


async def test_half_a_turn_is_refused(cellar):
    client, raids, _ = cellar
    await start(client, raids)

    status, body = await act(client, 42, action="turn", attack="head")

    assert status == 409
    assert "и удар, и блок" in body["error"]
    assert 42 not in raids.raid_of_user(42).acted


async def test_the_log_says_who_hit_where(cellar):
    client, raids, _ = cellar
    await start(client, raids)

    await act(client, 42, action="turn", attack="head", block="belt")
    turn = (await state(client, 42))["raid"]["log"][0]

    assert turn["lines"], "судья промолчал"
    mine = next(s for s in turn["strikes"] if s["attacker_id"] == 42)
    assert (mine["zone"], mine["zone_title"]) == ("head", "Голова")
    assert any(s["attacker_id"] == BOSS_ID for s in turn["strikes"])


async def test_a_stranger_sees_nothing_and_cannot_press(cellar):
    client, raids, _ = cellar
    await start(client, raids)

    body = await state(client, 44)
    assert body["raid"] is None

    status, error = await act(client, 44, action="turn", attack="head", block="belt")
    assert status == 409
    assert "не в рейде" in error["error"]


async def test_the_result_holds_the_screen_until_it_is_closed(cellar):
    client, raids, _ = cellar
    await start(client, raids)
    session = raids.raid_of_user(42)
    for enemy in session.enemies.values():
        enemy.hp = 1

    await act(client, 42, action="turn", attack="head", block="belt")

    raid = (await state(client, 42))["raid"]
    assert raid["finished"] is True
    summary = "\n".join(raid["summary"])
    assert "Противник повержен" in summary and "Кто сколько набил" in summary
    assert "<b>" not in summary

    status, after = await act(client, 42, action="done")

    assert status == 200 and after["raid"] is None


async def test_the_history_of_raids_is_open_to_read(cellar):
    client, raids, db = cellar
    await start(client, raids)
    session = raids.raid_of_user(42)
    for enemy in session.enemies.values():
        enemy.hp = 1
    await act(client, 42, action="turn", attack="head", block="belt")

    response = await client.get("/api/raids?user_id=42", headers=headers(43))
    body = await response.json()

    assert response.status == 200
    row = body["raids"][0]
    assert row["boss"] == CELLAR_BOSS.title
    # В списке боёв важно не «босс повержен», а что вышло у тебя
    assert row["result"] == "win" and row["result_title"] == "Победа"
    assert row["caption"] == f"Победа (с Марла) — {CELLAR_RAID.title}"
    assert row["verdict"] == "Противник повержен"
    assert row["damage"] > 0 and row["waves"] == 1


async def test_a_raid_lands_in_the_list_of_fights(cellar):
    """Рейд стоит в статистике рядом с дуэлями и читается так же."""
    client, raids, db = cellar
    await start(client, raids)
    raids.raid_of_user(42).enemies[BOSS_ID].hp = 1
    await act(client, 42, action="turn", attack="head", block="belt")

    response = await client.get("/api/history?user_id=42", headers=headers(42))
    body = await response.json()

    row = body["days"][0]["fights"][0]
    assert row["kind"] == "raid"
    assert row["caption"] == f"Победа (с Марла) — {CELLAR_RAID.title}"
    assert row["waves"] == 1 and row["damage"] > 0
    # В списке рейд стоит вместе с дуэлями, а в счёте — отдельно от них
    assert body["total"] == 1
    assert body["raids"] == {"wins": 1, "total": 1}
    assert body["counts"] == {"win": 0, "loss": 0, "draw": 0}


async def test_the_boss_card_comes_with_the_section(cellar):
    """Кнопка «i» рисуется по тому, что пришло вместе с разделом."""
    client, raids, _ = cellar

    idle = (await state(client, 42))["boss"]

    assert idle["live"] is False
    assert idle["title"] == CELLAR_BOSS.title
    assert idle["level"] > 0 and idle["max_hp"] > 0
    assert idle["weapon"] == "Кувалда Босса"
    # Тринадцать клеток: девять по одежде с оружием, цепь и три перстня
    assert len(idle["kit"]) == 13
    assert idle["combat"]["resist"] > 0

    await start(client, raids)
    live = (await state(client, 42))["boss"]

    assert live["live"] is True
    assert live["level"] == raids.raid_of_user(42).enemies[BOSS_ID].level


async def test_the_boss_stands_in_slots_like_a_fighter(cellar):
    """Кукла босса собирается тем же payload, что и карточка бойца."""
    client, _, _ = cellar

    boss = (await state(client, 42))["boss"]

    # Портрет без фона и из папки образов: в рамке он ложится на тот же
    # студийный серый, что и образ бойца
    assert boss["avatar"]["url"].endswith("avatars/boss_transparent.png")
    left = boss["slots"]["left"]
    right = boss["slots"]["right"]
    assert [row["slot"] for row in left] == [
        "head", "necklace", "weapon", "jacket", "belt"
    ]
    assert [row["slot"] for row in right] == [
        "gloves", "ring_right", "ring_middle", "ring_left",
        "offhand", "pants", "boots",
    ]
    # Пустых клеток у босса нет вовсе: с рейдовыми украшениями на нём и
    # цепь, и три перстня — перстень у него один на все три клетки
    for row in left + right:
        assert row["item"], row["slot"]
    rings = [row for row in right if row["slot"].startswith("ring_")]
    assert {row["item"]["title"] for row in rings} == {"Перстень Босса"}
    assert next(
        row for row in left if row["slot"] == "necklace"
    )["item"]["title"] == "Цепь Босса"
    assert all(row["placeholder_image"] for row in left + right)
    assert next(row for row in left if row["slot"] == "weapon")["item"]["title"] == (
        "Кувалда Босса"
    )


# ---------- отсчёт на карте ----------


async def test_the_map_brings_the_raid_countdown(cellar):
    """Плашки под вывесками считает сервер: ему видна и база."""
    client, raids, db = cellar

    response = await client.get("/api/map", headers=headers(42))
    body = await response.json()

    assert response.status == 200
    # рейды в этих тестах открыты круглосуточно — значит, идут
    plate = body["raids"]["casino"]
    assert plate["state"] == "open"
    assert plate["text"] == "Рейд закончится через"
    assert plate["seconds_left"] > 0
    # и у стадиона своя плашка: расписания у домов разные
    assert body["raids"]["stadium"]["state"] == "open"


async def test_the_plate_lights_up_an_hour_before_and_goes_out_after(db):
    """Синяя за час до окна, жёлтая в окне, зелёная тому, кто своё взял."""
    from datetime import date, datetime

    from bot.game.raid import MOSCOW, RAID_SOON, WINDOW_HOURS, slots_on
    from bot.webapp.raid import plate_payload

    raids = make_service(DuelBot(), db, raid_any_time=False)
    player = make_player(42, "Тайлер")
    await db.save_player(player)

    day = date(2026, 9, 8)
    opens = slots_on(day)[0]
    start = int(datetime(2026, 9, 8, opens, tzinfo=MOSCOW).timestamp())

    # задолго до окна карта о рейде молчит
    far = await plate_payload(player, raids, start - RAID_SOON - 60)
    assert far["state"] == ""

    soon = await plate_payload(player, raids, start - 34 * 60)
    assert soon["state"] == "soon" and soon["text"] == "Рейд начнётся через"
    assert soon["seconds_left"] == 34 * 60

    going = await plate_payload(player, raids, start + 60)
    assert going["state"] == "open" and going["text"] == "Рейд закончится через"
    assert going["seconds_left"] == WINDOW_HOURS * 3600 - 60

    # взял своё — вместо часов «Рейд завершён»
    await db.close_raid_window(player.user_id, start)
    done = await plate_payload(player, raids, start + 60)
    assert done == {"state": "done", "text": "Рейд завершён", "seconds_left": 0}


# ---------- аналитик в подвале ----------


async def make_pro(db, user_id: int = 42) -> None:
    """Выдать бойцу подписку: аналитик — её умение, а не общее."""
    from bot.game.health import now_ts

    player = await db.get_player(user_id)
    player.pro_until = now_ts() + 30 * 24 * 3600
    await db.save_player(player)


async def test_the_analyst_reads_the_boss_for_a_subscriber(cellar):
    """Подписчику аналитик говорит, куда бить и что закрывать."""
    client, raids, db = cellar
    await make_pro(db)
    await start(client, raids)

    scout = (await state(client, 42))["raid"]["scout"]

    assert CELLAR_BOSS.title in scout["title"]
    assert CELLAR_BOSS.manner in scout["title"]
    # Совет — одно действие и одно число, а не два абзаца с процентами
    assert scout["attack_tip"]["move"] and scout["attack_tip"]["why"]
    assert scout["block_tip"]["move"] and scout["block_tip"]["why"]
    # Разбор при этом остаётся: по нему видно, откуда совет взялся
    assert scout["attack"] and scout["block"]


async def test_the_advice_points_where_the_dice_actually_go(cellar):
    """Совет посчитан по тем же числам, по которым босс кидает кости.

    Это и есть всё умение: аналитик не угадывает, он читает характер.
    Поэтому сверяемся не со словами, а с самими костями — гоняем их и
    смотрим, туда ли зовёт совет.
    """
    import random
    from collections import Counter

    from bot.game.raid import boss_action

    client, raids, db = cellar
    await make_pro(db)
    await start(client, raids)
    scout = (await state(client, 42))["raid"]["scout"]

    rng = random.Random(9)
    session = raids.raid_of_user(42)
    enemy = session.enemies[BOSS_ID]
    guarded: Counter = Counter()
    swung: Counter = Counter()
    rolls = 4000
    for _ in range(rolls):
        # Тот же характер, что у волны: стойку босс меняет каждую волну,
        # и аналитик читает здешнюю, а не «вообще»
        action = boss_action(enemy, rng, session.temper_of(BOSS_ID))
        guarded.update(zone.value for zone in action.block)
        swung.update(zone.value for zone in action.attacks if zone)

    # Бить советуют туда, где он реже всего держит защиту
    loosest = min(guarded, key=lambda code: guarded[code])
    assert ZONE_WORDS[loosest] in scout["attack_tip"]["move"], scout["attack_tip"]

    # Закрывать — то, куда он бьёт чаще всего
    top = [code for code, _ in swung.most_common(2)]
    covered = [code for code in ZONE_WORDS if ZONE_WORDS[code] in scout["block_tip"]["move"]]
    assert set(top) <= set(covered), (scout["block_tip"], swung)


async def test_without_a_subscription_the_boss_keeps_his_habits(cellar):
    """Без подписки аналитика нет — ни в рейде, ни где-либо ещё."""
    client, raids, db = cellar
    await start(client, raids)

    body = await state(client, 42)

    assert body["raid"]["scout"] is None


async def test_the_analyst_waits_for_the_gong(cellar):
    """В лобби разбирать нечего: босс ещё не вышел."""
    client, raids, db = cellar
    await make_pro(db)
    await act(client, 42, action="open")

    body = await state(client, 42)

    assert "scout" not in body
    assert "scout" not in (body.get("lobby") or {})


# ---------- час, который назначил город ----------


async def test_the_panel_shows_the_hour_the_mayor_named(cellar):
    """Расписание на панели — то, по которому пустят.

    Час начала твёрдых рейдов назначает мэр города. Панель и дверь
    обязаны читать одно число: иначе игрок собирается к шести, потому
    что так написано, и упирается в закрытый стадион.
    """
    from bot.city_service import set_price
    from bot.game.city import RAID_HOUR
    from bot.game.health import now_ts

    client, _, db = cellar
    moment = now_ts()
    mayor = make_player(99, "Мэр")
    await db.save_player(mayor)
    await db.seat_mayor(mayor.user_id, moment, "")
    await set_price(db, mayor, RAID_HOUR, 9, moment)

    fan = await db.get_player(43)
    fan.location = "stadium"
    await db.save_player(fan)

    body = await state(client, 43)
    assert body["kind"]["schedule"] == (
        "по средам и субботам с 09:00 до 15:00 мск"
    )
    assert "с 09:00 до 15:00" in body["gate"]["schedule"]
    # А подвал остался на жребии: его расписание называется «сегодня»
    assert (await state(client, 42))["kind"]["schedule"].startswith("сегодня")


# ---------- сцена рейда ----------


async def test_the_raid_tells_the_scene_which_figures_to_draw(cellar):
    """В выдаче рейда есть папки образов: и свои, и противника.

    Без них сцене нечего грузить, и она не открывается вовсе — панель
    остаётся табло. Поэтому поле обязано приезжать с обеих сторон: у
    бойца оно считается тем же разбором, что в дуэли, у противника —
    по тому, кем он пришёл в бой.
    """
    client, raids, _ = cellar
    body = await start(client, raids)

    raid = body["raid"]
    me = next(one for one in raid["party"] if one["you"])
    assert me["art_line"], "у бойца своя папка образов"
    assert raid["boss"]["art_line"] == "cellar_boss"
    assert all(one["art_line"] == "cellar_boss" for one in raid["gang"])
    # Номер противника отрицательный: он не игрок, и сцена находит его
    # в журнале по этому же номеру
    assert raid["boss"]["number"] == BOSS_ID


async def test_the_scene_finds_its_turns_by_the_same_numbers(cellar):
    """Размен в журнале записан теми же номерами, что стоят на табло.

    По ним сцена и разбирает, чей это был удар: свой номер — слева,
    номер противника — справа. Разойдись они — сцена не нашла бы в
    журнале ни одного своего размена и осталась бы пустой.
    """
    client, raids, _ = cellar
    await start(client, raids)
    await act(client, 42, action="turn", attack="head", block="head")
    await act(client, 43, action="turn", attack="head", block="head")

    raid = (await state(client, 42))["raid"]
    mine = [
        turn for turn in raid["log"]
        if str(42) in (turn.get("hp_after") or {})
    ]

    assert mine, "свой размен в журнале есть"
    first = mine[0]
    assert str(BOSS_ID) in first["hp_after"], "и противник в нём тот же"
    assert {strike["attacker_id"] for strike in first["strikes"]} <= {42, BOSS_ID}
    # Здоровье до удара тоже есть: с него сцена и начинает показ
    assert str(42) in first["hp_before"]
