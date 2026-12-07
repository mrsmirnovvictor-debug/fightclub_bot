"""Бои в мини-аппе: тот же сервис, второй пульт.

Правил здесь нет ни одной строчки — ходы считает `DuelService`. Тесты
следят за тем, что апп видит то же состояние, что и ветка, и что бой без
чата ведёт себя так же, как бой в группе.
"""

import pytest
from aiohttp.test_utils import TestClient, TestServer

from bot.config import Config
from bot.game.classes import Stats
from bot.game.modes import FightMode
from bot.game.trainer import LEVEL_GAP
from bot.models import Player
from bot.webapp.server import create_app
from tests.test_duel_flow import FakeBot as DuelBot, make_service
from tests.test_webapp import FakeBot, TOKEN, make_init_data

CHAT_ID = -1001
THREAD_ID = 7


def make_player(user_id: int, nickname: str, class_code: str = "warrior") -> Player:
    stats = Stats(strength=10, agility=8, intuition=6, endurance=10)
    return Player(
        user_id=user_id,
        nickname=nickname,
        class_code=class_code,
        level=3,
        **stats.as_dict(),
    )


def headers(user_id: int) -> dict:
    return {"X-Telegram-Init-Data": make_init_data(user_id=user_id)}


@pytest.fixture
async def arena(db):
    """Мини-апп и сервис боёв, поднятые на одной базе."""
    duels = make_service(DuelBot(), db)
    config = Config(bot_token=TOKEN, webapp_url="https://club.example")
    for user_id, nickname in ((42, "Тайлер"), (43, "Марла")):
        await db.save_player(make_player(user_id, nickname))
    app = create_app(FakeBot(), db, config, duels=duels)
    async with TestClient(TestServer(app)) as client:
        yield client, duels, db
    await duels.shutdown()


async def state(client, user_id: int) -> dict:
    response = await client.get("/api/fights", headers=headers(user_id))
    assert response.status == 200
    return await response.json()


def live(body: dict) -> list[dict]:
    """Вызовы живых бойцов из ответа вкладки.

    Тренер и свои бойцы приезжают тем же ответом, но своим списком —
    «Тренировки»: это бои против города, и среди живых заявок им не
    место. Отбор остаётся на случай, если в заявки опять попадёт NPC.
    """
    return [row for row in body["challenges"] if not row.get("npc")]


async def act(client, user_id: int, **payload) -> tuple[int, dict]:
    response = await client.post("/api/fight", json=payload, headers=headers(user_id))
    return response.status, await response.json()


async def start_fight(client, duels, mode: str = "fist") -> dict:
    """Вызов, приём и гонг: выйти на ринг решает тот, кто звал."""
    await act(client, 42, action="open", mode=mode)
    await act(client, 43, action="join", challenge_id=duels.open_challenges()[0].id)
    _, body = await act(client, 42, action="go")
    return body["duel"]


# ---------- вызов и приём ----------


async def test_a_fight_is_opened_and_joined_without_leaving_the_app(arena):
    client, duels, _ = arena

    status, mine = await act(client, 42, action="open", mode="armed")
    assert status == 200
    assert mine["challenge"]["mine"]
    assert mine["challenge"]["mode"]["code"] == "armed"
    assert mine["duel"] is None

    # соперник видит вызов в общем списке
    theirs = await state(client, 43)
    assert [row["id"] for row in live(theirs)] == [mine["challenge"]["id"]]
    assert live(theirs)[0]["challenger"]["name"] == "Тайлер"

    status, joined = await act(
        client, 43, action="join", challenge_id=mine["challenge"]["id"]
    )
    assert status == 200
    duel = joined["duel"]
    # Соперник вышел, но гонга ещё не было: слово за тем, кто звал
    assert duel is not None and duel["in_app"] and duel["started"] is False
    assert {row["name"] for row in duel["fighters"]} == {"Тайлер", "Марла"}

    status, gong = await act(client, 42, action="go")
    assert status == 200
    assert gong["duel"]["started"]
    assert gong["duel"]["round"] == 1 and gong["duel"]["turn"] == 1


async def test_your_own_challenge_is_not_offered_back_to_you(arena):
    client, _, _ = arena
    await act(client, 42, action="open", mode="fist")

    mine = await state(client, 42)

    assert live(mine) == []  # принимать свой вызов нечего
    assert mine["challenge"]["mine"]


async def test_a_challenge_can_be_withdrawn(arena):
    client, duels, _ = arena
    await act(client, 42, action="open", mode="fist")

    status, after = await act(client, 42, action="cancel")

    assert status == 200
    assert after["challenge"] is None
    assert duels.challenge_of_user(42) is None


async def test_a_fight_in_the_app_never_touches_a_chat(arena):
    """У боя из аппа нет ветки: судья не говорит вслух, потому что некому."""
    client, duels, _ = arena
    bot = duels.bot

    await start_fight(client, duels)

    duel = duels.duel_of_user(42)
    assert duel.in_app and duel.chat_id is None
    assert bot.sent == [] and bot.edits == []


# ---------- сам бой ----------


async def fight_pair(client, duels) -> dict:
    return await start_fight(client, duels)


