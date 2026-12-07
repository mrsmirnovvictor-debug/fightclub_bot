"""Бой глазами мини-аппа: то же состояние, что и в ветке, только данными.

Мини-апп — второй пульт к тому же бою. Ходы считает всё тот же
`DuelService`, здесь нет ни одной строчки правил: только перевод живой
сессии в json, который умеет нарисовать страница.

Экран сам себя опрашивает раз в пару секунд, поэтому ответ всегда полный —
по нему видно, что рисовать: список вызовов, свой висящий вызов или
панель идущего боя.
"""

from __future__ import annotations

from typing import Any

from bot.duel_service import Challenge, DuelService, DuelSession
from bot.game import art
from bot.game.armed import armed_line_of
from bot.game.clock import club_date
from bot.game.classes import (
    ALL_ZONES,
    BLOCK_WIDTH,
    block_button,
    block_combos,
    get_class,
)
from bot.game.equipment import BARE_HANDS_ICON
from bot.game.combat import (
    TURNS_PER_ROUND,
    Fighter,
    boxing_round,
    turn_in_round,
)
from bot.game.locations import FIGHT_CLUB, Service, get_location
from bot.game.modes import FightMode, mode_of
from bot.content.abilities import get_ability
from bot.game.abilities import (
    MAX_ENERGY,
    MAX_PER_TURN,
    Source,
    energy_gain,
)
from bot.game.scout import advise
from bot.game.trainer import (
    TRAINER_ART,
    TRAINER_EMOJI,
    TRAINER_ID,
    TRAINER_NAME,
    may_learn,
    trainer_level,
)
from bot.models import Player
from bot.trainer_service import TRAINER_CHALLENGE_ID, calls

# Кнопки удара одни и те же на весь клуб: зон пять, и от снаряжения их
# число не зависит. А вот сколько будет столбцов ударов и какой ширины
# блок — зависит, поэтому это считается по бойцу.
ATTACK_BUTTONS: tuple[dict[str, str], ...] = tuple(
    {"zone": zone.value, "title": zone.title.capitalize()} for zone in ALL_ZONES
)
def block_buttons(width: int = BLOCK_WIDTH) -> list[dict[str, str]]:
    """Кнопки блока нужной ширины: со щитом их три зоны вместо двух.

    Надпись здесь короче, чем в ветке: «Голова+Корпус» вместо
    «🛡 Голова + Корпус». В карточке этих столбцов до трёх, и на телефоне
    длинная надпись переносится на вторую строку — а строка выбора должна
    быть одна. Полное название с пояснением про щит уходит в подсказку.
    """
    return [
        {
            "zone": combo[0].value,
            "title": "+".join(zone.title.capitalize() for zone in combo),
            "hint": block_button(combo)[2:],
        }
        for combo in block_combos(width)
    ]


def hands_payload(fighter: Fighter | None) -> list[dict[str, Any]]:
    """Столбцы ударов: по одному на руку с оружием.

    `title` — название оружия, оно уходит в подсказку. Подписан столбец
    коротким `label`: «Удар» или «Удар 1» и «Удар 2», когда рук две. Длинное
    название в заголовке переносилось на вторую строку и разъезжалось с
    соседними столбцами, а места на телефоне под три столбца немного.

    Пусто — бойца в этом бою нет; тогда страница рисует один столбец, как
    было до второй руки.
    """
    if fighter is None:
        return [
            {"hand": 0, "icon": BARE_HANDS_ICON, "title": "Кулаки", "label": "Удар"}
        ]
    icons = fighter.weapon_icons
    titles = fighter.equipment.weapon_titles or ("Кулаки",)
    hands = fighter.attacks_per_round
    return [
        {
            "hand": hand,
            "icon": icons[hand] if hand < len(icons) else BARE_HANDS_ICON,
            "title": titles[hand] if hand < len(titles) else "Кулаки",
            "label": f"Удар {hand + 1}" if hands > 1 else "Удар",
        }
        for hand in range(hands)
    ]


# Блок по умолчанию — без щита. Им пользуется страница, пока бойца в бою
# ещё нет: список вызовов рисуется до всякого снаряжения.
BLOCK_BUTTONS: tuple[dict[str, str], ...] = tuple(block_buttons())


