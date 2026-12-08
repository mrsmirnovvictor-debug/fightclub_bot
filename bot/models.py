"""Модели данных, которые ходят между БД и игровой логикой."""

from __future__ import annotations

from dataclasses import dataclass, field

from bot.game.classes import ALL_STATS, FighterClass, Stat, Stats, get_class
from bot.game.modes import FightMode
from bot.game.abilities import Loadout
from bot.game.equipment import (
    Equipment,
    Item,
    OwnedItem,
    Slot,
    can_equip,
    missing_requirements,
)
from bot.game.economy import (
    LEVEL_CREDITS,
    MAX_LEVEL,
    MICRO_UPS_PER_LEVEL,
    POINTS_PER_UP,
    RATING_START,
    UP_CREDITS,
    exp_at_up,
    exp_to_next_level,
    ups_earned,
)
from bot.game.injuries import ActiveInjury, injury_loss
from bot.game.bank import (
    CARD,
    CASH,
    CARD_YEAR_PRICE,
    YEAR_SECONDS,
    price_for,
)
from bot.game.clans import Standing
from bot.game.driving import School
from bot.game.estate import Lease
from bot.game.insurance import Policy
from bot.game.health import (
    HealthState,
    health_state,
    hp_percent,
    now_ts,
    regenerated_hp,
    seconds_until_full,
    seconds_until_ready,
)
from bot.game.potions import (
    ActiveEffect,
    Potion,
    effects_bonus,
    effects_hp,
    get_potion,
)
from bot.game.locations import FIGHT_CLUB
from bot.game.looks import MALE
from bot.game.pro import (
    PREMIUM_TIER,
    PRO_TIER,
    cars_of,
    discount_of_tier,
    exp_share,
    holds_policy,
    tier_of,
)
from bot.game.stats import derive
from bot.game.world import DEFAULT_BIRTHPLACE, DEFAULT_CITY


@dataclass
class ProgressReport:
    """Что боец получил после боя: опыт, апы, уровни, кредиты."""

    exp: int = 0
    ups: int = 0
    levels: int = 0
    credits: int = 0
    points: int = 0
    endurance: int = 0  # выносливость, пришедшая с уровнями сама
    rating_delta: int = 0
    capped: bool = False  # опыт пришёл на потолке уровня

    @property
    def is_empty(self) -> bool:
        return not (self.exp or self.credits or self.rating_delta)


@dataclass(frozen=True)
class CardMove:
    """Строка выписки по карте: час, сумма со знаком и за что.

    Сумма со знаком нарочно: выписка читается столбиком, и минус в ней —
    не оформление, а смысл. `balance` — остаток на счету после операции:
    он лежит рядом с суммой, чтобы выписку можно было сверить глазами, а
    не пересчитывать с начала времён.
    """

    at: int
    amount: int
    kind: str
    note: str  # заголовок строки: где это было — «Ювелирный магазин»
    balance: int
    # Комментарий: что именно случилось — «Покупка Кольцо силы». Заголовок
    # отвечает «где», комментарий «за что»; без второго выписка через
    # неделю читается как список домов, в которые боец заходил
    about: str = ""


