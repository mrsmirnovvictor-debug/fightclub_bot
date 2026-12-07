"""HTTP-сервер мини-аппа: страница карточки, её данные и аватары."""

from __future__ import annotations

import contextlib
import time
import hashlib
import logging
import random
from pathlib import Path

from aiohttp import web

from bot.config import Config
from bot.abilities_service import AbilityError, ensure_starter
from bot.daily_service import DailyError, check_in, claim, ladder_view
from bot.abilities_service import learn as learn_ability
from bot.database import Database
from bot.game.art import LOADING, REDESIGN, combat_base, daily_icon
from bot.battle_service import BattleError
from bot.duel_service import DuelError, DuelService
from bot.game.trainer import TRAINER_ID
from bot.trainer_service import ensure_trainer, shaped_for
from bot.raid_service import RaidError
from bot.game.classes import ALL_STATS, ALL_ZONES, FIGHTER_CLASSES, Stat, Zone
from bot.game.combat import Fighter, Outcome, RoundResult, Strike
from bot.game.fightlog import OUTCOME_TITLES, turn_payload
from bot.game.narrator import strike_lines
from bot.webapp.fight import fighter_payload
from bot.game.equipment import Slot
from bot.game.modes import mode_of
from bot.game.potions import get_potion
from bot.inventory_service import (
    InventoryError,
    buy,
    equip,
    hand_in,
    repair_item,
    unequip,
)
from bot.looks_service import LookError, wardrobe, wear_look
from bot.potions_service import PotionError, buy_potion, use_potion
from bot.pro_service import (
    ProError,
    claim_free_pro,
    promo_taken,
    redeem_code,
)
from bot.mastery_service import MasteryError, spend as mastery_spend
from bot.store_service import StoreError, StoreService
from bot.upgrade_service import UpgradeError, spend_points
from bot.webapp.auth import AuthError, check_avatar_token, parse_init_data
from bot.market_service import MarketError, buy_lot, sell_lot, withdraw_lot
from bot.webapp.battle import build_battle
from bot.webapp.fight import (
    build_fight_log,
    build_fights,
    build_history,
    trainer_row,
)
from bot.webapp.raid import build_raid, gate_payload, plates_payload, raid_row
from bot.webapp.hospital import build_hospital
from bot.game.gym import MAX_UPGRADES, moscow_day, schedule_from
from bot.webapp.gym import build_gym
from bot.webapp.insurance import build_insurance
from bot.webapp.trade import build_trade
from bot.webapp.workshop import build_workshop
from bot.content.mods import star_of
from bot.hospital_service import HospitalError, heal
from bot.trade_service import TradeError, TradeService
from bot.insurance_service import InsuranceError, buy_policy, set_renew, settle
from bot.gym_service import GymError
from bot.gym_service import buy_pass, join as gym_join, leave as gym_leave
from bot.gym_service import day_count, progress_of
from bot.gym_service import settle as gym_settle, upgrade
from bot.gym_service import visit_of
from bot.injury_service import InjuryError, heal_injury
from bot.mods_service import ModError, apply_mod, buy_mod
from bot.game.clock import week_key, week_opens
from bot.game.quests import Goal as QuestGoal
from bot.game.health import format_duration, now_ts
from bot.game.raid import CELLAR_RAID, RaidKind, kind_at
from bot.game.locations import (
    SHOP_SERVICES,
    Service,
    get_location,
    service_for,
)
from bot.travel_service import Travel, TravelError, require
from bot.clan_service import (
    ClanError,
    accept as clan_accept,
    apply as clan_apply,
    approve as clan_approve,
    decline as clan_decline,
    demote as clan_demote,
    deposit as clan_deposit,
    expel as clan_expel,
    found as clan_found,
    handover as clan_handover,
    invite as clan_invite,
    leave as clan_leave,
    promote as clan_promote,
    refuse as clan_refuse,
    rename as clan_rename,
    stash as clan_stash,
    take as clan_take,
    withdraw as clan_withdraw,
    withdraw_vault as clan_cash,
)
from bot.estate_service import (
    EstateError,
    deposit as flat_deposit,
    extend as flat_extend,
    move_out as flat_move_out,
    rent as flat_rent,
    stash as flat_stash,
    sweep as flat_sweep,
    take as flat_take,
    withdraw as flat_withdraw,
)
from bot.turf_service import TurfError, release as turf_release
from bot.study_service import (
    StudyError,
    attend as study_attend,
    enrol as study_enrol,
    leave as study_leave,
    pass_exam as study_pass,
    start_exam as study_start_exam,
)
from bot.quest_service import (
    QuestError,
    answer as quest_answer,
    hand as quest_hand,
    journal as quest_journal,
    notice,
    notice_seen,
    notice_visit,
    take as quest_take,
)
from bot.post_service import (
    PostError,
    collect as parcel_collect,
    refuse as parcel_refuse,
    send as parcel_send,
    sweep as parcel_sweep,
)
from bot.game.clans import Petition
from bot.webapp.citymap import build_map
from bot.bank_service import (
    BankError,
    choose_purse,
    deposit,
    issue_card,
    open_account,
    send,
    withdraw,
)
from bot.game.bank import CARD
from bot.game.work import SHIFT_HOURS, week_of
from bot.webapp.bank import (
    STATEMENT_DAYS,
    build_bank,
    statement_payload,
)
from bot.webapp.work import build_hr, build_work
from bot.work_service import (
    WorkError,
    appoint,
    bid_for_post,
    candidates_for,
    hire_at_house,
    withdraw_bid,
)
from bot.work_service import apply as work_apply
from bot.work_service import quit_job as work_quit
from bot.work_service import quiz_payload
from bot.work_service import settle as work_settle
from bot.work_service import start_shift, vacancies
from bot.duty_service import (
    DutyError,
    hand_back as duty_hand_back,
    stash as office_stash,
    take as duty_take,
    take_stored as office_take,
)
from bot.driving_service import (
    SchoolError,
    answer as school_answer,
    enroll as school_enroll,
    start_exam as school_exam,
    take_licence as school_licence,
)
from bot.webapp.clans import (
    build_clan,
    build_clan_page,
    build_estate,
    build_mansion,
    invites_payload,
)
from bot.webapp.estate import build_house
from bot.webapp.post import build_post
from bot.webapp.bar import build_bar, chapters_payload
from bot.game.study import EXAM_SIZE, PASS_MARK
from bot.webapp.study import build_study, exam_payload
from bot.webapp.turf import build_war, map_marks
from bot.webapp.crowd import build_crowd, crowd_marks
from bot.webapp.police import build_police_board
from bot.webapp.elections import (
    ballot_payload,
    build_elections,
    city_payload,
    seats_payload,
)
from bot.city_service import (
    CityError,
    move_money as city_move_money,
    pardon as city_pardon,
    pay_the_mayor,
    set_price as city_set_price,
)
from bot.election_service import (
    ElectionError,
    nominate as election_nominate,
    state as election_state,
    vote as election_vote,
)
from bot.court_service import CourtError, apply_pending
from bot.police_service import (
    PoliceError,
    bail_out as police_bail,
    choose_split as police_split,
    collect as police_collect,
    file_report as police_report,
    claim_car,
    deliver as deliver_car,
    file_theft,
    fine_driver,
    seize_restamped,
    surrender as police_surrender,
    take_from_thief,
    settle_week as police_settle,
)
from bot.ladder_service import (
    live_week,
    my_week,
    settle_due,
    week_place_of,
)
from bot.patrol_service import officer_card, patrol_marks
from bot.robbery_service import RobberyError, RobberyService
from bot.turf_war import TurfWar
from bot.webapp.driving import build_police, build_school
from bot.webapp.ladder import build_ladder, build_payout
from bot.webapp.card import (
    PAGE,
    build_market,
    build_card,
    build_club,
    build_search,
    build_magic,
    build_shop,
    build_topup,
)

logger = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).parent / "static"
# Файлы, из которых собирается метка версии страницы. Сцена боя живёт
# отдельными файлами нарочно: карточка и без неё под двадцать тысяч
# строк, а у сцены свой разбор событий, свой загрузчик графики, своя
# раскадровка и свои проверки. Порядок не случаен: загрузчик и
# раскадровка объявлены раньше, чем карточка их зовёт
ASSETS = (
    "card.css",
    "fightassets.js",
    "fightscene.js",
    "fightrender.js",
    "card.js",
    "scene.js",
)

# Какая страница какие файлы подключает. Страниц две: карточка и стенд
# сцены. Общего у них вся сцена боя — стенд на то и стенд, чтобы гонять
# тот же код, а не его копию
PAGES = {
    "card.html": (
        "card.css", "fightassets.js", "fightscene.js", "fightrender.js",
        "card.js",
    ),
    "scene.html": (
        "card.css", "fightassets.js", "fightscene.js", "fightrender.js",
        "scene.js",
    ),
}

# Место в странице, куда встаёт адрес картинки экрана загрузки
LOADING_SLOT = "{{loading}}"
# И адрес, от которого сцена боя считает фон и атласы. Он нужен ей до
# первого ответа сервера — пока грузятся картинки, панель уже стоит, —
# и прописывать бакет в вёрстке нельзя: все адреса картинок живут в
# `bot.game.art`
COMBAT_SLOT = "{{combat}}"
# И адрес папки редизайна: от него страница считает подложку
# справочной и медали призёров. Та же причина, что у сцены, — бакет в
# вёрстке не пишется
REDESIGN_SLOT = "{{ui}}"

# Типизированные ключи приложения — так рекомендует aiohttp
BOT_KEY: web.AppKey = web.AppKey("bot")
DB_KEY: web.AppKey[Database] = web.AppKey("db", Database)
CONFIG_KEY: web.AppKey[Config] = web.AppKey("config", Config)
# Метка версии статики: без неё Telegram показывает страницу из кеша
STAMP_KEY: web.AppKey[str] = web.AppKey("stamp", str)
# Сервис дуэлей нужен, чтобы не давать переодеваться посреди боя
DUELS_KEY: web.AppKey = web.AppKey("duels")
# Касса: выставляет счета в звёздах для кнопки «+» рядом с кредитами
STORE_KEY: web.AppKey = web.AppKey("store")
# Рейды: тот же сервис, что и в ветке группы — апп ему второй пульт
RAIDS_KEY: web.AppKey = web.AppKey("raids")
WAR_KEY: web.AppKey = web.AppKey("war")
# Ограбления: драка начинается в доме и там же кончается
ROB_KEY: web.AppKey = web.AppKey("robbery")
# Групповые бои: состав собирают где угодно, а дерутся в карточке
BATTLES_KEY: web.AppKey = web.AppKey("battles")
# Столы на рынке: обмен идёт минуты и живёт в памяти, как и бои
TRADE_KEY: web.AppKey[TradeService] = web.AppKey("trades", TradeService)
# Кто водит бойцов по городу
TRAVEL_KEY: web.AppKey[Travel] = web.AppKey("travel", Travel)
# Кому недавно уже ставили отметку «был в клубе»: боец → время по часам
SEEN_KEY: web.AppKey[dict] = web.AppKey("seen", dict)
# Кто может смотреть чужие карточки — все: клуб маленький, прятать нечего
INIT_DATA_HEADER = "X-Telegram-Init-Data"


def _init_data(request: web.Request) -> str:
    header = request.headers.get(INIT_DATA_HEADER, "")
    if header:
        return header
    authorization = request.headers.get("Authorization", "")
    if authorization.startswith("tma "):
        return authorization[4:]
    return request.query.get("initData", "")


# Как часто отметка «был в клубе» доходит до базы. Карточка опрашивается
# раз в двадцать секунд, а экраны боя и рейда — раз в две: писать на
# каждый такой запрос значит тридцать записей в минуту на игрока при
# точности, которая нужна до минуты.
SEEN_EVERY = 30.0


async def _mark_seen(request: web.Request, user_id: int) -> None:
    """Отметить, что мини-апп отозвался от имени этого бойца."""
    # Придержка живёт при самом приложении, а не в модуле: иначе два
    # запущенных рядом бота делили бы одну память на двоих
    written = request.app[SEEN_KEY]
    last = written.get(user_id, 0.0)
    now = time.monotonic()
    if now - last < SEEN_EVERY:
        return
    written[user_id] = now
    with contextlib.suppress(Exception):  # отметка не стоит упавшего запроса
        await request.app[DB_KEY].mark_seen(user_id, now_ts())


async def _viewer(request: web.Request):
    config = request.app[CONFIG_KEY]
    try:
        viewer = parse_init_data(_init_data(request), config.bot_token)
    except AuthError as error:
        raise web.HTTPUnauthorized(
            text=str(error), content_type="text/plain"
        ) from error
    # Через эту дверь проходит каждый запрос мини-аппа — здесь и считаем,
    # что боец в клубе. Бои в ветке группы идут мимо и в счёт не идут
    await _mark_seen(request, viewer.user_id)
    return viewer


def asset_stamp() -> str:
    """Короткая метка версии: меняется, как только меняется стиль или скрипт."""
    digest = hashlib.sha1()
    for name in ASSETS:
        digest.update((STATIC_DIR / name).read_bytes())
    for name in sorted(PAGES):
        digest.update((STATIC_DIR / name).read_bytes())
    return digest.hexdigest()[:8]


def stamped_page(stamp: str, page: str = "card.html") -> str:
    """Страница со ссылками вида static/card.css?v=метка.

    Telegram держит мини-апп в вебвью и кеширует стили со скриптами намертво:
    после выката человек открывает карточку и видит вчерашнюю вёрстку, а в
    логах сервера — только запрос к API. Метка в адресе делает файл новым, и
    вебвью идёт за ним заново.

    Заодно подставляем адрес картинки экрана загрузки. Она единственная,
    которая нужна странице до первого ответа сервера, — присылать её в
    json поздно, а прописывать бакет в вёрстке нельзя: все адреса
    картинок в игре живут в одном месте, `bot.game.art`.
    """
    html = (STATIC_DIR / page).read_text(encoding="utf-8")
    for name in PAGES[page]:
        html = html.replace(f"static/{name}", f"static/{name}?v={stamp}")
    html = html.replace(LOADING_SLOT, LOADING)
    html = html.replace(REDESIGN_SLOT, REDESIGN)
    return html.replace(COMBAT_SLOT, combat_base())


async def scene_page(request: web.Request) -> web.Response:
    """Стенд сцены боя. Отдаётся всем: внутри только синтетика."""
    return web.Response(
        text=stamped_page(request.app[STAMP_KEY], "scene.html"),
        content_type="text/html",
    )


# Чем закрыть кеш у страниц, которые обязаны показывать этот выкат, а
# не прошлый. Три заголовка вместо одного — потому что встроенные
# браузеры читают их вразнобой: `no-store` для нынешних, `no-cache` с
# нулевым сроком для тех, что помнят прошлый век
NO_STORE = {
    "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
    "Pragma": "no-cache",
    "Expires": "0",
}


async def arsenal_page(request: web.Request) -> web.Response:
    """Сверочный лист оружейной. Отдаётся всем: внутри только каталог.

    Та же дверь, что у стенда сцены боя: бойца, его денег и его вещей
    здесь нет вовсе, а числа и картинки каталога игрок и так видит на
    прилавке. Нужен лист владельцу — сверять арт с названиями.

    **Лист не кешируется.** Он нужен ровно одним: показать каталог
    этого выката. Прежде он уезжал без запрета на кеш, и браузер —
    особенно встроенный в Telegram — отдавал прежнюю копию: выкат уже
    новый, а на листе прежние вещи и прежний порядок, и объяснить это
    глядящему нечем. Разметка листа весит килобайты, перечитать её
    дешевле, чем один раз обмануть.
    """
    return web.Response(
        text=(STATIC_DIR / "arsenal.html").read_text(encoding="utf-8"),
        content_type="text/html",
        headers=NO_STORE,
    )


async def api_arsenal(request: web.Request) -> web.Response:
    """Весь арсенал одной выдачей: всё, что боец берёт в руки.

    Тоже без кеша, и по той же причине: выдача и есть каталог выката,
    а старая копия её означала бы лист, который врёт о содержимом.
    """
    from bot.webapp.arsenal import arsenal_payload

    return web.json_response(arsenal_payload(), headers=NO_STORE)


async def armed_page(request: web.Request) -> web.Response:
    """Макет вооружённой дуэли. Открывается обычным браузером.

    Телеграма ему не нужно: внутри только картинки из бакета и
    раскадровка — ни бойца, ни денег, ни чужих дел. Кеша тоже нет:
    полосы перерисовывают по одной, и страница обязана показывать тот
    выкат, который сейчас, а не тот, что лежал утром.
    """
    return web.Response(
        text=(STATIC_DIR / "armed.html").read_text(encoding="utf-8"),
        content_type="text/html",
        headers=NO_STORE,
    )


async def api_armed(request: web.Request) -> web.Response:
    """Снаряжения, ряды и раскадровка макета — одной выдачей."""
    from bot.webapp.armed import build_armed

    return web.json_response(build_armed(STATIC_DIR), headers=NO_STORE)


async def steps_page(request: web.Request) -> web.Response:
    """Лестница ступеней. Та же дверь, что у сверочного листа.

    Внутри один каталог: ступени со своими числами и вещи, которые на
    них стоят. Бойца, его денег и его вещей здесь нет, и кеша тоже —
    страница нужна ровно одним: показать лестницу этого выката.
    """
    return web.Response(
        text=(STATIC_DIR / "steps.html").read_text(encoding="utf-8"),
        content_type="text/html",
        headers=NO_STORE,
    )


async def api_steps(request: web.Request) -> web.Response:
    """Двенадцать ступеней с их вещами, и отдельно всё, что вне стола."""
    from bot.webapp.steps import steps_payload

    return web.json_response(steps_payload(), headers=NO_STORE)


async def index(request: web.Request) -> web.Response:
    return web.Response(
        text=stamped_page(request.app[STAMP_KEY]),
        content_type="text/html",
        charset="utf-8",
        # Саму страницу не кешируем: иначе новые метки до вебвью не доедут
        headers={"Cache-Control": "no-store, must-revalidate"},
    )


# Сколько знаков сообщения и стека кладём в журнал: больше — это уже не
# отчёт, а свалка, и один сломанный вебвью зальёт логи целиком
OOPS_LIMIT = 400


async def api_oops(request: web.Request) -> web.Response:
    """Клиент упал — записать это в журнал сервера.

    Исключение в мини-аппе не видно ниоткуда: вебвью Telegram консоль
    не показывает, а на телефоне её и не открыть. Со стороны это
    выглядит так, будто карточка «просто не работает», и в логах при
    этом чисто — все запросы двухсотые. Поэтому клиент сам приносит
    свою ошибку сюда.

    Отчёт принимается и без подписи: если карточка развалилась ещё до
    входа, initData могло и не дойти. Данные из него никуда не идут,
    кроме журнала, и обрезаются по длине.
    """
    who = "неизвестный"
    try:
        viewer = parse_init_data(_init_data(request), request.app[CONFIG_KEY].bot_token)
        who = str(viewer.user_id)
    except AuthError:
        pass
    try:
        body = await request.json()
    except (ValueError, TypeError):
        body = {}
    if not isinstance(body, dict):
        body = {}

    def short(key: str) -> str:
        value = body.get(key)
        return str(value)[:OOPS_LIMIT] if value else ""

    logger.warning(
        "Мини-апп упал у %s на экране %r: %s | %s | %s",
        who,
        short("screen") or "?",
        short("message") or "без текста",
        short("stack") or "без стека",
        short("agent") or "?",
    )
    return web.json_response({"ok": True})


async def _city(request: web.Request, player) -> dict:
    """Карта вместе с плашками: рейдам и войне нужна база, карте — нет.

    Война считается тем же ответом, что и экран территорий: два списка
    одних и тех же точек однажды разошлись бы, и карта показала бы
    одного владельца, а особняк другого.
    """
    plates = await plates_payload(player, request.app.get(RAIDS_KEY))
    board = await build_war(
        request.app[DB_KEY], player, request.app.get(WAR_KEY), now_ts()
    )
    from bot.car_service import here_rows

    return build_map(
        player,
        raids=plates,
        turf=map_marks(board),
        crowd=await crowd_marks(
            request.app[DB_KEY], player, request.app.get(ROB_KEY)
        ),
        # Машины у этого здания: счётчик в углу карты, рядом с людьми
        cars=await here_rows(request.app[DB_KEY], player),
        # Где стоят патрули: по ним разыскиваемый и прокладывает дорогу
        patrols=patrol_marks(now_ts()),
    )


async def api_map(request: web.Request) -> web.Response:
    """Город целиком: районы, дома и где сейчас боец."""
    player = await _fighter(request)
    if player.arrive():
        await request.app[DB_KEY].save_player(player)
    return web.json_response(await _city(request, player))


async def api_travel(request: web.Request) -> web.Response:
    """Пойти в другое место. Дорога занимает время, и это её начало."""
    data = await _payload(request)
    player = await _fighter(request)
    await request.app[TRAVEL_KEY].go(player, str(data.get("to") or ""))
    config = request.app[CONFIG_KEY]
    return web.json_response(
        {
            "map": await _city(request, player),
            "card": build_card(player, config.bot_token, player.user_id),
        }
    )


async def _squad_card(
    db, viewer_id: int, player: Player, bot_token: str
) -> dict[str, Any] | None:
    """Карточка бойца отряда — та же, что в разделе «Отряд». Иначе пусто.

    Значок ℹ️ в клубе открывает ту же всплывашку, что и список отряда, и
    открывать она должна то же самое. Своей сборкой здесь она показывала
    бы классовый аватар: лицо, с которым бойца наняли, лежит в строке
    отряда, и `build_card` про него не знает — купленный боец оказывался
    бы в клубе другим человеком, чем в отряде.

    Чужому бойцу достаётся только лицо: звёзды, место службы и кнопки
    хозяина — это хозяйское дело, а лицо он носит и в бою, и в толпе, и
    прятать его от соперника незачем.

    Отрицательный номер — ещё не боец отряда: под ними же ходят Тренер,
    городская охрана и патруль. Не отряд — пусто, и карточка собирается
    обычным порядком.
    """
    from bot.webapp.squad import build_fighter, wear_hired_face

    if player.user_id >= 0:
        return None
    row = await db.squad_row(player.user_id)
    if row is None:
        return None
    if row["owner_id"] == viewer_id:
        owner = await db.get_player(viewer_id)
        if owner is not None:
            return await build_fighter(db, owner, player.user_id, bot_token)
    card = build_card(player, bot_token, viewer_id)
    wear_hired_face(card, player, row["face"])
    return card


