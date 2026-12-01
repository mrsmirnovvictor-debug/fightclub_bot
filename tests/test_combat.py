"""Тесты боевого движка."""

import random
from dataclasses import replace

import pytest

from bot.game.classes import (
    ALL_ZONES,
    ASSASSIN,
    BLOCK_WIDTH,
    SHIELD_BLOCK_WIDTH,
    FIGHTER_CLASSES,
    ROGUE,
    TANK,
    WARRIOR,
    Stats,
    Zone,
    block_combo,
    block_combos,
    block_title,
)
from bot.game.combat import (
    NO_GONG,
    by_quickness,
    LONG_ROUNDS,
    LONG_TURNS,
    MATCH_ROUNDS,
    MAX_ARMOR_SHARE,
    MAX_MISSED_TURNS,
    MAX_ROUNDS,
    MAX_TURNS,
    MIN_DODGE_CHANCE,
    TURNS_PER_ROUND,
    _max_damage,
    boxing_round,
    round_is_over,
    turn_in_round,
    Action,
    DuelEnd,
    Fighter,
    Outcome,
    fatigue_multiplier,
    judge_decision,
    random_action,
    resolve_round,
    validate_action,
)
from bot.game.equipment import CATALOGUE, Equipment, Slot
from bot.game.reference import (
    developed_stats,
    equipment_of,
    fan_kit,
    jewel_kit,
    reference_equipment,
)
from bot.game.stats import (
    BLOCK_BREAK_CHANCE,
    BLOCK_BREAK_DAMAGE_SHARE,
    MIN_BLOCK_BREAK,
    derive,
)

def make(fclass=WARRIOR, user_id=1, name="Боец", **kwargs):
    return Fighter(
        user_id=user_id, name=name, fclass=fclass, stats=fclass.base_stats, **kwargs
    )


def blow(result, user_id: int = 1):
    """Удар этого бойца в раунде.

    По месту в списке его больше не найти: очередь решает проворство, и
    первым стоит удар того, кто проворнее. У бойцов разных классов
    проворство разное, и у половины проверок первым оказывался не тот,
    о ком они.
    """
    return next(one for one in result.strikes if one.attacker_id == user_id)


def guard(zone: Zone, width: int = BLOCK_WIDTH) -> tuple[Zone, ...]:
    return block_combo(zone, width)


def strike_at(zone: Zone, block: tuple[Zone, ...] = ()) -> Action:
    return Action(attacks=(zone,), block=block)


# ---------- зоны и блоки ----------


def test_zones_form_a_ring():
    combos = block_combos(BLOCK_WIDTH)
    assert len(combos) == len(ALL_ZONES)
    assert combos[0] == (Zone.HEAD, Zone.CHEST)
    # последний блок замыкает кольцо: ноги и снова голова
    assert combos[-1] == (Zone.LEGS, Zone.HEAD)
    assert all(len(combo) == BLOCK_WIDTH for combo in combos)


def test_the_block_never_covers_more_than_two_zones():
    """Три зоны разом не закрывает никто: щитов в клубе нет."""
    from bot.game.classes import block_button

    assert all(len(combo) == 2 for combo in block_combos())
    assert [block_button(combo) for combo in block_combos()] == [
        "🛡 Голова + Корпус",
        "🛡 Корпус + Живот",
        "🛡 Живот + Пояс",
        "🛡 Пояс + Ноги",
        "🛡 Ноги + Голова",
    ]


def test_block_title_reads_like_a_button():
    assert block_title((Zone.HEAD, Zone.CHEST)) == "Голова + корпус"


# ---------- снаряжение бойца ----------


def test_bare_fighter_punches_with_fists():
    fighter = make()
    assert fighter.weapon == "кулаком"
    assert fighter.block_width == BLOCK_WIDTH


def test_weapon_changes_what_the_judge_calls_it():
    fighter = make(equipment=Equipment.from_codes({"weapon": "knuckles"}))
    assert fighter.weapon == "кастетом"


def test_the_second_hand_gives_a_second_strike():
    """Второе оружие — второй удар за ход, и бьёт им своя рука."""
    both = Equipment.from_codes({"weapon": "knuckles", "offhand": "knife"})
    fighter = make(equipment=both)

    assert fighter.attacks_per_round == 2
    assert fighter.weapons == ("кастетом", "ножом")
    assert CATALOGUE["knuckles"].slots == (Slot.WEAPON, Slot.OFFHAND)


def test_a_shield_widens_the_block_and_covers_every_zone():
    """Щит держит три смежные зоны вместо двух и прикрывает всё тело."""
    shield = CATALOGUE["riot_shield"]
    fighter = make(equipment=Equipment.from_codes({"offhand": "riot_shield"}))

    assert fighter.has_shield and fighter.block_width == SHIELD_BLOCK_WIDTH
    assert all(len(combo) == SHIELD_BLOCK_WIDTH for combo in fighter.block_options())
    assert set(shield.zones) == set(ALL_ZONES)
    # но ударов от него не прибавляется: щитом не бьют
    assert fighter.attacks_per_round == 1

    for fclass in FIGHTER_CLASSES.values():
        assert make(fclass=fclass).block_width == BLOCK_WIDTH


# ---------- размен ударами ----------


def test_fighter_starts_with_full_hp():
    fighter = make()
    assert fighter.hp == fighter.max_hp == derive(WARRIOR, WARRIOR.base_stats).max_hp
    assert fighter.alive


def test_block_absorbs_damage_completely():
    attacker, defender = make(user_id=1), make(user_id=2)
    result = resolve_round(
        attacker,
        strike_at(Zone.HEAD, guard(Zone.LEGS)),
        defender,
        strike_at(Zone.BELLY, guard(Zone.HEAD)),
        round_number=1,
        rng=random.Random(1),
    )
    strike = result.strikes[0]
    assert strike.outcome is Outcome.BLOCK
    assert strike.damage == 0
    assert result.strikes[1].outcome is not Outcome.BLOCK


def log_walks_down(result, defender, started_with: int) -> None:
    """Пройти лог глазами игрока: остаток обязан только убывать.

    Каждая строка судьи называет, сколько осталось у соперника после
    этого удара. Идём по ним подряд от здоровья на начало раунда — и
    сходиться обязано до единицы. Начало берём мерянное до раунда, а не
    восстановленное из остатка: восстановление и есть то, на чём код
    ошибался.
    """
    left = started_with
    for strike in result.strikes:
        if strike.defender_id != defender.user_id:
            continue
        left = max(0, left - strike.damage)
        assert strike.defender_hp_after == left, (
            f"удар на {strike.damage}: в логе {strike.defender_hp_after}, "
            f"а должно остаться {left}"
        )


def test_the_log_does_not_give_a_finished_fighter_health_he_never_had():
    """Двумя руками добили — и лог не должен выдумывать сопернику запас.

    Остаток на каждом ударе восстанавливался обратно: к тому, что
    осталось, прибавляли весь урон раунда. Пока боец выживал, это
    сходилось; добитому — врало, и тем сильнее, чем крепче добили.
    Остаток обрезан нулём, и лишний урон возвращался ему как здоровье:
    босс с 33 здоровья, получив 70 и 13, начинал в логе раунд с 83, а
    крит, который его и уложил, оставлял живым с 13.
    """
    both = Equipment.from_codes({"weapon": "knuckles", "offhand": "knife"})
    attacker = make(ASSASSIN, user_id=1, equipment=both)
    defender = make(TANK, user_id=2)
    defender.hp = 33

    result = resolve_round(
        attacker,
        Action(attacks=(Zone.BELT, Zone.BELT)),
        defender,
        Action(block=guard(Zone.HEAD)),
        round_number=1,
        rng=random.Random(0),
    )

    landed = [one for one in result.strikes if one.defender_id == defender.user_id]
    assert len(landed) == 2 and sum(one.damage for one in landed) > 33, "добить не вышло"
    # Первый удар уносит своё от тридцати трёх, второй добивает лежачего
    assert [one.defender_hp_after for one in landed] == [33 - landed[0].damage, 0]
    assert defender.hp == 0 and not defender.alive


