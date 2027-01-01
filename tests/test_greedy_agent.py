"""貪欲法の Agent（src/agents/greedy_agent.py）と、ダメージの見積もり（src/agents/assumed_battle.py）のテスト。"""
import dataclasses
import random

import pytest

import battlelogic.battle as battle_module
from agents.assumed_battle import (build_assumed_battle, default_opponent_candidates, estimate_damage_ratios,
                                   opponent_ability_candidates)
from agents.greedy_agent import GreedyAgent
from agents.registry import make_agent
from factory.battle_runner import AgentSide, run_factory_battle
from factory.challenge import FactoryChallenge
from factory.generation import make_factory_pokemon
from factory.observation import MoveView, TurnAction, VisibleEvent
from interface.human_agent import HumanAgent
from readpokemondata import load_pokemon_data
from battlelogic.battle import Battle
from test_battle import ability_id_of, item_id_of, move_id_of
from test_factory_battle import CONTEXT, random_team


def pokemon_id_of(name):
    for pokemon_id, entry in enumerate(load_pokemon_data()):
        if entry["name"] == name:
            return pokemon_id
    raise ValueError(name)


# ownの1番目が場にいて、opponentが相手の場にいる、1ターン目の観測を作る。movesで場の個体の技を差し替える
def observe(own, opponent, moves=None, item="たべのこし", **changes):
    rng = random.Random(0)
    team = [make_factory_pokemon(pokemon_id_of(name), 0, 31, rng) for name in own]
    foes = [make_factory_pokemon(pokemon_id_of(opponent), 0, 31, rng)]
    side = AgentSide(None, 1, team, CONTEXT, None)
    battle = Battle(side.make_trainer(), AgentSide(None, 2, foes, CONTEXT, None).make_trainer(), rng=rng)
    # 相手の先発は、くり出した記録から見えるようになる
    battle.record_switch_in(battle.trainer2, "lead")
    battle.turn = 1
    observation = side.observe(battle, [])
    active = observation.own_team[0]
    if moves is not None:
        views = tuple(MoveView(slot, move_id_of(name), 5, 5) for slot, name in enumerate(moves))
        active = dataclasses.replace(active, moves=views, item_id=item_id_of(item) if item else None)
    actions = tuple(TurnAction.move(view.slot) for view in active.moves)
    return dataclasses.replace(observation, own_team=(active,) + observation.own_team[1:],
                               legal_actions=actions, **changes)


def choose(observation):
    agent = GreedyAgent(random.Random(0))
    return agent.choose_action(observation).index


# ---- 技の選び方 ----

@pytest.mark.parametrize("opponent, moves, expected", [
    ("ギャラドス", ["のしかかり", "10まんボルト", "じしん"], 1),  # 4倍弱点
    ("ゲンガー", ["ギガインパクト", "かみくだく", "じしん"], 1),  # ゴーストにノーマル、ふゆうにじめんは効かない
    ("カビゴン", ["つるぎのまい", "はたきおとす", "まもる"], 1),  # 弱くても攻撃技を選ぶ
    ("カビゴン", ["はかいこうせん", "のしかかり"], 1),  # 反動で動けないターンも数える
])
def test_chooses_largest_damage(opponent, moves, expected):
    assert choose(observe(["カビゴン"], opponent, moves)) == expected


# 倒しきれるなら、威力よりも命中率の高い技を選ぶ
def test_prefers_accurate_move_when_both_knock_out():
    observation = observe(["カビゴン"], "カビゴン", ["ばくれつパンチ", "かみくだく"])
    # 2回に1回しか当たらなくても、残りHPが多ければばくれつパンチ
    assert choose(observation) == 0
    foe = dataclasses.replace(observation.opponent_seen[0], hp_ratio=2 / 48)
    assert choose(dataclasses.replace(observation, opponent_seen=(foe,))) == 1


# どの技も効かなければ、選べる技からランダムに選ぶ
def test_random_when_nothing_works():
    observation = observe(["カビゴン"], "ゲンガー", ["のしかかり", "つるぎのまい"])
    choices = set()
    for seed in range(20):
        choices.add(GreedyAgent(random.Random(seed)).choose_action(observation).index)
    assert choices == {0, 1}


