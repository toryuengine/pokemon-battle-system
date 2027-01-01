"""相手のセット推測（src/agents/set_inference.py）と、それを使う Agent（src/agents/inferring_agent.py）のテスト。"""
import dataclasses
import random

import pytest

from agents.assumed_battle import OpponentCandidate, build_assumed_battle, estimate_damage_ratios
from agents.inferring_agent import InferringGreedyAgent
from agents.registry import make_agent
from agents.set_inference import (infer_opponent_sets, item_probabilities, source_prior, unseen_move_probabilities)
from factory import rules
from factory.challenge import FactoryChallenge
from factory.generation import generate_opponent_team, generate_rental_candidates, make_factory_pokemon
from factory.hint import make_hint
from factory.observation import FactoryContext, OpponentPokemonView, VisibleEvent
from factory.state import FactoryState
from readpokemondata import load_pokemon_data
from test_battle import item_id_of
from test_greedy_agent import observe, pokemon_id_of


def make_context(round_number, battle_in_round=1, is_nejiki=False):
    win_streak = (round_number - 1) * 7 + battle_in_round - 1
    return FactoryContext(round_number, battle_in_round, win_streak, win_streak + 1, 0, is_nejiki)


# 相手の手持ちのうち、場に出て見えた個体の情報。movesは見えた技の数（セットの並びの前から）
def view_of(party_index, pokemon, moves=0, item=False):
    return OpponentPokemonView(party_index, pokemon.pokemon_id, pokemon.types, 1.0, None,
                               tuple(pokemon.move_ids[:moves]), pokemon.item_id if item else None, party_index == 0)


# 相手のteamのうち、viewsだけが見えている観測
def observation_of(round_number, team, views, battle_in_round=1, **changes):
    base = observe(["カビゴン"], "ハピナス")
    return dataclasses.replace(base, context=make_context(round_number, battle_in_round),
                               hint=make_hint(round_number, team), opponent_seen=tuple(views), **changes)


def set_probabilities(hypotheses):
    result = {}
    for hypothesis in hypotheses:
        result[hypothesis.indivisual_id] = result.get(hypothesis.indivisual_id, 0) + hypothesis.probability
    return result


# ---- 事前確率 ----

def test_source_prior():
    assert source_prior(make_context(1)) == {1: 1.0}
    assert source_prior(make_context(1, 7)) == {2: 1.0}
    assert source_prior(make_context(3, 2)) == {2: 20 / 39, 3: 19 / 39}
    assert source_prior(make_context(4, 7)) == {5: 1.0}
    assert source_prior(make_context(9, 7)) == {7: 20 / 99, 8: 79 / 99}
    assert source_prior(make_context(3, 7, is_nejiki=True)) == {"silver": 1.0}


# ---- 推測 ----

# 1周目は、種族が分かればセットが1つに決まる。まだ場に出ていない個体も、ヒントの名前から分かる
def test_first_round_is_certain():
    team = generate_opponent_team(0, [], random.Random(3))
    result = infer_opponent_sets(observation_of(1, team, [view_of(0, team[0])]))
    assert sorted(result) == [0, 1, 2]
    for party_index, pokemon in enumerate(team):
        (hypothesis,) = result[party_index]
        assert (hypothesis.indivisual_id, hypothesis.iv, hypothesis.probability) == (pokemon.indivisual_id, 0, 1)


# 2周目は、1周目・2周目のどちらの構成か分からない。1体のセットが分かれば、3体とも決まる（同じトレーナーの手持ちなので）
def test_sets_are_linked_through_trainer():
    team = generate_opponent_team(100, [], random.Random(2))
    views = [view_of(0, team[0]), view_of(1, team[1])]
    before = infer_opponent_sets(observation_of(2, team, views))
    assert len(before[0]) == len(before[1]) == 2
    views[1] = view_of(1, team[1], moves=4)
    after = infer_opponent_sets(observation_of(2, team, views))
    assert len(after[0]) == 1
    assert after[0][0].indivisual_id == team[0].indivisual_id and after[0][0].iv == rules.iv_for_round(2)


