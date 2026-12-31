"""バトルファクトリー本体（src/factory/）のテスト：ポケモン生成・対戦前ヒント・挑戦の進行。"""
import random

import pytest

from agents.random_agent import RandomAgent
from factory import challenge as challenge_module
from factory import rules
from factory.battle_runner import FactoryBattleResult
from factory.challenge import FactoryChallenge
from factory.generation import (generate_opponent_team, generate_rental_candidates,
                                make_factory_pokemon, pick_opponent_trainers, rental_pool, round_pool)
from factory.hint import Hint, make_hint, most_common_type
from factory.state import FactoryState
from pokemon import Pokemon
from readpokemondata import load_nejiki_pool, load_pokemon_data, load_type_data


def pokemon_id_of(name):
    return next(i for i, entry in enumerate(load_pokemon_data()) if entry["name"] == name)


def type_id_of(name):
    return next(int(i) for i, type_name in load_type_data().items() if type_name == name)


def spec(name, indivisual_id=0, iv=0):
    return make_factory_pokemon(pokemon_id_of(name), indivisual_id, iv, random.Random(0))


def assert_clauses(team):
    assert len({pokemon.pokemon_id for pokemon in team}) == len(team)
    assert len({pokemon.item_id for pokemon in team}) == len(team)


# ---- FactoryPokemon ----

# 同じ FactoryPokemon から作った Pokemon は、何度作っても同じ個体（性別・特性・実数値）で、HP等は全快
def test_factory_pokemon_build_is_same_individual():
    pokemon = make_factory_pokemon(pokemon_id_of("リザードン"), 2, 16, random.Random(3))
    first, second = pokemon.build(), pokemon.build()
    first.current_status.current_hp = 1
    first.moves[0].current_pp = 0

    assert (second.gender, second.ability.id, second.status) == (first.gender, first.ability.id, first.status)
    assert second.current_status.current_hp == second.status.hp
    assert second.moves[0].current_pp == second.moves[0].pp
    assert (second.level, second.iv) == (rules.OPEN_LEVEL, 16)


def test_factory_pokemon_properties_follow_set_data():
    pokemon = spec("フシギバナ", 0)
    set_data = load_pokemon_data()[pokemon.pokemon_id]["indivisual"][0]
    assert pokemon.name == "フシギバナ"
    assert pokemon.item_id == set_data["item"]
    assert pokemon.move_ids == set_data["move"]
    assert pokemon.types == (type_id_of("くさ"), type_id_of("どく"))


# 種族が持てない特性を指定するのは誤り
def test_pokemon_rejects_ability_the_species_cannot_have():
    entry = load_pokemon_data()[0]
    other = next(ability for e in load_pokemon_data() for ability in e["ability"] if ability not in entry["ability"])
    with pytest.raises(ValueError):
        Pokemon(0, 0, ability_id=other)


# ---- レンタル候補 ----

@pytest.mark.parametrize("seed", range(10))
@pytest.mark.parametrize("round_number", [1, 3, 5, 9])
def test_rental_candidates_without_strong(seed, round_number):
    candidates = generate_rental_candidates(round_number, 0, random.Random(seed))

    assert len(candidates) == rules.RENTAL_CANDIDATE_COUNT
    assert_clauses(candidates)
    pool = set(rental_pool(round_number))
    for pokemon in candidates:
        assert (pokemon.pokemon_id, pokemon.indivisual_id) in pool
        assert pokemon.iv == rules.iv_for_round(round_number)
        assert pokemon.level == rules.OPEN_LEVEL


# 3周目開始時に累計14回なら、4周目相当（個体値12）が2体と、3周目相当（個体値8）が4体
@pytest.mark.parametrize("seed", range(10))
def test_rental_candidates_with_strong(seed):
    candidates = generate_rental_candidates(3, 14, random.Random(seed))

    assert_clauses(candidates)
    strong = [pokemon for pokemon in candidates if pokemon.iv == 12]
    normal = [pokemon for pokemon in candidates if pokemon.iv == 8]
    assert (len(strong), len(normal)) == (2, 4)
    assert all((pokemon.pokemon_id, pokemon.indivisual_id) in set(round_pool(4)) for pokemon in strong)
    assert all((pokemon.pokemon_id, pokemon.indivisual_id) in set(round_pool(3)) for pokemon in normal)