def mode_payload(mode: FightMode) -> dict[str, Any]:
    return {"code": mode.value, "title": mode.title, "emoji": mode.emoji}


def art_line_of(fighter: Fighter) -> str:
    """Какую папку образов брать сцене боя для этого бойца.

    Имя папки не всегда равно коду класса: `rogue` рисуется как
    `trickster`, женский боец — как `female` при любом классе, а Тренер
    выходит своим комплектом, даже когда дерётся в классе ученика. Весь
    этот выбор живёт в одном месте, `bot.game.art`, а по экранам
    расходится готовым именем: заведись вторая копия правила — в дуэли
    или в групповом бою, — она разъехалась бы с первой, и сцена молча
    начала бы грузить не того бойца.
    """
    if fighter.user_id == TRAINER_ID:
        return TRAINER_ART
    # С оружием в руках боец выходит вооружённой линией: какой именно —
    # решают руки, а не вещь (`bot.game.armed`). Фигура у всех пока
    # одна, воин: классовых вооружённых линий ещё не рисовали, и
    # показывать голые руки тому, у кого в руках топор, честнее нельзя
    armed = armed_line_of(fighter)
    if armed:
        return armed
    return art.art_line(fighter.fclass.code, female=fighter.female)


def fighter_payload(fighter: Fighter, ready: bool, you: bool) -> dict[str, Any]:
    return {
        "user_id": fighter.user_id,
        "name": fighter.name,
        "level": fighter.level,
        "emoji": fighter.fclass.emoji,
        "fclass": fighter.fclass.title,
        # Код класса рядом с названием, и не для красоты. Название
        # локализовано — по нему нельзя выбрать ни комплект образов для
        # сцены боя, ни что-либо ещё: переведут надпись, и выбор
        # молча развалится. Для показа остаётся `fclass`, для выбора —
        # этот код
        "class_code": fighter.fclass.code,
        # Какую папку образов брать сцене боя — разбор в `art_line_of`
        "art_line": art_line_of(fighter),
        "hp": fighter.hp,
        "max_hp": fighter.max_hp,
        "percent": round(fighter.hp_percent * 100),
        "damage_dealt": fighter.damage_dealt,
        "ready": ready,
        "you": you,
        "weapon": fighter.weapon,
        "weapon_icon": fighter.weapon_icon,
    }


def challenge_payload(challenge: Challenge, viewer_id: int) -> dict[str, Any]:
    return {
        "id": challenge.id,
        "mode": mode_payload(challenge.mode),
        "mine": challenge.challenger.user_id == viewer_id,
        # Адресный вызов принять может только тот, кому он брошен
        "personal": challenge.target_id is not None,
        "in_app": challenge.chat_id is None,
        "challenger": {
            "user_id": challenge.challenger.user_id,
            "name": challenge.challenger.nickname,
            "level": challenge.challenger.level,
            "emoji": challenge.challenger.fclass.emoji,
            "fclass": challenge.challenger.fclass.title,
        },
    }


def trainer_row(
    trainer: Player, learner: Player, busy: bool
) -> dict[str, Any] | None:
    """Заявка Тренера для списка вызовов. None — показывать нечего.

    Выше четвёртого уровня её не видно вовсе: учиться у Тренера уже
    нельзя, и вечно серая строка в списке только мешала бы. А вот пока
    он занят или не затянулся, строка остаётся — с подписью, почему
    сейчас нельзя: иначе заявка то появлялась бы, то исчезала, и по
    экрану нельзя было бы понять, что в клубе вообще есть Тренер.

    Выглядит она как обычный вызов, потому что это он и есть. Отличает
    её `npc`: кнопка уходит другим действием, живого вызова за ней нет.
    """
    if not may_learn(learner.level):
        return None
    open_now = calls(trainer, busy=busy)
    # Класс — ученика, уровень — его плюс фора: в строке должно стоять
    # то, с чем Тренер выйдет, а не то, что лежит в его записи
    fclass = get_class(learner.class_code)
    return {
        "id": TRAINER_CHALLENGE_ID,
        "npc": True,
        "mode": mode_payload(FightMode.FIST),
        "mine": False,
        "personal": False,
        "in_app": True,
        "open": open_now,
        # Подпись говорит, кто это и зачем он нужен. Числа — уровень и
        # класс — стоят в самой строке и в карточке по кнопке ℹ️, и
        # повторять их здесь значило бы объяснять бой до боя
        "note": (
            "Твой учитель, который поможет набраться опыта."
            if open_now
            else "Твой учитель сейчас занят. Загляни позже."
        ),
        # Фора — то, что о бое надо знать заранее: подпись говорит это
        # словами, а кнопка ℹ️ рядом открывает его карточку, где те же
        # числа стоят целиком
        "mirror": True,
        "challenger": {
            "user_id": TRAINER_ID,
            "name": TRAINER_NAME,
            "level": trainer_level(learner.level),
            # Значок свой, а не классовый: класс в строке — ученика, и
            # его значок читался бы как «он твой же боец». Класс при
            # этом остаётся названием: подпись под строкой объясняет,
            # почему он совпал с твоим
            "emoji": TRAINER_EMOJI,
            "fclass": fclass.title,
        },
    }