async def api_card(request: web.Request) -> web.Response:
    viewer = await _viewer(request)
    db = request.app[DB_KEY]
    config = request.app[CONFIG_KEY]

    target_id = viewer.user_id
    requested = request.query.get("user_id") or viewer.start_param
    if requested and requested.lstrip("-").isdigit():
        target_id = int(requested)

    player = await db.get_player(target_id)
    if player is None:
        # Городовой: записи в базе у него нет вовсе, и карточка
        # собирается от того, кто смотрит, — это тот патрульный, который
        # выйдет против него. Смотрящему без персонажа показывать
        # некого: уровень считать не от кого
        me = await db.get_player(viewer.user_id)
        cop = (
            officer_card(target_id, me.level, config.bot_token)
            if me is not None
            else None
        )
        if cop is not None:
            return web.json_response(cop)
        return web.json_response(
            {
                "error": "no_character",
                "is_self": target_id == viewer.user_id,
                "message": "У этого бойца ещё нет персонажа.",
            },
            status=404,
        )
    if player.user_id == TRAINER_ID and viewer.user_id != TRAINER_ID:
        # Карточка Тренера — это тот Тренер, который выйдет против
        # смотрящего, а не запись из таблицы. Выходит он отражением, и
        # числа его собственного тела на ринге не встречаются вовсе:
        # показывать их значило бы готовить бойца не к тому бою
        me = await db.get_player(viewer.user_id)
        if me is not None:
            player = shaped_for(player, me)
    # Классовый приём выдаётся при первом же взгляде на карточку. Так он
    # доходит и до тех, кто завёл бойца до появления приёмов: догонять их
    # отдельной разовой раздачей пришлось бы ровно один раз, а забыть о
    # ней — навсегда
    visit = None
    said = ""
    if player.user_id == viewer.user_id:
        await ensure_starter(db, player)
        visit = await check_in(db, player)
        # Документы боец видит здесь, значит здесь же и сводится
        # автопродление полиса. Только своё: чужому полису нас не
        # спрашивают, и тратить чужие кредиты, открыв чужую карточку, —
        # именно та ошибка, от которой спасает это условие
        said = await settle(db, player)
        # Приговор суда исполняется в тот миг, когда осуждённый
        # появился в городе: выносят его и заочно, а ждать, пока он
        # сам придёт в суд, город не станет
        verdict = await apply_pending(db, player)
        if verdict:
            player = await db.get_player(player.user_id) or player
            said = f"{said} {verdict}".strip()
    card = await _squad_card(db, viewer.user_id, player, config.bot_token)
    if card is None:
        card = build_card(player, config.bot_token, viewer.user_id)
    # Место в недельном рейтинге живёт не в карточке, а в рейтинге, и
    # считается по всей неделе сразу. Кладём его сюда, и только здесь:
    # эта ручка открывается раз за заход, а карточка приезжает ещё и в
    # ответ на каждое действие — считать ради одного числа недельный
    # рейтинг по десятку раз в минуту незачем. Страница место помнит
    if player.user_id == viewer.user_id:
        card["record"]["week_place"] = await week_place_of(db, player.user_id)
    if said:
        card["said"] = said
    if visit is not None:
        card["daily"] = daily_payload(visit)
    # Приглашения в клан показывают всплывающим окном при входе в игру —
    # значит, приезжают они с карточкой, и только своей: чужие
    # приглашения не наше дело. Бойцу при клане их не шлют вовсе
    if player.user_id == viewer.user_id and player.clan is None:
        knocks = await db.petitions_of_user(player.user_id, Petition.INVITE)
        clans = {
            knock.clan_id: await db.clan_by_id(knock.clan_id) for knock in knocks
        }
        card["invites"] = invites_payload(
            knocks,
            {key: value for key, value in clans.items() if value is not None},
            config.bot_token,
        )
    # Бюллетень приезжает с карточкой: город выбирает мэра, а не ходит
    # за этим в окно, и первый запрос каждого — как раз этот
    if player.user_id == viewer.user_id:
        card["ballot"] = ballot_payload(
            await election_state(db, player, now_ts())
        )
    return web.json_response(card)


async def _own_player(request: web.Request):
    """Действия с вещами доступны только хозяину карточки и только вне боя."""
    viewer = await _viewer(request)
    player = await request.app[DB_KEY].get_player(viewer.user_id)
    if player is None:
        raise web.HTTPNotFound(text="У тебя ещё нет персонажа")
    duels = request.app.get(DUELS_KEY)
    if duels is not None and duels.duel_of_user(player.user_id) is not None:
        raise InventoryError("Ты на ринге — переодеваться поздно.")
    return player


def _service_here(player, now: int | None = None) -> Service | None:
    """Чем торгует место, где боец стоит. Нужен, чтобы собрать прилавок."""
    place = get_location(player.where(now))
    return place.services[0] if place and place.services else None


async def _at(request: web.Request, service: Service, own: bool = True):
    """Боец на месте, где это разрешено. Иначе — куда за этим идти.

    Проверяем на сервере, а не прятанием кнопки: спрятанная обходится
    запросом мимо интерфейса, и тогда карта города — украшение.
    """
    player = await (_own_player(request) if own else _fighter(request))
    # Дошёл, пока его не спрашивали, — записываем прибытие
    if player.arrive():
        await request.app[DB_KEY].save_player(player)
    # И заодно сводим год обслуживания карты: своих часов у банка нет, а
    # эта дверь — единственная, через которую проходят все места города.
    # Свести надо до того, как где-то спросят, чем боец платит
    if player.settle_card(now_ts()):
        await request.app[DB_KEY].save_player(player)
    # Той же дверью списывается платёж по кредиту: будить бота в день
    # платежа нечем, а приходить в город — это и есть прийти. Спрашиваем
    # базу только у тех, у кого есть карта: кредит выдают на неё, и у
    # большинства бойцов её нет вовсе
    if player.has_card:
        from bot.credit_service import settle as settle_loan

        await settle_loan(request.app[DB_KEY], player, now_ts())
    require(player, service)
    # Дверь, в которую вошли, — событие для бармена: часть его заданий в
    # том и состоит, чтобы дойти и посмотреть. Службы о квестах не знают.
    # Говорим и услугу, и дом: учат в пяти местах города, а спрашивает
    # он про университет
    await notice_visit(
        request.app[DB_KEY], player, service, player.where(now_ts())
    )
    return player


async def _payload(request: web.Request) -> dict:
    try:
        data = await request.json()
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _card_response(request: web.Request, player) -> web.Response:
    """Карточка плюс список того, что слетело: вещи держатся друг за друга."""
    config = request.app[CONFIG_KEY]
    body = build_card(player, config.bot_token, player.user_id)
    body["undressed"] = [owned.title for owned in player.dropped_gear]
    return web.json_response(body)


def _hands(data: dict) -> dict[int, str]:
    """Куда бьёт каждая рука: {0: "head", 1: "belly"}.

    Одну руку страница шлёт и по-старому, полем `attack`: так проще и так
    же читается на сервере.
    """
    hands: dict[int, str] = {}
    raw = data.get("attacks")
    if isinstance(raw, dict):
        for key, zone in raw.items():
            if str(zone):
                hands[int(key)] = str(zone)
    elif isinstance(raw, list):
        for index, zone in enumerate(raw):
            if str(zone):
                hands[index] = str(zone)
    single = str(data.get("attack", ""))
    if single and 0 not in hands:
        hands[0] = single
    return hands


def _int_field(data: dict, name: str) -> int:
    try:
        return int(data.get(name))
    except (TypeError, ValueError) as error:
        raise web.HTTPBadRequest(text=f"нет поля {name}") from error


def _slot_field(data: dict, name: str) -> Slot | None:
    raw = data.get(name)
    if not raw:
        return None
    try:
        return Slot(str(raw))
    except ValueError as error:
        raise web.HTTPBadRequest(text="неизвестный слот") from error


async def api_equip(request: web.Request) -> web.Response:
    """Надеть вещь из инвентаря."""
    data = await _payload(request)
    try:
        player = await _own_player(request)
        await equip(
            request.app[DB_KEY],
            player,
            _int_field(data, "item_id"),
            _slot_field(data, "slot"),
        )
    except InventoryError as error:
        return web.json_response({"error": str(error)}, status=409)
    return _card_response(request, player)


async def api_unequip(request: web.Request) -> web.Response:
    """Снять вещь со слота — она вернётся в инвентарь."""
    data = await _payload(request)
    slot = _slot_field(data, "slot")
    if slot is None:
        raise web.HTTPBadRequest(text="нет поля slot")
    try:
        player = await _own_player(request)
        await unequip(request.app[DB_KEY], player, slot)
    except InventoryError as error:
        return web.json_response({"error": str(error)}, status=409)
    return _card_response(request, player)


async def api_hospital(request: web.Request) -> web.Response:
    """Приёмный покой: здоровье бойца, его счёт и прайс.

    Полис предъявляют здесь, поэтому здесь же сводится и его
    автопродление: цена лечения зависит от того, жив ли полис, и узнать
    это надо до того, как показан прайс.
    """
    player = await _at(request, Service.HEAL)
    said = await settle(request.app[DB_KEY], player)
    body = build_hospital(player)
    body["said"] = said
    return web.json_response(body)


async def api_injury(request: web.Request) -> web.Response:
    """Вылечить травму за кредиты. Тоже только в больнице."""
    try:
        player = await _at(request, Service.HEAL)
        await settle(request.app[DB_KEY], player)
        healed = await heal_injury(request.app[DB_KEY], player)
    except InjuryError as error:
        return web.json_response({"error": str(error)}, status=409)

    config = request.app[CONFIG_KEY]
    injury = healed.injury
    return web.json_response(
        {
            "card": build_card(player, config.bot_token, player.user_id),
            "hospital": build_hospital(player),
            "done": {
                "title": injury.title if injury else "",
                "minutes": healed.seconds_left() // 60,
            },
        }
    )


async def api_heal(request: web.Request) -> web.Response:
    """Подлатать бойца за кредиты."""
    data = await _payload(request)
    try:
        player = await _at(request, Service.HEAL)
        result = await heal(
            request.app[DB_KEY],
            player,
            str(data.get("cure") or ""),
            # Дорога в больницу заперта, пока боец занят, но втянуть его в
            # бой могут и здесь, из группы. Здоровье боя живёт в самом бою
            # и в конце ложится в карточку поверх всего: без этой проверки
            # боец платил бы полста и получал бы ту же рану обратно
            busy=request.app[TRAVEL_KEY].locked_by(player.user_id),
        )
    except HospitalError as error:
        return web.json_response({"error": str(error)}, status=409)

    config = request.app[CONFIG_KEY]
    return web.json_response(
        {
            "card": build_card(player, config.bot_token, player.user_id),
            "hospital": build_hospital(player),
            "done": {
                "title": result.cure.title,
                "healed": result.healed,
                "price": result.price,
            },
        }
    )


async def api_workshop(request: web.Request) -> web.Response:
    """Мастерская целиком: починка, прилавок модификаторов и мастер."""
    player = await _at(request, Service.REPAIR)
    mine = await request.app[DB_KEY].list_mods(player.user_id)
    return web.json_response(build_workshop(player, mine))


async def api_mod(request: web.Request) -> web.Response:
    """Купить модификатор или наложить его на вещь — обе руки мастера."""
    data = await _payload(request)
    action = str(data.get("action") or "")
    db = request.app[DB_KEY]
    try:
        player = await _at(request, Service.REPAIR)
        if action == "buy":
            mod = await buy_mod(db, player, str(data.get("code") or ""))
            done = {"title": mod.title, "price": mod.price, "star": star_of(mod.level)}
        elif action == "apply":
            result = await apply_mod(
                db, player, _int_field(data, "item_id"), str(data.get("code") or "")
            )
            done = {
                "title": result.owned.title,
                "mod": result.mod.title,
                "level": result.mod.level,
                "star": result.star,
                "value": result.value,
                "gain": result.gain,
                "item_id": result.owned.id,
            }
        else:
            return web.json_response({"error": "Мастер такого не делает."}, status=400)
    except (ModError, InventoryError) as error:
        return web.json_response({"error": str(error)}, status=409)

    config = request.app[CONFIG_KEY]
    mine = await db.list_mods(player.user_id)
    return web.json_response(
        {
            "card": build_card(player, config.bot_token, player.user_id),
            "workshop": build_workshop(player, mine),
            "done": done,
        }
    )


def daily_payload(visit) -> dict:
    """Окно входа: лестница месяца и то, что ждёт в руках."""
    return {
        "days": visit.days,
        "month": visit.month,
        "fresh": visit.fresh,
        # Есть ли что забрать и каким значком это сказать на карточке.
        # Адрес считает `art`, а не страница: все адреса картинок в
        # игре живут в одном месте. Два состояния — два файла, и
        # выбирает между ними сервер: он один знает про входы
        "ready": visit.has_gift,
        "icon": daily_icon(visit.has_gift),
        "next_day": visit.next_day,
        "resets_at": int(visit.resets_at),
        "ladder": ladder_view(visit),
        "waiting": [
            {
                "day": reward.day,
                "title": reward.title,
                "icon": reward.icon,
                "note": reward.note,
            }
            for reward in visit.waiting
        ],
    }


async def api_daily(request: web.Request) -> web.Response:
    """Забрать награду за вход. Место ни при чём — это не услуга города."""
    player = await _own_player(request)
    db = request.app[DB_KEY]
    try:
        taken = await claim(db, player)
    except DailyError as error:
        return web.json_response({"error": str(error)}, status=409)

    config = request.app[CONFIG_KEY]
    visit = await check_in(db, player)
    card = build_card(player, config.bot_token, player.user_id)
    card["daily"] = daily_payload(visit)
    return web.json_response(
        {
            "card": card,
            "done": {
                "credits": taken.credits,
                "potions": taken.potions,
                "mods": taken.mods,
                "rewards": [
                    {"title": one.title, "icon": one.icon, "day": one.day}
                    for one in taken.rewards
                ],
            },
        }
    )


async def api_ability(request: web.Request) -> web.Response:
    """Выбрать приём на своей ступени.

    Место тут ни при чём: приём выбирают где угодно, хоть в дороге. Это
    не услуга города, а рост бойца, и запирать его в локацию значило бы
    держать игрока с невыбранной развилкой до ближайшего клуба.
    """
    data = await _payload(request)
    player = await _own_player(request)
    try:
        ability = await learn_ability(
            request.app[DB_KEY], player, str(data.get("code") or ""),
            forget=str(data.get("forget") or ""),
        )
    except AbilityError as error:
        return web.json_response({"error": str(error)}, status=409)

    config = request.app[CONFIG_KEY]
    return web.json_response(
        {
            "card": build_card(player, config.bot_token, player.user_id),
            "done": {
                "code": ability.code,
                "title": ability.title,
                "icon": ability.icon,
                "note": ability.note,
            },
        }
    )


async def api_repair(request: web.Request) -> web.Response:
    """Починить вещь за кредиты."""
    data = await _payload(request)
    points = None if data.get("points") is None else _int_field(data, "points")
    db = request.app[DB_KEY]
    try:
        player = await _at(request, Service.REPAIR)
        result = await repair_item(
            db, player, _int_field(data, "item_id"), points, service=Service.REPAIR
        )
    except InventoryError as error:
        return web.json_response({"error": str(error)}, status=409)

    config = request.app[CONFIG_KEY]
    # Мастерская возвращается вместе с ответом, как у мастера и прилавка:
    # починенная вещь должна уйти из списка сразу, а не после того, как
    # игрок сам переоткроет дверь
    mine = await db.list_mods(player.user_id)
    return web.json_response(
        {
            "card": build_card(player, config.bot_token, player.user_id),
            "workshop": build_workshop(player, mine),
            "repair": {
                "points": result.points,
                "price": result.price,
                "degraded": result.degraded,
                "destroyed": result.destroyed,
            },
        }
    )


async def api_handin(request: web.Request) -> web.Response:
    """Сдать вещь обратно в лавку клуба за долю её цены."""
    data = await _payload(request)
    item_id = _int_field(data, "item_id")
    try:
        # Сдают там же, где купили: оружие оружейнику, одежду одёжнику.
        # Место спрашиваем по самой вещи, а не по тому, где боец стоит
        player = await _own_player(request)
        owned = player.find_gear(item_id)
        if owned is None:
            raise InventoryError("Такой вещи в инвентаре нет.")
        player = await _at(request, service_for(owned.code))
        title, paid = await hand_in(request.app[DB_KEY], player, item_id)
    except InventoryError as error:
        return web.json_response({"error": str(error)}, status=409)

    config = request.app[CONFIG_KEY]
    return web.json_response(
        {
            "card": build_card(player, config.bot_token, player.user_id),
            "shop": build_shop(player, _service_here(player) or Service.CLOTHES),
            "handin": {"title": title, "paid": paid, "credits": player.credits},
        }
    )


async def api_shop(request: web.Request) -> web.Response:
    """Прилавок того магазина, в котором боец стоит."""
    try:
        player = await _own_player(request)
    except InventoryError as error:  # pragma: no cover - витрина боем не занята
        return web.json_response({"error": str(error)}, status=409)
    if player.arrive():
        await request.app[DB_KEY].save_player(player)
    service = _service_here(player)
    # Витрина — единственное место, где услуга не задана заранее: какой
    # магазин открылся, тем и торгуют. Поэтому и проверка своя
    if player.in_transit():
        raise TravelError(
            f"Ты в дороге — идти ещё {format_duration(player.road_left())}."
        )
    if service not in SHOP_SERVICES:
        return web.json_response({"error": "Здесь ничем не торгуют."}, status=409)
    return web.json_response(build_shop(player, service))


async def api_buy(request: web.Request) -> web.Response:
    """Купить вещь: она уходит в инвентарь, надевать — в карточке."""
    data = await _payload(request)
    code = str(data.get("code") or "")
    potion = get_potion(code)
    try:
        # Оружие берут у оружейника, склянки в аптеке, остальное у
        # одёжника: спрашиваем ровно то место, где эта вещь и лежит
        service = service_for(code)
        player = await _at(request, service)
        if potion is not None:
            await buy_potion(request.app[DB_KEY], player, code, service)
            # Склянку не надевают — её пьют, поэтому и подсказка другая
            bought = {
                "code": potion.code,
                "title": potion.title,
                "price": player.price_here(potion.price, now_ts(), service),
                "can_equip": False,
                "consumable": True,
            }
        else:
            item = await buy(request.app[DB_KEY], player, code, service)
            bought = {
                "code": item.code,
                "title": item.title,
                "price": player.price_here(item.item.price, now_ts(), service),
                "can_equip": player.can_equip(item.item),
                "consumable": False,
            }
    except (InventoryError, PotionError) as error:
        return web.json_response({"error": str(error)}, status=409)

    config = request.app[CONFIG_KEY]
    return web.json_response(
        {
            "shop": build_shop(player, _service_here(player) or Service.CLOTHES),
            "card": build_card(player, config.bot_token, player.user_id),
            "bought": bought,
        }
    )


async def api_use(request: web.Request) -> web.Response:
    """Выпить эликсир из рюкзака."""
    data = await _payload(request)
    code = str(data.get("code") or "")
    try:
        player = await _own_player(request)
        result = await use_potion(request.app[DB_KEY], player, code)
    except (InventoryError, PotionError) as error:
        return web.json_response({"error": str(error)}, status=409)

    config = request.app[CONFIG_KEY]
    return web.json_response(
        {
            "card": build_card(player, config.bot_token, player.user_id),
            "used": {
                "code": result.potion.code,
                "title": result.potion.title,
                "healed": result.healed,
                "extended": result.extended,
                "seconds_left": result.seconds_left(),
                "left": result.left,
                "replaced": [potion.title for potion in result.replaced],
            },
        }
    )


async def api_upgrade(request: web.Request) -> web.Response:
    """Разложить свободные очки по характеристикам."""
    data = await _payload(request)
    try:
        player = await _own_player(request)
        gain = await spend_points(request.app[DB_KEY], player, data)
    except (InventoryError, UpgradeError) as error:
        return web.json_response({"error": str(error)}, status=409)

    config = request.app[CONFIG_KEY]
    return web.json_response(
        {
            "card": build_card(player, config.bot_token, player.user_id),
            "spent": {stat.value: gain.get(stat) for stat in ALL_STATS},
            "left": player.free_points,
        }
    )


async def api_mastery(request: web.Request) -> web.Response:
    """Разложить очки владения оружием.

    Заявка приходит пачкой: боец раскладывает очки на экране, видит
    итог и подтверждает. Сервер считает остаток заново — страница тоже
    считает, но только чтобы не рисовать мёртвых кнопок.
    """
    data = await _payload(request)
    try:
        player = await _own_player(request)
        spent = await mastery_spend(request.app[DB_KEY], player, data)
    except (InventoryError, MasteryError) as error:
        return web.json_response({"error": str(error)}, status=409)

    config = request.app[CONFIG_KEY]
    return web.json_response(
        {
            "card": build_card(player, config.bot_token, player.user_id),
            "spent": spent,
        }
    )


async def api_magic(request: web.Request) -> web.Response:
    """Элитный магазин: товар только за звёзды."""
    try:
        player = await _at(request, Service.PREMIUM)
    except InventoryError as error:  # pragma: no cover - лавка боем не занята
        return web.json_response({"error": str(error)}, status=409)
    claimed = await promo_taken(request.app[DB_KEY], player.user_id)
    return web.json_response(build_magic(player, promo_claimed=claimed))


