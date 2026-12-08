"""Групповой бой в мини-аппе: тот же сервис, второй пульт.

Правил здесь нет — раунды считает `BattleService`. Тесты следят за тем,
что состав можно собрать не выходя из карточки и что ход уходит одной
кнопкой: удар каждой рукой и блок разом.
"""

import pytest
from aiohttp.test_utils import TestClient, TestServer

from bot.config import Config
from bot.game.battle import BLUE, RED
from bot.webapp.server import create_app
from tests.test_battle_flow import make_service
from tests.test_duel_flow import FakeBot as DuelBot
from tests.test_fight_app import headers, make_player
from tests.test_webapp import FakeBot, TOKEN

# Бойцы клуба: командный бой берёт четверых, мясорубка — от троих
CLUB = ((42, "Тайлер"), (43, "Марла"), (44, "Боб"), (45, "Ангел"), (46, "Зевака"))
TEAM_OF_TWO = (43, RED), (44, BLUE), (45, BLUE)


@pytest.fixture
async def club(db):
    """Мини-апп и сервис групповых боёв на одной базе."""
    battles = make_service(DuelBot(), db)
    config = Config(bot_token=TOKEN, webapp_url="https://club.example")
    for user_id, nickname in CLUB:
        player = make_player(user_id, nickname)
        player.level = 5
        await db.save_player(player)
    app = create_app(FakeBot(), db, config, battles=battles)
    async with TestClient(TestServer(app)) as client:
        yield client, battles, db
    await battles.shutdown()


async def state(client, user_id: int) -> dict:
    response = await client.get("/api/battle", headers=headers(user_id))
    assert response.status == 200
    return await response.json()


async def act(client, user_id: int, **payload) -> tuple[int, dict]:
    response = await client.post("/api/battle", json=payload, headers=headers(user_id))
    return response.status, await response.json()


async def start_team(client, battles) -> dict:
    """Собрать бой двое на двое целиком в аппе."""
    await act(client, 42, action="open", kind="team", size=2)
    lobby = battles.lobby_of_user(42)
    body: dict = {}
    for user_id, team in TEAM_OF_TWO:
        _, body = await act(client, user_id, action="join", lobby_id=lobby.id, team=team)
    return body


async def start_royale(client, battles, size: int = 4) -> dict:
    await act(client, 42, action="open", kind="royale", size=size)
    lobby = battles.lobby_of_user(42)
    body: dict = {}
    for user_id, _ in CLUB[1:size]:
        _, body = await act(client, user_id, action="join", lobby_id=lobby.id)
    return body



async def a_fighter(db, owner, name: str = "Громила"):
    """Боец в отряде этого игрока, помеченный «идёт в бой»."""
    from bot.game.classes import get_class
    from bot.game.squad import npc_stats
    from bot.models import Player

    npc_id = await db.next_npc_id()
    stats = npc_stats(get_class("tank"), 1, max(1, owner.level - 1))
    npc = Player(
        user_id=npc_id, nickname=name, class_code="tank",
        level=max(1, owner.level - 1), **stats.as_dict(),
    )
    await db.save_player(npc)
    await db.add_squad(npc_id, owner.user_id, 1, 1, 0)
    await db.set_squad_party(npc_id, True)
    return npc


# ---------- сбор ----------


async def test_a_team_is_gathered_without_leaving_the_app(club):
    client, battles, _ = club

    status, mine = await act(client, 42, action="open", kind="team", size=2)

    assert status == 200
    assert mine["lobby"]["mine"] and mine["lobby"]["total"] == 1
    assert mine["lobby"]["kind_title"] == "Командный бой"
    assert mine["battle"] is None

    # чужой сбор виден остальным
    theirs = await state(client, 43)
    assert [row["id"] for row in theirs["lobbies"]] == [mine["lobby"]["id"]]

    lobby_id = mine["lobby"]["id"]
    for user_id, team in TEAM_OF_TWO:
        status, body = await act(
            client, user_id, action="join", lobby_id=lobby_id, team=team
        )
        assert status == 200

    assert body["battle"] is not None  # состав полон — гонг
    assert body["battle"]["round"] == 1
    assert len(body["battle"]["party"]) == 4
    assert {row["team"] for row in body["battle"]["party"]} == {RED, BLUE}


async def test_the_royale_takes_everyone_without_sides(club):
    client, battles, _ = club

    body = await start_royale(client, battles, size=3)

    battle = body["battle"]
    assert battle["kind"] == "royale"
    assert {row["team"] for row in battle["party"]} == {RED}
    assert len(battle["party"]) == 3


