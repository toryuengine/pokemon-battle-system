"""対戦中の行動を、先を試して選ぶ Agent（CLAUDE.md 6節の4）。

選べる行動（技・交代）を1つずつ、推測した相手との仮の対戦で決着まで試し、勝率のいちばん高いものを選ぶ。
レンタル・並び順・交換は TeamEvaluatingAgent のままなので、greedy-team との成績の差が、そのまま探索の効果になる。
考え方・結果・限界は docs/ai-search.md。
"""
import random
from typing import Callable, List, Optional, Sequence

from agents.base import DECISION_ACTION, DECISION_REPLACEMENT
from agents.greedy_agent import GreedyAgent
from agents.set_inference import OpponentSampler
from agents.team_agent import TeamEvaluatingAgent
from agents.team_evaluation import CandidateResult, race_candidates
from agents.win_rate import build_current_battle
from battlelogic.battle import Battle
from factory.observation import ACTION_SWITCH, TurnAction, TurnObservation
from readpokemondata import load_move_data


# 最初の1回だけ決められた行動をし、その後は貪欲法で選ぶ（仮の対戦の自分の側）
class FirstActionAgent(GreedyAgent):
    def __init__(self, rng: random.Random, first_action: TurnAction):
        super().__init__(rng)
        self._first_action: Optional[TurnAction] = first_action

    def _take_first_action(self, observation: TurnObservation) -> Optional[TurnAction]:
        action, self._first_action = self._first_action, None
        # 観測に写しきれない状態のせいで、仮の対戦では選べないことがある。そのときは貪欲法に任せる
        return action if action in observation.legal_actions else None

    def choose_action(self, observation: TurnObservation) -> TurnAction:
        first = self._take_first_action(observation)
        if first is None:
            return super().choose_action(observation)
        self._remember_events(observation)
        return first

    def choose_replacement(self, observation: TurnObservation, reason: str) -> int:
        first = self._take_first_action(observation)
        if first is None:
            return super().choose_replacement(observation, reason)
        self._remember_events(observation)
        return first.index


class SearchAgent(TeamEvaluatingAgent):
    # action_battlesは、1回の行動を選ぶのに試す仮の対戦の合計
    def __init__(self, rng: random.Random, action_battles: int = 120, **team_options):
        super().__init__(rng, **team_options)
        self.action_battles = action_battles
        self._action_reasons: List[str] = []
        self._is_searched = False

    def has_reason(self, decision: str) -> bool:
        if decision in (DECISION_ACTION, DECISION_REPLACEMENT) and self._is_searched:
            return True
        return super().has_reason(decision)

    def explain_action(self) -> List[str]:
        return list(self._action_reasons) if self._is_searched else super().explain_action()

    # actionsを、仮の対戦で試して比べる。advanceは、組み立てた対戦を、最初の行動から1区切り進めて、終わればTrueを返す
    def _search(self, observation: TurnObservation, actions: Sequence[TurnAction],
                advance: Callable[[Battle], bool]) -> TurnAction:
        sampler = OpponentSampler.from_turn(observation, self._memory.excluded_items)
        conditions = []

        # どの行動も、k番目は同じ相手・同じ乱数のシードで試す
        def play(index: int, k: int) -> bool:
            while len(conditions) <= k:
                conditions.append((sampler.sample(self.rng), self.rng.getrandbits(64)))
            opponent_team, seed = conditions[k]
            rng = random.Random(seed)
            battle = build_current_battle(observation, opponent_team, self._memory, rng,
                                          FirstActionAgent(rng, actions[index]))
            if not advance(battle):
                battle.run_to_end()
            return battle.get_winning_trainer(draw_winner=battle.trainer2) is battle.trainer1

        results = race_candidates(len(actions), play, self.action_battles)
        self._is_searched = True
        self._action_reasons = []
        for result in results:
            self._action_reasons.append(self._reason_text(observation, actions[result.index], result))
        return actions[results[0].index]

    @staticmethod
    def _reason_text(observation: TurnObservation, action: TurnAction, result: CandidateResult) -> str:
        if action.kind == ACTION_SWITCH:
            name = f"{observation.own_team[action.index].pokemon.name}に交代"
        elif action.index is None:
            name = "わるあがき"
        else:
            name = load_move_data()[str(observation.own_active.moves[action.index].move_id)]["name"]
        return f"{name}: 仮の対戦での勝率 約{result.rate:.0%}（{result.battles}戦）"

    def choose_action(self, observation: TurnObservation) -> TurnAction:
        self._is_searched = False
        greedy = super().choose_action(observation)
        if len(observation.legal_actions) == 1:
            return greedy
        # 勝率が同じなら貪欲法の選択になるよう、先頭に置く
        actions = [greedy] + [action for action in observation.legal_actions if action != greedy]
        # 観測はターンの頭（start_turnの後）のものなので、そのターンの行動から始める
        return self._search(observation, actions, lambda battle: battle.resolve_turn(*battle.choose_actions()))

    # 倒れた後に出す個体も、同じように試して選ぶ
    # とんぼがえり・バトンタッチは技の途中で、仮の対戦をそこから始められないので、貪欲法で選ぶ
    def choose_replacement(self, observation: TurnObservation, reason: str) -> int:
        self._is_searched = False
        greedy = TurnAction.switch(super().choose_replacement(observation, reason))
        if reason != "faint" or len(observation.legal_actions) == 1:
            return greedy.index
        actions = [greedy] + [action for action in observation.legal_actions if action != greedy]

        # ターン終了時の処理は済んでいるので、両者の倒れた個体の代わりを出すところから始める
        def advance(battle: Battle) -> bool:
            battle.resolve_faints()
            return battle.is_battle_over()

        return self._search(observation, actions, advance).index