def test_struggle():
    observation = dataclasses.replace(observe(["カビゴン"], "ゲンガー"), legal_actions=(TurnAction.move(None),))
    assert choose(observation) is None


# 選べない技（かなしばり等）は、強くても選ばない
def test_only_legal_moves():
    observation = observe(["カビゴン"], "ギャラドス", ["のしかかり", "10まんボルト"])
    assert choose(dataclasses.replace(observation, legal_actions=(TurnAction.move(0),))) == 0


# ねこだましは、場に出て最初のターンだけ数える
def test_fake_out_only_on_first_turn():
    observation = observe(["カビゴン"], "カビゴン", ["ねこだまし", "のしかかり"])
    assert estimate_damage_ratios(observation, 0, turns_on_field=1)[0] > 0
    assert estimate_damage_ratios(observation, 0, turns_on_field=2)[0] == 0


# とっておきは、場に出てから他の技を全部使った後だけ。交代で出直すと忘れる
def test_last_resort_uses_memory():
    observation = observe(["カビゴン"], "カビゴン", ["とっておき", "のしかかり"])
    agent = GreedyAgent(random.Random(0))
    used = VisibleEvent(1, "move", "own", 0, {"move_id": move_id_of("のしかかり"), "is_original": True})
    assert agent.choose_action(observation).index == 1
    assert agent.choose_action(dataclasses.replace(observation, turn=2, new_events=(used,))).index == 0
    back = VisibleEvent(2, "switch_in", "own", 0, {"pokemon_id": 0, "reason": "faint"})
    assert agent.choose_action(dataclasses.replace(observation, turn=3, new_events=(back,))).index == 1


# ---- 交代先 ----

# 倒れた後は、今の相手にいちばんダメージを与えられる個体を出す
def test_replacement():
    observation = observe(["カビゴン", "ドサイドン", "ライチュウ"], "ギャラドス")
    actions = (TurnAction.switch(1), TurnAction.switch(2))
    observation = dataclasses.replace(observation, legal_actions=actions)
    ratios = [max(estimate_damage_ratios(observation, index).values()) for index in (1, 2)]
    expected = 1 if ratios[0] >= ratios[1] else 2
    agent = GreedyAgent(random.Random(0))
    assert agent.choose_replacement(observation, "faint") == expected
    # 相手も倒れていれば、次の相手が分からないので並び順のまま
    foe = dataclasses.replace(observation.opponent_seen[0], hp_ratio=0.0)
    assert agent.choose_replacement(dataclasses.replace(observation, opponent_seen=(foe,)), "faint") == 1


# ---- 見積もり ----

# 特性が分かっていなければ候補の平均、分かっていればその特性で見積もる
def test_unknown_ability_is_averaged():
    name = "シャワーズ"  # 特性はちょすいだけ
    assert opponent_ability_candidates(observe(["カビゴン"], name).opponent_active) == [ability_id_of("ちょすい")]
    assert estimate_damage_ratios(observe(["カビゴン"], name, ["なみのり"]), 0)[0] == 0

    for pokemon_id, entry in enumerate(load_pokemon_data()):
        if len(entry["ability"]) == 2 and ability_id_of("ちょすい") in entry["ability"]:
            break
    observation = observe(["カビゴン"], entry["name"], ["なみのり"])
    foe = observation.opponent_seen[0]
    ratios = []
    for ability_id in entry["ability"]:
        known = dataclasses.replace(foe, revealed_ability_id=ability_id)
        ratios.append(estimate_damage_ratios(dataclasses.replace(observation, opponent_seen=(known,)), 0)[0])
    assert 0 in ratios
    assert estimate_damage_ratios(observation, 0)[0] == pytest.approx(sum(ratios) / 2)


