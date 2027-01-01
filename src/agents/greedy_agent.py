"""いちばんダメージの大きい技を選ぶ Agent（貪欲法。ベースライン。CLAUDE.md 6節の1）。

対戦中の判断（技・倒れた後の交代先）だけを貪欲にし、レンタル・並び順・交換は RandomAgent のままにしてある。
random-noswitch（技もランダム）との成績の差が、そのまま技の選び方の差になる。考え方と限界は docs/ai-greedy.md。
"""
import random
from typing import Dict, List, Sequence

from agents.assumed_battle import OpponentCandidate, default_opponent_candidates, estimate_damage_ratios
from agents.base import DECISION_ACTION, DECISION_REPLACEMENT
from agents.random_agent import RandomAgent
from factory.observation import (ACTION_MOVE, OWNER_OWN, OrderObservation, TurnAction, TurnObservation)
from readpokemondata import load_move_data


class GreedyAgent(RandomAgent):
    def __init__(self, rng: random.Random):
        super().__init__(rng)
        self._forget_battle()

    # レンタル・並び順・交換は RandomAgent のままなので、根拠が無い
    def has_reason(self, decision: str) -> bool:
        if decision == DECISION_ACTION and self._last_ratios:
            # どの技でもダメージを与えられないときは、技もランダムに選んでいる
            return max(self._last_ratios.values()) > 0
        return decision in (DECISION_ACTION, DECISION_REPLACEMENT)

    # 対戦の途中で覚えておくこと：場の個体が出てきたターンと、それから使った技（ねこだまし・とっておきが使えるかの判定用）
    def _forget_battle(self):
        self._switched_in_turn = 0
        self._used_move_ids = set()
        # 直前に技を選んだときの見積もり（技の位置 → 割合）と、技のID
        self._last_ratios: Dict[int, float] = {}
        self._last_move_ids: List[int] = []

    def _remember_events(self, observation: TurnObservation):
        for event in observation.new_events:
            if event.owner != OWNER_OWN:
                continue
            if event.kind == "switch_in":
                self._switched_in_turn = event.turn
                self._used_move_ids = set()
            elif event.kind == "move":
                self._used_move_ids.add(event.data["move_id"])

    # 相手の場の個体の、見えないところの候補。セットを推測する Agent は、ここを上書きする
    def _opponent_candidates(self, observation: TurnObservation) -> Sequence[OpponentCandidate]:
        return default_opponent_candidates(observation)

    def choose_order(self, observation: OrderObservation) -> Sequence[int]:
        self._forget_battle()
        return super().choose_order(observation)

    # 選べる技の中で、見積もりがいちばん大きいものを選ぶ（同じなら技の並びが前のもの）。自分からは交代しない
    # どの技でもダメージを与えられないなら、選べる技からランダムに選ぶ
    def choose_action(self, observation: TurnObservation) -> TurnAction:
        self._remember_events(observation)
        self._last_ratios = {}
        moves = [action for action in observation.legal_actions if action.kind == ACTION_MOVE]
        # わるあがきしか出せない
        if moves[0].index is None:
            return moves[0]
        self._last_ratios = estimate_damage_ratios(
            observation, observation.own_active_index, observation.turn - self._switched_in_turn, self._used_move_ids,
            self._opponent_candidates(observation))
        self._last_move_ids = [view.move_id for view in observation.own_active.moves]
        best = max(moves, key=lambda action: self._last_ratios[action.index])
        return best if self._last_ratios[best.index] > 0 else self.rng.choice(moves)

    # 今の相手に、いちばん大きいダメージを与えられる技を持つ個体を出す（同じなら手持ちの並びが前のもの）
    def choose_replacement(self, observation: TurnObservation, reason: str) -> int:
        self._remember_events(observation)
        candidates = [action.index for action in observation.legal_actions]
        # 相手も倒れていて次が分からないなら、並び順のまま出す
        if observation.opponent_active is None or observation.opponent_active.is_fainted:
            return candidates[0]
        opponents = self._opponent_candidates(observation)
        return max(candidates, key=lambda index: max(
            estimate_damage_ratios(observation, index, candidates=opponents).values()))

    # 直前の choose_action で使った見積もりを、大きい順に並べる
    def explain_action(self) -> List[str]:
        names = load_move_data()
        lines = []
        for slot in sorted(self._last_ratios, key=lambda slot: -self._last_ratios[slot]):
            lines.append(f"{names[str(self._last_move_ids[slot])]['name']}: 1ターンあたり相手の最大HPの約{self._last_ratios[slot]:.0%}")
        return lines