async def test_a_turn_resolves_as_soon_as_both_have_chosen(arena):
    client, duels, _ = arena
    await fight_pair(client, duels)

    await act(client, 42, action="attack", zone="head")
    _, half = await act(client, 42, action="block", zone="legs")
    assert half["duel"]["round"] == 1 and half["duel"]["turn"] == 1
    assert [row["ready"] for row in half["duel"]["fighters"]] == [True, False]

    await act(client, 43, action="attack", zone="belly")
    _, done = await act(client, 43, action="block", zone="chest")

    # ход посчитан сразу: ни таймера, ни паузы между раундами в аппе нет
    assert done["duel"]["turn"] == 2
    assert len(done["duel"]["log"]) == 1
    assert done["duel"]["resting"] is False


async def test_the_app_shows_what_you_have_already_pressed(arena):
    client, duels, _ = arena
    await fight_pair(client, duels)

    await act(client, 42, action="attack", zone="belt")
    mine = await state(client, 42)

    chosen = mine["duel"]["chosen"]
    assert (chosen["attack"], chosen["block"]) == ("belt", None)
    assert chosen["attacks"] == {"0": "belt"}  # рука одна — один удар
    # соперник своего выбора не видит — только то, что боец готов
    theirs = (await state(client, 43))["duel"]["chosen"]
    assert (theirs["attack"], theirs["block"], theirs["attacks"]) == (None, None, {})


async def test_the_log_says_who_hit_where(arena):
    """Ради этого лог и нужен: видно, куда бил каждый в свой ход."""
    client, duels, _ = arena
    await fight_pair(client, duels)

    for user_id, zone, block in ((42, "head", "legs"), (43, "belly", "chest")):
        await act(client, user_id, action="attack", zone=zone)
        await act(client, user_id, action="block", zone=block)

    turn = (await state(client, 42))["duel"]["log"][0]

    assert (turn["round"], turn["turn"], turn["number"]) == (1, 1, 1)
    mine = next(s for s in turn["strikes"] if s["attacker_id"] == 42)
    assert (mine["zone"], mine["zone_title"]) == ("head", "Голова")
    assert mine["emoji"] and mine["title"]
    assert next(s for s in turn["strikes"] if s["attacker_id"] == 43)["zone"] == "belly"


async def test_the_buttons_are_the_same_five_zones_as_in_the_chat(arena):
    client, _, _ = arena

    body = await state(client, 42)

    assert [row["title"] for row in body["attacks"]] == [
        "Голова", "Корпус", "Живот", "Пояс", "Ноги"
    ]
    # В карточке надпись короче, чем в ветке: столбцов до трёх, и «Голова +
    # Корпус» на телефоне переносится. Полная — в подсказке
    assert [row["title"] for row in body["blocks"]] == [
        "Голова+Корпус",
        "Корпус+Живот",
        "Живот+Пояс",
        "Пояс+Ноги",
        "Ноги+Голова",
    ]
    assert body["blocks"][0]["hint"] == "Голова + Корпус"
    assert [row["code"] for row in body["modes"]] == [m.value for m in FightMode]


# ---------- апп как второй пульт ----------


async def test_a_fight_started_in_the_group_shows_up_in_the_app(arena):
    """Тот же бой: начали в ветке, продолжили в аппе."""
    client, duels, db = arena
    session = await duels.start_duel(
        CHAT_ID, THREAD_ID, await db.get_player(42), await db.get_player(43)
    )

    body = await state(client, 42)

    assert body["duel"]["id"] == session.id
    assert body["duel"]["in_app"] is False
    assert body["duel"]["yours"] is True

    # и нажатие из аппа доходит до того же боя
    await act(client, 42, action="attack", zone="chest")
    assert session.choice_of(42).attack.value == "chest"


async def test_a_stranger_sees_the_fight_but_cannot_press(arena):
    client, duels, db = arena
    await db.save_player(make_player(44, "Зевака"))
    await duels.start_duel(
        CHAT_ID, THREAD_ID, await db.get_player(42), await db.get_player(43)
    )

    body = await state(client, 44)
    assert body["duel"] is None  # чужой бой на вкладке не показывается

    status, error = await act(client, 44, action="attack", zone="head")
    assert status == 409
    assert "не на ринге" in error["error"]


async def test_a_busy_fighter_cannot_open_a_second_challenge(arena):
    client, duels, db = arena
    await duels.start_duel(
        CHAT_ID, THREAD_ID, await db.get_player(42), await db.get_player(43)
    )

    status, error = await act(client, 42, action="open", mode="fist")

    assert status == 409
    assert error["error"]


async def test_a_character_is_required_to_open_the_tab(arena):
    client, _, _ = arena

    response = await client.get("/api/fights", headers=headers(999))

    assert response.status == 404


# ---------- бой доигрывается и ложится в историю ----------


async def fight_to_the_end(duels, session) -> None:
    """Отбоксировать бой целиком: обе стороны честно выбирают."""
    zones = ["head", "chest", "belly", "belt", "legs"]
    for turn in range(30):
        if duels.duel_of_user(session.order[0]) is None:
            return
        for index, user_id in enumerate(session.order):
            await duels.handle_choice(
                session.id, user_id, "attack", zones[(turn + index) % 5]
            )
            await duels.handle_choice(
                session.id, user_id, "block", zones[(turn + index + 1) % 5]
            )
    raise AssertionError("бой не закончился")


async def test_a_fight_in_the_app_survives_to_the_final_gong(arena):
    """Бой без ветки доигрывается и записывается: chat_id может быть пустым.

    Раньше запись боя падала на NOT NULL: у боя из мини-аппа ветки нет, а
    колонка её требовала. Один ход этого не показывал — падало на финише.
    """
    client, duels, db = arena
    await start_fight(client, duels, "fist")
    session = duels.duel_of_user(42)

    await fight_to_the_end(duels, session)

    fights = await db.fights_of(42)
    assert len(fights) == 1
    assert fights[0]["chat_id"] is None
    assert fights[0]["rounds"] >= 1


