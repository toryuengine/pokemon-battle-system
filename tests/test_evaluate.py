"""評価スクリプト（src/experiments/evaluate.py）のテスト。"""
import io
import sys
from types import SimpleNamespace

import pytest

from experiments import evaluate as evaluate_module
from experiments.evaluate import EvaluationSummary, evaluate
from factory.challenge import ChallengeResult, FactoryChallenge
from interface import cli


# outcomes（1戦ごとの勝ち負け）から、挑戦の結果を作る
def challenge_result(outcomes):
    battles = []
    for index, won in enumerate(outcomes):
        battles.append(SimpleNamespace(round_number=index // 7 + 1, battle_in_round=index % 7 + 1, won=won,
                                       is_draw=False, timed_out=False, nejiki=None))
    return ChallengeResult(win_streak=sum(outcomes), lost=not outcomes[-1], bp_earned=0, battles=battles)


# 負けた周・クリアした周は数え、途中で打ち切った周は数えない
@pytest.mark.parametrize("outcomes, expected", [
    ([True] * 3 + [False], {1: [1, 0]}),
    ([True] * 7, {1: [1, 1]}),
    ([True] * 7 + [False], {1: [1, 1], 2: [1, 0]}),
    ([True] * 3, {}),
    ([True] * 10, {1: [1, 1]}),
])
def test_round_attempts(outcomes, expected):
    summary = EvaluationSummary("test", 0, 1, "test")
    summary.add(challenge_result(outcomes))
    assert summary.round_attempts == expected
    summary.format()


# 打ち切った挑戦は、同じ周に最後まで挑んだ挑戦のクリア率に影響しない
def test_truncated_round_does_not_lower_clear_rate():
    summary = EvaluationSummary("test", 0, 2, "test")
    summary.add(challenge_result([True] * 7))
    summary.add(challenge_result([True] * 5))
    assert summary.round_attempts == {1: [1, 1]}


@pytest.mark.parametrize("challenges, max_battles", [(0, None), (-1, None), (1, 0)])
def test_evaluate_rejects_non_positive_counts(challenges, max_battles):
    with pytest.raises(ValueError):
        evaluate("random", challenges, 0, max_battles)


# コマンドラインでは、トレースバックではなく使い方の誤りとして終わる
@pytest.mark.parametrize("main, arguments", [
    (evaluate_module.main, ["--challenges", "0"]), (evaluate_module.main, ["--max-battles", "0"]),
    (cli.main, ["auto", "--challenges", "0"]), (cli.main, ["watch", "--max-battles", "0"]),
])
def test_commands_reject_zero(monkeypatch, capsys, main, arguments):
    monkeypatch.setattr(sys, "argv", ["command"] + arguments)
    with pytest.raises(SystemExit) as error:
        main()
    assert error.value.code == 2
    assert "1以上の整数" in capsys.readouterr().err


# どの進め方でも --nejiki-bug を受け付けて、挑戦に渡す
@pytest.mark.parametrize("main, arguments", [
    (evaluate_module.main, ["--challenges", "1"]), (cli.main, ["auto", "--challenges", "1"]),
    (cli.main, ["watch", "--max-battles", "1"]), (cli.main, ["play"]),
])
@pytest.mark.parametrize("nejiki_bug", [False, True])
def test_commands_pass_nejiki_bug(monkeypatch, main, arguments, nejiki_bug):
    received = []

    class RecordingChallenge(FactoryChallenge):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            received.append(self.nejiki_bug)

    monkeypatch.setattr(evaluate_module, "FactoryChallenge", RecordingChallenge)
    monkeypatch.setattr(cli, "FactoryChallenge", RecordingChallenge)
    # 人間が遊ぶ画面は、最初の入力で終わらせる（inputは関数の定義時に決まるので、標準入力の方を空にする）
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    monkeypatch.setattr(sys, "argv", ["command"] + arguments + (["--nejiki-bug"] if nejiki_bug else []))
    main()
    assert received == [nejiki_bug]