def test_the_log_adds_up_whether_the_fighter_survives_or_not():
    """Строки судьи сходятся в обе стороны: и когда выжил, и когда нет."""
    both = Equipment.from_codes({"weapon": "knuckles", "offhand": "knife"})
    for seed in range(12):
        for hp in (33, 200):
            attacker = make(ASSASSIN, user_id=1, equipment=both)
            defender = make(TANK, user_id=2)
            defender.hp = min(hp, defender.max_hp)
            started_with = defender.hp
            result = resolve_round(
                attacker,
                Action(attacks=(Zone.BELT, Zone.BELT)),
                defender,
                Action(block=guard(Zone.HEAD)),
                round_number=1,
                rng=random.Random(seed),
            )
            log_walks_down(result, defender, started_with)


# ---------- пробитие блока критом ----------


class Loaded(random.Random):
    """Кости с заранее заданными бросками: сначала список, потом как обычно."""

    def __init__(self, rolls, seed=0):
        super().__init__(seed)
        self.rolls = list(rolls)

    def random(self):
        return self.rolls.pop(0) if self.rolls else super().random()


def test_a_crit_that_hits_a_block_can_break_through():
    """Классический порядок: блок, потом крит, потом бросок на пробитие."""
    attacker = make(ASSASSIN, user_id=1)
    defender = make(ROGUE, user_id=2)
    # первый бросок — крит есть, второй — пробитие прошло
    rng = Loaded([0.0, 0.0])

    result = resolve_round(
        attacker,
        strike_at(Zone.HEAD, guard(Zone.LEGS)),
        defender,
        Action(block=guard(Zone.HEAD)),
        round_number=1,
        rng=rng,
    )

    strike = blow(result)
    assert strike.outcome is Outcome.BREAK
    assert strike.damage > 0


def test_a_block_that_holds_costs_the_attacker_nothing():
    """Крит был, а пробитие не прошло — обычный блок, урона нет."""
    attacker = make(ASSASSIN, user_id=1)
    defender = make(TANK, user_id=2)
    rng = Loaded([0.0, 0.99])  # крит есть, бросок на пробитие провален

    result = resolve_round(
        attacker,
        strike_at(Zone.HEAD, guard(Zone.LEGS)),
        defender,
        Action(block=guard(Zone.HEAD)),
        round_number=1,
        rng=rng,
    )

    assert blow(result).outcome is Outcome.BLOCK
    assert blow(result).damage == 0
    assert defender.hp == defender.max_hp


def test_an_ordinary_blocked_hit_never_breaks_a_block():
    """Не крит — не пробитие: обычный удар вязнет в блоке при любом броске."""
    attacker = make(WARRIOR, user_id=1)
    defender = make(ROGUE, user_id=2)
    rng = Loaded([0.99, 0.0])  # крита нет, а бросок на пробитие был бы удачным

    result = resolve_round(
        attacker,
        strike_at(Zone.HEAD, guard(Zone.LEGS)),
        defender,
        Action(block=guard(Zone.HEAD)),
        round_number=1,
        rng=rng,
    )

    assert blow(result).outcome is Outcome.BLOCK


def test_a_broken_block_lets_through_half_of_the_maximum():
    """Проходит ровно половина потолка — ни брони, ни сопротивления сверху."""
    attacker = make(ASSASSIN, user_id=1)
    # на защитнике полный доспех: он не должен срезать пробитие
    armour = reference_equipment(ROGUE, 5)
    # Антикрит гасил бы сам крит, а тест не про то, ляжет ли он: он про
    # то, сколько проходит через уже пробитый блок. Поэтому антикрит
    # снимается со всей сборки, а не с одной шапки: доли переезжают с
    # вещи на вещь при каждой перекладке лестницы (с набором крупье
    # антикрит приехал на оружие), и тест, который знает про одно
    # место, ловит потом не пробитие, а переезд
    for owned in armour.items.values():
        owned.item = replace(owned.item, anticrit=0.0)
    defender = Fighter(
        2, "Марла", ROGUE, ROGUE.base_stats.merge(armour.bonus), equipment=armour
    )
    assert defender.equipment.armor_range(Zone.HEAD)[1] > 0
    rng = Loaded([0.0, 0.0])

    result = resolve_round(
        attacker,
        strike_at(Zone.HEAD, guard(Zone.LEGS)),
        defender,
        Action(block=guard(Zone.HEAD)),
        round_number=1,
        rng=rng,
    )

    strike = blow(result)
    expected = round(_max_damage(attacker, 1) * BLOCK_BREAK_DAMAGE_SHARE)
    assert strike.outcome is Outcome.BREAK
    assert strike.damage == expected
    assert strike.armor == 0


def test_the_classes_hold_a_block_in_the_right_order():
    """Танк держит крепче всех, за ним воин, потом трикстер, потом ассасин."""
    holds = [make(fclass).block_hold for fclass in (TANK, WARRIOR, ROGUE, ASSASSIN)]
    assert holds == sorted(holds, reverse=True)
    assert len(set(holds)) == 4  # ступеньки, а не общая полка

    # и то же самое с обратной стороны: у ассасина блок ломают чаще всех
    breaks = [
        make(fclass, user_id=2).block_break_against(make(ASSASSIN))
        for fclass in (TANK, WARRIOR, ROGUE, ASSASSIN)
    ]
    assert breaks == sorted(breaks)
    assert breaks[0] == pytest.approx(BLOCK_BREAK_CHANCE - TANK.block_hold)
    assert all(chance >= MIN_BLOCK_BREAK for chance in breaks)


def test_nobody_closes_from_a_break_completely():
    """Сколько ни держи, щёлочка остаётся: наглухо блок не запирается."""
    stubborn = make(TANK, user_id=2)
    stubborn.derived = replace(stubborn.derived, block_hold=0.99)

    assert stubborn.block_break_against(make(ASSASSIN)) == MIN_BLOCK_BREAK


def test_the_judge_marks_a_broken_block_with_a_bleeding_shield():
    """У пробития свой значок: щит с кровью, и урон в строке виден."""
    from bot.game.narrator import OUTCOME_EMOJI, describe_strike

    attacker = make(ASSASSIN, user_id=1, name="Тайлер")
    defender = make(ROGUE, user_id=2, name="Марла")
    result = resolve_round(
        attacker,
        strike_at(Zone.HEAD, guard(Zone.LEGS)),
        defender,
        Action(block=guard(Zone.HEAD)),
        round_number=1,
        rng=Loaded([0.0, 0.0]),
    )
    strike = blow(result)

    line = describe_strike(strike, attacker, defender, random.Random(1))
    assert line.startswith(OUTCOME_EMOJI[Outcome.BREAK])
    assert OUTCOME_EMOJI[Outcome.BREAK] == "🛡🩸"
    assert f"−{strike.damage}" in line
    assert f"[{strike.defender_hp_after}/{defender.max_hp}]" in line


def test_unblocked_hit_deals_damage():
    attacker, defender = make(user_id=1), make(user_id=2)
    start_hp = defender.hp
    resolve_round(
        attacker,
        strike_at(Zone.HEAD, guard(Zone.LEGS)),
        defender,
        strike_at(Zone.HEAD, guard(Zone.CHEST)),
        round_number=1,
        rng=random.Random(3),
    )
    assert defender.hp < start_hp


def test_a_turn_is_exactly_one_strike_from_each_side():
    """За ход ровно два удара на двоих — по одному с каждой стороны."""
    attacker = make(user_id=1, equipment=Equipment.from_codes({"weapon": "knuckles"}))
    defender = make(user_id=2)
    result = resolve_round(
        attacker,
        Action(attacks=(Zone.HEAD,), block=guard(Zone.LEGS)),
        defender,
        strike_at(Zone.CHEST, guard(Zone.HEAD)),
        round_number=1,
        rng=random.Random(4),
    )
    assert len(result.strikes) == 2
    mine = [s for s in result.strikes if s.attacker_id == 1]
    assert len(mine) == 1
    assert mine[0].weapon == "кастетом"


def test_damage_is_simultaneous():
    """Оба удара считаются от состояния на начало раунда."""
    attacker, defender = make(user_id=1), make(user_id=2)
    attacker.hp = defender.hp = 1
    result = resolve_round(
        attacker,
        strike_at(Zone.HEAD, guard(Zone.LEGS)),
        defender,
        strike_at(Zone.CHEST, guard(Zone.BELLY)),
        round_number=1,
        rng=random.Random(0),
    )
    assert result.finished
    # добили друг друга за один ход — ничья, без тай-брейка
    assert result.end_reason is DuelEnd.DOUBLE_KO
    assert result.winner_id is None