async def test_the_lineup_can_be_left(club):
    client, battles, _ = club
    await act(client, 42, action="open", kind="team", size=2)

    status, after = await act(client, 42, action="leave")

    assert status == 200
    assert after["lobby"] is None
    assert battles.lobby_of_user(42) is None


async def test_the_lineup_counts_down_to_the_gong(club):
    """В сборе видно, сколько осталось до начала боя.

    Срок у каждого сбора свой — его назначает созвавший, — и ждать
    вслепую нечестно: по часам и решают, успеешь ли дойти.
    """
    client, battles, _ = club

    _, mine = await act(client, 42, action="open", kind="team", size=2, wait=5)
    lobby = battles.lobby_of_user(42)

    left = mine["lobby"]["seconds_left"]
    assert 0 < left <= lobby.wait
    # Часы идут от самого сбора, а не от запроса: сервер поправляет
    # страницу на каждом опросе
    lobby.opened_at -= lobby.wait - 3
    again = await state(client, 42)
    assert again["lobby"]["seconds_left"] <= 3
    # Время вышло — ноль, а не отрицательное число
    lobby.opened_at -= 100
    assert (await state(client, 42))["lobby"]["seconds_left"] == 0


async def test_the_lineup_shows_the_fighters_a_man_brings_along(club):
    """Боец отряда стоит в составе рядом с хозяином и занимает место.

    В бой он выходит наравне с человеком: сторона из двоих с четырьмя
    бойцами против стороны из двоих — это не бой, а избиение. Поэтому
    место на стороне он занимает своё, и свободных мест после его
    записи меньше.
    """
    client, battles, db = club
    owner = await db.get_player(42)
    npc = await a_fighter(db, owner, name="Громила")

    _, mine = await act(client, 42, action="open", kind="team", size=2)

    side = mine["lobby"]["teams"][0]["members"]
    assert [one["name"] for one in side] == ["Тайлер"]
    assert [one["name"] for one in side[0]["squad"]] == ["Громила"]
    assert side[0]["squad"][0]["user_id"] == npc.user_id
    assert side[0]["squad"][0]["level"] == npc.level
    # Место он занимает своё: в составе двое из четырёх, а людей один
    assert mine["lobby"]["total"] == 2
    assert mine["lobby"]["teams"][0]["free"] == 0, "сторона на двоих занята"
    # И чужому глазу он виден так же: в бою он выйдет и против него
    theirs = await state(client, 43)
    held = theirs["lobbies"][0]["teams"][0]["members"][0]["squad"]
    assert [one["name"] for one in held] == ["Громила"]


async def test_the_owner_rethinks_his_own_column_before_the_gong(club):
    """Бойца отряда можно оставить дома и позвать обратно, пока идёт сбор.

    Снимок состава делался раз и навсегда, на записи: передумать было
    нельзя — только выйти целиком и записаться заново, потеряв место.
    Место бойца — его место, и освобождает он его у себя же.
    """
    client, battles, db = club
    owner = await db.get_player(42)
    npc = await a_fighter(db, owner, name="Громила")

    _, mine = await act(client, 42, action="open", kind="team", size=3)
    assert mine["lobby"]["total"] == 2
    assert [one["name"] for one in mine["lobby"]["teams"][0]["members"][0]["squad"]] \
        == ["Громила"]
    # Скамейка пуста: он взят, и звать больше некого
    assert mine["lobby"]["bench"] == []

    # Оставили дома — место освободилось, а сам он оказался на скамейке
    status, mine = await act(client, 42, action="bench", npc=npc.user_id)
    assert status == 200, mine
    assert mine["lobby"]["total"] == 1
    assert mine["lobby"]["teams"][0]["members"][0]["squad"] == []
    assert [one["name"] for one in mine["lobby"]["bench"]] == ["Громила"]

    # И позвали обратно
    status, mine = await act(client, 42, action="take", npc=npc.user_id)
    assert status == 200, mine
    assert mine["lobby"]["total"] == 2
    assert [one["name"] for one in mine["lobby"]["teams"][0]["members"][0]["squad"]] \
        == ["Громила"]
    assert mine["lobby"]["bench"] == []