async def test_the_log_of_a_finished_fight_lands_in_the_database(arena):
    """Разбор по ходам переживает конец боя: по нему и строится история."""
    client, duels, db = arena
    await start_fight(client, duels, "fist")
    session = duels.duel_of_user(42)
    await fight_to_the_end(duels, session)

    fight = (await db.fights_of(42))[0]
    log = await db.duel_log(fight["id"])

    assert len(log) == fight["rounds"]
    assert [turn["number"] for turn in log] == list(range(1, len(log) + 1))
    first = log[0]
    assert first["round"] == 1 and first["turn"] == 1
    assert {strike["attacker_id"] for strike in first["strikes"]} == {42, 43}
    assert all(strike["zone"] for strike in first["strikes"])


# ---------- история ----------


async def history(client, user_id: int, viewer: int | None = None) -> dict:
    response = await client.get(
        f"/api/history?user_id={user_id}", headers=headers(viewer or user_id)
    )
    assert response.status == 200
    return await response.json()


async def heal(db) -> None:
    """Залечить обоих: после боя здоровья не хватает на следующий."""
    for user_id in (42, 43):
        player = await db.get_player(user_id)
        player.set_hp(player.max_hp)
        await db.save_player(player)


async def test_the_history_lists_fights_newest_first_grouped_by_day(arena):
    client, duels, db = arena
    for _ in range(2):
        await heal(db)
        await start_fight(client, duels)
        await fight_to_the_end(duels, duels.duel_of_user(42))

    body = await history(client, 42)

    assert body["total"] == 2
    assert body["name"] == "Тайлер"
    assert len(body["days"]) == 1  # оба боя сегодня
    ids = [fight["id"] for fight in body["days"][0]["fights"]]
    assert ids == sorted(ids, reverse=True)  # свежий сверху
    assert sum(body["counts"].values()) == 2


async def test_every_row_says_who_and_how_it_ended(arena):
    client, duels, db = arena
    await start_fight(client, duels, "armed")
    await fight_to_the_end(duels, duels.duel_of_user(42))

    mine = (await history(client, 42))["days"][0]["fights"][0]
    theirs = (await history(client, 43))["days"][0]["fights"][0]

    assert mine["rival"] == "Марла" and theirs["rival"] == "Тайлер"
    assert mine["mode"]["code"] == "armed"
    assert mine["in_app"] is True
    # один и тот же бой, но исход у каждого свой
    assert {mine["result"], theirs["result"]} in ({"win", "loss"}, {"draw"})
    assert mine["result_title"] and mine["emoji"]


async def test_a_fight_opens_into_a_turn_by_turn_log(arena):
    """Провалиться в бой: видно, куда бил каждый в свой ход."""
    client, duels, db = arena
    await start_fight(client, duels, "fist")
    await fight_to_the_end(duels, duels.duel_of_user(42))
    fight_id = (await history(client, 42))["days"][0]["fights"][0]["id"]

    response = await client.get(f"/api/fight/{fight_id}", headers=headers(42))
    body = await response.json()

    assert response.status == 200
    assert body["has_log"]
    assert body["names"]["42"] == "Тайлер" and body["names"]["43"] == "Марла"
    assert [side["you"] for side in body["sides"]] == [True, False]
    turn = body["turns"][0]
    assert (turn["round"], turn["turn"]) == (1, 1)
    for strike in turn["strikes"]:
        assert strike["zone_title"] and strike["zone_where"]
        assert strike["emoji"] and strike["title"]


async def test_the_history_of_a_stranger_is_open_to_read(arena):
    """Чужую статистику смотреть можно: клуб на то и клуб."""
    client, duels, db = arena
    await start_fight(client, duels, "fist")
    await fight_to_the_end(duels, duels.duel_of_user(42))

    body = await history(client, 43, viewer=42)

    assert body["name"] == "Марла"
    assert body["total"] == 1
    assert body["days"][0]["fights"][0]["rival"] == "Тайлер"


async def test_a_fight_from_before_the_log_shows_no_turns(arena):
    """Старые бои писались одним итогом — экран честно говорит, что лога нет."""
    client, _, db = arena
    fight_id = await db.add_duel(
        chat_id=-1001,
        thread_id=7,
        challenger_id=42,
        opponent_id=43,
        winner_id=42,
        rounds=4,
        end_reason="ko",
    )

    response = await client.get(f"/api/fight/{fight_id}", headers=headers(42))
    body = await response.json()

    assert response.status == 200
    assert body["has_log"] is False and body["turns"] == []
    assert body["fight"]["result"] == "win"
    assert body["fight"]["in_app"] is False


async def test_history_of_nobody_is_a_clean_refusal(arena):
    client, _, _ = arena

    response = await client.get("/api/history?user_id=999", headers=headers(42))

    assert response.status == 404
    assert "нет" in (await response.json())["error"]


# ---------- судья говорит одно и то же ----------