# 見えた技・持ち物・先発の1番目の技のヒント・自分の持ち物・除く持ち物で絞れる
def test_evidence_narrows_sets():
    sets = load_pokemon_data()[pokemon_id_of("フシギバナ")]["indivisual"]
    venusaur = make_factory_pokemon(pokemon_id_of("フシギバナ"), 1, 31, random.Random(0))
    everyone = infer_opponent_sets(observation_of(6, [venusaur], [view_of(0, venusaur)]))
    assert set(set_probabilities(everyone[0])) == {0, 1, 2, 3}

    shared = [index for index, entry in enumerate(sets) if venusaur.move_ids[0] in entry["move"]]
    by_move = infer_opponent_sets(observation_of(6, [venusaur], [view_of(0, venusaur, moves=1)]))
    assert sorted(set_probabilities(by_move[0])) == shared
    by_item = infer_opponent_sets(observation_of(6, [venusaur], [view_of(0, venusaur, item=True)]))
    assert list(set_probabilities(by_item[0])) == [1]
    by_exclusion = infer_opponent_sets(observation_of(6, [venusaur], [view_of(0, venusaur)]),
                                       [sets[0]["item"], sets[2]["item"]])
    assert sorted(set_probabilities(by_exclusion[0])) == [1, 3]

    # 4周目のヒントは、先発の1番目の技。3・4周目の構成のうち、その技が先頭のものだけになる
    lead = make_factory_pokemon(pokemon_id_of("フシギバナ"), 3, 12, random.Random(0))
    by_hint = infer_opponent_sets(observation_of(4, [lead], [view_of(0, lead)]))
    assert list(set_probabilities(by_hint[0])) == [3]


# 付けた確率は、本当の割合と合う：原作どおりに作った相手を何度も推測し、確率の平均と当たった割合を比べる
@pytest.mark.parametrize("round_number", [2, 5, 6, 8])
def test_probabilities_are_calibrated(round_number):
    rng = random.Random(round_number)
    low, high = [], []
    for _ in range(1500):
        own = generate_rental_candidates(round_number, 0, rng)
        trainer = rng.choice(rules.opponent_trainer_ids(round_number, 1))
        team = generate_opponent_team(trainer, own, rng)
        views = [view_of(index, team[index], moves=rng.choice((0, 1))) for index in range(2)]
        observation = observation_of(round_number, team, views, own_team=())
        for index, hypotheses in infer_opponent_sets(observation, [pokemon.item_id for pokemon in own]).items():
            assert sum(hypothesis.probability for hypothesis in hypotheses) == pytest.approx(1)
            for hypothesis in hypotheses:
                is_true = (hypothesis.indivisual_id, hypothesis.iv) == (team[index].indivisual_id, team[index].iv)
                (low if hypothesis.probability < 0.5 else high).append((hypothesis.probability, is_true))
    for pairs in (low, high):
        if len(pairs) < 500:
            continue
        predicted = sum(probability for probability, _ in pairs) / len(pairs)
        actual = sum(is_true for _, is_true in pairs) / len(pairs)
        assert actual == pytest.approx(predicted, abs=0.04)


# 説明できる仮説が無い（ネジキのバグで、銀のネジキが伝説を出した）・出どころが分からない（相手の側にいて、ヒントが無い）
# ときは、見えた情報と矛盾しないセットを同じ確率にする
def test_fallback_without_source():
    legend = next(index for index, entry in enumerate(load_pokemon_data()) if entry["legendary"])
    pokemon = make_factory_pokemon(legend, 2, 12, random.Random(0))
    observation = dataclasses.replace(observation_of(3, [pokemon], [view_of(0, pokemon)]),
                                      context=make_context(3, 7, is_nejiki=True),
                                      hint=make_hint(1, [pokemon]))
    assert set_probabilities(infer_opponent_sets(observation)[0]) == {0: 0.25, 1: 0.25, 2: 0.25, 3: 0.25}

    observation = dataclasses.replace(observation_of(1, [pokemon], [view_of(0, pokemon, item=True)]), hint=None)
    assert set_probabilities(infer_opponent_sets(observation)[0]) == {2: 1.0}