async def api_pro(request: web.Request) -> web.Response:
    """Забрать подписку по акции. Идёт ли акция — решает сервер, не страница."""
    try:
        player = await _own_player(request)
        grant = await claim_free_pro(request.app[DB_KEY], player)
    except (InventoryError, ProError) as error:
        return web.json_response({"error": str(error)}, status=409)

    config = request.app[CONFIG_KEY]
    return web.json_response(
        {
            "card": build_card(player, config.bot_token, player.user_id),
            "magic": build_magic(player, promo_claimed=True),
            "pro": {
                "days": grant.offer.days,
                "renewed": grant.renewed,
                "seconds_left": grant.seconds_left(),
            },
        }
    )


async def api_promo(request: web.Request) -> web.Response:
    """Применить промокод. Что он даёт и действует ли — решает сервер.

    Отказ приходит тем же текстом, каким его увидит игрок: «такого кода
    нет» и «уже применял» — разные вещи, и путать их не нужно. А вот
    того, какие коды бывают, страница не знает и знать не должна: код
    называют снаружи игры, и подобрать его перебором по прилавку нельзя.
    """
    body = await _payload(request)
    try:
        player = await _own_player(request)
        code, grant = await redeem_code(
            request.app[DB_KEY], player, str(body.get("code") or "")
        )
    except (InventoryError, ProError) as error:
        return web.json_response({"error": str(error)}, status=409)

    config = request.app[CONFIG_KEY]
    claimed = await promo_taken(request.app[DB_KEY], player.user_id)
    return web.json_response(
        {
            "card": build_card(player, config.bot_token, player.user_id),
            "magic": build_magic(player, promo_claimed=claimed),
            "promo": {
                "code": code.code,
                "title": grant.offer.tier.title,
                "term": code.term_text,
                "days": code.days,
                "renewed": grant.renewed,
                "seconds_left": grant.seconds_left(),
            },
        }
    )


# Сколько бойцов отдаём поиску за раз. Двадцать — столько, сколько
# просматривают глазами: длиннее список уже не выбирают, а листают
SEARCH_LIMIT = 20


