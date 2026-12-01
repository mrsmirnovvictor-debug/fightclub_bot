"""Оффлайн-прогон боёв: посмотреть бой глазами и проверить баланс.

    python scripts/simulate.py             # один показательный бой
    python scripts/simulate.py --balance   # винрейты всех пар классов
    python scripts/simulate.py --gear 8    # то же, но в полной экипировке
    python scripts/simulate.py --triangle  # ворота контента: круг классов
    python scripts/simulate.py --progress  # сколько боёв уходит до потолка
    python scripts/simulate.py --trainer   # винрейт ученика против Тренера

**Бой здесь идёт до победы, как и в игре.** Это важнее, чем кажется:
`resolve_round` без довода `gong` берёт старое поведение, где гонг равен
шкале усталости, и мерка считала, кто больше нанёс к восемнадцатому
ходу. Настоящая дуэль гонга не знает — `bot/duel_service.py` передаёт
`NO_GONG`, — и разница вышла не на проценты: танк против ассасина на
шестом уровне брал по сломанной мерке 57%, а до победы берёт 96%. По
таким числам правили бы не то, что болит, поэтому `gong=NO_GONG` стоит
во всех прогонах этого файла.
"""

from __future__ import annotations

import argparse
import itertools
import random
import re
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bot.game.classes import (  # noqa: E402
    ALL_STATS,
    FIGHTER_CLASSES,
    START_POINTS,
    FighterClass,
    Stat,
)
from bot.game.economy import MAX_LEVEL, MICRO_UPS_PER_LEVEL, win_exp  # noqa: E402
from bot.game.trainer import (  # noqa: E402
    LEARNER_LEVELS,
    LEVEL_GAP,
    TRAINER_NAME,
    trainer_level,
    trainer_stats,
)
from bot.game.reference import (  # noqa: E402
    developed_stats,
    equipment_of,
    fan_kit,
    jewel_kit,
    kit_price,
    reference_equipment,
)
from bot.models import Player  # noqa: E402
from bot.game.combat import (  # noqa: E402
    NO_GONG,
    Fighter,
    random_action,
    resolve_round,
)
from bot.game.equipment import Equipment  # noqa: E402
from bot.game.narrator import duel_intro, finish_report, round_report  # noqa: E402

TAGS = re.compile(r"</?[a-z][^>]*>")

# Уровни, которых Тренер берёт в ученики
LEARNER_LEVELS_RANGE = range(LEARNER_LEVELS[0], LEARNER_LEVELS[1] + 1)


def plain(text: str) -> str:
    return TAGS.sub("", text)


def show_fight(first: FighterClass, second: FighterClass, seed: int) -> None:
    rng = random.Random(seed)
    a = Fighter(1, f"{first.title}-1", first, first.base_stats)
    b = Fighter(2, f"{second.title}-2", second, second.base_stats)
    fighters = {1: a, 2: b}
    print(plain(duel_intro(a, b)), "\n")
    round_number = 1
    while True:
        result = resolve_round(
            a, random_action(a, rng), b, random_action(b, rng),
            round_number, rng, gong=NO_GONG,
        )
        print(plain(round_report(result, fighters, rng)), "\n")
        if result.finished:
            # Награда из подписи итога ушла: её считает уже не судья,
            # а `bot/game/economy.py`. Показательный бой падал здесь с
            # `TypeError` — давно и молча, потому что этот режим гоняют
            # глазами, а не прогоном
            print(plain(finish_report(result, fighters, rng)))
            return
        round_number += 1


def balance(runs: int, seed: int) -> None:
    rng = random.Random(seed)
    totals: dict[str, list[float]] = {code: [] for code in FIGHTER_CLASSES}
    lengths: list[float] = []
    for first, second in itertools.combinations(FIGHTER_CLASSES.values(), 2):
        wins = {1: 0, 2: 0, None: 0}
        rounds: list[int] = []
        for _ in range(runs):
            a = Fighter(1, "A", first, first.base_stats)
            b = Fighter(2, "B", second, second.base_stats)
            round_number = 1
            while True:
                result = resolve_round(
                    a, random_action(a, rng), b, random_action(b, rng),
                    round_number, rng, gong=NO_GONG,
                )
                if result.finished:
                    wins[result.winner_id] += 1
                    rounds.append(round_number)
                    break
                round_number += 1
        share_first = (wins[1] + wins[None] / 2) / runs
        totals[first.code].append(share_first)
        totals[second.code].append(1 - share_first)
        lengths.append(statistics.mean(rounds))
        print(
            f"{first.title:8} vs {second.title:8} "
            f"{share_first:5.0%} / {1 - share_first:.0%}   "
            f"~{statistics.mean(rounds):.1f} раундов"
        )
    print("\nсредний винрейт:")
    for code, shares in totals.items():
        print(f"  {FIGHTER_CLASSES[code].title:10} {statistics.mean(shares):.0%}")
    print(f"средняя длина боя: {statistics.mean(lengths):.1f} раундов")