def test_summaries():
    pokemon = make_factory_pokemon(pokemon_id_of("フシギバナ"), 1, 31, random.Random(0))
    sets = load_pokemon_data()[pokemon.pokemon_id]["indivisual"]
    hypotheses = infer_opponent_sets(observation_of(6, [pokemon], [view_of(0, pokemon)]))[0]
    items = dict(item_probabilities(pokemon.pokemon_id, hypotheses))
    assert items == pytest.approx({entry["item"]: set_probabilities(hypotheses)[index]
                                   for index, entry in enumerate(sets)})
    # 見た技は出さない。残りの確率の合計は、まだ見ていない技の数（4つ−見た1つ）になる
    hypotheses = infer_opponent_sets(observation_of(6, [pokemon], [view_of(0, pokemon, moves=1)]))[0]
    moves = dict(unseen_move_probabilities(pokemon.pokemon_id, hypotheses, pokemon.move_ids[:1]))
    assert pokemon.move_ids[0] not in moves and sum(moves.values()) == pytest.approx(3)


# ---- 候補ごとの見積もり ----

# 候補にセットを渡すと、実数値・持ち物がそのセットのものになる（個体値も候補のもの）
def test_candidate_uses_real_set():
    observation = observe(["カビゴン"], "フシギバナ", ["のしかかり"])
    actual = make_factory_pokemon(pokemon_id_of("フシギバナ"), 2, 16, random.Random(0)).build()
    candidate = OpponentCandidate(1.0, actual.ability.id, 16, 2, actual.item.id)
    opponent = build_assumed_battle(observation, 0, candidate).pokemon2
    assert opponent.status == actual.status and opponent.item.id == actual.item.id


# 半減実を持つ相手には、弱点の技の見積もりが半分になる
def test_resist_berry_halves_estimate():
    observation = observe(["カビゴン"], "フシギバナ", ["れいとうビーム"])
    item_id = item_id_of("ヤチェのみ")
    ability_id = load_pokemon_data()[pokemon_id_of("フシギバナ")]["ability"][0]
    estimates = []
    for item in (None, item_id):
        candidates = [OpponentCandidate(1.0, ability_id, 31, 1, item)]
        estimates.append(estimate_damage_ratios(observation, 0, candidates=candidates)[0])
    assert estimates[1] == pytest.approx(estimates[0] / 2, rel=0.05)


# ---- Agent ----

# 消費・はたきおとす等で変わった持ち物は、元のセットの持ち物ではなく、今の持ち物で計算する
def test_agent_tracks_changed_item():
    pokemon = make_factory_pokemon(pokemon_id_of("フシギバナ"), 1, 31, random.Random(0))
    event = VisibleEvent(1, "item", "opponent", 0, {"before": pokemon.item_id, "after": None})
    observation = observation_of(6, [pokemon], [view_of(0, pokemon, item=True)], new_events=(event,))
    agent = InferringGreedyAgent(random.Random(0))
    agent.choose_action(observation)
    assert {candidate.item_id for candidate in agent._opponent_candidates(observation)} == {None}
    assert {candidate.indivisual_id for candidate in agent._opponent_candidates(observation)} == {1}


def test_agent_explains_candidates():
    agent = make_agent("greedy-infer", random.Random(0))
    assert list(agent.explain_action()) == []
    pokemon = make_factory_pokemon(pokemon_id_of("フシギバナ"), 1, 31, random.Random(0))
    agent.choose_action(observation_of(6, [pokemon], [view_of(0, pokemon)]))
    text = "\n".join(agent.explain_action())
    assert "フシギバナの持ち物の候補: " in text and "フシギバナのまだ見ていない技の候補: " in text


# どの周でも・ネジキのバグがあっても・相手の側でも、エラー無しで戦える。同じシードなら同じ結果になる
@pytest.mark.parametrize("round_number", [1, 3, 5, 8])
def test_agent_plays(round_number):
    results = []
    for _ in range(2):
        # 周の最後の対戦（3周目はネジキ戦）から始める
        team = generate_rental_candidates(round_number, 0, random.Random(0))[:3]
        state = FactoryState(win_streak=round_number * 7 - 1, player_team=team)
        challenge = FactoryChallenge(make_agent("greedy-infer", random.Random(1)), random.Random(round_number), state,
                                     opponent_agent=make_agent("greedy-infer", random.Random(2)), nejiki_bug=True)
        result = challenge.play_challenge(5)
        results.append([(record.won, record.turns) for record in result.battles])
    assert results[0] == results[1]
