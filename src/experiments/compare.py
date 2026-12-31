"""複数の Agent を同じ条件・同じシードで走らせて、並べて比べる（CLAUDE.md 4・5節）。

    cd src
    python -m experiments.compare streak --agents random-noswitch greedy --challenges 1000 --seed 0
    python -m experiments.compare battle --agents random-noswitch greedy --rounds 1 3 5 --battles 1000 --seed 0

- streak: 負けるまで挑戦させて、平均連勝数を比べる
- battle: 相手の周（構成・個体値・思考）を揃えて、1戦単位の勝率を比べる。両者のチームも全 Agent で同じにするので、
  レンタル・交換の上手さは入らず、並び順と対戦中の判断だけの差になる

差は、最初に書いた Agent を基準にして出す。95%信頼区間が0をまたいでいれば、偶然の差かもしれない。
"""
import argparse
import random
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Union

from agents.registry import AGENTS, make_agent
from experiments.evaluate import (SEED_STRIDE, EvaluationSummary, add_nejiki_bug_argument, add_opponent_argument,
                                  current_commit, evaluate, make_opponent, positive_int)
from experiments.stats import margin_95, mean, paired_difference, win_rate_interval
from factory import rules
from factory.battle_runner import run_factory_battle
from factory.generation import FactoryPokemon, generate_opponent_team, generate_rental_candidates
from factory.hint import make_hint
from factory.observation import FactoryContext, OrderObservation

# ネジキ戦の指定 → 連勝の何戦目か
_NEJIKI_BATTLE_NUMBERS = {kind: number for number, kind in rules.NEJIKI_BATTLES.items()}


# 対戦の条件。周の番号か、ネジキ戦（"silver"/"gold"）
Condition = Union[int, str]


def condition_text(condition: Condition) -> str:
    return f"{condition}周目" if isinstance(condition, int) else f"ネジキ戦({condition})"


# コマンドラインの引数用。1以上の整数か、silver・gold
def parse_condition(text: str) -> Condition:
    return text if text in _NEJIKI_BATTLE_NUMBERS else positive_int(text)


# 1戦単位の勝率を測るときの、1つの Agent・1つの条件の結果。winsは1戦ごとの勝ち（1）・負け（0）
@dataclass
class BattleResults:
    agent: str
    condition: Condition
    wins: List[int] = field(default_factory=list)
    draws: int = 0
    timeouts: int = 0

    @property
    def win_rate(self) -> float:
        return mean(self.wins)


# conditionの対戦の進み具合。普通の周は第1戦、ネジキ戦はその戦番号とする
def make_context(condition: Condition) -> FactoryContext:
    if isinstance(condition, int):
        battle_number = (condition - 1) * rules.BATTLES_PER_ROUND + 1
    else:
        battle_number = _NEJIKI_BATTLE_NUMBERS[condition]
    win_streak = battle_number - 1
    return FactoryContext(rules.round_number_of(win_streak), rules.battle_in_round_of(win_streak), win_streak,
                          battle_number, 0, not isinstance(condition, int))


# conditionの相手が使う手持ちの周が、その周ちょうどになるトレーナーの番号（ネジキ戦ならその種類）
# 実際のファクトリーでは、前後の周の手持ちの相手も混ざる（rules.opponent_trainer_ids）が、条件を揃えるために混ぜない
def opponent_trainer_of(condition: Condition) -> Union[int, str]:
    if not isinstance(condition, int):
        return condition
    trainer_id = 0
    while rules.round_of_trainer(trainer_id) < min(condition, rules.round_of_trainer(10 ** 6)):
        trainer_id += 1
    return trainer_id


# 1戦分の両者のチーム。自分の3体は、その周のレンタル候補6体（強いポケモン無し）のうちの3体
def make_teams(condition: Condition, rng: random.Random) -> tuple:
    context = make_context(condition)
    candidates = generate_rental_candidates(context.round_number, 0, rng)
    own_team: List[FactoryPokemon] = rng.sample(candidates, rules.TEAM_SIZE)
    return own_team, generate_opponent_team(opponent_trainer_of(condition), candidates, rng)


# agent_nameの Agent に、conditionの相手とbattles回戦わせる
# チームと対戦の乱数は、シードと対戦の番号だけで決まるので、どの Agent でも同じになる
def measure_battles(agent_name: str, condition: Condition, battles: int, seed: int,
                    opponent_name: Optional[str] = None) -> BattleResults:
    results = BattleResults(agent_name, condition)
    context = make_context(condition)
    for index in range(battles):
        own_team, opponent_team = make_teams(condition, random.Random(seed * SEED_STRIDE + index))
        agent = make_agent(agent_name, random.Random(f"agent-{seed}-{index}"))
        hint = make_hint(context.round_number, opponent_team)
        order = agent.choose_order(OrderObservation(context, tuple(own_team), hint))
        ordered_team = []
        for position in order:
            ordered_team.append(own_team[position])
        result = run_factory_battle(ordered_team, agent, opponent_team, context, hint,
                                    random.Random(f"battle-{seed}-{index}"),
                                    opponent_agent=make_opponent(opponent_name, seed, index))
        results.wins.append(int(result.won))
        results.draws += result.is_draw
        results.timeouts += result.timed_out
    return results