@dataclass
class Player:
    user_id: int
    nickname: str
    class_code: str
    avatar: str = "🥊"
    avatar_file_id: str | None = None
    # Выбранный образ: код из bot.game.looks. Пусто — образ ещё не выбирали
    look: str = ""
    # Пол бойца: по нему предлагают образы. Пусто — бойца заводили до выбора
    gender: str = ""
    strength: int = 0
    agility: int = 0
    intuition: int = 0
    endurance: int = 0
    free_points: int = 0
    level: int = 1
    exp: int = 0  # опыт внутри текущего уровня
    total_exp: int = 0  # накоплено за всё время, растёт и после потолка
    micro_ups: int = 0  # промежуточных апов взято на текущем уровне
    credits: int = 0
    rating: int = RATING_START
    hp: int | None = None  # здоровье на момент hp_at; None — полное
    hp_at: int = 0  # когда это здоровье зафиксировали (unix-время)
    # Счёт боёв с живыми людьми: ринг, вызов в карточке, отряд, турнир
    wins: int = 0
    losses: int = 0
    draws: int = 0
    # Подвал считается отдельно: там соперник не человек, а босс, и валят
    # его толпой. Смешивать это с личным счётом нечестно в обе стороны —
    # рейды раздували победы, а неудачный заход портил репутацию бойца
    raid_wins: int = 0
    raid_fights: int = 0
    # Когда мини-апп последний раз отзывался от его имени
    seen_at: int = 0
    city: str = DEFAULT_CITY
    # Где боец стоит и куда идёт. Прибытие не по таймеру, а по часам:
    # пришёл тот, у кого срок вышел, — так дорога переживает перезапуск
    # бота и не тратит по задаче на каждого путника.
    location: str = FIGHT_CLUB
    travel_to: str | None = None
    arrives_at: int = 0  # unix-время прибытия; 0 — никуда не идёт
    # До какого момента жива каждая подписка (unix-время); 0 — её нет.
    # Сроки раздельные намеренно: боец мог продлить PRO на месяц, а
    # потом взять PREMIUM, и оплаченный месяц PRO обязан дожить свой
    # срок, а не исчезнуть под старшей ступенью
    pro_until: int = 0
    premium_until: int = 0
    birthplace: str | None = None  # группа, где боец начал драться
    created_at: str | None = None  # когда персонаж появился на свет
    # Инвентарь: и надетое, и лежащее в рюкзаке. Подгружается из базы.
    gear: list[OwnedItem] = field(default_factory=list)
    # Эликсиры лежат стопками: код → сколько штук
    potions: dict[str, int] = field(default_factory=dict)
    # Что сейчас действует. Просроченное сюда не попадает — база чистит сама
    effects: list[ActiveEffect] = field(default_factory=list)
    # Травма. Одна или ни одной, и тоже по часам
    injury: ActiveInjury | None = None
    # Страховой полис. Просроченный остаётся здесь же: документ не
    # исчезает, у него кончается срок
    policy: Policy | None = None
    # Автошкола: курс, попытка экзамена и права. Пустая запись — в школу
    # боец не ходил. Пустая, а не `None`: у школы пять чисел и ни одного
    # обязательного, и «не записан» — это те же нули, что и «не сдавал»
    school: School = field(default_factory=School)
    # В каком клане боец и каким чином. None — он сам по себе. Читается
    # вместе с бойцом, потому что знак мафии стоит у ника везде, где ник
    # показывают, — а карточка собирается без второго похода в базу
    clan: Standing | None = None
    # Выписка, которую ещё не записали в базу. Платит боец здесь, а до
    # базы строка едет вместе с ним: `save_player` сливает их и чистит
    # список. Так всякое списание картой попадает в выписку одинаково —
    # из какой бы лавки за ним ни пришли
    card_moves: list[CardMove] = field(default_factory=list)
    # Снятая квартира. None — боец живёт где придётся. Читается вместе с
    # бойцом: срок у сейфа и кладовой должен быть известен в ту же
    # минуту, в какую боец входит в дом, — и без второго похода в базу
    flat: Lease | None = None
    # До какого часа абонемент в зал. 0 — его не было. Лежит на бойце, а
    # не в службе зала, потому что это второй документ: его показывают в
    # карточке, а она собирается без похода в базу
    gym_until: int = 0
    # Счёт в Vegas Банке. Номер пустой — счёта нет. Деньги на счету — это
    # второй кошелёк бойца, наравне с `credits`: там наличные, тут счёт
    account_number: str = ""
    account_balance: int = 0
    # Когда счёт открыт: кредит дают тому, кого банк знает хотя бы
    # неделю. Ноль — счёт открыт до этого правила, и такой банк знает
    # давно
    account_at: int = 0
    # Карта банка: когда выпущена и до какого часа оплачено обслуживание.
    # Срока окончания у карты нет — она бессрочна, — есть оплаченный год
    card_at: int = 0
    card_paid_until: int = 0
    # Чем боец предпочитает платить: `bank.CASH` или `bank.CARD`. Это
    # только предпочтение — карта не всюду ходит и не всегда обслужена,
    # а значит, спросить надо `purse_for`, а не это поле
    pay_from: str = CARD
    # Работа. Пусто — не работает. Часы копятся за неделю (`job_minutes`)
    # и за сутки (`shift_minutes`): недельные решают жалованье, суточные
    # — можно ли встать на смену ещё раз сегодня
    job_code: str = ""
    job_since: int = 0
    # Опыт работы: секунды, отложенные с прошлых мест. Текущее место сюда
    # ещё не вошло — его досчитывают от `job_since` на лету, иначе опыт
    # пришлось бы подкручивать каждую минуту
    job_experience: int = 0
    job_week: int = 0  # начало оплачиваемой недели: понедельник, 9:00 МСК
    job_minutes: int = 0
    # Жалованье, назначенное мэром. Ноль — оклад у места твёрдый и берут
    # его из справочника: вилка есть только у начальственных кресел
    job_salary: int = 0
    # Долг по судебному штрафу. Пока он есть, счёт заблокирован: картой
    # не платят, наличные со счёта не снимают, а всё, что на счёт
    # приходит, уходит в долг (`bot.court_service`)
    account_debt: int = 0
    shift_until: int = 0  # 0 — смена не идёт
    shift_day: str = ""  # какие это сутки по Москве, в виде «2026-09-30»
    shift_minutes: int = 0
    # Учёба. Курс один на бойца, как и работа: пусто — не учится.
    # `study_lessons` — сколько занятий отстоял, `study_day` — в какие
    # сутки было последнее (занятие одно в сутки), `study_exam_at` —
    # когда последний раз пробовал экзамен (отсюда и пересдача)
    study_code: str = ""
    study_since: int = 0
    study_lessons: int = 0
    study_day: str = ""
    study_exam_at: int = 0
    study_tries: int = 0
    lesson_until: int = 0  # 0 — занятие не идёт
    # Сданные курсы: коды дипломов. Диплом не отбирают и не продлевают,
    # поэтому ничего, кроме кода, у него нет — всё прочее знает курс
    diplomas: list[str] = field(default_factory=list)
    # Владение оружием: сколько очков вложено в каждый вид и в каждый
    # хват. Два пула, и переносить между ними нельзя. Сам запас не
    # хранится — он считается от уровня (`mastery.points_at`), и
    # свободный остаток выходит вычитанием: так его нельзя ни потерять
    # при перескоке уровней, ни начислить дважды
    mastery: dict[str, int] = field(default_factory=dict)
    holds: dict[str, int] = field(default_factory=dict)
    # За рулём. Пусто — боец идёт пешком; `car_until` — до какого часа
    # машина его, ноль у купленной. Сами машины лежат в таблице `cars`, а
    # здесь та, что под ним сейчас: о ней спрашивают дорога и карточка,
    # то есть все и всегда
    car: str = ""
    car_until: int = 0
    # Что слетело в последнем действии: вещь сняли, и с ней ушло то, что на
    # ней держалось. Живёт до конца запроса — рассказать об этом игроку.
    dropped_gear: list[OwnedItem] = field(default_factory=list)
    # Выученные приёмы: код → ступень. Подгружается из базы вместе с бойцом
    loadout: Loadout = field(default_factory=Loadout)

    @property
    def base_stats(self) -> Stats:
        """Собственные характеристики бойца, без экипировки."""
        return Stats(
            strength=self.strength,
            agility=self.agility,
            intuition=self.intuition,
            endurance=self.endurance,
        )

    @property
    def equipment(self) -> Equipment:
        return Equipment.from_owned(self.gear)

    @property
    def mastery_free(self) -> int:
        """Сколько очков вида оружия ещё не вложено."""
        from bot.game.mastery import free_points

        return free_points(self.level, self.mastery)

    @property
    def holds_free(self) -> int:
        """Сколько очков навыков боя ещё не вложено."""
        from bot.game.mastery import free_points

        return free_points(self.level, self.holds)

    def mastery_in(self, code: str) -> int:
        """Сколько вложено в этот вид оружия."""
        return max(0, self.mastery.get(code, 0))

    def hold_in(self, code: str) -> int:
        """Сколько вложено в этот навык боя."""
        return max(0, self.holds.get(code, 0))

    def mastery_gaps(self, item: Item, slot: Slot | None = None) -> list[str]:
        """Чего не хватает во владении, чтобы взять эту вещь в эту руку.

        Коды нехваток — `family`, `hold` и `closed`; словами их
        называет тот, кто показывает отказ. Городским не хватает
        нечего: очков владения у них нет, и оружие приходит вместе с
        ними, — а требовать с них то, чего им не выдают, значило бы
        раздеть весь город. Класс спрашивается здесь же: один навык боя
        классу закрыт наглухо, и вещь, которая его требует, бойцу не
        надеть ни на каком уровне.

        Надетое этим не трогают: спрашивают, когда вещь надевают.
        Поэтому проверка живёт здесь, а не в `can_equip`, по которому
        `settle_gear` снимает то, что бойцу больше не по плечу.
        """
        from bot.game.gear import missing_mastery

        if self.user_id <= 0:
            return []
        return missing_mastery(
            item, self.mastery, self.holds, slot, self.class_code
        )

    @property
    def backpack(self) -> list[OwnedItem]:
        """Вещи, которые лежат в инвентаре и ждут своего часа."""
        return [owned for owned in self.gear if not owned.is_equipped]

    @property
    def equipped(self) -> list[OwnedItem]:
        return [owned for owned in self.gear if owned.is_equipped]

    def find_gear(self, item_id: int) -> OwnedItem | None:
        return next((owned for owned in self.gear if owned.id == item_id), None)

    def gear_in_slot(self, slot: Slot) -> OwnedItem | None:
        return next((owned for owned in self.gear if owned.slot is slot), None)

    @property
    def worn_stats(self) -> Stats:
        """Характеристики, по которым меряются требования вещей.

        Своё плюс надетое: меч с прибавкой к интуиции позволяет взять во
        вторую руку нож, до которого без него боец не дотягивался.

        Выпитое сюда не входит намеренно. Эффект уходит сам, по часам, и
        вещь, надетая под эликсир, слетала бы посреди боя без единого
        нажатия — экипировка не должна зависеть от того, что тикает.

        А вот травма входит, и это не противоречие: эликсир даёт, травма
        отнимает. Вещь, надетая под эликсир, слетела бы ни за что; вещь,
        которую сломанная рука больше не держит, обязана слететь — иначе
        травма ничего не значит.
        """
        return self.base_stats.merge(self.equipment.bonus).merge(self.injury_loss)

    def stats_without(self, owned: OwnedItem | None) -> Stats:
        """Характеристики, как если бы этой вещи на бойце не было."""
        if owned is None or not owned.is_equipped:
            return self.worn_stats
        return Stats(
            **{
                stat.value: self.worn_stats.get(stat) - owned.bonus.get(stat)
                for stat in ALL_STATS
            }
        )

    def can_equip(self, item: Item, without: OwnedItem | None = None) -> bool:
        """Хватает ли бойцу характеристик на эту вещь.

        `without` — вещь, которая уйдёт из слота вместо неё: её прибавка в
        зачёт не идёт, иначе снимаемое поддерживало бы само себя.
        """
        return can_equip(item, self.level, self.stats_without(without))

    def missing_for(
        self, item: Item, without: OwnedItem | None = None
    ) -> list[str]:
        return missing_requirements(item, self.level, self.stats_without(without))

    def drop_gear(self, owned: OwnedItem) -> None:
        self.gear = [item for item in self.gear if item.id != owned.id]

    def settle_gear(self) -> list[OwnedItem]:
        """Снять всё, что больше не по плечу. Вернуть снятое.

        Вещи держатся друг за друга: меч даёт интуицию, под неё надет нож.
        Убрали меч — нож остался без опоры, а за ножом может посыпаться и
        третья вещь. Поэтому снимаем не по одному разу, а пока есть что
        снимать.
        """
        dropped: list[OwnedItem] = []
        while True:
            stats = self.worn_stats
            loose = next(
                (
                    owned
                    for owned in self.equipped
                    if not can_equip(owned.item, self.level, stats)
                ),
                None,
            )
            if loose is None:
                return dropped
            loose.slot = None
            dropped.append(loose)

    # ---------- подписка ----------

    def is_pro(self, now: int | None = None) -> bool:
        """Есть ли у бойца подписка — любая.

        Имя осталось прежним нарочно: по нему спрашивают услуги, которые
        держат обе ступени — аналитика, абонемент, значок. То, что
        ступени различает, спрашивает `tier`: полис, число машин, скидку
        и множитель опыта.
        """
        return self.tier_rank(now) > 0

    def is_premium(self, now: int | None = None) -> bool:
        moment = now_ts() if now is None else now
        return self.premium_until > moment

    def is_pro_exactly(self, now: int | None = None) -> bool:
        """Жива ли именно PRO — без оглядки на то, есть ли PREMIUM."""
        moment = now_ts() if now is None else now
        return self.pro_until > moment

    def tier_rank(self, now: int | None = None) -> int:
        """Номер старшей живой ступени. 0 — подписки нет вовсе.

        Держать обе разом можно, и тогда работает старшая: ступень — это
        уровень обслуживания, а не сумма услуг.
        """
        moment = now_ts() if now is None else now
        if self.premium_until > moment:
            return PREMIUM_TIER.rank
        if self.pro_until > moment:
            return PRO_TIER.rank
        return 0

    def tier(self, now: int | None = None):
        """Старшая живая ступень. None — подписки нет."""
        return tier_of(self.tier_rank(now))

    def subscription_until(self, now: int | None = None) -> int:
        """Докуда жива старшая ступень. 0 — подписки нет."""
        moment = now_ts() if now is None else now
        if self.premium_until > moment:
            return self.premium_until
        if self.pro_until > moment:
            return self.pro_until
        return 0

    def pro_left(self, now: int | None = None) -> int:
        """Сколько секунд подписке осталось. 0 — её нет."""
        moment = now_ts() if now is None else now
        return max(0, self.subscription_until(moment) - moment)

    def exp_share(self, now: int | None = None) -> float:
        """Во сколько раз подписка множит опыт за бой."""
        return exp_share(self.tier_rank(now))

    def cars_allowed(self, now: int | None = None) -> int:
        """Сколько машин боец держит на руках."""
        return cars_of(self.tier_rank(now))

    def tier_discount(self, now: int | None = None) -> int:
        """Скидка в городе, которую даёт подписка этого бойца."""
        return discount_of_tier(self.tier_rank(now))

    def tier_holds_policy(self, now: int | None = None) -> bool:
        """Держит ли подписка этого бойца страховой полис."""
        return holds_policy(self.tier_rank(now))

    def policy_cover_until(self, now: int | None = None) -> int:
        """Докуда подписка держит полис. 0 — не держит вовсе.

        Полис держит только PREMIUM. У бойца с PRO его нет, и это не
        забывчивость: полис — то, чем старшая ступень отличается от
        младшей, а не то, что идёт к любой подписке.
        """
        moment = now_ts() if now is None else now
        if not self.tier_holds_policy(moment):
            return 0
        return self.subscription_until(moment)

    def extend_pro(self, seconds: int, now: int | None = None) -> int:
        """Продлить PRO. Живая продлевается с конца, мёртвая — с сейчас."""
        moment = now_ts() if now is None else now
        self.pro_until = max(self.pro_until, moment) + max(0, seconds)
        return self.pro_until

    def extend_premium(self, seconds: int, now: int | None = None) -> int:
        """Продлить PREMIUM. Живая продлевается с конца, мёртвая — с сейчас."""
        moment = now_ts() if now is None else now
        self.premium_until = max(self.premium_until, moment) + max(0, seconds)
        return self.premium_until

    @property
    def badge(self) -> str:
        """Значок у имени: кристалл у PRO, корона у PREMIUM. Пусто — нет подписки."""
        one = self.tier()
        return one.badge if one else ""

    def titled(self) -> str:
        """Имя со значком: то, как бойца называют в текстах."""
        mark = self.badge
        return f"{self.nickname} {mark}" if mark else self.nickname

    # ---------- эликсиры ----------

    def active_effects(self, now: int | None = None) -> list[ActiveEffect]:
        """Эффекты, которые ещё держатся. Выдохшиеся не показываем и не считаем."""
        return [effect for effect in self.effects if effect.is_active(now)]

    def effect_of(self, code: str, now: int | None = None) -> ActiveEffect | None:
        return next(
            (effect for effect in self.active_effects(now) if effect.code == code),
            None,
        )

    def potions_in_bag(self) -> list[tuple[Potion, int]]:
        """Склянки в рюкзаке в порядке витрины — так их и рисуют."""
        return [
            (potion, count)
            for potion, count in (
                (get_potion(code), count) for code, count in self.potions.items()
            )
            if potion is not None and count > 0
        ]

    def potion_count(self, code: str) -> int:
        return max(0, self.potions.get(code, 0))

    @property
    def injury_loss(self) -> Stats:
        """Что отнимает травма. Пусто — травмы нет или она уже отлежала."""
        return injury_loss(self.injury)

    @property
    def stats(self) -> Stats:
        """Характеристики с учётом надетого, выпитого и сломанного.

        Их видит боевой движок. Травма может увести характеристику в
        минус — тогда боец не дерётся вовсе, это решает `can_fight`.
        """
        return (
            self.base_stats.merge(self.equipment.bonus)
            .merge(effects_bonus(self.effects))
            .merge(self.injury_loss)
        )

    @property
    def home(self) -> str:
        return self.birthplace or DEFAULT_BIRTHPLACE

    @property
    def fclass(self) -> FighterClass:
        return get_class(self.class_code)

    @property
    def fights(self) -> int:
        """Бои с людьми. Рейды сюда не входят: у подвала свой счёт."""
        return self.wins + self.losses + self.draws

    # ---------- где боец ----------

    def in_transit(self, now: int | None = None) -> bool:
        """Идёт по городу: ни там, ни там."""
        if not self.travel_to or not self.arrives_at:
            return False
        return (now_ts() if now is None else now) < self.arrives_at

    def where(self, now: int | None = None) -> str:
        """Локация бойца. Дошёл — значит, уже на новом месте."""
        if self.travel_to and not self.in_transit(now):
            return self.travel_to
        return self.location

    def road_left(self, now: int | None = None) -> int:
        """Сколько секунд ещё идти. Ноль — пришёл."""
        if not self.in_transit(now):
            return 0
        return max(0, self.arrives_at - (now_ts() if now is None else now))

    def arrive(self, now: int | None = None) -> bool:
        """Записать прибытие, если срок вышел. True — что-то поменялось."""
        if not self.travel_to or self.in_transit(now):
            return False
        self.location = self.travel_to
        self.travel_to = None
        self.arrives_at = 0
        return True

    def set_out(self, target: str, seconds: int, now: int | None = None) -> None:
        """Выйти в дорогу. Ноль секунд — шаг на месте, приходим сразу."""
        moment = now_ts() if now is None else now
        self.arrive(moment)
        if seconds <= 0 or target == self.location:
            self.location = target
            self.travel_to = None
            self.arrives_at = 0
            return
        self.travel_to = target
        self.arrives_at = moment + seconds

    @property
    def effect_stats(self) -> Stats:
        """Прибавка от выпитого. Она при бойце и в кулачном бою: эликсир не
        вещь, в раздевалке его не оставишь."""
        return effects_bonus(self.effects)

    @property
    def effect_hp(self) -> int:
        return effects_hp(self.effects)

    @property
    def extra_hp(self) -> int:
        """Запас здоровья сверх своего: от вещей и от выпитого."""
        return self.equipment.hp_bonus + self.effect_hp

    @property
    def max_hp(self) -> int:
        return derive(self.fclass, self.stats, self.extra_hp).max_hp

    def current_hp(self, now: int | None = None) -> int:
        """Здоровье с учётом восстановления, прошедшего с последнего боя."""
        if self.hp is None:
            return self.max_hp
        moment = now_ts() if now is None else now
        return regenerated_hp(self.hp, self.max_hp, moment - self.hp_at)

    def hp_percent(self, now: int | None = None) -> float:
        return hp_percent(self.current_hp(now), self.max_hp)

    def health_state(self, now: int | None = None) -> HealthState:
        return health_state(self.current_hp(now), self.max_hp)

    @property
    def limping(self) -> bool:
        """Есть ли травма. По городу такой боец идёт вдвое дольше."""
        return self.injury is not None and self.injury.is_active()

    def driving(self, now: int | None = None) -> str:
        """Код машины под бойцом. Пусто — идёт пешком.

        Срок аренды кончился — значит, боец уже пешком, и сметать для
        этого ничего не надо: час возврата написан в самой строке.
        Купленная машина срока не имеет вовсе.
        """
        if not self.car:
            return ""
        if self.car_until and self.car_until <= (now_ts() if now is None else now):
            return ""
        return self.car

    def car_times(self, now: int | None = None) -> int:
        """Во сколько раз короче дорога за рулём. Пешком — в один."""
        from bot.game.cars import times_of

        return times_of(self.driving(now))

    @property
    def crippled(self) -> bool:
        """Травма увела характеристику в минус — драться нечем.

        Не всякая травма выводит из строя: у крепкого бойца минус десять
        к силе оставляют её положительной, и он дерётся дальше, просто
        хуже. А вот когда характеристика ушла ниже нуля, драться уже
        нечем — тут и ждёт больница.
        """
        stats = self.stats
        return any(stats.get(stat) < 0 for stat in ALL_STATS)

    def can_fight(self, now: int | None = None) -> bool:
        return self.health_state(now).can_fight and not self.crippled

    @property
    def sex(self) -> str:
        """Пол бойца. Пусто в базе — мужской, как у всех, кого завели до вопроса.

        Запасной ответ нужен не ради старых записей — их правит миграция, —
        а ради самой карточки: гардероб решает по этому полю, какие образы
        показывать, и пустая строка оставила бы его без единого.
        """
        return self.gender or MALE

    def insured(self, now: int | None = None) -> bool:
        """Действует ли полис прямо сейчас."""
        moment = now_ts() if now is None else now
        return self.policy is not None and self.policy.is_active(moment)

    def in_gym_club(self, now: int | None = None) -> bool:
        """Действует ли абонемент в зал прямо сейчас."""
        return self.gym_until > (now_ts() if now is None else now)

    def seconds_until_ready(self, now: int | None = None) -> int:
        return seconds_until_ready(self.current_hp(now), self.max_hp)

    def seconds_until_full(self, now: int | None = None) -> int:
        return seconds_until_full(self.current_hp(now), self.max_hp)

    def set_hp(self, value: int, now: int | None = None) -> None:
        """Зафиксировать здоровье после боя — дальше оно начнёт затягиваться."""
        self.hp = max(0, min(self.max_hp, value))
        self.hp_at = now_ts() if now is None else now

    def heal_full(self, now: int | None = None) -> None:
        self.hp = self.max_hp
        self.hp_at = now_ts() if now is None else now

    @property
    def exp_needed(self) -> int:
        return exp_to_next_level(self.level)

    @property
    def at_max_level(self) -> bool:
        return self.level >= MAX_LEVEL

    @property
    def exp_to_next_up(self) -> int:
        """Сколько опыта осталось до ближайшего апа (0 на потолке уровня).

        Порог четвёртого апа — цена всего уровня, а не четыре шага по
        четверти: шаги внутри уровня разной длины, и у последнего своя
        цена. Считать его шагами значило бы показывать «до апа: 0», пока
        до уровня ещё остаётся опыт.
        """
        if self.at_max_level:
            return 0
        target = exp_at_up(self.level, self.micro_ups + 1)
        return max(0, target - self.exp)

    @property
    def level_endurance(self) -> int:
        """Выносливость, которую уровни выдали сами: по очку за каждый.

        Вещи выносливость не дают вовсе, а эта прибавка не считается
        вложенной — респек и смена класса её не забирают.
        """
        return max(0, self.level - 1)

    @property
    def spent_points(self) -> int:
        """Сколько очков боец вложил сверх базы своего класса (без экипировки)."""
        return (
            self.base_stats.total()
            - self.fclass.base_stats.total()
            - self.level_endurance
        )

    def apply_stats(self, stats: Stats) -> None:
        self.strength = stats.strength
        self.agility = stats.agility
        self.intuition = stats.intuition
        self.endurance = stats.endurance

    def base_with_levels(self, fclass: FighterClass | None = None) -> Stats:
        """База класса плюс выносливость, накопленная уровнями."""
        base = (fclass or self.fclass).base_stats
        return base.plus(Stat.ENDURANCE, self.level_endurance)

    def reset_stats(self) -> int:
        """Снести распределённые очки обратно в свободные. Вернуть их число."""
        returned = max(0, self.spent_points)
        self.apply_stats(self.base_with_levels())
        self.free_points += returned
        return returned

    def switch_class(self, class_code: str) -> int:
        """Сменить класс: база нового класса, все вложенные очки возвращаются.

        Вместе с характеристиками освобождается и навык боя, закрытый
        новому классу: вложенное в него убираем, и те же очки
        становятся свободными сами — запас пула считается от уровня, а
        не хранится. Оставить их там значило бы отнять: у нового класса
        это направление не открывает ни вещи, ни прибавки. Возвращаемое
        число — про характеристики, как и раньше; очки владения
        считаются своим пулом и в нём же остаются.
        """
        from bot.game.mastery import closed_hold

        returned = max(0, self.spent_points)
        new_class = get_class(class_code)
        self.apply_stats(self.base_with_levels(new_class))
        self.class_code = class_code
        shut = closed_hold(class_code)
        if shut is not None:
            self.holds.pop(shut.value, None)
        self.free_points += returned
        return returned

    def grant_exp(self, amount: int) -> ProgressReport:
        """Начислить опыт и выдать всё, что за ним следует.

        Апы приходят на каждой четверти уровня; четвёртый совпадает с самим
        уровнем. На потолке уровня опыт продолжает копиться в total_exp —
        под уровни, которые появятся позже.
        """
        report = ProgressReport(exp=max(0, amount))
        if report.exp == 0:
            return report
        self.total_exp += report.exp

        if self.at_max_level:
            report.capped = True
            return report

        self.exp += report.exp
        while not self.at_max_level and self.exp >= self.exp_needed:
            # Крупная победа может перескочить сразу и четверть, и уровень —
            # добираем апы, недополученные на уходящем уровне.
            while self.micro_ups < MICRO_UPS_PER_LEVEL - 1:
                self.micro_ups += 1
                self._take_up(report)
            self.exp -= self.exp_needed
            self.level += 1
            self.micro_ups = 0
            report.levels += 1
            # Уровень сам добавляет очко выносливости: её нельзя ни надеть,
            # ни выбить из вещей — только вырастить.
            self.endurance += 1
            report.endurance += 1
            self.credits += LEVEL_CREDITS
            report.credits += LEVEL_CREDITS
            self._take_up(report)  # четвёртый ап — сам уровень

        if self.at_max_level:
            self.exp = 0
            report.capped = True
            return report

        while self.micro_ups < ups_earned(self.exp, self.level):
            self.micro_ups += 1
            self._take_up(report)
        return report

    def _take_up(self, report: ProgressReport) -> None:
        self.free_points += POINTS_PER_UP
        self.credits += UP_CREDITS
        report.ups += 1
        report.points += POINTS_PER_UP
        report.credits += UP_CREDITS

    def grant_credits(self, amount: int) -> int:
        self.credits = max(0, self.credits + amount)
        return self.credits

    # ---------- работа ----------

    @property
    def works(self) -> bool:
        return bool(self.job_code)

    def on_shift(self, now: int) -> bool:
        """Идёт ли смена прямо сейчас.

        Пока идёт, боец заперт в своём доме: он на работе. Часов, которые
        сняли бы замок по будильнику, у клуба нет — замок спадает сам,
        как только час прошёл.
        """
        return self.shift_until > now

    def shift_left(self, now: int) -> int:
        return max(0, self.shift_until - now)

    # ---------- опыт работы ----------

    def experience(self, now: int) -> int:
        """Сколько всего боец проработал, в секундах.

        Отложенное с прошлых мест плюс то, что идёт на нынешнем. Опыт
        копится по всем местам разом: город смотрит, сколько боец вообще
        работал, а не кем именно он работал.
        """
        here = max(0, now - self.job_since) if self.works and self.job_since else 0
        return self.job_experience + here

    def experience_months(self, now: int) -> int:
        from bot.game.work import months_of

        return months_of(self.experience(now))

    # ---------- учёба ----------

    def on_lesson(self, now: int) -> bool:
        """Идёт ли занятие прямо сейчас.

        Пока идёт, боец заперт в учебном доме — ровно как на смене:
        учёба это про отсидеть два часа, а не про отметиться.
        """
        return self.lesson_until > now

    def lesson_left(self, now: int) -> int:
        return max(0, self.lesson_until - now)

    @property
    def studies(self) -> bool:
        return bool(self.study_code)

    def has_diploma(self, code: str) -> bool:
        return code in self.diplomas

    # ---------- два кошелька ----------

    @property
    def has_account(self) -> bool:
        return bool(self.account_number)

    @property
    def has_card(self) -> bool:
        return bool(self.card_at) and self.has_account

    def card_works(self, now: int) -> bool:
        """Обслужена ли карта. Просроченный год её запирает, но не закрывает.

        Без часа ответа нет: обслужена карта или нет — вопрос о моменте.
        Поэтому `now` в ноль означает «нет», а не «да». Вопрос этот
        задают перед списанием, и ошибка в пользу карты сняла бы деньги
        не с того кошелька.

        Судебный долг запирает её так же, как неоплаченный год: счёт
        заблокирован до погашения, и платить им нельзя (`account_debt`).
        """
        if self.account_debt > 0:
            return False
        return self.has_card and 0 < now < self.card_paid_until

    @property
    def account_blocked(self) -> bool:
        """Заблокирован ли счёт судебным долгом."""
        return self.account_debt > 0

    def repay_debt(self, amount: int) -> int:
        """Погасить долг этими деньгами. Отдаёт, сколько ушло в долг."""
        paid = min(max(0, amount), self.account_debt)
        self.account_debt -= paid
        return paid

    def settle_card(self, now: int) -> int:
        """Списать со счёта год обслуживания, если он подошёл.

        Один год за подход, а не все пропущенные: клуб берёт деньги за
        услугу, а не за время, в которое к услуге не приходили. То же
        правило и у страхового полиса.

        Не хватило на счету — карта не закрывается, а перестаёт
        обслуживаться: ею не заплатишь, пока долг не погашен. Закрывать
        её за сто кредитов было бы наказанием не по вине.
        """
        if not self.has_card or now < self.card_paid_until:
            return 0
        if self.account_balance < CARD_YEAR_PRICE:
            return 0
        from bot.game.bank import FEE

        self.account_balance -= CARD_YEAR_PRICE
        self.card_paid_until = now + YEAR_SECONDS
        self.note_card(-CARD_YEAR_PRICE, FEE, "Обслуживание карты за год", now)
        return CARD_YEAR_PRICE

    def purse_for(self, now: int, service=None) -> str:
        """Чем боец заплатит здесь на самом деле.

        Предпочтение — половина ответа. Вторая половина в том, ходит ли
        карта в этом месте и обслужена ли она: на рынке не ходит, с
        неоплаченным годом не работает нигде. Всё, что не карта, —
        наличные, и спрашивать больше нечего.
        """
        from bot.game.bank import card_works as place_takes_card

        if self.pay_from != CARD:
            return CASH
        if not self.card_works(now) or not place_takes_card(service):
            return CASH
        return CARD

    def purse_money(self, purse: str) -> int:
        return self.account_balance if purse == CARD else self.credits

    def purse_note(self, now: int = 0, service=None) -> str:
        """«наличными 50 💰» или «на счету 50 💰» — для отказа по деньгам.

        Кошелька теперь два, и отказ обязан называть тот, из которого
        здесь платят: иначе боец с пятью тысячами на счету читает «не
        хватает кредитов» и не понимает, где его деньги.

        Строка всегда встаёт на одно и то же место — после «а», — и обе
        половины писаны так, чтобы там читаться: «стоит 120 💰, а
        наличными 50 💰».
        """
        purse = self.purse_for(now, service)
        where = "на счету" if purse == CARD else "наличными"
        return f"{where} {self.purse_money(purse)} 💰"

    def price_here(self, price: int, now: int, service=None) -> int:
        """Цена для этого бойца: со скидкой карты, если платит картой.

        Размер скидки решает ступень подписки, а право на неё — карта:
        наличными боец платит полную цену, какая бы подписка у него ни
        была.
        """
        return price_for(
            price, self.purse_for(now, service), service, self.tier_rank(now)
        )

    def can_afford(self, price: int, now: int = 0, service=None) -> bool:
        return self.purse_money(self.purse_for(now, service)) >= price

    def note_card(
        self, amount: int, kind: str, note: str, now: int = 0, about: str = ""
    ) -> CardMove:
        """Записать движение по счёту — в выписку, а не в базу.

        Базы у бойца нет, и ходить за ней из каждой лавки незачем:
        строка едет с ним и ложится на полку в `save_player`.
        """
        move = CardMove(
            at=now or now_ts(),
            amount=amount,
            kind=kind,
            note=note,
            balance=self.account_balance,
            about=about,
        )
        self.card_moves.append(move)
        return move

    def pay(self, price: int, now: int = 0, service=None, about: str = "") -> str:
        """Снять цену с того кошелька, которым боец здесь платит.

        Цену сюда передают уже посчитанную: скидку считают там, где её
        показывают, — иначе на витрине стояло бы одно число, а с кошелька
        уходило другое.

        Заплатили картой — операция попадает в выписку. Заголовком в ней
        встаёт сам дом, а `about` — то, за что платили: «Покупка Кольцо
        силы», «Создание клана», «Лечение травмы». Дом боец вспомнит и
        так, а вот за что он там оставил полторы сотни — нет.
        """
        from bot.game.bank import PAY, place_note

        purse = self.purse_for(now, service)
        if self.purse_money(purse) < price:
            raise ValueError("Недостаточно кредитов")
        if purse == CARD:
            self.account_balance -= price
            self.note_card(-price, PAY, place_note(service), now, about)
        else:
            self.credits -= price
        return purse

    def apply_rating(self, delta: int) -> int:
        self.rating = max(0, self.rating + delta)
        return self.rating


@dataclass
class Ring:
    """Ветка группы, отведённая под бои.

    Рингов в группе несколько: в каждом идёт свой бой, и режим у каждого
    свой — кулачный или с оружием.
    """

    chat_id: int
    thread_id: int | None
    number: int = 1
    mode: FightMode = FightMode.FIST
    title: str = ""

    @property
    def label(self) -> str:
        name = self.title or f"{self.mode.title}, ринг {self.number}"
        return f"{self.mode.emoji} {name}"

    @property
    def command(self) -> str:
        """Команда, которой этот ринг отмечают в ветке."""
        if self.mode.armed:
            return "/arena_gear"
        return f"/arena{self.number}"