async def test_the_app_hears_the_same_words_as_the_thread(db):
    """Комментарий судьи в аппе — тот же, что ушёл в ветку, слово в слово.

    Формулировку судья выбирает броском: собери разбор второй раз — и про
    тот же удар получишь другие слова. Поэтому они собираются один раз.
    """
    from bot.game.narrator import plain
    from tests.test_duel_flow import (
        CHAT_ID, THREAD_ID, make_player as duel_player, make_service, play_round,
    )

    bot = DuelBot()
    duels = make_service(bot, db)
    await db.save_player(duel_player(1, "Тайлер", "warrior"))
    await db.save_player(duel_player(2, "Марла", "rogue"))
    session = await duels.start_duel(
        CHAT_ID, THREAD_ID, await db.get_player(1), await db.get_player(2)
    )

    await play_round(duels, session)

    said = session.rounds[0]["lines"]
    thread = next(text for text in bot.log if text.startswith("<b>⚔️ Раунд"))
    assert said, "судья промолчал"
    for line in said:
        assert line in plain(thread), f"в ветке этих слов не было: {line}"
    await duels.shutdown()


async def test_the_words_survive_the_end_of_the_fight(arena):
    """Те же слова поднимаются из базы, когда бой давно кончился."""
    client, duels, db = arena
    await start_fight(client, duels, "fist")
    session = duels.duel_of_user(42)
    live = list(session.rounds)
    await fight_to_the_end(duels, session)

    stored = await db.duel_log((await db.fights_of(42))[0]["id"])

    assert [turn["lines"] for turn in stored][: len(live)] == [
        turn["lines"] for turn in live
    ]
    assert all(turn["lines"] for turn in stored)


async def test_a_turn_is_sent_as_one_move(arena):
    """Кнопка «Вперёд!» шлёт удар и блок разом."""
    client, duels, _ = arena
    await start_fight(client, duels, "fist")

    status, body = await act(client, 42, action="turn", attack="head", block="belt")

    assert status == 200
    chosen = body["duel"]["chosen"]
    assert (chosen["attack"], chosen["block"]) == ("head", "belt")
    assert [row["ready"] for row in body["duel"]["fighters"]] == [True, False]


async def test_half_a_turn_is_refused(arena):
    """Ход целиком — значит целиком: без блока судья его не берёт."""
    client, duels, _ = arena
    await start_fight(client, duels, "fist")

    status, body = await act(client, 42, action="turn", attack="head")

    assert status == 409
    assert "и удар, и блок" in body["error"]
    assert duels.duel_of_user(42).choice_of(42).attack is None


# ---------- гонг даёт тот, кто звал ----------


async def test_the_gong_is_given_by_the_one_who_called(arena):
    """Соперник вышел — бой ждёт: начинать или нет, решает вызвавший."""
    client, duels, _ = arena
    await act(client, 42, action="open", mode="fist")
    await act(client, 43, action="join", challenge_id=duels.open_challenges()[0].id)

    status, refused = await act(client, 43, action="go")

    assert status == 409 and refused["error"]
    assert duels.duel_of_user(42).started is False

    status, gong = await act(client, 42, action="go")

    assert status == 200 and gong["duel"]["started"]
    assert gong["duel"]["yours_to_start"] is True
    assert (await state(client, 43))["duel"]["yours_to_start"] is False


async def test_the_standoff_can_be_walked_away_from(arena):
    """Из стойки можно уйти — ринг снова свободен для обоих."""
    client, duels, _ = arena
    await act(client, 42, action="open", mode="fist")
    await act(client, 43, action="join", challenge_id=duels.open_challenges()[0].id)

    status, after = await act(client, 43, action="back")

    assert status == 200
    assert after["duel"] is None and after["challenge"] is None
    assert duels.duel_of_user(42) is None
    assert not duels.is_busy(42) and not duels.is_busy(43)


# ---------- итог боя ----------


async def test_the_result_holds_the_screen_until_it_is_closed(arena):
    """Бой кончился — итог остаётся на экране: прочитать его больше негде."""
    client, duels, _ = arena
    await start_fight(client, duels)
    await fight_to_the_end(duels, duels.duel_of_user(42))

    body = await state(client, 42)
    duel = body["duel"]

    assert duel["finished"] is True
    summary = "\n".join(duel["summary"])
    assert "📊 Итоги" in summary
    assert "Нанесено урона" in summary and "рейтинг" in summary
    assert "<b>" not in summary  # разметка на экране ни к чему
    # соперник видит тот же итог
    assert (await state(client, 43))["duel"]["finished"] is True

    status, after = await act(client, 42, action="done")

    assert status == 200 and after["duel"] is None
    assert (await state(client, 43))["duel"]["finished"] is True


async def test_a_new_challenge_clears_the_old_result(arena):
    """Позвал драться снова — старый итог с экрана уходит сам."""
    client, duels, db = arena
    await start_fight(client, duels)
    await fight_to_the_end(duels, duels.duel_of_user(42))
    await heal(db)

    status, body = await act(client, 42, action="open", mode="fist")

    assert status == 200
    assert body["duel"] is None and body["challenge"]["mine"]


async def test_fights_from_before_the_sides_table_come_back(arena):
    """История начиналась с первого боя новой версии — старые бои вернулись.

    Бои в базе лежали и раньше, но выбирать их было не по кому: таблицы
    сторон тогда не было. Миграция дописывает стороны по самим боям.
    """
    client, _, db = arena
    fight_id = await db.add_duel(
        chat_id=CHAT_ID,
        thread_id=THREAD_ID,
        challenger_id=42,
        opponent_id=43,
        winner_id=42,
        rounds=4,
        end_reason="ko",
    )
    # база, написанная до появления сторон
    await db.conn.execute("DELETE FROM duel_sides")
    await db.conn.commit()
    assert await db.fights_of(42) == []

    await db._migrate()

    assert [row["id"] for row in await db.fights_of(42)] == [fight_id]
    assert [row["id"] for row in await db.fights_of(43)] == [fight_id]
    assert (await history(client, 42))["total"] == 1


