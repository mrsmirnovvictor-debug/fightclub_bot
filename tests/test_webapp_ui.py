"""Живая проверка витрины в браузере: вкладки и фильтры магазина.

Тест поднимает настоящий мини-апп и открывает его Chromium'ом, подменяя
только ответы API. Если браузера в системе нет — тест пропускается: остальной
прогон от этого не зависит.
"""

import asyncio
import base64
import json
import os
import re
from pathlib import Path

import pytest
from aiohttp.test_utils import TestServer

from bot.game.classes import Stats
from bot.game.equipment import CATALOGUE, OwnedItem, Slot
from bot.game.health import now_ts
from bot.game.potions import ActiveEffect
from bot.game.raid import CELLAR_RAID
from bot.game.store import PACKS
from bot.game.clans import Clan, Rank, Standing
from bot.game.estate import Lease
from bot.models import Player
from bot.game.locations import Service
from bot.webapp.card import build_card, build_magic, build_shop, build_topup
from bot.webapp.server import create_app
from bot.webapp.squad import EMPTY_NOTE as SQUAD_EMPTY
from tests.test_webapp import TOKEN, make_init_data

async_playwright = pytest.importorskip(
    "playwright.async_api", reason="playwright не установлен"
).async_playwright


def find_chromium() -> str | None:
    """Плейрайт в этом окружении держит браузеры отдельно от пакета.

    Папка с бинарником зовётся по-разному: у сборок постарше это
    `chrome-linux`, у новых — `chrome-linux64`. Ищем обе: иначе на новой
    машине браузер «не находится», и все проверки витрины молча
    пропускаются — а молчание выглядит точно как зелёный прогон.
    """
    roots = [os.environ.get("PLAYWRIGHT_BROWSERS_PATH"), "/opt/pw-browsers"]
    layouts = ("chromium-*/chrome-linux/chrome", "chromium-*/chrome-linux64/chrome")
    for root in filter(None, roots):
        for layout in layouts:
            for chrome in sorted(Path(root).glob(layout)):
                return str(chrome)
    return None


CHROMIUM = find_chromium()

# Как подписаны разделы справочной клуба. Рейтинг идёт первым и
# открывается по умолчанию: его смотрят чаще остального, он меняется
# каждый день. Подписи в одном месте — иначе переименование раздела
# ловится не проверкой, а глазами, по десятку строк враздробь
DESK_TABS = {
    "ladder": "👑 Рейтинг недели",
    "players": "Список игроков",
    "stats": "Статистика",
}


async def pick_desk(page, section):
    """Переключить справочную на раздел и дождаться его."""
    await page.locator("#club-sections .chip").get_by_text(
        DESK_TABS[section], exact=True
    ).click()
    await page.wait_for_selector(f"#club-{section}:not(.hidden)")

# Всё, что рисуется картинкой: у лавки клуба jpeg, у мага png, у
# столов казино webp. Пропустить расширение нельзя: пропущенное идёт в
# настоящую сеть, не доходит и выглядит как «картинки нет»
IMAGES = "**/*.{jpeg,jpg,png,webp}"

# Однопиксельный png для тех тестов, где картинка должна загрузиться. По
# умолчанию страница картинок не грузит вовсе — до бакета из тестов не
# дотянуться, — и вёрстку с картинками иначе было бы не проверить
PIXEL = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)
# Картинка вдвое выше своей ширины (2×4): пиксель на все случаи не
# годится там, где проверяют обрезку — у квадрата её не видно ни при
# каком `object-fit`. Лица нанятых нарисованы в полный рост, и рамка
# им как раз не квадратная
TALL_PIXELS = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAIAAAAECAIAAAArjXluAAAAFklEQVR42mM4oaEBRAwaASeACEZBBAGDXAlhbolbAwAAAABJRU5ErkJggg=="
)
pytestmark = pytest.mark.skipif(CHROMIUM is None, reason="Chromium не найден")


def make_player(location: str = "fight_club") -> Player:
    stats = Stats(strength=14, agility=8, intuition=8, endurance=13)
    player = Player(
        user_id=42,
        nickname="Растафарайчик",
        class_code="warrior",
        level=5,
        credits=214,
        location=location,
        **stats.as_dict(),
    )
    player.gear = [OwnedItem(item=CATALOGUE["pipe"], id=1, wear=3, slot=Slot.WEAPON)]
    return player


# Пустой ринг: никто никого не вызвал, драться не с кем
EMPTY_RING = {
    "attacks": [{"zone": "head", "title": "Голова"}],
    "blocks": [{"zone": "head", "title": "Голова + Корпус"}],
    "modes": [{"code": "fist", "title": "кулачный бой", "emoji": "🥊"}],
    "duel": None,
    "challenge": None,
    "challenges": [],
    "training": [],
    "can_fight": True,
}


# Мастерская без вещей: прилавок модификаторов на месте, чинить нечего
EMPTY_WORKSHOP = {
    "credits": 0,
    "repair": [],
    "shop": [{"kind": "weapon", "title": "Заточка оружия", "icon": "🗡", "items": []}],
    "mods": [],
    "targets": [],
}


def hospital_state(hp: int = 40, max_hp: int = 300, credits: int = 200) -> dict:
    """Приёмный покой, как его отдаёт сервер."""
    from bot.game.hospital import CURES

    # Потолок здоровья задаём числом: экран его не считает, а берёт из
    # ответа, и привязывать тест к формуле здоровья незачем
    missing = max(0, max_hp - hp)
    return {
        "credits": credits,
        "hp": {
            "current": hp, "max": max_hp, "percent": round(hp / max_hp * 100),
            "regen_seconds": 600, "missing": missing,
        },
        "cures": [
            {
                "code": cure.code, "title": cure.title, "price": cure.price,
                "note": cure.note,
                "healed": cure.healed(hp, max_hp),
                "affordable": credits >= cure.price,
                "useful": cure.healed(hp, max_hp) > 0,
            }
            for cure in CURES
        ],
    }


EMPTY_HOSPITAL = hospital_state()


# Никто ещё не дрался
EMPTY_HISTORY = {
    "user_id": 42, "name": "Растафарайчик", "days": [], "total": 0,
    "counts": {"win": 0, "loss": 0, "draw": 0}, "before": None,
}


def hr_state(
    job: str = "", taken=(), blocked=(), minutes: int = 6 * 60,
    diplomas=(), months: int = 0,
) -> dict:
    """Агентство, как его отдаёт сервер: вся доска города."""
    from bot.game.health import now_ts
    from bot.webapp.work import build_hr
    from bot.game.work import COOLDOWN_SECONDS, MONTH_SECONDS, agency_board
    from bot.work_service import lacking

    moment = now_ts()
    player = make_player("office_building")
    player.diplomas = list(diplomas)
    player.job_experience = months * MONTH_SECONDS
    if job:
        player.job_code = job
        player.job_since = moment - 3 * 24 * 60 * 60
        player.job_week = moment - 2 * 24 * 60 * 60
        player.job_minutes = minutes
        player.account_number = "VB-1234-5678-9012"
    rows = []
    # Доска агентства, а не весь список мест города: полицейских на ней
    # нет — в полицию приходят в полицию
    for one in agency_board():
        holders = []
        if one.code == job:
            holders = ["Тайлер"]
        elif one.code in taken:
            # Занимаем все кресла: так проверяется «мест нет»
            holders = [f"Марла-{number}" for number in range(one.seats)]
        rows.append(
            {
                "vacancy": one,
                "holders": holders,
                "taken_by": ", ".join(holders),
                "taken_seats": len(holders),
                "free_seats": (
                    max(0, one.seats - len(holders)) if one.limited else one.cap
                ),
                "limited": one.limited,
                "mine": one.code == job,
                "blocked_until": (
                    moment + COOLDOWN_SECONDS if one.code in blocked else 0
                ),
                "block_reason": "test" if one.code in blocked else "",
                "lacks": lacking(player, one, moment),
            }
        )
    return build_hr(player, rows, moment)


class EmptyCity:
    """База, в которой никто нигде не работает и заявок ни на что нет.

    Экранам работы в этих проверках нужна не база, а ответ сервера:
    кто где сидит, они и так рисуют по готовому json.
    """

    async def taken_jobs(self) -> dict:
        return {}

    async def job_blocks_of(self, user_id: int, now: int) -> dict:
        return {}

    async def bids_of(self, user_id: int) -> list:
        return []

    async def mayor(self) -> dict:
        """Кресло мэра пустое: назначать за город в этих проверках нечего."""
        return {"user_id": 0, "since": 0, "day": ""}


async def work_state(
    job: str = "bartender", shift: bool = False, today: int = 0
) -> dict:
    """Рабочее место, как его отдаёт сервер."""
    from bot.game.health import now_ts
    from bot.game.work import get_vacancy, work_day
    from bot.webapp.work import build_work

    moment = now_ts()
    place = get_vacancy(job).place if job else "bar"
    player = make_player(place)
    if job:
        player.job_code = job
        player.job_since = moment - 3 * 24 * 60 * 60
        player.job_week = moment - 2 * 24 * 60 * 60
        player.job_minutes = 6 * 60
        player.shift_day = work_day(moment)
        player.shift_minutes = today
        if shift:
            player.shift_until = moment + 1_800
    return await build_work(EmptyCity(), player, moment)


def school_state(
    stage: str = "new", wrong: int = 0, seconds: int = 900,
    tried_at: int = 0,
) -> dict:
    """Экран автошколы в нужном шаге — тем же сборщиком, что и в бою.

    `tried_at` — час неудачной попытки: по нему школа и решает, пересдача
    ли это и не в том ли окне боец уже сидел за билетом.
    """
    from bot.game.driving import EXAM_SECONDS, School
    from bot.game.health import now_ts
    from bot.webapp.driving import build_school

    moment = now_ts()
    player = make_player("driving_school")
    player.credits = 1000
    if stage == "study":
        player.school = School(course_at=moment)
    elif stage == "ready":
        player.school = School(
            course_at=moment - 4 * 24 * 3600, tried_at=tried_at
        )
    elif stage == "exam":
        player.school = School(
            course_at=moment - 4 * 24 * 3600,
            exam_until=moment + seconds,
            wrong=wrong,
        )
    elif stage == "passed":
        player.school = School(passed_at=moment)
    body = build_school(player, moment)
    # Часы приёма в прогоне настоящие, а экран нужен открытым: иначе
    # половина проверок зависела бы от того, среда сегодня или четверг
    if stage in ("ready", "exam"):
        body["open"] = True
        # По той же причине и «сегодня уже сдавал»: попал ли час попытки
        # в нынешнее окно, зависит от дня прогона. Само правило проверяет
        # `tests/test_driving.py`, здесь — то, как экран его показывает
        if tried_at:
            body["tried_today"] = tried_at > moment - 3 * 60 * 60
    assert body["stage"] == stage or stage == "new", body["stage"]
    assert seconds == EXAM_SECONDS or stage != "exam" or body["seconds_left"]
    return body


def mansion_state(**changes) -> dict:
    """Ответ особняка: цена, свои заявки и кланы города."""
    from bot.webapp.clans import build_mansion

    body = build_mansion(make_player("mafia_mansion"), [], [], TOKEN)
    body.update(changes)
    return body


def a_family(vault: int = 0) -> tuple:
    """Семья для экранов: Дон, приближённая и мафиози — и её сейф."""
    from bot.game.clans import Clan, Member, Rank, Roster
    from bot.game.health import now_ts

    moment = now_ts()
    clan = Clan(
        id=1, name="Коза Ностра", don=42, created_at=moment,
        sign="black_ravens", members=3, vault=vault,
    )
    don = make_player("mafia_mansion")
    don.clan = Standing(clan=clan, rank=Rank.DON, joined_at=moment)
    roster = Roster(
        clan=clan,
        members=[
            Member(
                user_id=42, rank=Rank.DON, nickname="Растафарайчик", level=5,
                class_code="warrior", joined_at=moment,
            ),
            Member(
                user_id=43, rank=Rank.CAPO, nickname="Марла", level=7,
                class_code="rogue", pro_until=moment + 600, joined_at=moment,
            ),
            Member(
                user_id=44, rank=Rank.SOLDIER, nickname="Ангел", level=2,
                class_code="tank", joined_at=moment,
            ),
        ],
    )
    return don, roster


def clan_state(**changes) -> dict:
    """Ответ `api/clan`: семья, какой её видит Дон в окне из карточки."""
    from bot.webapp.clans import build_clan

    don, roster = a_family()
    body = build_clan(don, roster, [], [], TOKEN)
    body.update(changes)
    return body


def stored_things(*codes: str) -> list:
    """Вещи на полках хранилища: по одной на каждый код."""
    from bot.game.clans import Stored

    return [
        Stored(
            id=number + 1, code=code, max_wear=20, by_id=43, by_name="Марла",
            put_at=now_ts(),
        )
        for number, code in enumerate(codes)
    ]


async def mansion_pages(page, listing: dict, opened: dict) -> None:
    """Особняк на две страницы: список кланов и открытый клан.

    Подменённая ручка отвечает одним и тем же на любой запрос, а особняк
    теперь спрашивает по-разному: список — без клана, клан — с номером.
    Отсюда своя подмена: по адресу и видно, что просили.
    """
    async def answer(route):
        url = route.request.url
        body = opened if ("clan=" in url or route.request.method == "POST") else listing
        await route.fulfill(
            status=200, content_type="application/json", body=json.dumps(body)
        )

    await page.route("**/api/mafia*", answer)


def don_mansion(
    vault: int = 400, items=(), bag=("bandana",), opened: bool = True,
    requests=(), invites=(), **changes,
) -> dict:
    """Особняк глазами Дона. `opened` — клан уже открыт из списка."""
    from bot.webapp.clans import build_clan_page, build_estate, build_mansion

    don, roster = a_family(vault)
    don.gear = [
        OwnedItem(item=CATALOGUE[code], id=number + 1)
        for number, code in enumerate(bag)
    ]
    page = (
        build_clan_page(
            don, roster, list(requests), list(invites),
            build_estate(don, list(items)), TOKEN,
        )
        if opened
        else {}
    )
    body = build_mansion(don, [roster.clan], [], TOKEN, opened=page)
    body.update(changes)
    return body


def flats_state(
    number: int = 0, vault: int = 0, kept=(), bag=("bandana",), paid: bool = True,
    cars=(), keys=(), **changes,
) -> dict:
    """Ответ жилого дома: подъезд, а при `number` — ещё и своя квартира."""
    from bot.game.estate import GRACE_SECONDS, Kept, RENT_SECONDS, flat_at
    from bot.webapp.estate import build_house

    moment = now_ts()
    player = make_player("residential_apartment")
    player.credits = 2000
    player.gear = [
        OwnedItem(item=CATALOGUE[code], id=index + 1)
        for index, code in enumerate(bag)
    ]
    taken = {
        2: {
            "user_id": 43, "nickname": "Марла", "paid_until": moment, "rooms": 1,
        }
    }
    items = [
        Kept(id=index + 1, code=code, max_wear=20, put_at=moment)
        for index, code in enumerate(kept)
    ]
    if number:
        flat = flat_at("residential_apartment", number)
        # Просроченная квартира заперта, но из списка не уходит: неделя
        # у хозяина ещё есть
        until = (
            moment + RENT_SECONDS if paid else moment - GRACE_SECONDS // 2
        )
        player.flat = Lease(
            id=1, user_id=player.user_id, house="residential_apartment",
            number=number, rooms=flat.rooms, rented_at=moment - RENT_SECONDS,
            paid_until=until, vault=vault,
        )
        taken[number] = {
            "user_id": player.user_id, "nickname": "Растафарайчик",
            "paid_until": until, "rooms": flat.rooms,
        }
    body = build_house(
        player, "residential_apartment", taken, items,
        parking=list(cars), keys=list(keys),
    )
    body.update(changes)
    return body


def parked(code: str = "street_compact", mine: bool = True, owner: str = "ты") -> dict:
    """Машина на парковке так, как её отдаёт служба."""
    from bot.game.cars import get_car

    car = get_car(code)
    return {
        "code": car.code, "title": car.title, "image": car.image,
        "times": car.times, "times_text": car.times_text, "note": car.note,
        "id": 1 if mine else 2, "user_id": 42 if mine else 43,
        "owner": owner, "mine": mine,
        "own": True, "left": 0, "left_text": "",
    }


def car_keys(*codes: str) -> list[dict]:
    """Ключи при бойце: то, что он может поставить на парковку."""
    from bot.game.cars import get_car

    return [
        {
            "code": get_car(code).code, "title": get_car(code).title,
            "image": get_car(code).image, "times": get_car(code).times,
            "note": "", "service": False, "own": True, "until": 0,
            "left": 0, "left_text": "", "driving": False,
            "parked": "", "parked_text": "",
        }
        for code in codes
    ]


def quest_log(done=("ring",), taken: str = "", marks=()) -> dict:
    """Журнал заданий для экрана: что сдано и что сейчас на руках."""
    from bot.game.progress import DONE, QuestLog

    moment = now_ts()
    log = {
        code: QuestLog(code=code, state=DONE, taken_at=moment, done_at=moment)
        for code in done
    }
    if taken:
        log[taken] = QuestLog(
            code=taken, marks=frozenset(marks), taken_at=moment
        )
    return log


def bar_state(
    done=("ring",), taken: str = "", marks=(), level: int = 4, **changes
) -> dict:
    """Ответ бара: бармен, разговор и журнал заданий."""
    from bot.webapp.bar import build_bar

    player = make_player("bar")
    # Четвёртый уровень по умолчанию: все главы открыты, и проверке
    # экрана не приходится обходить замки
    player.level = level
    body = build_bar(player, quest_log(done, taken, marks), now_ts())
    body.update(changes)
    return body


def quests_state(done=("ring",), taken: str = "", marks=(), level: int = 4) -> dict:
    """Ответ журнала заданий — вкладка «Квесты» в карточке."""
    from bot.webapp.bar import chapters_payload

    player = make_player("bar")
    player.level = level
    chapters = chapters_payload(player, quest_log(done, taken, marks))
    rows = [one for chapter in chapters for one in chapter["quests"]]
    return {
        "chapters": chapters,
        "quests": rows,
        "level": player.level,
        "done": sum(1 for row in rows if row["state"] == "done"),
        "total": len(rows),
        "giver": "Бармен в Баре",
    }


def study_state(house: str = "university", course: str = "", lessons: int = 0,
                **changes) -> dict:
    """Ответ учёбы: приёмная этого дома и свой курс, если он есть."""
    from bot.webapp.study import build_study

    moment = now_ts()
    player = make_player(house)
    player.credits = 5_000
    if course:
        player.study_code = course
        player.study_since = moment
        player.study_lessons = lessons
    body = build_study(player, moment)
    body.update(changes)
    return body


def post_state(inbox=(), outbox=(), bag=("bandana",), **changes) -> dict:
    """Ответ почты: рюкзак на отправку и обе полки посылок."""
    from bot.webapp.post import build_post

    moment = now_ts()
    player = make_player("post_office")
    player.credits = 2_000
    player.gear = [
        OwnedItem(item=CATALOGUE[code], id=index + 1)
        for index, code in enumerate(bag)
    ]
    body = build_post(player, list(inbox), list(outbox), moment)
    body.update(changes)
    return body


def a_parcel(
    number: int = 1, code: str = "pipe", price: int = 0, mine: bool = False,
    days: int = 5, back: bool = False,
) -> object:
    """Посылка для экрана: от Марлы бойцу или от бойца Марле."""
    from bot.game.post import DAY, Parcel

    moment = now_ts()
    return Parcel(
        id=number,
        from_id=42 if mine else 43,
        to_id=43 if mine else 42,
        code=code,
        max_wear=20,
        price=price,
        sent_at=moment - 3_600,
        keep_until=moment + days * DAY if days else 0,
        back=back,
        from_name="Растафарайчик" if mine else "Марла",
        to_name="Марла" if mine else "Растафарайчик",
    )


def statement_state(rows=(), days: int = 30, **changes) -> dict:
    """Выписка по карте так, как она уезжает вкладкой банка."""
    from bot.models import CardMove
    from bot.webapp.bank import statement_payload

    moment = now_ts()
    # Строка — четвёркой, а с комментарием пятёркой: у старых операций
    # комментария нет вовсе, и такую строку экран тоже должен нарисовать
    moves = [
        CardMove(
            moment - (index + 1) * 3_600, row[0], row[1], row[2], row[3],
            about=row[4] if len(row) > 4 else "",
        )
        for index, row in enumerate(rows)
    ]
    income = sum(one.amount for one in moves if one.amount > 0)
    spent = -sum(one.amount for one in moves if one.amount < 0)
    body = statement_payload(moves, days=days, income=income, spent=spent, now=moment)
    body.update(changes)
    return body


def police_state(passed: bool = True, licence: bool = False) -> dict:
    from bot.game.driving import School
    from bot.game.health import now_ts
    from bot.webapp.driving import build_police

    moment = now_ts()
    player = make_player("vcpd")
    player.school = School(
        passed_at=moment if passed or licence else 0,
        licence_at=moment if licence else 0,
    )
    return build_police(player, moment)


def bank_state(
    account: bool = True,
    card: bool = True,
    works: bool = True,
    balance: int = 3_000,
    cash: int = 1_200,
    prefers: str = "card",
    job: str = "",
    deposits: list | None = None,
    loan=None,
) -> dict:
    """Банк, как его отдаёт сервер: счёт, карта, банкомат и прайс скидок.

    `job` — место работы: от его жалованья банк считает кредит, и без
    работы кредита нет вовсе. `deposits` и `loan` кладут готовыми: в
    базу этот сбор не ходит, и подделывать её незачем.
    """
    from bot.game.classes import Stats
    from bot.game.credit import LOAN_ACCOUNT_AGE
    from bot.game.health import now_ts
    from bot.models import Player
    from bot.webapp.bank import build_bank

    moment = now_ts()
    player = Player(
        user_id=42, nickname="Тайлер", class_code="warrior", location="bank",
        credits=cash, pay_from=prefers, job_code=job,
        **Stats(strength=10, agility=10, intuition=10, endurance=10).as_dict(),
    )
    if account:
        player.account_number = "VB-1234-5678-9012"
        player.account_balance = balance
        # Счёт старше недели: иначе банк откажет не по тому поводу,
        # который проверяет тест
        player.account_at = moment - LOAN_ACCOUNT_AGE
    if card and account:
        player.card_at = moment - 1_000
        # Не обслужена — значит, оплаченный год позади
        player.card_paid_until = moment + 1_000 if works else moment - 1
    return build_bank(player, moment, deposits=deposits, loan=loan)


def made_deposit(amount: int = 2_000, months: int = 3, ripe: bool = False):
    """Готовый вклад для витрины: дошедший до срока или ещё лежащий."""
    from bot.game.credit import MONTH, Deposit
    from bot.game.health import now_ts

    moment = now_ts()
    opened = moment - MONTH * months if ripe else moment
    return Deposit(
        id=1, user_id=42, amount=amount, months=months,
        opened_at=opened, paid_until=opened + MONTH * months,
    )


def made_loan(amount: int = 10_000, months: int = 12, late: bool = False):
    """Готовый кредит для витрины: по графику или просроченный."""
    from bot.game.credit import DAY, MONTH, Loan, monthly_payment
    from bot.game.health import now_ts

    moment = now_ts()
    payment = monthly_payment(amount, months)
    if not late:
        return Loan(
            user_id=42, amount=amount, months=months, payment=payment,
            left=months, taken_at=moment, due_at=moment + MONTH,
        )
    return Loan(
        user_id=42, amount=amount, months=months, payment=payment,
        left=months - 1, taken_at=moment - MONTH, due_at=moment + MONTH,
        owed=payment, penalty=0, penalty_at=moment - DAY * 10,
    )


def purse_state(
    purse: str = "card",
    takes_card: bool = True,
    has_card: bool = True,
    works: bool = True,
    discount: int = 10,
    cash: int = 1_200,
    balance: int = 3_000,
) -> dict:
    """Кошелёк так, как он уезжает в каждый экран с ценами."""
    return {
        "purse": purse,
        "prefers": purse,
        "cash": cash,
        "balance": balance,
        "has_account": True,
        "has_card": has_card,
        "card_works": works,
        "takes_card": takes_card,
        "discount": discount,
        "now_off": discount if purse == "card" else 0,
        "titles": {"cash": "Наличные", "card": "Карта"},
        "emoji": {"cash": "💰", "card": "💳"},
        "note": "Карта: −" + str(discount) + "% к ценам в этом месте.",
    }


def gym_state(
    days: int = 3,
    pass_days: int = 30,
    now_state: str = "open",
    visit: dict | None = None,
    points: tuple[int, int, int] = (0, 0, 0),
    ups: tuple[int, int, int] = (0, 0, 0),
    taken_today: int = 0,
    seats: int = 0,
    marks: tuple[str, ...] = (),
    affordable: bool = True,
    purse: dict | None = None,
) -> dict:
    """Зал, как его отдаёт сервер: абонемент, слот, прогресс и табло."""
    from bot.game.classes import Stat
    from bot.game.gym import (
        MAX_UPGRADES, SLOT_HOURS, TRAINING_MINUTES, UPGRADE_STEPS, total_for,
        training_for,
    )

    from bot.game.gym import DAY_PRICES, SLOT_LIMIT, VISITS_PER_DAY, day_is_full
    from bot.game.gym import price_of_visit

    def slot(hour: int, code: str, state: str) -> dict:
        one = next(t for t in (training_for(s) for s in
                              (Stat.STRENGTH, Stat.AGILITY, Stat.INTUITION))
                   if t.code == code)
        return {
            "id": f"2026-10-05:{hour:02d}", "clock": f"{hour:02d}:00–{hour + 2:02d}:00",
            "code": one.code, "title": one.title, "emoji": one.emoji,
            "stat": one.stat.value, "gains": one.gains,
            "starts": 0, "ends": 0, "state": state,
            "taken": seats, "limit": SLOT_LIMIT, "full": seats >= SLOT_LIMIT,
        }

    codes = ["power", "cardio", "crossfit", "power", "cardio", "crossfit"]
    board = []
    for shift in range(days):
        board.append({
            "day": f"2026-10-{5 + shift:02d}",
            "title": "Сегодня" if not shift else ("Завтра" if shift == 1 else "Среда"),
            "today": shift == 0,
            "slots": [
                slot(
                    hour,
                    code,
                    now_state if (not shift and index == 2)
                    else (marks[index] if not shift and index < len(marks)
                          else "ahead"),
                )
                for index, (hour, code) in enumerate(zip(SLOT_HOURS, codes))
            ],
        })
    stats = (Stat.STRENGTH, Stat.AGILITY, Stat.INTUITION)
    wallet = purse or purse_state()
    return {
        # Наличные берём из кошелька, а не задаём отдельно: на сервере это
        # одно и то же число, и разойтись им в подделке нельзя — иначе
        # тест про пустой мешочек проходит с пустым мешочком только на
        # словах
        "credits": wallet["cash"],
        "minutes": TRAINING_MINUTES,
        "steps": list(UPGRADE_STEPS),
        "total": total_for(MAX_UPGRADES),
        "pass": {
            "active": pass_days > 0,
            "until": "05.11.26 12:00",
            "days_left": pass_days,
            "tickets": [
                {"code": "month", "title": "Месяц", "days": 30, "price": 500,
                 "note": "Попробовать и втянуться", "affordable": True,
                 "per_day": 16.7},
                {"code": "half", "title": "Полгода", "days": 182, "price": 2500,
                 "note": "Дешевле двух месяцев в пересчёте", "affordable": True,
                 "per_day": 13.7},
                {"code": "year", "title": "Год", "days": 365, "price": 4000,
                 "note": "Цена восьми месяцев за двенадцать", "affordable": True,
                 "per_day": 11.0},
            ],
        },
        "day": {
            "taken": taken_today,
            "limit": VISITS_PER_DAY,
            "full": day_is_full(taken_today),
            "price": 0 if day_is_full(taken_today) else price_of_visit(taken_today),
            "affordable": affordable,
            "free_left": max(0, 1 - taken_today),
            "prices": [
                {"number": number, "price": price, "free": price == 0}
                for number, price in enumerate(DAY_PRICES, start=1)
            ],
        },
        "purse": wallet,
        "now": board[0]["slots"][2],
        "next": board[0]["slots"][3],
        "visit": visit or {},
        "progress": [
            {
                "stat": stat.value, "title": stat.title.capitalize(),
                "emoji": stat.emoji, "training": training_for(stat).title,
                "training_emoji": training_for(stat).emoji,
                "points": got, "ups": done, "max_ups": MAX_UPGRADES,
                "price": UPGRADE_STEPS[done] if done < MAX_UPGRADES else 0,
                "ready": done < MAX_UPGRADES and got >= UPGRADE_STEPS[done],
                "maxed": done >= MAX_UPGRADES, "gain": 1,
                "left": max(0, (UPGRADE_STEPS[done] if done < MAX_UPGRADES else 0) - got),
                "percent": 100 if done >= MAX_UPGRADES
                else round(min(1, got / UPGRADE_STEPS[done]) * 100),
            }
            for stat, got, done in zip(stats, points, ups)
        ],
        "schedule": board,
        "said": "",
    }


def empty_insurance() -> dict:
    """Страховая, в которой у бойца полиса ещё нет."""
    from bot.game.insurance import BENEFITS, EMOJI, INSURER, NOTE, TITLE
    from bot.webapp.insurance import price_rows

    return {
        "credits": 500, "emoji": EMOJI, "title": TITLE, "issuer": INSURER,
        "covers": "Лечение любых травм в больнице города",
        "gives": list(BENEFITS), "note": NOTE, "days": 30, "discount": 80,
        "price": 300, "pro": False, "by_pro": False,
        "affordable": True, "insured": False, "policy": {},
        "action": "Оформить полис", "prices": price_rows(),
        "auto_renew": False, "said": "", "why": "",
    }


# Рынок без никого: страница на нём говорит, что обмен идёт из рук в руки
EMPTY_TRADE = {
    "credits": 0, "where": "Рынок", "max_items": 4, "invite_seconds": 60,
    "crowd": [], "invite": {}, "sent": {}, "trade": {}, "done": "",
}

EMPTY_MARKET = {
    "credits": 0, "fee": 5, "sections": [], "mine": [], "sellable": [],
}

BOSS_CARD = {
    "code": "cellar_boss", "title": "Босс Казино", "emoji": "🩸",
    "image": "", "raid_name": "Ограбление Босса Казино",
    "tagline": "Он тут всё построил и всех похоронил.", "live": False,
    "alone": True, "levels_above": 4, "level": 9, "fclass": "Танк", "fclass_emoji": "🛡️",
    "max_hp": 304, "weapon": "Кувалда", "weapon_icon": "🔨", "damage": [15, 25],
    "stats": {"strength": 16, "agility": 2, "intuition": 11, "endurance": 33},
    "combat": {
        "crit_chance": 15, "crit_power": 1.94, "anticrit": 50,
        "dodge_chance": 4, "accuracy": 16, "counter_chance": 3,
        "resist": 31, "penetration": 2, "block_hold": 35,
    },
    "armor": [
        {"zone": "head", "title": "Голова", "emoji": "🤕", "min": 3, "max": 5},
        {"zone": "legs", "title": "Ноги", "emoji": "🦵", "min": 0, "max": 0},
    ],
    "kit": [
        {"slot": "weapon", "title": "Кувалда", "emoji": "🔨"},
        {"slot": "head", "title": "Мотошлем", "emoji": "🪖"},
    ],
    "name": "Босс Подвала",
    "avatar": {"url": "", "emoji": "🩸"},
    "slots": {
        "left": [
            {
                "slot": "head", "title": "головной убор", "placeholder": "🎩",
                "placeholder_image": "",
                "item": {
                    "id": 0, "code": "moto_helmet", "title": "Мотошлем",
                    "icon": "🪖", "image": "", "bonus": "🛡3–5", "in_hands": "",
                    "wear": 0, "max_wear": 20,
                },
            },
            {
                "slot": "weapon", "title": "оружие", "placeholder": "🔪",
                "placeholder_image": "",
                "item": {
                    "id": 0, "code": "sledge", "title": "Кувалда", "icon": "🔨",
                    "image": "", "bonus": "👊8–10", "in_hands": "",
                    "wear": 0, "max_wear": 20,
                },
            },
        ],
        "right": [
            {
                "slot": "gloves", "title": "перчатки", "placeholder": "🥊",
                "placeholder_image": "", "item": None,
            },
        ],
    },
}

EMPTY_RAID = {
    "attacks": [
        {"zone": "head", "title": "Голова"},
        {"zone": "chest", "title": "Корпус"},
    ],
    "blocks": [
        {"zone": "head", "title": "Голова + Корпус"},
        {"zone": "chest", "title": "Корпус + Живот"},
    ],
    "min_party": 1, "max_party": 10, "can_fight": True,
    "kind": {
        "code": "cellar", "title": "Ограбление Босса Казино", "emoji": "🩸",
        "tagline": "Он тут всё построил и всех похоронил.", "house": "casino",
        # Рассказ о рейде берём настоящий: он стоит под заголовком, и
        # переписывать его в стенде значило бы проверять свою же выдумку
        "story": CELLAR_RAID.story,
        "clones": False,
        "min_party": 1, "max_party": 10, "purse": 100, "split": True,
        "alone": True, "foes": 1, "grows": False, "foe_level": 0,
        "schedule": "сегодня с 8:00 до 10:00 и с 16:00 до 18:00 мск",
        "next_window": "с 00:00 до 02:00 мск",
    },
    "raid": None, "lobby": None, "lobbies": [], "boss": BOSS_CARD,
    "roster": [BOSS_CARD],
    "gate": {
        "pass_code": "raid_pass", "pass_title": "Билет в казино",
        "pass_price": 10,
        "pass_emoji": "🎟", "passes": 2, "schedule": "0–2, 8–10, 12–14, 16–18, 20–22 мск",
        "open": True, "window": "с 20:00 до 22:00 мск",
        "next_window": "с 00:00 до 02:00 мск", "won": False, "spent": False,
        "can_afford": True,
    },
}


EMPTY_BATTLE = {
    "attacks": [
        {"zone": "head", "title": "Голова"},
        {"zone": "chest", "title": "Корпус"},
    ],
    "blocks": [
        {"zone": "head", "title": "Голова + Корпус"},
        {"zone": "chest", "title": "Корпус + Живот"},
    ],
    "kinds": [
        {"code": "team", "title": "Командный бой", "emoji": "🤝", "min": 2, "max": 5},
        {"code": "royale", "title": "Королевская битва", "emoji": "🌪",
         "min": 3, "max": 8},
    ],
    "can_fight": True,
    "battle": None, "lobby": None, "lobbies": [],
}


class FakeBot:  # pragma: no cover - аватар в этом тесте не трогаем
    async def get_file(self, file_id):
        raise AssertionError

    async def download_file(self, path):
        raise AssertionError


def to_rgb(hexed: str) -> str:
    """Цвет так, как его возвращает браузер: «rgb(31, 111, 235)»."""
    red, green, blue = (int(hexed[step:step + 2], 16) for step in (1, 3, 5))
    return f"rgb({red}, {green}, {blue})"


def city_map(
    here: str = "fight_club", road: dict | None = None, raid: dict | None = None,
    cars: list | None = None,
) -> dict:
    """Карта города так, как её отдаёт сервер."""
    from bot.game.classes import get_class
    from bot.models import Player
    from bot.webapp.citymap import build_map

    fclass = get_class("warrior")
    walker = Player(
        user_id=42, nickname="Тайлер", class_code="warrior", location=here,
        **fclass.base_stats.as_dict(),
    )
    body = build_map(walker, cars=cars)
    if road:
        body["road"] = {**body["road"], **road}
    if raid:
        # Плашка под своим домом: у казино и стадиона расписания разные,
        # и на карте у каждого свой отсчёт
        body["raids"] = {here if here in ("casino", "stadium") else "casino": raid}
    return body


def empty_cars() -> dict:
    """Салон, в котором нечего показать: так его видит любой другой экран."""
    return {
        "title": "Автосалон", "place": "car_dealership", "garage": False,
        "credits": 0, "has_licence": False, "job": "", "driving": None,
        "keys": [], "shelf": [], "note": "", "said": "",
    }


async def open_page(
    pw, server, card, shop=None, query="", topup=None, looks=None, club=None,
    magic=None, fights=None, history=None, fight_log=None, raid=None, market=None,
    battle=None, city=None, workshop=None, hospital=None, trade=None,
    insurance=None, gym=None, bank=None, hr=None, work=None, school=None,
    police=None, mafia=None, clan=None, flats=None, post=None, bar=None,
    quests=None, study=None, turf=None, crowd=None, elections=None,
    cars=None, keys=None, dorm=None, charge=None, dojo=None, barber=None,
    squad=None, hire=None, transfers=None,
    court=None, blackout=None, casino=None, ladder=None,
    images=False,
    broken=None,
    real=None,
    telegram="",
    loader_wait=False,
):
    """Открыть мини-апп с подменёнными ответами API."""
    def canned(payload):
        return lambda route: route.fulfill(
            status=200, content_type="application/json", body=json.dumps(payload)
        )

    browser = await pw.chromium.launch(
        executable_path=CHROMIUM, args=["--no-proxy-server"]
    )
    page = await browser.new_page(viewport={"width": 420, "height": 900})
    # Заставку проверки не высиживают: её порог в две секунды здесь ни
    # о чём не говорит, а на пяти сотнях проверок стоит четверть часа.
    # Саму заставку проверяет отдельный тест — он просит порог обратно
    if not loader_wait:
        await page.add_init_script(
            "window.LOADER_LEAST_MS = 0; window.LOADER_FADE_MS = 0;"
        )
    await page.route("**/api/card*", canned(card))
    await page.route("**/api/shop*", canned(shop or {}))
    await page.route("**/api/topup*", canned(topup or {"credits": 0, "packs": []}))
    await page.route("**/api/looks*", canned(looks or {"looks": [], "credits": 0}))
    await page.route("**/api/club*", canned(club or {"fighters": [], "total": 0}))
    await page.route("**/api/ladder*", canned(ladder or ladder_state()))
    await page.route("**/api/magic*", canned(magic or {"items": [], "credits": 0}))
    await page.route("**/api/fights*", canned(fights or EMPTY_RING))
    await page.route("**/api/history*", canned(history or EMPTY_HISTORY))
    await page.route("**/api/raid*", canned(raid or EMPTY_RAID))
    await page.route("**/api/market*", canned(market or EMPTY_MARKET))
    await page.route("**/api/battle*", canned(battle or EMPTY_BATTLE))
    await page.route("**/api/map*", canned(city or city_map()))
    await page.route("**/api/workshop*", canned(workshop or EMPTY_WORKSHOP))
    await page.route("**/api/hospital*", canned(hospital or EMPTY_HOSPITAL))
    await page.route("**/api/trade*", canned(trade or EMPTY_TRADE))
    await page.route("**/api/insurance*", canned(insurance or empty_insurance()))
    await page.route("**/api/gym*", canned(gym or gym_state()))
    await page.route("**/api/bank*", canned(bank or bank_state()))
    await page.route("**/api/hr*", canned(hr or hr_state()))
    # Без звёздочки на конце, и это не придирка: `**/api/work*` ловит и
    # `/api/workshop`, а перехват в Playwright выигрывает последний — и
    # мастерская начинала получать ответ рабочего места
    await page.route("**/api/work", canned(work or await work_state()))
    await page.route("**/api/school", canned(school or school_state()))
    await page.route("**/api/police", canned(police or police_state()))
    await page.route("**/api/mafia", canned(mafia or mansion_state()))
    await page.route("**/api/flats", canned(flats or flats_state()))
    await page.route("**/api/post", canned(post or post_state()))
    await page.route("**/api/bar", canned(bar or bar_state()))
    await page.route("**/api/quests", canned(quests or quests_state()))
    await page.route("**/api/study", canned(study or study_state()))
    await page.route("**/api/turf", canned(turf or {"spots": []}))
    await page.route("**/api/crowd", canned(crowd or {"crowd": []}))
    await page.route("**/api/elections", canned(
        elections or {"candidates": [], "phase": "quiet"}
    ))
    await page.route("**/api/clan", canned(clan or {"in_clan": False, "clan": {},
                                                    "ranks": [], "said": ""}))
    await page.route("**/api/cars", canned(cars or empty_cars()))
    await page.route("**/api/dorm", canned(dorm or {}))
    await page.route("**/api/charge", canned(charge or {}))
    await page.route("**/api/dojo", canned(dojo or {}))
    await page.route(
        "**/api/squad",
        canned(squad or {"rows": [], "limit": 6, "note": SQUAD_EMPTY}),
    )
    await page.route("**/api/hire", canned(hire or {"cards": []}))
    await page.route(
        "**/api/transfers", canned(transfers or {"lots": [], "mine": [],
                                                 "offers": [], "free": []})
    )
    await page.route("**/api/barber", canned(barber or {}))
    # Ключи — либо один список машин на руках, либо весь ответ целиком:
    # у этого экрана есть и вторая полка, «У этого здания»
    await page.route("**/api/keys", canned(
        keys if isinstance(keys, dict) else {"keys": keys or []}
    ))
    await page.route("**/api/court", canned(court or {}))
    await page.route("**/api/blackout", canned(blackout or {}))
    await page.route("**/api/casino*", canned(casino or {}))

    if fight_log is not None:
        await page.route("**/api/fight/*", canned(fight_log))
    # Обычно телеграмовского скрипта нет вовсе — страница умеет и без него.
    # Тесту про старый клиент нужен свой: он подсовывается сюда же
    await page.route("https://telegram.org/**", lambda route: route.fulfill(
        status=200, content_type="application/javascript", body=telegram
    ))
    # Картинки по умолчанию не грузим: до бакета из тестов не дотянуться,
    # и каждая была бы секундой ожидания. Кому нужна настоящая — просит
    # `images=True` и получает пиксель
    if images:
        await page.route(IMAGES, lambda route: route.fulfill(
            status=200, content_type="image/png", body=PIXEL
        ))
    else:
        await page.route(IMAGES, lambda route: route.abort())
    # Одна картинка, которой нет. Правило ставится последним: Playwright
    # разбирает правила с конца, и общее `IMAGES` иначе забирает её себе
    if broken:
        await page.route(broken, lambda route: route.fulfill(status=404))
    # А это — картинки, которые надо взять с настоящего сервера, из
    # статики приложения. Правило тоже последнее и по той же причине:
    # общее `IMAGES` подменяет всё подряд пикселем, а тут проверяют
    # как раз то, что лежит в репозитории
    if real:
        await page.route(real, lambda route: route.continue_())
    await page.goto(f"{server.make_url('/')}{query}")
    return browser, page


@pytest.fixture
async def shop_page(db):
    """Прилавок магазина одежды: на нём всё носимое, кроме оружия."""
    async for page in shop_screen(db, Service.CLOTHES):
        yield page


@pytest.fixture
async def weapon_page(db):
    """Прилавок оружейника: только то, что берут в руки."""
    async for page in shop_screen(db, Service.WEAPONS):
        yield page


@pytest.fixture
async def fan_page(db):
    """Прилавок фанатского магазина: линия своей команды целиком."""
    async for page in shop_screen(db, Service.FAN):
        yield page


@pytest.fixture
async def jewel_page(db):
    """Прилавок ювелира: две полки — ожерелья и кольца."""
    async for page in shop_screen(db, Service.JEWEL):
        yield page


@pytest.fixture
async def pharmacy_page(db):
    """Прилавок аптеки: склянки."""
    async for page in shop_screen(db, Service.POTIONS):
        yield page


async def shop_screen(db, service: Service):
    """Страница мини-аппа с подменёнными ответами API.

    Магазин теперь не один: у оружейника, одёжника и аптеки свои
    прилавки, и открывается тот, в чьей локации боец стоит.
    """
    from bot.config import Config

    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    shop = build_shop(player, service)

    server = TestServer(create_app(FakeBot(), db, Config(bot_token=TOKEN)))
    await server.start_server()

    def canned(payload):
        return lambda route: route.fulfill(
            status=200, content_type="application/json", body=json.dumps(payload)
        )

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(
            executable_path=CHROMIUM, args=["--no-proxy-server"]
        )
        page = await browser.new_page(viewport={"width": 420, "height": 900})
        await page.route("**/api/card*", canned(card))
        await page.route("**/api/shop*", canned(shop))
        # телеграмовский скрипт из сети не тянем, картинки предметов тоже
        await page.route("https://telegram.org/**", lambda route: route.fulfill(
            status=200, content_type="application/javascript", body=""
        ))
        await page.route(IMAGES, lambda route: route.abort())
        await page.route("**/api/club*", canned({"fighters": [], "total": 0}))
        await page.route("**/api/magic*", canned({"items": [], "credits": 0}))
        await page.route("**/api/fights*", canned(EMPTY_RING))
        await page.goto(f"{server.make_url('/')}")
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "shop")
        await page.wait_for_selector(".shelf")
        yield page
        await browser.close()
    await server.close()


async def open_screen(page, name: str) -> None:
    """Открыть экран, минуя карту.

    Лавки теперь дома на карте, и человек приходит в них ногами. Тесты
    самой дороги ходят этим путём целиком; остальным она не предмет, и
    им короче открыть экран напрямую.
    """
    await page.evaluate(f"showTab('{name}')")


async def shelves(page) -> list[str]:
    return await page.locator(".shelf-head").all_inner_texts()


async def visible_titles(page) -> list[str]:
    return await page.locator(".shelf-list:not(.hidden) .thing-title").all_inner_texts()


async def test_the_clothes_shop_holds_everything_but_weapons(shop_page):
    """У одёжника семь полок: всё носимое, кроме того, что берут в руки."""
    heads = await shelves(shop_page)
    assert len(heads) == 7
    assert not [head for head in heads if "Оружие" in head or "Щиты" in head]

    titles = await visible_titles(shop_page)
    assert "Кастет" not in titles, "оружие торгуют у оружейника"

    # футболки на прилавке: девять штук, часть открыта по уровню
    shirts = next(head for head in heads if "Футболки" in head)
    assert "из 9" in shirts
    assert "Майка-алкоголичка" in titles


async def test_the_weapon_shop_holds_only_what_you_hold(weapon_page):
    """У оружейника три полки: оружие, щиты и билеты на рейды.

    Билеты не пьют, их предъявляют на входе — и стоят они тут, а не в
    аптеке, куда попали когда-то за компанию со склянками.
    """
    heads = await shelves(weapon_page)
    assert [head.split("\n")[0] for head in heads] == [
        "Оружие", "Щиты", "Билеты"
    ]

    titles = await visible_titles(weapon_page)
    assert "Кастет" in titles  # открыто по уровню
    # Закрытое лежит под кнопкой. Биту сюда больше не возьмёшь: владелец
    # увёл её на четвёртую ступень, и бойцу пятого уровня она открыта
    assert "Уличный топор" not in titles
    assert "Билет в казино" in titles


async def test_the_fan_shop_shows_its_own_line(fan_page):
    """«Северный Вал» одевает целиком: бита и кроссовки одной команды."""
    heads = await shelves(fan_page)
    # Одиннадцать полок: линия закрыла все слоты, перчатки приехали
    # последними. Пустых полок тут нет вовсе
    assert [head.split("\n")[0] for head in heads] == [
        "Голова", "Ожерелья", "Оружие", "Щиты", "Футболки", "Пояс",
        "Перчатки", "Кольца", "Верхняя одежда", "Ноги", "Обувь",
    ]
    assert await fan_page.locator("#shop-title").inner_text() == (
        "🧣 Магазин «Северный Вал»"
    )
    # товар открывается десятым уровнем, а боец пятого — значит, под замком
    note = await fan_page.locator("#shop-note").inner_text()
    assert "десятый уровень" in note
    assert "Бита с гвоздями" not in await visible_titles(fan_page)


async def test_the_jeweller_shows_two_shelves(jewel_page):
    """У ювелира ровно две полки, и кольца на одной: клеток три, полка одна."""
    heads = await shelves(jewel_page)
    assert [head.split("\n")[0] for head in heads] == ["Ожерелья", "Кольца"]
    assert await jewel_page.locator("#shop-title").inner_text() == (
        "💍 Ювелирный магазин"
    )
    titles = await visible_titles(jewel_page)
    assert "Кольцо силы" in titles  # открыто с первого уровня
    assert "Кулон героя" not in titles  # девятый уровень, лежит под кнопкой


async def test_the_necklace_lies_in_a_wide_cell_on_the_counter(jewel_page):
    """Ожерелье и на прилавке полоса 3:1, а не квадрат.

    Картинка цепи втрое шире своей высоты, и в квадратной клетке её
    срезало с боков: на витрине было не разглядеть, что покупаешь. Клетка
    теперь та же, что в кукле, и форму ей задаёт слот, а не страница.
    """
    shelf = jewel_page.locator("#shop-club .shelf").nth(0)
    assert "Ожерелья" in await shelf.locator(".shelf-head").inner_text()
    chain = await shelf.locator(".thing-pic").nth(0).bounding_box()
    assert chain["width"] / chain["height"] == pytest.approx(3, abs=0.15)

    # А кольцо осталось квадратным: клетка под него одна единица на одну
    rings = jewel_page.locator("#shop-club .shelf").nth(1)
    assert "Кольца" in await rings.locator(".shelf-head").inner_text()
    ring = await rings.locator(".thing-pic").nth(0).bounding_box()
    assert ring["width"] / ring["height"] == pytest.approx(1, abs=0.05)


async def test_an_empty_shelf_says_the_goods_are_coming(server):
    """Пустой раздел с прилавка не пропадает: видно, что его готовят."""
    empty = {
        "credits": 100,
        "level": 3,
        "fclass": {"code": "warrior", "title": "Воин"},
        "sections": [
            {"slot": "shirt", "title": "Футболки", "emoji": "👕", "open": 0,
             "items": []}
        ],
    }
    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, build_card(make_player(), TOKEN, viewer_id=42), shop=empty
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "shop")
        await page.wait_for_selector(".shelf")

        assert "открыто 0 из 0" in (await shelves(page))[0]
        assert await page.get_by_text("Скоро завезут.").is_visible()
        await browser.close()


async def test_type_filter_leaves_one_shelf(weapon_page):
    await weapon_page.get_by_role("button", name="Оружие", exact=True).click()

    # значков в заголовках полок нет: тип и так назван словом
    assert [head.split("\n")[0] for head in await shelves(weapon_page)] == ["Оружие"]
    # На полке остаётся только оружие — и ничего, кроме него. Список
    # берём из витрины, а не переписываем сюда: оружия в лавке два
    # десятка, и каждый новый пак дописывал бы его в тест
    from bot.game.equipment import SHOWCASE

    weapons = {item.title for item in SHOWCASE if item.is_weapon}
    titles = await visible_titles(weapon_page)
    assert titles and set(titles) <= weapons, set(titles) - weapons


async def test_buying_asks_before_it_spends(shop_page):
    """«Купить» показывает окно с названием и ценой — и слушается отказа."""
    asked, sent = [], []

    def on_dialog(dialog):
        asked.append(dialog.message)
        asyncio.ensure_future(dialog.dismiss())

    async def catch(route):
        sent.append(route.request.post_data_json)
        await route.fulfill(
            status=200, content_type="application/json", body=json.dumps({})
        )

    shop_page.on("dialog", on_dialog)
    await shop_page.route("**/api/buy", catch)
    buy = shop_page.get_by_role("button", name="Купить").first
    label = await buy.inner_text()
    price = label.split("·")[1].split()[0]

    await buy.click()
    await shop_page.wait_for_timeout(200)

    assert sent == []  # отказались — кредиты на месте
    assert len(asked) == 1
    assert "Вы приобретаете предмет" in asked[0]
    assert f"за {price} кредитов" in asked[0]


async def test_a_thing_can_be_handed_back_to_the_shop(server):
    """Сдача в лавку: своё окно, свой текст, свой адрес."""
    from bot.game.market import buyback

    player = make_player()
    # вещь в рюкзаке, разбитая почти в труху: цена сдачи от этого не зависит
    player.gear = [OwnedItem(item=CATALOGUE["knuckles"], id=7, wear=19)]
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    paid = buyback(CATALOGUE["knuckles"])
    asked, sent = [], []

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        await page.wait_for_selector("#hero:not(.hidden)")

        def on_dialog(dialog):
            asked.append(dialog.message)
            asyncio.ensure_future(dialog.accept())

        async def catch(route):
            sent.append(route.request.post_data_json)
            await route.fulfill(
                status=200,
                content_type="application/json",
                body=json.dumps(
                    {
                        "card": card,
                        "shop": build_shop(player),
                        "handin": {
                            "title": "Кастет", "paid": paid, "credits": 223,
                        },
                    }
                ),
            )

        page.on("dialog", on_dialog)
        await page.route("**/api/handin", catch)
        await page.locator("#tab-bag").click()
        await page.wait_for_selector("#bag:not(.hidden)")

        hand = page.get_by_role("button", name="Сдать").first
        assert await hand.inner_text() == f"Сдать · {paid} 💰"

        await hand.click()
        await page.wait_for_timeout(300)

        assert "Вы сдаете Кастет в Лавку клуба" in asked[0]
        assert f"получите за это {paid} кредитов" in asked[0]
        assert sent == [{"item_id": 7}]
        await browser.close()


MARKET = {
    "credits": 300,
    "fee": 5,
    "sections": [
        {
            "slot": "weapon", "title": "Оружие", "emoji": "🔪", "open": 2,
            "items": [
                {
                    "id": 11, "code": "knife", "title": "Нож", "icon": "🔪",
                    "image": "", "slot": "weapon", "slot_title": "Оружие",
                    "price": 200, "payout": 190, "fee": 10, "seller_id": 43,
                    "seller": "Марла", "mine": False, "wear": 6, "max_wear": 20,
                    "wear_text": "6 из 20", "affordable": True, "can_equip": True,
                    "requirements": [], "bonuses": [], "shop_price": 110,
                },
                {
                    "id": 12, "code": "pipe", "title": "Деревянная бита",
                    "icon": "🏏", "image": "", "slot": "weapon",
                    "slot_title": "Оружие", "price": 400, "payout": 380,
                    "fee": 20, "seller_id": 42, "seller": "Растафарайчик",
                    "mine": True, "wear": 0, "max_wear": 20, "wear_text": "новая",
                    "affordable": False, "can_equip": True, "requirements": [],
                    "bonuses": [], "shop_price": 150,
                },
            ],
        }
    ],
    # Сервер кладёт свои лоты и в раздел, и отдельным списком: на
    # прилавке их больше нет, а на своей вкладке они и живут
    "mine": [
        {
            "id": 12, "code": "pipe", "title": "Деревянная бита",
            "icon": "🏏", "image": "", "slot": "weapon",
            "slot_title": "Оружие", "price": 400, "payout": 380,
            "fee": 20, "seller_id": 42, "seller": "Растафарайчик",
            "mine": True, "wear": 0, "max_wear": 20, "wear_text": "новая",
            "affordable": False, "can_equip": True, "requirements": [],
            "bonuses": [], "shop_price": 150,
        }
    ],
    "sellable": [
        {
            "id": 21, "code": "bandana", "title": "Бандана", "icon": "🧢",
            "image": "", "slot": "head", "slot_title": "Голова", "wear": 2,
            "max_wear": 20, "wear_text": "2 из 20", "min_price": 20,
            "max_price": 120, "hint": "От 20 до 120 💰", "shop_price": 40,
        }
    ],
}


async def open_market(pw, server, market=None):
    """Открыть комиссионку — она теперь свой дом на карте."""
    player = make_player()
    browser, page = await open_page(
        pw, server, build_card(player, TOKEN, viewer_id=player.user_id),
        build_shop(player, Service.CLOTHES), market=market or MARKET,
    )
    await page.wait_for_selector("#hero:not(.hidden)")
    await page.evaluate("showTab('shop'); pickShopSection('market')")
    await page.wait_for_selector("#shop-market:not(.hidden)")
    return browser, page


async def test_a_shop_screen_says_whose_counter_it_is(server):
    """Лавка одна не бывает: у каждой своё имя, и оно в заголовке.

    Раньше на вкладке «Магазины» лежали лавка клуба и комиссионка, и их
    переключали пузырями. Теперь это разные дома города, и попасть в них
    можно только ногами — переключать нечего.
    """
    async with async_playwright() as pw:
        player = make_player()
        browser, page = await open_page(
            pw, server, build_card(player, TOKEN, viewer_id=player.user_id),
            build_shop(player, Service.WEAPONS),
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "shop")
        await page.wait_for_selector(".shelf")

        assert "Оружейный магазин" in await page.locator("#shop-title").inner_text()
        assert await page.locator("#shop-sections").count() == 0
        assert await page.locator("#shop-club").is_visible()
        assert await page.locator("#shop-market").is_hidden()

        # комиссионка — другой дом, и открывается она из него
        await page.evaluate("pickShopSection('market'); showTab('shop')")
        await page.wait_for_selector("#shop-market:not(.hidden)")

        assert await page.locator("#shop-club").is_hidden()
        assert "Комиссионный магазин" in await page.locator("#shop-title").inner_text()
        await browser.close()


async def test_the_counter_holds_what_others_put_up(server):
    """На прилавке чужие вещи по полкам, и видно, кто их выставил.

    Своё на прилавок не попадает: комиссионка открывается покупателем, и
    листать собственный рюкзак ради чужого лота он не должен.
    """
    async with async_playwright() as pw:
        browser, page = await open_market(pw, server)

        assert "Клуб берёт 5%" in await page.locator("#market-note").inner_text()
        shelves = await page.locator("#market-body .shelf-head").all_inner_texts()
        assert len(shelves) == 1
        assert "Оружие" in shelves[0] and "лотов 1" in shelves[0]

        lots = await page.locator("#market-body .thing").all_inner_texts()
        assert len(lots) == 1, "на прилавке оказалось своё"
        assert "Продаёт: Марла" in lots[0]
        assert "🔧 Износ: 6 из 20" in lots[0]
        assert "200 💰 · в лавке 110 💰" in lots[0]
        await browser.close()


async def test_the_market_keeps_the_price_on_the_button_when_money_is_short(server):
    """И в комиссионке цена остаётся на кнопке, когда платить нечем."""
    poor = {
        **MARKET,
        "credits": 5,
        "sections": [
            {
                **MARKET["sections"][0],
                "items": [
                    {**MARKET["sections"][0]["items"][0], "affordable": False},
                ],
            }
        ],
    }
    async with async_playwright() as pw:
        browser, page = await open_market(pw, server, poor)

        buy = page.locator("#market-body .thing .btn").first
        assert await buy.inner_text() == "Купить · 200 💰"
        assert await buy.is_disabled()
        assert "Не хватает" not in await page.locator("#market-body").inner_text()
        await browser.close()


async def test_the_two_tabs_split_buying_from_selling(server):
    """Две вкладки: на прилавке чужое, на второй — своё и рюкзак."""
    async with async_playwright() as pw:
        browser, page = await open_market(pw, server)

        tabs = await page.locator("#market-tabs .chip").all_inner_texts()
        assert tabs == ["🛒 Прилавок · 1", "🤝 Продать своё · 2"]
        assert "on" in (await page.locator("#market-tabs .chip").first
                        .get_attribute("class"))

        await page.get_by_role("button", name="🤝 Продать своё · 2").click()
        said = await page.locator("#market-body").inner_text()
        assert "На продаже" in said and "В рюкзаке" in said
        # свой лот здесь, и его снимают, а не покупают
        assert "Твой лот" in said and "придёт 380 💰" in said
        assert "Бандана" in said
        # а чужого на этой вкладке нет
        assert "Продаёт: Марла" not in said
        assert "Клуб берёт 5%" in await page.locator("#market-note").inner_text()
        await browser.close()


async def test_a_lot_is_bought_by_its_number(server):
    """Покупка в комиссионке тоже спрашивает согласия — деньги-то те же."""
    sent, asked = [], []

    async with async_playwright() as pw:
        browser, page = await open_market(pw, server)

        async def catch(route):
            # GET и POST у комиссионки один адрес: считаем только действия
            if route.request.method == "POST":
                sent.append(route.request.post_data_json)
            await route.fulfill(
                status=200, content_type="application/json",
                body=json.dumps({**MARKET, "sections": []}),
            )

        def on_dialog(dialog):
            asked.append(dialog.message)
            asyncio.ensure_future(dialog.dismiss())

        await page.route("**/api/market", catch)
        page.on("dialog", on_dialog)

        # отказ — денег не тратим
        await page.get_by_role("button", name="Купить · 200 💰").click()
        await page.wait_for_timeout(200)
        assert sent == []
        assert "Вы приобретаете предмет Нож за 200 кредитов" in asked[0]

        page.remove_listener("dialog", on_dialog)
        page.on("dialog", lambda dialog: asyncio.ensure_future(dialog.accept()))
        await page.get_by_role("button", name="Купить · 200 💰").click()
        await page.wait_for_timeout(200)

        assert sent == [{"action": "buy", "lot_id": 11}]
        await browser.close()


async def test_your_own_lot_is_taken_back_not_bought(server):
    sent = []

    async with async_playwright() as pw:
        browser, page = await open_market(pw, server)

        async def catch(route):
            # GET и POST у комиссионки один адрес: считаем только действия
            if route.request.method == "POST":
                sent.append(route.request.post_data_json)
            await route.fulfill(
                status=200, content_type="application/json",
                body=json.dumps({**MARKET, "sections": []}),
            )

        await page.route("**/api/market", catch)
        await page.get_by_role("button", name="🤝 Продать своё · 2").click()
        await page.get_by_role("button", name="Снять с продажи").click()
        await page.wait_for_timeout(200)

        assert sent == [{"action": "withdraw", "lot_id": 12}]
        await browser.close()


async def test_your_gear_goes_on_sale_with_a_price(server):
    """Выставить можно то, что лежит в рюкзаке, и только в рамках цены."""
    sent = []

    async with async_playwright() as pw:
        browser, page = await open_market(pw, server)
        # Рюкзак — на второй вкладке: сдают своё там же, где снимают с продажи
        await page.get_by_role("button", name="🤝 Продать своё · 2").click()

        card = page.locator("#market-body .shelf").last
        assert "От 20 до 120 💰" in await card.inner_text()
        price = card.locator(".sell-price")
        assert await price.get_attribute("min") == "20"
        assert await price.get_attribute("max") == "120"
        assert await price.input_value() == "20"

        async def catch(route):
            if route.request.method == "POST":
                sent.append(route.request.post_data_json)
            await route.fulfill(
                status=200, content_type="application/json",
                body=json.dumps({**MARKET, "sellable": []}),
            )

        await page.route("**/api/market", catch)
        await price.fill("90")
        await page.get_by_role("button", name="Выставить").click()
        await page.wait_for_timeout(200)

        assert sent == [{"action": "sell", "item_id": 21, "price": 90}]
        await browser.close()


async def test_the_market_rereads_the_backpack_when_you_come_back(server):
    """Комиссионка не показывает вещь, которой в рюкзаке уже нет.

    Экран грузился один раз за сеанс: наденешь вещь или продай её — а в
    списке «выставить своё» она висела как живая, и Victor видел два бинта
    при одном в рюкзаке.
    """
    listings = [
        {**MARKET},
        {**MARKET, "sellable": []},  # бинт надели, выставлять больше нечего
    ]

    async def market_route(route):
        body = listings.pop(0) if len(listings) > 1 else listings[0]
        await route.fulfill(
            status=200, content_type="application/json", body=json.dumps(body)
        )

    async with async_playwright() as pw:
        player = make_player()
        browser, page = await open_page(
            pw, server, build_card(player, TOKEN, viewer_id=player.user_id),
            build_shop(player, Service.CLOTHES),
        )
        await page.route("**/api/market*", market_route)
        await page.wait_for_selector("#hero:not(.hidden)")
        await page.evaluate("showTab('shop'); pickShopSection('market')")
        await page.wait_for_selector("#shop-market:not(.hidden)")

        # Рюкзак живёт на второй вкладке комиссионки
        await page.get_by_role("button", name="🤝 Продать своё · 2").click()
        assert "Бандана" in await page.locator("#market-body").inner_text()

        # ушли на другую вкладку и вернулись — список перечитан
        await page.locator("#tab-hero").click()
        await open_screen(page, "shop")  # комиссионка помнит, что открыта она
        await page.wait_for_selector("text=В рюкзаке пусто")

        body = await page.locator("#market-body").inner_text()
        assert "Бандана" not in body
        # и это по-прежнему комиссионка, а не лавка клуба
        assert await page.locator("#shop-market").is_visible()
        await browser.close()


async def test_an_empty_market_says_so(server):
    async with async_playwright() as pw:
        browser, page = await open_market(
            pw, server, {**EMPTY_MARKET, "credits": 100}
        )

        assert "На прилавке пусто" in await page.locator("#market-note").inner_text()
        assert "Чужих вещей сейчас нет" in await page.locator("#market-body").inner_text()

        # А в рюкзаке пусто — это уже про вторую вкладку
        await page.get_by_role("button", name="🤝 Продать своё").click()
        assert "В рюкзаке пусто" in await page.locator("#market-body").inner_text()
        await browser.close()


async def test_the_club_counter_keeps_the_price_when_money_is_short(server):
    """Пустой кошелёк не стирает цену с кнопки лавки.

    Вместо числа на ней стояло «Не хватает кредитов», и прилавок
    переставал отвечать на единственный вопрос, ради которого на него
    смотрят: сколько это стоит. Мастерская и больница так не делают —
    теперь и лавка тоже.
    """
    poor = make_player()
    poor.credits = 0
    card = build_card(poor, TOKEN, viewer_id=poor.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, build_shop(poor, Service.CLOTHES)
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await page.evaluate("showTab('shop')")
        await page.wait_for_selector("#shop-list .thing .btn")

        buy = page.locator("#shop-list .thing .btn").first
        said = await buy.inner_text()
        assert said.startswith("Купить · ") and said.endswith("💰"), said
        assert await buy.is_disabled()
        assert "Не хватает" not in await page.locator("#shop-list").inner_text()
        await browser.close()


async def test_the_counter_has_no_level_filter_any_more(shop_page):
    """Фильтр остался один — тип вещи, и он не лента, а пузыри в несколько строк."""
    # именно фильтры прилавка: пузыри с разделами клуба живут своей жизнью
    labels = await shop_page.locator("#filter-type .chip").all_inner_texts()

    assert labels[0] == "Все"
    assert "Футболки" in labels
    assert not [label for label in labels if any(ch > "\u2000" for ch in label)], (
        "в фильтрах остались значки"
    )
    assert not [label for label in labels if "ур." in label], "уровни всё ещё в фильтрах"
    assert await shop_page.locator(".filters").count() == 0


async def test_locked_goods_stay_folded_at_the_end_of_the_shelf(weapon_page):
    """Закрытое по уровню видно только под кнопкой — это не фильтр, а раскладка."""
    titles = await visible_titles(weapon_page)
    assert "Кастет" in titles  # открыто по уровню
    assert "Уличный топор" not in titles  # закрыто, шестая ступень

    text = await weapon_page.locator("#shop-list").inner_text()
    assert "Показать закрытые" in text


# ---------- чужая карточка из чата боя ----------


@pytest.fixture
async def server(db):
    from bot.config import Config

    server = TestServer(create_app(FakeBot(), db, Config(bot_token=TOKEN)))
    await server.start_server()
    yield server
    await server.close()


async def test_the_arsenal_sheet_draws_every_thing_in_hand(server):
    """Сверочный лист оружейной: сто с лишним карточек, и переехавшие сверху.

    Лист живёт не в мини-аппе, а отдельной страницей на том же хосте, и
    открывается без подписи Telegram. Проверяется то, ради чего он
    сделан: вещи на месте, у переименованных стоит прежнее имя, пометка
    переживает перезагрузку, и страница не разъезжается по ширине.

    Картинки режем маршрутом, как и всюду: до бакета из проверки не
    дотянуться, а лист обязан стоять и без них.
    """
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(
            executable_path=CHROMIUM, args=["--no-proxy-server"]
        )
        page = await browser.new_page(viewport={"width": 1180, "height": 1400})
        await page.route(IMAGES, lambda route: route.abort())
        await page.goto(str(server.make_url("/arsenal")), wait_until="domcontentloaded")
        await page.wait_for_selector(".card")

        assert await page.locator(".card").count() == 105
        # Снятое с прилавка по умолчанию не показывается: шестнадцать
        # вещей ушли из игры, и в настройке характеристик они мешают
        assert await page.locator(".card.gone").count() == 0
        await page.get_by_role("button", name="Снятые").click()
        await page.wait_for_timeout(150)
        assert await page.locator(".card.gone").count() == 16
        await page.get_by_role("button", name="Снятые").click()
        await page.wait_for_timeout(150)

        # Лист начинается с каталога, а не с недостач: первый вид по
        # правилам — колющее, и первой стоит его младшая вещь
        # Заголовки групп набраны прописными в вёрстке, поэтому сверяем
        # их в нижнем регистре: проверяется порядок, а не начертание
        heads = [
            head.lower() for head in await page.locator(".group h2").all_inner_texts()
        ]
        assert heads[:2] == ["ножи и кастеты", "топоры и секиры"], heads
        assert heads[-2:] == ["щит", "огнестрел"], heads
        first = await page.locator(".card").first.inner_text()
        assert "колющий урон" in first, first
        assert "на картинке" not in first, first
        # Обведена одна: полицейскую дубинку просили перерисовать
        # крупнее. Кнопка оставляет на листе ровно её
        assert await page.locator(".card.flag").count() == 1
        await page.get_by_role("button", name="Нужен арт").click()
        await page.wait_for_timeout(120)
        assert await page.locator(".card").count() == 1
        assert "дубинка" in (await page.locator(".card").inner_text()).lower()
        await page.get_by_role("button", name="Нужен арт").click()
        await page.wait_for_timeout(120)
        assert await page.locator(".card").count() == 105
        # А линию набора видно по второму переключателю
        await page.get_by_role("button", name="По наборам").click()
        await page.wait_for_timeout(120)
        lines = [
            head.lower() for head in await page.locator(".group h2").all_inner_texts()
        ]
        assert any(head.startswith("набор «") for head in lines), lines
        await page.get_by_role("button", name="По наборам").click()
        await page.wait_for_timeout(120)
        tally = await page.locator("#tally").inner_text()
        assert "121" in tally and "98" in tally and "16 снято с прилавка" in tally

        # Пометка остаётся в браузере: сервер её не хранит
        await page.locator(".card textarea").first.fill("проверка пометки")
        await page.wait_for_timeout(700)
        await page.reload(wait_until="domcontentloaded")
        await page.wait_for_selector(".card")
        kept = await page.locator(".card textarea").first.input_value()
        assert kept == "проверка пометки"

        for width in (1180, 390):
            await page.set_viewport_size({"width": width, "height": 1200})
            await page.wait_for_timeout(120)
            wide = await page.evaluate(
                "document.documentElement.scrollWidth > window.innerWidth + 1"
            )
            assert not wide, f"страница шире окна при {width}"
        await browser.close()


async def test_stranger_card_has_no_backpack_and_no_shop(server):
    """Имя бойца в чате открывает его карточку — без инвентаря и лавки."""
    stranger = make_player()
    stranger.credits = 777
    card = build_card(stranger, TOKEN, viewer_id=999)  # смотрит кто-то другой

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, query="?user_id=42")
        await page.wait_for_selector("#hero:not(.hidden)")

        assert await page.locator("#bar").is_hidden(), "чужому видна панель вкладок"
        assert await page.locator("#bag").is_hidden(), "чужому виден инвентарь"
        assert await page.locator("#shop").is_hidden(), "чужому видна лавка"

        # зато боец и его характеристики на месте
        assert await page.locator("#hero-name").inner_text() == stranger.nickname
        rows = await page.locator("#stats .hero-line").all_inner_texts()
        assert any("Сила" in row for row in rows)
        combat = await page.locator("#hero-stats").inner_text()
        for line in ("Урон", "Крит", "Уворот", "Сопротивление"):
            assert line in combat
        # кошелёк соседа не показываем
        assert "777" not in await page.locator("#record").inner_text()
        await browser.close()


async def test_the_bottom_bar_switches_four_screens(server):
    """Панель снизу: клуб, карта, инвентарь, персонаж.

    Магазинов на панели больше нет — они дома на карте, и лавка мага тоже
    (теперь это элитный магазин). Панель стала короче ровно настолько.

    Клана на панели нет: состав и имущество семьи лежат в особняке, а
    быстрая правка состава открывается окном из карточки.
    """
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        await page.wait_for_selector("#hero:not(.hidden)")

        assert await page.locator("#bar").is_visible()
        assert await page.locator(".bar-tab:visible").count() == 4
        assert await page.locator("#tab-clan").count() == 0
        # открывается карточка персонажа, её вкладка и подсвечена
        assert await page.locator("#tab-hero").get_attribute("class") == "bar-tab active"

        for tab in ("club", "map", "bag", "hero"):
            await page.locator("#tab-" + tab).click()
            await page.wait_for_selector("#" + tab + ":not(.hidden)")
            shown = [
                screen
                for screen in ("club", "map", "shop", "magic", "bag", "hero")
                if await page.locator("#" + screen).is_visible()
            ]
            assert shown == [tab], f"вместе с {tab} открыто {shown}"

        assert "Прилавок пуст" in await page.locator("#magic").inner_text()
        await browser.close()


# ---------- касса ----------


async def test_plus_next_to_the_credits_opens_the_cashdesk(server):
    """Кнопка «+» у наличных ведёт в кассу и возвращает обратно.

    Кошельки стоят над рюкзаком, а не строкой среди боевых показателей:
    деньги нужны там, где покупают, а не рядом с рейтингом.
    """
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, build_shop(player), topup=build_topup(player)
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "bag")

        assert "214" in await page.locator("#wallets").inner_text()
        assert "214" not in await page.locator("#record").inner_text()
        await page.locator("#wallets .plus").click()

        await page.wait_for_selector("#topup:not(.hidden)")
        assert await page.locator("#card").is_hidden()
        # Касса открывается пустой: пачки приезжают ответом сервера
        await page.wait_for_selector(".pack-title")
        titles = await page.locator(".pack-title").all_inner_texts()
        assert len(titles) == len(PACKS)
        assert PACKS[0].title in titles[0]
        # цена стоит на кнопке, выгода — рядом с названием
        assert f"{PACKS[-1].stars} ⭐" in await page.locator(".pack").last.inner_text()
        assert await page.locator(".pack-profit").count() == len(PACKS) - 1

        await page.get_by_role("button", name="← Назад").click()
        await page.wait_for_selector("#bag:not(.hidden)")
        await browser.close()


async def test_the_shop_purse_has_the_same_plus(server):
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, build_shop(player), topup=build_topup(player)
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "shop")
        await page.wait_for_selector("#shop:not(.hidden)")

        await page.locator("#shop-purse .plus").click()
        await page.wait_for_selector("#topup:not(.hidden)")

        # «назад» из кассы возвращает в лавку, а не на карточку
        await page.get_by_role("button", name="← Назад").click()
        await page.wait_for_selector("#shop:not(.hidden)")
        await browser.close()


async def test_a_stranger_sees_no_plus(server):
    stranger = make_player()
    card = build_card(stranger, TOKEN, viewer_id=999)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, query="?user_id=42")
        await page.wait_for_selector("#hero:not(.hidden)")
        assert await page.locator(".plus").count() == 0
        await browser.close()


# ---------- образ и снятие вещей ----------


def look_row(look, current: str, owned: bool) -> dict:
    return {
        "code": look.code,
        "title": look.title,
        "emoji": look.emoji,
        "image": "",
        "gender": look.gender,
        "price": look.price,
        "note": look.note,
        "owned": owned,
        "current": look.code == current,
        "affordable": True,
    }


def wardrobe(
    current: str = "rookie", gender: str = "male", bought: tuple = (),
    class_code: str = "warrior",
) -> dict:
    """Гардероб, как его отдаёт сервер: только свои образы.

    Витриной он быть перестал: платные лица продают в барбершопе и в
    салоне красоты, а в карточке лежит купленное и открытое всем.
    """
    from bot.game.looks import LOOKS

    def mine(look) -> bool:
        if look.pro or look.gender != gender:
            # Старая выдача видна только хозяину, чужой пол — никому
            return False
        if look.for_class and look.for_class != class_code:
            # Классовый образ чужого класса в гардероб не идёт
            return False
        return not look.paid or look.code in bought

    return {
        "credits": 1200,
        "looks": [look_row(look, current, True) for look in LOOKS if mine(look)],
    }


def barber_shelf(
    place: str = "barbershop", gender: str = "male", mine: bool = True,
    current: str = "rookie", bought: tuple = (),
) -> dict:
    """Полка дома: все образы его пола, с ценой и причиной отказа."""
    from bot.game.locations import get_location
    from bot.game.looks import GENDER_TITLES, LOOK_PRICE, LOOKS

    shelf = []
    for look in LOOKS:
        # Классовые образы на полку не идут: их не продают — они и так
        # твои с первого дня. Старую выдачу тем более не продают
        if look.pro or look.starter or look.gender != gender:
            continue
        row = look_row(look, current, not look.paid or look.code in bought)
        row["can_buy"] = bool(not row["owned"] and mine)
        row["why"] = (
            ""
            if row["can_buy"]
            else "Этот образ и так твой: надевай в карточке."
            if row["owned"]
            else "Здесь делают мужские образы, и берут их мужчины."
        )
        shelf.append(row)
    return {
        "title": get_location(place).title,
        "place": place,
        "sells": gender,
        "sells_title": GENDER_TITLES[gender],
        "mine": mine,
        "price": LOOK_PRICE,
        "credits": 1200,
        "shelf": shelf,
        "note": "Образ покупается раз и навсегда.",
        "said": "",
    }


async def test_tapping_the_avatar_opens_the_wardrobe(server):
    """По аватару открывается своё: три открытых и купленное.

    Витрины в гардеробе больше нет — цен на нём не осталось вовсе, и
    записка говорит, куда идти за новым лицом.
    """
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, build_shop(player),
            looks=wardrobe(bought=("veteran",)),
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        assert await page.locator("#sheet").is_hidden()

        await page.locator("#hero-avatar").click()
        await page.wait_for_selector("#sheet:not(.hidden)")

        # Образ класса, три открытых и один купленный
        assert await page.locator(".look").count() == 5
        assert await page.locator(".look.current .look-title").inner_text() == "Новичок"
        # Цен в гардеробе нет: всё на нём уже своё
        tags = await page.locator(".look-tag").all_inner_texts()
        assert not [tag for tag in tags if "💰" in tag]
        assert "куплен" in tags
        note = await page.locator("#sheet-note").inner_text()
        assert "барбершопе" in note and "салоне красоты" in note

        await page.locator("#sheet-close").click()
        assert await page.locator("#sheet").is_hidden()
        await browser.close()


async def test_the_wardrobe_of_a_woman_holds_womens_looks(server):
    """Гардероб приходит своего пола, и делить его на группы нечего."""
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, build_shop(player),
            looks=wardrobe(current="rebel", gender="female"),
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await page.locator("#hero-avatar").click()
        await page.wait_for_selector("#sheet:not(.hidden)")
        # Всплывашка открывается пустой: гардероб приезжает ответом
        # сервера, и `all_inner_texts` его не ждёт
        await page.wait_for_selector(".look-title")

        titles = await page.locator(".look-title").all_inner_texts()
        assert "Бунтарка" in titles and "Барменша" in titles
        assert "Новичок" not in titles, "мужские образы на женскую страницу не идут"
        # Одна группа — один список: заголовок над ним только занимал строку
        assert await page.locator(".look-group").count() == 0
        assert await page.locator(".look-grid").count() == 1
        await browser.close()


async def test_a_stranger_cannot_change_your_look(server):
    stranger = make_player()
    card = build_card(stranger, TOKEN, viewer_id=999)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, query="?user_id=42")
        await page.wait_for_selector("#hero:not(.hidden)")

        await page.locator("#hero-avatar").click()
        assert await page.locator("#sheet").is_hidden(), "чужой открыл гардероб"
        await browser.close()


async def test_taking_a_worn_item_off_shows_what_is_being_lost(server):
    """Перед снятием — створка со свойствами вещи и две кнопки.

    Промахнуться по слоту легко, а голое «вы уверены?» не говорит, что
    именно уходит с бойца: брони на двух зонах или прибавки, на которой
    держится соседняя вещь.
    """
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        await page.wait_for_selector("#hero:not(.hidden)")
        await page.locator("#tab-bag").click()

        calls = []
        await page.route("**/api/unequip", lambda route: calls.append(route.request.url))
        page.on("dialog", lambda dialog: asyncio.ensure_future(dialog.dismiss()))

        await page.locator("#slots-left .slot:not(.empty)").first.click()
        await page.wait_for_selector("#sheet:not(.hidden)")

        said = await page.locator("#sheet").inner_text()
        assert "Деревянная бита" in said
        assert "Даёт надетой" in said and "Урон" in said, "свойств не показали"
        buttons = page.locator("#sheet .thing-buttons .btn")
        assert await buttons.count() == 2
        assert await buttons.nth(0).inner_text() == "Оставить"
        assert await buttons.nth(1).inner_text() == "Снять"
        assert not calls, "вещь сняли, ничего не спросив"
        await browser.close()


async def test_the_item_opens_as_a_window_in_the_middle(server):
    """Вещь показывают окном посередине, а не листом от нижнего края.

    Лист хорош для длинного списка — гардероб листают, — а у вещи одна
    карточка и две кнопки: в листе они оказывались бы у самого края, где
    их задевают ладонью, а половина экрана уходила бы в пустоту.
    """
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        await page.wait_for_selector("#hero:not(.hidden)")
        await page.locator("#tab-bag").click()
        await page.locator("#slots-left .slot:not(.empty)").first.click()
        await page.wait_for_selector("#sheet:not(.hidden)")

        window = await page.locator(".sheet-body").bounding_box()
        screen = page.viewport_size
        # Не прижато ни к низу, ни к краям: между окном и краями есть поля
        assert window["y"] > 1, "окно начинается от верхнего края"
        assert screen["height"] - (window["y"] + window["height"]) > 1
        assert window["x"] > 1 and window["x"] + window["width"] < screen["width"] - 1
        # И стоит по середине: поля сверху и снизу равны
        below = screen["height"] - (window["y"] + window["height"])
        assert abs(window["y"] - below) <= 2, f"{window['y']} и {below}"
        await browser.close()


async def test_the_wardrobe_stays_a_sheet_from_the_bottom(server):
    """Гардероб остаётся листом снизу: его листают, а не читают целиком."""
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    looks = {"credits": 100, "looks": [], "note": ""}

    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, build_shop(player), looks=looks
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await page.locator("#hero-avatar").click()
        await page.wait_for_selector("#sheet:not(.hidden)")

        window = await page.locator(".sheet-body").bounding_box()
        screen = page.viewport_size
        assert abs(window["y"] + window["height"] - screen["height"]) <= 1
        assert "middle" not in (await page.locator("#sheet").get_attribute("class"))
        await browser.close()


async def test_keeping_the_item_closes_the_window_and_changes_nothing(server):
    """«Оставить» — это выход без последствий."""
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        await page.wait_for_selector("#hero:not(.hidden)")
        await page.locator("#tab-bag").click()

        calls = []
        await page.route("**/api/unequip", lambda route: calls.append(route.request.url))

        await page.locator("#slots-left .slot:not(.empty)").first.click()
        await page.wait_for_selector("#sheet:not(.hidden)")
        await page.locator("#sheet .thing-buttons .btn").first.click()

        await page.wait_for_selector("#sheet", state="hidden")
        assert not calls, "вещь сняли, хотя её оставили"
        await browser.close()


async def test_pressing_take_off_undresses_and_closes(server):
    """«Снять» уносит вещь в рюкзак и закрывает створку.

    Закрывать нужно до запроса: карточка после снятия перерисовывается
    целиком, и оставленная поверх створка показывала бы вещь, которой на
    бойце уже нет.
    """
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    asked = []

    async def undress(route):
        asked.append(route.request.post_data)
        await route.fulfill(
            status=200, content_type="application/json",
            body=json.dumps(build_card(player, TOKEN, viewer_id=42)),
        )

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        await page.wait_for_selector("#hero:not(.hidden)")
        await page.locator("#tab-bag").click()
        await page.route("**/api/unequip", undress)

        await page.locator("#slots-left .slot:not(.empty)").first.click()
        await page.wait_for_selector("#sheet:not(.hidden)")
        await page.locator("#sheet .thing-buttons .btn").nth(1).click()

        await page.wait_for_selector("#sheet", state="hidden")
        assert json.loads(asked[0]) == {"slot": "weapon"}
        await browser.close()


async def test_the_character_screen_has_no_take_off_button(server):
    """На экране персонажа створка только рассказывает — снимают в инвентаре."""
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        await page.wait_for_selector("#hero:not(.hidden)")

        await page.locator("#hero-slots-left .slot:not(.empty)").first.click()
        await page.wait_for_selector("#sheet:not(.hidden)")

        assert await page.locator("#sheet .thing-buttons").count() == 0
        assert "Снять — в инвентаре" in await page.locator("#sheet").inner_text()
        await browser.close()


async def test_the_body_cell_holds_the_jacket_and_the_shirt_under_it(server):
    """Одна клетка «тело»: картинкой верхняя одежда, в подсказке обе вещи."""
    player = make_player()
    player.gear = [
        OwnedItem(item=CATALOGUE["leather_jacket"], id=1, slot=Slot.JACKET),
        OwnedItem(item=CATALOGUE["club_tee"], id=2, slot=Slot.SHIRT),
    ]
    card = build_card(player, TOKEN, viewer_id=player.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        await page.wait_for_selector("#hero:not(.hidden)")

        cells = page.locator("#hero-slots-left .slot")
        body = cells.nth(3)  # голова, ожерелье, оружие, тело, пояс
        hint = await body.get_attribute("title")

        assert "Косуха — верхняя одежда" in hint
        assert "Клубная футболка — футболка" in hint  # обе вещи, хоть видно одну
        assert "empty" not in (await body.get_attribute("class"))

        # клетка без вещей называет место, а не вещь
        empty = await page.locator("#hero-slots-right .slot").nth(4).get_attribute(
            "title"
        )
        assert empty == "Пусто: вторая рука"
        await browser.close()


async def test_only_the_shirt_still_fills_the_body_cell(server):
    """Футболка без куртки — клетка занята ею, и снимается тоже она."""
    player = make_player()
    player.gear = [OwnedItem(item=CATALOGUE["club_tee"], id=2, slot=Slot.SHIRT)]
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    asked = []

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        await page.wait_for_selector("#hero:not(.hidden)")

        def on_dialog(dialog):
            asked.append(dialog.message)
            asyncio.ensure_future(dialog.dismiss())

        page.on("dialog", on_dialog)
        body = page.locator("#hero-slots-left .slot").nth(3)

        assert "empty" not in (await body.get_attribute("class"))
        assert "Клубная футболка — футболка" in await body.get_attribute("title")

        # Снимают в инвентаре: на экране персонажа клетка только рассказывает
        await page.locator("#tab-bag").click()
        await page.locator("#slots-left .slot").nth(3).click()
        await page.wait_for_selector("#sheet:not(.hidden)")

        assert "Клубная футболка" in await page.locator("#sheet-title").inner_text()
        assert await page.locator("#sheet .thing-buttons .btn").count() == 2
        assert not asked, "спросили окном вместо створки"
        await browser.close()


async def test_a_ring_asks_which_cell_instead_of_three_buttons(server):
    """У кольца одна кнопка «Надеть», а клетку выбирают в окне.

    Клеток под кольцо три, и они равноправны. Три кнопки подряд ничего об
    этом не говорили: вторая и третья звались «Во вторую руку» — подпись
    от оружия, к кольцу не имеющая отношения. Теперь кнопка одна, а окно
    показывает все три клетки и то, что в них лежит: пустую видно пустой,
    занятую — с её кольцом, и нажатие на такую кольцо меняет.
    """
    player = make_player()
    worn = CATALOGUE["set_sport_ring"]
    # Одно кольцо уже на бойце, второе лежит в рюкзаке
    player.gear.append(OwnedItem(item=worn, id=2, slot=Slot.RING_MIDDLE))
    player.gear.append(OwnedItem(item=CATALOGUE["ring_strength"], id=3))
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    calls = []

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        await page.wait_for_selector("#hero:not(.hidden)")
        await page.locator("#tab-bag").click()

        async def equip(route):
            calls.append(route.request.post_data_json)
            await route.fulfill(
                status=200, content_type="application/json", body=json.dumps(card)
            )

        await page.route("**/api/equip", equip)

        # Кнопка одна, и она ничего не надевает сама
        row = page.locator("#bag-list .thing", has_text="Кольцо силы")
        buttons = row.locator(".thing-buttons .btn")
        assert await buttons.nth(0).inner_text() == "Надеть"
        await buttons.nth(0).click()
        await page.wait_for_selector("#sheet:not(.hidden)")
        assert not calls, "кольцо надели, не спросив клетку"

        assert "В какой слот?" in await page.locator("#sheet-title").inner_text()
        cells = page.locator(".ring-cell")
        assert await cells.count() == 3
        names = await page.locator(".ring-cell-name").all_inner_texts()
        # Средняя клетка занята, две другие пусты — и это видно
        assert names == ["Пусто", worn.title, "Пусто"]

        # Нажатие на занятую клетку меняет кольцо именно в ней
        await cells.nth(1).click()
        await page.locator("#sheet").wait_for(state="hidden")
        assert calls == [{"item_id": 3, "slot": "ring_middle"}]
        await browser.close()


async def test_the_character_doll_tells_about_a_thing_instead_of_undressing(server):
    """На экране персонажа клетка рассказывает о вещи, а не снимает её.

    Снять вещь нажатием там, куда заходят посмотреть характеристики, —
    из тех потерь, за которые игра получает своё «опять слетело».
    """
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    asked, calls = [], []

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        await page.wait_for_selector("#hero:not(.hidden)")
        await page.route("**/api/unequip", lambda route: calls.append(route.request.url))
        page.on("dialog", lambda dialog: asked.append(dialog.message))

        await page.locator("#hero-slots-left .slot:not(.empty)").first.click()
        await page.wait_for_selector("#sheet:not(.hidden)")

        said = await page.locator("#sheet").inner_text()
        assert "Деревянная бита" in said
        assert "Даёт надетой" in said and "Урон" in said, "свойств не показали"
        assert "Снять — в инвентаре" in said, "не сказали, где снимают"
        assert not asked, "экран персонажа спросил про снятие"
        assert not calls, "вещь сняли с экрана персонажа"
        await browser.close()


async def test_a_thing_on_its_last_legs_is_visible_in_the_doll(server):
    """Запаса осталось на три боя — клетка светится и носит ключ.

    Вещь рассыпается надетой и посреди боя, а рюкзак открывают не каждый
    день. Поэтому предупреждение живёт там, куда боец и так смотрит.
    """
    player = make_player()
    player.gear = [OwnedItem(item=CATALOGUE["pipe"], id=1, wear=17, slot=Slot.WEAPON)]
    card = build_card(player, TOKEN, viewer_id=player.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        await page.wait_for_selector("#hero:not(.hidden)")

        cell = page.locator("#hero-slots-left .slot:not(.empty)").first
        assert "aging" in (await cell.get_attribute("class"))
        assert await cell.locator(".slot-wear").count() == 1
        assert "Износ: 17/20" in await cell.get_attribute("title")
        await browser.close()


async def test_the_last_fight_of_a_thing_is_said_out_loud(server):
    """Последний пункт запаса — красная клетка и прямые слова."""
    player = make_player()
    player.gear = [OwnedItem(item=CATALOGUE["pipe"], id=1, wear=19, slot=Slot.WEAPON)]
    card = build_card(player, TOKEN, viewer_id=player.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        await page.wait_for_selector("#hero:not(.hidden)")

        cell = page.locator("#hero-slots-left .slot:not(.empty)").first
        assert "dying" in (await cell.get_attribute("class"))
        assert "ещё один бой" in await cell.get_attribute("title")
        await browser.close()


async def test_the_wear_mark_is_a_traffic_light_of_three_squares(server):
    """Цветной квадрат в углу: жёлтый за три боя, оранжевый за два, красный за один.

    Сам символ и есть предупреждение: цвет рисует он, а не подложка под
    ним. Поэтому сверяем символ, а не посчитанный браузером фон.
    """
    player = make_player()

    async def paint(wear):
        player.gear = [
            OwnedItem(item=CATALOGUE["pipe"], id=1, wear=wear, slot=Slot.WEAPON)
        ]
        card = build_card(player, TOKEN, viewer_id=player.user_id)
        browser, page = await open_page(pw, server, card, build_shop(player))
        await page.wait_for_selector("#hero-slots-left .slot-wear")
        mark = page.locator("#hero-slots-left .slot-wear").first
        said = await mark.inner_text()
        hint = await mark.get_attribute("title")
        await browser.close()
        return said.strip(), hint

    async with async_playwright() as pw:
        # У трубы запас 20: износ 17 — три боя, 18 — два, 19 — один
        three, three_hint = await paint(17)
        two, _ = await paint(18)
        one, one_hint = await paint(19)

    assert (three, two, one) == ("🟨", "🟧", "🟥")
    assert "3 боя" in three_hint and "1 бой" in one_hint


async def test_the_wear_mark_carries_no_icon_and_no_backing(server):
    """Ни ключа внутри, ни кружка под ним: квадрат сам сплошной."""
    player = make_player()
    player.gear = [OwnedItem(item=CATALOGUE["pipe"], id=1, wear=18, slot=Slot.WEAPON)]
    card = build_card(player, TOKEN, viewer_id=player.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        await page.wait_for_selector("#hero-slots-left .slot-wear")

        mark = page.locator("#hero-slots-left .slot-wear").first
        assert "🔧" not in await mark.inner_text(), "ключа внутри быть не должно"
        dressed = await mark.evaluate(
            "node => {"
            "  const style = getComputedStyle(node);"
            "  return {"
            "    back: style.backgroundColor,"
            "    ring: style.boxShadow,"
            "    round: style.borderTopLeftRadius,"
            "  };"
            "}"
        )
        assert dressed["back"] in ("rgba(0, 0, 0, 0)", "transparent"), dressed
        assert dressed["ring"] == "none", dressed
        await browser.close()


async def test_the_wrench_shows_up_only_in_the_last_three_fights(server):
    """Четыре боя в запасе — ключа ещё нет, три — уже есть."""
    player = make_player()

    async def badges(wear):
        player.gear = [
            OwnedItem(item=CATALOGUE["pipe"], id=1, wear=wear, slot=Slot.WEAPON)
        ]
        card = build_card(player, TOKEN, viewer_id=player.user_id)
        browser, page = await open_page(pw, server, card, build_shop(player))
        await page.wait_for_selector("#hero:not(.hidden)")
        count = await page.locator("#hero-slots-left .slot-wear").count()
        await browser.close()
        return count

    async with async_playwright() as pw:
        assert await badges(16) == 0, "за четыре боя до конца ключа ещё нет"
        assert await badges(17) == 1, "за три боя ключ уже нужен"


async def test_a_thing_with_a_long_life_ahead_says_nothing(server):
    """Целая вещь не кричит: предупреждение стоит только под конец."""
    player = make_player()  # обрезок трубы с износом 3 из 20
    card = build_card(player, TOKEN, viewer_id=player.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        await page.wait_for_selector("#hero:not(.hidden)")

        cell = page.locator("#hero-slots-left .slot:not(.empty)").first
        classes = await cell.get_attribute("class")
        assert "aging" not in classes and "dying" not in classes
        assert await cell.locator(".slot-wear").count() == 0
        await browser.close()


async def test_the_bag_counts_the_fights_a_thing_has_left(server):
    """В рюкзаке у доживающей вещи написано, сколько ей осталось."""
    player = make_player()
    player.gear = [OwnedItem(item=CATALOGUE["pipe"], id=1, wear=18)]
    card = build_card(player, TOKEN, viewer_id=player.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        await page.wait_for_selector("#hero:not(.hidden)")
        await page.locator("#tab-bag").click()

        wear = page.locator("#bag-list .thing-wear").first
        said = await wear.inner_text()
        assert "18/20" in said and "в запасе 2 боя" in said
        assert "aging" in (await wear.get_attribute("class"))
        await browser.close()


async def test_the_character_sheet_stands_in_boxes(server):
    """Раздел разложен по коробкам, и каждая отвечает на свой вопрос.

    Прежде это был один список в сорок строк: найти в нём нужное число
    можно было только сверху вниз. Коробка — это вопрос, с которым в
    раздел заходят: сколько рейтинга, что по бою, чем бью, чем закрыт.
    """
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        await page.wait_for_selector("#hero-stats")

        # Заголовки набраны прописными через `text-transform`, и
        # браузер отдаёт их такими же: сверяем слова, а не регистр
        heads = await page.locator("#hero-stats .hero-sub").all_inner_texts()
        # Владение стоит сразу за раздачей очков: обе коробки о том, что
        # боец выбрал сам, — и только ниже начинается бой. Столбцов у
        # владения два, как у атаки с защитой: вид оружия и навык боя —
        # разные очки, и раздаются они порознь
        assert [one.lower() for one in heads] == [
            "характеристики",
            "бои",
            "владение оружием",
            "навыки боя",
            "атака",
            "защита",
            "модификаторы",
        ], heads

        # Место рождения и дата — под всем, одной подписью. Место
        # берём из карточки: у свежего бойца в модели его ещё нет, а
        # сервер подставляет город сам
        born = await page.locator("#hero-born").inner_text()
        assert "Место рождения" in born
        assert card["birthplace"] in born
        assert card["birthday"] in born
        await browser.close()


async def test_the_figures_are_narrow_but_the_column_stays_even(server):
    """Цифры — обычным шрифтом с табличными знаками, а не моноширинным.

    Моноширинная гарнитура стояла ради ровного столбца, и платили за неё
    шириной: «15 (14 + 1)» в узкой коробке упиралось в край. Табличные
    знаки дают ту же ровность в обычном шрифте — он у́же.
    """
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        await page.wait_for_selector("#hero-stats .hero-line-value")

        value = page.locator("#hero-stats .hero-line-value").first
        assert await value.evaluate(
            "(o) => getComputedStyle(o).fontVariantNumeric"
        ) == "tabular-nums"
        # Семейство то же, что у текста вокруг: своей гарнитуры у цифр
        # больше нет, и моноширинной в том числе
        same = await page.evaluate(
            "() => { const o = document.querySelector('#hero-stats .hero-line-value');"
            "  return [getComputedStyle(o).fontFamily,"
            "          getComputedStyle(document.body).fontFamily]; }"
        )
        assert same[0] == same[1], same

        # И оно у́же прежнего: меряем ту же строку тем же кеглем в обоих
        # шрифтах. Ровность столбца тут не проверить — `tabular-nums`
        # опирается на таблицу признаков самого шрифта, а в этом
        # браузере системный шрифт подменён запасным, у которого её
        # может не быть вовсе. Объявление проверено выше, остальное —
        # дело устройства
        pair = await page.evaluate(
            """() => {
                const probe = document.createElement('span');
                probe.style.cssText =
                    'position:fixed;font-weight:700;font-size:12.5px;'
                    + 'font-variant-numeric:tabular-nums';
                probe.textContent = '15 (14 + 1) 1306';
                document.body.appendChild(probe);
                const now = probe.getBoundingClientRect().width;
                probe.style.fontFamily = 'ui-monospace, "SF Mono", Menlo, monospace';
                const was = probe.getBoundingClientRect().width;
                probe.remove();
                return [now, was];
            }"""
        )
        assert pair[0] < pair[1], pair
        await browser.close()


async def test_the_rating_stands_under_the_level_and_over_the_moves(server):
    """Рейтинг — не характеристика, и за кнопку раздела он не убран.

    Место в клубе спрашивают так же часто, как уровень, поэтому строка
    стоит сразу под уровнем и над приёмами, а не первой коробкой в
    характеристиках: туда за ним пришлось бы заходить.
    """
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    # Приёмы в разметке всегда, но на экране — только когда они есть:
    # без них блоку под рейтингом неоткуда взяться
    card["abilities"] = abilities_state(
        {"code": "strong_hit", "title": "Сильный удар", "icon": "👊",
         "image": "", "note": "+15 урона.", "tier": 1, "cost": 3},
        next_tier=3,
    )

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        await page.wait_for_selector("#hero-rating .hero-elo")
        await page.wait_for_selector("#skills-box:not(.hidden)")

        # Не внутри раздела: иначе он пропадал бы вместе с ним
        assert await page.locator("#hero-stats #hero-rating").count() == 0

        level = await page.locator("#progress").bounding_box()
        rating = await page.locator("#hero-rating").bounding_box()
        moves = await page.locator("#skills-box").bounding_box()
        assert level["y"] + level["height"] <= rating["y"] + 1
        assert rating["y"] + rating["height"] <= moves["y"] + 1
        # Строкой во всю ширину — как и уровень над ней
        assert abs(rating["width"] - level["width"]) < 2

        # И остаётся на месте, когда раздел переключили на документы
        await page.get_by_role("button", name="Документы").click()
        await page.wait_for_selector("#hero-papers")
        assert await page.locator("#hero-rating").is_visible()
        await browser.close()


@pytest.mark.parametrize("dark", [False, True])
async def test_the_level_frame_is_the_same_box_as_the_rest(server, dark):
    """Рамка уровня набрана тем же фоном и рамкой, что коробки раздела.

    Плоская панель рядом с ними выглядела плотнее и читалась как блок
    из другой вёрстки.
    """
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        await page.wait_for_selector("#hero-stats .hero-duo .hero-box")
        if dark:
            await page.evaluate("() => document.body.classList.add('dark')")

        async def look(where):
            return await page.evaluate(
                """(sel) => {
                    const css = getComputedStyle(document.querySelector(sel));
                    return [
                        css.backgroundColor,
                        css.backgroundImage,
                        css.borderTopColor,
                        css.borderTopWidth,
                        css.borderTopLeftRadius,
                    ];
                }""",
                where,
            )

        тема = "тёмная" if dark else "светлая"
        assert await look("#progress") == await look(
            "#hero-stats .hero-duo .hero-box"
        ), тема
        await browser.close()


async def test_the_rating_row_wears_metal_only_for_a_prize_place(server):
    """Призовое место — золотом и медалью, обычное — просто подписью.

    Золото на этом экране одно, и поэтому оно и значит «призовое».
    Золотая рамка вокруг четырнадцатого места обещала бы награду,
    которой нет.
    """
    player = make_player()

    async def open_with(pw, place):
        card = build_card(player, TOKEN, viewer_id=player.user_id)
        card["record"]["week_place"] = place
        return await open_page(pw, server, card, build_shop(player), images=True)

    async with async_playwright() as pw:
        browser, page = await open_with(pw, 1)
        await page.wait_for_selector("#hero-rating .hero-elo")
        assert "prize" in (await page.locator("#hero-rating").get_attribute("class"))
        # Медаль — та же, что в рейтинге недели, и из того же бакета
        await page.wait_for_selector("#hero-rating .hero-medal")
        from bot.game.art import REDESIGN

        where = await page.locator("#hero-rating .hero-medal").get_attribute("src")
        assert where == REDESIGN + "/rank_1.webp", where
        await browser.close()

        browser, page = await open_with(pw, 14)
        await page.wait_for_selector("#hero-rating .hero-elo")
        assert "prize" not in (
            await page.locator("#hero-rating").get_attribute("class")
        )
        assert await page.locator("#hero-rating .hero-medal").count() == 0
        assert await page.locator(".hero-place").inner_text() == "14 место"
        await browser.close()


async def test_the_rating_row_holds_its_place_through_an_action(server):
    """Место не мигает от каждой покупки.

    Оно приезжает только с самой карточкой, а в ответ на действие
    сервер шлёт её же без места: считать недельный рейтинг по десятку
    раз в минуту ради одного числа незачем. Страница место помнит.
    """
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    card["record"]["week_place"] = 2

    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, build_shop(player), images=True
        )
        await page.wait_for_selector("#hero-rating.prize")

        # Пришла карточка без места — ровно такая, какой её шлёт
        # любой ответ на действие
        await page.evaluate(
            "card => { delete card.record.week_place; render(card, true); }",
            card,
        )
        assert "prize" in (await page.locator("#hero-rating").get_attribute("class"))
        await browser.close()


async def test_a_weaponless_fighter_is_told_so_in_words(server):
    """Безоружному пишут «нет», а не оставляют пустую строку.

    Пустая строка на месте оружия читается как «ещё не посчитали», а
    не как «оружия нет».
    """
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    card["combat"]["weapon_damage"] = []

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        await page.wait_for_selector("#hero-attack .hero-line")

        # Урон берём из самой карточки, а не вписываем числом: он
        # считается из характеристик и класса, и подогнанное руками
        # число разошлось бы с ними на первой же правке баланса
        hands = card["combat"]
        rows = await page.locator("#hero-attack .hero-line").all_inner_texts()
        assert rows == [
            f"Урон\n{hands['damage_min']}–{hands['damage_max']}",
            "Оружие\nнет",
        ], rows
        await browser.close()


async def test_a_second_weapon_gets_its_own_line(server):
    """Второе оружие — своей строкой, и только когда оно есть."""
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    card["combat"]["weapon_damage"] = [
        {"title": "Нож", "icon": "🗡", "min": 6, "max": 14},
        {"title": "Кастет", "icon": "👊", "min": 4, "max": 9},
    ]

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        await page.wait_for_selector("#hero-attack .hero-line")

        names = await page.locator("#hero-attack .hero-line-name").all_inner_texts()
        assert names == ["Урон", "Оружие", "Оружие 2"], names
        await browser.close()


async def test_the_hero_screen_reads_without_extra_icons(server):
    """Характеристики без значков, броня по строке на зону, шкала опыта."""
    player = make_player()
    player.gear = [OwnedItem(item=CATALOGUE["moto_helmet"], id=1, slot=Slot.HEAD)]
    card = build_card(player, TOKEN, viewer_id=player.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        await page.wait_for_selector("#hero:not(.hidden)")

        stats = await page.locator("#stats .hero-line-name").all_inner_texts()
        assert stats == ["Сила", "Проворство", "Интуиция", "Выносливость"]

        # На месте прежних четырёх строк — шкала: ни «До уровня», ни
        # «До улучшения», ни «ап» в ней не осталось
        progress = await page.locator("#progress").inner_text()
        assert "До следующего апгрейда" in progress
        assert "До улучшения" not in progress and "До апа" not in progress
        assert "До уровня" not in progress
        assert await page.locator("#progress .xp").count() == 1

        # Бой разложен по двум коробкам: чем бью — слева, чем закрыт —
        # справа, проценты отдельно под ними
        attack = await page.locator("#hero-attack .hero-line-name").all_inner_texts()
        assert attack[0] == "Урон"
        mods = await page.locator(
            "#hero-mods-left .hero-line-name, #hero-mods-right .hero-line-name"
        ).all_inner_texts()
        assert "Крит" in mods and "Пробитие" in mods

        # Броня — по строке на зону, без значков и без общей строки «Броня»
        zones = await page.locator("#hero-guard .hero-line-name").all_inner_texts()
        assert zones == ["Голова", "Корпус", "Живот", "Пояс", "Ноги"], zones
        head = page.locator("#hero-guard .hero-line").filter(has_text="Голова").first
        low, high = CATALOGUE["moto_helmet"].armor_min, CATALOGUE["moto_helmet"].armor_max
        assert await head.inner_text() == f"Голова\n{low}–{high}"
        assert "🛡 Броня" not in await page.locator("#hero-stats").inner_text()

        # Незакрытая зона — ноль, а не пропущенная строка: ноль отвечает
        # на вопрос «чем я закрыт», а пропуск ответа не даёт
        legs = page.locator("#hero-guard .hero-line").filter(has_text="Ноги").first
        assert await legs.inner_text() == "Ноги\n0"
        await browser.close()


async def test_a_percentage_says_when_the_ceiling_cut_it(server):
    """Вещи дали выше потолка — карточка это объясняет, а не молчит.

    Режущих потолков осталось два: контрудар и стойкость блока. У пар
    «уворот — точность» и «крит — антикрит» потолок итога намеренно
    поставлен выше всего, что можно собрать: они спорят вычитанием, и
    резать итог значило бы решать бой потолком.
    """
    from bot.game.stats import MAX_COUNTER_CHANCE, MAX_DODGE_TOTAL, NO_LIMITS

    if NO_LIMITS:
        pytest.skip("потолки сняты в bot/game/stats.py")
    ceiling = round(MAX_COUNTER_CHANCE * 100)
    player = make_player()
    player.agility = 80
    player.gear = [OwnedItem(item=CATALOGUE["lightsaber"], id=1, slot=Slot.WEAPON)]
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    assert card["combat"]["caps"]["counter_chance"]["capped"]

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        await page.wait_for_selector("#hero:not(.hidden)")
        await page.locator("#tab-hero").click()

        counter = page.locator(
            "#hero-mods-right .hero-line"
        ).filter(has_text="Контрудар").first
        # срезанный процент подписью не помечают — его красят золотом
        assert await counter.inner_text() == f"Контрудар\n{ceiling}%"
        assert await counter.locator(".hero-line-value.capped").count() == 1
        assert f"но выше {ceiling}% не растёт" in (
            await counter.get_attribute("title")
        )

        # а уворот золотом не горит: его потолок выше всего собираемого
        dodge = page.locator(
            "#hero-mods-left .hero-line"
        ).filter(has_text="Уворот").first
        assert await dodge.locator(".hero-line-value.capped").count() == 0
        assert MAX_DODGE_TOTAL >= 1.0
        assert "потолков сейчас нет" in await dodge.get_attribute("title")
        await browser.close()


async def test_a_percentage_says_when_there_is_no_ceiling(server):
    """Пока потолки сняты, строка не выдумывает предел, которого нет."""
    from bot.game.stats import NO_LIMITS

    if not NO_LIMITS:
        pytest.skip("потолки на месте — эта строка про их отсутствие")
    player = make_player()
    player.gear = [OwnedItem(item=CATALOGUE["sneakers"], id=1, slot=Slot.BOOTS)]
    card = build_card(player, TOKEN, viewer_id=player.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        await page.wait_for_selector("#hero:not(.hidden)")
        await page.locator("#tab-hero").click()

        dodge = page.locator(
            "#hero-mods-left .hero-line"
        ).filter(has_text="Уворот").first

        assert "потолок" not in await dodge.inner_text()
        assert "потолков сейчас нет" in await dodge.get_attribute("title")
        await browser.close()


async def test_the_card_catches_up_with_a_level_taken_in_a_fight(server):
    """Уровень взяли в бою — карточка догоняет сама, без перезапуска аппа.

    Раньше её читали один раз за сеанс: новый уровень и свободные очки
    появлялись только после того, как мини-апп закроют и откроют заново.
    """
    player = make_player()
    grown = make_player()
    grown.level = player.level + 1
    grown.free_points = 3
    before = build_card(player, TOKEN, viewer_id=player.user_id)
    after = build_card(grown, TOKEN, viewer_id=grown.user_id)
    # Что отдаёт сервер прямо сейчас. Очередью это делать нельзя: карточка
    # перечитывает себя ещё и по таймеру, и лишний запрос съедал бы ответ.
    served = [before]

    async def card_route(route):
        await route.fulfill(
            status=200, content_type="application/json", body=json.dumps(served[0])
        )

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, before, build_shop(player))
        await page.route("**/api/card*", card_route)
        await page.wait_for_selector("#hero:not(.hidden)")

        level = await page.locator("#hero-level").inner_text()
        assert await page.locator("#hero-up").is_hidden()

        # ушли в чат, подрались, вернулись
        served[0] = after
        await open_screen(page, "shop")
        await page.locator("#tab-hero").click()
        await page.wait_for_selector("#hero-up:not(.hidden)")

        assert await page.locator("#hero-level").inner_text() != level
        assert await page.locator("#hero-up").inner_text() == "Улучшения (3)"
        await browser.close()


async def test_a_slot_tells_what_is_worn_when_you_hover_it(server):
    """Наведение на слот: что надето и что оно даёт, а не просто «оружие»."""
    player = make_player()
    player.gear = [OwnedItem(item=CATALOGUE["pipe"], id=1, wear=3, slot=Slot.WEAPON)]
    card = build_card(player, TOKEN, viewer_id=player.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        await page.wait_for_selector("#hero:not(.hidden)")

        worn = page.locator("#hero-slots-left .slot:not(.empty)").first
        hint = await worn.get_attribute("title")

        assert hint.startswith("Деревянная бита — оружие")
        assert "👊4–7" in hint  # урон вещи
        assert "У воина в руках" in hint  # и что с ним делает класс

        empty = await page.locator("#hero-slots-left .slot.empty").first.get_attribute(
            "title"
        )
        assert empty.startswith("Пусто: ")
        await browser.close()


async def test_the_necklace_is_a_strip_and_the_rings_are_a_row(server):
    """Ожерелье — полоса втрое шире своей высоты, кольца — три в ряд.

    Форму клетки называет сервер (`Slot.shape`), а страница по ней решает,
    рисовать клетку одну или собрать три в ряд. Проверяем не классы, а
    саму геометрию: класс можно поставить и не получить формы.
    """
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        await page.wait_for_selector("#hero:not(.hidden)")
        await page.set_viewport_size({"width": 400, "height": 1000})
        await page.wait_for_timeout(200)

        # Ожерелье стоит сразу под головой и той же ширины, что и она
        head = await page.locator("#hero-slots-left .slot.square").first.bounding_box()
        chain = await page.locator("#hero-slots-left .slot.wide").bounding_box()
        assert round(chain["width"]) == round(head["width"])
        assert abs(chain["width"] / chain["height"] - 3) < 0.15, chain
        assert chain["y"] > head["y"]

        # Три колечка — одним рядом, слева направо и каждое квадратное
        rings = page.locator("#hero-slots-right .slot-row.rings .slot.ring")
        assert await rings.count() == 3
        boxes = [await rings.nth(number).bounding_box() for number in range(3)]
        assert len({round(box["y"]) for box in boxes}) == 1, "кольца не в ряд"
        assert boxes[0]["x"] < boxes[1]["x"] < boxes[2]["x"]
        for box in boxes:
            assert abs(box["width"] / box["height"] - 1) < 0.15, box
        # И ряд целиком не шире обычной клетки
        row = await page.locator("#hero-slots-right .slot-row.rings").bounding_box()
        assert round(row["width"]) == round(head["width"])

        # Правая клетка — первая: кольца надеваются справа налево, и
        # порядок на кукле тот же, что и порядок надевания
        order = await rings.evaluate_all(
            "nodes => nodes.map(one => one.title)"
        )
        assert all("кольцо" in one for one in order)
        await browser.close()


async def test_an_empty_slot_falls_back_to_its_icon(server):
    """Подложка не доехала — слот гаснет и показывает значок, как раньше."""
    player = make_player()
    player.gear = []  # всё снято, все восемь слотов пустые
    card = build_card(player, TOKEN, viewer_id=player.user_id)

    async with async_playwright() as pw:
        # картинки в этом тесте не отдаются: маршрут IMAGES их обрывает
        browser, page = await open_page(pw, server, card, build_shop(player))
        await page.wait_for_selector("#hero:not(.hidden)")
        await page.locator("#tab-bag").click()
        await page.wait_for_timeout(300)

        empty = page.locator("#bag .slot.empty")
        assert await empty.count() == 12
        assert await page.locator("#bag .slot.empty.no-art").count() == 12
        assert "🎩" in await page.locator("#slots-left .slot").first.inner_text()
        await browser.close()


# ---------- бойцовский клуб ----------


def club_of(*fighters, **kwargs) -> dict:
    from bot.webapp.card import build_club

    body = build_club(list(fighters), 42, **kwargs)
    body.setdefault("sort", "rating")
    body.setdefault("level", 0)
    body.setdefault("levels", sorted({one.level for one in fighters}))
    return body


def ladder_state(*rows, mine=0, my_place=0, last=None, now=None, **kwargs) -> dict:
    """Рейтинг недели для страницы.

    `rows` — то, что вернул `ladder_rank`: место, недельный счёт и сам
    боец. Трое вместе, потому что строка экрана и собирается из трёх:
    место считает рейтинг, счёт лежит в журнале боёв, а прозвище и
    уровень — у бойца.
    """
    from bot.game.health import now_ts
    from bot.webapp.ladder import build_ladder, build_payout

    body = build_ladder(
        [(place, one) for place, one, _ in rows],
        {player.user_id: player for _, _, player in rows},
        42,
        now=now_ts() if now is None else now,
        mine=mine,
        my_place=my_place,
        **kwargs,
    )
    body["period"] = "2026-11-08"
    body["last"] = build_payout(last)
    return body


def ladder_rank(place: int, player, fights=10, wins=5, losses=5):
    """Строка рейтинга недели: место, недельный счёт и сам боец."""
    from bot.game.ladder import Standing

    return (
        place,
        Standing(
            user_id=player.user_id,
            rating=player.rating,
            fights=fights,
            wins=wins,
            losses=losses,
        ),
        player,
    )


async def test_the_club_lists_everyone_and_opens_a_card(server):
    """Список клуба: ник, уровень и значок ℹ️ с карточкой соседа."""
    me = make_player()
    rival = make_player()
    rival.user_id = 43
    rival.nickname = "Марла"
    rival.level = 7
    rival.birthplace = "Клуб на Вязов"
    card = build_card(me, TOKEN, viewer_id=me.user_id)
    rival_card = build_card(rival, TOKEN, viewer_id=me.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, build_shop(me), club=club_of(me, rival)
        )
        # карточку соседа отдаём отдельно: маршруты примеряются с конца
        await page.route(
            "**/api/card?user_id=43",
            lambda route: route.fulfill(
                status=200,
                content_type="application/json",
                body=json.dumps(rival_card),
            ),
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await page.locator("#tab-club").click()
        # Справочная открывается рейтингом, а список бойцов — рядом
        await pick_desk(page, "players")
        await page.wait_for_selector(".fighter")

        assert await page.locator(".fighter").count() == 2
        assert "2 бойца" in await page.locator("#club-count").inner_text()
        names = await page.locator(".fighter-name").all_inner_texts()
        assert names == ["Растафарайчик", "Марла"]
        levels = await page.locator(".fighter-level").all_inner_texts()
        assert levels == ["[5]", "[7]"]
        assert await page.locator(".fighter.me .fighter-name").inner_text() == names[0]

        # Уровень стоит вплотную к нику, а значок — сразу за уровнем:
        # «Марла [7] ℹ️» читается слева направо одной мыслью
        order = await page.locator(".fighter").nth(1).evaluate(
            "o => [...o.children].map(one => one.className)"
        )
        assert order.index("fighter-level") == order.index("fighter-name") + 1
        assert order.index("fighter-info") == order.index("fighter-level") + 1

        # Порядка в разметке мало: имя, растянутое на всё свободное
        # место, уводит уровень к самому рейтингу — порядок при этом
        # прежний, а читается строка иначе. Меряем просвет между ними
        # Меряем рамку имени против самого текста: `scrollWidth` тут
        # бесполезен — он никогда не меньше рамки, и растянутую рамку
        # им не поймать
        room = await page.locator(".fighter").nth(1).locator(
            ".fighter-name"
        ).evaluate(
            "o => { const cut = document.createRange();"
            "       cut.selectNodeContents(o);"
            "       return [o.clientWidth, cut.getBoundingClientRect().width]; }"
        )
        assert room[0] <= room[1] + 4, (
            f"имя растянуто на {room[0]} при тексте в {room[1]}: "
            "уровень уедет к рейтингу"
        )

        await page.locator(".fighter").nth(1).locator(".fighter-info").click()
        await page.wait_for_selector(".sheet-doll")

        assert "Марла [7]" in await page.locator("#sheet-title").inner_text()
        # в карточке соседа есть и аватар, и все двенадцать клеток
        assert await page.locator(".sheet-doll .avatar").count() == 1
        assert await page.locator(".sheet-doll .slot").count() == 12

        # и ничего никуда не наезжает: рамка аватара кончается там, где
        # начинается правый ряд слотов
        face = await page.locator(".sheet-doll .avatar").bounding_box()
        right = await page.locator(".sheet-doll .slots").nth(1).bounding_box()
        assert face["x"] + face["width"] <= right["x"] + 0.5

        card_text = await page.locator("#sheet-list").inner_text()
        # Та же раскладка, что на своём экране бойца: коробки, а не
        # ведомость в сорок строк. Заголовки набраны прописными через
        # `text-transform`, и браузер отдаёт их такими же
        heads = await page.locator("#sheet-list .hero-sub").all_inner_texts()
        assert [one.lower() for one in heads] == [
            "характеристики", "бои", "атака", "защита", "модификаторы"
        ], heads
        for line in ("Сила", "Проворство", "Интуиция", "Выносливость"):
            assert line in card_text
        for line in ("Победы", "Поражения", "Ничьи", "Рейды"):
            assert line in card_text
        # Уровень и опыт — шкалой, рейтинг — строкой во всю ширину
        assert await page.locator("#sheet-list .xp-panel .xp-level").count() == 1
        assert await page.locator("#sheet-list .hero-rating .hero-elo").count() == 1
        assert "Клуб на Вязов" in card_text
        assert "Место рождения" in card_text
        # чужой кошелёк в карточке не показываем
        assert "Кредиты" not in card_text
        await browser.close()


async def test_the_card_of_a_stranger_is_laid_out_like_your_own(server):
    """Всплывашка из списка клуба — те же блоки, что на своём экране.

    Чужого бойца смотрят с тем же вопросом, что и своего: кто передо
    мной, чем он бьёт и чем закрыт. Ведомость в сорок строк, от которой
    свой экран ушёл, во всплывашке оставалась — и ответ на один вопрос
    выглядел двумя разными способами.
    """
    me = make_player()
    rival = make_player()
    rival.user_id = 43
    rival.nickname = "Марла"
    rival.level = 7
    card = build_card(me, TOKEN, viewer_id=me.user_id)
    rival_card = build_card(rival, TOKEN, viewer_id=me.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, build_shop(me), club=club_of(me, rival)
        )
        await page.route(
            "**/api/card?user_id=43",
            lambda route: route.fulfill(
                status=200,
                content_type="application/json",
                body=json.dumps(rival_card),
            ),
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        # Запоминаем, из чего собран свой экран, — с ним и сверяемся
        mine = await page.evaluate(
            "() => [...document.querySelectorAll('#hero .hero-sub')]"
            "        .map((o) => o.textContent)"
        )

        await page.locator("#tab-club").click()
        await pick_desk(page, "players")
        await page.locator(".fighter").nth(1).locator(".fighter-info").click()
        await page.wait_for_selector(".sheet-doll")

        sheet = page.locator("#sheet-list")
        theirs = await sheet.evaluate(
            "(o) => [...o.querySelectorAll('.hero-sub')].map((one) => one.textContent)"
        )
        # Коробки те же и в том же порядке — кроме владения: очки
        # раздают только свои, и в чужой карточке этим столбцам нечего
        # делать. Берём их с экрана, а не списком: столбцов у владения
        # два, и забыть один из них в проверке было бы слишком легко
        own_only = await page.evaluate(
            "() => [...document.querySelectorAll('#hero-mastery .hero-sub')]"
            "        .map((o) => o.textContent)"
        )
        assert own_only == ["Владение оружием", "Навыки боя"], own_only
        assert theirs == [one for one in mine if one not in own_only]
        # Шкала опыта, строка рейтинга и подпись о рождении — тоже
        assert await sheet.locator(".xp-panel .xp-level-number").inner_text() == "7"
        assert await sheet.locator(".hero-rating .hero-elo").count() == 1
        assert "Место рождения" in await sheet.locator(".hero-born").inner_text()

        # Рейтинг стоит тем же рядом, что на своём экране: отступ снизу
        # живёт у ряда, а не у коробки — голой коробкой рейтинг
        # оставался без отступа вовсе, и характеристики липли к нему
        assert await sheet.locator(".hero-rating-row > .hero-rating").count() == 1
        gap = await page.evaluate(
            "() => { const r = document.querySelector('#sheet-list .hero-rating');"
            "  const d = document.querySelector('#sheet-list .hero-duo');"
            "  return d.getBoundingClientRect().top"
            "         - r.getBoundingClientRect().bottom; }"
        )
        assert gap >= 10, gap

        # Место в недельном рейтинге знает только своя карточка: чужую
        # отдают без него, и выдумывать его здесь нечего
        assert await sheet.locator(".hero-rating .hero-place").count() == 0
        await browser.close()


async def test_a_fighter_row_has_one_way_in_and_it_is_the_card(server):
    """В строке списка игроков одна кнопка — значок ℹ️, и он ведёт в карточку.

    Кнопок на строке было две, и они её делили: значок вёл в карточку,
    таблица — сразу в статистику. Выбирать приходилось, ни разу не
    увидев бойца, а список от этого был вдвое длиннее.

    Строка целиком кнопкой тут не становится: в отличие от рейтинга,
    где смотрят места, в списке игроков строку читают — ник, уровень,
    рейтинг, — и нажатие на неё целиком пришлось бы делить с чтением.
    Вся строка нажимается в рейтинге недели, и это проверяет свой тест.
    """
    me = make_player()
    rival = make_player()
    rival.user_id = 43
    rival.nickname = "Марла"

    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, build_card(me, TOKEN, viewer_id=me.user_id),
            build_shop(me), club=club_of(me, rival),
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await page.locator("#tab-club").click()
        await pick_desk(page, "players")
        await page.wait_for_selector(".fighter")

        row = page.locator(".fighter").first
        assert await row.evaluate("o => o.tagName") == "DIV"
        assert await row.locator("button").count() == 1
        assert await row.locator(".fighter-info").inner_text() == "ℹ️"
        assert await page.locator(".fighter-stats").count() == 0

        # И открывает карточку именно он
        await row.locator(".fighter-info").click()
        await page.wait_for_selector(".sheet-doll")

        # и строки стоят плотно: список читают, а не листают
        first = await page.locator(".fighter").nth(0).bounding_box()
        second = await page.locator(".fighter").nth(1).bounding_box()
        assert first["height"] <= 40, f"строка выросла до {first['height']}"
        assert second["y"] - (first["y"] + first["height"]) <= 6
        await browser.close()


async def test_a_fighter_card_shows_health_and_leads_to_the_stats(server):
    """В карточке бойца видно здоровье, а кнопка ведёт в его статистику."""
    me = make_player()
    rival = make_player()
    rival.user_id = 43
    rival.nickname = "Марла"
    rival.set_hp(rival.max_hp // 3)  # отлёживается после боя
    rival.seen_at = now_ts() - 20 * 60  # и заходил давно
    rival_card = build_card(rival, TOKEN, viewer_id=me.user_id)
    assert rival_card["hp"]["percent"] < 100, "боец должен быть побит"

    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, build_card(me, TOKEN, viewer_id=me.user_id),
            build_shop(me), club=club_of(me, rival),
        )
        await page.route(
            "**/api/card?user_id=43",
            lambda route: route.fulfill(
                status=200,
                content_type="application/json",
                body=json.dumps(rival_card),
            ),
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await page.locator("#tab-club").click()
        await pick_desk(page, "players")
        # В списке игроков в карточку ведёт значок, а не вся строка:
        # строку тут читают, и нажатие на неё целиком делило бы её с
        # чтением. Вся строка нажимается в рейтинге недели
        await page.locator(".fighter").nth(1).locator(".fighter-info").click()
        await page.wait_for_selector(".sheet-doll")

        bar = page.locator("#sheet-list .hp")
        assert await bar.count() == 1
        assert await bar.locator(".hp-text").inner_text() == "{} / {}".format(
            rival_card["hp"]["current"], rival_card["hp"]["max"]
        )
        # полоска налита ровно на столько, сколько здоровья осталось
        width = await bar.locator(".hp-fill").evaluate("node => node.style.width")
        assert width == f"{rival_card['hp']['percent']}%"

        # под шкалой — не «готов к бою», а в клубе ли он сейчас
        note = await page.locator("#sheet-list .sheet-hp-note").inner_text()
        assert "Не был в клубе 20 минут" in note
        assert "готов к бою" not in note.lower()
        # и сколько ему до строя: этого по шкале не понять
        assert "в строю через" in note

        # и видно, где он сейчас: вызывать есть смысл только того, кто в клубе
        assert "📍 Бойцовский клуб VEGAS" in await page.locator(
            "#sheet-list .sheet-place"
        ).inner_text()

        # Кнопка — такая же коробка, как всё над ней: синяя плашка
        # посреди них читалась как принесённая с другого экрана
        go = page.get_by_role("button", name="📊 Статистика боёв")
        assert "hero-box" in (await go.get_attribute("class"))
        assert await page.locator("#sheet-list .btn").count() == 0
        # и стоит она во всю ширину коробок, последней строкой
        wide = await go.bounding_box()
        boxes = await page.locator("#sheet-list .hero-box.hero-rating").bounding_box()
        assert abs(wide["width"] - boxes["width"]) < 2

        # кнопка уводит в статистику именно этого бойца
        await go.click()
        assert await page.locator("#sheet.hidden").count() == 1
        await page.wait_for_selector("#club-stats:not(.hidden)")
        await browser.close()


async def test_the_hero_screen_shows_the_slots_too(server):
    """На «Персонаже» рядом с портретом стоят те же восемь слотов."""
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        await page.wait_for_selector("#hero:not(.hidden)")

        assert await page.locator("#hero .slot").count() == 12
        assert await page.locator("#hero-avatar").is_visible()
        # надетая вещь видна и здесь, и в инвентаре
        assert await page.locator("#hero .slot:not(.empty)").count() == 1
        await browser.close()


async def test_the_bag_pours_a_potion_and_the_counter_sells_them(server):
    """Склянка стоит своей полкой в рюкзаке, и у неё одна кнопка — выпить."""
    player = make_player()
    player.potions = {"heal_small": 2}
    player.effects = [
        ActiveEffect(code="boost_strength", until=now_ts() + 3600 + 47 * 60)
    ]
    card = build_card(player, TOKEN, viewer_id=player.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, build_shop(player, Service.POTIONS)
        )
        drunk = []

        async def pour(route):
            drunk.append(route.request.post_data)
            await route.fulfill(
                status=200,
                content_type="application/json",
                body=json.dumps(
                    {
                        "card": card,
                        "used": {
                            "code": "heal_small",
                            "title": "Эликсир восстановления",
                            "healed": 30,
                            "extended": False,
                            "seconds_left": 0,
                            "left": 1,
                        },
                    }
                ),
            )

        await page.route("**/api/use", pour)
        await page.wait_for_selector("#hero:not(.hidden)")

        # действующий эффект висит и на «Персонаже», и в инвентаре
        chips = await page.locator("#hero-effects .effect").all_inner_texts()
        assert chips == ["💪 Эликсир силы · 1 ч 47 мин"]

        await page.locator("#tab-bag").click()
        box = page.locator("#potion-box")
        assert await box.is_visible()
        assert "В рюкзаке: 2 шт." in await box.inner_text()
        # склянку не надевают и не чинят — только пьют
        buttons = await box.locator(".btn").all_inner_texts()
        assert buttons == ["Использовать"]

        page.on("dialog", lambda dialog: asyncio.ensure_future(dialog.dismiss()))
        await box.locator(".btn").click()
        await page.wait_for_timeout(200)
        assert json.loads(drunk[0]) == {"code": "heal_small"}
        # ответ дошёл: карточка перерисовалась, полка склянок на месте
        assert await page.locator("#potion-box").is_visible()

        # на прилавке аптеки склянки лежат под своим фильтром
        await open_screen(page, "shop")
        await page.wait_for_selector(".shelf")
        await page.get_by_role("button", name="Прочее", exact=True).click()
        titles = await page.locator(
            ".shelf-list:not(.hidden) .thing-title"
        ).all_inner_texts()
        assert "Эликсир восстановления" in titles
        assert "Кастет" not in titles
        await browser.close()


async def test_the_mage_sells_for_stars_and_never_for_credits(server):
    """Прилавок мага: цена в звёздах, кнопка ведёт в счёт Telegram."""
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, build_shop(player), magic=build_magic(player)
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "magic")
        await page.wait_for_selector("#magic .thing")

        counter = page.locator("#magic")
        text = await counter.inner_text()
        assert "Световой меч" in text
        assert "250 ⭐" in text
        assert "💰" not in text, "у мага кредитами не торгуют"
        assert "Прилавок пуст" not in text

        # свойства меча видно прямо на прилавке
        for line in ("👊 Урон: 7–15", "🌀 Уворот: 35%", "🔄 Контрудар: 25%"):
            assert line in text

        # первая кнопка — подписка, она всегда стоит сверху
        buttons = await counter.locator(".btn").all_inner_texts()
        assert buttons[-1] == "Купить · 250 ⭐"
        await browser.close()


async def test_the_promo_field_sends_the_code_and_shows_what_it_gave(server):
    """Поле промокода в «Элите»: ввёл слово — получил подписку.

    Поле ничего не подсказывает: код называют снаружи игры, и перебирать
    его по прилавку нельзя. Страница только относит слово — что оно
    даёт и действует ли, решает сервер.
    """
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    magic = build_magic(player)
    sent = []

    async def give(route):
        sent.append(json.loads(route.request.post_data))
        await route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps(
                {
                    "card": card,
                    "magic": magic,
                    "promo": {
                        "code": "VEGAS1334",
                        "title": "Подписка PRO",
                        "term": "месяц",
                        "days": 30,
                        "renewed": False,
                        "seconds_left": 30 * 24 * 3600,
                    },
                }
            ),
        )

    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, build_shop(player), magic=magic
        )
        await page.route("**/api/promo", give)
        page.on("dialog", lambda dialog: asyncio.ensure_future(dialog.dismiss()))
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "magic")
        await page.wait_for_selector("#promo-box")

        # Поле пустое и не называет ни одного кода
        said = await page.locator("#promo-box").inner_text()
        assert "VEGAS" not in said, "прилавок подсказал код"
        assert await page.locator("#promo-input").input_value() == ""

        await page.locator("#promo-input").fill("vegas1334")
        await page.locator("#promo-go").click()
        await page.wait_for_function(
            "() => el('promo-note').classList.contains('good')"
        )

        # Набранное ушло как есть: приводит его к виду кода сервер
        assert sent == [{"code": "vegas1334"}]
        note = await page.locator("#promo-note").inner_text()
        assert "Код принят" in note and "месяц" in note
        # И поле очистилось: вводить второй раз нечего
        assert await page.locator("#promo-input").input_value() == ""
        await browser.close()


async def test_a_refused_code_says_why_and_keeps_what_was_typed(server):
    """Отказ виден в том же месте, и набранное никуда не девается.

    Стирать чужой ввод на отказе значит заставлять набирать заново —
    а ошибка чаще всего в одной букве.
    """
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    magic = build_magic(player)

    async def refuse(route):
        await route.fulfill(
            status=409,
            content_type="application/json",
            body=json.dumps({"error": "Такого промокода нет."}),
        )

    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, build_shop(player), magic=magic
        )
        await page.route("**/api/promo", refuse)
        page.on("dialog", lambda dialog: asyncio.ensure_future(dialog.dismiss()))
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "magic")
        await page.wait_for_selector("#promo-box")

        await page.locator("#promo-input").fill("CLUB0000")
        await page.locator("#promo-go").click()
        await page.wait_for_function(
            "() => el('promo-note').classList.contains('bad')"
        )

        assert "Такого промокода нет." in await page.locator(
            "#promo-note"
        ).inner_text()
        assert await page.locator("#promo-input").input_value() == "CLUB0000"

        # Начал править — подсказка вернулась: прежний отказ про прежнее
        # слово рядом с новым читался бы как отказ про новое
        await page.locator("#promo-input").fill("CLUB0001")
        await page.wait_for_function(
            "() => !el('promo-note').classList.contains('bad')"
        )
        await browser.close()


async def test_an_empty_field_is_refused_without_asking_the_server(server):
    """Пустое поле сервер не беспокоит: отвечать тут нечего."""
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    tries = []

    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, build_shop(player), magic=build_magic(player)
        )
        await page.route("**/api/promo", lambda route: tries.append(1))
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "magic")
        await page.wait_for_selector("#promo-box")

        await page.locator("#promo-input").fill("   ")
        await page.locator("#promo-go").click()
        await page.wait_for_function(
            "() => el('promo-note').classList.contains('bad')"
        )

        assert tries == [], "за пустым полем ходили на сервер"
        assert "поле пустое" in await page.locator("#promo-note").inner_text()
        await browser.close()


async def test_both_subscription_cards_lead_the_mage_counter(server):
    """Ступени стоят первыми, младшая сверху, и акция забирается кнопкой."""
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    magic = build_magic(player)

    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, build_shop(player), magic=magic
        )
        taken = []

        async def give(route):
            taken.append(route.request.post_data)
            await route.fulfill(
                status=200,
                content_type="application/json",
                body=json.dumps(
                    {
                        "card": card,
                        "magic": magic,
                        "pro": {
                            "days": 7,
                            "renewed": False,
                            "blade": True,
                            "look": True,
                            "seconds_left": 7 * 24 * 3600,
                        },
                    }
                ),
            )

        await page.route("**/api/pro", give)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "magic")
        await page.wait_for_selector("#pro-card .thing")

        cards = page.locator("#pro-card .thing")
        assert await cards.count() == 2, "ступеней на прилавке должно быть две"

        junior = cards.nth(0)
        senior = cards.nth(1)
        first = await junior.inner_text()
        second = await senior.inner_text()

        assert "Подписка PRO" in first and "Подписка PREMIUM" in second
        assert "150% опыта за бой" in first
        assert "200% опыта за бой" in second
        assert "Аналитик-помощник во время боя" in first
        # Полис обещает только старшая: у младшей его нет
        assert "Страховка жизни и здоровья" not in first
        assert "Страховка жизни и здоровья" in second
        # Ни вещей, ни образа, ни значка — ни на одной
        for text in (first, second):
            assert "Клинок" not in text and "Образ" not in text
            assert "Значок" not in text
        # Цена у каждой своя
        assert "500 ⭐" in second

        # Подписки идут раньше любого товара прилавка
        head = page.locator("#magic .thing").first
        assert "Подписка PRO" in await head.inner_text()

        if magic["pro"]["promo"]:
            assert "Бесплатно · 7 дней" in first
            assert "До 1 сентября" in first
            assert (
                await junior.locator(".btn").inner_text() == "Забрать бесплатно"
            )

            page.on("dialog", lambda dialog: asyncio.ensure_future(dialog.dismiss()))
            await junior.locator(".btn").click()
            await page.wait_for_timeout(200)
            assert taken == ["{}"]
        await browser.close()


async def test_the_bag_warns_before_one_elixir_puts_out_another(server):
    """Другой временный эликсир гасит нынешний: спрашиваем до глотка."""
    player = make_player()
    player.potions = {"boost_agility": 1}
    player.effects = [ActiveEffect(code="boost_strength", until=now_ts() + 3600)]
    card = build_card(player, TOKEN, viewer_id=player.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        poured = []

        async def pour(route):
            poured.append(route.request.post_data)
            await route.fulfill(
                status=200,
                content_type="application/json",
                body=json.dumps(
                    {
                        "card": card,
                        "used": {
                            "code": "boost_agility",
                            "title": "Эликсир проворства",
                            "healed": 0,
                            "extended": False,
                            "seconds_left": 7200,
                            "left": 0,
                            "replaced": ["Эликсир силы"],
                        },
                    }
                ),
            )

        await page.route("**/api/use", pour)
        await page.wait_for_selector("#hero:not(.hidden)")
        await page.locator("#tab-bag").click()
        box = page.locator("#potion-box")

        # предупреждение видно прямо на склянке, ещё до нажатия
        assert "⚠️ Вытеснит «Эликсир силы»" in await box.inner_text()

        # отказ ничего не тратит
        page.once("dialog", lambda dialog: asyncio.ensure_future(dialog.dismiss()))
        await box.locator(".btn").click()
        await page.wait_for_timeout(200)
        assert poured == []

        # согласие — пьём
        page.on("dialog", lambda dialog: asyncio.ensure_future(dialog.accept()))
        await box.locator(".btn").click()
        await page.wait_for_timeout(250)
        assert json.loads(poured[0]) == {"code": "boost_agility"}
        await browser.close()


async def test_the_bag_explains_what_the_weapon_does_in_your_hands(server):
    """Рядом с уроном вещи стоит то, во что он превращается у этого класса."""
    from bot.game.equipment import CATALOGUE

    saber = CATALOGUE["lightsaber"]
    player = make_player()  # воин, множитель 0.9
    # один меч надет, второй лежит в рюкзаке: обе надписи видно разом
    player.gear = [
        OwnedItem(item=saber, id=9, slot=Slot.WEAPON),
        OwnedItem(item=saber, id=10),
    ]
    card = build_card(player, TOKEN, viewer_id=player.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        await page.wait_for_selector("#hero:not(.hidden)")
        await page.locator("#tab-bag").click()
        await page.wait_for_selector("#bag-list .thing")

        bag = await page.locator("#bag-list").inner_text()
        assert "👊 Урон: 7–15 (у воина 6–14)" in bag

        # а в боевых показателях стоит отдельная строка про оружие
        hero = await page.locator("#hero-attack").inner_text()
        # У оружия одна характеристика — реальный урон в этих руках.
        # Название вещи ушло из строки: в коробке «Атака» на него нет
        # ширины, а что надето — видно на кукле выше
        assert "Оружие6–14" in hero.replace("\n", "")
        assert "7–15" not in hero  # своё число вещи живёт в рюкзаке
        await browser.close()


async def test_free_points_are_handed_out_right_on_the_hero_screen(server):
    """Плюсы копят черновик, кнопка отправляет его одним разом."""
    player = make_player()
    player.free_points = 3
    card = build_card(player, TOKEN, viewer_id=player.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        sent = []

        async def upgrade(route):
            spent = json.loads(route.request.post_data)
            sent.append(spent)
            await route.fulfill(
                status=200,
                content_type="application/json",
                body=json.dumps({"card": card, "spent": spent, "left": 0}),
            )

        await page.route("**/api/upgrade", upgrade)
        await page.wait_for_selector("#hero:not(.hidden)")

        # На экране от раздачи осталась зелёная кнопка со счётом очков,
        # сама раздача — во всплывашке
        opens = page.locator("#hero-up")
        assert await opens.is_visible()
        assert await opens.inner_text() == "Улучшения (3)"
        await opens.click()

        box = page.locator("#sheet-list")
        await page.wait_for_selector("#sheet:not(.hidden)")
        assert "Свободных очков: 3 из 3" in await box.inner_text()

        # пока ничего не разложено, сохранять нечего
        save = box.get_by_role("button", name="Сохранить")
        assert await save.is_disabled()
        assert "После сохранения поменять выбор будет уже нельзя" in (
            await box.inner_text()
        )

        # два очка в силу, одно в интуицию
        plus = box.locator(".up-row .step:last-child")
        await plus.nth(0).click()
        await plus.nth(0).click()
        await plus.nth(2).click()
        assert "Свободных очков: 0 из 3" in await box.inner_text()
        assert "14 + 2" in await box.inner_text()  # своя сила плюс черновик

        # больше очков нет — плюсы погасли
        assert await plus.nth(1).is_disabled()

        # минус возвращает очко в черновик, сервер об этом не знает
        await box.locator(".up-row .step:first-of-type").nth(0).click()
        assert "Свободных очков: 1 из 3" in await box.inner_text()
        assert sent == []

        # окно называет сам выбор, а не число очков
        asked = []

        def agree(dialog):
            asked.append(dialog.message)
            asyncio.ensure_future(dialog.accept())

        page.on("dialog", agree)
        assert await save.is_enabled()
        await save.click()
        await page.wait_for_timeout(150)
        assert asked and "Сохранить выбор:" in asked[0]
        assert "+1 к силе" in asked[0] and "+1 к интуиции" in asked[0]
        assert "Поменять его будет уже нельзя" in asked[0]
        await page.wait_for_timeout(250)

        assert sent == [{"strength": 1, "intuition": 1}]
        # Сохранили — окно закрылось: карточка под ним уже другая
        assert await page.locator("#sheet").is_hidden()
        await browser.close()


async def test_the_mastery_sheet_keeps_the_two_pools_apart(server):
    """Владение и навыки боя раздают порознь: своя кнопка, своя всплывашка.

    Это главное, что экран обязан показать: очко вида и очко навыка —
    разные очки. Прежде оба пула стояли одним списком под одной
    кнопкой, и два счёта складывались в одно число, по которому нельзя
    было понять, чего именно свободно.
    """
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        sent = []

        async def mastery(route):
            draft = json.loads(route.request.post_data)
            sent.append(draft)
            await route.fulfill(
                status=200,
                content_type="application/json",
                body=json.dumps({"card": card, "spent": draft}),
            )

        await page.route("**/api/mastery", mastery)
        await page.wait_for_selector("#hero:not(.hidden)")

        # Своя кнопка у каждого столбца, и на ней счёт только своего пула
        families = page.locator("#mastery-up-family")
        holds = page.locator("#mastery-up-hold")
        assert await families.inner_text() == "Владение (5)"
        assert await holds.inner_text() == "Навыки (5)"

        # Что вложено, видно и без всплывашки — строками в столбцах, и
        # вид с навыком стоят каждый в своём
        shown = await page.locator("#mastery-families").inner_text()
        assert "Мечи" in shown and "Щиты" not in shown
        shown = await page.locator("#mastery-holds").inner_text()
        assert "Щиты" in shown and "Мечи" not in shown

        await families.click()
        box = page.locator("#sheet-list")
        await page.wait_for_selector("#sheet:not(.hidden)")
        assert "Владение оружием" in await page.locator("#sheet-title").inner_text()
        text = await box.inner_text()
        assert "Свободных очков: 5 из 5" in text
        # В окне только свой пул: навыки боя раздают из своего
        assert "Мечи" in text and "Щиты" not in text

        save = box.get_by_role("button", name="Сохранить")
        assert await save.is_disabled(), "пока ничего не разложено"

        plus = box.locator(".up-row .step:last-child")
        assert await plus.count() == 4, "четыре вида оружия"
        for _ in range(5):
            await plus.nth(3).click()  # мечи
        assert "Свободных очков: 0 из 5" in await box.inner_text()
        assert await plus.nth(0).is_disabled(), "вид разложен весь"

        asked = []

        def agree(dialog):
            asked.append(dialog.message)
            asyncio.ensure_future(dialog.accept())

        page.on("dialog", agree)
        await save.click()
        await page.wait_for_timeout(150)
        assert asked and "+5 · Мечи" in asked[0]
        await page.wait_for_timeout(250)

        # Ушёл только свой пул: хваты в заявке не участвовали
        assert sent == [{"slashing": 5}]
        assert await page.locator("#sheet").is_hidden()

        # Вторая кнопка открывает своё окно, и очки в нём свои
        await holds.click()
        await page.wait_for_selector("#sheet:not(.hidden)")
        assert "Навыки боя" in await page.locator("#sheet-title").inner_text()
        text = await box.inner_text()
        assert "Свободных очков: 5 из 5" in text, "вид его не тронул"
        assert "Щиты" in text and "Мечи" not in text
        assert await box.locator(".up-row .step:last-child").count() == 3
        await browser.close()


async def test_the_mastery_columns_read_like_attack_and_guard(server):
    """Владение стоит парой столбцов, тем же шрифтом и без значков.

    Прежде это был один список на семь строк общим `row` — в узком
    столбце он подпись с числом не разводил вовсе, а семь картинок
    читались раньше слов, по которым тут и выбирают.
    """
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        await page.wait_for_selector("#hero:not(.hidden)")

        heads = await page.locator("#hero-mastery .hero-sub").all_inner_texts()
        assert [one.lower() for one in heads] == ["владение оружием", "навыки боя"]

        # Строка та же, что в атаке с защитой, а не общая строка аппа
        assert await page.locator("#hero-mastery .hero-line").count() == 7
        assert await page.locator("#hero-mastery .row").count() == 0

        # Значков направления в строке нет
        shown = await page.locator("#hero-mastery").inner_text()
        for mark in ("🔪", "🏏", "🔨", "⚔", "🗡", "🪓", "🛡"):
            assert mark not in shown, mark

        # Кнопки стоят под столбцами и на одной высоте: столбцы разной
        # длины, и без этого одна висела бы выше другой
        low = await page.locator("#mastery-up-family").bounding_box()
        high = await page.locator("#mastery-up-hold").bounding_box()
        assert abs(low["y"] - high["y"]) < 2, (low["y"], high["y"])
        rows = await page.locator("#hero-mastery .hero-line").last.bounding_box()
        assert low["y"] >= rows["y"], "кнопка под строками, а не над ними"
        await browser.close()


async def test_a_stranger_card_has_no_mastery_block(server):
    """Чужое владение не раздают: блок есть только на своей карточке."""
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=999)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        await page.wait_for_selector("#hero:not(.hidden)")

        assert await page.locator("#hero-mastery").is_hidden()
        await browser.close()


async def test_a_weapon_in_the_bag_says_what_holds_it_and_what_is_missing(server):
    """Строка вещи говорит вид, хват и порог, а под кнопкой — чего не хватает.

    Нехватка разобрана на части: уровень и характеристики — одной
    строкой, вид и хват — другой. Они и добираются по-разному: первое
    ростом, второе очками владения, и одно общее «нельзя» не сказало бы,
    куда идти.
    """
    player = make_player()
    player.mastery = {"piercing": 4}
    player.gear = [
        OwnedItem(item=CATALOGUE["greatsword"], id=7),
        OwnedItem(item=CATALOGUE["knife"], id=8),
    ]
    card = build_card(player, TOKEN, viewer_id=player.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        await page.wait_for_selector("#hero:not(.hidden)")
        await page.locator("#tab-bag").click()
        await page.wait_for_selector("#bag-list .thing")

        heavy = page.locator("#bag-list .thing", has_text="Двуручный меч").first
        text = await heavy.inner_text()
        # Чем берут: вид, хват и порог владения
        assert "Мечи, режущий урон · тяжёлое, обе руки · владение 8" in text, text
        # Чего не хватает — порознь, и видно, что докупать
        assert "Нужно подрасти: уровень 8, сила 20" in text, text
        # Вид и навык названы порознь и теми же словами, что столбцы
        # раздачи: игрок должен понять, какую кнопку ему открывать
        assert "Нужно владение оружием: мечи 8" in text, text
        assert "Нужны навыки боя: двуручное оружие 8" in text, text

        # Вложенное закрывает строку владения: в ножах у бойца четыре очка
        light = page.locator("#bag-list .thing", has_text="Нож").first
        text = await light.inner_text()
        assert "Ножи и кастеты, колющий урон · любая рука · владение 4" in text, text
        assert "Нужно" not in text, text
        await browser.close()


async def test_a_fighter_without_points_sees_no_panel(server):
    """Раздавать нечего — и кнопки нет: она обещала бы несуществующее."""
    player = make_player()
    player.free_points = 0
    card = build_card(player, TOKEN, viewer_id=player.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        await page.wait_for_selector("#hero:not(.hidden)")

        assert await page.locator("#hero-up").is_hidden()
        await browser.close()


# ---------- ринг в мини-аппе ----------


def ring_with_duel(chosen=None) -> dict:
    """Ответ ринга: идёт бой, ход первый, боец кое-что уже нажал."""
    return {
        "attacks": [
            {"zone": "head", "title": "Голова"},
            {"zone": "chest", "title": "Корпус"},
        ],
        "blocks": [
            {"zone": "head", "title": "Голова + Корпус"},
            {"zone": "chest", "title": "Корпус + Живот"},
        ],
        "modes": [{"code": "fist", "title": "кулачный бой", "emoji": "🥊"}],
        "challenge": None,
        "challenges": [],
        "can_fight": True,
        "duel": {
            "id": 1,
            "mode": {"code": "fist", "title": "кулачный бой", "emoji": "🥊"},
            "in_app": True,
            "started": True,
            "challenger_id": 42,
            "yours_to_start": True,
            "finished": False,
            "summary": [],
            "number": 2,
            "round": 1,
            "turn": 2,
            "turns_per_round": 3,
            "rounds": 6,
            "resting": False,
            "yours": True,
            "chosen": chosen or {"attack": None, "block": None},
            # Подсказки аналитика приходят только подписчику; в этой
            # заготовке их нет — тест аналитика кладёт их сам
            "scout": None,
            "fighters": [
                {
                    "user_id": 42, "name": "Растафарайчик", "level": 5,
                    "emoji": "⚔️", "fclass": "Воин", "hp": 40, "max_hp": 100,
                    "percent": 40, "damage_dealt": 30, "ready": True, "you": True,
                    "weapon": "кулаком", "weapon_icon": "👊",
                },
                {
                    "user_id": 43, "name": "Марла", "level": 4,
                    "emoji": "🗡️", "fclass": "Ассасин", "hp": 90, "max_hp": 95,
                    "percent": 95, "damage_dealt": 60, "ready": False, "you": False,
                    "weapon": "ножом", "weapon_icon": "🔪",
                },
            ],
            "log": [
                {
                    "number": 1, "round": 1, "turn": 1, "finished": False,
                    "winner_id": None, "hp_after": {"42": 40, "43": 90},
                    "lines": [
                        "👊 Растафарайчик вкладывается кулаком в живот, "
                        "Марла не отбивает, −5 [90/95]",
                        "🩸 Марла ловит момент и лупит ножом в голову, "
                        "Растафарайчик едва держится, −60 [40/100]",
                    ],
                    "strikes": [
                        {
                            "attacker_id": 42, "defender_id": 43, "zone": "belly",
                            "zone_title": "Живот", "zone_where": "в живот",
                            "outcome": "hit", "emoji": "👊",
                            "title": "попал", "weapon": "кулаком", "damage": 5,
                            "counter": 0, "armor": 0, "hp_after": 90,
                            "missed_turn": False,
                        },
                        {
                            "attacker_id": 43, "defender_id": 42, "zone": "head",
                            "zone_title": "Голова", "zone_where": "в голову",
                            "outcome": "crit", "emoji": "🩸",
                            "title": "крит", "weapon": "ножом", "damage": 60,
                            "counter": 0, "armor": 0, "hp_after": 40,
                            "missed_turn": False,
                        },
                    ],
                }
            ],
        },
    }


async def open_ring(pw, server, fights):
    """Открыть вкладку клуба на разделе боёв."""
    browser, page = await open_page(
        pw, server, build_card(make_player(), TOKEN, viewer_id=42), fights=fights
    )
    await page.wait_for_selector("#hero:not(.hidden)")
    # Бои живут в здании клуба, а не под кнопкой внизу: кнопка ведёт в
    # справочную, где рейтинг и статистика
    await page.evaluate("openClub()")
    await page.wait_for_selector("#club:not(.hidden)")
    # Вкладка показывается сразу, а бои приезжают ответом сервера. Без
    # этой строки проверка читала пустой ринг и падала не там, где сломано
    await page.wait_for_function("() => fightsData !== null")
    return browser, page


async def open_training(pw, server, fights):
    """Открыть вкладку клуба на разделе «Тренировки».

    Тренер и свои бойцы стоят своим разделом: живые заявки — это одно
    дело, бой против города — другое.
    """
    browser, page = await open_ring(pw, server, fights)
    await page.evaluate("pickClubSection('training')")
    await page.wait_for_selector("#club-training:not(.hidden)")
    return browser, page


def a_rated(user_id, nick, level, rating, fclass="warrior"):
    """Боец с местом в рейтинге: прозвище, уровень и ELO."""
    one = make_player()
    one.user_id = user_id
    one.nickname = nick
    one.level = level
    one.class_code = fclass
    one.rating = rating
    return one


def a_rating(*fighters, offset=0, total=None, viewer=42, **kwargs):
    from bot.webapp.card import build_club

    body = build_club(
        list(fighters), viewer, offset=offset, total=total, **kwargs
    )
    # То же, что дописывает ручка: порядок, отбор и уровни на выбор
    body.setdefault("sort", "rating")
    body.setdefault("level", 0)
    body.setdefault("levels", sorted({one.level for one in fighters}))
    return body


async def test_the_club_button_opens_the_information_desk(server):
    """Кнопка внизу ведёт в справочную, а не в здание клуба.

    Драться идут ногами, в дом на карте. Справочная к месту не
    привязана: рейтинг и чужая статистика нужны отовсюду — поэтому у
    неё нет ни вида изнутри, ни выхода на карту. Показывать панораму
    того, во что не входили, не из чего, а возвращать на карту того,
    кто на неё и не уходил, некуда.
    """
    me = make_player()
    card = build_card(me, TOKEN, viewer_id=42)

    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, club=a_rating(a_rated(42, "Тайлер", 4, 1100))
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await page.locator("#tab-club").click()
        await page.wait_for_selector("#club-ladder:not(.hidden)")

        assert (
            await page.locator("#club-title").inner_text()
            == "ℹ️ Информация о клубе"
        )
        chips = await page.locator("#club-sections .chip").all_inner_texts()
        # Порядок задан редизайном: рейтинг первым, он же открывается
        assert chips == [
            DESK_TABS["ladder"], DESK_TABS["players"], DESK_TABS["stats"]
        ]
        # Дальше смотрим список: счётчик записанных живёт над ним
        await pick_desk(page, "players")
        # Ни панорамы, ни выхода на карту
        assert await page.locator("#club-interior").is_hidden()
        assert await page.locator("#club-back").is_hidden()
        # А счётчик записанных остаётся: ради него сюда и заходят
        assert "1 боец" in await page.locator("#club-count").inner_text()
        # Боёв отсюда не ведут вовсе: это справка, а не ринг
        assert await page.locator("#club-fights").is_hidden()
        assert await page.locator("#club-battle").is_hidden()
        await browser.close()


async def test_the_rating_row_shows_the_place_and_the_elo(server):
    """Строка доски почёта: место слева, ELO справа, порядок по ELO.

    Уровень на места не влияет: четвёртый уровень с полутора тысячами
    стоит выше четырнадцатого с девятью сотнями.
    """
    crowd = a_rating(
        a_rated(43, "Марла", 4, 1620, "rogue"),
        a_rated(42, "Тайлер", 14, 1180),
        a_rated(44, "Бо", 9, 870, "tank"),
        total=3,
    )
    card = build_card(make_player(), TOKEN, viewer_id=42)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, club=crowd)
        await page.wait_for_selector("#hero:not(.hidden)")
        await page.locator("#tab-club").click()
        await pick_desk(page, "players")
        await page.wait_for_selector(".fighter")

        places = await page.locator(".fighter-place").all_inner_texts()
        names = await page.locator(".fighter-name").all_inner_texts()
        elo = await page.locator(".fighter-elo").all_inner_texts()
        assert places == ["1", "2", "3"]
        assert names == ["Марла", "Тайлер", "Бо"]
        assert [one.replace(" ", " ") for one in elo] == [
            "1 620", "1 180", "870"
        ]

        # Знаки класса в строке остались: по ним видно, кто как дерётся
        assert await page.locator(".fighter-class").count() == 3
        # Своя строка обведена, и место в ней выделено цветом
        assert await page.locator(".fighter.me").count() == 1
        mine = page.locator(".fighter.me")
        assert await mine.locator(".fighter-place").inner_text() == "2"
        await browser.close()


async def test_the_rating_turns_pages_of_fifty(server):
    """Листалка под рейтингом: «← 1–50 из 137 →».

    На первой странице левая стрелка погашена, на последней — правая.
    Гасим, а не прячем: кнопка, исчезающая под пальцем, уводит нажатие
    на соседнюю.
    """
    first = a_rating(
        *[a_rated(100 + one, f"Боец {one + 1}", 5, 2000 - one) for one in range(50)],
        offset=0, total=137, viewer=100,
    )
    second = a_rating(
        *[a_rated(200 + one, f"Второй {one + 1}", 5, 1900 - one) for one in range(50)],
        offset=50, total=137, viewer=100,
    )
    pages = {1: first, 2: second}
    asked = []
    card = build_card(make_player(), TOKEN, viewer_id=42)

    async def give(route):
        # Номер страницы уже не последний в запросе: за ним идут
        # порядок и отбор, поэтому режем по первому же «&»
        number = int(route.request.url.split("page=")[-1].split("&")[0])
        asked.append(number)
        await route.fulfill(
            status=200, content_type="application/json",
            body=json.dumps(pages.get(number, first)),
        )

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, club=first)
        await page.route("**/api/club*", give)
        await page.wait_for_selector("#hero:not(.hidden)")
        await page.locator("#tab-club").click()
        await pick_desk(page, "players")
        await page.wait_for_selector("#club-pager:not(.hidden)")

        where = await page.locator("#club-where").inner_text()
        assert where.replace(" ", " ") == "1–50 из 137"
        assert await page.locator("#club-prev").is_disabled(), "назад с первой"
        assert not await page.locator("#club-next").is_disabled()

        await page.locator("#club-next").click()
        await page.wait_for_function(
            "() => el('club-where').textContent.includes('51')"
        )
        assert asked[-1] == 2
        assert await page.locator(".fighter-place").first.inner_text() == "51"
        assert not await page.locator("#club-prev").is_disabled()
        await browser.close()


async def test_a_club_of_one_page_has_no_arrows(server):
    """Одна страница — стрелок нет: листать некуда."""
    card = build_card(make_player(), TOKEN, viewer_id=42)
    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card,
            club=a_rating(a_rated(42, "Тайлер", 4, 1100), total=1),
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await page.locator("#tab-club").click()
        await pick_desk(page, "players")
        await page.wait_for_selector(".fighter")

        assert await page.locator("#club-pager").is_hidden()
        await browser.close()


async def test_the_stats_search_finds_a_fighter_and_opens_his_fights(server):
    """Чужую статистику смотрят по нику: набрал кусок — выбрал — открылось.

    Через рейтинг так не выйдет: в нём верхние полсотни, а спрашивают
    чаще про того, с кем только что дрались.
    """
    card = build_card(make_player(), TOKEN, viewer_id=42)
    found = a_rating(a_rated(43, "Марла", 7, 1450, "rogue"))
    his = dict(HISTORY, user_id=43, name="Марла")
    asked = []

    async def seek(route):
        asked.append(route.request.url)
        await route.fulfill(
            status=200, content_type="application/json",
            body=json.dumps(found, ensure_ascii=False),
        )

    async def story(route):
        await route.fulfill(
            status=200, content_type="application/json",
            body=json.dumps(his if "user_id=43" in route.request.url else HISTORY,
                            ensure_ascii=False),
        )

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, history=HISTORY)
        await page.route("**/api/players*", seek)
        await page.route("**/api/history*", story)
        await page.wait_for_selector("#hero:not(.hidden)")
        await page.locator("#tab-club").click()
        await page.get_by_role(
            "button", name=DESK_TABS["stats"], exact=True
        ).click()
        await page.wait_for_selector("#club-stats:not(.hidden)")

        # Пока смотришь своё, возвращаться некуда — и кнопки нет
        assert await page.locator("#stats-mine").is_hidden()
        assert await page.locator("#stats-found").is_hidden()

        await page.locator("#stats-seek").fill("мар")
        await page.wait_for_selector("#stats-found .fighter")
        assert "q=" in asked[-1]
        assert await page.locator("#stats-found .fighter-name").inner_text() == "Марла"

        await page.locator("#stats-found .fighter").click()
        await page.wait_for_function(
            "() => el('stats-note').textContent.includes('Марла')"
        )
        # Поле очистилось, список спрятался, кнопка возврата появилась
        assert await page.locator("#stats-seek").input_value() == ""
        assert await page.locator("#stats-found").is_hidden()
        assert await page.locator("#stats-mine").is_visible()

        await page.locator("#stats-mine").click()
        await page.wait_for_function(
            "() => el('stats-note').textContent.includes('Растафарайчик')"
        )
        assert await page.locator("#stats-mine").is_hidden()
        await browser.close()


async def test_one_letter_does_not_send_the_search_anywhere(server):
    """На одну букву на сервер не ходим: совпадёт полклуба.

    И пустой ответ рисуем словами, а не пустым местом: молчание в ответ
    на поиск читается как поломка.
    """
    card = build_card(make_player(), TOKEN, viewer_id=42)
    asked = []

    async def seek(route):
        asked.append(route.request.url)
        await route.fulfill(
            status=200, content_type="application/json",
            body=json.dumps({"fighters": [], "total": 0}),
        )

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, history=HISTORY)
        await page.route("**/api/players*", seek)
        await page.wait_for_selector("#hero:not(.hidden)")
        await page.locator("#tab-club").click()
        await page.get_by_role(
            "button", name=DESK_TABS["stats"], exact=True
        ).click()
        await page.wait_for_selector("#club-stats:not(.hidden)")

        await page.locator("#stats-seek").fill("м")
        await page.wait_for_timeout(400)
        assert asked == [], "за одной буквой сходили на сервер"
        assert await page.locator("#stats-found").is_hidden()

        await page.locator("#stats-seek").fill("мяу")
        await page.wait_for_selector(".seek-empty")
        assert asked, "за тремя буквами не сходили"
        assert "Никого" in await page.locator(".seek-empty").inner_text()
        await browser.close()


async def test_the_fight_club_is_a_house_on_the_map_like_any_other(server):
    """В здании клуба горит «Карта», а не «Клуб»: туда пришли ногами.

    Экран клуба обслуживает и дома, и справочную за нижней кнопкой, и
    зажигал он всегда «Клуб» — Бойцовский клуб был единственным домом
    города, выпадавшим из «Карты».
    """
    me = make_player("fight_club")
    card = build_card(me, TOKEN, viewer_id=42)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card)
        await page.wait_for_selector("#hero:not(.hidden)")

        # Кнопка внизу ведёт в справочную — там и горит «Клуб»
        await page.locator("#tab-club").click()
        await page.wait_for_selector("#club-ladder:not(.hidden)")
        await pick_desk(page, "players")
        assert "active" in await page.locator("#tab-club").get_attribute("class")
        assert "active" not in await page.locator("#tab-map").get_attribute("class")

        # А здание — дом как всякий другой: горит «Карта»
        await page.evaluate("openClub()")
        await page.wait_for_selector("#club-fights:not(.hidden)")
        assert "active" in await page.locator("#tab-map").get_attribute("class"), (
            "в здании клуба не горит «Карта»"
        )
        assert "active" not in await page.locator("#tab-club").get_attribute("class")
        await browser.close()


async def test_the_raid_house_also_lights_the_map(server):
    """Казино, стадион и часть — тоже дома: у них горит «Карта»."""
    card = build_card(make_player("casino"), TOKEN, viewer_id=42)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card)
        await page.wait_for_selector("#hero:not(.hidden)")
        await page.evaluate("openRaidHouse('casino')")
        await page.wait_for_selector("#club-raid:not(.hidden)")

        assert "active" in await page.locator("#tab-map").get_attribute("class")
        assert "active" not in await page.locator("#tab-club").get_attribute("class")
        await browser.close()


async def test_the_club_building_keeps_the_view_from_inside(server):
    """Вид изнутри в здании клуба не пропадает после справочной.

    Справочная прятала картинку и не возвращала её: правило стояло в
    отрисовке разделов, а не там, где картинку рисуют, — и, зайдя в
    здание после справочной, боец видел дом без интерьера до следующей
    отрисовки карточки.
    """
    me = make_player("fight_club")
    card = build_card(me, TOKEN, viewer_id=42)
    assert card["place"]["interior"], "у клуба нет вида изнутри — проверять нечего"

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, images=True)
        await page.wait_for_selector("#hero:not(.hidden)")

        # Сперва справочная: там вида изнутри быть не должно
        await page.locator("#tab-club").click()
        await page.wait_for_selector("#club-ladder:not(.hidden)")
        await pick_desk(page, "players")
        assert await page.locator("#club-interior").is_hidden()

        # Теперь само здание — и картинка на месте, без перерисовки карточки
        await page.evaluate("openClub()")
        await page.wait_for_selector("#club-fights:not(.hidden)")
        assert await page.locator("#club-interior").is_visible(), (
            "интерьер пропал при входе в здание"
        )
        assert card["place"]["interior"] in await page.locator(
            "#club-pic"
        ).get_attribute("src")

        # И обратно в справочную — снова без интерьера
        await page.locator("#tab-club").click()
        await page.wait_for_selector("#club-ladder:not(.hidden)")
        await pick_desk(page, "players")
        assert await page.locator("#club-interior").is_hidden()
        await browser.close()


async def test_the_club_building_offers_fights_and_squads(server):
    """В здании клуба три дела: бой один на один, бой отрядом и тренировка.

    Рейтинг и статистика сюда не идут: это не дело, а справка, и за ней
    не ходят ногами через весь город.
    """
    async with async_playwright() as pw:
        browser, page = await open_ring(pw, server, None)

        sections = await page.locator("#club-sections .chip").all_inner_texts()
        # рейда среди пузырей нет: в подвал спускаются из казино
        assert sections == ["Одиночные бои", "Групповые бои", "Тренировки"]
        assert await page.locator("#club-title").inner_text() == "🥊 Бойцовский клуб"
        assert await page.locator("#club-fights").is_visible()
        assert await page.locator("#club-players").is_hidden()
        # В здание пришли ногами — значит, есть куда вернуться
        assert await page.locator("#club-back").is_visible()

        await page.get_by_role("button", name="Групповые бои", exact=True).click()
        # Смотрим на класс, а не на пиксели: пока состав не приехал,
        # раздел пуст, и «видимым» его не считает даже открытым
        await page.wait_for_selector("#club-battle:not(.hidden)", state="attached")
        assert await page.locator("#club-fights").is_hidden()
        await browser.close()


async def test_an_empty_ring_offers_to_throw_a_challenge(server):
    async with async_playwright() as pw:
        browser, page = await open_ring(pw, server, None)

        body = await page.locator("#fights-body").inner_text()
        assert "Вызвать на кулачный бой" in body
        assert "Брось вызов" in await page.locator("#fights-note").inner_text()
        await browser.close()


async def test_the_fight_panel_shows_the_board_and_two_columns_of_choices(server):
    """Панель боя: табло сверху, под ним два столбца радиокнопок."""
    async with async_playwright() as pw:
        browser, page = await open_ring(pw, server, ring_with_duel())

        # Над сценой только номер размена: раунды и удары в них считает
        # ветка, а на экране бой виден целиком
        said = await page.locator(".fight-round").inner_text()
        assert said == "🔔 Ход 2", said
        board = await page.locator(".fight-board").inner_text()
        for line in ("Растафарайчик", "VS.", "Марла", "40/100", "✅ Готов", "⏳ Думает"):
            assert line in board

        heads = await page.locator(".zone-head").all_inner_texts()
        # заголовок короткий, а чем бьёт эта рука — в подсказке
        assert heads == ["👊 Удар", "🛡 Блок"]
        columns = page.locator(".zone-list")
        assert await columns.nth(0).locator(".zone").all_inner_texts() == [
            "Голова", "Корпус"
        ]
        assert await columns.nth(1).locator(".zone").all_inner_texts() == [
            "Голова + Корпус", "Корпус + Живот"
        ]
        # пока ничего не выбрано, отправлять нечего
        assert await page.locator("#turn-go").is_disabled()
        await browser.close()


async def test_the_buttons_line_up_under_headers_of_the_same_height(server):
    """Длинное название оружия переносит заголовки во всех столбцах сразу.

    Заголовки и списки лежат двумя рядами одной сетки, поэтому кнопки во
    всех столбцах начинаются на одной высоте — иначе один перенос сдвигал
    бы свой столбец вниз, а соседние оставлял на месте.
    """
    long_named = ring_with_duel({
        "hands": [
            {"hand": 0, "icon": "🔪", "title": "Стилет ассасина"},
            {"hand": 1, "icon": "🔩", "title": "Кастет"},
        ],
    })
    async with async_playwright() as pw:
        browser, page = await open_ring(pw, server, long_named)

        heads = await page.locator(".zone-head").evaluate_all(
            "nodes => nodes.map(one => one.getBoundingClientRect().height)"
        )
        assert len(set(round(height) for height in heads)) == 1

        tops = await page.locator(".zone-list").evaluate_all(
            "nodes => nodes.map(one => Math.round("
            "one.getBoundingClientRect().top))"
        )
        assert len(set(tops)) == 1, "кнопки в столбцах разъехались по высоте"
        await browser.close()


async def test_the_turn_panel_fits_the_screen_without_wrapping(server):
    """Каждая надпись — одна строка, целиком, и панель не шире экрана.

    Наборов ровно два, и третьего быть не может: щит занимает вторую руку,
    поэтому «три столбца» и «блок в три зоны» вместе не встречаются.

    * два оружия — три столбца, блок в две зоны;
    * щит — два столбца, зато блок в три зоны и надписи длиннее.
    """
    two_weapons = ring_with_duel()
    two_weapons["duel"]["hands"] = [
        {"hand": 0, "icon": "🔪", "title": "Стилет ассасина", "label": "Удар 1"},
        {"hand": 1, "icon": "🔩", "title": "Кастет", "label": "Удар 2"},
    ]
    two_weapons["duel"]["blocks"] = [
        {"zone": "head", "title": "Голова+Корпус"},
        {"zone": "chest", "title": "Корпус+Живот"},
    ]

    with_shield = ring_with_duel()
    with_shield["duel"]["hands"] = [
        {"hand": 0, "icon": "🔨", "title": "Кувалда", "label": "Удар"},
    ]
    with_shield["duel"]["blocks"] = [
        {"zone": "head", "title": "Голова+Корпус+Живот"},
        {"zone": "chest", "title": "Корпус+Живот+Пояс"},
    ]

    async with async_playwright() as pw:
        for name, ring in (("два оружия", two_weapons), ("щит", with_shield)):
            for width in (320, 360, 420):
                browser, page = await open_ring(pw, server, ring)
                await page.set_viewport_size({"width": width, "height": 900})
                await page.wait_for_timeout(120)
                where = f"{name}, {width}px"

                # Перенос — это две строки текста, то есть два разных верхних
                # края у его прямоугольников. Считать сами прямоугольники
                # нельзя: шрифт разбивает строку на куски и на одной строке
                tall = await page.locator(".zone-head, .zone span").evaluate_all(
                    "nodes => nodes.filter(one => {"
                    "  const range = document.createRange();"
                    "  range.selectNodeContents(one);"
                    "  const tops = Array.from(range.getClientRects())"
                    "    .map(box => Math.round(box.top));"
                    "  return new Set(tops).size > 1;"
                    "}).map(one => one.textContent)"
                )
                assert tall == [], f"{where}: перенеслись {tall}"

                # панель уместилась в экран, а не вылезла вбок
                spill = await page.locator(".zone-columns").evaluate(
                    "node => node.scrollWidth - node.clientWidth"
                )
                assert spill <= 1, f"{where}: панель шире экрана на {spill}px"

                # и надписи видно целиком, а не обрезанными многоточием
                cut = await page.locator(".zone-head, .zone span").evaluate_all(
                    "nodes => nodes.filter("
                    "one => one.scrollWidth > one.clientWidth + 1"
                    ").map(one => one.textContent)"
                )
                assert cut == [], f"{where}: обрезались {cut}"
                await browser.close()


async def test_the_turn_goes_to_the_judge_in_one_press(server):
    """Выбор живёт на странице, судья узнаёт о нём один раз — по «Вперёд!»."""
    sent = []

    async with async_playwright() as pw:
        browser, page = await open_ring(pw, server, ring_with_duel())

        async def catch(route):
            sent.append(route.request.post_data_json)
            await route.fulfill(
                status=200,
                content_type="application/json",
                body=json.dumps(ring_with_duel({"attack": "head", "block": "chest"})),
            )

        await page.route("**/api/fight", catch)

        # выбрали удар — отправлять всё ещё рано, блока нет
        await page.locator(".zone-list").nth(0).get_by_text("Голова").click()
        assert await page.locator("#turn-go").is_disabled()
        assert sent == []

        await page.locator(".zone-list").nth(1).get_by_text("Корпус + Живот").click()
        assert await page.locator("#turn-go").is_enabled()
        assert sent == []  # до нажатия «Вперёд!» судья ничего не знает

        await page.locator("#turn-go").click()
        await page.wait_for_selector("#turn-go", state="detached")

        assert sent == [{"action": "turn", "attacks": {"0": "head"}, "block": "chest"}]
        # выбор принят: вместо кнопок ожидание соперника
        assert "Ждём соперника" in await page.locator("#fights-body").inner_text()
        await browser.close()


async def test_two_weapons_give_two_columns_and_a_shield_widens_the_block(server):
    """Набор кнопок идёт от снаряжения: две руки — два удара, щит — блок шире."""
    armed = ring_with_duel()
    armed["duel"]["hands"] = [
        {"hand": 0, "icon": "🔪", "title": "Нож"},
        {"hand": 1, "icon": "🔩", "title": "Кастет"},
    ]
    armed["duel"]["blocks"] = [
        {"zone": "head", "title": "Голова + Корпус (+живот 🛡)"},
        {"zone": "chest", "title": "Корпус + Живот (+пояс 🛡)"},
    ]
    sent = []

    async with async_playwright() as pw:
        browser, page = await open_ring(pw, server, armed)

        heads = page.locator(".zone-head")
        assert await heads.all_inner_texts() == ["🔪 Удар 1", "🔩 Удар 2", "🛡 Блок"]
        # название оружия ушло в подсказку: в заголовок оно не помещается
        assert await heads.nth(0).get_attribute("title") == "Нож"
        assert await heads.nth(1).get_attribute("title") == "Кастет"
        assert await page.locator(".zone-columns.three").count() == 1
        assert "(+живот 🛡)" in await page.locator(".zone-list").nth(2).inner_text()

        async def catch(route):
            sent.append(route.request.post_data_json)
            await route.fulfill(
                status=200, content_type="application/json",
                body=json.dumps(ring_with_duel({"chosen": {
                    "attacks": {"0": "head", "1": "chest"}, "attack": "head",
                    "block": "head",
                }})),
            )

        await page.route("**/api/fight", catch)

        # пока выбрана только одна рука, отправлять нельзя
        await page.locator(".zone-list").nth(0).get_by_text("Голова").click()
        await page.locator(".zone-list").nth(2).get_by_text(
            "Голова + Корпус (+живот 🛡)"
        ).click()
        assert await page.locator("#turn-go").is_disabled()

        await page.locator(".zone-list").nth(1).get_by_text("Корпус").click()
        assert await page.locator("#turn-go").is_enabled()

        await page.locator("#turn-go").click()
        await page.wait_for_timeout(200)

        assert sent == [{
            "action": "turn",
            "attacks": {"0": "head", "1": "chest"},
            "block": "head",
        }]
        await browser.close()


async def test_the_choice_can_be_changed_before_it_is_sent(server):
    """Передумать можно сколько угодно: пока не нажали «Вперёд!», выбор свой."""
    async with async_playwright() as pw:
        browser, page = await open_ring(pw, server, ring_with_duel())
        column = page.locator(".zone-list").nth(0)

        await column.get_by_text("Голова").click()
        await column.get_by_text("Корпус").click()

        lit = await page.locator(".zone-list").nth(0).locator(".zone.on").all_inner_texts()
        assert lit == ["Корпус"]  # горит одно, последнее
        await browser.close()


async def test_the_log_speaks_the_words_of_the_judge(server):
    """В аппе тот же комментарий, что в ветке, — сплошным текстом, без раундов."""
    async with async_playwright() as pw:
        browser, page = await open_ring(pw, server, ring_with_duel())

        log = await page.locator(".fight-log").inner_text()
        assert "Ход боя" in log
        assert "Растафарайчик вкладывается кулаком в живот" in log
        assert "Марла ловит момент" in log
        assert "Раунд 1" not in log  # раунды в аппе не считаем
        await browser.close()


async def test_the_damage_is_coloured_by_the_kind_of_strike(server):
    """Обычный урон синим, критический — красным: размен видно с ходу."""
    async with async_playwright() as pw:
        browser, page = await open_ring(pw, server, ring_with_duel())

        # Журнал приезжает ответом сервера, а `all_inner_texts` ничего не
        # ждёт: без этой строки проверка иногда читала пустой список
        await page.wait_for_selector(".fight-log .dmg")
        marks = page.locator(".fight-log .dmg")
        # Лента идёт по порядку боя, поэтому первым стоит первый удар.
        # Подсветка едет со своей строкой: удары и слова судьи
        # связываются при разборе размена, а не по месту в ленте
        assert await marks.all_inner_texts() == ["−5", "−60"]
        assert await marks.nth(0).get_attribute("class") == "dmg"
        assert await marks.nth(1).get_attribute("class") == "dmg crit"

        colours = [
            await marks.nth(index).evaluate("node => getComputedStyle(node).color")
            for index in range(2)
        ]
        assert colours[0] != colours[1]  # цвет и правда разный, а не только класс

        # строка от подсветки не рассыпалась
        log = await page.locator(".fight-log").inner_text()
        assert "Марла ловит момент и лупит ножом в голову" in log
        assert "−60 [40/100]" in log
        await browser.close()


async def test_the_corner_break_hides_the_buttons(server):
    """В перерыве бить некуда: панель ждёт вместе с бойцами."""
    resting = ring_with_duel()
    resting["duel"]["resting"] = True

    async with async_playwright() as pw:
        browser, page = await open_ring(pw, server, resting)

        assert await page.locator(".zone").count() == 0
        assert "по углам" in await page.locator("#fights-body").inner_text()
        await browser.close()


async def test_the_ring_waits_for_the_gong_of_the_one_who_called(server):
    """Соперник вышел — бой ждёт: гонг даёт тот, кто звал."""
    waiting = ring_with_duel()
    waiting["duel"]["started"] = False
    sent = []

    async with async_playwright() as pw:
        browser, page = await open_ring(pw, server, waiting)

        assert await page.locator(".zone").count() == 0  # бить ещё нечем
        body = await page.locator("#fights-body").inner_text()
        assert "Гонга ещё не было" in body and "Соперник вышел" in body

        async def catch(route):
            sent.append(route.request.post_data_json)
            await route.fulfill(
                status=200, content_type="application/json",
                body=json.dumps(ring_with_duel()),
            )

        await page.route("**/api/fight", catch)
        await page.get_by_role("button", name="🥊 Выйти на ринг").click()
        await page.wait_for_selector("#turn-go")

        assert sent == [{"action": "go"}]
        await browser.close()


async def test_the_one_who_was_called_only_waits(server):
    """Второму бойцу решать нечего: он может только уйти."""
    waiting = ring_with_duel()
    waiting["duel"]["started"] = False
    waiting["duel"]["yours_to_start"] = False

    async with async_playwright() as pw:
        browser, page = await open_ring(pw, server, waiting)

        body = await page.locator("#fights-body").inner_text()
        assert "Ждём, пока вызвавший даст гонг" in body
        assert await page.get_by_role("button", name="🥊 Выйти на ринг").count() == 0
        assert await page.get_by_role("button", name="Отказаться").count() == 1
        await browser.close()


async def test_the_end_of_the_fight_shows_the_result(server):
    """Бой кончился — на экране итог теми же словами, что и в ветке."""
    over = ring_with_duel()
    over["duel"]["finished"] = True
    over["duel"]["summary"] = [
        "🏆 Победа: Растафарайчик (Воин)",
        "",
        "📊 Итоги",
        "💀 Растафарайчик: Нанесено урона 133, получено +114 опыта, "
        "+20 💰, рейтинг 1054 (+20)",
        "🥷 Марла: Нанесено урона 61, получено 0 опыта, рейтинг 993 (−20)",
    ]
    sent = []

    async with async_playwright() as pw:
        browser, page = await open_ring(pw, server, over)

        assert "Бой окончен" in await page.locator(".fight-round").inner_text()
        assert await page.locator(".zone").count() == 0  # драться уже нечем
        card = await page.locator(".fight-finish").inner_text()
        assert "🏆 Победа: Растафарайчик" in card
        assert "Нанесено урона 133, получено +114 опыта" in card
        assert "рейтинг 993 (−20)" in card

        async def catch(route):
            sent.append(route.request.post_data_json)
            await route.fulfill(
                status=200, content_type="application/json",
                body=json.dumps({**ring_with_duel(), "duel": None}),
            )

        await page.route("**/api/fight", catch)
        await page.get_by_role("button", name="Завершить бой").click()
        await page.wait_for_selector(".fight-finish", state="detached")

        assert sent == [{"action": "done"}]
        assert "Брось вызов" in await page.locator("#fights-note").inner_text()
        await browser.close()


# ---------- рейд ----------


BOSS_IN_WAVE = {
    "number": -1, "code": "cellar_boss", "title": "Босс Подвала",
    "emoji": "🩸", "image": "", "fclass": "Танк", "fclass_emoji": "🛡️",
    "level": 9, "hp": 180, "max_hp": 300, "percent": 60, "alive": True,
    "weapon": "кувалдой", "against": 42, "yours": True,
}


def raid_with_wave(over=None) -> dict:
    """Ответ подвала: идёт волна, один боец уже отработал."""
    raid = {
        "id": 1, "wave": 2, "in_app": True, "resting": False,
        "finished": False, "summary": [],
        "boss": BOSS_IN_WAVE,
        "gang": [BOSS_IN_WAVE],
        # В казино сервер цели не присылает: босс один, и подпись «бьём
        # его» сказала бы очевидное
        "foe": None,
        "party": [
            {
                "user_id": 42, "name": "Растафарайчик", "level": 5, "emoji": "⚔️",
                "hp": 70, "max_hp": 100, "percent": 70, "damage_dealt": 45,
                "alive": True, "acted": False, "you": True,
            },
            {
                "user_id": 43, "name": "Марла", "level": 4, "emoji": "🗡️",
                "hp": 20, "max_hp": 95, "percent": 21, "damage_dealt": 60,
                "alive": True, "acted": True, "you": False,
            },
            {
                "user_id": 44, "name": "Зевака", "level": 3, "emoji": "🛡️",
                "hp": 0, "max_hp": 90, "percent": 0, "damage_dealt": 10,
                "alive": False, "acted": True, "you": False,
            },
        ],
        "yours": True, "alive": True, "acted": False,
        "chosen": {"attack": None, "block": None},
        "log": [
            {
                "number": 1, "round": 1, "turn": 1, "finished": False,
                "winner_id": None, "hp_after": {"42": 70, "-1": 180},
                "lines": [
                    "👊 Растафарайчик вламывает кулаком в живот, "
                    "Босс Подвала оседает, −45 [180/300]",
                ],
                "strikes": [
                    {
                        "attacker_id": 42, "defender_id": -1, "zone": "belly",
                        "zone_title": "Живот", "zone_where": "в живот",
                        "outcome": "hit", "emoji": "👊", "title": "попал",
                        "weapon": "кулаком", "damage": 45, "counter": 0,
                        "armor": 0, "hp_after": 180, "missed_turn": False,
                    }
                ],
            }
        ],
    }
    raid.update(over or {})
    live = {**BOSS_CARD, "live": True}
    return {**EMPTY_RAID, "raid": raid, "boss": live, "roster": [live]}


async def open_raid(pw, server, raid=None, telegram="", images=False):
    """Открыть подвал.

    Пузыря «Рейд» среди разделов клуба больше нет: в подвал спускаются из
    казино на карте. Сам раздел жив, и тесты рейда — про него, а не про
    дорогу до казино; её проверяет test_locations_app.
    """
    # Дорога та же, что у человека: карта, дверь казино, кнопка «Рейд» в
    # шапке зала. Дверь открывает игорный зал — в казино приходят
    # играть, — а рейд живёт за той же кнопкой, что и работа
    browser, page = await open_page(
        pw, server, build_card(make_player("casino"), TOKEN, viewer_id=42),
        raid=raid, city=city_map("casino"), telegram=telegram, images=images,
    )
    await page.wait_for_selector("#hero:not(.hidden)")
    await page.locator("#tab-map").click()
    await page.wait_for_selector(".zone-house")
    await page.locator(".zone-house").filter(has_text="Казино").click()
    await page.wait_for_selector("#casino:not(.hidden)")
    await page.locator(".raid-entry").click()
    await page.wait_for_selector("#club-raid:not(.hidden)")
    return browser, page


def hooligan(number: int, title: str, hp: int, against=None, yours=False) -> dict:
    """Один гопник на табло, как его отдаёт сервер."""
    return {
        "number": number, "code": "gang_rogue", "title": title, "emoji": "🤸",
        "image": "", "fclass": "Трикстер", "fclass_emoji": "🤸", "level": 10,
        "hp": hp, "max_hp": 240, "percent": round(hp * 100 / 240),
        "alive": hp > 0, "weapon": "зонтом", "against": against, "yours": yours,
    }


GANG = [
    hooligan(-1, "Лидер банды", 300, against=42, yours=True),
    hooligan(-2, "Трикстер", 0),
    hooligan(-3, "Воин", 120, against=43),
    hooligan(-4, "Ассасин №1", 240),
    hooligan(-5, "Ассасин №2", 240),
]


def raid_with_gang(over=None) -> dict:
    """Та же волна, но против банды из пяти, и один из них уже лёг."""
    body = raid_with_wave(
        {"gang": GANG, "boss": GANG[0], "foe": GANG[0], **(over or {})}
    )
    body["kind"] = {
        **body["kind"], "code": "hooligans", "alone": False,
        "title": "Стычка с футбольными фанатами", "house": "stadium",
        "min_party": 3, "foes": 5, "grows": True, "foe_level": 10,
    }
    body["roster"] = [{**BOSS_CARD, "live": True, "alone": False}]
    return body


async def test_the_gang_stands_on_the_board_one_card_each(server):
    """Твой соперник — верхняя карта колоды, прочие под ним.

    Пять портретов в колонку не влезают, да и ищут на этом табло не лицо.
    Во всю величину лежит тот, с кем дерёшься сейчас; прочие уходят в
    колоду, и у каждого видна верхняя часть карты — имя и шкала.
    """
    async with async_playwright() as pw:
        browser, page = await open_raid(pw, server, raid_with_gang())

        # Крупная карточка одна, и это твой соперник: рамка синяя
        big = page.locator(".raid-foes > .boss-card")
        assert await big.count() == 1
        assert await page.locator(".boss-card.mine").count() == 1
        assert "Лидер банды" in await big.inner_text()
        # Подписи «твой» больше нет: рамку видно быстрее слова
        assert "твой" not in await page.locator("#raid-body").inner_text()

        # Остальные четверо — в колоде, и своего соперника там уже нет
        rest = page.locator(".raid-foes .stack-card")
        assert await rest.count() == 4
        # В разметке колода идёт снизу вверх, поэтому читаем с конца
        names = await rest.evaluate_all(
            "nodes => nodes.map(one => one.querySelector('.fight-name')"
            ".textContent).reverse()"
        )
        assert not [one for one in names if "Лидер банды" in one]
        # Павший уходит на дно колоды сам, где бы сервер его ни прислал
        assert "💀" in names[-1] and "Трикстер" in names[-1]
        assert await page.locator(".raid-foes .stack-card.down").count() == 1
        assert "готов" in await rest.first.inner_text()

        # Портрет только у крупной карточки — в стопке лиц нет
        assert await page.locator(".raid-foes .boss-face").count() == 0
        await browser.close()


async def test_the_face_stands_above_the_name_and_the_bar(server):
    """Сначала лицо, под ним имя и шкала — в таком порядке на него и смотрят.

    Портрет стоял под шкалой: сначала числа, потом лицо. На экране из
    одной карточки это читалось наоборот — глаз цеплялся за картинку и
    уходил вверх, мимо имени, которое к ней и относится.
    """
    boss = {**BOSS_IN_WAVE, "image": "https://pub-test.r2.dev/bosses/cellar.png"}
    raid = raid_with_wave({"boss": boss, "gang": [boss]})
    async with async_playwright() as pw:
        browser, page = await open_raid(pw, server, raid, images=True)
        await page.wait_for_selector(".boss-face")

        order = await page.locator(".raid-foes > .boss-card").evaluate(
            "node => Array.from(node.children).map(one => one.className)"
        )
        assert order == ["boss-face", "fight-name", "fight-hp", "fight-bar"]

        face = await page.locator(".boss-face").bounding_box()
        name = await page.locator(".boss-card .fight-name").bounding_box()
        bar = await page.locator(".boss-card .fight-bar").bounding_box()
        assert face["y"] + face["height"] <= name["y"], "имя заехало на портрет"
        assert name["y"] < bar["y"]
        await browser.close()


async def test_the_foe_deck_turns_with_the_queue(server):
    """Наверху тот, с кем размен сейчас; за ним — следующий по кругу.

    Круг идёт по порядку, в котором банда выставляет своих, и колода
    крутится вместе с ним: добили одного — наверх выходит следующий, а
    тот, с кем только что дрались, уходит в конец. Павшие при этом
    ложатся глубже всех, где бы их ни застал круг.
    """
    gang = raid_with_gang()["raid"]["gang"]
    # Банда выставляет своих в этом порядке: Лидер, Трикстер (он уже
    # лёг), Воин, Ассасин №1, Ассасин №2. Прицел смотрящего дошёл до
    # четвёртого — до «Ассасина №1»
    aimed = {**gang[3], "against": 42, "yours": True}
    raid = raid_with_gang({
        "gang": [*gang[:3], aimed, gang[4]],
        "foe": aimed,
    })
    async with async_playwright() as pw:
        browser, page = await open_raid(pw, server, raid)

        assert "Ассасин №1" in await page.locator(
            ".raid-foes > .boss-card"
        ).inner_text()
        # В разметке колода идёт снизу вверх: первой стоит самая глубокая
        # карта, последней — ближайшая к верхней. Читаем снизу вверх, то
        # есть в порядке самой колоды
        names = await page.locator(".raid-foes .stack-card .fight-name").evaluate_all(
            "nodes => nodes.map(one => one.textContent).reverse()"
        )
        # Круг пошёл дальше с четвёртого, обошёл конец и вернулся к началу
        assert [one.split(" ")[-1] for one in names] == [
            "№2", "банды", "Воин", "Трикстер"
        ], names
        # Лидер в колоде ниже «Ассасина №2»: круг дошёл до конца списка и
        # пошёл сначала, а не прыгнул к первому по порядку
        assert "Ассасин" in names[0] and "Лидер" in names[1]
        # Павший — глубже всех, то есть в самом верху экрана
        assert "💀" in names[-1]
        top = await page.locator(".raid-foes .stack-card").first.bounding_box()
        rest = await page.locator(".raid-foes .stack-card").nth(1).bounding_box()
        assert top["y"] < rest["y"], "павший не ушёл наверх"
        await browser.close()


async def test_the_board_says_who_we_are_hitting_right_now(server):
    """Цель в банде меняется каждый ход — её имя стоит над кнопками удара.

    Без этой строки боец жмёт удар, не зная, по кому: на табло из пяти
    рамка «твой» видна, а под пальцем — нет.
    """
    async with async_playwright() as pw:
        browser, page = await open_raid(pw, server, raid_with_gang())

        aim = page.locator(".raid-aim")
        assert await aim.count() == 1
        said = await aim.inner_text()
        assert "Бьём" in said and "Лидер банды" in said
        assert "300/240" in said or "300" in said
        await browser.close()


async def test_the_cellar_does_not_say_whom_to_hit(server):
    """В подвале босс один, и подпись сказала бы очевидное."""
    async with async_playwright() as pw:
        browser, page = await open_raid(pw, server, raid_with_wave())

        assert await page.locator(".raid-aim").count() == 0
        await browser.close()


async def test_the_stadium_tells_the_party_what_it_is_walking_into(server):
    """Перед сбором экран называет, сколько их и что они не подстроятся."""
    async with async_playwright() as pw:
        empty = raid_with_gang()
        empty["raid"] = None
        browser, page = await open_raid(pw, server, empty)

        body = await page.locator("#raid-body").inner_text()
        assert "Стычка с футбольными фанатами" in body
        assert "выходит 5 человек 10-го уровня" in body
        assert "за каждого бойца сверх 3" in body
        assert "Нужно собрать хотя бы 3" in body
        await browser.close()


async def test_the_raid_tells_its_story_and_opens_the_numbers(server):
    """Под заголовком — рассказ о рейде, под «i» — одни числа.

    Прежде под куклой босса стояли две строки: его повадка и объяснение,
    как он подстраивается под отряд. Про рейд теперь рассказывает
    рассказ под заголовком, а карточка под «i» осталась числами —
    уровень, здоровье, урон, броня.
    """
    async with async_playwright() as pw:
        browser, page = await open_raid(pw, server)

        head = await page.locator(".raid-head").inner_text()
        assert "Ограбление Босса Казино" in head
        assert "Доход от казино растёт с каждым днём" in head
        assert "2 раза в день" in head
        assert await page.locator(".boss-stats").count() == 0

        # Рассказ стоит строкой ниже, а не поверх заголовка: шапка —
        # флексбокс, и целую строку рассказ должен занимать сам
        title = await page.locator(".raid-head .shelf-head").bounding_box()
        story = await page.locator(".raid-story").bounding_box()
        info = await page.locator("#boss-info").bounding_box()
        assert story["y"] >= title["y"] + title["height"]
        assert story["y"] >= info["y"] + info["height"]

        await page.locator("#boss-info").click()
        await page.wait_for_selector(".boss-stats")

        card = await page.locator(".boss-stats").inner_text()
        # Под куклой ничего не пишем: ни повадки, ни объяснений
        assert "Он тут всё построил" not in card
        assert "выше отряда" not in card
        for line in ("Уровень", "304", "Кувалда", "15–25", "🪨 Сопротивление", "31%"):
            assert line in card
        assert "Броня: Голова" in card and "Броня: Ноги" not in card  # нулевую не пишем

        # босс стоит куклой, как боец: надетое по слотам, пустые — тенью
        doll = page.locator(".boss-stats .sheet-doll")
        assert await doll.locator(".slot").count() == 3
        assert await doll.locator(".slot.empty").count() == 1
        assert await doll.locator(".avatar").count() == 1
        # тап по слоту рассказывает, что там надето
        await doll.locator(".slot").first.click()

        # вторым нажатием карточка закрывается
        await page.locator("#boss-info").click()
        await page.wait_for_selector(".boss-stats", state="detached")
        await browser.close()


async def test_the_boss_card_stays_numbers_only_in_a_live_raid(server):
    """И в идущем рейде под куклой числа, а не рассказ о нём."""
    async with async_playwright() as pw:
        browser, page = await open_raid(pw, server, raid_with_wave())

        await page.locator("#boss-info").click()
        await page.wait_for_selector(".boss-stats")

        card = await page.locator(".boss-stats").inner_text()
        assert "босс идущего рейда" not in card
        assert "Уровень" in card and "Броня" in card
        # Рассказ при этом на месте — он у рейда, а не у босса
        assert "Доход от казино растёт" in await page.locator(
            ".raid-head"
        ).inner_text()
        await browser.close()


async def test_an_empty_cellar_asks_for_a_pass(server):
    """Размер отряда не спрашивают — спрашивают пропуск."""
    sent, asked = [], []

    async with async_playwright() as pw:
        browser, page = await open_raid(pw, server)

        body = await page.locator("#raid-body").inner_text()
        assert "Открыто с 20:00 до 22:00 мск" in body
        assert "Билет в казино, в инвентаре: 2 шт." in body
        assert await page.locator("#raid-size").count() == 0

        async def catch(route):
            sent.append(route.request.post_data_json)
            await route.fulfill(
                status=200, content_type="application/json",
                body=json.dumps(raid_with_wave()),
            )

        def on_dialog(dialog):
            asked.append(dialog.message)
            asyncio.ensure_future(dialog.dismiss())

        await page.route("**/api/raid", catch)
        page.on("dialog", on_dialog)

        # отказ — пропуск на месте
        await page.locator("#raid-open").click()
        await page.wait_for_timeout(200)
        assert sent == []
        assert "Вы используете Билет в казино из инвентаря" in asked[0]
        assert "Останется: 1" in asked[0]

        page.remove_listener("dialog", on_dialog)
        page.on("dialog", lambda dialog: asyncio.ensure_future(dialog.accept()))
        await page.locator("#raid-open").click()
        await page.wait_for_selector("#raid-go")

        assert sent == [{"action": "open", "buy": False}]
        await browser.close()


async def test_an_empty_pocket_offers_to_buy_a_pass(server):
    """Пропусков нет — предлагаем купить в том же окне, одним согласием."""
    empty = {**EMPTY_RAID, "gate": {**EMPTY_RAID["gate"], "passes": 0}}
    sent, asked = [], []

    async with async_playwright() as pw:
        browser, page = await open_raid(pw, server, empty)

        async def catch(route):
            sent.append(route.request.post_data_json)
            await route.fulfill(
                status=200, content_type="application/json",
                body=json.dumps(raid_with_wave()),
            )

        await page.route("**/api/raid", catch)
        page.on("dialog", lambda dialog: (
            asked.append(dialog.message), asyncio.ensure_future(dialog.accept())
        ))
        await page.locator("#raid-open").click()
        await page.wait_for_selector("#raid-go")

        assert "Купить Билет в казино за 10 кредитов и войти?" in asked[0]
        assert sent == [{"action": "open", "buy": True}]
        await browser.close()


async def test_the_board_deals_two_decks(server):
    """Две колоды на нижнем краю: верхняя карта внизу, глубокие — выше.

    Верхняя карта колоды — та, что ближе всех к смотрящему: слева ты,
    справа твой соперник. Лежит она у самого низа и во всю величину, а
    каждая следующая карта колоды выглядывает из-под неё сверху — видно
    только верхний край с именем и шкалой.
    """
    async with async_playwright() as pw:
        browser, page = await open_raid(pw, server, raid_with_wave())

        body = page.locator("#raid-body")
        assert await body.locator(".versus").inner_text() == "⚔️"
        order = await body.evaluate(
            "node => Array.from(node.querySelectorAll("
            "'.raid-board > *')).map(one => one.className)"
        )
        assert order == ["raid-deck raid-mates", "versus", "raid-deck raid-foes"]

        # Обе колоды и мечи между ними стоят на одной нижней черте
        board = await body.locator(".raid-board").bounding_box()
        you = await body.locator(".raid-you").bounding_box()
        swords = await body.locator(".versus").bounding_box()
        boss = await body.locator(".boss-card").bounding_box()
        bottoms = [round(box["y"] + box["height"]) for box in (you, swords, boss)]
        assert max(bottoms) - min(bottoms) <= 2, f"низ разъехался: {bottoms}"
        assert you["x"] < swords["x"] < boss["x"]
        for box, share in ((you, 0.45), (swords, 0.10), (boss, 0.45)):
            assert abs(box["width"] / board["width"] - share) < 0.04, box["width"]

        # Верхняя карта — последняя в колоде и самая нижняя на экране
        deck = page.locator(".raid-mates > *")
        assert "raid-you" in (await deck.last.get_attribute("class"))
        cards = [
            await deck.nth(number).bounding_box()
            for number in range(await deck.count())
        ]
        tops = [round(box["y"]) for box in cards]
        assert tops == sorted(tops), f"колода не идёт сверху вниз: {tops}"
        assert cards[-1]["y"] + cards[-1]["height"] == pytest.approx(
            bottoms[0], abs=2
        )

        # Карты лежат внахлёст, и видно у каждой верхний край
        for over, under in zip(cards, cards[1:]):
            assert under["y"] < over["y"] + over["height"], "карты сошлись встык"
        name = await body.locator(
            ".raid-mates .stack-card .fight-name"
        ).last.bounding_box()
        assert name["y"] + name["height"] <= cards[-1]["y"] + 1, "имя закрыто"

        # Проверяем не правило, а что видно: в полосе нахлёста палец
        # попадает в верхнюю карту, а не в ту, что лежит под ней. Без слоя
        # («z-index») позиционированная карта колоды рисуется поверх
        # непозиционированной верхней, и колода ложится не той стороной
        on_top = await page.evaluate(
            "point => { const node = document.elementFromPoint(point.x, point.y);"
            " return node && node.closest('.raid-you, .stack-card').className; }",
            {"x": round(you["x"] + you["width"] / 2), "y": round(you["y"]) + 2},
        )
        assert on_top == "raid-you", on_top
        await browser.close()


async def test_the_opener_starts_the_raid_by_that_name(server):
    """Кнопка созвавшего называется «Начать сейчас» и не липнет к соседней."""
    mine = {
        **EMPTY_RAID,
        "lobby": {
            "id": 9, "size": 10, "total": 2, "mine": True, "joined": True,
            "in_app": True, "seconds_left": 65, "timeout": 120,
            "can_start": True,
            "boss": {
                "code": "cellar_boss", "title": "Босс Казино",
                "emoji": "🩸", "image": "", "tagline": "",
            },
            "members": [
                {"user_id": 42, "name": "Растафарайчик", "level": 5},
                {"user_id": 43, "name": "Марла", "level": 4},
            ],
        },
    }
    async with async_playwright() as pw:
        browser, page = await open_raid(pw, server, mine)

        start = page.locator("#raid-start-now")
        assert await start.inner_text() == "⚔️ Начать сейчас"
        gap = await start.evaluate(
            "node => parseFloat(getComputedStyle(node).marginBottom)"
        )
        assert gap > 0, "кнопка «Начать сейчас» наезжает на «Выйти из отряда»"
        await browser.close()


async def test_a_beaten_boss_closes_the_window(server):
    """Победил в это окно — кнопки нет, и сказано почему."""
    done = {
        **EMPTY_RAID,
        "gate": {**EMPTY_RAID["gate"], "won": True, "spent": True},
    }
    async with async_playwright() as pw:
        browser, page = await open_raid(pw, server, done)

        body = await page.locator("#raid-body").inner_text()
        assert "Своё в это окно ты уже взял" in body
        assert "с 00:00 до 02:00 мск" in body
        assert await page.locator("#raid-open").is_disabled()
        await browser.close()


async def test_a_shut_cellar_says_when_it_opens(server):
    shut = {
        **EMPTY_RAID,
        "gate": {**EMPTY_RAID["gate"], "open": False, "window": ""},
    }
    async with async_playwright() as pw:
        browser, page = await open_raid(pw, server, shut)

        body = await page.locator("#raid-body").inner_text()
        assert "Закрыто. Пускают 0–2, 8–10, 12–14, 16–18, 20–22 мск." in body
        assert "Ближайшее окно с 00:00 до 02:00 мск." in body
        assert await page.locator("#raid-open").is_disabled()
        await browser.close()


async def test_a_gathering_party_can_be_joined(server):
    lobby = {
        **EMPTY_RAID,
        "lobbies": [
            {
                "id": 5, "size": 4, "total": 2, "mine": False, "joined": False,
                "in_app": True, "seconds_left": 125, "timeout": 600,
                "can_start": True,
                "boss": {
                    "code": "cellar_boss", "title": "Босс Подвала",
                    "emoji": "🩸", "image": "", "tagline": "",
                },
                "members": [
                    {"user_id": 43, "name": "Марла", "level": 4},
                    {"user_id": 44, "name": "Зевака", "level": 3},
                ],
            }
        ],
    }
    sent = []

    async with async_playwright() as pw:
        browser, page = await open_raid(pw, server, lobby)

        card = await page.locator(".fight-card").inner_text()
        assert "Босс Подвала — отряд 2/4" in card
        assert "Марла [4]" in card
        assert "Выходим через 2:0" in card  # часы тикают, секунды не ловим
        # вывести отряд может только тот, кто его собрал
        assert await page.locator("#raid-start-now").count() == 0

        async def catch(route):
            sent.append(route.request.post_data_json)
            await route.fulfill(
                status=200, content_type="application/json",
                body=json.dumps(raid_with_wave()),
            )

        await page.route("**/api/raid", catch)
        # чужой сбор — тот же пропуск и то же согласие, что и на свой
        page.on("dialog", lambda dialog: asyncio.ensure_future(dialog.accept()))
        await page.get_by_role("button", name="🩸 В отряд").click()
        await page.wait_for_selector("#raid-go")

        assert sent == [{"action": "join", "lobby_id": 5, "buy": False}]
        await browser.close()


async def test_the_opener_sees_the_clock_and_the_early_start(server):
    """Свой сбор: обратный отсчёт тикает, а рядом кнопка «Выходим сейчас»."""
    mine = {
        **EMPTY_RAID,
        "lobby": {
            "id": 7, "size": 4, "total": 2, "mine": True, "joined": True,
            "in_app": True, "seconds_left": 65, "timeout": 600,
            "can_start": True,
            "boss": {
                "code": "cellar_boss", "title": "Босс Подвала",
                "emoji": "🩸", "image": "", "tagline": "",
            },
            "members": [
                {"user_id": 42, "name": "Растафарайчик", "level": 5},
                {"user_id": 43, "name": "Марла", "level": 4},
            ],
        },
    }
    sent = []

    async with async_playwright() as pw:
        browser, page = await open_raid(pw, server, mine)

        clock = await page.locator(".lobby-clock").inner_text()
        assert clock.startswith("⏳ Выходим через 1:0")

        # секунда прошла — на экране это видно, без нового ответа сервера
        await page.wait_for_function(
            "() => document.querySelector('.lobby-clock')"
            ".textContent !== " + json.dumps(clock)
        )

        async def catch(route):
            sent.append(route.request.post_data_json)
            await route.fulfill(
                status=200, content_type="application/json",
                body=json.dumps(raid_with_wave()),
            )

        await page.route("**/api/raid", catch)
        await page.locator("#raid-start-now").click()
        await page.wait_for_selector("#raid-go")

        assert sent == [{"action": "go"}]
        await browser.close()


async def test_a_lonely_gathering_has_nothing_to_start(server):
    """Один в подвал не ходит: кнопки ранней отправки нет."""
    alone = {
        **EMPTY_RAID,
        "lobby": {
            "id": 8, "size": 4, "total": 1, "mine": True, "joined": True,
            "in_app": True, "seconds_left": 590, "timeout": 600,
            "can_start": False,
            "boss": {
                "code": "cellar_boss", "title": "Босс Подвала",
                "emoji": "🩸", "image": "", "tagline": "",
            },
            "members": [{"user_id": 42, "name": "Растафарайчик", "level": 5}],
        },
    }

    async with async_playwright() as pw:
        browser, page = await open_raid(pw, server, alone)

        assert await page.locator("#raid-start-now").count() == 0
        assert "Выходим через 9:5" in await page.locator(".lobby-clock").inner_text()
        await browser.close()


async def test_the_wave_shows_the_boss_and_the_whole_party(server):
    async with async_playwright() as pw:
        browser, page = await open_raid(pw, server, raid_with_wave())

        # Номера волны на экране больше нет: он ничего не решал, а стоял
        # над шкалами здоровья
        assert await page.locator(".fight-round").count() == 0
        boss = await page.locator(".boss-card").inner_text()
        assert "Босс Подвала [9]" in boss and "180/300" in boss

        # Ты — крупной карточкой, с уроном: по нему считают, кому вещь
        you = await page.locator(".raid-you").inner_text()
        assert "⏳ ⚔️ Растафарайчик [5] — ты" in you and "урона 45" in you

        # Остальные — в колоде, по карте на человека. В разметке она идёт
        # снизу вверх, поэтому читаем с конца — в порядке самой колоды
        mates = list(reversed(
            await page.locator(".raid-mates .stack-card").all_inner_texts()
        ))
        assert len(mates) == 2
        assert "✅" in mates[0] and "Марла" in mates[0]  # Марла отработала волну
        assert "💀" in mates[1] and "Зевака" in mates[1]  # Зеваку вынесли
        assert await page.locator(".raid-mates .stack-card.down").count() == 1
        await browser.close()


async def test_the_fallen_sink_to_the_bottom_of_the_deck(server):
    """Павший уходит на дно колоды — то есть в самый верх экрана.

    Помочь и добить можно только живых, а павший посреди колоды каждый
    раз сбивает счёт. Сервер прислал его первым — на дно он ляжет всё
    равно.
    """
    party = raid_with_wave()["raid"]["party"]
    # Зеваку вынесли, и в ответе сервера он идёт первым
    raid = raid_with_wave({"party": [party[2], party[0], party[1]]})
    async with async_playwright() as pw:
        browser, page = await open_raid(pw, server, raid)

        assert "Растафарайчик" in await page.locator(".raid-you").inner_text()
        cards = page.locator(".raid-mates .stack-card")
        mates = list(reversed(await cards.all_inner_texts()))
        assert "Марла" in mates[0]
        assert "Зевака" in mates[1] and "💀" in mates[1]

        # И на экране павший выше всех — глубже в колоде некуда
        boxes = [await cards.nth(number).bounding_box() for number in range(2)]
        assert boxes[0]["y"] < boxes[1]["y"]
        assert "Зевака" in await cards.first.inner_text()
        await browser.close()


def crowd(size: int) -> list[dict]:
    """Отряд на `size` бойцов: первый — ты, остальные живые и безымянные."""
    return [
        {
            "user_id": 42 + i, "name": "Боец " + str(i), "level": 5, "emoji": "⚔️",
            "hp": 70, "max_hp": 100, "percent": 70, "damage_dealt": 10,
            "alive": True, "acted": False, "you": i == 0,
        }
        for i in range(size)
    ]


async def test_a_big_party_fits_into_the_stack_whole(server):
    """В подвал ходят вдесятером, и видно всех — стопка на то и стопка.

    Списком десять карточек выдавливали с экрана кнопки хода, и хвост
    приходилось прятать под «ещё N». В стопке карточки лежат внахлёст, и
    девятеро занимают меньше, чем занимали трое списком.
    """
    async with async_playwright() as pw:
        browser, page = await open_raid(pw, server, raid_with_wave({"party": crowd(10)}))

        cards = page.locator(".raid-mates .stack-card")
        assert await cards.count() == 9, "кого-то спрятали"
        assert await page.locator(".raid-you").count() == 1
        # Все на виду: прятать больше нечего, и раскрывать нечего
        assert await page.locator(".party-more").count() == 0
        assert await cards.first.is_visible() and await cards.last.is_visible()

        # Карточки лежат внахлёст: каждая следующая начинается выше, чем
        # кончилась предыдущая
        boxes = await cards.evaluate_all(
            "nodes => nodes.map(one => {"
            "const box = one.getBoundingClientRect();"
            "return [box.top, box.bottom];})"
        )
        for (_, bottom), (top, _) in zip(boxes, boxes[1:]):
            assert top < bottom, "карточки сошлись встык, а не стопкой"
        # И при этом у каждой видно имя со шкалой
        assert await page.locator(".raid-mates .stack-card .fight-bar").count() == 9
        await browser.close()


# Старый настольный клиент: объект вибрации в SDK есть, а вызов бросает.
# Так ведёт себя Telegram, когда версия клиента ниже той, в которой метод
# появился, — проверка «а есть ли HapticFeedback» такой клиент проходит
OLD_CLIENT = """
window.Telegram = {
  WebApp: {
    initData: "",
    ready() {},
    expand() {},
    HapticFeedback: {
      impactOccurred() { throw new Error("WebAppMethodUnsupported"); },
      selectionChanged() { throw new Error("WebAppMethodUnsupported"); },
      notificationOccurred() { throw new Error("WebAppMethodUnsupported"); },
    },
  },
};
"""


async def test_a_client_without_vibration_still_fights(server):
    """Клиент без вибрации не должен терять удары.

    Вибрация вызывалась до `try`, и на старом настольном клиенте бросок
    оставлял флаг «занято» поднятым навсегда: первый удар уходил или не
    уходил, а дальше кнопки молчали — без единого слова на экране.
    """
    sent = []

    async with async_playwright() as pw:
        browser, page = await open_raid(
            pw, server, raid_with_wave(), telegram=OLD_CLIENT
        )

        async def catch(route):
            sent.append(route.request.post_data_json)
            await route.fulfill(
                status=200, content_type="application/json",
                body=json.dumps(raid_with_wave()),  # волна идёт, ход снова доступен
            )

        await page.route("**/api/raid", catch)

        async def swing():
            await page.locator("#club-raid .zone-list").nth(0).get_by_text(
                "Голова"
            ).click()
            await page.locator("#club-raid .zone-list").nth(1).get_by_text(
                "Корпус + Живот"
            ).click()
            await page.locator("#raid-go").click()

        await swing()
        assert len(sent) == 1, "первый удар не ушёл"

        # И второй тоже: флаг «занято» обязан опуститься
        await page.wait_for_selector("#raid-go")
        await swing()
        assert len(sent) == 2, "после первого удара кнопки замолчали"
        await browser.close()


async def test_a_pressed_trick_shows_up_in_the_raid_at_once(server):
    """Нажал приём — обводка зелёная, энергия меньше. Сразу, а не потом.

    Раздел перерисовывается только когда что-то поменялось, и в список
    «что-то» приёмы не входили. Сервер честно списывал энергию и клал
    заготовку, а на экране не менялось ничего: ни волна, ни здоровье, ни
    длина лога от нажатия не двигаются. Игрок видел прежнюю шкалу и
    несветящуюся плитку до самой следующей волны.
    """
    before = raid_with_wave()
    before["raid"]["abilities"] = tricks_state(energy=9)
    for trick in before["raid"]["abilities"]["tricks"]:
        trick["armed"] = False  # начинаем с чистого стола
    # Ответ на нажатие: энергия ушла, заготовка легла. Всё остальное — то же
    after = json.loads(json.dumps(before))
    armed = after["raid"]["abilities"]
    armed["energy"] = 6
    armed["left"] = 2
    armed["tricks"][0]["armed"] = True

    async with async_playwright() as pw:
        browser, page = await open_raid(pw, server, before)

        panel = page.locator("#club-raid .tricks")
        assert "9 / 20" in await panel.inner_text()
        assert await panel.locator(".trick.armed").count() == 0

        await page.route("**/api/raid", lambda route: route.fulfill(
            status=200, content_type="application/json", body=json.dumps(after)
        ))
        await panel.locator(".trick").first.click()

        # Плитка светится зелёным, и энергии стало меньше
        await page.wait_for_selector("#club-raid .trick.armed")
        said = await page.locator("#club-raid .tricks").inner_text()
        assert "6 / 20" in said, f"шкала не обновилась: {said}"
        assert "осталось приёмов: 2" in said
        await browser.close()


async def test_the_raid_turn_goes_in_one_press(server):
    sent = []

    async with async_playwright() as pw:
        browser, page = await open_raid(pw, server, raid_with_wave())

        async def catch(route):
            sent.append(route.request.post_data_json)
            await route.fulfill(
                status=200, content_type="application/json",
                body=json.dumps(raid_with_wave({"acted": True})),
            )

        await page.route("**/api/raid", catch)
        assert await page.locator("#raid-go").is_disabled()

        await page.locator("#club-raid .zone-list").nth(0).get_by_text(
            "Голова"
        ).click()
        await page.locator("#club-raid .zone-list").nth(1).get_by_text(
            "Корпус + Живот"
        ).click()
        assert sent == []  # до «Вперёд!» судья ничего не знает

        await page.locator("#raid-go").click()
        await page.wait_for_selector("#raid-go", state="detached")

        assert sent == [{"action": "turn", "attacks": {"0": "head"}, "block": "chest"}]
        assert "Ждём остальных" in await page.locator("#raid-body").inner_text()
        await browser.close()


async def test_the_fallen_watch_from_the_side(server):
    down = raid_with_wave({"alive": False})
    async with async_playwright() as pw:
        browser, page = await open_raid(pw, server, down)

        assert await page.locator(".zone").count() == 0
        assert "Тебя вынесли" in await page.locator("#raid-body").inner_text()
        await browser.close()


async def test_the_end_of_the_raid_shows_the_result(server):
    over = raid_with_wave({
        "finished": True,
        "summary": [
            "🏆 Босс повержен",
            "",
            "📊 Кто сколько набил",
            "1. 🗡️ Марла — урона 60, приз: 🔪 Нож",
            "2. ⚔️ Растафарайчик — урона 45",
            "",
            "💰 Каждому по 50 💰.",
        ],
    })
    sent = []

    async with async_playwright() as pw:
        browser, page = await open_raid(pw, server, over)

        assert "Рейд окончен" in await page.locator(".fight-round").inner_text()
        card = await page.locator(".fight-finish").inner_text()
        assert "Босс повержен" in card and "приз: 🔪 Нож" in card

        async def catch(route):
            sent.append(route.request.post_data_json)
            await route.fulfill(
                status=200, content_type="application/json", body=json.dumps(EMPTY_RAID)
            )

        await page.route("**/api/raid", catch)
        await page.get_by_role("button", name="Завершить рейд").click()
        await page.wait_for_selector(".fight-finish", state="detached")

        assert sent == [{"action": "done"}]
        await browser.close()


# ---------- аналитик в подвале ----------


BOSS_SCOUT = {
    "title": "Волна 2: стойка Босса Казино. Бьёт кувалдой сверху.",
    "attack": "Вообще он чаще закрывает Живот — 66% и Корпус — 63%.",
    "block": "Вообще он чаще бьёт Корпус — 23% и Голову — 23%.",
    "attack_tip": {"move": "Бей в Ноги",
                   "why": "он закроет его с вероятностью 52%"},
    "block_tip": {"move": "Закрывай Голову+Корпус",
                  "why": "вероятность отбить удар 46%"},
}


async def test_the_analyst_speaks_in_the_cellar_too(server):
    """Подписчик видит в подвале тот же разбор, что и в дуэли."""
    async with async_playwright() as pw:
        browser, page = await open_raid(
            pw, server, raid_with_wave({"scout": BOSS_SCOUT})
        )
        await page.wait_for_selector(".zone-columns")

        # Разбор свёрнут: заголовок виден, строки — по нажатию
        scout = page.locator("#raid-body .scout")
        assert "Босса Казино" in await scout.inner_text()
        await scout.locator("summary").click()

        said = await scout.inner_text()
        assert "Босса Казино" in said
        assert "Живот" in said and "Корпус" in said
        await browser.close()


async def test_the_cellar_tips_stand_over_their_own_buttons(server):
    """Совет по удару — над ударами, совет по блоку — над блоком."""
    async with async_playwright() as pw:
        browser, page = await open_raid(
            pw, server, raid_with_wave({"scout": BOSS_SCOUT})
        )
        await page.wait_for_selector(".zone-columns")

        tips = page.locator("#raid-body .zone-tip")
        assert await tips.count() == 2
        assert "Бей в Ноги" in await tips.nth(0).inner_text()
        assert "Закрывай Голову+Корпус" in await tips.nth(1).inner_text()

        strike = await tips.nth(0).bounding_box()
        guard = await tips.nth(1).bounding_box()
        heads = page.locator("#raid-body .zone-head")
        for tip, head in (
            (strike, await heads.nth(0).bounding_box()),
            (guard, await heads.last.bounding_box()),
        ):
            assert tip["y"] + tip["height"] <= head["y"] + 0.5, "совет не над кнопками"
        assert strike["x"] + strike["width"] <= guard["x"] + 0.5
        await browser.close()


async def test_the_analyst_starts_folded_and_leaves_the_bars_in_view(server):
    """Разбор свёрнут: развёрнутый он выталкивает шкалы здоровья с экрана.

    Совет при этом остаётся на виду — он в клетках над кнопками, а не в
    разборе: подписчику должно хватать одного взгляда, а не чтения.
    """
    async with async_playwright() as pw:
        browser, page = await open_raid(
            pw, server, raid_with_wave({"scout": BOSS_SCOUT})
        )
        await page.wait_for_selector(".zone-columns")

        scout = page.locator("#raid-body .scout")
        assert await scout.get_attribute("open") is None, "разбор развёрнут"
        # Строки разбора спрятаны, заголовок и советы — нет
        assert "чаще закрывает" not in await scout.inner_text()
        tips = page.locator("#raid-body .zone-tip")
        assert "Бей в Ноги" in await tips.nth(0).inner_text()
        assert await tips.nth(1).is_visible()
        await browser.close()


async def test_an_unfolded_analyst_stays_unfolded_through_a_repaint(server):
    """Развернул — читает: экран подвала перерисовывается каждые две секунды.

    Без памяти о нажатии разбор захлопывался бы на глазах, и прочесть его
    до конца было бы нельзя.
    """
    first = raid_with_wave({"scout": BOSS_SCOUT})
    second = raid_with_wave({
        "scout": {**BOSS_SCOUT, "attack": "Теперь он чаще закрывает Голову — 71%."}
    })
    async with async_playwright() as pw:
        browser, page = await open_raid(pw, server, first)
        await page.wait_for_selector(".zone-columns")
        await page.locator("#raid-body .scout summary").click()
        assert "чаще закрывает" in await page.locator("#raid-body .scout").inner_text()

        await page.route("**/api/raid*", lambda route: route.fulfill(
            status=200, content_type="application/json", body=json.dumps(second),
        ))
        await page.wait_for_function(
            "() => {"
            "  const box = document.querySelector('#raid-body .scout');"
            "  return box && box.open && box.innerText.includes('Голову — 71%');"
            "}",
            timeout=8000,
        )
        await browser.close()


async def test_the_tips_take_half_the_width_each(server):
    """Совет по удару слева, по блоку справа, по половине экрана на брата.

    Раньше они стояли столбец в столбец с кнопками: совет по удару
    растягивался на обе руки, и при трёх столбцах вся сетка разъезжалась.
    """
    async with async_playwright() as pw:
        browser, page = await open_raid(
            pw, server, raid_with_wave({"scout": BOSS_SCOUT})
        )
        await page.wait_for_selector(".zone-columns")

        row = await page.locator("#raid-body .tips").bounding_box()
        tips = page.locator("#raid-body .zone-tip")
        assert await tips.count() == 2
        strike = await tips.nth(0).bounding_box()
        guard = await tips.nth(1).bounding_box()
        for box in (strike, guard):
            assert abs(box["width"] / row["width"] - 0.5) < 0.05, box["width"]
        assert strike["x"] < guard["x"]
        # и вся строка — над кнопками хода
        columns = await page.locator("#raid-body .zone-columns").bounding_box()
        assert row["y"] + row["height"] <= columns["y"] + 0.5
        await browser.close()


async def test_the_tips_are_written_no_bigger_than_the_buttons(server):
    """Совет набран той же меркой, что и кнопки удара и блока.

    Мерка живёт на всей форме хода. Пока она стояла на одних столбцах,
    совет — он лежит отдельной строкой над ними — оставался без неё и
    вылезал буквами вдвое больше тех кнопок, о которых говорит.
    """
    async with async_playwright() as pw:
        browser, page = await open_raid(
            pw, server, raid_with_wave({"scout": BOSS_SCOUT})
        )
        await page.wait_for_selector(".zone-columns")

        async def ink(selector):
            return await page.locator(selector).first.evaluate(
                "node => parseFloat(getComputedStyle(node).fontSize)"
            )

        tip = await ink("#raid-body .zone-tip-move")
        zone = await ink("#raid-body .zone")
        assert abs(tip - zone) < 0.5, f"совет {tip}px, кнопка {zone}px"
        await browser.close()


async def test_the_analyst_sits_under_the_buttons_in_the_cellar(server):
    """Разбор — под кнопками хода и свёрнутый: место над ними занято.

    Наверху стоят шкалы здоровья и совет, ради которых на экран и
    смотрят. Разбор длинный, и его читают, когда есть время.
    """
    async with async_playwright() as pw:
        browser, page = await open_raid(
            pw, server, raid_with_wave({"scout": BOSS_SCOUT})
        )
        await page.wait_for_selector(".zone-columns")

        scout = page.locator("#raid-body .scout")
        assert await scout.get_attribute("open") is None
        panel = await scout.bounding_box()
        go = await page.locator("#raid-go").bounding_box()
        assert panel["y"] >= go["y"] + go["height"] - 0.5, "разбор не под кнопкой"
        await browser.close()


async def test_the_cellar_log_reads_from_the_newest_line_down(server):
    """Свежее сверху — и между разменами, и внутри размена."""
    def turn(number, who):
        return {
            "number": number, "round": 1, "turn": number, "finished": False,
            "winner_id": None, "hp_after": {"42": 70, "-1": 180},
            "lines": [who + ": удар", who + ": ответ босса"],
            "strikes": [],
        }

    raid = raid_with_wave({"log": [turn(1, "первый"), turn(2, "второй")]})
    async with async_playwright() as pw:
        browser, page = await open_raid(pw, server, raid)
        await page.wait_for_selector(".fight-log")

        said = await page.locator(".fight-log .log-line").all_text_contents()
        assert said == [
            "второй: ответ босса", "второй: удар",
            "первый: ответ босса", "первый: удар",
        ]
        await browser.close()


async def test_without_a_subscription_the_cellar_says_nothing(server):
    """Аналитик — умение подписки: без неё панели в подвале нет."""
    async with async_playwright() as pw:
        browser, page = await open_raid(pw, server, raid_with_wave({"scout": None}))
        await page.wait_for_selector(".zone-columns")

        assert await page.locator("#raid-body .scout").count() == 0
        assert await page.locator("#raid-body .zone-tip").count() == 0
        await browser.close()


async def test_a_new_stance_repaints_the_advice(server):
    """Стойка сменилась — совет обязан смениться на экране.

    Тот самый случай, на котором уже обжигались: подпись экрана рейда не
    видела заготовок, и нажатый приём не доезжал до глаз. Здесь то же
    место: кроме слов аналитика, от смены стойки не меняется ничего, и
    без них в подписи подписчик до конца волны читал бы прошлый совет.
    """
    first = raid_with_wave({"scout": BOSS_SCOUT})
    second = raid_with_wave({
        "scout": {
            **BOSS_SCOUT,
            "attack_tip": {"move": "Бей в Голову", "why": "он закроет его с 48%"},
        }
    })
    answers = [first, second]
    async with async_playwright() as pw:
        browser, page = await open_raid(pw, server, first)
        await page.wait_for_selector(".zone-columns")
        assert "Бей в Ноги" in await page.locator("#raid-body .zone-tip").first.inner_text()

        await page.route("**/api/raid*", lambda route: route.fulfill(
            status=200, content_type="application/json",
            body=json.dumps(answers.pop() if len(answers) > 1 else second),
        ))
        await page.wait_for_function(
            "document.querySelector('#raid-body .zone-tip')"
            ".textContent.includes('Бей в Голову')",
            timeout=8000,
        )
        await browser.close()


async def test_the_raid_log_speaks_the_words_of_the_judge(server):
    async with async_playwright() as pw:
        browser, page = await open_raid(pw, server, raid_with_wave())

        log = await page.locator("#club-raid .fight-log").inner_text()
        assert "Ход рейда" in log
        assert "Босс Подвала оседает" in log
        marks = page.locator("#club-raid .fight-log .dmg")
        assert await marks.all_inner_texts() == ["−45"]
        await browser.close()


# ---------- статистика боёв ----------


HISTORY = {
    "user_id": 42,
    "name": "Растафарайчик",
    "total": 4,
    "counts": {"win": 2, "loss": 2, "draw": 0},
    "before": 7,
    "days": [
        {
            "date": "2026-09-03",
            "fights": [
                {
                    "id": 9, "rival_id": 43, "rival": "Марла", "result": "win",
                    "emoji": "🏆", "result_title": "Победа", "rounds": 4,
                    "caption": "Победа — бой против Марла",
                    "mode": {"code": "fist", "title": "кулачный бой", "emoji": "🥊"},
                    "in_app": True, "created_at": "2026-09-03 20:30:00",
                    "date": "2026-09-03",
                },
                {
                    "id": 8, "rival_id": 44, "rival": "Тайлер", "result": "loss",
                    "emoji": "❌", "result_title": "Поражение", "rounds": 9,
                    "caption": "Поражение — бой против Тайлер",
                    "mode": {"code": "armed", "title": "бой с оружием", "emoji": "⚔️"},
                    "in_app": False, "created_at": "2026-09-03 19:00:00",
                    "date": "2026-09-03",
                },
            ],
        },
        {
            "date": "2026-09-02",
            "fights": [
                {
                    "kind": "raid", "id": 3, "boss": "Босс Подвала",
                    "boss_emoji": "🩸", "emoji": "❌", "result": "loss",
                    "result_title": "Поражение",
                    "caption": "Поражение (с Марла) — рейд против Босса Подвала",
                    "verdict": "Отряд не вышел из подвала", "allies": "Марла",
                    "boss_level": 9, "waves": 5, "damage": 120, "alive": False,
                    "prize": None, "created_at": "2026-09-02 21:00:00",
                    "date": "2026-09-02",
                }
            ],
        },
        {
            "date": "2026-09-01",
            "fights": [
                {
                    "id": 7, "rival_id": 43, "rival": "Марла", "result": "win",
                    "emoji": "🏆", "result_title": "Победа", "rounds": 6,
                    "caption": "Победа — бой против Марла",
                    "mode": {"code": "fist", "title": "кулачный бой", "emoji": "🥊"},
                    "in_app": False, "created_at": "2026-09-01 12:00:00",
                    "date": "2026-09-01",
                }
            ],
        },
    ],
}

FIGHT_LOG = {
    "fight": HISTORY["days"][0]["fights"][0],
    "names": {"42": "Растафарайчик", "43": "Марла"},
    "sides": [
        {"user_id": 42, "name": "Растафарайчик", "you": True},
        {"user_id": 43, "name": "Марла", "you": False},
    ],
    "has_log": True,
    "turns": [
        {
            "number": 1, "round": 1, "turn": 1, "finished": False,
            "winner_id": None, "hp_after": {"42": 70, "43": 60},
            "lines": [
                "👊 Растафарайчик вламывает кулаком по поясу, "
                "Марла теряет равновесие, −12 [60/95]",
                "🛡 Удар ножом по ногам от Марла вязнет в блоке Растафарайчик",
            ],
            "strikes": [
                {
                    "attacker_id": 42, "defender_id": 43, "zone": "belt",
                    "zone_title": "Пояс", "zone_where": "по поясу",
                    "outcome": "hit", "emoji": "👊", "title": "попал",
                    "weapon": "кулаком", "damage": 12, "counter": 0, "armor": 0,
                    "hp_after": 60, "missed_turn": False,
                },
                {
                    "attacker_id": 43, "defender_id": 42, "zone": "legs",
                    "zone_title": "Ноги", "zone_where": "по ногам",
                    "outcome": "block", "emoji": "🛡", "title": "в блок",
                    "weapon": "ножом", "damage": 0, "counter": 0, "armor": 0,
                    "hp_after": 70, "missed_turn": False,
                },
            ],
        }
    ],
}


async def open_stats(pw, server, history=None, fight_log=None):
    browser, page = await open_page(
        pw, server, build_card(make_player(), TOKEN, viewer_id=42),
        history=history, fight_log=fight_log,
    )
    await page.wait_for_selector("#hero:not(.hidden)")
    await page.locator("#tab-club").click()
    await page.get_by_role("button", name=DESK_TABS["stats"], exact=True).click()
    await page.wait_for_selector("#club-stats:not(.hidden)")
    # История приходит запросом: ждём, пока «Открываем...» сменится ответом
    await page.wait_for_function(
        "!document.getElementById('stats-note').textContent.includes('Открываем')"
    )
    return browser, page


async def test_the_statistics_section_lists_fights_by_day(server):
    """Бои разложены по дням, свежий день сверху, дата — по-человечески."""
    async with async_playwright() as pw:
        browser, page = await open_stats(pw, server, HISTORY)

        note = await page.locator("#stats-note").inner_text()
        assert "4 боя" in note and "2 побед" in note

        days = await page.locator("#club-stats .shelf-head").all_inner_texts()
        assert days == ["3 сентября", "2 сентября", "1 сентября"]

        rows = await page.locator(".fight-row").all_inner_texts()
        # «Победа — Марла» читалось так, будто победила Марла
        assert "Победа — бой против Марла" in rows[0]
        assert "кулачный бой, раундов 4" in rows[0]
        assert "Поражение — бой против Тайлер" in rows[1]
        await browser.close()


async def test_the_summary_counts_the_shares_itself(server):
    """Под победами и поражениями — их доли, посчитанные из тех же чисел.

    Полоса долей отсюда ушла: цветной столбик показывал то же самое,
    но прочитать по нему «сколько процентов» было нельзя — только
    «чего больше», а это и так видно по двум числам над ним.
    """
    async with async_playwright() as pw:
        browser, page = await open_stats(pw, server, HISTORY)
        await page.wait_for_selector("#stats-sum:not(.hidden)")

        assert await page.locator(".tiles-bar").count() == 0, "полоса вернулась"

        tiles = await page.evaluate(
            "() => [...document.querySelectorAll('#stats-sum .tile')].map(o => ["
            "  o.querySelector('.tile-label').textContent,"
            "  o.querySelector('.tile-value').textContent])"
        )
        labels = [one[0] for one in tiles]
        said = dict(tiles)
        assert "% побед" in said and "% поражений" in said, tiles

        # Доли не выдуманы: проверяем арифметикой по соседним плиткам.
        # Первая плитка — счёт боёв, от неё и считают
        people = int(tiles[0][1])
        wins = int(said["побед"])
        losses = int(said["поражений"])
        assert said["% побед"] == str(round(wins / people * 100)) + "%"
        assert said["% поражений"] == str(round(losses / people * 100)) + "%"

        # И стоят они ровно под своими числами: в ряду три плитки
        places = {}
        for label in ("побед", "% побед", "поражений", "% поражений"):
            box = await page.locator("#stats-sum .tile").nth(
                labels.index(label)
            ).bounding_box()
            places[label] = (round(box["x"]), round(box["y"]))
        assert places["побед"][0] == places["% побед"][0], places
        assert places["поражений"][0] == places["% поражений"][0], places
        assert places["% побед"][1] > places["побед"][1], places

        # И на самом узком экране подписи целы: «% поражений» — самая
        # длинная из них, и три столбца на 320 точках ей как раз впору
        await page.set_viewport_size({"width": 320, "height": 780})
        cut = await page.evaluate(
            "() => [...document.querySelectorAll('#stats-sum .tile-label')]"
            ".map(o => [o.textContent, o.scrollWidth, o.clientWidth])"
        )
        for name, want, got in cut:
            assert want <= got + 1, f"«{name}» обрезано: {want} > {got}"
        await browser.close()


async def test_the_open_fight_goes_back_by_an_arrow_in_its_title(server):
    """Назад из разбора — стрелкой в строке заголовка, не плашкой над ним.

    Кнопка во всю ширину занимала первый экран и кричала громче того,
    ради чего в бой и заходят. Стрелка без подписи, поэтому имя ей
    задано словами: диктору «стрелка влево» не говорит ничего.
    """
    async with async_playwright() as pw:
        browser, page = await open_stats(pw, server, HISTORY, FIGHT_LOG)
        await page.locator(".fight-row").first.click()
        await page.wait_for_selector(".log-line")

        back = page.locator(".fight-back")
        assert await back.get_attribute("aria-label") == "К списку боёв"

        # Компактная, но не мелкая, и в одной строке с заголовком
        arrow = await back.bounding_box()
        said = await page.locator(".fight-head-text").bounding_box()
        assert arrow["width"] <= 48, "стрелка шириной " + str(arrow["width"])
        assert arrow["width"] >= 32, "в неё не попасть: " + str(arrow["width"])
        middle = abs(
            (arrow["y"] + arrow["height"] / 2) - (said["y"] + said["height"] / 2)
        )
        assert middle <= 4, (arrow, said)
        assert arrow["x"] < said["x"], "стрелка не перед заголовком"
        await browser.close()


async def test_a_fight_opens_into_the_words_of_the_judge(server):
    """Тап по бою проваливает в разбор — теми же словами, что были в ветке."""
    async with async_playwright() as pw:
        browser, page = await open_stats(pw, server, HISTORY, FIGHT_LOG)

        await page.locator(".fight-row").first.click()
        await page.wait_for_selector(".log-line")

        log = await page.locator("#stats-body").inner_text()
        assert "Растафарайчик вламывает кулаком по поясу" in log
        assert "вязнет в блоке" in log
        assert "Раунд 1" not in log

        # и обратно к списку — стрелкой в строке заголовка. Широкой
        # кнопки над разбором больше нет, но имя у стрелки есть
        await page.get_by_role("button", name="К списку боёв").click()
        await page.wait_for_selector(".fight-row")
        assert await page.locator(".fight-row").count() == 4
        await browser.close()


# ---------- групповой бой в карточке ----------


def battle_with_round(over=None) -> dict:
    """Ответ клуба: идёт раунд, один боец уже отработал."""
    battle = {
        "id": 1, "kind": "team", "kind_title": "Командный бой", "emoji": "🤝",
        "mode": {"code": "armed", "title": "бой с оружием", "emoji": "⚔️"},
        "round": 2, "in_app": True, "finished": False, "summary": [],
        "hands": [{"hand": 0, "icon": "👊", "title": "Кулаки"}],
        "blocks": [
            {"zone": "head", "title": "Голова + Корпус"},
            {"zone": "chest", "title": "Корпус + Живот"},
        ],
        "party": [
            {
                "user_id": 42, "name": "Растафарайчик", "level": 5, "emoji": "⚔️",
                "hp": 70, "max_hp": 100, "percent": 70, "damage_dealt": 45,
                "alive": True, "team": 0, "team_title": "Красные",
                "rival_id": 43, "rival": "Марла", "ready": False, "you": True,
            },
            {
                "user_id": 43, "name": "Марла", "level": 4, "emoji": "🗡️",
                "hp": 20, "max_hp": 95, "percent": 21, "damage_dealt": 60,
                "alive": True, "team": 1, "team_title": "Синие",
                "rival_id": 42, "rival": "Растафарайчик", "ready": True,
                "you": False,
            },
        ],
        "yours": True, "alive": True, "fighting": True, "acted": False,
        "chosen": {"attacks": {}, "block": None},
        "log": [
            {
                "number": 1, "round": 1, "turn": 1, "finished": False,
                "winner_id": None, "hp_after": {"42": 70, "43": 20},
                "lines": [
                    "👊 Растафарайчик вламывает кулаком в живот, "
                    "Марла оседает, −45 [20/95]",
                ],
                "strikes": [
                    {
                        "attacker_id": 42, "defender_id": 43, "zone": "belly",
                        "zone_title": "Живот", "zone_where": "в живот",
                        "outcome": "hit", "emoji": "👊", "title": "попал",
                        "weapon": "кулаком", "damage": 45, "counter": 0,
                        "armor": 0, "hp_after": 20, "missed_turn": False,
                    }
                ],
            }
        ],
    }
    battle.update(over or {})
    return {**EMPTY_BATTLE, "battle": battle}


async def open_squad(pw, server, battle=None):
    """Открыть вкладку клуба на разделе отряда."""
    browser, page = await open_page(
        pw, server, build_card(make_player(), TOKEN, viewer_id=42), battle=battle
    )
    await page.wait_for_selector("#hero:not(.hidden)")
    # Отряд собирают в здании клуба, а не под кнопкой внизу: кнопка
    # ведёт в справочную, где рейтинг и статистика
    await page.evaluate("openClub()")
    await page.get_by_role("button", name="Групповые бои", exact=True).click()
    await page.wait_for_selector("#club-battle:not(.hidden)", state="attached")
    # Раздел открывается сразу, а содержимое приезжает ответом сервера.
    # Без этого ожидания проверка читала пустой `#battle-body` — не
    # всегда, а когда машина под полным прогоном отвечала медленнее
    await page.wait_for_function("battleData !== null")
    return browser, page


def a_lineup(**over) -> dict:
    """Ответ клуба: идёт сбор состава, и в нём свой боец отряда."""
    lobby = {
        "id": 7, "kind": "team", "kind_title": "Командный бой", "emoji": "🤝",
        "mode": {"code": "armed", "title": "бой с оружием", "emoji": "⚔️"},
        "size": 2, "capacity": 4, "total": 2,
        "min_level": 3, "max_level": 7,
        "wait": 300, "wait_text": "5 мин", "seconds_left": 125,
        "mine": True, "joined": True, "in_app": True,
        "teams": [
            {
                "team": 0, "title": "🔴 Красные", "free": 0,
                "members": [
                    {
                        "user_id": 42, "name": "Тайлер", "level": 5,
                        "emoji": "⚔️", "fclass": "Воин",
                        "squad": [
                            {"user_id": -101, "name": "Громила", "level": 4,
                             "emoji": "🛡", "fclass": "Танк", "owner_id": 42},
                        ],
                    }
                ],
            },
            {
                "team": 1, "title": "🔵 Синие", "free": 1,
                "members": [
                    {"user_id": 43, "name": "Марла", "level": 4,
                     "emoji": "🗡", "fclass": "Ассасин", "squad": []},
                ],
            },
        ],
    }
    lobby.update(over)
    # Свой сбор приезжает полем `lobby`, чужие — списком `lobbies`:
    # кнопки «В команду» стоят только под чужим, в своём их нет
    if lobby["mine"] or lobby["joined"]:
        return {**EMPTY_BATTLE, "lobby": lobby}
    return {**EMPTY_BATTLE, "lobbies": [lobby]}


async def test_the_lineup_counts_down_to_the_gong(server):
    """Часы до гонга тикают сами и тянут за собой полосу.

    Ждать вслепую нечестно: срок назначает созвавший, и по часам
    решают, успеешь ли. Считает их сама страница — от того мига, когда
    сбор впервые увидели, — поэтому секунда на экране это секунда, а не
    «раз в два опроса».
    """
    async with async_playwright() as pw:
        browser, page = await open_squad(pw, server, a_lineup())

        clock = page.locator("#battle-body .lobby-clock")
        said = await clock.inner_text()
        assert "До начала" in said and "2:0" in said, said
        # Полоса под часами показывает тот же остаток
        width = await page.locator("#battle-body .lobby-fill").evaluate(
            "one => one.style.width"
        )
        assert width.endswith("%") and 35 < float(width[:-1]) < 50, width

        # Секунда прошла — на экране это видно без нового ответа сервера
        await page.wait_for_function(
            "() => document.querySelector('#battle-body .lobby-clock')"
            ".textContent !== " + json.dumps(said)
        )
        await browser.close()


async def test_the_lineup_stands_in_two_coloured_columns(server):
    """Стороны — два столбца, и в каждом свои строки и своя кнопка.

    Сплошной строкой стороны читались одна за другой, и выбирать
    приходилось по надписи кнопки. Боец отряда стоит строкой под
    хозяином: в бою он дерётся наравне с человеком и место на стороне
    занимает своё.
    """
    async with async_playwright() as pw:
        browser, page = await open_squad(
            pw, server, a_lineup(mine=False, joined=False)
        )

        sides = page.locator("#battle-body .lineup-side")
        assert await sides.count() == 2
        assert await page.locator(".lineup-side.red").count() == 1
        assert await page.locator(".lineup-side.blue").count() == 1

        red = page.locator(".lineup-side.red")
        rows = await red.locator(".lineup-row .lineup-name").all_inner_texts()
        assert rows == ["⚔️ Тайлер [5]", "🛡 Громила [4]"], rows
        # Карточка открывается у каждого — и у человека, и у бойца
        assert await red.locator(".lineup-row .fighter-info").count() == 2
        assert "Красные · 2/2" in await red.locator(".lineup-head").inner_text()

        # Кнопка под списком, и на полной стороне она погашена
        assert await red.get_by_role("button", name="В команду").is_disabled()
        blue = page.locator(".lineup-side.blue")
        assert await blue.get_by_role("button", name="В команду").is_enabled()
        await browser.close()


async def test_the_fight_buttons_wear_the_club_colours(server):
    """Кнопки боевого пути — в одном виде, включая выход на ринг.

    Голубой с фиолетовым — цвет самого дела: по нему кнопка читается до
    надписи. Прежде половина пути была ровной заливкой акцентом, и
    «В команду» выглядела служебной кнопкой.
    """
    async with async_playwright() as pw:
        browser, page = await open_squad(
            pw, server, a_lineup(mine=False, joined=False)
        )

        join = page.locator(".lineup-side.blue .btn").first
        assert "neon" in (await join.get_attribute("class"))

        # И на идущем бою: «Вперёд!» того же вида
        await page.evaluate("(data) => renderBattle(data)", battle_with_round())
        go = page.get_by_role("button", name="Вперёд!")
        assert "neon" in (await go.get_attribute("class"))
        await browser.close()


async def test_the_group_log_reads_from_the_top_down(server):
    """Лента группового боя идёт сверху вниз, как в дуэли.

    Прежде размены шли от нового к старому, а строки внутри размена — в
    прямом порядке, и лента читалась то вниз, то вверх.
    """
    def turn(number, who):
        return {
            "number": number, "round": number, "turn": number, "finished": False,
            "winner_id": None, "hp_after": {"42": 70, "43": 20},
            "lines": [who + ": удар", who + ": ответ"],
            "strikes": [],
        }

    battle = battle_with_round({"log": [turn(1, "первый"), turn(2, "второй")]})
    async with async_playwright() as pw:
        browser, page = await open_squad(pw, server, battle)
        await page.wait_for_selector("#battle-body .fight-log")

        said = await page.locator(
            "#battle-body .fight-log .log-line"
        ).all_text_contents()

        assert said == [
            "первый: удар", "первый: ответ",
            "второй: удар", "второй: ответ",
        ], said
        await browser.close()


async def test_the_squad_section_offers_both_kinds_of_group_fight(server):
    """Оба боя стоят первой строкой формы: выбрать можно любой.

    Сама форма до нажатия свёрнута: собирают свой бой реже, чем влезают
    в чужой, и пять вопросов не должны занимать экран, пока их никто не
    задавал.
    """
    async with async_playwright() as pw:
        browser, page = await open_squad(pw, server)

        assert "Собери состав" in await page.locator("#battle-note").inner_text()
        # Сперва одна кнопка, и формы на экране нет вовсе
        assert await page.locator("#battle-body .fight-form").count() == 0
        body = await page.locator("#battle-body").inner_text()
        assert "Королевская битва" not in body
        await page.get_by_role("button", name="Создать бой").click()

        body = await page.locator("#battle-body").inner_text()
        assert "Командный бой" in body and "Королевская битва" in body
        assert "Собрать состав" in body
        await browser.close()


async def test_a_squad_fighter_really_stands_in_the_column(server):
    """Боец отряда виден в столбце, а не только посчитан в местах.

    Строка звалась `npc`, а это имя в аппе уже занято нарисованным
    барменом — и тот `position: absolute`. Строка подхватывала его
    правила и уезжала из столбца совсем: сторона показывала «2/3» при
    одном имени в списке, и бойца будто не было.
    """
    async with async_playwright() as pw:
        browser, page = await open_squad(pw, server, a_lineup())

        # Ищем по имени, а не по классу: класс и был тем, что сломалось,
        # и проверка на него одна прошла бы мимо следующего такого же
        # совпадения имён
        row = page.locator("#battle-body .lineup-row", has_text="Громила")
        assert await row.count() == 1
        assert await row.is_visible(), "строка на экране, а не уехала из него"

        # Стоит она внутри своего столбца, а не поверх карточки
        col = await page.locator("#battle-body .lineup-side").first.bounding_box()
        box = await row.bounding_box()
        assert col["x"] <= box["x"] and box["x"] < col["x"] + col["width"]
        assert col["y"] <= box["y"] and box["y"] < col["y"] + col["height"]
        # И занимает своё место в потоке: `absolute` его из него вынимал
        assert await row.evaluate("(o) => getComputedStyle(o).position") == "static"
        await browser.close()


async def test_the_owner_benches_and_takes_back_his_own_fighter(server):
    """Свой столбец хозяин переигрывает, пока гонга нет.

    Снимок состава делался раз и навсегда, на записи, и передумать было
    нельзя — только выйти целиком и записаться заново, потеряв место.
    Место бойца — его место, и освобождает он его у себя же. Чужого
    бойца не трогает никто.
    """
    body = a_lineup()
    body["lobby"]["bench"] = [
        {"user_id": -102, "name": "Клещ", "level": 3, "emoji": "🗡",
         "fclass": "Ассасин", "owner_id": 42},
    ]
    sent = []

    async with async_playwright() as pw:
        browser, page = await open_squad(pw, server, body)

        async def battle(route):
            if route.request.method == "POST":
                sent.append(json.loads(route.request.post_data))
            await route.fulfill(
                status=200, content_type="application/json", body=json.dumps(body)
            )

        await page.route("**/api/battle", battle)
        await page.evaluate("stopWatchingBattle()")

        # Взятый — с крестиком, оставленный дома — с плюсом и тише
        taken = page.locator("#battle-body .lineup-row.hired:not(.benched)")
        benched = page.locator("#battle-body .lineup-row.hired.benched")
        assert "Громила" in await taken.inner_text()
        assert "Клещ" in await benched.inner_text()
        # Плюс погашен: сторона в фикстуре занята целиком
        assert await benched.locator(".lineup-hand").is_disabled()

        await taken.locator(".lineup-hand").click()
        await page.wait_for_timeout(200)
        assert sent == [{"action": "bench", "npc": -101}], sent

        # У чужого бойца кнопки нет вовсе: распоряжаются только своим
        theirs = page.locator("#battle-body .lineup-side").nth(1)
        assert await theirs.locator(".lineup-hand").count() == 0
        await browser.close()


async def test_what_already_waits_stands_above_the_create_button(server):
    """Чужие сборы — над кнопкой «Создать бой», а не под формой.

    Влезть в готовый состав быстрее, чем собрать свой, и то, что уже
    ждёт гонга, не должно лежать под формой на пять вопросов.
    """
    theirs = a_lineup(mine=False, joined=False)
    async with async_playwright() as pw:
        browser, page = await open_squad(pw, server, theirs)

        lobby = await page.locator("#battle-body .fight-card").bounding_box()
        create = await page.get_by_role(
            "button", name="Создать бой"
        ).bounding_box()
        assert lobby["y"] + lobby["height"] <= create["y"] + 1
        await browser.close()


async def test_the_group_round_shows_the_board_and_the_pair(server):
    """Та же доска, что и в рейде: ты и твоя пара крупно, прочие стопкой.

    Строки «против такого-то» на карточке больше нет и не нужно: с кем
    тебя свёл этот ход, стоит напротив — лицом к лицу и в синей рамке.
    """
    async with async_playwright() as pw:
        browser, page = await open_squad(pw, server, battle_with_round())

        head = await page.locator(".fight-round").inner_text()
        assert "Командный бой — раунд 2" in head

        you = await page.locator("#club-battle .raid-you").inner_text()
        assert "Растафарайчик" in you and "Красные" in you and "— ты" in you
        rival = page.locator("#club-battle .boss-card")
        assert "Марла" in await rival.inner_text()
        assert "Синие" in await rival.inner_text()
        assert "mine" in (await rival.get_attribute("class")), "пара не обведена"

        # В этом бою по одному с каждой стороны — стопки пустые
        assert await page.locator("#club-battle .stack-card").count() == 0
        # столбцов два: одна рука и блок
        assert await page.locator("#club-battle .zone-list").count() == 2
        await browser.close()


async def test_the_group_board_stacks_everyone_else(server):
    """Остальные бойцы ложатся стопками: свои слева, чужие справа."""
    battle = battle_with_round()
    party = battle["battle"]["party"]
    battle["battle"]["party"] = party + [
        {
            "user_id": 44, "name": "Тайлер", "level": 6, "emoji": "🛡️",
            "hp": 50, "max_hp": 110, "percent": 45, "damage_dealt": 20,
            "alive": True, "team": 0, "team_title": "Красные",
            "rival_id": None, "rival": None, "ready": True, "you": False,
        },
        {
            "user_id": 45, "name": "Зевака", "level": 3, "emoji": "🤸",
            "hp": 0, "max_hp": 80, "percent": 0, "damage_dealt": 5,
            "alive": False, "team": 1, "team_title": "Синие",
            "rival_id": None, "rival": None, "ready": True, "you": False,
        },
    ]
    async with async_playwright() as pw:
        browser, page = await open_squad(pw, server, battle)

        ours = await page.locator("#club-battle .raid-mates .stack-card").all_inner_texts()
        theirs = await page.locator("#club-battle .raid-foes .stack-card").all_inner_texts()
        assert len(ours) == 1 and "Тайлер" in ours[0]
        assert len(theirs) == 1 and "Зевака" in theirs[0] and "💀" in theirs[0]
        await browser.close()


async def test_the_board_cards_hide_what_lies_under_them(server):
    """Карточки колоды непрозрачны: низ нижней карты не просвечивает.

    Карты лежат внахлёст, и `--slot` у них полупрозрачный — на обычном
    экране он ложится на фон страницы, а в колоде под ним оказывалась
    соседняя карта. Выбывший блёкнет содержимым, а не картой: погаси
    карту целиком, и сквозь неё снова видно нижнюю.
    """
    battle = battle_with_round()
    party = battle["battle"]["party"]
    battle["battle"]["party"] = party + [
        {
            "user_id": 44, "name": "Тайлер", "level": 6, "emoji": "🛡️",
            "hp": 50, "max_hp": 110, "percent": 45, "damage_dealt": 20,
            "alive": True, "team": 0, "team_title": "Красные",
            "rival_id": None, "rival": None, "ready": True, "you": False,
        },
        {
            "user_id": 45, "name": "Зевака", "level": 3, "emoji": "🤸",
            "hp": 0, "max_hp": 80, "percent": 0, "damage_dealt": 5,
            "alive": False, "team": 0, "team_title": "Красные",
            "rival_id": None, "rival": None, "ready": True, "you": False,
        },
    ]
    async with async_playwright() as pw:
        browser, page = await open_squad(pw, server, battle)

        # Ни одна карта доски не прозрачна: ни фоном, ни целиком
        opaque = await page.evaluate(
            """() => [...document.querySelectorAll(
                '#club-battle .raid-you, #club-battle .boss-card,'
                + ' #club-battle .stack-card')].map((one) => {
                const style = getComputedStyle(one);
                return [one.className, style.backgroundColor, style.opacity];
            })"""
        )
        assert opaque, "доска пуста — проверять нечего"
        for name, colour, alpha in opaque:
            assert "rgba" not in colour, f"{name}: фон просвечивает ({colour})"
            assert alpha == "1", f"{name}: карта погашена целиком"

        # Выбывший всё равно блёклый — но блёкнет его содержимое
        fallen = page.locator("#club-battle .stack-card.down").first
        inside = await fallen.locator(".stack-head").evaluate(
            "(one) => getComputedStyle(one).opacity"
        )
        assert inside == "0.55"
        await browser.close()


async def test_the_group_board_keeps_the_place_of_a_missing_rival(server):
    """Пары в этом ходу не досталось — место соперника всё равно занято."""
    battle = battle_with_round()
    battle["battle"]["party"][0] = {
        **battle["battle"]["party"][0], "rival_id": None, "rival": None
    }
    async with async_playwright() as pw:
        browser, page = await open_squad(pw, server, battle)

        empty = page.locator("#club-battle .boss-card.empty")
        assert await empty.count() == 1
        assert "без пары" in await empty.inner_text()
        assert await page.locator("#club-battle .boss-card.mine").count() == 0
        await browser.close()


async def test_the_group_turn_goes_in_one_press(server):
    sent = []

    async with async_playwright() as pw:
        browser, page = await open_squad(pw, server, battle_with_round())

        async def catch(route):
            sent.append(route.request.post_data_json)
            await route.fulfill(
                status=200, content_type="application/json",
                body=json.dumps(battle_with_round({"acted": True})),
            )

        await page.route("**/api/battle", catch)
        assert await page.locator("#battle-go").is_disabled()

        await page.locator("#club-battle .zone-list").nth(0).get_by_text(
            "Голова"
        ).click()
        await page.locator("#club-battle .zone-list").nth(1).get_by_text(
            "Корпус + Живот"
        ).click()
        assert sent == []  # до «Вперёд!» судья ничего не знает

        await page.locator("#battle-go").click()
        await page.wait_for_selector("#battle-go", state="detached")

        assert sent == [{"action": "turn", "attacks": {"0": "head"}, "block": "chest"}]
        assert "Ждём остальных" in await page.locator("#battle-body").inner_text()
        await browser.close()


async def test_without_a_pair_there_are_no_buttons_this_round(server):
    idle = battle_with_round({"fighting": False})
    async with async_playwright() as pw:
        browser, page = await open_squad(pw, server, idle)

        assert await page.locator("#club-battle .zone").count() == 0
        assert "пары не досталось" in await page.locator("#battle-body").inner_text()
        await browser.close()


async def test_the_end_of_the_group_fight_shows_the_result(server):
    over = battle_with_round({
        "finished": True,
        "summary": [
            "🏆 Красные берут бой",
            "",
            "📊 Итоги",
            "⚔️ Растафарайчик: нанесено урона 45, +114 опыта",
        ],
    })
    sent = []

    async with async_playwright() as pw:
        browser, page = await open_squad(pw, server, over)

        assert "Бой окончен" in await page.locator(".fight-round").inner_text()
        card = await page.locator(".fight-finish").inner_text()
        assert "Красные берут бой" in card

        async def catch(route):
            sent.append(route.request.post_data_json)
            await route.fulfill(
                status=200, content_type="application/json",
                body=json.dumps(EMPTY_BATTLE),
            )

        await page.route("**/api/battle", catch)
        await page.get_by_role("button", name="Завершить бой").click()
        await page.wait_for_selector(".fight-finish", state="detached")

        assert sent == [{"action": "done"}]
        await browser.close()


async def test_a_raid_stands_in_the_list_of_fights(server):
    """Рейд читается как бой: исход, с кем ходили и против кого."""
    async with async_playwright() as pw:
        browser, page = await open_stats(pw, server, HISTORY)

        rows = await page.locator(".fight-row").all_inner_texts()
        raid = next(row for row in rows if "рейд" in row)
        assert "❌ Поражение (с Марла) — рейд против Босса Подвала" in raid
        assert "🩸 Босс Подвала, 9 ур. · волн 5 · урона 120" in raid

        # тап открывает итог рейда, а не разбор по ходам: его там нет
        await page.get_by_text("рейд против Босса Подвала").click()
        await page.wait_for_selector(".boss-rows")

        card = await page.locator("#stats-body").inner_text()
        assert "Отряд не вышел из подвала" in card
        assert "Нанесено урона" in card and "120" in card
        assert "Ходили вместе" in card and "Марла" in card
        assert "Разбор по ходам в рейде не ведётся" in card
        await browser.close()


async def test_an_old_fight_says_it_has_no_log(server):
    """Бои до этой версии писались одним итогом — экран честно об этом говорит."""
    old = dict(FIGHT_LOG, has_log=False, turns=[])

    async with async_playwright() as pw:
        browser, page = await open_stats(pw, server, HISTORY, old)

        await page.locator(".fight-row").first.click()
        await page.wait_for_selector("#stats-body .screen-note")

        assert "начал вести разбор" in await page.locator("#stats-body").inner_text()
        assert await page.locator(".log-line").count() == 0
        await browser.close()


async def test_an_empty_history_says_so(server):
    async with async_playwright() as pw:
        browser, page = await open_stats(pw, server)

        assert "ещё не дрался" in await page.locator("#stats-note").inner_text()
        assert await page.locator(".fight-row").count() == 0
        await browser.close()


async def test_raids_are_counted_apart_from_fights_with_people(server):
    """Подвал стоит своей строкой: «4 / 10» походов, а победы — только людские.

    Босса валят отрядом, и он не человек. Пока рейды писались в общий
    счёт, десять заходов раздували победы, а неудачный поход портил
    репутацию бойца — по такому счёту нельзя было понять, кого он бил.
    """
    player = make_player()
    player.wins, player.losses, player.draws = 4, 2, 1
    player.raid_wins, player.raid_fights = 4, 10
    card = build_card(player, TOKEN, viewer_id=player.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        await page.wait_for_selector("#hero:not(.hidden)")
        await page.locator("#tab-hero").click()

        rows = page.locator("#record .hero-line")
        assert await rows.filter(has_text="Победы").first.inner_text() == "Победы\n4"
        assert await rows.filter(has_text="Рейды").first.inner_text() == "Рейды\n4 / 10"
        await browser.close()


@pytest.mark.parametrize(
    "screen,section,where",
    [("ring", "fights", "fight_club"), ("raid", "raid", "casino"),
     ("shop", None, "clothes_shop")],
)
async def test_a_link_from_the_chat_opens_the_screen_it_promised(
    server, screen, section, where
):
    """Объявление в чате ведёт не «в приложение», а на нужный экран.

    Иначе зовущая ссылка высаживает человека на карточке персонажа, и
    искать бой, на который его позвали, он идёт сам. Экран при этом
    открывается тот, что доступен на месте: подвал — из казино.
    """
    player = make_player(where)
    card = build_card(player, TOKEN, viewer_id=player.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, build_shop(player), query=f"?view={screen}"
        )
        # Ждём не «Персонажа»: по такой ссылке карточка как раз уступает
        # место тому экрану, ради которого человек и пришёл
        await page.wait_for_selector("#bar:not(.hidden)")

        if section is None:
            assert await page.locator("#shop:not(.hidden)").count() == 1
        else:
            assert await page.locator("#club:not(.hidden)").count() == 1
            assert await page.locator(f"#club-{section}:not(.hidden)").count() == 1
        await browser.close()


# ---------- карта города ----------


async def open_map(pw, server, city=None, card=None, images=False, hospital=None):
    """Открыть вкладку карты."""
    player = make_player()
    browser, page = await open_page(
        pw, server, card or build_card(player, TOKEN, viewer_id=player.user_id),
        build_shop(player, Service.CLOTHES), city=city, images=images,
        hospital=hospital,
    )
    await page.wait_for_selector("#hero:not(.hidden)")
    await page.locator("#tab-map").click()
    await page.wait_for_selector("#map:not(.hidden)")
    await page.wait_for_selector(".zone-house")
    return browser, page


async def test_four_doors_stand_on_the_quarter_and_their_signs_fit(server):
    """Жилой квартал: четыре дома, четыре двери, и ни одной подписи за рамкой.

    Дома в квартале стоят по углам карты — на прежних картах все двери
    были посередине. Подпись шире двери и висит под её серединой, так
    что у края она подпирает рамку: дому слева снизу её пришлось
    подвинуть внутрь. Проверяем и то, что все четыре целиком на
    картинке, и то, что подвинутая действительно сдвинута.
    """
    async with async_playwright() as pw:
        browser, page = await open_map(pw, server, city_map("residential_apartment"))

        houses = page.locator(".zone-house")
        assert await houses.count() == 4
        titles = await page.locator(".zone-sign").evaluate_all(
            "nodes => nodes.map(node => node.textContent)"
        )
        assert [name.replace("📍 ", "") for name in titles] == [
            "Жилой дом №1", "Жилой дом №2", "Жилой дом №3", "Жилой дом №4",
        ]

        # Каждая подпись целиком внутри картинки: меряем в долях самой
        # карты, а не экрана, — холст растянут по ней
        boxes = await page.locator(".zone-sign").evaluate_all(
            "nodes => nodes.map(node => {"
            "  const box = node.getBBox();"
            "  return [box.x, box.x + box.width];"
            "})"
        )
        for left, right in boxes:
            assert left >= 0 and right <= 941, f"подпись за рамкой: {left}–{right}"

        # Дом слева снизу: подпись стоит правее середины своей двери,
        # иначе она подпирала бы край картинки
        from bot.game.locations import get_location

        third = get_location("residential_apartment_3").bounds
        middle = (third.x + third.w / 2) * 941
        anchor = await page.locator(".zone-sign").nth(2).get_attribute("x")
        assert float(anchor) > middle, "подпись у края не подвинули"
        await browser.close()


async def test_the_map_opens_on_the_district_you_stand_in(server):
    """Карта открывается там, где боец: искать себя по городу не надо."""
    async with async_playwright() as pw:
        browser, page = await open_map(pw, server, city_map("pharmacy"))

        assert await page.locator("#map-pic").get_attribute("src") is not None
        # Ни заголовка, ни панели над картой: экран занимает сама карта
        assert await page.locator("#map .screen-head").count() == 0
        houses = await page.locator(".zone-house .zone-sign").all_text_contents()
        assert "📍 Аптека" in houses
        assert "Магазин одежды" in houses
        await browser.close()


async def test_the_highlight_sits_on_the_door(server):
    """Подсвечена дверь, а касание ловит рамка с запасом вокруг неё.

    Дом занимает полкарты, войти в него можно в одном месте — туда и
    целятся. Но дверь на телефоне с ноготь, поэтому область касания шире
    двери; подсветка при этом остаётся ровно на ней, иначе на рисунке
    загорится кусок стены.
    """
    async with async_playwright() as pw:
        browser, page = await open_map(pw, server)

        club = page.locator(".zone-house").first
        points = await club.locator(".zone-line").get_attribute("points")
        corners = [pair.split(",") for pair in points.split(" ")]

        assert len(corners) == 4, "вход — четырёхугольник"
        # Числом угол не проверяем: разметку дверей правят руками по
        # картам, и такой тест ломался бы на каждой правке, ничего при
        # этом не сторожа. Сторожим другое — что клиент рисует ровно то,
        # что прислал сервер, и в единицах самой карты
        from bot.game.locations import get_location

        door = get_location("fight_club").entrance
        for (x, y), (drawn_x, drawn_y) in zip(door, corners):
            assert abs(float(drawn_x) - x * 941) < 0.01
            assert abs(float(drawn_y) - y * 1672) < 0.01

        door = await club.locator(".zone-line").bounding_box()
        touch = await club.locator(".zone-touch").bounding_box()

        assert touch["width"] > door["width"], "под палец не расширили"
        assert touch["height"] > door["height"]
        # и расширили именно вокруг двери, а не куда попало
        assert touch["x"] < door["x"] and touch["y"] < door["y"]
        assert touch["x"] + touch["width"] > door["x"] + door["width"]
        await browser.close()


@pytest.mark.parametrize(
    "district,where",
    [("main_hub", "fight_club"), ("pawnshop_casino", "pawnshop"),
     ("stadium_bar", "bar")],
)
async def test_the_sign_hangs_under_the_door_and_stays_on_the_map(
    server, district, where
):
    """Подпись висит под дверью — над ней нарисована вывеска самого дома.

    Снизу тесно: у комиссионки и бара двери у самой земли, а нижним краем
    карта уходит под панель вкладок. Поэтому проверяем не только «под
    дверью», но и что подпись видно целиком — панель её не срезала.
    """
    async with async_playwright() as pw:
        # карта открывается там, где боец, — значит, его дом уже на экране
        browser, page = await open_map(pw, server, city_map(where))

        house = page.locator(".zone-house.here")
        door = await house.locator(".zone-line").bounding_box()
        sign = await house.locator(".zone-sign").bounding_box()
        bar = await page.locator("#bar").bounding_box()

        assert sign["y"] > door["y"] + door["height"], "подпись налезла на вывеску"
        assert sign["y"] + sign["height"] <= bar["y"] + 0.5, (
            f"{district}: подпись ушла под панель вкладок"
        )
        await browser.close()


async def test_the_map_canvas_follows_the_picture(server):
    """Холст с домами вписывается тем же правилом, что и картинка.

    Карта показывается целиком, и на экране другого сложения по краям
    появляются поля. Считать зоны от окна значит сдвинуть все дома на
    высоту этих полей — и человек будет попадать мимо.
    """
    async with async_playwright() as pw:
        browser, page = await open_map(pw, server)

        same = await page.evaluate(
            """() => {
                const pic = document.getElementById('map-pic');
                const svg = document.querySelector('.map-svg');
                const one = pic.getBoundingClientRect();
                const two = svg.getBoundingClientRect();
                return {
                    fit: svg.getAttribute('preserveAspectRatio'),
                    view: svg.getAttribute('viewBox'),
                    same: Math.abs(one.width - two.width) < 0.5
                        && Math.abs(one.height - two.height) < 0.5
                        && Math.abs(one.left - two.left) < 0.5
                        && Math.abs(one.top - two.top) < 0.5,
                };
            }"""
        )

        assert same["view"] == "0 0 941 1672"
        # то же правило, что и object-fit: contain у картинки
        assert same["fit"] == "xMidYMid meet"
        assert same["same"], "холст лёг не так, как картинка"
        await browser.close()


async def test_walking_starts_at_once_and_charges_like_a_battery(server):
    """Дорога начинается сразу, а её отсчёт идёт батарейкой в углу.

    Согласия не спрашиваем: дорога занимает секунды, и окно «идём?» на
    каждый шаг превращает город в анкету.
    """
    async with async_playwright() as pw:
        browser, page = await open_map(pw, server)
        asked = []

        async def road(route):
            asked.append(route.request.post_data)
            await route.fulfill(
                status=200, content_type="application/json",
                body=json.dumps({
                    "map": city_map("fight_club", {
                        "going": True, "to": "pharmacy", "to_title": "Аптека",
                        "seconds_left": 20, "seconds": 20,
                        "text": "В пути до аптеки — 20 сек",
                    }),
                    "card": build_card(make_player(), TOKEN, viewer_id=42),
                }),
            )

        await page.route("**/api/travel", road)

        questions = []
        page.on("dialog", lambda dialog: questions.append(dialog.message) or
                asyncio.ensure_future(dialog.dismiss()))
        await page.locator(".zone-house").filter(has_text="Мастерская").click()
        await page.wait_for_selector("#map-road:not(.hidden)")

        assert not questions, "о дороге спросили, хотя не должны были"
        assert json.loads(asked[0]) == {"to": "workshop"}
        # секунды — числом, а пройденное — зелёными клетками батарейки
        assert await page.locator("#road-clock").inner_text() == "00:20"
        cells = page.locator("#road-cells .road-cell")
        assert await cells.count() == 12, "батарейка длиннее дюжины клеток"
        assert await page.locator("#road-cells .road-cell.on").count() == 0

        # прошла треть дороги — заполнена треть батарейки
        await page.evaluate(
            "() => { mapData.road.seconds_left = 13; paintRoad(); }"
        )
        assert await page.locator("#road-clock").inner_text() == "00:13"
        lit = await page.locator("#road-cells .road-cell.on").count()
        assert lit == 4, f"горит {lit} клеток из двенадцати"

        # батарейка стоит в правом нижнем углу, над панелью вкладок
        box = await page.locator("#map-road").bounding_box()
        frame = await page.locator(".map-frame").bounding_box()
        bar = await page.locator("#bar").bounding_box()
        assert box["x"] > frame["x"] + frame["width"] / 2
        assert box["y"] + box["height"] <= bar["y"] + 0.5
        await browser.close()


async def test_a_map_that_never_arrived_still_lets_you_walk(server):
    """Картинка района не доехала — по городу всё равно ходят.

    Двери лежат поверх рамки и считаются от неё, а не от картинки, так
    что нажимаются они и без карты. Показывать при этом битую картинку
    без единого слова нельзя: боец решит, что сломалось приложение.
    """
    async with async_playwright() as pw:
        # `images=False`: до бакета из теста не дотянуться, карта падает
        browser, page = await open_map(pw, server, city_map("pharmacy"))

        await page.wait_for_selector("#map-blank:not(.hidden)")

        said = await page.locator("#map-blank").inner_text()
        assert "Торговый квартал" in said and "не загрузилась" in said
        assert await page.locator("#map-pic.blank").count() == 1
        # А дома на месте и нажимаются
        assert await page.locator(".zone-house").count() == 2
        await browser.close()


async def test_a_map_that_arrived_says_nothing(server):
    """Карта на месте — записки нет, и картинку она не закрывает."""
    async with async_playwright() as pw:
        browser, page = await open_map(
            pw, server, city_map("pharmacy"), images=True
        )
        await page.wait_for_selector(".zone-house")

        assert await page.locator("#map-blank.hidden").count() == 1
        assert await page.locator("#map-pic:not(.blank)").count() == 1
        await browser.close()


async def test_the_arrows_lead_to_the_neighbouring_districts(server):
    """По городу ходят стрелками: вверх, вниз, влево, вправо.

    Города целиком не видно, и без стрелок шестнадцать карт остаются
    шестнадцатью картинками. Стрелка показывает только туда, куда из
    района есть ход.
    """
    async with async_playwright() as pw:
        browser, page = await open_map(pw, server)

        # центр: вверх Северный Вал, вправо Торговый квартал, влево Старый
        # город, а со второй очередью города — ещё и вниз, в управление
        sides = await page.locator(".map-arrow").evaluate_all(
            "nodes => nodes.map(one => one.dataset.side + ':' + one.dataset.to)"
        )
        assert sorted(sides) == sorted([
            "up:northern_wall_premium", "right:clothes_pharmacy",
            "left:pawnshop_casino", "down:vcpd_hospital_district",
        ])

        # шагнули вверх — сменилась картинка и дома под ней
        before = await page.locator("#map-pic").get_attribute("src")
        await page.locator(".map-arrow.up").click()
        await page.wait_for_selector(".map-arrow.down")

        assert await page.locator("#map-pic").get_attribute("src") != before
        houses = await page.locator(".zone-house .zone-sign").all_text_contents()
        assert any("Элитный" in one or "Вал" in one for one in houses), houses
        # обратный ход с Северного Вала — вниз, в центр
        back = await page.locator(".map-arrow.down").get_attribute("data-to")
        assert back == "main_hub"
        await browser.close()


async def test_a_house_that_promises_more_still_opens_its_own_screen(server, db):
    """«Скоро» у дома больше не значит «внутри пусто».

    Раньше такой дом открывал общий экран с одной запиской — других у
    него и не было. Теперь домов без услуги в городе нет вовсе
    (`tests/test_travel.py`), и строка «скоро» значит лишь, что сверх
    нынешнего обещано ещё: общежитие даёт комнату, а койка пока не
    лечит. Дверь на карте обязана вести к услуге, а не к записке.
    """
    from bot.webapp.dorm import build_dorm
    from tests.test_dorm import student

    walker = await student(db)
    body = await build_dorm(db, walker)
    card = build_card(walker, TOKEN, viewer_id=walker.user_id)
    async with async_playwright() as pw:
        browser, page = await open_map(
            pw, server, city_map("dormitory"), card, images=True
        )
        await page.route("**/api/dorm*", lambda route: route.fulfill(
            status=200, content_type="application/json",
            body=json.dumps(body, ensure_ascii=False),
        ))

        await page.locator(".zone-house").filter(has_text="Общежитие").click()
        await page.wait_for_selector("#dorm:not(.hidden)")

        # Экран общежития, а не общая записка «скоро». Записку наполняет
        # ответ сервера, и ждать надо его: экран открывается раньше
        await page.wait_for_function(
            "() => el('dorm-note').textContent.trim().length > 0"
        )
        assert await page.locator("#house:not(.hidden)").count() == 0
        assert "Комната студенту" in await page.locator("#dorm-note").inner_text()
        await browser.close()


# ---------- травмы ----------


def hurt_card(player, hours: int = 10, minutes: int = 15):
    """Карточка бойца с тяжёлой травмой ноги.

    Срок берётся с запасом в полминуты, и это не придирка: остаток
    показывается с округлением вниз, а браузер открывается не в ту же
    секунду, в какую собрана карточка. Ровные «десять часов пятнадцать
    минут» превращались в четырнадцать, как только прогон шёл чуть
    медленнее обычного, — и тест падал через раз на полном наборе.
    """
    from bot.game.injuries import ActiveInjury

    player.injury = ActiveInjury(
        "broken_leg", now_ts() + hours * 3600 + minutes * 60 + 30
    )
    return build_card(player, TOKEN, viewer_id=player.user_id)


async def test_an_injury_stands_in_the_card_like_an_elixir(server):
    """Травма висит в той же строке, что и эликсиры, и называет свой срок."""
    player = make_player()
    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, hurt_card(player), build_shop(player))
        await page.wait_for_selector("#hero:not(.hidden)")

        chip = page.locator("#hero-effects .effect.hurt")
        assert await chip.count() == 1
        said = await chip.inner_text()
        assert "Тяжёлая травма: перелом ноги" in said
        assert "Ещё 10 часов 15 минут" in said
        await browser.close()


async def test_a_broken_stat_is_red_and_may_go_below_zero(server):
    """«Проворство -5 (-20)» — красным: минус в характеристике не опечатка."""
    player = make_player()
    player.agility = 15  # травма уводит проворство в минус
    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, hurt_card(player), build_shop(player))
        await page.wait_for_selector("#hero:not(.hidden)")

        row = page.locator("#stats .hero-line").filter(has_text="Проворство").first
        said = await row.inner_text()
        assert "-5" in said and "(-20)" in said

        painted = await row.locator(".hurt").evaluate(
            "node => getComputedStyle(node).color"
        )
        whole = await page.locator("#stats .hero-line").filter(
            has_text="Выносливость"
        ).first.evaluate("node => getComputedStyle(node).color")
        assert painted != whole, "просевшая характеристика не отличается цветом"
        await browser.close()


async def test_a_whole_fighter_has_no_injury_chip(server):
    player = make_player()
    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, build_card(player, TOKEN, viewer_id=player.user_id),
            build_shop(player),
        )
        await page.wait_for_selector("#hero:not(.hidden)")

        assert await page.locator("#hero-effects .effect.hurt").count() == 0
        assert await page.locator("#stats .hurt").count() == 0
        await browser.close()


async def test_the_hospital_treats_the_injury_for_its_own_price(server):
    """У травмы своя карточка в больнице, своя цена и свой срок."""
    walker = make_player(location="hospital")
    card = hurt_card(walker)
    desk = {
        **hospital_state(hp=300),
        "injury": {
            "code": "broken_leg", "title": "перелом ноги",
            "hurt_title": "тяжёлая травма",
            "text": "Тяжёлая травма: перелом ноги. Ещё 10 часов 15 минут.",
            "price": 300, "affordable": True, "cure_minutes": 20,
            "crippled": True,
        },
    }
    asked = []

    async def cure(route):
        asked.append(route.request.post_data)
        await route.fulfill(
            status=200, content_type="application/json",
            body=json.dumps({
                "card": build_card(walker, TOKEN, viewer_id=42),
                "hospital": hospital_state(hp=300),
                "done": {"title": "перелом ноги", "minutes": 20},
            }),
        )

    async with async_playwright() as pw:
        browser, page = await open_map(
            pw, server, city_map("hospital"), card, hospital=desk
        )
        await page.route("**/api/injury", cure)
        page.on("dialog", lambda dialog: asyncio.ensure_future(dialog.dismiss()))

        await page.locator(".zone-house").filter(has_text="Больница").click()
        await page.wait_for_selector("#hospital:not(.hidden)")
        await page.wait_for_selector(".cure")

        hurt = page.locator(".cure.hurt")
        assert await hurt.count() == 1
        said = await hurt.inner_text()
        assert "перелом ноги" in said and "Ещё 10 часов 15 минут" in said
        assert "20 мин" in said
        button = hurt.locator(".btn")
        assert await button.inner_text() == "Лечить · 300 💰"

        await button.click()
        await page.wait_for_function(
            "() => !document.querySelector('.cure.hurt')", timeout=5000
        )
        assert asked, "лечение не ушло на сервер"
        await browser.close()


async def test_a_whole_fighter_sees_no_injury_in_the_hospital(server):
    walker = make_player(location="hospital")
    card = build_card(walker, TOKEN, viewer_id=walker.user_id)
    async with async_playwright() as pw:
        browser, page = await open_map(
            pw, server, city_map("hospital"), card, hospital=hospital_state(hp=40)
        )
        await page.locator(".zone-house").filter(has_text="Больница").click()
        await page.wait_for_selector("#hospital:not(.hidden)")
        await page.wait_for_selector(".cure")

        assert await page.locator(".cure.hurt").count() == 0
        await browser.close()


# ---------- больница ----------


async def test_the_hospital_opens_from_the_map_with_its_price_list(server):
    """Дверь больницы ведёт на свой экран: полоса здоровья и две цены."""
    walker = make_player(location="hospital")
    card = build_card(walker, TOKEN, viewer_id=walker.user_id)
    async with async_playwright() as pw:
        browser, page = await open_map(pw, server, city_map("hospital"), card)

        await page.locator(".zone-house").filter(has_text="Больница").click()
        await page.wait_for_selector("#hospital:not(.hidden)")
        # Прайс приходит своей ручкой: экран открывается раньше, чем ответ
        await page.wait_for_selector(".cure")

        cures = page.locator(".cure")
        assert await cures.count() == 2
        first = await cures.nth(0).inner_text()
        assert "Полное выздоровление" in first and "Лечиться · 50 💰" in first
        second = await cures.nth(1).inner_text()
        assert "Перевязка" in second and "Лечиться · 25 💰" in second
        # Сколько дольют именно этому бойцу — числом на карточке
        assert "Дольют 260" in first and "Дольют 100" in second
        # Пока в доме стоишь, на панели горит «Карта»: оттуда и пришли
        assert "active" in (await page.locator("#tab-map").get_attribute("class"))
        await page.locator("#hospital-back").click()
        await page.wait_for_selector("#map:not(.hidden)")
        await browser.close()


async def test_the_hospital_shows_the_price_even_without_the_money(server):
    """Кредитов мало — кнопка серая, но цена на ней стоит.

    «У вас недостаточно кредитов» вместо числа не говорит, сколько
    копить, — то же правило, что и в мастерской.
    """
    walker = make_player(location="hospital")
    card = build_card(walker, TOKEN, viewer_id=walker.user_id)
    async with async_playwright() as pw:
        browser, page = await open_map(
            pw, server, city_map("hospital"), card,
            hospital=hospital_state(credits=30),
        )
        await page.locator(".zone-house").filter(has_text="Больница").click()
        await page.wait_for_selector("#hospital:not(.hidden)")
        # Прайс приходит своей ручкой: экран открывается раньше, чем ответ
        await page.wait_for_selector(".cure")

        buttons = page.locator(".cure .btn")
        assert "Лечиться · 50 💰" in await buttons.nth(0).inner_text()
        assert await buttons.nth(0).is_disabled(), "лечение не по карману"
        assert not await buttons.nth(1).is_disabled(), "на перевязку хватает"
        await browser.close()


async def test_a_whole_fighter_is_told_there_is_nothing_to_treat(server):
    """Целому здесь делать нечего — и обе кнопки серые."""
    walker = make_player(location="hospital")
    card = build_card(walker, TOKEN, viewer_id=walker.user_id)
    async with async_playwright() as pw:
        browser, page = await open_map(
            pw, server, city_map("hospital"), card,
            hospital=hospital_state(hp=300),
        )
        await page.locator(".zone-house").filter(has_text="Больница").click()
        await page.wait_for_selector("#hospital:not(.hidden)")
        # Прайс приходит своей ручкой: экран открывается раньше, чем ответ
        await page.wait_for_selector(".cure")

        assert "лечить нечего" in await page.locator("#hospital-note").inner_text()
        buttons = page.locator(".cure .btn")
        assert await buttons.nth(0).is_disabled()
        assert await buttons.nth(1).is_disabled()
        assert "Доливать нечего" in await page.locator(".cure").first.inner_text()
        await browser.close()


async def test_the_cheaper_cure_is_named_when_it_pours_the_same(server):
    """Царапина: полное выздоровление дольёт столько же, а стоит вдвое.

    Молча брать за то же самое вдвое — способ потерять доверие к лавке.
    """
    walker = make_player(location="hospital")
    card = build_card(walker, TOKEN, viewer_id=walker.user_id)
    async with async_playwright() as pw:
        browser, page = await open_map(
            pw, server, city_map("hospital"), card,
            hospital=hospital_state(hp=260),  # не хватает сорока из трёхсот
        )
        await page.locator(".zone-house").filter(has_text="Больница").click()
        await page.wait_for_selector("#hospital:not(.hidden)")
        # Прайс приходит своей ручкой: экран открывается раньше, чем ответ
        await page.wait_for_selector(".cure")

        first = await page.locator(".cure").nth(0).inner_text()
        assert "Столько же дольют за 25 💰" in first
        second = await page.locator(".cure").nth(1).inner_text()
        assert "Столько же" not in second, "дешёвое не должно ссылаться само на себя"
        await browser.close()


async def test_healing_pays_and_repaints_without_a_second_question(server):
    """Нажал — списали, долили и перерисовали: и карточку, и прайс."""
    walker = make_player(location="hospital")
    card = build_card(walker, TOKEN, viewer_id=walker.user_id)
    asked = []

    async def cure(route):
        asked.append(route.request.post_data)
        await route.fulfill(
            status=200, content_type="application/json",
            body=json.dumps({
                "card": build_card(walker, TOKEN, viewer_id=42),
                "hospital": hospital_state(hp=140, credits=175),
                "done": {"title": "Перевязка", "healed": 100, "price": 25},
            }),
        )

    async with async_playwright() as pw:
        browser, page = await open_map(pw, server, city_map("hospital"), card)
        await page.route("**/api/heal", cure)
        page.on("dialog", lambda dialog: asyncio.ensure_future(dialog.dismiss()))

        await page.locator(".zone-house").filter(has_text="Больница").click()
        await page.wait_for_selector("#hospital:not(.hidden)")
        # Прайс приходит своей ручкой: экран открывается раньше, чем ответ
        await page.wait_for_selector(".cure")
        await page.locator(".cure .btn").nth(1).click()
        await page.wait_for_function(
            "() => document.querySelector('#shop-purse-hospital')"
            ".textContent.includes('175')",
            timeout=5000,
        )

        assert json.loads(asked[0]) == {"cure": "patch"}
        await browser.close()


async def test_the_price_list_keeps_up_with_the_healing_bar(server):
    """Здоровье затягивается само — прайс не должен от него отставать.

    Полоса тикает в самой странице, а «дольют столько-то» приходит с
    сервера. Без обновления боец через минуту читал бы вчерашнее число.
    """
    walker = make_player(location="hospital")
    card = build_card(walker, TOKEN, viewer_id=walker.user_id)
    answers = [hospital_state(hp=40), hospital_state(hp=200)]

    async def desk(route):
        await route.fulfill(
            status=200, content_type="application/json",
            body=json.dumps(answers[0] if len(answers) == 1 else answers.pop(0)),
        )

    async with async_playwright() as pw:
        browser, page = await open_map(pw, server, city_map("hospital"), card)
        await page.route("**/api/hospital*", desk)

        await page.locator(".zone-house").filter(has_text="Больница").click()
        await page.wait_for_selector("#hospital:not(.hidden)")
        # Прайс приходит своей ручкой: экран открывается раньше, чем ответ
        await page.wait_for_selector(".cure")
        assert "Дольют 260" in await page.locator(".cure").first.inner_text()

        # Сердцебиение карточки — тем же ударом обновляется и прайс
        await page.evaluate("() => catchUp()")
        await page.wait_for_function(
            "() => document.querySelector('.cure').innerText.includes('Дольют 100')",
            timeout=5000,
        )
        await browser.close()


# ---------- вид изнутри ----------


async def open_inside(pw, server, where: str, service=Service.CLOTHES):
    """Открыть мини-апп бойцом, который стоит в этом доме."""
    player = make_player(location=where)
    browser, page = await open_page(
        pw, server, build_card(player, TOKEN, viewer_id=player.user_id),
        build_shop(player, service), city=city_map(where), images=True,
    )
    await page.wait_for_selector("#hero:not(.hidden)")
    return browser, page


async def interior_src(page, screen: str) -> str:
    return await page.locator(f"#{screen}-pic").get_attribute("src")


async def test_the_shop_hangs_the_view_of_the_house_you_stand_in(server):
    """Прилавков пять, экран один: картинку вешает локация, а не вёрстка."""
    async with async_playwright() as pw:
        browser, page = await open_inside(pw, server, "pharmacy", Service.POTIONS)
        await open_screen(page, "shop")

        assert await page.locator("#shop-interior:not(.hidden)").count() == 1
        assert (await interior_src(page, "shop")).endswith(
            "locations/interiors/pharmacy_interior.jpeg"
        )
        await browser.close()


async def test_the_view_hangs_above_everything_on_the_screen(server):
    """Картинка закреплена сверху: заголовок и прилавок идут под ней."""
    async with async_playwright() as pw:
        browser, page = await open_inside(pw, server, "weapon_shop", Service.WEAPONS)
        await open_screen(page, "shop")
        await page.wait_for_selector("#shop-interior:not(.hidden)")

        view = await page.locator("#shop-interior").bounding_box()
        head = await page.locator("#shop .screen-head").bounding_box()

        assert view["y"] + view["height"] <= head["y"] + 1
        # И от края до края: поля карточки картинке не мешают
        width = await page.evaluate("document.documentElement.clientWidth")
        assert view["x"] <= 0 and view["width"] >= width
        await browser.close()


async def test_the_casino_and_the_club_share_a_screen_but_not_a_view(server):
    """Один экран на два дома — и у каждого своя картинка."""
    async with async_playwright() as pw:
        browser, page = await open_inside(pw, server, "casino")
        await page.evaluate("openRaidHouse('casino')")

        assert (await interior_src(page, "club")).endswith(
            "locations/interiors/underground_casino_interior.jpeg"
        )

        # Вышли в клуб — и вид сменился вместе с домом
        fighter = make_player(location="fight_club")
        await page.evaluate(
            "card => render(card, true)",
            build_card(fighter, TOKEN, viewer_id=fighter.user_id),
        )
        await page.wait_for_function(
            "document.getElementById('club-pic').src.includes('fight_club')"
        )
        await browser.close()


async def test_on_the_road_there_is_no_view_at_all(server):
    """В пути боец ни в старом доме, ни в новом — показывать нечего."""
    async with async_playwright() as pw:
        browser, page = await open_inside(pw, server, "pharmacy", Service.POTIONS)
        await open_screen(page, "shop")
        await page.wait_for_selector("#shop-interior:not(.hidden)")

        walker = make_player(location="pharmacy")
        walker.set_out("clothes_shop", 20)
        await page.evaluate(
            "card => render(card, true)",
            build_card(walker, TOKEN, viewer_id=walker.user_id),
        )

        await page.wait_for_selector("#shop-interior", state="hidden")
        await browser.close()


async def test_a_view_that_never_arrived_leaves_no_empty_strip(server):
    """Файл не доехал — рамка убирается целиком, а не зияет полосой."""
    async with async_playwright() as pw:
        # `images=False`: бакет из теста недоступен, все картинки падают
        player = make_player(location="workshop")
        browser, page = await open_page(
            pw, server, build_card(player, TOKEN, viewer_id=player.user_id),
            build_shop(player, Service.CLOTHES), city=city_map("workshop"),
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "workshop")

        await page.wait_for_selector("#workshop-interior", state="hidden")
        await browser.close()


async def test_the_card_says_where_the_fighter_stands(server):
    """Строка под куклой: город и дом. В пути — дорога вместо дома."""
    player = make_player()
    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, build_card(player, TOKEN, viewer_id=player.user_id),
            build_shop(player, Service.CLOTHES),
        )
        await page.wait_for_selector("#hero:not(.hidden)")

        assert await page.locator("#hero-city").inner_text() == (
            "Vegas City · 📍 Бойцовский клуб VEGAS"
        )

        walker = make_player()
        # Дорога длинная нарочно: проверяется «боец в пути», а не сколько
        # ему идти, и короткий путь зависел бы от скорости машины
        walker.set_out("pharmacy", 600)
        moving = build_card(walker, TOKEN, viewer_id=walker.user_id)
        # Подменяем и ответ сервера, а не только рисуем карточку руками.
        # Карточка перечитывается сама — по сердцебиению и после боя, — и
        # без подмены очередное обновление возвращало бы прежний дом
        # поверх дороги. Этот тест из-за такой гонки мигал через раз
        await page.route(
            "**/api/card*",
            lambda route: route.fulfill(
                status=200, content_type="application/json",
                body=json.dumps(moving),
            ),
        )
        await page.evaluate("card => render(card)", moving)
        await page.wait_for_selector("#hero-city.on-road")

        line = await page.locator("#hero-city").inner_text()
        assert "В пути до дома «Аптека»" in line
        await browser.close()


async def test_the_info_card_says_where_the_fighter_is_walking(server):
    """Соперник в пути — в его карточке дорога, а не дом."""
    me = make_player()
    rival = make_player()
    rival.user_id = 43
    rival.nickname = "Марла"
    # Дорога длинная нарочно — см. соседний тест: проверяется «в пути»,
    # а не длина пути, и короткая дорога зависела бы от скорости машины
    rival.set_out("pharmacy", 600)
    rival_card = build_card(rival, TOKEN, viewer_id=me.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, build_card(me, TOKEN, viewer_id=me.user_id),
            build_shop(me, Service.CLOTHES), club=club_of(me, rival),
        )
        await page.route(
            "**/api/card?user_id=43",
            lambda route: route.fulfill(
                status=200, content_type="application/json",
                body=json.dumps(rival_card),
            ),
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await page.locator("#tab-club").click()
        await pick_desk(page, "players")
        # В списке игроков в карточку ведёт значок, а не вся строка:
        # строку тут читают, и нажатие на неё целиком делило бы её с
        # чтением. Вся строка нажимается в рейтинге недели
        await page.locator(".fighter").nth(1).locator(".fighter-info").click()
        await page.wait_for_selector(".sheet-doll")

        line = await page.locator("#sheet-list .sheet-place").inner_text()
        assert "В пути до дома «Аптека»" in line
        await browser.close()


async def test_a_link_to_the_raid_sends_you_walking_if_you_are_not_there(server):
    """Позвали в подвал, а боец не в казино — ссылка ведёт на карту."""
    player = make_player("pharmacy")
    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, build_card(player, TOKEN, viewer_id=player.user_id),
            build_shop(player, Service.POTIONS), query="?view=raid",
        )
        await page.wait_for_selector("#bar:not(.hidden)")

        assert await page.locator("#map:not(.hidden)").count() == 1
        assert await page.locator("#club").is_hidden()
        await browser.close()


@pytest.mark.parametrize(
    "state,words,shade",
    [
        ("soon", "Рейд начнётся через", "#1f6feb"),
        ("open", "Рейд закончится через", "#d29200"),
    ],
)
async def test_the_casino_counts_the_raid_down_on_the_map(
    server, state, words, shade
):
    """Под вывеской казино — плашка с отсчётом: скоро или уже идёт."""
    async with async_playwright() as pw:
        browser, page = await open_map(
            pw, server,
            city_map("casino", raid={
                "state": state, "text": words, "seconds_left": 2064,
            }),
            card=build_card(make_player("casino"), TOKEN, viewer_id=42),
        )

        plate = page.locator(".zone-plate")
        assert await plate.count() == 1, "плашка висит только у казино"
        assert state in (await plate.get_attribute("class"))
        assert await plate.locator(".plate-word").text_content() == words
        # часы идут часами: 00:34:24, а не 34:24
        assert await page.locator("#raid-clock-casino").text_content() == "00:34:24"

        # плашка стоит под подписью дома, а не поверх неё
        sign = await page.locator(".zone-house.here .zone-sign").bounding_box()
        box = await plate.locator(".plate-box").bounding_box()
        assert box["y"] > sign["y"] + sign["height"]

        # обе строки стоят по центру бокса — и вдоль, и поперёк
        word = await plate.locator(".plate-word").bounding_box()
        clock = await page.locator("#raid-clock-casino").bounding_box()
        middle = box["x"] + box["width"] / 2
        for line in (word, clock):
            assert abs(line["x"] + line["width"] / 2 - middle) < 1
            assert line["width"] < box["width"], "строка не помещается в плашку"
        # середина между строками — середина плашки. Считаем по центрам
        # самих строк: высота букв у слова и у часов разная, и по краям
        # они симметричными не выглядят
        pair = [line["y"] + line["height"] / 2 for line in (word, clock)]
        assert abs(sum(pair) / 2 - (box["y"] + box["height"] / 2)) < 1

        # и цвет говорит то же, что и слова
        fill = await plate.locator(".plate-box").evaluate(
            "node => getComputedStyle(node).fill"
        )
        assert fill == to_rgb(shade), fill

        # секунды тикают сами, без нового запроса
        await page.wait_for_timeout(1100)
        assert await page.locator("#raid-clock-casino").text_content() == "00:34:23"
        await browser.close()


async def test_a_finished_raid_shows_green_without_a_clock(server):
    """Своё взял — вместо часов «Рейд завершён»: ждать больше нечего."""
    async with async_playwright() as pw:
        browser, page = await open_map(
            pw, server,
            city_map("casino", raid={
                "state": "done", "text": "Рейд завершён", "seconds_left": 0,
            }),
            card=build_card(make_player("casino"), TOKEN, viewer_id=42),
        )

        plate = page.locator(".zone-plate")
        assert "done" in (await plate.get_attribute("class"))
        assert await plate.locator(".plate-word").text_content() == "Рейд завершён"
        assert await page.locator("#raid-clock-casino").count() == 0
        # одна строка — ровно посередине плашки
        box = await plate.locator(".plate-box").bounding_box()
        word = await plate.locator(".plate-word").bounding_box()
        assert abs(word["y"] + word["height"] / 2 - (box["y"] + box["height"] / 2)) < 1
        assert abs(word["x"] + word["width"] / 2 - (box["x"] + box["width"] / 2)) < 1
        fill = await plate.locator(".plate-box").evaluate(
            "node => getComputedStyle(node).fill"
        )
        assert fill == to_rgb("#2ea043")
        await browser.close()


async def test_without_a_window_the_map_says_nothing_about_the_raid(server):
    """Вне окна и часа перед ним плашки нет: карта — не расписание на сутки."""
    async with async_playwright() as pw:
        browser, page = await open_map(pw, server, city_map("casino"),
                                       card=build_card(make_player("casino"),
                                                       TOKEN, viewer_id=42))

        assert await page.locator(".zone-plate").count() == 0
        await browser.close()


async def test_the_analyst_speaks_above_the_buttons(server):
    """Разбор соперника стоит над кнопками хода, а не под ними."""
    ring = ring_with_duel()
    ring["duel"]["scout"] = {
        "title": "Разбор соперника: 10 боёв, 70 ходов.",
        "attack": "По статистике в первом ходу соперник реже всего блокирует "
                  "Пояс — 8%, Ноги — 14% и Голову — 22%.",
        "block": "По статистике соперник чаще всего наносит первый удар в "
                 "Голову — 45%, Ноги — 20% и Пояс — 10%.",
        "attack_tip": {"move": "Бей в Корпус",
                       "why": "он закроет его с вероятностью 25%"},
        "block_tip": {"move": "Закрывай Ноги+Голова",
                      "why": "вероятность отбить удар 56%"},
    }
    player = make_player()
    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, build_card(player, TOKEN, viewer_id=player.user_id),
            build_shop(player), fights=ring,
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "club")
        await page.wait_for_selector(".zone-columns")

        scout = page.locator(".scout")
        assert await scout.count() == 1
        await scout.locator("summary").click()
        said = await scout.inner_text()
        assert "Аналитик" in said and "10 боёв" in said
        assert "реже всего блокирует" in said and "первый удар в Голову" in said

        # обе строки — выше кнопок выбора зоны
        panel = await scout.bounding_box()
        columns = await page.locator(".zone-columns").bounding_box()
        assert panel["y"] + panel["height"] <= columns["y"] + 0.5
        await browser.close()


async def test_each_tip_stands_over_the_buttons_it_talks_about(server):
    """Совет по удару — над ударами, совет по блоку — над блоком.

    Разбор читать между ходами успевает не каждый, и совет должен
    находиться там, где рука уже тянется нажимать.
    """
    ring = ring_with_duel()
    ring["duel"]["scout"] = {
        "title": "Разбор соперника: 10 боёв, 70 ходов.",
        "attack": "После таких он обычно закрывает Ноги и Голову (34%).",
        "block": "После таких он обычно бьёт в Ноги (44%).",
        "attack_tip": {"move": "Бей в Корпус",
                       "why": "он закроет его с вероятностью 25%"},
        "block_tip": {"move": "Закрывай Ноги+Голова",
                      "why": "вероятность отбить удар 56%"},
    }
    player = make_player()
    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, build_card(player, TOKEN, viewer_id=player.user_id),
            build_shop(player), fights=ring,
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "club")
        await page.wait_for_selector(".zone-columns")

        tips = page.locator("#club-fights .zone-tip")
        assert await tips.count() == 2
        assert "Бей в Корпус" in await tips.nth(0).inner_text()
        assert "25%" in await tips.nth(0).inner_text()
        assert "Закрывай Ноги+Голова" in await tips.nth(1).inner_text()

        # Совет по удару стоит над столбцом удара, по блоку — над блоком:
        # сверяем не порядок в разметке, а то, где они на экране
        strike = await tips.nth(0).bounding_box()
        guard = await tips.nth(1).bounding_box()
        heads = page.locator("#club-fights .zone-head")
        attack_head = await heads.nth(0).bounding_box()
        block_head = await heads.last.bounding_box()

        assert "Удар" in await heads.nth(0).inner_text()
        assert "Блок" in await heads.last.inner_text()
        # каждый совет — над своим заголовком и в его колонке
        for tip, head in ((strike, attack_head), (guard, block_head)):
            assert tip["y"] + tip["height"] <= head["y"] + 0.5, "совет не над кнопками"
            middle = head["x"] + head["width"] / 2
            assert tip["x"] - 1 <= middle <= tip["x"] + tip["width"] + 1

        # и они не налезают друг на друга: это два разных столбца
        assert strike["x"] + strike["width"] <= guard["x"] + 0.5
        await browser.close()


async def test_the_tips_wear_their_own_colour(server):
    """Совет выделен цветом: иначе он тонет в разборе и кнопках."""
    ring = ring_with_duel()
    ring["duel"]["scout"] = {
        "title": "Разбор соперника: 10 боёв, 70 ходов.",
        "attack": "После таких он обычно закрывает Ноги и Голову (34%).",
        "block": "После таких он обычно бьёт в Ноги (44%).",
        "attack_tip": {"move": "Бей в Корпус", "why": "закроет 25%"},
        "block_tip": {"move": "Закрывай Ноги+Голова", "why": "отобьёшь 56%"},
    }
    player = make_player()
    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, build_card(player, TOKEN, viewer_id=player.user_id),
            build_shop(player), fights=ring,
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "club")
        await page.wait_for_selector(".zone-tip")

        def ink(selector):
            return page.locator(selector).first.evaluate(
                "node => getComputedStyle(node).color"
            )

        tip = await ink("#club-fights .zone-tip")
        line = await ink("#club-fights .scout-line")
        head = await ink("#club-fights .zone-head")

        assert tip != line, "совет того же цвета, что и разбор"
        assert tip != head, "совет того же цвета, что и кнопки"
        await browser.close()


async def test_without_a_tip_the_columns_stand_as_before(server):
    """Нечего советовать — и клеток совета нет: пустых мест не оставляем."""
    ring = ring_with_duel()
    ring["duel"]["scout"] = {
        "title": "Соперник новичок: разбирать пока нечего.",
        "attack": "", "block": "",
        "attack_tip": {"move": "", "why": ""},
        "block_tip": {"move": "", "why": ""},
    }
    player = make_player()
    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, build_card(player, TOKEN, viewer_id=player.user_id),
            build_shop(player), fights=ring,
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "club")
        await page.wait_for_selector(".zone-columns")

        assert await page.locator("#club-fights .zone-tip").count() == 0
        await browser.close()


async def test_without_a_subscription_the_analyst_is_silent(server):
    """Без подписки панели нет вовсе: это платная подсказка."""
    player = make_player()
    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, build_card(player, TOKEN, viewer_id=player.user_id),
            build_shop(player), fights=ring_with_duel(),
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "club")
        await page.wait_for_selector(".zone-columns")

        assert await page.locator(".scout").count() == 0
        await browser.close()


# ---------- мастерская ----------


def workshop_state(credits: int = 9000) -> dict:
    """Мастерская, как её отдаёт сервер: и чинить есть что, и точить."""
    from bot.content.mods import MODS
    from bot.webapp.card import item_payload
    from bot.webapp.workshop import mod_payload, target_payload

    player = make_player("workshop")
    player.credits = credits
    worn = OwnedItem(item=CATALOGUE["bat"], id=7, wear=4, slot=None)
    player.gear = [worn]
    mine = {"sharpen_weapon_2": 1}
    return {
        "credits": player.credits,
        "repair": [item_payload(player, worn)],
        "shop": [
            {
                "kind": "weapon", "title": "Заточка оружия", "icon": "🗡",
                "items": [
                    mod_payload(mod, player, mine)
                    for mod in MODS if mod.kind.value == "weapon"
                ],
            }
        ],
        "mods": [
            mod_payload(mod, player, mine) for mod in MODS if mine.get(mod.code)
        ],
        "targets": [target_payload(player, worn)],
    }


async def open_workshop(pw, server, state=None):
    player = make_player("workshop")
    browser, page = await open_page(
        pw, server, build_card(player, TOKEN, viewer_id=player.user_id),
        build_shop(player), workshop=state or workshop_state(),
    )
    await page.wait_for_selector("#hero:not(.hidden)")
    await open_screen(page, "workshop")
    await page.wait_for_selector("#workshop-tabs .chip")
    return browser, page


async def test_the_workshop_has_three_tabs(server):
    """Починка, прилавок модификаторов и мастер — три вкладки одной двери."""
    async with async_playwright() as pw:
        browser, page = await open_workshop(pw, server)

        tabs = await page.locator("#workshop-tabs .chip").all_inner_texts()
        assert tabs == ["🔧 Ремонт", "🛒 Модификаторы", "✨ Мастер"]

        # открыт ремонт: снятая вещь и ровно одна кнопка — «Чинить».
        # Ни надеть, ни продать у мастера нельзя: сюда приходят чиниться
        assert await page.locator("#workshop-repair:not(.hidden)").count() == 1
        repair = page.locator("#repair-list .thing").first
        assert "Бита" in await repair.inner_text()
        buttons = await repair.locator("button").all_inner_texts()
        assert len(buttons) == 1 and buttons[0].startswith("Чинить"), buttons
        await browser.close()


async def test_the_repair_button_left_the_bag(server):
    """В рюкзаке кнопки починки больше нет: чинят у мастера."""
    player = make_player()
    player.gear = [OwnedItem(item=CATALOGUE["bat"], id=7, wear=5, slot=None)]
    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, build_card(player, TOKEN, viewer_id=player.user_id),
            build_shop(player),
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await page.locator("#tab-bag").click()
        await page.wait_for_selector("#bag-list .thing")

        buttons = await page.locator("#bag-list .thing button").all_inner_texts()
        assert not [one for one in buttons if "Чинить" in one]
        await browser.close()


async def test_the_rival_sees_the_ring_on_a_modified_thing(server):
    """Обводка ступени горит на надетой вещи — и в чужой карточке тоже.

    В этом и смысл переноса метки с прилавка на вещь: соперник, открывший
    карточку перед боем, должен видеть, что оружие не простое, а какое —
    сказать по цвету.
    """
    rival = make_player()
    rival.gear[0].modify("sharpen_weapon_4", 12)
    card = build_card(rival, TOKEN, viewer_id=999)  # смотрит соперник

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, query="?user_id=42")
        await page.wait_for_selector("#hero:not(.hidden)")

        # кукла на странице нарисована дважды — в шапке и ниже; обводка
        # ступени стоит в обеих
        marked = page.locator("#hero-slots-left .slot.tier")
        assert await marked.count() == 1
        assert "lvl4" in await marked.get_attribute("class"), "цвет не той ступени"
        assert await page.locator(".slot.tier").count() == 2
        # обводка нарисована поверх картинки и внутри рамки клетки
        ring = await marked.evaluate(
            "box => getComputedStyle(box, '::after').borderTopColor"
        )
        assert ring == "rgb(164, 77, 214)", ring
        # и подсказка клетки говорит, что именно дала модификация
        hint = await marked.get_attribute("title")
        assert "Мастерская заточка оружия" in hint and "урон +12" in hint
        await browser.close()


async def test_the_counter_sells_five_steps(server):
    """Прилавок: пять ступеней со своей полосой и ценой.

    Точки ступени на прилавке нет: она принадлежит вещи, а не заточке.
    Ступень здесь называют словом («Простая», «Элитная») и показывают
    цветом кромки карточки.
    """
    async with async_playwright() as pw:
        browser, page = await open_workshop(pw, server)
        await page.locator("#workshop-tabs .chip").nth(1).click()

        rows = page.locator("#mods-list .mod")
        assert await rows.count() == 5
        first = await rows.first.inner_text()
        assert "Простая заточка оружия" in first and "500" in first
        assert "урон +1…+5" in first
        assert await page.locator("#mods-list .mod-star").count() == 0
        # ступень различима кромкой: у каждой карточки свой класс
        assert [
            await row.get_attribute("class") for row in await rows.all()
        ] == ["mod lvl1", "mod lvl2", "mod lvl3", "mod lvl4", "mod lvl5"]
        await browser.close()


async def test_the_counter_keeps_the_price_on_the_button_when_money_is_short(
    server,
):
    """Кнопка называет цену всегда, а пустой кошелёк показывает серым.

    Раньше вместо цены на ней стояло «Не хватает кредитов», и прилавок
    переставал отвечать на единственный вопрос, ради которого на него
    смотрят: сколько это стоит.
    """
    async with async_playwright() as pw:
        browser, page = await open_workshop(pw, server, workshop_state(credits=1))
        await page.locator("#workshop-tabs .chip").nth(1).click()

        buy = page.locator("#mods-list .mod").first.locator(".btn")

        assert await buy.inner_text() == "Купить · 500 💰"
        assert await buy.is_disabled()
        assert "Не хватает" not in await page.locator("#mods-list").inner_text()
        # Серая — та же кромка, что у всех недоступных кнопок клуба
        grey = await buy.evaluate("box => getComputedStyle(box).backgroundColor")
        lit = await page.locator("#workshop-tabs .chip").first.evaluate(
            "box => getComputedStyle(box).backgroundColor"
        )
        assert grey != lit
        await browser.close()


async def test_the_master_needs_both_slots(server):
    """Кнопка молчит, пока в слотах не окажутся и вещь, и модификатор."""
    async with async_playwright() as pw:
        browser, page = await open_workshop(pw, server)
        await page.locator("#workshop-tabs .chip").nth(2).click()

        go = page.locator("#master-go")
        assert await go.is_disabled()

        # кладём вещь. В выборе карточка — сама кнопка, и других на ней
        # нет: «Надеть» или «Сдать» здесь означали бы промах мимо выбора
        await page.locator("#master-item").click()
        pick = page.locator("#master-picker .thing").first
        assert await pick.locator("button").count() == 0
        await pick.click()
        assert await go.is_disabled(), "одной вещи мало"

        # и модификатор
        await page.locator("#master-mod").click()
        await page.locator("#master-picker .mod").first.click()

        assert await go.is_enabled()
        assert "Бита" in await page.locator("#master-item").inner_text()
        assert "заточка" in (await page.locator("#master-mod").inner_text()).lower()
        await browser.close()


async def test_the_counter_shows_the_art_of_every_modifier(server):
    """У каждого модификатора на прилавке своя картинка и звёздочка на ней.

    Картинки в тестах режет маршрут, и вместо не доехавшего файла страница
    честно оставляет значок вида — проверяем и это: прилавок не должен
    рассыпаться, если одна картинка не открылась.
    """
    async with async_playwright() as pw:
        browser, page = await open_workshop(pw, server)
        await page.locator("#workshop-tabs .chip").nth(1).click()

        pics = page.locator("#workshop-shop .mod .mod-pic")
        assert await pics.count() == 5, "пять ступеней заточки оружия"
        first = pics.first
        # Значок встаёт на место картинки не сразу: сперва браузер должен
        # сходить за файлом и получить отказ. Ждём отказа, а не читаем
        # клетку на полпути — иначе в ней пусто, и не потому, что сломано
        await page.wait_for_function(
            "() => document.querySelector('#workshop-shop .mod .mod-pic')"
            ".innerText.trim().length > 0"
        )
        assert "🗡" in await first.inner_text(), "картинка не доехала — виден значок"
        box = await first.bounding_box()
        assert box["width"] >= 96, f"картинка мелковата: {box['width']}"
        await browser.close()


async def test_a_repaired_thing_leaves_the_bench_at_once(server):
    """Починили — вещь уходит из списка сразу, а не после переоткрытия двери.

    Список ремонта приходит тем же ответом, что и починка: целой вещи на
    вкладке делать нечего, и ждать, пока игрок сам закроет и откроет
    мастерскую, чтобы это увидеть, он не должен.
    """
    state = workshop_state()
    async with async_playwright() as pw:
        browser, page = await open_workshop(pw, server, state)

        await page.route("**/api/repair", lambda route: route.fulfill(
            status=200, content_type="application/json",
            body=json.dumps({
                "card": build_card(make_player("workshop"), TOKEN, viewer_id=42),
                "workshop": {**state, "repair": []},
                "repair": {
                    "points": 4, "price": 4, "degraded": False, "destroyed": False,
                },
            }),
        ))
        page.on("dialog", lambda dialog: asyncio.ensure_future(dialog.accept()))

        assert await page.locator("#repair-list .thing").count() == 1
        await page.locator("#repair-list button").first.click()

        await page.wait_for_selector("#repair-list .thing", state="detached")
        assert "Чинить нечего" in await page.locator("#repair-note").inner_text()
        await browser.close()


async def test_the_master_burns_and_leaves_a_star(server):
    """Нажали «Модифицировать» — слоты сошлись, вспыхнуло, звёздочка осталась."""
    state = workshop_state()
    async with async_playwright() as pw:
        browser, page = await open_workshop(pw, server, state)

        done = dict(state)
        done_item = json.loads(json.dumps(state["targets"][0]))
        done_item["mod"] = {
            "code": "sharpen_weapon_2", "title": "Улучшенная заточка оружия",
            "level": 2, "star": "🟡", "gain": "урон +5",
        }
        done = {**state, "targets": [], "repair": [done_item], "mods": []}
        await page.route("**/api/mod", lambda route: route.fulfill(
            status=200, content_type="application/json",
            body=json.dumps({
                "card": build_card(make_player("workshop"), TOKEN, viewer_id=42),
                "workshop": done,
                "done": {
                    "title": "Бита", "mod": "Улучшенная заточка оружия",
                    "level": 2, "star": "🟡", "value": 5, "gain": "урон +5",
                    "item_id": 7,
                },
            }),
        ))
        page.on("dialog", lambda dialog: asyncio.ensure_future(dialog.accept()))

        await page.locator("#workshop-tabs .chip").nth(2).click()
        await page.locator("#master-item").click()
        await page.locator("#master-picker .thing").first.click()
        await page.locator("#master-mod").click()
        await page.locator("#master-picker .mod").first.click()
        await page.locator("#master-go").click()

        # слоты сходятся и гремит взрыв
        await page.wait_for_selector(".master.going")
        await page.wait_for_selector(".master.boom")
        await page.wait_for_selector(".master:not(.going)")

        # на вещи осталась метка своей ступени: точка у названия и
        # обводка того же цвета вокруг картинки
        await page.locator("#workshop-tabs .chip").first.click()
        star = page.locator("#repair-list .thing-star").first
        assert await star.inner_text() == "🟡"
        pic = page.locator("#repair-list .thing-pic").first
        assert "lvl2" in await pic.get_attribute("class")
        await browser.close()


async def test_the_bag_shows_what_the_master_added(server):
    """В рюкзаке рядом с итогом стоит прибавка мастера: «10–14 (+5)».

    Число в строке уже посчитано с модификацией, и без подписи заточенную
    биту не отличить от той, что такой и продавалась.
    """
    from bot.webapp.card import item_payload

    player = make_player()
    bat = OwnedItem(item=CATALOGUE["bat"], id=7, wear=0, slot=None)
    bat.modify("sharpen_weapon_2", 5)
    player.gear = [bat]
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    assert item_payload(player, bat)["bonuses"][0]["plus"] == "+5"

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        await page.wait_for_selector("#hero:not(.hidden)")

        damage = page.locator("#bag-list .thing-gain li").first
        said = await damage.inner_text()
        # сначала итог, потом прибавка мастера, и только потом — что из
        # этого выйдет в руках класса: три числа, и каждое о своём
        assert said == "👊 Урон: " + bat.real.describe_damage() + " (+5) (у воина 9–13)"
        assert await damage.locator(".gain-plus").inner_text() == " (+5)"
        await browser.close()


# ---------- клуб и казино делят экран ----------


async def test_the_casino_opens_only_by_its_own_door(server):
    """Казино открывает дверь на карте, а не кнопка внизу.

    Кнопка «Клуб» — всегда справочная: боец, стоящий в казино, приходит
    по ней к рейтингу, и подвал за ней не прячется.
    """
    async with async_playwright() as pw:
        browser, page = await open_map(pw, server, city_map("casino"),
                                       card=build_card(make_player("casino"),
                                                       TOKEN, viewer_id=42))
        # кнопка внизу зовётся «Клуб» и ведёт в справочную — даже отсюда
        assert await page.locator("#tab-club .bar-label").inner_text() == "Клуб"
        await page.locator("#tab-club").click()
        await page.wait_for_selector("#club:not(.hidden)")

        assert (
            await page.locator("#club-title").inner_text()
            == "ℹ️ Информация о клубе"
        )
        assert await page.locator("#club-raid").is_hidden(), "подвал открылся сам"

        # а дверь казино открывает игорный зал: в казино идут играть
        await page.locator("#tab-map").click()
        await page.locator(".zone-house").filter(has_text="Казино").click()
        await page.wait_for_selector("#casino:not(.hidden)")
        assert await page.locator("#tab-club .bar-label").inner_text() == "Клуб"

        # Рейд живёт за кнопкой в шапке — тем же приёмом, которым в
        # доме открывают работу. Нажата — рейд
        await page.locator(".raid-entry").click()
        await page.wait_for_selector("#club-raid:not(.hidden)")
        assert await page.locator("#club-title").inner_text() == "🎲 Казино"
        assert "on" in (
            await page.locator(".raid-entry").get_attribute("class")
        )
        # Вкладок «Рейд / Зал» рядом с ней нет: два способа сделать одно
        # и то же человек читает как два разных дела
        assert await page.locator("#club-sections .chip").count() == 0

        # Отжата — зал. Кнопка одна, и она же переключатель
        await page.locator(".raid-entry").click()
        await page.wait_for_selector("#casino:not(.hidden)")
        assert "on" not in (
            await page.locator("#casino .raid-entry").get_attribute("class")
        )
        await browser.close()


async def test_the_club_keeps_all_its_sections_away_from_the_ring(server):
    """Разделы клуба видны везде, но драться зовут туда, где дерутся."""
    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, build_card(make_player("pharmacy"), TOKEN, viewer_id=42),
            build_shop(make_player("pharmacy"), Service.POTIONS),
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await page.evaluate("openClub()")
        await page.wait_for_selector("#club:not(.hidden)")

        chips = await page.locator("#club-sections .chip").all_inner_texts()
        assert chips == ["Одиночные бои", "Групповые бои", "Тренировки"]
        # и стоят они по центру экрана, а не прижаты к левому краю
        box = await page.locator("#club-sections").bounding_box()
        first = await page.locator("#club-sections .chip").first.bounding_box()
        last = await page.locator("#club-sections .chip").last.bounding_box()
        left = first["x"] - box["x"]
        right = box["x"] + box["width"] - (last["x"] + last["width"])
        assert abs(left - right) < 2, f"слева {left:.0f}, справа {right:.0f}"

        note = "Бои между игроками недоступны в данной локации."
        assert await page.locator("#club-fights .club-locked").inner_text() == note
        await page.locator("#club-sections .chip").nth(1).click()
        assert await page.locator("#club-battle .club-locked").inner_text() == note
        # звать драться отсюда нечем: кнопок ринга здесь нет
        assert await page.locator("#club-battle button").count() == 0
        await browser.close()


async def test_leaving_the_casino_leaves_the_raid_behind(server):
    """Вышел из казино — раздел рейда не едет следом.

    Он оставался открытым и после перехода: рейд из него всё равно не
    начать, а выглядело так, будто подвал доступен откуда угодно.

    Падаем в справочную, а не в здание клуба: боец вышел на улицу, и
    экран, ни к какому месту не привязанный, — единственный, который
    там не соврёт запиской «бои тут недоступны».
    """
    async with async_playwright() as pw:
        browser, page = await open_map(pw, server, city_map("casino"),
                                       card=build_card(make_player("casino"),
                                                       TOKEN, viewer_id=42))
        await page.locator(".zone-house").filter(has_text="Казино").click()
        # Дверь казино ведёт в игорный зал, а рейд — кнопка в его шапке
        await page.wait_for_selector("#casino:not(.hidden)")
        await page.locator(".raid-entry").click()
        await page.wait_for_selector("#club-raid:not(.hidden)")

        # боец дошёл до клуба — карточка перерисовалась
        await page.evaluate(
            "card => render(card, true)",
            build_card(make_player("fight_club"), TOKEN, viewer_id=42),
        )
        await page.locator("#tab-club").click()

        await page.wait_for_selector("#club-players:not(.hidden)")
        assert await page.locator("#club-raid").is_hidden(), "рейд уехал следом"
        assert (
            await page.locator("#club-title").inner_text()
            == "ℹ️ Информация о клубе"
        )
        await browser.close()


# ---------- приёмы ----------


def tricks_state(energy: int = 9, count: int = 4, left: int = 3) -> dict:
    """Шкала и приёмы так, как их отдаёт сервер."""
    return {
        "energy": energy,
        "max": 20,
        "source": "+3 за точный удар",
        "left": left,
        "per_turn": 3,
        "tricks": [
            {"code": "strong_hit", "title": "Сильный удар", "icon": "👊",
             "image": "https://example.test/items/strong_hit.jpeg",
             "note": "+15 урона.", "cost": 3, "ready": energy >= 3, "armed": False},
            {"code": "power_hit", "title": "Мощный удар", "icon": "👊",
             "image": "https://example.test/items/power_hit.jpeg",
             "note": "+30 урона.", "cost": 6, "ready": energy >= 6, "armed": False},
            {"code": "crushing_hit", "title": "Сокрушительный удар", "icon": "👊",
             "image": "https://example.test/items/crushing_hit.jpeg",
             "note": "+45 урона.", "cost": 9, "ready": energy >= 9, "armed": True},
            {"code": "mass_hit", "title": "Массовый удар", "icon": "💢",
             "image": "https://example.test/items/mass_hit.jpeg",
             "note": "+60 урона.", "cost": 12, "ready": energy >= 12, "armed": False},
        ][:count],
    }


async def test_the_tricks_stand_above_the_turn_buttons(server):
    """Приёмы жмут до удара и блока — и стоят на экране выше их."""
    ring = ring_with_duel()
    ring["duel"]["abilities"] = tricks_state()
    player = make_player()
    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, build_card(player, TOKEN, viewer_id=player.user_id),
            build_shop(player), fights=ring,
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "club")
        await page.wait_for_selector(".zone-columns")

        tricks = page.locator(".tricks")
        assert await tricks.count() == 1
        assert await tricks.locator(".trick").count() == 4

        panel = await tricks.bounding_box()
        columns = await page.locator(".zone-columns").bounding_box()
        assert panel["y"] + panel["height"] <= columns["y"] + 0.5
        await browser.close()


async def test_a_trick_is_grey_until_the_bar_fills(server):
    """Не хватает энергии — приём чёрно-белый и не нажимается."""
    ring = ring_with_duel()
    ring["duel"]["abilities"] = tricks_state(energy=4)
    player = make_player()
    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, build_card(player, TOKEN, viewer_id=player.user_id),
            build_shop(player), fights=ring,
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "club")
        await page.wait_for_selector(".trick")

        tricks = page.locator(".trick")
        # первый по карману, остальные — нет
        assert "cold" not in await tricks.nth(0).get_attribute("class")
        assert await tricks.nth(0).is_enabled()
        assert "cold" in await tricks.nth(1).get_attribute("class")
        assert await tricks.nth(1).is_disabled()

        # серым приём делает именно фильтр, а не просто прозрачность
        grey = await tricks.nth(1).locator(".trick-pic").evaluate(
            "box => getComputedStyle(box).filter"
        )
        assert "grayscale" in grey
        colour = await tricks.nth(0).locator(".trick-pic").evaluate(
            "box => getComputedStyle(box).filter"
        )
        assert colour == "none", "доступный приём должен быть цветным"
        await browser.close()


async def test_a_pressed_trick_shows_it_is_waiting(server):
    """Нажатая заготовка светится: она ждёт своего момента, а не пропала."""
    ring = ring_with_duel()
    ring["duel"]["abilities"] = tricks_state()
    player = make_player()
    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, build_card(player, TOKEN, viewer_id=player.user_id),
            build_shop(player), fights=ring,
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "club")
        await page.wait_for_selector(".trick")

        armed = page.locator(".trick.armed")
        assert await armed.count() == 1
        # Про заготовку говорит обводка, а не подпись: цена остаётся ценой
        assert "наготове" not in await armed.inner_text()
        assert "9 ⚡" in await armed.inner_text()
        assert await armed.is_disabled(), "дважды одну заготовку не кладут"
        await browser.close()


async def test_the_energy_bar_shows_what_it_counts(server):
    ring = ring_with_duel()
    ring["duel"]["abilities"] = tricks_state(energy=9)
    player = make_player()
    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, build_card(player, TOKEN, viewer_id=player.user_id),
            build_shop(player), fights=ring,
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "club")
        await page.wait_for_selector(".energy")

        assert "9 / 20" in await page.locator(".energy-label").inner_text()
        said = await page.locator(".energy-note").inner_text()
        assert "+3 за точный удар" in said, "ставка должна стоять числом"
        assert "осталось приёмов: 3" in said
        # полоса налита ровно на долю накопленного
        width = await page.locator(".energy-fill").evaluate(
            "fill => fill.style.width"
        )
        assert width == "45%"
        await browser.close()


# Ступени приёмов: по одной на каждую из них, с первого уровня и
# всегда все четыре. Невзятую занимает заглушка с нарисованной на ней
# ступенью, поэтому адрес у неё считается от ступени, а не от кода:
# кода у невыученного приёма ещё нет
ABILITY_LADDER = (1, 3, 6, 10)


def abilities_state(*known, choice=None, next_tier=0, ladder=ABILITY_LADDER):
    """Приёмы так, как их присылает сервер: ряд ступеней и что взято.

    Собирается одной функцией, а не руками в каждом тесте: ряд ступеней
    и список выученного обязаны сходиться между собой, и разошлись бы
    они молча — на экране просто стало бы меньше плиток.
    """
    by_tier = {one["tier"]: one for one in known}
    return {
        "known": list(known),
        "tiers": [
            {
                "tier": tier,
                "known": by_tier.get(tier),
                "image": (
                    "https://example.test/items/ability_placeholder_"
                    + str(tier) + ".webp"
                ),
            }
            for tier in ladder
        ],
        "slots": 4,
        "choice": choice,
        "next_tier": next_tier,
    }


async def test_the_tricks_live_on_the_character_screen(server):
    """Приёмы — про бойца, а не про поклажу: их место в персонаже.

    В инвентаре их видел только хозяин карточки — чужой рюкзак не
    показывают вовсе, — а приёмы соперника стоит знать до боя.
    """
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    card["abilities"] = abilities_state(
        {"code": "strong_hit", "title": "Сильный удар", "icon": "👊",
         "image": "", "note": "+15 урона.", "tier": 1, "cost": 3},
        next_tier=3,
    )
    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        await page.wait_for_selector("#hero:not(.hidden)")

        assert await page.locator("#hero #skills-box").count() == 1
        assert await page.locator("#bag #skills-box").count() == 0
        # И видно их на самом экране персонажа, а не только в разметке
        assert await page.locator("#skills-box").is_visible()
        await browser.close()


async def test_the_card_lists_what_the_fighter_knows(server):
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    card["abilities"] = abilities_state(
        {"code": "strong_hit", "title": "Сильный удар", "icon": "👊",
         "image": "https://example.test/items/strong_hit.jpeg",
         "note": "+15 урона.", "tier": 1, "cost": 3},
        next_tier=3,
    )
    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        await page.wait_for_selector("#hero:not(.hidden)")

        box = page.locator("#skills-box")
        # Плиток всегда четыре, выучен из них один: ряд показывает не
        # только что взято, но и сколько ещё будет
        assert await box.locator(".skill").count() == 4
        assert await box.locator(".skill.on").count() == 1
        assert await box.locator(".skill.off").count() == 3
        assert "1 из 4" in await page.locator("#skills-count").inner_text()
        # Про ближайшую ступень словами не пишем: её номер нарисован на
        # самой заглушке, и подпись повторяла бы картинку
        said = await page.locator("#skills-note").inner_text()
        assert said.strip() == "", said
        await browser.close()


async def test_an_unlearned_tier_stands_in_the_row_as_a_locked_option(server):
    """Невзятая ступень стоит в ряду заглушкой и не нажимается.

    Прежде в ряду было ровно столько плиток, сколько приёмов выучено,
    и на первом уровне он состоял из одной. Сколько их будет всего и
    когда — приходилось держать в голове; подпись под рядом называла
    только ближайшую ступень.
    """
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    card["abilities"] = abilities_state(
        {"code": "strong_hit", "title": "Сильный удар", "icon": "👊",
         "image": "https://example.test/items/strong_hit.jpeg",
         "note": "+15 урона.", "tier": 1, "cost": 3},
        next_tier=3,
    )

    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, build_shop(player), images=True
        )
        await page.wait_for_selector(".skill")

        tiles = page.locator("#skills-list .skill")
        assert await tiles.count() == 4

        # Выученный — как выбранная кнопка раздела, и он нажимается
        first = tiles.first
        assert "on" in (await first.get_attribute("class"))
        assert not await first.is_disabled()

        # Остальные три — как невыбранная, и нажатия не принимают
        for number in (1, 2, 3):
            step = tiles.nth(number)
            assert "off" in (await step.get_attribute("class")), number
            assert await step.is_disabled(), number
            # Диктору номер ступени говорят словами: на картинке он
            # нарисован, а картинка ему ничего не говорит
            said = await step.get_attribute("aria-label")
            assert said and "ещё не выучен" in said, said

        # И у каждой заглушки своя картинка — та, на которой её номер
        where = await page.locator("#skills-list .skill.off img").evaluate_all(
            "list => list.map(one => one.getAttribute('src'))"
        )
        assert len(where) == 3, where
        assert where == sorted(set(where), key=where.index), "картинка повторилась"
        for step, address in zip((3, 6, 10), where):
            assert address.endswith(f"ability_placeholder_{step}.webp"), address

        # Нажатие на заглушку ничего не открывает
        await tiles.nth(1).click(force=True)
        assert await page.locator("#sheet-veil").is_hidden()
        await browser.close()


async def test_the_fork_is_impossible_to_miss(server):
    """Дорос до ступени — развилка стоит в карточке и предупреждает."""
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    card["abilities"] = abilities_state(
        next_tier=6,
        choice={
            "tier": 3,
            "options": [
                {"code": "power_hit", "title": "Мощный удар", "icon": "👊",
                 "image": "https://example.test/items/power_hit.jpeg",
                 "note": "+30 урона.", "cost": 6, "own": True},
                {"code": "nimble", "title": "Проворность", "icon": "🌀",
                 "image": "https://example.test/items/nimble.jpeg",
                 "note": "Уворот наверняка.", "cost": 6, "own": False},
                {"code": "crit_hit", "title": "Критический удар", "icon": "💥",
                 "image": "https://example.test/items/crit_hit.jpeg",
                 "note": "Крит без проверки.", "cost": 6, "own": False},
            ],
        },
    )
    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        await page.wait_for_selector("#hero:not(.hidden)")

        fork = page.locator(".fork")
        assert await fork.count() == 1
        said = await fork.inner_text()
        assert "3 уровень" in said and "навсегда" in said
        # На развилке приёмы стоят строками, а не плитками: выбирают их
        # по описанию, и прятать слова за нажатием тут нечего
        assert await fork.locator(".skill-row").count() == 3
        assert "Уворот наверняка." in said
        # классовый приём помечен
        assert await fork.locator(".fork-own").inner_text() == "свой"
        await browser.close()


# ---------- награда за вход ----------


def daily_state(days=3, waiting=True, fresh=True, month="2026-09") -> dict:
    """Окно входа так, как его отдаёт сервер.

    Собираем настоящим `daily_payload`, а не руками: календарь считается
    по месяцу, и выдуманная лестница из трёх строк молча разошлась бы с
    тем, что видит игрок.
    """
    from bot.content.daily import next_milestone, unclaimed
    from bot.daily_service import VisitState
    from bot.webapp.server import daily_payload

    return daily_payload(
        VisitState(
            days=days,
            month=month,
            fresh=fresh,
            waiting=unclaimed(days, 0 if waiting else days, month),
            next_day=next_milestone(days, month),
            resets_at=0,
        )
    )


async def test_the_daily_window_pops_up_on_the_first_look(server):
    """Первый за сутки вход — и окно само встаёт поверх карточки."""
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    card["daily"] = daily_state()

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        await page.wait_for_selector("#hero:not(.hidden)")

        veil = page.locator("#daily-veil")
        assert await veil.is_visible()
        said = await veil.inner_text()
        assert "день 3" in said and "Забирайте" in said
        # клетка на каждый день сентября, и ни одной лишней
        assert await veil.locator(".gift").count() == 30
        await browser.close()


async def test_the_calendar_stands_seven_cells_to_a_row(server):
    """Семь в ряд — и ряды не наползают друг на друга.

    Проверяем геометрией, а не классами: имя `.step` однажды уже было
    занято кнопками прокачки, клетки унаследовали чужой размер и вёрстка
    рассыпалась — на классах такое не видно.
    """
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    card["daily"] = daily_state()

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        await page.wait_for_selector("#daily-veil:not(.hidden)")

        cells = page.locator("#daily-ladder .gift")
        boxes = [await cells.nth(i).bounding_box() for i in range(await cells.count())]

        # первый ряд — ровно семь клеток на одной высоте
        top = boxes[0]["y"]
        first_row = [one for one in boxes if abs(one["y"] - top) < 1]
        assert len(first_row) == 7, "в ряду должно стоять семь клеток"
        # восьмая ушла на следующую строку и не налезла на первую
        assert boxes[7]["y"] >= top + boxes[0]["height"] - 0.5

        # клетка квадратная и не схлопнулась
        assert boxes[0]["width"] > 20
        assert abs(boxes[0]["width"] - boxes[0]["height"]) < 3
        # и в строку клетки не вылезают за окно
        box = await page.locator("#daily-box").bounding_box()
        assert first_row[-1]["x"] + first_row[-1]["width"] <= box["x"] + box["width"] + 1
        await browser.close()


async def test_the_reward_window_stays_inside_itself_on_a_narrow_phone(server):
    """Окно наград не вылезает за свою ширину на узком экране.

    Тест рядом мерит календарь на 420 точках — там всё сходилось, — а
    андроид это 360, и ровно там семь клеток переставали ужиматься и
    уезжали за край окна. Поэтому меряем узкими экранами и не одним.
    """
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    card["daily"] = daily_state()

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        await page.wait_for_selector("#daily-veil:not(.hidden)")

        for width in (360, 320, 280):
            await page.set_viewport_size({"width": width, "height": 780})
            await page.wait_for_timeout(50)
            out = await page.evaluate("""() => {
              const box = document.getElementById('daily-box');
              const edge = box.getBoundingClientRect().right;
              const over = [];
              box.querySelectorAll('*').forEach((one) => {
                if (one.getBoundingClientRect().right > edge + 0.5)
                  over.push(one.className);
              });
              const cells = [...box.querySelectorAll('.gift')];
              const first = cells[0].getBoundingClientRect();
              return {
                scroll: box.scrollWidth - box.clientWidth,
                over: over.slice(0, 5),
                inRow: cells.filter((one) => Math.abs(
                  one.getBoundingClientRect().y - first.y) < 1).length,
                square: Math.abs(first.width - first.height) < 1.5,
                width: first.width,
              };
            }""")
            assert out["over"] == [], f"на {width} за окно вылезло: {out['over']}"
            assert out["scroll"] == 0, f"на {width} окно поехало вбок"
            # И календарь при этом остаётся календарём, а не столбиком
            assert out["inRow"] == 7, f"на {width} в ряду {out['inRow']} клеток"
            assert out["square"], f"на {width} клетка перестала быть квадратной"
            assert out["width"] > 14, f"на {width} клетка схлопнулась"
        await browser.close()


async def test_no_gift_icon_spills_out_of_its_cell(server):
    """Значок не вылезает из клетки на узком экране.

    Обратная сторона того, что клетки ужимаются: значок в неподвижном
    кегле рано или поздно окажется шире клетки. Поэтому он едет за
    шириной экрана вместе с ней.
    """
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    card["daily"] = daily_state()

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        await page.wait_for_selector("#daily-veil:not(.hidden)")

        for width in (420, 360, 320, 280):
            await page.set_viewport_size({"width": width, "height": 780})
            await page.wait_for_timeout(50)
            worst = await page.evaluate("""() => {
              let over = -99;
              document.querySelectorAll('#daily-ladder .gift').forEach((cell) => {
                const box = cell.getBoundingClientRect();
                const icon = cell.querySelector('.gift-icon').getBoundingClientRect();
                over = Math.max(over, icon.width - box.width);
              });
              return over;
            }""")
            assert worst <= 0, f"на {width} значок шире клетки на {worst:.1f}"

            # И то же правило, но не глифом, а кеглем: эмодзи рисуются
            # разной ширины, и завтрашняя награда может прийти со значком
            # шире сегодняшних. Доля от клетки — то, что вёрстка обещает
            # любому значку, а не только тем, что лежат в календаре сейчас
            share = await page.evaluate("""() => {
              let most = 0;
              document.querySelectorAll('#daily-ladder .gift').forEach((cell) => {
                const icon = cell.querySelector('.gift-icon');
                most = Math.max(most, parseFloat(getComputedStyle(icon).fontSize)
                  / cell.getBoundingClientRect().width);
              });
              return most;
            }""")
            assert share <= 0.70, f"на {width} кегель значка — {share:.0%} клетки"
        await browser.close()


async def test_a_wider_emoji_font_does_not_push_the_calendar_out(server):
    """Шрифт на телефоне рисует эмодзи шире — календарь всё равно на месте.

    Баг пришёл с андроида, а мерить его приходится здешним хромиумом, и
    эмодзи у них разной ширины. Поэтому широкий шрифт подделываем: кегель
    значка задираем поверх вёрстки и смотрим, держится ли строка. Клетка
    при этом обязана остаться прежней ширины — не распухнуть по значку.
    """
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    card["daily"] = daily_state()

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        await page.wait_for_selector("#daily-veil:not(.hidden)")
        await page.set_viewport_size({"width": 360, "height": 780})
        await page.wait_for_timeout(50)
        before = await page.evaluate(
            "() => document.querySelector('.gift').getBoundingClientRect().width"
        )

        await page.add_style_tag(
            content="#daily-ladder .gift-icon { font-size: 34px !important; }"
        )
        await page.wait_for_timeout(50)

        out = await page.evaluate("""() => {
          const box = document.getElementById('daily-box');
          const ladder = document.getElementById('daily-ladder');
          return {
            scroll: box.scrollWidth - box.clientWidth,
            ladder: ladder.scrollWidth - ladder.clientWidth,
            cell: document.querySelector('.gift').getBoundingClientRect().width,
          };
        }""")
        assert out["cell"] == pytest.approx(before, abs=0.5), "клетка распухла по значку"
        assert out["ladder"] == 0, "строка клеток поехала вбок"
        assert out["scroll"] == 0, "окно поехало вбок"
        await browser.close()


async def test_a_short_month_gets_a_short_calendar(server):
    """В феврале клеток двадцать восемь — календарь считает по месяцу."""
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    card["daily"] = daily_state(month="2026-02")

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        await page.wait_for_selector("#daily-veil:not(.hidden)")

        assert await page.locator("#daily-ladder .gift").count() == 28
        await browser.close()


async def test_the_border_says_what_to_do_with_the_day(server):
    """Кромка отвечает на один вопрос: что с этим днём делать.

    Зелёная — забрано. Синяя — вот оно, забирайте. Серая — ещё расти. И
    больше кромку не красит ничто: веха, до которой не дошли, обязана
    оставаться серой, иначе она обещает то, чего не даёт.
    """
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    # первые два дня забраны, третий — сегодняшний, ждёт в руках
    card["daily"] = daily_state(days=3, waiting=True)
    card["daily"]["ladder"][0].update(done=True, ready=False)
    card["daily"]["ladder"][1].update(done=True, ready=False)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        await page.wait_for_selector("#daily-veil:not(.hidden)")

        cells = page.locator("#daily-ladder .gift")

        def edge(index):
            return cells.nth(index).evaluate(
                "node => getComputedStyle(node).borderTopColor"
            )

        def hue(colour):
            return [int(one) for one in re.findall(r"\d+", colour)[:3]]

        taken = hue(await edge(0))
        assert taken[1] > taken[0] and taken[1] > taken[2], f"забранное не зелёное: {taken}"

        ours = hue(await edge(2))
        assert ours[2] > ours[0] and ours[2] > ours[1], f"сегодняшнее не синее: {ours}"

        # веха двадцать первого дня — впереди, и кромка у неё та же, что у
        # соседнего рейд-пасса: серая
        assert "big" in await cells.nth(20).get_attribute("class")
        assert await edge(20) == await edge(9), "веха впереди красится не как будни"
        grey = hue(await edge(20))
        assert max(grey) - min(grey) < 30, f"предстоящее не серое: {grey}"

        # галочка стоит только на забранном и остаётся зелёной
        assert await cells.nth(0).locator(".gift-mark").inner_text() == "✔"
        assert await cells.nth(2).locator(".gift-mark").count() == 0
        mark = hue(
            await cells.nth(0).locator(".gift-mark").evaluate(
                "node => getComputedStyle(node).backgroundColor"
            )
        )
        assert mark[1] > mark[0] and mark[1] > mark[2], f"галочка не зелёная: {mark}"
        await browser.close()


async def test_the_day_taken_today_turns_green_too(server):
    """Сегодняшняя забранная — такая же зелёная, как вчерашние.

    Пока награда в руках, клетка синяя; забрали — и она встаёт в общий
    зелёный ряд, а не остаётся выделенной до завтра.
    """
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    card["daily"] = daily_state(days=3, waiting=False)  # всё забрано, включая сегодня

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        await page.wait_for_selector("#daily-veil:not(.hidden)")

        cells = page.locator("#daily-ladder .gift")
        today = cells.nth(2)
        assert "done" in await today.get_attribute("class")
        assert "ready" not in await today.get_attribute("class")

        colour = await today.evaluate("node => getComputedStyle(node).borderTopColor")
        red, green, blue = [int(one) for one in re.findall(r"\d+", colour)[:3]]
        assert green > red and green > blue, f"сегодняшняя забранная не зелёная: {colour}"
        # и ни одна клетка не осталась синей: забирать нечего
        assert await page.locator("#daily-ladder .gift.ready").count() == 0
        await browser.close()


async def test_a_cell_tells_what_lies_in_it(server):
    """Тридцать значков сами за себя не скажут — клетка отвечает на нажатие."""
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    card["daily"] = daily_state()

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        await page.wait_for_selector("#daily-veil:not(.hidden)")

        # второй день — будни: там лежит рейд-пасс
        await page.locator("#daily-ladder .gift").nth(1).click()
        said = await page.locator("#daily-pick").inner_text()
        assert "2-й день" in said and "Билет в казино" in said

        # последний день месяца — заточка
        await page.locator("#daily-ladder .gift").nth(29).click()
        said = await page.locator("#daily-pick").inner_text()
        assert "30-й день" in said and "заточка" in said.lower()
        await browser.close()


async def test_the_bag_shows_the_pass_wear_and_not_undefined(server):
    """У пропуска в рюкзаке стоит «Износ: 0/1», а у склянки строки нет.

    Пропуск рисует та же карточка, что и оружие, и она печатает износ
    всему, что не пьётся. Ключей износа у склянок не было вовсе — и в
    рюкзаке у талона стояло «Износ: undefined».
    """
    from bot.game.potions import RAID_PASS

    player = make_player()
    player.potions = {RAID_PASS: 2, "heal_small": 1}
    card = build_card(player, TOKEN, viewer_id=player.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        await page.wait_for_selector("#hero:not(.hidden)")
        await page.locator("#tab-bag").click()
        await page.wait_for_selector("#bag:not(.hidden)")

        said = await page.locator("#pass-list .thing").first.inner_text()
        assert "Износ: 0/1" in said
        assert "undefined" not in (await page.locator("#pass-list").inner_text())
        assert "один рейд" in said, "не сказано, на сколько талона хватает"
        # и сколько талонов на руках: износ «0/1» иначе говорил бы, что он один
        assert "В рюкзаке: 2 шт." in said
        # и талон не грозит рассыпаться: он отрабатывает своё, а не ветшает
        assert "рассыплется" not in said

        # у склянки полосы износа нет вовсе
        jar = page.locator("#potion-list .thing").first
        assert await jar.locator(".thing-wear").count() == 0
        await browser.close()


async def test_the_raid_tickets_stand_on_their_own_shelf(server):
    """Билеты лежат своей полкой, а не в стопке эликсиров.

    Приходят они оттуда же, с полки оружейника, и в рюкзаке лежали
    вместе со склянками. Но билет не пьют — его предъявляют на входе, —
    и среди эликсиров он читался как склянка, которую забыли выпить.
    """
    from bot.game.potions import RAID_PASS

    player = make_player()
    player.potions = {RAID_PASS: 1, "heal_small": 2}
    card = build_card(player, TOKEN, viewer_id=player.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "bag")
        await page.wait_for_selector("#pass-box:not(.hidden)")

        head = await page.locator("#pass-box .bag-head").inner_text()
        assert "Билеты на рейд" in head and "· 1" in head

        # На полке билетов — только билет, на полке склянок — только склянка
        assert await page.locator("#pass-list .thing").count() == 1
        assert "Билет" in await page.locator("#pass-list").inner_text()
        assert await page.locator("#potion-list .thing").count() == 1
        assert "Билет" not in await page.locator("#potion-list").inner_text()

        # И подпись под названием — «Билеты», а не «Прочее»: в прочем
        # лежит то, чему не нашлось полки, а у билета полка своя
        assert await page.locator("#pass-list .thing-kind").inner_text() == "Билеты"

        # Полка билетов стоит ниже эликсиров, в том же рюкзаке
        drinks = await page.locator("#potion-box").bounding_box()
        rack = await page.locator("#pass-box").bounding_box()
        assert rack["y"] > drinks["y"]
        await browser.close()


async def test_without_tickets_the_shelf_does_not_show_at_all(server):
    """Пустой полки в рюкзаке нет: она обещала бы билет, которого нет."""
    player = make_player()
    player.potions = {"heal_small": 1}
    card = build_card(player, TOKEN, viewer_id=player.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "bag")
        await page.wait_for_selector("#potion-box:not(.hidden)")

        assert await page.locator("#pass-box").is_hidden()
        await browser.close()


async def test_the_pass_lies_in_the_bag_as_a_ticket(server):
    """Пропуск рисуется билетом, а не квадратом.

    Пропуска перерисовали билетами 1200 на 600: название рейда и
    отрывная часть, прозрачный фон. В квадратной клетке от такого
    билета оставалась бы вырезанная середина — ни названия, ни
    корешка, — и три пропуска выглядели бы одинаковой мутью.
    """
    from bot.game.potions import RAID_PASS

    player = make_player()
    player.potions = {RAID_PASS: 1, "heal_small": 1}
    card = build_card(player, TOKEN, viewer_id=player.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, build_shop(player), images=True
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await page.locator("#tab-bag").click()
        await page.wait_for_selector("#bag:not(.hidden)")
        await page.wait_for_selector("#pass-list .thing-pic.ticket")

        box = page.locator("#pass-list .thing").first
        assert "Билет в казино" in await box.inner_text()
        shape = await box.locator(".thing-pic").evaluate(
            "(one) => { const css = getComputedStyle(one); return {"
            " ratio: one.offsetWidth / one.offsetHeight,"
            " fit: getComputedStyle(one.querySelector('img')).objectFit,"
            " paint: css.backgroundColor }; }"
        )
        assert abs(shape["ratio"] - 2) < 0.05, shape
        # Целиком, а не вырезанной серединой
        assert shape["fit"] == "contain", shape
        # И без плитки под прозрачным фоном билета
        assert shape["paint"] in ("rgba(0, 0, 0, 0)", "transparent"), shape

        # А склянка как лежала квадратом, так и лежит
        jar = page.locator("#potion-list .thing").first.locator(".thing-pic")
        assert await jar.evaluate("(one) => one.offsetWidth / one.offsetHeight") == 1
        await browser.close()


async def test_the_ticket_card_does_not_lie_on_its_own_text(server):
    """Билет не наползает на описание: у него своя раскладка карточки.

    Клетка под картинку — 104 точки и жёсткая. Билет вдвое шире своей
    высоты, и, растянутый до своей ширины, он залезал во вторую колонку
    прямо поверх слов. Поэтому у билета своя раскладка: половина
    карточки под картинку, половина под текст — во всю ширину он
    занимал пол-экрана ради одной строки описания.
    """
    from bot.game.potions import RAID_PASS

    player = make_player()
    player.potions = {RAID_PASS: 1, "heal_small": 1}
    card = build_card(player, TOKEN, viewer_id=player.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, build_shop(player), images=True
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await page.locator("#tab-bag").click()
        await page.wait_for_selector("#bag:not(.hidden)")
        await page.wait_for_selector("#pass-list .thing.ticket")
        await page.set_viewport_size({"width": 390, "height": 900})
        await page.wait_for_timeout(60)

        over = await page.evaluate("""() => {
          const card = document.querySelector('#pass-list .thing.ticket');
          const box = card.getBoundingClientRect();
          const pic = card.querySelector('.thing-pic').getBoundingClientRect();
          const body = card.querySelector('.thing-body').getBoundingClientRect();
          return { gap: body.left - pic.right, share: pic.width / box.width,
                   ratio: pic.width / pic.height };
        }""")
        assert over["gap"] >= 0, "картинка лежит на тексте"
        # Половина карточки, а не вся её ширина: вторая половина — слова
        assert 0.4 <= over["share"] <= 0.55, over
        assert abs(over["ratio"] - 2) < 0.05, over

        # И описание короткое: про рейд, и больше ничего
        said = await page.locator("#pass-list .thing.ticket").first.inner_text()
        assert "Билет позволит вам участвовать в рейде" in said
        assert "печатью" not in said and "талон" not in said
        await browser.close()


async def test_the_daily_grid_shows_the_whole_ticket(server):
    """В календаре билет виден целиком, а не вырезанной серединой."""
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    card["daily"] = daily_state()

    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, build_shop(player), images=True
        )
        await page.wait_for_selector("#daily-veil:not(.hidden)")
        await page.wait_for_selector(".gift-pic")

        fits = await page.evaluate(
            "() => [...document.querySelectorAll('.gift-pic.wide')]"
            ".map((one) => getComputedStyle(one).objectFit)"
        )
        assert fits, "ни одного билета в календаре"
        assert set(fits) == {"contain"}, fits
        # А у обычных подарков клетка по-прежнему закрыта картинкой
        rest = await page.evaluate(
            "() => [...document.querySelectorAll('.gift-pic:not(.wide)')]"
            ".map((one) => getComputedStyle(one).objectFit)"
        )
        assert set(rest) <= {"cover"}, rest
        await browser.close()


async def test_a_gift_cell_shows_the_thing_itself(server):
    """Где лежит вещь — там её картинка, а где кредиты — значок.

    «🧪» на все склянки разом не говорит, какая именно ждёт. Картинка
    берётся от кода вещи — та же, что потом окажется в рюкзаке.
    """
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    card["daily"] = daily_state()

    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, build_shop(player), images=True
        )
        await page.wait_for_selector("#daily-veil:not(.hidden)")

        cells = page.locator("#daily-ladder .gift")
        # первый день — кредиты: вещи нет, стоит значок
        assert await cells.nth(0).locator(".gift-pic").count() == 0
        assert await cells.nth(0).locator(".gift-icon").inner_text() == "💰"

        # третий — эликсир восстановления: тут картинка вместо значка
        potion = cells.nth(2)
        assert "has-pic" in await potion.get_attribute("class")
        assert "potions/heal_small" in await potion.locator(".gift-pic").get_attribute(
            "src"
        )
        assert await potion.locator(".gift-icon").is_hidden(), "значок под картинкой"

        # последний день — заточка, и она из другой папки
        stone = cells.nth(29)
        assert "items/sharpen_weapon_1" in await stone.locator(
            ".gift-pic"
        ).get_attribute("src")
        await browser.close()


async def test_every_cell_looks_the_same_whatever_lies_in_it(server):
    """Клетка с мешком денег и клетка с вещью — одной масти.

    Фон у картинок инвентаря залит одним цветом, и клетка с кредитами
    красится им же. Номер дня у всех в левом верхнем углу: иначе в ряду
    мешок сидел бы по центру, а склянка — в углу, и ряд разъезжался бы.
    """
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    card["daily"] = daily_state()

    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, build_shop(player), images=True
        )
        await page.wait_for_selector("#daily-veil:not(.hidden)")

        cells = page.locator("#daily-ladder .gift")
        money = cells.nth(0)  # первый день — кредиты
        thing = cells.nth(2)  # третий — склянка
        assert await money.locator(".gift-pic").count() == 0
        assert await thing.locator(".gift-pic").count() == 1

        # Фон — тот самый, что залит в картинках инвентаря
        back = await money.evaluate("node => getComputedStyle(node).backgroundColor")
        assert back == "rgb(96, 101, 107)", f"фон клетки с кредитами чужой: {back}"
        assert back == await thing.evaluate(
            "node => getComputedStyle(node).backgroundColor"
        )

        # Номер дня у обеих — в левом верхнем углу, на одной высоте от края
        def corner(cell):
            return cell.evaluate(
                "node => {"
                "  const box = node.getBoundingClientRect();"
                "  const day = node.querySelector('.gift-day').getBoundingClientRect();"
                "  return [Math.round(day.x - box.x), Math.round(day.y - box.y)];"
                "}"
            )

        assert await corner(money) == await corner(thing)
        # и это действительно угол, а не середина
        left, top = await corner(money)
        box = await money.bounding_box()
        assert left < box["width"] / 3 and top < box["height"] / 3
        await browser.close()


async def test_the_picture_fills_the_cell_and_leaves_the_marks_visible(server):
    """Картинка занимает клетку целиком, но день и галочку не прячет."""
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    card["daily"] = daily_state(days=3, waiting=True)
    card["daily"]["ladder"][2].update(done=True, ready=False)

    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, build_shop(player), images=True
        )
        await page.wait_for_selector("#daily-veil:not(.hidden)")

        cell = page.locator("#daily-ladder .gift").nth(2)
        box = await cell.bounding_box()
        pic = await cell.locator(".gift-pic").bounding_box()

        # картинка кроет клетку, а не жмётся значком в середине
        assert pic["width"] >= box["width"] - 3
        assert pic["height"] >= box["height"] - 3

        # номер дня читается поверх неё, а не спрятан под ней
        assert await cell.locator(".gift-day").is_visible()
        day = await cell.locator(".gift-day").bounding_box()
        assert day["x"] >= box["x"] - 1 and day["y"] >= box["y"] - 1

        # и зелёная галочка забранного дня не срезана краем клетки
        mark = cell.locator(".gift-mark")
        assert await mark.is_visible(), "галочку съела клетка с картинкой"
        spot = await mark.bounding_box()
        assert spot["width"] > 5 and spot["height"] > 5
        await browser.close()


async def test_a_missing_picture_falls_back_to_the_icon(server):
    """Не доехал файл — в клетке остаётся значок, а не дыра."""
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    card["daily"] = daily_state()
    for step in card["daily"]["ladder"]:
        if step["image"]:
            step["image"] = "https://example.invalid/нет-такого.jpeg"

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        await page.wait_for_selector("#daily-veil:not(.hidden)")

        cell = page.locator("#daily-ladder .gift").nth(2)
        # ждём, пока картинка сдастся и клетка вернётся к значку
        await page.wait_for_selector("#daily-ladder .gift:nth-child(3):not(.has-pic)")

        assert await cell.locator(".gift-pic").count() == 0
        assert await cell.locator(".gift-icon").is_visible()
        assert await cell.locator(".gift-icon").inner_text() == "🧪"
        await browser.close()


async def test_the_profile_buttons_are_dressed_alike(server):
    """«Характеристики», «Квесты», «Документы» и «Награды» — одна кнопка.

    Сверяем не класс, а посчитанные браузером цвета и размеры: класс можно
    поставить один, а перекрыть его тремя разными правилами. Кнопка
    выбранного раздела горит, поэтому сравниваем невыбранные между собой.
    """
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    card["daily"] = daily_state(days=2, waiting=False, fresh=False)
    card["documents"] = [make_policy()]

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        await page.wait_for_selector("#hero-tabs .hero-act")

        acts = page.locator("#hero-tabs .hero-act")
        assert await acts.count() == 4, "четыре кнопки в два этажа"

        def looks(one):
            return one.evaluate(
                "node => {"
                "  const style = getComputedStyle(node);"
                "  return {"
                "    back: style.backgroundColor,"
                "    ink: style.color,"
                "    edge: style.borderTopColor,"
                "    width: style.borderTopWidth,"
                "    round: style.borderTopLeftRadius,"
                "    size: style.fontSize,"
                "    weight: style.fontWeight,"
                "    padY: style.paddingTop,"
                "    padX: style.paddingLeft,"
                "  };"
                "}"
            )

        # Невыбранные две — «Документы» и «Награды»
        papers = await looks(acts.nth(2))
        daily = await looks(acts.nth(3))
        assert papers == daily, f"кнопки разной одежды: {papers} против {daily}"

        # И ширина одна: ряд делится ровно, а не по длине надписи
        widths = await acts.evaluate_all(
            "boxes => boxes.map(box => Math.round(box.getBoundingClientRect().width))"
        )
        assert max(widths) - min(widths) <= 1, f"кнопки разной ширины: {widths}"

        # Четвёртая кнопка в один ряд не встаёт: на четверть телефона
        # «Характеристики» обрезались бы многоточием, и ряд складывается
        # в два этажа по две — ни одно слово не обрублено
        assert "folded" in await page.locator("#hero-tabs").get_attribute("class")
        cut = await acts.evaluate_all(
            "boxes => boxes.map(box => {"
            "  const text = box.querySelector('.hero-act-text');"
            "  return text.scrollWidth > text.clientWidth + 1;"
            "})"
        )
        assert cut == [False, False, False, False], "надпись обрезана"
        await browser.close()


async def test_the_chosen_section_is_the_only_lit_button(server):
    """Выбранный раздел горит, а «Награды» — окно, и гореть ей нечем."""
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    card["daily"] = daily_state(days=2, waiting=False, fresh=False)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        await page.wait_for_selector("#hero-tabs .hero-act")

        lit = await page.locator("#hero-tabs .hero-act.on").all_inner_texts()
        assert len(lit) == 1 and "Характеристики" in lit[0]

        await page.locator("#hero-tabs .hero-act", has_text="Документы").click()
        lit = await page.locator("#hero-tabs .hero-act.on").all_inner_texts()
        assert len(lit) == 1 and "Документы" in lit[0]

        # Награды нажали — ряд не поменялся, открылось окно
        await page.locator("#hero-daily").click()
        await page.wait_for_selector("#daily-veil:not(.hidden)")
        lit = await page.locator("#hero-tabs .hero-act.on").all_inner_texts()
        assert len(lit) == 1 and "Документы" in lit[0]
        await browser.close()


async def test_a_waiting_reward_lights_up_the_icon_by_the_rating(server):
    """Есть что забрать — значок с подарком, забрали — потухший.

    Состояний два, и решает их сервер: картинок две, и выбирать между
    ними на стороне страницы нечем — про входы в клуб она не знает.
    """
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    card["daily"] = daily_state(days=2, waiting=True, fresh=False)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        await page.wait_for_selector("#hero-daily:not(.hidden)")

        gate = page.locator("#hero-daily")
        assert "taken" not in await gate.get_attribute("class")
        src = await page.locator("#hero-daily-pic").get_attribute("src")
        assert src.endswith("/daily_rewards/daily_reward_claim.webp"), src
        await browser.close()


async def test_a_taken_reward_dims_the_icon_but_keeps_it_in_place(server):
    """Забранная награда значок не убирает: иначе ряд прыгал бы."""
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    card["daily"] = daily_state(days=2, waiting=False, fresh=False)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        await page.wait_for_selector("#hero-daily:not(.hidden)")

        gate = page.locator("#hero-daily")
        assert await gate.is_visible()
        assert "taken" in await gate.get_attribute("class")
        src = await page.locator("#hero-daily-pic").get_attribute("src")
        assert src.endswith("/daily_rewards/daily_reward_claimed.webp"), src
        await browser.close()


async def test_the_rating_keeps_four_fifths_of_the_row(server):
    """Рейтинг занимает ряд, значок — пятую его часть.

    Доли считает flex от остатка после зазора, и проверяем мы их на
    настоящей ширине экрана, а не в коде стилей: ряд должен держать
    пропорцию, а не отдельно взятое правило.
    """
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    card["daily"] = daily_state(days=2, waiting=True, fresh=False)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        await page.wait_for_selector("#hero-daily:not(.hidden)")

        rating = await page.locator("#hero-rating").bounding_box()
        gate = await page.locator("#hero-daily").bounding_box()
        share = gate["width"] / (rating["width"] + gate["width"])
        assert 0.17 < share < 0.23, share
        # И стоят они в одной строке, а не друг под другом
        assert abs(rating["y"] - gate["y"]) < 2, (rating, gate)
        await browser.close()


async def test_another_fighter_card_has_no_reward_icon(server):
    """Чужие входы в клуб — не наше дело, и забрать за соседа нечего."""
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id + 1)
    card["daily"] = daily_state(days=2, waiting=True, fresh=False)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        await page.wait_for_selector("#hero:not(.hidden)")

        assert await page.locator("#hero-daily").is_hidden()
        await browser.close()


async def test_without_a_calendar_the_icon_is_not_shown_at_all(server):
    """Значок без содержимого — обещание, которого не будет."""
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    card.pop("daily", None)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        await page.wait_for_selector("#hero-tabs .hero-act")

        assert await page.locator("#hero-daily").is_hidden()
        # А разделы стоят все четыре: они от календаря не зависят
        assert await page.locator("#hero-tabs .hero-act").count() == 4
        await browser.close()


async def test_the_reward_icon_opens_the_calendar_on_demand(server):
    """Значок открывает окно, когда игрок сам захочет."""
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    # окно само не всплывает: день засчитан, забирать нечего
    card["daily"] = daily_state(days=2, waiting=False, fresh=False)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        await page.wait_for_selector("#hero:not(.hidden)")
        assert await page.locator("#daily-veil").is_hidden()

        gate = page.locator("#hero-daily")
        assert await gate.is_visible()
        # Среди разделов его больше нет: он не раздел, а окно
        said = await page.locator("#hero-tabs .hero-act").all_inner_texts()
        assert not any("Награды" in one for one in said), said

        await gate.click()

        await page.wait_for_selector("#daily-veil:not(.hidden)")
        assert await page.locator("#daily-ladder .gift").count() == 30
        await browser.close()


async def test_the_word_stands_in_until_the_icon_arrives(server):
    """Картинка не приехала — на кнопке слово, и вход на месте.

    За значком лежит настоящая награда, и терять вход в календарь
    из-за бакета, который не ответил, нельзя. То же правило, что у
    медали призёра: не приехала — остаётся подпись.
    """
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    card["daily"] = daily_state(days=2, waiting=False, fresh=False)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        # Бакета в тестах нет, картинка не доедет — значит, слово
        await page.wait_for_selector("#hero-daily:not(.hidden)")
        assert "Награды" in await page.locator("#hero-daily").inner_text()

        await page.locator("#hero-daily").click()
        await page.wait_for_selector("#daily-veil:not(.hidden)")
        await browser.close()


def squad_state(rows: int = 2) -> dict:
    """Отряд так, как его отдаёт сервер."""
    people = [
        {
            "id": -100 - number,
            "name": ["Марко Отмычка", "Дэн Кирпич", "Тео Сквозняк"][number],
            "level": 3 + number,
            "stars": 1 + number,
            "face": f"https://example.invalid/npc_male_0{number + 1}.png",
            "fclass": ["warrior", "tank", "assassin"][number],
            "class_title": ["Воин", "Танк", "Ассасин"][number],
            "class_emoji": ["⚔️", "🛡️", "🗡️"][number],
            "hp": 80,
            "max_hp": 100,
            "state": "hospital" if number == 1 else "free",
            "state_text": "В больнице" if number == 1 else "Свободен",
            "spot": "",
            "in_party": False,
        }
        for number in range(rows)
    ]
    return {"rows": people, "limit": 6, "note": "" if people else SQUAD_EMPTY}


async def test_the_squad_lists_its_fighters_with_class_and_stars(server):
    """Боец строкой: лицо, имя с уровнем, класс и где он сейчас."""
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, build_shop(player), squad=squad_state(3)
        )
        await page.locator("#hero-tabs .hero-act", has_text="Отряды").click()
        await page.wait_for_selector(".squad-row")

        assert await page.locator("#squad-count").inner_text() == "3 из 6"
        said = await page.locator(".squad-row .squad-name").all_inner_texts()
        assert said == ["Марко Отмычка [3]", "Дэн Кирпич [4]", "Тео Сквозняк [5]"]
        # Звёздность рядом значков, а не числом: три звезды — ⭐⭐⭐
        stars = await page.locator(".squad-row .squad-stars").all_inner_texts()
        assert stars == ["⭐", "⭐⭐", "⭐⭐⭐"]
        # Лежачего видно по самой строке, а не по подписи в ней
        hurt = page.locator(".squad-row.hurt")
        assert await hurt.count() == 1
        assert "В больнице" in await hurt.inner_text()
        await browser.close()


async def test_the_stars_are_drawn_one_by_one_and_never_empty(server):
    """Звёздность — ряд значков по числу звёзд, без пустых.

    Значка пустой звезды в наборе нет, и рисовать её чем-то похожим
    значило бы выдумать знак, которого игрок больше нигде не встретит.
    Поэтому у пятизвёздного пять штук, а у однозвёздного одна — и
    звёздность читается по длине ряда.
    """
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    rows = squad_state(3)
    rows["rows"][0]["stars"] = 5
    rows["rows"][1]["stars"] = 1

    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, build_shop(player), squad=rows
        )
        await page.locator("#hero-tabs .hero-act", has_text="Отряды").click()
        await page.wait_for_selector(".squad-row")

        stars = await page.locator(".squad-row .squad-stars").all_inner_texts()
        assert stars[0] == "⭐⭐⭐⭐⭐" and stars[1] == "⭐"
        # Ни одного числа рядом со звёздами
        assert not any(ch.isdigit() for ch in "".join(stars)), stars

        # Длинное имя уступает звёздам место, а не наоборот: ряд целый
        long = page.locator(".squad-row").first
        cut = await long.locator(".squad-stars").evaluate(
            "node => node.scrollWidth > node.clientWidth + 1"
        )
        assert not cut, "ряд звёзд обрезан"
        await browser.close()


async def test_a_fighter_without_a_face_keeps_his_class_mark(server):
    """Картинка не приехала — остаётся значок класса, а не пустая рамка."""
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, build_shop(player), squad=squad_state(1)
        )
        await page.locator("#hero-tabs .hero-act", has_text="Отряды").click()
        await page.wait_for_selector(".squad-row")
        # Адреса из стенда не отвечают: картинка упадёт сама
        await page.wait_for_selector(".squad-face.emoji")
        assert await page.locator(".squad-face.emoji").inner_text() == "⚔️"
        await browser.close()


async def test_the_fighter_card_offers_to_take_him_to_a_fight(server):
    """Кнопка выбора спутника стоит в карточке бойца, пока он свободен."""
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        await page.wait_for_selector("#hero:not(.hidden)")

        async def labels(state: str, in_party: bool) -> list[str]:
            return await page.evaluate(
                """([state, inParty]) => {
                    const row = fighterActions({
                        user_id: -100, name: "Громила",
                        state: state, in_party: inParty,
                    });
                    return [...row.querySelectorAll("button")]
                        .map((one) => one.textContent.trim());
                }""",
                [state, in_party],
            )

        assert await labels("free", False) == ["Взять в бой", "Уволить"]
        # Взятого предлагают оставить дома — той же кнопкой
        assert await labels("free", True) == ["Оставить дома", "Уволить"]
        # Занятому выбирать нечего: он на точке или в больнице
        assert await labels("hospital", False) == [
            "Забрать из больницы", "Уволить"
        ]
        assert await labels("spot", False) == ["Уволить"]
        await browser.close()


async def test_the_squad_list_marks_who_goes_to_a_fight(server):
    """Кто идёт в бой — видно из списка, а не только из карточки."""
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    state = squad_state(rows=2)
    state["rows"][0]["in_party"] = True

    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, build_shop(player), squad=state
        )
        await page.wait_for_selector("#hero-tabs .hero-act")
        await page.locator("#hero-tabs .hero-act", has_text="Отряды").click()
        await page.wait_for_selector(".squad-row")

        said = await page.locator(".squad-said").all_inner_texts()
        assert "Идёт в бой" in said[0], said
        assert "Свободен" in said[1] or "В больнице" in said[1], said
        # И сколько их всего — в счётчике отряда, чтобы не считать строки
        count = await page.locator("#squad-count").inner_text()
        assert "в бой идут 1" in count, count
        await browser.close()


def hire_state(credits: int = 1_200, squad: int = 1, rolls: int = 6) -> dict:
    """Витрина найма так, как её отдаёт школа."""
    return {
        "cards": [
            {
                "slot": number,
                "name": ["Марко Отмычка", "Дэн Кирпич", "Тео Сквозняк"][number],
                "stars": [1, 4, 2][number],
                "price": [300, 450, 350][number],
                "face": f"https://example.invalid/{number}.png",
                "fclass": ["warrior", "tank", "assassin"][number],
                "class_title": ["Воин", "Танк", "Ассасин"][number],
                "class_emoji": ["⚔️", "🛡️", "🗡️"][number],
                "taken": number == 2,
            }
            for number in range(3)
        ],
        "squad": squad,
        "limit": 6,
        "rolls_left": rolls,
        "roll_price": 100,
        "credits": credits,
        "note": "Все кандидаты приходят первого уровня.",
    }


EMPTY_DOJO = {
    "known": [], "deeds": [], "shelf": [], "ready": [], "started": None,
    "costs": [], "slots": 4, "note": "", "said": "",
}


async def open_hire(pw, server, hire=None, credits=1_200):
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    browser, page = await open_page(
        pw, server, card, build_shop(player),
        dojo=EMPTY_DOJO, hire=hire or hire_state(credits=credits),
    )
    await page.evaluate("() => { showTab('dojo'); loadDojo(); }")
    await page.wait_for_selector("#dojo-tabs .chip")
    await page.locator("#dojo-tabs .chip", has_text="Найм бойцов").click()
    await page.wait_for_selector(".recruit")
    return browser, page


async def test_the_school_shows_three_candidates_with_stars_and_prices(server):
    """Трое на неделю: лицо, класс, звёзды и цена по звёздам."""
    async with async_playwright() as pw:
        browser, page = await open_hire(pw, server)

        names = await page.locator(".recruit-name").all_inner_texts()
        assert names == ["Марко Отмычка", "Дэн Кирпич", "Тео Сквозняк"]
        said = await page.locator(".recruit-said").first.inner_text()
        assert "Воин" in said and said.endswith("⭐")
        # У четырёхзвёздного ряд длиннее — по нему звёздность и читают
        four = await page.locator(".recruit-said").nth(1).inner_text()
        assert four.endswith("⭐⭐⭐⭐")
        prices = await page.locator(".recruit .btn").all_inner_texts()
        assert [one.strip() for one in prices[:2]] == [
            "300 💰 нанять", "450 💰 нанять"
        ]
        await browser.close()


async def test_the_school_wears_the_fight_club_look(server):
    """Школа переключается дорожкой и жмётся кнопками клуба.

    Переключатель разделов в городе один — сегментированная дорожка;
    россыпь пузырьков рядом с ней читалась бы как другой орган
    управления, хотя делает ровно то же.
    """
    async with async_playwright() as pw:
        browser, page = await open_hire(pw, server)

        tabs = await page.locator("#dojo-tabs").get_attribute("class")
        assert "segments" in tabs, tabs
        said = await page.locator("#dojo-tabs .chip").all_inner_texts()
        assert [one.strip() for one in said] == [
            "Ваши приёмы", "Обучение", "Найм бойцов", "Трансферы",
        ]
        # Выбран ровно один раздел
        assert await page.locator("#dojo-tabs .chip.on").count() == 1

        # Кнопка найма — в стиле клуба, а не обычная
        hire = page.locator(".recruit .btn").first
        assert "neon" in await hire.get_attribute("class")
        # И надпись на ней не обрезана: ширину держит сама кнопка
        cut = await hire.evaluate(
            "node => node.scrollWidth > node.clientWidth + 1"
        )
        assert not cut, "надпись на кнопке найма обрезана"
        await browser.close()


async def test_a_hired_candidate_stays_on_the_shelf_but_dimmed(server):
    """Купленного не убирают, а гасят: видно, кого уже взяли."""
    async with async_playwright() as pw:
        browser, page = await open_hire(pw, server)

        taken = page.locator(".recruit.taken")
        assert await taken.count() == 1
        assert "Уже в твоём отряде" in await taken.inner_text()
        # И кнопки на нём нет: нанимать второй раз нечего
        assert await taken.locator(".btn").count() == 0
        await browser.close()


async def test_an_empty_purse_leaves_the_hire_buttons_dead(server):
    """Денег нет — кнопка не нажимается, но цена на ней видна."""
    async with async_playwright() as pw:
        browser, page = await open_hire(pw, server, credits=100)

        buttons = page.locator(".recruit .btn")
        assert await buttons.count() == 2
        for number in range(2):
            assert await buttons.nth(number).is_disabled()
        await browser.close()


async def test_a_full_squad_closes_the_hire_buttons(server):
    """Шесть в отряде — нанимать некуда, и это видно до нажатия."""
    async with async_playwright() as pw:
        browser, page = await open_hire(
            pw, server, hire=hire_state(credits=10_000, squad=6)
        )

        assert "отряд 6 из 6" in await page.locator(".shelf-head").inner_text()
        buttons = page.locator(".recruit .btn")
        for number in range(await buttons.count()):
            assert await buttons.nth(number).is_disabled()
        await browser.close()


async def test_the_reroll_says_its_price_and_what_is_left(server):
    """Пересмотр — вторичной кнопкой с ценой и остатком под ней."""
    async with async_playwright() as pw:
        browser, page = await open_hire(pw, server)

        foot = page.locator(".shelf-foot")
        assert "Посмотреть других · 100 💰" in await foot.inner_text()
        assert "Пересмотров на этой неделе: 6" in await foot.inner_text()
        await browser.close()


async def test_the_last_reroll_closes_the_button_until_monday(server):
    """Восемь пересмотров позади — кнопка говорит, что всё."""
    async with async_playwright() as pw:
        browser, page = await open_hire(
            pw, server, hire=hire_state(credits=10_000, rolls=0)
        )

        foot = page.locator(".shelf-foot .btn")
        assert "Пересмотры кончились" in await foot.inner_text()
        assert await foot.is_disabled()
        await browser.close()


# ---------- трансферы: четвёртая вкладка школы ----------
#
# На рынке три полки, и путаница между ними дороже любой вёрстки: своё
# предложение, принятое как чужое, уводит бойца не туда. Поэтому
# проверки тут в основном про то, кто где нарисован и какая кнопка под
# какой строкой.


def lot_face(npc_id: int, name: str, level: int = 4, stars: int = 3) -> dict:
    """Боец строкой рынка — так, как его отдаёт школа."""
    return {
        "id": npc_id,
        "name": name,
        "level": level,
        "stars": stars,
        "face": f"https://example.invalid/{npc_id}.png",
        "class_title": "Танк",
        "class_emoji": "🛡️",
    }


def transfers_state(**kwargs) -> dict:
    """Рынок так, как его отдаёт школа."""
    body = {
        "lots": [],
        "mine": [],
        "offers": [],
        "free": [],
        "squad": 1,
        "limit": 6,
        "credits": 5_000,
        "min_price": 100,
        "max_price": 1_000_000,
        "note": "Боец уходит без вещей.",
    }
    body.update(kwargs)
    return body


async def open_transfers(pw, server, transfers=None):
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    browser, page = await open_page(
        pw, server, card, build_shop(player),
        dojo=EMPTY_DOJO, hire=hire_state(), transfers=transfers or transfers_state(),
    )
    await page.evaluate("() => { showTab('dojo'); loadDojo(); }")
    await page.wait_for_selector("#dojo-tabs .chip")
    await page.locator("#dojo-tabs .chip", has_text="Трансферы").click()
    await page.wait_for_selector("#dojo-body .shelf")
    return browser, page


async def test_the_school_has_a_transfer_tab_next_to_the_shelf(server):
    """Трансферы — четвёртая дорожка школы, рядом с наймом."""
    async with async_playwright() as pw:
        browser, page = await open_transfers(pw, server)

        said = await page.locator("#dojo-tabs .chip").all_inner_texts()
        assert [one.strip() for one in said] == [
            "Ваши приёмы", "Обучение", "Найм бойцов", "Трансферы",
        ], said
        heads = await page.locator("#dojo-body .shelf-head").all_inner_texts()
        assert "Выставить своего бойца" in heads[0]
        await browser.close()


async def test_an_empty_market_says_so_instead_of_showing_nothing(server):
    """Никого не продают — об этом пишут словами."""
    async with async_playwright() as pw:
        browser, page = await open_transfers(pw, server)

        body = await page.locator("#dojo-body").inner_text()
        assert "Сейчас никого не продают" in body, body
        # И выставлять некого: свободных бойцов нет
        assert "Свободных бойцов нет" in body, body
        await browser.close()


async def test_a_lot_shows_its_fighter_its_owner_and_its_price(server):
    """Чужой лот: лицо, класс, уровень, звёзды, хозяин и цена на кнопке."""
    lot = dict(lot_face(-101, "Громила"), price=700, owner="Марла",
               owner_id=43, can_buy=True, why="")
    async with async_playwright() as pw:
        browser, page = await open_transfers(
            pw, server, transfers_state(lots=[lot])
        )

        said = await page.locator(".recruit-said").first.inner_text()
        assert "Танк" in said and "4 ур." in said and said.endswith("⭐⭐⭐")
        body = await page.locator(".recruit").first.inner_text()
        assert "Хозяин: Марла" in body, body
        buy = page.locator(".recruit .btn", has_text="купить").first
        assert "700 💰 купить" in await buy.inner_text()
        await browser.close()


async def test_a_lot_out_of_reach_says_why_on_a_dead_button(server):
    """Нельзя — кнопка погашена, а причина написана рядом."""
    lot = dict(lot_face(-101, "Громила", level=9), price=700, owner="Марла",
               owner_id=43, can_buy=False, why="Он 9 уровня, а ты 4.")
    async with async_playwright() as pw:
        browser, page = await open_transfers(
            pw, server, transfers_state(lots=[lot])
        )

        buy = page.locator(".recruit .btn", has_text="купить").first
        assert await buy.is_disabled()
        # Причина — строкой под кнопкой: подсказку на погасшей кнопке
        # не нажать, и объяснение осталось бы ненайденным
        body = await page.locator(".recruit").first.inner_text()
        assert "Он 9 уровня, а ты 4." in body, body
        await browser.close()


async def test_my_lot_stands_apart_with_its_offers_under_it(server):
    """Свой лот — своя полка, и предложения приписаны под ним."""
    mine = dict(lot_face(-101, "Громила"), price=700, owner="Тайлер",
                owner_id=42, bids=[
                    {"id": 7, "buyer": "Марла",
                     "give": lot_face(-202, "Тихий", level=3, stars=2),
                     "extra": 150},
                ])
    async with async_playwright() as pw:
        browser, page = await open_transfers(
            pw, server, transfers_state(mine=[mine])
        )

        heads = await page.locator("#dojo-body .shelf-head").all_inner_texts()
        assert "Мои лоты" in heads[1]
        bid = page.locator(".recruit.bid")
        said = await bid.inner_text()
        assert "Марла" in said and "Тихий" in said and "150 💰" in said, said
        buttons = await bid.locator(".btn").all_inner_texts()
        assert [one.strip() for one in buttons] == ["Принять", "Отклонить"]
        await browser.close()


async def test_a_money_only_offer_reads_as_money(server):
    """Без бойца в обмене пишут только сумму, а не пустое место."""
    mine = dict(lot_face(-101, "Громила"), price=700, owner="Тайлер",
                owner_id=42, bids=[
                    {"id": 7, "buyer": "Марла", "give": None, "extra": 900},
                ])
    async with async_playwright() as pw:
        browser, page = await open_transfers(
            pw, server, transfers_state(mine=[mine])
        )

        said = await page.locator(".recruit.bid .recruit-said").inner_text()
        assert said.strip() == "900 💰", said
        await browser.close()


async def test_my_own_offers_can_be_taken_back(server):
    """Своё предложение видно и отзывается одной кнопкой."""
    offer = {
        "id": 7,
        "lot": lot_face(-101, "Громила"),
        "give": lot_face(-202, "Тихий"),
        "extra": 150,
    }
    async with async_playwright() as pw:
        browser, page = await open_transfers(
            pw, server, transfers_state(offers=[offer])
        )

        heads = await page.locator("#dojo-body .shelf-head").all_inner_texts()
        assert "Мои предложения" in heads[1]
        body = await page.locator("#dojo-body").inner_text()
        assert "Предложено: Тихий и 150 💰" in body, body
        assert await page.locator(".btn", has_text="Отозвать").count() == 1
        await browser.close()


async def test_listing_a_fighter_needs_a_name_and_a_price(server):
    """Кнопка «Выставить» оживает, когда выбран боец и назначена цена."""
    async with async_playwright() as pw:
        browser, page = await open_transfers(
            pw, server, transfers_state(free=[lot_face(-101, "Громила")])
        )

        put = page.locator(".btn", has_text="Выставить на рынок")
        assert await put.is_disabled()
        await page.locator("#market-who .chip", has_text="Громила").click()
        assert await put.is_disabled()  # бойца выбрали, цены нет
        await page.fill("#market-price", "700")
        await page.dispatch_event("#market-price", "input")
        assert not await put.is_disabled()
        await browser.close()


async def test_listing_sends_the_fighter_and_the_price(server):
    """Нажатие доносит до школы, кого выставили и за сколько."""
    heard = []

    async with async_playwright() as pw:
        browser, page = await open_transfers(
            pw, server, transfers_state(free=[lot_face(-101, "Громила")])
        )
        async def catch(route):
            if route.request.method == "POST":
                heard.append(route.request.post_data_json)
            await route.fulfill(
                status=200, content_type="application/json",
                body=json.dumps(transfers_state(said="Готово")),
            )

        await page.route("**/api/transfers", catch)

        await page.locator("#market-who .chip", has_text="Громила").click()
        await page.fill("#market-price", "700")
        await page.dispatch_event("#market-price", "input")
        await page.locator(".btn", has_text="Выставить на рынок").click()
        await page.wait_for_function("() => document.querySelector('#dojo-note')"
                                     ".textContent.includes('Готово')")

        assert heard[0] == {"action": "put_up", "npc": -101, "price": 700}
        await browser.close()


async def test_the_swap_form_opens_under_the_lot_it_belongs_to(server):
    """Форма обмена раскрывается под своим лотом и прячется обратно."""
    lot = dict(lot_face(-101, "Громила"), price=700, owner="Марла",
               owner_id=43, can_buy=True, why="")
    async with async_playwright() as pw:
        browser, page = await open_transfers(
            pw, server, transfers_state(lots=[lot], free=[lot_face(-202, "Тихий")])
        )

        assert await page.locator("#market-swap").count() == 0
        await page.locator(".btn", has_text="Предложить обмен").click()
        await page.wait_for_selector("#market-swap")
        chips = await page.locator("#market-swap .chip").all_inner_texts()
        assert [one.strip() for one in chips] == ["Только деньги", "Тихий · 4 ур."]
        # Та же кнопка закрывает её: открытая форма — это выбор, а не шаг
        await page.locator(".btn", has_text="Не менять").click()
        await page.wait_for_selector("#market-swap", state="detached")
        await browser.close()


async def test_an_empty_swap_cannot_be_sent(server):
    """Ни бойца, ни денег — предложение не отправляют."""
    lot = dict(lot_face(-101, "Громила"), price=700, owner="Марла",
               owner_id=43, can_buy=True, why="")
    async with async_playwright() as pw:
        browser, page = await open_transfers(
            pw, server, transfers_state(lots=[lot], free=[lot_face(-202, "Тихий")])
        )
        await page.locator(".btn", has_text="Предложить обмен").click()
        await page.wait_for_selector("#market-swap")

        send = page.locator(".btn", has_text="Отправить предложение")
        assert await send.is_disabled()
        await page.fill("#market-extra", "150")
        await page.dispatch_event("#market-extra", "input")
        assert not await send.is_disabled()
        await browser.close()


async def test_a_swap_sends_the_lot_the_fighter_and_the_extra(server):
    """В школу уходят три числа: чей лот, кого отдаём и сколько сверху."""
    heard = []
    lot = dict(lot_face(-101, "Громила"), price=700, owner="Марла",
               owner_id=43, can_buy=True, why="")

    async with async_playwright() as pw:
        browser, page = await open_transfers(
            pw, server, transfers_state(lots=[lot], free=[lot_face(-202, "Тихий")])
        )
        await page.locator(".btn", has_text="Предложить обмен").click()
        await page.wait_for_selector("#market-swap")
        async def catch(route):
            if route.request.method == "POST":
                heard.append(route.request.post_data_json)
            await route.fulfill(
                status=200, content_type="application/json",
                body=json.dumps(transfers_state(said="Отправлено")),
            )

        await page.route("**/api/transfers", catch)

        await page.locator("#market-swap .chip", has_text="Тихий").click()
        await page.fill("#market-extra", "150")
        await page.dispatch_event("#market-extra", "input")
        await page.locator(".btn", has_text="Отправить предложение").click()
        await page.wait_for_function("() => document.querySelector('#dojo-note')"
                                     ".textContent.includes('Отправлено')")

        assert heard[0] == {
            "action": "offer", "npc": -101, "give": -202, "extra": 150,
        }
        # И форма закрылась: предложение уже отправлено
        assert await page.locator("#market-swap").count() == 0
        await browser.close()


async def test_a_market_refusal_comes_back_as_words(server):
    """Отказ школы показывают всплывашкой, а не молчанием."""
    lot = dict(lot_face(-101, "Громила"), price=700, owner="Марла",
               owner_id=43, can_buy=True, why="")
    async with async_playwright() as pw:
        browser, page = await open_transfers(
            pw, server, transfers_state(lots=[lot])
        )
        async def catch(route):
            if route.request.method == "POST":
                await route.fulfill(
                    status=409, content_type="application/json",
                    body=json.dumps({"error": "Этого бойца уже забрали."}),
                )
                return
            await route.fulfill(
                status=200, content_type="application/json",
                body=json.dumps(transfers_state(lots=[lot])),
            )

        await page.route("**/api/transfers", catch)
        said = []
        await page.expose_function("heard", lambda text: said.append(text))
        await page.evaluate(
            "() => { window.popup = (title, text) => { window.heardSaid = true;"
            " heard(text); }; }"
        )

        await page.locator(".btn", has_text="купить").click()
        # Отказ не только говорят: рынок перечитывают — вдруг бойца
        # действительно забрали, и полка уже другая
        await page.wait_for_function(
            "() => window.heardSaid === true", timeout=5_000
        )
        assert said == ["Этого бойца уже забрали."], said
        await browser.close()


async def test_the_squad_section_says_it_is_empty(server):
    """«Отряды» — четвёртый раздел, и пока в нём никого."""
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        await page.wait_for_selector("#hero-tabs .hero-act")

        said = await page.locator("#hero-tabs .hero-act").all_inner_texts()
        assert [one.strip() for one in said] == [
            "Характеристики", "Квесты", "Документы", "Отряды",
        ], said

        await page.locator("#hero-tabs .hero-act", has_text="Отряды").click()
        await page.wait_for_selector("#hero-squad:not(.hidden)")
        # Состав приезжает своим запросом, а раздел показывают сразу:
        # ждём не раздел, а ответ — иначе проверка читает пустую
        # записку в тот миг, пока отряд ещё едет
        await page.wait_for_function(
            "() => (document.getElementById('squad-note') || {}).textContent",
            timeout=5_000,
        )
        body = await page.locator("#hero-squad").inner_text()
        assert "пока нет бойцов" in body, body
        # И горит только он: раздел, а не окно
        lit = await page.locator("#hero-tabs .hero-act.on").all_inner_texts()
        assert len(lit) == 1 and "Отряды" in lit[0]
        await browser.close()


async def test_nothing_to_take_means_no_claim_button(server):
    """Пустой день окно показывает, но забирать не предлагает."""
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    card["daily"] = daily_state(days=2, waiting=False)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        await page.wait_for_selector("#daily-veil:not(.hidden)")

        buttons = await page.locator("#daily-buttons button").all_inner_texts()
        assert [one.strip() for one in buttons] == ["Закрыть"]
        assert "Сегодня награда получена. Приходите завтра." in await page.locator(
            "#daily-note"
        ).inner_text()
        await browser.close()


async def test_an_unclaimed_gift_keeps_the_window_coming_back(server):
    """Не забрал — окно всплывёт снова: невзятое не прячут."""
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    # день уже засчитан раньше (fresh=False), но награда так и ждёт
    card["daily"] = daily_state(fresh=False)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        await page.wait_for_selector("#hero:not(.hidden)")

        assert await page.locator("#daily-veil").is_visible()
        await browser.close()


async def test_a_quiet_day_does_not_nag(server):
    """День засчитан, забирать нечего — окно больше не лезет."""
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    card["daily"] = daily_state(days=2, waiting=False, fresh=False)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        await page.wait_for_selector("#hero:not(.hidden)")

        assert await page.locator("#daily-veil").is_hidden()
        await browser.close()


async def test_taking_the_gift_closes_the_window(server):
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    card["daily"] = daily_state()
    done = json.loads(json.dumps(card))
    done["daily"] = daily_state(waiting=False, fresh=False)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        await page.wait_for_selector("#daily-veil:not(.hidden)")
        await page.route("**/api/daily", lambda route: route.fulfill(
            status=200, content_type="application/json",
            body=json.dumps({
                "card": done,
                "done": {
                    "credits": 0, "potions": ["heal_small"],
                    "rewards": [{"title": "Эликсир восстановления",
                                 "icon": "🧪", "day": 3}],
                },
            }),
        ))
        page.on("dialog", lambda dialog: asyncio.ensure_future(dialog.accept()))

        await page.locator("#daily-buttons button").first.click()

        # Ждём именно скрытия: `wait_for_selector` по умолчанию ждёт
        # видимый элемент и скрытого не дождётся никогда
        await page.wait_for_selector("#daily-veil", state="hidden")
        assert "hidden" in await page.locator("#daily-veil").get_attribute("class")
        await browser.close()


async def test_the_energy_bar_stays_while_the_squad_finishes(server):
    """Ход сделан — шкала остаётся на виду, но нажимать нечего.

    В рейде между нажатием приёма и разменом проходит вся волна. Раньше
    панель после «Вперёд» пропадала целиком, и боец так и не видел, куда
    делась энергия и сработала ли заготовка.
    """
    state = raid_with_wave({"acted": True})
    state["raid"]["abilities"] = tricks_state(energy=9)

    async with async_playwright() as pw:
        browser, page = await open_raid(pw, server, state)

        said = await page.locator("#raid-body").inner_text()
        assert "Ждём остальных" in said

        panel = page.locator("#raid-body .tricks")
        assert await panel.count() == 1, "шкала пропала вместе с кнопками"
        assert "watching" in await panel.get_attribute("class")
        assert "9 / 20" in await panel.inner_text()
        # заготовка видна: по ней и понятно, за что ушла энергия
        assert await panel.locator(".trick.armed").count() == 1

        # но нажать ничего нельзя: приём жмут перед ударом, а не после
        cards = panel.locator(".trick")
        for index in range(await cards.count()):
            assert await cards.nth(index).is_disabled()
        # и обещания «осталось приёмов» тут нет — оно было бы неправдой
        assert "осталось приёмов" not in await panel.inner_text()
        await browser.close()


async def test_the_bar_is_there_between_the_waves_too(server):
    """Отряд переводит дух — шкала всё равно на виду."""
    state = raid_with_wave({"resting": True})
    state["raid"]["abilities"] = tricks_state(energy=12)

    async with async_playwright() as pw:
        browser, page = await open_raid(pw, server, state)

        assert "переводит дух" in await page.locator("#raid-body").inner_text()
        assert await page.locator("#raid-body .tricks").count() == 1
        assert "12 / 20" in await page.locator("#raid-body .tricks").inner_text()
        await browser.close()


async def test_all_four_tricks_fit_in_one_row(server):
    """Четыре приёма обязаны поместиться в строку, не перенесясь."""
    ring = ring_with_duel()
    ring["duel"]["abilities"] = tricks_state(energy=20)
    player = make_player()
    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, build_card(player, TOKEN, viewer_id=player.user_id),
            build_shop(player), fights=ring,
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "club")
        await page.wait_for_selector(".trick")

        tiles = page.locator(".trick")
        assert await tiles.count() == 4
        boxes = [await tiles.nth(i).bounding_box() for i in range(4)]
        # все на одной строке: верхние края совпадают
        assert len({round(box["y"]) for box in boxes}) == 1, "плашки перенеслись"
        # и строка не вылезла за экран
        row = await page.locator(".trick-row").bounding_box()
        assert row["x"] >= -0.5 and row["x"] + row["width"] <= 420.5
        await browser.close()


@pytest.mark.parametrize("count", [1, 2, 3])
async def test_fewer_tricks_stand_in_the_middle(server, count):
    """Меньше четырёх — строка собирается по центру, а не липнет к краю."""
    ring = ring_with_duel()
    ring["duel"]["abilities"] = tricks_state(energy=20, count=count)
    player = make_player()
    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, build_card(player, TOKEN, viewer_id=player.user_id),
            build_shop(player), fights=ring,
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "club")
        await page.wait_for_selector(".trick")

        tiles = page.locator(".trick")
        assert await tiles.count() == count
        row = await page.locator(".trick-row").bounding_box()
        first = await tiles.first.bounding_box()
        last = await tiles.nth(count - 1).bounding_box()
        left = first["x"] - row["x"]
        right = row["x"] + row["width"] - (last["x"] + last["width"])
        assert abs(left - right) <= 1.5, f"поля разъехались: {left} и {right}"
        # и плашки не растянулись на всю ширину
        assert first["width"] <= 92.5
        await browser.close()


async def test_a_trick_tile_is_a_picture_with_a_price_on_it(server):
    """Плашка приёма — картинка и цена на ней, без подписи снизу.

    Подпись занимала столько же места, сколько сам рисунок, а прочесть
    её на телефоне всё равно не выходило: приём узнают по картинке.
    Название осталось в подсказке по долгому нажатию.
    """
    ring = ring_with_duel()
    ring["duel"]["abilities"] = tricks_state(energy=20)
    player = make_player()
    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, build_card(player, TOKEN, viewer_id=player.user_id),
            build_shop(player), fights=ring,
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "club")
        await page.wait_for_selector(".trick")

        tile = page.locator(".trick").first
        assert await tile.locator(".trick-name").count() == 0, "подпись вернулась"
        price = tile.locator(".trick-pic .trick-cost")
        assert await price.count() == 1, "цена не на картинке"
        assert "⚡" in await price.inner_text()
        # У цены своя подложка: на пёстром рисунке цифры иначе тонут
        painted = await price.evaluate(
            "node => getComputedStyle(node).backgroundColor"
        )
        assert painted not in ("rgba(0, 0, 0, 0)", "transparent")
        # А название приёма по-прежнему можно узнать, не нажимая
        hint = await tile.get_attribute("title")
        assert hint.startswith("Сильный удар") and "3 ⚡" in hint
        await browser.close()


async def test_the_energy_bar_stands_under_the_tricks(server):
    """Сначала приёмы, шкала под ними: выбирают по картинке, а не по числу."""
    ring = ring_with_duel()
    ring["duel"]["abilities"] = tricks_state(energy=9)
    player = make_player()
    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, build_card(player, TOKEN, viewer_id=player.user_id),
            build_shop(player), fights=ring,
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "club")
        await page.wait_for_selector(".trick")

        row = await page.locator(".trick-row").bounding_box()
        bar = await page.locator(".energy").bounding_box()
        assert bar["y"] >= row["y"] + row["height"] - 0.5
        await browser.close()


async def test_a_pressed_trick_wears_a_green_ring(server):
    """Нажал — плашка в зелёной обводке, и энергия уже списана."""
    ring = ring_with_duel()
    state = tricks_state(energy=20)
    state["tricks"][2]["armed"] = True
    ring["duel"]["abilities"] = state
    player = make_player()
    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, build_card(player, TOKEN, viewer_id=player.user_id),
            build_shop(player), fights=ring,
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "club")
        await page.wait_for_selector(".trick")

        armed = page.locator(".trick.armed")
        assert await armed.count() == 1
        ring_colour = await armed.evaluate("box => getComputedStyle(box).boxShadow")
        border = await armed.evaluate("box => getComputedStyle(box).borderTopColor")
        # зелёный — тот же, каким горит здоровье
        green = await page.evaluate(
            "getComputedStyle(document.documentElement).getPropertyValue('--hp-green')"
        )
        assert "rgb" in ring_colour and border.startswith("rgb")
        assert green.strip(), "токен зелёного должен существовать"
        # соседняя плашка обводки не носит
        plain = page.locator(".trick:not(.armed)").first
        assert "none" in await plain.evaluate("b => getComputedStyle(b).boxShadow")
        await browser.close()


async def test_when_the_turn_norm_is_spent_the_panel_says_so(server):
    ring = ring_with_duel()
    ring["duel"]["abilities"] = tricks_state(energy=20, left=0)
    player = make_player()
    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, build_card(player, TOKEN, viewer_id=player.user_id),
            build_shop(player), fights=ring,
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "club")
        await page.wait_for_selector(".energy-note")

        assert "кончились" in await page.locator(".energy-note").inner_text()
        await browser.close()


# ---------- рынок: обмен между бойцами ----------
#
# Стол общий, и глазами страницы это значит одно: своя половина
# редактируется, чужая — нет, и всё, что на них лежит, приходит с
# сервера. Тесты здесь проверяют именно это разделение, а не разметку.


def market_crowd(*rows) -> dict:
    """Рынок с людьми: каждая строка — кто и в сети ли он."""
    return dict(
        EMPTY_TRADE,
        credits=500,
        crowd=[
            {
                "user_id": user_id,
                "nickname": nickname,
                "level": 5,
                "pro": False,
                "fclass": {"code": "warrior", "title": "Воин", "emoji": "⚔️"},
                "online": online,
                "presence": "🟢 В клубе" if online else "Не был в клубе 20 минут",
                "trading": trading,
                "busy": False,
                "callable": not trading,
            }
            for user_id, nickname, online, trading in rows
        ],
    )


def trade_offer(key: str, title: str, count: int = 1, stack: bool = False) -> dict:
    return {
        "kind": "potion" if stack else "gear",
        "key": key,
        "title": title,
        "icon": "🔪",
        "image": "",
        "slot_title": "Оружие",
        "wear": 3,
        "max_wear": 20,
        "wear_text": "3 из 20",
        "count": count,
        "max_count": 5 if stack else 1,
        "stack": stack,
        "shop_price": 110,
    }


def trade_table(
    mine_credits: int = 0,
    his_credits: int = 0,
    mine_items=(),
    his_items=(),
    mine_ready: bool = False,
    his_ready: bool = False,
    basket=(),
    version: int = 1,
) -> dict:
    """Стол, как его отдаёт сервер: своя половина отдельно от чужой."""
    return dict(
        EMPTY_TRADE,
        credits=500,
        trade={
            "id": 1,
            "version": version,
            "mine": {
                "user_id": 42, "nickname": "Растафарайчик",
                "credits": mine_credits, "ready": mine_ready,
                "items": list(mine_items),
                "empty": not mine_items and mine_credits <= 0,
            },
            "his": {
                "user_id": 43, "nickname": "Марла",
                "credits": his_credits, "ready": his_ready,
                "items": list(his_items),
                "empty": not his_items and his_credits <= 0,
            },
            "max_items": 4,
            "max_credits": 500,
            "basket": list(basket),
            "waiting": mine_ready and not his_ready,
        },
    )


async def open_trade(pw, server, trade=None):
    """Открыть рынок. Обмен живёт на нём, и только на нём."""
    player = make_player("market")
    browser, page = await open_page(
        pw, server, build_card(player, TOKEN, viewer_id=player.user_id),
        build_shop(player), trade=trade,
    )
    await page.wait_for_selector("#hero:not(.hidden)")
    await open_screen(page, "trade")
    await page.wait_for_selector("#trade:not(.hidden)")
    return browser, page


async def test_an_empty_market_says_the_swap_needs_a_second(server):
    async with async_playwright() as pw:
        browser, page = await open_trade(pw, server)

        note = await page.locator("#trade-note").inner_text()
        assert "нужен второй" in note
        assert await page.locator(".fighter").count() == 0
        await browser.close()


async def test_those_in_the_club_stand_above_those_who_left(server):
    """«Онлайн сверху и офлайн, если не в клубе» — двумя группами."""
    crowd = market_crowd(
        (43, "Марла", True, False),
        (44, "Боб", False, False),
    )
    async with async_playwright() as pw:
        browser, page = await open_trade(pw, server, trade=crowd)
        await page.wait_for_selector(".fighter")

        heads = await page.locator(".crowd-head").all_inner_texts()
        assert heads[0].startswith("🟢 В сети")
        assert "Не в клубе" in heads[1]
        names = await page.locator(".fighter-name").all_inner_texts()
        assert names == ["Марла", "Боб"]
        # Ушедший бледнее, но позвать его всё равно можно
        assert await page.locator(".fighter.away").count() == 1
        assert await page.locator(".crowd .btn").count() == 2
        await browser.close()


async def test_the_button_by_a_fighter_says_what_it_opens(server):
    """«Обмен», а не «Позвать»: нажатие открывает стол, а не зовёт к себе."""
    crowd = market_crowd((43, "Марла", True, False))
    async with async_playwright() as pw:
        browser, page = await open_trade(pw, server, trade=crowd)
        await page.wait_for_selector(".fighter")

        assert await page.locator(".crowd .btn").all_inner_texts() == ["Обмен"]
        await browser.close()


async def test_a_fighter_already_swapping_has_no_button(server):
    crowd = market_crowd((43, "Марла", True, True))
    async with async_playwright() as pw:
        browser, page = await open_trade(pw, server, trade=crowd)
        await page.wait_for_selector(".fighter")

        assert await page.locator(".crowd .btn").count() == 0
        assert "Уже меняется" in await page.locator(".crowd-busy").inner_text()
        await browser.close()


async def test_the_invitation_shows_both_answers_and_a_countdown(server):
    invited = dict(
        EMPTY_TRADE,
        invite={"from_id": 43, "from_name": "Марла", "to_id": 42, "name": "Марла",
                "seconds_left": 45},
    )
    async with async_playwright() as pw:
        browser, page = await open_trade(pw, server, trade=invited)
        await page.wait_for_selector(".invite")

        assert "Марла предлагает обмен." in await page.locator(".invite-text").inner_text()
        assert "45" in await page.locator("#invite-clock").inner_text()
        buttons = await page.locator(".invite-buttons .btn").all_inner_texts()
        assert buttons == ["Согласиться", "Отказаться"]
        await browser.close()


async def test_the_sent_invitation_can_be_taken_back(server):
    sent = dict(
        EMPTY_TRADE,
        sent={"from_id": 42, "from_name": "Растафарайчик", "to_id": 43,
              "name": "Марла", "seconds_left": 12},
    )
    async with async_playwright() as pw:
        browser, page = await open_trade(pw, server, trade=sent)
        await page.wait_for_selector(".invite.sent")

        assert "Ждём ответа: Марла." in await page.locator(".invite-text").inner_text()
        assert "Забрать приглашение" in await page.locator(".invite .btn").inner_text()
        await browser.close()


async def test_only_your_own_half_of_the_table_can_be_edited(server):
    """Чужую половину видно, но на ней нет ни поля, ни крестика."""
    table = trade_table(
        mine_credits=200,
        his_credits=50,
        mine_items=[trade_offer("11", "Нож")],
        his_items=[trade_offer("12", "Бита")],
    )
    async with async_playwright() as pw:
        browser, page = await open_trade(pw, server, trade=table)
        await page.wait_for_selector(".table")

        own = page.locator(".half.own")
        theirs = page.locator(".half:not(.own)")
        assert await own.locator("#trade-credits").count() == 1
        assert await theirs.locator("input").count() == 0
        assert await own.locator(".lot-off").count() == 1
        assert await theirs.locator(".lot-off").count() == 0
        # Своя половина — «Ты отдаёшь», чужая подписана именем
        assert "Ты отдаёшь" in await own.locator(".half-who").inner_text()
        assert "Марла отдаёт" in await theirs.locator(".half-who").inner_text()
        await browser.close()


async def test_the_other_half_names_his_things_and_shows_their_wear(server):
    """На чужой половине лежат предметы, а не четыре одинаковых «вещи»."""
    table = trade_table(
        mine_items=[trade_offer("11", "Нож")],
        his_items=[
            dict(trade_offer("12", "Бита"), icon="🏏", wear_text="Бита цела"),
            dict(trade_offer("13", "Куртка"), icon="🧥", wear_text="Куртка на исходе"),
        ],
    )
    async with async_playwright() as pw:
        browser, page = await open_trade(pw, server, trade=table)
        await page.wait_for_selector(".table")

        theirs = page.locator(".half:not(.own)")
        assert await theirs.locator(".lot-title").all_inner_texts() == ["Бита", "Куртка"]
        assert await theirs.locator(".lot-wear").all_inner_texts() == [
            "Бита цела", "Куртка на исходе",
        ]
        assert await theirs.locator(".lot-pic").first.inner_text() == "🏏"
        await browser.close()


async def test_the_other_half_stands_above_your_own(server):
    """Правят своё — значит своё ближе к пальцу, а чужое сверху."""
    table = trade_table(mine_credits=10, his_credits=20)
    async with async_playwright() as pw:
        browser, page = await open_trade(pw, server, trade=table)
        await page.wait_for_selector(".table")

        halves = await page.locator(".half").evaluate_all(
            "boxes => boxes.map(box => box.className)"
        )
        assert "own" not in halves[0]
        assert "own" in halves[1]
        await browser.close()


async def test_the_ready_half_is_marked_for_both_to_see(server):
    table = trade_table(mine_credits=100, his_ready=True)
    async with async_playwright() as pw:
        browser, page = await open_trade(pw, server, trade=table)
        await page.wait_for_selector(".table")

        ready = page.locator(".half.ready")
        assert await ready.count() == 1
        assert "Готов" in await ready.locator(".half-mark").inner_text()
        assert "Думает" in await page.locator(".half.own .half-mark").inner_text()
        await browser.close()


async def test_the_table_warns_that_an_edit_drops_both_confirmations(server):
    table = trade_table(mine_credits=100)
    async with async_playwright() as pw:
        browser, page = await open_trade(pw, server, trade=table)
        await page.wait_for_selector(".table-note")

        assert "снимает оба согласия" in await page.locator(".table-note").inner_text()
        buttons = await page.locator(".table-buttons .btn").all_inner_texts()
        assert buttons == ["Подтвердить", "Отказаться"]
        await browser.close()


async def test_a_confirmed_half_offers_to_change_its_mind(server):
    table = trade_table(mine_credits=100, mine_ready=True)
    async with async_playwright() as pw:
        browser, page = await open_trade(pw, server, trade=table)
        await page.wait_for_selector(".table-buttons")

        buttons = await page.locator(".table-buttons .btn").all_inner_texts()
        assert buttons == ["Передумать", "Отказаться"]
        assert "Ждём второго" in await page.locator(".table-note").inner_text()
        await browser.close()


async def test_an_empty_table_cannot_be_confirmed(server):
    async with async_playwright() as pw:
        browser, page = await open_trade(pw, server, trade=trade_table())
        await page.wait_for_selector(".table-buttons")

        confirm = page.locator(".table-buttons .btn").first
        assert await confirm.inner_text() == "Подтвердить"
        assert await confirm.is_disabled()
        await browser.close()


async def test_a_stack_on_the_table_shows_how_many(server):
    """Склянки передают числом — и число видно прямо в строке."""
    table = trade_table(
        mine_items=[trade_offer("heal_small", "Малая аптечка", 3, stack=True)]
    )
    async with async_playwright() as pw:
        browser, page = await open_trade(pw, server, trade=table)
        await page.wait_for_selector(".lot")

        assert "Малая аптечка ×3" in await page.locator(".lot-title").inner_text()
        await browser.close()


async def test_the_basket_opens_in_a_window_over_the_table(server):
    table = trade_table(
        basket=[
            trade_offer("11", "Нож"),
            trade_offer("heal_small", "Малая аптечка", 2, stack=True),
        ]
    )
    async with async_playwright() as pw:
        browser, page = await open_trade(pw, server, trade=table)
        await page.wait_for_selector(".half.own .btn")
        await page.locator(".half.own .btn").click()
        await page.wait_for_selector("#sheet:not(.hidden)")

        assert "Не больше 4" in await page.locator("#sheet-note").inner_text()
        titles = await page.locator("#sheet-list .lot-title").all_inner_texts()
        assert titles == ["Нож", "Малая аптечка"]
        # У вещи одна кнопка, у склянок вместо неё поле со счётом
        assert await page.locator("#sheet-list .stack-count").count() == 1
        assert await page.locator("#sheet-list .lot .btn").count() == 2
        await browser.close()


async def test_the_basket_says_how_many_of_a_stack_are_left(server):
    table = trade_table(
        basket=[trade_offer("heal_small", "Малая аптечка", 2, stack=True)]
    )
    async with async_playwright() as pw:
        browser, page = await open_trade(pw, server, trade=table)
        await page.wait_for_selector(".half.own .btn")
        await page.locator(".half.own .btn").click()
        await page.wait_for_selector("#sheet-list .lot")

        assert "В рюкзаке: 5 шт." in await page.locator("#sheet-list .lot-wear").inner_text()
        assert await page.locator(".stack-count").input_value() == "2"
        await browser.close()


async def test_what_the_last_swap_ended_with_stays_on_screen(server):
    """Сервер говорит это один раз, а читать человеку — дольше двух секунд."""
    done = dict(EMPTY_TRADE, done="Обмен прошёл.")
    async with async_playwright() as pw:
        browser, page = await open_trade(pw, server, trade=done)

        assert "Обмен прошёл." in await page.locator("#trade-note").inner_text()
        # Следующий опрос приходит уже без записки — она всё равно на месте
        await page.evaluate(
            "data => showTrade(data)", dict(EMPTY_TRADE, done="")
        )
        assert "Обмен прошёл." in await page.locator("#trade-note").inner_text()
        await browser.close()


async def test_a_new_table_wipes_the_last_swaps_note(server):
    done = dict(EMPTY_TRADE, done="Обмен прошёл.")
    async with async_playwright() as pw:
        browser, page = await open_trade(pw, server, trade=done)

        await page.evaluate("data => showTrade(data)", trade_table(mine_credits=5))
        await page.wait_for_selector(".table")

        assert "Обмен прошёл." not in await page.locator("#trade-note").inner_text()
        await browser.close()


async def test_the_market_screen_is_left_by_the_map_button(server):
    async with async_playwright() as pw:
        browser, page = await open_trade(pw, server)

        await page.locator("#trade-back").click()
        await page.wait_for_selector("#map:not(.hidden)")

        assert await page.locator("#trade").is_hidden()
        await browser.close()


# ---------- документы бойца и страховая ----------
#
# Раздел «Документы» проверяется на двух вещах: он рядом с «Параметрами», а
# не вместо них, и он только свой. Полис с чужим именем и сроком соперник
# видеть не должен — как и рюкзак.


def make_policy(
    active: bool = True, auto_renew: bool = True, by_pro: bool = False
) -> dict:
    """Бланк полиса, как его отдаёт сервер.

    `by_pro` — полис, который держит подписка: у него другой срок, другие
    обещания и нет переключателя автопродления. Держит его только
    PREMIUM, поэтому и срок ставим ей.
    """
    from bot.game.health import now_ts
    from bot.game.insurance import NOTE, POLICY_SECONDS, Policy
    from bot.webapp.documents import policy_document

    moment = now_ts()
    player = make_player()
    player.policy = (
        Policy(issued=moment, until=moment + POLICY_SECONDS, auto_renew=auto_renew)
        if active
        else Policy(
            issued=moment - 2 * POLICY_SECONDS,
            until=moment - 60,
            auto_renew=auto_renew,
        )
    )
    if by_pro:
        # Подписка держит полис ровно до своего конца: срок один и тот же
        player.premium_until = player.policy.until
    paper = policy_document(player, moment)
    assert paper["note"] == NOTE and paper["by_pro"] is by_pro
    return paper


def card_with_papers(papers, is_self: bool = True) -> dict:
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=42 if is_self else 43)
    card["documents"] = papers
    card["is_self"] = is_self
    return card


async def open_hero(pw, server, card=None):
    browser, page = await open_page(pw, server, card or card_with_papers([]))
    await page.wait_for_selector("#hero:not(.hidden)")
    await page.wait_for_selector("#hero-tabs .hero-act")
    return browser, page


async def test_the_character_screen_has_four_sections_and_starts_on_stats(server):
    async with async_playwright() as pw:
        browser, page = await open_hero(pw, server)

        tabs = await page.locator("#hero-tabs .hero-act").all_inner_texts()
        assert tabs == ["Характеристики", "Квесты", "Документы", "Отряды"]
        # Параметры открыты, остальные три свёрнуты
        assert await page.locator("#hero-stats").is_visible()
        assert await page.locator("#hero-quests").is_hidden()
        assert await page.locator("#hero-papers").is_hidden()
        assert await page.locator("#hero-squad").is_hidden()
        await browser.close()


async def test_the_fighter_himself_stays_above_both_sections(server):
    """Куклу и здоровье за вкладку не прячем: они нужны в обоих разделах."""
    async with async_playwright() as pw:
        browser, page = await open_hero(pw, server, card_with_papers([make_policy()]))
        await page.locator("#hero-tabs .hero-act", has_text="Документы").click()
        await page.wait_for_selector("#hero-papers:not(.hidden)")

        assert await page.locator("#hero-avatar").is_visible()
        assert await page.locator("#hero-hp").is_visible()
        assert await page.locator("#hero-stats").is_hidden()
        await browser.close()


async def test_the_buttons_are_bare_words(server):
    """Ни значков, ни счётчиков: слова читаются с одного взгляда.

    Число документов на кнопке и эмодзи перед каждым словом превращали ряд
    в четыре разные надписи вместо одного выбора.
    """
    player = make_player()
    card = card_with_papers([make_policy(), make_policy()])
    card["daily"] = daily_state(days=2, waiting=False, fresh=False)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        await page.wait_for_selector("#hero-tabs .hero-act")

        said = await page.locator("#hero-tabs .hero-act").all_inner_texts()

        assert said == ["Характеристики", "Квесты", "Документы", "Отряды"]
        # Двух документов на кнопке не видно: она про раздел, а не про счёт
        assert not any(ch.isdigit() for ch in "".join(said))
        await browser.close()


async def test_the_policy_names_the_holder_the_period_and_what_it_gives(server):
    """Ровно то, что просили видеть в описании полиса."""
    async with async_playwright() as pw:
        browser, page = await open_hero(pw, server, card_with_papers([make_policy()]))
        await page.locator("#hero-tabs .hero-act", has_text="Документы").click()
        await page.wait_for_selector(".paper")

        assert "Полис страхования жизни и здоровья" in await page.locator(
            ".paper-title"
        ).inner_text()
        rows = await page.locator(".paper-rows li").all_inner_texts()
        joined = " | ".join(rows)
        assert "Застрахован" in joined and "Растафарайчик" in joined
        assert "Период страхования" in joined
        gives = await page.locator(".paper-gives li").all_inner_texts()
        assert any("80%" in line for line in gives)
        assert "Действует" in await page.locator(".paper-state").inner_text()
        await browser.close()


async def test_an_expired_policy_says_so_in_words_not_only_in_grey(server):
    async with async_playwright() as pw:
        browser, page = await open_hero(
            pw, server, card_with_papers([make_policy(active=False)])
        )
        await page.locator("#hero-tabs .hero-act", has_text="Документы").click()
        await page.wait_for_selector(".paper")

        assert await page.locator(".paper.stale").count() == 1
        assert "Срок вышел" in await page.locator(".paper-state").inner_text()
        assert "страховой компании" in await page.locator(".paper-dead").inner_text()
        await browser.close()


async def test_the_renewal_switch_says_which_way_it_is_set(server):
    async with async_playwright() as pw:
        browser, page = await open_hero(pw, server, card_with_papers([make_policy()]))
        await page.locator("#hero-tabs .hero-act", has_text="Документы").click()
        await page.wait_for_selector(".paper-renew")

        said = await page.locator(".paper-renew-state").inner_text()
        assert "Автопродление включено" in said
        assert "Отключить" in await page.locator(".paper-renew .btn").inner_text()
        await browser.close()


async def test_the_switch_offers_to_turn_the_renewal_back_on(server):
    async with async_playwright() as pw:
        browser, page = await open_hero(
            pw, server, card_with_papers([make_policy(auto_renew=False)])
        )
        await page.locator("#hero-tabs .hero-act", has_text="Документы").click()
        await page.wait_for_selector(".paper-renew")

        said = await page.locator(".paper-renew-state").inner_text()
        assert "выключено" in said
        assert "Включить" in await page.locator(".paper-renew .btn").inner_text()
        await browser.close()


async def test_an_empty_documents_section_says_where_papers_come_from(server):
    async with async_playwright() as pw:
        browser, page = await open_hero(pw, server)
        await page.locator("#hero-tabs .hero-act", has_text="Документы").click()
        await page.wait_for_selector("#hero-papers:not(.hidden)")

        assert await page.locator(".paper").count() == 0
        assert "страховой компании" in await page.locator("#papers-note").inner_text()
        await browser.close()


async def test_somebody_elses_card_has_no_documents_tab_at_all(server):
    """Вкладка без содержимого — это обещание, которого не будет."""
    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card_with_papers([], is_self=False)
        )
        await page.wait_for_selector("#hero:not(.hidden)")

        assert await page.locator("#hero-tabs").is_hidden()
        assert await page.locator("#hero-stats").is_visible()
        await browser.close()


async def open_insurance(pw, server, state=None):
    player = make_player("insurance_office")
    browser, page = await open_page(
        pw, server, build_card(player, TOKEN, viewer_id=player.user_id),
        build_shop(player), insurance=state,
    )
    await page.wait_for_selector("#hero:not(.hidden)")
    await open_screen(page, "insurance")
    await page.wait_for_selector("#insurance-body .policy-buy")
    return browser, page


async def test_the_office_offers_the_policy_and_names_its_price(server):
    async with async_playwright() as pw:
        browser, page = await open_insurance(pw, server)

        assert "Полис страхования жизни и здоровья" in await page.locator(
            ".paper.offer .paper-title"
        ).inner_text()
        assert "300 💰 за 30 дней" in await page.locator(
            ".policy-buy-price"
        ).inner_text()
        assert "Оформить полис" in await page.locator(".policy-buy .btn").inner_text()
        await browser.close()


async def test_the_office_shows_the_hospital_price_list_both_ways(server):
    """Проценты словами убеждают хуже, чем «300 → 60»."""
    async with async_playwright() as pw:
        browser, page = await open_insurance(pw, server)

        was = await page.locator(".policy-price-was").all_inner_texts()
        now = await page.locator(".policy-price-now").all_inner_texts()
        assert was == ["100 💰", "200 💰", "300 💰"]
        assert now == ["20 💰", "40 💰", "60 💰"]
        await browser.close()


async def test_a_subscriber_is_told_the_subscription_holds_his_policy(server):
    """Иначе кнопка с ценой у человека, у которого полис уже есть, — ошибка."""
    from bot.game.insurance import PRO_BENEFITS

    state = dict(
        empty_insurance(),
        pro=True,
        by_pro=True,
        insured=True,
        policy=make_policy(by_pro=True),
        gives=list(PRO_BENEFITS),
        action="Продлить на месяц",
        why="Полис держит PREMIUM — до её последнего часа. Купленный месяц "
            "ляжет сверху и останется, когда подписка кончится.",
    )
    async with async_playwright() as pw:
        browser, page = await open_insurance(pw, server, state)

        assert "держит PREMIUM" in await page.locator("#insurance-note").inner_text()
        assert "держит PREMIUM" in await page.locator(".policy-buy-why").inner_text()
        # Цена та же, что у всех: платят за время после подписки
        assert "300 💰" in await page.locator(".policy-buy-price").inner_text()
        # У бланка подписки переключателя нет — есть строка о том, чем он жив
        assert await page.locator(".paper-renew").count() == 0
        assert "Полис держит подписка PREMIUM" in await page.locator(
            ".paper-held"
        ).inner_text()
        await browser.close()


async def test_a_paid_policy_keeps_its_renewal_switch(server):
    state = dict(
        empty_insurance(), insured=True, policy=make_policy(),
        action="Продлить на месяц",
    )
    async with async_playwright() as pw:
        browser, page = await open_insurance(pw, server, state)

        assert await page.locator(".paper-renew").count() == 1
        assert await page.locator(".paper-held").count() == 0
        assert "Оплачен" in await page.locator(".paper-issuer").inner_text()
        await browser.close()


async def test_the_price_stays_on_the_button_when_money_is_short(server):
    state = dict(empty_insurance(), credits=100, affordable=False)
    async with async_playwright() as pw:
        browser, page = await open_insurance(pw, server, state)

        assert await page.locator(".policy-buy .btn").is_disabled()
        assert "300 💰" in await page.locator(".policy-buy-price").inner_text()
        await browser.close()


async def test_the_office_shows_the_live_policy_as_the_document_itself(server):
    state = dict(
        empty_insurance(),
        insured=True,
        policy=make_policy(),
        action="Продлить на месяц",
    )
    async with async_playwright() as pw:
        browser, page = await open_insurance(pw, server, state)

        # Тот же бланк, что в документах, а не его пересказ
        assert await page.locator(".paper:not(.offer)").count() == 1
        assert "Растафарайчик" in await page.locator(".paper-rows").inner_text()
        assert "Продлить на месяц" in await page.locator(
            ".policy-buy .btn"
        ).inner_text()
        await browser.close()


async def test_the_office_screen_is_left_by_the_map_button(server):
    async with async_playwright() as pw:
        browser, page = await open_insurance(pw, server)

        await page.locator("#insurance-back").click()
        await page.wait_for_selector("#map:not(.hidden)")

        assert await page.locator("#insurance").is_hidden()
        await browser.close()


async def test_the_hospital_names_the_policy_when_it_cuts_the_price(server):
    """Одно дешёвое число выглядело бы просто дешёвым лечением."""
    state = hospital_state(hp=40)
    state["injury"] = {
        "code": "broken_arm", "title": "перелом руки", "hurt_title": "Тяжёлая травма",
        "text": "Тяжёлая травма: перелом руки. Ещё 10 часов.",
        "price": 60, "full_price": 300, "insured": True, "saved": 240,
        "discount": 80, "affordable": True, "cure_minutes": 20, "crippled": False,
    }
    player = make_player("hospital")
    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, build_card(player, TOKEN, viewer_id=player.user_id),
            build_shop(player), hospital=state,
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "hospital")
        await page.wait_for_selector(".cure.hurt")

        said = await page.locator(".cure-insured").inner_text()
        assert "По полису: −80%" in said
        assert "вместо 300 💰" in said and "Экономия 240 💰" in said
        assert "Лечить · 60 💰" in await page.locator(".cure.hurt .btn").inner_text()
        await browser.close()


# ---------- выход на карту ----------
#
# Боец приходит в дом ногами и уходит так же. Нижняя панель ведёт в клуб,
# в рюкзак и в карточку — то есть куда угодно, кроме карты, с которой он в
# этот дом зашёл. Поэтому кнопка «На карту» нужна в каждом доме, а не в
# тех четырёх, до которых дошли руки.

# Все экраны-дома: то, куда боец заходит с карты. Рюкзак и карточка сюда
# не идут — это вкладки, а не места; касса — лист поверх экрана, и у неё
# своя кнопка «Назад», ведущая туда, откуда её открыли
HOUSE_SCREENS_UI = [
    "club", "shop", "magic", "workshop", "hospital", "insurance", "trade",
    "house",
]


async def test_every_house_has_a_way_back_to_the_map(server):
    player = make_player()
    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, build_card(player, TOKEN, viewer_id=player.user_id),
            build_shop(player),
        )
        await page.wait_for_selector("#hero:not(.hidden)")

        for screen in HOUSE_SCREENS_UI:
            await open_screen(page, screen)
            await page.wait_for_selector(f"#{screen}:not(.hidden)")
            back = page.locator(f"#{screen}-back")
            assert await back.count() == 1, f"{screen}: нет выхода на карту"
            assert await back.is_visible(), f"{screen}: выход не виден"
            assert "На карту" in await back.inner_text(), f"{screen}: чужая надпись"
        await browser.close()


async def test_the_way_back_really_opens_the_map(server):
    """Кнопка есть — и она работает: в каждом доме, а не только в первом."""
    player = make_player()
    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, build_card(player, TOKEN, viewer_id=player.user_id),
            build_shop(player),
        )
        await page.wait_for_selector("#hero:not(.hidden)")

        for screen in HOUSE_SCREENS_UI:
            await open_screen(page, screen)
            await page.wait_for_selector(f"#{screen}:not(.hidden)")
            await page.locator(f"#{screen}-back").click()
            await page.wait_for_selector("#map:not(.hidden)")
            assert await page.locator(f"#{screen}").is_hidden(), screen
        await browser.close()


async def test_the_title_stays_under_the_way_back_in_every_house(server):
    """Заголовок стоит под кнопкой, а не рядом с ней.

    Иначе в одних домах он оказывается на первой строке, в других на
    второй, и шапки домов перестают быть одной шапкой.
    """
    player = make_player()
    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, build_card(player, TOKEN, viewer_id=player.user_id),
            build_shop(player),
        )
        await page.wait_for_selector("#hero:not(.hidden)")

        for screen in HOUSE_SCREENS_UI:
            await open_screen(page, screen)
            await page.wait_for_selector(f"#{screen}:not(.hidden)")
            # Заголовок — не внутри шапки: там живут выход и кошелёк
            inside = await page.locator(f"#{screen} .screen-head .screen-title").count()
            assert inside == 0, f"{screen}: заголовок в шапке"
            head = await page.locator(f"#{screen} .screen-head").bounding_box()
            title = await page.locator(f"#{screen} .screen-title").first.bounding_box()
            assert title["y"] >= head["y"] + head["height"] - 1, screen
        await browser.close()


# ---------- тренажёрный зал ----------
#
# Экран собран по срочности: что идёт сейчас, что накоплено, и только
# потом расписание. Без абонемента не показывается ничего, кроме него
# самого: полоса прогресса под запертой дверью только дразнит.


async def open_gym(pw, server, state=None):
    player = make_player("strength_gym")
    browser, page = await open_page(
        pw, server, build_card(player, TOKEN, viewer_id=player.user_id),
        build_shop(player), gym=state,
    )
    await page.wait_for_selector("#hero:not(.hidden)")
    await open_screen(page, "gym")
    await page.wait_for_selector("#gym:not(.hidden)")
    return browser, page


async def test_without_a_ticket_the_gym_shows_only_tickets(server):
    """Без абонемента в зал не пускают — и показывать нечего."""
    async with async_playwright() as pw:
        browser, page = await open_gym(pw, server, gym_state(pass_days=0))
        await page.wait_for_selector(".ticket")

        assert "Без абонемента" in await page.locator("#gym-note").inner_text()
        titles = await page.locator(".ticket-title").all_inner_texts()
        assert titles == ["Месяц", "Полгода", "Год"]
        # Неразрывный пробел в тысячах ставит сам форматтер чисел
        prices = [
            said.replace("\u00a0", " ")
            for said in await page.locator(".ticket .btn").all_inner_texts()
        ]
        assert prices == ["500 💰", "2 500 💰", "4 000 💰"]
        # Ни расписания, ни прогресса под запертой дверью
        assert await page.locator(".gym-progress").count() == 0
        assert await page.locator(".gym-schedule").count() == 0
        await browser.close()


async def test_the_ticket_names_the_price_of_a_day(server):
    """По цене дня и видно, что год выгоднее месяца."""
    async with async_playwright() as pw:
        browser, page = await open_gym(pw, server, gym_state(pass_days=0))
        await page.wait_for_selector(".ticket")

        days = await page.locator(".ticket-day").all_inner_texts()
        assert days == ["16.7 💰 в день", "13.7 💰 в день", "11 💰 в день"]
        await browser.close()


async def test_the_open_slot_carries_the_only_join_button(server):
    """Кнопка при идущем слоте, а не в каждой строке табло."""
    async with async_playwright() as pw:
        browser, page = await open_gym(pw, server)
        await page.wait_for_selector(".gym-now")

        assert "Кросс-фит" in await page.locator(".gym-now-title").inner_text()
        joins = await page.locator(".gym-now .btn").all_inner_texts()
        assert joins == ["Присоединиться · по абонементу"]
        # В расписании кнопок нет вовсе
        assert await page.locator(".gym-schedule .btn").count() == 0
        await browser.close()


async def test_a_slot_about_to_end_takes_no_joiners(server):
    async with async_playwright() as pw:
        browser, page = await open_gym(pw, server, gym_state(now_state="late"))
        await page.wait_for_selector(".gym-now")

        assert await page.locator(".gym-now .btn").count() == 0
        assert "поздно" in await page.locator(".gym-now-note").inner_text()
        assert "заканчивается" in await page.locator("#gym-note").inner_text()
        await browser.close()


async def test_a_slot_already_worked_offers_nothing(server):
    async with async_playwright() as pw:
        browser, page = await open_gym(pw, server, gym_state(now_state="done"))
        await page.wait_for_selector(".gym-now")

        assert await page.locator(".gym-now .btn").count() == 0
        assert "уже отработал" in await page.locator("#gym-note").inner_text()
        # И в табло этот слот помечен
        mark = page.locator(".gym-day.today .gym-slot.done .gym-slot-mark")
        assert await mark.inner_text() == "✅"
        await browser.close()


async def test_a_running_training_counts_down_and_offers_to_leave(server):
    """Часы тикают на странице, а очко засчитывает сервер."""
    import time

    visit = {
        "stat": "strength", "title": "Силовая тренировка", "emoji": "🏋️",
        "seconds_left": 900, "until": int(time.time()) + 900, "over": False,
    }
    async with async_playwright() as pw:
        browser, page = await open_gym(pw, server, gym_state(visit=visit))
        await page.wait_for_selector(".gym-now.training")

        assert "Силовая тренировка" in await page.locator(".gym-now-title").inner_text()
        clock = await page.locator("#gym-clock").inner_text()
        assert clock.startswith("Осталось 00:14:") or clock.startswith(
            "Осталось 00:15:"
        )
        assert "Уйти с тренировки" in await page.locator(".gym-now .btn").inner_text()
        assert "не уходи из зала" in (
            await page.locator("#gym-note").inner_text()
        ).lower()
        await browser.close()


async def test_the_progress_bar_says_how_far_the_next_upgrade_is(server):
    async with async_playwright() as pw:
        browser, page = await open_gym(pw, server, gym_state(points=(2, 0, 0)))
        await page.wait_for_selector(".grow")

        rows = page.locator(".grow")
        assert await rows.count() == 3, "три характеристики зала"
        first = rows.nth(0)
        assert "Сила" in await first.locator(".grow-title").inner_text()
        assert await first.locator(".grow-ups").inner_text() == "0 / 5"
        assert "Силовая тренировка · 2 из 3" in await first.locator(
            ".grow-note"
        ).inner_text()
        # Очков не хватает — кнопка есть, но не нажимается
        assert await first.locator(".btn").is_disabled()
        await browser.close()


async def test_a_ready_stat_lights_up_and_offers_the_upgrade(server):
    async with async_playwright() as pw:
        browser, page = await open_gym(pw, server, gym_state(points=(3, 0, 0)))
        await page.wait_for_selector(".grow")

        ready = page.locator(".grow.ready")
        assert await ready.count() == 1
        assert "Сила" in await ready.locator(".grow-title").inner_text()
        assert await ready.locator(".btn").is_enabled()
        assert "Улучшить · +1" in await ready.locator(".btn").inner_text()
        await browser.close()


async def test_a_maxed_stat_stops_offering_anything(server):
    async with async_playwright() as pw:
        browser, page = await open_gym(pw, server, gym_state(ups=(5, 0, 0)))
        await page.wait_for_selector(".grow")

        maxed = page.locator(".grow.maxed")
        assert await maxed.count() == 1
        assert await maxed.locator(".btn").count() == 0
        assert "Потолок зала" in await maxed.locator(".grow-note").inner_text()
        assert await maxed.locator(".grow-ups").inner_text() == "5 / 5"
        await browser.close()


async def test_the_board_shows_days_with_six_slots_each(server):
    async with async_playwright() as pw:
        browser, page = await open_gym(pw, server)
        await page.wait_for_selector(".gym-day")

        days = page.locator(".gym-day")
        assert await days.count() == 3
        heads = await page.locator(".gym-day-head").all_inner_texts()
        assert heads[0] == "Сегодня" and heads[1] == "Завтра"
        assert await days.nth(0).locator(".gym-slot").count() == 6
        clocks = await days.nth(0).locator(".gym-slot-clock").all_inner_texts()
        assert clocks == [
            "08:00–10:00", "10:00–12:00", "12:00–14:00",
            "14:00–16:00", "16:00–18:00", "18:00–20:00",
        ]
        await browser.close()


async def test_the_ladder_is_spelled_out_under_the_progress(server):
    async with async_playwright() as pw:
        browser, page = await open_gym(pw, server)
        await page.wait_for_selector(".gym-progress")

        note = await page.locator(".gym-progress .screen-note").inner_text()
        assert "3, 6, 12, 24, 48" in note
        assert "93" in note
        await browser.close()


async def test_the_gym_holds_two_tabs_and_opens_on_the_trainings(server):
    """Табло — на первой вкладке, абонемент со всеми ценами — на второй."""
    async with async_playwright() as pw:
        browser, page = await open_gym(pw, server)
        await page.wait_for_selector("#gym-tabs")

        tabs = await page.locator("#gym-tabs .chip").all_inner_texts()
        assert tabs == ["Тренировки", "Абонемент"]
        # Открывается зал на тренировках: расписание на месте, прайса нет
        assert await page.locator(".gym-schedule").count() == 1
        assert await page.locator(".day-prices").count() == 0

        await page.locator("#gym-tabs .chip", has_text="Абонемент").click()
        await page.wait_for_selector(".day-prices")

        assert await page.locator(".gym-schedule").count() == 0
        assert await page.locator(".gym-progress").count() == 0
        assert "Абонемент до" in await page.locator(".gym-pass").inner_text()
        assert "Продлить абонемент" in (
            await page.locator(".tickets .shelf-head").inner_text()
        )
        await browser.close()


async def test_the_second_tab_spells_out_the_price_of_every_training(server):
    """Лесенка дня: первая по абонементу, дальше 50, 50, 100, 100, 200."""
    async with async_playwright() as pw:
        browser, page = await open_gym(pw, server)
        await page.locator("#gym-tabs .chip", has_text="Абонемент").click()
        await page.wait_for_selector(".day-prices")

        rows = await page.locator(".day-price-value").all_inner_texts()
        assert rows == [
            "по абонементу", "50 💰", "50 💰", "100 💰", "100 💰", "200 💰",
        ]
        numbers = await page.locator(".day-price-number").all_inner_texts()
        assert numbers == ["1-е", "2-е", "3-е", "4-е", "5-е", "6-е"]
        await browser.close()


async def test_the_ladder_marks_what_is_spent_and_what_is_next(server):
    """Две тренировки позади — третья подсвечена, и она по 50."""
    async with async_playwright() as pw:
        browser, page = await open_gym(pw, server, gym_state(taken_today=2))
        await page.locator("#gym-tabs .chip", has_text="Абонемент").click()
        await page.wait_for_selector(".day-prices")

        assert await page.locator(".day-price.spent").count() == 2
        nxt = page.locator(".day-price.next")
        assert await nxt.count() == 1
        assert "3-е" in await nxt.inner_text()
        assert "50 💰" in await nxt.inner_text()
        assert "Сегодня занято 2 из 6" in (
            await page.locator(".day-prices .screen-note").inner_text()
        )
        await browser.close()


async def test_the_join_button_carries_the_price_of_the_extra_training(server):
    """Бесплатная отработана — на кнопке цена второй, а не «по абонементу»."""
    async with async_playwright() as pw:
        browser, page = await open_gym(pw, server, gym_state(taken_today=1))
        await page.wait_for_selector(".gym-now")

        joins = await page.locator(".gym-now .btn").all_inner_texts()
        assert joins == ["Присоединиться · 50 💰"]
        assert "Сегодня 1 из 6 · следующее 50 💰" in (
            await page.locator(".gym-day-line").inner_text()
        )
        await browser.close()


async def test_the_free_training_is_named_by_the_day_line(server):
    async with async_playwright() as pw:
        browser, page = await open_gym(pw, server)
        await page.wait_for_selector(".gym-day-line")

        assert "Сегодня 0 из 6 · следующее по абонементу" in (
            await page.locator(".gym-day-line").inner_text()
        )
        await browser.close()


async def test_a_day_worked_to_the_end_stops_offering_trainings(server):
    """Шесть занятий — потолок суток: кнопки нет ни при каком слоте."""
    async with async_playwright() as pw:
        browser, page = await open_gym(pw, server, gym_state(taken_today=6))
        await page.wait_for_selector(".gym-now")

        assert await page.locator(".gym-now .btn").count() == 0
        assert "потолок суток" in await page.locator("#gym-note").inner_text()
        assert "на сегодня всё" in await page.locator(".gym-day-line").inner_text()
        await browser.close()


async def test_the_seats_are_counted_before_the_button_is_pressed(server):
    async with async_playwright() as pw:
        browser, page = await open_gym(pw, server, gym_state(seats=3))
        await page.wait_for_selector(".gym-now")

        assert "Мест занято: 3 из 5" in (
            await page.locator(".gym-now-seats").inner_text()
        )
        assert await page.locator(".gym-now .btn").count() == 1
        await browser.close()


async def test_a_full_slot_takes_no_one_else(server):
    """Пять человек уже отработали — записаться нельзя."""
    async with async_playwright() as pw:
        browser, page = await open_gym(
            pw, server, gym_state(now_state="full", seats=5),
        )
        await page.wait_for_selector(".gym-now")

        assert await page.locator(".gym-now .btn").count() == 0
        assert "мест нет" in await page.locator("#gym-note").inner_text()
        assert "Мест занято: 5 из 5" in (
            await page.locator(".gym-now-seats").inner_text()
        )
        mark = page.locator(".gym-day.today .gym-slot.full .gym-slot-mark")
        assert await mark.inner_text() == "мест нет"
        await browser.close()


async def test_the_board_marks_the_running_training_by_the_clock(server):
    """Идущая тренировка — 🕗, отработанная — ✅, и оба значка на табло."""
    async with async_playwright() as pw:
        browser, page = await open_gym(
            pw, server, gym_state(now_state="training", marks=("done", "past")),
        )
        await page.wait_for_selector(".gym-day")

        today = page.locator(".gym-day.today")
        assert await today.locator(".gym-slot.training .gym-slot-mark").inner_text() == "🕗"
        assert await today.locator(".gym-slot.done .gym-slot-mark").inner_text() == "✅"
        # У прошедшего слота значка нет вовсе
        assert await today.locator(".gym-slot.past .gym-slot-mark").count() == 0
        await browser.close()


async def test_the_gym_screen_is_left_by_the_map_button(server):
    async with async_playwright() as pw:
        browser, page = await open_gym(pw, server)

        await page.locator("#gym-back").click()
        await page.wait_for_selector("#map:not(.hidden)")

        assert await page.locator("#gym").is_hidden()
        await browser.close()


# ---------- Vegas Банк ----------


async def open_bank(pw, server, bank=None):
    """Открыть банк. Он живёт на своём экране, как зал и страховая."""
    player = make_player("bank")
    browser, page = await open_page(
        pw, server, build_card(player, TOKEN, viewer_id=player.user_id),
        build_shop(player), bank=bank,
    )
    await page.wait_for_selector("#hero:not(.hidden)")
    await open_screen(page, "bank")
    await page.wait_for_selector("#bank:not(.hidden)")
    return browser, page


async def test_the_bank_stands_on_six_tabs(server):
    async with async_playwright() as pw:
        browser, page = await open_bank(pw, server)
        await page.wait_for_selector("#bank-tabs")

        tabs = await page.locator("#bank-tabs .chip").all_inner_texts()
        assert tabs == [
            "Новый продукт", "Счета", "Вклады", "Кредиты", "Банкомат",
            "Выписка",
        ]
        await browser.close()


async def test_a_bank_without_an_account_opens_on_the_new_product(server):
    """Показывать пустой банкомат тому, кому нечего снимать, незачем."""
    async with async_playwright() as pw:
        browser, page = await open_bank(
            pw, server, bank=bank_state(account=False, card=False)
        )
        await page.wait_for_selector(".offer")

        assert "Открыть счёт" in await page.locator(".offer .btn").first.inner_text()
        # Счетов и банкомата нет вовсе, пока нет счёта
        assert await page.locator(".account-number").count() == 0
        assert await page.locator(".atm-sums").count() == 0
        await browser.close()


async def test_a_bank_with_an_account_opens_on_the_accounts(server):
    async with async_playwright() as pw:
        browser, page = await open_bank(pw, server)
        await page.wait_for_selector(".account")

        assert await page.locator(".account-number").inner_text() == "VB-1234-5678-9012"
        assert "3\u00a0000" in await page.locator(".account-sum").inner_text()
        await browser.close()


async def test_the_purses_are_named_cash_and_card(server):
    """Названия берём из правил, а не из подделки: их и видит игрок.

    Соседний тест про кошелёк над прилавком читает подпись из фикстуры —
    там проверяется вёрстка. Здесь банк собран настоящим `build_bank`, и
    подпись приезжает из `PURSE_TITLES`: переименовали кошелёк в правилах
    — тест обязан это заметить.
    """
    async with async_playwright() as pw:
        browser, page = await open_bank(pw, server)
        await page.wait_for_selector(".purse-choice")

        names = await page.locator(".purse-pick-title").all_inner_texts()
        assert names == ["💰 Наличные", "💳 Карта"]
        await browser.close()


async def test_the_card_carries_the_same_number_as_the_account(server):
    """Счёт и карта — одни деньги, и номер у них один."""
    async with async_playwright() as pw:
        browser, page = await open_bank(pw, server)
        await page.wait_for_selector(".plastic")

        assert await page.locator(".plastic-number").inner_text() == (
            await page.locator(".account-number").inner_text()
        )
        assert await page.locator(".plastic-holder").inner_text() == "Тайлер"
        assert "Действует" in await page.locator(".plastic-state").inner_text()
        await browser.close()


async def test_an_unserviced_card_says_so_instead_of_pretending(server):
    async with async_playwright() as pw:
        browser, page = await open_bank(pw, server, bank=bank_state(works=False))
        await page.wait_for_selector(".plastic")

        assert await page.locator(".plastic.stale").count() == 1
        assert "Не обслуживается" in await page.locator(".plastic-state").inner_text()
        assert "Пополни счёт" in await page.locator(".plastic .screen-note").inner_text()
        await browser.close()


async def test_the_atm_offers_putting_in_taking_out_and_sending(server):
    async with async_playwright() as pw:
        browser, page = await open_bank(pw, server)
        await page.locator("#bank-tabs .chip", has_text="Банкомат").click()
        await page.wait_for_selector(".atm-sums")

        heads = await page.locator(".money-form .shelf-head").all_inner_texts()
        assert heads == [
            "Положить на счёт", "Снять наличными", "Перевести на чужой счёт",
        ]
        sums = await page.locator(".atm-sum-money").all_inner_texts()
        assert sums == ["1\u00a0200 💰", "3\u00a0000 💰"]
        # Номер получателя спрашивают полем, а не догадкой
        assert await page.locator("#bank-send-number").count() == 1
        await browser.close()


async def test_the_new_product_tab_spells_out_the_discounts(server):
    """Прайс скидок собран той же функцией, по которой считают цену.

    Процент один на все места — меняет его только ступень подписки, — и
    в прайсе у бойца без подписки везде стоят его карточные пять.
    """
    from bot.game.bank import CARD_DISCOUNT

    async with async_playwright() as pw:
        browser, page = await open_bank(pw, server)
        await page.locator("#bank-tabs .chip", has_text="Новый продукт").click()
        await page.wait_for_selector(".day-prices")

        rows = await page.locator(".day-prices .day-price-value").all_inner_texts()
        assert set(rows) == {f"−{CARD_DISCOUNT}%"}
        # В прайсе стоят дома, а не дела: «Аптека», а не «покупать эликсиры»
        places = await page.locator(".day-prices .day-price-number").all_inner_texts()
        assert "Аптека" in places and "Больница" in places
        await browser.close()


async def test_a_bank_that_gave_everything_stops_offering(server):
    async with async_playwright() as pw:
        browser, page = await open_bank(pw, server)
        await page.locator("#bank-tabs .chip", has_text="Новый продукт").click()
        await page.wait_for_selector(".day-prices")

        assert await page.locator(".offer").count() == 0
        assert "уже есть" in await page.locator("#bank-body .screen-note").first.inner_text()
        await browser.close()


# ---------- вклады и кредиты ----------
#
# Считает всё сервер: и доход вклада, и аннуитет. Витрина обязана
# показать то, что ей дали, и не предлагать того, в чём банк отказал.


async def test_the_deposits_tab_names_the_rate_and_the_three_terms(server):
    async with async_playwright() as pw:
        browser, page = await open_bank(pw, server)
        await page.locator("#bank-tabs .chip", has_text="Вклады").click()
        await page.wait_for_selector("#bank-body .shelf")

        heads = await page.locator("#bank-body .shelf-head").all_inner_texts()
        assert "13% годовых" in heads[0]
        terms = await page.locator("#bank-body .thing-buttons .btn").all_inner_texts()
        assert [one.split(" мес.")[0] for one in terms] == ["1", "2", "3"]
        # Своих вкладов нет — и полка говорит об этом, а не прячется
        assert "Вкладов нет" in await page.locator(".shelf-empty").inner_text()
        await browser.close()


async def test_a_ripe_deposit_offers_the_interest_and_a_young_one_does_not(
    server,
):
    async with async_playwright() as pw:
        browser, page = await open_bank(
            pw, server, bank=bank_state(deposits=[made_deposit(ripe=True)])
        )
        await page.locator("#bank-tabs .chip", has_text="Вклады").click()
        await page.wait_for_selector(".paper")

        assert await page.locator(".paper.ready").count() == 1
        rows = await page.locator(".paper .rows .value").all_inner_texts()
        assert "2\u00a0000 💰 на 3 мес." in rows
        assert "Забрать с процентами" in await page.locator(
            ".paper .btn"
        ).inner_text()
        await browser.close()


async def test_a_deposit_before_its_term_is_taken_back_without_interest(server):
    async with async_playwright() as pw:
        browser, page = await open_bank(
            pw, server, bank=bank_state(deposits=[made_deposit()])
        )
        await page.locator("#bank-tabs .chip", has_text="Вклады").click()
        await page.wait_for_selector(".paper")

        assert await page.locator(".paper.ready").count() == 0
        assert "Забрать досрочно" in await page.locator(".paper .btn").inner_text()
        await browser.close()


async def test_the_loans_tab_tells_the_unemployed_why_not(server):
    """Отказ стоит на экране словами, а не спрятанной кнопкой."""
    async with async_playwright() as pw:
        browser, page = await open_bank(pw, server)
        await page.locator("#bank-tabs .chip", has_text="Кредиты").click()
        await page.wait_for_selector("#bank-body .thing-warn")

        assert "трудоустройстве" in await page.locator(".thing-warn").inner_text()
        assert "Кредит недоступен" in await page.locator(
            "#bank-body .thing-buttons .btn"
        ).inner_text()
        # Калькулятор всё равно показан: цену знают до отказа
        rows = await page.locator("#loan-calc li").all_inner_texts()
        assert len(rows) == 9, "по строке на каждый срок от четырёх до двенадцати"
        assert await page.locator("#loan-calc li.dim").count() == 9
        await browser.close()


async def test_the_calculator_dims_the_terms_the_income_cannot_carry(server):
    """Главное условие кредита видно числами: платёж против дохода."""
    async with async_playwright() as pw:
        browser, page = await open_bank(
            pw, server, bank=bank_state(job="bank_head")
        )
        await page.locator("#bank-tabs .chip", has_text="Кредиты").click()
        await page.wait_for_selector("#loan-calc")

        rows = page.locator("#loan-calc li")
        assert await rows.count() == 9
        dim = await page.locator("#loan-calc li.dim").count()
        assert 0 < dim < 9, "короткие сроки не по доходу, долгие — по"
        # Серая строка объясняется, а не молчит
        assert "не по доходу" in await rows.first.inner_text()
        assert "платёж" in await rows.last.inner_text()
        assert "Взять кредит" in await page.locator(
            "#bank-body .thing-buttons .btn"
        ).inner_text()
        await browser.close()


async def test_taking_a_loan_asks_for_the_term_first(server):
    async with async_playwright() as pw:
        browser, page = await open_bank(
            pw, server, bank=bank_state(job="bank_head")
        )
        await page.locator("#bank-tabs .chip", has_text="Кредиты").click()
        await page.wait_for_selector("#loan-calc")
        await page.locator("#bank-body .thing-buttons .btn").click()
        await page.wait_for_selector("#sheet:not(.hidden)")

        assert "Взять кредит" == await page.locator("#sheet-title").inner_text()
        assert "Сперва срок" in await page.locator("#sheet-note").inner_text()
        terms = await page.locator("#sheet-list .btn").all_inner_texts()
        assert terms and all("мес." in one for one in terms)
        await browser.close()


async def test_a_fighter_with_a_loan_sees_the_schedule_not_the_offer(server):
    async with async_playwright() as pw:
        browser, page = await open_bank(
            pw, server,
            bank=bank_state(job="bank_head", loan=made_loan()),
        )
        await page.locator("#bank-tabs .chip", has_text="Кредиты").click()
        await page.wait_for_selector("#bank-body .shelf")

        assert "Мой кредит" in await page.locator(".shelf-head").inner_text()
        # Калькулятора нет: кредит один на бойца
        assert await page.locator("#loan-calc").count() == 0
        labels = await page.locator("#bank-body .rows .label").all_inner_texts()
        assert "Платёж" in labels and "Следующее списание" in labels
        assert "само" in await page.locator(".thing-note").inner_text()
        await browser.close()


async def test_an_overdue_loan_shows_the_penalty_and_a_way_to_pay_it(server):
    async with async_playwright() as pw:
        browser, page = await open_bank(
            pw, server,
            bank=bank_state(job="bank_head", loan=made_loan(late=True)),
        )
        await page.locator("#bank-tabs .chip", has_text="Кредиты").click()
        await page.wait_for_selector("#bank-body .shelf")

        assert "просрочка" in await page.locator(".shelf-count").inner_text()
        labels = await page.locator("#bank-body .rows .label").all_inner_texts()
        assert "Просрочено" in labels and "Пени" in labels
        assert "Всего к оплате" in labels
        assert "капают" in await page.locator(".thing-warn").inner_text()
        assert "Погасить просрочку" in await page.locator(
            "#bank-body .thing-buttons .btn"
        ).inner_text()
        await browser.close()


# ---------- кошелёк на прилавке ----------


async def test_the_wallet_bar_stands_over_the_counter_with_both_purses(server):
    """Выбирают, чем платить, там, где стоит цена."""
    player = make_player("pharmacy")
    shop = build_shop(player, Service.POTIONS)
    shop["purse"] = purse_state(discount=15)

    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, build_card(player, TOKEN, viewer_id=player.user_id), shop,
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "shop")
        await page.wait_for_selector(".wallet")

        # Значок стоит слева во всю высоту кнопки, название — справа:
        # живут они теперь в разных углах
        picks = await page.locator(".wallet-pick-name").all_inner_texts()
        assert picks == ["Наличные", "Карта"], picks
        signs = await page.locator(".wallet .wallet-sign").all_inner_texts()
        assert signs == ["💰", "💳"], signs
        money = await page.locator(".wallet-pick-money").all_inner_texts()
        assert money == ["1\u00a0200 💰", "3\u00a0000 💰"]
        # Выбранный горит, и на карте написано, сколько она снимает
        assert await page.locator(".wallet-pick.on").get_attribute("data-purse") == "card"
        assert await page.locator(".wallet-pick-off").inner_text() == "−15%"
        await browser.close()


async def test_a_counter_that_takes_no_card_says_so_and_dims_it(server):
    """На рынке карта не ходит — кнопку не прячем, а гасим и объясняем."""
    player = make_player("pharmacy")
    shop = build_shop(player, Service.POTIONS)
    shop["purse"] = purse_state(purse="cash", takes_card=False, discount=0)
    shop["purse"]["note"] = "Здесь платят только наличными: карта тут не ходит."

    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, build_card(player, TOKEN, viewer_id=player.user_id), shop,
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "shop")
        await page.wait_for_selector(".wallet")

        card = page.locator(".wallet-pick[data-purse='card']")
        assert await card.evaluate("one => one.classList.contains('off')")
        assert "только наличными" in await page.locator(".wallet-note").inner_text()
        await browser.close()


async def test_the_shop_shows_the_price_the_card_will_take(server):
    """Цена на витрине — та, что уйдёт с кошелька, а не прайсовая."""
    player = make_player("pharmacy")
    shop = build_shop(player, Service.POTIONS)
    shop["purse"] = purse_state(discount=15)
    row = shop["sections"][0]["items"][0]
    row.update(price=85, full_price=100, off=15, affordable=True)

    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, build_card(player, TOKEN, viewer_id=player.user_id), shop,
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "shop")
        await page.wait_for_selector(".thing")

        prices = await page.locator(".thing .btn").first.inner_text()
        assert "85" in prices, prices
        await browser.close()


# ---------- HR-агентство и работа ----------


async def open_hr(pw, server, hr=None):
    player = make_player("office_building")
    browser, page = await open_page(
        pw, server, build_card(player, TOKEN, viewer_id=player.user_id),
        build_shop(player), hr=hr,
    )
    await page.wait_for_selector("#hero:not(.hidden)")
    await open_screen(page, "hr")
    await page.wait_for_selector("#hr:not(.hidden)")
    return browser, page


async def open_work(pw, server, work=None, place="bar", job="bartender"):
    player = make_player(place)
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    card["work"] = {"here": bool(job), "on_shift": False, "code": job}
    browser, page = await open_page(
        pw, server, card, build_shop(player), work=work,
    )
    await page.wait_for_selector("#hero:not(.hidden)")
    await open_screen(page, "work")
    await page.wait_for_selector("#work:not(.hidden)")
    return browser, page


async def test_the_agency_shows_the_whole_board(server):
    """Доска агентства: места с улицы и места под диплом, все разом.

    Полицейских на ней нет: в полицию приходят в полицию, и отдельная
    дверь у неё не для красоты.
    """
    from bot.game.work import agency_board

    async with async_playwright() as pw:
        browser, page = await open_hr(pw, server)
        await page.wait_for_selector(".vacancy")

        titles = await page.locator(".vacancy-title").all_inner_texts()
        assert len(titles) == len(agency_board())
        assert any("Бармен" in one for one in titles)
        assert any("Крупье" in one for one in titles)
        assert not any("Патрульный" in one for one in titles)
        pays = await page.locator(".vacancy-pay").all_inner_texts()
        assert "250 💰/нед" in pays and num_space("1 500") + " 💰/нед" in pays
        await browser.close()


async def test_a_taken_vacancy_names_its_holder_and_offers_nothing(server):
    """Место занятое не прячем, а подписываем — и называем кем."""
    async with async_playwright() as pw:
        browser, page = await open_hr(pw, server, hr=hr_state(taken=("croupier",)))
        await page.wait_for_selector(".vacancy")

        taken = page.locator(".vacancy.taken")
        assert await taken.count() == 1
        # У крупье два кресла, и заняты оба: называем обоих
        assert "Все места заняты: Марла-0, Марла-1." in await taken.locator(
            ".vacancy-state"
        ).inner_text()
        assert await taken.locator(".btn").count() == 0
        await browser.close()


async def test_a_blocked_vacancy_says_why_and_for_how_long(server):
    async with async_playwright() as pw:
        browser, page = await open_hr(pw, server, hr=hr_state(blocked=("bartender",)))
        await page.wait_for_selector(".vacancy")

        said = await page.locator(".vacancy").first.locator(".vacancy-state").inner_text()
        assert "провалил" in said and "7 дн" in said
        await browser.close()


async def test_the_quiz_opens_by_the_button_and_hides_the_board(server):
    """Идёт тест — на экране только он: уходить с половины некуда."""
    async with async_playwright() as pw:
        browser, page = await open_hr(pw, server)
        await page.wait_for_selector(".vacancy")
        await page.route("**/api/hr", lambda route: route.fulfill(
            status=200, content_type="application/json",
            body=json.dumps(dict(hr_state(), quiz=[
                {"text": "Вопрос " + str(i), "options": ["А", "Б", "В"]}
                for i in range(1, 6)
            ], code="bartender")),
        ))

        await page.locator(".vacancy .btn").first.click()
        await page.wait_for_selector(".quiz")

        assert await page.locator(".question").count() == 5
        assert await page.locator(".board").count() == 0
        # Кнопка ответа заперта, пока не ответили на всё
        answer = page.locator(".quiz-buttons .btn").first
        assert await answer.is_disabled()
        await browser.close()


async def test_the_quiz_lets_you_answer_only_after_every_question(server):
    async with async_playwright() as pw:
        browser, page = await open_hr(pw, server)
        await page.wait_for_selector(".vacancy")
        await page.route("**/api/hr", lambda route: route.fulfill(
            status=200, content_type="application/json",
            body=json.dumps(dict(hr_state(), quiz=[
                {"text": "Вопрос " + str(i), "options": ["А", "Б", "В"]}
                for i in range(1, 6)
            ], code="bartender")),
        ))
        await page.locator(".vacancy .btn").first.click()
        await page.wait_for_selector(".quiz")

        for index in range(5):
            await page.locator(".question").nth(index).locator(".answer").first.click()

        answer = page.locator(".quiz-buttons .btn").first
        assert not await answer.is_disabled()
        # Выбранный вариант горит
        assert await page.locator(".answer.on").count() == 5
        await browser.close()


async def test_my_job_shows_the_week_and_the_payday(server):
    async with async_playwright() as pw:
        browser, page = await open_hr(pw, server, hr=hr_state(job="bartender"))
        await page.wait_for_selector(".job")

        assert "Бармен" in await page.locator(".job-title").inner_text()
        assert "Отработано 6 из 10 ч" in await page.locator(".hours-text").inner_text()
        assert "150" in await page.locator(".job-pay").inner_text()
        await browser.close()


async def test_overtime_shows_up_as_a_line_of_its_own(server):
    """Переработка видна отдельной строкой: часы, ставка и прибавка.

    Это не предупреждение, а прибавка, и строка у неё своя — зелёная,
    под строкой жалованья. Пока норма не перейдена, её нет вовсе.
    """
    async with async_playwright() as pw:
        # Двенадцать часов при норме в десять: два часа сверх
        browser, page = await open_hr(
            pw, server, hr=hr_state(job="bartender", minutes=12 * 60)
        )
        await page.wait_for_selector(".job")

        extra = await page.locator(".job-extra").inner_text()
        assert "2 ч сверх нормы" in extra
        assert "50 💰" in extra and "100 💰 сверху" in extra
        await browser.close()

        # Ровно норма — строки нет
        browser, page = await open_hr(
            pw, server, hr=hr_state(job="bartender", minutes=10 * 60)
        )
        await page.wait_for_selector(".job")
        assert await page.locator(".job-extra").count() == 0
        await browser.close()


async def test_a_week_under_half_the_norm_warns_before_monday(server):
    """Уволят в понедельник — узнать об этом лучше до понедельника."""
    state = hr_state(job="bartender")
    state["job"].update(worked=2, percent=20, payout=50, safe=False, left=8)

    async with async_playwright() as pw:
        browser, page = await open_hr(pw, server, hr=state)
        await page.wait_for_selector(".job")

        assert await page.locator(".job-warn").count() == 1
        assert "уволят" in await page.locator(".job-warn").inner_text()
        assert await page.locator(".hours-fill.short").count() == 1
        await browser.close()


async def test_the_workplace_offers_the_shift(server):
    async with async_playwright() as pw:
        browser, page = await open_work(pw, server)
        await page.wait_for_selector(".shift")

        assert "Начать работать" in await page.locator(".shift .btn").inner_text()
        assert "Сегодня отработано 0 из 2 ч" in (
            await page.locator(".shift-head").inner_text()
        )
        await browser.close()


async def test_a_day_already_worked_offers_nothing(server):
    async with async_playwright() as pw:
        browser, page = await open_work(pw, server, work=await work_state(today=120))
        await page.wait_for_selector(".shift")

        assert await page.locator(".shift .btn").is_disabled()
        assert "хватит" in await page.locator("#work-note").inner_text()
        await browser.close()


async def test_a_running_shift_counts_down_and_says_the_door_is_shut(server):
    async with async_playwright() as pw:
        browser, page = await open_work(pw, server, work=await work_state(shift=True))
        await page.wait_for_selector(".shift-clock")

        clock = await page.locator("#work-clock").inner_text()
        assert clock.startswith("Осталось 00:29:") or clock.startswith(
            "Осталось 00:30:"
        )
        assert "не выйти" in await page.locator(".shift .screen-note").inner_text()
        # Пока смена идёт, начинать нечего
        assert await page.locator(".shift .btn").count() == 0
        await browser.close()


async def test_a_stranger_at_the_workplace_is_sent_to_the_agency(server):
    async with async_playwright() as pw:
        browser, page = await open_work(
            pw, server, work=await work_state(job=""), job=""
        )
        await page.wait_for_selector("#work:not(.hidden)")

        assert await page.locator(".shift").count() == 0
        assert "HR-агентств" in await page.locator("#work-note").inner_text()
        await browser.close()


async def test_the_work_button_stands_in_the_head_of_your_own_house(server):
    """Кнопка одна на все пять домов и встаёт в ту шапку, что на виду."""
    player = make_player("strength_gym")
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    card["work"] = {"here": True, "on_shift": False, "code": "trainer"}

    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, build_shop(player), gym=gym_state(),
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "gym")
        await page.wait_for_selector("#gym:not(.hidden)")

        entry = page.locator("#gym .work-entry")
        assert await entry.count() == 1
        assert await entry.inner_text() == "💼 Работа"
        # Нажатие уводит на работу, а зал остаётся залом
        await entry.click()
        await page.wait_for_selector("#work:not(.hidden)")
        await browser.close()


async def test_there_is_no_work_button_where_you_do_not_work(server):
    player = make_player("strength_gym")
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    card["work"] = {"here": False, "on_shift": False, "code": ""}

    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, build_shop(player), gym=gym_state(),
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "gym")
        await page.wait_for_selector("#gym:not(.hidden)")

        assert await page.locator(".work-entry").count() == 0
        await browser.close()


async def test_the_work_button_never_hangs_over_the_information_desk(server):
    """Баг: боец читал рейтинг, а над ним висела кнопка его смены.

    Кнопка «Работа» встаёт в шапку того дома, где боец стоит, и
    означает «ты на своём рабочем месте». Справочная — не дом: в неё не
    приходят ногами, её открывает кнопка внизу. Шапку она, однако,
    делит со зданием клуба, и кнопка доставалась обеим.
    """
    player = make_player("fight_club")
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    card["work"] = {"here": True, "on_shift": False, "code": "trainer"}

    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, build_shop(player),
            ladder=ladder_state(), club=a_rating(),
        )
        await page.wait_for_selector("#hero:not(.hidden)")

        # Справочная — кнопки нет
        await page.locator("#tab-club").click()
        await page.wait_for_selector("#club-ladder:not(.hidden)")
        assert await page.locator("#club .work-entry").count() == 0

        # Здание клуба на карте — та же шапка, и кнопка на месте
        await page.evaluate("openClub()")
        await page.wait_for_selector("#club-fights:not(.hidden)")
        entry = page.locator("#club .work-entry")
        assert await entry.count() == 1
        assert await entry.inner_text() == "💼 Работа"
        await browser.close()


async def test_the_work_button_lights_up_during_a_shift(server):
    player = make_player("strength_gym")
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    card["work"] = {"here": True, "on_shift": True, "code": "trainer"}

    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, build_shop(player), gym=gym_state(),
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "gym")
        await page.wait_for_selector("#gym .work-entry")

        entry = page.locator("#gym .work-entry")
        assert await entry.inner_text() == "🕗 Смена"
        assert await entry.evaluate("one => one.classList.contains('on')")
        await browser.close()


async def test_the_gym_opens_the_button_when_the_money_is_on_the_card(server):
    """Баг: с пустым мешочком и деньгами на счету кнопка была заперта.

    Страница сравнивала цену с наличными, а платят здесь картой. Теперь
    «хватает ли» приходит с сервера — тем же вопросом, что задаёт касса.
    """
    state = gym_state(
        taken_today=1,
        purse=purse_state(purse="card", cash=0, balance=3_000, discount=10),
    )

    async with async_playwright() as pw:
        browser, page = await open_gym(pw, server, state)
        await page.wait_for_selector(".gym-now")

        join = page.locator(".gym-now .btn")
        assert await join.count() == 1
        assert not await join.is_disabled(), "кнопка заперта при деньгах на счету"
        await browser.close()


async def test_the_gym_shuts_the_button_when_neither_purse_has_enough(server):
    state = gym_state(
        taken_today=1,
        affordable=False,
        purse=purse_state(purse="card", cash=0, balance=10, discount=10),
    )

    async with async_playwright() as pw:
        browser, page = await open_gym(pw, server, state)
        await page.wait_for_selector(".gym-now")

        assert await page.locator(".gym-now .btn").is_disabled()
        await browser.close()


async def test_the_refusal_names_the_purse_the_till_uses(server):
    """Отказ по деньгам называет тот кошелёк, из которого здесь платят.

    Строка та же, что у сервера, и по той же причине: кошелька два, и
    «не хватает, а на счету 0» бойцу с тысячей на счету ничего не
    объясняет. Проверяем саму `purseNote` — подсказку на запертой кнопке
    браузер не покажет, у отключённой кнопки нажатий не бывает.
    """
    async with async_playwright() as pw:
        browser, page = await open_gym(pw, server)
        await page.wait_for_selector(".gym-now")

        said = await page.evaluate("""() => [
          purseNote({purse: "card", cash: 0, balance: 1200}),
          purseNote({purse: "cash", cash: 50, balance: 1200}),
          purseNote(null),
        ]""")

        assert said[0] == "на счету 1\u00a0200 💰"
        assert said[1] == "наличными 50 💰"
        assert said[2] == "денег не хватает"
        await browser.close()


async def test_an_idle_raid_screen_asks_less_often(server):
    """Пустой экран рейда опрашивается раз в десять секунд, а не в две.

    Опрос — это девять запросов в базу и двадцать шесть килобайт по
    мобильной сети. Пока идёт волна или собирается отряд, две секунды
    оправданы: там всё решается на секундах. На пустом экране это
    тридцать опросов в минуту ни для чего, и именно такая очередь
    однажды и уложила игру.
    """
    async with async_playwright() as pw:
        empty = raid_with_gang()
        empty["raid"] = None
        browser, page = await open_raid(pw, server, empty)

        rate = await page.evaluate("[raidRate, RAID_POLL_IDLE, RAID_POLL_LIVE]")
        assert rate == [10000, 10000, 2000], "на пустом экране опрос реже"

        # А как только волна пошла — снова две секунды
        await page.evaluate(
            "data => { renderRaid(data); }", raid_with_gang()
        )
        assert await page.evaluate("raidRate") == 2000
        await browser.close()


async def test_a_gathering_party_is_watched_closely(server):
    """Сбор отряда — тоже повод спрашивать часто: он идёт на минуты."""
    async with async_playwright() as pw:
        empty = raid_with_gang()
        empty["raid"] = None
        browser, page = await open_raid(pw, server, empty)
        assert await page.evaluate("raidRate") == 10000

        gathering = {**empty, "lobby": {
            "id": 1, "size": 10, "total": 2, "mine": True, "joined": True,
            "in_app": True, "seconds_left": 90, "timeout": 180,
            "can_start": False, "min_party": 3,
            "raid": empty["kind"], "boss": {
                "code": "gang_major", "title": "Стычка", "emoji": "🪖",
                "image": "", "tagline": "",
            },
            "members": [
                {"user_id": 42, "name": "Тайлер", "level": 10},
                {"user_id": 43, "name": "Марла", "level": 10},
            ],
        }}
        await page.evaluate("data => { renderRaid(data); }", gathering)
        assert await page.evaluate("raidRate") == 2000
        await browser.close()


# ---------- автошкола ----------


async def open_school(pw, server, stage="new", wrong=0, school=None):
    player = make_player("driving_school")
    browser, page = await open_page(
        pw, server, build_card(player, TOKEN, viewer_id=player.user_id),
        build_shop(player), school=school or school_state(stage, wrong),
        images=True,
    )
    await page.wait_for_selector("#hero:not(.hidden)")
    await open_screen(page, "school")
    await page.wait_for_selector("#school:not(.hidden)")
    return browser, page


async def test_the_school_offers_the_course_and_its_price(server):
    """Первый заход: цена курса, срок учёбы и расписание экзамена."""
    async with async_playwright() as pw:
        browser, page = await open_school(pw, server)
        await page.wait_for_selector(".shelf")

        said = await page.locator("#school-body").inner_text()
        assert "300 💰" in said
        assert "16 вопросов, 15 минут" in said
        assert "по средам и субботам с 12:00 до 15:00 мск" in said
        button = page.locator("#school-body .btn").first
        assert "Записаться" in await button.inner_text()
        await browser.close()


async def test_the_board_names_the_price_of_a_retake_before_the_exam(server):
    """Цена пересдачи стоит на доске у всех, а не всплывает после провала."""
    async with async_playwright() as pw:
        browser, page = await open_school(pw, server)
        await page.wait_for_selector(".shelf")

        said = await page.locator("#school-body").inner_text()
        assert "Пересдача" in said and "100 💰" in said
        assert "в следующий день приёма" in said
        await browser.close()


async def test_a_retake_in_the_same_window_is_shut_and_says_when(server):
    """Сегодня уже сдавал — кнопка заперта, и назван час следующего приёма."""
    from bot.game.health import now_ts

    async with async_playwright() as pw:
        browser, page = await open_school(
            pw, server,
            school=school_state("ready", tried_at=now_ts() - 60),
        )
        await page.wait_for_selector(".shelf")

        said = await page.locator("#school-body").inner_text()
        assert "Пересдача:" in said
        button = page.locator("#school-body .btn").first
        assert await button.inner_text() == "Сегодня уже сдавал"
        assert await button.is_disabled()
        await browser.close()


async def test_a_retake_in_a_later_window_shows_its_price_on_the_button(server):
    """Платное действие не должно удивлять ценой после нажатия."""
    from bot.game.health import now_ts

    async with async_playwright() as pw:
        # Попытка была неделю назад: окно давно другое, и сесть можно
        browser, page = await open_school(
            pw, server,
            school=school_state("ready", tried_at=now_ts() - 7 * 24 * 3600),
        )
        await page.wait_for_selector(".shelf")

        button = page.locator("#school-body .btn").first
        assert await button.inner_text() == "Пересдача · 100 💰"
        assert not await button.is_disabled()
        await browser.close()


async def test_the_course_counts_the_days_down_and_hides_the_exam(server):
    """Пока идут три дня, на экзамен не записывают — и сказано, сколько ждать."""
    async with async_playwright() as pw:
        browser, page = await open_school(pw, server, stage="study")
        await page.wait_for_selector(".shelf")

        said = await page.locator("#school-body").inner_text()
        assert "До экзамена: 3 дня" in said
        assert await page.locator("#school-body .btn").count() == 0
        await browser.close()


async def test_the_ticket_shows_one_question_with_its_picture(server):
    """Билет идёт по одному вопросу: картинка, варианты и кнопка ответа."""
    async with async_playwright() as pw:
        browser, page = await open_school(pw, server, stage="exam")
        await page.wait_for_selector(".exam")

        head = await page.locator(".exam-head").inner_text()
        assert "Вопрос 1 из 16" in head
        assert await page.locator(".exam-pic").count() == 1
        assert await page.locator(".exam .answer").count() == 4

        # Ответить нельзя, пока вариант не выбран: выбор и подтверждение —
        # два разных действия, и промах по варианту ещё не ответ
        confirm = page.locator(".quiz-buttons .btn")
        assert await confirm.is_disabled()
        await page.locator(".exam .answer").nth(1).click()
        assert "on" in (await page.locator(".exam .answer").nth(1).get_attribute("class"))
        assert not await confirm.is_disabled()
        await browser.close()


async def test_the_first_mistake_is_shown_on_the_ticket(server):
    """Ошибка на счету одна, и видно её сразу, а не в конце."""
    async with async_playwright() as pw:
        browser, page = await open_school(pw, server, stage="exam")
        assert "Ошибок нет" in await page.locator(".exam-wrong").inner_text()
        await browser.close()

    async with async_playwright() as pw:
        browser, page = await open_school(pw, server, stage="exam", wrong=1)
        wrong = page.locator(".exam-wrong")
        assert "Ошибка: 1 из 2" in await wrong.inner_text()
        assert "on" in (await wrong.get_attribute("class"))
        await browser.close()


async def test_the_station_hands_the_licence_and_then_shows_it(server):
    """В участке кнопка одна — и та только тому, кто сдал."""
    player = make_player("vcpd")
    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, build_card(player, TOKEN, viewer_id=player.user_id),
            build_shop(player), police=police_state(passed=True),
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "police")
        await page.wait_for_selector("#police:not(.hidden)")

        button = page.locator("#police-body .btn")
        assert await button.count() == 1
        assert "Получить права" in await button.inner_text()
        await browser.close()

    # Права на руках — кнопки нет, есть бланк
    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, build_card(player, TOKEN, viewer_id=player.user_id),
            build_shop(player), police=police_state(licence=True),
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "police")
        await page.wait_for_selector(".paper")

        said = await page.locator("#police-body").inner_text()
        assert "Водительское удостоверение" in said
        assert "Бессрочно" in said
        assert await page.locator("#police-body .btn").count() == 0
        await browser.close()


async def test_a_necklace_keeps_its_strip_everywhere_it_is_shown(server):
    """Ожерелье — полоса 3:1 и в клетке, и в карточке, и в рюкзаке.

    Клетка куклы была полосой с самого начала, строка рюкзака стала ею
    вместе с прилавком, а вот карточка вещи — та, что открывается
    нажатием на клетку, — оставалась квадратной: форму она берёт у самой
    вещи, а в надетой вещи её не было. Выходило, что в кукле у бойца
    цепь, а в карточке та же цепь квадратом.
    """
    player = make_player()
    player.gear.append(
        OwnedItem(item=CATALOGUE["set_avenger_necklace"], id=2, slot=Slot.NECKLACE)
    )
    player.gear.append(OwnedItem(item=CATALOGUE["set_plut_necklace"], id=3))
    card = build_card(player, TOKEN, viewer_id=player.user_id)

    def wide(box):
        return round(box["width"] / box["height"], 1)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        await page.wait_for_selector("#hero:not(.hidden)")

        # Клетка на экране персонажа
        cell = page.locator("#hero-slots-left .slot.wide")
        assert await cell.count() == 1
        assert wide(await cell.bounding_box()) == 3.0

        # Карточка, которая открывается нажатием на эту клетку
        await page.locator("#hero-slots-left .slot.wide").click()
        await page.wait_for_selector("#sheet:not(.hidden)")
        assert "Ожерелье мстителя" in await page.locator("#sheet-title").inner_text()
        assert wide(await page.locator("#sheet .thing-pic").bounding_box()) == 3.0
        await page.locator("#sheet-close").click()

        # Рюкзак: и клетка куклы, и строка ненадетого ожерелья
        await open_screen(page, "bag")
        await page.wait_for_selector("#bag-list .thing")
        assert wide(await page.locator("#slots-left .slot.wide").bounding_box()) == 3.0
        row = page.locator("#bag-list .thing", has_text="Ожерелье плута")
        assert wide(await row.locator(".thing-pic").bounding_box()) == 3.0

        # И карточка от клетки рюкзачной куклы — та же полоса
        await page.locator("#slots-left .slot.wide").click()
        await page.wait_for_selector("#sheet:not(.hidden)")
        assert wide(await page.locator("#sheet .thing-pic").bounding_box()) == 3.0
        await browser.close()


async def test_the_school_and_the_mansion_show_the_wallet(server):
    """Кошелёк виден и в автошколе, и в особняке: там платят.

    Переключатель наличных и карты стоял в лавках, но не на этих двух
    экранах — а курс и клан стоят денег, и выбирать, откуда они уйдут,
    приходилось в банке.
    """
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card)
        await page.wait_for_selector("#hero:not(.hidden)")

        await open_screen(page, "school")
        await page.wait_for_selector("#school-body .shelf")
        assert await page.locator("#school .wallet-pick").count() == 2
        assert "Наличные" in await page.locator(
            "#school .wallet-pick"
        ).first.inner_text()

        await open_screen(page, "mafia")
        await page.wait_for_selector("#mafia-clans .shelf")
        assert await page.locator("#mafia .wallet-pick").count() == 2
        await browser.close()


async def test_the_set_line_stands_under_the_weapon_and_turns_green(server):
    """Строка комплекта видна на вещи: сколько надето и сколько даёт.

    Пока набор не собран, строка серая — это подсказка, за чем идти в
    лавку. С первой ступени она зелёная: это уже не совет, а прибавка в
    бою, и в карточке оружия она стоит под его числами.
    """
    player = make_player()
    player.class_code = "tank"
    player.level = 10
    player.gear = [
        OwnedItem(item=CATALOGUE["set_bouncer_weapon"], id=1, slot=Slot.WEAPON),
        OwnedItem(item=CATALOGUE["set_bouncer_head"], id=2, slot=Slot.HEAD),
        OwnedItem(item=CATALOGUE["set_bouncer_jacket"], id=3, slot=Slot.JACKET),
        OwnedItem(item=CATALOGUE["set_bouncer_boots"], id=4, slot=Slot.BOOTS),
        OwnedItem(item=CATALOGUE["set_cardsharp_weapon"], id=5),
    ]
    card = build_card(player, TOKEN, viewer_id=player.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        await page.wait_for_selector("#hero:not(.hidden)")

        # Четыре вещи вышибалы — строка зелёная и обещает седьмую ступень.
        # Клетка оружия в левом столбце третья: голова, ожерелье, рука
        await page.locator("#hero-slots-left .slot").nth(2).click()
        await page.wait_for_selector("#sheet:not(.hidden)")
        line = page.locator("#sheet .thing-kit")
        text = await line.inner_text()
        assert "Вышибала" in text and "120%" in text and "135%" in text
        assert "strong" in (await line.get_attribute("class"))
        # И числа в карточке — те, с которыми оружие работает на бойце:
        # 14–16 из лавки на четырёх вещах превращаются в 17–19
        gains = await page.locator("#sheet .thing-gain").inner_text()
        assert "17–19" in gains and "14–16" not in gains
        await page.locator("#sheet-close").click()

        # А кинжал чужого набора лежит в рюкзаке один — строка серая
        await open_screen(page, "bag")
        await page.wait_for_selector("#bag-list .thing")
        row = page.locator("#bag-list .thing", has_text="Кинжал с пикой")
        alone = row.locator(".thing-kit")
        assert "100%" in await alone.inner_text()
        assert "strong" not in (await alone.get_attribute("class"))
        await browser.close()


# ---------- мафия: особняк, своя семья и приглашение ----------


async def test_the_mansion_offers_a_clan_and_lists_the_families(server):
    """Особняк: форма на свой клан и список чужих с заявкой в каждую.

    Экран один на весь город, и по нему видно и цену входа, и то, куда
    боец уже стучался: вторую заявку в ту же дверь подавать незачем.
    """
    from bot.game.clans import Clan, Knock, Petition
    from bot.webapp.clans import build_mansion

    nostra = Clan(id=1, name="Коза Ностра", don=7, created_at=now_ts(),
                  sign="black_ravens", members=3)
    full = Clan(id=2, name="Полная семья", don=8, created_at=now_ts(),
                sign="silver_wolves", members=25)
    player = make_player("mafia_mansion")
    # Во вторую семью боец уже стучался: в списке у неё «отозвать»
    knock = Knock(clan_id=2, user_id=player.user_id, kind=Petition.REQUEST)
    mafia = build_mansion(player, [nostra, full], [knock], TOKEN)
    card = build_card(player, TOKEN, viewer_id=player.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, mafia=mafia)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "mafia")
        await page.wait_for_selector("#mafia-clans .shelf")

        heads = await page.locator("#mafia-clans .shelf-head").all_inner_texts()
        assert heads == ["Завести свой клан", "Кланы города · 2"]
        assert await page.locator("#clan-name").count() == 1
        # Знаки лежат решёткой: занятые видно, но взять их нельзя
        signs = page.locator("#sign-grid .sign")
        assert await signs.count() == 17
        assert await page.locator("#sign-grid .sign.taken").count() == 2
        assert await signs.nth(1).is_disabled()
        buttons = await page.locator("#mafia-clans .btn").all_inner_texts()
        assert "1000 💰" in buttons[0]

        # Выбрали знак — он подсветился, а его имя встало в поле
        free = page.locator("#sign-grid .sign:not(.taken)").first
        await free.click()
        assert await page.locator("#sign-grid .sign.picked").count() == 1
        assert await page.locator("#clan-name").input_value() == "Кровавые черепа"

        # В первую семью можно постучаться, во второй уже лежит заявка.
        # Дела в списке — значками: дверь, песочные часы, крестик
        rows = page.locator(".clan-item")
        assert await rows.count() == 2
        assert "Коза Ностра" in await rows.nth(0).inner_text()
        assert "В семье 3 из 25" in await rows.nth(0).inner_text()
        knock = rows.nth(0).locator(".icon-btn")
        assert await knock.inner_text() == "➡️🚪"
        assert await knock.get_attribute("title") == "Подать заявку"
        assert await rows.nth(1).locator(".icon-btn").get_attribute("title") == (
            "Отозвать заявку"
        )

        # Нажатие на саму строку открывает клан: за составом идёт запрос
        asked = []
        page.on("request", lambda one: asked.append(one.url))
        await rows.nth(0).locator(".clan-open").click()
        await page.wait_for_function("() => mafiaOpen === 1", timeout=3_000)
        assert any("clan=1" in url for url in asked)
        await browser.close()


async def test_the_duty_line_names_the_service_and_the_post(server):
    """У служивого под местоположением своя подпись: значок, служба, чин.

    У мафии такая строка есть с самого начала, и должность — это не
    запись в анкете, а то, кем боец по городу ходит.
    """
    player = make_player()
    plain = build_card(player, TOKEN, viewer_id=player.user_id)
    player.job_code = "police_chief"
    chief = build_card(player, TOKEN, viewer_id=player.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, plain)
        await page.wait_for_selector("#hero:not(.hidden)")
        assert await page.locator("#hero-duty-line").is_hidden()
        await browser.close()

        browser, page = await open_page(pw, server, chief, images=True)
        await page.wait_for_selector("#hero:not(.hidden)")
        line = page.locator("#hero-duty-line")
        assert await line.is_visible()
        said = await line.inner_text()
        assert "Полиция Вегаса" in said and "Начальник" in said
        assert "полиции" not in said, "служба уже названа — чин не заикается"
        badge = line.locator(".service-badge")
        assert (await badge.get_attribute("src")).endswith("/services/police.png")
        await browser.close()


async def test_the_clan_line_in_the_card_opens_the_family(server):
    """Имя семьи стоит в карточке под местоположением и открывает состав.

    Своей вкладки у клана нет: одиночке её открывать нечего, а тому, кто
    в семье, чин соседа нужен под рукой — не через полгорода в особняк.
    Поэтому строка в карточке, а по ней — окно с составом.
    """
    player = make_player()
    alone = build_card(player, TOKEN, viewer_id=player.user_id)
    player.clan = Standing(
        clan=Clan(id=1, name="Коза Ностра", don=42, created_at=now_ts(),
                  sign="black_ravens", members=3),
        rank=Rank.DON,
    )
    mafioso = build_card(player, TOKEN, viewer_id=player.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, alone, clan=clan_state())
        await page.wait_for_selector("#hero:not(.hidden)")
        assert await page.locator("#hero-clan-line").is_hidden()
        assert await page.locator("#hero-clan .clan-sign").count() == 0
        await browser.close()

        # Тот же боец, но уже при семье: строка встала под город, а
        # знаки — у ника
        browser, page = await open_page(pw, server, mafioso, clan=clan_state())
        await page.wait_for_selector("#hero:not(.hidden)")
        line = page.locator("#hero-clan-line")
        assert await line.is_visible()
        assert "Коза Ностра" in await line.inner_text()
        assert await line.locator(".clan-sign").count() == 1
        assert await page.locator("#hero-clan .clan-sign").count() == 1

        # По строке открывается окно состава: три чина и кнопки старших.
        # Пока состав едет, в шапке стоит «Состав семьи · Загружаю…» —
        # имя семьи встаёт туда ответом сервера, и ждать надо его, а не
        # саму всплывашку: она открывается мгновенно
        await line.click()
        await page.wait_for_selector("#sheet:not(.hidden)")
        await page.wait_for_function(
            "() => el('sheet-title').textContent.includes('Коза Ностра')"
        )
        heads = await page.locator("#sheet-list .shelf-head").all_inner_texts()
        assert heads == ["Заявки · 0", "Дон", "Приближённые · 1 из 3", "Мафиози"]

        # Кнопки в окне правят состав: ответ уходит той же ручкой
        await page.evaluate(
            """() => {
                window.clanAction = (payload) => {
                    window.sent = payload;
                    return Promise.resolve();
                };
            }"""
        )
        soldier = page.locator("#sheet-list .clan-row", has_text="Ангел")
        await soldier.locator(".btn", has_text="Приблизить").click()
        await page.wait_for_function("() => window.sent")
        assert await page.evaluate("window.sent") == {
            "action": "promote", "user": 44
        }
        await browser.close()


async def test_the_clan_sign_in_the_head_is_as_big_as_its_neighbours(server):
    """Знак клана в шапке: того же роста, что соседи, и на одной с ними линии.

    В шапке рядом с ним стоят эмодзи — они рисуются глифом и занимают
    около двадцати пикселей. Картинка в восемнадцать выглядела там
    мельче всех; в списках, где строка меньше, она на месте. И стояла
    выше прочих: у картинки нижний край и есть её черта строки, а эмодзи
    свисают под черту.
    """
    player = make_player()
    player.clan = Standing(
        clan=Clan(id=1, name="Коза Ностра", don=42, created_at=now_ts(),
                  sign="black_ravens", members=3),
        rank=Rank.DON,
    )
    card = build_card(player, TOKEN, viewer_id=player.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card)
        await page.wait_for_selector("#hero:not(.hidden)")

        # Шапка одна и та же в карточке и в рюкзаке — меряем обе. Мерим
        # одним заходом в страницу: карточка перерисовывается
        # сердцебиением, и между двумя замерами знак успевает смениться
        for tab, screen in (("hero", "#hero"), ("bag", "#bag")):
            await open_screen(page, tab)
            sign, fclass = await page.evaluate(
                """(screen) => {
                    const size = (selector) => {
                        const one = document.querySelector(screen + ' ' + selector);
                        const box = one.getBoundingClientRect();
                        return [box.width, box.height];
                    };
                    return [size('.head-clan .clan-sign'), size('.head-class')];
                }""",
                screen,
            )
            assert sign == [20, 20], screen
            # И не мельче соседа: значок класса рядом рисуется эмодзи
            assert sign[1] >= fclass[1] * 0.8, screen

            # А ещё все значки шапки стоят на одной линии: середины сходятся
            middles = await page.evaluate(
                """(screen) => ['.head-class', '.head-clan .clan-sign',
                                '.head-name', '.head-level'].map((selector) => {
                    const box = document
                        .querySelector(screen + ' ' + selector)
                        .getBoundingClientRect();
                    return Math.round(box.top + box.height / 2);
                })""",
                screen,
            )
            assert max(middles) - min(middles) <= 1, (screen, middles)

        # А в списках знак остаётся прежним: там и строка мельче
        row = await page.evaluate(
            """() => {
                const box = document.createElement('div');
                box.className = 'fighter';
                const sign = document.createElement('img');
                sign.className = 'clan-sign';
                box.appendChild(sign);
                document.body.appendChild(box);
                const size = sign.getBoundingClientRect().height;
                box.remove();
                return size;
            }"""
        )
        assert row == 18
        await browser.close()


async def test_the_family_stands_in_three_rows_with_its_marks(server):
    """Открытый клан: «Состав» — три чина, и больше ничего.

    Порядок знаков в строке один на весь город: класс, знак клана, ник,
    премиум, уровень. Заявки, приглашения, передача прав и имя семьи
    уехали в «Настройки»: состав — это список людей, а не пульт.
    """
    player = make_player("mafia_mansion")
    player.clan = Standing(
        clan=Clan(id=1, name="Коза Ностра", don=42, created_at=now_ts(),
                  sign="black_ravens", members=3),
        rank=Rank.DON,
    )
    card = build_card(player, TOKEN, viewer_id=player.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card)
        await mansion_pages(page, don_mansion(opened=False), don_mansion())
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "mafia")
        await page.wait_for_selector("#mafia-clans .shelf")

        # В списке одна вкладка — он сам, и своя семья с галочкой.
        # Территорий тут нет: война — дело открытой семьи, а не списка
        assert await page.locator("#mafia-tabs .chip").all_inner_texts() == [
            "🎩 Кланы"
        ]
        row = page.locator(".clan-item")
        assert "✅ Коза Ностра" in await row.inner_text()
        assert await row.locator(".icon-btn").get_attribute("title") == (
            "Выйти из клана"
        )

        # Нажали на клан — открылись его вкладки
        await row.locator(".clan-open").click()
        await page.wait_for_selector("#mafia-family:not(.hidden)")
        assert await page.locator("#mafia-tabs .chip").all_inner_texts() == [
            "← Кланы", "👔 Состав", "💼 Имущество", "⚙️ Настройки",
            "🚩 Территории",
        ]
        heads = await page.locator("#mafia-family .shelf-head").all_inner_texts()
        assert heads == ["Дон", "Приближённые · 1 из 3", "Мафиози"]

        # Строка приближённой: класс, знак клана, ник с премиумом, уровень
        capo = page.locator("#mafia-family .clan-row", has_text="Марла")
        assert await capo.locator(".fighter-class").inner_text() == "🤸"
        assert await capo.locator(".clan-sign").count() == 1
        assert await capo.locator(".fighter-name").inner_text() == "Марла 💎"
        assert await capo.locator(".fighter-level").inner_text() == "[7]"
        assert await capo.locator(".btn").all_inner_texts() == [
            "Разжаловать", "Выгнать"
        ]
        # На себе у Дона кнопок нет: передача прав ушла в настройки
        don = page.locator("#mafia-family .clan-row", has_text="Растафарайчик")
        assert await don.locator(".btn").count() == 0
        await browser.close()


async def test_the_settings_tab_holds_the_deeds_of_the_family(server):
    """«Настройки»: заявки, приглашения, передача прав и имя семьи."""
    from bot.game.clans import Knock, Petition

    player = make_player("mafia_mansion")
    player.clan = Standing(
        clan=Clan(id=1, name="Коза Ностра", don=42, created_at=now_ts(),
                  sign="black_ravens", members=3),
        rank=Rank.DON,
    )
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    knock = Knock(
        clan_id=1, user_id=77, kind=Petition.REQUEST, nickname="Гость",
        level=4, class_code="rogue", created_at=now_ts(),
    )
    sent = Knock(
        clan_id=1, user_id=78, kind=Petition.INVITE, nickname="Боб",
        level=6, class_code="tank", created_at=now_ts(),
    )
    opened = don_mansion(requests=(knock,), invites=(sent,))

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card)
        await mansion_pages(page, don_mansion(opened=False), opened)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "mafia")
        await page.wait_for_selector("#mafia-clans .shelf")
        await page.locator(".clan-item .clan-open").click()
        await page.wait_for_selector("#mafia-family:not(.hidden)")

        await page.locator("#mafia-tabs .chip", has_text="Настройки").click()
        await page.wait_for_selector("#mafia-settings:not(.hidden)")
        heads = await page.locator("#mafia-settings .shelf-head").all_inner_texts()
        assert heads == [
            "Заявки · 1", "Позвать в семью", "Передать права", "Сменить имя"
        ]
        # Заявка с кнопками и список позванных — всё здесь
        knocked = page.locator("#mafia-settings .clan-row", has_text="Гость")
        assert await knocked.locator(".btn").all_inner_texts() == [
            "Принять", "Отклонить"
        ]
        assert "Позваны и думают: Боб" in await page.locator(
            "#mafia-settings"
        ).inner_text()
        assert await page.locator("#clan-rename").count() == 1

        # Передача прав: окно со списком семьи и выбором своего чина
        await page.evaluate(
            """() => {
                window.clanAction = (payload) => {
                    window.sent = payload;
                    return Promise.resolve();
                };
            }"""
        )
        await page.locator(
            "#mafia-settings .btn", has_text="Выбрать преемника"
        ).click()
        await page.wait_for_selector("#sheet:not(.hidden)")
        heirs = await page.locator("#handover-heir option").all_inner_texts()
        assert heirs == ["Марла · Приближённый", "Ангел · Мафиози"]
        await page.select_option("#handover-heir", "44")
        await page.select_option("#handover-keep", "soldier")
        await page.locator("#sheet-list .btn", has_text="Подтвердить").click()
        await page.wait_for_function("() => window.sent")
        assert await page.evaluate("window.sent") == {
            "action": "handover", "user": 44, "keep": "soldier"
        }
        await browser.close()


async def test_the_safe_and_the_shelves_belong_to_the_whole_family(server):
    """Вкладка «Имущество»: сейф с остатком и тридцать полок склада.

    Остаток видит вся семья, и это главное свойство экрана: карман общий.
    Кладут в него все, забирают Дон и приближённые, и каждое действие —
    через окно: деньги и вещи мимо вопроса не уходят.
    """
    player = make_player("mafia_mansion")
    player.clan = Standing(
        clan=Clan(id=1, name="Коза Ностра", don=42, created_at=now_ts(),
                  sign="black_ravens", members=3, vault=400),
        rank=Rank.DON,
    )
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    opened = don_mansion(vault=400, items=stored_things("pipe"))

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card)
        await mansion_pages(page, don_mansion(opened=False), opened)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "mafia")
        await page.wait_for_selector("#mafia-clans .shelf")
        await page.locator(".clan-item .clan-open").click()
        await page.wait_for_selector("#mafia-family:not(.hidden)")

        await page.locator("#mafia-tabs .chip", has_text="Имущество").click()
        await page.wait_for_selector("#mafia-estate:not(.hidden)")
        assert await page.locator(".vault-sum").inner_text() == "400 💰"
        heads = await page.locator("#mafia-estate .shelf-head").all_inner_texts()
        assert heads == [
            "Сейф семьи", "Склад семьи · 1 из 30",
            "🅿️ Парковка особняка · 0 из 3", "Ограбления",
        ]
        # Полок тридцать: занятые с картинкой, свободные с плюсом
        assert await page.locator("#shelf-grid .shelf-slot").count() == 30
        assert await page.locator("#shelf-grid .shelf-slot.free").count() == 29

        await page.evaluate(
            """() => {
                window.mafiaAction = (payload) => {
                    window.sent = payload;
                    return Promise.resolve();
                };
            }"""
        )
        # Сейф: «Внести» спрашивает сумму окном
        await page.locator("#mafia-estate .btn", has_text="Внести").click()
        await page.wait_for_selector("#sheet:not(.hidden)")
        await page.fill("#vault-sum", "250")
        await page.locator("#sheet-list .btn", has_text="Подтвердить").click()
        await page.wait_for_function("() => window.sent")
        assert await page.evaluate("window.sent") == {
            "action": "deposit", "amount": 250
        }

        # Вещь с полки забирают тем же окном, и в нём сказано, чья она
        await page.evaluate("() => { window.sent = null; }")
        await page.locator("#shelf-grid .shelf-slot:not(.free)").click()
        await page.wait_for_selector("#sheet:not(.hidden)")
        assert "Марла" in await page.locator("#sheet-note").inner_text()
        await page.locator("#sheet-list .btn", has_text="Забрать себе").click()
        await page.wait_for_function("() => window.sent")
        assert await page.evaluate("window.sent") == {"action": "take", "item": 1}

        # А на свободную полку кладут из своего рюкзака
        await page.evaluate("() => { window.sent = null; }")
        await page.locator("#shelf-grid .shelf-slot.free").first.click()
        await page.wait_for_selector("#sheet:not(.hidden)")
        assert "Свободных полок: 29" in await page.locator(
            "#sheet-note"
        ).inner_text()
        await page.locator("#sheet-list .btn", has_text="Положить").click()
        await page.wait_for_function("() => window.sent")
        assert await page.evaluate("window.sent") == {"action": "stash", "item": 1}
        await browser.close()


async def test_the_war_opens_from_the_family_and_comes_back_to_it(server, db):
    """Территории — вкладка своей семьи, и «назад» возвращает в особняк.

    Раньше вход в войну стоял рядом со списком кланов и уводил на
    карту: выйти из территорий можно было только через город, и семья
    со всеми её вкладками пропадала.
    """
    from bot.webapp.turf import build_war
    from tests.test_turf import NOW, family

    don, _, _ = await family(db)
    board = await build_war(db, don, None, NOW)
    player = make_player("mafia_mansion")
    card = build_card(player, TOKEN, viewer_id=player.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, turf=board)
        await mansion_pages(page, don_mansion(opened=False), don_mansion())
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "mafia")
        await page.wait_for_selector("#mafia-clans .shelf")
        await page.locator(".clan-item .clan-open").click()
        await page.wait_for_selector("#mafia-family:not(.hidden)")

        # Вкладка стоит среди вкладок семьи, а не рядом со списком
        await page.locator("#mafia-tabs .chip", has_text="Территории").click()
        await page.wait_for_selector("#turf:not(.hidden)")
        await page.evaluate("stopTurfPoll()")
        assert await page.locator("#turf-back").inner_text() == "← В особняк"

        # И возвращает она туда, откуда пришли, — с вкладками на месте
        await page.locator("#turf-back").click()
        await page.wait_for_selector("#mafia:not(.hidden)")
        chips = await page.locator("#mafia-tabs .chip").all_inner_texts()
        assert "👔 Состав" in chips and "🚩 Территории" in chips
        await browser.close()


async def test_a_stranger_clan_opens_with_its_roster_alone(server):
    """Чужой клан открывается одним составом: имущество и настройки — свои."""
    player = make_player("mafia_mansion")
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    # Тот же клан, но боец в нём не состоит: смотрит со стороны
    from bot.webapp.clans import build_clan_page, build_mansion

    _, roster = a_family()
    guest = make_player("mafia_mansion")
    listing = build_mansion(guest, [roster.clan], [], TOKEN)
    opened = build_mansion(
        guest, [roster.clan], [], TOKEN,
        opened=build_clan_page(guest, roster, bot_token=TOKEN),
    )

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card)
        await mansion_pages(page, listing, opened)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "mafia")
        await page.wait_for_selector("#mafia-clans .shelf")

        # В списке у одиночки одна вкладка — он сам
        assert await page.locator("#mafia-tabs .chip").all_inner_texts() == [
            "🎩 Кланы"
        ]
        assert await page.locator("#mafia-family").is_hidden()
        assert await page.locator("#mafia-estate").is_hidden()

        await page.locator(".clan-item .clan-open").click()
        await page.wait_for_selector("#mafia-family:not(.hidden)")
        # У чужой семьи только состав: ни сейфа, ни настроек, ни войны
        assert await page.locator("#mafia-tabs .chip").all_inner_texts() == [
            "← Кланы", "👔 Состав"
        ]
        rows = await page.locator("#mafia-family .clan-row").all_inner_texts()
        assert len(rows) == 3 and "Растафарайчик" in rows[0]
        assert await page.locator("#mafia-family .btn").count() == 0

        # И назад к списку — той же лентой
        await page.locator("#mafia-tabs .chip", has_text="← Кланы").click()
        await page.wait_for_selector("#mafia-clans:not(.hidden)")
        await browser.close()


# ---------- выборы мэра ----------


async def election_states(db):
    """Администрация в выдвижение и в день голосования, плюс бюллетень."""
    from bot.election_service import nominate, state, vote
    from bot.webapp.elections import ballot_payload, build_elections
    from tests.test_elections import SUNDAY, WEDNESDAY, citizen

    marla = await citizen(db, 1, "Марла")
    tyler = await citizen(db, 2, "Тайлер Дёрден")
    await nominate(db, marla, "Снесу казино.", now=WEDNESDAY)
    await nominate(db, tyler, "Правил не будет.", now=WEDNESDAY)
    voter = await citizen(db, 3, "Боец", where="bar")

    nom = build_elections(voter, await state(db, voter, WEDNESDAY), WEDNESDAY)
    sheet = await state(db, voter, SUNDAY)
    ballot = ballot_payload(sheet)
    await vote(db, voter, 1, now=SUNDAY)
    done = ballot_payload(await state(db, voter, SUNDAY))
    return voter, nom, ballot, done


async def open_admin(pw, server, who, body):
    card = build_card(who, TOKEN, viewer_id=who.user_id)
    browser, page = await open_page(pw, server, card, elections=body)
    await page.wait_for_selector("#hero:not(.hidden)")
    await open_screen(page, "elections")
    await page.wait_for_selector("#elections-body .shelf")
    return browser, page


async def test_the_administration_takes_a_candidacy(server, db):
    """Экран администрации: фаза, кандидаты с программами и бланк."""
    voter, nom, _, _ = await election_states(db)

    async with async_playwright() as pw:
        browser, page = await open_admin(pw, server, voter, nom)

        heads = await page.locator("#elections-body .shelf-head").all_inner_texts()
        assert heads == [
            "Выдвижение кандидатов", "Выдвинуть кандидатуру", "Кандидаты",
        ]
        # Отсчёт до субботы меряется днями, а не минутами
        cycle = await page.locator("#elections-body .shelf").first.inner_text()
        # Кресло не пустует никогда: пока живого мэра нет, город ведёт
        # управа — она же стоит в бюллетене последней строкой
        assert "Городская управа" in cycle
        assert ":" not in cycle.split("До конца этапа")[1]

        rows = await page.locator("#elections .candidate").all_inner_texts()
        assert len(rows) == 3
        assert "Снесу казино." in rows[0] and "Правил не будет." in rows[1]
        assert "Городская управа" in rows[2]
        # Бланк программы на месте, и в нём есть потолок
        area = page.locator("#election-program")
        assert await area.get_attribute("maxlength") == "400"
        await browser.close()


async def test_the_ballot_comes_with_the_card_and_takes_one_vote(server, db):
    """Бюллетень встаёт поверх экрана сам, и голос в нём один."""
    voter, _, ballot, _ = await election_states(db)
    card = build_card(voter, TOKEN, viewer_id=voter.user_id)
    card["ballot"] = ballot

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card)
        await page.wait_for_selector("#hero:not(.hidden)")
        await page.wait_for_selector("#ballot-veil:not(.hidden)")

        assert await page.locator("#ballot-head").inner_text() == "🗳 Выборы мэра"
        rows = await page.locator("#ballot-list .ballot-row").all_inner_texts()
        assert rows == ["Марла", "Тайлер Дёрден", "Городская управа"]

        # Пока никто не выбран, голосовать не дают
        go = page.locator("#ballot-buttons .btn").first
        assert await go.is_disabled()
        await page.locator("#ballot-list .ballot-row").first.click()
        assert await go.is_enabled()

        # Закрыл лист — в углу осталась плашка с отсчётом
        await page.locator("#ballot-buttons .btn").last.click()
        assert await page.locator("#ballot-veil").is_hidden()
        chip = page.locator("#vote-chip")
        assert await chip.is_visible()
        assert "Идут выборы" in await chip.inner_text()
        # И она открывает лист обратно
        await chip.click()
        assert await page.locator("#ballot-veil").is_visible()
        await browser.close()


async def test_the_voted_see_their_mark_and_not_a_second_form(server, db):
    """Проголосовал — показываем отметку, а не второй бланк."""
    voter, _, _, done = await election_states(db)
    card = build_card(voter, TOKEN, viewer_id=voter.user_id)
    card["ballot"] = done

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card)
        await page.wait_for_selector("#hero:not(.hidden)")
        await page.wait_for_selector("#ballot-veil:not(.hidden)")

        assert "Твой голос отдан" in await page.locator("#ballot-note").inner_text()
        rows = await page.locator("#ballot-list .ballot-row").all_inner_texts()
        assert rows == ["✅ Марла"], "одна строка с отметкой, а не бланк"
        buttons = await page.locator("#ballot-buttons .btn").all_inner_texts()
        assert buttons == ["Закрыть"]

        await page.locator("#ballot-buttons .btn").click()
        chip = page.locator("#vote-chip")
        assert "Голос отдан" in await chip.inner_text()
        assert "done" in (await chip.get_attribute("class"))
        await browser.close()


async def test_a_quiet_month_shows_no_ballot_at_all(server, db):
    """Вне голосования ни листа, ни плашки: показывать нечего."""
    from tests.test_elections import citizen

    voter = await citizen(db, 3, "Боец", where="bar")
    card = build_card(voter, TOKEN, viewer_id=voter.user_id)
    card["ballot"] = {
        "shown": False, "phase": "quiet", "title": "До выборов", "day": "",
        "seconds_left": 0, "mine": 0, "candidates": [],
        "mayor": {"user_id": 0, "name": ""},
    }

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card)
        await page.wait_for_selector("#hero:not(.hidden)")
        assert await page.locator("#ballot-veil").is_hidden()
        assert await page.locator("#vote-chip").is_hidden()
        await browser.close()

# ---------- участок: дежурная часть, розыск и свои дела ----------


async def station_states(db):
    """Участок глазами сотрудника и глазами пострадавшего."""
    from bot.webapp.driving import build_police
    from bot.webapp.police import build_police_board
    from tests.test_police import a_case, cop, weaken
    from tests.test_robbery import NOW, family, make_player, stand

    officer = await cop(db, 80, "Сержант Марла")
    don, squad, clan = await family(db)
    await stand(db, squad, "vcpd")
    don = await weaken(db, don.user_id)
    victim = make_player(50, "Прохожий", where="vcpd", credits=2_000)
    await db.save_player(victim)
    await a_case(db, victim.user_id, don.user_id, loot=240, filed=True)
    await a_case(db, victim.user_id, squad[1], loot=0, place="casino")
    await db.add_to_service_vault("police", 1_400)

    sheet = build_police(officer)
    sheet.update(await build_police_board(db, officer, NOW))
    mine = build_police(victim)
    mine.update(await build_police_board(db, victim, NOW))
    return officer, victim, sheet, mine


async def open_station(pw, server, who, body):
    card = build_card(who, TOKEN, viewer_id=who.user_id)
    browser, page = await open_page(pw, server, card, police=body)
    await page.wait_for_selector("#hero:not(.hidden)")
    await open_screen(page, "police")
    await page.wait_for_selector("#police-body .shelf")
    return browser, page


async def test_the_chiefs_office_holds_the_budget_the_rack_and_the_garage(
    server, db
):
    """Кабинет начальника: бюджет, стойка с формой и гараж.

    Открывает его должность, а не значок: в дежурную часть ходят все
    сотрудники, за форму и казну отвечает один.
    """
    from bot.duty_service import take
    from bot.webapp.driving import build_police
    from bot.webapp.police import build_police_board
    from tests.test_duty import chief, patrolman

    boss = await chief(db)
    await take(db, boss, "chief_helmet")
    await db.add_to_service_vault("police", 2_400)
    # И одна вещь на складе кабинета: полки у него те же, что у семьи
    from bot.duty_service import stash

    spare = await db.add_gear(boss.user_id, "wraps")
    boss.gear = await db.list_gear(boss.user_id)
    await stash(db, boss, spare.id, now_ts())
    boss = await db.get_player(boss.user_id)
    sheet = build_police(boss)
    sheet.update(await build_police_board(db, boss, now_ts()))

    async with async_playwright() as pw:
        browser, page = await open_station(pw, server, boss, sheet)

        chips = await page.locator("#police-tabs .chip").all_inner_texts()
        assert chips == ["🚓 Дежурная часть", "🗄 Кабинет", "🚩 Территории"]

        await page.locator("#police-tabs .chip", has_text="Кабинет").click()
        heads = await page.locator("#police-body .shelf-head").all_inner_texts()
        assert heads[0] == "Бюджет"
        assert heads[1] == "Дележ премии"
        assert heads[2] == "Форма начальника · 1 из 13"
        assert heads[3] == "Склад кабинета · 1 из 15"
        # Гаража в кабинете нет: машины выдают сотрудникам, и стоит он
        # на экране дежурной части, а не за дверью начальника
        assert len(heads) == 4

        # Склад — те же полки, что в особняке: вещь на полке и пустые
        # клетки под остальные
        store = page.locator("#police-body .shelf").nth(3)
        assert await store.locator(".shelf-slot").count() == 15
        assert await store.locator(".shelf-slot.free").count() == 14

        said = await page.locator("#police-body").inner_text()
        assert "2 400" in said.replace("\u00a0", " "), "казна на виду"

        # Стойка: одиннадцать вещей, одна на руках
        rows = page.locator("#police-body .neighbour")
        assert await rows.count() == 13
        taken = page.locator("#police-body .neighbour", has_text="Каска")
        assert "на руках" in await taken.inner_text()
        assert await taken.locator(".btn").inner_text() == "Сдать"
        free = page.locator("#police-body .neighbour", has_text="Белые перчатки")
        assert await free.locator(".btn").inner_text() == "Получить"
        await browser.close()

    # А у патрульного кабинета нет вовсе: ни вкладки, ни стойки
    patrol = await patrolman(db)
    plain = build_police(patrol)
    plain.update(await build_police_board(db, patrol, now_ts()))
    async with async_playwright() as pw:
        browser, page = await open_station(pw, server, patrol, plain)
        chips = await page.locator("#police-tabs .chip").all_inner_texts()
        assert chips == ["🚩 Территории"]
        await browser.close()


async def test_the_station_shows_the_weekly_pool_to_every_officer(server, db):
    """Полка бонусов: три дела, лестница и дележ пулла.

    Счёт недели видит каждый сотрудник — зарабатывают его вместе, — а
    кнопки дележа стоят только у начальника: это его слово.
    """
    from bot.bonus_service import note_arrest
    from bot.webapp.driving import build_police
    from bot.webapp.police import build_police_board
    from tests.test_duty import chief, patrolman

    boss = await chief(db)
    for _ in range(7):
        await note_arrest(db, "police", now_ts())

    sheet = build_police(boss)
    sheet.update(await build_police_board(db, boss, now_ts()))
    async with async_playwright() as pw:
        browser, page = await open_station(pw, server, boss, sheet)

        box = page.locator("#police-body .shelf", has_text="Бонусы недели")
        said = await box.inner_text()
        assert "Задержания" in said and "Освобождения" in said
        assert "Охрана" in said
        assert "Сделано 7 задержаний" in said
        # Вторая ступень взята, третья названа следующей
        rows = box.locator(".bonus-row")
        arrests = rows.first
        assert "500" in await arrests.locator(".bonus-award").inner_text()
        assert await arrests.locator(".bonus-step").count() == 4
        assert await arrests.locator(".bonus-step.now").count() == 1
        assert "до 10 ещё 3" in await arrests.inner_text()
        # Как делят — строкой, а кнопки дележа стоят в кабинете
        assert "Делим: поровну" in said
        assert await box.locator(".chip").count() == 0

        # Кабинет: та же настройка, но уже кнопками
        await page.locator("#police-tabs .chip", has_text="Кабинет").click()
        shelf = page.locator("#police-body .shelf", has_text="Дележ премии")
        chips = await shelf.locator(".chip").all_inner_texts()
        assert chips == ["Поровну", "По должностям"]
        assert "уйдут сотрудникам сами" in await shelf.inner_text()
        await browser.close()

    # Патрульный читает тот же счёт, но кнопок дележа у него нет
    plain = await patrolman(db)
    body = build_police(plain)
    body.update(await build_police_board(db, plain, now_ts()))
    async with async_playwright() as pw:
        browser, page = await open_station(pw, server, plain, body)
        box = page.locator("#police-body .shelf", has_text="Бонусы недели")
        assert "Сделано 7 задержаний" in await box.inner_text()
        assert await box.locator(".bonus-split .chip").count() == 0
        await browser.close()


async def test_the_station_opens_the_war_for_the_badge(server, db):
    """Город тоже воюет за точки, и вход в войну у него в участке."""
    from bot.webapp.turf import build_war
    from tests.test_turf import NOW

    officer, _, sheet, _ = await station_states(db)
    board = await build_war(db, officer, None, NOW)

    async with async_playwright() as pw:
        card = build_card(officer, TOKEN, viewer_id=officer.user_id)
        browser, page = await open_page(
            pw, server, card, police=sheet, turf=board
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "police")
        await page.wait_for_selector("#police-body .shelf")

        await page.locator("#police-tabs .chip", has_text="Территории").click()
        await page.wait_for_selector("#turf:not(.hidden)")
        await page.evaluate("stopTurfPoll()")
        assert await page.locator("#turf-back").inner_text() == "← В участок"
        await page.locator("#turf-back").click()
        await page.wait_for_selector("#police:not(.hidden)")
        await browser.close()


async def test_the_duty_board_belongs_to_the_badge(server, db):
    """Сводка по городу — сотруднику: розыск, нападения и копилка."""
    officer, _, sheet, _ = await station_states(db)

    async with async_playwright() as pw:
        browser, page = await open_station(pw, server, officer, sheet)

        heads = await page.locator("#police-body .shelf-head").all_inner_texts()
        # Гараж участка стоит первым: машину берут, идя мимо, а сводку
        # читают сидя
        assert heads[0].startswith("🚓 Гараж участка")
        assert heads[1:6] == [
            "Дежурная часть", "🏆 Бонусы недели", "В розыске", "Нападения",
            "Служба в полиции",
        ]

        # В копилке то, что положили, а норма считается от нападений.
        # Полку ищем по заголовку: первой на экране стоит уже не она, а
        # гараж, и «первая полка» однажды снова окажется другой
        duty = await page.locator(
            "#police-body .shelf", has_text="Дежурная часть"
        ).first.inner_text()
        # Тысячи разделены неразрывным пробелом — так их пишет `num`
        assert "1\u00a0400 💰" in duty and "На службе" in duty

        # Розыск: по кому ордер и на сколько
        hunted = await page.locator("#police-body .case.wanted").all_inner_texts()
        assert len(hunted) == 1 and "Дон-1" in hunted[0]

        # Нападений два, и видно, какое из них с заявлением
        cases = await page.locator(
            "#police-body .shelf", has_text="Нападения"
        ).first.locator(".case").all_inner_texts()
        assert len(cases) == 2
        assert any("в розыске" in one for one in cases)
        assert any("без заявления" in one for one in cases)
        await browser.close()


async def test_the_victim_sees_only_his_own_cases(server, db):
    """Пострадавшему — свои дела и кнопка заявления. Сводки у него нет."""
    _, victim, _, mine = await station_states(db)

    async with async_playwright() as pw:
        browser, page = await open_station(pw, server, victim, mine)

        heads = await page.locator("#police-body .shelf-head").all_inner_texts()
        # Сводки по городу у штатского нет, а витрина службы есть: в
        # полицию приходят с улицы, и дверь должна быть видна
        assert heads == ["Твои дела", "Служба в полиции"]
        assert await page.locator("#police-body .case").count() == 2
        # Заявление пишут по тому делу, по которому его ещё нет
        buttons = await page.locator(
            "#police-body .shelf", has_text="Твои дела"
        ).first.locator(".btn").all_inner_texts()
        assert buttons == ["Написать заявление"]
        await browser.close()


async def test_the_station_tells_the_jailed_how_long_he_sits(server, db):
    """Сидящему первым делом говорят срок, а не про права."""
    from bot.webapp.driving import build_police
    from bot.webapp.police import build_police_board
    from bot.police_service import jail
    from bot.game.health import now_ts
    from tests.test_robbery import make_player

    one = make_player(50, "Мафиози", where="vcpd")
    await db.save_player(one)
    await jail(db, one.user_id, now_ts())
    one = await db.get_player(one.user_id)
    body = build_police(one)
    body.update(await build_police_board(db, one, now_ts()))

    async with async_playwright() as pw:
        browser, page = await open_station(pw, server, one, body)
        first = await page.locator("#police-body .shelf").first.inner_text()
        assert "Ты сидишь" in first and "Из тюрьмы не выходят" in first
        assert "1-я" in first
        await browser.close()


async def test_the_badge_arrests_and_steps_in_from_the_house(server, db):
    """У значка свои кнопки: задержать разыскиваемого и вмешаться в драку."""
    from bot.robbery_service import RobberyService
    from bot.webapp.crowd import build_crowd
    from tests.test_police import a_case, cop
    from tests.test_robbery import (
        NOW, family, licensed, make_player, stand,
    )

    officer = await cop(db, 80, "Сержант", where="bar")
    don, squad, _ = await family(db)
    await stand(db, squad, "bar")
    victim = make_player(50, "Прохожий", where="bar")
    await db.save_player(victim)
    await licensed(db, [don.user_id], 1)
    await a_case(db, victim.user_id, don.user_id, loot=200, filed=True)

    service = RobberyService(db)
    try:
        board = await build_crowd(db, officer, service, NOW)
        raid = await service.rob(
            await db.get_player(don.user_id), victim.user_id, now=NOW
        )
        live = await build_crowd(db, officer, service, NOW)
    finally:
        await service.close()

    async with async_playwright() as pw:
        card = build_card(officer, TOKEN, viewer_id=officer.user_id)
        browser, page = await open_page(pw, server, card, crowd=board)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "crowd")
        await page.wait_for_selector("#crowd-body .shelf")
        await page.evaluate("stopCrowdPoll()")

        # Разыскиваемый помечен, и у него кнопка задержания
        rows = await page.locator("#crowd .neighbour").all_inner_texts()
        assert any("🔎 Дон-1" in one for one in rows)
        buttons = await page.locator("#crowd .neighbour .btn").all_inner_texts()
        assert buttons == ["🚔 Задержать"]

        # А в идущей драке — кнопка вмешательства, и без лицензии
        await page.evaluate("(data) => renderCrowd(data)", live)
        fight = page.locator("#crowd .neighbour.fight")
        assert await fight.count() == 1
        assert await fight.locator(".btn").inner_text() == "🚔 Вмешаться"
        await browser.close()

# ---------- кто здесь: соседи по дому и ограбления ----------


async def house_states(db):
    """Два состояния дома: список соседей и идущая в нём драка."""
    from bot.robbery_service import RobberyService
    from bot.webapp.crowd import build_crowd
    from tests.test_robbery import NOW, family, licensed, make_player

    don, squad, _ = await family(db)
    victim = make_player(50, "Прохожий", credits=2_400)
    await db.save_player(victim)
    sleeper = make_player(51, "Марла", level=7, clazz="rogue")
    sleeper.seen_at = NOW - 90_000
    await db.save_player(sleeper)
    await licensed(db, [don.user_id, squad[1]], 3)
    don = await db.get_player(don.user_id)

    service = RobberyService(db)
    try:
        board = await build_crowd(db, don, service, NOW)
        raid = await service.rob(don, victim.user_id, now=NOW)
        await service.join(raid.id, await db.get_player(squad[1]), now=NOW)
        for one in list(raid.paired):
            if raid.finished:
                break
            await service.choose(raid.id, one, "attack", "head")
            if raid.finished:
                break
            await service.choose(raid.id, one, "block", "belly")
        live = await build_crowd(db, don, service, NOW)
    finally:
        await service.close()
    return don, board, live


async def open_crowd(pw, server, don, body):
    """Открыть список дома с готовым ответом и погасить опрос.

    Ждём либо полку соседей, либо доску драки: в доме, где дерутся,
    списка нет вовсе.
    """
    card = build_card(don, TOKEN, viewer_id=don.user_id)
    browser, page = await open_page(pw, server, card, crowd=body)
    await page.wait_for_selector("#hero:not(.hidden)")
    await open_screen(page, "crowd")
    await page.wait_for_selector("#crowd-body .shelf, #crowd-body .raid-board")
    await page.evaluate("stopCrowdPoll()")
    return browser, page


async def test_the_house_shows_who_is_here_and_who_can_be_robbed(server, db):
    """Список дома: кто в сети, чья семья и у кого кнопка нападения."""
    don, board, _ = await house_states(db)

    async with async_playwright() as pw:
        browser, page = await open_crowd(pw, server, don, board)

        rows = await page.locator("#crowd .neighbour").all_inner_texts()
        assert len(rows) == 4, "двое своих, прохожий и спящая"
        joined = "\n".join(rows)
        assert "Коза Ностра" in joined and "Прохожий" in joined

        # Кнопка нападения одна: своих не трогают, спящую не достать
        buttons = await page.locator("#crowd .neighbour .btn").all_inner_texts()
        assert buttons == ["💰 Ограбить"]
        # А почему нельзя — написано, а не спрятано
        whys = await page.locator("#crowd .neighbour-why").all_inner_texts()
        assert "Свои." in whys and any("сети" in one for one in whys)

        # Ушедшая стоит последней и приглушена
        last = page.locator("#crowd .neighbour").last
        assert "Марла" in await last.inner_text()
        assert "away" in (await last.get_attribute("class"))
        await browser.close()


async def test_the_house_opens_a_card_for_everyone_who_stands_in_it(server, db):
    """Значок ℹ️ стоит у каждой строки дома — и у соседа, и у городового.

    Кто перед тобой — первый вопрос и к тому, кого собираешься взять за
    карман, и к тому, кто пришёл за тобой. Прежде карточку открывал
    только список клуба, а в доме её не было вовсе: там человека
    узнавали по нику и уровню.
    """
    from bot.game.patrol import officer_id, where_now
    from bot.patrol_service import officer_card
    from bot.robbery_service import RobberyService
    from bot.webapp.crowd import build_crowd
    from tests.test_robbery import NOW, make_player as a_man

    here = where_now(0, NOW)
    me = a_man(42, "Тайлер", where=here)
    me.seen_at = NOW
    await db.save_player(me)
    one = a_man(50, "Прохожий", where=here)
    one.seen_at = NOW
    await db.save_player(one)

    service = RobberyService(db)
    try:
        board = await build_crowd(db, me, service, NOW)
    finally:
        await service.close()

    async with async_playwright() as pw:
        browser, page = await open_crowd(pw, server, me, board)

        # Строк три: двое городовых и прохожий, и значок у каждой
        rows = page.locator("#crowd .neighbour")
        assert await rows.count() == 3
        assert await rows.locator(".fighter-info").count() == 3

        # И строка у них одна на всех: портрета нет ни у городового, ни
        # у соседа. Лицо городового делило список надвое по тому, кто
        # чей, а не по тому, что с человеком в этом доме можно сделать.
        # Ищем не `img`: не приехавший портрет подменялся значком, и по
        # одной картинке проверка прошла бы и с лицом в строке
        assert await rows.locator(".neighbour-face").count() == 0
        assert not any(
            "picture" in one for one in board["crowd"]
        ), "лицо ушло из ответа, а не пряталось стилем"
        # И раскладка общая: своя стояла под лицо слева
        shapes = await page.evaluate(
            "() => [...document.querySelectorAll('#crowd .neighbour')]"
            "        .map((o) => getComputedStyle(o).display)"
        )
        assert len(set(shapes)) == 1, shapes

        async def card_of(route):
            await route.fulfill(
                status=200, content_type="application/json",
                body=json.dumps(officer_card(officer_id(0, 0), me.level, TOKEN)),
            )

        await page.route("**/api/card*", card_of)
        await page.locator("#crowd .neighbour.patrol .fighter-info").first.click()
        await page.wait_for_selector(".sheet-doll")

        assert "Патрульный Пит Валдес" in await page.locator(
            "#sheet-title"
        ).inner_text()
        assert "патруль" in await page.locator("#sheet-note").inner_text()
        await browser.close()


async def test_the_robbery_panel_shows_both_sides_and_the_log(server, db):
    """Панель драки: доска как в групповом бою, журнал судьи и кнопки."""
    don, _, live = await house_states(db)
    fight = live["fight"]
    assert fight is not None and fight["log"], "судье было что сказать"

    async with async_playwright() as pw:
        browser, page = await open_crowd(pw, server, don, live)

        head = await page.locator("#crowd .fight-round").inner_text()
        assert "Прохожий" in head and "раунд" in head
        assert "Ход драки" in await page.locator(
            "#crowd .fight-log .shelf-head"
        ).inner_text()

        # Доска та же, что в групповом бою: свои слева, чужие справа.
        # Счёт карт сверяем с ответом: пара в раунде достаётся не всем,
        # и у кого её нет — внизу справа пусто
        board = page.locator("#crowd .raid-board")
        assert await board.count() == 1
        mine = await board.locator(".raid-you").inner_text()
        assert "— ты" in mine
        foe = fight["foe"]
        assert await board.locator(".raid-mates .stack-card").count() == (
            len(fight["red"]) - 1
        ), "один напал, второй вмешался"
        assert await board.locator(".raid-foes .stack-card").count() == (
            len(fight["blue"]) - 1 if foe else len(fight["blue"])
        )
        theirs = await board.locator(".raid-foes").inner_text()
        assert "Прохожий" in theirs
        if foe:
            assert foe["name"] in await board.locator(
                ".boss-card.mine"
            ).inner_text()

        # Галочка хода — только у своих: чужой бросок не наш
        you = next(one for one in fight["red"] if one["is_self"])
        mark = "💀" if not you["alive"] else ("✅" if you["acted"] else "⏳")
        assert mark in mine
        assert "⏳" not in theirs and "✅" not in theirs

        lines = await page.locator("#crowd .fight-log .log-line").all_inner_texts()
        said = [one for turn in fight["log"] for one in turn["lines"]]
        assert len(lines) == len(said)
        assert lines[0] == said[-1], "свежее сверху"

        # Ход сделан — слов «ход принят» нет: галочка на доске уже
        # сказала то же самое, а под доской остаются заготовки
        waiting = json.loads(json.dumps(live))
        waiting["fight"].update({"acted": True, "alive": True, "paired": True})
        for one in waiting["fight"]["red"]:
            if one["is_self"]:
                one.update({"acted": True, "alive": True})
        await page.evaluate("(data) => renderCrowd(data)", waiting)
        assert "Ход принят" not in await page.locator("#crowd-body").inner_text()
        assert "✅" in await page.locator("#crowd .raid-you").inner_text()
        assert await page.locator("#crowd #crowd-go").count() == 0
        await browser.close()


async def test_the_map_counts_the_neighbours_in_the_corner(server, db):
    """Значок в углу карты: сколько народу в доме и идёт ли в нём драка."""
    from bot.webapp.citymap import build_map

    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    city = build_map(
        player, crowd={"total": 4, "online": 3, "fights": 0}
    )
    hot = build_map(player, crowd={"total": 4, "online": 3, "fights": 1})

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, city=city)
        await page.wait_for_selector("#hero:not(.hidden)")
        await page.locator("#tab-map").click()
        await page.wait_for_selector("#map:not(.hidden)")
        await page.wait_for_selector(".zone-house")

        chip = page.locator("#map-crowd")
        assert await chip.is_visible()
        assert await chip.inner_text() == "👥 3 из 4"
        assert "hot" not in (await chip.get_attribute("class"))

        # Пошла драка — значок краснеет и считает уже её
        await page.evaluate(
            "(data) => { renderMap(data); }", hot
        )
        assert await chip.inner_text() == "⚔️ 1 · 👥 3"
        assert "hot" in (await chip.get_attribute("class"))
        await browser.close()


async def test_an_empty_house_hides_the_corner_chip(server, db):
    """Никого рядом — значка нет: пустой счётчик только мешает."""
    from bot.webapp.citymap import build_map

    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    city = build_map(player, crowd={"total": 0, "online": 0, "fights": 0})

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, city=city)
        await page.wait_for_selector("#hero:not(.hidden)")
        await page.locator("#tab-map").click()
        await page.wait_for_selector("#map:not(.hidden)")
        await page.wait_for_selector(".zone-house")

        assert await page.locator("#map-crowd").is_hidden()
        await browser.close()


async def test_the_family_page_shows_the_garage_and_the_licences(server, db):
    """Имущество семьи: три места в гараже, лицензии и цель недели."""
    from bot.game.robbery import GOAL_REWARD, WEEKLY_GOAL
    from bot.webapp.clans import build_clan_page, build_estate, build_mansion

    from bot.game.robbery import ATTACKS_PER_LICENCE, LICENCE_PRICE

    don, roster = a_family(vault=400)
    estate = build_estate(
        don, [], cars=[],
        licences={"left": 24, "bought": 1, "pack": ATTACKS_PER_LICENCE,
                  "price": LICENCE_PRICE},
        attacks=7, paid=0,
    )
    listing = build_mansion(don, [roster.clan], [], TOKEN)
    opened = build_mansion(
        don, [roster.clan], [], TOKEN,
        opened=build_clan_page(don, roster, [], [], estate, TOKEN),
    )

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, build_card(
            don, TOKEN, viewer_id=don.user_id
        ))
        await mansion_pages(page, listing, opened)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "mafia")
        await page.wait_for_selector("#mafia-clans .shelf")
        await page.locator(".clan-item .clan-open").click()
        await page.wait_for_selector("#mafia-family:not(.hidden)")
        await page.locator("#mafia-tabs .chip", has_text="Имущество").click()
        await page.wait_for_selector("#mafia-estate:not(.hidden)")

        # Парковка: три места, и все пустые — ставить нечего
        heads = await page.locator("#mafia-estate .shelf-head").all_inner_texts()
        assert "🅿️ Парковка особняка · 0 из 3" in heads
        assert "Ограбления" in heads
        parking = page.locator(
            "#mafia-estate .shelf", has_text="Парковка особняка"
        )
        assert await parking.locator(".car").count() == 0
        assert "Машину покупают или снимают" in await parking.inner_text()
        assert "Гараж общий" in await parking.inner_text()

        shop = await page.locator("#mafia-estate .shelf").last.inner_text()
        # Нападений на руках, размер пачки и доля — всё числом
        assert "24" in shop and "10%" in shop
        assert f"{ATTACKS_PER_LICENCE} нападений, без срока" in shop
        assert "не сгорают" in shop
        assert f"7 из {WEEKLY_GOAL}" in shop
        assert str(GOAL_REWARD // 1000) in shop
        await browser.close()

async def test_the_battle_form_asks_four_questions(server, db):
    """Форма сбора: чем дерутся, сколько зовут, кого и сколько ждут.

    Раньше тут стояли четыре готовые кнопки, и всё остальное решалось
    за игрока. Теперь спрашивают — и выбранное уходит на сервер одним
    нажатием.
    """
    from bot.webapp.battle import build_battle

    player = make_player("fight_club")
    player.level = 7
    await db.save_player(player)
    body = await build_battle(db, player, None)
    card = build_card(player, TOKEN, viewer_id=player.user_id)

    sent = []
    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, battle=body)
        await page.route("**/api/battle", lambda route: (
            sent.append(route.request.post_data)
            if route.request.method == "POST" else None
        ) or route.fulfill(
            status=200, content_type="application/json", body=json.dumps(body)
        ))
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "club")
        await page.evaluate("pickClubSection('battle')")
        # Форма живёт под кнопкой «Создать бой» — сперва открываем её
        await page.get_by_role("button", name="Создать бой").click()
        await page.wait_for_selector("#battle-body .form-row")
        await page.evaluate("stopWatchingBattle()")

        labels = await page.locator("#battle-body .form-label").all_inner_texts()
        assert labels == [
            "Бой", "Чем", "С каждой стороны", "Уровень соперников", "На сбор",
        ]
        # Бойцов от двух до десяти — по чипу на число
        sizes = page.locator("#battle-body .form-row").nth(2)
        assert await sizes.locator(".chip").all_inner_texts() == [
            str(one) for one in range(2, 11)
        ]
        waits = page.locator("#battle-body .form-row").last
        assert await waits.locator(".chip").all_inner_texts() == [
            "3 мин", "5 мин", "10 мин",
        ]

        # Отвечаем на все четыре и собираем
        await page.locator("#battle-body .chip", has_text="кулачный").click()
        await sizes.locator(".chip", has_text="7").click()
        await page.locator("#battle-body .chip", has_text="Только мой").click()
        await page.locator("#battle-body .chip", has_text="10 мин").click()
        await page.locator("#battle-body .btn", has_text="Собрать").click()
        await page.wait_for_timeout(300)

        assert json.loads(sent[-1]) == {
            "action": "open", "kind": "team", "mode": "fist", "size": 7,
            "levels": "same", "wait": 10,
        }

        # Королевская битва спрашивает то же самое, только бойцов там всего
        await page.locator("#battle-body .chip", has_text="Королевская").click()
        await page.wait_for_timeout(200)
        labels = await page.locator("#battle-body .form-label").all_inner_texts()
        assert labels[2] == "Бойцов"
        await browser.close()


# ---------- турнирная арена ----------


async def test_the_arena_paints_the_bracket_as_a_tree(server, db):
    """Сетка плей-офф: круг — колонка, исход — клетка с галкой.

    Дерево в ширину телефона не помещается, и доска ездит вбок: это
    дешевле, чем список пар, из которого не видно, откуда боец пришёл.
    Финальная колонка золотая и с кубком — за него и дерутся.
    """
    from datetime import datetime, timedelta, timezone

    from bot.arena_service import sign_up, sweep
    from bot.game.arena import CONFIRM_SECONDS, round_at
    from bot.webapp.arena import build_arena
    from tests.test_robbery import make_player as a_fighter

    msk = timezone(timedelta(hours=3))
    noon = int(
        datetime(2026, 10, 18, 13, 0, tzinfo=msk).timestamp()
    )

    class Duels:
        async def start_duel(self, *args, on_finish=None, **rest):
            return None

    for number in range(1, 5):
        one = a_fighter(number, f"Боец-{number}")
        one.level = number + 3
        one.credits = 1_000
        one.location = "fight_tournament_stadium"
        await db.save_player(one)
        await sign_up(db, await db.get_player(number), now=noon)

    live = round_at(noon, 1) + CONFIRM_SECONDS + 1
    await sweep(db, Duels(), live)
    me = await db.get_player(1)
    body = await build_arena(db, me, Duels(), live)
    card = build_card(me, TOKEN, viewer_id=me.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card)
        await page.route("**/api/arena*", lambda route: route.fulfill(
            status=200, content_type="application/json", body=json.dumps(body)
        ))
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "arena")
        await page.wait_for_selector("#arena-body .bracket")
        await page.evaluate("stopArenaPoll()")

        said = await page.locator("#arena-body").inner_text()
        assert "Призовой фонд" in said and "1 200" in said.replace("\u00a0", " ")
        assert "Победителю" in said and "Второму месту" in said

        # Круг — колонка: четверо дерутся в двух, и последняя золотая
        columns = page.locator("#arena-body .bracket-col")
        assert await columns.count() == 2
        heads = await columns.locator(".bracket-col-title").all_inner_texts()
        # Заголовки колонок набраны капителью, оттого и крик
        assert heads == ["ПОЛУФИНАЛЫ", "ФИНАЛ"]
        assert "final" in (await columns.nth(1).get_attribute("class"))
        assert await columns.nth(1).locator(".bracket-cup").count() == 1

        # В каждой паре ровно один зелёный и один красный
        pair = page.locator("#arena-body .bracket").first
        assert await pair.locator(".bracket-side.won").count() == 1
        assert await pair.locator(".bracket-side.out").count() == 1
        won = pair.locator(".bracket-side.won .bracket-mark")
        out = pair.locator(".bracket-side.out .bracket-mark")
        assert await won.inner_text() == "✔"
        assert await out.inner_text() == "✘"
        assert await won.get_attribute("title") == "прошёл"
        assert await out.get_attribute("title") == "вылетел"

        # Несыгранная пара цвета не носит: в клетке уровень
        final = page.locator("#arena-body .bracket-col.final .bracket")
        assert await final.locator(".bracket-side.won").count() == 0
        assert await final.locator(".bracket-side.out").count() == 0

        # Своя пара обведена, и в ней видно, где ты
        assert await page.locator("#arena-body .bracket-side.you").count() >= 1
        await browser.close()



# ---------- машины ----------


async def test_the_salon_shows_three_prices_on_every_car(server, db):
    """Витрина салона: картинка 16:9, скорость у имени и три цены."""
    from bot.game.driving import School
    from bot.webapp.cars import build_cars
    from tests.test_cars import make_player as a_driver

    me = a_driver(credits=4_000)
    await db.save_player(me)
    await db.set_school(me.user_id, School(passed_at=1, licence_at=1))
    me = await db.get_player(me.user_id)
    body = await build_cars(db, me)
    card = build_card(me, TOKEN, viewer_id=me.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, cars=body)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "cars")
        await page.wait_for_selector("#cars-body .car")

        cards = page.locator("#cars-body .car")
        assert await cards.count() == 10
        first = cards.first
        assert "Городской хэтчбек" in await first.inner_text()
        assert "дорога ×2" in await first.locator(".car-times").inner_text()
        said = (await first.inner_text()).replace("\u00a0", " ")
        # Три цены на одной карточке: сутки, месяц и покупка
        assert "30 💰" in said and "600 💰" in said and "3 000 💰" in said
        # Кнопок тоже три, и на каждой стоит цена
        buttons = await first.locator(".btn").all_inner_texts()
        assert len(buttons) == 3
        assert buttons[0].startswith("Сутки") and buttons[2].startswith("Купить")
        # Гиперкар не по карману: кнопка покупки погасла
        last = cards.nth(9)
        assert await last.locator(".btn").last.is_disabled()
        # А в записке сверху сказано, сколько машин держат
        assert "Держат 1" in await page.locator("#cars-note").inner_text()
        await browser.close()


async def test_the_salon_goes_dark_when_the_garage_is_full(server, db):
    """Машина на руках — витрина гаснет вся, и причина названа словами."""
    from bot.car_service import buy
    from bot.game.driving import School
    from bot.webapp.cars import build_cars
    from tests.test_cars import HATCH, NOW, make_player as a_driver

    me = a_driver(credits=100_000)
    await db.save_player(me)
    await db.set_school(me.user_id, School(passed_at=1, licence_at=1))
    me = await db.get_player(me.user_id)
    await buy(db, me, HATCH, NOW)
    body = await build_cars(db, await db.get_player(me.user_id), NOW)
    card = build_card(me, TOKEN, viewer_id=me.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, cars=body)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "cars")
        await page.wait_for_selector("#cars-body .car")

        said = await page.locator("#cars-note").inner_text()
        assert "Машин на руках 1 из 1" in said
        assert "Поставь её на парковку" in said
        assert "С PRO держат 2 разом, с PREMIUM — 3" in said
        # Своя машина отмечена, а у остальных погасли все три кнопки
        cards = page.locator("#cars-body .car")
        assert "Твоя насовсем" in await cards.first.inner_text()
        other = cards.nth(1)
        for number in range(3):
            assert await other.locator(".btn").nth(number).is_disabled()
        # Причина у них не про деньги — денег как раз хватает, — и
        # сказана она запиской сверху: по погасшей кнопке не нажать
        assert "денег" not in said
        await browser.close()


async def test_the_depot_garage_counts_the_seats(server, db):
    """Гараж парка: три места, и видно, сколько свободно."""
    from bot.car_service import take
    from bot.game.cars import TAXI_CAR, TAXI_PLACE
    from bot.game.driving import School
    from bot.game.work import SHIFT_SECONDS
    from bot.webapp.cars import build_cars
    from tests.test_cars import NOW, make_player as a_driver

    driver = a_driver(1, "Водитель", credits=500, where=TAXI_PLACE)
    driver.job_code = "taxi_driver"
    driver.shift_until = NOW + SHIFT_SECONDS
    await db.save_player(driver)
    await db.set_school(1, School(passed_at=1, licence_at=1))
    driver = await db.get_player(1)
    await take(db, driver, TAXI_CAR, NOW)
    body = await build_cars(db, await db.get_player(1), NOW)
    card = build_card(driver, TOKEN, viewer_id=1)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, cars=body)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "cars")
        await page.wait_for_selector("#cars-body .car")

        said = await page.locator("#cars-body .car").first.inner_text()
        assert "Такси" in said and "дорога ×5" in said
        assert "2 из 3" in said, "одна машина на руках, две свободны"
        assert "ты" in said, "кто в разъезде — видно по именам"
        assert await page.locator("#cars-body .btn").first.inner_text() == (
            "Сдать в гараж"
        )
        await browser.close()


async def test_the_car_stands_behind_the_fighter_in_his_card(server, db):
    """Машина рисуется за бойцом, по верхнему краю рамки.

    Слоёв у рамки три: её фон, машина, сам боец. Образ вырезан по фигуре
    и прозрачен, поэтому машина видна из-за него, а не из-под него.
    """
    from bot.car_service import buy, mine, wheel
    from bot.game.driving import School
    from tests.test_cars import HATCH, NOW, make_player as a_driver

    me = a_driver()
    await db.save_player(me)
    await db.set_school(me.user_id, School(passed_at=1, licence_at=1))
    me = await db.get_player(me.user_id)
    await buy(db, me, HATCH, NOW)
    await wheel(db, me, HATCH, NOW)
    keys = await mine(db, me, NOW)
    card = build_card(me, TOKEN, viewer_id=me.user_id, now=NOW)

    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, keys=keys, images=True
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await page.wait_for_selector("#hero-avatar .avatar-car")

        # За бойцом — вырезанная машина, без студийного фона: он лёг бы
        # заплаткой поверх фона рамки
        src = await page.locator("#hero-avatar .avatar-car").get_attribute("src")
        assert src.endswith("_transparent.png"), src

        # Машина стоит внутри рамки образа и прижата к её верху
        frame = await page.locator("#hero-avatar").bounding_box()
        shot = await page.locator("#hero-avatar .avatar-car").bounding_box()
        assert abs(frame["y"] - shot["y"]) < 2
        # Во всю ширину рамки, не считая самой рамки в пиксель с краю
        assert abs(frame["width"] - shot["width"]) <= 2
        # И она шире, чем выше: картинку прислали в 16:9
        assert shot["width"] > shot["height"] * 1.6
        # Боец поверх машины, а не под ней: слои стоят в этом порядке
        layers = await page.evaluate(
            """() => {
                const box = document.getElementById('hero-avatar');
                const car = box.querySelector('.avatar-car');
                // Образ или значок на его месте: не доехавшая картинка
                // всё равно обязана лежать поверх машины
                const who = box.querySelector('img:not(.avatar-car), .emoji');
                const z = (node) => Number(getComputedStyle(node).zIndex) || 0;
                return [z(car), z(who)];
            }"""
        )
        assert layers[0] < layers[1], "машина обязана быть за бойцом"

        # Боец стоит на нижнем крае, а не висит посередине: образ обрезан
        # по бёдра, и центрованный срез читается как отрезанные ноги
        look = await page.evaluate(
            """() => {
                const box = document.getElementById('hero-avatar');
                // Образ в прогоне не доезжает — картинки тянутся из
                // бакета, сети нет, — и на его месте стоит значок.
                // Поэтому правило проверяем на подставной картинке: она
                // того же вида, что и образ, и ловит тот же селектор
                const probe = document.createElement('img');
                box.appendChild(probe);
                const css = getComputedStyle(probe);
                // matrix(a, b, c, d, e, f): a — растяжение по ширине.
                // `none` значит, что образ не масштабируют вовсе
                const m = css.transform.match(/matrix\(([^,]+)/);
                const got = {
                    position: css.objectPosition,
                    fit: css.objectFit,
                    scale: m ? Number(m[1]) : 1,
                    back: getComputedStyle(box).backgroundColor,
                };
                probe.remove();
                return got;
            }"""
        )
        assert look["position"].split(" ")[-1] in ("bottom", "100%")
        assert look["fit"] == "contain", "рамка не режет вырезанную фигуру"
        # Зума нет: он съедал пустое поле вокруг фигуры, но на широкой
        # рамке начинал резать и самого бойца. За рамку образ не выходит
        # ни на каком экране, и это важнее лишних процентов роста
        assert look["scale"] == 1, "образ не должен заезжать за края рамки"
        # Фон рамки — тот самый серый, что запечён в картинках вещей и
        # машин: иначе рамка бойца висит заплаткой среди своих же слотов
        assert look["back"] == "rgb(92, 96, 101)"

        # Ключи лежат в инвентаре, с кнопкой «Снять»: за рулём боец уже сидит
        await open_screen(page, "bag")
        await page.wait_for_selector("#bag-keys:not(.hidden)")
        said = await page.locator("#bag-keys").inner_text()
        assert "Городской хэтчбек" in said and "насовсем" in said
        assert "дорога" in said and "undefined" not in said
        # Кнопок у машины две: «Снять» — потому что боец за рулём, и
        # «Оставить машину» — потому что улица рядом с любым домом
        assert await page.locator("#keys-list .btn").all_inner_texts() == [
            "Снять", "Оставить машину",
        ]
        await browser.close()



async def test_the_flat_parking_shows_the_car_and_the_button(server, db):
    """Место при квартире: машина на нём и кнопка «Забрать»."""
    player = make_player("residential_apartment")
    player.flat = Lease(
        id=1, user_id=player.user_id, house="residential_apartment",
        number=3, rooms=2, paid_until=now_ts() + 1000,
    )
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    flats = flats_state(number=3, cars=[parked()])

    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, flats=flats, images=True
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "flats")
        await page.locator("#flats-tabs .chip", has_text="Моя квартира").click()
        await page.wait_for_selector("#flats-home:not(.hidden)")

        parking = page.locator("#flats-home .shelf", has_text="Место под машину")
        assert "· 1 из 1" in await parking.locator(".shelf-head").inner_text()
        said = await parking.inner_text()
        assert "Городской хэтчбек" in said and "дорога ×2" in said
        assert "Поставил" in said and "ты" in said
        # Картинка машины — та же полоса 16:9, что в салоне
        shot = await parking.locator(".car-pic img").bounding_box()
        assert shot["width"] > shot["height"] * 1.6
        # Место занято: ставить больше нечего, а забрать можно
        assert await parking.locator(".btn").all_inner_texts() == ["Забрать"]
        await browser.close()


async def test_the_empty_flat_parking_offers_the_keys(server, db):
    """Место свободно — на нём кнопка с машиной, которая при себе."""
    player = make_player("residential_apartment")
    player.flat = Lease(
        id=1, user_id=player.user_id, house="residential_apartment",
        number=3, rooms=2, paid_until=now_ts() + 1000,
    )
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    flats = flats_state(number=3, keys=car_keys("street_compact", "neon_coupe"))

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, flats=flats)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "flats")
        await page.locator("#flats-tabs .chip", has_text="Моя квартира").click()
        await page.wait_for_selector("#flats-home:not(.hidden)")

        parking = page.locator("#flats-home .shelf", has_text="Место под машину")
        buttons = await parking.locator(".btn").all_inner_texts()
        assert buttons == [
            "Поставить · Городской хэтчбек", "Поставить · Неоновое купе"
        ]

        # Кнопка держит саму службу, а не её имя: подменяем и
        # перерисовываем экран, иначе нажатие уйдёт в прежнюю
        await page.evaluate(
            """() => {
                window.flatAction = (payload) => {
                    window.sent = payload;
                    return Promise.resolve();
                };
                pickFlatsTab("home");
            }"""
        )
        await parking.locator(".btn").first.click()
        sent = await page.evaluate("window.sent")
        assert sent == {"action": "park", "car": "street_compact"}
        await browser.close()



async def test_the_mansion_parking_lets_anyone_drive_away(server, db):
    """Гараж особняка общий: у чужой машины кнопка «Уехать на ней».

    Своя машина забирается, чужая — уводится, и обе кнопки стоят рядом:
    по подписи видно, кто поставил, но замка у неё нет.
    """
    from bot.webapp.clans import build_clan_page, build_estate, build_mansion

    don, roster = a_family(vault=0)
    estate = build_estate(
        don, [],
        cars=[parked(mine=False, owner="Марла"), parked("neon_coupe")],
        keys=car_keys("apex_hypercar"),
    )
    listing = build_mansion(don, [roster.clan], [], TOKEN)
    opened = build_mansion(
        don, [roster.clan], [], TOKEN,
        opened=build_clan_page(don, roster, [], [], estate, TOKEN),
    )

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, build_card(
            don, TOKEN, viewer_id=don.user_id
        ))
        await mansion_pages(page, listing, opened)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "mafia")
        await page.wait_for_selector("#mafia-clans .shelf")
        await page.locator(".clan-item .clan-open").click()
        await page.wait_for_selector("#mafia-family:not(.hidden)")
        await page.locator("#mafia-tabs .chip", has_text="Имущество").click()
        await page.wait_for_selector("#mafia-estate:not(.hidden)")

        parking = page.locator(
            "#mafia-estate .shelf", has_text="Парковка особняка"
        )
        assert "· 2 из 3" in await parking.locator(".shelf-head").inner_text()
        said = await parking.inner_text()
        # Подпись у каждой машины: кто поставил
        assert "Марла" in said and "ты" in said
        cars = parking.locator(".car")
        assert await cars.nth(0).locator(".btn").inner_text() == "Уехать на ней"
        assert await cars.nth(1).locator(".btn").inner_text() == "Забрать"
        # И третье место ещё свободно: на нём кнопка со своей машиной
        assert "Поставить · Элитный гиперкар" in said

        await page.evaluate(
            """() => {
                window.mafiaAction = (payload) => {
                    window.sent = payload;
                    return Promise.resolve();
                };
                pickClanTab("estate");
            }"""
        )
        await parking.locator(".car").first.locator(".btn").click()
        sent = await page.evaluate("window.sent")
        # Первой стоит чужая машина: её и увели, по номеру её строки
        assert sent["action"] == "unpark" and sent["id"] == 2
        await browser.close()



# ---------- общежитие ----------


async def test_the_dorm_offers_a_room_to_a_student(server, db):
    """Студенту общежитие обещает комнату и показывает условия."""
    from bot.webapp.dorm import build_dorm
    from tests.test_dorm import student

    me = await student(db)
    body = await build_dorm(db, me)
    card = build_card(me, TOKEN, viewer_id=me.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, dorm=body)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "dorm")
        await page.wait_for_selector("#dorm-body .shelf")

        said = await page.locator("#dorm-body").inner_text()
        assert "бесплатно" in said and "пока учишься" in said
        assert "4" in said, "число мест под вещи"
        assert await page.locator("#dorm-body .btn").inner_text() == (
            "Получить комнату"
        )
        assert "Комната студенту" in await page.locator("#dorm-note").inner_text()
        await browser.close()


async def test_the_dorm_room_shows_the_shelves_and_the_safe(server, db):
    """Своя комната: номер в заголовке, сейф и четыре полки."""
    from bot.dorm_service import check_in, deposit, stash
    from bot.webapp.dorm import build_dorm
    from tests.test_dorm import student, thing

    me = await student(db)
    await check_in(db, me, now_ts())
    await stash(db, me, await thing(db, me, "bandana"), now_ts())
    await deposit(db, me, 300, now_ts())
    me = await db.get_player(me.user_id)
    body = await build_dorm(db, me)
    card = build_card(me, TOKEN, viewer_id=me.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, dorm=body)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "dorm")
        await page.wait_for_selector("#dorm-grid")

        heads = await page.locator("#dorm-body .shelf-head").all_inner_texts()
        assert heads == ["Комната №1", "Сейф комнаты", "Полки · 1 из 4"]
        assert await page.locator(".vault-sum").inner_text() == "300 💰"
        # Полок четыре: одна занята, три свободны
        assert await page.locator("#dorm-grid .shelf-slot").count() == 4
        assert await page.locator("#dorm-grid .shelf-slot.free").count() == 3
        await browser.close()


async def test_the_locked_room_offers_one_button(server, db):
    """Учёба кончилась: на экране одна кнопка — забрать у администрации."""
    from bot.dorm_service import check_in, stash, sweep
    from bot.webapp.dorm import build_dorm
    from tests.test_dorm import student, thing

    me = await student(db)
    await check_in(db, me, now_ts())
    await stash(db, me, await thing(db, me, "bandana"), now_ts())
    me.study_code = ""
    await db.save_player(me)
    await sweep(db, me, now_ts())
    body = await build_dorm(db, me)
    card = build_card(me, TOKEN, viewer_id=me.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, dorm=body)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "dorm")
        await page.wait_for_selector("#dorm-body .shelf")

        heads = await page.locator("#dorm-body .shelf-head").all_inner_texts()
        # Полка одна — сама комната: ни сейфа, ни полок у запертой нет
        assert len(heads) == 1 and heads[0].startswith("Комната №1")
        assert "заперта" in await page.locator("#dorm-body .shelf-count").inner_text()
        buttons = await page.locator("#dorm-body .btn").all_inner_texts()
        assert buttons == ["Забрать у администрации"]

        await page.evaluate(
            """() => {
                window.dormAction = (payload) => {
                    window.sent = payload;
                    return Promise.resolve();
                };
                renderDorm(dormData);
            }"""
        )
        await page.locator("#dorm-body .btn").click()
        assert await page.evaluate("window.sent") == {"action": "collect"}
        await browser.close()


# ---------- тюрьма ----------


async def test_the_prison_counts_the_term_and_lists_the_inmates(server, db):
    """Экран тюрьмы: свой срок часами и соседи по камере.

    Часы тикают на странице, а час выхода считает сервер — как у смены
    и у сбора в рейд. Отсидка у каждого своя, и видно, чья длиннее.
    """
    from bot.game.health import now_ts
    from bot.police_service import jail
    from bot.webapp.prison import build_prison
    from tests.test_robbery import make_player as a_fighter

    now = now_ts()
    for number, name in ((51, "Марла"), (52, "Тайлер")):
        one = a_fighter(number, name)
        await db.save_player(one)
    await jail(db, 51, now)
    await jail(db, 52, now)
    await jail(db, 52, now)  # второй раз: срок вдвое длиннее

    sitting = await db.get_player(51)
    body = await build_prison(db, sitting, now)
    card = build_card(sitting, TOKEN, viewer_id=sitting.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card)
        await page.route("**/api/prison*", lambda route: route.fulfill(
            status=200, content_type="application/json", body=json.dumps(body)
        ))
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "prison")
        await page.wait_for_selector("#prison-body .shelf")

        # Свой срок — первой полкой, часами и с часом выхода. Секунду
        # на часах не загадываем: страница открывается то до первого
        # тика, то после него, и «02:59:58» с «03:00:00» тут одно и то
        # же — проверяем форму и порядок числа, а не его хвост
        mine = await page.locator("#prison .shift").inner_text()
        assert "Ты сидишь" in mine
        assert re.search(r"Осталось (03:00:00|02:59:\d\d)", mine), mine
        assert "Отсидка 1-я, срок 3 ч" in mine

        # И он идёт: через секунду на экране уже другое число
        first = await page.locator("#prison .shift-clock").inner_text()
        await page.wait_for_timeout(1200)
        assert await page.locator("#prison .shift-clock").inner_text() != first

        rows = page.locator("#prison .neighbour")
        assert await rows.count() == 2
        names = await rows.locator(".neighbour-name").all_inner_texts()
        # Уровень стоит в строке, а за ним значок карточки: сидящий —
        # такой же боец, и смотрят его так же, как в клубе и в доме
        assert "Марла [10] · ты" in names and "Тайлер [10]" in names
        assert await rows.locator(".fighter-info").count() == 2
        # Своя строка обведена: себя в списке ищут первым делом
        assert await page.locator("#prison .neighbour.me").count() == 1
        said = await page.locator("#prison-body").inner_text()
        assert "Отсидка 2-я, срок 6 ч" in said, "вторая отсидка длиннее"
        assert "3, 6, 12, 24 ч" in said
        await page.evaluate("stopPrisonClock()")
        await browser.close()


async def test_the_court_term_on_the_screen_is_not_a_zero(server, db):
    """Осуждённый видит свои часы и «по приговору суда», а не «0-я, 0 ч».

    Номер отсидки считает приводы, а не приговоры. Полиция этого бойца
    не брала ни разу, счётчик нулевой — и экран писал ему «Отсидка 0-я,
    срок 0 ч.» при двух живых часах, пересчитывая срок обратно по
    чужой лестнице.
    """
    from bot.court_service import lock_up
    from bot.game.health import now_ts
    from bot.webapp.prison import build_prison
    from tests.test_robbery import make_player as a_fighter

    now = now_ts()
    one = a_fighter(51, "Марла")
    await db.save_player(one)
    await lock_up(db, one, 2, now)

    sitting = await db.get_player(51)
    body = await build_prison(db, sitting, now)
    card = build_card(sitting, TOKEN, viewer_id=sitting.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card)
        await page.route("**/api/prison*", lambda route: route.fulfill(
            status=200, content_type="application/json", body=json.dumps(body)
        ))
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "prison")
        await page.wait_for_selector("#prison-body .shelf")

        said = await page.locator("#prison").inner_text()
        assert "По приговору суда, срок 2 ч" in said, said
        assert "Отсидка 0-я" not in said
        assert "срок 0 ч" not in said
        assert "сидишь 0-й раз" not in said
        assert "Тебя посадил суд" in said
        # Часы при этом идут: срок настоящий, а не нарисованный
        assert re.search(r"Осталось (02:00:00|01:59:\d\d)", said), said
        await page.evaluate("stopPrisonClock()")
        await browser.close()


# ---------- война за территории ----------


async def war_states(db):
    """Четыре состояния войны одним заходом: карта, сбор, волна и итог.

    Панель живая, и поодиночке их не собрать: сбор родится только из
    карты, волна — только из сбора, а итог — только из волны. Поэтому
    один прогон службы, а снимки с него по дороге.
    """
    from bot.turf_war import TurfWar
    from bot.webapp.turf import build_war
    from tests.test_turf import NOW, family, stand

    don, squad, _ = await family(db)
    # Точку берут ногами: отряд собирается у самого дома
    await stand(db, squad, "casino")
    don = await db.get_player(don.user_id)
    war = TurfWar(db)
    try:
        board = await build_war(db, don, war, NOW)
        muster = await war.open_muster(don, "casino", now=NOW)
        for number in squad[1:3]:
            await war.join(muster.id, await db.get_player(number))
        lobby = await build_war(db, don, war, NOW)
        await war.march(muster.id, don.user_id, now=NOW)
        siege = await build_war(db, don, war, NOW)
        # Добиваем штурм до конца: кто кого — неважно, важно, что панель
        # умеет показать итог
        for _ in range(400):
            live = war.siege_of_user(don.user_id)
            if live is None or live.finished:
                break
            for one in list(live.alive_ids):
                # Последний размен волны разводит бой прямо здесь, и
                # следующему нажатию уже некуда деваться
                if live.finished:
                    break
                await war.choose(live.id, one, "attack", "head")
                if live.finished:
                    break
                await war.choose(live.id, one, "block", "belly")
        done = await build_war(db, don, war, NOW)
    finally:
        await war.close()
    return don, board, lobby, siege, done


async def open_war(pw, server, don, body, images=False):
    """Открыть карту войны с готовым ответом и остановить опрос.

    Панель сама ходит на сервер раз в пару секунд; в тесте это лишний
    шум, и таймер мы гасим сразу после отрисовки.

    `images` — нужны ли картинки. Обычно нет: до бакета из тестов не
    дотянуться. Но лица нанятых — предмет проверки, и им подсовывается
    пиксель: упавшая картинка подменяется текстом, и найти её было бы
    уже нечем.
    """
    card = build_card(don, TOKEN, viewer_id=don.user_id)
    browser, page = await open_page(
        pw, server, card, turf=body, images=images
    )
    await page.wait_for_selector("#hero:not(.hidden)")
    await open_screen(page, "turf")
    await page.wait_for_selector(
        "#turf-body .shelf, #turf-body .spot, #turf-body .raid-board"
    )
    await page.evaluate("stopTurfPoll()")
    return browser, page


async def test_the_war_map_shows_the_spots_and_the_call_to_arms(server, db):
    """Карта войны: точки города, их доход, владелец и кнопка сбора."""
    don, board, _, _, _ = await war_states(db)

    async with async_playwright() as pw:
        browser, page = await open_war(pw, server, don, board)

        # Счёт точек берём у города, а не числом: он растёт вместе с
        # картой, и зашитое число устаревает молча
        from bot.game.turf import TOTAL_SPOTS

        assert await page.locator("#turf .spot").count() == TOTAL_SPOTS
        first = page.locator("#turf .spot").first
        assert "Казино" in await first.locator(".spot-title").inner_text()
        assert "300" in await first.locator(".spot-income").inner_text()
        # Ничьих точек не бывает: за пустой стоит городская охрана
        assert "городская охрана" in await first.locator(".spot-owner").inner_text()
        assert await first.locator("button").inner_text() == "🚩 Захват"

        # Свои дела — строкой над картой. Первой полкой стоит точка, у
        # двери которой боец стоит, своя сводка идёт за ней
        tally = await page.locator("#turf-body .shelf").nth(1).inner_text()
        assert "Коза Ностра" in tally and "0 из 4" in tally
        await browser.close()


async def test_the_guard_list_fits_a_narrow_phone(server, db):
    """Охрана точки: лицо целиком, кнопка в рамке, экран не едет вбок.

    Лицо бойца нарисовано в полный рост, и квадратная рамка срезала бы
    ему голову и ноги. Мерим на узком экране: на широком такие беды
    прячутся.
    """
    from bot.webapp.turf import build_war
    from tests.test_police import cop
    from tests.test_turf import NOW, a_guard

    officer = await cop(db, 71, "Ragnar", where="pawnshop")
    await db.save_player(officer)
    await db.take_turf("pawnshop", "service", "police", NOW - 3 * 24 * 3600)
    await a_guard(db, 71, "", level=5, name="Патрульный")
    officer = await db.get_player(71)
    board = await build_war(db, officer, None, NOW)

    async with async_playwright() as pw:
        card = build_card(officer, TOKEN, viewer_id=officer.user_id)
        browser, page = await open_page(pw, server, card, turf=board)
        # Лицо в полный рост: вдвое выше своей ширины
        await page.route(IMAGES, lambda route: route.fulfill(
            status=200, content_type="image/png", body=TALL_PIXELS
        ))
        await page.set_viewport_size({"width": 360, "height": 900})
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "turf")
        await page.wait_for_selector("#turf-hire .neighbour")
        await page.evaluate("stopTurfPoll()")

        measured = await page.evaluate("""() => {
            const rows = [...document.querySelectorAll("#turf-hire .neighbour")];
            return {
                spill: rows.map((row) => {
                    const btn = row.querySelector(".btn");
                    if (!btn) return 0;
                    return Math.round(
                        btn.getBoundingClientRect().right
                        - row.getBoundingClientRect().right
                    );
                }),
                faces: rows.map((row) => {
                    const face = row.querySelector(".npc-face");
                    if (!face) return null;
                    const box = face.getBoundingClientRect();
                    return [Math.round(box.width), Math.round(box.height),
                            getComputedStyle(face).objectPosition];
                }).filter(Boolean),
                scroll: document.documentElement.scrollWidth
                    - document.documentElement.clientWidth,
            };
        }""")
        assert measured["spill"], "строка бойца должна быть"
        assert all(one <= 0 for one in measured["spill"]), "кнопка в своей рамке"
        for width, height, position in measured["faces"]:
            # Кружок в строку — квадрат, и это нормально. А вот режется
            # он по верху: портрет нарисован в полный рост, и квадрат
            # по центру показывал бы туловище вместо лица
            assert width == height, (width, height)
            # Браузер отдаёт «50% 0%» — это и есть верх
            assert position.split()[1] in ("top", "0%"), position
        assert measured["scroll"] == 0, "и экран вбок не уезжает"
        await browser.close()


async def test_the_spot_panel_says_why_the_deed_is_off(server, db):
    """Погасшее задержание объясняет себя тем, что есть.

    За бар уже дерутся — второго отряда он не ждёт, и кнопка об этом
    говорит словом. Неверная причина хуже, чем никакой: с ней уходят с
    готовым, но ложным ответом.
    """
    from bot.turf_war import TurfWar
    from bot.webapp.turf import build_war
    from tests.test_turf import NOW, a_guard, family, stand
    from tests.test_police import cop

    don, squad, clan = await family(db)
    await db.take_turf("bar", "clan", str(clan.id), NOW - 3 * 24 * 3600)
    await stand(db, [don.user_id], "bar")
    await a_guard(db, don.user_id, "bar", level=7, name="Головорез")

    officer = await cop(db, 94, "Ragnar", where="bar")
    rival, rivals, _ = await family(
        db, first=20, name="Псы", sign="silver_wolves"
    )
    await stand(db, rivals, "bar")

    war = TurfWar(db)
    try:
        await war.open_muster(await db.get_player(rival.user_id), "bar",
                              now=NOW)
        board = await build_war(db, officer, war, NOW)
    finally:
        await war.close()

    async with async_playwright() as pw:
        browser, page = await open_war(pw, server, officer, board)

        panel = page.locator("#turf-body .shelf").first
        assert "Бар" in await panel.inner_text(), "первой полкой — точка"
        deed = panel.locator("button")
        assert await deed.inner_text() == "🚔 Задержание"
        assert await deed.is_disabled(), "второго отряда точка не ждёт"
        await browser.close()


async def test_the_muster_lists_the_squad_and_only_the_leader_marches(server, db):
    """Сбор отряда: кто записан, сколько ждать и чьи кнопки."""
    don, _, lobby, _, _ = await war_states(db)

    async with async_playwright() as pw:
        browser, page = await open_war(pw, server, don, lobby)

        head = await page.locator("#turf-body .shelf").first.inner_text()
        assert "Отряд на Казино" in head and "3 из 5" in head
        rows = await page.locator("#turf .muster-row").all_inner_texts()
        assert len(rows) == 3 and rows[0].startswith("★")

        # Веди отряд старший: остальным остаётся выйти
        buttons = await page.locator("#turf .muster .btn").all_inner_texts()
        assert buttons == ["Пошли", "Распустить"]

        # Точку, на которую уже идут, вторым отрядом не берут
        casino = page.locator("#turf .spot").first
        assert "уже дерутся" in await casino.locator(".spot-state").inner_text()
        assert await casino.locator("button").count() == 0
        await browser.close()


async def test_the_siege_shows_both_sides_and_waits_for_the_blow(server, db):
    """Волна штурма: доска как в групповом бою, прицел и кнопки хода."""
    don, _, _, siege, _ = await war_states(db)

    async with async_playwright() as pw:
        browser, page = await open_war(pw, server, don, siege, images=True)

        head = await page.locator("#turf .fight-round").inner_text()
        assert "Казино — волна 1" in head
        assert "городская охрана" in await page.locator(
            "#turf .fight-line"
        ).first.inner_text()

        # Доска та же, что в групповом бою: слева отряд, справа гарнизон
        board = page.locator("#turf .raid-board")
        assert await board.count() == 1
        assert await board.locator(".raid-you").count() == 1
        assert "— ты" in await board.locator(".raid-you").inner_text()
        # Внизу справа тот, кого бьём в этой волне
        assert await board.locator(".boss-card.mine").count() == 1
        # У охраны лица, у игроков — нет
        assert await board.locator(".npc-face").count() == 3
        assert "Бьём: " in await page.locator("#turf .raid-aim").inner_text()

        # Пока ход не набран, вперёд не пускают
        go = page.locator("#turf-go")
        assert await go.is_disabled()
        await page.locator("#turf .zone-list").first.locator("label").first.click()
        await page.locator("#turf .zone-list").last.locator("label").first.click()
        assert await go.is_enabled()
        await browser.close()

async def test_the_siege_log_reads_newest_first(server, db):
    """Журнал штурма: слова судьи целиком и свежее сверху, как в рейде."""
    don, _, _, siege, done = await war_states(db)
    assert siege["siege"]["log"] == [], "до первого размена судье нечего сказать"
    said = [line for turn in done["result"]["log"] for line in turn["lines"]]
    assert said, "штурм прошёл молча"

    async with async_playwright() as pw:
        # Пустой журнал не рисуем вовсе: заголовок без строк — мусор
        browser, page = await open_war(pw, server, don, siege)
        assert await page.locator("#turf .fight-log").count() == 0
        await browser.close()

        browser, page = await open_war(pw, server, don, done)
        lines = await page.locator("#turf .fight-log .log-line").all_inner_texts()
        assert len(lines) == len(said)
        # Первой строкой — последнее, что сказал судья
        assert lines[0] == said[-1]
        assert lines[-1] == said[0]
        await browser.close()


async def test_the_finished_siege_shows_its_outcome_and_its_log(server, db):
    """Итог штурма: чем кончилось, кто остался и весь разбор боя."""
    don, _, _, _, done = await war_states(db)
    result = done["result"]
    assert result is not None and result["finished"] is True

    async with async_playwright() as pw:
        browser, page = await open_war(pw, server, don, done)

        head = await page.locator("#turf .fight-round").inner_text()
        assert "Точка взята" in head or "Точка отбита" in head
        assert "волн" in await page.locator("#turf .fight-line").first.inner_text()

        # Итог словами стоит над кнопкой, а не в шапке
        said = await page.locator("#turf .fight-finish .log-line").all_inner_texts()
        assert said, "итог назван словами"

        # Журнал боя — то, ради чего итог и открывают
        lines = await page.locator("#turf .fight-log .log-line").all_inner_texts()
        assert lines, "журнал пуст"
        assert await page.locator("#turf .fight-log .shelf-head").inner_text() == (
            "Ход штурма"
        )
        # Доска видна и после боя: по ней и понятно, кто кого
        assert await page.locator("#turf .raid-board").count() == 1
        assert await page.locator(
            "#turf .fight-finish .btn"
        ).inner_text() == "Понятно"
        await browser.close()


async def test_the_turf_screen_posts_a_fighter_on_the_spot(server, db):
    """Охрана точки: кто её держит, кто свободен и кого сюда поставить.

    Прилавка наёмников больше нет: охрану не покупают, на точку ставят
    своего бойца из школы. Поэтому здесь отряд, а не товар.
    """
    from bot.game.health import now_ts
    from bot.squad_service import post as post_guard
    from bot.webapp.turf import build_war
    from tests.test_robbery import family, stand
    from tests.test_turf import a_guard

    moment = now_ts()
    don, squad, clan = await family(db)
    await stand(db, squad, "bar")
    await db.take_turf("bar", "clan", str(clan.id), moment - 5 * 3600)
    standing = await a_guard(db, don.user_id, "", level=9, name="Громила")
    await a_guard(db, don.user_id, "", level=7, name="Резерв")
    boss = await db.get_player(don.user_id)
    await post_guard(db, boss, standing.user_id, "bar", moment)
    boss = await db.get_player(don.user_id)
    board = await build_war(db, boss, None, moment)

    async with async_playwright() as pw:
        browser, page = await open_war(pw, server, boss, board, images=True)

        heads = await page.locator("#turf-body .shelf-head").all_inner_texts()
        assert "Охрана точки" in heads

        # Точка под ногами стоит первой полкой: кто на ней стоит и от
        # кого — это и есть ответ на «ставить ли ещё одного»
        here = page.locator("#turf-body .shelf").first
        said = await here.inner_text()
        assert "Бар" in said and "1 из 10" in said and "Громила [9]" in said
        assert "от Дон-1" in said, "видно, чей это человек"

        panel = page.locator("#turf-hire")
        rows = await panel.locator(".neighbour").all_inner_texts()
        assert len(rows) == 2
        assert "здесь" in rows[0] and "свободен" in rows[1]
        # Звёздность рядом значков, и в этой строке тоже
        assert "⭐" in rows[0]
        # Своего второго на ту же точку не ставят, и так и сказано
        assert "уже стоит человек" in await panel.inner_text()

        # У стоящего — «снять», у свободного кнопки нет: место занято
        assert "Снять с точки" in rows[0]
        assert await panel.locator(".neighbour .npc-face").count() == 2

        # Строка точки считает выставленных, а не городскую охрану
        here = page.locator("#turf .spot").first
        assert "охрана: 1 из 10" in await here.locator(".spot-owner").inner_text()
        # И у своей точки под ногами — кнопка к прилавку: иначе про
        # охрану не догадываются вовсе
        assert await here.locator(".btn").inner_text() == "🛡 Охрана"
        casino = page.locator("#turf .spot").nth(1)
        assert "городская охрана" in await casino.locator(
            ".spot-owner"
        ).inner_text()
        await browser.close()


async def test_the_won_spot_offers_the_guard_right_away(server, db):
    """Взял точку — список охраны под итогом, а не где-то потом.

    Итог тут поддельный нарочно: чем кончился настоящий штурм, решает
    бросок, а предмет проверки — что победитель видит, куда ставить
    человека, не выходя с экрана.
    """
    from bot.game.health import now_ts
    from bot.webapp.turf import build_war
    from tests.test_robbery import family, stand
    from tests.test_turf import a_guard

    moment = now_ts()
    don, squad, clan = await family(db)
    await stand(db, squad, "bar")
    await db.take_turf("bar", "clan", str(clan.id), moment)
    await a_guard(db, don.user_id, "", level=7, name="Головорез")
    boss = await db.get_player(don.user_id)
    body = await build_war(db, boss, None, moment)
    body["result"] = {
        "finished": True,
        "won": True,
        "spot_title": "Бар",
        "wave": 3,
        "summary": ["Бар взят за 3 волн.",
                    "Точка пустая и дохода не даёт: выставь на ней человека."],
    }

    async with async_playwright() as pw:
        browser, page = await open_war(pw, server, boss, body)

        # Итог на месте, и сразу под ним — прилавок с резервом
        assert "Точка взята" in await page.locator(
            "#turf .fight-round"
        ).inner_text()
        said = await page.locator("#turf .fight-finish .log-line").all_inner_texts()
        assert any("выставь" in one for one in said)

        shelf = page.locator("#turf-hire")
        assert await shelf.count() == 1
        said = await shelf.locator(".hire-call").inner_text()
        assert "Бар за вами" in said and "без охраны точка не платит" in said
        buttons = await shelf.locator(".neighbour .btn").all_inner_texts()
        assert buttons == ["Поставить здесь"]
        await browser.close()


async def test_the_board_sends_the_fighter_to_the_house(server, db):
    """Из особняка — только смотреть: кнопки сбора нет ни у одной точки."""
    from tests.test_turf import NOW, family
    from bot.webapp.turf import build_war

    don, _, _ = await family(db)
    board = await build_war(db, don, None, NOW)

    async with async_playwright() as pw:
        browser, page = await open_war(pw, server, don, board)

        assert await page.locator("#turf .spot button").count() == 0
        states = await page.locator("#turf .spot-state").all_inner_texts()
        assert all("дойди до дома" in one for one in states)
        assert "Захват берут на месте" in await page.locator(
            "#turf-note"
        ).inner_text()
        await browser.close()


async def test_the_city_map_marks_the_spots_and_offers_the_muster(server, db):
    """Карта города: отметка у названия точки и плашка под ногами."""
    from bot.webapp.citymap import build_map
    from bot.webapp.turf import build_war, map_marks
    from tests.test_turf import NOW, family, stand

    don, squad, _ = await family(db)
    await stand(db, squad, "bar")
    don = await db.get_player(don.user_id)
    city = build_map(don, raids={}, turf=map_marks(await build_war(db, don, None, NOW)))
    card = build_card(don, TOKEN, viewer_id=don.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, city=city)
        await page.wait_for_selector("#hero:not(.hidden)")
        await page.locator("#tab-map").click()
        await page.wait_for_selector("#map:not(.hidden)")
        await page.wait_for_selector(".zone-house")

        # Плашка под ногами: отсюда и собирают отряд. Это чип в углу —
        # жетон владельца и кнопка, без названия и дохода: дом подписан
        # на самой карте, а плашка висит поверх города
        band = page.locator("#map-turf")
        assert await band.is_visible()
        said = await band.inner_text()
        assert "⚪️" in said
        assert "Бар" not in said and "90" not in said
        assert await page.locator("#turf-call").inner_text() == "🚩 Захват"

        # Стоит она в самом правом нижнем углу карты и занимает меньше
        # половины ширины: закрывать город ей нечем
        chip = await band.bounding_box()
        screen = await page.locator("#map").bounding_box()
        assert chip["x"] + chip["width"] >= screen["x"] + screen["width"] - 10
        assert chip["width"] < screen["width"] / 2
        # И прижата ко дну: над панелью вкладок, но не выше неё вдвое
        tabs = await page.locator("#bar").bounding_box()
        assert chip["y"] + chip["height"] <= tabs["y"]
        assert chip["y"] + chip["height"] >= tabs["y"] - 60

        # И нажатия сквозь неё проходят: иначе она закрывала бы дверь
        # соседнего дома, и войти в него было бы нельзя
        assert await band.evaluate(
            "(box) => getComputedStyle(box).pointerEvents"
        ) == "none"
        assert await page.locator("#turf-call").evaluate(
            "(go) => getComputedStyle(go).pointerEvents"
        ) == "auto"

        # Отметка стоит перед названием дома, а не строкой под ним
        bar = page.locator(".zone-house", has_text="Бар").first
        assert await bar.locator(".zone-sign").text_content() == "📍 ⚪️ Бар"
        # Подписей с владельцем и доходом под домами нет вовсе
        signs = await page.locator(".zone-sign").all_text_contents()
        assert not any("/сут" in one for one in signs)
        await browser.close()


async def test_the_map_wears_the_badge_of_the_family_that_holds_it(server, db):
    """У названия дома висит знак той семьи, что его держит.

    Шляпой на всех кланов не обойтись: по ней не видно, чья это точка,
    а знак для того и рисовали. У города свой значок, у ничьего дома
    знака нет вовсе — там кружок словом.
    """
    from bot.webapp.citymap import build_map
    from bot.webapp.turf import build_war, map_marks
    from tests.test_turf import NOW, family, stand

    from tests.test_turf import patrolled

    don, squad, clan = await family(db)
    await db.take_turf("casino", "clan", str(clan.id), NOW)
    # Городскую точку держит патрульный: без него она городская и так
    await patrolled(db, "pawnshop", user_id=77, when=NOW)
    await stand(db, squad, "casino")
    don = await db.get_player(don.user_id)
    city = build_map(don, raids={}, turf=map_marks(await build_war(db, don, None, NOW)))
    card = build_card(don, TOKEN, viewer_id=don.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, city=city, images=True)
        await page.wait_for_selector("#hero:not(.hidden)")
        await page.locator("#tab-map").click()
        await page.wait_for_selector("#map:not(.hidden)")
        await page.wait_for_selector(".zone-badge")

        casino = page.locator(".zone-house", has_text="Казино").first
        badge = await casino.locator(".zone-badge").get_attribute("href")
        assert badge.endswith("/clans/black_ravens.png"), "знак своей семьи"
        # Шляпы в подписи больше нет: её заменил знак
        assert "🎩" not in await casino.locator(".zone-sign").text_content()
        # Своя точка подсвечена зелёным
        assert "ours" in await casino.locator(".zone-sign").get_attribute("class")

        shop = page.locator(".zone-house", has_text="Комиссионный").first
        assert (await shop.locator(".zone-badge").get_attribute("href")).endswith(
            "/services/police.png"
        )
        # Жетон стоит слева от подписи, а не поверх неё
        sign = await shop.locator(".zone-sign").bounding_box()
        mark = await shop.locator(".zone-badge").bounding_box()
        assert mark["x"] + mark["width"] <= sign["x"] + 1
        await browser.close()


async def test_the_map_marks_the_neighbours_without_a_band(server, db):
    """Стоишь не на точке — плашки нет, а отметка соседней точки на месте."""
    from bot.webapp.citymap import build_map
    from bot.webapp.turf import build_war, map_marks
    from tests.test_turf import NOW, family, stand

    don, squad, _ = await family(db)
    # Клуб и оружейный стоят в одном районе: клуб не точка, оружейный точка
    await stand(db, squad, "fight_club")
    don = await db.get_player(don.user_id)
    city = build_map(don, raids={}, turf=map_marks(await build_war(db, don, None, NOW)))
    card = build_card(don, TOKEN, viewer_id=don.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, city=city)
        await page.wait_for_selector("#hero:not(.hidden)")
        await page.locator("#tab-map").click()
        await page.wait_for_selector("#map:not(.hidden)")
        await page.wait_for_selector(".zone-house")

        assert await page.locator("#map-turf").is_hidden()
        # Отметка соседней точки на месте — и это всё, что карта о ней
        # говорит: владельца и доход смотрят в особняке
        # (подпись нарисована в SVG, а у него нет inner_text)
        shop = page.locator(".zone-house", has_text="Оружейный магазин").first
        assert await shop.locator(".zone-sign").text_content() == (
            "⚪️ Оружейный магазин"
        )
        # А клуб не точка, и отметки у него нет вовсе
        club = page.locator(".zone-house", has_text="Бойцовский клуб").first
        assert (await club.locator(".zone-sign").text_content()).startswith(
            "📍 Бойцовский клуб"
        )
        await browser.close()

async def test_the_stairwell_shows_what_is_free_and_what_is_taken(server):
    """Подъезд: этажи, цены, занятые двери с ником жильца.

    Экран один на все четыре дома, и по нему сразу видно и что сдаётся,
    и к какой двери стучаться бессмысленно.
    """
    player = make_player("residential_apartment")
    card = build_card(player, TOKEN, viewer_id=player.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "flats")
        await page.wait_for_selector("#flats-stairs .shelf")

        assert "Жилой дом №1" in await page.locator("#flats-title").inner_text()
        # Вкладка своей квартиры не стоит вовсе: бездомному в ней нечего
        assert await page.locator("#flats-tabs .chip").all_inner_texts() == [
            "🚪 Подъезд"
        ]
        heads = await page.locator("#flats-stairs .shelf-head").all_inner_texts()
        assert heads[0] == "4 этажа · квартир 16 · месяц 30 дней"
        assert heads[1:] == ["1-й этаж", "2-й этаж", "3-й этаж", "4-й этаж"]

        # Что сдают: три строки с ценой и свободными местами
        offers = await page.locator(".offer-row").all_inner_texts()
        assert "300 💰/мес" in offers[0] and "6 вещей" in offers[0]
        assert "свободно 7 из 8" in offers[0], "одну однокомнатную уже сняли"
        assert "500 💰/мес" in offers[2] and "18 вещей" in offers[2]

        # Первый этаж: две однокомнатные, двушка и трёшка
        floor = page.locator("#flats-stairs .shelf", has_text="1-й этаж")
        rows = await floor.locator(".flat-row .flat-kind").all_inner_texts()
        assert rows == [
            "однокомнатная · 6 вещей", "однокомнатная · 6 вещей",
            "двухкомнатная · 12 вещей", "трёхкомнатная · 18 вещей",
        ]
        # Вторая квартира занята, и видно кем
        taken = floor.locator(".flat-row", has_text="кв. 2")
        assert await taken.locator(".flat-tenant").inner_text() == "Марла"
        assert await taken.locator(".btn").count() == 0

        # А свободную снимают с вопросом и за свои
        await page.evaluate(
            """() => {
                window.asked = [];
                window.askConfirm = (title) => {
                    window.asked.push(title);
                    return Promise.resolve(true);
                };
                window.flatAction = (payload) => {
                    window.sent = payload;
                    return Promise.resolve();
                };
            }"""
        )
        free = floor.locator(".flat-row", has_text="кв. 4")
        assert await free.locator(".btn").inner_text() == "Снять · 500 💰"
        await free.locator(".btn").click()
        await page.wait_for_function("() => window.sent")
        assert await page.evaluate("window.asked") == ["Снять кв. 4?"]
        assert await page.evaluate("window.sent") == {"action": "rent", "flat": 4}
        await browser.close()


async def test_the_tenant_gets_a_safe_and_a_pantry(server):
    """Своя квартира: срок, сейф и кладовая на шесть мест за комнату."""
    player = make_player("residential_apartment")
    player.flat = Lease(
        id=1, user_id=player.user_id, house="residential_apartment",
        number=3, rooms=2, paid_until=now_ts() + 1000,
    )
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    flats = flats_state(number=3, vault=700, kept=("pipe",))

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, flats=flats)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "flats")
        await page.wait_for_selector("#flats-stairs .shelf")

        assert await page.locator("#flats-tabs .chip").all_inner_texts() == [
            "🚪 Подъезд", "🏠 Моя квартира"
        ]
        # Своя дверь в подъезде помечена галочкой и ведёт на свою вкладку
        mine = page.locator(".flat-row", has_text="кв. 3")
        assert "✅ кв. 3" in await mine.inner_text()
        await mine.locator(".btn", has_text="Моя").click()
        await page.wait_for_selector("#flats-home:not(.hidden)")

        heads = await page.locator("#flats-home .shelf-head").all_inner_texts()
        assert heads == [
            "кв. 3 · двухкомнатная", "Сейф квартиры", "Кладовая · 1 из 12",
            "🅿️ Место под машину · 0 из 1",
        ]
        assert await page.locator(".vault-sum").inner_text() == "700 💰"
        assert "Оплачена до" in await page.locator(".lease-term").inner_text()
        # Полок двенадцать: одна занята, остальные свободны
        assert await page.locator("#pantry-grid .shelf-slot").count() == 12
        assert await page.locator("#pantry-grid .shelf-slot.free").count() == 11

        await page.evaluate(
            """() => {
                window.askConfirm = () => Promise.resolve(true);
                window.flatAction = (payload) => {
                    window.sent = payload;
                    return Promise.resolve();
                };
            }"""
        )
        # Сейф спрашивает сумму окном
        await page.locator("#flats-home .btn", has_text="Внести").click()
        await page.wait_for_selector("#sheet:not(.hidden)")
        await page.fill("#vault-sum", "250")
        await page.locator("#sheet-list .btn", has_text="Подтвердить").click()
        await page.wait_for_function("() => window.sent")
        assert await page.evaluate("window.sent") == {
            "action": "deposit", "amount": 250
        }

        # Вещь с полки забирают тем же окном
        await page.evaluate("() => { window.sent = null; }")
        await page.locator("#pantry-grid .shelf-slot:not(.free)").click()
        await page.wait_for_selector("#sheet:not(.hidden)")
        await page.locator("#sheet-list .btn", has_text="Забрать себе").click()
        await page.wait_for_function("() => window.sent")
        assert await page.evaluate("window.sent") == {"action": "take", "item": 1}

        # А на свободную полку кладут из рюкзака
        await page.evaluate("() => { window.sent = null; }")
        await page.locator("#pantry-grid .shelf-slot.free").first.click()
        await page.wait_for_selector("#sheet:not(.hidden)")
        assert "Свободных мест: 11" in await page.locator("#sheet-note").inner_text()
        await page.locator("#sheet-list .btn", has_text="Положить").click()
        await page.wait_for_function("() => window.sent")
        assert await page.evaluate("window.sent") == {"action": "stash", "item": 1}

        # И выселение спрашивает подтверждение
        await page.evaluate("() => { window.sent = null; }")
        await page.locator("#flats-home .btn", has_text="Выселиться").click()
        await page.wait_for_function("() => window.sent")
        assert await page.evaluate("window.sent") == {"action": "leave"}
        await browser.close()


async def test_the_overdue_flat_is_locked_but_still_his(server):
    """Срок вышел — строка тревожная, а сейф и кладовая не открываются."""
    player = make_player("residential_apartment")
    player.flat = Lease(
        id=1, user_id=player.user_id, house="residential_apartment",
        number=3, rooms=2, paid_until=now_ts() - 100,
    )
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    flats = flats_state(number=3, vault=700, kept=("pipe",), paid=False)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, flats=flats)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "flats")
        await page.wait_for_selector("#flats-stairs .shelf")
        await page.locator("#flats-tabs .chip", has_text="Моя квартира").click()
        await page.wait_for_selector("#flats-home:not(.hidden)")

        term = page.locator(".lease-term")
        assert "Аренда кончилась" in await term.inner_text()
        assert "late" in (await term.get_attribute("class"))
        assert "освободят через" in await term.inner_text()

        # Кнопки сейфа стоят, но не нажимаются
        safe = page.locator("#flats-home .shelf", has_text="Сейф квартиры")
        assert await safe.locator(".btn", has_text="Внести").is_disabled()
        assert await safe.locator(".btn", has_text="Снять").is_disabled()
        # Продлить — можно: за этим сюда и приходят
        assert not await page.locator(
            "#flats-home .btn", has_text="Продлить"
        ).is_disabled()
        await browser.close()


def num_space(text: str) -> str:
    """Число так, как его пишет страница: разряды неразрывным пробелом."""
    return text.replace(" ", "\u00a0")


async def test_the_post_office_sends_a_parcel_in_three_fields(server):
    """Отправка: ник, наложенный платёж, срок — и вещь из рюкзака.

    Сначала вещь выбирают, и только потом кнопка становится «Отправить»:
    посылка уходит насовсем, и нажать её мимоходом нельзя.
    """
    player = make_player("post_office")
    card = build_card(player, TOKEN, viewer_id=player.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "post")
        await page.wait_for_selector("#post-send .shelf")

        assert await page.locator("#post-tabs .chip").all_inner_texts() == [
            "📦 Отправить", "📬 Посылки"
        ]
        heads = await page.locator("#post-send .shelf-head").all_inner_texts()
        assert heads == ["Отправить посылку · 5 💰"]
        # Три поля с подписями: кому, почём и насколько
        assert await page.locator("#post-send .field-head").all_inner_texts() == [
            "Кому отправить", "Наложенный платёж, 💰 (0 — подарок)",
            "Срок хранения",
        ]
        assert await page.locator("#post-terms .chip").all_inner_texts() == [
            "5 дней", "30 дней", "До востребования"
        ]
        assert await page.locator("#post-terms .chip.on").inner_text() == "30 дней"

        await page.evaluate(
            """() => {
                window.askConfirm = (title, message) => {
                    window.asked = [title, message];
                    return Promise.resolve(true);
                };
                window.postAction = (payload) => {
                    window.sent = payload;
                    return Promise.resolve();
                };
            }"""
        )
        await page.fill("#post-who", "Марла")
        await page.fill("#post-cod", "150")
        await page.locator("#post-terms .chip", has_text="5 дней").click()

        # Первое нажатие выбирает вещь, второе отправляет
        thing = page.locator("#post-send .thing", has_text="Бандана")
        await thing.locator(".btn").click()
        assert await thing.locator(".btn").inner_text() == "Отправить"
        assert await page.evaluate("window.sent") is None
        await thing.locator(".btn").click()
        await page.wait_for_function("() => window.sent")

        asked = await page.evaluate("window.asked")
        assert asked[0] == "Отправить «Бандана»?"
        assert "Марла" in asked[1] and "150 💰" in asked[1] and "5 дней" in asked[1]
        assert "не возвращаются" in asked[1]
        assert await page.evaluate("window.sent") == {
            "action": "send", "item": 1, "nickname": "Марла",
            "price": 150, "term": "short",
        }
        await browser.close()


async def test_the_parcels_shelf_shows_who_sent_what(server):
    """Полка посылок: от кого, почём, сколько лежать — и две кнопки."""
    player = make_player("post_office")
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    post = post_state(
        inbox=(a_parcel(1, "pipe", price=150), a_parcel(2, "sneakers", days=0)),
        outbox=(a_parcel(3, "club_tee", mine=True, days=30),),
    )

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, post=post)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "post")
        await page.wait_for_selector("#post-send .shelf")

        # Счётчик на вкладке: посылок две
        assert "Посылки · 2" in await page.locator(
            "#post-tabs .chip"
        ).nth(1).inner_text()
        await page.locator("#post-tabs .chip", has_text="Посылки").click()
        await page.wait_for_selector("#post-parcels:not(.hidden)")

        heads = await page.locator("#post-parcels .shelf-head").all_inner_texts()
        assert heads == ["Тебе · 2", "Отправлено · 1"]

        cod = page.locator("#post-parcels .parcel", has_text="Деревянная бита")
        assert "От: Марла" in await cod.inner_text()
        assert "Наложенный платёж: 150 💰" in await cod.inner_text()
        assert "лежит ещё 5 дней" in await cod.inner_text()
        assert await cod.locator(".btn").all_inner_texts() == [
            "Забрать · 150 💰", "Отказаться"
        ]

        gift = page.locator("#post-parcels .parcel", has_text="Кеды")
        assert "Подарок · до востребования" in await gift.inner_text()

        # Отправленное — только память: кнопок на нём нет
        sent = page.locator("#post-parcels .parcel", has_text="Клубная футболка")
        assert "Кому: Марла" in await sent.inner_text()
        assert await sent.locator(".btn").count() == 0

        await page.evaluate(
            """() => {
                window.askConfirm = () => Promise.resolve(true);
                window.postAction = (payload) => {
                    window.sent = payload;
                    return Promise.resolve();
                };
            }"""
        )
        await cod.locator(".btn", has_text="Забрать").click()
        await page.wait_for_function("() => window.sent")
        assert await page.evaluate("window.sent") == {"action": "take", "parcel": 1}

        await page.evaluate("() => { window.sent = null; }")
        await cod.locator(".btn", has_text="Отказаться").click()
        await page.wait_for_function("() => window.sent")
        assert await page.evaluate("window.sent") == {"action": "refuse", "parcel": 1}
        await browser.close()


async def test_the_statement_lists_the_card_and_its_period(server):
    """Выписка: строки со знаком, два итога и выбор срока.

    Срок выбирают пузырями, и каждый из них — новый запрос: считает
    сервер, а страница только спрашивает.
    """
    player = make_player("bank")
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    bank = bank_state()
    bank["statement"] = statement_state(
        rows=(
            (-120, "pay", "Магазин одежды", 1_880, "Покупка Кожаная куртка"),
            (900, "wage", "Жалованье: Бармен", 2_000),
            (-250, "sent", "Перевод: Марла", 1_100),
        )
    )

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, bank=bank)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "bank")
        await page.wait_for_selector("#bank-tabs .chip")

        await page.locator("#bank-tabs .chip", has_text="Выписка").click()
        await page.wait_for_selector(".log-list")

        assert await page.locator("#log-periods .chip").all_inner_texts() == [
            "7 дней", "30 дней", "3 месяца", "Год", "Всё время", "Свой срок"
        ]
        assert await page.locator("#log-periods .chip.on").inner_text() == "30 дней"
        assert "Выписка за 30 дней" in await page.locator(
            "#bank-body .shelf-head"
        ).inner_text()

        titles = await page.locator(".log-sum-title").all_inner_texts()
        assert titles == ["Поступления", "Списания"]
        sums = await page.locator(".log-sum-money").all_inner_texts()
        assert sums == ["+900 💰", "−370 💰"]

        # Итог прихода — не кнопка кошелька: голым словом `plus` в этом
        # апе зовётся круглая синяя «пополнить», и сумма носила её одежду
        plus = page.locator(".log-sum.log-plus")
        assert await plus.count() == 1
        assert await page.locator(".log-sum.plus").count() == 0
        look = await plus.locator(".log-sum-money").evaluate(
            """node => {
                const style = getComputedStyle(node);
                return {round: style.borderTopLeftRadius, wide: style.width};
            }"""
        )
        assert look["round"] == "0px", "сумма прикинулась круглой кнопкой"
        # А сама плитка — выше заголовка: сумма стоит внутри рамки
        tall = await plus.evaluate(
            "node => node.getBoundingClientRect().height"
        )
        assert tall > 40, f"рамка схлопнулась до заголовка: {tall}"

        # И страница просит не искать в суммах телефонных номеров:
        # «+1 031 💰» телефон читает как номер с кодом страны
        assert "telephone=no" in await page.locator(
            'meta[name="format-detection"]'
        ).get_attribute("content")
        assert await page.locator('a[href^="tel:"]').count() == 0

        rows = page.locator(".log-row")
        assert await rows.count() == 3
        # Три строки сверху вниз: где, когда, за что
        assert await rows.nth(0).locator(".log-note").inner_text() == (
            "Магазин одежды"
        )
        assert "Оплата" in await rows.nth(0).locator(".log-when").inner_text()
        assert await rows.nth(0).locator(".log-about").inner_text() == (
            "Покупка Кожаная куртка"
        )
        # А у операции без комментария третьей строки нет вовсе
        assert await rows.nth(1).locator(".log-about").count() == 0
        assert await rows.nth(0).locator(".log-sum-value").inner_text() == "−120 💰"
        assert await rows.nth(0).locator(".log-rest").inner_text() == (
            "остаток " + num_space("1 880") + " 💰"
        )
        assert await rows.nth(1).locator(".log-sum-value").inner_text() == "+900 💰"
        assert "наличные" in (await page.locator(
            "#bank-body .screen-note"
        ).last.inner_text()).lower()

        # Пузырь срока — это новый запрос к банку, с числом дней в адресе
        asked = []
        page.on("request", lambda one: asked.append(one.url))
        await page.locator("#log-periods .chip", has_text="Всё время").click()
        await page.wait_for_function(
            "() => bankDays === 0", timeout=3_000
        )
        assert any("days=0" in url for url in asked)

        # «Свой срок» спрашивает две даты и шлёт границы
        await page.locator("#log-periods .chip", has_text="Свой срок").click()
        await page.wait_for_selector("#sheet:not(.hidden)")
        await page.fill("#log-since", "2026-09-01")
        await page.fill("#log-until", "2026-09-30")
        await page.locator("#sheet-list .btn", has_text="Показать").click()
        await page.wait_for_function("() => bankSince > 0", timeout=3_000)
        assert any("since=" in url and "until=" in url for url in asked)
        await browser.close()


async def test_the_invite_window_stands_over_the_game(server):
    """Приглашение показывают окном при входе — ответить надо один раз."""
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    card["invites"] = [
        {
            "clan_id": 7,
            "user_id": player.user_id,
            "kind": "invite",
            "clan": "Коза Ностра",
            "emblem": "",
            "by": "Марла",
            "when": "11.10.26 12:00",
        }
    ]

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card)
        await page.wait_for_selector("#invite-veil:not(.hidden)")
        assert "зовут в семью" in await page.locator("#invite-head").inner_text()
        note = await page.locator("#invite-note").inner_text()
        assert "Марла" in note and "Коза Ностра" in note
        assert await page.locator("#invite-buttons .btn").all_inner_texts() == [
            "Вступить", "Отказаться"
        ]

        # Отказ закрывает окно и больше за сеанс его не поднимает
        await page.locator("#invite-buttons .btn").nth(1).click()
        await page.locator("#invite-veil").wait_for(state="hidden")
        await page.evaluate("card => showInvites(card.invites)", card)
        assert await page.locator("#invite-veil").is_hidden()
        await browser.close()


async def test_the_club_list_wears_the_marks_of_the_family(server):
    """Знак мафии стоит у ника и в списке клуба — там его и видят чужие."""
    from bot.webapp.card import build_club

    player = make_player()
    mafioso = make_player()
    mafioso.user_id = 43
    mafioso.nickname = "Марла"
    mafioso.clan = Standing(
        clan=Clan(id=1, name="Коза Ностра", don=43, created_at=now_ts(),
                  sign="black_ravens", members=3),
        rank=Rank.DON,
    )
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    club = build_club([player, mafioso], player.user_id, TOKEN)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, club=club)
        await page.wait_for_selector("#hero:not(.hidden)")
        await page.locator("#tab-club").click()
        # Справочная открывается рейтингом, а список бойцов — рядом
        await pick_desk(page, "players")
        await page.wait_for_selector(".fighter")

        mine = page.locator(".fighter", has_text="Растафарайчик")
        assert await mine.locator(".clan-sign").count() == 0
        theirs = page.locator(".fighter", has_text="Марла")
        assert await theirs.locator(".clan-sign").count() == 1
        assert "Коза Ностра" in await theirs.locator(".clan-sign").get_attribute(
            "title"
        )
        await browser.close()


async def test_the_barman_stands_on_the_counter_with_his_mark(server):
    """Бармен нарисован поверх интерьера, и значок над ним зовёт подойти.

    Картинка — она же кнопка: к бармену подходят, нажав на бармена, а не
    на строку под ним. Значок говорит, стоит ли вообще подходить.
    """
    player = make_player("bar")
    card = build_card(player, TOKEN, viewer_id=player.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, bar=bar_state(done=(), images=True), images=True
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "tavern")
        await page.wait_for_selector("#tavern-body .talk, #tavern-body .shelf")

        # Бармен лежит внутри рамки вида изнутри, а не рядом с ней
        assert await page.locator("#tavern-interior #tavern-npc").count() == 1
        npc = page.locator("#tavern-npc")
        assert await npc.evaluate("node => node.tagName") == "BUTTON"
        assert "У бармена есть работа" in (await npc.get_attribute("title"))
        # Есть что предложить — восклицательный знак
        assert await page.locator("#tavern-npc-mark").inner_text() == "❗"
        # И кошелёк в шапке: за задания бармен платит
        assert "214" in num_space(
            await page.locator("#shop-purse-tavern").inner_text()
        )

        # Стоит он правее середины картинки, но не в самом углу: место
        # считается по его центру, чтобы не зависеть от ширины png
        where = await page.evaluate(
            """() => {
                const view = document.getElementById('tavern-interior')
                    .getBoundingClientRect();
                const him = document.getElementById('tavern-npc')
                    .getBoundingClientRect();
                return (him.x + him.width / 2 - view.x) / view.width;
            }"""
        )
        assert 0.55 < where < 0.75, f"бармен стоит не там: {where}"
        await browser.close()


async def test_the_barman_offers_the_first_quest_and_the_fighter_answers(server):
    """Разговор: реплика бармена, награда и два ответа голосом бойца."""
    player = make_player("bar")
    card = build_card(player, TOKEN, viewer_id=player.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, bar=bar_state(done=())
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "tavern")
        await page.wait_for_selector("#tavern-body .talk")

        talk = page.locator("#tavern-body .talk")
        assert await talk.locator(".talk-who").inner_text() == (
            "Бармен «Последней капли»"
        )
        # Знакомство идёт перед первым заданием, и ровно один раз
        text = await talk.locator(".talk-text").inner_text()
        # Знакомство и следом предложение: берём слова у самого
        # бармена, а не переписываем сюда
        from bot.content.bartender import HELLO, TALKS

        assert text.startswith(HELLO)
        assert TALKS["ring"].offer in text
        # Награда перечисляется по частям: за бой платят опытом, а
        # доплату за победу обещают отдельно
        prize = await talk.locator(".talk-prize").inner_text()
        assert "+50 опыта" in prize and "+10 💰 за победу" in prize
        # Ответы одни на все двадцать заданий: это служебные кнопки
        from bot.content.bartender import LATER, TAKE

        assert await talk.locator(".talk-replies .btn").all_inner_texts() == [
            TAKE, LATER
        ]

        # «Берусь» уходит на сервер кодом задания
        await page.evaluate(
            """() => {
                window.barAction = (payload) => {
                    window.sent = payload;
                    return Promise.resolve();
                };
            }"""
        )
        await talk.locator(".talk-replies .btn").first.click()
        await page.wait_for_function("() => window.sent")
        assert (await page.evaluate("window.sent"))["action"] == "take"
        assert (await page.evaluate("window.sent"))["quest"] == "ring"
        await browser.close()


async def test_the_taken_quest_waits_on_the_counter(server):
    """Задание на руках: бармен ждёт, разговор свёрнут, дело на виду."""
    player = make_player("bar")
    card = build_card(player, TOKEN, viewer_id=player.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, bar=bar_state(done=("ring",), taken="pro")
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "tavern")
        await page.wait_for_selector("#tavern-body .shelf")

        assert await page.locator("#tavern-npc-mark").inner_text() == "🕓"
        assert "Задания бармена: 1 из 20." in await page.locator(
            "#tavern-note"
        ).inner_text()
        # Разговора нет: к бармену с делом подходят сами
        assert await page.locator("#tavern-body .talk").count() == 0
        heads = await page.locator("#tavern-body .shelf-head").all_inner_texts()
        assert heads == ["Бармен «Последней капли»", "Сейчас на руках"]
        task = page.locator("#tavern-body .quest")
        assert await task.locator(".quest-mark").inner_text() == "🕓"
        from bot.game.quests import get_quest

        assert await task.locator(".quest-title").inner_text() == (
            get_quest("pro").title
        )

        # «Подойти к стойке» раскрывает разговор, и бармен напоминает о деле
        await page.locator(".btn", has_text="Подойти к стойке").click()
        await page.wait_for_selector("#tavern-body .talk")
        hint = await page.locator(".talk-text").inner_text()
        # Сперва «рано», потом чем именно: напоминание без этой
        # строки читалось бы как новое задание. Слова берём у самого
        # бармена, а не переписываем сюда
        from bot.content.bartender import NOT_YET

        assert hint.startswith(NOT_YET)
        assert "элитном магазине" in hint
        assert await page.locator(".talk-replies .btn").all_inner_texts() == [
            "Отойти"
        ]
        await browser.close()


async def test_the_barman_asks_his_three_questions(server):
    """Сходил в элитный магазин — бармен спрашивает, и ответы нумерованы."""
    player = make_player("bar")
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    bar = bar_state(done=("ring",), taken="pro", marks=("visit:premium",))

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, bar=bar)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "tavern")
        await page.wait_for_selector("#tavern-body .talk")

        talk = page.locator("#tavern-body .talk")
        assert "Сколько опыта за бой" in await talk.locator(
            ".talk-text"
        ).inner_text()
        assert await talk.locator(".talk-step").inner_text() == "Вопрос 1 из 3"
        assert await talk.locator(".talk-replies .btn").all_inner_texts() == [
            "100%", "150%", "200%", "Отойти"
        ]

        # Ответ уходит номером вопроса и номером варианта
        await page.evaluate(
            """() => {
                window.barAction = (payload) => {
                    window.sent = payload;
                    return Promise.resolve();
                };
            }"""
        )
        await talk.locator(".talk-replies .btn").nth(1).click()
        await page.wait_for_function("() => window.sent")
        assert await page.evaluate("window.sent") == {
            "action": "answer", "quest": None, "step": 0, "option": 1
        }
        await browser.close()


async def test_the_finished_quest_is_handed_over_at_the_counter(server):
    """Дело сделано: значок галочкой, бармен сам поднимает глаза."""
    player = make_player("bar")
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    bar = bar_state(
        done=("ring",),
        taken="pro",
        marks=("visit:premium", "quiz:pro:done"),
    )

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, bar=bar, images=True)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "tavern")
        await page.wait_for_selector("#tavern-body .talk")

        assert await page.locator("#tavern-npc-mark").inner_text() == "✅"
        # Разговор раскрыт сам: бармену есть что сказать
        from bot.content.bartender import READY

        assert await page.locator(".talk-text").inner_text() == READY
        from bot.content.bartender import BYE, HAND

        assert await page.locator(".talk-replies .btn").all_inner_texts() == [
            HAND, BYE
        ]
        # И в карточке дела стоит отметка «готово — к бармену»
        assert "готово — к бармену" in await page.locator(
            "#tavern-body .quest-prize"
        ).inner_text()

        # «Отойти» сворачивает разговор и держит свёрнутым: бармен с делом
        # на руках не заговаривает заново на той же перерисовке.
        #
        # Ждём именно исчезновения разговора, а не полки: полка на
        # экране уже есть, и ожидание возвращалось тем же кадром, до
        # перерисовки. Тест от этого падал через раз на полном наборе,
        # причём на невиновном месте — в самой таверне всё верно
        await page.locator(".talk-replies .btn", has_text="Отойти").click()
        await page.wait_for_selector("#tavern-body .talk", state="detached")
        await page.wait_for_selector("#tavern-body .shelf")
        assert await page.locator("#tavern-body .talk").count() == 0
        # А позовёт обратно сам бармен: картинка — она же кнопка
        await page.locator("#tavern-npc").click()
        await page.wait_for_selector("#tavern-body .talk")

        await page.evaluate(
            """() => {
                window.barAction = (payload) => {
                    window.sent = payload;
                    return Promise.resolve();
                };
            }"""
        )
        await page.locator(".talk-replies .btn").first.click()
        await page.wait_for_function("() => window.sent")
        assert (await page.evaluate("window.sent"))["action"] == "hand"
        await browser.close()


async def test_the_quests_tab_lists_twenty_quests_in_four_chapters(server):
    """Вкладка «Квесты»: двадцать строк четырьмя главами.

    Галочка сданному, часы взятому, замок закрытому уровнем. Главами, а
    не одной лентой: двадцать строк подряд не читаются, а по главам
    видно, что пройдено и к чему готовиться.
    """
    player = make_player("bar")
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    # Второй уровень: две главы открыты, две закрыты
    quests = quests_state(done=("ring",), taken="pro", level=2)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, quests=quests)
        await page.wait_for_selector("#hero:not(.hidden)")
        await page.locator("#hero-tabs .hero-act", has_text="Квесты").click()
        await page.wait_for_selector("#hero-quests:not(.hidden)")
        await page.wait_for_selector("#quests-list .quest")

        assert await page.locator("#quests-note").inner_text() == (
            "Задания выдаёт Бармен в Баре. Сдано 1 из 20."
        )
        heads = await page.locator(".chapter-head").all_inner_texts()
        assert len(heads) == 4
        assert "Знакомство с городом" in heads[0] and "1 из 5" in heads[0]
        # У закрытой главы в заголовке стоит уровень, до которого расти
        assert "с 3 уровня" in heads[2]
        assert "уровня" not in heads[0], "открытая глава зовёт расти"

        rows = page.locator("#quests-list .quest")
        assert await rows.count() == 20
        marks = await page.locator("#quests-list .quest-mark").all_inner_texts()
        assert marks[0] == "✅" and marks[1] == "🕓"
        # Задания закрытых глав — под замком, а не просто по номеру
        assert marks[10] == "🔒" and marks[19] == "🔒"
        assert await rows.nth(0).get_attribute("class") == "quest quest-done"
        assert await rows.nth(1).get_attribute("class") == "quest quest-taken"
        assert await rows.nth(2).get_attribute("class") == (
            "quest quest-locked_order"
        )
        assert await rows.nth(10).get_attribute("class") == (
            "quest quest-locked_level"
        )
        # Замки подписаны словами: что делать, видно из самой строки
        assert "с 3 уровня" in await rows.nth(10).locator(
            ".quest-prize"
        ).inner_text()
        assert "ждёт своей очереди" in await rows.nth(2).locator(
            ".quest-prize"
        ).inner_text()
        # Награда кредитами и аванс стоят рядом с опытом, по отдельности
        knuckles = await rows.nth(10).locator(".quest-prize").inner_text()
        assert "+100 опыта" in knuckles and "+50 💰" in knuckles
        assert "80 💰 вперёд" in knuckles
        await browser.close()


async def test_the_university_shows_five_specialities_with_their_price(server):
    """Приёмная: пять курсов, цена, срок и диплом в конце.

    Карточка курса устроена как бланк: по ней и видно, во что боец
    вписывается, — две недели по два часа и экзамен в десять вопросов.
    """
    player = make_player("university")
    card = build_card(player, TOKEN, viewer_id=player.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "study")
        await page.wait_for_selector("#study-body .course")

        assert await page.locator("#study-title").inner_text() == "🎓 Университет"
        titles = await page.locator(".course-title").all_inner_texts()
        assert [one.split(" ", 1)[1] for one in titles] == [
            "Банковское дело", "Информационные технологии",
            "Менеджмент", "Юриспруденция", "Государственное управление",
        ]
        prices = await page.locator(".course-price").all_inner_texts()
        assert prices == [
            num_space("2 000") + " 💰", num_space("2 000") + " 💰",
            num_space("1 800") + " 💰", num_space("1 800") + " 💰",
            num_space("2 500") + " 💰",
        ]

        first = page.locator(".course").first
        rows = await first.locator(".paper-rows li").all_inner_texts()
        assert any("2 недели" in one and "10 занятий" in one for one in rows)
        assert any("по будням с 8:00 до 16:00" in one for one in rows)
        assert any("10 вопросов, нужно 8" in one for one in rows)
        assert any("экономическом образовании" in one for one in rows)
        # В университете учатся там же, где записывают: строки «Где» нет
        assert not any(one.startswith("Где") for one in rows)

        # Запись спрашивает подтверждение и уходит кодом курса
        await page.evaluate(
            """() => {
                window.askConfirm = () => Promise.resolve(true);
                window.studyAction = (payload) => {
                    window.sent = payload;
                    return Promise.resolve();
                };
            }"""
        )
        await first.locator(".btn").click()
        await page.wait_for_function("() => window.sent")
        assert await page.evaluate("window.sent") == {
            "action": "enrol", "course": "banking"
        }
        await browser.close()


async def test_the_academy_lets_you_pay_from_the_card(server):
    """Чем платить за курс — выбирают в приёмной, а не в банке.

    Жалованье приходит на счёт, а кошелёк по умолчанию наличный: без
    этого выбора боец с деньгами на карте читал «не хватает кредитов»
    и шёл догадываться, где его деньги.
    """
    player = make_player("police_school")
    card = build_card(player, TOKEN, viewer_id=player.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, study=study_state("police_school")
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "study")
        await page.wait_for_selector("#study-body .course")

        assert await page.locator(".course").count() == 1
        wallet = page.locator("#study-body .wallet")
        assert await wallet.count() == 1
        picks = await wallet.locator(".wallet-pick-title").all_inner_texts()
        assert len(picks) == 2, "наличные и карта"
        await browser.close()


async def test_the_cadet_card_says_the_lessons_are_elsewhere(server):
    """У кадетов занятия на полигоне, и бланк говорит это до оплаты."""
    player = make_player("cadet_corps")
    card = build_card(player, TOKEN, viewer_id=player.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, study=study_state("cadet_corps")
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "study")
        await page.wait_for_selector("#study-body .course")

        assert await page.locator(".course").count() == 1
        rows = await page.locator(".course .paper-rows li").all_inner_texts()
        assert any("Где" in one and "Крытый полигон" in one for one in rows)
        assert any("неделя" in one and "5 занятий" in one for one in rows)
        await browser.close()


async def test_the_own_course_counts_the_lessons_and_waits_for_the_window(server):
    """Свой курс: полоса занятий, где учиться и почему не сейчас."""
    player = make_player("cadet_corps")
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    study = study_state("cadet_corps", course="cadet", lessons=3)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, study=study)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "study")
        await page.wait_for_selector("#study-body .shelf")

        assert "Ты учишься: Кадетский корпус" in await page.locator(
            "#study-body .shelf-head"
        ).first.inner_text()
        assert await page.locator(".hours-text").inner_text() == "Занятий 3 из 5"
        # Боец в корпусе, а занятия на полигоне: кнопка не нажимается и
        # говорит, куда идти
        attend = page.locator(".btn", has_text="Пойти на занятие")
        assert await attend.is_disabled()
        assert "Крытый полигон" in await page.locator(
            "#study-body .screen-note"
        ).inner_text()
        await browser.close()


async def test_the_learned_course_offers_the_exam(server):
    """Отучил всё — вместо занятия кнопка экзамена."""
    player = make_player("cadet_corps")
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    study = study_state("cadet_corps", course="cadet", lessons=5)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, study=study)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "study")
        await page.wait_for_selector("#study-body .shelf")

        assert "курс отучен" in await page.locator(".hours-text").inner_text()
        assert await page.locator(".btn", has_text="Пойти на занятие").count() == 0

        await page.evaluate(
            """() => {
                window.studyAction = (payload) => {
                    window.sent = payload;
                    return Promise.resolve();
                };
            }"""
        )
        await page.locator(".btn", has_text="Сдавать экзамен").click()
        await page.wait_for_function("() => window.sent")
        assert await page.evaluate("window.sent") == {"action": "exam"}
        await browser.close()


async def test_the_exam_ticket_holds_ten_questions_and_one_button(server):
    """Билет: десять вопросов на экране и «Сдать», пока не ответил на все."""
    from bot.content.exams import ticket
    from bot.game.study import EXAM_SIZE, get_course
    from bot.webapp.study import exam_payload

    player = make_player("cadet_corps")
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    study = study_state("cadet_corps", course="cadet", lessons=5)
    course = get_course("cadet")
    study["exam"] = exam_payload(
        ticket(course.quiz, player.user_id, 0, EXAM_SIZE), course
    )

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, study=study)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "study")
        await page.wait_for_selector("#study-body .shelf")
        # Билет приезжает ответом на действие — раскладываем его так же
        await page.evaluate(
            """(body) => {
                studyExam = {
                    course: body.exam.course, title: body.exam.title,
                    subject: body.exam.subject, need: body.exam.pass_mark,
                    questions: body.exam.questions, chosen: [],
                };
                renderStudy(body);
            }""",
            study,
        )
        await page.wait_for_selector("#study-body .quiz")

        assert await page.locator(".question").count() == 10
        assert "Нужно 8 верных" in await page.locator(
            "#study-body .quiz .screen-note"
        ).inner_text()
        # Пока не ответил на все — кнопка не нажимается
        send = page.locator(".quiz-buttons .btn", has_text="Сдать")
        assert await send.is_disabled()

        for index in range(10):
            await page.locator(".question").nth(index).locator(
                ".answer"
            ).first.click()
        assert not await send.is_disabled()

        await page.evaluate(
            """() => {
                window.studyAction = (payload) => {
                    window.sent = payload;
                    return Promise.resolve();
                };
            }"""
        )
        await send.click()
        await page.wait_for_function("() => window.sent")
        sent = await page.evaluate("window.sent")
        assert sent["action"] == "pass" and len(sent["answers"]) == 10
        await browser.close()


async def test_the_diploma_lies_in_the_papers_without_a_pro_note(server):
    """Диплом — бланк в документах, и подписки он никому не обещает.

    Записка про PRO стояла на условии «нечего переключать», а переключать
    нечего и абонементу, и карте, и правам, и диплому: всем четырём бланк
    обещал подписку, которая их не держит.
    """
    player = make_player()
    player.diplomas = ["cadet"]
    player.gym_until = now_ts() + 86_400
    card = build_card(player, TOKEN, viewer_id=player.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card)
        await page.wait_for_selector("#hero:not(.hidden)")
        await page.locator("#hero-tabs .hero-act", has_text="Документы").click()
        await page.wait_for_selector(".paper")

        diploma = page.locator(".paper", has_text="Диплом кадетского училища")
        assert await diploma.count() == 1
        assert "Кадетский корпус" in await diploma.locator(
            ".paper-issuer"
        ).inner_text()
        rows = await diploma.locator(".paper-rows li").all_inner_texts()
        assert any("Бессрочно" in one for one in rows)
        # Пустых полей на бланке нет: покрытия у диплома не бывает
        assert not any(one.strip().endswith("Покрытие") for one in rows)
        # И ни один бланк не обещает чужую подписку
        assert await page.locator(".paper-held").count() == 0
        await browser.close()


async def test_the_diploma_vacancy_says_what_it_wants(server):
    """Место под диплом: документ, стаж и сколько кресел свободно.

    Места банка, больницы, части и суда на доску не попадают вовсе —
    туда приходят наниматься в сам дом. На доске под диплом остались
    разработка, продажи, администрация и таксопарк.
    """
    async with async_playwright() as pw:
        browser, page = await open_hr(pw, server, hr=hr_state(diplomas=("it",)))
        await page.wait_for_selector(".vacancy")

        junior = page.locator(".vacancy", has_text="Младший разработчик")
        facts = await junior.locator(".vacancy-fact").all_inner_texts()
        assert any("Диплом об IT-специальности" in one for one in facts)
        assert any("6, свободно 6" in one for one in facts)
        # Опыта это место не требует — строки «Опыт» на нём нет вовсе
        assert not any(one.startswith("Опыт") for one in facts)
        # Диплом есть, теста нет: берут сразу
        assert await junior.locator(".btn").inner_text() == "Устроиться"

        # А у бармена всё наоборот: тест есть, диплома не нужно
        barman = page.locator(".vacancy", has_text="Бармен")
        assert await barman.locator(".btn").inner_text() == "Подать заявку"
        bar_facts = await barman.locator(".vacancy-fact").all_inner_texts()
        assert any("не требуется" in one for one in bar_facts)
        # За стойкой пять мест, и это на карточке написано
        assert any("5, свободно 5" in one for one in bar_facts)

        # Кассира и управляющего на доске нет: в банк приходят в банк
        said = await page.locator("#hr-body").inner_text()
        assert "Кассир в Банке" not in said
        assert "Управляющий филиалом" not in said
        await browser.close()


async def test_the_board_says_what_is_missing_instead_of_a_button(server):
    """Нет диплома или стажа — вместо кнопки сказано, чего не хватает."""
    async with async_playwright() as pw:
        browser, page = await open_hr(
            pw, server, hr=hr_state(diplomas=("it",), months=1)
        )
        await page.wait_for_selector(".vacancy")

        # Диплом есть, стажа мало: старшим не берут, и сказано почему
        head = page.locator(".vacancy", has_text="Старший разработчик")
        assert await head.locator(".btn").count() == 0
        said = await head.locator(".vacancy-state").inner_text()
        assert "Нужен опыт от 2 месяцев, а у тебя 1 месяц." == said

        # А диплома управленца нет вовсе — и сказано, какой нужен
        clerk = page.locator(".vacancy", has_text="Секретарь")
        assert await clerk.locator(".btn").count() == 0
        assert "Нужен документ: Диплом государственного управленца." in (
            await clerk.locator(".vacancy-state").inner_text()
        )
        await browser.close()


async def test_a_house_with_several_jobs_hires_on_the_spot(server, db):
    """В банке три места: два занимают кнопкой, в третье подают заявку.

    Прежде экран дома только перечислял места и отсылал в агентство,
    которое их и не показывает. Теперь в банк приходят в банк.
    """
    from bot.webapp.work import build_work

    player = make_player("bank")
    player.diplomas = ["banking"]
    player.job_experience = 3 * 30 * 24 * 60 * 60
    await db.save_player(player)
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    work = await build_work(db, player)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, work=work)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "work")
        await page.wait_for_selector("#work-body .offer")

        heads = await page.locator("#work-body .shelf-head").all_inner_texts()
        assert len(heads) == 3
        assert any("Кассир в Банке" in one for one in heads)
        assert any("Управляющий филиалом" in one for one in heads)
        # Кнопки: две «Устроиться» и одна «Подать заявку» — в кресло
        # управляющего не устраиваются, туда назначает мэр
        labels = await page.locator("#work-body .btn").all_inner_texts()
        assert labels.count("Устроиться") == 2
        assert labels.count("Подать заявку") == 1
        # И вилка жалованья стоит там же, где у остальных число
        said = await page.locator("#work-body").inner_text()
        assert "1500–2300" in said.replace("\u00a0", " ")
        assert "Сюда берут на месте" in await page.locator(
            "#work-body .screen-note"
        ).last.inner_text()
        await browser.close()


# ---------- АЗС: три колонки ----------


async def test_the_station_stands_three_columns_in_a_row(server, db):
    """Станция и выглядит так: три колонки в один ряд, все свободны."""
    from bot.webapp.charging import build_charge
    from tests.test_charge import drained, driver

    me = await driver(db, credits=1000)
    me = await drained(db, me, 40)
    body = await build_charge(db, me, now_ts())
    card = build_card(me, TOKEN, viewer_id=me.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, charge=body, images=True
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "charge")
        await page.wait_for_selector("#charge-body .charge-slot")

        assert await page.locator("#charge-body .charge-slot").count() == 3
        # Ряд именно ряд: три колонки в одну строку сетки
        assert await page.evaluate(
            "getComputedStyle(el('charge-body').querySelector('.charge-row'))"
            ".gridTemplateColumns.split(' ').length"
        ) == 3
        tops = await page.evaluate(
            "[...el('charge-body').querySelectorAll('.charge-slot')]"
            ".map((one) => one.offsetTop)"
        )
        assert len(set(tops)) == 1, "колонки стоят в один ряд"
        # У каждой своя картинка, и это три разные колонки
        pictures = await page.evaluate(
            "[...el('charge-body').querySelectorAll('.charge-pic img')]"
            ".map((one) => one.getAttribute('src'))"
        )
        assert len(pictures) == 3 and len(set(pictures)) == 3
        assert all("ev_charger" in one for one in pictures)
        # Свободная колонка так и подписана, и машины под ней нет
        said = await page.locator("#charge-body").inner_text()
        assert said.count("свободна") == 3
        assert await page.locator("#charge-body .charge-car").count() == 0
        await browser.close()


async def test_a_charging_column_holds_the_car_under_it_with_the_time(
    server, db
):
    """Занятая колонка: машина под ней, под машиной — сколько осталось."""
    from bot.charge_service import plug
    from bot.webapp.charging import build_charge
    from tests.test_charge import SUV, drained, driver

    me = await driver(db, credits=1000)
    me = await drained(db, me, 20)
    moment = now_ts()
    await plug(db, me, SUV, 2, 50, moment)
    me = await db.get_player(me.user_id)
    body = await build_charge(db, me, moment)
    card = build_card(me, TOKEN, viewer_id=me.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, charge=body, images=True
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "charge")
        await page.wait_for_selector("#charge-body .charge-car")

        busy = page.locator("#charge-body .charge-slot").nth(1)
        assert "busy" in (await busy.get_attribute("class"))
        assert "mine" in (await busy.get_attribute("class"))
        # Машина заряжается — и это видно: своя рамка и анимация
        assert await busy.locator(".charge-car.filling").count() == 1
        assert await busy.locator(".charge-car .charge-spark").inner_text() == "⚡"
        # Время идёт и стоит ниже и колонки, и машины
        assert await busy.locator(".charge-clock").inner_text() == "00:10:00"
        order = await page.evaluate(
            "(() => {"
            "  const one = el('charge-body').querySelectorAll('.charge-slot')[1];"
            "  const pick = (css) => one.querySelector(css).offsetTop;"
            "  return [pick('.charge-pic'), pick('.charge-car'),"
            "          pick('.charge-clock')];"
            "})()"
        )
        assert order == sorted(order) and len(set(order)) == 3
        # Соседние колонки при этом свободны
        assert await page.locator("#charge-body .charge-slot.free").count() == 2
        await browser.close()


async def test_the_station_asks_which_car_and_how_much_to_pour(server, db):
    """Выбор идёт окнами: машины по две в ряд, мерки квадратами в ряд."""
    from bot.webapp.charging import build_charge
    from tests.test_charge import SUV, drained, driver

    me = await driver(db, credits=1000)
    me = await drained(db, me, 40)
    body = await build_charge(db, me, now_ts())
    card = build_card(me, TOKEN, viewer_id=me.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, charge=body)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "charge")
        await page.wait_for_selector("#charge-body .charge-slot")
        await page.evaluate(
            "window.sent = null;"
            "window.post = async (url, payload) => {"
            "  window.sent = payload; return {};"
            "};"
        )

        # Нажали на третью колонку — она и спрашивает, что ставим
        await page.locator("#charge-body .charge-slot").nth(2).click()
        await page.wait_for_selector("#sheet:not(.hidden)")
        assert "3-я колонка" in await page.locator("#sheet-title").inner_text()
        assert await page.evaluate(
            "getComputedStyle(document.querySelector('.charge-cars'))"
            ".gridTemplateColumns.split(' ').length"
        ) == 2, "машины по две в ряд"

        await page.locator(".charge-car-tile").first.click()
        await page.wait_for_selector(".charge-steps")

        # Три мерки квадратами в один ряд
        assert await page.locator(".charge-step").count() == 3
        assert await page.evaluate(
            "getComputedStyle(document.querySelector('.charge-steps'))"
            ".gridTemplateColumns.split(' ').length"
        ) == 3
        squares = await page.locator(".charge-step").all_inner_texts()
        assert "+50%" in squares[0] and "50 💰" in squares[0]
        assert "мимо 15%" in squares[1] and "мимо 40%" in squares[2]
        # Первая выбрана сразу, и внизу две кнопки
        assert "picked" in (
            await page.locator(".charge-step").first.get_attribute("class")
        )
        assert await page.locator("#sheet-list .btn").all_inner_texts() == [
            "Заряжать", "Отменить",
        ]

        # Выбрали вторую и нажали «Заряжать»
        await page.locator(".charge-step").nth(1).click()
        assert "picked" in (
            await page.locator(".charge-step").nth(1).get_attribute("class")
        )
        await page.locator("#sheet-list .btn").first.click()

        assert await page.evaluate("window.sent") == {
            "action": "plug", "code": SUV, "slot": 3, "percent": 75,
        }
        await browser.close()


async def test_a_car_at_a_house_parking_is_not_offered_to_the_column(
    server, db
):
    """Машину с парковки дома к колонке не подать: за ней надо сходить."""
    from bot.game.cars import IN_CLAN
    from bot.webapp.charging import build_charge
    from tests.test_charge import SUV, drained, driver

    me = await driver(db, credits=1000)
    me = await drained(db, me, 20)
    await db.park_car(me.user_id, SUV, IN_CLAN, 1, 3)
    body = await build_charge(db, me, now_ts())
    card = build_card(me, TOKEN, viewer_id=me.user_id)
    assert body["cars"] == [], "оставленной машины на станции нет вовсе"

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, charge=body)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "charge")
        await page.wait_for_selector("#charge-body .charge-slot")

        await page.locator("#charge-body .charge-slot").first.click()
        await page.wait_for_selector("#sheet:not(.hidden)")

        assert await page.locator(".charge-car-tile").count() == 0
        said = await page.locator("#sheet-note").inner_text()
        assert "с парковки дома сюда не подать" in said
        await browser.close()


async def test_the_ready_column_gives_the_car_back_on_tap(server, db):
    """Дозарядилась — колонка отдаёт машину по нажатию."""
    from bot.charge_service import plug
    from bot.webapp.charging import build_charge
    from tests.test_charge import SUV, drained, driver

    me = await driver(db, credits=1000)
    me = await drained(db, me, 20)
    moment = now_ts()
    await plug(db, me, SUV, 1, 50, moment)
    me = await db.get_player(me.user_id)
    card = build_card(me, TOKEN, viewer_id=me.user_id)

    # Пока идёт зарядка — нажатие только торопит
    going = await build_charge(db, me, moment)
    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, charge=going)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "charge")
        await page.wait_for_selector("#charge-body .charge-car")
        said = []

        def on_dialog(dialog):
            said.append(dialog.message)
            asyncio.ensure_future(dialog.dismiss())

        page.on("dialog", on_dialog)
        await page.evaluate(
            "window.sent = null;"
            "window.post = async (url, payload) => {"
            "  window.sent = payload; return {};"
            "};"
        )

        await page.locator("#charge-body .charge-slot").first.click()
        assert await page.evaluate("window.sent") is None
        assert said and "Ещё заряжается" in said[0]
        await browser.close()

    # А как дозарядилась — отдаёт
    ready = await build_charge(db, me, moment + 600)
    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, charge=ready)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "charge")
        await page.wait_for_selector("#charge-body .charge-car")
        await page.evaluate(
            "window.sent = null;"
            "window.post = async (url, payload) => {"
            "  window.sent = payload; return {};"
            "};"
        )

        first = page.locator("#charge-body .charge-slot").first
        assert await first.locator(".charge-clock").inner_text() == (
            "можно забирать"
        )
        assert await first.locator(".charge-car.done").count() == 1
        await first.click()

        assert await page.evaluate("window.sent") == {
            "action": "collect", "slot": 1,
        }
        await browser.close()


async def test_an_empty_car_shows_the_reason_the_wheel_is_dark(server, db):
    """В ключах у пустой машины «За руль» погасла и говорит почему."""
    from bot.car_service import mine
    from tests.test_charge import drained, driver

    me = await driver(db)
    me = await drained(db, me, 0)
    keys = await mine(db, me, now_ts())
    card = build_card(me, TOKEN, viewer_id=me.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, keys=keys)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "bag")
        await page.wait_for_selector(".keys .car")

        said = await page.locator(".keys .car").first.inner_text()
        assert "Заряд" in said and "0% · 0 км" in said
        wheel = page.locator(".keys .car .btn").first
        assert await wheel.inner_text() == "За руль"
        # Погасла — и это всё, что страница может сказать: отказ с
        # причиной держит сервер, а не кнопка
        assert await wheel.is_disabled()
        await browser.close()


async def test_the_street_car_lives_on_the_map_and_not_in_the_bag(
    server, db
):
    """Брошенная машина — на карте, а не в ключах: там её и забирают."""
    from bot.car_service import here_rows, leave_here
    from tests.test_theft import HATCH, NOW, a_theft, officer

    row = await a_theft(db)
    thief = await db.get_player(2)
    await leave_here(db, thief, HATCH, NOW)
    cop = await officer(db)
    cop.location = "bar"
    await db.save_player(cop)
    here = await here_rows(db, cop, NOW)
    card = build_card(cop, TOKEN, viewer_id=cop.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card,
            keys={"keys": [], "limit": 1},
            city=city_map(here="bar", cars=here),
        )
        await page.wait_for_selector("#hero:not(.hidden)")

        # В инвентаре её нет вовсе: в ключах только то, что при бойце
        await open_screen(page, "bag")
        assert await page.locator("#bag-keys").is_hidden()

        # А на карте — значок со счётчиком, и он открывает список
        await open_screen(page, "map")
        await page.wait_for_selector("#map-cars:not(.hidden)")
        chip = page.locator("#map-cars")
        assert await chip.inner_text() == "🚗 1"
        await chip.click()
        await page.wait_for_selector("#sheet:not(.hidden)")

        said = await page.locator("#sheet-list").inner_text()
        assert str(row["plate"]) in said and "в розыске" in said
        # Патрулю — увезти разыскиваемую в участок
        await page.evaluate(
            """() => {
                window.hereAction = (payload) => {
                    window.sent = payload;
                    return Promise.resolve();
                };
            }"""
        )
        take = page.locator("#sheet-list .btn", has_text="В участок")
        assert await take.count() == 1
        await take.click()
        await page.wait_for_function("() => window.sent")
        assert await page.evaluate("window.sent") == {
            "action": "deliver", "car": int(row["id"]),
        }
        await browser.close()


# ---------- электростанция: «Чёрный пуск» ----------


async def test_the_station_lobby_offers_the_mission(server, db):
    """Лобби станции: окно, правила списком и кнопка «Начать миссию».

    Кнопка горит только в окно входа: вне его сервер всё равно
    откажет, и живая кнопка звала бы на отказ.
    """
    from bot.blackout_service import lobby_for
    from tests.test_blackout import NOW, make_player as a_fighter

    one = a_fighter(1, "Тайлер")
    one.location = "power_station"
    await db.save_player(one)
    body = await lobby_for(db, one, NOW)
    card = build_card(one, TOKEN, viewer_id=one.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, blackout=body)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "blackout")
        await page.wait_for_selector("#blackout-body .btn")

        said = await page.locator("#blackout").inner_text()
        assert "Миссия «Чёрный пуск»" in said
        start = page.locator("#blackout-body .btn", has_text="Начать миссию")
        assert await start.count() == 1
        assert await start.is_enabled() is bool(body["window"])

        # Правила — четырьмя строками под кнопкой
        rules = await page.locator("#blackout-body .thing-note").inner_text()
        assert "каждый день с 19:00 до 23:00" in rules
        assert "На прохождение даётся 3 часа" in rules
        assert "Отряд до 5 человек" in rules
        assert "при гибели" in rules.lower() and "через 3 часа" in rules
        assert "через 3 суток" in rules
        await browser.close()


async def test_the_closed_window_says_when_it_opens(server, db):
    """Закрытое окно называет день и час, а не «через столько-то».

    Экран писал «Следующее — 29898240:00»: часам выдачи подсовывали
    метку времени вместо длительности. До следующего вечера бывает
    двадцать с лишним часов, и обратный отсчёт в такой срок читается
    хуже даты.
    """
    from bot.blackout_service import lobby_for
    from tests.test_blackout import make_player as a_fighter
    from bot.game.clock import MOSCOW
    from datetime import datetime

    shut = int(datetime(2026, 11, 4, 23, 30, tzinfo=MOSCOW).timestamp())
    one = a_fighter(1, "Тайлер")
    one.location = "power_station"
    await db.save_player(one)
    body = await lobby_for(db, one, shut)
    assert body["window"] is False
    assert body["opens_text"] == "завтра в 19:00", body["opens_text"]
    card = build_card(one, TOKEN, viewer_id=one.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, blackout=body)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "blackout")
        await page.wait_for_selector("#blackout-body .btn")

        note = await page.locator("#blackout-note").inner_text()
        assert note == "Окно закрыто. Следующее откроется — завтра в 19:00."
        assert ":00." not in note.replace("19:00.", ""), note
        # И кнопка серая: входить некуда
        start = page.locator("#blackout-body .btn", has_text="Начать миссию")
        assert await start.is_enabled() is False
        await browser.close()


async def test_the_raid_screen_stands_in_one_order(server, db):
    """Экран рейда: сцена, шкала, джойстик с гнёздами, схема, отряд.

    Порядок тут не вкусовщина, а просьба с плейтеста: сверху смотрят,
    ниже ходят, в самом низу сверяются. Списка дверей и журнала на
    экране нет вовсе — куда идти, видно на сцене и на схеме.
    """
    from bot.blackout_service import state_for
    from tests.test_blackout import NOW, enter

    people, run = await enter(db, 4)
    body = await state_for(db, people[0], NOW)
    assert not body["fight"], "в стартовой комнате не дерутся"
    card = build_card(people[0], TOKEN, viewer_id=people[0].user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, blackout=body)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "blackout")
        await page.wait_for_selector("#blackout-body .stick-row")

        said = await page.locator("#blackout").inner_text()
        assert "диспетчерской" in said
        # Гнёзда модулей стоят рядом с джойстиком, в одной с ним строке,
        # и это картинки: названия ушли в подсказку
        row = page.locator("#blackout-body .stick-row")
        assert await row.locator(".stick-pad").count() == 1
        hints = await row.locator(".blackout-item").evaluate_all(
            "(cells) => cells.map((one) => one.title)"
        )
        assert len(hints) == 3, hints
        for title in ("Фазовый синхронизатор", "Силовой сердечник",
                      "Ключ аварийного запуска"):
            assert any(title in hint for hint in hints), hints
        # Ничего ещё не найдено — все три серые
        assert await row.locator(".blackout-item.have").count() == 0
        # Схема этажа с туманом
        assert await page.locator("#blackout-body .minimap").count() == 1
        assert await page.locator(".minimap-room.here").count() == 1
        # Ни дверей списком, ни журнала
        assert "Выходы" not in said and "Журнал" not in said
        # Отряд — последним блоком экрана
        last = await page.evaluate(
            "() => document.querySelector('#blackout-body')"
            ".lastElementChild.innerText"
        )
        assert "Боец-2" in last, last
        await browser.close()


async def test_the_minimap_shows_where_the_partners_stand(server, db):
    """Это подземелье: на схеме видно и себя, и партнёров по данджу."""
    from bot.blackout_service import act, look, snapshot
    from tests.test_blackout import NOW, enter

    people, run = await enter(db, 3)
    # Один уходит сам, двое остаются: подземелье проходят вместе, но
    # стоять в одной комнате никто не обязан
    at = NOW
    await act(db, people[1], "go", {"room": "O02"}, "m1", at)
    run = await look(db, run.id, at + 10)
    body = snapshot(run, people[0].user_id, at + 10)
    body["screen"] = "run"
    card = build_card(people[0], TOKEN, viewer_id=people[0].user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, blackout=body)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "blackout")
        await page.wait_for_selector("#blackout-body .minimap")

        # Фишки: по одной на каждого, и ровно одна своя
        assert await page.locator(".minimap-chip").count() == 3
        assert await page.locator(".minimap-chip.me").count() == 1
        # Ушедший стоит в своей комнате, а не рядом со мной
        mine = await page.locator(".minimap-room.here .minimap-chip").count()
        assert mine == 2, "партнёр, ушедший в другую комнату, остался на месте"
        await browser.close()


async def test_the_station_screen_refreshes_itself_on_the_move(server, db):
    """Шаг виден сам: выходить на карту и заходить снова не нужно.

    Этот баг плейтест нашёл первым: боец нажимал дверь, десять секунд
    шёл — и экран всё это время показывал прежнюю комнату, пока не
    выйдешь на карту города и не вернёшься. Экран рейда теперь
    спрашивает снимок сам, пока открыт.
    """
    from bot.blackout_service import act, look, snapshot
    from tests.test_blackout import NOW, enter

    people, run = await enter(db, 1)
    await act(db, people[0], "go", {"room": "O02"}, "step", NOW)
    walking = snapshot(await look(db, run.id, NOW + 2), people[0].user_id,
                       NOW + 2)
    walking["screen"] = "run"
    arrived = snapshot(await look(db, run.id, NOW + 10), people[0].user_id,
                       NOW + 10)
    arrived["screen"] = "run"
    assert walking["walking"] and not arrived["walking"]
    # Дошёл — и сразу бой: в проходной зомби. Это и есть та правда,
    # которую экран обязан получить сам
    assert arrived["fight"] and not walking["fight"]
    card = build_card(people[0], TOKEN, viewer_id=people[0].user_id)

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(
            executable_path=CHROMIUM, args=["--no-proxy-server"]
        )
        page = await browser.new_page(viewport={"width": 420, "height": 900})
        await page.route("**/api/card*", lambda route: route.fulfill(
            status=200, content_type="application/json", body=json.dumps(card),
        ))
        asked = {"count": 0}

        async def answer(route):
            asked["count"] += 1
            body = walking if asked["count"] < 2 else arrived
            await route.fulfill(
                status=200, content_type="application/json",
                body=json.dumps(body),
            )

        await page.route("**/api/blackout", answer)
        await page.route(IMAGES, lambda route: route.abort())
        await page.goto(f"{server.make_url('/')}")
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "blackout")
        await page.wait_for_selector("#blackout-body .shelf")

        # Первый снимок — в пути
        assert "В пути" in await page.locator("#blackout").inner_text()
        # Второго никто не просит: экран спрашивает его сам
        await page.wait_for_function(
            "() => document.querySelector('#blackout').innerText"
            ".includes('Бой · ход')",
            timeout=9000,
        )
        assert asked["count"] >= 2
        await browser.close()


async def test_the_keys_step_from_where_the_fighter_looks(server, db):
    """Шесть клавиш: четыре шага от взгляда и два поворота.

    Шаг считается не по карте, а от того, куда боец повёрнут: «вперёд»
    у смотрящего на север и у смотрящего на юг уводит в разные
    комнаты. Поэтому на клавишах стрелки, а не стороны света.
    """
    from bot.blackout_service import state_for
    from tests.test_blackout import NOW, enter

    people, run = await enter(db, 1)
    body = await state_for(db, people[0], NOW)
    view = body["view"]
    # На входе боец развёрнут к выходу, а не в стену
    assert view["facing"] == "east"
    assert view["sides"]["ahead"]["room"] == "O02"
    assert view["sides"]["left"]["wall"] and view["sides"]["behind"]["wall"]
    card = build_card(people[0], TOKEN, viewer_id=people[0].user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, blackout=body)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "blackout")
        await page.wait_for_selector("#blackout-body .stick-pad")

        # Четыре шага и два поворота
        assert await page.locator(".stick-key").count() == 6
        assert await page.locator(".key-turn").count() == 2
        # Вперёд — можно, в стену — нет
        assert not await page.locator(".key-up").first.is_disabled()
        assert await page.locator(".key-left").first.is_disabled()
        assert await page.locator(".key-down").first.is_disabled()
        said = await page.locator("#blackout").inner_text()
        assert "Смотрим на восток" in said
        await browser.close()


async def test_the_stage_draws_the_room_with_its_doorways(server, db):
    """Сцена: стены, пол, потолок и проём там, где есть ход."""
    from bot.blackout_service import state_for
    from tests.test_blackout import NOW, enter

    people, run = await enter(db, 1)
    body = await state_for(db, people[0], NOW)
    card = build_card(people[0], TOKEN, viewer_id=people[0].user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, blackout=body)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "blackout")
        await page.wait_for_selector("#blackout-body .stage-canvas")

        assert await page.locator(".stage-floor").count() == 1
        assert await page.locator(".stage-ceiling").count() == 1
        assert await page.locator(".stage-wall").count() == 3
        # Ход один — значит и проём один, и он не заперт
        assert await page.locator(".stage-door").count() == 1
        assert await page.locator(".stage-door.shut").count() == 0
        # Проём показывает, где выход, но не уводит: ходят джойстиком
        assert await page.locator(".stage-door").first.evaluate(
            "(one) => getComputedStyle(one).pointerEvents"
        ) == "none"
        # Фон зоны лежит под стенами
        assert await page.locator(".stage-back").count() == 1
        # И шкала перехода на месте, пока никуда не идём
        assert "Готов идти" in await page.locator("#blackout").inner_text()
        await browser.close()


async def test_the_stage_puts_the_zombies_in_the_room(server, db):
    """Зомби стоят на сцене, с полоской здоровья, а не только в списке."""
    from bot.blackout_service import state_for
    from tests.test_blackout import NOW, enter, walk

    people, run = await enter(db, 1)
    at = await walk(db, people, run, "O02", NOW)
    body = await state_for(db, people[0], at)
    assert body["view"]["foes"], "в проходной зомби"
    assert body["view"]["locked"], "выходы заперты боем"
    card = build_card(people[0], TOKEN, viewer_id=people[0].user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, blackout=body)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "blackout")
        await page.wait_for_selector("#blackout-body .stage-canvas")

        assert await page.locator(".stage-foe").count() == len(
            body["view"]["foes"]
        )
        assert await page.locator(".stage-foe-hp").count() == len(
            body["view"]["foes"]
        )
        # Комнату видно и в бою — а вот управления под шкалой уже нет
        assert await page.locator(".stick-pad").count() == 0
        await browser.close()


async def test_the_minimap_arrow_shows_which_way_the_fighter_looks(server, db):
    """На схеме у своего бойца стрелка, и она поворачивается вместе с ним."""
    from bot.blackout_service import act, state_for
    from tests.test_blackout import NOW, enter

    people, run = await enter(db, 1)
    body = await state_for(db, people[0], NOW)
    mine = [
        one for room in body["map"]["rooms"] for one in room["party"]
        if one["me"]
    ]
    assert mine and mine[0]["facing"] == "east"
    card = build_card(people[0], TOKEN, viewer_id=people[0].user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, blackout=body)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "blackout")
        await page.wait_for_selector("#blackout-body .minimap")

        # Стрелка одна — своя. Чужие взгляды на схеме не рисуются
        assert await page.locator(".minimap-arrow").count() == 1
        spin = await page.locator(".minimap-arrow").first.get_attribute(
            "transform"
        )
        # Стрелка нарисована остриём вверх: на восток её кладут набок
        assert "rotate(90)" in spin, spin
        await browser.close()

    # Повернулись — стрелка повернулась
    await act(db, people[0], "turn", {"where": "right"}, "t1", NOW)
    after = await state_for(db, people[0], NOW)
    mine = [
        one for room in after["map"]["rooms"] for one in room["party"]
        if one["me"]
    ]
    assert mine[0]["facing"] == "south"


async def test_the_minimap_signs_where_each_stair_leads(server, db):
    """Лестница на схеме подписана: вверх или вниз и на какой этаж."""
    from bot.blackout_service import state_for
    from tests.test_blackout import NOW, enter

    people, run = await enter(db, 1)
    body = await state_for(db, people[0], NOW)
    # Отряд входит на территорию, а лестница тут одна — на другом её
    # конце. Доходить до неё боем ради подписи незачем: что и куда
    # ведёт, считает сервер, и это проверено отдельно
    # (`test_every_stair_on_the_minimap_says_where_it_leads`). Здесь
    # спрашивается только одно — попадает ли подпись на схему
    here = next(one for one in body["map"]["rooms"] if one["here"])
    here["stairs"] = [
        {"layer": "F1", "title": "1 этаж", "up": True, "rooms": ["F101"]},
        {"layer": "B", "title": "Подвал", "up": False, "rooms": ["B01"]},
    ]
    card = build_card(people[0], TOKEN, viewer_id=people[0].user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, blackout=body)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "blackout")
        await page.wait_for_selector("#blackout-body .minimap")

        said = page.locator(".minimap-room.here .minimap-stairs")
        assert await said.all_text_contents() == ["↑ 1 этаж", "↓ Подвал"]
        # Под каждой подписью плашка: без неё линия коридора шла бы
        # сквозь буквы
        assert await page.locator(
            ".minimap-room.here .minimap-stairs-plate"
        ).count() == 2
        # Подписи лежат под плитой комнаты и не наезжают друг на друга
        tops = [
            float(await page.locator(
                ".minimap-room.here .minimap-stairs-plate"
            ).nth(step).get_attribute("y"))
            for step in (0, 1)
        ]
        assert tops[1] - tops[0] >= 16, tops
        # Комнате без лестницы подписывать нечего
        assert await page.locator(
            ".minimap-room:not(.here) .minimap-stairs"
        ).count() == 0
        await browser.close()


async def test_the_dungeon_fight_offers_the_tricks(server, db):
    """Боёвка как в рейде: та же панель приёмов и та же шкала энергии."""
    from bot.blackout_service import act, state_for
    from tests.test_blackout import NOW, enter

    people, run = await enter(db, 2)
    at = NOW
    await act(db, people[0], "lead", {"room": "O02"}, "w1", at)
    body = await state_for(db, people[0], at + 10)
    assert body["fight"]["abilities"]["tricks"]
    card = build_card(people[0], TOKEN, viewer_id=people[0].user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, blackout=body)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "blackout")
        await page.wait_for_selector("#blackout-body .tricks")

        assert await page.locator("#blackout-body .energy").count() == 1
        assert await page.locator("#blackout-body .trick").count() == len(
            body["fight"]["abilities"]["tricks"]
        )
        await browser.close()


async def test_the_lobby_says_when_the_station_opens_for_this_fighter(server, db):
    """Личный откат виден до кнопки, а не отказом после неё."""
    from bot.blackout_service import lobby_for
    from bot.game.blackout import LOCK_WON, WON_COOLDOWN_DAYS
    from tests.test_blackout import NOW, make_player as a_fighter

    one = a_fighter(1, "Тайлер")
    one.location = "power_station"
    await db.save_player(one)
    await db.blackout_lock(
        one.user_id, NOW + WON_COOLDOWN_DAYS * 86_400, LOCK_WON, NOW
    )
    body = await lobby_for(db, one, NOW)
    assert body["locked_until"] and "пройдена" in body["locked_why"]
    card = build_card(one, TOKEN, viewer_id=one.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, blackout=body)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "blackout")
        await page.wait_for_selector("#blackout-body .btn")

        said = await page.locator("#blackout").inner_text()
        assert "3 дня" in said, said
        shut = page.locator("#blackout-body .btn", has_text="Станция закрыта")
        assert await shut.count() == 1
        assert await shut.first.is_disabled()
        await browser.close()


async def test_the_station_screen_offers_the_potions(server, db):
    """Передышки за комнату нет — зато есть склянки и кнопка на них.

    Пить зовут после боя, а не во время: в бою экран занят боем, и
    склянки под ним не показываются вовсе.
    """
    from bot.blackout_service import act, state_for
    from tests.test_blackout import NOW, enter, walk, win_here

    people, run = await enter(db, 2)
    at = await walk(db, people, run, "O02", NOW)
    at = await win_here(db, people, run.id, at)
    for one in people:
        await act(db, one, "done", {}, f"d{one.user_id}", at)
    body = await state_for(db, people[0], at)
    assert not body["fight"] and not body["aftermath"]
    assert body["potions"], "склянки в рюкзаке должны прийти в снимок"
    card = build_card(people[0], TOKEN, viewer_id=people[0].user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, blackout=body)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "blackout")
        await page.wait_for_selector("#blackout-body .shelf")

        said = await page.locator("#blackout").inner_text()
        assert "Склянки" in said
        assert "Большой эликсир восстановления" in said
        # И кнопки «поднять» больше нет: упавших тут не поднимают
        assert await page.locator(
            "#blackout-body .btn", has_text="Поднять"
        ).count() == 0
        await browser.close()


async def test_the_raid_screen_fits_a_narrow_phone(server, db):
    """Узкий телефон: кнопки не налезают друг на друга и не уезжают."""
    from bot.blackout_service import look, run_of, snapshot
    from tests.test_blackout import NOW, enter

    people, run = await enter(db, 4)
    run = await look(db, run.id, NOW)
    body = snapshot(run, people[0].user_id, NOW)
    body["screen"] = "run"
    card = build_card(people[0], TOKEN, viewer_id=people[0].user_id)

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(
            executable_path=CHROMIUM, args=["--no-proxy-server"]
        )
        page = await browser.new_page(viewport={"width": 320, "height": 760})
        await page.route("**/api/card*", lambda route: route.fulfill(
            status=200, content_type="application/json",
            body=json.dumps(card),
        ))
        await page.route("**/api/blackout", lambda route: route.fulfill(
            status=200, content_type="application/json",
            body=json.dumps(body),
        ))
        await page.route(IMAGES, lambda route: route.abort())
        await page.goto(f"{server.make_url('/')}")
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "blackout")
        await page.wait_for_selector("#blackout-body .shelf")

        width = await page.evaluate(
            "() => document.documentElement.scrollWidth"
        )
        assert width <= 320, f"страница шире экрана: {width}"
        boxes = await page.locator("#blackout-body .btn").all()
        for one in boxes:
            box = await one.bounding_box()
            if box is None:
                continue
            assert box["x"] >= -1, "кнопка уехала за левый край"
            assert box["x"] + box["width"] <= 321, "кнопка уехала вправо"
        await browser.close()


# ---------- суд ----------


async def test_the_court_shows_the_docket_to_the_robe_and_the_ladder_to_all(
    server, db
):
    """Судья видит дела, остальные — свой приговор. Лестница видна обоим."""
    from bot.court_service import sentence
    from bot.webapp.court import build_court
    from tests.test_theft import NOW, a_theft, judge_at_court

    row = await a_theft(db)
    judge = await judge_at_court(db)
    body = await build_court(db, judge, NOW)
    card = build_card(judge, TOKEN, viewer_id=judge.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, court=body)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "court")
        await page.wait_for_selector("#court-body .shelf")

        said = await page.locator("#court-body").inner_text()
        assert str(row["plate"]) in said and "Вор" in said
        # Мера написана заранее: судья решает, быть приговору или нет
        assert "300" in said and "1-й" in said.replace(" ", " ")
        verdict = page.locator("#court-body .btn", has_text="Приговор")
        assert await verdict.count() == 1
        await browser.close()

    # А тот же экран глазами осуждённого: своё дело и ни одного чужого
    await sentence(db, judge, int((await db.theft_cases(judged=False))[0]["id"]), NOW)
    thief = await db.get_player(2)
    mine = await build_court(db, thief, NOW)
    card = build_card(thief, TOKEN, viewer_id=thief.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, court=mine)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "court")
        await page.wait_for_selector("#court-body .shelf")

        said = await page.locator("#court-body").inner_text()
        assert "300" in said and str(row["plate"]) in said
        assert await page.locator(
            "#court-body .btn", has_text="Приговор"
        ).count() == 0, "приговоры выносит мантия, а не осуждённый"
        await browser.close()


# ---------- школа боевых искусств ----------


async def test_the_school_has_four_tabs_and_opens_on_your_tricks(server, db):
    """Вкладок три: свои приёмы, обучение и найм. Первой стоит своё."""
    from bot.webapp.dojo import build_dojo
    from tests.test_dojo_school import student

    me = await student(db)
    await db.add_deeds(me.user_id, {"hit": 1200, "dodge": 80})
    body = await build_dojo(db, me, now_ts())
    card = build_card(me, TOKEN, viewer_id=me.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, dojo=body)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "dojo")
        await page.wait_for_selector("#dojo-body .shelf")

        assert await page.locator("#dojo-tabs .chip").all_inner_texts() == [
            "Ваши приёмы", "Обучение", "Найм бойцов", "Трансферы",
        ]
        assert await page.locator("#dojo-tabs .chip.on").inner_text() == (
            "Ваши приёмы"
        )
        heads = await page.locator("#dojo-body .shelf-head").all_inner_texts()
        assert heads == ["Приёмы · 4 из 4", "Сделано в боях"]
        # Свои приёмы — с ценой по своей ступени
        said = await page.locator("#dojo-body").inner_text()
        assert "Сильный удар" in said and "3 ⚡ · приём 1 ступени" in said
        assert "Точных ударов · Воин" in said and "1\u00a0200" in said
        # Каталога на этой вкладке нет
        assert await page.locator("#dojo-body .dojo-line").count() == 0
        await browser.close()


async def test_the_study_tab_lists_what_you_can_learn_and_filters_it(
    server, db
):
    """«Обучение»: компактные строки с «+» и фильтр по цене в энергии."""
    from bot.webapp.dojo import build_dojo
    from tests.test_dojo_school import student

    me = await student(db)
    body = await build_dojo(db, me, now_ts())
    card = build_card(me, TOKEN, viewer_id=me.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, dojo=body)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "dojo")
        await page.wait_for_selector("#dojo-body .shelf")

        await page.locator("#dojo-tabs .chip", has_text="Обучение").click()
        await page.wait_for_selector("#dojo-body .dojo-line")

        # Двенадцать невыученных, у каждого «+» и цена в делах
        assert await page.locator("#dojo-body .dojo-line").count() == 12
        assert await page.locator("#dojo-body .dojo-plus").count() == 12
        nimble = page.locator(
            "#dojo-body .dojo-line", has_text="Проворность"
        ).first
        said = await nimble.inner_text()
        assert "3 ⚡" in said and "500 уворотов" in said

        # Фильтр по цене: «Все» плюс четыре цены
        chips = await page.locator("#dojo-body .bubbles .chip").all_inner_texts()
        assert chips == ["Все", "3 ⚡", "6 ⚡", "9 ⚡", "12 ⚡"]
        await page.locator("#dojo-body .chip", has_text="6 ⚡").click()
        await page.wait_for_selector("#dojo-body .dojo-line")
        assert await page.locator("#dojo-body .dojo-line").count() == 3
        assert await page.locator(
            "#dojo-body .shelf-head"
        ).inner_text() == "Приёмы по 6 ⚡ · 3"
        await browser.close()


async def test_the_plus_tells_what_it_takes_and_starts_the_study(server, db):
    """«+» спрашивает согласие словами задания и начинает учёбу."""
    from bot.webapp.dojo import build_dojo
    from tests.test_dojo_school import student

    me = await student(db)
    body = await build_dojo(db, me, now_ts())
    card = build_card(me, TOKEN, viewer_id=me.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, dojo=body)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "dojo")
        await page.locator("#dojo-tabs .chip", has_text="Обучение").click()
        await page.wait_for_selector("#dojo-body .dojo-line")
        await page.evaluate(
            "window.sent = null;"
            "window.post = async (url, payload) => {"
            "  window.sent = payload; return {};"
            "};"
        )

        await page.locator(
            "#dojo-body .dojo-line", has_text="Проворность"
        ).first.locator(".dojo-plus").click()
        await page.wait_for_selector("#sheet:not(.hidden)")

        said = await page.locator("#sheet-list").inner_text()
        assert "вам нужно будет увернуться 500 раз" in said
        assert "«Сильный удар» забудется навсегда" in said
        assert await page.locator("#sheet-list .btn").all_inner_texts() == [
            "Начать изучать", "Отмена",
        ]

        await page.locator("#sheet-list .btn").first.click()
        assert await page.evaluate("window.sent") == {
            "action": "start", "code": "nimble",
        }
        await browser.close()


async def test_the_study_tab_shows_only_the_bar_while_it_fills(server, db):
    """Пока приём учится, на вкладке только он — со шкалой и числом."""
    from bot.dojo_service import start
    from bot.webapp.dojo import build_dojo
    from tests.test_dojo_school import student

    me = await student(db)
    await start(db, me, "nimble", now_ts())
    await db.add_deeds(me.user_id, {"dodge": 125})
    body = await build_dojo(db, me, now_ts())
    card = build_card(me, TOKEN, viewer_id=me.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, dojo=body)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "dojo")
        await page.locator("#dojo-tabs .chip", has_text="Обучение").click()
        await page.wait_for_selector("#dojo-body .deed-bar")

        heads = await page.locator("#dojo-body .shelf-head").all_inner_texts()
        assert heads == ["В обучении"]
        said = await page.locator("#dojo-body").inner_text()
        assert "Уворотов 125/500" in said
        assert "375 уворотов" in said and "«Сильный удар»" in said
        # Четверть пути — четверть шкалы
        assert await page.evaluate(
            "el('dojo-body').querySelector('.deed-fill').style.width"
        ) == "25%"
        # Выбирать нечего: каталога и фильтра на экране нет
        assert await page.locator("#dojo-body .dojo-line").count() == 0
        assert await page.locator("#dojo-body .chip").count() == 0
        assert await page.locator("#dojo-body .btn").all_inner_texts() == [
            "Бросить"
        ]
        await browser.close()


async def test_a_full_bar_asks_to_confirm_the_swap_with_pictures(server, db):
    """Набрал — «Изучить», и окно показывает, что уйдёт и что придёт."""
    from bot.dojo_service import start
    from bot.webapp.dojo import build_dojo
    from tests.test_dojo_school import student

    me = await student(db)
    await start(db, me, "nimble", now_ts())
    await db.add_deeds(me.user_id, {"dodge": 500})
    body = await build_dojo(db, me, now_ts())
    card = build_card(me, TOKEN, viewer_id=me.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, dojo=body)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "dojo")
        await page.locator("#dojo-tabs .chip", has_text="Обучение").click()
        await page.wait_for_selector("#dojo-body .dojo-ready")
        await page.evaluate(
            "window.sent = null;"
            "window.post = async (url, payload) => {"
            "  window.sent = payload; return {};"
            "};"
        )

        ready = page.locator("#dojo-body .dojo-ready")
        assert await ready.locator(".shelf-head").inner_text() == (
            "Набрано: можно изучить"
        )
        # Набранный приём место в обучении не занимает: каталог рядом
        assert await page.locator("#dojo-body .dojo-line").count() == 12
        await ready.locator(".btn", has_text="Изучить").click()
        await page.wait_for_selector(".dojo-swap")

        sides = await page.locator(".dojo-swap-side").all_inner_texts()
        assert len(sides) == 2
        assert "Забудется" in sides[0] and "Сильный удар" in sides[0]
        assert "Выучится" in sides[1] and "Проворность" in sides[1]
        assert await page.locator(".dojo-swap-side .skill-pic").count() == 2
        assert await page.locator("#sheet-list .btn").all_inner_texts() == [
            "Подтвердить", "Отменить",
        ]

        await page.locator("#sheet-list .btn").first.click()
        assert await page.evaluate("window.sent") == {
            "action": "learn", "code": "nimble",
        }
        await browser.close()


# ---------- барбершоп и салон красоты ----------


async def test_the_barbershop_shows_the_shelf_with_prices(server):
    """Полка дома: двенадцать мужских образов, и платные с ценой."""
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, barber=barber_shelf()
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "barber")
        await page.wait_for_selector("#barber-body .look")

        assert await page.locator("#barber-title").inner_text() == "Барбершоп"
        assert await page.locator("#barber-body .look").count() == 12
        tags = await page.locator("#barber-body .look-tag").all_inner_texts()
        assert sum(1 for tag in tags if "💰" in tag) == 9
        assert await page.locator("#shop-purse-barber").inner_text() != ""
        await browser.close()


async def test_buying_a_look_in_the_shop_asks_first(server):
    """Покупка спрашивает согласие и уходит кодом образа."""
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, barber=barber_shelf()
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "barber")
        await page.wait_for_selector("#barber-body .look")
        await page.evaluate(
            "window.sent = null;"
            "window.confirmAction = async () => true;"
            "window.post = async (url, payload) => {"
            "  window.sent = payload; return {};"
            "};"
        )

        await page.locator(
            "#barber-body .look", has_text="Ветеран клуба"
        ).click()

        assert await page.evaluate("window.sent") == {
            "action": "buy", "code": "veteran",
        }
        await browser.close()


async def test_a_woman_in_the_barbershop_is_told_why_not(server):
    """Чужой дом не продаёт и говорит почему — а полку показывает."""
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    shelf = barber_shelf(mine=False)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, barber=shelf)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "barber")
        await page.wait_for_selector("#barber-body .look")
        await page.evaluate(
            "window.sent = null;"
            "window.post = async (url, payload) => {"
            "  window.sent = payload; return {};"
            "};"
        )
        # Отказ приходит всплывашкой: без Telegram это обычный alert
        said = []

        def on_dialog(dialog):
            said.append(dialog.message)
            asyncio.ensure_future(dialog.dismiss())

        page.on("dialog", on_dialog)

        assert await page.locator("#barber-body .look").count() == 12
        await page.locator(
            "#barber-body .look", has_text="Ветеран клуба"
        ).click()

        assert await page.evaluate("window.sent") is None, "ничего не купили"
        assert said and "берут их мужчины" in said[0]
        await browser.close()


async def test_the_station_offers_cash_or_card_with_a_discount(server, db):
    """На станции виден переключатель кошелька и скидка по карте."""
    from bot.game.bank import CARD_DISCOUNT
    from bot.webapp.charging import build_charge
    from tests.test_charge import carded, drained, driver

    me = await carded(db, await driver(db, credits=1000))
    me = await drained(db, me, 20)
    body = await build_charge(db, me, now_ts())
    card = build_card(me, TOKEN, viewer_id=me.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, charge=body)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "charge")
        await page.wait_for_selector("#charge-body .wallet")

        picks = await page.locator("#charge-body .wallet-pick").all_inner_texts()
        assert len(picks) == 2
        assert "Наличные" in picks[0] and "Карта" in picks[1]
        assert f"−{CARD_DISCOUNT}%" in picks[1], "скидка видна на самой кнопке"
        assert "card" == await page.locator(
            "#charge-body .wallet-pick.on"
        ).get_attribute("data-purse")
        assert f"−{CARD_DISCOUNT}% к ценам" in await page.locator(
            "#charge-body .wallet-note"
        ).inner_text()

        # И мерки посчитаны по карте: 47 вместо пятидесяти
        await page.locator("#charge-body .charge-slot").first.click()
        await page.locator(".charge-car-tile").first.click()
        await page.wait_for_selector(".charge-steps")
        squares = await page.locator(".charge-step").all_inner_texts()
        assert "47 💰" in squares[0] and "71 💰" in squares[1]
        await browser.close()


async def test_the_raid_house_keeps_the_raid_button_in_the_header(server):
    """Кнопка «Рейд» стоит в шапке дома рядом с «Работой».

    Прежде дверь казино открывала раздел рейда, и войти в него иначе было
    нельзя: переключился на «Бои» — возвращайся через карту. Теперь во
    всяком рейдовом доме в шапке стоит та же кнопка, что и на полигоне, —
    а пока раздел рейда открыт, она горит, как «Смена» у работы.
    """
    async with async_playwright() as pw:
        browser, page = await open_raid(pw, server)

        # Пришли в казино: раздел рейда открыт, и кнопка это показывает
        assert await page.locator(".raid-entry").count() == 1
        assert await page.locator(".raid-entry").inner_text() == "🎖 Рейд"
        assert "on" in (
            await page.locator(".raid-entry").get_attribute("class")
        )
        # Шапка у неё та же, что у «Работы»: обе лежат в .screen-head,
        # рядом с кнопкой выхода на карту
        head = page.locator("#club .screen-head")
        assert await head.locator(".raid-entry").count() == 1
        assert await head.locator(".back").count() == 1

        # Ушли в рюкзак — кнопка уехала с ним: она рисуется в шапке того
        # экрана, что открыт
        await page.locator("#tab-bag").click()
        await page.wait_for_selector("#bag:not(.hidden)")
        assert await page.locator("#club .raid-entry").count() == 0
        assert await page.locator("#bag .screen-head").count() == 0

        # Кнопка внизу ведёт в справочную, а справочная — не дом:
        # кнопок дома у неё нет и шапки тоже. Искать рейд над чужим
        # рейтингом никто не станет, а невидимая кнопка в спрятанной
        # шапке хуже, чем её отсутствие
        await page.locator("#tab-club").click()
        await page.wait_for_selector("#club-ladder:not(.hidden)")
        assert await page.locator("#club .raid-entry").count() == 0

        # Вернулись в казино ногами — и кнопка снова в шапке, и горит
        await page.evaluate("openRaidHouse('casino')")
        await page.wait_for_selector("#club-raid:not(.hidden)")
        assert "on" in (
            await page.locator(".raid-entry").get_attribute("class")
        )

        # В казино она ещё и переключатель: нажата — рейд, отжата — зал
        await page.locator(".raid-entry").click()
        await page.wait_for_selector("#casino:not(.hidden)")
        assert "on" not in (
            await page.locator("#casino .raid-entry").get_attribute("class")
        )
        await page.locator("#casino .raid-entry").click()
        await page.wait_for_selector("#club-raid:not(.hidden)")
        await browser.close()


# ---------- номера, угон и патруль ----------


async def test_the_wash_shows_the_plate_and_offers_a_new_one(server, db):
    """Автомойка: знак крупно, розыск красным и цена нового номера."""
    from bot.car_service import buy, steal, wheel
    from bot.police_service import file_theft
    from bot.webapp.wash import build_wash
    from tests.test_theft import NOW, make_player as a_driver, mafioso, stand

    owner = await stand(db, a_driver(1, "Жертва", seen=0))
    await buy(db, owner, "street_compact", NOW)
    await wheel(db, owner, "street_compact", NOW)
    row = await db.car_row(1, "street_compact")
    # Угоняют там, где стоит хозяин, а номер перебивают на мойке
    thief = await mafioso(db, a_driver(2, "Вор"))
    await steal(db, thief, int(row["id"]), NOW)
    victim = await db.get_player(1)
    victim.location = "vcpd"
    await db.save_player(victim)
    await file_theft(db, victim, int(row["id"]), NOW)

    fresh = await db.get_player(2)
    fresh.location = "car_wash"
    await db.save_player(fresh)
    body = await build_wash(db, fresh, NOW)
    card = build_card(fresh, TOKEN, viewer_id=fresh.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(fresh))
        await page.route("**/api/wash", lambda route: route.fulfill(
            status=200, content_type="application/json", body=json.dumps(body)
        ))
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "wash")
        await page.wait_for_selector("#wash-body .shelf")

        plate = page.locator("#wash-body .plate")
        assert await plate.inner_text() == str(row["plate"])
        # В розыске — красная рамка: по этому знаку машину и ищут
        assert "wanted" in (await plate.get_attribute("class"))
        said = await page.locator("#wash-body").inner_text()
        assert "в розыске" in said
        assert "Перебить номер" in said and "500" in said.replace(" ", " ")
        await browser.close()


async def test_the_traffic_sheet_offers_the_fine_and_the_address(server, db):
    """Автоучёт в участке: без прав — штраф, в розыске — адрес, а не кнопка."""
    from bot.car_service import buy, steal, wheel
    from bot.police_service import file_theft
    from bot.webapp.driving import build_police
    from bot.webapp.police import build_police_board
    from tests.test_theft import (
        NOW, make_player as a_driver, mafioso, officer, stand,
    )

    owner = await stand(db, a_driver(1, "Жертва", seen=0))
    await buy(db, owner, "street_compact", NOW)
    await wheel(db, owner, "street_compact", NOW)
    row = await db.car_row(1, "street_compact")
    thief = await mafioso(db, a_driver(2, "Вор", where="bar"))
    await steal(db, thief, int(row["id"]), NOW)
    victim = await db.get_player(1)
    victim.location = "vcpd"
    await db.save_player(victim)
    await file_theft(db, victim, int(row["id"]), NOW)

    cop = await officer(db)
    body = build_police(cop)
    body.update(await build_police_board(db, cop, NOW))
    card = build_card(cop, TOKEN, viewer_id=cop.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, police=body)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "police")
        await page.wait_for_selector("#police-body .shelf")

        said = await page.locator("#police-body").inner_text()
        assert "Автоучёт" in said and str(row["plate"]) in said
        assert "в розыске" in said and "без прав" in said
        # Розыск машин говорит, где она стоит: кнопки возврата нет
        assert "Розыск машин" in said and "Бар" in said
        for gone in ("Изъять", "Вернуть"):
            assert await page.locator(
                "#police-body .btn", has_text=gone
            ).count() == 0, f"кнопки «{gone}» в участке быть не должно"
        await browser.close()


async def test_a_foreign_script_error_is_reported_with_its_real_place(server):
    """«Script error.» из чужого скрипта не выдаётся за падение карточки.

    Такое приходит из `telegram-web-app.js`: он лежит на telegram.org, и
    браузер по правилу одного источника отдаёт одно «Script error.» без
    текста и стека. Раньше обработчик строил `new Error` сам, и стек
    получался по месту вызова — по самому обработчику. В журнале это
    выглядело как падение карточки в строке, где она только слушает, и
    чинить было нечего. Теперь место берётся из события.
    """
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    reports: list[dict] = []

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card)

        async def catch(route):
            reports.append(json.loads(route.request.post_data or "{}"))
            await route.fulfill(
                status=200, content_type="application/json", body="{}"
            )

        await page.route("**/api/oops", catch)
        await page.wait_for_selector("#hero:not(.hidden)")
        await page.evaluate(
            """() => window.dispatchEvent(new ErrorEvent("error", {
                message: "Script error.",
                filename: "https://telegram.org/js/telegram-web-app.js",
                lineno: 112,
                colno: 7,
            }))"""
        )
        await page.wait_for_function("() => true")
        for _ in range(50):
            if reports:
                break
            await page.wait_for_timeout(100)
        await browser.close()

    assert reports, "отчёт о чужой ошибке до сервера не доехал"
    said = reports[0]
    assert "telegram-web-app.js:112:7" in said["message"], said["message"]
    assert "Script error." in said["message"]
    assert not said["stack"], "подложного стека в отчёте быть не должно"


async def test_the_look_stays_while_the_fighter_walks(server, db):
    """В пути комнату видно и джойстик на месте — просто он не слушается.

    Раньше экран на время перехода убирал управление целиком, и десять
    секунд человек смотрел на пустое место. Смотреть в пути есть на
    что: та комната, из которой выходишь, никуда не делась.
    """
    from bot.blackout_service import act, look, snapshot
    from tests.test_blackout import NOW, enter

    people, run = await enter(db, 1)
    await act(db, people[0], "go", {"room": "O02"}, "step", NOW)
    body = snapshot(await look(db, run.id, NOW + 2), people[0].user_id, NOW + 2)
    body["screen"] = "run"
    assert body["walking"], "боец в пути"
    card = build_card(people[0], TOKEN, viewer_id=people[0].user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, blackout=body)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "blackout")
        await page.wait_for_selector("#blackout-body .stage-canvas")

        assert await page.locator(".stick-pad").count() == 1, "джойстик на месте"
        assert await page.locator(".key-up").first.is_disabled(), (
            "в пути клавиши не слушаются"
        )
        said = await page.locator("#blackout").inner_text()
        assert "В пути" in said and " с" in said
        await browser.close()


async def test_the_take_button_stands_under_the_walk_bar(server, db):
    """Кнопка «взять» стоит сразу под шкалой хода, выше джойстика."""
    from bot.blackout_service import look, member, raise_flag, snapshot
    from tests.test_blackout import NOW, enter

    people, run = await enter(db, 1)
    run = await look(db, run.id, NOW)
    one = member(run.state, people[0].user_id)
    one["room"] = "F209"  # тайник с модулем
    raise_flag(run.state, "hunter_defeated", NOW)
    body = snapshot(run, people[0].user_id, NOW)
    body["screen"] = "run"
    assert body["pickup"]["can_take"], "модуль лежит и его можно взять"
    card = build_card(people[0], TOKEN, viewer_id=people[0].user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, blackout=body)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "blackout")
        await page.wait_for_selector("#blackout-body .stick-row")

        take = page.locator("#blackout-body .btn", has_text="Взять")
        assert await take.count() == 1
        # Порядок блоков: сцена, шкала, действия, джойстик
        order = await page.evaluate(
            "() => [...document.querySelector('#blackout-body').children]"
            ".map((one) => one.className)"
        )
        assert order[0].startswith("stage") and order[1] == "walkbar", order
        assert order[2] == "shelf" and order[3] == "stick-row", order
        await browser.close()


async def test_the_fight_takes_the_screen_and_hands_it_back(server, db):
    """Бой занимает экран целиком, а вернуть управление — кнопкой.

    Ниже шкалы хода в бою нет ничего, кроме самого боя: джойстик,
    схема и склянки под ним — приглашение нажать не то. Кончился бой —
    на том же месте итог и «Завершить бой», и только после неё экран
    снова становится ходячим.
    """
    from bot.blackout_service import act, state_for
    from tests.test_blackout import NOW, enter, walk, win_here

    people, run = await enter(db, 2)
    at = await walk(db, people, run, "O02", NOW)
    fight = await state_for(db, people[0], at)
    assert fight["fight"], "в проходной дерутся"
    card = build_card(people[0], TOKEN, viewer_id=people[0].user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, blackout=fight)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "blackout")
        await page.wait_for_selector("#blackout-body .raid-board")

        # Обе стороны на доске: отряд и зомби, как в любом другом рейде
        assert await page.locator(".raid-mates .stack-card").count() >= 1
        assert await page.locator(".raid-foes .boss-card").count() == 1
        assert await page.locator("#blackout-body #blackout-go"
                                  ).count() == 1
        # И ничего больше ниже шкалы
        for gone in (".stick-pad", ".minimap", ".blackout-items"):
            assert await page.locator(gone).count() == 0, gone
        await browser.close()

    at = await win_here(db, people, run.id, at)
    over = await state_for(db, people[0], at)
    assert over["aftermath"] and not over["fight"]
    await act(db, people[0], "done", {}, "d1", at)
    calm = await state_for(db, people[0], at)
    assert not calm["aftermath"]

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(
            executable_path=CHROMIUM, args=["--no-proxy-server"]
        )
        page = await browser.new_page(viewport={"width": 420, "height": 900})
        await page.route("**/api/card*", lambda route: route.fulfill(
            status=200, content_type="application/json", body=json.dumps(card),
        ))
        pressed = {"yes": False}

        async def answer(route):
            if route.request.method == "POST":
                pressed["yes"] = True
            body = calm if pressed["yes"] else over
            await route.fulfill(
                status=200, content_type="application/json",
                body=json.dumps(body),
            )

        await page.route("**/api/blackout", answer)
        await page.route(IMAGES, lambda route: route.abort())
        await page.goto(f"{server.make_url('/')}")
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "blackout")
        await page.wait_for_selector("#blackout-body .fight-finish")

        said = await page.locator(".fight-finish").inner_text()
        assert "зачищена" in said, said
        assert await page.locator(".stick-pad").count() == 0
        await page.locator(
            "#blackout-body .btn", has_text="Завершить бой"
        ).click()
        await page.wait_for_selector("#blackout-body .stick-row")
        assert pressed["yes"], "кнопка должна дойти до сервера"
        assert await page.locator(".minimap").count() == 1
        await browser.close()


async def test_the_station_picks_the_turn_the_way_every_fight_does(server, db):
    """Выбор хода на станции — те же столбцы переключателей, что везде.

    Станция рисовала свой ряд мелких кнопок в строку, и боец, который
    ходит в рейды, видел здесь другой орган управления. Теперь тут
    `zoneColumns`: столбец на руку с оружием, столбец блока — и блок
    сразу своей ширины, как на ринге.
    """
    from bot.blackout_service import act, state_for
    from tests.test_blackout import NOW, enter

    people, run = await enter(db, 2)
    await act(db, people[0], "lead", {"room": "O02"}, "w1", NOW)
    body = await state_for(db, people[0], NOW + 10)
    fight = body["fight"]
    assert fight and fight["hands"], "столбцы ударов считает сервер"
    assert len(fight["attacks"]) == 5, "зон удара пять"
    wide = fight["blocks"][0]["title"].count("+") + 1
    assert wide >= 2, "блок шире одной зоны, как и везде"
    card = build_card(people[0], TOKEN, viewer_id=people[0].user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, blackout=body)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "blackout")
        await page.wait_for_selector("#blackout-body .zone-columns")

        # Столбцов столько же, сколько рук, плюс блок
        heads = await page.locator("#blackout-body .zone-head"
                                   ).all_inner_texts()
        assert len(heads) == len(fight["hands"]) + 1, heads
        assert "Блок" in heads[-1]
        # И это переключатели, а не кнопки
        dots = page.locator("#blackout-body .zone input[type=radio]")
        assert await dots.count() == 5 + len(fight["blocks"])
        # Пока ход не намечен целиком, «Вперёд!» не нажать
        go = page.locator("#blackout-body #blackout-go")
        assert await go.is_disabled()
        await page.locator("#blackout-body .zone", has_text="Корпус"
                           ).first.click()
        assert await go.is_disabled(), "удар есть, блока нет"
        await page.locator(
            "#blackout-body .zone-list"
        ).last.locator(".zone").first.click()
        assert not await go.is_disabled()
        await browser.close()


async def test_the_launch_parts_are_pictures_grey_until_found(server, db):
    """Элементы запуска — картинки: серая не найдена, цветная найдена."""
    from bot.blackout_service import look, raise_flag, snapshot
    from bot.game.blackout import SYNCHRONIZER
    from tests.test_blackout import NOW, enter

    people, run = await enter(db, 1)
    run = await look(db, run.id, NOW)
    raise_flag(run.state, SYNCHRONIZER, NOW)  # один модуль уже у отряда
    body = snapshot(run, people[0].user_id, NOW)
    body["screen"] = "run"
    found = [one for one in body["items"] if one["have"]]
    assert len(found) == 1 and found[0]["image"], "картинка модуля в снимке"
    card = build_card(people[0], TOKEN, viewer_id=people[0].user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, blackout=body, images=True
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "blackout")
        await page.wait_for_selector("#blackout-body .blackout-item-pic")

        assert await page.locator(".blackout-item-pic").count() == 3
        # Найденный — в цвете, остальные обесцвечены
        shades = await page.locator(".blackout-item-pic").evaluate_all(
            "(pics) => pics.map((one) => getComputedStyle(one).filter)"
        )
        colour = [one for one in shades if one in ("none", "")]
        assert len(colour) == 1, shades
        assert all("grayscale" in one for one in shades if one not in colour)
        # Подпись названия ушла в подсказку, а не в строку под картинкой
        said = await page.locator("#blackout-body .stick-row").inner_text()
        assert "Фазовый синхронизатор" not in said
        await browser.close()


async def test_a_drawn_room_steps_aside_for_its_own_panorama(server, db):
    """Есть своя панорама — нарисованная комната уходит целиком.

    Фотография на каждую сторону стоит больше любой геометрии: поверх
    неё рисовать нечего, кроме зомби и ящика. А нет панорамы — комната
    остаётся нарисованной, и отдельного списка готовых комнат для
    этого никто не ведёт: картинка просто не загрузится.
    """
    from bot.blackout_service import state_for
    from tests.test_blackout import NOW, enter

    people, run = await enter(db, 1)
    body = await state_for(db, people[0], NOW)
    assert body["view"]["eyes"], "адреса своих кадров собирает сервер"
    card = build_card(people[0], TOKEN, viewer_id=people[0].user_id)

    # Панорамы ещё нет: картинка не доходит, комната рисуется
    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, blackout=body)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "blackout")
        await page.wait_for_selector("#blackout-body .stage-canvas")
        await page.wait_for_selector("#blackout-body .stage-wall")
        assert await page.locator(".stage-shell").count() == 1
        await browser.close()

    # Панорама есть — стен не остаётся
    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, blackout=body, images=True
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "blackout")
        await page.wait_for_selector("#blackout-body .stage-canvas")
        await page.wait_for_selector("#blackout-body .stage.photo")
        assert await page.locator(".stage-shell").count() == 0
        assert await page.locator(".stage-wall").count() == 0
        # Зомби и ящик при этом остаются: они на фотографии и рисуются
        assert await page.locator(".stage-eye").count() == 1
        await browser.close()


async def test_the_room_takes_the_png_when_there_is_no_jpg(server, db):
    """Кадры сохраняют то `.jpg`, то `.png` — годится любой.

    Отрисовка идёт пачками, и в одной папке лежит одно, в соседней
    другое. Экран пробует по очереди: не нашёлся первый — берётся за
    следующий, и только когда кончились все, рисует комнату сам.
    """
    from bot.blackout_service import state_for
    from tests.test_blackout import NOW, enter

    people, run = await enter(db, 1)
    body = await state_for(db, people[0], NOW)
    kinds = [one.rsplit(".", 1)[1] for one in body["view"]["eyes"]]
    assert kinds == ["jpg", "png"], kinds
    card = build_card(people[0], TOKEN, viewer_id=people[0].user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, blackout=body, images=True
        )
        # Правила ставятся после общего: в Playwright выигрывает позднее
        await page.route("**/*.jpg", lambda route: route.fulfill(status=404))
        await page.route("**/*.png", lambda route: route.fulfill(
            status=200, content_type="image/png", body=PIXEL
        ))
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "blackout")
        await page.wait_for_selector("#blackout-body .stage.photo")

        # Нарисованная комната ушла, а на сцене висит именно `.png`
        assert await page.locator(".stage-shell").count() == 0
        href = await page.locator(".stage-eye").first.get_attribute("href")
        assert href.endswith(".png"), href
        await browser.close()


async def test_a_mirrored_room_hangs_its_frame_the_other_way_round(server, db):
    """Кадры зеркальных комнат экран отражает, а прочих — нет.

    У трёх комнат станции лево с правом нарисованы наоборот.
    Перестановкой стен это не чинится — стены-то на своих местах, — и
    чинит это сам экран, отражая картинку по горизонтали.
    """
    from bot.blackout_service import state_for
    from tests.test_blackout import NOW, enter

    people, run = await enter(db, 1)
    body = await state_for(db, people[0], NOW)
    card = build_card(people[0], TOKEN, viewer_id=people[0].user_id)

    async def shown(flip: bool) -> str | None:
        body["view"]["eyes_flip"] = flip
        async with async_playwright() as pw:
            browser, page = await open_page(
                pw, server, card, blackout=body, images=True
            )
            await page.wait_for_selector("#hero:not(.hidden)")
            await open_screen(page, "blackout")
            await page.wait_for_selector("#blackout-body .stage.photo")
            said = await page.locator(".stage-eye").first.get_attribute(
                "transform"
            )
            await browser.close()
            return said

    assert await shown(False) is None, "обычную комнату не отражают"
    assert await shown(True) == "translate(640,0) scale(-1,1)"


async def test_the_screen_does_not_redraw_itself_when_nothing_changed(
    server, db
):
    """Тот же снимок — тот же экран, без моргания раз в пять секунд.

    Снимок приходит каждые две-шесть секунд, и почти всегда он тот же:
    отряд стоит, никто не ходит. Перерисовка по нему создавала заново
    и картинки, а трёхмегабайтная панорама на это отвечает морганием.
    Проверяем по самому узлу сцены: пережил опрос — значит картинку
    никто не выбрасывал.
    """
    from bot.blackout_service import state_for
    from tests.test_blackout import NOW, enter

    people, run = await enter(db, 1)
    body = await state_for(db, people[0], NOW)
    card = build_card(people[0], TOKEN, viewer_id=people[0].user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, blackout=body)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "blackout")
        await page.wait_for_selector("#blackout-body .stage-canvas")

        # Метим узел сцены и просим перерисовать тем же снимком
        await page.evaluate(
            "() => { document.querySelector('.stage').dataset.mark = 'one'; }"
        )
        await page.evaluate("() => renderBlackout(blackoutData)")
        assert await page.locator(".stage[data-mark=one]").count() == 1, (
            "сцену пересобрали на том же снимке"
        )

        # А когда боец повернулся — сцена новая, иначе он смотрел бы
        # в старую стену
        await page.evaluate(
            """() => {
                const next = JSON.parse(JSON.stringify(blackoutData));
                next.view.facing = "south";
                next.view.facing_title = "юг";
                renderBlackout(next);
            }"""
        )
        assert await page.locator(".stage[data-mark=one]").count() == 0
        await browser.close()


async def test_the_vote_chip_folds_into_a_circle_and_still_opens(server, db):
    """Плашка выборов: пять секунд целиком, дальше кружок — и он работает.

    Голосование не ждёт, пока на него посмотрят, поэтому плашка висит
    поверх любого экрана. Но держать подпись с отсчётом поверх игры всё
    время незачем: сказала своё — свернулась в угол кружком.
    """
    voter, _, ballot, _ = await election_states(db)
    card = build_card(voter, TOKEN, viewer_id=voter.user_id)
    card["ballot"] = ballot

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card)
        await page.wait_for_selector("#hero:not(.hidden)")
        await page.wait_for_selector("#ballot-veil:not(.hidden)")
        await page.locator("#ballot-buttons .btn").last.click()

        chip = page.locator("#vote-chip")
        assert "Идут выборы" in await chip.inner_text()
        # Угол именно левый нижний
        box = await chip.bounding_box()
        wide = await page.evaluate("() => window.innerWidth")
        assert box["x"] < wide / 2, box
        # Не голосовал — серая
        shade = await chip.evaluate(
            "(one) => getComputedStyle(one).backgroundColor"
        )
        assert shade == "rgb(91, 99, 109)", shade

        # Через пять секунд — кружок с одним значком
        await page.wait_for_selector("#vote-chip.mini", timeout=9000)
        assert (await chip.inner_text()).strip() == "🗳"
        round_box = await chip.bounding_box()
        assert abs(round_box["width"] - round_box["height"]) < 2, round_box

        # И кружок открывает лист обратно
        await chip.click()
        assert await page.locator("#ballot-veil").is_visible()
        await browser.close()


async def test_the_chip_turns_green_once_the_vote_is_cast(server, db):
    """Проголосовал — плашка зелёная, и в ней отметка, а не отсчёт."""
    voter, _, _, done = await election_states(db)
    card = build_card(voter, TOKEN, viewer_id=voter.user_id)
    card["ballot"] = done

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card)
        await page.wait_for_selector("#hero:not(.hidden)")
        await page.wait_for_selector("#ballot-veil:not(.hidden)")
        await page.locator("#ballot-buttons .btn").click()

        chip = page.locator("#vote-chip")
        assert "Голос отдан" in await chip.inner_text()
        shade = await chip.evaluate(
            "(one) => getComputedStyle(one).backgroundColor"
        )
        assert shade == "rgb(46, 160, 67)", shade
        # Нажатие на неё говорит, что голос уже отдан, а не даёт второй бланк
        await chip.click()
        assert "Твой голос отдан" in await page.locator(
            "#ballot-note"
        ).inner_text()
        assert await page.locator("#ballot-list .ballot-row").count() == 1
        await browser.close()


async def test_the_administration_counts_the_votes_while_they_are_cast(
    server, db
):
    """Текущий расклад виден в администрации, пока голосование идёт."""
    from bot.election_service import state, vote
    from bot.webapp.elections import build_elections
    from tests.test_elections import SUNDAY, citizen

    voter, _, _, _ = await election_states(db)
    # Ещё два голоса за Марлу: расклад должен это показать
    for number in (4, 5):
        one = await citizen(db, number, f"Житель-{number}", where="bar")
        await vote(db, one, 1, now=SUNDAY)
    body = build_elections(voter, await state(db, voter, SUNDAY), SUNDAY)
    assert body["tally_shown"] and not body["counting"]
    assert [one["votes"] for one in body["candidates"] if one["user_id"] == 1]

    async with async_playwright() as pw:
        browser, page = await open_admin(pw, server, voter, body)

        said = await page.locator("#elections-body").inner_text()
        assert "Голосование идёт, счёт меняется" in said
        votes = await page.locator(".candidate-votes").all_inner_texts()
        assert votes == ["3 голоса", "0 голосов", "0 голосов"], votes
        # Первым стоит тот, за кого отдали больше
        first = await page.locator(".candidate-name").first.inner_text()
        assert "Марла" in first, first
        await browser.close()


async def test_the_zombie_opens_his_card_from_the_fight(server, db):
    """Нажал на зомби — видно, кто он, чем бьёт и что на нём надето."""
    from bot.blackout_service import state_for
    from tests.test_blackout import NOW, enter, walk

    people, run = await enter(db, 1)
    at = await walk(db, people, run, "O02", NOW)
    body = await state_for(db, people[0], at)
    assert body["fight"]["cards"]["fighter"]["gear"]
    card = build_card(people[0], TOKEN, viewer_id=people[0].user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, blackout=body, images=True
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "blackout")
        await page.wait_for_selector("#blackout-body .raid-board")

        await page.locator(".raid-foes .boss-card").click()
        await page.wait_for_selector("#sheet:not(.hidden)")
        said = await page.locator("#sheet").inner_text()
        assert "Зомби-боец" in said and "Воин" in said
        for row in ("Сила", "Здоровье", "Урон", "Крит"):
            assert row in said, row
        # Экипировка — та, в которой он дерётся: девять занятых слотов
        assert await page.locator("#sheet .foe-slot").count() == 9
        assert await page.locator("#sheet .foe-face").count() == 1
        assert "Разводной ключ" in said, said

        # Нажал на вещь — видно, что она даёт
        await page.locator("#sheet .foe-slot", has_text="Разводной ключ"
                           ).click()
        await page.wait_for_selector("#sheet-title")
        gear = await page.locator("#sheet").inner_text()
        assert "Разводной ключ" in gear and "Урон" in gear
        # И обратно к бойцу
        await page.locator("#sheet .btn", has_text="К бойцу").click()
        assert "Зомби-боец" in await page.locator("#sheet-title").inner_text()
        await browser.close()


async def test_the_station_fight_reads_like_every_other_one(server, db):
    """Ход боя на станции — теми же словами судьи, что на ринге."""
    from bot.blackout_service import act, state_for
    from tests.test_blackout import NOW, enter, walk

    people, run = await enter(db, 1)
    at = await walk(db, people, run, "O02", NOW)
    await act(db, people[0], "fight",
              {"attacks": ["head"], "block": ["chest"]}, "h1", at)
    body = await state_for(db, people[0], at)
    card = build_card(people[0], TOKEN, viewer_id=people[0].user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, blackout=body)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "blackout")
        await page.wait_for_selector("#blackout-body .fight-log")

        said = await page.locator("#blackout-body .fight-log").inner_text()
        assert "Ход боя" in said
        assert "→" not in said, "строки «такой-то → такому-то» больше нет"
        assert await page.locator(
            "#blackout-body .fight-log .log-line"
        ).count() >= 2
        await browser.close()


# ---------- казино ----------


def casino_draw(prize: dict | None = None, open_now: bool = True) -> dict:
    """Барабан «Карусели удачи», как его отдаёт сервер."""
    from bot.game.art import CASINO_COVERS
    from bot.game.carousel import ROLL_PRICE, SPIN_SECONDS, belt

    return {
        "title": "Карусель удачи",
        "about": "Оружие, щиты, жетоны и машины.",
        "cover": CASINO_COVERS + "/super-draw.webp",
        "price": ROLL_PRICE,
        "spin": SPIN_SECONDS,
        "belt": [
            {
                "kind": one.kind, "code": one.code, "title": one.title,
                "price": one.price, "image": one.image, "chance": 1.0,
            }
            for one in belt()
        ],
        "now": now_ts(),
        "open": open_now,
        "shut": "" if open_now else "Казино закрыто. Откроется в 08:00.",
        "wallet": {"chips": 300, "reserved": 0},
        "prize": prize,
    }


def casino_lobby(
    chips: int = 300, credits: int = 500, open_now: bool = True
) -> dict:
    """Лобби казино, как его отдаёт сервер."""
    from bot.webapp.casino import ROULETTE_FIELDS
    from bot.game.art import CASINO_COVERS
    from bot.game.casino import GAME_LIST, REDS, WHEEL, cover_url

    return {
        "credits": credits,
        "wallet": {"chips": chips, "reserved": 0},
        "fields": ROULETTE_FIELDS,
        "wheel": list(WHEEL),
        "reds": sorted(REDS),
        "now": now_ts(),
        "draw": casino_draw(),
        "lobby": {
            "wallet": {"chips": chips, "reserved": 0},
            "seat": None,
            "open": open_now,
            "edge": now_ts() + 3600,
            "shut": "" if open_now else
                    "Казино закрыто. Откроется в 08:00 по Москве.",
            "draw": {
                "code": "carousel", "title": "Карусель удачи",
                "about": "Оружие, щиты, жетоны и машины.",
                "cover": casino_draw()["cover"], "price": 250,
            },
            "games": [
                {
                    "code": one.code, "title": one.title, "about": one.about,
                    "emoji": one.emoji, "least": one.least, "most": one.most,
                    "step": one.step, "cover": cover_url(one.code),
                    "tables": [{
                        "id": number + 1, "taken": 0, "seats": one.seats,
                        "phase": "wait", "phase_title": "Ждём игроков",
                        "until": 0, "round": 0, "mine": False,
                    }],
                }
                for number, one in enumerate(GAME_LIST)
            ],
        },
    }


def casino_table(game: str = "dice", phase: str = "accept", **extra) -> dict:
    """Снимок стола, как его отдаёт сервер."""
    from bot.webapp.casino import ROULETTE_FIELDS
    from bot.game.casino import REDS, WHEEL, cover_url, game as rules_of

    rules = rules_of(game)
    seats = [{
        "seat": "1", "user": 42, "name": "Растафарайчик", "avatar": "🥊",
        "me": True, "bet": 0, "pick": "", "bets": [], "ready": False,
        "gone": False, "cards": [], "count": 0, "open": False, "total": 0,
        "soft": False, "stood": False, "said": "", "paid": 0, "turn": False,
    }]
    seats += [
        {"seat": str(number), "user": 0, "empty": True}
        for number in range(2, rules.seats + 1)
    ]
    table = {
        "id": 1, "game": game, "title": rules.title, "about": rules.about,
        "emoji": rules.emoji, "cover": cover_url(game), "seats": seats,
        "phase": phase, "phase_title": "Приём ставок", "round": 1,
        "until": now_ts() + 90, "since": now_ts() - 30, "now": now_ts(),
        "turn": "", "result": None, "last": None, "events": [],
        "least": rules.least, "most": rules.most, "step": rules.step,
        "accept": rules.accept, "wallet": {"chips": 300, "reserved": 0},
        "open": True, "edge": now_ts() + 3600, "shut": "",
        "mine": True,
    }
    table.update(extra)
    return {
        "credits": 500,
        "wallet": {"chips": 300, "reserved": 0},
        "fields": ROULETTE_FIELDS,
        "wheel": list(WHEEL),
        "reds": sorted(REDS),
        "now": now_ts(),
        "table": table,
        "seated": True,
    }


async def test_the_casino_lobby_shows_four_tables_and_the_cashier(server, db):
    """На входе видно кассу и четыре стола с лимитами."""
    card = build_card(make_player("casino"), TOKEN, viewer_id=42)
    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, casino=casino_lobby())
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "casino")
        await page.wait_for_selector("#casino-body .casino-game")

        names = await page.locator(".casino-game h3").all_inner_texts()
        assert len(names) == 4
        assert any("рулетка" in one for one in names)
        assert any("Кости" in one for one in names)
        # Касса на месте, и курс назван словами
        assert await page.locator(".casino-cashier").count() == 1
        said = await page.locator(".casino-cashier").inner_text()
        assert "один к одному" in said
        # Фишки видно в шапке
        assert "300" in await page.locator("#casino-purse").inner_text()
        await browser.close()


async def test_the_cashier_asks_the_server_to_change_money(server, db):
    """Кнопка кассы шлёт обмен, а не меняет деньги на экране."""
    card = build_card(make_player("casino"), TOKEN, viewer_id=42)
    asked = []
    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, casino=casino_lobby())

        async def catch(route):
            if route.request.method == "POST":
                asked.append(json.loads(route.request.post_data or "{}"))
            await route.fulfill(
                status=200, content_type="application/json",
                body=json.dumps(casino_lobby(chips=400, credits=400)),
            )

        await page.route("**/api/casino*", catch)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "casino")
        await page.wait_for_selector(".casino-cashier")
        await page.locator(".casino-cashier input").fill("100")
        await page.get_by_text("Купить фишки").click()
        # Ждём не переменную страницы, а то, что видит человек: ответ
        # сервера перерисовал кассу
        await page.wait_for_selector(".casino-cashier >> text=На руках 400")
        assert "400" in await page.locator("#casino-purse").inner_text()
        assert asked and asked[0]["action"] == "exchange"
        assert asked[0]["kind"] == "buy" and asked[0]["amount"] == 100
        # Ключ команды идёт с каждым нажатием: повтор не станет вторым обменом
        assert asked[0]["command"]
        await browser.close()


async def test_the_table_keeps_four_seats_and_the_empty_one(server, db):
    """Четыре места, и пустое сохраняет размер."""
    card = build_card(make_player("casino"), TOKEN, viewer_id=42)
    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, casino=casino_table("dice")
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "casino")
        await page.wait_for_selector(".casino-felt")

        assert await page.locator(".casino-seat").count() == 4
        assert await page.locator(".casino-seat.empty").count() == 3
        assert await page.locator(".casino-seat.me").count() == 1
        # Своё место подписано «Вы», а не ником
        assert "Вы" in await page.locator(".casino-seat.me").inner_text()
        # Пустое место не схлопывается
        empty = await page.locator(".casino-seat.empty").first.bounding_box()
        mine = await page.locator(".casino-seat.me").bounding_box()
        assert empty["height"] >= mine["height"] * 0.7
        await browser.close()


async def test_the_quick_stakes_reach_the_ceiling_of_the_table(server, db):
    """Верхняя быстрая ставка — сам потолок стола, а не десять минимумов.

    Лесенка шла «минимум ×1, ×2, ×5, ×10», и на блэкджеке с минимумом в
    двадцать выше двухсот было не подняться — хотя стол принимает
    тысячу. Потолок должен браться одним нажатием.
    """
    from bot.game.casino import game as rules_of

    card = build_card(make_player("casino"), TOKEN, viewer_id=42)
    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, casino=casino_table("blackjack")
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "casino")
        await page.wait_for_selector(".casino-stakes button")

        rules = rules_of("blackjack")
        steps = await page.locator(".casino-stakes button").all_inner_texts()
        clean = [one.replace("\u00a0", "") for one in steps]
        assert clean[0] == str(rules.least)
        assert clean[-1] == str(rules.most), f"потолок не взять: {clean}"
        await browser.close()


async def test_the_table_with_one_stake_has_no_field_of_its_own(server, db):
    """На столе с общим взносом своей ставки нет: там не ставка, а взнос."""
    card = build_card(make_player("casino"), TOKEN, viewer_id=42)
    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, casino=casino_table("highcard")
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "casino")
        await page.wait_for_selector(".casino-felt")

        assert await page.locator(".casino-own").count() == 0
        await browser.close()


async def test_a_stake_of_your_own_goes_up_to_the_ceiling(server, db):
    """Своя ставка: набрал число — поставил, и уходит оно на сервер.

    Между двадцатью и тысячей промежуточных сумм больше, чем кнопок в
    ряду, и доходить до своей прибавлениями по ступеньке — работа,
    которой быть не должно.
    """
    card = build_card(make_player("casino"), TOKEN, viewer_id=42)
    sent = []

    async def catch(route):
        if route.request.method == "POST":
            sent.append(json.loads(route.request.post_data or "{}"))
            await route.fulfill(
                status=200, content_type="application/json",
                body=json.dumps(casino_table("blackjack")),
            )
            return
        await route.fulfill(
            status=200, content_type="application/json",
            body=json.dumps(casino_table("blackjack")),
        )

    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, casino=casino_table("blackjack")
        )
        await page.route("**/api/casino*", catch)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "casino")
        await page.wait_for_selector(".casino-own")

        await page.locator(".casino-own .field-input").fill("640")
        await page.locator(".casino-own-go").click()
        await page.wait_for_function(
            "() => document.querySelector('.casino-stake-box')"
            " && !document.querySelector('.casino-own .field-input').value"
        )
        # Набранное принято: оно же уходит на сервер при ставке
        said = await page.locator("#casino-body").inner_text()
        assert "640" in said, said
        await browser.close()


async def test_an_impossible_stake_is_refused_in_the_same_words(server, db):
    """Отказ до нажатия — теми же словами, что и отказ службы.

    Иначе выходит, что правил два: одно на странице, другое на сервере.
    """
    card = build_card(make_player("casino"), TOKEN, viewer_id=42)
    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, casino=casino_table("blackjack")
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "casino")
        await page.wait_for_selector(".casino-own")

        field = page.locator(".casino-own .field-input")
        oops = page.locator(".casino-own-oops")

        # Блэкджек: от 20 до 1000, шаг 2
        for typed, words in (
            ("1200", "Наибольшая ставка — 1000."),
            ("10", "Наименьшая ставка — 20."),
            ("41", "Ставка должна быть кратна 2."),
            ("0", "Ставка должна быть больше нуля."),
        ):
            await field.fill(typed)
            await page.locator(".casino-own-go").click()
            await page.wait_for_function(
                "said => el('casino-body').innerText.includes(said)",
                arg=words,
            )
            assert await oops.inner_text() == words, typed
            # И ставка от отказа не поменялась
            assert await field.input_value() == typed
        await browser.close()


async def test_the_dice_table_offers_three_outcomes(server, db):
    """Три большие кнопки под лотком, и выплаты на них подписаны."""
    card = build_card(make_player("casino"), TOKEN, viewer_id=42)
    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, casino=casino_table("dice")
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "casino")
        await page.wait_for_selector(".casino-tray")

        picks = page.locator(".casino-pick")
        assert await picks.count() == 3
        said = await picks.all_inner_texts()
        assert any("Меньше 7" in one and "×2,3" in one for one in said)
        assert any("Ровно 7" in one and "×5,75" in one for one in said)
        # Кнопка не меньше 44 точек: по ней жмут большим пальцем
        box = await picks.first.bounding_box()
        assert box["height"] >= 44
        await browser.close()


async def test_the_dice_show_their_faces_only_after_they_stop(server, db):
    """Сумму называют после остановки костей, а не до."""
    card = build_card(make_player("casino"), TOKEN, viewer_id=42)
    rolling = casino_table("dice", phase="play", result={
        "dice": [3, 4], "sum": 7, "outcome": "seven", "title": "Ровно 7",
    })
    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, casino=rolling)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "casino")
        await page.wait_for_selector(".casino-tray")
        assert await page.locator(".casino-shout").inner_text() == "…"

        settled = casino_table("dice", phase="done", result=rolling["table"]["result"])
        await page.evaluate("(data) => renderCasino(data)", settled)
        shout = await page.locator(".casino-shout").inner_text()
        assert "3 + 4 = 7" in shout and "Ровно 7" in shout
        await browser.close()


async def test_the_wheel_is_drawn_by_the_order_the_server_sent(server, db):
    """Колесо рисуется по кольцу с сервера, а не «число × шаг»."""
    card = build_card(make_player("casino"), TOKEN, viewer_id=42)
    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, casino=casino_table("roulette")
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "casino")
        await page.wait_for_selector(".casino-wheel")

        # Два слоя: диск и шарик
        assert await page.locator(".casino-wheel canvas").count() == 2
        # Поля стола — с сервера, вместе с выплатами
        fields = await page.locator(".casino-field").all_inner_texts()
        assert any("Красное" in one for one in fields)
        assert any("13–24" in one for one in fields)
        # Сетка чисел прячется за кнопкой: на телефоне 37 клеток не нужны
        assert await page.locator(".casino-numbers").count() == 0
        await page.get_by_text("На число").click()
        await page.wait_for_selector(".casino-numbers")
        assert await page.locator(".casino-numbers button").count() == 37
        await browser.close()


async def test_the_blackjack_hides_the_hole_card(server, db):
    """Вторая карта крупье не видна, пока партия не посчитана."""
    card = build_card(make_player("casino"), TOKEN, viewer_id=42)
    body = casino_table("blackjack", phase="turns", result={"upcard": "K♠"})
    mine = body["table"]["seats"][0]
    mine.update(cards=["9♥", "7♦"], count=2, total=16, turn=True, bet=20)
    body["table"]["turn"] = "1"
    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, casino=body)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "casino")
        await page.wait_for_selector(".casino-hand")

        faces = await page.locator(".casino-card:not(.back)").all_inner_texts()
        assert "K♠" in faces and "9♥" in faces
        assert await page.locator(".casino-card.back").count() == 1
        # Ход за мной — кнопки живые
        assert await page.get_by_text("Ещё карту").is_enabled()
        await browser.close()


async def test_the_casino_fits_a_narrow_phone(server, db):
    """На 360 точках стол не уезжает вбок."""
    card = build_card(make_player("casino"), TOKEN, viewer_id=42)
    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, casino=casino_table("roulette")
        )
        await page.set_viewport_size({"width": 360, "height": 780})
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "casino")
        await page.wait_for_selector(".casino-felt")
        wide = await page.evaluate(
            "() => document.documentElement.scrollWidth"
            " - document.documentElement.clientWidth"
        )
        assert wide <= 1, f"горизонтальная прокрутка: {wide}"
        await browser.close()


async def test_the_lobby_shows_a_cover_for_every_table(server, db):
    """У каждого стола своя обложка, и адрес её приходит с сервера."""
    card = build_card(make_player("casino"), TOKEN, viewer_id=42)
    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, casino=casino_lobby(), images=True
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "casino")
        await page.wait_for_selector(".casino-game")
        # У каждого из четырёх столов своя, и пятая — у карусели: она
        # стоит отдельной плашкой выше столов
        covers = page.locator(".casino-game .casino-cover")
        assert await covers.count() == 4
        where = await covers.first.get_attribute("src")
        assert where.endswith("/casino/covers/seven.webp"), where
        draw = await page.locator(
            ".casino-draw-card .casino-cover"
        ).get_attribute("src")
        assert draw.endswith("/casino/covers/super-draw.webp"), draw
        await browser.close()


async def test_the_keyboard_survives_the_polling(server, db):
    """Пока набирают сумму, экран не перерисовывается.

    Опрос идёт раз в секунду, и каждая перерисовка выбрасывала поле
    из-под пальца вместе с клавиатурой: набрать сумму было нельзя.
    """
    card = build_card(make_player("casino"), TOKEN, viewer_id=42)
    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, casino=casino_lobby())
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "casino")
        await page.wait_for_selector("#casino-sum")

        await page.locator("#casino-sum").click()
        await page.keyboard.type("150")
        # Пришёл очередной снимок — поле и набранное остались на месте
        await page.evaluate(
            "(data) => renderCasino(data)", casino_lobby(chips=301)
        )
        assert await page.evaluate(
            "() => document.activeElement && document.activeElement.id"
        ) == "casino-sum"
        assert await page.locator("#casino-sum").input_value() == "150"
        # А кошелёк в шапке всё-таки обновился
        assert "301" in await page.locator("#casino-purse").inner_text()
        await browser.close()


async def test_the_waiting_is_a_bar_and_not_a_jumping_number(server, db):
    """Ожидание круга — полоса, а не секунды."""
    card = build_card(make_player("casino"), TOKEN, viewer_id=42)
    body = casino_table("dice")
    table = body["table"]
    table["since"] = table["now"] - 30
    table["until"] = table["now"] + 90
    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, casino=body)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "casino")
        await page.wait_for_selector("#casino-bar")
        await page.wait_for_timeout(400)

        said = await page.locator("#casino-clock").inner_text()
        assert "с" not in said.replace("Приём ставок", ""), said
        # Четверть круга прошла — полоса на четверть
        part = await page.evaluate(
            "() => parseFloat(document.querySelector('#casino-bar span')"
            ".style.width)"
        )
        assert 20 <= part <= 30, part
        await browser.close()


async def test_the_ball_sits_in_the_pocket_that_won(server, db):
    """Шарик останавливается под меткой — там, где выпавшее число.

    Он считался по месту числа на неподвижном колесе, а колесо к тому
    времени уже повернулось: подпись говорила «35», шарик стоял у
    семёрки.
    """
    card = build_card(make_player("casino"), TOKEN, viewer_id=42)
    body = casino_table("roulette", phase="accept")
    body["table"]["last"] = {
        "round": 1,
        "result": {"number": 35, "colour": "black", "title": "35 · чёрное"},
        "seats": {},
    }
    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, casino=body)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "casino")
        await page.wait_for_selector("#casino-ball")
        await page.wait_for_timeout(300)

        # Ищем сам шарик: метку сверху отсекаем по высоте
        spot = await page.evaluate(
            """() => {
              const ball = document.getElementById('casino-ball');
              const paint = ball.getContext('2d');
              const dots = paint.getImageData(0, 0, ball.width, ball.height).data;
              let sumX = 0, sumY = 0, seen = 0;
              for (let y = 50; y < ball.height; y += 1) {
                for (let x = 0; x < ball.width; x += 1) {
                  const at = (y * ball.width + x) * 4;
                  if (dots[at + 3] > 200 && dots[at] > 220
                      && dots[at + 1] > 220 && dots[at + 2] > 200) {
                    sumX += x; sumY += y; seen += 1;
                  }
                }
              }
              return seen ? {x: sumX / seen, y: sumY / seen, seen} : null;
            }"""
        )
        assert spot and spot["seen"] > 20, spot
        middle = 232
        assert abs(spot["x"] - middle) < 20, spot
        # Верхняя треть колеса: карман стоит под меткой
        assert spot["y"] < middle * 0.6, spot
        # А диск повёрнут так, что под меткой оказалось именно 35
        turned = await page.evaluate(
            "() => document.getElementById('casino-disc').style.transform"
        )
        from bot.game.casino import WHEEL

        want = -(WHEEL.index(35) * 360 / 37)
        spun = float(re.search(r"-?\d+(\.\d+)?", turned).group(0))
        assert abs(spun - want) < 1, (turned, want)
        await browser.close()


async def test_the_covers_do_not_blink_on_every_poll(server, db):
    """Опрос раз в секунду не должен пересоздавать картинки.

    Перерисовка делала новые `<img>`, и каждая секунда начиналась с
    пустого места: обложки моргали.
    """
    card = build_card(make_player("casino"), TOKEN, viewer_id=42)
    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, casino=casino_lobby(), images=True
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "casino")
        await page.wait_for_selector(".casino-cover")

        # Метим картинку и шлём тот же снимок ещё раз
        await page.evaluate(
            "() => { document.querySelector('.casino-cover').dataset.mark = 'я'; }"
        )
        await page.evaluate("(data) => renderCasino(data)", casino_lobby())
        await page.evaluate("(data) => renderCasino(data)", casino_lobby())
        mark = await page.evaluate(
            "() => document.querySelector('.casino-cover').dataset.mark || ''"
        )
        assert mark == "я", "картинку пересоздали — она мигнёт"

        # А изменившийся снимок экран всё-таки перерисовывает
        await page.evaluate(
            "(data) => renderCasino(data)", casino_lobby(chips=7)
        )
        assert "7" in await page.locator("#casino-purse").inner_text()
        await browser.close()


async def test_the_lobby_row_is_seats_and_a_button(server, db):
    """В строке стола только занятость и кнопка: номер столу ни к чему."""
    card = build_card(make_player("casino"), TOKEN, viewer_id=42)
    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, casino=casino_lobby())
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "casino")
        await page.wait_for_selector(".casino-table-row")

        said = await page.locator(".casino-table-row").first.inner_text()
        assert "0/4" in said
        assert "Сесть" in said
        assert "Стол" not in said and "№" not in said, said
        # И серой плиты под столом нет
        paint = await page.evaluate(
            "() => getComputedStyle(document.querySelector('.casino-table-row'))"
            ".backgroundColor"
        )
        assert paint in ("rgba(0, 0, 0, 0)", "transparent"), paint
        await browser.close()


async def test_the_raid_button_stays_out_of_the_game(server, db):
    """В лобби кнопка рейда есть, за столом — нет."""
    card = build_card(make_player("casino"), TOKEN, viewer_id=42)
    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, casino=casino_lobby())
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "casino")
        await page.wait_for_selector(".casino-game")
        assert await page.locator("#casino .raid-entry").count() == 1

        await page.evaluate(
            "(data) => renderCasino(data)", casino_table("dice")
        )
        await page.wait_for_selector(".casino-felt")
        assert await page.locator(".raid-entry").count() == 0
        await browser.close()


async def test_the_settled_hand_explains_who_won_and_why(server, db):
    """После розыгрыша видно обе руки и сказано, почему вышло так."""
    card = build_card(make_player("casino"), TOKEN, viewer_id=42)
    body = casino_table("blackjack", phase="done")
    mine = body["table"]["seats"][0]
    mine.update(
        cards=["9♥", "7♦", "4♣"], count=3, total=20, bet=20, paid=40,
        said="Победа",
        why="У вас 9♥ 7♦ 4♣ — 20; у крупье K♠ 8♦ — 18. "
            "Ваша рука ближе к 21 — начислено 40.",
    )
    body["table"]["result"] = {
        "dealer": ["K♠", "8♦"], "total": 18, "blackjack": False,
        "bust": False, "upcard": "K♠",
    }
    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, casino=body)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "casino")
        await page.wait_for_selector(".casino-why")

        # Рука крупье открыта целиком, и сумма названа
        dealer = await page.locator(".casino-hand").first.inner_text()
        assert "Крупье · 18" in dealer and "K♠" in dealer and "8♦" in dealer
        # Итог: короткий, числами и словами
        assert "Победа" in await page.locator(".casino-outcome").inner_text()
        assert "+20" in await page.locator(".casino-outcome").inner_text()
        sums = await page.locator(".casino-sums").inner_text()
        assert "Ставка 20" in sums and "начислено 40" in sums
        why = await page.locator(".casino-why").inner_text()
        assert "у крупье" in why and "ближе к 21" in why
        await browser.close()


async def test_the_table_asks_before_it_takes_the_bet(server, db):
    """Касание поля выбирает его, а ставит — «Сделать ставку».

    Деньги не должны уходить от касания стола: выбрал — увидел, что
    выбрал и на сколько, и только потом поставил.
    """
    card = build_card(make_player("casino"), TOKEN, viewer_id=42)
    asked = []
    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, casino=casino_table("roulette")
        )

        async def catch(route):
            if route.request.method == "POST":
                asked.append(json.loads(route.request.post_data or "{}"))
            await route.fulfill(
                status=200, content_type="application/json",
                body=json.dumps(casino_table("roulette")),
            )

        await page.route("**/api/casino*", catch)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "casino")
        await page.wait_for_selector(".casino-field")

        # Подписи над рядами говорят, что выбирают. Читаем текст, а не
        # то, что нарисовано: прописные тут от стиля, а не от слов
        hints = await page.locator(".casino-hint").all_text_contents()
        assert hints[0] == "Выбирай размер ставки"
        assert hints[1] == "Выбирай, на что ставишь"

        # Выбрали номинал и поле — на сервер ничего не ушло
        await page.get_by_text("25", exact=True).click()
        await page.get_by_text("Красное", exact=True).click()
        assert asked == [], asked
        place = page.locator(".casino-actions .btn").first
        assert await place.inner_text() == "Сделать ставку"
        # А что именно уйдёт — сказано строкой над кнопками
        chosen = await page.locator(".casino-chosen").inner_text()
        assert "25" in chosen and "Красное" in chosen, chosen

        # И только нажатие на неё ставит
        await place.click()
        await page.wait_for_function("() => true")
        assert len(asked) == 1, asked
        assert asked[0]["action"] == "bet"
        assert asked[0]["spot"] == "color" and asked[0]["pick"] == "red"
        assert asked[0]["amount"] == 25
        await browser.close()


async def test_the_number_is_chosen_but_not_yet_bet(server, db):
    """«На число» открывает сетку; выбранное число ждёт подтверждения."""
    card = build_card(make_player("casino"), TOKEN, viewer_id=42)
    asked = []
    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, casino=casino_table("roulette")
        )

        async def catch(route):
            if route.request.method == "POST":
                asked.append(json.loads(route.request.post_data or "{}"))
            await route.fulfill(
                status=200, content_type="application/json",
                body=json.dumps(casino_table("roulette")),
            )

        await page.route("**/api/casino*", catch)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "casino")
        await page.wait_for_selector(".casino-field")

        await page.get_by_text("На число", exact=True).click()
        await page.wait_for_selector(".casino-numbers")
        await page.locator(".casino-numbers button").nth(7).click()
        # Сетка закрылась, ставка не ушла, а кнопка называет число
        assert await page.locator(".casino-numbers").count() == 0
        assert asked == [], asked
        chosen = await page.locator(".casino-chosen").inner_text()
        assert "Число 7" in chosen, chosen
        place = page.locator(".casino-actions .btn").first

        await place.click()
        await page.wait_for_function("() => true")
        assert asked and asked[0]["spot"] == "number"
        assert asked[0]["pick"] == "7"
        await browser.close()


async def test_the_table_has_only_the_four_buttons(server, db):
    """За столом рулетки четыре кнопки, и «Уйти» — одна из них."""
    card = build_card(make_player("casino"), TOKEN, viewer_id=42)
    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, casino=casino_table("roulette")
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "casino")
        await page.wait_for_selector(".casino-actions")

        said = await page.locator(".casino-actions .btn").all_inner_texts()
        assert len(said) == 4, said
        assert "Сделать ставку" in said[0]
        assert said[1] == "Отменить ставку"
        assert said[2] == "На число"
        assert said[3] == "Уйти"
        await browser.close()


async def test_the_mark_stands_above_the_numbers(server, db):
    """Метка стоит над ободом, а не поверх цифры.

    Она закрывала как раз то число, ради которого на неё и смотрят.
    """
    card = build_card(make_player("casino"), TOKEN, viewer_id=42)
    body = casino_table("roulette", phase="accept")
    body["table"]["last"] = {
        "round": 1,
        "result": {"number": 35, "colour": "black", "title": "35 · чёрное"},
        "seats": {},
    }
    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, casino=body)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "casino")
        await page.wait_for_selector("#casino-disc")
        await page.wait_for_timeout(300)

        # Обод начинается ниже метки: верхние 34 точки диска пусты
        clean = await page.evaluate(
            """() => {
              const disc = document.getElementById('casino-disc');
              const dots = disc.getContext('2d')
                .getImageData(0, 0, disc.width, 32).data;
              for (let at = 3; at < dots.length; at += 4) {
                if (dots[at] > 10) return false;
              }
              return true;
            }"""
        )
        assert clean, "колесо залезло под метку"
        await browser.close()


async def test_the_wheel_runs_fast_then_slows_to_a_stop(server, db):
    """Две секунды ровного вращения, три — торможение до остановки."""
    card = build_card(make_player("casino"), TOKEN, viewer_id=42)
    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, casino=casino_table("roulette")
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "casino")
        await page.wait_for_selector("#casino-disc")

        left = await page.evaluate(
            "() => [0, 500, 1000, 2000, 3500, 5000, 6000]"
            ".map((age) => casinoLeft(age))"
        )
        # Разгон ровный: за полсекунды столько же, сколько за следующие
        assert round(left[0] - left[1]) == round(left[1] - left[2]) == 540
        # К концу разгона остаётся один оборот с небольшим
        assert round(left[3]) == 1080
        # Дальше кубическое торможение: на середине пути остаётся
        # ровно восьмая часть оборота — это и есть «замедляется»
        assert round(left[4]) == round(left[3] / 8)
        # И полная остановка ровно на пяти секундах
        assert left[5] == 0 and left[6] == 0
        await browser.close()


async def test_the_casino_keeps_its_view_on_both_screens(server, db):
    """Вид изнутри висит и в зале, и в рейде: дом-то один.

    Прежде на экране казино стояла обложка стола, и, перейдя кнопкой
    из зала в рейд, боец выходил будто из другого здания.
    """
    async with async_playwright() as pw:
        browser, page = await open_map(
            pw, server, city_map("casino"),
            card=build_card(make_player("casino"), TOKEN, viewer_id=42),
            images=True,
        )
        await page.locator(".zone-house").filter(has_text="Казино").click()
        await page.wait_for_selector("#casino:not(.hidden)")
        await page.wait_for_selector("#casino-interior:not(.hidden)")
        hall = await page.locator("#casino-pic").get_attribute("src")
        assert hall, "вид изнутри не доехал"

        await page.locator(".raid-entry").click()
        await page.wait_for_selector("#club-raid:not(.hidden)")
        await page.wait_for_selector("#club-interior:not(.hidden)")
        assert await page.locator("#club-pic").get_attribute("src") == hall
        await browser.close()


async def test_a_late_answer_does_not_steal_the_raid_button(server, db):
    """Ответ казино, долетевший после ухода, чужую шапку не трогает.

    Он снимал кнопку «Рейд» отовсюду разом, и вернуться в зал было
    нечем — после нескольких переключений кнопка просто исчезала.
    """
    async with async_playwright() as pw:
        browser, page = await open_map(
            pw, server, city_map("casino"),
            card=build_card(make_player("casino"), TOKEN, viewer_id=42),
        )
        await page.locator(".zone-house").filter(has_text="Казино").click()
        await page.wait_for_selector("#casino:not(.hidden)")
        await page.locator(".raid-entry").click()
        await page.wait_for_selector("#club-raid:not(.hidden)")

        # Снимок стола приходит, когда экран казино уже закрыт
        await page.evaluate(
            "(data) => renderCasino(data)", casino_table("dice")
        )
        assert await page.locator("#club .raid-entry").count() == 1

        # И кнопка по-прежнему возвращает в зал
        await page.locator("#club .raid-entry").click()
        await page.wait_for_selector("#casino:not(.hidden)")
        await browser.close()


async def test_the_night_casino_says_when_it_opens(server, db):
    """Ночью вместо столов записка, а касса на месте."""
    card = build_card(make_player("casino"), TOKEN, viewer_id=42)
    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, casino=casino_lobby(open_now=False)
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "casino")
        await page.wait_for_selector(".casino-shut")

        said = await page.locator(".casino-shut").inner_text()
        assert "08:00" in said, said
        assert await page.locator(".casino-game").count() == 0, "столы закрыты"
        # Фишки — деньги игрока: сдать их он вправе в любой час
        assert await page.locator(".casino-cashier").count() == 1
        await browser.close()


# ---------- «Карусель удачи» ----------


async def test_the_carousel_stands_above_the_tables(server, db):
    """Карусель сверху, своим цветом и с кнопкой «Играть»."""
    card = build_card(make_player("casino"), TOKEN, viewer_id=42)
    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, casino=casino_lobby(), images=True
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "casino")
        await page.wait_for_selector(".casino-draw-card")

        # Она стоит выше первого стола
        order = await page.evaluate(
            "() => [...document.querySelectorAll("
            "'.casino-draw-card, .casino-game')].map((one) => one.className)"
        )
        assert order[0].startswith("casino-draw-card"), order
        said = await page.locator(".casino-draw-card").inner_text()
        assert "Карусель удачи" in said and "250" in said
        assert "Играть" in said
        # И цвет у неё свой, не как у столов
        paint = await page.evaluate(
            "() => getComputedStyle("
            "document.querySelector('.casino-draw-card')).backgroundImage"
        )
        assert "gradient" in paint, paint
        await browser.close()


async def test_the_belt_runs_and_the_roll_costs_four_hundred(server, db):
    """Лента едет, в рамке только она, ролл стоит 400."""
    from bot.game.carousel import prizes

    card = build_card(make_player("casino"), TOKEN, viewer_id=42)
    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, casino=casino_lobby()
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "casino")
        await page.wait_for_selector(".casino-draw-card")
        await page.get_by_text("Играть", exact=True).click()
        await page.wait_for_selector(".casino-belt")

        # Весь барабан на ленте, и положен он дважды: по кругу и без шва
        cards = await page.locator(".casino-prize").count()
        assert cards == 2 * len(prizes()), cards
        assert await page.locator(".casino-belt-mark").count() == 1
        # Лента и правда едет
        was = await belt_at(page)
        await page.wait_for_timeout(400)
        assert await belt_at(page) < was, "лента стоит на месте"

        # В рамке только лента: подписи про цену ролла под ней нет, и
        # пустого поля под подписью тоже
        felt = await page.locator(".casino-felt").inner_text()
        assert "Ролл стоит" not in felt and "реже" not in felt, felt
        assert await page.locator(".casino-middle").count() == 0
        tall = await page.evaluate(
            "() => document.querySelector('.casino-felt').offsetHeight"
            " - document.querySelector('.casino-belt').offsetHeight"
        )
        assert tall <= 24, f"рамка выше ленты на {tall} точек"

        said = await page.locator(".casino-actions").inner_text()
        assert "Ролл за 400" in said
        await browser.close()


async def belt_at(page) -> float:
    """Где сейчас лента: смещение в точках, вперёд — в минус."""
    return await page.evaluate(
        "() => parseFloat(document.querySelector('.casino-belt-run')"
        ".style.transform.replace(/[^0-9.-]/g, '')) || 0"
    )


async def test_leaving_the_casino_screen_stands_up_from_the_table(server, db):
    """Ушёл с экрана — экран сам встал из-за стола.

    Хоть на карту, хоть в рейд, хоть в соседний дом: место за четырьмя
    стульями не держат за тем, кто на него не смотрит. Сервер за этим
    следит на своей стороне — там дверь одна, служба дороги, — но из
    казино в рейд ходят, никуда не уезжая, и сказать об этом некому,
    кроме экрана.
    """
    card = build_card(make_player("casino"), TOKEN, viewer_id=42)
    body = casino_lobby()
    body["table"] = casino_table("dice", "accept")
    body["seated"] = True
    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, casino=body)
        said: list[dict] = []

        async def watch(route):
            if route.request.method == "POST":
                said.append(route.request.post_data_json)
            await route.fulfill(
                status=200, content_type="application/json",
                body=json.dumps(body),
            )

        await page.route("**/api/casino*", watch)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "casino")
        await page.wait_for_selector(".casino-felt")

        await open_screen(page, "map")
        await page.wait_for_timeout(300)

        assert [one["action"] for one in said] == ["leave"], said
        # И второй раз не спрашиваем: вставать уже неоткуда
        await open_screen(page, "bag")
        await page.wait_for_timeout(200)
        assert len(said) == 1, said
        await browser.close()


async def test_the_drum_stops_on_the_prize_and_stays_there(server, db):
    """Барабан встаёт на выпавшем предмете и дальше не крутится.

    Это главное свойство карусели: приз назван сервером до первого
    кадра, и лента не выбирает — она доезжает до названного и встаёт
    под меткой. Не обязательно серединой: встать можно и краешком,
    лишь бы метка попала в карточку.
    """
    from bot.game.carousel import SPIN_SECONDS

    card = build_card(make_player("casino"), TOKEN, viewer_id=42)
    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, casino=casino_lobby()
        )

        # Время живое, а вращение одно: в базе `at` стоит на месте, и
        # подменять его на каждый запрос значило бы крутить барабан
        # заново каждую секунду
        spun: dict[str, int] = {}

        async def spinning(route):
            body = casino_lobby()
            now = now_ts()
            spun.setdefault("at", now)
            body["now"] = body["draw"]["now"] = now
            body["draw"]["prize"] = {
                "kind": "car", "code": "iron_muscle",
                "title": "Тяжёлый маслкар", "price": 20000, "image": "",
                "sells_for": 10000, "at": spun["at"],
                "ready": spun["at"] + SPIN_SECONDS,
            }
            await route.fulfill(
                status=200, content_type="application/json",
                body=json.dumps(body),
            )

        await page.route("**/api/casino*", spinning)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "casino")
        await page.wait_for_selector(".casino-draw-card")
        await page.get_by_text("Играть", exact=True).click()
        await page.wait_for_selector(".casino-belt")

        # Ждём остановки. Пока барабан крутится, на месте приза стоит
        # многоточие — ждать надо названия, а не непустой строки
        await page.wait_for_function(
            "() => { const one = document.querySelector('.casino-shout');"
            " return one && one.textContent === 'Тяжёлый маслкар'; }",
            timeout=20_000,
        )
        await page.wait_for_timeout(300)

        under = await page.evaluate("""() => {
          const mark =
            document.querySelector('.casino-belt-mark').getBoundingClientRect();
          const at = (mark.left + mark.right) / 2;
          return [...document.querySelectorAll('.casino-prize')]
            .filter((one) => {
              const box = one.getBoundingClientRect();
              return box.left <= at && at <= box.right;
            })
            .map((one) => one.dataset.code);
        }""")
        assert under == ["iron_muscle"], under

        # И стоит: барабан не поехал дальше сам по себе
        stood = await belt_at(page)
        await page.wait_for_timeout(700)
        assert await belt_at(page) == stood, "лента поехала после остановки"
        assert await page.locator(".casino-shout").inner_text() \
            == "Тяжёлый маслкар"

        # А теперь пересоберём ленту заново — так делает любая
        # перерисовка экрана. Узел станет новым, и если бы место
        # помнилось меркой с мига прицеливания, приз уехал бы из-под
        # метки. Он считается от живой ленты и остаётся на месте
        await page.evaluate("() => renderCasino(casinoData, true)")
        await page.wait_for_timeout(200)
        again = await page.evaluate("""() => {
          const mark =
            document.querySelector('.casino-belt-mark').getBoundingClientRect();
          const at = (mark.left + mark.right) / 2;
          return [...document.querySelectorAll('.casino-prize')]
            .filter((one) => {
              const box = one.getBoundingClientRect();
              return box.left <= at && at <= box.right;
            })
            .map((one) => one.dataset.code);
        }""")
        assert again == ["iron_muscle"], again
        await browser.close()



async def test_the_drum_crawls_past_half_a_dozen_prizes_at_the_end(server, db):
    """Хвост вращения длинный: мимо метки шагом идёт полдюжины призов.

    Короткое торможение мешает игре: лента гасит скорость за полсекунды
    и встаёт, и выигрыш появляется ниоткуда. Тут проверяется не
    картинка, а числа торможения — сколько предметов проходит мимо
    метки за последние секунды и сколько их остаётся под конец.
    """
    from bot.game.carousel import SPIN_SECONDS

    card = build_card(make_player("casino"), TOKEN, viewer_id=42)
    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, casino=casino_lobby()
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "casino")
        await page.wait_for_selector(".casino-draw-card")
        await page.get_by_text("Играть", exact=True).click()
        await page.wait_for_selector(".casino-belt")

        drum = await page.evaluate("""(spin) => {
          const belt = document.querySelector('.casino-belt-run');
          const half = belt.children.length / 2;
          const wide =
            belt.children[half].offsetLeft - belt.children[0].offsetLeft;
          const step =
            belt.children[1].offsetLeft - belt.children[0].offsetLeft;
          const far = wide * CASINO_BELT_PATH / half;
          // Сколько предметов осталось пройти, когда до остановки
          // остаётся столько-то секунд
          const left = (tail) =>
            far * (1 - casinoBeltEase(1 - tail / spin)) / step;
          return {
            rush: far * casinoBeltEase(1 / spin) / wide,
            tail25: left(2.5), tail15: left(1.5), tail1: left(1),
          };
        }""", SPIN_SECONDS)

        # За последние две с половиной секунды — горсть предметов. Это
        # и держит путь, заданный предметами, а не копиями товара: пока
        # он считался копиями, барабан из девятнадцати призов подползал
        # к метке втрое быстрее барабана из тридцати трёх, и хвост
        # таял вместе со списком призов
        assert 5 <= drum["tail25"] <= 8, drum
        # И к концу всё медленнее: последняя секунда — пара предметов
        assert drum["tail15"] < drum["tail25"], drum
        assert drum["tail1"] <= 2, drum
        # А начинается всё рывком: за первую секунду лента сматывает
        # больше двух полных копий товара — в полосу
        assert drum["rush"] > 2, drum
        await browser.close()


async def test_the_sheet_lets_the_owner_change_any_number(server):
    """Числа правятся на листе, помнят прежние и уезжают списком.

    Лист для сверки стал и местом правки: владелец меняет любое число у
    любой вещи, лист подсвечивает поменянное и показывает, что стояло в
    каталоге. На игру это не влияет — правки живут в браузере, и
    переносят их в код по выгруженному списку.

    Проверяется весь путь: поле меняется, прежнее число видно, правка
    переживает перезагрузку, счётчик её считает, выгрузка называет поле
    так, как оно зовётся в каталоге, а сброс всё убирает.
    """
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(
            executable_path=CHROMIUM, args=["--no-proxy-server"]
        )
        page = await browser.new_page(viewport={"width": 1180, "height": 1400})
        await page.route(IMAGES, lambda route: route.abort())
        await page.goto(str(server.make_url("/arsenal")), wait_until="domcontentloaded")
        await page.wait_for_selector(".card")

        # Урон секиры героя: в каталоге 18–27
        field = page.locator("#edit-set_hero_weapon-damage_min")
        await field.scroll_into_view_if_needed()
        assert await field.input_value() == "18"
        await field.fill("30")
        await page.wait_for_timeout(700)

        cell = page.locator("#edit-set_hero_weapon-damage_min").locator("..")
        assert "moved" in (await cell.get_attribute("class") or ""), "правка не видна"
        assert "было 18" in await cell.inner_text()
        assert "1 чисел поменяно" in await page.locator("#tally").inner_text()

        # Перезагрузка её не теряет: правки лежат в браузере
        await page.reload(wait_until="domcontentloaded")
        await page.wait_for_selector(".card")
        assert await page.locator("#edit-set_hero_weapon-damage_min").input_value() == "30"

        # Выгрузка называет поле по-каталожному
        out = await page.evaluate("() => window.arsenalTweaks()")
        assert "set_hero_weapon" in out and "damage_min: 18 → 30" in out, out

        # Возврат к прежнему числу правкой не считается
        await page.locator("#edit-set_hero_weapon-damage_min").fill("18")
        await page.wait_for_timeout(700)
        assert "поменяно" not in await page.locator("#tally").inner_text()
        assert "Правок пока нет" in await page.evaluate("() => window.arsenalTweaks()")
        await browser.close()


async def test_the_sheet_moves_a_thing_to_its_new_level_at_once(server):
    """Уровень меняется на месте: значок, отбор и порядок идут за полем.

    Настройка уровней тем и живёт: поменял число — и видно, с чем вещь
    встала рядом. Если бы значок в шапке показывал каталожный уровень, а
    поле новый, лист врал бы прямо на себе.
    """
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(
            executable_path=CHROMIUM, args=["--no-proxy-server"]
        )
        page = await browser.new_page(viewport={"width": 1180, "height": 1400})
        await page.route(IMAGES, lambda route: route.abort())
        await page.goto(str(server.make_url("/arsenal")), wait_until="domcontentloaded")
        await page.wait_for_selector(".card")

        # Отбор по уровню: тесак стоит на четвёртом (кортик владелец
        # перенёс на первый, и для этой проверки он больше не годится)
        await page.select_option("#level", "4")
        await page.wait_for_timeout(150)
        shown = await page.locator(".card .name").all_inner_texts()
        assert "Тесак" in shown, shown
        assert all("ур." not in one for one in shown)

        # Переносим его на пятый — и он уходит из отбора четвёртого
        field = page.locator("#edit-cleaver-level_required")
        await field.fill("5")
        await field.dispatch_event("change")
        await page.wait_for_timeout(250)
        assert "Тесак" not in await page.locator(".card .name").all_inner_texts()

        await page.select_option("#level", "5")
        await page.wait_for_timeout(150)
        card = page.locator(".card", has=page.get_by_text("Тесак", exact=True))
        assert await card.count() == 1
        assert "5 ур." in await card.inner_text()
        assert "level_required: 4 → 5" in await page.evaluate(
            "() => window.arsenalTweaks()"
        )
        await browser.close()


async def test_the_sheet_changes_whom_a_weapon_is_meant_for(server):
    """Кому вещь предназначена — тоже правка, галочками по классам.

    Это та же настройка, что и числа: класс у вещи решает, кому её
    советуют и кого ею одевают, и менять его на листе надо так же
    просто. Выгрузка называет классы кодами, как в каталоге.
    """
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(
            executable_path=CHROMIUM, args=["--no-proxy-server"]
        )
        page = await browser.new_page(viewport={"width": 1180, "height": 1400})
        await page.route(IMAGES, lambda route: route.abort())
        await page.goto(str(server.make_url("/arsenal")), wait_until="domcontentloaded")
        await page.wait_for_selector(".card")

        # Бита предложена одному танку
        tank = page.locator("#whom-bat-tank")
        await tank.scroll_into_view_if_needed()
        assert await tank.is_checked()
        assert not await page.locator("#whom-bat-warrior").is_checked()

        # Добавляем воина — и строка под карточкой говорит об этом сразу
        await page.locator("#whom-bat-warrior").check()
        await page.wait_for_timeout(250)
        card = page.locator(".card", has=page.locator("#whom-bat-tank"))
        assert "Воин" in await card.locator(".whose").inner_text()
        out = await page.evaluate("() => window.arsenalTweaks()")
        assert "for_classes: tank → warrior, tank" in out, out

        # Снятая галочка возвращает всё как было, и правка уходит
        await page.locator("#whom-bat-warrior").uncheck()
        await page.wait_for_timeout(250)
        assert "Правок пока нет" in await page.evaluate("() => window.arsenalTweaks()")
        await browser.close()


async def test_the_ladder_page_draws_the_steps_and_their_holes(server):
    """Лестница ступеней: стол на двенадцать строк, вещи по ступеням, дыры.

    Страница отвечает на вопрос, которого не видно по сверочному листу:
    сошлись ли числа со столом и не осталось ли ступени, на которой
    классу нечего купить. Поэтому проверяется ровно это — стол на месте,
    вещи стоят на своих ступенях, пустая ступень говорит, что пуста, а
    дыра по виду называется словами.

    Картинки режем маршрутом, как и всюду: страница обязана стоять и
    без бакета.
    """
    from bot.content.ladder import STEPS

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(
            executable_path=CHROMIUM, args=["--no-proxy-server"]
        )
        page = await browser.new_page(viewport={"width": 1180, "height": 1400})
        await page.route(IMAGES, lambda route: route.abort())
        await page.goto(str(server.make_url("/steps")), wait_until="domcontentloaded")
        await page.wait_for_selector(".card")

        # Стол: строка на ступень, и в строке её числа
        rows = await page.locator("#board tbody tr").all_inner_texts()
        assert len(rows) == len(STEPS), rows
        assert "3.5" in rows[0] and "80" in rows[0], rows[0]
        assert "наборная" in rows[2], rows[2]

        # Ступени идут по порядку, и у каждой свои числа в шапке
        heads = await page.locator(".step > header h2").all_inner_texts()
        # Заголовки набраны прописными в вёрстке: сверяем в нижнем
        # регистре — проверяется порядок, а не начертание
        assert heads[0].lower().startswith("ступень 1 ·"), heads[0]
        assert "вне стола" in heads[-1].lower(), heads[-1]
        first = await page.locator("#step-1 .numbers").inner_text()
        assert "3.5" in first and "5.2" in first, first

        # Пустая ступень говорит, что пуста, а дыра зовётся по виду
        twelfth = await page.locator("#step-12").inner_text()
        assert "Вещей на ступени нет вовсе" in twelfth, twelfth
        assert "Дубины и молоты — пусто" in twelfth, twelfth
        # Снятое с прилавка по умолчанию скрыто, как и на сверочном листе
        assert await page.locator(".card.gone").count() == 0
        await page.get_by_role("button", name="Снятые").click()
        await page.wait_for_timeout(150)
        assert await page.locator(".card.gone").count() > 0

        # Кнопка оставляет только ступени с дырами — их две, и обе
        # выше лавки: с первой по десятую владелец дыры закрыл
        await page.get_by_role("button", name="Только с дырами").click()
        await page.wait_for_timeout(150)
        left = await page.locator("#steps .step").count()
        assert left == 2, left
        await page.get_by_role("button", name="Только с дырами").click()
        await page.wait_for_timeout(150)
        assert await page.locator("#steps .step").count() == len(STEPS)

        # Вещь вне стола несёт причину и расхождение со ступенью
        shocker = page.locator(
            "#apart-section .card", has=page.get_by_text("Электрошокер", exact=True)
        )
        said = await shocker.inner_text()
        assert "наградное" in said and "от ступени" in said, said
        assert "far" in (await shocker.get_attribute("class") or ""), said

        # И по ширине телефона страница не разъезжается
        await page.set_viewport_size({"width": 390, "height": 900})
        await page.wait_for_timeout(120)
        slack = await page.evaluate(
            "() => document.documentElement.scrollWidth - window.innerWidth"
        )
        assert slack <= 1, slack
        await browser.close()


async def test_the_belt_does_not_jump_every_five_seconds(server, db):
    """Лента не подменяет товар и не начинает круг заново.

    Опрос идёт раз в секунду, и в ответе каждый раз новое время. Стоит
    экрану считать его переменой — и лента перерисовывается каждую
    секунду: круг начинается заново, товар дёргается на месте. Так и
    было, только дёргалось раз в пять секунд: лента тогда ещё и
    пересчитывалась на сервере.
    """
    card = build_card(make_player("casino"), TOKEN, viewer_id=42)
    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, casino=casino_lobby()
        )
        # Время в ответе живое, как у настоящего сервера
        async def fresh(route):
            body = casino_lobby()
            body["now"] = body["draw"]["now"] = now_ts()
            await route.fulfill(
                status=200, content_type="application/json",
                body=json.dumps(body),
            )

        await page.route("**/api/casino*", fresh)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "casino")
        await page.wait_for_selector(".casino-draw-card")
        await page.get_by_text("Играть", exact=True).click()
        await page.wait_for_selector(".casino-belt")

        was = await page.locator(".casino-belt-run").inner_text()
        # Шесть секунд подряд с замером каждые сто миллисекунд: прежде
        # ровно на пятой лента и прыгала
        steps = await page.evaluate("""async () => {
          const belt = document.querySelector('.casino-belt-run');
          const half = belt.children.length / 2;
          const wide =
            belt.children[half].offsetLeft - belt.children[0].offsetLeft;
          const at = () => parseFloat(
            belt.style.transform.replace(/[^0-9.-]/g, "")
          ) || 0;
          const out = [];
          let was = at();
          for (let i = 0; i < 60; i++) {
            await new Promise((ok) => setTimeout(ok, 100));
            const now = at();
            let step = now - was;
            if (step > 0) step -= wide; // заворот ленты — не прыжок
            out.push(step);
            was = now;
          }
          return out;
        }""")

        assert await page.locator(".casino-belt-run").inner_text() == was, (
            "товар на ленте подменился"
        )
        assert len(steps) == 60
        assert all(one <= 0 for one in steps), "лента поехала назад"
        assert min(steps) > -40, f"лента дёрнулась на {min(steps)} точек"
        assert -800 < sum(steps) < -150, f"прошла {sum(steps)} точек"
        await browser.close()


async def test_the_casino_covers_are_never_built_twice(server, db):
    """Обложки не создаются заново — потому и не моргают.

    Перерисовка лобби случается всякий раз, как кто-то сел за стол, и
    прежде она создавала новые `<img>`: браузер начинал каждую с
    пустого места, и картинки мигали, будто экран обновился.
    """
    card = build_card(make_player("casino"), TOKEN, viewer_id=42)
    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, casino=casino_lobby(), images=True
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "casino")
        await page.wait_for_selector(".casino-cover")
        covers = await page.locator(".casino-cover").count()
        assert covers >= 5, covers

        await page.evaluate(
            "() => document.querySelectorAll('.casino-cover').forEach("
            "(one, i) => { one.dataset.mark = 'сторож' + i; })"
        )
        await page.evaluate("() => renderCasino(casinoData, true)")

        marks = await page.evaluate(
            "() => [...document.querySelectorAll('.casino-cover')]"
            ".map((one) => one.dataset.mark || 'новая')"
        )
        assert marks == ["сторож" + str(one) for one in range(covers)], marks
        await browser.close()


async def test_the_won_prize_waits_for_take_or_sell(server, db):
    """Выпавший приз ждёт решения: забрать или сдать за жетоны."""
    card = build_card(make_player("casino"), TOKEN, viewer_id=42)
    body = casino_lobby()
    body["draw"] = casino_draw(prize={
        "kind": "item", "code": "katana", "title": "Катана", "price": 260,
        "image": "", "sells_for": 130, "at": now_ts() - 9,
        "ready": now_ts() - 4,
    })
    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, casino=body)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "casino")
        await page.wait_for_selector(".casino-draw-card")
        await page.get_by_text("Играть", exact=True).click()
        await page.wait_for_selector(".casino-shout")

        assert await page.locator(".casino-shout").inner_text() == "Катана"
        sums = await page.locator(".casino-sums").inner_text()
        assert "260" in sums and "130" in sums
        # Итог лежит под рамкой, и сукно несёт с собой: его цвета
        # рассчитаны на тёмное поле, а под рамкой светло — без этого
        # название приза было почти не видно
        paint = await page.evaluate(
            "() => getComputedStyle("
            "document.querySelector('.casino-middle')).backgroundColor"
        )
        assert paint == "rgb(43, 27, 73)", paint
        said = await page.locator(".casino-actions").inner_text()
        assert "Забрать себе" in said and "Сдать за 130" in said
        assert "Ролл за" not in said, "крутить, не разобравшись, нельзя"
        await browser.close()


async def test_the_spinning_drum_hides_the_prize(server, db):
    """Пока барабан крутится, приза не видно и кнопки погашены."""
    from bot.game.carousel import SPIN_SECONDS

    card = build_card(make_player("casino"), TOKEN, viewer_id=42)
    body = casino_lobby()
    body["draw"] = casino_draw(prize={
        "kind": "car", "code": "iron_muscle", "title": "Тяжёлый маслкар",
        "price": 20000, "image": "", "sells_for": 10000,
        "at": now_ts(), "ready": now_ts() + SPIN_SECONDS,
    })
    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, casino=body)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "casino")
        await page.wait_for_selector(".casino-draw-card")
        await page.get_by_text("Играть", exact=True).click()
        await page.wait_for_selector(".casino-belt")

        assert await page.locator(".casino-shout").inner_text() == "…"
        # Приза не видно: на ленте маслкар, конечно, стоит — там стоит
        # весь барабан, — а вот в итоге под лентой его нет
        said = await page.locator(".casino-middle").inner_text()
        assert "маслкар" not in said and "10000" not in said, said
        # И лента именно крутится, а не ползёт вхолостую. Спрашиваем
        # прямо, а не меряем пройденное: на рывке лента успевает
        # завернуться несколько раз за четверть секунды, и расстояние
        # по двум отсчётам положения не восстановить — выходил то плюс,
        # то минус. Сколько она проходит под конец, считает
        # `test_the_drum_crawls_past_half_a_dozen_prizes_at_the_end`
        assert await page.evaluate("() => !!casinoBeltSpin"), "барабан стоит"
        assert not await page.get_by_text("Ролл за 400").is_enabled()
        await browser.close()


# ---------- обходчик панорам ----------


async def open_walker(pw, server):
    """Открыть обходчик станции. Это не мини-апп: ни входа, ни карточки."""
    browser = await pw.chromium.launch(
        executable_path=CHROMIUM, args=["--no-proxy-server"]
    )
    page = await browser.new_page(viewport={"width": 1100, "height": 900})
    # Кадры лежат в бакете, до которого из теста не дотянуться: пусть
    # страница честно скажет, что кадра нет
    await page.route(IMAGES, lambda route: route.abort())
    await page.goto(f"{server.make_url('/static/station.html')}")
    await page.wait_for_selector(".four .eye")
    return browser, page


async def test_the_walker_opens_the_station_and_walks_it(server):
    """Обходчик открывается без входа и ходит по станции.

    Служебная страница: по ней собирают повороты панорам. Зомби,
    замков и флагов в ней нет вовсе — ходить можно всюду, а значит и
    проверять нечего, кроме того, что ход ведёт туда, куда ведёт план.
    """
    import json
    from pathlib import Path

    carte = json.loads(
        (Path(__file__).resolve().parent.parent / "bot" / "webapp"
         / "static" / "station.json").read_text(encoding="utf-8")
    )
    async with async_playwright() as pw:
        browser, page = await open_walker(pw, server)

        first = carte["order"][0]
        assert first in await page.locator("#where").inner_text()
        # Четыре кадра и четыре подписи — по стене на каждую сторону
        assert await page.locator(".four .eye").count() == 4

        # Поворачиваемся до стены, за которой есть ход, и делаем шаг
        walls = carte["rooms"][first]["walls"]
        side = next(iter(walls))
        sides = ["north", "east", "south", "west"]
        for _ in range(sides.index(side)):
            await page.keyboard.press("ArrowRight")
        await page.keyboard.press("ArrowUp")

        there = walls[side]["to"]
        assert there in await page.locator("#where").inner_text()
        # И обратно тем же ходом
        await page.keyboard.press("ArrowDown")
        assert first in await page.locator("#where").inner_text()
        await browser.close()


async def test_the_walker_turns_the_frames_and_remembers_it(server):
    """Поворот всех четырёх разом и память о нём.

    Расстановка `sides[D] = f` читается «за стеной D показывать файл
    f». Поворот по часовой переносит каждый кадр на следующую стену по
    часовой стрелке — значит стена берёт кадр у предыдущей. На этом
    соответствии держится весь смысл обхода, его и проверяем.
    """
    async with async_playwright() as pw:
        browser, page = await open_walker(pw, server)
        # Встаём в комнату, которой расстановки ещё не завели: у
        # обойдённых она уже стоит, и крутить их незачем
        await page.evaluate("() => { at = 'E12'; floor = 'E'; paint(); }")
        here = (await page.locator("#where").inner_text()).split(" ")[0]
        assert here == "E12"

        # Кадров в тесте нет, и страница пишет имя файла, которого ждёт
        said = await page.locator("#eye-big .none").inner_text()
        assert said.endswith("north"), said
        assert "как нарисовано" in await page.locator("#turn-now").inner_text()

        await page.locator("#turn-right").click()
        assert "⟳ 1 из 4" in await page.locator("#turn-now").inner_text()
        said = await page.locator("#eye-big .none").inner_text()
        assert said.endswith("west"), "смотрим на север, а кадр взят западный"

        await page.locator("#flip").click()
        assert "on" in (await page.locator("#flip").get_attribute("class"))
        assert "flip" in (await page.locator("#eye-big").get_attribute("class"))

        # Перезагрузка: расстановка лежит в памяти браузера
        await page.reload()
        await page.wait_for_selector(".four .eye")
        await page.evaluate("() => { at = 'E12'; floor = 'E'; paint(); }")
        assert "⟳ 1 из 4" in await page.locator("#turn-now").inner_text()
        kept = json.loads(await page.locator("#out").input_value())
        assert kept[here] == {
            "sides": {
                "north": "west", "east": "north",
                "south": "east", "west": "south",
            },
            "flip": True,
            "note": "",
        }

        # Против часовой возвращает как было, и комната уходит из итога
        await page.locator("#turn-left").click()
        await page.locator("#flip").click()
        assert json.loads(await page.locator("#out").input_value()) == {}
        await browser.close()


async def test_the_walker_swaps_any_two_sides(server):
    """Любые две стороны меняются местами, и это не поворот.

    Поворотом чинится только ровный съезд всех четырёх. Художник мог
    просто перепутать два имени — север с югом, — и такую комнату
    никаким поворотом не выправить: из четырёх сторон совпали бы две.
    """
    async with async_playwright() as pw:
        browser, page = await open_walker(pw, server)
        await page.evaluate("() => { at = 'E12'; floor = 'E'; paint(); }")
        here = (await page.locator("#where").inner_text()).split(" ")[0]

        await page.locator("#swap-ns").click()

        assert "север ↔ юг" in await page.locator("#turn-now").inner_text()
        said = await page.locator("#eye-big .none").inner_text()
        assert said.endswith("south"), "за северной стеной теперь южный кадр"
        kept = json.loads(await page.locator("#out").input_value())
        assert kept[here]["sides"] == {
            "north": "south", "east": "east",
            "south": "north", "west": "west",
        }

        # И выбором под кадром — любые две, не только пара напротив
        await page.locator("#reset").click()
        await page.locator(".four .pick").first.select_option("east")
        kept = json.loads(await page.locator("#out").input_value())
        assert kept[here]["sides"] == {
            "north": "east", "east": "north",
            "south": "south", "west": "west",
        }, "кадры поменялись местами, а не затёрли друг друга"
        await browser.close()


async def test_the_walker_can_set_one_arrangement_for_the_whole_station(
    server,
):
    """Расстановку можно разом поставить всем комнатам станции.

    Если художник вёл всю станцию в своей системе координат, крутить
    шестьдесят четыре комнаты по одной незачем: ставится всем, а
    несогласные правятся руками.
    """
    import json as js
    from pathlib import Path

    carte = js.loads(
        (Path(__file__).resolve().parent.parent / "bot" / "webapp"
         / "static" / "station.json").read_text(encoding="utf-8")
    )
    async with async_playwright() as pw:
        browser, page = await open_walker(pw, server)
        page.on("dialog", lambda one: asyncio.ensure_future(one.accept()))

        await page.evaluate("() => { at = 'E12'; floor = 'E'; paint(); }")
        await page.locator("#turn-right").click()
        await page.locator("#all").click()
        await page.wait_for_function(
            "() => Object.keys(JSON.parse("
            "document.getElementById('out').value)).length > 1"
        )

        # Спрашиваем саму разметку, а не выгрузку: комната, у которой
        # внесённая в игру расстановка и так эта же, в выгрузку не
        # идёт — хранить её незачем
        everywhere = await page.evaluate(
            "() => carte.order.every((code) => mark(code).sides.north === 'west')"
        )
        assert everywhere, "не всем досталась одна расстановка"
        assert len(carte["rooms"]) == 64
        await browser.close()


# ---------- конец станции ----------


async def test_the_station_says_goodbye_before_the_city(server, db):
    """Выбывшего не выставляют в город молча: сперва окно и кнопка.

    Прежде экран просто сменялся городским лобби — боец падал в бою и
    оказывался на карте, не узнав даже, что проиграл.
    """
    from bot.blackout_service import state_for
    from tests.test_blackout import NOW, enter

    people, run = await enter(db, 1)
    body = await state_for(db, people[0], NOW)
    body["screen"] = "over"
    body["farewell"] = {
        "kind": "alone",
        "words": "Вы проиграли бой. Вы очнётесь у входа на электростанцию.",
        "button": "Продолжить",
        "waiting": False,
        "over": True,
    }
    card = build_card(people[0], TOKEN, viewer_id=people[0].user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, blackout=body)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "blackout")
        await page.wait_for_selector("#station-veil:not(.hidden)")

        said = await page.locator("#station-said").inner_text()
        assert said == (
            "Вы проиграли бой. Вы очнётесь у входа на электростанцию."
        )
        assert "Продолжить" in await page.locator(
            "#station-buttons"
        ).inner_text()

        # Нажали — окно ушло, и экран пошёл спрашивать сервер заново
        asked: list[dict] = []

        async def watch(route):
            if route.request.method == "POST":
                asked.append(route.request.post_data_json)
            await route.fulfill(
                status=200, content_type="application/json",
                body=json.dumps(body),
            )

        await page.route("**/api/blackout*", watch)
        await page.get_by_text("Продолжить", exact=True).click()
        await page.wait_for_selector("#station-veil", state="hidden")
        await page.wait_for_timeout(300)

        assert [one["action"] for one in asked] == ["heard"], asked
        await browser.close()


async def test_the_fallen_one_is_offered_to_wait(server, db):
    """Упавшему в отряде кнопка другая: «Ждать», и экран остаётся."""
    from bot.blackout_service import state_for
    from tests.test_blackout import NOW, enter

    people, run = await enter(db, 3)
    body = await state_for(db, people[1], NOW)
    body["farewell"] = {
        "kind": "squad",
        "words": (
            "Вы проиграли бой. Ваши товарищи продолжают миссию без Вас, "
            "по завершению вы очнётесь у входа на электростанцию."
        ),
        "button": "Ждать",
        "waiting": True,
        "over": False,
    }
    card = build_card(people[1], TOKEN, viewer_id=people[1].user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, blackout=body)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "blackout")
        await page.wait_for_selector("#station-veil:not(.hidden)")

        assert "товарищи продолжают" in await page.locator(
            "#station-said"
        ).inner_text()
        await page.get_by_text("Ждать", exact=True).click()
        await page.wait_for_selector("#station-veil", state="hidden")

        # Станция осталась на экране: смотреть за отрядом не запрещено
        assert await page.locator("#blackout-body .stage").count() == 1
        # И второй раз окно не встаёт само
        await page.wait_for_timeout(1200)
        assert await page.locator("#station-veil.hidden").count() == 1
        await browser.close()


async def test_the_walker_starts_from_what_the_game_already_shows(server):
    """Обходчик начинает с внесённого, а не с чистого листа.

    Сорок три комнаты уже разобраны, и показывать их «как нарисовано»
    значило бы просить разобрать их заново — да ещё и не отличая от
    тех, где и правда никто не был.
    """
    import json as js
    from pathlib import Path

    carte = js.loads(
        (Path(__file__).resolve().parent.parent / "bot" / "webapp"
         / "static" / "station.json").read_text(encoding="utf-8")
    )
    settled = [c for c, one in carte["rooms"].items() if one.get("settled")]
    assert len(settled) == 43, len(settled)

    async with async_playwright() as pw:
        browser, page = await open_walker(pw, server)
        # F303 перевёрнут: за северной стеной лежит южный кадр
        await page.evaluate("() => { at = 'F303'; floor = 'F3'; paint(); }")
        said = await page.locator("#eye-big .none").inner_text()
        assert said.endswith("south"), said
        assert "внесено в игру" in await page.locator("#turn-now").inner_text()

        # А непройденная комната так и говорит
        await page.evaluate("() => { at = 'E12'; floor = 'E'; paint(); }")
        assert "не обойдена" in await page.locator("#turn-now").inner_text()
        assert "не обойдено комнат: 21" in await page.locator(
            "#counted"
        ).inner_text()

        # Зеркальная комната показывается зеркальной
        await page.evaluate("() => { at = 'O07'; floor = 'O'; paint(); }")
        assert "flip" in (await page.locator("#eye-big").get_attribute("class"))

        # И выгрузка пустая: править пока нечего
        assert json.loads(await page.locator("#out").input_value()) == {}
        await browser.close()


# ---------- шкала опыта ----------
#
# Четыре строки — «Опыт», «Уровень», «До уровня», «До апгрейда» — говорили
# то же самое, но вразнобой: сколько пройдено, понимал только тот, кто
# делил одно число на другое в уме.


def a_fighter_at(level: int, exp: int, micro_ups: int, total_exp: int = 0):
    from bot.game.classes import Stats

    return Player(
        user_id=42, nickname="Тайлер", class_code="warrior", level=level,
        exp=exp, micro_ups=micro_ups, total_exp=total_exp or exp,
        **Stats(strength=20, agility=20, intuition=20, endurance=20).as_dict(),
    )


async def test_the_experience_bar_draws_the_whole_level_at_a_glance(server):
    """Уровень, засечки апгрейдов и числа — всё на одной шкале."""
    player = a_fighter_at(10, 6_000, 2, total_exp=44_000)
    card = build_card(player, TOKEN, viewer_id=42)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card)
        await page.wait_for_selector("#hero:not(.hidden)")
        await page.wait_for_selector(".xp")

        assert await page.locator(".xp-level-number").inner_text() == "10"
        assert await page.locator(".xp-level-word").inner_text() == "УРОВЕНЬ"
        head = await page.locator(".xp-head").inner_text()
        assert "ОПЫТ" in head and "АПГРЕЙДЫ 2 / 3" in head

        # Засечки стоят там, где апгрейды и дают: три апгрейда и уровень
        at = await page.locator(".xp-at").all_inner_texts()
        assert [one.replace(" ", " ") for one in at] == [
            "2 100", "4 500", "7 200", "10 200"
        ]
        assert await page.locator(".xp-mark.taken").count() == 2
        assert await page.locator(".xp-mark-level").count() == 1
        # На взятых — галочка, на уровне впереди — его номер
        assert await page.locator(".xp-mark-level .xp-gem i").inner_text() == "11"

        total = (await page.locator(".xp-total").inner_text()).replace(" ", " ")
        assert total == "6 000 / 10 200 XP"
        left = (await page.locator(".xp-next").inner_text()).replace(" ", " ")
        assert left == "До следующего апгрейда: 1 200 XP"

        # Прежних строк на их месте больше нет
        body = await page.locator("#hero-stats").inner_text()
        assert "До уровня" not in body and "До улучшения" not in body
        await browser.close()


async def test_the_flags_of_the_ups_clear_the_line_above_them(server):
    """Флажки апгрейдов не наезжают на строку «ОПЫТ — АПГРЕЙДЫ».

    Флажок поднимается на тридцать одну точку над дорожкой, а поля над
    дорожкой было тридцать: он садился ровно на черту сверху. Зазор
    снизу — такой же, как сверху, иначе шкала висит выше середины
    своего блока, а между числами и крупным счётом зияет пустота.
    """
    player = a_fighter_at(10, 2_500, 1, total_exp=40_000)
    card = build_card(player, TOKEN, viewer_id=42)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card)
        await page.wait_for_selector("#hero:not(.hidden)")
        await page.wait_for_selector(".xp")

        for width in (360, 390, 430):
            await page.set_viewport_size({"width": width, "height": 900})
            await page.wait_for_timeout(60)
            gaps = await page.evaluate("""() => {
              const low = (list, pick) => Math.min(...[...list].map(pick));
              const head = document.querySelector('.xp-head').getBoundingClientRect();
              const flag = low(document.querySelectorAll('.xp-flag'),
                               (one) => one.getBoundingClientRect().top);
              const at = document.querySelectorAll('.xp-at');
              const under = at.length
                ? Math.max(...[...at].map((one) => one.getBoundingClientRect().bottom))
                : document.querySelector('.xp-scale').getBoundingClientRect().bottom;
              const total = document.querySelector('.xp-total').getBoundingClientRect();
              return {above: flag - head.bottom, below: total.top - under};
            }""")
            assert gaps["above"] > 0, (
                f"при {width} точках флажок лёг на строку выше: {gaps}"
            )
            # Сверху и снизу поля одного порядка: шкала стоит посередине
            assert abs(gaps["above"] - gaps["below"]) <= 10, (
                f"при {width} точках шкала висит не по центру: {gaps}"
            )
        await browser.close()


async def test_the_bar_is_filled_to_exactly_what_is_earned(server):
    """Залито ровно столько, сколько пройдено на этом уровне.

    Шесть тысяч из десяти с небольшим — это доля уровня, а не доля всего
    набранного за жизнь: общий опыт у бойца сорок четыре тысячи, и
    спутать одно с другим легче лёгкого.
    """
    card = build_card(
        a_fighter_at(10, 6_000, 2, total_exp=44_000), TOKEN, viewer_id=42
    )

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card)
        await page.wait_for_selector(".xp-fill")

        width = await page.locator(".xp-fill").evaluate(
            "node => node.style.width"
        )
        assert width == "58.82%"
        await browser.close()


async def test_at_the_ceiling_the_bar_is_full_and_has_no_notches(server):
    """На потолке идти некуда: дорожка залита целиком, засечек нет."""
    card = build_card(
        a_fighter_at(15, 0, 0, total_exp=120_000), TOKEN, viewer_id=42
    )

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card)
        await page.wait_for_selector(".xp")

        assert await page.locator(".xp-mark").count() == 0
        assert await page.locator(".xp-fill").evaluate(
            "node => node.style.width"
        ) == "100%"
        assert "ПОТОЛОК" in await page.locator(".xp-head").inner_text()
        total = (await page.locator(".xp-total").inner_text()).replace(" ", " ")
        assert total == "120 000 XP"
        assert "Потолок" in await page.locator(".xp-next").inner_text()
        await browser.close()


# ---------- экран загрузки ----------


async def test_the_loading_screen_shows_the_picture_and_waits_two_seconds(server):
    """Заставка висит не меньше двух секунд, даже если карточка уже тут.

    На быстрой связи карточка приезжает за сотню миллисекунд, и картина
    успевала только моргнуть — со стороны это выглядело сбоем вёрстки.
    """
    import time

    from bot.game.art import LOADING

    card = build_card(a_fighter_at(10, 6_000, 2), TOKEN, viewer_id=42)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, loader_wait=True)
        started = time.monotonic()

        # Картинку ставит сервер: в вёрстке адреса бакета нет
        picture = await page.locator(".loader-pic").evaluate(
            "node => node.style.backgroundImage"
        )
        assert LOADING in picture

        # Карточка уже отрисована, а заставка ещё висит
        await page.wait_for_selector("#hero", state="attached")
        assert await page.locator("#loader").is_visible()
        assert await page.locator(".loader-spin").count() == 1
        assert await page.locator("#loader-text").inner_text()

        await page.wait_for_selector(
            "#loader.hidden", state="attached", timeout=5_000
        )
        assert time.monotonic() - started >= 1.7, "заставка ушла раньше срока"
        await browser.close()


async def test_the_daily_window_waits_until_the_splash_is_gone(server):
    """Окно награды не ложится поверх заставки ни на один кадр.

    Карточка приезжает за сотню миллисекунд, окно открывалось сразу, а
    заставка висела свои секунды — и поверх неё лежало предложение
    забрать награду у игры, которая ещё не началась.
    """
    card = build_card(make_player(), TOKEN, viewer_id=42)
    card["daily"] = daily_state()

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, loader_wait=True)

        # Карточка уже отрисована, заставка ещё висит — окна быть не должно
        await page.wait_for_selector("#hero", state="attached")
        assert await page.locator("#loader").is_visible()
        assert await page.locator("#daily-veil").is_hidden(), (
            "окно награды легло поверх заставки"
        )

        # Заставка ушла — и только теперь окно
        await page.wait_for_selector(
            "#loader.hidden", state="attached", timeout=8_000
        )
        await page.wait_for_selector("#daily-veil:not(.hidden)", timeout=3_000)
        assert "день 3" in await page.locator("#daily-veil").inner_text()
        await browser.close()


async def test_the_splash_never_catches_the_reward_window_on_top(server):
    """Ни на одном кадре заставка и окно награды не видны разом.

    Проверяем не два мига, а всё время запуска: наблюдатель следит за
    обоими и запоминает каждый случай, когда они оказались видны
    одновременно.
    """
    card = build_card(make_player(), TOKEN, viewer_id=42)
    card["daily"] = daily_state()

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, loader_wait=True)
        # Наблюдатель встаёт раньше, чем уходит заставка, и смотрит на
        # каждую правку страницы
        await page.evaluate("""() => {
          window.__together = 0;
          const seen = () => {
            const loader = document.getElementById('loader');
            const veil = document.getElementById('daily-veil');
            if (!loader || !veil) return;
            const up = !loader.classList.contains('hidden');
            const open = !veil.classList.contains('hidden');
            if (up && open) window.__together += 1;
          };
          seen();
          new MutationObserver(seen).observe(document.body, {
            attributes: true, subtree: true, attributeFilter: ['class'],
          });
        }""")

        await page.wait_for_selector("#daily-veil:not(.hidden)", timeout=8_000)
        together = await page.evaluate("() => window.__together")
        assert together == 0, f"видны разом на {together} правках"
        await browser.close()


async def test_a_broken_launch_drops_what_waited_for_the_splash(server):
    """Запуск сорвался — очередь на показ отменяется.

    Сейчас в неё попасть и не успеть: окно награды встаёт в очередь из
    отрисовки карточки, а карточки при срыве нет вовсе. Проверяем сам
    затвор, а не сцену: он стои́т на случай, когда отрисовка и отказ
    однажды встретятся — и молча показанное поверх ошибки окно
    обещало бы игру, которой нет.
    """
    card = build_card(make_player(), TOKEN, viewer_id=42)
    card["daily"] = daily_state()

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, loader_wait=True)
        await page.wait_for_selector("#hero", state="attached")
        assert await page.locator("#loader").is_visible()

        # Окно уже ждёт конца заставки. Срываем запуск
        done = await page.evaluate("""() => {
          const was = [];
          afterLoader(() => was.push('показали'));
          fail('Карточка не открылась.');
          return was;
        }""")
        assert done == [], "очередь отработала до срыва"

        await page.wait_for_selector(
            "#loader.hidden", state="attached", timeout=8_000
        )
        await page.wait_for_timeout(200)
        assert await page.locator("#daily-veil").is_hidden(), (
            "окно награды встало поверх ошибки"
        )
        assert await page.locator("#error").is_visible()
        await browser.close()


async def test_the_reward_window_never_doubles_on_redraws(server):
    """Перерисовки карточки не плодят окно и не открывают его заново.

    Карточка перерисовывается после каждого действия. Закрыл окно —
    значит закрыл: открывать его обратно следующей же отрисовкой нельзя.
    """
    card = build_card(make_player(), TOKEN, viewer_id=42)
    card["daily"] = daily_state()

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(make_player()))
        await page.wait_for_selector("#daily-veil:not(.hidden)")
        assert await page.locator("#daily-veil").count() == 1

        # Закрыли — и десять перерисовок подряд
        await page.locator("#daily-veil .btn").last.click()
        await page.wait_for_selector("#daily-veil.hidden", state="attached")
        await page.evaluate(
            "card => { for (let i = 0; i < 10; i++) render(card, true); }", card
        )
        assert await page.locator("#daily-veil").is_hidden(), "окно вернулось само"
        assert await page.locator("#daily-veil").count() == 1
        await browser.close()


# ---------- кошельки над рюкзаком ----------


@pytest.mark.parametrize(
    "card_at,pro,premium,said,sign",
    [
        (0, False, False, "Счёт в банке", "bank_account"),
        (1, False, False, "Карта", "card_basic"),
        (1, True, False, "Карта Pro", "card_pro"),
        (1, False, True, "Карта Premium", "card_premium"),
        # Держать обе подписки разом можно, и тогда работает старшая
        (1, True, True, "Карта Premium", "card_premium"),
    ],
)
async def test_the_bank_wallet_wears_the_face_it_earned(
    server, card_at, pro, premium, said, sign
):
    """Пока карта не выпущена — счёт, после — карта своей ступени.

    Счёт и карта — разные вещи, и подписаны они по-разному нарочно: со
    счёта в городе не платят, за этим и идут в банк за картой. Плашка,
    зовущая счёт картой, обещала бы оплату, которой нет.
    """
    moment = now_ts()
    player = make_player()
    player.credits = 430
    player.account_balance = 1_200
    player.account_number = "VB-1"
    player.card_at = card_at
    if pro:
        player.pro_until = moment + 86_400
    if premium:
        player.premium_until = moment + 86_400
    card = build_card(player, TOKEN, viewer_id=player.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, images=True)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "bag")

        head = page.locator("#wallets .wallet-tile").first.locator(
            ".wallet-tile-name"
        )
        assert await head.inner_text() == said

        # И значок тот, что заказан под это лицо
        await page.wait_for_selector("#wallets .wallet-tile .wallet-pic")
        where = await page.locator(
            "#wallets .wallet-tile .wallet-pic"
        ).first.get_attribute("src")
        assert where.endswith("/ui/economy/" + sign + ".webp"), where
        await browser.close()


async def test_the_wallet_plates_hold_their_words_on_a_narrow_phone(server):
    """На 320 имя кошелька целое, а сумма с монетой не рвётся надвое.

    Значок занимает левую треть плашки, и на узком экране он отъедал у
    надписей ровно столько, чтобы «Счёт в банке» стало «Счёт в ба…», а
    кнопка пополнения уехала под сумму.
    """
    player = make_player()
    player.credits = 580
    player.account_balance = 60
    player.account_number = "VB-1"
    player.card_at = 0  # «Счёт в банке» — самое длинное имя кошелька

    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, build_card(player, TOKEN, viewer_id=player.user_id),
            images=True,
        )
        await page.set_viewport_size({"width": 320, "height": 780})
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "bag")
        await page.wait_for_selector("#wallets .wallet-tile")

        cut = await page.evaluate(
            "() => [...document.querySelectorAll('#wallets .wallet-tile-name')]"
            ".map(o => { const room = document.createRange();"
            "  room.selectNodeContents(o);"
            "  return [o.textContent,"
            "          room.getBoundingClientRect().width, o.clientWidth]; })"
        )
        assert len(cut) == 2, cut
        for name, want, got in cut:
            assert want <= got + 1, f"«{name}» обрезано: {want} > {got}"

        # Сумма и плюс остаются в одной строке: высота строки суммы не
        # больше её же кегля с запасом на начертание
        rows = await page.evaluate(
            "() => [...document.querySelectorAll('#wallets .wallet-tile-sum')]"
            ".map(o => o.getBoundingClientRect().height)"
        )
        assert max(rows) <= 30, f"сумма разъехалась на две строки: {rows}"
        await browser.close()


async def test_a_wallet_without_its_picture_keeps_its_emoji(server):
    """Значок не приехал — в плашке остаётся смайл, и деньги читаются.

    Плашка с деньгами обязана работать и тогда, когда до бакета не
    достучаться: подменяем смайл картинкой только после успешной
    загрузки, иначе на месте суммы висела бы битая картинка.
    """
    player = make_player()
    player.credits = 430
    player.account_balance = 1_200
    player.account_number = "VB-1"
    player.card_at = 1
    card = build_card(player, TOKEN, viewer_id=player.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, images=True, broken="**/ui/economy/*.webp"
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "bag")
        await page.wait_for_selector("#wallets .wallet-tile")

        assert await page.locator("#wallets .wallet-pic").count() == 0
        signs = await page.locator("#wallets .wallet-sign").all_inner_texts()
        assert signs == ["💳", "💰"], signs
        sums = await page.locator("#wallets .wallet-tile-sum span").all_inner_texts()
        assert [one.replace("\u00a0", " ") for one in sums] == ["1 200 💰", "430 💰"]
        await browser.close()


async def test_the_pay_buttons_fit_the_longest_wallet_on_a_narrow_phone(server):
    """«Карта Premium» со скидкой влезает в кнопку даже на 320.

    Кнопок оплаты две в ряд, места в каждой вчетверо меньше экрана, и
    скидка прежде лежала в углу поверх названия: «Карта Premium»
    читалась как «Карта Prem−20%». Теперь она стоит рядом с суммой —
    она и есть про цену.
    """
    moment = now_ts()
    player = make_player()
    player.credits = 580
    player.account_balance = 1_200
    player.account_number = "VB-1"
    player.card_at = 1
    player.premium_until = moment + 86_400  # самая длинная подпись

    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, build_card(player, TOKEN, viewer_id=player.user_id),
            build_shop(player), images=True,
        )
        await page.set_viewport_size({"width": 320, "height": 780})
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "shop")
        await page.wait_for_selector(".wallet")

        cut = await page.evaluate(
            "() => [...document.querySelectorAll("
            "  '.wallet-pick-name, .wallet-pick-line')]"
            ".map(o => { const room = document.createRange();"
            "  room.selectNodeContents(o);"
            "  return [o.textContent.trim(),"
            "          room.getBoundingClientRect().width, o.clientWidth]; })"
        )
        for said, want, got in cut:
            assert want <= got + 1, f"«{said}» обрезано: {want} > {got}"

        # Скидка стоит в строке суммы, а не поверх названия
        off = page.locator(".wallet-pick-off")
        assert await off.inner_text() == "−20%"
        line = await page.locator(".wallet-pick-line").nth(1).bounding_box()
        mark = await off.bounding_box()
        assert mark["y"] >= line["y"] - 1, (mark, line)
        name = await page.locator(".wallet-pick-name").nth(1).bounding_box()
        assert mark["y"] >= name["y"] + name["height"] - 1, "скидка над названием"
        await browser.close()


async def test_a_bank_account_cannot_pay_for_anything(server):
    """Со счёта в городе не платят: кнопка показана, но не нажимается.

    Прятать её нельзя — по ней и видно, чего не хватает и зачем идти в
    банк. Спрятанная кнопка не объясняет ничего.
    """
    player = make_player()
    player.credits = 430
    player.account_balance = 1_200
    player.account_number = "VB-1"
    player.card_at = 0  # счёт открыт, карта не выпущена
    shop = build_shop(player)

    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, build_card(player, TOKEN, viewer_id=player.user_id), shop
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "shop")
        await page.wait_for_selector(".wallet")

        bank = page.locator(".wallet-pick").nth(1)
        assert await bank.locator(".wallet-pick-name").inner_text() == "Счёт в банке"
        assert "off" in (await bank.get_attribute("class"))

        # Нажали — выбор не поменялся: платить со счёта нельзя
        await bank.click(force=True)
        await page.wait_for_timeout(150)
        assert "on" not in (await bank.get_attribute("class"))
        await browser.close()


async def test_the_wallets_stand_above_the_backpack(server):
    """Счёт и наличные в один ряд над рюкзаком, а не среди показателей.

    Деньги стояли строкой рядом с рейтингом, где им делать нечего:
    нужны они там, где покупают.
    """
    player = make_player()
    player.credits = 430
    player.account_balance = 1_200
    player.account_number = "VB-1"
    player.card_at = 1
    card = build_card(player, TOKEN, viewer_id=player.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "bag")

        # Значок стоит слева во всю высоту плашки, название — справа,
        # и живут они теперь в разных углах
        heads = await page.locator("#wallets .wallet-tile-name").all_inner_texts()
        assert heads == ["Карта", "Наличные"], heads
        signs = await page.locator("#wallets .wallet-sign").all_inner_texts()
        assert signs == ["💳", "💰"], signs
        sums = await page.locator("#wallets .wallet-tile-sum span").all_inner_texts()
        assert [one.replace(" ", " ") for one in sums] == [
            "1 200 💰", "430 💰"
        ]
        # Пополняют наличные: звёзды приходят в карман, а не на счёт
        assert await page.locator("#wallets .cash .plus").count() == 1
        assert await page.locator("#wallets .card .plus").count() == 0
        await browser.close()


async def test_the_plus_stands_in_the_same_line_as_the_cash(server):
    """Плюс не растягивает плашку наличных на лишнюю строку.

    Своей строкой он делал плашку наличных на треть выше соседней, и
    ряд из двух одинаковых плашек переставал быть рядом из двух
    одинаковых плашек.
    """
    player = make_player()
    player.credits = 30_430
    player.account_balance = 702
    player.account_number = "VB-1"
    player.card_at = 1
    card = build_card(player, TOKEN, viewer_id=player.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "bag")
        await page.set_viewport_size({"width": 390, "height": 900})
        await page.wait_for_timeout(60)

        # Плюс стоит внутри строки суммы, а не отдельным рядом под ней
        assert await page.locator("#wallets .wallet-tile-sum .plus").count() == 1
        line = await page.locator("#wallets .cash .wallet-tile-sum").bounding_box()
        plus = await page.locator("#wallets .cash .plus").bounding_box()
        middle = plus["y"] + plus["height"] / 2
        assert line["y"] <= middle <= line["y"] + line["height"], (
            "плюс выпал из строки суммы"
        )

        # И обе плашки одной высоты: лишней строки нет ни у одной
        on_card = await page.locator("#wallets .card").bounding_box()
        in_hand = await page.locator("#wallets .cash").bounding_box()
        assert round(on_card["height"]) == round(in_hand["height"]), (
            f"плашки разной высоты: {on_card['height']} и {in_hand['height']}"
        )
        await browser.close()


async def test_without_an_account_only_the_cash_tile_stands(server):
    """Ноль на счету, которого не открывали, обещал бы счёт."""
    player = make_player()
    player.credits = 430
    card = build_card(player, TOKEN, viewer_id=player.user_id)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "bag")

        assert await page.locator("#wallets .wallet-tile").count() == 1
        assert await page.locator("#wallets .card").count() == 0
        await browser.close()


# ---------- приёмы плитками ----------


def a_fighter_with_tricks():
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    card["abilities"] = abilities_state(
        {"code": "a", "title": "Двойка", "icon": "🥊", "image": "",
         "cost": 3, "tier": 2, "note": "Два удара подряд в одну зону."},
        {"code": "b", "title": "Подсечка", "icon": "🦵", "image": "",
         "cost": 4, "tier": 4, "note": "Сбивает соперника с ног."},
        {"code": "c", "title": "Захват", "icon": "🤼", "image": "",
         "cost": 5, "tier": 6, "note": "Держит соперника ход."},
        {"code": "d", "title": "Контратака", "icon": "↩️", "image": "",
         "cost": 6, "tier": 8, "note": "Отвечает на пропущенный удар."},
        next_tier=12, ladder=(2, 4, 6, 8),
    )
    return card


async def test_the_tricks_stand_in_a_row_of_tiles(server):
    """Четыре плитки в ряд: картинка и название, остальное по нажатию.

    Прежде строка приёма несла и картинку, и цену, и описание — четыре
    таких подряд читались как список правил, а не как набор приёмов.
    """
    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, a_fighter_with_tricks())
        await page.wait_for_selector(".skill")

        tiles = page.locator("#skills-list .skill")
        assert await tiles.count() == 4
        names = await page.locator("#skills-list .skill-title").all_inner_texts()
        assert names == ["Двойка", "Подсечка", "Захват", "Контратака"]
        # В ряду только картинка и название: ни цены, ни описания
        first = await tiles.first.inner_text()
        assert "Двойка" in first and "3 ⚡" not in first
        assert "Два удара подряд" not in first
        assert await page.locator("#skills-list .skill-note").count() == 0
        assert await page.locator("#skills-list .skill-cost").count() == 0
        # Четыре в ряд, а не в столбик
        boxes = [await tiles.nth(one).bounding_box() for one in range(4)]
        assert len({round(one["y"]) for one in boxes}) == 1, "плитки не в ряд"
        await browser.close()


def a_fighter_with_long_tricks():
    """Боец с самыми длинными названиями, какие есть в игре.

    «Сокрушительный» — четырнадцать букв, и это худший случай: если
    влезает он, влезет любое другое название.
    """
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    card["abilities"] = abilities_state(
        {"code": "a", "title": "Сокрушительный удар", "icon": "👊",
         "image": "", "cost": 3, "tier": 2, "note": "Бьёт."},
        {"code": "b", "title": "Критический удар", "icon": "👊",
         "image": "", "cost": 4, "tier": 4, "note": "Бьёт."},
        {"code": "c", "title": "Восстановление", "icon": "💚",
         "image": "", "cost": 5, "tier": 6, "note": "Лечит."},
        {"code": "d", "title": "Воля к победе", "icon": "🔥",
         "image": "", "cost": 6, "tier": 8, "note": "Держит."},
        next_tier=12, ladder=(2, 4, 6, 8),
    )
    return card


# Ширина слова при данном шрифте — то, что решает, разорвут его или нет.
# Меряем каждое слово отдельно и сравниваем с колонкой под название:
# если слово шире колонки, браузеру остаётся только разорвать его
WIDEST_WORD = """() => {
  const probe = document.createElement('span');
  probe.style.cssText = 'position:absolute;white-space:nowrap;visibility:hidden';
  document.body.appendChild(probe);
  const out = [...document.querySelectorAll('#skills-list .skill-title')].map((one) => {
    probe.style.font = getComputedStyle(one).font;
    const room = one.getBoundingClientRect().width;
    const word = Math.max(...one.textContent.split(' ').map((bit) => {
      probe.textContent = bit;
      return probe.getBoundingClientRect().width;
    }));
    return {text: one.textContent, room: room, word: word};
  });
  probe.remove();
  return out;
}"""


async def test_the_longest_trick_name_fits_the_tile_without_breaking(server):
    """Слова в плитке не рвутся: строка кончается там, где был пробел.

    «Критиче-ский удар» читается как опечатка, и переносы отсюда убраны
    вовсе. Но четверть экрана под «Сокрушительный» мала при любом
    читаемом кегле — поэтому кегль привязан к ширине самой плитки.
    """
    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, a_fighter_with_long_tricks())
        await page.wait_for_selector(".skill")

        for width in (360, 390, 430):
            await page.set_viewport_size({"width": width, "height": 900})
            await page.wait_for_timeout(60)
            for one in await page.evaluate(WIDEST_WORD):
                assert one["word"] <= one["room"] + 0.5, (
                    f"при {width} точках «{one['text']}» рвут по слогам: "
                    f"слову нужно {one['word']:.0f}, а колонка {one['room']:.0f}"
                )
        await browser.close()


async def test_the_row_of_tricks_never_pushes_the_page_sideways(server):
    """Ряд приёмов не вылезает за ширину экрана.

    В вебе Телеграма это видно сразу: страница начинает ездить вбок.
    Колонки сетки заданы как `minmax(0, 1fr)` — у простого `1fr`
    нижняя граница равна самому длинному слову, и оно растягивало ряд.
    """
    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, a_fighter_with_long_tricks())
        await page.wait_for_selector(".skill")

        for width in (320, 360, 390, 430):
            await page.set_viewport_size({"width": width, "height": 900})
            await page.wait_for_timeout(60)
            out = await page.evaluate("""() => {
              const over = [];
              document.querySelectorAll('#hero *').forEach((one) => {
                const box = one.getBoundingClientRect();
                if (box.width && box.right > window.innerWidth + 0.5)
                  over.push(one.tagName + '.' + one.className);
              });
              return {over: over, page: document.documentElement.scrollWidth};
            }""")
            assert out["over"] == [], f"при {width} точках вылезли: {out['over']}"
            assert out["page"] <= width, f"страница шире экрана: {out['page']}"
        await browser.close()


async def test_a_trick_opens_with_a_big_picture_and_its_words(server):
    """Нажал на приём — всплывашка с крупной картинкой и описанием."""
    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, a_fighter_with_tricks())
        await page.wait_for_selector(".skill")

        await page.locator("#skills-list .skill").nth(1).click()
        await page.wait_for_selector("#sheet:not(.hidden)")

        assert await page.locator("#sheet-title").inner_text() == "Подсечка"
        assert "выучен на 4 уровне" in await page.locator("#sheet-note").inner_text()
        assert await page.locator("#sheet .skill-wide").count() == 1
        assert (
            await page.locator("#sheet .skill-note").inner_text()
            == "Сбивает соперника с ног."
        )
        await page.locator("#sheet .btn", has_text="Закрыть").click()
        await page.wait_for_selector("#sheet.hidden", state="attached")
        await browser.close()


# ---------- машина у здания ----------


async def test_the_car_at_the_porch_shows_itself_and_its_buttons_below(server):
    """В рамке машина, под рамкой — что с ней делать.

    Картинки у машины не было вовсе: отличать «Бронированный
    внедорожник» от «Неонового купе» приходилось по строке.
    """
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    here = [{
        "id": 7, "code": "suv", "title": "Бронированный внедорожник",
        "image": "https://example.invalid/suv.png", "plate": "Р919ВК",
        "owner": "x RED x", "owner_id": 9, "mine": False, "street": True,
        "impound": False, "service": "", "stolen": False, "wanted": False,
        "can_steal": True, "why": "", "can_deliver": False,
    }]

    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, city=city_map(cars=here)
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "map")
        await page.wait_for_function("mapData && mapData.cars.length > 0")
        await page.evaluate("carsHereSheet()")
        await page.wait_for_selector("#sheet:not(.hidden)")

        frame = page.locator("#sheet .car-here")
        assert await frame.locator(".thing-title").inner_text() == (
            "Бронированный внедорожник · Р919ВК"
        )
        assert await frame.locator(".car-here-pic").count() == 1
        assert await frame.locator(".thing-note").inner_text() == (
            "Хозяин: x RED x"
        )
        # Кнопок в рамке нет — они под ней, одним рядом
        assert await frame.locator(".btn").count() == 0
        acts = page.locator("#sheet .car-here-acts")
        # «Закрыть» тут нет вовсе: всплывашку закрывают крестом в шапке,
        # а внизу эта кнопка читалась как кнопка последней машины
        assert await acts.locator(".btn").all_inner_texts() == ["🔑 Угнать"]
        assert await page.locator("#sheet .btn", has_text="Закрыть").count() == 0

        # Кнопка стоит ПОД рамкой, а не на ней: отрицательный отступ
        # наезжал ряду кнопок на нижний край рамки машины
        under = await frame.bounding_box()
        over = await acts.bounding_box()
        assert over["y"] >= under["y"] + under["height"], "кнопка налезла на рамку"
        await browser.close()


async def test_two_cars_at_the_porch_each_keep_their_own_buttons(server):
    """У каждой машины свой ряд кнопок, и лишней кнопки внизу нет."""
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    def a_car(one, title, plate, mine):
        return {
            "id": one, "code": "suv", "title": title, "image": "",
            "plate": plate, "owner": "x RED x", "owner_id": 9, "mine": mine,
            "street": True, "impound": False, "service": "", "stolen": False,
            "wanted": False, "can_steal": not mine, "why": "",
            "can_deliver": False,
        }
    here = [
        a_car(7, "Бронированный внедорожник", "Р919ВК", False),
        a_car(8, "Прокачанный GT", "Р254ВН", True),
    ]

    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, city=city_map(cars=here)
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "map")
        await page.wait_for_function("mapData && mapData.cars.length > 1")
        await page.evaluate("carsHereSheet()")
        await page.wait_for_selector("#sheet:not(.hidden)")

        assert await page.locator("#sheet .car-here").count() == 2
        rows = page.locator("#sheet .car-here-acts")
        assert await rows.count() == 2
        assert await rows.nth(0).locator(".btn").all_inner_texts() == ["🔑 Угнать"]
        assert await rows.nth(1).locator(".btn").all_inner_texts() == ["Забрать"]
        # Ни одной «Закрыть» — ни в рядах, ни отдельной внизу списка
        assert await page.locator("#sheet .btn", has_text="Закрыть").count() == 0
        await browser.close()


# ---------- список игроков: порядок и отбор ----------


async def open_desk(pw, server, section="players", **kwargs):
    """Открыть справочную клуба на нужном разделе."""
    browser, page = await open_page(
        pw, server, build_card(make_player(), TOKEN, viewer_id=42), **kwargs
    )
    await page.wait_for_selector("#hero:not(.hidden)")
    await page.locator("#tab-club").click()
    # Открывается справочная на рейтинге недели, что бы ни просили
    # дальше: остальное — переключением
    await page.wait_for_selector("#club-ladder:not(.hidden)")
    if section != "ladder":
        await page.locator("#club-sections .chip").get_by_text(
            DESK_TABS[section], exact=True
        ).click()
        await page.wait_for_selector(f"#club-{section}:not(.hidden)")
    return browser, page


async def test_the_player_list_offers_an_order_and_a_level(server):
    """Над списком два переключателя: порядок и уровень.

    Порядок пузырями — их два, и видны оба сразу. Уровень списком:
    уровней десятки, и двадцать пузырей заняли бы весь экран.
    """
    async with async_playwright() as pw:
        browser, page = await open_desk(
            pw, server,
            club=a_rating(
                a_rated(42, "Тайлер", 4, 1100),
                a_rated(43, "Марла", 7, 1400),
            ),
        )
        await page.wait_for_function("clubData !== null")

        orders = await page.locator("#club-order .chip").all_inner_texts()
        assert orders == ["По рейтингу", "По алфавиту"]
        # Нажат тот, по которому список и пришёл
        assert await page.locator("#club-order .chip.on").inner_text() == "По рейтингу"

        levels = await page.locator("#club-level option").all_inner_texts()
        assert levels == ["любой", "4", "7"], "в отборе уровни, которых нет"
        await browser.close()


async def test_choosing_a_level_asks_the_server_from_the_first_page(server):
    """Выбрали уровень — спрашиваем с первой страницы и с отбором.

    Оставаться на третьей странице после отбора незачем: в урезанном
    списке её может не быть вовсе.
    """
    asked = []
    card = build_card(make_player(), TOKEN, viewer_id=42)
    body = a_rating(a_rated(42, "Тайлер", 4, 1100), a_rated(43, "Марла", 7, 1400))

    async def give(route):
        asked.append(route.request.url)
        await route.fulfill(
            status=200, content_type="application/json", body=json.dumps(body)
        )

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card)
        await page.route("**/api/club*", give)
        await page.locator("#tab-club").click()
        await page.wait_for_selector("#club-ladder:not(.hidden)")
        await pick_desk(page, "players")
        await page.wait_for_function("clubData !== null")

        await page.select_option("#club-level", "7")
        # Ответ подменён одним и тем же телом, так что нового от старого
        # по данным не отличить: ждём самого запроса, со стороны перехвата
        for _ in range(100):
            if any("level=7" in url for url in asked):
                break
            await page.wait_for_timeout(20)

        assert any("level=7" in url for url in asked), asked
        assert any("page=1&sort=rating&level=7" in url for url in asked), asked
        await browser.close()


async def test_the_alphabetical_list_says_why_there_are_no_places(server):
    """В переставленном списке мест нет, и записка об этом говорит.

    Без неё исчезновение мест читается как поломка экрана.
    """
    async with async_playwright() as pw:
        browser, page = await open_desk(
            pw, server,
            club=a_rating(
                a_rated(42, "Тайлер", 4, 1100), places=False,
            ),
        )
        await page.wait_for_function("clubData !== null")
        # Пришёл список по алфавиту: сервер сказал это в ответе
        await page.evaluate(
            "renderClub({...clubData, sort: 'name',"
            " fighters: clubData.fighters.map((o) => ({...o, place: 0}))})"
        )

        said = await page.locator("#club-note").inner_text()
        assert "без мест" in said and "ELO" in said
        assert await page.locator(".fighter-place").count() == 0
        await browser.close()


async def test_an_empty_level_is_not_an_empty_club(server):
    """«На этом уровне никого» и «в клубе никого» — разные новости."""
    async with async_playwright() as pw:
        browser, page = await open_desk(pw, server, club=a_rating())
        await page.wait_for_function("clubData !== null")

        assert "В клубе пока никого" in await page.locator("#club-note").inner_text()

        await page.evaluate("renderClub({...clubData, level: 9, total: 0})")
        said = await page.locator("#club-note").inner_text()
        assert "На этом уровне бойцов нет" in said
        assert "сними отбор" in said
        await browser.close()


# ---------- рейтинг недели ----------


async def test_the_weekly_rating_shows_place_fights_and_prize(server):
    """Строка недели: место, ник, уровень, ELO, бои и предварительный приз."""
    async with async_playwright() as pw:
        browser, page = await open_desk(
            pw, server, "ladder",
            ladder=ladder_state(
                ladder_rank(1, a_rated(43, "Марла", 7, 1400), fights=14),
                ladder_rank(2, a_rated(42, "Тайлер", 4, 1100), fights=10),
            ),
        )
        await page.wait_for_function("ladderData !== null")

        rows = page.locator("#ladder-list .fighter")
        assert await rows.count() == 2
        first = await rows.nth(0).inner_text()
        assert "1" in first and "Марла" in first and "[7]" in first
        assert "14 б." in first
        assert "400" in first, "награда за первое место"

        second = await rows.nth(1).inner_text()
        assert "Тайлер" in second and "10 б." in second and "375" in second
        # Своя строка подсвечена: её ищут глазами
        assert await page.locator("#ladder-list .fighter.me").count() == 1
        await browser.close()


async def test_the_weekly_rating_says_the_prize_is_preliminary(server):
    """Границы недели и подпись о предварительности — на экране."""
    async with async_playwright() as pw:
        browser, page = await open_desk(
            pw, server, "ladder",
            ladder=ladder_state(
                ladder_rank(1, a_rated(42, "Тайлер", 4, 1100)),
                mine=10, my_place=1,
            ),
        )
        await page.wait_for_function("ladderData !== null")

        assert "Неделя с" in await page.locator("#ladder-window").inner_text()
        said = await page.locator("#ladder-note").inner_text()
        assert "предварительная" in said and "воскресенье" in said
        # Своя строка: место и награда
        mine = await page.locator("#ladder-mine").inner_text()
        assert "на 1 месте" in mine and "400" in mine
        await browser.close()


async def test_a_fighter_below_the_threshold_sees_his_progress(server):
    """До порога вместо места — «7 из 10» и сколько боёв осталось."""
    async with async_playwright() as pw:
        browser, page = await open_desk(
            pw, server, "ladder", ladder=ladder_state(mine=7),
        )
        await page.wait_for_function("ladderData !== null")

        mine = await page.locator("#ladder-mine").inner_text()
        assert "7 из 10 PvP-боёв в Бойцовском клубе" in mine
        assert "осталось 3 боя" in mine
        assert "месте" not in mine, "места у непрошедшего нет"
        await browser.close()


async def test_an_empty_weekly_rating_says_so_in_words(server):
    """Пустой рейтинг подписан словами, а не пустотой."""
    async with async_playwright() as pw:
        browser, page = await open_desk(pw, server, "ladder", ladder=ladder_state())
        await page.wait_for_function("ladderData !== null")

        said = await page.locator("#ladder-note").inner_text()
        assert said == "Пока никто не провёл 10 PvP-боёв за эту неделю."
        assert await page.locator("#ladder-list .fighter").count() == 0
        # Кнопки «ещё раз» тут нет: перезагружать пустоту незачем
        assert await page.locator("#ladder-oops").is_hidden()
        await browser.close()


async def test_a_broken_weekly_rating_offers_to_try_again(server):
    """Оборванная загрузка — своя записка и кнопка, а не пустой список.

    Пустой рейтинг и не открывшийся рейтинг выглядели бы одинаково, не
    скажи мы словами, что случилось: в первом случае жать нечего, во
    втором — только и остаётся.
    """
    card = build_card(make_player(), TOKEN, viewer_id=42)
    tries = []

    async def give(route):
        tries.append(1)
        if len(tries) == 1:
            await route.fulfill(status=500, body="")
            return
        await route.fulfill(
            status=200, content_type="application/json",
            body=json.dumps(
                ladder_state(ladder_rank(1, a_rated(42, "Тайлер", 4, 1100)))
            ),
        )

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card)
        await page.route("**/api/ladder*", give)
        # Справочная открывается рейтингом — первый же запрос и
        # срывается, переключать для этого ничего не нужно
        await page.locator("#tab-club").click()
        await page.wait_for_selector("#ladder-oops:not(.hidden)")

        assert "не открылся" in await page.locator("#ladder-oops-note").inner_text()
        assert await page.locator("#ladder-list .fighter").count() == 0

        await page.locator("#ladder-again").click()
        await page.wait_for_function("ladderData !== null")
        assert await page.locator("#ladder-oops").is_hidden()
        assert await page.locator("#ladder-list .fighter").count() == 1
        await browser.close()


async def test_the_rating_says_what_came_for_the_last_week(server):
    """Награда приходит сама — и экран говорит, за что.

    Без этой строки лишние кредиты в кармане остались бы без
    объяснения: вручную награду никто не получает.
    """
    async with async_playwright() as pw:
        browser, page = await open_desk(
            pw, server, "ladder",
            ladder=ladder_state(
                mine=3,
                last={
                    "period": "2026-11-01",
                    "place": 3,
                    "prize": 350,
                    "rating": 1500,
                    "fights": 12,
                    "paid_at": 1,
                },
            ),
        )
        await page.wait_for_function("ladderData !== null")

        said = await page.locator("#ladder-paid").inner_text()
        assert "3 место" in said and "350" in said and "в кармане" in said
        await browser.close()


async def test_no_prize_for_the_week_shows_no_payout_line(server):
    """Не попал в призы — строки о прошлой неделе нет вовсе."""
    async with async_playwright() as pw:
        browser, page = await open_desk(pw, server, "ladder", ladder=ladder_state())
        await page.wait_for_function("ladderData !== null")
        assert await page.locator("#ladder-paid").is_hidden()
        await browser.close()


async def test_below_the_fiftieth_place_the_prize_is_a_dash(server):
    """За место ниже пятидесятого — прочерк, а не ноль.

    Ноль читается как «посчитали и вышло нисколько», а здесь не платят
    вовсе.
    """
    async with async_playwright() as pw:
        browser, page = await open_desk(
            pw, server, "ladder",
            ladder=ladder_state(
                ladder_rank(51, a_rated(42, "Тайлер", 4, 900)),
            ),
        )
        await page.wait_for_function("ladderData !== null")

        prize = page.locator("#ladder-list .ladder-prize")
        assert await prize.inner_text() == "—"
        assert "ladder-none" in (await prize.get_attribute("class"))
        await browser.close()


async def test_the_prize_table_hides_under_a_fold(server):
    """Призовая таблица под складкой: её смотрят один раз."""
    async with async_playwright() as pw:
        browser, page = await open_desk(pw, server, "ladder", ladder=ladder_state())
        await page.wait_for_function("ladderData !== null")

        assert await page.locator("#ladder-table").is_hidden()
        await page.locator("#ladder-prizes summary").click()
        rows = await page.locator("#ladder-table li").all_inner_texts()
        assert len(rows) == 7
        assert "1 место" in rows[0] and "400" in rows[0]
        assert "20–50 место" in rows[-1] and "50" in rows[-1]
        await browser.close()


async def test_the_weekly_rating_turns_pages_of_fifty(server):
    """Страницы по пятьдесят, а места — по всему рейтингу."""
    first = ladder_state(
        *[
            ladder_rank(one + 1, a_rated(100 + one, f"Первый {one + 1}", 5, 2000 - one))
            for one in range(50)
        ],
        total=55,
    )
    second = ladder_state(
        *[
            ladder_rank(51 + one, a_rated(200 + one, f"Второй {one + 1}", 5, 1900 - one))
            for one in range(5)
        ],
        offset=50, total=55,
    )
    pages = {1: first, 2: second}
    card = build_card(make_player(), TOKEN, viewer_id=42)

    async def give(route):
        number = int(route.request.url.split("page=")[-1].split("&")[0])
        await route.fulfill(
            status=200, content_type="application/json",
            body=json.dumps(pages.get(number, first)),
        )

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card)
        await page.route("**/api/ladder*", give)
        await page.locator("#tab-club").click()
        await page.wait_for_selector("#club-ladder:not(.hidden)")
        await pick_desk(page, "players")
        await page.locator("#club-sections .chip").get_by_text(
            DESK_TABS["ladder"], exact=True
        ).click()
        await page.wait_for_function("ladderData !== null")

        assert await page.locator("#ladder-pager:not(.hidden)").count() == 1
        assert "1–50 из 55" in await page.locator("#ladder-where").inner_text()
        assert await page.locator("#ladder-prev").is_disabled()

        await page.locator("#ladder-next").click()
        # Ждём отрисованную страницу, а не номер: номер страница ставит
        # до запроса, и по нему видно только, что о ней попросили
        await page.wait_for_function("ladderData && ladderData.offset === 50")
        assert "51–55 из 55" in await page.locator("#ladder-where").inner_text()
        # Место первой строки второй страницы — пятьдесят первое
        assert await page.locator(
            "#ladder-list .fighter-place"
        ).nth(0).inner_text() == "51"
        assert await page.locator("#ladder-next").is_disabled()
        await browser.close()


async def test_reopening_the_tab_asks_the_server_again(server):
    """Новое открытие рейтинга берёт свежие данные, а не вчерашние.

    Рейтинг меняется с каждым боем в городе: показать запомненный
    значило бы врать о местах и наградах.
    """
    card = build_card(make_player(), TOKEN, viewer_id=42)
    asked = []

    async def give(route):
        asked.append(1)
        await route.fulfill(
            status=200, content_type="application/json",
            body=json.dumps(ladder_state(mine=len(asked))),
        )

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card)
        await page.route("**/api/ladder*", give)
        await page.locator("#tab-club").click()
        # Справочная открывается рейтингом: первый запрос уходит сам
        await page.wait_for_function("ladderData !== null")
        assert len(asked) == 1
        chips = page.locator("#club-sections .chip")

        await chips.get_by_text(DESK_TABS["players"], exact=True).click()
        await page.wait_for_selector("#club-players:not(.hidden)")
        await chips.get_by_text(DESK_TABS["ladder"], exact=True).click()
        await page.wait_for_function("ladderData && ladderData.mine.fights === 2")
        assert len(asked) == 2
        await browser.close()


async def test_the_barman_sends_a_short_fighter_to_grow(server):
    """Глава кончилась раньше уровня: бармен зовёт расти, значка нет.

    Подходить к нему пока незачем, и восклицательный знак над стойкой
    был бы обманом — дела за ним нет.
    """
    player = make_player("bar")
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    # Первая глава сдана целиком, уровень всё ещё первый
    bar = bar_state(
        done=("ring", "pro", "bank", "policy", "looks_intro"), level=1
    )

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, bar=bar)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "tavern")
        await page.wait_for_selector("#tavern-body .shelf")

        assert await page.locator("#tavern-npc-mark").inner_text() == ""
        assert await page.locator("#tavern-npc-mark").is_hidden()
        # Разговор свёрнут: бармен сам не заговаривает, дела-то нет
        assert await page.locator("#tavern-body .talk").count() == 0
        assert "подрастёшь" in await page.locator(
            "#tavern-body .thing-note"
        ).inner_text()

        # Подошли сами — он говорит, до какого уровня расти
        await page.locator(".btn", has_text="Подойти к стойке").click()
        await page.wait_for_selector("#tavern-body .talk")
        said = await page.locator(".talk-text").inner_text()
        from bot.content.bartender import grow_up

        assert said == grow_up(2)
        await browser.close()


async def test_opening_a_move_card_tells_the_server(server, db):
    """Карточка приёма с условиями — событие для бармена.

    Войти в школу и прочитать условия изучения — разные дела, и у
    бармена задание про второе. Карточку рисует страница из уже
    приехавшего каталога, поэтому сама она сказать об этом иначе не
    может.
    """
    from bot.webapp.dojo import build_dojo
    from tests.test_dojo_school import student

    me = await student(db)
    await db.add_deeds(me.user_id, {"hit": 1200, "dodge": 80})
    body = await build_dojo(db, me, now_ts())
    card = build_card(me, TOKEN, viewer_id=me.user_id)
    seen = []

    async def catch(route):
        seen.append(json.loads(route.request.post_data or "{}"))
        await route.fulfill(
            status=200, content_type="application/json", body="{}"
        )

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, dojo=body)
        await page.route("**/api/seen", catch)
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "dojo")
        await page.wait_for_function("dojoData !== null")
        await page.locator("#dojo-tabs .chip", has_text="Обучение").click()
        await page.wait_for_selector(".dojo-line")

        # Пока карточку не открыли — серверу не говорили ничего
        assert seen == []
        await page.locator(".dojo-plus").first.click()
        await page.wait_for_selector("#sheet:not(.hidden)")
        for _ in range(100):
            if seen:
                break
            await page.wait_for_timeout(20)

        assert len(seen) == 1, seen
        assert seen[0]["catalog"] == "dojo"
        assert seen[0]["code"], "код приёма не доехал"
        await browser.close()


# ---------- сцена кулачного боя ----------


def ring_with_scene(mode="fist"):
    """Ринг, у бойцов которого есть папка образов — значит, будет сцена.

    В `ring_with_duel` её нарочно нет: там проверяют табло, и включать
    им сцену значило бы переписать два десятка чужих проверок. Здесь
    поле есть, и панель показывает сцену.
    """
    fights = ring_with_duel()
    fights["duel"]["mode"] = {"code": mode, "title": "бой", "emoji": "🥊"}
    lines = ("warrior", "assassin")
    for fighter, line in zip(fights["duel"]["fighters"], lines):
        fighter["class_code"] = line
        fighter["art_line"] = line
    return fights


async def open_scene(pw, server, fights, atlases=True):
    """Ринг со сценой. Атласы подменяем: до бакета из тестов не дотянуться."""
    asked: list[str] = []

    browser, page = await open_page(
        pw, server, build_card(make_player(), TOKEN, viewer_id=42), fights=fights
    )

    async def serve(route):
        asked.append(route.request.url)
        if atlases:
            await route.fulfill(status=200, content_type="image/png", body=PIXEL)
        else:
            # Так выглядит непришедшая картинка: сцена обязана отдать
            # панель назад, а не остаться пустым прямоугольником
            await route.abort()

    await page.route("**/combat/**", serve)
    await page.wait_for_selector("#hero:not(.hidden)")
    await page.evaluate("openClub()")
    await page.wait_for_selector("#club:not(.hidden)")
    await page.wait_for_function("() => fightsData !== null")
    return browser, page, asked


@pytest.mark.skipif(CHROMIUM is None, reason="chromium не найден")
@pytest.mark.asyncio
async def test_the_fist_duel_is_shown_as_a_scene_with_a_preloader(server):
    """Кулачный бой идёт сценой, и перед ней человек видит прогресс."""
    async with async_playwright() as pw:
        browser, page, asked = await open_scene(pw, server, ring_with_scene())

        await page.wait_for_selector(".fight-scene canvas.fight-canvas")
        # Прелоадер есть и уходит сам, когда критический путь приехал
        await page.wait_for_selector(".fight-veil")
        await page.wait_for_selector(".fight-veil.gone", timeout=10000)

        # Табло уступило место сцене, а не встало рядом
        assert await page.locator(".fight-board").count() == 0
        # Полотно размечено по фону, а не нулевое
        size = await page.evaluate(
            "() => { const c = document.querySelector('.fight-canvas');"
            " return [c.width, c.height]; }"
        )
        assert size[0] > 0 and size[1] > 0, size

        await browser.close()


@pytest.mark.skipif(CHROMIUM is None, reason="chromium не найден")
@pytest.mark.asyncio
async def test_the_scene_takes_only_the_two_fighters_graphics(server):
    """Грузятся образы участников и фон — не все четыре класса."""
    async with async_playwright() as pw:
        browser, page, asked = await open_scene(pw, server, ring_with_scene())
        await page.wait_for_selector(".fight-veil.gone", timeout=10000)

        base = await page.evaluate("() => document.body.dataset.combat")
        assert base, "страница не знает, откуда брать графику"
        for url in asked:
            assert url.startswith(base), f"адрес не от базы: {url}"
        # Образы бойцов этого боя — да, остальных классов — нет
        assert any("/warrior/" in url for url in asked), asked
        assert any("/assassin/" in url for url in asked), asked
        for stranger in ("/trickster/", "/tank/"):
            assert not any(stranger in url for url in asked), stranger
        assert any("background" in url for url in asked), asked
        # Увороты догружаются после открытия сцены, а не до
        assert any("dodge" in url for url in asked), asked

        # Каждый адрес подписан отпечатком своего манифеста. Атласы
        # лежат в бакете по неизменным путям и уже дважды менялись на
        # месте: без подписи вебвью отдаёт старую картинку, а разбирают
        # её по новым координатам — боец едет кусками
        for url in asked:
            assert re.search(r"\.webp\?v=\w+$", url), f"без подписи: {url}"
        marks = {re.search(r"v=(\w+)$", url).group(1) for url in asked}
        assert len(marks) >= 3, (
            f"у фона и у каждого бойца своя подпись, а не одна на всех: {marks}"
        )

        await browser.close()


@pytest.mark.skipif(CHROMIUM is None, reason="chromium не найден")
@pytest.mark.asyncio
async def test_the_board_comes_back_when_the_graphics_do_not(server):
    """Не приехала графика — человек видит табло, а не пустую сцену."""
    async with async_playwright() as pw:
        browser, page, asked = await open_scene(
            pw, server, ring_with_scene(), atlases=False
        )
        await page.wait_for_selector(".fight-board", timeout=10000)

        board = await page.locator(".fight-board").inner_text()
        assert "Растафарайчик" in board and "Марла" in board
        assert await page.locator(".fight-canvas").count() == 0

        await browser.close()


@pytest.mark.skipif(CHROMIUM is None, reason="chromium не найден")
@pytest.mark.asyncio
async def test_other_weapons_keep_the_board_until_they_are_drawn(server):
    """Сцена пока только для кулаков: у ножа и биты своих атласов нет."""
    async with async_playwright() as pw:
        browser, page, asked = await open_scene(
            pw, server, ring_with_scene(mode="knife")
        )
        await page.wait_for_selector(".fight-board")

        assert await page.locator(".fight-canvas").count() == 0
        assert not asked, f"графику боя качать было незачем: {asked}"

        await browser.close()


@pytest.mark.skipif(CHROMIUM is None, reason="chromium не найден")
@pytest.mark.asyncio
async def test_the_very_first_exchange_is_played_and_not_swallowed(server):
    """Первый удар боя — живой, и показать его обязаны.

    Сцена открывается по гонгу, когда журнал ещё пуст, и первый размен
    приходит уже ПОСЛЕ неё. Пока «сколько уже случилось» считалось при
    первом же ходе с событиями, этот ход и попадал в «уже случившееся»:
    его досматривали мгновенно, и первый удар боя не был виден никогда.
    """
    opening = ring_with_scene()
    opening["duel"]["log"] = []  # гонг прозвучал, бить ещё не успели

    async with async_playwright() as pw:
        browser, page, asked = await open_scene(pw, server, opening)
        await page.wait_for_selector(".fight-veil.gone", timeout=10000)
        assert await page.evaluate("() => fightShow.skip") == 0, (
            "до первого удара досматривать нечего"
        )

        # Первый размен приезжает обычным опросом
        first = ring_with_scene()
        await page.route("**/api/fights*", lambda route: route.fulfill(
            status=200, content_type="application/json", body=json.dumps(first)
        ))
        await page.evaluate("() => loadFights()")
        await page.wait_for_timeout(200)

        assert not await page.evaluate("() => fightShow.stage.done()"), (
            "размену есть что показать, а не доиграно мгновенно"
        )
        # И здоровье ещё не снято: удар впереди, а не позади
        before = first["duel"]["fighters"][1]["hp"]
        assert await page.evaluate("() => fightShow.stage.hp('right')") == before

        # А когда размен доиграет — снято, и ровно по серверу
        await page.wait_for_function(
            "() => fightShow.stage.done()", timeout=10000
        )
        told = first["duel"]["log"][-1]["hp_after"]
        rival = str(first["duel"]["fighters"][1]["user_id"])
        assert await page.evaluate("() => fightShow.stage.hp('right')") == (
            told[rival]
        )

        await browser.close()


@pytest.mark.skipif(CHROMIUM is None, reason="chromium не найден")
@pytest.mark.asyncio
async def test_the_answering_blow_does_not_land_before_it_is_shown(server):
    """Урон от ответного удара не выскакивает вперёд своей анимации.

    В ходу два удара: первый бьёт, второй отвечает. Опрос приносит
    здоровье ПОСЛЕ всего хода, с обоими ударами сразу. Пока сверка с
    опросом шла раньше подкладывания хода, раскадровке в тот миг было
    нечего доигрывать — она число принимала, и урон от ответа появлялся
    до того, как тот начался, а потом показывался второй раз, уже
    своей анимацией.
    """
    opening = ring_with_scene()
    opening["duel"]["log"] = []
    # До размена оба целы
    opening["duel"]["fighters"][0]["hp"] = 100
    opening["duel"]["fighters"][1]["hp"] = 95

    async with async_playwright() as pw:
        browser, page, asked = await open_scene(pw, server, opening)
        await page.wait_for_selector(".fight-veil.gone", timeout=10000)

        after = ring_with_scene()  # тот же ход: 42 бьёт, 43 отвечает критом
        await page.route("**/api/fights*", lambda route: route.fulfill(
            status=200, content_type="application/json", body=json.dumps(after)
        ))
        await page.evaluate("() => loadFights()")
        await page.wait_for_timeout(200)

        # Ответ ещё впереди: здоровье бьющего не тронуто
        assert await page.evaluate("() => fightShow.stage.hp('left')") == 100, (
            "урон от ответа показан раньше самого ответа"
        )
        # И числа над ним нет — иначе оно же всплывёт второй раз
        assert await page.evaluate("() => fightShow.stage.damage('left')") is None

        await page.wait_for_function(
            "() => fightShow.stage.done()", timeout=10000
        )
        told = after["duel"]["log"][-1]["hp_after"]
        mine = str(after["duel"]["fighters"][0]["user_id"])
        assert await page.evaluate("() => fightShow.stage.hp('left')") == (
            told[mine]
        ), "а когда ответ доиграл — снято, и по серверу"

        await browser.close()


@pytest.mark.skipif(CHROMIUM is None, reason="chromium не найден")
@pytest.mark.asyncio
async def test_healing_lifts_the_bar_in_the_scene(server):
    """Лечение случается мимо ударов — и сцена обязана его показать.

    Игрок жмёт приём на трёх очках здоровья. Удара при этом нет, и
    сцена, считающая полосу только по разменам, не двинула бы её вовсе:
    ровно это и случилось в бою. Здоровье из опроса — источник истины.
    """
    fights = ring_with_scene()
    fights["duel"]["fighters"][0]["hp"] = 3
    async with async_playwright() as pw:
        browser, page, asked = await open_scene(pw, server, fights)
        await page.wait_for_selector(".fight-veil.gone", timeout=10000)
        # Ждём, пока раскадровка доиграет разменом из журнала: до этого
        # она числам опроса верить не должна
        await page.wait_for_function(
            "() => fightShow && fightShow.stage && fightShow.stage.done()",
            timeout=10000,
        )

        before = await page.evaluate("() => fightShow.stage.hp('left')")

        # Лечение приходит обычным опросом, как в игре: сервер отдаёт
        # уже подлатанного бойца. Зовём sync не мы, а сама карточка —
        # иначе проверка доказывала бы только то, что метод существует
        healed = ring_with_scene()
        healed["duel"]["fighters"][0]["hp"] = before + 22
        await page.route("**/api/fights*", lambda route: route.fulfill(
            status=200, content_type="application/json", body=json.dumps(healed)
        ))
        await page.evaluate("() => loadFights()")
        await page.wait_for_timeout(300)

        after = await page.evaluate("() => fightShow.stage.hp('left')")
        shown = await page.evaluate("() => fightShow.stage.damage('left')")

        assert after == before + 22, (before, after)
        assert shown and shown["healing"], shown
        assert shown["damage"] == 22, shown

        await browser.close()


# ---------- стенд сцены боя ----------


async def open_bench(pw, srv):
    """Стенд в браузере с подменёнными атласами."""
    browser = await pw.chromium.launch(
        executable_path=CHROMIUM, args=["--no-proxy-server"]
    )
    page = await browser.new_page(viewport={"width": 430, "height": 1000})
    broke = []
    page.on("pageerror", lambda error: broke.append(str(error)))
    asked = []

    async def serve(route):
        asked.append(route.request.url)
        await route.fulfill(status=200, content_type="image/png", body=PIXEL)

    await page.route("**/combat/**", serve)
    await page.add_init_script(
        "window.Telegram = { WebApp: { initData: " + repr(make_init_data())
        + ", ready() {}, expand() {}, colorScheme: 'dark',"
        " onEvent() {} } };"
    )
    await page.goto(f"{srv.make_url('/scene')}")
    await page.wait_for_function(
        "() => document.querySelectorAll('#left-class option').length >= 4",
        timeout=10000,
    )
    return browser, page, asked, broke


@pytest.mark.skipif(CHROMIUM is None, reason="chromium не найден")
@pytest.mark.asyncio
async def test_every_ready_made_exchange_plays(server):
    """Готовые размены — для тех, кто движка не знает.

    Тестировщику не обязательно понимать, что у движка семь исходов и
    пять зон: он жмёт «Контрудар» и смотрит, похоже ли это на
    контрудар. Значит каждая кнопка обязана доиграть до конца, а не
    только заполнить форму.
    """
    async with async_playwright() as pw:
        browser, page, asked, broke = await open_bench(pw, server)

        names = await page.locator("#ready .bench-ready").all_inner_texts()
        assert len(names) >= 8, names
        for want in ("Удар", "Крит", "Блок", "Уворот", "Контрудар", "Нокаут"):
            assert want in names, (want, names)

        for name in names:
            # Сбрасываем раскадровку сами: иначе ожидание срабатывает на
            # предыдущем сценарии, который ещё стоит, и проверка
            # поздравляет себя с чужой работой
            await page.evaluate("() => { bench.stage = null; }")
            await page.click(f"#ready .bench-ready:text-is('{name}')")
            await page.wait_for_function(
                "() => bench.stage && bench.stage.length() > 0", timeout=10000
            )
            length = await page.evaluate("() => bench.stage.length()")
            assert length > 0, name
            # Форма показывает, из чего собран размен: кнопка не
            # чёрный ящик
            rows = await page.locator(".bench-strike").count()
            assert rows >= 1, name

        assert not broke, broke
        await browser.close()


@pytest.mark.skipif(CHROMIUM is None, reason="chromium не найден")
@pytest.mark.asyncio
async def test_the_knockout_scenario_puts_a_fighter_down(server):
    """«Нокаут» обязан валить: иначе кнопка врёт своим названием."""
    async with async_playwright() as pw:
        browser, page, asked, broke = await open_bench(pw, server)
        await page.evaluate("() => { bench.stage = null; }")
        await page.click("#ready .bench-ready:text-is('Нокаут')")
        await page.wait_for_function(
            "() => bench.stage && bench.stage.over()", timeout=10000
        )
        poses = await page.evaluate(
            """() => {
              const seen = new Set();
              for (let ms = 0; ms < bench.stage.length() + 500; ms += 20) {
                bench.stage.at(ms);
                seen.add(bench.stage.look('right', 6).row);
              }
              return [...seen];
            }"""
        )
        assert "ko" in poses, poses
        assert await page.evaluate("() => bench.stage.hp('right')") == 0
        await browser.close()


@pytest.mark.skipif(CHROMIUM is None, reason="chromium не найден")
@pytest.mark.asyncio
async def test_the_bench_plays_a_staged_exchange(server):
    """Стенд гоняет настоящий конвейер, а не свою копию сцены.

    Ход приходит от сервера, собранный движком; разбирает его тот же
    адаптер, рисует та же раскадровка. Поэтому увиденное на стенде —
    это ровно то, что увидит игрок, и ради этого стенд и заводился.
    """
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(
            executable_path=CHROMIUM, args=["--no-proxy-server"]
        )
        page = await browser.new_page(viewport={"width": 420, "height": 900})
        said = []
        page.on("pageerror", lambda error: said.append(str(error)))

        asked = []

        async def serve(route):
            asked.append(route.request.url)
            await route.fulfill(
                status=200, content_type="image/png", body=PIXEL
            )

        await page.route("**/combat/**", serve)
        # Настоящая подпись: стенд ходит на сервер той же дверью, что
        # и карточка, и без неё его отказ был бы честным
        signed = make_init_data()
        await page.add_init_script(
            'window.Telegram = { WebApp: { initData: ' + repr(signed)
            + ', ready() {}, expand() {},'
            ' HapticFeedback: { impactOccurred() {} } } };'
        )
        await page.goto(f"{server.make_url('/scene')}")

        # Справочники приехали от движка, а не выписаны в странице
        await page.wait_for_function(
            "() => document.querySelectorAll('#left-class option').length >= 4",
            timeout=10000,
        )
        # Ручной сбор свёрнут: он нужен не всем, и развёрнутым занимал
        # бы экран целиком, пряча сцену
        assert not await page.locator(".bench-hand").get_attribute("open")
        await page.click(".bench-hand > summary")

        zones = await page.locator(".bench-strike").first.locator(
            ".bench-zone option"
        ).count()
        assert zones == 5, zones

        # Задаём размен: слева бьют в голову, справа уходят в уворот
        rows = page.locator(".bench-strike")
        # Исход выбираем первым: у «не бил» зоны нет вовсе, и поле
        # заперто — порядок тут не придирка, а правило формы
        # Уворачивается защищающийся, поэтому «справа уходит» задаётся
        # ударом слева с исходом «уворот»
        await rows.nth(0).locator(".bench-outcome").select_option("hit")
        await rows.nth(0).locator(".bench-who").select_option("left")
        await rows.nth(0).locator(".bench-zone").select_option("head")
        await rows.nth(1).locator(".bench-outcome").select_option("dodge")
        await rows.nth(1).locator(".bench-who").select_option("left")
        await rows.nth(1).locator(".bench-zone").select_option("belly")

        await page.click("#play")
        await page.wait_for_selector(".fight-veil.gone", timeout=15000)
        await page.wait_for_function(
            "() => bench.stage && bench.stage.length() > 0", timeout=10000
        )

        # Графика поехала, и адреса подписаны отпечатком манифеста
        assert asked, "атласы не запрашивались"
        assert all(re.search(r"\.webp\?v=\w+$", url) for url in asked), asked

        # Уворот доехал до раскадровки. Ищем позу по всей ленте, а не
        # в наугад взятый миг: когда именно она выпадет — дело таймингов
        # манифеста, и зашивать их в проверку значит сторожить не то
        poses = await page.evaluate(
            """() => {
              const seen = new Set();
              for (let ms = 0; ms < bench.stage.length() + 500; ms += 20) {
                bench.stage.at(ms);
                seen.add(bench.stage.look('right', 6).set);
              }
              return [...seen];
            }"""
        )
        assert "dodge" in poses, poses
        # И удар по нему тоже отыгран
        assert "hit" in poses, poses

        # И судья сказал про ЭТОТ ход, а не отделался заглушкой:
        # в строках должны быть имена бойцов стенда
        lines = await page.locator(".bench-line").all_inner_texts()
        assert lines, "строк судьи нет вовсе"
        assert not any("промолчал" in text for text in lines), lines
        assert any("Слева" in text or "Справа" in text for text in lines), lines

        assert not said, said
        await browser.close()


# ---------- редизайн: нижняя панель и справочная ----------


async def open_desk_at(pw, server, width, **kwargs):
    """Справочная на заданной ширине экрана.

    Ширину меняем после открытия: общий `open_page` ставит своё окно,
    а заводить рядом второй способ поднимать страницу значит иметь две
    немного разные страницы и однажды проверять не ту.
    """
    browser, page = await open_page(
        pw, server, build_card(make_player(), TOKEN, viewer_id=42), **kwargs
    )
    await page.set_viewport_size({"width": width, "height": 780})
    await page.wait_for_selector("#hero:not(.hidden)")
    await page.locator("#tab-club").click()
    await page.wait_for_selector("#club-ladder:not(.hidden)")
    return browser, page


@pytest.mark.skipif(CHROMIUM is None, reason="chromium не найден")
@pytest.mark.asyncio
async def test_the_bottom_bar_keeps_its_tabs_and_marks_the_open_one(server):
    """Панель осталась собой: те же вкладки, тот же порядок.

    Редизайн был про вид, и проверка следит именно за этим: переименуй
    кто-нибудь вкладку или переставь местами — переходы в приложении
    перестанут вести туда, куда вели.
    """
    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, build_card(make_player(), TOKEN, viewer_id=42)
        )
        await page.wait_for_selector("#hero:not(.hidden)")

        ids = await page.evaluate(
            "() => [...document.querySelectorAll('#bar .bar-tab')].map(o => o.id)"
        )
        assert ids == ["tab-club", "tab-map", "tab-bag", "tab-hero"], ids
        labels = await page.locator("#bar .bar-label").all_inner_texts()
        assert labels == ["Клуб", "Карта", "Инвентарь", "Персонаж"], labels

        # Открытая вкладка помечена не только подсветкой: диктор её не
        # видит, и ему нужно слово
        assert await page.locator("#tab-hero").get_attribute("aria-current") == "page"
        assert await page.locator("#tab-club").get_attribute("aria-current") is None
        await page.locator("#tab-club").click()
        assert await page.locator("#tab-club").get_attribute("aria-current") == "page"
        assert await page.locator("#tab-hero").get_attribute("aria-current") is None
        await browser.close()


@pytest.mark.skipif(CHROMIUM is None, reason="chromium не найден")
@pytest.mark.asyncio
async def test_every_tab_is_big_enough_for_a_finger(server):
    """Сорок четыре на сорок четыре — и нажимается вся ячейка."""
    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, build_card(make_player(), TOKEN, viewer_id=42)
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        for tab in ("club", "map", "bag", "hero"):
            box = await page.locator("#tab-" + tab).bounding_box()
            assert box["height"] >= 44, (tab, box)
            assert box["width"] >= 44, (tab, box)
        await browser.close()


@pytest.mark.skipif(CHROMIUM is None, reason="chromium не найден")
@pytest.mark.asyncio
async def test_the_bar_never_covers_the_last_line_of_a_screen(server):
    """Нижний отступ страницы не меньше настоящей высоты панели.

    Высоту меряет сам код и кладёт в `--bar-h`: подобранное руками
    число однажды разойдётся с панелью — подпись станет крупнее, —
    и последняя строка списка уедет под неё.
    """
    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, build_card(make_player(), TOKEN, viewer_id=42)
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        high = await page.evaluate(
            "() => document.getElementById('bar').getBoundingClientRect().height"
        )
        under = await page.evaluate(
            "() => parseFloat(getComputedStyle(document.body).paddingBottom)"
        )
        assert high > 0, "панель не показалась"
        assert under >= high, f"панель {high} накроет контент: отступ {under}"
        await browser.close()


@pytest.mark.skipif(CHROMIUM is None, reason="chromium не найден")
@pytest.mark.asyncio
@pytest.mark.parametrize("width", [320, 375, 430])
async def test_the_desk_fits_the_narrowest_phone(server, width):
    """Три вкладки в одну строку, без переноса и бокового скролла."""
    async with async_playwright() as pw:
        browser, page = await open_desk_at(
            pw, server, width, ladder=ladder_state(), club=a_rating()
        )
        chips = page.locator("#club-sections .chip")
        assert await chips.count() == 3

        # Одна строка: верхние края всех трёх совпадают
        tops = []
        for number in range(3):
            box = await chips.nth(number).bounding_box()
            tops.append(round(box["y"]))
        assert len(set(tops)) == 1, f"вкладки перенеслись: {tops}"

        # И вся страница не шире экрана
        wide = await page.evaluate(
            "() => document.documentElement.scrollWidth"
        )
        assert wide <= width, f"боковой скролл: {wide} при {width}"

        # Названия целые: «Рейтинг нед…» — это не уместившаяся вкладка,
        # а обрезанная. Многоточие прячет разницу между «влезло» и
        # «не влезло», и на глаз в прогоне её не видно
        cut = await page.evaluate(
            "() => [...document.querySelectorAll('#club-sections .chip')]"
            ".map(o => [o.textContent, o.scrollWidth, o.clientWidth])"
        )
        for name, want, got in cut:
            assert want <= got + 1, f"«{name}» обрезано при {width}: {want} > {got}"
        await browser.close()


# Насколько надпись отличается от того, что под ней: отношение
# яркостей по WCAG. Считаем в браузере, потому что фон у выбранного
# раздела свой не всегда — прозрачную плашку видно насквозь, и
# настоящая подложка лежит выше по дереву
DESK_INK = """
() => {
  function rgb(text) { return text.match(/[\\d.]+/g).map(Number).slice(0, 3); }
  function lum(colour) {
    const parts = colour.map(v => {
      v /= 255;
      return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4);
    });
    return 0.2126 * parts[0] + 0.7152 * parts[1] + 0.0722 * parts[2];
  }
  function behind(node) {
    for (let box = node; box; box = box.parentElement) {
      const back = getComputedStyle(box).backgroundColor;
      const parts = back.match(/[\\d.]+/g);
      if (parts && (parts.length < 4 || Number(parts[3]) > 0.5)) return rgb(back);
    }
    return [255, 255, 255];
  }
  const chip = document.querySelector(SELECTOR);
  const ink = lum(rgb(getComputedStyle(chip).color));
  const back = lum(behind(chip));
  const hi = Math.max(ink, back);
  const lo = Math.min(ink, back);
  return (hi + 0.05) / (lo + 0.05);
}
"""


@pytest.mark.skipif(CHROMIUM is None, reason="chromium не найден")
@pytest.mark.asyncio
@pytest.mark.parametrize("dark", [False, True])
async def test_the_open_section_stays_readable_in_both_themes(server, dark):
    """Выбранный раздел читается и на тёмной теме, и на светлой.

    Выбранная вкладка красится отдельно от остальных пузырей, и
    общий `.chip.on` подсовывает ей белый текст под свою заливку.
    Заливку дорожка у него забирает — и на светлой теме надпись
    становится белой на белом: раздел открыт, а подписи не видно.
    Порог 4.5 — требование WCAG к обычному тексту.
    """
    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, build_card(make_player(), TOKEN, viewer_id=42),
            ladder=ladder_state(), club=a_rating(),
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        if dark:
            await page.evaluate("() => document.body.classList.add('dark')")
        await page.locator("#tab-club").click()
        await page.wait_for_selector("#club-ladder:not(.hidden)")
        тема = "тёмная" if dark else "светлая"
        for section in ("ladder", "players", "stats"):
            if section != "ladder":
                await pick_desk(page, section)
            ratio = await page.evaluate(
                DESK_INK.replace("SELECTOR", "'#club-sections .chip.on'")
            )
            assert ratio >= 4.5, f"{тема}, {section}: контраст {ratio:.2f}"
        await browser.close()


@pytest.mark.skipif(CHROMIUM is None, reason="chromium не найден")
@pytest.mark.asyncio
@pytest.mark.parametrize("width", [320, 375, 430])
async def test_the_bottom_bar_fits_every_phone(server, width):
    """Четыре вкладки в строку, подписи целые, значки не обрезаны."""
    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, build_card(make_player(), TOKEN, viewer_id=42)
        )
        await page.set_viewport_size({"width": width, "height": 780})
        await page.wait_for_selector("#hero:not(.hidden)")

        tops = []
        for tab in ("club", "map", "bag", "hero"):
            box = await page.locator("#tab-" + tab).bounding_box()
            tops.append(round(box["y"]))
        assert len(set(tops)) == 1, f"панель перенеслась при {width}: {tops}"

        # Подпись целиком и в одну строку. Меряем двумя способами
        # сразу: подписи стоят `nowrap` с многоточием, и не влезшая
        # ложится не второй строкой, а обрезком с «…» — ширина это
        # ловит, а число строк ловит перенос, если `nowrap` однажды
        # снимут
        rows = await page.evaluate(
            "() => [...document.querySelectorAll('#bar .bar-label')].map(o => {"
            "  const cut = document.createRange();"
            "  cut.selectNodeContents(o);"
            "  return [o.textContent, cut.getClientRects().length,"
            "          o.scrollWidth, o.clientWidth];"
            "})"
        )
        for name, lines, want, got in rows:
            assert lines == 1, f"«{name}» в две строки при {width}"
            assert want <= got + 1, f"«{name}» обрезана при {width}: {want} > {got}"

        # Значок виден целиком: своего размера и внутри своей ячейки
        for tab in ("club", "map", "bag", "hero"):
            cell = await page.locator("#tab-" + tab).bounding_box()
            sign = await page.locator(f"#tab-{tab} .bar-icon").bounding_box()
            assert sign["width"] >= 20 and sign["height"] >= 20, (tab, sign)
            assert sign["x"] >= cell["x"] - 0.5, (tab, sign, cell)
            assert sign["x"] + sign["width"] <= cell["x"] + cell["width"] + 0.5

        wide = await page.evaluate("() => document.documentElement.scrollWidth")
        assert wide <= width, f"боковой скролл: {wide} при {width}"
        await browser.close()


FOUR_RANKS = (
    ladder_rank(1, a_rated(43, "Марла", 7, 1480), fights=14),
    ladder_rank(2, a_rated(44, "Тайлер", 5, 1390), fights=13),
    ladder_rank(3, a_rated(45, "Боб", 6, 1320), fights=12),
    ladder_rank(4, a_rated(46, "Анджела", 4, 1270), fights=11),
)


@pytest.mark.skipif(CHROMIUM is None, reason="chromium не найден")
@pytest.mark.asyncio
async def test_the_top_three_wear_their_medals(server):
    """Призёрам — нарисованная медаль вместо номера, четвёртому номер.

    Медаль встаёт НА место цифры, а не рядом с ней: колонка места одна
    на весь список, и значок сбоку развалил бы столбец имён ровно на
    тройке, которую смотрят первой. Первая медаль крупнее второй и
    третьей, а эти две — одного размера.
    """
    async with async_playwright() as pw:
        browser, page = await open_desk_at(
            pw, server, 375, images=True,
            ladder=ladder_state(*FOUR_RANKS), club=a_rating(),
        )
        await page.wait_for_selector(".ladder-row .rank-pic")
        pics = page.locator(".ladder-row .rank-pic")
        assert await pics.count() == 3, "медаль досталась кому-то четвёртому"

        # Четвёртое место — по-прежнему номер
        fourth = page.locator(".ladder-row .fighter-place").nth(3)
        assert (await fourth.inner_text()).strip() == "4"
        assert await fourth.locator("img").count() == 0

        # Медали декоративны: место уже сказано рамкой и порядком строк,
        # и второй раз диктору его читать незачем
        assert await pics.first.get_attribute("alt") == ""

        # И берутся они из бакета, а не из статики приложения: адрес
        # приходит в разметке, и подменённый пиксель в тестах скрыл бы
        # подмену самого адреса
        from bot.game.art import REDESIGN

        where = await pics.first.get_attribute("src")
        assert where == REDESIGN + "/rank_1.webp", where

        sizes = []
        for number in range(3):
            box = await pics.nth(number).bounding_box()
            sizes.append(round(box["width"]))
        assert sizes[0] > sizes[1], f"первое место не крупнее: {sizes}"
        assert sizes[1] == sizes[2], f"второе и третье разного размера: {sizes}"
        await browser.close()


@pytest.mark.skipif(CHROMIUM is None, reason="chromium не найден")
@pytest.mark.asyncio
async def test_a_medal_never_eats_the_name_it_belongs_to(server):
    """На самом узком экране медаль ужимается, а имя остаётся именем.

    Макетный размер медали — под полноразмерный телефон. На трёхстах
    двадцати тот же размер съедал строку призёра до первой буквы с
    многоточием, и рейтинг переставал отвечать на свой единственный
    вопрос: кто там наверху.
    """
    async with async_playwright() as pw:
        browser, page = await open_desk_at(
            pw, server, 320, images=True,
            ladder=ladder_state(*FOUR_RANKS), club=a_rating(),
        )
        await page.wait_for_selector(".ladder-row .rank-pic")
        room = await page.locator(
            ".ladder-row .fighter-name"
        ).first.bounding_box()
        assert room["width"] >= 40, f"имени призёра осталось {room['width']}"
        await browser.close()


@pytest.mark.skipif(CHROMIUM is None, reason="chromium не найден")
@pytest.mark.asyncio
async def test_a_rating_without_medals_still_counts_from_one(server):
    """Медали не приехали — в строках обычные номера, и всё работает.

    Запасной вариант тут не эмодзи, а именно номер: медаль заменяет
    его собой, и если заменить нечем, список обязан остаться списком с
    местами, а строка — открывать карточку.
    """
    async with async_playwright() as pw:
        browser, page = await open_desk_at(
            pw, server, 375, images=True, broken="**/ui/redesign/*/rank_*.webp",
            ladder=ladder_state(*FOUR_RANKS), club=a_rating(),
        )
        await page.wait_for_selector(".ladder-row")
        places = await page.locator(".ladder-row .fighter-place").all_inner_texts()
        assert [one.strip() for one in places] == ["1", "2", "3", "4"], places
        assert await page.locator(".ladder-row .rank-pic").count() == 0

        # Колонка места не разъехалась: без картинок она у всех одна
        wide = []
        for number in range(4):
            box = await page.locator(
                ".ladder-row .fighter-place"
            ).nth(number).bounding_box()
            wide.append(round(box["width"]))
        assert len(set(wide)) == 1, f"колонка места разъехалась: {wide}"

        await page.locator(".ladder-row").first.click()
        await page.wait_for_selector(".sheet-doll")
        await browser.close()


@pytest.mark.skipif(CHROMIUM is None, reason="chromium не найден")
@pytest.mark.asyncio
async def test_the_desk_keeps_nothing_above_its_menu(server):
    """Над меню справочной только подложка — ни шапки, ни заголовка.

    Заголовок на подложке был бы вторым: логотип нарисован в самой
    картинке. А в здании клуба всё наоборот — там шапка нужна, в ней
    живёт кнопка на карту, и её редизайн справочной не трогает.
    """
    async with async_playwright() as pw:
        # Список игроков непустой нарочно: счётчик «N бойцов» живёт в
        # шапке, и с пустым списком шапка сама по себе нулевой высоты —
        # спрятана она или нет, со стороны не видно
        browser, page = await open_desk_at(
            pw, server, 375, images=True,
            ladder=ladder_state(*FOUR_RANKS),
            club=a_rating(a_rated(43, "Марла", 7, 1480)),
        )
        head = page.locator("#club-head")
        assert await head.evaluate("o => o.classList.contains('hidden')")
        assert await head.is_hidden()
        assert await page.locator("#club-title").is_hidden()
        await page.wait_for_selector("#club-top:not(.hidden)")

        # Подложка лежит над меню, а не под ним
        top = await page.locator("#club-top").bounding_box()
        menu = await page.locator("#club-sections").bounding_box()
        assert top["y"] + top["height"] <= menu["y"] + 1, (top, menu)

        # В здании клуба шапка и заголовок на месте, подложки нет
        await page.evaluate("openClub()")
        await page.wait_for_selector("#club-fights:not(.hidden)")
        assert await page.locator("#club-head").is_visible()
        assert await page.locator("#club-title").is_visible()
        assert await page.locator("#club-top").is_hidden()
        await browser.close()


@pytest.mark.skipif(CHROMIUM is None, reason="chromium не найден")
@pytest.mark.asyncio
async def test_a_desk_without_its_backdrop_opens_all_the_same(server):
    """Подложка не приехала — над меню просто ничего, и это рабочий вид."""
    async with async_playwright() as pw:
        browser, page = await open_desk_at(
            pw, server, 375, images=True,
            broken="**/ui/redesign/*/club_header.webp",
            ladder=ladder_state(*FOUR_RANKS), club=a_rating(),
        )
        assert await page.locator("#club-top").is_hidden(), "пустая рамка над меню"
        assert await page.locator(".ladder-row").count() == 4
        await browser.close()


@pytest.mark.skipif(CHROMIUM is None, reason="chromium не найден")
@pytest.mark.asyncio
async def test_the_four_icons_in_the_repository_really_draw(server):
    """Четыре файла из статики открываются браузером и встают в панель.

    Эмодзи остаётся запасным значком, и в этом его беда: положи кто
    угодно битый или пустой webp — панель молча вернётся к эмодзи, и
    прогон останется зелёным. Поэтому здесь картинки берутся не
    пикселем-подменой, а настоящие, из репозитория, и у каждой
    спрашивается её собственная ширина: у незагрузившейся она ноль.
    """
    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, build_card(make_player(), TOKEN, viewer_id=42),
            real="**/static/nav/*.webp",
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        for tab in ("club", "map", "bag", "hero"):
            # Пять секунд, а не тридцать по умолчанию: файл лежит на
            # этой же машине, и ждать его полминуты незачем — а
            # сломанный файл иначе держит прогон на пустом месте
            try:
                await page.wait_for_selector(
                    f"#tab-{tab} .bar-icon img.bar-pic", timeout=5000
                )
            except Exception:
                raise AssertionError(f"значок «{tab}» не открылся браузером")
            size = await page.locator(f"#tab-{tab} .bar-pic").evaluate(
                "o => [o.naturalWidth, o.naturalHeight]"
            )
            assert size[0] > 0 and size[1] > 0, (tab, size)
            # Квадрат: `contain` не обрежет, но вытянутый значок рядом с
            # тремя квадратными виден сразу
            assert size[0] == size[1], (tab, size)
        await browser.close()


@pytest.mark.skipif(CHROMIUM is None, reason="chromium не найден")
@pytest.mark.asyncio
async def test_a_missing_icon_leaves_its_tab_working(server):
    """Пропавший значок не ломает вкладку: на его месте остаётся смайл.

    Значки лежат в статике, но сеть бывает медленной, а файл —
    недоложенным. Вкладка от этого не должна ни опустеть, ни перестать
    нажиматься: смайл в разметке и есть запасной значок, картинка
    заменяет его только после того, как действительно загрузилась.
    """
    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, build_card(make_player(), TOKEN, viewer_id=42),
            images=True, broken="**/static/nav/bag.webp",
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        # Соседям картинка досталась — значит, подмена вообще работает
        for tab in ("club", "map", "hero"):
            await page.wait_for_selector(f"#tab-{tab} .bar-icon img.bar-pic")

        slot = page.locator("#tab-bag .bar-icon")
        assert await slot.locator("img").count() == 0, "картинки нет, а она есть"
        assert (await slot.inner_text()).strip() == "🎒"

        # И вкладка по-прежнему открывает инвентарь
        await page.locator("#tab-bag").click()
        await page.wait_for_selector("#bag:not(.hidden)")
        await browser.close()


@pytest.mark.skipif(CHROMIUM is None, reason="chromium не найден")
@pytest.mark.asyncio
@pytest.mark.parametrize("dark", [False, True])
async def test_the_open_section_of_the_character_stays_readable(server, dark):
    """Разделы персонажа — тот же переключатель, и та же ловушка.

    Дорожка забирает у выбранной кнопки заливку, а белый цвет текста
    от прежней заливки остаётся: на светлой теме надпись становится
    белой на белом. Ровно это уже случилось в справочной, и здесь
    переключатель сделан по её образцу — значит, и проверяется так же.
    """
    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, build_card(make_player(), TOKEN, viewer_id=42)
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        if dark:
            await page.evaluate("() => document.body.classList.add('dark')")
        ratio = await page.evaluate(
            DESK_INK.replace("SELECTOR", "'#hero-tabs .hero-act.on'")
        )
        assert ratio >= 4.5, f"{'тёмная' if dark else 'светлая'}: {ratio:.2f}"
        await browser.close()


@pytest.mark.skipif(CHROMIUM is None, reason="chromium не найден")
@pytest.mark.asyncio
async def test_the_character_sections_stay_two_by_two(server):
    """Четыре раздела — два этажа по две, как и было.

    «Характеристики» в четверть телефона не влезают и обрезаются
    многоточием, поэтому четыре в ряд не ставятся. Переключатель
    сменил вид, расположение осталось прежним.
    """
    player = make_player()
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    # Четвёртая кнопка — «Награды», и она есть только тогда, когда есть
    # что показать в календаре: без него разделов три, и складывать
    # нечего
    card["daily"] = daily_state(days=2, waiting=False, fresh=False)

    async with async_playwright() as pw:
        browser, page = await open_page(pw, server, card, build_shop(player))
        await page.set_viewport_size({"width": 375, "height": 780})
        await page.wait_for_selector("#hero-tabs .hero-act")
        acts = page.locator("#hero-tabs .hero-act")
        assert await acts.count() == 4, await acts.all_inner_texts()

        tops = []
        for number in range(4):
            box = await acts.nth(number).bounding_box()
            tops.append(round(box["y"]))
        assert len(set(tops)) == 2, f"этажей не два: {tops}"
        assert tops[0] == tops[1] and tops[2] == tops[3], tops

        # И ни одно слово не обрублено
        cut = await page.evaluate(
            "() => [...document.querySelectorAll('#hero-tabs .hero-act-text')]"
            ".map(o => [o.textContent, o.scrollWidth, o.clientWidth])"
        )
        for name, want, got in cut:
            assert want <= got + 1, f"«{name}» обрезано: {want} > {got}"
        await browser.close()


@pytest.mark.skipif(CHROMIUM is None, reason="chromium не найден")
@pytest.mark.asyncio
async def test_the_experience_bar_runs_in_the_cold_colours(server):
    """Шкала опыта залита холодным, а не оранжевым.

    Цвет тут не украшение: голубым с фиолетовым в апе горит всё, что
    значит «это твоё, это сейчас» — открытая вкладка панели, выбранный
    раздел. Оранжевая шкала посреди этого читалась как чужая.
    """
    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, build_card(make_player(), TOKEN, viewer_id=42)
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await page.evaluate("() => document.body.classList.add('dark')")
        # Заливку ждём «прикреплённой», а не видимой: на нулевом опыте
        # её ширина ноль, и видимой она не станет никогда
        await page.wait_for_selector(".xp-fill", state="attached")

        paint = await page.locator(".xp-fill").evaluate(
            "o => getComputedStyle(o).backgroundImage"
        )
        stops = re.findall(r"rgb\((\d+), (\d+), (\d+)\)", paint)
        assert len(stops) >= 2, paint
        for red, green, blue in stops:
            red, green, blue = int(red), int(green), int(blue)
            assert blue - red >= 40, f"не холодный: rgb({red}, {green}, {blue})"
        await browser.close()


@pytest.mark.skipif(CHROMIUM is None, reason="chromium не найден")
@pytest.mark.asyncio
async def test_the_desk_opens_on_the_weekly_rating(server):
    """Рейтинг недели первым и открывается сразу."""
    async with async_playwright() as pw:
        browser, page = await open_desk_at(
            pw, server, 375, ladder=ladder_state(), club=a_rating()
        )
        names = await page.locator("#club-sections .chip").all_inner_texts()
        assert names == [
            DESK_TABS["ladder"], DESK_TABS["players"], DESK_TABS["stats"]
        ], names
        assert await page.locator("#club-ladder").is_visible()
        assert await page.locator("#club-players").is_hidden()
        await browser.close()


@pytest.mark.skipif(CHROMIUM is None, reason="chromium не найден")
@pytest.mark.asyncio
async def test_a_whole_row_opens_the_fighter_card(server):
    """Строка целиком — кнопка, и отдельного значка в ней нет.

    Две цели на одной строке заставляли целиться, а на телефоне это
    проигрышная игра.
    """
    async with async_playwright() as pw:
        browser, page = await open_desk_at(
            pw, server, 375,
            ladder=ladder_state(
                ladder_rank(1, a_rated(43, "Марла", 7, 1400), fights=14),
                ladder_rank(2, a_rated(42, "Тайлер", 4, 1100), fights=10),
            ),
            club=a_rating(),
        )
        await page.wait_for_selector("#ladder-list .fighter")
        row = page.locator("#ladder-list .fighter").first
        assert await row.evaluate("one => one.tagName") == "BUTTON"
        assert await row.locator(".fighter-info").count() == 0
        said = await row.get_attribute("aria-label")
        assert said and "Карточка бойца" in said, said

        await row.click()
        await page.wait_for_selector(".sheet-doll")
        await browser.close()


# ---------- заявка Тренера на ринге ----------


def trainer_call(open_now: bool = True) -> dict:
    """Ринг, на котором висит одна заявка — от Тренера."""
    ring = json.loads(json.dumps(EMPTY_RING))
    ring["training"] = [
        {
            "id": -1,
            "npc": True,
            "mode": {"code": "fist", "title": "кулачный бой", "emoji": "🥊"},
            "mine": False,
            "personal": False,
            "in_app": True,
            "open": open_now,
            "note": (
                "Твой учитель, который поможет набраться опыта."
                if open_now
                else "Твой учитель сейчас занят. Загляни позже."
            ),
            "challenger": {
                "user_id": -1, "name": "Тренер", "level": 5,
                "emoji": "🥋", "fclass": "Воин",
            },
        }
    ]
    return ring


FIGHTER_FACE = "https://example.invalid/npc_recruits/npc_male_07.png"


def a_fighter_card() -> dict:
    """Карточка бойца отряда так, как её отдаёт сервер хозяину."""
    npc = make_player()
    npc.user_id = -101
    npc.nickname = "Громила"
    npc.class_code = "tank"
    card = build_card(npc, TOKEN, viewer_id=-101)
    card["avatar"] = dict(
        card["avatar"], url=FIGHTER_FACE, look="", look_title="Танк", photo=False
    )
    card.update(
        {"squad": True, "stars": 2, "face": FIGHTER_FACE, "state": "free",
         "state_text": "Свободен", "in_party": False}
    )
    return card


def spar_call(npc_id: int = -101) -> dict:
    """Ринг, на котором зовёт драться свой боец, а не живой игрок."""
    ring = json.loads(json.dumps(EMPTY_RING))
    ring["training"] = [
        {
            "id": -npc_id,
            "npc": True,
            "spar": npc_id,
            "mode": {"code": "fist", "title": "кулачный бой", "emoji": "🥊"},
            "mine": False,
            "personal": False,
            "in_app": True,
            "open": True,
            "note": "Твой боец. Опыт идёт обоим.",
            "mirror": False,
            "challenger": {
                "user_id": npc_id, "name": "Громила", "level": 4,
                "emoji": "🛡", "fclass": "Танк",
            },
        }
    ]
    return ring


async def test_the_club_opens_your_fighter_like_the_squad_does(server):
    """Значок ℹ️ в клубе открывает ту же всплывашку, что раздел «Отряд».

    Своего бойца зовут на ринг из клуба, а смотрят в отряде — и
    смотреть он должен одинаково: то же лицо в рамке, те же звёзды, то
    же место службы. Прежде в клубе в рамке стоял классовый аватар, и
    купленный боец оказывался в ней другим человеком.
    """
    fighter = a_fighter_card()

    async with async_playwright() as pw:
        browser, page = await open_training(pw, server, spar_call())

        async def card_of(route):
            await route.fulfill(
                status=200, content_type="application/json",
                body=json.dumps(fighter),
            )

        await page.route("**/api/card*", card_of)
        # Лицу нужен ответ: иначе картинка падает, и рамка честно
        # показывает значок вместо неё — проверять было бы нечего
        await page.route(IMAGES, lambda route: route.fulfill(
            status=200, content_type="image/png", body=PIXEL
        ))
        await page.locator("#training-body .fighter-info").click()
        await page.wait_for_selector(".sheet-doll")

        # Лицо в рамке — то, с которым бойца наняли
        assert await page.locator(".sheet-doll .avatar img").get_attribute(
            "src"
        ) == FIGHTER_FACE
        # Подпись как в отряде: звёзды у имени, место службы под ним
        assert "⭐⭐" in await page.locator("#sheet-title").inner_text()
        assert "Свободен" in await page.locator("#sheet-note").inner_text()
        await browser.close()


async def test_the_fighters_bar_says_nothing_about_upgrades(server):
    """В шкале бойца нет ни засечек апгрейдов, ни счёта «0 / 3».

    Апгрейд — это очко, которое игрок вкладывает сам. У бойца такой
    руки нет: характеристики ему считает уровень, и очков в запасе у
    него не бывает. Засечки обещали бы то, чего не будет, а подпись
    гнала бы хозяина к апгрейду, которого нет.
    """
    async with async_playwright() as pw:
        browser, page = await open_training(pw, server, spar_call())

        async def card_of(route):
            await route.fulfill(
                status=200, content_type="application/json",
                body=json.dumps(a_fighter_card()),
            )

        await page.route("**/api/card*", card_of)
        await page.locator("#training-body .fighter-info").click()
        await page.wait_for_selector(".sheet-doll")

        bar = page.locator(".sheet-hero .xp")
        assert await bar.locator(".xp-mark-up").count() == 0
        # Знак самого уровня на месте: уровни боец берёт
        assert await bar.locator(".xp-mark-level").count() == 1
        assert "АПГРЕЙД" not in await bar.locator(".xp-head").inner_text()
        assert "До следующего уровня" in await bar.locator(".xp-next").inner_text()
        await browser.close()


async def test_the_trainer_stands_in_the_ring_list_and_takes_the_fight(server):
    """Заявка Тренера читается как чужой вызов, а кнопка ведёт на урок."""
    sent = []

    async with async_playwright() as pw:
        browser, page = await open_training(pw, server, trainer_call())

        body = await page.locator("#training-body").inner_text()
        assert "Тренер [5]" in body, body
        assert "кулачный бой" in body
        # Подпись про учителя, а не про занятость: Тренер свободен
        assert "учитель" in await page.locator(".fight-note").inner_text()

        async def catch(route):
            sent.append(route.request.post_data_json)
            await route.fulfill(
                status=200, content_type="application/json",
                body=json.dumps(ring_with_duel()),
            )

        await page.route("**/api/fight", catch)
        await page.get_by_role("button", name="Принять вызов").click()
        await page.wait_for_selector(".fight-round")

        assert sent == [{"action": "lesson"}], sent
        await browser.close()


async def test_a_busy_trainer_keeps_his_row_with_the_button_dead(server):
    """Занят — строка на месте, под ней причина, кнопка не нажимается."""
    async with async_playwright() as pw:
        browser, page = await open_training(
            pw, server, trainer_call(open_now=False)
        )

        body = await page.locator("#training-body").inner_text()
        assert "Тренер [5]" in body, body
        assert "занят" in await page.locator(".fight-note").inner_text()
        assert await page.get_by_role("button", name="Принять вызов").is_disabled()
        await browser.close()


async def test_the_work_button_hangs_on_the_view_of_the_house(server):
    """Кнопка работы стоит поверх вида изнутри, в правом верхнем углу.

    Это кнопка про сам дом, а не про экран, и место ей на картинке дома.
    «Рейд» при этом остаётся под картинкой, в шапке: два дела одного
    дома не должны слипаться в один угол.
    """
    me = make_player("fight_club")
    card = build_card(me, TOKEN, viewer_id=42)
    assert card["place"]["interior"], "у клуба нет вида изнутри — проверять нечего"
    card["work"] = {"here": True, "on_shift": False, "code": "fight_host"}

    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, images=True, ladder=ladder_state(), club=a_rating(),
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        # Сперва справочная: вида изнутри там нет, и кнопки тоже
        await page.locator("#tab-club").click()
        await page.wait_for_selector("#club-ladder:not(.hidden)")
        assert await page.locator("#club-interior").is_hidden()
        assert await page.locator("#club .work-entry").count() == 0

        # Теперь здание: картинка появляется — и кнопка переезжает на неё.
        # Это разные отрисовки, и порядок их не гарантирован: кнопку
        # рисует вкладка, а картинку — карточка дома
        await page.evaluate("openClub()")
        await page.wait_for_selector("#club-fights:not(.hidden)")
        await page.wait_for_selector("#club-interior:not(.hidden)")

        entry = page.locator("#club-interior .work-entry")
        assert await entry.count() == 1, "кнопки на виде изнутри нет"
        assert await entry.inner_text() == "💼 Работа"
        # В шапке её больше нет: место одно, а не два
        assert await page.locator("#club .screen-head .work-entry").count() == 0

        # Угол именно правый верхний, и кнопка лежит внутри картинки
        box = await entry.bounding_box()
        art = await page.locator("#club-interior").bounding_box()
        assert box["y"] < art["y"] + art["height"] / 2, "кнопка уехала вниз"
        assert box["x"] > art["x"] + art["width"] / 2, "кнопка уехала влево"
        assert box["y"] >= art["y"] and box["x"] + box["width"] <= (
            art["x"] + art["width"] + 1
        ), "кнопка вылезла за картинку"

        # И нажимается она так же, как в шапке
        await entry.click()
        await page.wait_for_selector("#work:not(.hidden)")
        await browser.close()


async def test_without_a_view_the_work_button_returns_to_the_header(server):
    """Дом без картинки — кнопка в шапке: висеть ей больше негде."""
    player = make_player("strength_gym")
    card = build_card(player, TOKEN, viewer_id=player.user_id)
    card["place"]["interior"] = ""
    card["work"] = {"here": True, "on_shift": False, "code": "trainer"}

    async with async_playwright() as pw:
        browser, page = await open_page(
            pw, server, card, build_shop(player), gym=gym_state(),
        )
        await page.wait_for_selector("#hero:not(.hidden)")
        await open_screen(page, "gym")
        await page.wait_for_selector("#gym:not(.hidden)")

        assert await page.locator("#gym-interior").is_hidden()
        head = page.locator("#gym .screen-head")
        assert await head.locator(".work-entry").count() == 1
        await browser.close()


async def test_the_info_button_opens_the_rival_before_the_fight(server):
    """ℹ️ стоит в строке вызова и открывает карточку того, кто зовёт.

    Уровень в строке не говорит ни об уроне, ни об уворот: перед боем
    надо знать, против кого выходишь. Кнопка та же, что в списке
    игроков, и ведёт туда же.
    """
    ring = json.loads(json.dumps(EMPTY_RING))
    ring["challenges"] = [
        {
            "id": 7,
            "mode": {"code": "fist", "title": "кулачный бой", "emoji": "🥊"},
            "mine": False,
            "personal": False,
            "in_app": True,
            "challenger": {
                "user_id": 43, "name": "Марла", "level": 7,
                "emoji": "🗡", "fclass": "Ассасин",
            },
        }
    ]
    async with async_playwright() as pw:
        browser, page = await open_ring(pw, server, ring)

        line = page.locator(".fight-card .fight-line")
        assert "Марла [7]" in await line.inner_text()
        info = line.locator(".fighter-info")
        assert await info.count() == 1

        await info.click()
        await page.wait_for_selector(".sheet-doll")
        assert "Марла [7]" in await page.locator("#sheet-title").inner_text()
        # Кнопка «Принять вызов» при этом не нажалась: бой не начался
        assert await page.locator(".fight-round").count() == 0
        await browser.close()


async def test_a_waiting_challenge_stands_above_the_ring_form(server):
    """Чужой вызов — над формой выхода на ринг, а не под ней.

    Принять готовый бой быстрее, чем собрать свой, и то, что уже ждёт,
    не должно лежать под формой, до которой ещё докрутить.
    """
    ring = json.loads(json.dumps(EMPTY_RING))
    ring["challenges"] = [
        {
            "id": 7,
            "mode": {"code": "fist", "title": "кулачный бой", "emoji": "🥊"},
            "mine": False,
            "personal": False,
            "in_app": True,
            "challenger": {
                "user_id": 43, "name": "Марла", "level": 7,
                "emoji": "🗡", "fclass": "Ассасин",
            },
        }
    ]
    async with async_playwright() as pw:
        browser, page = await open_ring(pw, server, ring)

        call = await page.locator("#fights-body .fight-card").bounding_box()
        form = await page.locator("#fights-body .fight-open").bounding_box()
        assert call["y"] + call["height"] <= form["y"] + 1, (call, form)
        await browser.close()


async def test_the_board_opens_both_sides_of_the_fight(server):
    """На табло боя ℹ️ стоит у обоих: и у соперника, и у себя.

    Своя карточка лежит и на вкладке бойца, но уходить с табло посреди
    боя, чтобы посмотреть, чем ты закрываешься, — не дело.
    """
    async with async_playwright() as pw:
        browser, page = await open_ring(pw, server, ring_with_duel())
        await page.wait_for_selector(".fight-board")

        sides = page.locator(".fight-side")
        assert await sides.count() == 2
        assert await page.locator(".fight-side .fighter-info").count() == 2

        mine = page.locator(".fight-side.you")
        assert await mine.locator(".fighter-info").count() == 1
        await page.locator(".fight-side:not(.you) .fighter-info").click()
        await page.wait_for_selector(".sheet-doll")
        assert "Марла" in await page.locator("#sheet-title").inner_text()
        await browser.close()


async def test_the_standoff_lets_you_read_the_rival_before_the_gong(server):
    """Вызов принят, гонга ещё нет — карточку соперника можно открыть."""
    waiting = ring_with_duel()
    waiting["duel"]["started"] = False

    async with async_playwright() as pw:
        browser, page = await open_ring(pw, server, waiting)
        await page.wait_for_selector(".fight-standoff")

        assert await page.locator(".fight-side .fighter-info").count() == 2
        await page.locator(".fight-side:not(.you) .fighter-info").click()
        await page.wait_for_selector(".sheet-doll")
        assert "Марла" in await page.locator("#sheet-title").inner_text()
        await browser.close()


async def test_the_info_sign_stands_right_after_the_level(server):
    """Значок ℹ️ стоит сразу за уровнем, а не в конце строки.

    Строка читается одной мыслью: кто, какого уровня, вот его карточка.
    Режим боя — про бой, а не про того, кто зовёт, и между ником и его
    карточкой ему не место.
    """
    async with async_playwright() as pw:
        browser, page = await open_training(pw, server, trainer_call())

        line = await page.locator(".fight-card .fight-line").inner_text()

        assert "Тренер [5]" in line, line
        assert line.index("[5]") < line.index("ℹ️") < line.index("кулачный"), line
        await browser.close()


async def test_the_sign_in_the_house_holds_on_to_the_name(server, db):
    """В доме значок держится имени, а служба уходит к правому краю.

    Строка дома шире имени, и значок, поставленный в середину, читался
    бы как отдельный орган управления, а не как продолжение имени.
    """
    from bot.robbery_service import RobberyService
    from bot.webapp.crowd import build_crowd
    from tests.test_robbery import NOW, make_player as a_man

    me = a_man(42, "Тайлер", where="bar")
    me.seen_at = NOW
    await db.save_player(me)
    one = a_man(50, "Прохожий", where="bar")
    one.seen_at = NOW
    await db.save_player(one)

    service = RobberyService(db)
    try:
        board = await build_crowd(db, me, service, NOW)
    finally:
        await service.close()

    async with async_playwright() as pw:
        browser, page = await open_crowd(pw, server, me, board)

        row = page.locator("#crowd .neighbour").first
        name = await row.locator(".neighbour-name").bounding_box()
        sign = await row.locator(".fighter-info").bounding_box()
        head = await row.locator(".neighbour-head").bounding_box()

        gap = sign["x"] - (name["x"] + name["width"])
        assert 0 <= gap <= 12, gap
        # И до правого края строки значку далеко: он не уехал в конец
        assert head["x"] + head["width"] - (sign["x"] + sign["width"]) > 40
        await browser.close()


async def test_the_trainers_row_says_who_he_is(server):
    """У заявки Тренера есть подпись о нём и та же кнопка ℹ️."""
    async with async_playwright() as pw:
        browser, page = await open_training(pw, server, trainer_call())

        note = await page.locator(".fight-note").inner_text()
        assert note == "Твой учитель, который поможет набраться опыта.", note
        assert await page.locator(".fight-line .fighter-info").count() == 1
        await browser.close()


async def test_the_verdict_closes_the_feed_and_does_not_open_it(server):
    """Последними в ленте стоят строка о выбывшем и победа.

    Лента идёт по порядку боя, и порядок в ней один на всю длину: и
    размены от старого к новому, и строки внутри размена. Прежде
    размены шли от нового к старому, а строки внутри размена в прямом
    порядке, и лента читалась то вниз, то вверх.
    """
    over = ring_with_duel()
    over["duel"]["finished"] = True
    over["duel"]["log"][0]["lines"] += [
        "💀 Для Марла бой закончен",
        "🏆 Победа за Растафарайчик",
    ]
    over["duel"]["summary"] = [
        "🏆 Победа: Растафарайчик (Воин)",
        "",
        "📊 Итоги",
        "💀 Растафарайчик: Нанесено урона 133, получено +114 опыта",
    ]

    async with async_playwright() as pw:
        browser, page = await open_ring(pw, server, over)
        await page.wait_for_selector(".fight-log")

        said = await page.locator(".fight-log .log-line").all_inner_texts()
        # Лента идёт по порядку боя — и между разменами, и внутри
        # размена: сперва удары, под ними для кого бой кончился, и
        # самой последней победа
        assert said[-2] == "💀 Для Марла бой закончен", said
        assert said[-1] == "🏆 Победа за Растафарайчик", said
        assert "вкладывается кулаком" in said[0], said  # первый удар боя

        # А на самом итоге их нет: там приговор и что унесли
        card = await page.locator(".fight-finish").inner_text()
        assert "Победа: Растафарайчик" in card
        assert "больше не встанет" not in card, card
        assert "Отлежаться" not in card, card
        # И удары из ленты на итог не переезжают
        assert "ловит момент" not in card, card
        await browser.close()


@pytest.mark.skipif(CHROMIUM is None, reason="chromium не найден")
@pytest.mark.asyncio
async def test_the_result_waits_for_the_scene_to_play_out(server):
    """Итог боя не выскакивает поверх ещё идущей анимации.

    Опрос приносит будущее: бой для сервера уже кончился, а на сцене
    последний размен ещё идёт. Показать итог в этот миг — значит
    рассказать конец раньше самого боя, и смотреть его уже незачем.
    То же и с энергией: её прибавка видна в панели, и всплывать она
    должна тогда же, когда удар.
    """
    opening = ring_with_scene()
    opening["duel"]["log"] = []

    async with async_playwright() as pw:
        browser, page, asked = await open_scene(pw, server, opening)
        await page.wait_for_selector(".fight-veil.gone", timeout=10000)

        over = ring_with_scene()  # тот же ход, но бой уже кончен
        over["duel"]["finished"] = True
        over["duel"]["summary"] = [
            "🏆 Победа: Марла (Ассасин)",
            "",
            "📊 Итоги",
            "🥷 Марла: Нанесено урона 61, получено +40 опыта",
        ]
        await page.route("**/api/fights*", lambda route: route.fulfill(
            status=200, content_type="application/json", body=json.dumps(over)
        ))
        # Опрос останавливаем: иначе итог покажет он сам, следующим
        # кругом через пару секунд, и проверка не увидит разницы между
        # «сцена доиграла и выложила» и «опрос всё равно перерисовал»
        await page.evaluate("() => stopWatchingFights()")
        # Ответ разбираем прямо здесь: к возврату `loadFights` панель уже
        # перерисована (или нарочно не перерисована), и ждать нечего
        await page.evaluate("() => loadFights()")

        # Размен ещё идёт — итога нет, и сцена на месте
        assert await page.evaluate("() => fightShow.stage.done()") is False
        assert await page.locator(".fight-finish").count() == 0, "итог опередил бой"
        assert await page.locator(".fight-scene").count() == 1
        assert await page.evaluate("() => fightAwaits") is True

        # Доиграла — и итог появился сам, без нового опроса: опрос стоит
        await page.wait_for_selector(".fight-finish", timeout=10000)
        card = await page.locator(".fight-finish").inner_text()
        assert "Победа: Марла" in card
        assert await page.evaluate("() => fightAwaits") is False
        await browser.close()


async def test_the_club_wears_the_same_segmented_switch_as_the_desk(server):
    """Разделы здания — та же дорожка, что в справочной, а не россыпь.

    Переключатель один и тот же орган управления, и выглядеть он обязан
    одинаково: россыпь пузырьков рядом с дорожкой читается как другая
    кнопка, хотя делает ровно то же.
    """
    async with async_playwright() as pw:
        browser, page = await open_ring(pw, server, None)

        box = page.locator("#club-sections")
        assert "segments" in (await box.get_attribute("class")), await box.get_attribute(
            "class"
        )
        # Все надписи в одну строку, и выбранная отмечена
        chips = box.locator(".chip")
        assert await chips.count() == 3
        boxes = [await chips.nth(i).bounding_box() for i in range(2)]
        assert abs(boxes[0]["y"] - boxes[1]["y"]) < 2, "разделы встали в два ряда"
        assert await box.locator(".chip.on").inner_text() == "Одиночные бои"

        # В справочной она такая же — это и есть «тот же орган»
        await page.locator("#tab-club").click()
        await page.wait_for_selector("#club-ladder:not(.hidden)")
        assert "segments" in (await box.get_attribute("class"))
        await browser.close()


async def test_the_ring_buttons_wear_the_club_colours(server):
    """Весь боевой путь — в цветах клуба, отказы — обведённые.

    Голубой с фиолетовым в этой игре значит «дело клуба»: та же пара на
    шкале опыта и на выбранном приёме. В этих цветах теперь и вызов, и
    его принятие, и «Вперёд!», и «Завершить бой» — весь путь до боя и
    обратно, включая промежуточные страницы. Обведённой остаётся другая
    роль: отказ — «Отозвать», «Выйти из состава».
    """
    async with async_playwright() as pw:
        browser, page = await open_training(pw, server, trainer_call())

        for name in ("fight-card",):
            btn = page.locator(f".{name} .btn").first
            assert "neon" in (await btn.get_attribute("class")), name
            paint = await btn.evaluate("one => getComputedStyle(one).backgroundImage")
            assert paint.startswith("linear-gradient"), (name, paint)

        await page.evaluate("pickClubSection('fights')")
        calls = page.locator(".fight-open .btn")
        assert await calls.count() == 1  # в заготовке один режим
        assert "neon" in (await calls.first.get_attribute("class"))

        # Итог боя — та же кнопка: это конец того же пути
        over = ring_with_duel()
        over["duel"]["finished"] = True
        over["duel"]["summary"] = ["🏆 Победа: Марла (Ассасин)"]
        await page.route("**/api/fights*", lambda route: route.fulfill(
            status=200, content_type="application/json", body=json.dumps(over)
        ))
        await page.evaluate("() => loadFights()")
        await page.wait_for_selector(".fight-finish .btn")
        close = page.locator(".fight-finish .btn")
        assert "neon" in (await close.get_attribute("class"))

        # А отказ остаётся обведённым
        waiting = json.loads(json.dumps(EMPTY_RING))
        waiting["challenge"] = {
            "id": 7, "mode": {"code": "fist", "title": "кулачный бой", "emoji": "🥊"},
            "mine": True, "personal": False, "in_app": True,
            "challenger": {
                "user_id": 42, "name": "Тайлер", "level": 4,
                "emoji": "⚔️", "fclass": "Воин",
            },
        }
        await page.evaluate("(data) => renderFights(data)", waiting)
        cancel = page.get_by_role("button", name="Отозвать")
        assert "secondary" in (await cancel.get_attribute("class"))
        await browser.close()