# 5〜7周目のレンタルには、相手と違って1・2番目のバリエーションが出ない。8周目以降は全部出る
def test_rental_pool_groups():
    entries = load_pokemon_data()

    def groups_of(pool):
        return {entries[pokemon_id]["indivisual"][indivisual_id]["group"] for pokemon_id, indivisual_id in pool}

    for round_number in (1, 2, 3, 4):
        assert rental_pool(round_number) == round_pool(round_number)
    for round_number in (5, 6, 7):
        assert groups_of(rental_pool(round_number)) == {6, 7, 8}
        assert groups_of(round_pool(round_number)) == {4, 5, 6, 7, 8}
    assert groups_of(rental_pool(8)) == groups_of(rental_pool(20)) == {4, 5, 6, 7, 8}


# 強いポケモンは後ろに作って5・6番目だけを入れ替えるので、1体ならどこにでも出るが、4体なら後ろに偏る
def test_strong_rental_positions():
    counts = [0] * 6
    for seed in range(3000):
        candidates = generate_rental_candidates(1, 7, random.Random(seed))
        (position,) = [index for index, pokemon in enumerate(candidates) if pokemon.iv == 4]
        counts[position] += 1
    assert min(counts) > 0
    # 4体なら、最初の2か所に強いポケモンが来るのは、5・6番目との入れ替えのときだけ
    strong_at_front = sum(generate_rental_candidates(1, 28, random.Random(seed))[0].iv == 4 for seed in range(600))
    strong_at_third = sum(generate_rental_candidates(1, 28, random.Random(seed))[2].iv == 4 for seed in range(600))
    assert strong_at_front < 300 < strong_at_third


# 伝説は5周目以降のプールにしかいない（4周目までのレンタルには出ない）
def test_legendaries_only_from_round_5():
    for round_number in range(1, 5):
        assert not any(load_pokemon_data()[pokemon_id]["legendary"] for pokemon_id, _ in round_pool(round_number))
    assert any(load_pokemon_data()[pokemon_id]["legendary"] for pokemon_id, _ in round_pool(5))


# 1〜4周目のプールは、その周のバリエーションだけ
@pytest.mark.parametrize("round_number", [1, 2, 3, 4])
def test_round_pool_uses_variation_of_round(round_number):
    entries = load_pokemon_data()
    variations = {entries[pokemon_id]["indivisual"][indivisual_id]["variation"]
                  for pokemon_id, indivisual_id in round_pool(round_number)}
    assert variations == {round_number}


# ---- 相手のチーム ----

def player_team_for_test():
    return [spec("リザードン"), spec("カメックス"), spec("フシギバナ")]


# 相手のチームには、プレイヤーと同じ種族・同じ持ち物が出ない
@pytest.mark.parametrize("seed", range(20))
def test_opponent_team_excludes_player_species_and_items(seed):
    player = player_team_for_test()
    team = generate_opponent_team(170, player, random.Random(seed))

    assert len(team) == rules.TEAM_SIZE
    assert_clauses(team)
    assert not {pokemon.pokemon_id for pokemon in team} & {pokemon.pokemon_id for pokemon in player}
    assert not {pokemon.item_id for pokemon in team} & {pokemon.item_id for pokemon in player}


# チーム全員が、トレーナーの番号で決まる周の構成・個体値になる
@pytest.mark.parametrize("trainer, source_round, iv", [
    (0, 1, 0), (99, 1, 0), (100, 2, 4), (139, 3, 8), (160, 5, 16), (199, 6, 20), (200, 7, 24), (219, 7, 24), (220, 8, 31),
])
def test_opponent_team_follows_trainer(trainer, source_round, iv):
    team = generate_opponent_team(trainer, player_team_for_test(), random.Random(trainer))
    assert {pokemon.source_round for pokemon in team} == {source_round}
    assert {pokemon.iv for pokemon in team} == {iv}
    assert all((pokemon.pokemon_id, pokemon.indivisual_id) in set(round_pool(source_round)) for pokemon in team)


# 周の7人は重ならず、それぞれの戦の範囲から選ばれる。21・49戦目はネジキ
@pytest.mark.parametrize("round_number", range(1, 11))
def test_pick_opponent_trainers(round_number):
    for seed in range(20):
        trainers = pick_opponent_trainers(round_number, random.Random(seed))
        assert len(set(trainers)) == len(trainers) == rules.BATTLES_PER_ROUND
        for battle_in_round, trainer in enumerate(trainers, 1):
            if battle_in_round == 7 and round_number in (3, 7):
                assert trainer == {3: "silver", 7: "gold"}[round_number]
            else:
                assert trainer in rules.opponent_trainer_ids(round_number, battle_in_round)


