"""模倣学習（src/agents/action_features.py・imitation_agent.py、src/experiments/train_imitation.py）のテスト。"""
import dataclasses
import json
import random

import pytest

from agents.action_features import SituationReader
from agents.imitation_agent import ImitationAgent, choice_probabilities, load_weights
from agents.opponent_memory import OpponentMemory
from experiments import train_imitation
from experiments.compare import make_context, make_teams
from factory.battle_runner import run_factory_battle
from factory.hint import make_hint
from factory.observation import TurnAction
from test_greedy_agent import observe


def features_of(observation, action):
    return SituationReader(observation, OpponentMemory()).features(action)


def with_switch(observation, index=1):
    return dataclasses.replace(observation, legal_actions=observation.legal_actions + (TurnAction.switch(index),))


# ---- 特徴 ----

# 攻撃技：効く技ほどダメージの特徴が大きく、効かない技は「効かない」になる
def test_attack_features():
    observation = observe(["カビゴン"], "ゲンガー", ["のしかかり", "かみくだく"])
    useless, effective = [features_of(observation, TurnAction.move(slot)) for slot in (0, 1)]
    assert useless["攻撃: 効かない"] == 1 and "攻撃: ダメージ" not in useless
    assert effective["攻撃: ダメージ"] > 0.3 and effective["攻撃: いちばんの技"] == 1


# 残りHPが少ない相手は「倒せる」。命中率の分だけ小さくなる
def test_knock_out_feature():
    observation = observe(["カビゴン"], "カビゴン", ["ばくれつパンチ", "かみくだく"])
    weak = dataclasses.replace(observation.opponent_seen[0], hp_ratio=1 / 48)
    observation = dataclasses.replace(observation, opponent_seen=(weak,))
    assert features_of(observation, TurnAction.move(0))["攻撃: 倒せる"] == pytest.approx(0.5)
    assert features_of(observation, TurnAction.move(1))["攻撃: 倒せる"] == pytest.approx(1.0)


# 補助技：何をする技かの特徴が付く。もう効かないと分かっていれば「効かない」だけになる
def test_status_move_features():
    observation = observe(["カビゴン"], "ハピナス", ["でんじは", "つるぎのまい"])
    assert features_of(observation, TurnAction.move(0))["補助: まひ"] == 1
    assert features_of(observation, TurnAction.move(1))["補助: 攻撃を上げる"] == 1
    paralyzed = dataclasses.replace(observation.opponent_seen[0], status_condition="paralysis")
    observation = dataclasses.replace(observation, opponent_seen=(paralyzed,))
    assert set(features_of(observation, TurnAction.move(0))) == {"補助: 共通", "補助: 効かない"}


# 交代：相性の良い個体ほど、受けるダメージが小さい
def test_switch_features():
    observation = observe(["カビゴン", "ゲンガー", "ハガネール"], "ケッキング", ["のしかかり"])
    ghost, steel = [features_of(observation, TurnAction.switch(index)) for index in (1, 2)]
    assert ghost["交代先: HP"] == steel["交代先: HP"] == 1
    assert ghost["今の個体: HP"] == 1
    assert steel["交代先: 受けるダメージ"] < features_of(observation, TurnAction.switch(1)).get("今の個体: 受けるダメージ")


# 相手が倒れていて次が分からなくても、特徴を出せる
def test_features_without_opponent():
    observation = observe(["カビゴン", "ゲンガー"], "ハピナス", ["のしかかり"])
    fainted = dataclasses.replace(observation.opponent_seen[0], hp_ratio=0.0)
    observation = dataclasses.replace(observation, opponent_seen=(fainted,))
    assert features_of(observation, TurnAction.switch(1))["交代先: HP"] == 1


# ---- 学習 ----

def record(rates, options, battle="0-0"):
    return {"decision": "action", "options": options, "rates": rates, "chosen": rates.index(max(rates)),
            "battle": battle, "condition": 1}


# 手本の勝率の高い行動の特徴に、正の重みが付く。無関係な特徴の重みは小さい
def test_fit_finds_useful_feature():
    rng = random.Random(0)
    records = []
    for _ in range(200):
        options, rates = [], []
        for _ in range(3):
            good, noise = rng.random(), rng.random()
            options.append({"良い": good, "無関係": noise})
            rates.append(good)
        records.append(record(rates, options))
    weights = train_imitation.fit_weights(records, steps=100)
    assert weights["良い"] > 3 and abs(weights["無関係"]) < 0.5
    agreement, loss = train_imitation.measure_fit(records, weights)
    assert agreement > 0.9 and loss < 0.02
    assert train_imitation.measure_fit(records, None)[0] < 0.5


# 勝率が同じ行動は、手本の割合も同じになる
def test_target_shares():
    shares = train_imitation.target_shares([0.6, 0.6, 0.1], 0.05)
    assert shares[0] == shares[1] == pytest.approx(0.5, abs=0.001) and sum(shares) == pytest.approx(1)


