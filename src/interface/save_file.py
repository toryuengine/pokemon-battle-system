"""挑戦の中断（本編のメニューの「やすむ」）のセーブファイル。

対戦の合間の状態（FactoryState・乱数・設定）をJSONで残し、続きから始められるようにする。
同じ対戦のやり直しに使えないよう、再開したらファイルを消す（本編と同じ。呼び出し側の cli.play で行う）。
"""
import dataclasses
import json
import os
import random
from pathlib import Path
from typing import Optional

from factory.challenge import FactoryChallenge
from factory.generation import FactoryPokemon
from factory.state import FactoryState

# セーブの形が変わったら上げる。違う版のファイルは読まない
SAVE_VERSION = 1
SAVE_PATH = Path(__file__).resolve().parents[2] / "save" / "play.json"

# FactoryState のうち、FactoryPokemon のリストを持つもの
_TEAM_FIELDS = ("player_team", "last_opponent_team", "next_opponent_team")


# セーブファイルが壊れている・違う版のもの
class SaveError(Exception):
    pass


# 今の挑戦の状態を、JSONにできる形の写しにする。opponent_nameは相手トレーナーにしている Agent の名前
def take_snapshot(challenge: FactoryChallenge, opponent_name: Optional[str]) -> dict:
    version, internal_state, gauss_next = challenge.rng.getstate()
    return {
        "version": SAVE_VERSION,
        "state": dataclasses.asdict(challenge.state),
        "rng": [version, list(internal_state), gauss_next],
        "nejiki_bug": challenge.nejiki_bug,
        "opponent": opponent_name,
    }


# take_snapshot の状態と乱数を元に戻す
def restore_state(snapshot: dict) -> FactoryState:
    values = dict(snapshot["state"])
    for name in _TEAM_FIELDS:
        team = []
        for pokemon in values[name]:
            team.append(FactoryPokemon(**pokemon))
        values[name] = team
    return FactoryState(**values)


def restore_rng(snapshot: dict) -> random.Random:
    version, internal_state, gauss_next = snapshot["rng"]
    rng = random.Random()
    rng.setstate((version, tuple(internal_state), gauss_next))
    return rng


# 書いている途中で止まっても前のファイルが壊れないように、別の名前で書いてから置き換える
def write_save(snapshot: dict, path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(snapshot, ensure_ascii=False), encoding="utf-8")
    os.replace(temporary, path)


# セーブを読む。無ければNone。読めなければSaveError
def read_save(path: Path) -> Optional[dict]:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError) as error:
        raise SaveError(str(error)) from error
    try:
        snapshot = json.loads(text)
        if snapshot["version"] != SAVE_VERSION:
            raise SaveError(f"セーブの版が違います（{snapshot['version']}）")
        # 使える中身かどうかも、ここで確かめる
        restore_state(snapshot)
        restore_rng(snapshot)
        snapshot["nejiki_bug"], snapshot["opponent"]
    except (ValueError, KeyError, TypeError) as error:
        raise SaveError(f"中身を読めません（{error!r}）") from error
    return snapshot