def progress(runs: int, seed: int) -> None:
    """Сколько боёв уходит до потолка уровня при винрейте около 50%."""
    rng = random.Random(seed)

    fights_taken, wins_taken = [], []
    for _ in range(runs):
        code = rng.choice(list(FIGHTER_CLASSES))
        fclass = FIGHTER_CLASSES[code]
        hero = Player(
            user_id=1,
            nickname="Боец",
            class_code=code,
            **fclass.base_stats.as_dict(),
        )
        hero.free_points = 6
        fights = wins = 0
        while not hero.at_max_level and fights < 1000:
            _spend(hero, rng)
            rival = FIGHTER_CLASSES[rng.choice(list(FIGHTER_CLASSES))]
            # соперник того же уровня и с такой же прокачкой — иначе замер врёт
            rival_stats = _developed(rival, hero.level, rng)
            a = Fighter(1, "Боец", hero.fclass, hero.stats, hero.level)
            b = Fighter(2, "Соперник", rival, rival_stats, hero.level)
            round_number = 1
            while True:
                result = resolve_round(
                    a, random_action(a, rng), b, random_action(b, rng),
                    round_number, rng, gong=NO_GONG,
                )
                if result.finished:
                    break
                round_number += 1
            fights += 1
            if result.winner_id == 1:
                wins += 1
                hero.grant_exp(
                    win_exp(
                        a.damage_dealt,
                        hero.level,
                        hero.level,
                        a.max_hp + b.max_hp,
                        2,
                    )
                )
        fights_taken.append(fights)
        wins_taken.append(wins)

    print(f"до {MAX_LEVEL} уровня:")
    print(f"  боёв   — в среднем {statistics.mean(fights_taken):.0f} "
          f"(от {min(fights_taken)} до {max(fights_taken)})")
    print(f"  побед  — в среднем {statistics.mean(wins_taken):.0f}")
    print(f"  винрейт при случайной игре: "
          f"{statistics.mean(wins_taken) / statistics.mean(fights_taken):.0%}")


# ---------- экипировка ----------

# Эталонные сборки и комплекты живут в bot/game/reference.py: на них
# сходится баланс, их же проверяют тесты.


def geared(level: int, runs: int, seed: int) -> None:
    """Винрейты в полной экипировке и цена самой экипировки."""
    rng = random.Random(seed)
    totals: dict[str, list[float]] = {code: [] for code in FIGHTER_CLASSES}
    lengths: list[float] = []

    def make(code: str, user_id: int, dressed: bool) -> Fighter:
        fclass = FIGHTER_CLASSES[code]
        equipment = reference_equipment(fclass, level) if dressed else Equipment()
        stats = developed_stats(fclass, level)
        return Fighter(
            user_id,
            fclass.title,
            fclass,
            stats.merge(equipment.bonus),
            level,
            equipment=equipment,
        )

    def duel(a: Fighter, b: Fighter) -> tuple[int | None, int]:
        number = 1
        while True:
            result = resolve_round(
                a, random_action(a, rng), b, random_action(b, rng),
                number, rng, gong=NO_GONG,
            )
            if result.finished:
                return result.winner_id, number
            number += 1

    print(f"{level} уровень, полная экипировка:\n")
    for first, second in itertools.combinations(FIGHTER_CLASSES.values(), 2):
        wins = {1: 0, 2: 0, None: 0}
        rounds: list[int] = []
        for _ in range(runs):
            winner, number = duel(
                make(first.code, 1, True), make(second.code, 2, True)
            )
            wins[winner] += 1
            rounds.append(number)
        share = (wins[1] + wins[None] / 2) / runs
        totals[first.code].append(share)
        totals[second.code].append(1 - share)
        lengths.append(statistics.mean(rounds))
        print(
            f"{first.title:8} vs {second.title:8} "
            f"{share:5.0%} / {1 - share:.0%}   ~{statistics.mean(rounds):.1f} раундов"
        )

    print("\nсредний винрейт:")
    for code, shares in totals.items():
        print(f"  {FIGHTER_CLASSES[code].title:10} {statistics.mean(shares):.0%}")
    print(f"средняя длина боя: {statistics.mean(lengths):.1f} раундов")

    print("\nэкипированный против голого (тот же класс и уровень):")
    for code, fclass in FIGHTER_CLASSES.items():
        wins = {1: 0, 2: 0, None: 0}
        for _ in range(runs):
            winner, _ = duel(make(code, 1, True), make(code, 2, False))
            wins[winner] += 1
        share = (wins[1] + wins[None] / 2) / runs
        price = kit_price(fclass, level)
        print(f"  {fclass.title:10} {share:5.0%}   комплект стоит {price} 💰")


