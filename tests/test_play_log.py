"""プレイの記録（src/interface/play_log.py）のテスト。"""
import io
import json
import random

import pytest

from agents.registry import make_agent
from agents.random_agent import RandomAgent
from factory.challenge import FactoryChallenge
from factory.observation import TurnObservation
from factory.state import FactoryState
from interface import cli, play_log
from interface.play_log import RecordingAgent, read_play_log
from test_interface import ReasonedAgent, scripted_input


# 判断と観測を、メモリに覚えておく Agent
class MemoryAgent(RandomAgent):
    def __init__(self, rng):
        super().__init__(rng, switch_chance=0.2)
        self.calls = []

    def _remember(self, kind, observation, choice, reason=None):
        self.calls.append((kind, observation, choice, reason))
        return choice

    def choose_rentals(self, observation):
        return self._remember("rentals", observation, list(super().choose_rentals(observation)))

    def choose_order(self, observation):
        return self._remember("order", observation, list(super().choose_order(observation)))

    def choose_action(self, observation):
        return self._remember("action", observation, super().choose_action(observation))

    def choose_replacement(self, observation, reason):
        return self._remember("replacement", observation, super().choose_replacement(observation, reason), reason)

    def choose_trade(self, observation):
        return self._remember("trade", observation, super().choose_trade(observation))

    def on_battle_end(self, observation):
        self._remember("battle_end", observation, None)


# 記録を読み戻すと、Agent が見た観測・選んだ行動と、型も含めて完全に同じになる（どの周のヒントでも）
def test_records_restore_exactly(tmp_path):
    kinds = set()
    for round_number in (1, 2, 3, 4, 5):
        for seed in range(12):
            path = tmp_path / f"{round_number}-{seed}.jsonl"
            agent = MemoryAgent(random.Random(seed))
            state = FactoryState(win_streak=(round_number - 1) * 7)
            FactoryChallenge(RecordingAgent(agent, path, {"seed": seed}), random.Random(seed), state).play_challenge(4)
            header, records = read_play_log(path)
            assert header == {"kind": "header", "version": play_log.LOG_VERSION, "seed": seed}
            assert [tuple(record[:4]) for record in records] == agent.calls
            assert all(record.advice is None for record in records)
            kinds |= {record.kind for record in records}
    assert kinds == {"rentals", "order", "action", "replacement", "trade", "battle_end"}


# 記録しても、挑戦の中身は変わらない
def test_recording_does_not_change_challenge(tmp_path):
    results = []
    for is_recorded in (False, True):
        agent = make_agent("greedy", random.Random(0))
        if is_recorded:
            agent = RecordingAgent(agent, tmp_path / "log.jsonl", {})
        result = FactoryChallenge(agent, random.Random(5)).play_challenge()
        results.append([(record.won, record.turns, record.trade) for record in result.battles])
    assert results[0] == results[1]


# ---- CLI ----

def log_files():
    return sorted(play_log.LOG_DIR.glob("*.jsonl")) if play_log.LOG_DIR.exists() else []


def test_play_is_recorded():
    input_fn, _ = scripted_input()
    cli.play(3, "greedy", input_fn=input_fn, output_fn=lambda line: None, opponent_name="random")
    (path,) = log_files()
    header, records = read_play_log(path)
    assert (header["seed"], header["advisor"], header["opponent"]) == (3, "greedy", "random")
    assert header["commit"] and header["started_at"].endswith("+00:00") and not header["is_resumed"]
    assert records[0].kind == "rentals" and records[0].choice == [0, 1, 2]
    assert records[-1].kind == "battle_end" and not records[-1].observation.won
    actions = [record for record in records if record.kind == "action"]
    assert actions and all(isinstance(record.observation, TurnObservation) for record in actions)
    assert all(record.choice in record.observation.legal_actions for record in actions)


# 途中でやめても、そこまでの記録が残る。何も選ばずにやめたら、ファイルを作らない
@pytest.mark.parametrize("answers, kinds", [(["q"], None), (["1 2 3", "q"], ["rentals"]),
                                            (["1 2 3", "", "1", "q"], ["rentals", "order", "action"])])
def test_quit_keeps_partial_record(answers, kinds):
    input_fn, _ = scripted_input(answers=answers)
    cli.play(0, None, input_fn=input_fn, output_fn=lambda line: None)
    if kinds is None:
        assert log_files() == []
    else:
        assert [record.kind for record in read_play_log(log_files()[0])[1]] == kinds