# ---------- аналитик подписчика ----------


def rival_log(rival_id: int, foe_id: int = 99) -> list[dict]:
    """Бой соперника из прошлого: он бьёт в голову и закрывает пояс с ногами."""
    return [
        {
            "number": number,
            "strikes": [
                {"attacker_id": foe_id, "defender_id": rival_id, "zone": "chest",
                 "outcome": "block", "block": ["belt", "legs"]},
                {"attacker_id": rival_id, "defender_id": foe_id, "zone": "head",
                 "outcome": "hit", "block": ["head", "chest"]},
            ],
        }
        for number in range(1, 4)
    ]


async def make_pro(db, user_id: int) -> None:
    from bot.game.pro import DAY

    player = await db.get_player(user_id)
    player.extend_pro(DAY)
    await db.save_player(player)


async def past_fights(db, rival_id: int, count: int = 3) -> None:
    for _ in range(count):
        await db.add_duel(
            chat_id=None, thread_id=None, challenger_id=rival_id, opponent_id=99,
            winner_id=rival_id, rounds=3, end_reason="ko", log=rival_log(rival_id),
        )


async def test_the_analyst_comes_with_the_subscription(arena):
    """Разбор соперника видит подписчик — и только он."""
    client, duels, db = arena
    await past_fights(db, 43)
    await make_pro(db, 42)

    await start_fight(client, duels)

    mine = (await state(client, 42))["duel"]["scout"]
    assert mine is not None
    assert "реже всего блокирует" in mine["attack"]
    assert "первый удар в Голову — 100%" in mine["block"]
    assert "3 боя" in mine["title"]

    # у соперника подписки нет — и разбора тоже
    assert (await state(client, 43))["duel"]["scout"] is None


async def test_the_analyst_never_sees_the_pending_move(arena):
    """Пока ход не посчитан, аналитик о нём не знает.

    Соперник нажимает кнопки — подсказка обязана остаться прежней, иначе
    подписка превращается в подглядывание.
    """
    client, duels, db = arena
    await past_fights(db, 43)
    await make_pro(db, 42)
    await start_fight(client, duels)

    before = (await state(client, 42))["duel"]["scout"]
    # бьёт в живот — зону, которой в его прошлых боях не было вовсе
    await act(client, 43, action="turn", attacks={"0": "belly"}, block="head")
    after = (await state(client, 42))["duel"]["scout"]

    assert before == after
    assert "Живот" not in after["attack"] + after["block"]


async def test_the_analyst_follows_the_fight(arena):
    """После хода подсказка меняется: она считается по следу боя."""
    client, duels, db = arena
    await past_fights(db, 43)
    await make_pro(db, 42)
    await start_fight(client, duels)

    opening = (await state(client, 42))["duel"]["scout"]
    await act(client, 43, action="turn", attacks={"0": "head"}, block="belt")
    await act(client, 42, action="turn", attacks={"0": "legs"}, block="head")

    after = (await state(client, 42))["duel"]["scout"]
    assert after != opening
    assert "В прошлом ходу" in after["block"]


# ---------- заявка Тренера ----------


def npc_row(body: dict) -> dict | None:
    """Заявка Тренера из ответа вкладки, если она там есть.

    Лежит она в «Тренировках», а не среди живых заявок: бой против
    города — это отдельный раздел клуба.
    """
    return next((row for row in body["training"] if row.get("npc")), None)


async def test_the_trainer_calls_from_the_ring_list(arena):
    """Заявка Тренера висит в списке вызовов без всяких условий.

    Её никто не бросал: она следует из состояния Тренера, и в пустом
    клубе это единственный бой, который новичку доступен. Поэтому она
    стоит первой и приходит с тем уровнем, каким Тренер выйдет.
    """
    client, _, _ = arena

    body = await state(client, 42)
    row = npc_row(body)

    assert row is not None, "Тренера на ринге нет"
    assert body["training"][0] is row, "заявка Тренера стоит не первой"
    assert row not in body["challenges"], "Тренер попал в живые заявки"
    assert row["open"] is True
    assert row["note"] == "Твой учитель, который поможет набраться опыта."
    assert row["challenger"]["name"] == "Тренер"
    # Класс — ученика, уровень — его плюс фора, и так и написано в строке
    assert row["challenger"]["level"] == 3 + LEVEL_GAP
    assert row["challenger"]["fclass"] == "Воин"
    assert row["mirror"] is True
    assert row["mode"]["code"] == "fist"
    assert row["mine"] is False and row["personal"] is False


async def test_the_lesson_starts_straight_from_the_app(arena):
    """Кнопка под заявкой выводит на ринг сразу, без гонга."""
    client, duels, _ = arena

    status, body = await act(client, 42, action="lesson")

    assert status == 200
    duel = body["duel"]
    assert duel is not None and duel["started"] is True
    assert {row["name"] for row in duel["fighters"]} == {"Тайлер", "Тренер"}
    assert duels.duel_of_user(42) is not None