# ---- 表示 ----

def _margin_text(margin: Optional[float], digits: int = 2) -> str:
    return "" if margin is None else f" ±{margin:.{digits}f}"


def _rate_text(attempts: Optional[Sequence[int]]) -> str:
    return "-" if not attempts else f"{attempts[1] / attempts[0]:.1%}（{attempts[1]}/{attempts[0]}）"


# 差の文。信頼区間が0をまたいでいれば、はっきりした差とは言えない
def _difference_text(difference: float, margin: Optional[float], scale: float, unit: str, digits: int) -> str:
    text = f"{difference * scale:+.{digits}f}{unit}"
    if margin is None:
        return text
    verdict = "差あり" if abs(difference) > margin else "偶然かもしれない"
    return f"{text} ±{margin * scale:.{digits}f}（{verdict}）"


def format_streaks(summaries: Sequence[EvaluationSummary]) -> str:
    baseline = summaries[0]
    lines = ["agent | 平均連勝数（±は95%信頼区間） | 最大 | 1周目クリア | 2周目クリア | ネジキ戦(silver) | "
             f"{baseline.agent} との差"]
    for summary in summaries:
        difference = "-"
        if summary is not baseline:
            difference = _difference_text(*paired_difference(summary.win_streaks, baseline.win_streaks), 1, "", 2)
        lines.append(" | ".join([
            summary.agent, f"{summary.mean_win_streak:.2f}{_margin_text(margin_95(summary.win_streaks))}",
            str(max(summary.win_streaks)), _rate_text(summary.round_attempts.get(1)),
            _rate_text(summary.round_attempts.get(2)), _rate_text(summary.nejiki_attempts.get("silver")), difference]))
    return "\n".join(lines)


def format_battles(results: Sequence[BattleResults]) -> str:
    lines = []
    # 条件ごとの、最初の Agent の結果
    baselines: Dict[Condition, BattleResults] = {}
    for result in results:
        if result.condition not in baselines:
            baselines[result.condition] = result
            lines.append(f"[{condition_text(result.condition)}]  agent | 勝率（95%信頼区間） | 引き分け・ターン上限 | "
                         f"{result.agent} との差")
        baseline = baselines[result.condition]
        low, high = win_rate_interval(sum(result.wins), len(result.wins))
        difference = "-"
        if result is not baseline:
            difference = _difference_text(*paired_difference(result.wins, baseline.wins), 100, "ポイント", 1)
        lines.append(f"  {result.agent} | {result.win_rate:.1%}（{low:.1%}〜{high:.1%}） | "
                     f"{result.draws}・{result.timeouts} | {difference}")
    return "\n".join(lines)


def main(arguments: Optional[Sequence[str]] = None):
    parser = argparse.ArgumentParser(description="複数の Agent を同じ条件・同じシードで比べる")
    sub = parser.add_subparsers(dest="mode", required=True)
    streak_parser = sub.add_parser("streak", help="平均連勝数を比べる")
    streak_parser.add_argument("--challenges", type=positive_int, default=1000)
    streak_parser.add_argument("--max-battles", type=positive_int, default=None, help="1回の挑戦を打ち切る戦数")
    add_nejiki_bug_argument(streak_parser)
    battle_parser = sub.add_parser("battle", help="相手の周を揃えて、1戦単位の勝率を比べる")
    battle_parser.add_argument("--rounds", type=parse_condition, nargs="+", default=[1, 2, 3, 4, 5],
                               help="相手の周の番号、またはネジキ戦（silver・gold）")
    battle_parser.add_argument("--battles", type=positive_int, default=1000, help="1つの条件あたりの対戦数")
    for mode_parser in (streak_parser, battle_parser):
        mode_parser.add_argument("--agents", choices=sorted(AGENTS), nargs="+", required=True)
        mode_parser.add_argument("--seed", type=int, default=0)
        add_opponent_argument(mode_parser)
    args = parser.parse_args(arguments)

    start = time.perf_counter()
    count = f"challenges={args.challenges}" if args.mode == "streak" else f"battles={args.battles}"
    print(f"seed={args.seed} {count} opponent={args.opponent or '原作の相手トレーナー'} commit={current_commit()}")
    if args.mode == "streak":
        summaries = []
        for agent_name in args.agents:
            summaries.append(evaluate(agent_name, args.challenges, args.seed, args.max_battles, args.nejiki_bug,
                                      args.opponent))
        print(format_streaks(summaries))
    else:
        results = []
        for condition in args.rounds:
            for agent_name in args.agents:
                results.append(measure_battles(agent_name, condition, args.battles, args.seed, args.opponent))
        print(format_battles(results))
    print(f"時間: {time.perf_counter() - start:.1f}秒")


if __name__ == "__main__":
    main()
