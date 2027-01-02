"""対戦中の探索（src/agents/search_agent.py）のテスト。"""
import dataclasses
import random

import pytest

from agents.registry import make_agent
from agents.imitation_agent import ImitationAgent
from agents.search_agent import ROLLOUT_IMITATION, FirstActionAgent, SearchAgent
from battlelogic.battle import Battle
from experiments.compare import make_context, make_teams
from factory.battle_runner import run_factory_battle
from factory.hint import make_hint
from factory.observation import TurnAction, VisibleEvent
from test_greedy_agent import observe


def search_agent(seed=0, battles=60):
    return SearchAgent(random.Random(seed), action_battles=battles, rental_battles=20, order_battles=3,
                       trade_battles=10)


def with_switches(observation):
    switches = []
    for view in observation.own_team:
        if not view.is_active and view.current_hp > 0:
            switches.append(TurnAction.switch(view.party_index))
    return dataclasses.replace(observation, legal_actions=observation.legal_actions + tuple(switches))


# ---- 行動の選び方 ----

# 最後の1体で、相手の最後の1体をどちらの技でも倒せるとき、自分も倒れる技（引き分け＝負け）を避ける
# 貪欲法は、ダメージの見積もりが同じなので、技の並びが前のだいばくはつを選ぶ
def test_avoids_losing_explosion():
    observation = observe(["カビゴン"], "ハピナス", ["だいばくはつ", "のしかかり"])
    weak = dataclasses.replace(observation.opponent_seen[0], hp_ratio=1 / 48)
    observation = dataclasses.replace(observation, opponent_seen=(weak,))
    assert make_agent("greedy", random.Random(0)).choose_action(observation) == TurnAction.move(0)
    assert search_agent().choose_action(observation) == TurnAction.move(1)


# 選べる行動が1つなら、試さずにそれを選ぶ。根拠は出さない
def test_single_action(monkeypatch):
    monkeypatch.setattr(SearchAgent, "_search", lambda *args: pytest.fail("試す必要は無い"))
    observation = observe(["カビゴン"], "ギャラドス", ["のしかかり"])
    agent = search_agent()
    assert agent.choose_action(observation) == TurnAction.move(0)


# 根拠は、勝率の高い順に、選べる行動の全部について出る。先頭が選んだ行動になる
def test_reasons():
    observation = with_switches(observe(["カビゴン", "ガブリアス"], "ゲンガー", ["のしかかり", "かみくだく"]))
    agent = search_agent()
    action = agent.choose_action(observation)
    lines = agent.explain_action()
    names = {TurnAction.move(0): "のしかかり", TurnAction.move(1): "かみくだく", TurnAction.switch(1): "ガブリアスに交代"}
    assert lines[0].startswith(names[action] + ": 仮の対戦での勝率")
    assert len(lines) == 3 and agent.has_reason("action")


# 技を出せず、わるあがきか交代しか選べないときも、試して選び、根拠を出せる
def test_struggle():
    observation = observe(["カビゴン", "ガブリアス"], "ゲンガー", ["のしかかり"])
    active = observation.own_team[0]
    empty = dataclasses.replace(active, moves=(dataclasses.replace(active.moves[0], current_pp=0),))
    observation = with_switches(dataclasses.replace(observation, own_team=(empty,) + observation.own_team[1:],
                                                    legal_actions=(TurnAction.move(None),)))
    agent = search_agent()
    assert agent.choose_action(observation) in observation.legal_actions
    assert sorted(line.split(":")[0] for line in agent.explain_action()) == ["わるあがき", "ガブリアスに交代"]


# 仮の対戦は、最初だけ決められた行動をして、その後は貪欲法に任せる。選べない行動なら、最初から貪欲法
def test_first_action_agent():
    observation = observe(["カビゴン"], "ギャラドス", ["のしかかり", "10まんボルト"])
    agent = FirstActionAgent(random.Random(0), TurnAction.move(0))
    assert [agent.choose_action(observation).index for _ in range(2)] == [0, 1]
    assert FirstActionAgent(random.Random(0), TurnAction.switch(2)).choose_action(observation).index == 1


# ---- とんぼがえり・バトンタッチの交代先 ----

def replacement_observation(events=()):
    observation = observe(["カビゴン", "ガブリアス", "ハピナス"], "ゲンガー", ["のしかかり"])
    actions = (TurnAction.switch(1), TurnAction.switch(2))
    return dataclasses.replace(observation, legal_actions=actions, new_events=observation.new_events + tuple(events))