async def test_the_trainer_in_the_scene_wears_his_own_line(arena):
    """Сцена боя берёт Тренеру отдельный комплект образов, не классовый."""
    client, _, _ = arena

    _, body = await act(client, 42, action="lesson")

    lines = {row["name"]: row["art_line"] for row in body["duel"]["fighters"]}
    assert lines["Тренер"] == "master", lines
    # А ученик остался при своём классе
    assert lines["Тайлер"] == "warrior"


async def test_a_busy_trainer_stays_in_the_list_with_a_word_about_it(arena):
    """Занятый Тренер не исчезает: строка остаётся, кнопка гаснет.

    Иначе заявка то появлялась бы, то исчезала, и по экрану нельзя было
    бы понять, что Тренер в клубе вообще есть.
    """
    client, _, _ = arena
    await act(client, 42, action="lesson")

    body = await state(client, 43)
    row = npc_row(body)

    assert row is not None, "занятый Тренер пропал с ринга"
    assert row["open"] is False
    assert row["note"] == "Твой учитель сейчас занят. Загляни позже."

    status, denied = await act(client, 43, action="lesson")
    assert status == 409 and "занят" in denied["error"]


async def test_above_the_fourth_level_the_trainer_is_not_shown_at_all(arena, db):
    """Старшим Тренер не нужен: вечно серой строки в списке не будет."""
    client, _, _ = arena
    grown = make_player(44, "Боб")
    grown.level = 5
    await db.save_player(grown)

    body = await state(client, 44)

    assert npc_row(body) is None, "заявка висит у того, кого Тренер не берёт"

    status, denied = await act(client, 44, action="lesson")
    assert status == 409 and "новичков" in denied["error"]


async def test_the_trainer_card_shows_the_mirror_and_not_his_own_record(arena, db):
    """Карточка Тренера — тот Тренер, который выйдет, а не запись в базе.

    Выходит он в классе смотрящего и на два уровня старше, и числа его
    собственного тела на ринге не встречаются вовсе. Показывать их
    значило бы готовить бойца не к тому бою.
    """
    from bot.game.trainer import (
        TRAINER_ID,
        body_stats,
        trainer_level,
        trainer_stats,
    )

    client, _, _ = arena
    me = await db.get_player(42)
    assert me.base_stats != body_stats(), "ученик собран как тело Тренера"
    # Кнопка ℹ️ стоит в строке заявки, а заявка заводит и запись Тренера:
    # до первого взгляда на ринг его в базе нет вовсе
    await state(client, 42)

    response = await client.get(
        f"/api/card?user_id={TRAINER_ID}", headers=headers(42)
    )
    assert response.status == 200
    card = await response.json()

    assert card["name"] == "Тренер"
    assert card["level"] == trainer_level(me.level)
    assert card["fclass"]["code"] == me.class_code
    assert card["is_self"] is False
    mine = {row["code"]: row["base"] for row in card["stats"]}
    assert mine == trainer_stats(me.class_code, card["level"]).as_dict(), mine


async def test_a_female_fighter_goes_into_the_scene_as_female(arena, db):
    """Женский боец выходит женским комплектом при любом классе.

    Тело в сцене рисовали под пол, а не под класс: выбирать папку по
    классу значило бы выпускать женщину мужским телом.
    """
    from bot.game.looks import FEMALE

    client, _, _ = arena
    her = make_player(45, "Марла", class_code="tank")
    her.gender = FEMALE
    await db.save_player(her)
    await db.save_player(make_player(46, "Боб", class_code="tank"))

    await act(client, 45, action="open", mode="fist")
    _, joined = await act(client, 46, action="join", challenge_id=1)
    _, body = await act(client, 45, action="go")

    lines = {row["name"]: row["art_line"] for row in body["duel"]["fighters"]}
    assert lines == {"Марла": "female", "Боб": "tank"}, lines


async def test_the_trainer_has_his_own_portrait_and_mark(arena, db):
    """В карточке Тренера стоит его портрет, а не образ из гардероба.

    Гардероб — товар, купить его Тренер не может, и образа у него нет
    вовсе. Значок под портретом тоже свой: класс в бою он берёт у
    ученика, и классовый значок читался бы как «он твой же боец».
    """
    from bot.game.art import TRAINER_AVATAR
    from bot.game.trainer import TRAINER_EMOJI, TRAINER_ID

    client, _, _ = arena
    await state(client, 42)

    response = await client.get(
        f"/api/card?user_id={TRAINER_ID}", headers=headers(42)
    )
    card = await response.json()

    assert card["avatar"]["url"] == TRAINER_AVATAR
    assert card["avatar"]["url"].endswith(".png"), "портрет с прозрачным фоном"
    assert card["avatar"]["emoji"] == TRAINER_EMOJI
    assert card["avatar"]["photo"] is False, "это не загруженное фото"
    assert card["avatar"]["look"] == "", "гардероб Тренеру не положен"

    # В строке заявки — тот же значок, а не значок класса ученика
    body = await state(client, 42)
    row = npc_row(body)
    assert row["challenger"]["emoji"] == TRAINER_EMOJI
    assert row["challenger"]["fclass"] == "Воин", "класс остался классом ученика"


# ---------- экран итога: только приговор и итоги ----------


