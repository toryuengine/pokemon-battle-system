"""探索（search）の選び方を真似る Agent（模倣学習。CLAUDE.md 6節の5）。

行動ごとの特徴（action_features.py）に、学習した重みを掛けて足した点数が、いちばん高い行動を選ぶ。
重みは experiments/train_imitation.py で作り、data/imitation_weights.json に置く。
レンタル・並び順・交換は TeamEvaluatingAgent のまま。考え方・結果・限界は docs/ai-imitation.md。
"""
import json
import math
import random
from typing import Dict, List, Optional, Sequence

from agents.action_features import MAX_HYPOTHESES, Features, SituationReader
from agents.base import DECISION_ACTION, DECISION_REPLACEMENT
from agents.opponent_memory import OpponentMemory
from agents.team_agent import TeamEvaluatingAgent
from factory.observation import TurnAction, TurnObservation
from readpokemondata import DATA_DIR, load_move_data

WEIGHTS_PATH = DATA_DIR / "imitation_weights.json"
# 点数をこれ以上動かした特徴を、根拠として見せる
REASON_MINIMUM = 0.15
# 判断の種類（action・replacement）→ 特徴の名前 → 重み
Weights = Dict[str, Dict[str, float]]

_weights: Optional[Weights] = None


def load_weights() -> Weights:
    global _weights
    if _weights is None:
        with open(WEIGHTS_PATH, encoding="utf-8") as file:
            _weights = json.load(file)["weights"]
    return _weights


# 点数 = Σ 重み × 特徴の値
def score(weights: Dict[str, float], features: Features) -> float:
    return sum(weights.get(name, 0.0) * value for name, value in features.items())


# 点数を、選ぶ確率に直す（softmax）。いちばん高い点を引くのは、指数が大きくなりすぎないようにするため
def choice_probabilities(scores: Sequence[float]) -> List[float]:
    top = max(scores)
    exponentials = [math.exp(value - top) for value in scores]
    total = sum(exponentials)
    return [value / total for value in exponentials]


class ImitationAgent(TeamEvaluatingAgent):
    # weightsを省くと、保存してある学習済みの重みを使う
    # max_hypothesesは、相手の場の個体について考えるセットの数（少ないほど速い）
    def __init__(self, rng: random.Random, weights: Optional[Weights] = None, max_hypotheses: int = MAX_HYPOTHESES,
                 **team_options):
        super().__init__(rng, **team_options)
        self._max_hypotheses = max_hypotheses
        self._weights = weights if weights is not None else load_weights()
        self._action_reasons: List[str] = []

    # 仮の対戦で使うとき、対戦をまたいで覚えていること・変わった持ち物等を引き継ぐ
    def see_memory(self, memory: OpponentMemory):
        self._memory = memory.copy()

    def has_reason(self, decision: str) -> bool:
        return decision in (DECISION_ACTION, DECISION_REPLACEMENT) or super().has_reason(decision)

    def explain_action(self) -> List[str]:
        return list(self._action_reasons)

    def _choose(self, observation: TurnObservation, decision: str) -> TurnAction:
        self.remember_events(observation)
        actions = observation.legal_actions
        self._action_reasons = []
        if len(actions) == 1:
            return actions[0]
        reader = SituationReader(observation, self._memory, self._used_move_ids, self._max_hypotheses)
        weights = self._weights[decision]
        options = [reader.features(action) for action in actions]
        probabilities = choice_probabilities([score(weights, features) for features in options])
        ranking = sorted(range(len(actions)), key=lambda index: -probabilities[index])
        for index in ranking:
            self._action_reasons.append(f"{_action_name(observation, actions[index])}: おすすめ度 "
                                        f"約{probabilities[index]:.0%}{_main_reasons(weights, options[index])}")
        return actions[ranking[0]]

    def choose_action(self, observation: TurnObservation) -> TurnAction:
        return self._choose(observation, DECISION_ACTION)

    def choose_replacement(self, observation: TurnObservation, reason: str) -> int:
        return self._choose(observation, DECISION_REPLACEMENT).index


def _action_name(observation: TurnObservation, action: TurnAction) -> str:
    if action.kind == "switch":
        return f"{observation.own_team[action.index].pokemon.name}に交代"
    if action.index is None:
        return "わるあがき"
    return load_move_data()[str(observation.own_active.moves[action.index].move_id)]["name"]


# 点数を大きく動かした特徴を、2つまで並べる（＋は選ぶ理由、－は避ける理由）
def _main_reasons(weights: Dict[str, float], features: Features) -> str:
    effects = []
    for name, value in features.items():
        effect = weights.get(name, 0.0) * value
        if abs(effect) >= REASON_MINIMUM:
            effects.append((effect, name))
    effects.sort(key=lambda entry: -abs(entry[0]))
    texts = [f"{'＋' if effect > 0 else '－'}{name}" for effect, name in effects[:2]]
    return f"（{'、'.join(texts)}）" if texts else ""
