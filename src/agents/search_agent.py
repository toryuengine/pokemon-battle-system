"""対戦中の行動を、先を試して選ぶ Agent（CLAUDE.md 6節の4）。

選べる行動（技・交代）を1つずつ、推測した相手との仮の対戦で決着まで試し、勝率のいちばん高いものを選ぶ。
レンタル・並び順・交換は TeamEvaluatingAgent のままなので、greedy-team との成績の差が、そのまま探索の効果になる。
考え方・結果・限界は docs/ai-search.md。
"""
import random
from typing import Callable, List, Optional, Sequence, Tuple

from agents.base import DECISION_ACTION, DECISION_REPLACEMENT
from agents.greedy_agent import GreedyAgent
from agents.imitation_agent import ImitationAgent
from agents.set_inference import OpponentSampler
from agents.team_agent import TeamEvaluatingAgent
from agents.team_evaluation import CandidateResult, race_candidates
from agents.win_rate import build_current_battle
from battlelogic.battle import Battle
from factory.observation import ACTION_SWITCH, OWNER_OPPONENT, TurnAction, TurnObservation
from readpokemondata import load_move_data


# 仮の対戦で、最初の1手の後をどう進めるか
ROLLOUT_GREEDY = "greedy"
ROLLOUT_IMITATION = "imitation"


# 仮の対戦の自分の側。最初の1回だけ決められた行動をし、その後はpolicyに任せる（省略すると貪欲法）
class FirstActionAgent:
    def __init__(self, rng: random.Random, first_action: TurnAction, policy: Optional[GreedyAgent] = None):
        self._policy = policy if policy is not None else GreedyAgent(rng)
        self._first_action: Optional[TurnAction] = first_action

    def _take_first_action(self, observation: TurnObservation) -> Optional[TurnAction]:
        action, self._first_action = self._first_action, None
        # 観測に写しきれない状態のせいで、仮の対戦では選べないことがある。そのときはpolicyに任せる
        if action not in observation.legal_actions:
            return None
        self._policy.remember_events(observation)
        return action

    def choose_action(self, observation: TurnObservation) -> TurnAction:
        first = self._take_first_action(observation)
        return first if first is not None else self._policy.choose_action(observation)

    def choose_replacement(self, observation: TurnObservation, reason: str) -> int:
        first = self._take_first_action(observation)
        return first.index if first is not None else self._policy.choose_replacement(observation, reason)


class SearchAgent(TeamEvaluatingAgent):
    # action_battlesは、1回の行動を選ぶのに試す仮の対戦の合計
    # rolloutは、最初の1手の後の進め方（ROLLOUT_GREEDY・ROLLOUT_IMITATION）
    def __init__(self, rng: random.Random, action_battles: int = 120, rollout: str = ROLLOUT_GREEDY, **team_options):
        super().__init__(rng, **team_options)
        self.rollout = rollout
        self.action_battles = action_battles
        self._action_reasons: List[str] = []
        self._is_searched = False
        # 直前の探索で試した行動と、その結果（勝率の高い順）。模倣学習の手本にする
        self.last_search: List[Tuple[TurnAction, CandidateResult]] = []

    def has_reason(self, decision: str) -> bool:
        if decision in (DECISION_ACTION, DECISION_REPLACEMENT) and self._is_searched:
            return True
        return super().has_reason(decision)

    def explain_action(self) -> List[str]:
        return list(self._action_reasons) if self._is_searched else super().explain_action()

    # 最初の1手の後を任せる Agent。模倣学習の重みを使うときは、速さのため、相手のセットは確率のいちばん高い1つだけを考える
    def _make_rollout_policy(self, rng: random.Random) -> GreedyAgent:
        if self.rollout == ROLLOUT_GREEDY:
            return GreedyAgent(rng)
        policy = ImitationAgent(rng, max_hypotheses=1)
        policy.see_memory(self._memory)
        return policy

    # count個の行動を試し、勝率の高い順に並べる（模倣学習の手本を集めるときは、試し方を変える）
    def _compare(self, count: int, play: Callable[[int, int], bool]) -> List[CandidateResult]:
        return race_candidates(count, play, self.action_battles)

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
                                          FirstActionAgent(rng, actions[index], self._make_rollout_policy(rng)))
            if not advance(battle):
                battle.run_to_end()
            return battle.get_winning_trainer(draw_winner=battle.trainer2) is battle.trainer1

        results = self._compare(len(actions), play)
        self._is_searched = True
        self.last_search = [(actions[result.index], result) for result in results]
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

    # 倒れた後・とんぼがえり・バトンタッチで出す個体も、同じように試して選ぶ
    def choose_replacement(self, observation: TurnObservation, reason: str) -> int:
        self._is_searched = False
        greedy = TurnAction.switch(super().choose_replacement(observation, reason))
        if len(observation.legal_actions) == 1:
            return greedy.index
        actions = [greedy] + [action for action in observation.legal_actions if action != greedy]

        # 瀕死なら、ターン終了時の処理は済んでいるので、両者の倒れた個体の代わりを出すところから始める
        def advance_from_faint(battle: Battle) -> bool:
            battle.resolve_faints()
            return battle.is_battle_over()

        # とんぼがえり・バトンタッチなら、交代するところから始め、そのターンの残りを済ませる
        opponent_acted = self._memory.acted_turns.get(OWNER_OPPONENT) == observation.turn

        def advance_from_self_switch(battle: Battle) -> bool:
            opponent = battle.pokemon2
            if not opponent_acted and not battle.is_fainted(opponent):
                # 相手は、交代する前の個体に向けて技を選んでいる。何を選んだかは見えないので、相手の思考で選ぶ
                opponent.current_status.selected_move_this_turn = battle.select_move(opponent)
                # とんぼがえりを本体に受けた相手は、きあいパンチを出せない
                if reason == "u_turn" and not battle.has_substitute(opponent):
                    opponent.current_status.damaged_by_this_turn = battle.pokemon1
            new_index = battle.choose_replacement(battle.trainer1, reason)
            return battle.resume_self_switch(battle.trainer1, new_index, reason)

        advance = advance_from_faint if reason == "faint" else advance_from_self_switch
        return self._search(observation, actions, advance).index