# ネジキ戦：21戦目は銀（バリエーション1・伝説なし・個体値12）、49戦目は金（バリエーション4＋伝説・個体値31）
@pytest.mark.parametrize("seed", range(10))
def test_nejiki_teams(seed):
    rng = random.Random(seed)
    silver = generate_opponent_team("silver", player_team_for_test(), rng)
    gold = generate_opponent_team("gold", player_team_for_test(), rng)

    assert {pokemon.iv for pokemon in silver} == {12}
    assert {pokemon.source_round for pokemon in silver} == {"silver"}
    assert all((pokemon.pokemon_id, pokemon.indivisual_id) in set(load_nejiki_pool("silver")) for pokemon in silver)
    assert not any(pokemon.is_legendary for pokemon in silver)
    assert {pokemon.iv for pokemon in gold} == {31}
    assert all((pokemon.pokemon_id, pokemon.indivisual_id) in set(load_nejiki_pool("gold")) for pokemon in gold)
    assert_clauses(silver)
    assert_clauses(gold)


# プラチナの一部の版のバグ：21戦目だけ、セットが49戦目用のプールになる。個体値は変わらない
def test_nejiki_bug():
    def sets_of(trainer, nejiki_bug):
        sets, ivs = set(), set()
        for seed in range(200):
            team = generate_opponent_team(trainer, player_team_for_test(), random.Random(seed), nejiki_bug)
            sets |= {(pokemon.pokemon_id, pokemon.indivisual_id) for pokemon in team}
            ivs |= {pokemon.iv for pokemon in team}
        return sets, ivs

    silver, gold = set(load_nejiki_pool("silver")), set(load_nejiki_pool("gold"))
    assert not silver & gold
    sets, ivs = sets_of("silver", False)
    assert sets <= silver and ivs == {12}
    sets, ivs = sets_of("silver", True)
    assert sets <= gold and ivs == {12}
    assert sets_of("gold", True) == sets_of("gold", False)
    # ネジキ以外の相手は変わらない
    assert sets_of(150, True) == sets_of(150, False)


# 挑戦にオプションを渡すと、21戦目の相手だけが変わる
@pytest.mark.parametrize("nejiki_bug, kind", [(False, "silver"), (True, "gold")])
def test_challenge_nejiki_bug_option(monkeypatch, nejiki_bug, kind):
    opponents = rig_battles(monkeypatch)
    FactoryChallenge(ScriptedAgent(), random.Random(0), nejiki_bug=nejiki_bug).play_challenge(max_battles=21)
    context, team = opponents[-1]
    assert context.battle_number == 21
    assert {(pokemon.pokemon_id, pokemon.indivisual_id) for pokemon in team} <= set(load_nejiki_pool(kind))


# ---- 対戦前ヒント ----

def test_hint_contents_by_round():
    team = [spec("リザードン"), spec("カメックス"), spec("フシギバナ")]
    ids = tuple(pokemon.pokemon_id for pokemon in team)
    first_move = team[0].move_ids[0]

    assert make_hint(1, team) == Hint(rules.HINT_ALL_NAMES, pokemon_ids=ids)
    assert make_hint(2, team) == Hint(rules.HINT_FIRST_TWO_NAMES, pokemon_ids=ids[:2])
    assert make_hint(3, team) == Hint(rules.HINT_LEAD_NAME_AND_MOVE, pokemon_ids=ids[:1], move_id=first_move)
    assert make_hint(4, team) == Hint(rules.HINT_LEAD_MOVE, move_id=first_move)
    assert make_hint(5, team).kind == rules.HINT_MOST_COMMON_TYPE
    assert make_hint(5, team).pokemon_ids is None and make_hint(5, team).move_id is None


# 最も多いタイプ：数が多い方を優先する
def test_most_common_type_by_count():
    # カメックス（みず）・ラプラス（みず/こおり）・リザードン（ほのお/ひこう） → みず2
    team = [spec("リザードン"), spec("カメックス"), spec("ラプラス")]
    assert most_common_type(team) == type_id_of("みず")


# 最も多いタイプ：同数なら第4世代の内部番号が小さい方（ノーマル→かくとう→ひこう→どく→…）
def test_most_common_type_tie_breaks_by_internal_order():
    # くさ・どく が2体ずつ → data/type.jsonの順ではなく、内部番号の小さい どく
    assert most_common_type([spec("フシギバナ"), spec("ウツボット"), spec("カメックス")]) == type_id_of("どく")
    # ほのお・ひこう が2体ずつ → ひこう
    assert most_common_type([spec("リザードン"), spec("ファイヤー"), spec("カメックス")]) == type_id_of("ひこう")