def spar_row(row: dict, npc: Player, owner: Player, busy: bool) -> dict[str, Any]:
    """Строка спарринга со своим бойцом — такая же заявка, как у Тренера.

    Выглядит вызовом, потому что это он и есть: хозяин выходит против
    своего человека. Отличает её `spar` — номер бойца, которого зовут
    на ринг; живого вызова за ней нет.

    Занятого бойца из списка не прячем, а гасим с подписью: исчезающая
    строка читалась бы как сбой, а по подписи видно, что с ним не так —
    лежит, держит точку или уже на ринге.
    """
    fclass = get_class(npc.class_code)
    why = ""
    if row["hospital_at"]:
        why = "В больнице. Забери его, и выходите на ринг."
    elif row["spot"]:
        why = "Держит точку. Сними его оттуда, если нужен здесь."
    elif busy:
        why = "Уже на ринге."
    elif not npc.can_fight():
        why = "Ещё не отдышался после боя."
    return {
        "id": -npc.user_id,
        "npc": True,
        "spar": npc.user_id,
        # Чем выйдет сам хозяин, если режим не назван
        "mode": mode_payload(FightMode.FIST),
        # Чем драться, выбирает хозяин, и выбор этот — смысл
        # тренировки: на кулаках спорят характеристики, с оружием
        # проверяют то, что куплено и надето. Поэтому у своего бойца
        # не одна кнопка «принять», а по кнопке на режим
        "modes": [mode_payload(one) for one in FightMode],
        "mine": False,
        "personal": False,
        "in_app": True,
        "open": not why,
        "note": why or (
            "Твой боец. Опыт идёт обоим, в рейтинг и статистику бой не идёт."
        ),
        "mirror": False,
        "challenger": {
            "user_id": npc.user_id,
            "name": npc.nickname,
            "level": npc.level,
            "emoji": fclass.emoji,
            "fclass": fclass.title,
        },
    }


