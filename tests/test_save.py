"""挑戦の中断と再開（「やすむ」。src/interface/save_file.py・cli.play）のテスト。"""
import json
import random

import pytest

from factory.challenge import FactoryChallenge
from interface import cli, save_file
from interface.human_agent import HumanAgent
from interface.save_file import SaveError, read_save, restore_rng, restore_state, take_snapshot, write_save
from test_interface import scripted_input

# いつも最初の技を選び、毎回交換する遊び方で22連勝するシード（周の切り替わりと21戦目のネジキ戦を通る）
LONG_SEED = 69


# pause_onに当てはまる場面では、1回目に必ず中断し、続きから始めてから答える入力
class PausingInput:
    def __init__(self, pause_on):
        self.pause_on = pause_on
        self.answer, _ = scripted_input(trade="2 1")
        self.is_resumed = False
        self.pauses = 0

    def __call__(self, prompt):
        if "続きから" in prompt:
            self.is_resumed = True
            return "y"
        if any(word in prompt for word in self.pause_on):
            if not self.is_resumed:
                self.pauses += 1
                return "s"
            self.is_resumed = False
        return self.answer(prompt)


# 遊び終わるまで、中断するたびに play を始め直す。中断のやり取り以外の表示を返す
def play_with_pauses(pause_on):
    input_fn = PausingInput(pause_on)
    output = []
    while True:
        cli.play(LONG_SEED, None, input_fn=input_fn, output_fn=output.append)
        if not output[-1].startswith("中断しました"):
            break
    return output, input_fn.pauses


# 並び順を決めるときに毎回中断しても、一気に遊んだときと、相手・対戦の経過・BPまで全部同じ挑戦になる
def test_pausing_does_not_change_challenge():
    straight, pauses = play_with_pauses(())
    assert pauses == 0 and "【23戦目で負け】" in "\n".join(straight)
    paused, pauses = play_with_pauses(("並び順",))
    assert pauses == 23

    # 中断した対戦は対戦前の表示がもう一度出るので、勝敗・BPと、出てきたポケモンを比べる
    assert [line for line in straight if "戦目 勝ち" in line] == [line for line in paused if "戦目 勝ち" in line]
    assert [line for line in straight if "くりだした" in line] == [line for line in paused if "くりだした" in line]
    assert straight[-1] == paused[-1]


# レンタルを選ぶ前に中断すると、再開したときに同じ候補が出て、その後も同じ挑戦になる
def test_pausing_before_rental_keeps_candidates():
    straight, _ = play_with_pauses(())
    paused, pauses = play_with_pauses(("借りる",))
    assert pauses == 4  # 1〜4周目の始め

    # 中断した回と再開した回の、レンタルの表示（見出しから候補まで）が同じ
    headers = [index for index, line in enumerate(paused) if line.startswith("=== レンタル")]
    assert len(headers) == 8
    for first, second in zip(headers[::2], headers[1::2]):
        assert paused[first:first + 10] == paused[second:second + 10]
    for number in range(0, 8, 2):
        straight_headers = [index for index, line in enumerate(straight) if line.startswith("=== レンタル")]
        start = straight_headers[number // 2]
        assert straight[start:start + 10] == paused[headers[number]:headers[number] + 10]
    assert [line for line in straight if "くりだした" in line] == [line for line in paused if "くりだした" in line]


# 第1戦の並び順で中断したら、レンタルのやり直しにはならない
def test_pausing_after_rental_does_not_rent_again():
    output, _ = play_with_pauses(("並び順",))
    assert sum(line.startswith("=== レンタル") for line in output) == 4


# ---- セーブの扱い ----

def pause_once(**kwargs):
    cli.play(0, None, input_fn=lambda prompt: "s", output_fn=lambda line: None, **kwargs)


# 再開したらセーブは消える（同じ対戦をやり直せない）
def test_save_is_deleted_on_resume():
    pause_once()
    assert save_file.SAVE_PATH.exists()
    input_fn, _ = scripted_input(answers=["y", "q"])
    cli.play(None, None, input_fn=input_fn, output_fn=lambda line: None)
    assert not save_file.SAVE_PATH.exists()


# 新しく始めるなら消す。どちらも選ばずにやめたら残す
@pytest.mark.parametrize("answers, remains", [(["n", "q"], False), (["q"], True), (["x", "", "q"], True)])
def test_choices_on_saved_challenge(answers, remains):
    pause_once()
    input_fn, _ = scripted_input(answers=answers)
    output = []
    cli.play(5, None, input_fn=input_fn, output_fn=output.append)
    assert save_file.SAVE_PATH.exists() == remains
    assert any("seed=5" in line for line in output) != remains


# 相手の Agent・ネジキのバグの設定は、中断したときのものを引き継ぐ
def test_settings_are_restored(monkeypatch):
    pause_once(nejiki_bug=True, opponent_name="greedy")
    created = []

    class RecordingChallenge(FactoryChallenge):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            created.append((self.nejiki_bug, type(self.opponent_agent).__name__))

    monkeypatch.setattr(cli, "FactoryChallenge", RecordingChallenge)
    input_fn, _ = scripted_input(answers=["y", "q"])
    cli.play(None, None, input_fn=input_fn, output_fn=lambda line: None)
    assert created == [(True, "GreedyAgent")]


# 状態と乱数が、ファイルを通してもそのまま戻る
def test_snapshot_round_trip(tmp_path):
    input_fn, _ = scripted_input(trade="2 1")
    challenge = FactoryChallenge(HumanAgent(input_fn, lambda line: None), random.Random(LONG_SEED))
    for _ in range(9):
        challenge.play_next()
    write_save(take_snapshot(challenge, None), tmp_path / "a" / "save.json")
    snapshot = read_save(tmp_path / "a" / "save.json")
    assert restore_state(snapshot) == challenge.state
    assert restore_rng(snapshot).random() == challenge.rng.random()
    assert [path.name for path in (tmp_path / "a").iterdir()] == ["save.json"]


# 読めないファイルは、消さずに知らせて終わる
@pytest.mark.parametrize("text", ["", "{", "[]", "{}", json.dumps({"version": 99}), json.dumps({"version": 1, "state": {}})])
def test_broken_save_is_kept(tmp_path, text):
    path = tmp_path / "play.json"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(SaveError):
        read_save(path)
    output = []
    cli.play(0, None, input_fn=lambda prompt: "q", output_fn=output.append, save_path=path)
    assert "読めません" in output[0]
    assert path.read_text(encoding="utf-8") == text


# 対戦中・交換のときは中断できない（s はただの間違った入力になる）
def test_cannot_pause_during_battle_or_trade():
    input_fn, prompts = scripted_input()
    seen = []

    def answer(prompt):
        kind = "行動" if "行動" in prompt else "交換" if "交換" in prompt else None
        if kind is not None and seen.count(kind) == 0:
            seen.append(kind)
            return "s"
        return input_fn(prompt)

    output = []
    cli.play(LONG_SEED, None, input_fn=answer, output_fn=output.append)
    assert sorted(seen) == ["交換", "行動"]
    assert not save_file.SAVE_PATH.exists() and "負け】" in "\n".join(output)
