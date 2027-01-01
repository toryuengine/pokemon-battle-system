import sys
from pathlib import Path

import pytest

# src/ をカレントにして実行する前提のimport（from pokemon import Pokemon 等）になっているため、src/ をパスに通す
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))


# テストが、遊んでいる人の中断した挑戦のセーブ（save/play.json）を読んだり消したりしないように、保存場所を差し替える
# プレイの記録（records/）も、本物の記録に混ざらないように差し替える
@pytest.fixture(autouse=True)
def isolated_save_path(tmp_path, monkeypatch):
    from interface import play_log, save_file
    monkeypatch.setattr(save_file, "SAVE_PATH", tmp_path / "save" / "play.json")
    monkeypatch.setattr(play_log, "LOG_DIR", tmp_path / "records")


# 助言を付けて遊ぶテストが遅くならないよう、勝率の見積もりで試す回数を減らす（見積もりの中身は test_win_rate.py で確かめる）
@pytest.fixture(autouse=True)
def few_win_rate_battles(monkeypatch):
    monkeypatch.setattr("interface.cli.WIN_RATE_BATTLES", 2)