async def test_a_mans_fighter_is_his_own_to_move(club):
    """Чужим бойцом не распоряжаются, и дважды одного не берут."""
    client, battles, db = club
    owner = await db.get_player(42)
    npc = await a_fighter(db, owner, name="Громила")

    await act(client, 42, action="open", kind="team", size=3)
    lobby = battles.lobby_of_user(42)
    await act(client, 43, action="join", lobby_id=lobby.id, team=BLUE)

    # Сосед по сбору тронуть его не может: служба смотрит на номер
    status, error = await act(client, 43, action="bench", npc=npc.user_id)
    assert status == 409 and "и нет" in error["error"], error

    # И дважды одного не берут
    status, error = await act(client, 42, action="take", npc=npc.user_id)
    assert status == 409 and "уже в составе" in error["error"], error

    # А кого нет в отряде — не позвать вовсе
    status, error = await act(client, 42, action="take", npc=-999)
    assert status == 409 and "в бой не выйдет" in error["error"], error


async def test_a_full_side_takes_nobody_else(club):
    """Позвать бойца некуда, если сторона уже занята целиком."""
    client, battles, db = club
    owner = await db.get_player(42)
    npc = await a_fighter(db, owner, name="Громила")

    # Сторона на двоих: хозяин и его боец заняли её целиком
    await act(client, 42, action="open", kind="team", size=2)
    _, mine = await act(client, 42, action="bench", npc=npc.user_id)
    assert mine["lobby"]["teams"][0]["free"] == 1

    lobby = battles.lobby_of_user(42)
    await act(client, 44, action="join", lobby_id=lobby.id, team=RED)
    status, error = await act(client, 42, action="take", npc=npc.user_id)
    assert status == 409 and "полном составе" in error["error"], error


async def test_nobody_brings_a_fighter_to_the_royale(club):
    """В мясорубке бойцов отряда нет: там каждый сам за себя.

    Боец вышел бы против собственного хозяина — поэтому в бой их там не
    берут вовсе, и в составе им тоже не место.
    """
    client, _, db = club
    owner = await db.get_player(42)
    await a_fighter(db, owner, name="Громила")

    _, mine = await act(client, 42, action="open", kind="royale", size=3)

    side = mine["lobby"]["teams"][0]["members"]
    assert [one["squad"] for one in side] == [[]]


async def test_the_size_is_checked_by_the_server(club):
    client, _, _ = club

    status, error = await act(client, 42, action="open", kind="royale", size=99)

    assert status == 409
    assert "королевскую битву" in error["error"]


async def test_the_opener_answers_four_questions(club):
    """Сбор собирают по ответам: чем, сколько, с кем и сколько ждать.

    Раньше всё это решалось за игрока: бой был с оружием, уровни
    брались по его собственному с запасом, а срок сбора был один на
    клуб. Теперь спрашивают, и ответы видно в самом лобби.
    """
    from bot.game.battle import NEAR_SPREAD

    client, battles, db = club
    one = await db.get_player(42)
    one.level = 7
    await db.save_player(one)

    status, body = await act(
        client, 42, action="open", kind="team", size=6,
        mode="fist", levels="same", wait=10,
    )
    assert status == 200
    lobby = body["lobby"]
    assert lobby["mode"]["code"] == "fist"
    assert lobby["size"] == 6 and lobby["capacity"] == 12
    assert lobby["min_level"] == lobby["max_level"] == 7
    assert lobby["wait"] == 600 and lobby["wait_text"] == "10 мин"

    # И то же самое в службе: срок у сбора свой, а не общий для клуба
    assert battles.lobby_of_user(42).wait == 600

    # «±2 уровня» и «любой» считаются от уровня созывающего
    await act(client, 42, action="leave")
    _, body = await act(
        client, 42, action="open", kind="royale", size=4, levels="near", wait=3,
    )
    lobby = body["lobby"]
    assert lobby["min_level"] == 7 - NEAR_SPREAD
    assert lobby["max_level"] == 7 + NEAR_SPREAD
    assert lobby["wait"] == 180

    await act(client, 42, action="leave")
    _, body = await act(
        client, 42, action="open", kind="team", size=2, levels="any",
    )
    assert body["lobby"]["min_level"] == 1
    assert body["lobby"]["max_level"] >= 15