# どのタイプも1体ずつなら、本編では「いろいろなタイプ」という内容になり、タイプは分からない
def test_most_common_type_is_none_when_all_types_differ():
    team = [spec("カメックス"), spec("フシギバナ"), spec("リザードン")]
    assert most_common_type(team) is None
    assert make_hint(5, team) == Hint(rules.HINT_MOST_COMMON_TYPE, type_id=None)


# ---- 挑戦の進行 ----

# すべての判断を記録し、決まった選び方をする Agent（対戦中はランダム）
class ScriptedAgent(RandomAgent):
    def __init__(self, trade=None):
        super().__init__(random.Random(0))
        self.trade = trade
        self.rental_observations = []
        self.order_observations = []
        self.trade_observations = []

    def choose_rentals(self, observation):
        self.rental_observations.append(observation)
        return [0, 1, 2]

    def choose_order(self, observation):
        self.order_observations.append(observation)
        return [0, 1, 2]

    def choose_trade(self, observation):
        self.trade_observations.append(observation)
        return self.trade


# 対戦の結果を決めておく（outcomesを順に返し、尽きたら勝ち続ける）
def rig_battles(monkeypatch, outcomes=()):
    outcomes = list(outcomes)
    opponents = []

    def fake_battle(player_team, player_agent, opponent_team, context, hint, rng, opponent_agent=None):
        opponents.append((context, list(opponent_team)))
        won = outcomes.pop(0) if outcomes else True
        return FactoryBattleResult(won=won, is_draw=False, timed_out=False, turns=1, battle=None)

    monkeypatch.setattr(challenge_module, "run_factory_battle", fake_battle)
    return opponents


# 7戦ごとにレンタル、第1〜6戦の後に交換、周クリアでBP、21・49戦目でプリント
def test_challenge_progression(monkeypatch):
    opponents = rig_battles(monkeypatch)
    agent = ScriptedAgent()
    challenge = FactoryChallenge(agent, random.Random(0))

    result = challenge.play_challenge(max_battles=56)

    assert result.win_streak == 56 and not result.lost
    assert len(agent.rental_observations) == 8
    assert [observation.context.win_streak for observation in agent.rental_observations] == list(range(0, 56, 7))
    assert len(agent.trade_observations) == 8 * 6
    assert all(observation.context.battle_in_round != 1 for observation in agent.trade_observations)
    assert result.bp_earned == 5 + 5 + 20 + 5 + 7 + 7 + 20 + 9
    assert challenge.state.bp == result.bp_earned
    assert challenge.state.prints == {"silver": True, "gold": True}
    # 交換しないので、累計回数はレンタルの回数だけ
    assert challenge.state.rent_trade_count == 8

    nejiki = [(context.battle_number, team[0].source_round) for context, team in opponents if context.is_nejiki]
    assert nejiki == [(21, "silver"), (49, "gold")]


# 交換すると、自分の1体が直前の相手の1体に入れ替わり、累計回数が増える（強いポケモンの数に効く）
def test_trade_replaces_member_and_counts(monkeypatch):
    opponents = rig_battles(monkeypatch)
    agent = ScriptedAgent(trade=(1, 2))
    challenge = FactoryChallenge(agent, random.Random(0))

    result = challenge.play_challenge(max_battles=8)

    assert result.battles[0].trade == (1, 2)
    first_opponent = opponents[0][1]
    assert result.battles[1].player_team[1] == first_opponent[2]
    # 交換の観測には、相手の種族だけが入る
    assert agent.trade_observations[0].opponent_pokemon_ids == tuple(p.pokemon_id for p in first_opponent)
    # 1周目でレンタル1回＋交換6回＝7回なので、2周目のレンタル候補には強いポケモンが1体
    second_rental = agent.rental_observations[1]
    assert second_rental.context.rent_trade_count == 7
    assert sorted(pokemon.iv for pokemon in second_rental.candidates) == [4] * 5 + [8]