async def api_club(request: web.Request) -> web.Response:
    """Список игроков: все записанные, пятьдесят бойцов за раз.

    Номер страницы приходит со страницы, а смещение считает сервер: он
    же держит и размер страницы. Мусор в номере — первая страница: это
    не повод отвечать отказом на список клуба.

    `level` режет список до одной ступени, `sort=name` ставит его по
    алфавиту. Место при этом не рисуется вовсе: место даёт ELO по всему
    клубу, и «пятый» в алфавитном или отфильтрованном списке означал бы
    не то, что в нём написано. ELO в строке остаётся — оно свойство
    бойца, а не порядка строк.
    """
    viewer = await _viewer(request)
    db = request.app[DB_KEY]
    level = max(0, _whole(request.query.get("level"), 0))
    by_name = request.query.get("sort") == "name"
    total = await db.count_players(level=level)
    pages = max(1, -(-total // PAGE))
    page = min(max(1, _whole(request.query.get("page"), 1)), pages)
    offset = (page - 1) * PAGE
    players = await db.rated_players(
        offset=offset, limit=PAGE, level=level, by_name=by_name
    )
    config = request.app[CONFIG_KEY]
    body = build_club(
        players, viewer.user_id, config.bot_token,
        offset=offset, total=total,
        places=not by_name and not level,
    )
    body["level"] = level
    body["sort"] = "name" if by_name else "rating"
    body["levels"] = await db.level_spread()
    return web.json_response(body)


async def api_ladder(request: web.Request) -> web.Response:
    """Рейтинг недели: кто провёл десять боёв и на каком стоит месте.

    Всякий взгляд на рейтинг сперва досчитывает его до «сейчас»:
    закрывает кончившиеся недели и доплачивает всё, за что ещё не
    платили. Часов, которые будили бы бота в полдень воскресенья, в
    клубе нет — и выплата поэтому не ждёт их, а догоняет сама. Сорвись
    она — экран всё равно откроется: рейтинг показать важнее, чем
    доплатить именно сейчас, и доплатит следующий взгляд.

    Показывается идущая неделя и считается на ходу: пока она идёт, её
    рейтинг меняется с каждым боем, и держать его в таблице значило бы
    иметь второе, всегда немного устаревшее мнение о том же самом.
    Прошлая неделя приходит отдельной строкой `last` — тем, что боец за
    неё получил.

    Места считаются по всему рейтингу и только потом от него
    отрезается страница: страница, считающая места сама, написала бы на
    второй единицу вместо пятьдесят первого.
    """
    viewer = await _viewer(request)
    db = request.app[DB_KEY]
    config = request.app[CONFIG_KEY]
    now = now_ts()
    try:
        await settle_due(db, now)
    except Exception:  # pragma: no cover - выплата не стоит экрана
        logger.exception("Недельный рейтинг не досчитался")

    ranked = await live_week(db, now)
    pages = max(1, -(-len(ranked) // PAGE))
    page = min(max(1, _whole(request.query.get("page"), 1)), pages)
    offset = (page - 1) * PAGE
    shown = ranked[offset:offset + PAGE]
    players = await db.players_in([one.user_id for _, one in shown])

    body = build_ladder(
        shown,
        players,
        viewer.user_id,
        config.bot_token,
        now=now,
        mine=await my_week(db, viewer.user_id, now),
        my_place=next(
            (place for place, one in ranked if one.user_id == viewer.user_id), 0
        ),
        offset=offset,
        total=len(ranked),
        page_size=PAGE,
    )
    body["period"] = week_key(now)
    # Чем кончилась прошлая неделя: награда приходит сама, и без этой
    # строки игрок видел бы в кармане лишние кредиты без объяснения
    body["last"] = build_payout(
        await db.place_of(week_key(week_opens(now) - 1), viewer.user_id)
    )
    return web.json_response(body)


# Каталоги, карточки которых бармен просит открыть. Для каждого — чья
# это услуга, в каком доме её спрашивать и как проверить, что код
# настоящий. Проверка обязательна: иначе задание закрывалось бы запросом
# с выдуманным кодом, не показав игроку ни строчки
SEEN_CATALOGS: dict[str, tuple[Service, str]] = {
    # Приёмы: школа боевых искусств одна на город
    "dojo": (Service.DOJO, ""),
    # Машины: услуга открыта и в полицейском гараже, и в таксопарке, а
    # каталог с ценами и условиями — только в салоне
    "cars": (Service.CARS, "car_dealership"),
}


def _seen_has(catalog: str, code: str) -> bool:
    """Есть ли такой код в этом каталоге."""
    if catalog == "dojo":
        from bot.content.abilities import ABILITIES

        return any(one.code == code for one in ABILITIES)
    if catalog == "cars":
        from bot.game.cars import CARS

        return any(one.code == code for one in CARS)
    return False  # pragma: no cover - каталог без проверки не заводится


async def api_seen(request: web.Request) -> web.Response:
    """Боец открыл карточку из каталога — приёма или машины.

    Это не посещение: войти в школу и прочитать условия изучения приёма
    — разные дела, и у бармена задание про второе. Карточку рисует
    страница из уже приехавшего каталога, поэтому сама она сказать
    серверу «я её открыл» не может иначе как этим запросом.

    Запрос поэтому проверяется как всякий другой: боец должен стоять в
    нужном доме, а код — быть настоящим кодом из каталога. Без второго
    задание закрывалось бы строкой, набранной наугад.
    """
    data = await _payload(request)
    catalog = str(data.get("catalog") or "")
    code = str(data.get("code") or "")
    rule = SEEN_CATALOGS.get(catalog)
    if rule is None:
        return web.json_response({"error": "Такого каталога нет."}, status=400)
    service, place = rule
    player = await _at(request, service)
    if place and player.where(now_ts()) != place:
        return web.json_response(
            {"error": "Этот каталог смотрят в другом месте."}, status=409
        )
    if not _seen_has(catalog, code):
        return web.json_response({"error": "Такой карточки нет."}, status=404)
    await notice_seen(request.app[DB_KEY], player, catalog)
    return web.json_response({"seen": catalog, "code": code})


async def api_players(request: web.Request) -> web.Response:
    """Поиск бойца по прозвищу: часть ника — список совпавших.

    Пустой запрос отдаёт пустой список, а не весь клуб: поиск, который
    без слова показывает всех, — это уже не поиск, а картотека.
    """
    viewer = await _viewer(request)
    found = await request.app[DB_KEY].search_players(
        request.query.get("q", ""), limit=SEARCH_LIMIT
    )
    config = request.app[CONFIG_KEY]
    return web.json_response(
        build_search(found, viewer.user_id, config.bot_token)
    )


def _whole(text: str | None, fallback: int = 0) -> int:
    """Целое из строки запроса. Мусор — это `fallback`, а не отказ."""
    try:
        return int(str(text))
    except (TypeError, ValueError):
        return fallback


# ---------- бои ----------


async def _fighter(request: web.Request):
    """Боец, который смотрит на вкладку боёв. Без персонажа драться нечем."""
    viewer = await _viewer(request)
    player = await request.app[DB_KEY].get_player(viewer.user_id)
    if player is None:
        raise web.HTTPNotFound(text="У тебя ещё нет персонажа")
    return player


async def _trainer_call(
    request: web.Request, player: Player, duels: DuelService | None
) -> dict[str, Any] | None:
    """Заявка Тренера для вкладки «Бои», если её есть кому показать.

    Здоровье Тренера лежит в базе и затягивается часами клуба, поэтому
    заявку нельзя собрать из одной сессии боёв: за ней нужно сходить к
    его записи. Записи может ещё не быть — она и заводится здесь, при
    первом взгляде на ринг.

    Кому заявку видно, решает `trainer_row`, а не эта ручка: правило
    одно, и второй его копией они однажды разошлись бы.
    """
    if duels is None:
        return None
    trainer = await ensure_trainer(request.app[DB_KEY])
    return trainer_row(trainer, player, busy=duels.is_busy(TRAINER_ID))


async def _squad_calls(
    request: web.Request, player: Player, duels: DuelService | None
) -> list[dict[str, Any]]:
    """Строки своих бойцов для вкладки «Бои».

    Отряд живёт в базе, а не в сессии боёв, поэтому за ним ходят сюда.
    Пустой отряд — пустой список: у большинства новичков его и нет.
    """
    from bot.squad_service import fighters
    from bot.webapp.fight import spar_row

    if duels is None:
        return []
    return [
        spar_row(row, npc, player, busy=bool(duels.is_busy(npc.user_id)))
        for row, npc in await fighters(request.app[DB_KEY], player.user_id)
    ]


async def api_fights(request: web.Request) -> web.Response:
    """Состояние вкладки «Бои» целиком: вызовы, свой вызов или идущий бой.

    Страница опрашивает эту ручку раз в пару секунд, поэтому ответ всегда
    полный: по нему видно, что рисовать, и не нужно помнить, что было.
    """
    player = await _fighter(request)
    duels = request.app.get(DUELS_KEY)
    return web.json_response(
        build_fights(
            player,
            duels,
            await _trainer_call(request, player, duels),
            await _squad_calls(request, player, duels),
        )
    )


async def api_fight(request: web.Request) -> web.Response:
    """Действие на ринге: бросить вызов, принять, выйти, ударить, закрыть итог."""
    player = await _at(request, Service.FIGHT, own=False)
    duels = request.app.get(DUELS_KEY)
    if duels is None:  # pragma: no cover - бот без сервиса боёв не поднимается
        return web.json_response({"error": "Бои сейчас недоступны."}, status=503)

    data = await _payload(request)
    action = str(data.get("action", ""))
    try:
        if action == "open":
            await duels.open_challenge(
                None, None, player, mode=mode_of(str(data.get("mode", "")))
            )
        elif action == "cancel":
            await duels.withdraw_challenge(player.user_id)
        elif action == "join":
            await duels.accept_challenge(_int_field(data, "challenge_id"), player)
        elif action == "spar":
            # Спарринг со своим бойцом. Живого вызова за ним тоже нет:
            # зовут своего, и он выходит сразу. Режим идёт от кнопки —
            # у своего бойца их две, на кулаки и на оружие
            await duels.start_spar(
                player,
                _int_field(data, "npc"),
                mode=mode_of(str(data.get("mode", ""))),
            )
        elif action == "lesson":
            # Урок у Тренера. Живого вызова за ним нет: заявка следует из
            # его состояния, и принять её — значит сразу встать на ринг
            await duels.start_trainer_duel(player)
        elif action == "go":
            # Гонг даёт тот, кто звал: соперник вышел, и его надо разглядеть
            duel = duels.duel_of_user(player.user_id)
            if duel is None:
                raise DuelError("Этого боя уже нет.")
            await duels.confirm_duel(duel.id, player.user_id)
        elif action == "back":
            duel = duels.duel_of_user(player.user_id)
            if duel is None:
                raise DuelError("Этого боя уже нет.")
            await duels.decline_duel(duel.id, player.user_id)
        elif action == "done":
            # Итог прочитан — убираем его с экрана
            duels.forget_result(player.user_id)
        elif action == "turn":
            # Ход целиком: удар каждой рукой и блок уходят одной кнопкой
            # «Вперёд!». Порядок важен — блок последним, чтобы выбор считался
            # готовым только когда выбрано всё.
            duel = duels.duel_of_user(player.user_id)
            if duel is None:
                raise DuelError("Ты сейчас не на ринге.")
            hands = _hands(data)
            block = str(data.get("block", ""))
            fighter = duel.fighters.get(player.user_id)
            need = fighter.attacks_per_round if fighter else 1
            if len(hands) < need or not block:
                raise DuelError("Выбери и удар, и блок.")
            for hand, zone in sorted(hands.items()):
                await duels.handle_choice(
                    duel.id, player.user_id, "attack", zone, hand
                )
            await duels.handle_choice(duel.id, player.user_id, "block", block)
        elif action == "auto":
            # Автобой: кнопка одна и на включение, и на выключение.
            # Включение бьёт сразу — за этим его и жмут, — а каждый
            # следующий ход берёт экран, досмотрев размен. Разбор — в
            # `bot/game/autofight.py`
            duel = duels.duel_of_user(player.user_id)
            if duel is None:
                raise DuelError("Ты сейчас не на ринге.")
            await duels.auto.switch(duel, player.user_id)
        elif action == "auto_turn":
            # Экран досмотрел размен, выждал задержку и просит ударить.
            # Выключенный автобой не бьёт: отсчёт мог начаться до того,
            # как игрок нажал «стоп», и прийти уже после
            duel = duels.duel_of_user(player.user_id)
            if duel is None:
                raise DuelError("Ты сейчас не на ринге.")
            await duels.auto.play_if_on(duel, player.user_id)
        elif action == "ability":
            duel = duels.duel_of_user(player.user_id)
            if duel is None:
                raise DuelError("Ты сейчас не на ринге.")
            await duels.use_ability(
                duel.id, player.user_id, str(data.get("code", ""))
            )
        elif action in {"attack", "block"}:
            duel = duels.duel_of_user(player.user_id)
            if duel is None:
                raise DuelError("Ты сейчас не на ринге.")
            await duels.handle_choice(
                duel.id, player.user_id, action, str(data.get("zone", ""))
            )
        else:
            return web.json_response({"error": "Непонятное действие."}, status=400)
    except DuelError as error:
        return web.json_response({"error": str(error)}, status=409)

    fresh = await request.app[DB_KEY].get_player(player.user_id)
    whom = fresh or player
    return web.json_response(
        build_fights(whom, duels, await _trainer_call(request, whom, duels))
    )


# ---------- комиссионка ----------


async def _market(request: web.Request, player) -> web.Response:
    lots = await request.app[DB_KEY].market_lots()
    return web.json_response(build_market(player, lots))


async def api_market(request: web.Request) -> web.Response:
    """Что лежит на комиссии, что там твоего и что можно выставить."""
    player = await _at(request, Service.MARKET)
    return await _market(request, player)


async def api_market_action(request: web.Request) -> web.Response:
    """Выставить свою вещь, снять её с продажи или купить чужую."""
    db = request.app[DB_KEY]
    data = await _payload(request)
    action = str(data.get("action", ""))
    try:
        player = await _own_player(request)
        if action == "sell":
            await sell_lot(
                db, player, _int_field(data, "item_id"), _int_field(data, "price")
            )
        elif action == "withdraw":
            await withdraw_lot(db, player, _int_field(data, "lot_id"))
        elif action == "buy":
            await buy_lot(db, player, _int_field(data, "lot_id"))
        else:
            return web.json_response({"error": "Непонятное действие."}, status=400)
    except (InventoryError, MarketError) as error:
        return web.json_response({"error": str(error)}, status=409)

    return await _market(request, player)


# ---------- тренажёрный зал ----------


async def _gym_state(request: web.Request, player, said: str = "") -> dict:
    """Состояние зала целиком.

    Расписание в него входит полностью — оно выводится, а не читается, и
    стоит дешевле, чем отдельная ручка под него.
    """
    db = request.app[DB_KEY]
    moment = now_ts()
    rows = await progress_of(db, player)
    visit = await visit_of(db, player)
    slots = [slot.id for slot in schedule_from(moment)]
    body = build_gym(
        player,
        await db.gym_pass_of(player.user_id),
        rows,
        visit,
        await db.gym_slots_taken(player.user_id, slots),
        await db.gym_slots_crowd(slots),
        await day_count(db, player, moscow_day(moment).isoformat()),
        moment,
    )
    body["said"] = said
    return body


async def _in_gym(request: web.Request) -> tuple:
    """Боец в зале, с уже сведённой тренировкой.

    Пятнадцать минут сводятся здесь — в единственном месте, где на зал
    смотрят. Часов, которые обходили бы базу по будильнику, у клуба нет.
    """
    player = await _at(request, Service.TRAIN)
    return player, await gym_settle(request.app[DB_KEY], player)


async def api_gym(request: web.Request) -> web.Response:
    """Зал: абонемент, расписание, идущая тренировка и прогресс."""
    player, said = await _in_gym(request)
    return web.json_response(await _gym_state(request, player, said))


async def api_gym_action(request: web.Request) -> web.Response:
    """Купить абонемент, встать на тренировку, уйти с неё или улучшиться."""
    data = await _payload(request)
    action = str(data.get("action", ""))
    player, said = await _in_gym(request)
    db = request.app[DB_KEY]
    try:
        if action == "pass":
            ticket = await buy_pass(db, player, str(data.get("code") or ""))
            # Цену называем ту, что ушла с кошелька, а не ту, что в прайсе:
            # по карте она меньше, и назвать прайсовую значило бы соврать
            paid = player.price_here(ticket.price, now_ts(), Service.TRAIN)
            said = f"Абонемент на {ticket.title.lower()} куплен: −{paid} 💰."
        elif action == "join":
            visit = await gym_join(db, player)
            said = "Ты на тренировке. Пятнадцать минут — и очко твоё."
            if visit.price:
                said += f" Списано {visit.price} 💰 сверх абонемента."
        elif action == "leave":
            await gym_leave(db, player)
            said = "Ты ушёл с тренировки. Занятие потрачено."
        elif action == "upgrade":
            try:
                stat = Stat(str(data.get("stat") or ""))
            except ValueError as error:
                raise GymError("Такой характеристики нет.") from error
            grown = await upgrade(db, player, stat)
            said = (
                f"{grown.stat.title.capitalize()} выросла до {grown.value}. "
                f"Улучшений: {grown.ups} из {MAX_UPGRADES}."
            )
        else:
            return web.json_response({"error": "Непонятное действие."}, status=400)
    except GymError as error:
        return web.json_response({"error": str(error)}, status=409)

    # Кредиты и характеристики могли только что поменяться: перечитываем
    # бойца, чтобы зал и карточка говорили одно и то же
    config = request.app[CONFIG_KEY]
    fresh = await db.get_player(player.user_id) or player
    body = await _gym_state(request, fresh, said)
    body["card"] = build_card(fresh, config.bot_token, fresh.user_id)
    return web.json_response(body)


# ---------- страховая компания ----------


async def _insured(request: web.Request) -> tuple:
    """Боец в страховой, с уже сведённым автопродлением.

    Продление сводится здесь и в больнице — в двух местах, где полис
    смотрят или предъявляют. Часов, которые списывали бы кредиты по
    будильнику, в клубе нет: срок вышел, и это выясняется в ту минуту,
    когда за полисом пришли.
    """
    player = await _at(request, Service.INSURANCE)
    said = await settle(request.app[DB_KEY], player)
    return player, said


async def api_insurance(request: web.Request) -> web.Response:
    """Прилавок страховой: полис, его цена и что он даёт."""
    player, said = await _insured(request)
    body = build_insurance(player)
    body["said"] = said
    return web.json_response(body)


async def api_policy(request: web.Request) -> web.Response:
    """Оформить полис, продлить его или переключить автопродление."""
    data = await _payload(request)
    action = str(data.get("action") or "buy")
    player, said = await _insured(request)
    config = request.app[CONFIG_KEY]
    try:
        if action == "buy":
            deal = await buy_policy(request.app[DB_KEY], player)
            said = (
                f"Полис продлён на месяц. Списано {deal.price} 💰."
                if deal.renewed
                else f"Полис оформлен. Списано {deal.price} 💰."
            )
        elif action == "renew":
            on = bool(data.get("on"))
            await set_renew(request.app[DB_KEY], player, on)
            said = (
                "Автопродление включено: месяц будет продлеваться сам."
                if on
                else "Автопродление выключено: полис кончится в свой срок."
            )
        else:
            return web.json_response({"error": "Непонятное действие."}, status=400)
    except InsuranceError as error:
        return web.json_response({"error": str(error)}, status=409)

    body = build_insurance(player)
    body["said"] = said
    return web.json_response(
        {
            "card": build_card(player, config.bot_token, player.user_id),
            "insurance": body,
            "said": said,
        }
    )


# ---------- Vegas Банк ----------


def _span(request: web.Request, moment: int) -> tuple[int, int, int]:
    """Срок выписки из запроса: (дней, с, по) в секундах.

    Три вида запроса: ничего — месяц по умолчанию; `days` — готовый
    срок, ноль означает «всё время»; `since`/`until` — свой срок, и
    тогда число дней уже ни при чём.
    """
    since = _query_int(request, "since")
    until = _query_int(request, "until")
    if since or until:
        return 0, since, until
    days = request.query.get("days")
    if days is None:
        return STATEMENT_DAYS, moment - STATEMENT_DAYS * 24 * 60 * 60, 0
    span = max(0, _query_int(request, "days"))
    return span, (moment - span * 24 * 60 * 60) if span else 0, 0


def _query_int(request: web.Request, name: str) -> int:
    try:
        return int(request.query.get(name) or 0)
    except (TypeError, ValueError):
        return 0


async def _bank_state(request: web.Request, player, said: str = "") -> web.Response:
    """Ответ банка всегда один и тот же: банк целиком плюс карточка.

    Карточка едет вместе с банком потому, что деньги в ней и показаны: на
    экране банка их два кошелька, и разойтись им нельзя ни на кредит.
    """
    config = request.app[CONFIG_KEY]
    db = request.app[DB_KEY]
    moment = now_ts()
    # Выписка: за строками надо в базу, и сбор банка туда не ходит
    days, since, until = _span(request, moment)
    income, spent = await db.card_turnover(player.user_id, since, until)
    body = build_bank(
        player,
        moment,
        said,
        deposits=await db.deposits_of(player.user_id),
        loan=await db.loan_of(player.user_id),
        statement=statement_payload(
            await db.card_log(player.user_id, since, until),
            days=days,
            income=income,
            spent=spent,
            since=since if (days == 0 and since) else 0,
            until=until,
            now=moment,
        ),
    )
    body["card"] = build_card(player, config.bot_token, player.user_id)
    return web.json_response(body)


async def api_bank(request: web.Request) -> web.Response:
    """Банк: счёт, карта, банкомат и прайс скидок."""
    player = await _at(request, Service.BANK)
    return await _bank_state(request, player)


async def _bank_credit(db, player, action: str, data: dict) -> str:
    """Вклады и кредиты: открыть, снять, взять, погасить.

    Отказ банка — такой же отказ, как «не хватает кредитов», и едет он
    тем же путём: ловит его та же сеть, что и прочие банковские.
    """
    from bot.bank_service import BankError
    from bot.credit_service import (
        CreditError,
        close_deposit,
        open_deposit,
        repay,
        take_loan,
    )

    moment = now_ts()
    try:
        if action == "open_deposit":
            return await open_deposit(
                db, player, _int_field(data, "amount"),
                int(data.get("months", 0) or 0), moment,
            )
        if action == "close_deposit":
            return await close_deposit(
                db, player, int(data.get("id", 0) or 0), moment
            )
        if action == "loan":
            return await take_loan(
                db, player, _int_field(data, "amount"),
                int(data.get("months", 0) or 0), moment,
            )
        return await repay(db, player, moment)
    except CreditError as error:
        raise BankError(str(error)) from error


async def api_bank_action(request: web.Request) -> web.Response:
    """Открыть счёт, выпустить карту, положить, снять, перевести, выбрать."""
    data = await _payload(request)
    action = str(data.get("action") or "")
    db = request.app[DB_KEY]
    player = await _at(request, Service.BANK)
    try:
        if action == "account":
            number = await open_account(db, player)
            said = f"Счёт открыт: {number}. Ведение бесплатное."
        elif action == "card":
            price = await issue_card(db, player)
            said = (
                f"Карта Vegas Банка выпущена: −{price} 💰. "
                f"Первый год обслуживания уже в этой сотне."
            )
        elif action == "deposit":
            move = await deposit(db, player, _int_field(data, "amount"))
            said = f"На счёт: +{move.amount} 💰. Теперь на нём {move.balance} 💰."
        elif action == "withdraw":
            move = await withdraw(db, player, _int_field(data, "amount"))
            said = f"Наличными: +{move.amount} 💰. На счету {move.balance} 💰."
        elif action == "send":
            move, name = await send(
                db, player, str(data.get("number") or ""), _int_field(data, "amount")
            )
            said = f"Переведено {move.amount} 💰 бойцу {name}."
        elif action in ("open_deposit", "close_deposit", "loan", "repay"):
            said = await _bank_credit(db, player, action, data)
        else:
            return web.json_response({"error": "Непонятное действие."}, status=400)
    except BankError as error:
        return web.json_response({"error": str(error)}, status=409)

    # Деньги только что двигались: перечитываем бойца, чтобы банк и
    # карточка говорили одно и то же
    fresh = await db.get_player(player.user_id) or player
    return await _bank_state(request, fresh, said)


async def api_purse(request: web.Request) -> web.Response:
    """Чем боец платит. Место не спрашиваем — и не случайно.

    Выбрать кошелёк надо там, где стоит цена, то есть у любого прилавка
    города, а не только в банке. Услуги за этим нет: это предпочтение
    бойца, а не операция банка, и запирать его в одном доме значило бы
    гонять человека через полгорода, чтобы заплатить наличными.
    """
    data = await _payload(request)
    player = await _own_player(request)
    db = request.app[DB_KEY]
    try:
        purse = await choose_purse(db, player, str(data.get("purse") or ""))
    except BankError as error:
        return web.json_response({"error": str(error)}, status=409)

    config = request.app[CONFIG_KEY]
    return web.json_response(
        {
            "purse": purse,
            "said": (
                "Платим картой: скидки банка считаются."
                if purse == CARD
                else "Платим наличными: скидки по карте не будет."
            ),
            "card": build_card(player, config.bot_token, player.user_id),
        }
    )


# ---------- работа: агентство и смена ----------


async def _worker(request: web.Request, service: Service) -> tuple:
    """Боец на месте, с уже сведённой неделей.

    Неделя закрывается здесь — в единственных двух местах, куда за
    работой приходят. Часов, которые раздавали бы жалованье по
    будильнику, у клуба нет, как нет их у страховой и у зала.
    """
    player = await _at(request, service)
    return player, await work_settle(request.app[DB_KEY], player)


async def _hr_state(request: web.Request, player, said: str = "") -> web.Response:
    db = request.app[DB_KEY]
    config = request.app[CONFIG_KEY]
    body = build_hr(player, await vacancies(db, player))
    body["said"] = said
    body["card"] = build_card(player, config.bot_token, player.user_id)
    return web.json_response(body)


# ---------- автошкола и участок ----------


async def _school_state(
    request: web.Request, player, said: str = "", attempt: dict | None = None
) -> web.Response:
    config = request.app[CONFIG_KEY]
    body = build_school(player)
    body["said"] = said
    # Чем кончился ответ: верен ли он и не кончился ли билет. Это
    # единственное, что страница узнаёт про ответы, — верного варианта
    # среди этого нет
    body["attempt"] = attempt or {}
    body["card"] = build_card(player, config.bot_token, player.user_id)
    return web.json_response(body)


async def api_school(request: web.Request) -> web.Response:
    """Автошкола: курс, обратный отсчёт учёбы и билет."""
    player = await _at(request, Service.SCHOOL)
    return await _school_state(request, player)


async def api_school_action(request: web.Request) -> web.Response:
    """Записаться на курс, сесть за билет или ответить на вопрос."""
    data = await _payload(request)
    action = str(data.get("action") or "")
    db = request.app[DB_KEY]
    player = await _at(request, Service.SCHOOL)
    attempt: dict | None = None
    try:
        if action == "enroll":
            await school_enroll(db, player)
            said = (
                "Ты записан на курс. Три дня на правила — и приходи "
                "на экзамен."
            )
        elif action == "exam":
            await school_exam(db, player)
            said = "Билет открыт. Пятнадцать минут пошли."
        elif action == "answer":
            done = await school_answer(db, player, int(data.get("option", -1)))
            attempt = {
                "right": done.right,
                "done": done.done,
                "passed": done.passed,
                "wrong": done.wrong,
                "step": done.step,
            }
            if done.done and done.passed:
                said = (
                    f"Экзамен сдан: ошибок {done.wrong}. "
                    "За правами — в полицейский участок."
                )
            elif done.done:
                said = "Две ошибки — экзамен не сдан. Приходи на пересдачу."
            else:
                said = ""
        else:
            return web.json_response({"error": "Непонятное действие."}, status=400)
    except SchoolError as error:
        return web.json_response({"error": str(error)}, status=409)
    except (TypeError, ValueError):
        return web.json_response({"error": "Непонятный ответ."}, status=400)

    fresh = await db.get_player(player.user_id) or player
    return await _school_state(request, fresh, said, attempt)


async def _police_state(
    request: web.Request, player, said: str = ""
) -> web.Response:
    db = request.app[DB_KEY]
    config = request.app[CONFIG_KEY]
    # Неделю участка сводит тот, кто пришёл смотреть: часов у клуба нет
    await police_settle(db, now_ts())
    body = build_police(player)
    body.update(await build_police_board(db, player, now_ts()))
    if said:
        body["said"] = said
    body["card"] = build_card(player, config.bot_token, player.user_id)
    return web.json_response(body)


async def api_police(request: web.Request) -> web.Response:
    """Участок: бланк прав, дежурная часть и свои дела."""
    player = await _at(request, Service.POLICE)
    return await _police_state(request, player)


async def api_police_action(request: web.Request) -> web.Response:
    """Дела участка: заявление о нападении и возврат своих денег."""
    data = await _payload(request)
    action = str(data.get("action") or "")
    db = request.app[DB_KEY]
    player = await _at(request, Service.POLICE)
    try:
        if action == "report":
            said = await police_report(db, player, _int_field(data, "case"))
        elif action == "collect":
            said = await police_collect(db, player)
        elif action == "surrender":
            # Повинная: полсрока, дела закрыты, награбленное в участок.
            # Разбор — в `bot.police_service`
            said = await police_surrender(db, player)
            player = await db.get_player(player.user_id) or player
        elif action == "hire":
            # В полицию берут в полиции: тест агентства заменила академия
            place = await hire_at_house(db, player, str(data.get("job") or ""))
            said = f"Ты принят: {place.title}. Форму получишь на месте."
        elif action == "bid":
            said = await _bid_said(db, player, str(data.get("job") or ""))
        elif action == "unbid":
            seat = await withdraw_bid(db, player, str(data.get("job") or ""))
            said = f"Заявка отозвана: {seat.title}."
        elif action == "fine":
            said = await fine_driver(db, player, _int_field(data, "car"))
        elif action == "seize":
            # Перебитый номер: машину на склад, хозяину штраф. Берут на
            # месте, как и штрафуют
            said = await seize_restamped(db, player, _int_field(data, "car"))
        elif action == "deliver":
            said = await deliver_car(db, player, _int_field(data, "car"))
        elif action == "take":
            said = await take_from_thief(db, player, _int_field(data, "car"))
        elif action == "claim":
            said = await claim_car(db, player, _int_field(data, "car"))
        elif action == "file_theft":
            said = await file_theft(db, player, _int_field(data, "car"))
        elif action in ("park", "unpark"):
            # Стоянка у участка: городская, безопасная и платная. Берут
            # при постановке; забрать своё можно когда угодно и даром
            from bot.car_service import CarError, pick_up
            from bot.police_service import park_at_station

            code = str(data.get("car") or "")
            try:
                said = (
                    await park_at_station(db, player, code)
                    if action == "park"
                    else await pick_up(db, player, code)
                )
            except CarError as error:
                return web.json_response({"error": str(error)}, status=409)
        elif action == "take_kit":
            said = await duty_take(db, player, str(data.get("item") or ""))
        elif action == "hand_kit":
            given = await duty_hand_back(db, player, str(data.get("item") or ""))
            said = (
                "Форма сдана на склад." if given
                else "Сдавать нечего: на руках ничего нет."
            )
        elif action == "stash":
            said = await office_stash(db, player, _int_field(data, "item_id"))
        elif action == "unstash":
            said = await office_take(db, player, _int_field(data, "stored"))
        elif action == "split":
            # Как делить бонусный пулл — решает начальник, заранее и
            # один раз: в понедельник деньги уходят людям сами
            said = await police_split(db, player, str(data.get("split") or ""))
        else:
            return web.json_response({"error": "Непонятное действие."}, status=400)
    except (DutyError, PoliceError, WorkError) as error:
        return web.json_response({"error": str(error)}, status=409)
    except (TypeError, ValueError):
        return web.json_response({"error": "Непонятный ответ."}, status=400)
    fresh = await db.get_player(player.user_id) or player
    return await _police_state(request, fresh, said)


async def api_licence(request: web.Request) -> web.Response:
    """Получить права: бланк выдают в участке и один раз."""
    db = request.app[DB_KEY]
    player = await _at(request, Service.POLICE)
    try:
        await school_licence(db, player)
    except SchoolError as error:
        return web.json_response({"error": str(error)}, status=409)
    config = request.app[CONFIG_KEY]
    fresh = await db.get_player(player.user_id) or player
    body = build_police(fresh)
    body["said"] = "Права выданы. Бланк лежит в документах."
    body["card"] = build_card(fresh, config.bot_token, fresh.user_id)
    return web.json_response(body)


async def api_hr(request: web.Request) -> web.Response:
    """Доска агентства: пять мест города и что с ними у этого бойца."""
    player, said = await _worker(request, Service.HIRE)
    return await _hr_state(request, player, said)


async def api_hr_action(request: web.Request) -> web.Response:
    """Взять вопросы, подать заявку с ответами или уйти с работы."""
    data = await _payload(request)
    action = str(data.get("action") or "")
    db = request.app[DB_KEY]
    player, said = await _worker(request, Service.HIRE)
    attempt = None
    try:
        if action == "quiz":
            code = str(data.get("code") or "")
            if not quiz_payload(code):
                return web.json_response(
                    {"error": "Такой вакансии в агентстве нет."}, status=409
                )
            body = build_hr(player, await vacancies(db, player))
            body["quiz"] = quiz_payload(code)
            body["code"] = code
            return web.json_response(body)
        if action == "apply":
            answers = [int(one) for one in data.get("answers") or []]
            done = await work_apply(
                db, player, str(data.get("code") or ""), answers
            )
            attempt = {
                "hired": done.hired,
                "right": done.right,
                "total": done.total,
                "need": done.need,
                "title": done.vacancy.title,
                "account": done.account,
            }
            said = (
                f"Тебя взяли: {done.vacancy.title}. "
                f"{done.right} из {done.total} верных."
                if done.hired
                else (
                    f"Не взяли: {done.right} из {done.total}, "
                    f"а нужно {done.need}. Вернуться можно через неделю."
                )
            )
            if done.account:
                said += f" Открыт счёт {done.account} — на него придёт жалованье."
        elif action == "quit":
            gone = await work_quit(db, player)
            said = f"Ты ушёл с места «{gone.title}». Вакансия снова в агентстве."
        else:
            return web.json_response({"error": "Непонятное действие."}, status=400)
    except (WorkError, ValueError) as error:
        return web.json_response({"error": str(error)}, status=409)

    fresh = await db.get_player(player.user_id) or player
    config = request.app[CONFIG_KEY]
    body = build_hr(fresh, await vacancies(db, fresh))
    body["said"] = said
    body["attempt"] = attempt or {}
    body["card"] = build_card(fresh, config.bot_token, fresh.user_id)
    return web.json_response(body)


async def api_work(request: web.Request) -> web.Response:
    """Рабочее место: смена, часы за сутки и за неделю."""
    player, said = await _worker(request, Service.WORK)
    body = await build_work(request.app[DB_KEY], player)
    body["said"] = said
    return web.json_response(body)


async def api_work_action(request: web.Request) -> web.Response:
    """Встать на смену. Уйти с неё нельзя — боец заперт до конца часа."""
    data = await _payload(request)
    action = str(data.get("action") or "")
    db = request.app[DB_KEY]
    player, said = await _worker(request, Service.WORK)
    try:
        if action == "start":
            until = await start_shift(db, player)
            said = (
                f"Смена началась: {SHIFT_HOURS} часа. "
                "Из дома не выйти, пока она не кончится."
            )
            del until
        elif action == "hire":
            # В банк, в больницу, в часть и в суд берут на месте: тест
            # агентства тут заменил диплом
            place = await hire_at_house(db, player, str(data.get("job") or ""))
            said = f"Ты принят: {place.title}."
        elif action == "bid":
            said = await _bid_said(db, player, str(data.get("job") or ""))
        elif action == "unbid":
            seat = await withdraw_bid(db, player, str(data.get("job") or ""))
            said = f"Заявка отозвана: {seat.title}."
        else:
            return web.json_response({"error": "Непонятное действие."}, status=400)
    except WorkError as error:
        return web.json_response({"error": str(error)}, status=409)

    fresh = await db.get_player(player.user_id) or player
    config = request.app[CONFIG_KEY]
    body = await build_work(db, fresh)
    body["said"] = said
    body["card"] = build_card(fresh, config.bot_token, fresh.user_id)
    return web.json_response(body)


# ---------- рынок: обмен между бойцами ----------


async def _trade_state(request: web.Request, player) -> web.Response:
    """Ответ рынка всегда один и тот же: состояние целиком.

    Страница ничего не досчитывает сама — стол общий, и любая её догадка
    о том, что там теперь лежит, разошлась бы с чужой правкой.
    """
    return web.json_response(await build_trade(player, request.app.get(TRADE_KEY)))


async def api_trade(request: web.Request) -> web.Response:
    """Кто на рынке, кто тебя позвал и что лежит на столе."""
    player = await _at(request, Service.TRADE)
    return await _trade_state(request, player)


async def api_trade_action(request: web.Request) -> web.Response:
    """Позвать, согласиться, выложить, подтвердить или отказаться."""
    trades = request.app.get(TRADE_KEY)
    if trades is None:  # pragma: no cover - бот без службы обмена не живёт
        raise web.HTTPServiceUnavailable(text="Обмен сейчас не работает")
    data = await _payload(request)
    action = str(data.get("action", ""))
    player = await _at(request, Service.TRADE)
    try:
        if action == "invite":
            await trades.invite(player, _int_field(data, "user_id"))
        elif action == "accept":
            await trades.accept(player)
        elif action == "decline":
            trades.decline(player.user_id)
        elif action == "withdraw":
            trades.withdraw(player.user_id)
        elif action == "credits":
            trades.put_credits(player, _int_field(data, "credits"))
        elif action == "item":
            trades.put_item(
                player,
                str(data.get("kind", "")),
                str(data.get("key", "")),
                _int_field(data, "count"),
            )
        elif action == "confirm":
            await trades.ready(player)
        elif action == "unconfirm":
            trades.unconfirm(player)
        elif action == "cancel":
            trades.cancel(player)
        else:
            return web.json_response({"error": "Непонятное действие."}, status=400)
    except TradeError as error:
        return web.json_response({"error": str(error)}, status=409)

    # Кредиты и вещи могли только что переехать: перечитываем бойца, чтобы
    # на столе и в рюкзаке было то же, что в базе
    fresh = await request.app[DB_KEY].get_player(player.user_id)
    return await _trade_state(request, fresh or player)


# ---------- рейды ----------


def _raid_kind(player, raids) -> RaidKind:
    """Какой рейд собирают для этого бойца.

    Сначала тот, в котором он уже стоит: записался в казино, ушёл гулять
    — панель всё равно про казино. Иначе тот, что идёт в доме, где он
    сейчас, а издалека — подвал: про него и рассказывает экран, пока
    боец никуда не пришёл.
    """
    if raids is not None:
        mine = (
            raids.raid_of_user(player.user_id)
            or raids.result_of_user(player.user_id)
            or raids.lobby_of_user(player.user_id)
        )
        if mine is not None:
            return mine.kind
    kind = kind_at(player.where()) or CELLAR_RAID
    # Расписание на панели — то, по которому пустят: час начала назначает
    # мэр, и один экран с двумя часами врал бы одним из них
    return raids.city_kind(kind) if raids is not None else kind


async def _raid_state(request: web.Request, player) -> dict:
    """Состояние рейда плюс то, на каких условиях туда пустят."""
    raids = request.app.get(RAIDS_KEY)
    if raids is not None:
        # Час начала рейдов двигает мэр, и экран должен знать его
        # сегодняшний, а не тот, что служба слышала полминуты назад
        await raids.ask_the_city()
    kind = _raid_kind(player, raids)
    body = build_raid(
        player, raids, request.app[CONFIG_KEY].raid_lobby_timeout, kind
    )
    body["gate"] = await gate_payload(player, raids, kind)
    # Рейд открывается из своего дома. Состояние отдаём и издалека: по
    # нему видно, идёт ли рейд, за который боец записан
    here = get_location(player.where())
    body["here"] = here is not None and here.allows(Service.RAID)
    body["where"] = (get_location(kind.house) or here).title
    return body


async def api_raid(request: web.Request) -> web.Response:
    """Состояние раздела «Рейд» целиком: сбор, идущая волна или итог.

    Условия участия приезжают этим же ответом, поэтому успешный запрос
    экрана — это и есть знакомство с рейдом, о котором спрашивает
    бармен. Нажатие на дом на карте им не считается: там ещё не видно
    ни входа, ни наград.
    """
    player = await _fighter(request)
    state = await _raid_state(request, player)
    await notice_visit(request.app[DB_KEY], player, Service.RAID)
    return web.json_response(state)


async def api_raid_action(request: web.Request) -> web.Response:
    """Действие в рейде: собрать, записаться, выйти, ударить, закрыть итог."""
    player = await _at(request, Service.RAID, own=False)
    raids = request.app.get(RAIDS_KEY)
    if raids is None:  # pragma: no cover - бот без рейдов не поднимается
        return web.json_response({"error": "Рейды сейчас недоступны."}, status=503)

    data = await _payload(request)
    action = str(data.get("action", ""))
    try:
        # Пропуск списывается на входе. buy=1 — в рюкзаке пусто, и его
        # покупают тут же, в один шаг с согласием
        buy = bool(data.get("buy"))
        if action == "open":
            # Какой рейд собирают, решает дом: в казино спускаются к
            # боссу, на стадионе встречают фанатский сектор
            kind = kind_at(player.where())
            if kind is None:  # pragma: no cover - ручку сторожит Service.RAID
                raise RaidError("Здесь рейдов не бывает.")
            await raids.open_raid(None, None, player, kind, buy=buy)
        elif action == "join":
            await raids.join(_int_field(data, "lobby_id"), player, buy=buy)
        elif action == "leave":
            lobby = raids.lobby_of_user(player.user_id)
            if lobby is None:
                raise RaidError("Ты никуда не записан.")
            await raids.leave(lobby.id, player.user_id)
        elif action == "go":
            # Не ждём ни отсчёта, ни полного отряда: слово созвавшего
            lobby = raids.lobby_of_user(player.user_id)
            if lobby is None:
                raise RaidError("Ты никуда не записан.")
            await raids.start_now(lobby.id, player.user_id)
        elif action == "turn":
            # Ход целиком: удар каждой рукой и блок уходят одной кнопкой
            session = raids.raid_of_user(player.user_id)
            if session is None:
                raise RaidError("Ты сейчас не в рейде.")
            hands = _hands(data)
            block = str(data.get("block", ""))
            fighter = session.fighters.get(player.user_id)
            need = fighter.attacks_per_round if fighter else 1
            if len(hands) < need or not block:
                raise RaidError("Выбери и удар, и блок.")
            for hand, zone in sorted(hands.items()):
                await raids.handle_choice(
                    session.id, player.user_id, "attack", zone, hand
                )
            await raids.handle_choice(session.id, player.user_id, "block", block)
        elif action == "auto":
            session = raids.raid_of_user(player.user_id)
            if session is None:
                raise RaidError("Ты сейчас не в рейде.")
            await raids.auto.switch(session, player.user_id)
        elif action == "auto_turn":
            # Экран досмотрел волну, выждал задержку и просит ударить
            session = raids.raid_of_user(player.user_id)
            if session is None:
                raise RaidError("Ты сейчас не в рейде.")
            await raids.auto.play_if_on(session, player.user_id)
        elif action == "ability":
            session = raids.raid_of_user(player.user_id)
            if session is None:
                raise RaidError("Ты сейчас не в рейде.")
            await raids.use_ability(
                session.id, player.user_id, str(data.get("code") or "")
            )
        elif action == "done":
            raids.forget_result(player.user_id)
        else:
            return web.json_response({"error": "Непонятное действие."}, status=400)
    except RaidError as error:
        return web.json_response({"error": str(error)}, status=409)

    fresh = await request.app[DB_KEY].get_player(player.user_id)
    return web.json_response(await _raid_state(request, fresh or player))


# ---------- групповые бои ----------


async def api_battle(request: web.Request) -> web.Response:
    """Состояние раздела «Отряд»: сбор, идущий раунд или итог."""
    player = await _fighter(request)
    return web.json_response(
        await build_battle(
            request.app[DB_KEY], player, request.app.get(BATTLES_KEY)
        )
    )


async def api_battle_action(request: web.Request) -> web.Response:
    """Действие в групповом бою: собрать, записаться, выйти, ударить."""
    from bot.game.battle import BattleKind, level_range, wait_seconds
    from bot.game.modes import FightMode

    # Отряд собирают там же, где дерутся один на один
    player = await _at(request, Service.FIGHT, own=False)
    battles = request.app.get(BATTLES_KEY)
    if battles is None:  # pragma: no cover - бот без групповых боёв не поднимается
        return web.json_response({"error": "Групповые бои недоступны."}, status=503)

    data = await _payload(request)
    action = str(data.get("action", ""))
    try:
        if action == "open":
            # Четыре вопроса созывающему: чем дерутся, сколько их,
            # какого уровня зовут и сколько ждут состав
            kind = BattleKind(str(data.get("kind") or BattleKind.TEAM.value))
            mode = FightMode(str(data.get("mode") or FightMode.ARMED.value))
            levels = level_range(str(data.get("levels") or ""), player.level)
            await battles.open_lobby(
                None, None, player, kind, _int_field(data, "size"),
                mode=mode,
                levels=levels,
                wait=wait_seconds(int(data.get("wait") or 0)),
            )
        elif action == "join":
            # Сторона важна только в командном бою: в мясорубке её нет
            await battles.join(
                _int_field(data, "lobby_id"), player, int(data.get("team") or 0)
            )
        elif action == "leave":
            lobby = battles.lobby_of_user(player.user_id)
            if lobby is None:
                raise BattleError("Ты никуда не записан.")
            await battles.leave(lobby.id, player.user_id)
        elif action in ("take", "bench"):
            # Свой столбец хозяин переигрывает, пока гонга нет: бойца
            # отряда можно оставить дома и взять обратно. Чужого не
            # трогает никто — служба смотрит на номер записавшегося
            lobby = battles.lobby_of_user(player.user_id)
            if lobby is None:
                raise BattleError("Ты никуда не записан.")
            await battles.set_party(
                lobby.id, player.user_id, _int_field(data, "npc"),
                take=action == "take",
            )
        elif action == "turn":
            # Ход целиком: удар каждой рукой и блок уходят одной кнопкой
            session = battles.battle_of_user(player.user_id)
            if session is None:
                raise BattleError("Ты сейчас не в групповом бою.")
            hands = _hands(data)
            block = str(data.get("block", ""))
            fighter = session.fighters.get(player.user_id)
            need = fighter.attacks_per_round if fighter else 1
            if len(hands) < need or not block:
                raise BattleError("Выбери и удар, и блок.")
            for hand, zone in sorted(hands.items()):
                await battles.handle_choice(
                    session.id, player.user_id, "attack", zone, hand
                )
            await battles.handle_choice(session.id, player.user_id, "block", block)
        elif action == "auto":
            session = battles.battle_of_user(player.user_id)
            if session is None:
                raise BattleError("Ты сейчас не в групповом бою.")
            await battles.auto.switch(session, player.user_id)
        elif action == "auto_turn":
            # Экран досмотрел раунд, выждал задержку и просит ударить
            session = battles.battle_of_user(player.user_id)
            if session is None:
                raise BattleError("Ты сейчас не в групповом бою.")
            await battles.auto.play_if_on(session, player.user_id)
        elif action == "ability":
            session = battles.battle_of_user(player.user_id)
            if session is None:
                raise BattleError("Ты сейчас не в бою.")
            await battles.use_ability(
                session.id, player.user_id, str(data.get("code") or "")
            )
        elif action == "done":
            battles.forget_result(player.user_id)
        else:
            return web.json_response({"error": "Непонятное действие."}, status=400)
    except (BattleError, ValueError) as error:
        return web.json_response({"error": str(error)}, status=409)

    fresh = await request.app[DB_KEY].get_player(player.user_id)
    return web.json_response(
        await build_battle(request.app[DB_KEY], fresh or player, battles)
    )


async def api_raids_history(request: web.Request) -> web.Response:
    """Рейды бойца: с кем дрался, чем кончилось и что унёс."""
    viewer = await _viewer(request)
    db = request.app[DB_KEY]
    requested = request.query.get("user_id")
    target_id = (
        int(requested) if requested and requested.lstrip("-").isdigit()
        else viewer.user_id
    )
    rows = await db.raids_of(target_id)
    return web.json_response({"raids": [raid_row(row) for row in rows]})


async def api_history(request: web.Request) -> web.Response:
    """Бои бойца, разложенные по дням. Чужую историю смотреть можно."""
    viewer = await _viewer(request)
    db = request.app[DB_KEY]

    target_id = viewer.user_id
    requested = request.query.get("user_id")
    if requested and requested.lstrip("-").isdigit():
        target_id = int(requested)

    player = await db.get_player(target_id)
    if player is None:
        return web.json_response({"error": "Такого бойца нет."}, status=404)

    before = request.query.get("before")
    deeper = int(before) if before and before.isdigit() else None
    rows = await db.fights_of(target_id, before=deeper)
    # Рейды лежат в своей таблице и своей нумерации, поэтому вглубь списка
    # они не листаются: на первой странице их видно все, что были.
    raids = await db.raids_of(target_id) if deeper is None else []
    return web.json_response(
        build_history(rows, target_id, player.nickname, raids)
    )


async def api_fight_log(request: web.Request) -> web.Response:
    """Один бой по ходам: куда бил каждый и чем это кончилось."""
    viewer = await _viewer(request)
    db = request.app[DB_KEY]

    fight_id = request.match_info["fight_id"]
    row = await db.duel_by_id(int(fight_id)) if fight_id.isdigit() else None
    if row is None:
        return web.json_response({"error": "Такого боя не было."}, status=404)
    log = await db.duel_log(row["id"])
    return web.json_response(build_fight_log(row, log, viewer.user_id))


async def api_looks(request: web.Request) -> web.Response:
    """Гардероб: все образы, какой надет и что уже куплено."""
    try:
        player = await _own_player(request)
    except InventoryError as error:  # pragma: no cover - гардероб боем не занят
        return web.json_response({"error": str(error)}, status=409)
    return web.json_response(
        {"looks": await wardrobe(request.app[DB_KEY], player), "credits": player.credits}
    )


async def api_look(request: web.Request) -> web.Response:
    """Сменить образ на свой. Торговли здесь нет — она в городе."""
    data = await _payload(request)
    try:
        player = await _own_player(request)
        choice = await wear_look(
            request.app[DB_KEY], player, str(data.get("code") or ""), now_ts()
        )
    except (InventoryError, LookError) as error:
        return web.json_response({"error": str(error)}, status=409)

    config = request.app[CONFIG_KEY]
    return web.json_response(
        {
            "card": build_card(player, config.bot_token, player.user_id),
            "looks": await wardrobe(request.app[DB_KEY], player),
            "chosen": {
                "code": choice.look.code,
                "title": choice.look.title,
                "bought": choice.bought,
                "price": choice.look.price,
                "credits": choice.credits,
            },
        }
    )


async def _barber_state(
    request: web.Request, player, said: str = ""
) -> web.Response:
    from bot.webapp.looks import build_barber

    db = request.app[DB_KEY]
    config = request.app[CONFIG_KEY]
    body = await build_barber(db, player, now_ts())
    if said:
        body["said"] = said
    body["card"] = build_card(player, config.bot_token, player.user_id)
    return web.json_response(body)


async def api_barber(request: web.Request) -> web.Response:
    """Барбершоп и салон красоты: полка образов этого дома."""
    player = await _at(request, Service.LOOKS)
    return await _barber_state(request, player)


async def api_barber_action(request: web.Request) -> web.Response:
    """Купить образ в этом доме — и уйти с новым лицом."""
    from bot.looks_service import buy_look

    data = await _payload(request)
    action = str(data.get("action") or "")
    db = request.app[DB_KEY]
    player = await _at(request, Service.LOOKS)
    try:
        if action == "buy":
            choice = await buy_look(
                db,
                player,
                str(data.get("code") or ""),
                player.where(now_ts()),
                now_ts(),
            )
            said = (
                f"«{choice.look.title}» теперь твой навсегда и уже на тебе. "
                f"Осталось {choice.credits} 💰."
            )
        else:
            return web.json_response(
                {"error": "Непонятное действие."}, status=400
            )
    except LookError as error:
        return web.json_response({"error": str(error)}, status=409)
    except (TypeError, ValueError):
        return web.json_response({"error": "Непонятный ответ."}, status=400)

    fresh = await db.get_player(player.user_id) or player
    return await _barber_state(request, fresh, said)


async def api_topup(request: web.Request) -> web.Response:
    """Касса: сколько на счету и какие пачки кредитов есть."""
    viewer = await _viewer(request)
    player = await request.app[DB_KEY].get_player(viewer.user_id)
    if player is None:
        raise web.HTTPNotFound(text="У тебя ещё нет персонажа")
    return web.json_response(build_topup(player, request.app.get(STORE_KEY) is not None))


async def api_invoice(request: web.Request) -> web.Response:
    """Счёт на пачку кредитов: мини-апп открывает ссылку через openInvoice."""
    viewer = await _viewer(request)
    store: StoreService | None = request.app.get(STORE_KEY)
    if store is None:
        return web.json_response({"error": "Касса закрыта."}, status=503)

    data = await _payload(request)
    # Касса и лавка мага ходят в одну ручку, различаясь только видом товара
    kind = str(data.get("kind") or "pack")
    try:
        goods = store.check(f"{kind}:{data.get('code') or 'month'}")
        link = await store.invoice_link(goods, viewer.user_id)
    except StoreError as error:
        return web.json_response({"error": str(error)}, status=409)
    except Exception:  # pragma: no cover - Telegram не ответил
        logger.exception("Не удалось выставить счёт")
        return web.json_response(
            {"error": "Касса не отвечает. Попробуй ещё раз."}, status=502
        )
    return web.json_response(
        {
            "link": link,
            "code": getattr(goods, "code", kind),
            "stars": goods.stars,
        }
    )


# ---------- мафия: особняк и своя семья ----------


async def _opened_clan(db, config, player, clan_id: int) -> dict:
    """Открытый в особняке клан. Пусто — открыт список, а не клан.

    Чужой клан открывается одним составом: имущество и заявки — дела
    семьи, и в ответ они кладутся только своему. Прятать их на странице
    было бы не прятать: что уехало в браузер, то уже видно.
    """
    if not clan_id:
        return {}
    roster = await db.roster_of(clan_id)
    if roster is None:
        return {}
    standing = player.clan
    mine = bool(standing and standing.clan.id == clan_id)
    requests: list = []
    invites: list = []
    estate: dict = {}
    if mine:
        if standing is not None and standing.can_admin:
            requests = await db.petitions_of_clan(clan_id, Petition.REQUEST)
            invites = await db.petitions_of_clan(clan_id, Petition.INVITE)
        # Гараж, лицензии и недельная цель — туда же, на «Имущество»:
        # это дела дома семьи, и смотрят их там же, где сейф
        week = week_of(now_ts())
        attacks, paid = await db.clan_week(clan_id, week)
        from bot.car_service import mine as my_cars, parked_at
        from bot.game.cars import IN_CLAN

        estate = build_estate(
            player,
            await db.clan_items(clan_id),
            cars=await parked_at(db, IN_CLAN, clan_id, player),
            keys=await my_cars(db, player),
            licences=await _licences_of(db, player.user_id),
            attacks=attacks,
            paid=paid,
        )
    return build_clan_page(
        player, roster, requests, invites, estate, config.bot_token
    )


async def _clan_bonus(db, player) -> dict:
    """Бонусный пулл семьи этого бойца. Пусто — он сам по себе."""
    from bot.game.turf import owner_of_clan
    from bot.webapp.bonus import build_bonus

    if player.clan is None:
        return {}
    return await build_bonus(db, owner_of_clan(player.clan.clan.id), now_ts())


async def _licences_of(db, user_id: int) -> dict:
    """Лицензии бойца — для страницы семьи. Срока у них нет."""
    from bot.game.robbery import ATTACKS_PER_LICENCE, LICENCE_PRICE

    left, bought = await db.licences(user_id)
    return {
        "left": left,
        "bought": bought,
        "pack": ATTACKS_PER_LICENCE,
        "price": LICENCE_PRICE,
    }


async def _mansion_state(
    request: web.Request, player, said: str = "", clan_id: int = 0
) -> web.Response:
    db = request.app[DB_KEY]
    config = request.app[CONFIG_KEY]
    clans = await db.all_clans()
    knocks = await db.petitions_of_user(player.user_id, Petition.REQUEST)
    body = build_mansion(
        player,
        clans,
        knocks,
        config.bot_token,
        opened=await _opened_clan(db, config, player, clan_id),
    )
    # Тот же счёт недели, что и во вкладке семьи: особняк — дом семьи,
    # и смотреть на общее дело приходят сюда же
    body["bonus"] = await _clan_bonus(db, player)
    body["said"] = said
    body["card"] = build_card(player, config.bot_token, player.user_id)
    return web.json_response(body)


async def api_mansion(request: web.Request) -> web.Response:
    """Особняк мафии: список кланов, а по `clan` — и открытый клан."""
    player = await _at(request, Service.MAFIA)
    return await _mansion_state(
        request, player, clan_id=_query_int(request, "clan")
    )


async def api_mansion_action(request: web.Request) -> web.Response:
    """Дела особняка: завести клан, постучаться, уйти, сейф и хранилище.

    Сейф и полки — тоже дела особняка: общий карман лежит в доме семьи, и
    дойти до него надо ногами. Чины и заявки решают из карточки, и они
    остались на `/api/clan`.
    """
    data = await _payload(request)
    action = str(data.get("action") or "")
    db = request.app[DB_KEY]
    player = await _at(request, Service.MAFIA)
    try:
        if action == "found":
            clan = await clan_found(
                db,
                player,
                str(data.get("name") or ""),
                str(data.get("sign") or ""),
            )
            said = f"Клан «{clan.name}» заведён. Ты — Дон."
        elif action == "rename":
            said = await clan_rename(db, player, str(data.get("name") or ""))
        elif action == "apply":
            said = await clan_apply(db, player, int(data.get("clan", 0)))
        elif action == "withdraw":
            said = await clan_withdraw(db, player, int(data.get("clan", 0)))
        elif action == "leave":
            said = await clan_leave(db, player)
        elif action == "deposit":
            said = await clan_deposit(db, player, int(data.get("amount", 0)))
        elif action == "cash":
            said = await clan_cash(db, player, int(data.get("amount", 0)))
        elif action == "stash":
            said = await clan_stash(db, player, int(data.get("item", 0)))
        elif action == "take":
            said = await clan_take(db, player, int(data.get("item", 0)))
        elif action in ("park", "unpark"):
            said = await _clan_parking(db, player, action, data)
        elif action == "licence":
            # Лицензию на ограбление берут здесь и только свои: это
            # дело семьи, хоть платит за неё боец из своего кармана
            service = request.app.get(ROB_KEY)
            if service is None:  # pragma: no cover - служба заводится сама
                raise ClanError("Сейчас не до этого.")
            count = int(data.get("count", 1) or 1)
            left = await service.buy(player, count)
            said = (
                f"Лицензий выписано: {count}. Нападений на руках: {left}."
            )
        else:
            return web.json_response({"error": "Непонятное действие."}, status=400)
    except RobberyError as error:
        return web.json_response({"error": str(error)}, status=409)
    except ClanError as error:
        return web.json_response({"error": str(error)}, status=409)
    except (TypeError, ValueError):
        return web.json_response({"error": "Непонятный ответ."}, status=400)
    fresh = await db.get_player(player.user_id) or player
    # Какой клан был открыт, тот и остаётся: страница присылает его сама,
    # а ушедший из семьи возвращается к списку
    opened = int(data.get("open", 0) or 0)
    if action == "leave":
        opened = 0
    return await _mansion_state(request, fresh, said, clan_id=opened)


async def _family(db, player) -> tuple:
    """Состав семьи, заявки и приглашения — то, из чего собран «Состав».

    Заявки и приглашения спрашиваем только у старших: мафиози эти списки
    не решает, и тащить из базы чужие ники ради него незачем.
    """
    if player.clan is None:
        return None, [], []
    clan_id = player.clan.clan.id
    roster = await db.roster_of(clan_id)
    if not player.clan.can_admin:
        return roster, [], []
    return (
        roster,
        await db.petitions_of_clan(clan_id, Petition.REQUEST),
        await db.petitions_of_clan(clan_id, Petition.INVITE),
    )


async def _clan_state(request: web.Request, player, said: str = "") -> web.Response:
    db = request.app[DB_KEY]
    config = request.app[CONFIG_KEY]
    body = build_clan(player, *await _family(db, player), config.bot_token)
    # Бонусный пулл семьи: общий счёт недели видит каждый свой
    body["bonus"] = await _clan_bonus(db, player)
    body["said"] = said
    body["card"] = build_card(player, config.bot_token, player.user_id)
    return web.json_response(body)


async def api_clan(request: web.Request) -> web.Response:
    """Вкладка «Клан»: кто в семье, кто стучится и кого позвали.

    Места здесь нет нарочно: вкладка у бойца с собой, и бежать ради
    заявки через весь город в особняк незачем.
    """
    player = await _own_player(request)
    return await _clan_state(request, player)


async def api_clan_action(request: web.Request) -> web.Response:
    """Дела семьи: заявки, приглашения, чины и передача дел."""
    data = await _payload(request)
    action = str(data.get("action") or "")
    db = request.app[DB_KEY]
    player = await _own_player(request)
    try:
        if action == "approve":
            said = await clan_approve(db, player, int(data.get("user", 0)))
        elif action == "decline":
            said = await clan_decline(db, player, int(data.get("user", 0)))
        elif action == "invite":
            said = await clan_invite(db, player, str(data.get("nickname") or ""))
        elif action == "expel":
            said = await clan_expel(db, player, int(data.get("user", 0)))
        elif action == "promote":
            said = await clan_promote(db, player, int(data.get("user", 0)))
        elif action == "demote":
            said = await clan_demote(db, player, int(data.get("user", 0)))
        elif action == "handover":
            said = await clan_handover(
                db, player, int(data.get("user", 0)), str(data.get("keep") or "capo")
            )
        elif action == "accept":
            said = await clan_accept(db, player, int(data.get("clan", 0)))
        elif action == "refuse":
            said = await clan_refuse(db, player, int(data.get("clan", 0)))
        else:
            return web.json_response({"error": "Непонятное действие."}, status=400)
    except ClanError as error:
        return web.json_response({"error": str(error)}, status=409)
    except (TypeError, ValueError):
        return web.json_response({"error": "Непонятный ответ."}, status=400)
    fresh = await db.get_player(player.user_id) or player
    return await _clan_state(request, fresh, said)


# ---------- жильё: квартира, сейф и кладовая ----------


async def _house_state(
    request: web.Request, player, said: str = ""
) -> web.Response:
    db = request.app[DB_KEY]
    config = request.app[CONFIG_KEY]
    house = player.where(now_ts())
    # Просрочку сводим на входе: неделя прошла — квартира освобождается, и
    # в списке она должна стоять свободной уже сейчас, а не через заход
    await flat_sweep(db, player, now_ts())
    items = (
        await db.flat_items(player.flat.id) if player.flat is not None else []
    )
    from bot.car_service import mine as my_cars, parked_at
    from bot.game.cars import IN_FLAT

    lease = player.flat
    parking = (
        await parked_at(db, IN_FLAT, lease.id, player)
        if lease is not None and lease.house == house
        else []
    )
    body = build_house(
        player, house, await db.leases_in(house), items,
        parking=parking, keys=await my_cars(db, player),
    )
    body["said"] = said
    body["card"] = build_card(player, config.bot_token, player.user_id)
    return web.json_response(body)


async def api_house_flats(request: web.Request) -> web.Response:
    """Жилой дом: подъезд, своя квартира, сейф и кладовая."""
    player = await _at(request, Service.ESTATE)
    return await _house_state(request, player)


async def _clan_parking(db, player, action: str, data: dict) -> str:
    """Парковка особняка: оставить машину или уехать на любой из стоящих.

    Гараж семьи общий: ставят все свои и берут все свои, чья бы машина
    ни стояла. Чин тут ничего не решает — ни Дона, ни приближённых
    парковка не спрашивает.
    """
    from bot.car_service import CarError, leave, take_away
    from bot.game.cars import IN_CLAN

    standing = player.clan
    if standing is None:
        raise ClanError("Парковка особняка — для своих. Вступи в семью.")
    try:
        if action == "park":
            return await leave(
                db, player, str(data.get("car") or ""),
                IN_CLAN, standing.clan.id, now_ts(),
            )
        return await take_away(
            db, player, int(data.get("id", 0)),
            IN_CLAN, standing.clan.id, now_ts(),
        )
    except CarError as error:
        raise ClanError(str(error)) from error


async def api_house_action(request: web.Request) -> web.Response:
    """Дела жильца: снять, продлить, выселиться, сейф и кладовая."""
    data = await _payload(request)
    action = str(data.get("action") or "")
    db = request.app[DB_KEY]
    player = await _at(request, Service.ESTATE)
    try:
        if action == "rent":
            said = await flat_rent(db, player, int(data.get("flat", 0)))
        elif action == "extend":
            said = await flat_extend(db, player)
        elif action == "leave":
            said = await flat_move_out(db, player)
        elif action == "deposit":
            said = await flat_deposit(db, player, int(data.get("amount", 0)))
        elif action == "cash":
            said = await flat_withdraw(db, player, int(data.get("amount", 0)))
        elif action == "stash":
            said = await flat_stash(db, player, int(data.get("item", 0)))
        elif action == "take":
            said = await flat_take(db, player, int(data.get("item", 0)))
        elif action in ("park", "unpark"):
            said = await _flat_parking(db, player, action, data)
        else:
            return web.json_response({"error": "Непонятное действие."}, status=400)
    except EstateError as error:
        return web.json_response({"error": str(error)}, status=409)
    except (TypeError, ValueError):
        return web.json_response({"error": "Непонятный ответ."}, status=400)
    fresh = await db.get_player(player.user_id) or player
    return await _house_state(request, fresh, said)


async def _flat_parking(db, player, action: str, data: dict) -> str:
    """Место при квартире: оставить машину или забрать её.

    Место одно и только у своего жилья: ставить машину во дворе чужого
    дома незачем, а неоплаченная квартира заперта вся — вместе с ним.
    """
    from bot.car_service import CarError, leave, pick_up
    from bot.game.cars import IN_FLAT

    lease = player.flat
    moment = now_ts()
    if lease is None or lease.house != player.where(moment):
        raise EstateError("Место под машину есть у своей квартиры, а не у этой.")
    if lease.locked(moment):
        raise EstateError("Срок квартиры вышел: сперва оплати, потом ставь.")
    code = str(data.get("car") or "")
    try:
        if action == "park":
            return await leave(db, player, code, IN_FLAT, lease.id, moment)
        return await pick_up(db, player, code, moment)
    except CarError as error:
        raise EstateError(str(error)) from error


# ---------- почта: посылки между бойцами ----------


async def _post_state(
    request: web.Request, player, said: str = ""
) -> web.Response:
    db = request.app[DB_KEY]
    config = request.app[CONFIG_KEY]
    # Просрочку сводим на входе: посылка с вышедшим сроком должна уже
    # лежать развёрнутой, а не ждать следующего захода
    await parcel_sweep(db, now_ts())
    body = build_post(
        player,
        await db.parcels_for(player.user_id),
        await db.parcels_from(player.user_id),
    )
    body["said"] = said
    body["card"] = build_card(player, config.bot_token, player.user_id)
    return web.json_response(body)


async def api_post(request: web.Request) -> web.Response:
    """Почта: что отправить и что тебя ждёт."""
    player = await _at(request, Service.POST)
    return await _post_state(request, player)


async def api_post_action(request: web.Request) -> web.Response:
    """Отправить посылку, получить её или отказаться."""
    data = await _payload(request)
    action = str(data.get("action") or "")
    db = request.app[DB_KEY]
    player = await _at(request, Service.POST)
    try:
        if action == "send":
            said = await parcel_send(
                db,
                player,
                int(data.get("item", 0)),
                str(data.get("nickname") or ""),
                int(data.get("price", 0)),
                str(data.get("term") or ""),
            )
        elif action == "take":
            said = await parcel_collect(db, player, int(data.get("parcel", 0)))
        elif action == "refuse":
            said = await parcel_refuse(db, player, int(data.get("parcel", 0)))
        else:
            return web.json_response({"error": "Непонятное действие."}, status=400)
    except PostError as error:
        return web.json_response({"error": str(error)}, status=409)
    except (TypeError, ValueError):
        return web.json_response({"error": "Непонятный ответ."}, status=400)
    fresh = await db.get_player(player.user_id) or player
    return await _post_state(request, fresh, said)


# ---------- выборы мэра ----------


async def _elections_state(
    request: web.Request, player, said: str = ""
) -> web.Response:
    db = request.app[DB_KEY]
    config = request.app[CONFIG_KEY]
    moment = now_ts()
    # Жалованье мэру сводит тот, кто смотрит на администрацию: часов у
    # клуба нет нигде, и заводить их ради одной выплаты незачем
    await pay_the_mayor(db, moment)
    state = await election_state(db, player, moment)
    body = build_elections(player, state, moment, said)
    body["city"] = await city_payload(db, moment)
    if body["is_mayor"]:
        body["seats"] = await seats_payload(db, player, moment)
    body["ballot"] = ballot_payload(state)
    body["card"] = build_card(player, config.bot_token, player.user_id)
    return web.json_response(body)


async def _arena_state(request: web.Request, player, said: str = "") -> web.Response:
    from bot.webapp.arena import build_arena

    db = request.app[DB_KEY]
    config = request.app[CONFIG_KEY]
    body = await build_arena(db, player, request.app.get(DUELS_KEY), now_ts())
    if said:
        body["said"] = said
    body["card"] = build_card(player, config.bot_token, player.user_id)
    return web.json_response(body)


async def api_arena(request: web.Request) -> web.Response:
    """Турнирная арена: расписание, призовой фонд и сетка плей-офф."""
    player = await _at(request, Service.ARENA)
    return await _arena_state(request, player)


async def api_arena_action(request: web.Request) -> web.Response:
    """Дела арены: записаться в турнир и выйти на свой бой."""
    from bot.arena_service import ArenaError, confirm as arena_confirm, sign_up

    data = await _payload(request)
    action = str(data.get("action") or "")
    db = request.app[DB_KEY]
    player = await _at(request, Service.ARENA)
    try:
        if action == "join":
            said = await sign_up(db, player, now_ts())
        elif action == "ready":
            said = await arena_confirm(
                db, request.app.get(DUELS_KEY), player, now_ts()
            )
        else:
            return web.json_response({"error": "Непонятное действие."}, status=400)
    except ArenaError as error:
        return web.json_response({"error": str(error)}, status=409)

    fresh = await db.get_player(player.user_id) or player
    return await _arena_state(request, fresh, said)


async def _cars_state(request: web.Request, player, said: str = "") -> web.Response:
    from bot.webapp.cars import build_cars

    db = request.app[DB_KEY]
    config = request.app[CONFIG_KEY]
    body = await build_cars(db, player, now_ts())
    if said:
        body["said"] = said
    body["card"] = build_card(player, config.bot_token, player.user_id)
    return web.json_response(body)


async def api_used_cars_action(request: web.Request) -> web.Response:
    """Авторынок: выставить свою машину, снять с продажи и купить чужую.

    Ручка своя, а не общая с салоном: там торгуют с городом, здесь — с
    другим бойцом, и отказы у них разные.
    """
    from bot.used_cars_service import (
        UsedCarError,
        buy_car,
        sell_car,
        withdraw_car,
    )

    data = await _payload(request)
    action = str(data.get("action") or "")
    db = request.app[DB_KEY]
    player = await _at(request, Service.USED_CARS)
    moment = now_ts()
    try:
        if action == "sell":
            await sell_car(
                db, player, str(data.get("code") or ""),
                _int_field(data, "price"), moment,
            )
            said = "Машина выставлена на рынок."
        elif action == "withdraw":
            title = await withdraw_car(
                db, player, int(data.get("id", 0) or 0), moment
            )
            said = f"«{title}» снята с продажи и снова при тебе."
        elif action == "buy":
            deal = await buy_car(
                db, player, int(data.get("id", 0) or 0), moment
            )
            said = (
                f"«{deal['title']}» куплена за {deal['price']} 💰. "
                f"Продавцу ушло {deal['earned']} 💰, рынку {deal['fee']} 💰."
            )
        else:
            return web.json_response({"error": "Непонятное действие."}, status=400)
    except UsedCarError as error:
        return web.json_response({"error": str(error)}, status=409)

    fresh = await db.get_player(player.user_id) or player
    return await _cars_state(request, fresh, said)


async def api_cars(request: web.Request) -> web.Response:
    """Машины: витрина салона, гараж службы или рынок — где боец стоит.

    Услуг у экрана две: салон с гаражами (`CARS`) и авторынок
    (`USED_CARS`). Экран один на обе — машина везде рисуется одинаково,
    — а дверь спрашиваем ту, что открыта в этом доме: иначе рынок
    отвечал бы «иди в салон», стоя на самом рынке.
    """
    player = await _own_player(request)
    place = get_location(player.where(now_ts()))
    service = (
        Service.USED_CARS
        if place and place.allows(Service.USED_CARS)
        else Service.CARS
    )
    player = await _at(request, service)
    return await _cars_state(request, player)


async def api_cars_action(request: web.Request) -> web.Response:
    """Дела с машинами: купить, снять, взять в гараже и сдать.

    За руль садятся не здесь: машина надевается в карточке, и ручка у
    этого своя — в салон за этим ходить не надо.
    """
    from bot.car_service import CarError, buy, hand_over, rent, take

    data = await _payload(request)
    action = str(data.get("action") or "")
    code = str(data.get("code") or "")
    db = request.app[DB_KEY]
    player = await _at(request, Service.CARS)
    try:
        if action == "buy":
            said = await buy(db, player, code, now_ts())
        elif action == "rent":
            said = await rent(
                db, player, code, str(data.get("span") or "day"), now_ts()
            )
        elif action == "take":
            said = await take(db, player, code, now_ts())
        elif action == "give":
            said = await hand_over(db, player, code, now_ts())
        else:
            return web.json_response({"error": "Непонятное действие."}, status=400)
    except CarError as error:
        return web.json_response({"error": str(error)}, status=409)

    fresh = await db.get_player(player.user_id) or player
    return await _cars_state(request, fresh, said)


async def api_wheel(request: web.Request) -> web.Response:
    """Сесть за руль и выйти из машины.

    Места тут нет нарочно: машину надевают в карточке, как вещь, —
    значит, откуда угодно. Ключи на руках и права в кармане — всё,
    что для этого нужно, и оба проверяет служба.
    """
    from bot.car_service import (
        CarError,
        leave_here,
        park,
        pick_here,
        wheel,
    )

    data = await _payload(request)
    action = str(data.get("action") or "")
    db = request.app[DB_KEY]
    player = await _own_player(request)
    if player.arrive():
        await db.save_player(player)
    try:
        if action == "wheel":
            said = await wheel(db, player, str(data.get("code") or ""), now_ts())
        elif action == "park":
            said = await park(db, player, now_ts())
        elif action == "leave":
            # Оставить машину у того здания, где боец стоит: это не
            # парковка, а улица, и видно её всем, кто сюда придёт
            said = await leave_here(
                db, player, str(data.get("code") or ""), now_ts()
            )
        elif action == "pick":
            said = await pick_here(db, player, _int_field(data, "car"), now_ts())
        elif action == "steal":
            # Брошенную у здания уводят оттуда же: улица — не стоянка
            from bot.car_service import steal

            said = await steal(db, player, _int_field(data, "car"), now_ts())
        elif action == "deliver":
            # Патруль увозит брошенную разыскиваемую машину в участок.
            # Делает это он на месте, у того же крыльца: в участке
            # кнопки возврата нет, есть только адрес
            from bot.police_service import PoliceError, deliver

            try:
                said = await deliver(
                    db, player, _int_field(data, "car"), now_ts()
                )
            except PoliceError as error:
                return web.json_response({"error": str(error)}, status=409)
        else:
            return web.json_response({"error": "Непонятное действие."}, status=400)
    except CarError as error:
        return web.json_response({"error": str(error)}, status=409)

    fresh = await db.get_player(player.user_id) or player
    config = request.app[CONFIG_KEY]
    return web.json_response({
        "said": said,
        "card": build_card(fresh, config.bot_token, fresh.user_id),
        **await _keys(db, fresh),
    })


async def _bid_said(db, player, code: str) -> str:
    """Заявка на кресло — и ответ о том, что из неё вышло.

    Городской мэр решает в тот же миг, а живой — когда захочет. Писать
    бойцу «назначает мэр» после того, как его уже посадили, значило бы
    спорить с самим собой.
    """
    seat = await bid_for_post(db, player, code)
    fresh = await db.get_player(player.user_id)
    if fresh is not None and fresh.job_code == code:
        return (
            f"Кресло твоё: {seat.title}, {fresh.job_salary} 💰 в неделю. "
            "Мэра в городе нет, и назначила тебя управа — по стажу."
        )
    return (
        f"Заявка подана: {seat.title}. Назначает мэр — "
        "он и назовёт жалованье."
    )


async def api_keys(request: web.Request) -> web.Response:
    """Свои ключи: что у бойца есть и что под ним сейчас.

    Ручка карточки, а не дома: ключи при бойце, и смотрят их там же,
    где надевают, — на экране персонажа.
    """
    db = request.app[DB_KEY]
    player = await _own_player(request)
    if player.arrive():
        await db.save_player(player)
    return web.json_response(await _keys(db, player))


async def _keys(db, player) -> dict:
    """Ключи и потолок: машин у бойца одна, с подпиской три.

    Ключи — только то, что при бойце: оставленная на парковке машина в
    карточке не висит, за ней идут в гараж, а брошенная у здания — на
    карту. Потолок считает их же.
    """
    from bot.car_service import at_hand
    from bot.game.cars import cars_allowed

    moment = now_ts()
    return {
        "keys": await at_hand(db, player, moment),
        "limit": cars_allowed(player.tier_rank(moment)),
    }


async def _dorm_state(request: web.Request, player, said: str = "") -> web.Response:
    from bot.webapp.dorm import build_dorm

    db = request.app[DB_KEY]
    config = request.app[CONFIG_KEY]
    body = await build_dorm(db, player, now_ts())
    if said:
        body["said"] = said
    body["card"] = build_card(player, config.bot_token, player.user_id)
    return web.json_response(body)


async def api_dorm(request: web.Request) -> web.Response:
    """Общежитие: своя комната, её полки и сейф."""
    player = await _at(request, Service.DORM)
    return await _dorm_state(request, player)


async def api_dorm_action(request: web.Request) -> web.Response:
    """Дела студента: получить комнату, сейф, полки и выезд."""
    from bot.dorm_service import (
        DormError,
        check_in,
        collect,
        deposit as dorm_deposit,
        stash as dorm_stash,
        take as dorm_take,
        withdraw as dorm_withdraw,
    )

    data = await _payload(request)
    action = str(data.get("action") or "")
    db = request.app[DB_KEY]
    player = await _at(request, Service.DORM)
    try:
        if action == "room":
            said = await check_in(db, player, now_ts())
        elif action == "deposit":
            said = await dorm_deposit(db, player, int(data.get("amount", 0)))
        elif action == "cash":
            said = await dorm_withdraw(db, player, int(data.get("amount", 0)))
        elif action == "stash":
            said = await dorm_stash(db, player, int(data.get("item", 0)))
        elif action == "take":
            said = await dorm_take(db, player, int(data.get("item", 0)))
        elif action == "collect":
            said = await collect(db, player, now_ts())
        else:
            return web.json_response({"error": "Непонятное действие."}, status=400)
    except DormError as error:
        return web.json_response({"error": str(error)}, status=409)
    except (TypeError, ValueError):
        return web.json_response({"error": "Непонятный ответ."}, status=400)

    fresh = await db.get_player(player.user_id) or player
    return await _dorm_state(request, fresh, said)


async def _charge_state(
    request: web.Request, player, said: str = ""
) -> web.Response:
    from bot.webapp.charging import build_charge

    db = request.app[DB_KEY]
    config = request.app[CONFIG_KEY]
    body = await build_charge(db, player, now_ts())
    if said:
        body["said"] = said
    body["card"] = build_card(player, config.bot_token, player.user_id)
    return web.json_response(body)


async def api_charge(request: web.Request) -> web.Response:
    """АЗС: три колонки города и свои машины при них."""
    player = await _at(request, Service.CHARGE)
    return await _charge_state(request, player)


async def api_charge_action(request: web.Request) -> web.Response:
    """Дела у колонки: поставить машину и забрать её заряженной."""
    from bot.charge_service import ChargeError, collect, plug

    data = await _payload(request)
    action = str(data.get("action") or "")
    db = request.app[DB_KEY]
    player = await _at(request, Service.CHARGE)
    try:
        if action == "plug":
            said = await plug(
                db,
                player,
                str(data.get("code") or ""),
                int(data.get("slot", 0)),
                int(data.get("percent", 0)),
                now_ts(),
            )
        elif action == "collect":
            said = await collect(
                db, player, int(data.get("slot", 0)), now_ts()
            )
        else:
            return web.json_response(
                {"error": "Непонятное действие."}, status=400
            )
    except ChargeError as error:
        return web.json_response({"error": str(error)}, status=409)
    except (TypeError, ValueError):
        return web.json_response({"error": "Непонятный ответ."}, status=400)

    fresh = await db.get_player(player.user_id) or player
    return await _charge_state(request, fresh, said)


async def _wash_state(
    request: web.Request, player, said: str = ""
) -> web.Response:
    from bot.webapp.wash import build_wash

    db = request.app[DB_KEY]
    config = request.app[CONFIG_KEY]
    body = await build_wash(db, player, now_ts())
    if said:
        body["said"] = said
    body["card"] = build_card(player, config.bot_token, player.user_id)
    return web.json_response(body)


async def api_wash(request: web.Request) -> web.Response:
    """Автомойка: свои машины и их номера."""
    player = await _at(request, Service.WASH)
    return await _wash_state(request, player)


async def api_wash_action(request: web.Request) -> web.Response:
    """Перебить номер: новый знак и чистое прошлое машины."""
    from bot.car_service import CarError, restamp

    data = await _payload(request)
    action = str(data.get("action") or "")
    db = request.app[DB_KEY]
    player = await _at(request, Service.WASH)
    try:
        if action == "restamp":
            said = await restamp(db, player, str(data.get("code") or ""))
        else:
            return web.json_response(
                {"error": "Непонятное действие."}, status=400
            )
    except CarError as error:
        return web.json_response({"error": str(error)}, status=409)
    except (TypeError, ValueError):
        return web.json_response({"error": "Непонятный ответ."}, status=400)

    fresh = await db.get_player(player.user_id) or player
    return await _wash_state(request, fresh, said)


async def _court_state(
    request: web.Request, player, said: str = ""
) -> web.Response:
    from bot.webapp.court import build_court

    db = request.app[DB_KEY]
    config = request.app[CONFIG_KEY]
    body = await build_court(db, player, now_ts())
    if said:
        body["said"] = said
    body["card"] = build_card(player, config.bot_token, player.user_id)
    return web.json_response(body)


async def api_blackout(request: web.Request) -> web.Response:
    """Электростанция: лобби рейда или снимок идущего «Чёрного пуска».

    Дверь спрашивает место только у того, кто ещё не в рейде: внутри
    станции боец стоит не в городе, а в её комнатах, и городская
    проверка «ты у проходной?» там неверна.
    """
    from bot.blackout_service import state_for
    from bot.game.blackout import MapMissing

    db = request.app[DB_KEY]
    player = await _own_player(request)
    if not await db.blackout_of(player.user_id):
        player = await _at(request, Service.BLACKOUT)
    try:
        return web.json_response(await state_for(db, player))
    except MapMissing as error:
        logger.error("«Чёрный пуск»: %s", error)
        return web.json_response({"error": str(error)}, status=503)


async def api_blackout_action(request: web.Request) -> web.Response:
    """Ход рейда. Всё считает сервер: страница шлёт только кнопку."""
    from bot.blackout_service import BlackoutError, act, state_for
    from bot.game.blackout import MapMissing

    data = await _payload(request)
    db = request.app[DB_KEY]
    player = await _own_player(request)
    # «Услышал» — не ход, а ответ на окно прощания: рейд уже кончился,
    # и требовать для него стоять у станции незачем. Всё остальное,
    # что делают вне рейда, делают именно там
    if (
        str(data.get("action") or "") != "heard"
        and not await db.blackout_of(player.user_id)
    ):
        player = await _at(request, Service.BLACKOUT)
    # Тестовые команды — инструмент разработки. В городе их нет вовсе:
    # иначе окно входа обходилось бы одним полем в запросе
    body = dict(data)
    if not request.app[CONFIG_KEY].blackout_sandbox:
        body.pop("test", None)
        body.pop("bots", None)
    try:
        said = await act(
            db,
            player,
            str(data.get("action") or ""),
            body,
            str(data.get("command") or ""),
        )
    except BlackoutError as error:
        return web.json_response({"error": str(error)}, status=409)
    except MapMissing as error:
        logger.error("«Чёрный пуск»: %s", error)
        return web.json_response({"error": str(error)}, status=503)
    fresh = await db.get_player(player.user_id) or player
    body = await state_for(db, fresh)
    body["said"] = said
    return web.json_response(body)


async def _casino_state(
    request: web.Request, player, table_id: int = 0, said: str = ""
) -> web.Response:
    from bot.webapp.casino import build_casino

    db = request.app[DB_KEY]
    config = request.app[CONFIG_KEY]
    body = await build_casino(db, player, table_id=table_id)
    if said:
        body["said"] = said
    body["card"] = build_card(player, config.bot_token, player.user_id)
    return web.json_response(body)


async def api_casino(request: web.Request) -> web.Response:
    """Казино: лобби со столами или снимок своего стола.

    Место спрашиваем у всех: за столом сидят ногами, и фишки меняют
    там же. Игра из города, в котором боец не стоит, — это не игра, а
    запрос мимо интерфейса.
    """
    player = await _at(request, Service.CASINO)
    try:
        table_id = int(request.query.get("table") or 0)
    except (TypeError, ValueError):
        table_id = 0
    return await _casino_state(request, player, table_id)


async def api_casino_action(request: web.Request) -> web.Response:
    """Касса, посадка, ставка и ход. Всё решает сервер."""
    from bot.casino_service import CasinoError
    from bot.webapp.casino import casino_action

    data = await _payload(request)
    db = request.app[DB_KEY]
    player = await _at(request, Service.CASINO)
    try:
        said, table_id = await casino_action(db, player, data)
    except CasinoError as error:
        return web.json_response({"error": str(error)}, status=409)
    except (TypeError, ValueError):
        return web.json_response({"error": "Непонятный ответ."}, status=400)
    fresh = await db.get_player(player.user_id) or player
    return await _casino_state(request, fresh, table_id, said)


async def api_court(request: web.Request) -> web.Response:
    """Суд: дела об угоне и свои приговоры."""
    player = await _at(request, Service.COURT)
    return await _court_state(request, player)


async def api_court_action(request: web.Request) -> web.Response:
    """Вынести приговор по делу об угоне."""
    from bot.court_service import sentence

    data = await _payload(request)
    action = str(data.get("action") or "")
    db = request.app[DB_KEY]
    player = await _at(request, Service.COURT)
    try:
        if action == "sentence":
            said = await sentence(db, player, _int_field(data, "case"))
        else:
            return web.json_response(
                {"error": "Непонятное действие."}, status=400
            )
    except CourtError as error:
        return web.json_response({"error": str(error)}, status=409)
    except (TypeError, ValueError):
        return web.json_response({"error": "Непонятный ответ."}, status=400)

    fresh = await db.get_player(player.user_id) or player
    return await _court_state(request, fresh, said)


async def _dojo_state(
    request: web.Request, player, said: str = ""
) -> web.Response:
    from bot.webapp.dojo import build_dojo

    db = request.app[DB_KEY]
    config = request.app[CONFIG_KEY]
    body = await build_dojo(db, player, now_ts())
    if said:
        body["said"] = said
    body["card"] = build_card(player, config.bot_token, player.user_id)
    return web.json_response(body)


async def api_dojo(request: web.Request) -> web.Response:
    """Школа боевых искусств: ведомость бойца и все приёмы клуба."""
    player = await _at(request, Service.DOJO)
    return await _dojo_state(request, player)


async def api_dojo_action(request: web.Request) -> web.Response:
    """Дела в школе: взять приём в обучение, бросить и выучить."""
    from bot.dojo_service import DojoError, learn as learn_trick, start, stop

    data = await _payload(request)
    action = str(data.get("action") or "")
    db = request.app[DB_KEY]
    player = await _at(request, Service.DOJO)
    try:
        if action == "start":
            said = await start(
                db, player, str(data.get("code") or ""), now_ts()
            )
        elif action == "stop":
            said = await stop(db, player, str(data.get("code") or ""), now_ts())
        elif action == "learn":
            # Приём называют: набранных может ждать несколько, и
            # подтверждают они по одному
            ability = await learn_trick(
                db, player, str(data.get("code") or ""), now_ts()
            )
            said = f"«{ability.title}» выучен. {ability.note}"
        else:
            return web.json_response(
                {"error": "Непонятное действие."}, status=400
            )
    except DojoError as error:
        return web.json_response({"error": str(error)}, status=409)
    except (TypeError, ValueError):
        return web.json_response({"error": "Непонятный ответ."}, status=400)

    fresh = await db.get_player(player.user_id) or player
    return await _dojo_state(request, fresh, said)


# ---------- отряд ----------
#
# Дверей две, и стоят они в разных домах. Отряд боец носит с собой, как
# рюкзак: его видно из карточки, где бы хозяин ни стоял. А нанимают и
# меняют бойцов ногами — в Школе боевых искусств, и туда надо дойти.


async def _squad_state(request: web.Request, player, said: str = "") -> web.Response:
    from bot.webapp.squad import build_squad

    db = request.app[DB_KEY]
    config = request.app[CONFIG_KEY]
    body = await build_squad(db, player, now_ts())
    body["said"] = said
    body["card"] = build_card(player, config.bot_token, player.user_id)
    return web.json_response(body)


async def api_squad(request: web.Request) -> web.Response:
    """Отряд бойца. Места нет: своих людей помнят везде."""
    player = await _own_player(request)
    return await _squad_state(request, player)


async def api_squad_action(request: web.Request) -> web.Response:
    """Дела отряда: открыть карточку, забрать из больницы, уволить.

    Здесь же решают, кого хозяин берёт с собой в групповой бой и в
    рейд: состав там собирают кнопками в чате, и выбирать бойца на
    ходу уже поздно.
    """
    from bot.squad_service import (
        SquadError,
        discharge,
        dismiss,
        hand_over,
        leave_behind,
        strip,
        take_along,
        take_back,
        wear,
    )
    from bot.webapp.squad import build_fighter, build_gear

    data = await _payload(request)
    action = str(data.get("action") or "")
    db = request.app[DB_KEY]
    config = request.app[CONFIG_KEY]
    player = await _own_player(request)
    try:
        npc_id = int(data.get("npc") or 0)
    except (TypeError, ValueError):
        return web.json_response({"error": "Непонятный ответ."}, status=400)

    try:
        if action == "open":
            card = await build_fighter(
                db, player, npc_id, config.bot_token, now_ts()
            )
            if card is None:
                return web.json_response({"error": "Это не твой боец."}, status=404)
            return web.json_response({"fighter": card})
        # Вещи бойца живут своим экраном, и отвечает он тем же куском,
        # что и после каждой правки: иначе страница рисовала бы
        # надетое по своей памяти, а не по тому, что в базе
        if action in ("gear", "hand", "take_back", "wear", "strip"):
            if action != "gear":
                item_id = _int_field(data, "item_id") if action != "strip" else 0
                slot = _slot_field(data, "slot")
                if action == "hand":
                    await hand_over(db, player, npc_id, item_id)
                elif action == "take_back":
                    await take_back(db, player, npc_id, item_id)
                elif action == "wear":
                    await wear(db, player, npc_id, item_id, slot)
                else:
                    if slot is None:
                        raise web.HTTPBadRequest(text="нет поля slot")
                    await strip(db, player, npc_id, slot)
                player = await db.get_player(player.user_id) or player
            gear = await build_gear(db, player, npc_id, now_ts())
            if gear is None:
                return web.json_response({"error": "Это не твой боец."}, status=404)
            return web.json_response({"gear": gear})
        if action == "discharge":
            npc = await discharge(db, player, npc_id)
            said = f"{npc.nickname} снова на ногах."
        elif action == "dismiss":
            npc = await dismiss(db, player, npc_id)
            said = f"{npc.nickname} больше не в отряде. Его вещи в рюкзаке."
        elif action == "take_along":
            npc = await take_along(db, player, npc_id)
            said = f"{npc.nickname} идёт с тобой в бой."
        elif action == "leave_behind":
            npc = await leave_behind(db, player, npc_id)
            said = f"{npc.nickname} остаётся дома."
        else:
            return web.json_response({"error": "Непонятное действие."}, status=400)
    except SquadError as error:
        return web.json_response({"error": str(error)}, status=409)

    fresh = await db.get_player(player.user_id) or player
    return await _squad_state(request, fresh, said)


async def _hire_state(request: web.Request, player, said: str = "") -> web.Response:
    from bot.webapp.squad import build_hire, build_squad

    db = request.app[DB_KEY]
    config = request.app[CONFIG_KEY]
    body = await build_hire(db, player, now_ts())
    body["said"] = said
    body["held"] = await build_squad(db, player, now_ts())
    body["card"] = build_card(player, config.bot_token, player.user_id)
    return web.json_response(body)


async def api_hire(request: web.Request) -> web.Response:
    """Витрина найма в школе: трое на неделю."""
    player = await _at(request, Service.DOJO)
    return await _hire_state(request, player)


async def api_hire_action(request: web.Request) -> web.Response:
    """Дела у витрины: нанять кандидата или посмотреть других."""
    from bot.squad_service import SquadError, hire, reroll

    data = await _payload(request)
    action = str(data.get("action") or "")
    db = request.app[DB_KEY]
    player = await _at(request, Service.DOJO)
    try:
        if action == "hire":
            npc = await hire(db, player, int(data.get("slot") or 0), now_ts())
            said = f"{npc.nickname} теперь в твоём отряде."
        elif action == "reroll":
            await reroll(db, player, now_ts())
            said = "Школа показала других бойцов."
        else:
            return web.json_response({"error": "Непонятное действие."}, status=400)
    except SquadError as error:
        return web.json_response({"error": str(error)}, status=409)
    except (TypeError, ValueError):
        return web.json_response({"error": "Непонятный ответ."}, status=400)

    fresh = await db.get_player(player.user_id) or player
    return await _hire_state(request, fresh, said)


async def _transfers_state(request: web.Request, player, said: str = "") -> web.Response:
    from bot.webapp.squad import build_market

    db = request.app[DB_KEY]
    config = request.app[CONFIG_KEY]
    body = await build_market(db, player, now_ts())
    body["said"] = said
    body["card"] = build_card(player, config.bot_token, player.user_id)
    return web.json_response(body)


async def api_transfers(request: web.Request) -> web.Response:
    """Трансферный рынок школы: кого продают и что предлагают."""
    player = await _at(request, Service.DOJO)
    return await _transfers_state(request, player)


async def api_transfers_action(request: web.Request) -> web.Response:
    """Дела на рынке: выставить, снять, купить, предложить, ответить.

    Семь действий в одной ручке, потому что все они возвращают один и
    тот же экран: разделённые, они повторяли бы сборку рынка семь раз.
    """
    from bot.transfer_service import (
        TransferError,
        accept,
        buy,
        decline,
        offer,
        put_up,
        take_down,
        withdraw,
    )

    data = await _payload(request)
    action = str(data.get("action") or "")
    db = request.app[DB_KEY]
    player = await _at(request, Service.DOJO)
    try:
        npc_id = int(data.get("npc") or 0)
        bid_id = int(data.get("bid") or 0)
        price = int(data.get("price") or 0)
        give_id = int(data.get("give") or 0)
        extra = int(data.get("extra") or 0)
    except (TypeError, ValueError):
        return web.json_response({"error": "Непонятный ответ."}, status=400)

    try:
        if action == "put_up":
            await put_up(db, player, npc_id, price, now_ts())
            said = f"Боец выставлен за {price} 💰."
        elif action == "take_down":
            await take_down(db, player, npc_id)
            said = "Лот снят с рынка."
        elif action == "buy":
            npc = await buy(db, player, npc_id, now_ts())
            said = f"{npc.nickname} теперь в твоём отряде."
        elif action == "offer":
            await offer(db, player, npc_id, give_id, extra, now_ts())
            said = "Предложение отправлено хозяину."
        elif action == "accept":
            deal = await accept(db, player, bid_id, now_ts())
            got = deal["got"]
            said = (
                f"{deal['gave'].nickname} уходит, {got.nickname} приходит."
                if got
                else f"{deal['gave'].nickname} продан."
            )
        elif action == "decline":
            await decline(db, player, bid_id)
            said = "Предложение отклонено."
        elif action == "withdraw":
            await withdraw(db, player, bid_id)
            said = "Предложение отозвано."
        else:
            return web.json_response({"error": "Непонятное действие."}, status=400)
    except TransferError as error:
        return web.json_response({"error": str(error)}, status=409)

    fresh = await db.get_player(player.user_id) or player
    return await _transfers_state(request, fresh, said)


async def api_prison_action(request: web.Request) -> web.Response:
    """Тюрьма: залог. Сидящий платит по своей ступени и выходит."""
    from bot.webapp.prison import build_prison

    data = await _payload(request)
    action = str(data.get("action") or "")
    db = request.app[DB_KEY]
    config = request.app[CONFIG_KEY]
    player = await _at(request, Service.PRISON)
    try:
        if action == "bail":
            said = await police_bail(db, player)
        else:
            return web.json_response({"error": "Непонятное действие."}, status=400)
    except PoliceError as error:
        return web.json_response({"error": str(error)}, status=409)
    fresh = await db.get_player(player.user_id) or player
    body = await build_prison(db, fresh, now_ts())
    body["said"] = said
    body["card"] = build_card(fresh, config.bot_token, fresh.user_id)
    return web.json_response(body)


async def api_prison(request: web.Request) -> web.Response:
    """Тюрьма: свой срок и все, кто сидит сейчас.

    Место тут есть: в тюрьму заходят ногами — и сидящий, которого в
    ней заперли, и всякий, кто пришёл посмотреть на список.
    """
    from bot.webapp.prison import build_prison

    db = request.app[DB_KEY]
    config = request.app[CONFIG_KEY]
    player = await _at(request, Service.PRISON)
    body = await build_prison(db, player, now_ts())
    body["card"] = build_card(player, config.bot_token, player.user_id)
    return web.json_response(body)


async def api_elections(request: web.Request) -> web.Response:
    """Выборы: кандидаты, свой голос и что сейчас можно.

    Места тут нет нарочно: голосуют откуда угодно, и бюллетень должен
    открываться там, где боец стоит. В администрацию ходят ногами
    только затем, чтобы выдвинуться, — это проверяет служба.
    """
    player = await _own_player(request)
    if player.arrive():
        await request.app[DB_KEY].save_player(player)
    return await _elections_state(request, player)


async def api_elections_action(request: web.Request) -> web.Response:
    """Выдвинуть кандидатуру или отдать голос."""
    data = await _payload(request)
    action = str(data.get("action") or "")
    db = request.app[DB_KEY]
    player = await _own_player(request)
    try:
        if action == "nominate":
            said = await election_nominate(
                db, player, str(data.get("program") or "")
            )
        elif action == "vote":
            said = await election_vote(db, player, _int_field(data, "user"))
        elif action == "fee":
            # Числа города: вилка и «раз в неделю» — в `bot.city_service`
            said = await city_set_price(
                db, player, str(data.get("code") or ""),
                _int_field(data, "value"),
            )
        elif action == "budget":
            said = await city_move_money(
                db, player, str(data.get("from") or ""),
                str(data.get("to") or ""), _int_field(data, "amount"),
            )
        elif action == "pardon":
            said = await city_pardon(db, player, _int_field(data, "user"))
        elif action == "appoint":
            seat, chosen = await appoint(
                db,
                player,
                str(data.get("job") or ""),
                _int_field(data, "user"),
                _int_field(data, "salary"),
            )
            said = (
                f"{chosen.nickname} назначен: {seat.title}. "
                f"Жалованье — {seat.salary} 💰 в неделю."
            )
        else:
            return web.json_response({"error": "Непонятное действие."}, status=400)
    except (CityError, ElectionError, WorkError) as error:
        return web.json_response({"error": str(error)}, status=409)
    except (TypeError, ValueError):
        return web.json_response({"error": "Непонятный ответ."}, status=400)
    fresh = await db.get_player(player.user_id) or player
    return await _elections_state(request, fresh, said)


# ---------- кто здесь: соседи по дому и ограбления ----------


async def _crowd_state(
    request: web.Request, player, said: str = ""
) -> web.Response:
    db = request.app[DB_KEY]
    config = request.app[CONFIG_KEY]
    body = await build_crowd(
        db, player, request.app.get(ROB_KEY), now_ts(), said
    )
    body["card"] = build_card(player, config.bot_token, player.user_id)
    return web.json_response(body)


async def api_crowd(request: web.Request) -> web.Response:
    """Кто сейчас в этом доме и что в нём происходит.

    Места тут нет отдельной проверкой: дом — тот, в котором боец стоит,
    и другого он не увидит. Соседей по чужому дому не подсмотреть.
    """
    player = await _own_player(request)
    if player.arrive():
        await request.app[DB_KEY].save_player(player)
    return await _crowd_state(request, player)


async def api_crowd_action(request: web.Request) -> web.Response:
    """Ограбление: напасть, вмешаться, ударить и закрыть развязку."""
    data = await _payload(request)
    action = str(data.get("action") or "")
    db = request.app[DB_KEY]
    player = await _own_player(request)
    service = request.app.get(ROB_KEY)
    if service is None:  # pragma: no cover - приложение заводит её само
        return web.json_response({"error": "Сейчас не до этого."}, status=503)
    try:
        if action == "rob":
            raid = await service.rob(player, _int_field(data, "user"))
            said = f"Ты взял {raid.names.get(raid.victim, 'его')} в оборот."
        elif action == "join":
            await service.join(_int_field(data, "raid_id"), player)
            said = "Ты в драке."
        elif action == "step_in":
            # Полицейский встаёт за того, на кого напали. Без лицензии:
            # защищать — это работа, а не право, которое покупают
            await service.step_in(_int_field(data, "raid_id"), player)
            said = "Ты вмешался. Держись."
        elif action == "arrest":
            raid = await service.arrest(player, _int_field(data, "user"))
            said = f"Задержание: {raid.names.get(raid.victim, 'он')} не уйдёт."
        elif action == "steal":
            # Угон не драка: машину уводят у того, кто оставил её на
            # себе. Ни лицензии, ни драки для этого не нужно — нужна
            # семья и зазевавшийся хозяин
            from bot.car_service import CarError, steal

            try:
                said = await steal(db, player, _int_field(data, "car"))
            except CarError as error:
                return web.json_response({"error": str(error)}, status=409)
        elif action == "take":
            # Угонщик не в сети — машину забирают молча, без драки.
            # Делают это там, где он стоит: участок адрес знает, а
            # ехать по нему сотруднику
            from bot.police_service import PoliceError, take_from_thief

            try:
                said = await take_from_thief(
                    db, player, _int_field(data, "car")
                )
            except PoliceError as error:
                return web.json_response({"error": str(error)}, status=409)
        elif action == "turn":
            raid = service.of_user(player.user_id)
            if raid is None:
                raise RobberyError("Ты сейчас не дерёшься.")
            hands = _hands(data)
            block = str(data.get("block", ""))
            fighter = raid.fighters.get(player.user_id)
            need = fighter.attacks_per_round if fighter else 1
            if len(hands) < need or not block:
                raise RobberyError("Выбери и удар, и блок.")
            for hand, zone in sorted(hands.items()):
                await service.choose(raid.id, player.user_id, "attack", zone, hand)
            said = await service.choose(
                raid.id, player.user_id, "block", block
            )
        elif action == "ability":
            raid = service.of_user(player.user_id)
            if raid is None:
                raise RobberyError("Ты сейчас не дерёшься.")
            said = await service.use_ability(
                raid.id, player.user_id, str(data.get("code") or "")
            )
        elif action == "done":
            service.forget_result(player.user_id)
            said = ""
        else:
            return web.json_response({"error": "Непонятное действие."}, status=400)
    except RobberyError as error:
        return web.json_response({"error": str(error)}, status=409)
    except (TypeError, ValueError):
        return web.json_response({"error": "Непонятное нажатие."}, status=400)

    fresh = await db.get_player(player.user_id) or player
    return await _crowd_state(request, fresh, said)


# ---------- территории: война за точки города ----------


async def _turf_state(request: web.Request, player, said: str = "") -> web.Response:
    db = request.app[DB_KEY]
    config = request.app[CONFIG_KEY]
    body = await build_war(
        db, player, request.app.get(WAR_KEY), now_ts(), said
    )
    body["card"] = build_card(player, config.bot_token, player.user_id)
    return web.json_response(body)


async def api_turf(request: web.Request) -> web.Response:
    """Карта территорий: кто что держит и сколько это приносит.

    Места тут нет нарочно: карту войны смотрят откуда угодно — воевать
    приходят в дом, а знать, за что воюют, можно и из кармана.
    """
    player = await _own_player(request)
    return await _turf_state(request, player)


async def api_turf_action(request: web.Request) -> web.Response:
    """Живая осада: созвать отряд, вести его, бить и закрыть итог."""
    data = await _payload(request)
    action = str(data.get("action") or "")
    db = request.app[DB_KEY]
    player = await _own_player(request)
    war = request.app.get(WAR_KEY)
    if war is None:  # pragma: no cover - приложение заводит её само
        return web.json_response({"error": "Война сейчас недоступна."}, status=503)
    try:
        if action == "call":
            # Созвать отряд на точку. Созвавший записан первым
            await war.open_muster(player, str(data.get("spot") or ""))
            said = "Отряд собирается. Свои подтянутся — и вперёд."
        elif action == "free":
            # Освобождение: пустой дом семьи город снимает без боя
            said = await turf_release(db, player, str(data.get("spot") or ""))
        elif action == "join":
            await war.join(_int_field(data, "muster_id"), player)
            said = "Ты в отряде."
        elif action == "leave":
            muster = war.muster_of_user(player.user_id)
            if muster is None:
                raise TurfError("Ты никуда не записан.")
            await war.leave(muster.id, player.user_id)
            said = "Ты вышел из отряда."
        elif action == "march":
            muster = war.muster_of_user(player.user_id)
            if muster is None:
                raise TurfError("Ты никуда не записан.")
            await war.march(muster.id, player.user_id)
            said = "Пошли."
        elif action == "turn":
            # Ход целиком: удар каждой рукой и блок уходят одной кнопкой
            siege = war.siege_of_user(player.user_id)
            if siege is None:
                raise TurfError("Ты сейчас не на штурме.")
            hands = _hands(data)
            block = str(data.get("block", ""))
            fighter = siege.party.get(player.user_id)
            need = fighter.attacks_per_round if fighter else 1
            if len(hands) < need or not block:
                raise TurfError("Выбери и удар, и блок.")
            for hand, zone in sorted(hands.items()):
                await war.choose(siege.id, player.user_id, "attack", zone, hand)
            said = await war.choose(siege.id, player.user_id, "block", block)
        elif action == "ability":
            siege = war.siege_of_user(player.user_id)
            if siege is None:
                raise TurfError("Ты сейчас не на штурме.")
            said = await war.use_ability(
                siege.id, player.user_id, str(data.get("code") or "")
            )
        elif action == "post":
            # Охрану больше не покупают: на точку ставят своего бойца
            from bot.squad_service import SquadError, post as post_guard

            try:
                done = await post_guard(
                    db, player, _int_field(data, "npc"), player.where(now_ts())
                )
            except SquadError as error:
                return web.json_response({"error": str(error)}, status=409)
            said = f"Охрана выставлена: {done['total']} из {done['max']}."
        elif action == "recall":
            from bot.squad_service import SquadError, recall

            try:
                await recall(db, player, _int_field(data, "npc"))
            except SquadError as error:
                return web.json_response({"error": str(error)}, status=409)
            said = "Боец снят с точки."
        elif action == "done":
            war.forget_result(player.user_id)
            said = ""
        else:
            return web.json_response({"error": "Непонятное действие."}, status=400)
    except TurfError as error:
        return web.json_response({"error": str(error)}, status=409)
    except (TypeError, ValueError):
        return web.json_response({"error": "Непонятное нажатие."}, status=400)

    fresh = await db.get_player(player.user_id) or player
    return await _turf_state(request, fresh, said)


# ---------- учёба: корпус, колледж, академия и университет ----------


async def _study_state(
    request: web.Request, player, said: str = "", extra: dict | None = None
) -> web.Response:
    config = request.app[CONFIG_KEY]
    body = build_study(player, now_ts(), said)
    if extra:
        body.update(extra)
    body["card"] = build_card(player, config.bot_token, player.user_id)
    return web.json_response(body)


async def api_study(request: web.Request) -> web.Response:
    """Учёба: приёмная этого дома, свой курс и идущее занятие."""
    player = await _at(request, Service.STUDY)
    return await _study_state(request, player)


async def api_study_action(request: web.Request) -> web.Response:
    """Записаться, встать на занятие, взять билет или сдать его."""
    data = await _payload(request)
    action = str(data.get("action") or "")
    db = request.app[DB_KEY]
    player = await _at(request, Service.STUDY)
    extra: dict | None = None
    try:
        if action == "enrol":
            said = await study_enrol(db, player, str(data.get("course") or ""))
        elif action == "leave":
            said = await study_leave(db, player)
        elif action == "attend":
            until = await study_attend(db, player)
            left = format_duration(max(0, until - now_ts()))
            said = f"Занятие пошло: {left} на месте, уйти нельзя."
        elif action == "exam":
            # Билет не меняет состояния: его берут посмотреть, а
            # попытку засчитывают только по ответам
            course, questions = await study_start_exam(db, player)
            return await _study_state(
                request, player, "", {"exam": exam_payload(questions, course)}
            )
        elif action == "pass":
            answers = [int(one) for one in data.get("answers") or []]
            course, right, won = await study_pass(db, player, answers)
            extra = {
                "attempt": {
                    "right": right,
                    "total": EXAM_SIZE,
                    "need": PASS_MARK,
                    "passed": won,
                    "title": course.diploma_title,
                }
            }
            said = (
                f"Экзамен сдан: {right} из {EXAM_SIZE}. "
                f"Ты получаешь документ — {course.diploma_title}."
                if won
                else (
                    f"Не сдал: {right} из {EXAM_SIZE}, а нужно {PASS_MARK}. "
                    "Пересдача через неделю."
                )
            )
        else:
            return web.json_response({"error": "Непонятное действие."}, status=400)
    except StudyError as error:
        return web.json_response({"error": str(error)}, status=409)
    except (TypeError, ValueError):
        return web.json_response({"error": "Непонятный ответ."}, status=400)

    fresh = await db.get_player(player.user_id) or player
    return await _study_state(request, fresh, said, extra)


# ---------- бар: бармен и его задания ----------


async def _bar_state(request: web.Request, player, said: str = "") -> web.Response:
    db = request.app[DB_KEY]
    config = request.app[CONFIG_KEY]
    body = build_bar(player, await quest_journal(db, player), now_ts(), said)
    body["card"] = build_card(player, config.bot_token, player.user_id)
    return web.json_response(body)


async def api_bar(request: web.Request) -> web.Response:
    """Бар: бармен за стойкой, разговор и список заданий."""
    player = await _at(request, Service.TAVERN)
    return await _bar_state(request, player)


async def api_bar_action(request: web.Request) -> web.Response:
    """Ответ бармену: взять задание, сдать его или ответить на вопрос."""
    data = await _payload(request)
    action = str(data.get("action") or "")
    db = request.app[DB_KEY]
    player = await _at(request, Service.TAVERN)
    try:
        if action == "take":
            said = await quest_take(db, player, str(data.get("quest") or ""))
        elif action == "hand":
            said = await quest_hand(db, player, str(data.get("quest") or ""))
        elif action == "answer":
            right, said = await quest_answer(
                db, player, int(data.get("step", 0)), int(data.get("option", -1))
            )
        elif action in ("later", "bye"):
            said = ""
        else:
            return web.json_response({"error": "Непонятное действие."}, status=400)
    except QuestError as error:
        return web.json_response({"error": str(error)}, status=409)
    except (TypeError, ValueError):
        return web.json_response({"error": "Непонятный ответ."}, status=400)
    fresh = await db.get_player(player.user_id) or player
    return await _bar_state(request, fresh, said)


async def api_quests(request: web.Request) -> web.Response:
    """Список заданий бойца — вкладка «Квесты» в карточке.

    Места тут нет нарочно: журнал боец носит с собой, и смотреть в него
    можно откуда угодно.
    """
    player = await _own_player(request)
    db = request.app[DB_KEY]
    log = await quest_journal(db, player)
    chapters = chapters_payload(player, log)
    rows = [one for chapter in chapters for one in chapter["quests"]]
    return web.json_response(
        {
            # Главами и плоским списком сразу: журнал рисуется главами, а
            # счётчик «сдано из двадцати» считается по всем
            "chapters": chapters,
            "quests": rows,
            "level": player.level,
            "done": sum(1 for row in rows if row["state"] == "done"),
            "total": len(rows),
            # Где искать того, кто их раздаёт
            "giver": "Бармен в Баре",
        }
    )


async def avatar(request: web.Request) -> web.StreamResponse:
    """Отдать фото бойца. Ссылка подписана и живёт час."""
    config = request.app[CONFIG_KEY]
    db = request.app[DB_KEY]
    bot = request.app[BOT_KEY]

    try:
        user_id = int(request.match_info["user_id"])
        expires = int(request.query.get("expires", "0"))
    except ValueError as error:
        raise web.HTTPBadRequest(text="плохая ссылка") from error

    token = request.query.get("token", "")
    if not check_avatar_token(user_id, config.bot_token, expires, token):
        raise web.HTTPForbidden(text="ссылка просрочена")

    player = await db.get_player(user_id)
    if player is None or not player.avatar_file_id:
        raise web.HTTPNotFound(text="аватара нет")

    file = await bot.get_file(player.avatar_file_id)
    stream = await bot.download_file(file.file_path)
    return web.Response(
        body=stream.read(),
        content_type="image/jpeg",
        headers={"Cache-Control": "private, max-age=3600"},
    )


async def healthz(request: web.Request) -> web.Response:
    return web.json_response({"status": "ok"})


@web.middleware
async def travel_guard(request: web.Request, handler):
    """Отказ по месту — такой же отказ, как «не хватает кредитов».

    Проверку места ставит `_at`, а мест этих десяток. Ловить её в каждой
    ручке значит написать один и тот же except двенадцать раз и однажды
    забыть — тогда «сходи в мастерскую» превратится в пятисотку.

    Здесь же ловится «ты на ринге»: её поднимает тот же `_at`, ещё до
    всякой услуги. Ручки, которые работают с вещами, ловят её и сами, а
    ручки, которые только показывают прилавок, — нет, и до этой сети им
    оставалась пятисотка на бойце, которого позвали в бой из группы.
    """
    try:
        return await handler(request)
    except (TravelError, InventoryError) as error:
        return web.json_response({"error": str(error)}, status=409)


# ---------- стенд сцены боя ----------


# Стенд собирает ход настоящим движком и настоящим сериализатором. Так
# и задумано: показывать сцене выдуманный json значило бы проверять её
# против моего представления о сервере, а не против сервера. Расходится
# форма — стенд ломается первым, а не игрок в бою.
SCENE_LEFT = 1
SCENE_RIGHT = 2
# Урон по умолчанию, если не задан. Числа взяты правдоподобные, чтобы
# шкала двигалась заметно, а бой не кончался с первого удара
SCENE_DAMAGE = {
    "hit": 19,
    "crit": 36,
    "break": 24,
    "counter": 14,
}


def _scene_fighter(user_id: int, name: str, code: str) -> Fighter:
    """Боец стенда: настоящий класс, его же базовые характеристики."""
    one = FIGHTER_CLASSES[code]
    fighter = Fighter(user_id=user_id, name=name, fclass=one, stats=one.base_stats)
    fighter.hp = fighter.max_hp
    return fighter


def _scene_strike(
    asked: dict[str, Any], fighters: dict[int, Fighter], hp: dict[int, int]
) -> Strike:
    """Один удар стенда. Исход выбирает человек, остальное — движок."""
    by_left = asked.get("by", "left") == "left"
    attacker = SCENE_LEFT if by_left else SCENE_RIGHT
    defender = SCENE_RIGHT if by_left else SCENE_LEFT
    outcome = Outcome(asked.get("outcome", "hit"))
    zone_code = asked.get("zone") or "chest"
    zone = None if outcome is Outcome.SKIP else Zone(zone_code)

    damage = int(asked.get("damage") or SCENE_DAMAGE.get(outcome.value, 0))
    if outcome in (Outcome.BLOCK, Outcome.DODGE, Outcome.SKIP, Outcome.COUNTER):
        damage = 0
    counter = (
        int(asked.get("counter") or SCENE_DAMAGE["counter"])
        if outcome is Outcome.COUNTER
        else 0
    )

    hp[defender] = max(0, hp[defender] - damage)
    hp[attacker] = max(0, hp[attacker] - counter)
    return Strike(
        attacker_id=attacker,
        defender_id=defender,
        zone=zone,
        outcome=outcome,
        block=(Zone(zone_code),) if outcome is not Outcome.SKIP else (),
        damage=damage,
        counter_damage=counter,
        ability=str(asked.get("ability") or ""),
        defence_ability=str(asked.get("defence_ability") or ""),
        missed_turn=outcome is Outcome.SKIP,
        defender_hp_after=hp[defender],
        attacker_hp_after=hp[attacker],
    )


async def api_scene(request: web.Request) -> web.Response:
    """Ход для стенда сцены: собран движком, сериализован как в бою."""
    # Та же дверь, что у остального мини-аппа: стенд не заводит
    # отдельного входа без проверки
    await _viewer(request)
    asked = await request.json()

    left_code = str(asked.get("left") or "warrior")
    right_code = str(asked.get("right") or "tank")
    if left_code not in FIGHTER_CLASSES or right_code not in FIGHTER_CLASSES:
        raise web.HTTPBadRequest(text="нет такого класса", content_type="text/plain")

    fighters = {
        SCENE_LEFT: _scene_fighter(SCENE_LEFT, str(asked.get("left_name") or "Слева"), left_code),
        SCENE_RIGHT: _scene_fighter(SCENE_RIGHT, str(asked.get("right_name") or "Справа"), right_code),
    }
    before = {uid: one.hp for uid, one in fighters.items()}
    hp = dict(before)

    strikes: list[Strike] = []
    for one in asked.get("strikes") or []:
        try:
            strikes.append(_scene_strike(one, fighters, hp))
        except ValueError as error:  # чужая зона или исход
            raise web.HTTPBadRequest(
                text=str(error), content_type="text/plain"
            ) from error

    for uid, one in fighters.items():
        one.hp = hp[uid]

    dead = [uid for uid, left in hp.items() if left <= 0]
    result = RoundResult(
        number=int(asked.get("number") or 1),
        strikes=strikes,
        hp_after=dict(hp),
        hp_before=before,
        simultaneous=asked.get("resolution") == "simultaneous",
        finished=bool(dead),
        winner_id=(
            next((uid for uid in hp if uid not in dead), None) if dead else None
        ),
    )
    said = strike_lines(result, fighters, random.Random(7))
    return web.json_response(
        {
            "fighters": [
                fighter_payload(one, ready=True, you=uid == SCENE_LEFT)
                for uid, one in fighters.items()
            ],
            "turn": turn_payload(result, said),
            "zones": [
                {"code": zone.value, "title": zone.title} for zone in ALL_ZONES
            ],
            "classes": [
                {"code": code, "title": one.title, "emoji": one.emoji}
                for code, one in FIGHTER_CLASSES.items()
            ],
            "outcomes": [
                {"code": outcome.value, "title": OUTCOME_TITLES[outcome][1],
                 "emoji": OUTCOME_TITLES[outcome][0]}
                for outcome in Outcome
            ],
        }
    )


def create_app(
    bot,
    db: Database,
    config: Config,
    duels=None,
    store=None,
    raids=None,
    battles=None,
) -> web.Application:
    app = web.Application(middlewares=[travel_guard])
    app[BOT_KEY] = bot
    app[TRAVEL_KEY] = Travel(db)
    app[SEEN_KEY] = {}
    app[DB_KEY] = db
    app[CONFIG_KEY] = config
    app[STAMP_KEY] = asset_stamp()
    if duels is not None:
        app[DUELS_KEY] = duels
    if store is not None:
        app[STORE_KEY] = store
    if raids is not None:
        app[RAIDS_KEY] = raids
    if battles is not None:
        app[BATTLES_KEY] = battles
    app[TRADE_KEY] = TradeService(db)
    # Войну за территории держит само приложение: она живёт в мини-аппе,
    # ветки в группе у неё нет, и заводить её снаружи незачем
    app[WAR_KEY] = TurfWar(db)
    # Ограбления: та же история, что и у войны, — живут в мини-аппе
    app[ROB_KEY] = RobberyService(db)
    # Кого дорога спрашивает, можно ли уходить: из недодранного боя нельзя.
    # Война за территории там же: точку берут ногами, и уйти из-под неё
    # посреди сбора или волны — то же бегство, что и посреди дуэли
    app[TRAVEL_KEY].watch(duels, raids, battles, app[WAR_KEY], app[ROB_KEY])
    # А обмен спрашивает то же самое про стол: позвать занятого бойцом
    # нельзя, и согласиться, пока тебя ждут на ринге, — тоже
    app[TRADE_KEY].watch(duels, raids, battles)
    app.add_routes(
        [
            web.get("/", index),
            # Стенд сцены боя: выбрать бойцов, задать размен и увидеть,
            # как его покажет игра. Тот же конвейер, что в бою
            web.get("/scene", scene_page),
            web.post("/api/scene", api_scene),
            # Сверочный лист оружейной: вся сотня вещей в руках с
            # картинками, числами и полем для пометок. Владельцу, не игре
            web.get("/arsenal", arsenal_page),
            web.get("/api/arsenal", api_arsenal),
            # Лестница ступеней: стол на двенадцать строк и вещи по
            # ступеням, с пустыми ступенями и дырами по видам урона
            web.get("/steps", steps_page),
            web.get("/api/steps", api_steps),
            # Макет вооружённой дуэли: снаряжения воина, ручные события,
            # покадровый показ. Полосы берутся прямо из бакета
            web.get("/armed", armed_page),
            web.get("/api/armed", api_armed),
            web.get("/api/card", api_card),
            web.get("/api/map", api_map),
            web.post("/api/travel", api_travel),
            web.post("/api/oops", api_oops),
            web.post("/api/equip", api_equip),
            web.post("/api/unequip", api_unequip),
            web.post("/api/repair", api_repair),
            web.post("/api/ability", api_ability),
            web.post("/api/daily", api_daily),
            web.get("/api/workshop", api_workshop),
            web.get("/api/hospital", api_hospital),
            web.post("/api/heal", api_heal),
            web.post("/api/injury", api_injury),
            web.post("/api/mod", api_mod),
            web.post("/api/handin", api_handin),
            web.get("/api/shop", api_shop),
            web.post("/api/buy", api_buy),
            web.post("/api/use", api_use),
            web.post("/api/upgrade", api_upgrade),
            web.post("/api/mastery", api_mastery),
            web.get("/api/club", api_club),
            web.get("/api/ladder", api_ladder),
            web.post("/api/seen", api_seen),
            web.get("/api/players", api_players),
            web.get("/api/fights", api_fights),
            web.post("/api/fight", api_fight),
            web.get("/api/history", api_history),
            web.get("/api/transfers", api_transfers),
            web.post("/api/transfers", api_transfers_action),
            web.get("/api/bank", api_bank),
            web.post("/api/bank", api_bank_action),
            web.post("/api/purse", api_purse),
            web.get("/api/school", api_school),
            web.post("/api/school", api_school_action),
            web.get("/api/police", api_police),
            web.post("/api/police", api_police_action),
            web.post("/api/licence", api_licence),
            web.get("/api/hr", api_hr),
            web.post("/api/hr", api_hr_action),
            web.get("/api/work", api_work),
            web.post("/api/work", api_work_action),
            web.get("/api/gym", api_gym),
            web.post("/api/gym", api_gym_action),
            web.get("/api/insurance", api_insurance),
            web.post("/api/insurance", api_policy),
            web.get("/api/trade", api_trade),
            web.post("/api/trade", api_trade_action),
            web.get("/api/raid", api_raid),
            web.post("/api/raid", api_raid_action),
            web.get("/api/raids", api_raids_history),
            web.get("/api/battle", api_battle),
            web.post("/api/battle", api_battle_action),
            web.get("/api/fight/{fight_id}", api_fight_log),
            web.get("/api/magic", api_magic),
            web.post("/api/pro", api_pro),
            web.post("/api/promo", api_promo),
            web.get("/api/looks", api_looks),
            web.get("/api/barber", api_barber),
            web.post("/api/barber", api_barber_action),
            web.post("/api/look", api_look),
            web.get("/api/topup", api_topup),
            web.post("/api/invoice", api_invoice),
            web.get("/api/elections", api_elections),
            web.post("/api/elections", api_elections_action),
            web.get("/api/crowd", api_crowd),
            web.post("/api/crowd", api_crowd_action),
            web.get("/api/mafia", api_mansion),
            web.post("/api/mafia", api_mansion_action),
            web.get("/api/clan", api_clan),
            web.post("/api/clan", api_clan_action),
            web.get("/api/flats", api_house_flats),
            web.post("/api/flats", api_house_action),
            web.get("/api/post", api_post),
            web.post("/api/post", api_post_action),
            web.get("/api/arena", api_arena),
            web.post("/api/arena", api_arena_action),
            web.get("/api/prison", api_prison),
            web.post("/api/prison", api_prison_action),
            web.get("/api/dorm", api_dorm),
            web.post("/api/dorm", api_dorm_action),
            web.get("/api/casino", api_casino),
            web.post("/api/casino", api_casino_action),
            web.get("/api/dojo", api_dojo),
            web.post("/api/dojo", api_dojo_action),
            web.get("/api/squad", api_squad),
            web.post("/api/squad", api_squad_action),
            web.get("/api/hire", api_hire),
            web.post("/api/hire", api_hire_action),
            web.get("/api/market", api_market),
            web.post("/api/market", api_market_action),
            web.get("/api/charge", api_charge),
            web.post("/api/charge", api_charge_action),
            web.get("/api/wash", api_wash),
            web.post("/api/wash", api_wash_action),
            web.get("/api/blackout", api_blackout),
            web.post("/api/blackout", api_blackout_action),
            web.get("/api/court", api_court),
            web.post("/api/court", api_court_action),
            web.get("/api/cars", api_cars),
            web.post("/api/cars", api_cars_action),
            web.post("/api/used-cars", api_used_cars_action),
            web.get("/api/keys", api_keys),
            web.post("/api/keys", api_wheel),
            web.get("/api/turf", api_turf),
            web.post("/api/turf", api_turf_action),
            web.get("/api/study", api_study),
            web.post("/api/study", api_study_action),
            web.get("/api/bar", api_bar),
            web.post("/api/bar", api_bar_action),
            web.get("/api/quests", api_quests),
            web.get("/avatar/{user_id}", avatar),
            web.get("/healthz", healthz),
            web.static("/static", STATIC_DIR),
        ]
    )
    return app


async def run_webapp(
    bot,
    db: Database,
    config: Config,
    duels=None,
    store=None,
    raids=None,
    battles=None,
) -> web.AppRunner:
    """Поднять сервер мини-аппа рядом с ботом. Вернуть runner для остановки."""
    runner = web.AppRunner(
        create_app(bot, db, config, duels, store, raids, battles)
    )
    await runner.setup()
    site = web.TCPSite(runner, config.webapp_host, config.webapp_port)
    await site.start()
    logger.info(
        "Мини-апп слушает %s:%s, снаружи ожидается %s",
        config.webapp_host,
        config.webapp_port,
        config.webapp_url,
    )
    return runner
