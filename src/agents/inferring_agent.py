"""相手のセットを推測しながら、いちばんダメージの大きい技を選ぶ Agent（CLAUDE.md 6節の2）。

GreedyAgent と同じ見積もりを、決まった仮定（努力値は等分・持ち物は無し）の代わりに、推測したセットごとに計算して
確率で平均する。GreedyAgent との成績の差が、そのままセット推測の効果になる。考え方と限界は docs/ai-set-inference.md。
"""
import random
from typing import Dict, List, Optional, Sequence, Tuple

from agents.assumed_battle import OpponentCandidate, opponent_ability_candidates
from agents.greedy_agent import GreedyAgent
from agents.opponent_memory import OpponentMemory
from agents.set_inference import SetHypothesis, infer_opponent_sets, item_probabilities, unseen_move_probabilities
from factory.observation import (OrderObservation, RentalObservation, TradeObservation, TurnAction, TurnObservation)
from readpokemondata import load_item_data, load_move_data, load_pokemon_data


class InferringGreedyAgent(GreedyAgent):
    def __init__(self, rng: random.Random):
        super().__init__(rng)
        self._memory = OpponentMemory()

    def _forget_battle(self):
        super()._forget_battle()
        self._last_observation: Optional[TurnObservation] = None

    def choose_order(self, observation: OrderObservation) -> Sequence[int]:
        self._memory.start_battle()
        return super().choose_order(observation)

    def _remember_events(self, observation: TurnObservation):
        super()._remember_events(observation)
        self._memory.see_events(observation.new_events)

    def choose_rentals(self, observation: RentalObservation) -> Sequence[int]:
        self._memory.see_rentals(observation)
        return super().choose_rentals(observation)

    def choose_trade(self, observation: TradeObservation) -> Optional[Tuple[int, int]]:
        self._memory.see_trade(observation)
        return super().choose_trade(observation)

    def infer_sets(self, observation: TurnObservation) -> Dict[int, List[SetHypothesis]]:
        return infer_opponent_sets(observation, self._memory.excluded_items)

    # セットの仮説 × 特性の候補。特性はセットによらず同じ確率で決まる
    def _opponent_candidates(self, observation: TurnObservation) -> Sequence[OpponentCandidate]:
        view = observation.opponent_active
        ability_ids = opponent_ability_candidates(view)
        sets = load_pokemon_data()[view.pokemon_id]["indivisual"]
        candidates = []
        for hypothesis in self.infer_sets(observation)[view.party_index]:
            item_id = self._memory.changed_items.get(view.party_index, sets[hypothesis.indivisual_id]["item"])
            for ability_id in ability_ids:
                candidates.append(OpponentCandidate(hypothesis.probability / len(ability_ids), ability_id,
                                                    hypothesis.iv, hypothesis.indivisual_id, item_id))
        return candidates

    def choose_action(self, observation: TurnObservation) -> TurnAction:
        self._last_observation = observation
        return super().choose_action(observation)

    # 技の見積もりに加えて、相手の場の個体の、持ち物と、まだ見ていない技の候補を出す
    def explain_action(self) -> List[str]:
        lines = super().explain_action()
        if self._last_observation is None:
            return lines
        view = self._last_observation.opponent_active
        hypotheses = self.infer_sets(self._last_observation)[view.party_index]
        items, moves = load_item_data(), load_move_data()
        item_texts = []
        for item_id, probability in item_probabilities(view.pokemon_id, hypotheses):
            item_texts.append(f"{items[str(item_id)] if item_id is not None else '無し'} {probability:.0%}")
        move_texts = []
        for move_id, probability in unseen_move_probabilities(view.pokemon_id, hypotheses, view.revealed_move_ids):
            move_texts.append(f"{moves[str(move_id)]['name']} {probability:.0%}")
        name = load_pokemon_data()[view.pokemon_id]["name"]
        lines.append(f"{name}の持ち物の候補: {'・'.join(item_texts)}")
        if move_texts:
            lines.append(f"{name}のまだ見ていない技の候補: {'・'.join(move_texts)}")
        return lines