# Кто кого должен бить в круге камень-ножницы-бумага
CIRCLE = (
    ("rogue", "tank", "ловкость пробивает сопротивление"),
    ("tank", "assassin", "выносливость гасит крит антикритом"),
    ("assassin", "rogue", "интуиция ловит уворот точностью"),
)


# Зёрна круга. Их четыре и они постоянные: перевес в середине лестницы —
# полтора очка, и на одном случайном зерне он тонет в разбросе. Ворота,
# которые через раз показывают разный ответ, — не ворота.
CIRCLE_SEEDS = (2024, 4048, 6072, 8096)

# Ниже этой доли круг разорван, до этой — держится, но впритык: между
# третьим и пятым уровнями у танка против ассасина всего полтора очка.
CIRCLE_EDGE = 0.53

# Полоса, в которую круг должен попадать: перевес заметен, но не решает
# бой за игрока. Ниже низа выбор класса ничего не значит, выше верха
# встреча с «своим» соперником перестаёт быть боем — и тот, кому не
# повезло с классом, уходит из игры. Числа выбраны владельцем.
CIRCLE_BAND = (0.55, 0.70)

# Три гардероба, в которых круг обязан держаться одинаково. Эталонный
# клубный решает лестницу, но игрок доходит и до ювелира, и до
# фанатского прилавка — а доли там крупнее, и круг на них ломался уже
# дважды. Уровни у каждого свои: фанатские вещи есть только на десятом,
# украшения — с третьего
WARDROBES = (
    ("клубный эталон", reference_equipment, tuple(range(1, 11))),
    ("украшения", lambda fclass, level: equipment_of(jewel_kit(fclass, level)),
     (3, 6, 10)),
    ("фанатское", lambda fclass, level: equipment_of(fan_kit(fclass, level)),
     (10,)),
)

# Мерок две, и обе настоящие — круг обязан держаться в каждой.
#
# «До победы» — дуэль: `bot/duel_service.py` передаёт `NO_GONG`, судьи
# нет, дерутся насмерть. «До гонга» — групповой бой, рейд и станция:
# там бой кончается по ходам, и считает судья по нанесённому.
#
# Расходятся они не на проценты. Танк против ассасина в фанатском: до
# победы 68%, до гонга 13% — то есть танк соперника всё-таки ломает, но
# к гонгу стоит позади. Мерить одну мерку значит не знать половины игры:
# правка, выпрямившая дуэль, может перевернуть рейд.
MEASURES = (
    ("до победы", {"gong": NO_GONG}, True),
    ("до гонга", {}, False),
)

# Полосу держит только дуэль, и это не наша поблажка, а решение в коде.
# `judge_decision` считает судейский бой по нанесённому урону, а не по
# остатку здоровья, и сделано это намеренно: «победа должна достаться
# тому, кто дрался, а не тому, у кого запас больше». У танка здоровья
# вдвое против ассасина, и по остатку он выигрывал бы решения, ни разу
# толком не попав. Значит, в судейском бою танк проигрывает по
# построению — его дело терпеть, а терпение очков не приносит. Требовать
# от такой мерки круга значило бы требовать отмены этого решения.
#
# Поэтому вторая мерка в сводке остаётся, но вердикт по ней не выносится:
# её числа говорят, чего ждать в групповом бою и на станции, а не
# сломан ли круг.


