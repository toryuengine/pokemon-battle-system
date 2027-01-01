"""レンタル・並び順・交換の評価（src/agents/team_evaluation.py・team_agent.py）のテスト。"""
import dataclasses
import random

import pytest

from agents.registry import make_agent
from agents.team_agent import TeamEvaluatingAgent
from agents.team_evaluation import UpcomingOpponents, compare_teams, race_candidates
from agents.set_inference import OpponentSampler
from experiments.compare import make_context, opponent_trainer_of
from factory import rules
from factory.challenge import FactoryChallenge
from factory.generation import generate_opponent_team, generate_rental_candidates
from factory.hint import make_hint
from factory.observation import FactoryContext, OrderObservation, RentalObservation
from interface.human_agent import HumanAgent


# テストを速くするため、試す対戦を減らした Agent
def quick_agent(seed=0):
    return TeamEvaluatingAgent(random.Random(seed), rental_battles=40, order_battles=6, trade_battles=20)


# ---- 候補の比べ方 ----

# 勝率の違う候補から、いちばん良いものを選ぶ。合計の回数は予算を超えず、良い候補ほど多く試す
def test_race_finds_best():
    rates = [0.3, 0.5, 0.9, 0.4, 0.6, 0.2, 0.5]
    calls = []

    def play(index, k):
        calls.append((index, k))
        return random.Random(f"{index}-{k}").random() < rates[index]

    results = race_candidates(len(rates), play, 420)
    assert results[0].index == 2
    assert sorted(result.index for result in results) == list(range(len(rates)))
    assert len(calls) == len(set(calls)) == sum(result.battles for result in results) <= 420
    assert results[0].battles == max(result.battles for result in results) > results[-1].battles
    # どの候補も、0番目の条件から順に試している
    for result in results:
        assert sorted(k for index, k in calls if index == result.index) == list(range(result.battles))


# 予算が少なくても、どの候補も1回は試す。同じ成績なら前の候補（交換では「交換しない」）を選ぶ
def test_race_with_small_budget():
    results = race_candidates(10, lambda index, k: True, 1)
    assert results[0].index == 0 and all(result.battles >= 1 for result in results)


# ---- 仮の相手 ----

def context_of(battle_number):
    win_streak = battle_number - 1
    return FactoryContext(rules.round_number_of(win_streak), rules.battle_in_round_of(win_streak), win_streak,
                          battle_number, 0, rules.nejiki_kind(battle_number) is not None)


# 次の相手はヒントに合い、分かっている種族・持ち物を持たない
@pytest.mark.parametrize("round_number", [1, 2, 3, 4, 5])
def test_next_opponent_matches_hint(round_number):
    rng = random.Random(round_number)
    for _ in range(5):
        candidates = generate_rental_candidates(round_number, 0, rng)
        real = generate_opponent_team(opponent_trainer_of(round_number), candidates, rng)
        hint = make_hint(round_number, real)
        species = [pokemon.pokemon_id for pokemon in candidates]
        items = [pokemon.item_id for pokemon in candidates]
        opponents = UpcomingOpponents(make_context(round_number), hint, species, items, next_share=1.0)
        for _ in range(10):
            _, team = opponents.sample(rng)
            assert not {pokemon.pokemon_id for pokemon in team} & set(species)
            assert not {pokemon.item_id for pokemon in team} & set(items)
            again = make_hint(round_number, team)
            # 4周目のヒントは先発の技だけで、どの種族か分からないので、くじには使っていない
            if hint.kind != rules.HINT_LEAD_MOVE:
                assert again == hint


# 先の相手は、その周の残りの対戦から選ぶ。21戦目ならネジキのセット・個体値になる
def test_later_opponents():
    rng = random.Random(0)
    opponents = UpcomingOpponents(context_of(19), None, (), (), next_share=0.0)
    numbers = set()
    for _ in range(40):
        context, team = opponents.sample(rng)
        numbers.add(context.battle_number)
        assert context.round_number == 3 and context.win_streak == context.battle_number - 1
        assert context.is_nejiki == (context.battle_number == 21)
        if context.is_nejiki:
            assert {pokemon.iv for pokemon in team} == {rules.NEJIKI_IV["silver"]}
    assert numbers == {20, 21}
    # 周の最後の対戦なら、次の相手しかいない
    last = UpcomingOpponents(context_of(21), None, (), (), next_share=0.0)
    assert last.sample(rng)[0].battle_number == 21


