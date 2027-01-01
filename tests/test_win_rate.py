"""今の勝率の見積もり（src/agents/win_rate.py）と、相手の3体のくじ（OpponentSampler）のテスト。"""
import dataclasses
import random

import pytest

from agents.greedy_agent import GreedyAgent
from agents.opponent_memory import OpponentMemory
from agents.set_inference import OpponentSampler, infer_opponent_sets
from agents.win_rate import WinRateEstimator, build_current_battle
from experiments.compare import make_context, make_teams
from factory import rules
from factory.battle_runner import AgentSide, run_factory_battle
from factory.hint import make_hint, most_common_type
from interface import cli
from test_greedy_agent import observe
from test_interface import scripted_input


# 貪欲法で戦いながら、行動を選ぶときの観測を check に渡す
class WatchingAgent(GreedyAgent):
    def __init__(self, rng, check):
        super().__init__(rng)
        self.memory = OpponentMemory()
        self.check = check

    def _remember_events(self, observation):
        super()._remember_events(observation)
        self.memory.see_events(observation.new_events)

    def choose_action(self, observation):
        action = super().choose_action(observation)
        self.check(observation, self.memory)
        return action


def watch_battles(round_number, seeds, check):
    context = make_context(round_number)
    for seed in seeds:
        rng = random.Random(seed)
        own, opponent = make_teams(round_number, rng)
        run_factory_battle(own, WatchingAgent(random.Random(seed), check), opponent, context,
                           make_hint(round_number, opponent), rng)


# 組み立てた仮の対戦をもう一度観測すると、元の観測と同じになる（写していないと決めたものを除く）
@pytest.mark.parametrize("round_number", [1, 5, 8])
def test_built_battle_looks_the_same(round_number):
    rng = random.Random(0)
    seen = set()

    def check(observation, memory):
        team = OpponentSampler.from_turn(observation).sample(rng)
        battle = build_current_battle(observation, team, memory, rng)
        side = AgentSide(None, 1, [view.pokemon for view in observation.own_team], observation.context, observation.hint)
        again = side.observe(battle, [])
        for name in ("turn", "own_active_index", "own_stages", "opponent_team_size", "opponent_active_index",
                     "opponent_stages", "own_side", "opponent_side", "weather", "trick_room_turns"):
            assert getattr(again, name) == getattr(observation, name), name
        assert again.own_team == observation.own_team
        for name in ("own_volatile", "opponent_volatile"):
            assert set(getattr(again, name)) == set(getattr(observation, name)) - {"disabled"}, name
        for view in observation.opponent_seen:
            pokemon = battle.trainer2.party[view.party_index]
            assert pokemon.pokemon_id == view.pokemon_id
            assert (pokemon.current_status.current_hp == 0) == view.is_fainted
            assert pokemon.current_status.visible_status_condition == view.status_condition
        # 場の相手のHPは、48段階の同じ目盛りになる
        assert again.opponent_active.hp_ratio == pytest.approx(observation.opponent_active.hp_ratio, abs=1 / 48 + 1e-9)
        assert again.opponent_active.types == observation.opponent_active.types
        seen.update(observation.own_volatile + observation.opponent_volatile)

    watch_battles(round_number, range(40), check)
    assert len(seen) >= 3  # 一時的な状態のある場面も通っている


# くじで決めた相手は、見えた情報・ヒントと矛盾せず、種族・持ち物が重ならない。セットの割合は推測した確率に合う
@pytest.mark.parametrize("round_number", [1, 5])
def test_sampler_respects_evidence(round_number):
    rng = random.Random(0)
    checked = []

    def check(observation, memory):
        if observation.turn != 3:
            return
        sampler = OpponentSampler.from_turn(observation)
        inferred = infer_opponent_sets(observation)
        counts = {}
        for _ in range(200):
            team = sampler.sample(rng)
            species = [pokemon.pokemon_id for pokemon in team] + [v.pokemon.pokemon_id for v in observation.own_team]
            assert len(set(species)) == 6
            items = [pokemon.item_id for pokemon in team] + [v.pokemon.item_id for v in observation.own_team]
            assert len(set(items)) == 6
            if observation.hint.kind == rules.HINT_MOST_COMMON_TYPE:
                assert most_common_type(team) == observation.hint.type_id
            for view in observation.opponent_seen:
                pokemon = team[view.party_index]
                assert pokemon.pokemon_id == view.pokemon_id
            # 場に出ていなくても、ヒントで種族が分かっている個体は推測に入っているので、全員を数える
            for party_index, pokemon in enumerate(team):
                key = (party_index, pokemon.indivisual_id, pokemon.iv)
                counts[key] = counts.get(key, 0) + 1
        # タイプのヒントは、推測には使わず、くじだけで使うので、割合は比べない
        if observation.hint.kind != rules.HINT_MOST_COMMON_TYPE:
            for party_index, hypotheses in inferred.items():
                for hypothesis in hypotheses:
                    share = counts.get((party_index, hypothesis.indivisual_id, hypothesis.iv), 0) / 200
                    assert share == pytest.approx(hypothesis.probability, abs=0.18)
        checked.append(observation)

    watch_battles(round_number, range(15), check)
    assert len(checked) >= 5


# 有利なほど見積もりが高い。同じ乱数なら同じ結果になり、観測は書き換えない
def test_estimate():
    observation = observe(["カビゴン", "ギャラドス", "ゲンガー"], "ハピナス")
    weak = dataclasses.replace(observation, own_team=tuple(
        dataclasses.replace(view, current_hp=1 if view.is_active else 0) for view in observation.own_team))
    before = repr(observation)
    good = WinRateEstimator(random.Random(0), 40).estimate(observation)
    assert good == WinRateEstimator(random.Random(0), 40).estimate(observation)
    bad = WinRateEstimator(random.Random(0), 40).estimate(weak)
    assert good.battles == bad.battles == 40
    assert good.rate > bad.rate + 0.3
    assert repr(observation) == before


# 助言を付けると、行動を選ぶたびに勝率が出る。付けなければ出ない。挑戦の中身は変わらない
def test_play_shows_win_rate():
    outputs = {}
    for advisor in (None, "greedy"):
        input_fn, _ = scripted_input()
        lines = outputs[advisor] = []
        cli.play(0, advisor, input_fn=input_fn, output_fn=lines.append)
    shown = [line for line in outputs["greedy"] if "今の勝率の見積もり" in line]
    assert shown and all("を2回試した" in line and "%" in line for line in shown)
    assert not any("今の勝率" in line for line in outputs[None])
    plain = [line for line in outputs["greedy"] if "助言" not in line and "今の勝率" not in line and "1ターンあたり" not in line]
    assert plain == outputs[None]