# 交代先も試して選び、根拠を出す。相手がまだ行動していなければ、出てきた個体が相手の技を受けるところから、
# 行動し終えていれば、ターン終了時の処理から始める
@pytest.mark.parametrize("reason", ["u_turn", "baton_pass"])
@pytest.mark.parametrize("opponent_acted", [True, False])
def test_self_switch_replacement(monkeypatch, reason, opponent_acted):
    acted = []
    original = Battle.resume_self_switch

    def watch(battle, trainer, new_index, given_reason):
        assert given_reason == reason and trainer is battle.trainer1
        acted.append(not battle.will_still_act(battle.pokemon2))
        return original(battle, trainer, new_index, given_reason)

    monkeypatch.setattr(Battle, "resume_self_switch", watch)
    event = VisibleEvent(1, "move", "opponent", 0, {"move_id": 0, "is_original": True})
    observation = replacement_observation([event] if opponent_acted else [])
    agent = search_agent()
    assert agent.choose_replacement(observation, reason) in (1, 2)
    assert len(acted) >= 60 - 1 and set(acted) == {opponent_acted}
    assert sorted(line.split(":")[0] for line in agent.explain_action()) == ["ガブリアスに交代", "ハピナスに交代"]


# ---- 対戦全体 ----

# 本物の対戦・相手の本当のセットには触れず、観測と推測だけで仮の対戦を作る。倒れた後の交代先も試して選ぶ
# 同じ乱数なら同じ対戦になる
@pytest.mark.parametrize("round_number", [1, 5])
def test_plays_battles(monkeypatch, round_number):
    resolved = []
    original = Battle.resolve_faints

    def watch(battle):
        if battle.trainer1.replacement_policy is not None and \
                isinstance(battle.trainer1.replacement_policy.__self__.agent, FirstActionAgent):
            resolved.append(battle)
        return original(battle)

    monkeypatch.setattr(Battle, "resolve_faints", watch)
    context = make_context(round_number)

    def play(seed):
        own, opponent = make_teams(round_number, random.Random(seed))
        result = run_factory_battle(own, search_agent(seed, battles=12), opponent, context,
                                    make_hint(round_number, opponent), random.Random(seed))
        return result.won, result.turns, [(event.kind, event.turn) for event in result.battle.events]

    assert [play(seed) for seed in range(4)] == [play(seed) for seed in range(4)]
    assert resolved


# 仮の対戦で、決めた行動を選べないことは、ほとんど無い（観測から対戦を正しく組み立てられている）
def test_first_actions_are_legal(monkeypatch):
    counts = {True: 0, False: 0}
    original = FirstActionAgent._take_first_action

    def watch(agent, observation):
        had_action = agent._first_action is not None
        action = original(agent, observation)
        if had_action:
            counts[action is not None] += 1
        return action

    monkeypatch.setattr(FirstActionAgent, "_take_first_action", watch)
    for seed in range(12):
        own, opponent = make_teams(5, random.Random(seed))
        run_factory_battle(own, search_agent(seed, battles=6), opponent, make_context(5), make_hint(5, opponent),
                           random.Random(seed))
    assert counts[True] > 300 and counts[False] <= counts[True] * 0.01


# 最初の1手の後を、模倣学習の重みで進めることもできる。相手について覚えていることは写して使い、元は書き換えない
def test_imitation_rollout(monkeypatch):
    used = []
    original = ImitationAgent.choose_action

    def watch(agent, observation):
        used.append(agent)
        return original(agent, observation)

    monkeypatch.setattr(ImitationAgent, "choose_action", watch)
    observation = with_switches(observe(["カビゴン", "ガブリアス"], "ゲンガー", ["のしかかり", "かみくだく"]))
    agent = SearchAgent(random.Random(0), action_battles=12, rollout=ROLLOUT_IMITATION)
    agent._memory.excluded_items = [1]
    assert agent.choose_action(observation) in observation.legal_actions
    assert used and all(policy._memory.excluded_items == [1] for policy in used)
    # 自分の登場は、仮の対戦の経過にだけ出てくる
    assert "own" not in agent._memory.switched_in_turns
    assert all("own" in policy._memory.switched_in_turns for policy in used)