async def test_the_armed_group_fight_arms_the_panel_and_the_scene(club):
    """В групповом бою с оружием боец выходит в своих вещах.

    Оружейный — режим по умолчанию, и всё, что отличает его от
    кулачного, должно доехать до экрана: второе оружие даёт второй
    столбец ударов, щит — блок в три зоны, а нарисованное снаряжение
    выводит на сцену фигуру с оружием, а не с голыми руками. Кулачный
    бой при этом остаётся прежним: вещи остаются в раздевалке.
    """
    from bot.game.equipment import Slot

    client, battles, db = club

    async def dress(user_id: int, offhand: str) -> None:
        one = await db.get_player(user_id)
        one.level = 9
        one.strength = one.endurance = one.agility = 20
        await db.save_player(one)
        for code, slot in (("bat", Slot.WEAPON), (offhand, Slot.OFFHAND)):
            owned = await db.add_gear(user_id, code)
            owned.slot = slot
            await db.save_gear(owned)

    # У одного две биты, у другого бита со щитом: разные руки — разные
    # столбцы, и видно это каждому в своей панели
    await dress(42, "bat")
    await dress(43, "chief_shield")

    await act(client, 42, action="open", kind="royale", size=2, mode="armed")
    lobby = battles.lobby_of_user(42)
    _, body = await act(client, 43, action="join", lobby_id=lobby.id)

    battle = body["battle"]
    assert battle["mode"]["code"] == "armed"
    # Бита со щитом нарисована — на сцену боец выходит ею
    shielded = next(one for one in battle["party"] if one["user_id"] == 43)
    assert shielded["art_line"] == "tank-bat-shield", shielded["art_line"]
    # И закрывается он тремя зонами разом, а не двумя
    assert all(len(one["title"].split("+")) == 3 for one in battle["blocks"]), (
        battle["blocks"]
    )

    # У второго две биты: столбца ударов два. Пару бит художник не
    # рисовал, и на сцену такой боец выходит фигурой своего класса —
    # чужое снаряжение ему не подставляют
    mine = await state(client, 42)
    assert len(mine["battle"]["hands"]) == 2, mine["battle"]["hands"]
    paired = next(one for one in mine["battle"]["party"] if one["you"])
    assert paired["art_line"] == "warrior", paired["art_line"]

    # А на кулаках вещи остаются в раздевалке — и это видно у того же
    # одетого бойца: столбец один, блок в две зоны, фигура классовая.
    # Дерутся двое других: первая пара ещё на ринге
    await dress(44, "chief_shield")
    await act(client, 44, action="open", kind="royale", size=2, mode="fist")
    lobby = battles.lobby_of_user(44)
    _, body = await act(client, 45, action="join", lobby_id=lobby.id)
    battle = body["battle"]
    assert battle["mode"]["code"] == "fist"
    his = await state(client, 44)
    assert len(his["battle"]["hands"]) == 1, his["battle"]["hands"]
    assert all(
        len(one["title"].split("+")) == 2 for one in his["battle"]["blocks"]
    ), his["battle"]["blocks"]
    bare = next(one for one in battle["party"] if one["user_id"] == 44)
    assert bare["art_line"] == "warrior", bare["art_line"]


async def test_the_options_come_with_the_board(club):
    """Экран получает все четыре списка готовыми: правила держит сервер."""
    from bot.game.battle import MAX_TEAM_SIZE, MIN_TEAM_SIZE, WAIT_MINUTES

    client, _, _ = club
    body = await state(client, 42)

    assert [one["code"] for one in body["modes"]] == ["armed", "fist"]
    assert [one["code"] for one in body["levels"]] == ["any", "near", "same"]
    assert [one["minutes"] for one in body["waits"]] == list(WAIT_MINUTES)
    team = next(one for one in body["kinds"] if one["code"] == "team")
    royale = next(one for one in body["kinds"] if one["code"] == "royale")
    # Десять с каждой стороны и десять в мясорубке: мерка одна
    assert (team["min"], team["max"]) == (MIN_TEAM_SIZE, MAX_TEAM_SIZE) == (2, 10)
    assert (royale["min"], royale["max"]) == (2, 10)


async def test_a_full_side_of_ten_is_allowed(club):
    """Десять с каждой стороны — потолок, одиннадцать уже нет."""
    client, _, _ = club

    status, body = await act(client, 42, action="open", kind="team", size=10)
    assert status == 200 and body["lobby"]["capacity"] == 20

    await act(client, 42, action="leave")
    status, error = await act(client, 42, action="open", kind="team", size=11)
    assert status == 409 and "Сторона" in error["error"]


# ---------- сам бой ----------


async def test_a_turn_is_sent_as_one_move(club):
    """Кнопка «Вперёд!» шлёт удар и блок разом — как в дуэли."""
    client, battles, _ = club
    await start_team(client, battles)

    status, body = await act(client, 42, action="turn", attack="head", block="belt")

    assert status == 200
    battle = body["battle"]
    assert battle["acted"] is True
    assert battle["chosen"]["attacks"]["0"] == "head"
    assert battle["fighting"] is True
    # остальные ещё думают: раунд не закрыт
    assert sum(1 for row in battle["party"] if row["ready"]) == 1
    assert battle["round"] == 1