# 同じ対戦の場面が、学習と検証の両方に入らない。どの条件も両方に入る
def test_split_by_battle():
    records = []
    for index in range(80):
        for _ in range(2):
            records.append({"battle": f"0-{index}", "condition": train_imitation.CONDITIONS[index % 8]})
    training, validation = train_imitation.split_records(records)
    assert not {r["battle"] for r in training} & {r["battle"] for r in validation}
    assert len(validation) == len(records) // train_imitation.VALIDATION_EVERY
    assert {r["condition"] for r in validation} == set(train_imitation.CONDITIONS)


# 手本を集めて学習するまでを、コマンドのとおりに動かす
@pytest.mark.parametrize("actor", ["search", "imitation"])
def test_collect_and_fit(tmp_path, monkeypatch, actor):
    monkeypatch.setattr(train_imitation.RecordingAgent, "__init__", _small_init)
    data, out = tmp_path / "data.jsonl", tmp_path / "weights.json"
    for argv in (["collect", "--battles", "9", "--parts", "8", "--actor", actor, "--out", str(data)],
                 ["fit", str(data), "--steps", "3", "--out", str(out)]):
        monkeypatch.setattr("sys.argv", ["train_imitation"] + argv)
        if argv[0] == "collect":
            train_imitation.main()
            records = train_imitation.load_records([str(data)])
            # 0番と8番の対戦。0番は検証、8番は学習に入る
            assert {r["battle"] for r in records} == {"0-0", "0-8"}
            # 学習・検証の両方に、倒れた後の交代の手本が要る（少ない対戦では片方に無いことがあるので足す）
            extra = [dict(r, battle=battle, decision=decision) for r in records[:1] for battle in ("0-0", "0-8")
                     for decision in ("action", "replacement")]
            with open(data, "a", encoding="utf-8") as file:
                for entry in extra:
                    file.write(json.dumps(entry) + "\n")
        else:
            train_imitation.main()
    assert set(json.loads(out.read_text(encoding="utf-8"))["weights"]) == {"action", "replacement"}


_original_init = train_imitation.RecordingAgent.__init__


def _small_init(agent, rng, weights=None):
    _original_init(agent, rng, weights, trials=2)


# 手本を集めるときは、どの行動も同じ回数ずつ試す
def test_equal_trials():
    agent = train_imitation.RecordingAgent(random.Random(0), trials=10)
    results = agent._compare(3, lambda index, k: k < (4, 8, 4)[index])
    assert [(result.index, result.wins, result.battles) for result in results] == [(1, 8, 10), (0, 4, 10), (2, 4, 10)]


# ---- Agent ----

def test_choice_probabilities():
    assert choice_probabilities([1000.0, 1000.0]) == [0.5, 0.5]
    low, high = choice_probabilities([0.0, 2.0])
    assert low + high == pytest.approx(1) and high > 0.85


# 重みどおりに選び、根拠に割合と、効いた特徴を出す
def test_agent_follows_weights():
    observation = with_switch(observe(["カビゴン", "ゲンガー"], "ケッキング", ["のしかかり", "かみくだく"]))
    for weight, expected in ((5.0, TurnAction.switch(1)), (-5.0, TurnAction.move(0))):
        weights = {"action": {"交代": weight, "攻撃: いちばんの技": 1.0}, "replacement": {}}
        agent = ImitationAgent(random.Random(0), weights)
        assert agent.choose_action(observation) == expected
        assert agent.has_reason("action") and len(agent.explain_action()) == 3
    assert "－交代" in agent.explain_action()[-1]


# 学習済みの重みは、特徴の名前と合っている（名前を変えたら、学習し直す）
def test_saved_weights_match_features():
    weights = load_weights()
    seen = set()
    for seed in range(12):
        own, opponent = make_teams(5, random.Random(seed))
        agent = train_imitation.RecordingAgent(random.Random(seed), trials=1)
        run_factory_battle(own, agent, opponent, make_context(5), make_hint(5, opponent), random.Random(seed))
        for entry in agent.records:
            for features in entry["options"]:
                seen.update((entry["decision"], name) for name in features)
    known = {(decision, name) for decision, values in weights.items() for name in values}
    assert len(seen & known) > 40 and len(seen - known) <= 3


# 同じ乱数なら同じ対戦になる
@pytest.mark.parametrize("condition", [1, 5])
def test_plays_battles(condition):
    context = make_context(condition)

    def play(seed):
        own, opponent = make_teams(condition, random.Random(seed))
        agent = ImitationAgent(random.Random(seed))
        result = run_factory_battle(own, agent, opponent, context, make_hint(condition, opponent), random.Random(seed))
        return result.won, [(event.kind, event.turn) for event in result.battle.events]

    assert [play(seed) for seed in range(4)] == [play(seed) for seed in range(4)]