async def test_the_result_screen_keeps_the_verdict_and_the_rewards_only(arena):
    """На экране итога — кто победил и что унесли. Больше ничего.

    Рассказ о последнем ударе уехал в ленту судьи, к самому удару.
    Шкалы здоровья стоят на табло того же экрана, строкой выше, и под
    итогом повторяли сами себя. Строка про отлёживание — в карточке
    бойца, где здоровье и часы до готовности и живут.
    """
    client, duels, _ = arena
    await start_fight(client, duels)
    await fight_to_the_end(duels, duels.duel_of_user(42))

    duel = (await state(client, 42))["duel"]
    summary = "\n".join(duel["summary"])

    assert "Победа" in summary, summary
    assert "📊 Итоги" in summary and "Нанесено урона" in summary
    # Шкал здоровья нет: ни «0/118», ни самих полосок
    assert "/" not in summary.split("Итоги")[0], summary
    assert "□" not in summary and "▰" not in summary
    # И ничего про отлёживание
    assert "Отлежаться" not in summary and "Отлеж" not in summary


async def test_the_end_of_the_fight_is_told_in_the_judges_feed(arena):
    """Чем бой кончился и кто его взял — последними строками ленты.

    Лента читается сверху вниз и без этих строк обрывалась ударом:
    судья замолкал ровно там, где должен был объявить победителя.
    """
    client, duels, _ = arena
    await start_fight(client, duels)
    await fight_to_the_end(duels, duels.duel_of_user(42))

    duel = (await state(client, 42))["duel"]
    last = duel["log"][-1]["lines"]

    assert any("Победа за " in one for one in last), last
    # И череп над упавшим: по ленте читают бой, а в групповом по этой
    # же строке считают, кого уже нет
    assert any("💀 Для " in one and "бой закончен" in one for one in last), last
    who = next(one for one in last if "Победа за " in one)
    winner = next(
        row["name"] for row in duel["fighters"]
        if row["user_id"] == duel["log"][-1]["winner_id"]
    )
    assert winner in who, who
    # Рассказ о нокауте в ленту не идёт: он остаётся в ветке. В ленте
    # две строки по делу, и разметки в них нет
    assert not any("больше не встанет" in one for one in last), last
    assert len(last) > len(duel["log"][-1]["strikes"])
    assert not any("<b>" in one for one in last), last


async def test_the_judges_feed_survives_into_the_history(arena, db):
    """Дописанное в ленту остаётся и в разборе старого боя."""
    client, duels, _ = arena
    await start_fight(client, duels)
    await fight_to_the_end(duels, duels.duel_of_user(42))

    rows = await db.fights_of(42)
    kept = await db.duel_log(rows[0]["id"])

    assert any("Победа за " in one for one in kept[-1]["lines"]), kept[-1]


async def test_the_screen_result_holds_no_bookkeeping(arena, db):
    """На итоге нет ни кредитов, ни апов, ни урезания за повторный бой.

    У каждого из этих чисел своё место в карточке, и под итогом они
    повторяют сами себя. Бой кончился: сколько ударил, сколько взял
    опыта, куда уехал рейтинг — и всё.
    """
    client, duels, _ = arena

    # Дерёмся дважды подряд: второй бой урезает награду, и в ветке об
    # этом сказано — а на экране этой строки быть не должно
    for _ in range(2):
        await start_fight(client, duels)
        await fight_to_the_end(duels, duels.duel_of_user(42))
        await act(client, 42, action="done")
        await act(client, 43, action="done")
        for user_id in (42, 43):
            fresh = await db.get_player(user_id)
            fresh.set_hp(fresh.max_hp)
            await db.save_player(fresh)

    await start_fight(client, duels)
    await fight_to_the_end(duels, duels.duel_of_user(42))
    summary = "\n".join((await state(client, 42))["duel"]["summary"])

    assert "Нанесено урона" in summary and "опыта" in summary
    assert "рейтинг" in summary
    for extra in ("💰", "ап:", "Свободных очков", "награда урезана", "Отлежаться"):
        assert extra not in summary, (extra, summary)


async def test_the_panel_carries_the_number_of_the_exchange(arena):
    """Номер размена приезжает своим числом, а не собирается из раундов.

    Над сценой стоит он один: раунды и удары в них считает ветка, где
    бой идёт сообщениями. Собирать его на странице из «раунда» и
    «удара» значило бы завести вторую копию правила счёта.
    """
    client, duels, _ = arena
    await start_fight(client, duels)
    session = duels.duel_of_user(42)

    first = (await state(client, 42))["duel"]
    assert first["number"] == session.round_number == 1

    # Размен целиком: обе стороны выбирают удар и блок
    for index, user_id in enumerate(session.order):
        await duels.handle_choice(session.id, user_id, "attack", "head")
        await duels.handle_choice(
            session.id, user_id, "block", "chest" if index else "belly"
        )
    second = (await state(client, 42))["duel"]
    assert second["number"] == 2, second["number"]


# ---------- спарринг со своим бойцом ----------


async def a_squad_row(db, owner_id: int, level: int = 4):
    """Боец в отряде этого игрока: строка отряда и карточка."""
    from bot.game.classes import get_class
    from bot.game.squad import npc_stats

    npc_id = await db.next_npc_id()
    stats = npc_stats(get_class("tank"), 1, level)
    npc = Player(
        user_id=npc_id, nickname="Громила", class_code="tank", level=level,
        **stats.as_dict(),
    )
    await db.save_player(npc)
    await db.add_squad(npc_id, owner_id, 1, 1, 0)
    return (await db.squad_of(owner_id))[0], npc


