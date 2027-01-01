"""プレイの記録。判断のたびに、そのとき見えていた観測と選んだ行動を、JSON Lines（1行に1つのJSON）で残す。

模倣学習（CLAUDE.md 6節の5）や、後からの振り返りに使う。記録するのは Agent に渡した観測だけなので、
そのとき見えなかった情報（相手のセット等）は入らない。読み戻すときは read_play_log を使う。

ファイルの中身:
    1行目: {"kind": "header", "version", "started_at", "commit", "seed", "advisor", "opponent", "nejiki_bug", "is_resumed"}
    判断:  {"kind": "rentals"/"order"/"action"/"replacement"/"trade", "observation": {...}, "choice": ...}
           （replacementには"reason"も入る。助言を見せたときだけ"advice"も入り、形は"choice"と同じ）
    決着:  {"kind": "battle_end", "observation": {...}}
"""
import dataclasses
import json
import typing
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, List, NamedTuple, Optional, Tuple

from agents.base import FactoryAgent
from factory.observation import (BattleEndObservation, OrderObservation, RentalObservation, TradeObservation, TurnAction,
                                 TurnObservation)

# 記録の形が変わったら上げる（観測の項目を足した・変えたときも）
#   版1: 助言の中身が無い（助言を使ったかどうかは、1行目の"advisor"で分かる）
#   版2: 判断に、画面に出した助言（"advice"）を足した
LOG_VERSION = 2
_READABLE_VERSIONS = (1, 2)
LOG_DIR = Path(__file__).resolve().parents[2] / "records"

# 判断の種類 → 観測の型
_OBSERVATION_TYPES = {
    "rentals": RentalObservation,
    "order": OrderObservation,
    "action": TurnObservation,
    "replacement": TurnObservation,
    "trade": TradeObservation,
    "battle_end": BattleEndObservation,
}


# 読み戻した1件。choiceは、Agent の各メソッドの戻り値と同じ形（battle_endではNone）
class PlayRecord(NamedTuple):
    kind: str
    observation: object
    choice: object = None
    reason: Optional[str] = None
    # 判断の前に画面で見せた助言。見せていなければNone、見せたなら (中身,)。中身はchoiceと同じ形
    # 版1の記録では、助言を見せていてもNoneになる
    advice: Optional[tuple] = None


# 新しい記録ファイルの名前。started_atは時差付きの日時
def new_log_path(started_at: datetime) -> Path:
    return LOG_DIR / f"{started_at:%Y%m%d-%H%M%S-%f}.jsonl"


# 判断の中身（TurnAction・タプル・リスト・数・None）を、JSONにできる形にする
def _to_json(choice):
    if isinstance(choice, TurnAction):
        return dataclasses.asdict(choice)
    return list(choice) if isinstance(choice, tuple) else choice


# _to_json の逆
def _to_choice(kind: str, value):
    if kind == "action":
        return TurnAction(**value)
    return tuple(value) if kind == "trade" and value is not None else value