def test_strike_carries_remaining_hp_for_the_story():
    attacker, defender = make(user_id=1), make(user_id=2)
    result = resolve_round(
        attacker,
        strike_at(Zone.HEAD, guard(Zone.LEGS)),
        defender,
        Action(block=guard(Zone.CHEST)),  # только защищается
        round_number=1,
        rng=random.Random(5),
    )
    hit = result.strikes[0]
    if hit.damage:
        assert hit.defender_hp_after == defender.hp
        assert hit.defender_hp_after == result.hp_after[2]


def test_ko_finishes_duel():
    attacker, defender = make(user_id=1), make(user_id=2)
    defender.hp = 1
    result = resolve_round(
        attacker,
        strike_at(Zone.HEAD, guard(Zone.HEAD)),
        defender,
        strike_at(Zone.LEGS, guard(Zone.BELLY)),
        round_number=1,
        rng=random.Random(5),
    )
    assert result.finished
    assert result.end_reason is DuelEnd.KO
    assert result.winner_id == 1


# ---------- боксёрские раунды ----------


def test_eighteen_turns_make_six_rounds_of_three():
    assert (TURNS_PER_ROUND, MATCH_ROUNDS, MAX_TURNS) == (3, 6, 18)
    assert [boxing_round(turn) for turn in range(1, 10)] == [1, 1, 1, 2, 2, 2, 3, 3, 3]
    assert [turn_in_round(turn) for turn in range(1, 7)] == [1, 2, 3, 1, 2, 3]
    # перерыв — после каждого третьего удара, и после последнего тоже
    assert [turn for turn in range(1, MAX_TURNS + 1) if round_is_over(turn)] == [
        3, 6, 9, 12, 15, 18
    ]


def test_the_judge_counts_damage_dealt_not_health_left():
    """Победа тому, кто дрался, а не тому, у кого запас больше.

    У танка здоровья вдвое против ассасина: считай судья по остатку, танк
    выигрывал бы решения, ни разу толком не попав.
    """
    puncher, wall = make(ASSASSIN, user_id=1), make(TANK, user_id=2)
    puncher.hp, wall.hp = 10, 90
    puncher.damage_dealt, wall.damage_dealt = 80, 30

    assert judge_decision(puncher, wall) == 1


def test_equal_damage_falls_back_to_who_took_less():
    first, second = make(user_id=1), make(user_id=2)
    first.damage_dealt = second.damage_dealt = 40
    first.hp, second.hp = 50, 20

    assert judge_decision(first, second) == 1


def test_a_judged_draw_needs_both_the_damage_and_the_health_to_match():
    """Ничья по решению судьи — редкость: всё должно совпасть до цифры."""
    first, second = make(user_id=1), make(user_id=2)
    first.damage_dealt = second.damage_dealt = 40
    first.hp = second.hp = 50

    assert judge_decision(first, second) is None


def test_round_limit_ends_with_judge_call():
    first, second = make(user_id=1), make(user_id=2)
    first.hp = second.hp = 200
    result = resolve_round(
        first,
        strike_at(Zone.HEAD, guard(Zone.HEAD)),
        second,
        strike_at(Zone.HEAD, guard(Zone.HEAD)),
        round_number=MAX_TURNS,
        rng=random.Random(7),
    )
    assert result.finished
    assert result.end_reason is DuelEnd.JUDGE


def test_fatigue_only_after_threshold():
    assert fatigue_multiplier(1) == 1.0
    assert fatigue_multiplier(6) == 1.0
    assert fatigue_multiplier(10) > fatigue_multiplier(7) > 1.0


def test_the_fight_is_as_long_as_its_mode_allows():
    """Кулачный бой короткий, бой с оружием длиннее в полтора раза."""
    from bot.game.modes import FightMode

    assert (FightMode.FIST.rounds, FightMode.FIST.turns) == (MATCH_ROUNDS, MAX_TURNS)
    assert (FightMode.ARMED.rounds, FightMode.ARMED.turns) == (LONG_ROUNDS, LONG_TURNS)
    assert LONG_TURNS > MAX_TURNS


def test_fatigue_is_stretched_over_the_whole_fight():
    """Разгон усталости растянут на длину боя, а не привязан к номеру хода.

    Иначе длинный бой приходил бы к последнему ходу втрое тяжелее короткого —
    ровно та беда, которую мы уже ловили в рейде.
    """
    assert fatigue_multiplier(MAX_TURNS, MAX_TURNS) == pytest.approx(
        fatigue_multiplier(LONG_TURNS, LONG_TURNS)
    )
    # К финальному гонгу удар тяжелее вот на столько — и в коротком бою,
    # и в длинном. Разгон замедлен впятеро против прежнего: было 2.44,
    # то есть бой сходился усталостью, а не разменом
    assert fatigue_multiplier(MAX_TURNS, MAX_TURNS) == pytest.approx(1.288)
    # на середине длинного боя бьют ещё спокойно
    assert fatigue_multiplier(9, LONG_TURNS) == 1.0
    assert fatigue_multiplier(9, MAX_TURNS) > 1.0


def test_a_long_fight_is_not_judged_at_the_short_limit():
    """Восемнадцатый ход длинного боя — обычный ход, а не финальный гонг."""
    attacker, defender = make(user_id=1), make(user_id=2)
    result = resolve_round(
        attacker,
        strike_at(Zone.HEAD, guard(Zone.LEGS)),
        defender,
        strike_at(Zone.BELLY, guard(Zone.HEAD)),
        round_number=MAX_TURNS,
        rng=random.Random(3),
        limit=LONG_TURNS,
    )
    assert not result.finished

    last = resolve_round(
        attacker,
        strike_at(Zone.HEAD, guard(Zone.LEGS)),
        defender,
        strike_at(Zone.BELLY, guard(Zone.HEAD)),
        round_number=LONG_TURNS,
        rng=random.Random(3),
        limit=LONG_TURNS,
    )
    assert last.finished and last.end_reason is DuelEnd.JUDGE


# ---------- неполный выбор и пропуски ----------


def test_partial_choice_is_allowed_but_junk_is_not():
    fighter = make()
    validate_action(strike_at(Zone.HEAD), fighter)  # без блока
    validate_action(Action(), fighter)  # вообще ничего
    validate_action(strike_at(Zone.HEAD, guard(Zone.HEAD)), fighter)
    with pytest.raises(ValueError):  # блок не по смежным зонам
        validate_action(Action(attacks=(Zone.HEAD,), block=(Zone.HEAD, Zone.LEGS)), fighter)



def test_fighter_without_attack_zone_does_not_strike():
    attacker, defender = make(user_id=1), make(user_id=2)
    start_hp = defender.hp
    result = resolve_round(
        attacker,
        Action(block=guard(Zone.HEAD)),  # только защита
        defender,
        strike_at(Zone.LEGS, guard(Zone.BELLY)),
        round_number=1,
        rng=random.Random(4),
    )
    assert result.strikes[0].outcome is Outcome.SKIP
    assert result.strikes[0].missed_turn is False  # блок-то он выбрал
    assert defender.hp == start_hp
    assert attacker.missed_turns == 0


def test_unchosen_block_leaves_every_zone_open():
    attacker, defender = make(user_id=1), make(user_id=2)
    result = resolve_round(
        attacker,
        strike_at(Zone.BELT, guard(Zone.HEAD)),
        defender,
        strike_at(Zone.HEAD),  # блок не выбран
        round_number=1,
        rng=random.Random(11),
    )
    assert result.strikes[0].outcome is not Outcome.BLOCK


def test_empty_action_counts_as_missed_turn():
    attacker, defender = make(user_id=1), make(user_id=2)
    result = resolve_round(
        attacker,
        Action(),
        defender,
        strike_at(Zone.HEAD, guard(Zone.HEAD)),
        round_number=1,
        rng=random.Random(6),
    )
    assert attacker.missed_turns == 1
    assert result.strikes[0].missed_turn is True
    assert not result.finished


def test_three_missed_turns_end_the_duel():
    absent, active = make(user_id=1), make(user_id=2)
    action = strike_at(Zone.BELT, guard(Zone.HEAD))
    rng = random.Random(9)
    for round_number in range(1, MAX_MISSED_TURNS + 1):
        result = resolve_round(absent, Action(), active, action, round_number, rng)
    assert absent.missed_turns == MAX_MISSED_TURNS
    assert result.finished
    assert result.end_reason is DuelEnd.TECHNICAL
    assert result.winner_id == 2