async def test_the_spar_stands_in_the_training_list_and_not_in_the_calls(arena):
    """Свой боец зовёт в «Тренировки», а не в список живых заявок.

    Разделы в клубе разные: в одном ищут живого соперника, в другом
    работают с Тренером и своими. Смешанные в один список, они путали
    одно с другим — новичок шёл драться и находил своего же бойца.
    """
    client, _, db = arena
    _, npc = await a_squad_row(db, 42)

    body = await state(client, 42)

    rows = [row for row in body["training"] if row.get("spar")]
    assert [row["spar"] for row in rows] == [npc.user_id]
    # Тренер стоит первым, свои бойцы — за ним
    assert body["training"][0].get("spar") is None
    assert not any(row.get("spar") for row in body["challenges"])


async def test_a_free_fighter_stands_in_the_ring_list(db):
    """Свой боец — такая же заявка, как у Тренера, и зовут его так же."""
    from bot.webapp.fight import spar_row

    owner = make_player(42, "Тайлер")
    owner.level = 9
    await db.save_player(owner)
    row, npc = await a_squad_row(db, owner.user_id)

    call = spar_row(row, npc, owner, busy=False)
    assert call["npc"] is True and call["spar"] == npc.user_id
    assert call["open"] is True
    # Опыт идёт обоим — и бойцу, и хозяину за победу, — а в рейтинг и
    # статистику спарринг не идёт: подпись говорит ровно это
    assert "Опыт идёт обоим" in call["note"]
    assert "статистику бой не идёт" in call["note"]
    assert call["challenger"]["name"] == "Громила"
    assert call["challenger"]["level"] == npc.level
    assert call["mirror"] is False, "своего бойца под себя не подгоняют"


async def test_the_spar_offers_both_fists_and_weapons(arena):
    """У своего бойца две кнопки — кулаки и оружие, у Тренера одна.

    Это два разных боя: кулачный спорит характеристиками, оружейный
    выходит в полной экипировке и идёт дольше. Выбирать негде больше:
    живой соперник на оружейный ринг выходит не всякий час, а свой
    боец стоит в клубе всегда.
    """
    client, _, db = arena
    _, npc = await a_squad_row(db, 42)

    body = await state(client, 42)
    spar = next(row for row in body["training"] if row.get("spar"))
    assert [one["code"] for one in spar["modes"]] == ["fist", "armed"]
    for one in spar["modes"]:
        assert one["title"] and one["emoji"], f"кнопке нечем подписаться: {one}"

    lesson = next(row for row in body["training"] if not row.get("spar"))
    assert len(lesson.get("modes") or []) < 2, "урок у Тренера кулачный"


async def test_a_spar_with_weapons_starts_an_armed_fight(arena):
    """Кнопка «с оружием» выводит на оружейный ринг, а не на кулачный."""
    client, duels, db = arena
    _, npc = await a_squad_row(db, 42)

    status, body = await act(
        client, 42, action="spar", npc=npc.user_id, mode="armed"
    )
    assert status == 200, body
    assert body["duel"]["mode"]["code"] == "armed"
    session = duels.duel_of_user(42)
    assert session.mode is FightMode.ARMED
    # Бой с оружием длиннее кулачного: раунды считает сам режим
    assert session.mode.turns > FightMode.FIST.turns


async def test_a_spar_without_a_named_mode_stays_on_the_fists(arena):
    """Режима не назвали — выходят на кулаках, как было всегда."""
    client, duels, db = arena
    _, npc = await a_squad_row(db, 42)

    status, body = await act(client, 42, action="spar", npc=npc.user_id)
    assert status == 200, body
    assert body["duel"]["mode"]["code"] == "fist"
    assert duels.duel_of_user(42).mode is FightMode.FIST


async def test_a_busy_fighter_stays_in_the_list_but_greyed_out(db):
    """Занятого не прячут, а гасят: исчезающая строка читается как сбой.

    И у каждой занятости своя подпись: по ней видно, что делать —
    забрать из больницы, снять с точки или подождать.
    """
    from bot.squad_service import to_hospital
    from bot.webapp.fight import spar_row

    owner = make_player(42, "Тайлер")
    owner.level = 9
    await db.save_player(owner)
    row, npc = await a_squad_row(db, owner.user_id)

    assert spar_row(row, npc, owner, busy=True)["open"] is False
    assert "Уже на ринге" in spar_row(row, npc, owner, busy=True)["note"]

    await db.set_squad_spot(npc.user_id, "bar")
    row = (await db.squad_of(owner.user_id))[0]
    held = spar_row(row, npc, owner, busy=False)
    assert held["open"] is False and "точку" in held["note"]

    await db.set_squad_spot(npc.user_id, "")
    await to_hospital(db, npc.user_id)
    row = (await db.squad_of(owner.user_id))[0]
    hurt = spar_row(row, npc, owner, busy=False)
    assert hurt["open"] is False and "больнице" in hurt["note"]


async def test_the_squad_calls_come_from_the_database_not_the_ring(db):
    """Строки отряда собирает служба отряда, а не сессия боёв.

    Отряд живёт в базе, и за ним ходят туда: сессия боёв про него не
    знает вовсе. Пустой отряд — пустой список, и у большинства новичков
    он таким и будет.
    """
    from bot.squad_service import fighters

    owner = make_player(42, "Тайлер")
    owner.level = 9
    await db.save_player(owner)
    assert await fighters(db, owner.user_id) == []

    await a_squad_row(db, owner.user_id)
    held = await fighters(db, owner.user_id)
    assert len(held) == 1 and held[0][1].nickname == "Громила"