# Agent を包んで、判断をそのまま通しながら記録する。最初の判断のときにファイルを作り、1件ごとに書き込むので、
# 途中で止めても、そこまでの記録が残る。書き込めなければ、知らせて記録だけをやめる（遊びは続く）
class RecordingAgent(FactoryAgent):
    def __init__(self, agent: FactoryAgent, path: Path, settings: dict, output_fn: Callable[[str], None] = print):
        self.agent = agent
        self.path = path
        self.output_fn = output_fn
        self._header = {"kind": "header", "version": LOG_VERSION, **settings}
        self._is_stopped = False

    def _write(self, record: dict):
        if self._is_stopped:
            return
        lines = [record] if self._header is None else [self._header, record]
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.path, "a", encoding="utf-8") as file:
                for line in lines:
                    file.write(json.dumps(line, ensure_ascii=False) + "\n")
        except OSError as error:
            self._is_stopped = True
            self.output_fn(f"（プレイの記録を保存できないので、記録をやめます: {error}）")
            return
        self._header = None

    # 包んだ Agent が助言を見せていれば（HumanAgent.shown_advice）、それも残す
    def _record(self, kind: str, observation, **fields):
        advice = getattr(self.agent, "shown_advice", None)
        if advice is not None and kind != "battle_end":
            fields["advice"] = _to_json(advice[0])
        self._write({"kind": kind, "observation": dataclasses.asdict(observation), **fields})

    def choose_rentals(self, observation: RentalObservation):
        choice = list(self.agent.choose_rentals(observation))
        self._record("rentals", observation, choice=choice)
        return choice

    def choose_order(self, observation: OrderObservation):
        choice = list(self.agent.choose_order(observation))
        self._record("order", observation, choice=choice)
        return choice

    def choose_action(self, observation: TurnObservation) -> TurnAction:
        choice = self.agent.choose_action(observation)
        self._record("action", observation, choice=_to_json(choice))
        return choice

    def choose_replacement(self, observation: TurnObservation, reason: str) -> int:
        choice = self.agent.choose_replacement(observation, reason)
        self._record("replacement", observation, choice=choice, reason=reason)
        return choice

    def choose_trade(self, observation: TradeObservation):
        choice = self.agent.choose_trade(observation)
        self._record("trade", observation, choice=_to_json(choice))
        return choice

    def explain_team(self):
        return self.agent.explain_team()

    def explain_action(self):
        return self.agent.explain_action()

    def on_battle_end(self, observation: BattleEndObservation):
        self.agent.on_battle_end(observation)
        self._record("battle_end", observation)


# ---- 読み戻し ----

# JSONの値を、型ヒントに合わせて元の形（データクラス・タプル）に戻す
def _restore(type_hint, value):
    if value is None:
        return None
    if dataclasses.is_dataclass(type_hint):
        hints = typing.get_type_hints(type_hint)
        fields = {}
        for name, item in value.items():
            fields[name] = _restore(hints[name], item)
        return type_hint(**fields)
    origin, arguments = typing.get_origin(type_hint), typing.get_args(type_hint)
    if origin is typing.Union:
        # Optional[X] だけを使っている
        return _restore(arguments[0], value)
    if origin is tuple:
        items = []
        for index, item in enumerate(value):
            items.append(_restore(arguments[0] if arguments[-1] is Ellipsis else arguments[index], item))
        return tuple(items)
    return value


# 記録ファイルを読む。(1行目の情報, 記録の一覧)を返す。読めない版のファイルはValueError
# 書き込みの途中で止まって、最後の行だけが途切れているときは、その行を無視する
def read_play_log(path: Path) -> Tuple[dict, List[PlayRecord]]:
    lines = path.read_text(encoding="utf-8").split("\n")
    # 1件は必ず改行で終わるので、最後の改行より後ろは、途切れた行（普通は空）
    lines.pop()
    header = json.loads(lines[0]) if lines else {}
    if header.get("version") not in _READABLE_VERSIONS:
        raise ValueError(f"{path} is not a play log of version {_READABLE_VERSIONS}")
    records = []
    for line in lines[1:]:
        data = json.loads(line)
        kind = data["kind"]
        observation = _restore(_OBSERVATION_TYPES[kind], data["observation"])
        choice = _to_choice(kind, data["choice"]) if "choice" in data else None
        advice = (_to_choice(kind, data["advice"]),) if "advice" in data else None
        records.append(PlayRecord(kind, observation, choice, data.get("reason"), advice))
    return header, records


# 1行目に入れる、遊び始めたときの設定
def make_settings(started_at: datetime, commit: str, seed: Optional[int], advisor: Optional[str],
                  opponent: Optional[str], nejiki_bug: bool, is_resumed: bool) -> dict:
    return {"started_at": started_at.isoformat(timespec="seconds"), "commit": commit, "seed": seed,
            "advisor": advisor, "opponent": opponent, "nejiki_bug": nejiki_bug, "is_resumed": is_resumed}


def now() -> datetime:
    return datetime.now(timezone.utc)
