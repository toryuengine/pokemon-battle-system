"""レンタル・並び順・交換の候補を、仮の相手とのモンテカルロ対戦で比べる。考え方・数式・限界は docs/ai-team-evaluation.md。"""
import dataclasses
import math
import random
from dataclasses import dataclass
from typing import Callable, List, Optional, Sequence

from agents.greedy_agent import GreedyAgent
from agents.set_inference import OpponentSampler
from factory import rules
from factory.battle_runner import run_factory_battle
from factory.generation import FactoryPokemon
from factory.observation import FactoryContext


# 候補の1つ（何番目の候補か）を、battles回試してwins回勝った
@dataclass(frozen=True)
class CandidateResult:
    index: int
    wins: int
    battles: int

    @property
    def rate(self) -> float:
        return self.wins / self.battles


# count個の候補を試し、良い順に並べて返す（逐次半減法）
# 最初は全部を少しずつ試し、勝率の低い半分を落としては、残りを多めに試す。同じ合計回数でも、上位の候補を詳しく比べられる
# play(候補の番号, k)は、k番目の条件（相手・乱数）で1回試して勝ったかを返す。どの候補も同じkの条件で比べるので、
# 相手の強さの違いで差が出ることが少ない
def race_candidates(count: int, play: Callable[[int, int], bool], budget: int) -> List[CandidateResult]:
    wins = [0] * count
    battles = [0] * count
    remaining = list(range(count))
    dropped: List[int] = []
    stages = max(1, math.ceil(math.log2(count)))
    for _ in range(stages):
        trials = max(1, budget // (stages * len(remaining)))
        for index in remaining:
            for k in range(battles[index], battles[index] + trials):
                wins[index] += play(index, k)
            battles[index] += trials
        # 残っている候補はどれも同じ回数だけ試しているので、勝った回数で比べられる（同じなら番号が前のもの）
        remaining.sort(key=lambda index: (-wins[index], index))
        keep = math.ceil(len(remaining) / 2)
        dropped = remaining[keep:] + dropped
        remaining = remaining[:keep]
    return [CandidateResult(index, wins[index], battles[index]) for index in remaining + dropped]


# これから戦う相手を、次の対戦と、その周の残りの対戦から混ぜて選ぶ
class UpcomingOpponents:
    # next_shareは、次の対戦の相手を使う割合。残りは、この周のその後の対戦から同じ割合で選ぶ
    # species・itemsは、次の相手が持っていないと分かっている種族・持ち物
    def __init__(self, context: FactoryContext, hint, species: Sequence[int], items: Sequence[Optional[int]],
                 next_share: float):
        self._next = (context, OpponentSampler.before_battle(context, hint, species, items))
        self._next_share = next_share
        self._later = []
        for offset in range(1, rules.BATTLES_PER_ROUND - context.battle_in_round + 1):
            battle_number = context.battle_number + offset
            later = dataclasses.replace(
                context, battle_in_round=context.battle_in_round + offset, battle_number=battle_number,
                win_streak=context.win_streak + offset, is_nejiki=rules.nejiki_kind(battle_number) is not None)
            self._later.append((later, OpponentSampler.before_battle(later, None, (), ())))

    # (対戦の進み具合, 相手の3体)
    def sample(self, rng: random.Random) -> tuple:
        if not self._later or rng.random() < self._next_share:
            context, sampler = self._next
        else:
            context, sampler = rng.choice(self._later)
        return context, sampler.sample(rng)


# 候補の3体を、仮の相手と戦わせて比べる
# make_team(候補の番号, k)は、k番目の条件での候補の3体を返す（交換でもらう個体の中身は、kごとにくじで変わる）
# 自分は貪欲法、相手は原作の相手トレーナーの思考で戦う
def compare_teams(count: int, make_team: Callable[[int, int], Sequence[FactoryPokemon]], opponents: UpcomingOpponents,
                  rng: random.Random, budget: int) -> List[CandidateResult]:
    conditions = []

    def play(index: int, k: int) -> bool:
        while len(conditions) <= k:
            conditions.append((*opponents.sample(rng), rng.getrandbits(64)))
        context, opponent_team, seed = conditions[k]
        result = run_factory_battle(make_team(index, k), GreedyAgent(random.Random(seed)), opponent_team, context, None,
                                    random.Random(seed))
        return result.won

    return race_candidates(count, play, budget)