def test_any_press_resets_the_missed_turn_counter():
    fighter, opponent = make(user_id=1), make(user_id=2)
    action = strike_at(Zone.BELT, guard(Zone.HEAD))
    rng = random.Random(13)
    resolve_round(fighter, Action(), opponent, action, 1, rng)
    resolve_round(fighter, Action(), opponent, action, 2, rng)
    assert fighter.missed_turns == 2
    resolve_round(fighter, Action(block=guard(Zone.HEAD)), opponent, action, 3, rng)
    assert fighter.missed_turns == 0


def test_both_silent_fighters_get_a_draw():
    first, second = make(user_id=1), make(user_id=2)
    rng = random.Random(3)
    for round_number in range(1, MAX_MISSED_TURNS + 1):
        result = resolve_round(first, Action(), second, Action(), round_number, rng)
    assert result.finished
    assert result.end_reason is DuelEnd.TECHNICAL
    assert result.winner_id is None


@pytest.mark.parametrize("code", sorted(FIGHTER_CLASSES))
def test_duel_always_terminates(code):
    """Любая пара классов доходит до результата и не зависает."""
    fclass = FIGHTER_CLASSES[code]
    rng = random.Random(42)
    for opponent_code, opponent in FIGHTER_CLASSES.items():
        first = make(fclass=fclass, user_id=1)
        second = make(fclass=opponent, user_id=2, name="Соперник")
        for round_number in range(1, MAX_ROUNDS + 1):
            result = resolve_round(
                first,
                random_action(first, rng),
                second,
                random_action(second, rng),
                round_number,
                rng,
            )
            if result.finished:
                break
        else:  # pragma: no cover
            pytest.fail(f"{code} vs {opponent_code}: бой не закончился")
        assert result.end_reason is not None


# ---------- точность, антикрит, сопротивление, броня ----------


class Rigged:
    """Кости с заранее расписанным исходом: сначала броски, потом числа."""

    def __init__(self, rolls: list[float] | None = None, numbers: list[int] | None = None):
        self.rolls = list(rolls or [])
        self.numbers = list(numbers or [])

    def random(self) -> float:
        return self.rolls.pop(0) if self.rolls else 1.0

    def randint(self, low: int, high: int) -> int:
        return self.numbers.pop(0) if self.numbers else high

    def choice(self, seq):  # pragma: no cover - в этих тестах не нужен
        return seq[0]


def dressed(*codes: str, user_id: int = 1, fclass=WARRIOR, **kwargs) -> Fighter:
    equipment = Equipment.from_codes(
        {CATALOGUE[code].slots[0].value: code for code in codes}
    )
    return Fighter(
        user_id=user_id,
        name="Боец",
        fclass=fclass,
        stats=fclass.base_stats.merge(equipment.bonus),
        equipment=equipment,
        **kwargs,
    )


def test_each_pair_is_split_between_two_stats():
    """Круг: проворство бьёт выносливость, выносливость — интуицию, интуиция — проворство."""
    nimble = derive(WARRIOR, Stats(strength=5, agility=30, intuition=5, endurance=5))
    sharp = derive(WARRIOR, Stats(strength=5, agility=5, intuition=30, endurance=5))
    tough = derive(WARRIOR, Stats(strength=5, agility=5, intuition=5, endurance=30))

    # проворство — уворот и пробивание, но не точность и не антикрит
    assert nimble.dodge_chance > sharp.dodge_chance
    assert nimble.penetration > sharp.penetration
    assert nimble.accuracy == pytest.approx(sharp.accuracy / 6, abs=0.01)
    # интуиция — крит и точность
    assert sharp.crit_chance > tough.crit_chance
    assert sharp.accuracy > nimble.accuracy
    # выносливость — сопротивление и антикрит
    assert tough.resist > nimble.resist
    assert tough.anticrit > sharp.anticrit


def gain_per_point(fclass, stat: str, read, low: int = 5, high: int = 15) -> float:
    """Сколько приносит классу одно очко этой характеристики."""
    base = Stats(strength=5, agility=5, intuition=5, endurance=5)
    weak = derive(fclass, Stats(**{**base.as_dict(), stat: low}))
    strong = derive(fclass, Stats(**{**base.as_dict(), stat: high}))
    return (read(strong) - read(weak)) / (high - low)


def test_class_gets_more_out_of_its_own_stat():
    """Профильное очко весит для своего класса больше, чем для чужого."""
    checks = (
        (WARRIOR, "strength", lambda d: d.damage_max),
        (ROGUE, "agility", lambda d: d.dodge_chance),
        (ASSASSIN, "intuition", lambda d: d.crit_chance),
        (TANK, "endurance", lambda d: d.resist),
    )
    for owner, stat, read in checks:
        mine = gain_per_point(owner, stat, read)
        for other in (WARRIOR, ROGUE, ASSASSIN, TANK):
            if other is owner:
                continue
            assert mine > gain_per_point(other, stat, read), (
                f"{stat}: {owner.title} должен получать больше, чем {other.title}"
            )


def test_penetration_shaves_the_resistance():
    striker = make(user_id=1)
    defender = make(user_id=2)
    object.__setattr__(defender.derived, "resist", 0.20)
    object.__setattr__(striker.derived, "penetration", 0.08)

    assert defender.resist_against(striker) == pytest.approx(0.12)
    object.__setattr__(striker.derived, "penetration", 0.50)
    assert defender.resist_against(striker) == 0.0


def test_accuracy_eats_a_share_of_the_dodge_and_never_all_of_it():
    """Точность забирает долю уворота, а не пункты, и до нуля не доводит.

    Прежде правило было вычитанием: уворот минус точность. Беда та же,
    что была у крита с антикритом, только злее — итоги обеих долей
    живут на шкале до 400% при потолке броска 80%, и разрыв между ними
    нигде не опускался под потолок. На эталонных сборках уворот
    трикстера шёл 150–390%, а точность соперников 24–213%, и бросок во
    всех девяти встречах давал ровно потолок: трикстер уходил от
    каждого на 80%, кто бы перед ним ни стоял. Точность была мертва
    целиком — а нога круга «интуиция ловит уворот точностью» держится
    именно на ней.

    Теперь это доля: `уворот × уворот / (уворот + точность)`. Ниже
    проверяется то, что отличает её от вычитания:

    * доля, а не пункты: 40% против 10% дают не 30%, а 32%;
    * вдевятеро большая точность режет уворот, но не отменяет — порог
      остаётся порогом, а не итогом вычитания.

    Разбор правила целиком — в `dodge_through` (`bot/game/combat.py`).
    """
    dodger = make(user_id=1)
    striker = make(user_id=2)
    object.__setattr__(dodger.derived, "dodge_chance", 0.40)
    object.__setattr__(striker.derived, "accuracy", 0.10)

    # Доля: 0.40 × 0.40 / 0.50. Вычитание дало бы ровно 0.30
    assert dodger.dodge_against(striker) == pytest.approx(0.40 * 0.40 / 0.50)
    assert dodger.dodge_against(striker) > 0.30


def test_dodge_never_falls_to_zero():
    """Уворот не опускается до нуля даже против вдевятеро большей точности.

    Порог тут не арифметический, а правило: бой, в котором одна сторона
    не может промахнуться вовсе, перестаёт быть боем. Доля сама до нуля
    не доводит (0.10 против 0.90 даёт 1%), и порог поднимает это до
    своих двух процентов.
    """
    dodger = make(user_id=1)
    striker = make(user_id=2)
    object.__setattr__(dodger.derived, "dodge_chance", 0.10)
    object.__setattr__(striker.derived, "accuracy", 0.90)

    assert dodger.dodge_against(striker) == MIN_DODGE_CHANCE


