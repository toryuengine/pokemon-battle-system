"""Agent の比較（src/experiments/compare.py）と誤差の計算（src/experiments/stats.py）のテスト。"""
import math
import statistics

import pytest

from experiments import compare
from experiments.compare import make_context, make_teams, measure_battles, opponent_trainer_of
from experiments.evaluate import evaluate
from experiments.stats import margin_95, paired_difference, standard_error, win_rate_interval
from factory import rules
from interface import cli

import random


# ---- 誤差の計算 ----

def test_standard_error():
    values = [1, 4, 0, 7, 3]
    assert standard_error(values) == pytest.approx(statistics.stdev(values) / math.sqrt(5))
    assert margin_95(values) == pytest.approx(1.96 * standard_error(values))
    assert standard_error([3]) is None and margin_95([3]) is None


# ウィルソンの方法：教科書どおりの値（10戦5勝なら23.7%〜76.3%）。0勝・全勝でも幅が0にならず、0〜1に収まる
def test_win_rate_interval():
    assert win_rate_interval(5, 10) == pytest.approx((0.2366, 0.7634), abs=1e-4)
    low, high = win_rate_interval(0, 20)
    assert low == 0 and 0.1 < high < 0.2
    low, high = win_rate_interval(20, 20)
    assert 0.8 < low < 0.9 and high == pytest.approx(1)


# 差は1回ごとの差のばらつきから出すので、いつも同じだけ違うなら幅は0になる
def test_paired_difference():
    assert paired_difference([2, 5, 9], [1, 4, 8]) == (1, 0)
    with pytest.raises(ValueError):
        paired_difference([1, 2], [1])


# ---- 条件を揃えた1戦 ----

@pytest.mark.parametrize("condition", [1, 2, 3, 4, 5, 6, 7, 8, 12, "silver", "gold"])
def test_condition_fixes_round_and_ivs(condition):
    context = make_context(condition)
    own, opponent = make_teams(condition, random.Random(0))
    assert len(own) == len(opponent) == rules.TEAM_SIZE
    if isinstance(condition, int):
        assert context.round_number == condition and not context.is_nejiki
        assert rules.round_of_trainer(opponent_trainer_of(condition)) == min(condition, 8)
        assert {pokemon.iv for pokemon in opponent} == {rules.iv_for_round(condition)}
    else:
        assert context.is_nejiki and rules.nejiki_kind(context.battle_number) == condition
        assert {pokemon.iv for pokemon in opponent} == {rules.NEJIKI_IV[condition]}
    assert {pokemon.iv for pokemon in own} == {rules.iv_for_round(context.round_number)}
    # 種族・持ち物は、自分と相手で重ならない
    assert not {pokemon.pokemon_id for pokemon in own} & {pokemon.pokemon_id for pokemon in opponent}


# どの Agent でも、同じ番号の対戦は同じチームになる。同じシードなら結果も同じ
def test_battles_use_same_teams(monkeypatch):
    teams = {}
    original = compare.run_factory_battle

    def record(own_team, agent, opponent_team, *args, **kwargs):
        key = (sorted(p.pokemon_id for p in own_team), [p.pokemon_id for p in opponent_team])
        teams.setdefault(type(agent).__name__, []).append(key)
        return original(own_team, agent, opponent_team, *args, **kwargs)

    monkeypatch.setattr(compare, "run_factory_battle", record)
    first = measure_battles("greedy", 1, 8, 3)
    measure_battles("random-noswitch", 1, 8, 3)
    assert teams["GreedyAgent"] == teams["RandomAgent"]
    assert measure_battles("greedy", 1, 8, 3).wins == first.wins


# 相手トレーナーを Agent にすると、強い相手には勝ちにくくなる
def test_opponent_agent_changes_win_rate():
    weak = measure_battles("random-noswitch", 1, 80, 0, "random-noswitch")
    strong = measure_battles("random-noswitch", 1, 80, 0, "greedy")
    assert strong.win_rate < weak.win_rate


def test_evaluate_with_opponent_agent():
    summary = evaluate("greedy", 3, 0, 5, opponent_name="random")
    assert "opponent=random" in summary.format() and "±" in summary.format()


# ---- コマンド ----

def test_compare_commands(capsys):
    compare.main(["streak", "--agents", "random-noswitch", "greedy", "--challenges", "15", "--max-battles", "7"])
    output = capsys.readouterr().out
    assert "random-noswitch との差" in output and "greedy | " in output and "commit=" in output

    compare.main(["battle", "--agents", "random-noswitch", "greedy", "--rounds", "2", "silver", "--battles", "10",
                  "--opponent", "random"])
    output = capsys.readouterr().out
    assert "[2周目]" in output and "[ネジキ戦(silver)]" in output and "opponent=random" in output


# 1つ・1回だけでも動く（誤差は出せない）
def test_compare_single(capsys):
    compare.main(["streak", "--agents", "random", "--challenges", "1"])
    compare.main(["battle", "--agents", "random", "--rounds", "1", "--battles", "1"])
    assert "±" not in capsys.readouterr().out.split("最大", 1)[1]


@pytest.mark.parametrize("arguments", [["--rounds", "0"], ["--rounds", "bronze"], ["--battles", "0"]])
def test_compare_rejects_bad_arguments(arguments):
    with pytest.raises(SystemExit):
        compare.main(["battle", "--agents", "random"] + arguments)


# 観戦・自動プレイでも、相手トレーナーの Agent を選べる
@pytest.mark.parametrize("mode", [["watch", "--max-battles", "1"], ["auto", "--challenges", "2"]])
def test_cli_opponent(monkeypatch, capsys, mode):
    cli.main(mode + ["--seed", "1", "--opponent", "greedy"])
    assert capsys.readouterr().out