# ---- 判断 ----

# 明らかに強い3体（個体値31・5周目の構成）と、1周目の候補を比べれば、強いほうが勝つ
def test_compare_teams_prefers_strong_team():
    rng = random.Random(0)
    weak = generate_rental_candidates(1, 0, rng)[:3]
    strong = [dataclasses.replace(pokemon, iv=31) for pokemon in generate_rental_candidates(5, 0, rng)[:3]]
    opponents = UpcomingOpponents(make_context(5), None, (), (), next_share=1.0)
    results = compare_teams(2, lambda index, k: (weak, strong)[index], opponents, rng, 120)
    assert results[0].index == 1


# 同じ乱数なら同じ判断になる。選び方は FactoryChallenge の決まりに合い、交換も行う
def test_plays_challenge():
    def play():
        agent = quick_agent()
        return FactoryChallenge(agent, random.Random(3)).play_challenge(max_battles=6)

    result = play()
    again = play()
    assert [(r.won, r.trade, r.player_team) for r in result.battles] == \
        [(r.won, r.trade, r.player_team) for r in again.battles]
    assert any(record.trade is not None for record in result.battles)


# 交換でもらう個体の中身は、本物ではなく推測から作る。くじは、見えた技・種族と矛盾しない
def test_trade_uses_inferred_sets(monkeypatch):
    checked = []
    original = OpponentSampler.after_battle.__func__

    def watch(cls, observation, pokemon_ids, late_moves=(), excluded_items=()):
        sampler = original(cls, observation, pokemon_ids, late_moves, excluded_items)
        for k in range(10):
            team = sampler.sample(random.Random(k))
            assert tuple(pokemon.pokemon_id for pokemon in team) == tuple(pokemon_ids)
            for view in observation.opponent_seen:
                assert set(view.revealed_move_ids) <= set(team[view.party_index].move_ids)
            for party_index, move_id in late_moves:
                assert move_id in team[party_index].move_ids
        checked.append(len(late_moves))
        return sampler

    monkeypatch.setattr(OpponentSampler, "after_battle", classmethod(watch))
    for seed in range(3):
        FactoryChallenge(quick_agent(seed), random.Random(seed)).play_challenge(max_battles=5)
    assert len(checked) >= 5 and any(checked)


# 中断した挑戦を再開して、レンタルの記憶が無くても、並び順を選べる
def test_order_after_resume():
    rng = random.Random(0)
    team = generate_rental_candidates(2, 0, rng)[:3]
    opponent = generate_opponent_team(opponent_trainer_of(2), team, rng)
    observation = OrderObservation(make_context(2), tuple(team), make_hint(2, opponent))
    assert sorted(quick_agent().choose_order(observation)) == [0, 1, 2]


# ---- 助言として ----

# レンタルの助言に、勝率の高い候補が根拠として出る
def test_advice_shows_team_reasons():
    rng = random.Random(0)
    candidates = generate_rental_candidates(1, 0, rng)
    hint = make_hint(1, generate_opponent_team(0, candidates, rng))
    lines = []
    human = HumanAgent(lambda prompt: "1 2 3", lines.append, advisor=quick_agent(), advisor_name="greedy-team")
    human.choose_rentals(RentalObservation(make_context(1), tuple(candidates), hint))
    index = next(i for i, line in enumerate(lines) if "助言（greedy-team）" in line)
    chosen = [int(number) for number in lines[index].split(": ")[1].split()]
    assert lines[index + 1].startswith("    " + "・".join(candidates[number - 1].name for number in chosen))
    assert all("仮の相手への勝率" in line for line in lines[index + 1:index + 4])


def test_has_reason():
    agent = make_agent("greedy-team", random.Random(0))
    assert all(agent.has_reason(name) for name in ("rentals", "order", "action", "replacement", "trade"))