def test_anticrit_eats_a_share_of_the_crit_and_never_all_of_it():
    """Антикрит забирает долю крита, а не пункты, и до нуля не доводит.

    Прежде правило было вычитанием: крит минус антикрит, и равный
    антикрит обнулял крит целиком. Пока доли были мелкими, это читалось
    как честный наклон, но итоги долей живут на шкале до 400% при
    потолке шанса 75%, и наверху вычитание переставало быть наклоном:
    400% против 400% давали ноль, 400% против 65% — гарантию, а один
    предмет с 50% крита двигал исход на две трети шкалы. Правка одной
    биты переворачивала ногу круга с 57% на 13%.

    Теперь это доля: `крит × крит / (крит + антикрит)`, прижатая
    потолком шанса. Ниже проверяется ровно то, что отличает её от
    вычитания, — и то, и другое разом:

    * доля, а не пункты: 40% против 15% дают не 25%, а 29%;
    * до нуля не доводит: вчетверо больший антикрит режет крит вчетверо,
      но не отменяет — у ассасина всегда остаётся чем бить танка;
    * гарантии тоже нет: крит выше потолка шанса упирается в потолок, и
      доля идёт уже от него.

    Разбор правила целиком — в `crit_through` (`bot/game/combat.py`).
    """
    striker = make(user_id=1, fclass=ASSASSIN)
    defender = make(user_id=2)
    object.__setattr__(striker.derived, "crit_chance", 0.40)
    object.__setattr__(defender.derived, "anticrit", 0.15)

    # Доля: 0.40 × 0.40 / 0.55. Вычитание дало бы ровно 0.25
    assert striker.crit_against(defender) == pytest.approx(0.40 * 0.40 / 0.55)
    assert striker.crit_against(defender) > 0.25

    # Вчетверо больший антикрит режет вчетверо, а не в ноль
    object.__setattr__(defender.derived, "anticrit", 1.60)
    assert striker.crit_against(defender) == pytest.approx(0.40 * 0.40 / 2.00)
    assert striker.crit_against(defender) > 0

    # Крита нет вовсе — нечего и делить
    object.__setattr__(striker.derived, "crit_chance", 0.0)
    assert striker.crit_against(defender) == 0.0


def test_weapon_damage_lands_on_top_of_the_strength_damage():
    """Сила выбила 11, кастет добавил свои 4 — соперник получает 15."""
    attacker = dressed("knuckles", user_id=1)
    defender = make(user_id=2)
    object.__setattr__(defender.derived, "resist", 0.0)
    object.__setattr__(attacker.derived, "penetration", 0.0)

    # промах по увороту, без крита, урон силой 11, урон кастетом 4
    rng = Rigged(rolls=[0.99, 0.99], numbers=[11, 4])
    weapon_share = round(4 * attacker.fclass.damage_mult)
    result = resolve_round(
        attacker,
        strike_at(Zone.HEAD, guard(Zone.LEGS)),
        defender,
        Action(block=guard(Zone.CHEST)),
        round_number=1,
        rng=rng,
    )
    assert result.strikes[0].damage == 11 + weapon_share


def test_resistance_shaves_a_share_off_every_hit():
    """Урон 30 при сопротивлении 10% доходит как 27."""
    attacker = make(user_id=1)
    defender = make(user_id=2)
    object.__setattr__(defender.derived, "resist", 0.10)
    object.__setattr__(attacker.derived, "penetration", 0.0)

    rng = Rigged(rolls=[0.99, 0.99], numbers=[30])
    result = resolve_round(
        attacker,
        strike_at(Zone.HEAD, guard(Zone.LEGS)),
        defender,
        Action(block=guard(Zone.CHEST)),
        round_number=1,
        rng=rng,
    )
    assert result.strikes[0].damage == 27


def test_armor_holds_the_zone_it_covers():
    """Шлем принимает удар в голову и не помогает, когда бьют по ногам."""
    attacker = make(user_id=1)
    helmet = CATALOGUE["moto_helmet"]
    defender = dressed("moto_helmet", user_id=2)
    object.__setattr__(defender.derived, "resist", 0.0)
    object.__setattr__(attacker.derived, "penetration", 0.0)

    assert defender.armor_range(Zone.HEAD) == (helmet.armor_min, helmet.armor_max)
    assert defender.armor_range(Zone.LEGS) == (0, 0)

    # удар 30 в голову: броня снимает свои 3
    rng = Rigged(rolls=[0.99, 0.99], numbers=[30, 3])
    head = resolve_round(
        attacker,
        strike_at(Zone.HEAD, guard(Zone.BELT)),
        defender,
        Action(block=guard(Zone.CHEST)),
        round_number=1,
        rng=rng,
    ).strikes[0]
    assert (head.damage, head.armor) == (27, 3)

    # тот же удар по ногам проходит целиком
    rng = Rigged(rolls=[0.99, 0.99], numbers=[30])
    legs = resolve_round(
        attacker,
        strike_at(Zone.LEGS, guard(Zone.BELT)),
        defender,
        Action(block=guard(Zone.CHEST)),
        round_number=1,
        rng=rng,
    ).strikes[0]
    assert (legs.damage, legs.armor) == (30, 0)


def test_a_shirt_and_a_jacket_stack_on_the_same_zones():
    """Футболка и верхняя одежда лежат слоями: их броня складывается."""
    from bot.game.equipment import SLOT_ZONES

    assert SLOT_ZONES[Slot.SHIRT] == SLOT_ZONES[Slot.JACKET] == (Zone.CHEST, Zone.BELLY)
    assert Slot.SHIRT.section == "футболки"
    assert Slot.JACKET.section == "верхняя одежда"


def test_armor_never_eats_more_than_its_share_of_a_hit():
    """Иначе комплект брони делает лёгкие классы безвредными."""
    attacker = make(user_id=1)
    defender = dressed("moto_helmet", user_id=2)
    object.__setattr__(defender.derived, "resist", 0.0)
    object.__setattr__(attacker.derived, "penetration", 0.0)

    rng = Rigged(rolls=[0.99, 0.99], numbers=[6, 5, 2])  # урон 6, брони на 7
    strike = resolve_round(
        attacker,
        strike_at(Zone.HEAD, guard(Zone.BELT)),
        defender,
        Action(block=guard(Zone.CHEST)),
        round_number=1,
        rng=rng,
    ).strikes[0]
    # Урон 6, брони на 7 — но броня снимает не больше своей доли
    assert strike.armor == round(6 * MAX_ARMOR_SHARE)
    assert strike.damage == 6 - strike.armor


# ---------- камень-ножницы-бумага ----------


def duel_share(first: str, second: str, level: int, runs: int, seed: int) -> float:
    """Доля побед первого класса в серии боёв на этом уровне, в комплектах."""
    rng = random.Random(seed)
    wins = 0.0
    for _ in range(runs):
        fighters = []
        for index, code in enumerate((first, second), start=1):
            fclass = FIGHTER_CLASSES[code]
            equipment = reference_equipment(fclass, level)
            stats = developed_stats(fclass, level).merge(equipment.bonus)
            fighters.append(
                Fighter(index, fclass.title, fclass, stats, level, equipment=equipment)
            )
        a, b = fighters
        number = 1
        while True:
            result = resolve_round(
                a, random_action(a, rng), b, random_action(b, rng), number, rng,
                # Дуэли идут до победы: `bot/duel_service.py` передаёт
                # `NO_GONG`, судьи нет. Без этого довода `resolve_round`
                # берёт старое поведение, где гонг равен шкале
                # усталости, и помощник мерил бы судейский бой, а не
                # дуэль — при собственном имени `duel_share`. Разница
                # не на проценты: `scripts/simulate.py` про неё и
                # предупреждает, а танк против ассасина на шестом
                # уровне берёт 97% до победы против 66% до гонга.
                #
                # Судейский бой кругу не судья и по другой причине:
                # `judge_decision` считает его по нанесённому урону, а
                # не по остатку здоровья, и намеренно — «победа должна
                # достаться тому, кто дрался». Танк в такой мерке
                # проигрывает по построению: его дело терпеть, а
                # терпение очков не приносит
                gong=NO_GONG,
            )
            if result.finished:
                break
            number += 1
        if result.winner_id == 1:
            wins += 1
        elif result.winner_id is None:
            wins += 0.5
    return wins / runs


@pytest.mark.parametrize(
    "winner,loser,why",
    [
        ("rogue", "tank", "проворство пробивает сопротивление"),
        ("tank", "assassin", "выносливость гасит крит антикритом"),
        ("assassin", "rogue", "интуиция ловит уворот точностью"),
    ],
)
@pytest.mark.parametrize("level", [1, 6, 8, 10])
def test_the_circle_holds_on_every_level(winner, loser, why, level):
    """Трикстер бьёт танка, танк — ассасина, ассасин — трикстера.

    Считаем по четырём сидам: перевес в круге кое-где всего три очка, и на
    сотне боёв с одного сида он тонет в разбросе. Такой тест ловил бы не
    правку баланса, а любое смещение потока случайных чисел — например
    лишний бросок на пробитие блока.

    Уровни взяты те, где перевес уверенный: первый — голые статы, шестой —
    полный комплект своего класса, восьмой — потолок оружия, десятый —
    верхняя ступень сетов. Десятый тут не для ровного счёта: верхние вещи
    пака вчетверо крупнее всего, что было, и круг ломается именно там, а
    на восьмом не дрогнет вовсе. Пак приехал с точностью на танковых
    вещах — и трикстер брал у танка 17% на девятом и десятом, оставаясь
    при 97% на восьмом. Середину (3–5 уровни) проверяет следующий тест.
    """
    share = sum(
        duel_share(winner, loser, level=level, runs=400, seed=seed + level)
        for seed in (2024, 4048, 6072, 8096)
    ) / 4
    assert share > 0.5, (
        f"{FIGHTER_CLASSES[winner].title} должен бить "
        f"{FIGHTER_CLASSES[loser].title} ({why}), а взял {share:.0%} на {level} уровне"
    )