def duel_payload(
    session: DuelSession,
    viewer_id: int,
    auto: bool = False,
    auto_delay: int = 0,
) -> dict[str, Any]:
    """Панель боя: кто с кем, чей ход, что уже нажато и чем всё кончилось."""
    mine = session.choices.get(viewer_id)
    return {
        "id": session.id,
        # Автобой: игра нажимает за того, кто его включил. Флаг нужен
        # кнопке — она же и выключатель, и показывать ей надо текущее
        # состояние, а не последнее нажатие
        "auto": auto,
        "auto_delay": auto_delay,

        "mode": mode_payload(session.mode),
        "in_app": session.in_app,
        "started": session.started,
        # Гонга ещё не было: соперник вышел, и слово за тем, кто звал
        "challenger_id": session.challenger_id,
        "yours_to_start": viewer_id == session.challenger_id,
        # Бой доигран: панель держится на экране, пока итог не закроют
        "finished": session.finished,
        "summary": session.summary,
        # Номер размена подряд, от первого удара: по нему экран и
        # считает ход. Раунд и удар в нём остаются — их считает ветка
        "number": session.round_number,
        "round": boxing_round(session.round_number) if session.round_number else 0,
        "turn": turn_in_round(session.round_number) if session.round_number else 0,
        "turns_per_round": TURNS_PER_ROUND,
        # Раундов у боя с оружием больше: снаряжению нужно время показать себя
        "rounds": session.mode.rounds,
        # Пауза между раундами: в мини-аппе её нет, а бой из ветки может
        # застать бойцов в углах — тогда панель ждёт вместе с ними
        "resting": session.resting,
        "fighters": [
            fighter_payload(
                session.fighters[user_id],
                ready=session.is_ready(user_id),
                you=user_id == viewer_id,
            )
            for user_id in session.order
        ],
        # Чем боец бьёт: столбец ударов на каждую руку. Со вторым оружием их
        # два, со щитом блок шире — набор кнопок у каждого свой.
        "hands": hands_payload(session.fighters.get(viewer_id)),
        "blocks": block_buttons(
            session.fighters[viewer_id].block_width
            if viewer_id in session.fighters
            else BLOCK_WIDTH
        ),
        # Что этот боец уже выбрал: страница подсвечивает нажатое
        "chosen": {
            "attacks": {
                str(hand): zone.value
                for hand, zone in (mine.attacks.items() if mine else ())
            },
            "attack": mine.attack.value if mine and mine.attack else None,
            "block": mine.block[0].value if mine and mine.block else None,
        },
        "yours": viewer_id in session.fighters,
        # Разбор по ходам: свежий ход последний, как в ветке
        "log": session.rounds,
        # Подсказки аналитика — только подписчику и только про соперника
        "scout": scout_payload(session, viewer_id),
        # Приёмы и шкала энергии — только свои: чужие заготовки соперник
        # видеть не должен, иначе приём перестаёт быть неожиданностью
        "abilities": abilities_payload(session.fighters.get(viewer_id)),
    }


def abilities_payload(fighter: Fighter | None) -> dict[str, Any] | None:
    """Шкала бойца и его приёмы: что нажимается, а что ещё копится.

    Заготовки показываем свои: боец должен видеть, что уже нажал, — приём
    ждёт своего момента и может провисеть несколько ходов.
    """
    if fighter is None:
        return None
    pressed = {charge.ability.code for charge in fighter.charges}
    return {
        "energy": fighter.energy,
        "max": MAX_ENERGY,
        # Чем этот класс копит и по сколько — иначе прыжок шкалы на три
        # выглядит как подарок ниоткуда
        "source": energy_note(fighter),
        # Сколько приёмов ещё можно пустить в дело в этом ходу
        "left": max(0, MAX_PER_TURN - fighter.pressed),
        "per_turn": MAX_PER_TURN,
        # По цене, а не по порядку изучения: в бою на приёмы смотрят
        # снизу вверх — «что я могу себе позволить прямо сейчас», — и
        # три энергии всегда стоят первыми, двенадцать последними
        "tricks": sorted(
            (
                {
                    "code": code,
                    "title": ability.title,
                    "icon": ability.icon,
                    "image": ability.picture,
                    "note": ability.note,
                    "cost": fighter.loadout.cost_of(code),
                    "ready": fighter.can_use(code),
                    "armed": code in pressed,
                }
                for code, ability in (
                    (code, get_ability(code)) for code in fighter.loadout.slots
                )
                if ability is not None
            ),
            key=lambda one: (one["cost"], one["title"]),
        ),
    }


def scout_payload(session: DuelSession, viewer_id: int) -> dict[str, Any] | None:
    """Что аналитик говорит этому бойцу перед ходом. None — молчит.

    Считается по законченным ходам и по прошлым боям соперника. Текущий
    выбор соперника сюда не попадает: `session.choices` этот код не
    трогает, и подсказка ничего не знает о нажатых прямо сейчас кнопках.

    Ответ у каждого свой: карточку боя мини-апп собирает под зрителя, и
    строки аналитика видит только тот, кто за него платит.
    """
    if session.finished or viewer_id not in session.fighters:
        return None
    player = session.players.get(viewer_id)
    if player is None or not player.is_pro():
        return None
    rival_id = next(uid for uid in session.order if uid != viewer_id)
    habits = session.habits.get(rival_id)
    if habits is None:
        return None
    # Совет по блоку считаем на ширину блока этого бойца: со щитом он
    # держит три зоны, и советовать ему пару значило бы советовать меньше
    # того, что он может нажать
    fighter = session.fighters[viewer_id]
    advice = advise(habits, session.rounds, rival_id, fighter.block_width)
    return advice.as_dict()