# 中断して再開すると、別のファイルになる。再開した方は、シードから作り直せないので、シードを残さない
def test_resumed_play_is_recorded_separately():
    input_fn, _ = scripted_input(answers=["1 2 3", "s"])
    cli.play(0, None, input_fn=input_fn, output_fn=lambda line: None)
    input_fn, _ = scripted_input(answers=["y", "", "1", "q"])
    cli.play(None, None, input_fn=input_fn, output_fn=lambda line: None)
    first, second = [read_play_log(path) for path in log_files()]
    assert (first[0]["seed"], first[0]["is_resumed"]) == (0, False)
    assert (second[0]["seed"], second[0]["is_resumed"]) == (None, True)
    assert [record.kind for record in second[1]] == ["order", "action"]


def test_recording_can_be_disabled(monkeypatch):
    for arguments, count in ((["--no-record"], 0), ([], 1)):
        monkeypatch.setattr("sys.stdin", io.StringIO("1 2 3\nq\n"))
        cli.main(["play", "--seed", "0"] + arguments)
        assert len(log_files()) == count


# 書き込めないときは、1回だけ知らせて、遊びは続く
def test_unwritable_log_does_not_stop_play(tmp_path, monkeypatch):
    blocker = tmp_path / "blocker"
    blocker.write_text("")
    monkeypatch.setattr(play_log, "LOG_DIR", blocker)
    input_fn, _ = scripted_input()
    output = []
    cli.play(1, None, input_fn=input_fn, output_fn=output.append)
    assert sum("記録をやめます" in line for line in output) == 1
    assert "負け】" in "\n".join(output)


# ---- 読み戻し ----

def test_read_ignores_truncated_line_and_rejects_other_version(tmp_path):
    path = tmp_path / "log.jsonl"
    agent = RecordingAgent(MemoryAgent(random.Random(0)), path, {})
    FactoryChallenge(agent, random.Random(0)).play_challenge(1)
    complete = read_play_log(path)[1]
    with open(path, "a", encoding="utf-8") as file:
        file.write('{"kind": "act')
    assert read_play_log(path)[1] == complete

    path.write_text(json.dumps({"kind": "header", "version": 99}) + "\n", encoding="utf-8")
    with pytest.raises(ValueError):
        read_play_log(path)


# 版1の記録（助言の中身が無い）も読める
def test_reads_version_1(tmp_path):
    path = tmp_path / "log.jsonl"
    agent = MemoryAgent(random.Random(0))
    FactoryChallenge(RecordingAgent(agent, path, {}), random.Random(0)).play_challenge(1)
    text = path.read_text(encoding="utf-8")
    path.write_text(text.replace('"version": 2', '"version": 1', 1), encoding="utf-8")
    header, records = read_play_log(path)
    assert header["version"] == 1 and [tuple(record[:4]) for record in records] == agent.calls


# ---- 助言の記録 ----

# 画面に出した助言が、判断ごとに残る。ランダムに選んだだけで見せなかった判断には、助言が無い
def test_shown_advice_is_recorded():
    input_fn, _ = scripted_input(trade="2 1")
    output = []
    cli.play(69, "greedy", input_fn=input_fn, output_fn=output.append)
    records = read_play_log(log_files()[0])[1]
    for record in records:
        assert (record.advice is not None) <= (record.kind in ("action", "replacement"))
    actions = [record for record in records if record.kind == "action" and record.advice is not None]
    assert all(record.advice[0] in record.observation.legal_actions for record in actions)
    # 従ったときと、従わなかったときの両方がある
    assert {record.advice[0] == record.choice for record in actions} == {True, False}
    replacements = [record for record in records if record.kind == "replacement"]
    assert replacements and all(isinstance(record.advice[0], int) for record in replacements)
    shown = sum(line.startswith("  助言") and "なし（" not in line for line in output)
    assert shown == sum(record.advice is not None for record in records)


# 全部の判断に根拠がある Agent の助言なら、レンタル・並び順・交換にも残る。「交換しない」も、助言が無いことと区別できる
def test_all_kinds_of_advice_are_restored(monkeypatch):
    monkeypatch.setattr(cli, "make_agent", lambda name, rng: ReasonedAgent(rng))
    input_fn, _ = scripted_input(trade="2 1")
    cli.play(69, "greedy", input_fn=input_fn, output_fn=lambda line: None)
    advice = {}
    for record in read_play_log(log_files()[0])[1]:
        if record.kind != "battle_end":
            advice.setdefault(record.kind, []).append(record.advice[0])
        else:
            assert record.advice is None
    assert set(advice) == {"rentals", "order", "action", "replacement", "trade"}
    assert all(sorted(order) == [0, 1, 2] for order in advice["order"])
    assert None in advice["trade"] and any(isinstance(trade, tuple) for trade in advice["trade"])