# 見積もりが、エンジンで実際に技を出したときの平均と合うか（急所は考えていないので、出ないようにして比べる）
@pytest.mark.parametrize("moves, changes", [
    (["のしかかり", "10まんボルト", "ストーンエッジ", "ボーンラッシュ"], {}),
    (["なみのり", "ウェザーボール", "かみなり", "ふぶき"], {"weather": "rain"}),
    (["きりふだ", "にぎりつぶす", "なげつける", "ふいうち"], {}),
])
def test_estimate_matches_engine(monkeypatch, moves, changes):
    monkeypatch.setattr(battle_module, "roll_critical", lambda *args, **kwargs: False)
    observation = observe(["カビゴン"], "カビゴン", moves, **changes)
    estimates = estimate_damage_ratios(observation, 0)
    candidates = default_opponent_candidates(observation)
    rng = random.Random(0)
    times = 600
    for slot in range(len(moves)):
        total = 0
        for index in range(times):
            battle = build_assumed_battle(observation, 0, candidates[index % len(candidates)])
            battle.rng = rng
            own, opponent = battle.pokemon1, battle.pokemon2
            total += battle.use_move(own, opponent, own.moves[slot])["damage"] / opponent.status.hp
        assert total > 0
        assert estimates[slot] == pytest.approx(total / times, rel=0.12)


# 相手のセットの番号・持ち物・努力値が違っても、見えている情報が同じなら見積もりは変わらない（覗き見していない）
def test_does_not_depend_on_hidden_set():
    results = set()
    for set_id in range(4):
        rng = random.Random(0)
        own = [make_factory_pokemon(pokemon_id_of("ギャラドス"), 0, 31, rng)]
        foe = [dataclasses.replace(make_factory_pokemon(pokemon_id_of("カビゴン"), set_id, 31, rng),
                                   ability_id=ability_id_of("めんえき"))]
        side = AgentSide(None, 1, own, CONTEXT, None)
        battle = Battle(side.make_trainer(), AgentSide(None, 2, foe, CONTEXT, None).make_trainer(), rng=rng)
        battle.record_switch_in(battle.trainer2, "lead")
        results.add(tuple(estimate_damage_ratios(side.observe(battle, []), 0).items()))
    assert len(results) == 1


# ---- 通しで動くか ----

# 見積もりは観測だけから行い、対戦の乱数にも影響しない。同じシードなら同じ結果になる
def test_challenge_is_reproducible():
    streaks = []
    for _ in range(2):
        challenge = FactoryChallenge(make_agent("greedy", random.Random(1)), random.Random(3))
        streaks.append([record.turns for record in challenge.play_challenge(max_battles=10).battles])
    assert streaks[0] == streaks[1]


# 技がランダムな Agent よりはっきり勝つ
def test_beats_random_moves():
    wins = 0
    for seed in range(60):
        rng = random.Random(seed)
        result = run_factory_battle(random_team(rng), GreedyAgent(random.Random(seed)), random_team(rng), CONTEXT, None,
                                    rng, opponent_agent=make_agent("random-noswitch", random.Random(-seed)))
        wins += result.won
    assert wins >= 42


# 助言として使うと、選んだ技の下に見積もりを大きい順に出す
def test_advice_shows_reasons():
    observation = observe(["カビゴン"], "ギャラドス", ["のしかかり", "10まんボルト"])
    lines = []
    human = HumanAgent(lambda prompt: "1", lines.append, advisor=GreedyAgent(random.Random(0)), advisor_name="greedy")
    human.choose_action(observation)
    index = next(i for i, line in enumerate(lines) if "助言（greedy）" in line)
    assert "10まんボルト" in lines[index]
    assert "10まんボルト: 1ターンあたり" in lines[index + 1] and "のしかかり" in lines[index + 2]


# 根拠があるのは、行動と交代先だけ。どの技も効かずランダムに選んだときは、行動にも根拠が無い
def test_has_reason():
    agent = GreedyAgent(random.Random(0))
    reasons = {name: agent.has_reason(name) for name in ("rentals", "order", "action", "replacement", "trade")}
    assert reasons == {"rentals": False, "order": False, "action": True, "replacement": True, "trade": False}
    agent.choose_action(observe(["カビゴン"], "ゲンガー", ["のしかかり", "ねむる"]))
    assert not agent.has_reason("action")
    agent.choose_action(observe(["カビゴン"], "ギャラドス", ["のしかかり", "ねむる"]))
    assert agent.has_reason("action")