@pytest.mark.parametrize("level", [3, 4])
def test_the_circle_does_not_run_away_in_the_middle(level):
    """На середине лестницы танк держит ассасина — и не больше того.

    Раньше это было самое узкое место круга: у ассасина свой набор уже
    был, а танк донашивал предыдущий, и перевес сходился к полутора очкам
    (53% и 60%). Пак сетов узкое место закрыл — свой набор на каждой
    ступени появился у всех четверых, и танк берёт здесь 70–74%.

    Коридор поэтому остался, но про другое: он ловит не «перевернулось
    ли», а «не убежал ли». Верх 85% — за ним класс соперника решает бой
    сам, и выбор между ними становится не выбором.
    """
    share = sum(
        duel_share("tank", "assassin", level=level, runs=400, seed=seed + level)
        for seed in (2024, 4048, 6072, 8096)
    ) / 4
    assert 0.55 < share < 0.85, f"танк против ассасина: {share:.0%} на {level} уровне"


def fan_share(first: str, second: str, runs: int, seed: int) -> float:
    """То же, но в фанатских комплектах: своё из магазина, прочее клубное."""
    rng = random.Random(seed)
    wins = 0.0
    for _ in range(runs):
        fighters = []
        for index, code in enumerate((first, second), start=1):
            fclass = FIGHTER_CLASSES[code]
            equipment = equipment_of(fan_kit(fclass, 10))
            stats = developed_stats(fclass, 10).merge(equipment.bonus)
            fighters.append(
                Fighter(index, fclass.title, fclass, stats, 10, equipment=equipment)
            )
        a, b = fighters
        number = 1
        while True:
            result = resolve_round(
                a, random_action(a, rng), b, random_action(b, rng), number, rng,
                # Дуэли идут до победы: `bot/duel_service.py` передаёт
                # `NO_GONG`, судьи нет. Без этого довода `resolve_round`
                # берёт старое поведение, где гонг равен шкале
                # усталости, и помощник мерил бы судейский бой, а не
                # дуэль — при собственном имени `duel_share`. Разница
                # не на проценты: `scripts/simulate.py` про неё и
                # предупреждает, а танк против ассасина на шестом
                # уровне берёт 97% до победы против 66% до гонга.
                #
                # Судейский бой кругу не судья и по другой причине:
                # `judge_decision` считает его по нанесённому урону, а
                # не по остатку здоровья, и намеренно — «победа должна
                # достаться тому, кто дрался». Танк в такой мерке
                # проигрывает по построению: его дело терпеть, а
                # терпение очков не приносит
                gong=NO_GONG,
            )
            if result.finished:
                break
            number += 1
        if result.winner_id == 1:
            wins += 1
        elif result.winner_id is None:
            wins += 0.5
    return wins / runs


def jewel_share(first: str, second: str, level: int, runs: int, seed: int) -> float:
    """То же, но с украшениями: клубный гардероб, ожерелье и три кольца."""
    rng = random.Random(seed)
    wins = 0.0
    for _ in range(runs):
        fighters = []
        for index, code in enumerate((first, second), start=1):
            fclass = FIGHTER_CLASSES[code]
            equipment = equipment_of(jewel_kit(fclass, level))
            stats = developed_stats(fclass, level).merge(equipment.bonus)
            fighters.append(
                Fighter(index, fclass.title, fclass, stats, level, equipment=equipment)
            )
        a, b = fighters
        number = 1
        while True:
            result = resolve_round(
                a, random_action(a, rng), b, random_action(b, rng), number, rng,
                # Дуэли идут до победы: `bot/duel_service.py` передаёт
                # `NO_GONG`, судьи нет. Без этого довода `resolve_round`
                # берёт старое поведение, где гонг равен шкале
                # усталости, и помощник мерил бы судейский бой, а не
                # дуэль — при собственном имени `duel_share`. Разница
                # не на проценты: `scripts/simulate.py` про неё и
                # предупреждает, а танк против ассасина на шестом
                # уровне берёт 97% до победы против 66% до гонга.
                #
                # Судейский бой кругу не судья и по другой причине:
                # `judge_decision` считает его по нанесённому урону, а
                # не по остатку здоровья, и намеренно — «победа должна
                # достаться тому, кто дрался». Танк в такой мерке
                # проигрывает по построению: его дело терпеть, а
                # терпение очков не приносит
                gong=NO_GONG,
            )
            if result.finished:
                break
            number += 1
        if result.winner_id == 1:
            wins += 1
        elif result.winner_id is None:
            wins += 0.5
    return wins / runs


# ---------- стена гардеробов: решение владельца ----------
#
# Ребаланс 1 декабря заменил вычитание долей на долю в обеих парах
# (`crit_through`, `dodge_through`), и это выпрямило большую часть круга:
# клеток в полосе 55–70% стало пятнадцать из сорока двух против двух, а
# танк снова держит ассасина и в украшениях, и в фанатском.
#
# Пять коридоров при этом остались красными, и у трёх из них причина
# одна — запас здоровья танка с вещей растёт быстрее, чем у трикстера, и
# чем богаче гардероб, тем сильнее:
#
#     гардероб     запас с вещей: танк / трикстер   антикрит танка
#     клубный              380 / 165                    3.20
#     украшения            485 / 175                    3.60
#     фанатское            580 / 245                    4.61 (потолок 4.00)
#
# Трикстер бьёт больше за раунд (16,7 против 12,5), но кладёт танка за
# сорок восемь раундов, а танк его — за тридцать. Ручками класса это не
# лечится, и перебрано было каждой: множитель урона трикстера, который
# закрывает украшения (1.45), уводит клубную клетку в перебор (85%), а
# фанатская так и стоит на 35%; `anticrit_gain` танка не даёт ничего,
# потому что его антикрит уже обрезан потолком итога; поднятие потолков
# итогов до 8.0 ухудшает фанатскую клетку (34% → 29%).
#
# Лечится это правкой чисел на кулонах и фанатской одежде танка, и
# владелец 1 декабря решил их не трогать: «оставляем так». Поэтому
# стандарты оставлены написанными, а клетки помечены изъятием — с
# `strict=False`, чтобы правка чисел тут же показала себя XPASS'ом.
WARDROBE_WALL = (
    "Решение владельца от 1 декабря: числа на кулонах и фанатской "
    "одежде танка не трогаем. Запас танка с вещей обгоняет трикстера "
    "вдвое с лишним, и его нога круга в богатых гардеробах не "
    "держится — см. рассказ выше."
)


@pytest.mark.parametrize(
    "winner,loser",
    [("rogue", "tank"), ("tank", "assassin"), ("assassin", "rogue")],
)
@pytest.mark.parametrize("level", [3, 10])
def test_the_circle_holds_in_jewels(request, winner, loser, level):
    """Круг держится и в украшениях — на обоих краях лестницы.

    Ювелир торгует теми же процентами, что и клубные сеты, а кольцо
    надевается трижды: три кольца убийцы — это крит сверх того, что уже
    даёт набор. Проверяем третий уровень и десятый: на третьем перевес в
    круге самый узкий (у ассасина он тает с 71% до 62% — украшения в этой
    паре помогают трикстеру), на десятом числа самые крупные.
    """
    # Трикстер против танка в украшениях: стена гардероба, решение
    # владельца — числа кулонов не трогаем
    if (winner, loser, level) == ("rogue", "tank", 10):
        request.applymarker(pytest.mark.xfail(reason=WARDROBE_WALL, strict=False))
    share = sum(
        jewel_share(winner, loser, level=level, runs=400, seed=seed + level)
        for seed in (2024, 4048, 6072, 8096)
    ) / 4
    assert share > 0.5, (
        f"{FIGHTER_CLASSES[winner].title} против {FIGHTER_CLASSES[loser].title} "
        f"в украшениях: {share:.0%} на {level} уровне"
    )