# 負けたら挑戦が終わり、連勝等は0に戻る（BP・プリントは残る）
def test_loss_resets_streak_but_keeps_bp(monkeypatch):
    rig_battles(monkeypatch, outcomes=[True] * 7 + [False])
    challenge = FactoryChallenge(ScriptedAgent(), random.Random(0))

    result = challenge.play_challenge()

    assert result.lost and result.win_streak == 7 and result.rounds_cleared == 1
    assert len(result.battles) == 8
    assert challenge.state.win_streak == 0 and challenge.state.rent_trade_count == 0
    assert challenge.state.player_team == []
    assert challenge.state.bp == 5


# 並び順は Agent が決め、ヒントは並び順を決める前に渡る
def test_order_is_applied_and_hint_is_given(monkeypatch):
    rig_battles(monkeypatch)

    class ReverseAgent(ScriptedAgent):
        def choose_order(self, observation):
            super().choose_order(observation)
            return [2, 1, 0]

    agent = ReverseAgent()
    challenge = FactoryChallenge(agent, random.Random(0))
    challenge.rent()
    rented = list(challenge.state.player_team)
    record = challenge.play_battle()

    assert record.player_team == rented[::-1]
    assert agent.order_observations[0].hint == record.hint
    assert record.hint.kind == rules.HINT_ALL_NAMES
    assert record.hint.pokemon_ids == tuple(pokemon.pokemon_id for pokemon in record.opponent_team)


# レンタル・交換を決める前に、次の相手のヒントが渡る。次の相手は、レンタル候補の6体や、
# 交換前の自分の3体・直前の相手の3体と、種族も持ち物も重ならない
def test_hint_and_opponent_are_decided_before_rental_and_trade(monkeypatch):
    opponents = rig_battles(monkeypatch)
    agent = ScriptedAgent(trade=(1, 2))
    challenge = FactoryChallenge(agent, random.Random(1))

    result = challenge.play_challenge(max_battles=70)

    def assert_no_overlap(team, others):
        assert not {pokemon.pokemon_id for pokemon in team} & {pokemon.pokemon_id for pokemon in others}
        assert not {pokemon.item_id for pokemon in team} & {pokemon.item_id for pokemon in others}

    rentals, trades = iter(agent.rental_observations), iter(agent.trade_observations)
    for index, record in enumerate(result.battles):
        observation = next(rentals) if record.battle_in_round == 1 else next(trades)
        assert observation.hint == record.hint
        assert observation.context.battle_number == record.battle_number
        if record.battle_in_round == 1:
            assert_no_overlap(record.opponent_team, observation.candidates)
        else:
            assert_no_overlap(record.opponent_team, observation.team)
            assert_no_overlap(record.opponent_team, opponents[index - 1][1])


@pytest.mark.parametrize("method, value", [
    ("choose_rentals", [0, 0, 1]), ("choose_rentals", [0, 1]), ("choose_rentals", [0, 1, 6]),
    ("choose_order", [0, 0, 1]), ("choose_trade", (3, 0)),
])
def test_invalid_decisions_raise(monkeypatch, method, value):
    rig_battles(monkeypatch)
    agent = ScriptedAgent()
    monkeypatch.setattr(agent, method, lambda observation: value)
    with pytest.raises(ValueError):
        FactoryChallenge(agent, random.Random(0)).play_challenge(max_battles=2)


# ---- 実際の対戦を含む挑戦 ----

def play(seed):
    challenge = FactoryChallenge(RandomAgent(random.Random(seed)), random.Random(seed))
    return challenge.play_challenge(max_battles=10)


def summary_of(result):
    return [(record.battle_number, record.won, record.turns, [(p.pokemon_id, p.indivisual_id, p.gender, p.ability_id)
                                                             for p in record.player_team + record.opponent_team])
            for record in result.battles]


# 同じシードなら、同じ挑戦になる
@pytest.mark.parametrize("seed", range(5))
def test_challenge_is_reproducible(seed):
    assert summary_of(play(seed)) == summary_of(play(seed))


def test_different_seeds_give_different_challenges():
    assert len({str(summary_of(play(seed))) for seed in range(5)}) > 1


# 実際に対戦し、勝てば次の対戦に進み、負けたら終わる
@pytest.mark.parametrize("seed", range(5))
def test_real_challenge_runs(seed):
    result = play(seed)
    assert all(record.won for record in result.battles[:-1])
    assert result.lost == (not result.battles[-1].won)
    assert result.win_streak == sum(record.won for record in result.battles)


def test_state_defaults():
    state = FactoryState()
    assert (state.round_number, state.battle_in_round, state.battle_number) == (1, 1, 1)
    assert state.prints == {"silver": False, "gold": False}