def triangle(runs: int, seed: int | None) -> None:
    """Держится ли круг: трикстер → танк → ассасин → трикстер, в трёх гардеробах.

    Ворота контентного пака. Новая вещь попадает в эталонный комплект
    сразу, а комплект и решает круг, — поэтому после каждого пака матрицу
    гоняют целиком, и красная клетка означает, что править надо числа
    вещи, а не тест.

    **Гардеробов три, и мерить один — значит не мерить.** Клубный эталон
    решает лестницу, но игрок доходит и до ювелира, и до фанатского
    прилавка, а доли там крупнее клубных. Круг ломался на них дважды при
    целом клубном: в последний раз правками 30 ноября, когда у танка
    снялась точность и фанатская «Бита с гвоздями» осталась без ответа
    на уворот — 13% против ассасина при 91% в клубном.

    **Полоса, а не просто «больше половины».** `CIRCLE_BAND` — 55–70%:
    ниже низа выбор класса ничего не решает, выше верха встреча со
    «своим» соперником перестаёт быть боем. Поэтому в сводке клетки
    делятся на четыре: разорвано, впритык, в полосе и перебор.
    """
    seeds = (seed,) if seed is not None else CIRCLE_SEEDS
    low, high = CIRCLE_BAND

    def share(
        gear, how: dict, winner: str, loser: str, level: int, count: int
    ) -> float:
        def fighter(code: str, user_id: int) -> Fighter:
            fclass = FIGHTER_CLASSES[code]
            equipment = gear(fclass, level)
            stats = developed_stats(fclass, level).merge(equipment.bonus)
            return Fighter(
                user_id, fclass.title, fclass, stats, level, equipment=equipment
            )

        total = 0.0
        for one in seeds:
            rng = random.Random(one + level)
            wins = 0.0
            for _ in range(count):
                a, b = fighter(winner, 1), fighter(loser, 2)
                number = 1
                while True:
                    result = resolve_round(
                        a, random_action(a, rng), b, random_action(b, rng),
                        number, rng,
                        # Дуэль идёт до победы, и ворота обязаны мерить
                        # её, а не выдуманный бой. Без этого довода
                        # `resolve_round` берёт старое поведение, где
                        # гонг равен шкале усталости: круг считался по
                        # тому, кто больше нанёс к восемнадцатому ходу,
                        # а в игре дерутся насмерть. Разница не на
                        # проценты: танк против ассасина на шестом
                        # уровне брал по этой мерке 57%, а до победы
                        # берёт 96%
                        **how,
                    )
                    if result.finished:
                        break
                    number += 1
                wins += (
                    1 if result.winner_id == 1
                    else 0.5 if result.winner_id is None
                    else 0
                )
            total += wins / count
        return total / len(seeds)

    broken: list[str] = []
    tight: list[str] = []
    over: list[str] = []
    print(
        f"круг: кто кого бьёт, полоса {low:.0%}–{high:.0%} "
        f"({runs * len(seeds)} боёв на клетку, спорные — вчетверо больше)"
    )
    for name, gear, levels in WARDROBES:
        print(f"\n— {name} —")
        print(f"{'пара':26}{'мерка':11}"
              + "".join(f"{'ур.' + str(one):>7}" for one in levels))
        for winner, loser, why in CIRCLE:
            where_pair = (
                f"{FIGHTER_CLASSES[winner].title} → {FIGHTER_CLASSES[loser].title}"
            )
            for number, (measure, how, judged) in enumerate(MEASURES):
                shares = []
                for level in levels:
                    value = share(gear, how, winner, loser, level, runs)
                    where = f"{where_pair} ({name}, {measure}) на {level} уровне"
                    if judged and (value < CIRCLE_EDGE or value > high):
                        # Клетка на грани: на такой доле разброс решает
                        # больше правки, поэтому спорное место
                        # пересчитываем вчетверо длиннее — иначе ворота
                        # отвечают по-разному через раз
                        value = share(gear, how, winner, loser, level, runs * 4)
                    if not judged:
                        pass  # судейская мерка полосы не держит, см. MEASURES
                    elif value <= 0.5:
                        broken.append(f"{where}: {value:.1%}")
                    elif value < low:
                        tight.append(f"{where}: {value:.1%}")
                    elif value > high:
                        over.append(f"{where}: {value:.1%}")
                    shares.append(value)
                head = where_pair if not number else ""
                print(f"{head:26}{measure:11}"
                      + "".join(f"{one:>7.0%}" for one in shares)
                      + (f"   {why}" if not number else ""))
    for title, rows in (
        ("впритык (перевес на своей стороне, но ниже полосы)", tight),
        ("перебор (выше полосы: бой решён классом, а не игрой)", over),
        ("круг разорван", broken),
    ):
        if rows:
            print(f"\n{title}:")
            for line in rows:
                print(f"  {line}")
    if not broken and not over and not tight:
        print(f"\nкруг держится, и весь он в полосе {low:.0%}–{high:.0%}")
    elif not broken:
        print("\nкруг держится, но не весь в полосе")