async def test_every_fighter_in_the_party_knows_his_art_line(club):
    """Каждый в составе едет с папкой образов — для сцены своей пары.

    На сцене игрок видит только свою дуэль, но пару ему меняют каждый
    раунд, и кто выйдет следующим, заранее неизвестно: поэтому имя
    папки едет у всех, а не у двоих выбранных. Выбирает её одно место
    на весь город — `art_line_of`, — и второй копии правила в браузере
    быть не должно: разъедется, и сцена молча начнёт грузить не того
    бойца.
    """
    from bot.webapp.fight import art_line_of

    client, battles, _ = club
    await start_team(client, battles)
    session = battles.battle_of_user(42)

    body = await state(client, 42)

    party = body["battle"]["party"]
    assert party, "состав пуст"
    for row in party:
        fighter = session.fighters[row["user_id"]]
        assert row["art_line"] == art_line_of(fighter), row["name"]
        assert row["art_line"], row["name"]


async def test_half_a_turn_is_refused(club):
    client, battles, _ = club
    await start_team(client, battles)

    status, error = await act(client, 42, action="turn", attack="head")

    assert status == 409
    assert "удар" in error["error"]


async def test_the_round_is_counted_when_everyone_has_pressed(club):
    client, battles, _ = club
    await start_team(client, battles)

    body: dict = {}
    for user_id, _ in CLUB[:4]:
        _, body = await act(
            client, user_id, action="turn", attack="head", block="belt"
        )

    battle = body["battle"]
    # размен посчитан: в логе есть ход, а раунд сменился или бой уже кончен
    assert battle["log"]
    assert battle["round"] >= 2 or battle["finished"]


async def test_a_stranger_cannot_hit_in_someone_elses_battle(club):
    client, battles, _ = club
    await start_team(client, battles)

    outside = await state(client, 46)

    assert outside["battle"] is None
    assert outside["lobbies"] == []  # сбор уже закрыт: идёт бой
    status, error = await act(client, 46, action="turn", attack="head", block="belt")
    assert status == 409
    assert "не в групповом бою" in error["error"]


# ---------- итог: бой обязан кончиться ----------


async def fight_out(client, battles, rounds: int = 400) -> dict:
    """Добить групповой бой кнопками аппа. Кто кого — неважно."""
    body: dict = {}
    for _ in range(rounds):
        session = battles.battle_of_user(42)
        if session is None:
            return body
        pairs = [one for pair in session.pairs for one in pair]
        for user_id in pairs:
            if not session.fighters[user_id].alive:
                continue
            if battles.battle_of_user(42) is None:
                return body
            _, body = await act(
                client, user_id, action="turn", attack="head", block="belt"
            )
    raise AssertionError("бой не кончился")


async def test_a_battle_born_in_the_app_lands_in_the_history(club):
    """Бой из аппа идёт без ветки, и записать его всё равно нужно.

    Групповые бои завелись в чате, и `chat_id` у них был всегда. На
    бое из мини-аппа запись падала об `NOT NULL`, а падала она в самой
    развязке — бойцы оставались в кончившемся бою навсегда.
    """
    client, battles, db = club
    await start_team(client, battles)

    await fight_out(client, battles)

    # В истории чата такой бой не ищут — ветки у него нет; смотрим саму
    # таблицу: главное, что строка легла и `chat_id` в ней пустой
    async with db.conn.execute("SELECT chat_id, kind FROM battles") as cursor:
        rows = [dict(one) for one in await cursor.fetchall()]
    assert len(rows) == 1 and rows[0]["chat_id"] is None
    assert rows[0]["kind"] == "team"
    for user_id, _ in CLUB[:4]:
        assert battles.is_busy(user_id) is False
        assert battles.result_of_user(user_id) is not None


async def test_a_broken_ending_still_lets_the_fighters_out(club, monkeypatch):
    """Развязка сорвалась — бой всё равно кончен, и бойцы на воле.

    Висящий бой хуже любой ошибки в нём: из него не выйти, по городу не
    пройти, и чинится это только перезапуском бота.
    """
    client, battles, _ = club
    await start_team(client, battles)

    async def boom(*_args, **_kwargs):
        raise RuntimeError("касса сломалась")

    monkeypatch.setattr(battles, "_apply_results", boom)
    await fight_out(client, battles)

    for user_id, _ in CLUB[:4]:
        assert battles.is_busy(user_id) is False
        session = battles.result_of_user(user_id)
        assert session is not None and session.finished
        assert session.summary  # панель не пустая: итог хоть какой-то есть
    # а в карточке на месте боя стоит итог, и кнопки хода погасли
    board = await state(client, 42)
    assert board["battle"]["finished"] is True
    assert board["battle"]["summary"]