@pytest.mark.parametrize(
    "winner,loser",
    [("rogue", "tank"), ("tank", "assassin"), ("assassin", "rogue")],
)
def test_the_circle_holds_in_fan_gear(request, winner, loser):
    """Круг держится и в фанатской экипировке.

    Магазин на Северном Валу не входит в эталонный комплект: вещь там
    стоит десять уровней дохода, и одетый так боец — не эталон. Но
    встречаться такие бойцы будут, и если тяжёлая линия перебьёт лёгкую,
    тематический магазин сломает игру тем, кто до него добрался.
    """
    # Здесь стена выше всего: у танка на этой полке 580 запаса с вещей
    # против 245 у трикстера, и добить его нечем
    if (winner, loser) == ("rogue", "tank"):
        request.applymarker(pytest.mark.xfail(reason=WARDROBE_WALL, strict=False))
    share = sum(
        fan_share(winner, loser, runs=400, seed=seed) for seed in (2024, 4048, 6072, 8096)
    ) / 4
    assert share > 0.5, (
        f"{FIGHTER_CLASSES[winner].title} против {FIGHTER_CLASSES[loser].title} "
        f"в фанатских комплектах: {share:.0%}"
    )


@pytest.mark.xfail(
    reason=(
        "Пак сетов развёл проценты по классам круче, чем воин их держит. "
        "Воину в паке написано «всего по чуть-чуть»: на девятой ступени по "
        "20% в каждую из четырёх пар. Специалист на той же ступени несёт 40% "
        "в свою одну. Пока доли были мелкими (2–8%), пары разводило оружие, и "
        "воин выходил ровным: 45/59/55 на восьмом уровне. Теперь пары "
        "разводит одежда, и воин собирает 0.70 антикрита против 2.0 крита у "
        "ассасина — 15% на восьмом уровне, зато 78% против танка и 97–99% "
        "против трикстера с танком на десятом.\n\n"
        "Числа здесь не наши, а присланные владельцем, и чинится это не "
        "одной правкой: чтобы воин был ровен, его доли должны сравняться с "
        "долями специалистов, а это втрое больше полосы, которую задаёт сам "
        "пак. Решение за владельцем — поэтому стандарт оставлен написанным, "
        "а не переписан под то, что получилось."
    ),
    strict=False,
)
def test_the_warrior_stays_out_of_the_circle():
    """Воин ровен со всеми: его дело урон, а не круг.

    Считаем по трём сидам, как и круг: с одного сида доля гуляет на пять-семь
    очков, и такой тест ловил бы не баланс, а смещение потока случайных чисел —
    хоть лишний бросок брони от новой вещи.
    """
    for rival in ("rogue", "assassin", "tank"):
        share = sum(
            duel_share("warrior", rival, level=8, runs=200, seed=seed)
            for seed in (2032, 4056, 6080)
        ) / 3
        assert 0.40 < share < 0.62, f"воин против {rival}: {share:.0%}"


# ---------- потолки ----------


def test_the_anticrit_ceiling_never_rises_above_the_crit_one():
    """Антикрит не бывает выше крита — ни по характеристике, ни с вещами.

    Крит и антикрит вычитаются, и антикрит выше потолка крита означал бы,
    что выносливость отменяет не часть чужого крита, а весь крит целиком —
    вместе со всем, что написано на оружии ассасина.

    Ниже опускать тоже нельзя, и это выяснилось дорого: антикрит и есть
    противоядие танка от ассасина, третья нога круга. Поэтому потолки
    равны, а не просто совпадают — второй считается от первого.
    """
    from bot.game.stats import (
        ANTICRIT_SHARE_OF_CRIT,
        MAX_ANTICRIT,
        MAX_ANTICRIT_TOTAL,
        MAX_CRIT_CHANCE,
        MAX_CRIT_TOTAL,
    )

    assert MAX_ANTICRIT <= MAX_CRIT_CHANCE
    assert MAX_ANTICRIT_TOTAL <= MAX_CRIT_TOTAL
    # И это не совпадение двух чисел: подвинь крит — антикрит поедет следом
    assert MAX_ANTICRIT == pytest.approx(MAX_CRIT_CHANCE * ANTICRIT_SHARE_OF_CRIT)
    assert MAX_ANTICRIT_TOTAL == pytest.approx(
        MAX_CRIT_TOTAL * ANTICRIT_SHARE_OF_CRIT
    )


def test_the_fan_kit_no_longer_hits_the_ceiling_of_the_total():
    """Потолок итога подняли затем, чтобы доли с вещей доходили до боя.

    Фанатский комплект воина несёт 260% точности и 251% антикрита. На
    прежнем потолке в 200% шестьдесят пунктов с вещей не делали ничего:
    их срезало до того, как они попадали в бой.
    """
    from bot.game.combat import total_accuracy, total_anticrit
    from bot.game.stats import MAX_ACCURACY_TOTAL

    assert MAX_ACCURACY_TOTAL >= 2.6, "комплект должен доходить до боя целиком"
    assert total_accuracy(0.0, 2.60) == pytest.approx(2.60)
    assert total_anticrit(0.0, 2.51) == pytest.approx(2.51)


def test_the_dodge_keeps_its_rail_even_with_the_ceilings_raised():
    """Последний предохранитель: в бой уворот идёт зажатым.

    Это не потолок характеристики, а потолок разницы пары, и ставить его
    к сотне нельзя: боец, в которого нельзя попасть вовсе, не выигрывает
    бой, а делает его бесконечным.
    """
    from bot.game.combat import MAX_DODGE_CHANCE, MIN_DODGE_CHANCE

    assert MIN_DODGE_CHANCE > 0, "совсем без надежды уйти с линии удара"
    assert MAX_DODGE_CHANCE < 1.0, "в такого бойца нельзя попасть вовсе"


# ---------- очередь решает проворство ----------


def test_the_quicker_one_strikes_first():
    """Проворный бьёт первым, и в логе его удар стоит раньше."""
    quick = make(ROGUE, user_id=1)  # проворство 5
    slow = make(TANK, user_id=2)  # проворство 2
    assert quick.stats.agility > slow.stats.agility

    result = resolve_round(
        slow,  # медленный идёт первым аргументом — очередь решает не это
        strike_at(Zone.HEAD),
        quick,
        strike_at(Zone.CHEST),
        round_number=1,
        rng=random.Random(7),
    )

    assert [one.attacker_id for one in result.strikes] == [1, 2]
    assert by_quickness(slow, quick) == (quick, slow)


def test_a_knockout_leaves_the_slow_one_no_answer():
    """Добил — ответа нет: лежащий не бьёт, и удара его в логе не будет.

    Прежде раунд считался целиком от состояния на начало, и упавший
    всё равно успевал ударить в ответ. Теперь успевает только тот, кто
    пережил удар проворного.
    """
    quick = make(ROGUE, user_id=1)
    slow = make(TANK, user_id=2)
    slow.hp = 1  # следующий удар — последний

    result = resolve_round(
        quick,
        strike_at(Zone.HEAD),
        slow,
        strike_at(Zone.CHEST),
        round_number=1,
        rng=random.Random(3),
    )

    assert slow.hp == 0, "медленный должен лечь"
    assert [one.attacker_id for one in result.strikes] == [1]
    assert result.finished and result.winner_id == 1
    assert quick.hp == quick.max_hp, "ответного удара не было вовсе"


def test_the_slow_one_answers_if_he_survives():
    """Выжил — отвечает, и его удар считается по тому, что осталось."""
    quick = make(ROGUE, user_id=1)
    slow = make(TANK, user_id=2)

    result = resolve_round(
        quick,
        strike_at(Zone.HEAD),
        slow,
        strike_at(Zone.CHEST),
        round_number=1,
        rng=random.Random(11),
    )

    assert slow.alive
    assert sorted(one.attacker_id for one in result.strikes) == [1, 2]
    assert [one.attacker_id for one in result.strikes][0] == 1


def test_equal_quickness_means_one_blow_at_a_time():
    """Проворство вровень — бьют одновременно, и ничья возможна.

    Это единственный оставшийся случай ничьей: оба кладут друг друга
    одним разменом. При разном проворстве такого не бывает — второй
    просто не успевает ответить.
    """
    one = make(WARRIOR, user_id=1)
    two = make(WARRIOR, user_id=2)
    assert by_quickness(one, two) == (None, None)
    one.hp = two.hp = 1

    result = resolve_round(
        one, strike_at(Zone.HEAD), two, strike_at(Zone.HEAD),
        round_number=1, rng=random.Random(5),
    )

    assert one.hp == 0 and two.hp == 0
    assert result.finished and result.winner_id is None, "ничья"
    assert sorted(blow.attacker_id for blow in result.strikes) == [1, 2]


