"""Выборы мэра: календарь, выдвижение, голос и смена кресла.

Порядок проверок — по тому, что дороже сломать:

1. **Календарь.** Первое воскресенье месяца, окна выдвижения и
   голосования, час вступления в должность.
2. **Выдвижение.** В администрации, в своё окно, один раз.
3. **Голос.** Один на человека и необратимый.
4. **Снятие.** Сел в тюрьму во время выдвижения — в бюллетень не попал.
5. **Кресло.** Мэр заступает в девять утра понедельника, прежний в тот
   же миг уходит.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest
from aiohttp.test_utils import TestClient, TestServer

from bot.config import Config
from bot.database import Database
from bot.election_service import ElectionError, nominate, settle, state, vote
from bot.game.city import MAYOR_ID as CITY_MAYOR
from bot.game.clock import MOSCOW
from bot.game.health import now_ts
from bot.game.elections import (
    COUNTING,
    EVE,
    NOMINATION,
    PROGRAM_MAX,
    QUIET,
    VOTING,
    day_code,
    election_day,
    first_sunday,
    nomination_from,
    nomination_to,
    phase,
    phase_ends,
    term_from,
    voting_from,
    voting_to,
    winner_of,
)
from bot.police_service import jail
from bot.webapp.server import create_app
from tests.test_inventory import FakeBot
from tests.test_webapp import TOKEN, make_init_data
from tests.test_robbery import make_player

ADMIN = "city_administration"
BAR = "bar"

# Выборы ноября двадцать шестого: воскресенье первого числа
DAY = date(2026, 11, 1)
WEDNESDAY = nomination_from(DAY) + 3600  # среда, десять утра
SATURDAY = nomination_to(DAY) - 3600  # суббота, семь вечера
SUNDAY = voting_from(DAY) + 3600  # воскресенье, девять утра
MONDAY = term_from(DAY) + 3600  # понедельник, десять утра


def headers(user_id: int = 1) -> dict:
    return {"X-Telegram-Init-Data": make_init_data(user_id)}


@pytest.fixture
async def client(db):
    app = create_app(FakeBot(), db, Config(bot_token=TOKEN))
    async with TestClient(TestServer(app)) as one:
        yield one


def msk(moment: int) -> datetime:
    return datetime.fromtimestamp(moment, MOSCOW)


async def citizen(
    db: Database, user_id: int, nickname: str, where: str = ADMIN
):
    one = make_player(user_id, nickname, where=where)
    await db.save_player(one)
    return await db.get_player(user_id)


# ---------- календарь ----------


def test_the_election_is_the_first_sunday_of_the_month():
    """Первое воскресенье — и когда оно первое число, и когда седьмое."""
    for year, month, day in [
        (2026, 11, 1), (2026, 12, 6), (2027, 1, 3),
        (2027, 2, 7), (2027, 3, 7), (2027, 8, 1),
    ]:
        found = first_sunday(year, month)
        assert found == date(year, month, day), (year, month)
        assert found.weekday() == 6, "воскресенье"


def test_the_windows_stand_where_the_rules_say():
    """Среда девять, суббота восемь, воскресенье с восьми до восьми."""
    opened, closed = msk(nomination_from(DAY)), msk(nomination_to(DAY))
    assert (opened.weekday(), opened.hour) == (2, 9), "среда, девять утра"
    assert (closed.weekday(), closed.hour) == (5, 20), "суббота, восемь вечера"

    starts, ends = msk(voting_from(DAY)), msk(voting_to(DAY))
    assert (starts.weekday(), starts.hour) == (6, 8)
    assert (ends.weekday(), ends.hour) == (6, 20)
    assert starts.date() == DAY

    seat = msk(term_from(DAY))
    assert (seat.weekday(), seat.hour) == (0, 9), "понедельник, девять утра"


def test_every_hour_knows_its_phase():
    """По любому часу видно, что в него можно."""
    assert phase(nomination_from(DAY) - 60) == QUIET
    assert phase(nomination_from(DAY)) == NOMINATION
    assert phase(nomination_to(DAY) - 60) == NOMINATION
    assert phase(nomination_to(DAY)) == EVE
    assert phase(voting_from(DAY) - 60) == EVE
    assert phase(voting_from(DAY)) == VOTING
    assert phase(voting_to(DAY) - 60) == VOTING
    assert phase(voting_to(DAY)) == COUNTING
    assert phase(term_from(DAY) - 60) == COUNTING
    # С девяти утра понедельника цикл уже следующий
    assert election_day(term_from(DAY)) == date(2026, 12, 6)
    assert phase(term_from(DAY)) == QUIET


def test_the_phase_says_when_it_ends():
    """Отсчёт на экране идёт до конца текущей фазы, а не до выборов."""
    assert phase_ends(nomination_from(DAY) + 60) == nomination_to(DAY)
    assert phase_ends(voting_from(DAY) + 60) == voting_to(DAY)
    assert phase_ends(voting_to(DAY) + 60) == term_from(DAY)
    assert phase_ends(nomination_from(DAY) - 60) == nomination_from(DAY)


def test_a_tie_leaves_the_chair_empty():
    """Поровну — победителя нет: жребий был бы решением за город."""
    assert winner_of({}) == (0, 0)
    assert winner_of({7: 3, 8: 1}) == (7, 3)
    assert winner_of({7: 2, 8: 2}) == (0, 2)
    assert winner_of({7: 0}) == (0, 0)


# ---------- выдвижение ----------


async def test_the_candidate_is_registered_without_a_word(db):
    """Пришёл в администрацию в своё окно — и ты кандидат."""
    one = await citizen(db, 1, "Марла")
    said = await nominate(db, one, "Снесу казино", now=WEDNESDAY)
    assert "принята" in said

    rows = await db.candidates(day_code(DAY))
    assert len(rows) == 1
    assert rows[0]["user_id"] == 1 and rows[0]["program"] == "Снесу казино"

    with pytest.raises(ElectionError, match="уже выдвинулся"):
        await nominate(db, one, "", now=WEDNESDAY)


async def test_the_nomination_needs_the_house_and_the_hour(db):
    """Выдвигаются в администрации и только в окно приёма."""
    one = await citizen(db, 1, "Марла", where=BAR)
    with pytest.raises(ElectionError, match="администрации"):
        await nominate(db, one, "", now=WEDNESDAY)

    one = await citizen(db, 2, "Тайлер")
    with pytest.raises(ElectionError, match="не выдвигаются"):
        await nominate(db, one, "", now=nomination_from(DAY) - 3600)
    with pytest.raises(ElectionError, match="не выдвигаются"):
        await nominate(db, one, "", now=SUNDAY)


async def test_the_candidates_are_not_counted(db):
    """Кандидатов сколько угодно: ограничения на их число нет."""
    for number in range(12):
        one = await citizen(db, number + 1, f"Кандидат-{number}")
        await nominate(db, one, "", now=WEDNESDAY)
    assert len(await db.candidates(day_code(DAY))) == 12


async def test_a_long_program_is_cut_to_size(db):
    """Программа длиной в простыню режется, а не отвергается."""
    one = await citizen(db, 1, "Марла")
    await nominate(db, one, "о" * (PROGRAM_MAX + 200), now=WEDNESDAY)
    rows = await db.candidates(day_code(DAY))
    assert len(rows[0]["program"]) == PROGRAM_MAX


async def test_the_jailed_do_not_run(db):
    """Из тюрьмы в мэры не выдвигаются."""
    one = await citizen(db, 1, "Марла")
    await jail(db, one.user_id, WEDNESDAY)
    one = await db.get_player(one.user_id)
    one.location = ADMIN
    await db.save_player(one)
    with pytest.raises(ElectionError, match="тюрьмы"):
        await nominate(db, one, "", now=WEDNESDAY)


async def test_the_candidate_who_lands_in_jail_is_struck(db):
    """Сел, пока шло выдвижение, — в бюллетень не попал."""
    marla = await citizen(db, 1, "Марла")
    tyler = await citizen(db, 2, "Тайлер")
    await nominate(db, marla, "", now=WEDNESDAY)
    await nominate(db, tyler, "", now=WEDNESDAY)
    await jail(db, tyler.user_id, SATURDAY)

    sheet = await state(db, marla, now=SUNDAY)
    # Последней в бюллетене всегда стоит городская управа
    assert [one["user_id"] for one in sheet["candidates"]] == [1, CITY_MAYOR]
    # Снятие записано посадкой: вышел из тюрьмы до воскресенья — в
    # бюллетень всё равно не вернулся
    rows = {one["user_id"]: one for one in await db.candidates(day_code(DAY))}
    assert rows[2]["dropped_at"] > 0
    assert (await db.jail_term(tyler.user_id))[0] < SUNDAY, "срок уже вышел"
    sheet = await state(db, marla, now=SUNDAY)
    assert [one["user_id"] for one in sheet["candidates"]] == [1, CITY_MAYOR]


# ---------- голосование ----------


async def test_the_vote_is_one_and_final(db):
    """Голос один и необратимый."""
    marla = await citizen(db, 1, "Марла")
    tyler = await citizen(db, 2, "Тайлер")
    voter = await citizen(db, 3, "Боец", where=BAR)
    await nominate(db, marla, "", now=WEDNESDAY)
    await nominate(db, tyler, "", now=WEDNESDAY)

    said = await vote(db, voter, 1, now=SUNDAY)
    assert "принят" in said
    assert await db.ballot_of(day_code(DAY), 3) == 1

    with pytest.raises(ElectionError, match="уже голосовал"):
        await vote(db, voter, 2, now=SUNDAY)
    assert await db.ballot_of(day_code(DAY), 3) == 1, "передумать нельзя"


async def test_the_vote_waits_for_its_hour_and_its_ballot(db):
    """Голосуют в своё окно и только за того, кто в бюллетене."""
    marla = await citizen(db, 1, "Марла")
    voter = await citizen(db, 3, "Боец", where=BAR)
    await nominate(db, marla, "", now=WEDNESDAY)

    with pytest.raises(ElectionError, match="не идёт"):
        await vote(db, voter, 1, now=SATURDAY)
    with pytest.raises(ElectionError, match="нет"):
        await vote(db, voter, 99, now=SUNDAY)


async def test_anyone_votes_from_anywhere(db):
    """Голосуют откуда угодно: бюллетень приходит сам."""
    marla = await citizen(db, 1, "Марла")
    await nominate(db, marla, "", now=WEDNESDAY)
    for number, where in enumerate(["bar", "casino", "prison", "hospital"]):
        voter = await citizen(db, 10 + number, f"Боец-{number}", where=where)
        await vote(db, voter, 1, now=SUNDAY)
    assert await db.tally(day_code(DAY)) == {1: 4}


# ---------- кресло ----------


async def test_the_mayor_takes_the_chair_on_monday(db):
    """Девять утра понедельника: новый в правах, прежний — нет."""
    marla = await citizen(db, 1, "Марла")
    tyler = await citizen(db, 2, "Тайлер")
    await nominate(db, marla, "", now=WEDNESDAY)
    await nominate(db, tyler, "", now=WEDNESDAY)
    for number in range(3):
        voter = await citizen(db, 10 + number, f"Боец-{number}", where=BAR)
        await vote(db, voter, 1, now=SUNDAY)
    outsider = await citizen(db, 20, "Чужой", where=BAR)
    await vote(db, outsider, 2, now=SUNDAY)

    # До понедельника эти выборы кресла не меняют: в нём сидит тот, кого
    # посадили прошлые, — а прошлых не было, и кресло держит управа
    await settle(db, term_from(DAY) - 60)
    assert (await db.mayor())["user_id"] == CITY_MAYOR

    done = await settle(db, MONDAY)
    assert done["seated"] is True and done["winner"] == 1
    seat = await db.mayor()
    assert seat["user_id"] == 1 and seat["since"] == term_from(DAY)

    record = await db.election(day_code(DAY))
    assert record["winner_id"] == 1 and record["votes"] == 3
    assert record["turnout"] == 4

    # Второй заход ничего не меняет
    again = await settle(db, MONDAY + 3600)
    assert again["seated"] is False
    assert (await db.mayor())["user_id"] == 1


async def test_the_next_month_replaces_the_mayor(db):
    """Полномочия прежнего кончаются ровно тогда, когда начинаются новые."""
    marla = await citizen(db, 1, "Марла")
    await nominate(db, marla, "", now=WEDNESDAY)
    voter = await citizen(db, 10, "Боец", where=BAR)
    await vote(db, voter, 1, now=SUNDAY)
    await settle(db, MONDAY)
    assert (await db.mayor())["user_id"] == 1

    # Декабрьские выборы: выиграл другой
    december = first_sunday(2026, 12)
    tyler = await citizen(db, 2, "Тайлер")
    await nominate(db, tyler, "", now=nomination_from(december) + 60)
    second = await citizen(db, 11, "Боец-2", where=BAR)
    await vote(db, second, 2, now=voting_from(december) + 60)

    await settle(db, term_from(december) + 60)
    seat = await db.mayor()
    assert seat["user_id"] == 2, "прежний мэр ушёл в тот же миг"
    assert seat["since"] == term_from(december)


async def test_the_mandate_survives_a_later_arrest(db):
    """Сел после выборов — мэром всё равно стал.

    Снимает кандидата только посадка во время выдвижения. Мандат дал
    город, а не участок, и отбирать его задним числом никто не может.
    """
    marla = await citizen(db, 1, "Марла")
    tyler = await citizen(db, 2, "Тайлер")
    await nominate(db, marla, "", now=WEDNESDAY)
    await nominate(db, tyler, "", now=WEDNESDAY)
    for number in range(3):
        voter = await citizen(db, 10 + number, f"Боец-{number}", where=BAR)
        await vote(db, voter, 2, now=SUNDAY)
    one = await citizen(db, 20, "Один", where=BAR)
    await vote(db, one, 1, now=SUNDAY)

    # Тайлера взяли под стражу уже после голосования
    await jail(db, tyler.user_id, voting_to(DAY) + 60)
    await settle(db, MONDAY)
    record = await db.election(day_code(DAY))
    assert record["winner_id"] == 2 and record["votes"] == 3
    assert (await db.mayor())["user_id"] == 2


# ---------- мэр от города ----------


async def test_the_city_stands_in_every_ballot(db):
    """Городская управа в бюллетене всегда и всегда последней."""
    from bot.game.city import MAYOR_NAME, MAYOR_PROGRAM

    voter = await citizen(db, 3, "Боец", where=BAR)
    sheet = await state(db, voter, now=SUNDAY)

    assert [one["user_id"] for one in sheet["candidates"]] == [CITY_MAYOR]
    assert sheet["candidates"][0]["name"] == MAYOR_NAME
    assert sheet["candidates"][0]["program"] == MAYOR_PROGRAM
    # Выдвигать её не надо, и в базе её нет
    assert await db.candidates(day_code(DAY)) == []

    marla = await citizen(db, 1, "Марла")
    await nominate(db, marla, "Снесу казино", now=WEDNESDAY)
    sheet = await state(db, voter, now=SUNDAY)
    assert [one["user_id"] for one in sheet["candidates"]] == [1, CITY_MAYOR]


async def test_the_empty_election_leaves_the_city_in_charge(db):
    """Не выдвинулся никто, не голосовал никто — город ведёт управа."""
    done = await settle(db, MONDAY)

    assert done["seated"] is True and done["winner"] == CITY_MAYOR
    assert (await db.mayor())["user_id"] == CITY_MAYOR
    record = await db.election(day_code(DAY))
    assert record["winner_id"] == CITY_MAYOR
    assert record["turnout"] == 0, "голосов не было вовсе"

    # И экран говорит об этом прямо, а не пустым креслом
    from bot.game.city import MAYOR_NAME
    from bot.webapp.elections import build_elections

    voter = await citizen(db, 3, "Боец", where=BAR)
    sheet = await state(db, voter, now=MONDAY)
    assert sheet["mayor"]["name"] == MAYOR_NAME
    screen = build_elections(voter, sheet, MONDAY)
    assert "по заявкам и стажу" in screen["note"]
    assert screen["is_mayor"] is False, "управой не станешь"


async def test_one_vote_beats_the_city(db):
    """Один голос за живого — и управа уходит из кресла."""
    marla = await citizen(db, 1, "Марла")
    await nominate(db, marla, "", now=WEDNESDAY)
    voter = await citizen(db, 3, "Боец", where=BAR)
    await vote(db, voter, 1, now=SUNDAY)

    await settle(db, MONDAY)

    assert (await db.mayor())["user_id"] == 1


async def test_a_tie_keeps_the_chair_with_the_city(db):
    """Ничья — не «никто»: кресло остаётся за управой."""
    marla = await citizen(db, 1, "Марла")
    tyler = await citizen(db, 2, "Тайлер")
    await nominate(db, marla, "", now=WEDNESDAY)
    await nominate(db, tyler, "", now=WEDNESDAY)
    for number, whom in enumerate((1, 2)):
        one = await citizen(db, 10 + number, f"Боец-{number}", where=BAR)
        await vote(db, one, whom, now=SUNDAY)

    await settle(db, MONDAY)

    assert (await db.mayor())["user_id"] == CITY_MAYOR
    record = await db.election(day_code(DAY))
    assert record["winner_id"] == CITY_MAYOR and record["turnout"] == 2


async def test_the_city_can_be_voted_for(db):
    """За управу голосуют как за всякого: она в бюллетене, а не вне его."""
    marla = await citizen(db, 1, "Марла")
    await nominate(db, marla, "", now=WEDNESDAY)
    for number in range(2):
        one = await citizen(db, 10 + number, f"Боец-{number}", where=BAR)
        await vote(db, one, CITY_MAYOR, now=SUNDAY)
    alone = await citizen(db, 20, "Один", where=BAR)
    await vote(db, alone, 1, now=SUNDAY)

    await settle(db, MONDAY)

    record = await db.election(day_code(DAY))
    assert record["winner_id"] == CITY_MAYOR and record["votes"] == 2
    assert (await db.mayor())["user_id"] == CITY_MAYOR


async def test_the_city_mayor_fills_the_chairs_as_it_takes_office(db):
    """Управа заняла кресло — и тут же занимает кресла начальников."""
    from bot.game.work import MONTH_SECONDS

    one = await citizen(db, 1, "Банкир", where="bank")
    one.diplomas = ["banking"]
    one.job_experience = 3 * MONTH_SECONDS
    await db.save_player(one)
    await db.place_bid(1, "bank_head", WEDNESDAY)

    await settle(db, MONDAY)

    assert (await db.mayor())["user_id"] == CITY_MAYOR
    seated = await db.get_player(1)
    assert seated.job_code == "bank_head"
    assert seated.job_salary == 1_700, "низ вилки плюс месяц сверх"


# ---------- ручки и экран ----------


async def test_the_ballot_rides_along_with_the_card(db, client):
    """Бюллетень приезжает с карточкой: за ним никуда не ходят.

    Час тут настоящий, и фаза выборов зависит от дня недели. Раньше
    проверка требовала, чтобы листа не было вовсе, — и падала по
    воскресеньям, когда город и правда голосует. Проверяем не «листа
    нет», а правило: лист показывают тогда и только тогда, когда идёт
    голосование и есть за кого голосовать.
    """
    one = await citizen(db, 1, "Марла", where=BAR)
    body = await (await client.get(
        "/api/card", headers=headers(one.user_id)
    )).json()
    assert "ballot" in body
    sheet = body["ballot"]
    assert sheet["phase"] in {QUIET, NOMINATION, EVE, VOTING, COUNTING}
    assert sheet["shown"] == bool(
        sheet["phase"] == VOTING and sheet["candidates"]
    )


async def test_the_handler_nominates_and_votes(db, client):
    """Выдвижение и голос через ручку, и экран показывает своё состояние."""
    one = await citizen(db, 1, "Марла")
    body = await (await client.get(
        "/api/elections", headers=headers(one.user_id)
    )).json()
    assert body["title"] == "Администрация города"
    assert "phase" in body and "candidates" in body

    answer = await client.post(
        "/api/elections",
        json={"action": "nominate", "program": "Снесу казино"},
        headers=headers(one.user_id),
    )
    # Вне окна приёма — отказ словами, а не молчанием
    if answer.status == 409:
        assert "не выдвигаются" in (await answer.json())["error"]
    else:
        body = await answer.json()
        assert body["standing"] is True


# ---------- город в руках мэра ----------
#
# Кресла мэр раздавал и раньше. Здесь проверяется вторая половина его
# власти: городская казна, пять назначаемых чисел, перевод денег между
# копилками и помилование — и то, что каждое решение видно всем.
#
# Час тут настоящий, как и в остальных проверках ручки: ордер живёт две
# недели, отсидка кончается по часам, и подставлять выдуманный день
# значило бы проверять не город, а календарь.


async def seat(db, user_id: int = 7, nickname: str = "Мэр"):
    """Живой мэр в кресле: кнопки города есть только у него.

    Город сводит прошедшие выборы при первом взгляде и сажает в кресло
    победителя. Поэтому мэра сажают тем же днём, которым город свёл
    выборы, — иначе первый же взгляд на экран снимет его обратно.
    """
    from bot.election_service import settle

    one = await citizen(db, user_id, nickname)
    done = await settle(db)
    await db.seat_mayor(user_id, now_ts(), str(done.get("day") or ""))
    return one


def kinds(city: dict) -> list[str]:
    """Что лежит в ленте решений, свежее сверху."""
    return [one["kind"] for one in city["deeds"]]


async def test_the_city_shelf_rides_with_the_administration(db, client):
    """Казна, числа и лента решений приезжают с экраном администрации.

    Экран города не отдельная ручка: смотрят на него там же, где на
    выборы, — в администрации. Поэтому полка города едет вместе с ней,
    а не ещё одним запросом.
    """
    one = await seat(db)
    body = await (await client.get(
        "/api/elections", headers=headers(one.user_id)
    )).json()

    city = body["city"]
    assert [row["code"] for row in city["levers"]] == [
        "fine_licence", "fine_plate", "bail_rate",
        "parking_rate", "quota_bonus", "raid_hour",
    ]
    # У каждого числа на экране своя вилка: без неё поле не заполнить
    for row in city["levers"]:
        assert row["low"] <= row["value"] <= row["high"]
        assert row["locked"] is False
    # У часа рейдов вилка своя — сутки, а не «вдвое в обе стороны»
    hour = city["levers"][-1]
    assert (hour["low"], hour["high"], hour["unit"]) == (0, 23, "ч")
    # Казна в списке копилок первая: это кошелёк города, а не службы
    assert city["purses"][0]["code"] == "city"
    assert city["purses"][0]["title"] == "Казна города"
    assert {"police", "court"} <= {row["code"] for row in city["purses"]}
    assert city["pardons_left"] == 3 and city["moves_left"] == 1


async def test_the_screen_shows_the_city_to_everyone(db, client):
    """Казну и ленту решений видят все, кресла начальников — только мэр.

    Власть, которой не видно, не власть, а привычка: по ленте решений
    город судит, кого выбирать в следующий раз. А вот бумага с
    кандидатами на кресла — работа мэра, и чужим она не нужна.
    """
    await seat(db)
    other = await citizen(db, 8, "Боец")
    body = await (await client.get(
        "/api/elections", headers=headers(other.user_id)
    )).json()
    assert body["is_mayor"] is False
    assert not body["seats"]
    assert "city" in body and "deeds" in body["city"]


async def test_the_handler_names_a_number_and_logs_it(db, client):
    """Мэр назначает число через ручку, и решение ложится в ленту."""
    one = await seat(db)
    answer = await client.post(
        "/api/elections",
        json={"action": "fee", "code": "bail_rate", "value": 450},
        headers=headers(one.user_id),
    )
    assert answer.status == 200
    body = await answer.json()
    assert "450" in body["said"]
    rate = next(
        row for row in body["city"]["levers"] if row["code"] == "bail_rate"
    )
    # Решение держится неделю: поле на экране закрыто сразу
    assert rate["value"] == 450 and rate["locked"] is True
    assert "rule" in kinds(body["city"])

    # Вилка — отказ словами, а не молчанием
    answer = await client.post(
        "/api/elections",
        json={"action": "fee", "code": "parking_rate", "value": 1_000},
        headers=headers(one.user_id),
    )
    assert answer.status == 409
    assert "от 50 до 200" in (await answer.json())["error"]


async def test_the_handler_moves_city_money(db, client):
    """Перевод между копилками идёт через ту же ручку."""
    one = await seat(db)
    await db.add_to_service_vault("police", 2_000)
    answer = await client.post(
        "/api/elections",
        json={"action": "budget", "from": "police", "to": "city",
              "amount": 800},
        headers=headers(one.user_id),
    )
    assert answer.status == 200
    body = await answer.json()
    assert await db.service_vault("police") == 1_200
    assert body["city"]["moves_left"] == 0
    assert "budget" in kinds(body["city"])


async def test_the_screen_names_who_can_be_pardoned(db, client):
    """В списке на помилование те, кого ищут и кто сидит.

    Приговор суда в списке тоже есть, но помечен: мэр увидит, что этого
    человека вытащить нельзя, и не будет гадать, почему кнопка молчит.
    Прятать такие дела значило бы врать о том, кто в камере.
    """
    from bot.game.police import COURT_TERM, POLICE_TERM

    moment = now_ts()
    one = await seat(db)
    hunted = await citizen(db, 11, "Беглец")
    sitting = await citizen(db, 12, "Сидящий")
    doomed = await citizen(db, 13, "Осуждённый")
    case = await db.open_case(1, hunted.user_id, BAR, 500, 1, moment)
    await db.file_case(case, 1, moment)
    await db.put_in_jail(sitting.user_id, moment + 7_200, 1,
                         since=moment, reason=POLICE_TERM)
    await db.put_in_jail(doomed.user_id, moment + 7_200, 1,
                         since=moment, reason=COURT_TERM)

    body = await (await client.get(
        "/api/elections", headers=headers(one.user_id)
    )).json()
    rows = {row["user_id"]: row for row in body["city"]["pardon_list"]}
    assert rows[hunted.user_id]["cases"] == 1
    assert rows[hunted.user_id]["court"] is False
    assert rows[sitting.user_id]["left"] > 0
    assert rows[doomed.user_id]["court"] is True
    # Сперва те, кто сидит: свобода сегодня нужнее снятого ордера
    assert body["city"]["pardon_list"][0]["left"] > 0

    answer = await client.post(
        "/api/elections",
        json={"action": "pardon", "user": doomed.user_id},
        headers=headers(one.user_id),
    )
    assert answer.status == 409
    assert "приговор суда" in (await answer.json())["error"]

    answer = await client.post(
        "/api/elections",
        json={"action": "pardon", "user": hunted.user_id},
        headers=headers(one.user_id),
    )
    assert answer.status == 200
    body = await answer.json()
    assert "Беглец помилован" in body["said"]
    assert body["city"]["pardons_left"] == 2
    assert hunted.user_id not in {
        row["user_id"] for row in body["city"]["pardon_list"]
    }


async def test_the_mayor_is_paid_when_someone_looks_at_the_city(db, client):
    """Жалованье сводит тот, кто смотрит на администрацию.

    Часов у клуба нет нигде: неделю участка сводит тот, кто открыл
    дежурную часть, а жалованье мэра — тот, кто открыл администрацию.
    Заводить ради одной выплаты будильник незачем.
    """
    from bot.game.city import CITY_VAULT, MAYOR_SALARY

    one = await seat(db)
    await db.add_to_service_vault(CITY_VAULT, 10_000)
    before = (await db.get_player(one.user_id)).credits

    body = await (await client.get(
        "/api/elections", headers=headers(one.user_id)
    )).json()
    assert (await db.get_player(one.user_id)).credits == before + MAYOR_SALARY
    assert body["city"]["vault"] == 10_000 - MAYOR_SALARY
    assert kinds(body["city"])[0] == "salary"

    # Второй взгляд на экран жалованья не удваивает
    await (await client.get(
        "/api/elections", headers=headers(one.user_id)
    )).json()
    assert (await db.get_player(one.user_id)).credits == before + MAYOR_SALARY