# Чем копится шкала у каждого класса — словами, для подписи под баром.
# Ставку пишем числом намеренно: у воина удар даёт сразу три, шкала растёт
# прыжками, и без подписи это выглядит как будто энергия взялась сама
ENERGY_TITLES: dict[str, tuple[Source, str]] = {
    "warrior": (Source.HIT, "за точный удар"),
    "rogue": (Source.DODGE, "за уворот"),
    "assassin": (Source.CRIT, "за критический удар"),
    "tank": (Source.BLOCK, "за блок"),
}


def energy_note(fighter: Fighter) -> str:
    """Подпись под шкалой: сколько и за что."""
    row = ENERGY_TITLES.get(fighter.fclass.code)
    if row is None:  # pragma: no cover - классов ровно четыре
        return ""
    source, words = row
    points = energy_gain(fighter.fclass.code, source, fighter.has_shield)
    return f"+{points} {words}"

FIGHT_CLUB_TITLE = get_location(FIGHT_CLUB).title


def at_club(player: Player) -> bool:
    """Стоит ли боец там, где дерутся."""
    place = get_location(player.where())
    return place is not None and place.allows(Service.FIGHT)


def build_fights(
    player: Player,
    service: DuelService | None,
    trainer: dict[str, Any] | None = None,
    squad: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Всё, что нужно вкладке «Бои», одним ответом.

    Ответ один на три раздела клуба: идущий бой, живые заявки
    («Одиночные бои») и тренировки — Тренер и свои бойцы. Разделы
    опрашивают один и тот же адрес, потому что состояние у них общее:
    вышел на ринг — и в тренировках принимать уже нечего.
    """
    body: dict[str, Any] = {
        "attacks": [dict(row) for row in ATTACK_BUTTONS],
        "blocks": [dict(row) for row in BLOCK_BUTTONS],
        "modes": [mode_payload(mode) for mode in FightMode],
        "duel": None,
        "challenge": None,
        "challenges": [],
        # Тренировки живут своим разделом: это бои против города, а не
        # чужие заявки. Смешанные в один список, они путали одно с
        # другим — новичок искал живого соперника и находил Тренера
        "training": [],
        "can_fight": player.can_fight(),
        # Драться можно только в клубе. Список боёв при этом отдаём:
        # ушедшему за покупками полезно видеть, что его ждут
        "at_club": at_club(player),
        "club_title": FIGHT_CLUB_TITLE,
    }
    if service is None:  # pragma: no cover - бот без сервиса боёв не живёт
        return body

    # Итог законченного боя показываем на месте боя: закроет — вернётся ринг
    duel = service.duel_of_user(player.user_id) or service.result_of_user(
        player.user_id
    )
    if duel is not None:
        body["duel"] = duel_payload(
            duel,
            player.user_id,
            auto=service.auto.is_on(duel.id, player.user_id),
            auto_delay=service.auto.delay,
        )
        return body

    body["challenge"] = None
    own = service.challenge_of_user(player.user_id)
    if own is not None:
        body["challenge"] = challenge_payload(own, player.user_id)
    # Тренер и свои бойцы — в «Тренировки», живые заявки — в «Одиночные
    # бои». Тренер стоит первым: в пустом клубе это единственный бой,
    # который новичку доступен, и искать его под своими бойцами незачем
    body["training"] = ([trainer] if trainer else []) + list(squad or [])
    body["challenges"] = [
        challenge_payload(challenge, player.user_id)
        for challenge in service.open_challenges()
        if service.challenge_for(player.user_id, challenge)
        and challenge.challenger.user_id != player.user_id
    ]
    return body


# ---------- история боёв ----------


def outcome_of(row: dict[str, Any], user_id: int) -> str:
    """Чем бой кончился для этого бойца: победа, поражение или ничья."""
    if row["winner_id"] is None:
        return "draw"
    return "win" if row["winner_id"] == user_id else "loss"


OUTCOME_MARKS = {"win": ("🏆", "Победа"), "loss": ("❌", "Поражение"),
                 "draw": ("🤝", "Ничья")}


def fight_row(row: dict[str, Any], user_id: int) -> dict[str, Any]:
    """Строка списка боёв: с кем, чем кончилось и когда."""
    rival_id = (
        row["opponent_id"] if row["challenger_id"] == user_id else row["challenger_id"]
    )
    rival_name = (
        row["opponent_name"] if row["challenger_id"] == user_id
        else row["challenger_name"]
    )
    result = outcome_of(row, user_id)
    emoji, title = OUTCOME_MARKS[result]
    mode = mode_of(row["mode"])
    rival = rival_name or "боец без имени"
    return {
        "kind": "duel",
        "id": row["id"],
        "rival_id": rival_id,
        "rival": rival,
        "result": result,
        "emoji": emoji,
        "result_title": title,
        # Строкой: «Победа — бой против Марлы». Без «боя против» одно имя
        # рядом с исходом читается так, будто это имя победителя.
        "caption": f"{title} — бой против {rival}",
        "rounds": row["rounds"],
        "mode": mode_payload(mode),
        "in_app": row["chat_id"] is None,
        "created_at": row["created_at"],
        # День московский: бой в час ночи — это уже новые сутки, а метка в
        # базе лежит в UTC и сама по себе указала бы на вчера
        "date": club_date(row["created_at"]),
    }


def build_history(
    rows: list[dict[str, Any]],
    user_id: int,
    name: str,
    raids: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Список боёв бойца, разложенный по дням — свежий день сверху.

    Рейды лежат в своей таблице, но для бойца это такие же бои, и в списке
    они идут вперемешку с дуэлями, по времени.
    """
    from bot.webapp.raid import raid_row

    fights = [fight_row(row, user_id) for row in rows]
    fights += [raid_row(row) for row in raids or []]
    fights.sort(key=lambda fight: (fight["created_at"] or "", fight["id"]), reverse=True)
    days: list[dict[str, Any]] = []
    for fight in fights:
        if not days or days[-1]["date"] != fight["date"]:
            days.append({"date": fight["date"], "fights": []})
        days[-1]["fights"].append(fight)
    # Считаем врозь: подвал — не бой с человеком, и в карточке он тоже
    # стоит своей строкой. В самом списке рейды идут вперемешку с
    # дуэлями, по времени: как журнал он честнее так
    counts = {"win": 0, "loss": 0, "draw": 0}
    raid_counts = {"win": 0, "loss": 0, "draw": 0}
    for fight in fights:
        where = raid_counts if fight["kind"] == "raid" else counts
        where[fight["result"]] += 1
    return {
        "user_id": user_id,
        "name": name,
        "days": days,
        "total": len(fights),
        "counts": counts,
        "raids": {
            "wins": raid_counts["win"],
            "total": sum(raid_counts.values()),
        },
        # Куда листать дальше: последний бой этой страницы
        "before": fights[-1]["id"] if fights else None,
    }


def build_fight_log(
    row: dict[str, Any], log: list[dict[str, Any]], viewer_id: int
) -> dict[str, Any]:
    """Один бой целиком: кто с кем, чем кончился и как шёл по ходам."""
    names = {
        row["challenger_id"]: row["challenger_name"] or "боец без имени",
        row["opponent_id"]: row["opponent_name"] or "боец без имени",
    }
    return {
        "fight": fight_row(row, viewer_id),
        "names": {str(user_id): name for user_id, name in names.items()},
        "sides": [
            {"user_id": user_id, "name": name, "you": user_id == viewer_id}
            for user_id, name in names.items()
        ],
        "turns": log,
        # Лог мог не сохраниться: бои до этой версии писались только итогом
        "has_log": bool(log),
    }


__all__ = [
    "ATTACK_BUTTONS",
    "BLOCK_BUTTONS",
    "build_fights",
    "challenge_payload",
    "build_fight_log",
    "build_history",
    "duel_payload",
]