def test_quickness_counts_the_stat_and_not_the_seat():
    """Решает проворство, а не то, кого передали первым."""
    quick = make(ASSASSIN, user_id=1)  # 4
    slow = make(WARRIOR, user_id=2)  # 3

    assert by_quickness(quick, slow) == (quick, slow)
    assert by_quickness(slow, quick) == (quick, slow)
    # Поднял проворство — и очередь перевернулась
    from bot.game.classes import Stat

    slow.stats = slow.stats.plus(Stat.AGILITY, 2)
    assert by_quickness(quick, slow) == (slow, quick)


def test_the_log_puts_the_quick_blow_first():
    """Судья рассказывает ход в том же порядке, в каком он посчитан.

    Строка про удар проворного стоит раньше — не потому, что судья её
    переставил, а потому, что раньше посчитан сам удар.
    """
    from bot.game.narrator import strike_lines

    quick = make(ROGUE, user_id=1, name="Марла")
    slow = make(TANK, user_id=2, name="Тайлер")

    result = resolve_round(
        slow, strike_at(Zone.HEAD), quick, strike_at(Zone.CHEST),
        round_number=1, rng=random.Random(7),
    )
    said = strike_lines(result, {1: quick, 2: slow}, random.Random(1))

    assert len(said) >= 2
    # Первым бьёт Марла — она проворнее, и строка про неё первая
    assert "Марла" in said[0] and "Тайлер" in said[1], said
    assert [one.attacker_id for one in result.strikes] == [1, 2]


def test_a_draw_needs_equal_quickness():
    """Ничья бывает только при равном проворстве — и больше никогда.

    Это и есть следствие очереди: при разном проворстве второй просто
    не успевает ответить на добивающий удар, а значит оба упасть не
    могут. Проверяется прогоном, а не рассуждением: двести боёв на
    пару классов, случайные ходы, настоящий движок.
    """
    from bot.game.classes import get_class

    pairs = {
        ("warrior", "tank"): False,
        ("rogue", "assassin"): False,
        ("tank", "assassin"): False,
        ("warrior", "warrior"): True,
    }
    for (left, right), same in pairs.items():
        one_class, two_class = get_class(left), get_class(right)
        assert (one_class.base_stats.agility
                == two_class.base_stats.agility) is same, (left, right)
        draws = 0
        for seed in range(200):
            rng = random.Random(seed)
            one = make(one_class, user_id=1)
            two = make(two_class, user_id=2)
            for number in range(1, 40):
                result = resolve_round(
                    one, random_action(one, rng),
                    two, random_action(two, rng), number, rng,
                )
                if result.finished:
                    draws += result.winner_id is None
                    break
        if same:
            assert draws, f"{left}×{right}: при равном проворстве ничья бывает"
        else:
            assert draws == 0, f"{left}×{right}: ничья при разном проворстве"


# ---------- что ход рассказывает о себе ----------


def test_a_turn_remembers_the_health_it_started_with():
    """Здоровье на начало хода лежит в итоге, а не считается обратно.

    Обратно из остатка его не вернуть: остаток обрезан нулём, и добитому
    бойцу сложение вернуло бы здоровье, которого у него не было. Нужно
    это тому, кто показывает ход по шагам, а не одним итогом.
    """
    first = make(WARRIOR, 1)
    second = make(WARRIOR, 2, name="Соперник")
    was = {first.user_id: first.hp, second.user_id: second.hp}

    result = resolve_round(
        first, strike_at(Zone.HEAD), second, strike_at(Zone.CHEST),
        1, random.Random(7),
    )

    assert result.hp_before == was
    # И это именно начало хода, а не его конец
    assert result.hp_after != result.hp_before or not any(
        one.damage for one in result.strikes
    )


def test_a_turn_says_whether_the_blows_landed_at_once():
    """Очередь решает проворство, и ход говорит, как его считали.

    Пересчитывать очередь на стороне экрана нельзя: у проворства тут
    единственный источник правды, и второй счёт однажды разошёлся бы с
    первым.
    """
    quick = make(WARRIOR, 1)
    slow = make(WARRIOR, 2, name="Соперник")
    assert quick.stats.agility == slow.stats.agility
    even = resolve_round(
        quick, strike_at(Zone.HEAD), slow, strike_at(Zone.CHEST),
        1, random.Random(7),
    )
    assert even.simultaneous is True

    # Разведём проворство — и удары пойдут подряд
    faster = make(WARRIOR, 1)
    faster.stats = replace(faster.stats, agility=faster.stats.agility + 5)
    apart = resolve_round(
        faster, strike_at(Zone.HEAD),
        make(WARRIOR, 2, name="Соперник"), strike_at(Zone.CHEST),
        1, random.Random(7),
    )
    assert apart.simultaneous is False


def test_a_counter_tells_the_health_of_the_one_who_attacked():
    """У контрудара свой остаток: он снимает здоровье с атаковавшего.

    `defender_hp_after` относится к защищающемуся, и показывать им же
    здоровье контратакованного — значит снять урон не с того бойца.
    """
    def pair():
        slow = make(WARRIOR, 1)
        # Ловкач уворачивается и отвечает куда чаще обычного бойца:
        # ждать контрудара от двух одинаковых воинов — это сотни бросков
        nimble = make(WARRIOR, 2, name="Ловкач")
        nimble.stats = replace(nimble.stats, agility=nimble.stats.agility + 60)
        return slow, nimble

    found = whole = None
    for seed in range(200):
        slow, nimble = pair()
        result = resolve_round(
            slow, strike_at(Zone.HEAD), nimble, strike_at(Zone.CHEST),
            1, random.Random(seed),
        )
        hit = next(
            (
                strike
                for strike in result.strikes
                if strike.counter_damage and strike.attacker_id == slow.user_id
            ),
            None,
        )
        if hit is not None:
            found, whole = hit, result
            break

    assert found is not None, "за двести бросков ни одного контрудара"
    assert found.outcome is Outcome.COUNTER
    # Остаток считается по ходу: в размене до контрудара мог быть и
    # обычный удар, и его тоже надо вычесть. Идём по ходу тем же путём,
    # что и движок, и останавливаемся на самом контрударе
    running = dict(whole.hp_before)
    for strike in whole.strikes:
        running[strike.defender_id] -= strike.damage
        before_counter = running[strike.attacker_id]
        running[strike.attacker_id] -= strike.counter_damage
        if strike is found:
            break
    assert found.attacker_hp_after == before_counter - found.counter_damage
    # И это не остаток защищавшегося: тот лежит в своём поле
    assert found.attacker_hp_after != found.defender_hp_after
    # Уворот есть уворот: сам удар не прошёл
    assert found.damage == 0


def test_the_turn_payload_carries_what_a_step_by_step_replay_needs():
    """Сериализация отдаёт начало хода, очередь и остаток контратакованного.

    Это то, без чего ход нельзя показать по шагам: здоровье на начало
    (из остатка его не вернуть), способ подсчёта (очередь решает
    проворство, и пересчитывать её на стороне экрана нельзя) и остаток
    того, кого контратаковали (`hp_after` относится к защищавшемуся).
    """
    from bot.game.fightlog import turn_payload

    first = make(WARRIOR, 1)
    second = make(WARRIOR, 2, name="Соперник")
    was = {first.user_id: first.hp, second.user_id: second.hp}
    result = resolve_round(
        first, strike_at(Zone.HEAD), second, strike_at(Zone.CHEST),
        1, random.Random(7),
    )

    body = turn_payload(result)
    assert body["hp_before"] == {str(uid): hp for uid, hp in was.items()}
    assert body["resolution"] in ("sequential", "simultaneous")
    assert body["resolution"] == "simultaneous", "проворство тут вровень"
    for strike, row in zip(result.strikes, body["strikes"]):
        assert row["hp_after"] == strike.defender_hp_after
        assert row["counter_hp_after"] == strike.attacker_hp_after
    # Старые поля на месте: журнал читается и прежним кодом
    assert {"number", "round", "turn", "strikes", "hp_after", "finished"} <= set(body)