def _developed(fclass: FighterClass, level: int, rng: random.Random):
    """Статы бойца этого уровня при случайной раскидке очков."""
    stats = fclass.base_stats.plus(Stat.ENDURANCE, level - 1)
    for _ in range(START_POINTS + MICRO_UPS_PER_LEVEL * (level - 1)):
        stats = stats.plus(rng.choice(ALL_STATS))
    return stats


def _spend(hero, rng: random.Random) -> None:
    """Раскидать свободные очки — как это делает игрок после апа."""
    stats = hero.stats
    while hero.free_points:
        stats = stats.plus(rng.choice(ALL_STATS))
        hero.free_points -= 1
    hero.apply_stats(stats)


def trainer(runs: int, seed: int) -> None:
    """Винрейт ученика против Тренера — по классам и уровням.

    Тренер выходит бойцом класса ученика, но на `LEVEL_GAP` уровня
    старше и с полной прокачкой. Класс он зеркалит затем, чтобы фора
    была одинаковой для всех четырёх: своя заточка оказывалась едой для
    танка и стеной для воина. Прогон и показывает, во что эта фора
    обходится ученику — и что она одна и та же, чей бы боец ни вышел.
    """
    rng = random.Random(seed)
    shares: list[float] = []
    print(f"(зерно {seed}, боёв на пару {runs}, фора {LEVEL_GAP} ур.)\n")
    print(f"{'класс':10} " + "  ".join(f"ур.{lvl}" for lvl in LEARNER_LEVELS_RANGE))
    for fclass in FIGHTER_CLASSES.values():
        row: list[float] = []
        for level in LEARNER_LEVELS_RANGE:
            stats = developed_stats(fclass, level)
            coach_level = trainer_level(level)
            coach_stats = trainer_stats(fclass.code, coach_level)
            wins = {1: 0, 2: 0, None: 0}
            for _ in range(runs):
                pupil = Fighter(1, "Ученик", fclass, stats, level)
                coach = Fighter(
                    2, TRAINER_NAME, fclass, coach_stats, coach_level
                )
                number = 1
                while True:
                    result = resolve_round(
                        pupil, random_action(pupil, rng),
                        coach, random_action(coach, rng),
                        number, rng, gong=NO_GONG,
                    )
                    if result.finished:
                        wins[result.winner_id] += 1
                        break
                    number += 1
            share = (wins[1] + wins[None] / 2) / runs
            row.append(share)
            shares.append(share)
        print(f"{fclass.title:10} " + "  ".join(f"{one:4.0%}" for one in row))
    print(
        f"\nсреднее {statistics.mean(shares):.0%}, "
        f"от {min(shares):.0%} до {max(shares):.0%}"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Симулятор боёв бойцовского клуба")
    parser.add_argument("--balance", action="store_true", help="прогнать все пары классов")
    parser.add_argument(
        "--progress", action="store_true", help="сколько боёв уходит до потолка уровня"
    )
    parser.add_argument(
        "--gear", type=int, metavar="УРОВЕНЬ", help="баланс в полной экипировке"
    )
    parser.add_argument(
        "--triangle", action="store_true", help="держится ли круг классов"
    )
    parser.add_argument(
        "--trainer", action="store_true", help="винрейт ученика против Тренера"
    )
    parser.add_argument("--runs", type=int, default=500, help="боёв на пару (для --balance)")
    parser.add_argument("--seed", type=int, default=None, help="зерно генератора")
    parser.add_argument("--first", default="warrior", choices=sorted(FIGHTER_CLASSES))
    parser.add_argument("--second", default="assassin", choices=sorted(FIGHTER_CLASSES))
    args = parser.parse_args()

    seed = args.seed if args.seed is not None else random.randrange(10**6)
    if args.trainer:
        trainer(args.runs, seed)
    elif args.triangle:
        # У круга свои зёрна: без --seed он считается по всем четырём
        triangle(max(50, args.runs // 2), args.seed)
    elif args.gear:
        geared(args.gear, args.runs, seed)
    elif args.progress:
        progress(max(1, args.runs // 25), seed)
    elif args.balance:
        balance(args.runs, seed)
    else:
        print(f"(зерно {seed})\n")
        show_fight(FIGHTER_CLASSES[args.first], FIGHTER_CLASSES[args.second], seed)


if __name__ == "__main__":
    main()
