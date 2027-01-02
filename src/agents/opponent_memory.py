"""対戦をまたいで・対戦の途中で覚えておく、1回の観測だけでは分からないこと。

セットを推測する Agent（inferring_agent.py）と、勝率の見積もり（win_rate.py）で使う。入れるのは観測だけ。
"""
import copy
from typing import Dict, List, Optional, Sequence

from factory.observation import OWNER_OPPONENT, RentalObservation, TradeObservation, VisibleEvent


class OpponentMemory:
    def __init__(self):
        # 次の相手が持っていないと分かっている持ち物（レンタル候補の6体・交換する前の自分の3体のもの）
        self.excluded_items: List[int] = []
        self.start_battle()

    def start_battle(self):
        # 相手の手持ちの位置 → 今の持ち物（消費・はたきおとす・トリック等で変わったものだけ）
        self.changed_items: Dict[int, Optional[int]] = {}
        # 側（"own"/"opponent"）→ 場の個体が出てきたターンと、それから最後に使った技のID
        self.switched_in_turns: Dict[str, int] = {}
        self.last_move_ids: Dict[str, int] = {}
        # 側 → 最後に行動した（技を出した・出せなかった・手動で交代した）ターン
        self.acted_turns: Dict[str, int] = {}
        # 今の天候になったターン
        self.weather_turn = 0

    # 仮の対戦で使う側に渡す写し。書き換えても、元には影響しない
    def copy(self) -> "OpponentMemory":
        return copy.deepcopy(self)

    def see_rentals(self, observation: RentalObservation):
        self.excluded_items = [pokemon.item_id for pokemon in observation.candidates]

    def see_trade(self, observation: TradeObservation):
        self.excluded_items = [pokemon.item_id for pokemon in observation.team]

    def see_events(self, events: Sequence[VisibleEvent]):
        for event in events:
            if event.kind in ("move", "cant_move") or (event.kind == "switch_in" and event.data["reason"] == "manual"):
                self.acted_turns[event.owner] = event.turn
            if event.kind == "item" and event.owner == OWNER_OPPONENT:
                self.changed_items[event.party_index] = event.data["after"]
            elif event.kind == "switch_in":
                self.switched_in_turns[event.owner] = event.turn
                self.last_move_ids.pop(event.owner, None)
            elif event.kind == "move":
                self.last_move_ids[event.owner] = event.data["move_id"]
            elif event.kind == "weather":
                self.weather_turn = event.turn
