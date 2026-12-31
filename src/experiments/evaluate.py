"""Agent にファクトリーを多数回挑戦させ、成績（CLAUDE.md 5節の評価指標）を出す。

    cd src
    python -m experiments.evaluate --agent random --challenges 1000 --seed 0

挑戦ごとに、ファクトリー（ポケモンの生成・対戦の乱数）と Agent に別々の乱数を渡す。ファクトリー側の乱数は
シードと挑戦の番号だけで決まるので、違う Agent でも同じシードなら最初のレンタル候補・相手は同じになる
（判断が変わればそれ以降の乱数の進み方は変わる）。
"""
import argparse
import random
import subprocess
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from agents.base import FactoryAgent
from agents.registry import AGENTS
from experiments.stats import margin_95
from factory import rules
from factory.challenge import ChallengeResult, FactoryChallenge

# 挑戦の番号ごとの乱数のシードを作るときの倍数（シードが違えば挑戦の乱数が重ならないように）
SEED_STRIDE = 1_000_003

@dataclass
class EvaluationSummary:
    agent: str
    seed: int
    challenges: int
    commit: str
    nejiki_bug: bool = False
    # 相手トレーナーにした Agent の名前。Noneなら原作の相手トレーナーの思考
    opponent: Optional[str] = None
    win_streaks: List[int] = field(default_factory=list)
    # 周の番号 → (その周に挑んだ回数, クリアした回数)。max_battlesで途中で打ち切った周は、どちらになるか分からないので数えない
    round_attempts: Dict[int, List[int]] = field(default_factory=dict)
    # "silver"/"gold" → (挑んだ回数, 勝った回数)
    nejiki_attempts: Dict[str, List[int]] = field(default_factory=dict)
    battles: int = 0
    draws: int = 0
    timeouts: int = 0
    elapsed_seconds: float = 0.0

    @property
    def mean_win_streak(self) -> float:
        return sum(self.win_streaks) / len(self.win_streaks)

    def add(self, result: ChallengeResult):
        self.win_streaks.append(result.win_streak)
        for record in result.battles:
            self.battles += 1
            self.draws += record.is_draw
            self.timeouts += record.timed_out
            if record.battle_in_round == 1:
                self.round_attempts.setdefault(record.round_number, [0, 0])[0] += 1
            if record.won and record.battle_in_round == rules.BATTLES_PER_ROUND:
                self.round_attempts[record.round_number][1] += 1
            if record.nejiki is not None:
                attempts = self.nejiki_attempts.setdefault(record.nejiki, [0, 0])
                attempts[0] += 1
                attempts[1] += record.won
        last = result.battles[-1]
        if not result.lost and last.battle_in_round != rules.BATTLES_PER_ROUND:
            attempts = self.round_attempts[last.round_number]
            attempts[0] -= 1
            # 打ち切った挑戦しか無い周は、クリア率を出せないので表示しない
            if attempts[0] == 0:
                del self.round_attempts[last.round_number]

    def format(self) -> str:
        margin = margin_95(self.win_streaks)
        margin_text = "" if margin is None else f" ±{margin:.3f}（95%信頼区間）"
        lines = [
            f"agent={self.agent} seed={self.seed} challenges={self.challenges} commit={self.commit}"
            + (f" opponent={self.opponent}" if self.opponent else "")
            + ("  ネジキのバグを再現" if self.nejiki_bug else ""),
            f"平均連勝数: {self.mean_win_streak:.3f}{margin_text}（最大 {max(self.win_streaks)}）",
            f"対戦数: {self.battles}（引き分け {self.draws}・ターン上限 {self.timeouts}）  時間: {self.elapsed_seconds:.1f}秒",
        ]
        for round_number in sorted(self.round_attempts):
            attempts, cleared = self.round_attempts[round_number]
            lines.append(f"  {round_number}周目: 挑戦 {attempts} 回・クリア {cleared} 回（{cleared / attempts:.1%}）")
        for kind in ("silver", "gold"):
            if kind in self.nejiki_attempts:
                attempts, won = self.nejiki_attempts[kind]
                lines.append(f"  ネジキ戦({kind}): {attempts} 戦 {won} 勝（{won / attempts:.1%}）")
        return "\n".join(lines)


def current_commit() -> str:
    try:
        # コミットしていない変更があれば末尾に"-dirty"が付く
        return subprocess.run(["git", "describe", "--always", "--dirty"], capture_output=True, text=True,
                              check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


# 相手トレーナーにする Agent。名前がNoneなら、原作の相手トレーナーの思考を使う（None）
def make_opponent(name: Optional[str], seed: int, index: int) -> Optional[FactoryAgent]:
    return None if name is None else AGENTS[name](random.Random(f"opponent-{seed}-{index}"))


# agent_nameの Agent に challenges 回挑戦させる。max_battlesを渡すと、1回の挑戦をその戦数で打ち切る
def evaluate(agent_name: str, challenges: int, seed: int, max_battles: Optional[int] = None,
             nejiki_bug: bool = False, opponent_name: Optional[str] = None) -> EvaluationSummary:
    if challenges < 1 or (max_battles is not None and max_battles < 1):
        raise ValueError(f"challenges and max_battles must be 1 or more: {challenges}, {max_battles}")
    make_agent = AGENTS[agent_name]
    summary = EvaluationSummary(agent_name, seed, challenges, current_commit(), nejiki_bug, opponent_name)
    start = time.perf_counter()
    for index in range(challenges):
        factory_rng = random.Random(seed * SEED_STRIDE + index)
        agent_rng = random.Random(f"agent-{seed}-{index}")
        challenge = FactoryChallenge(make_agent(agent_rng), factory_rng, nejiki_bug=nejiki_bug,
                                     opponent_agent=make_opponent(opponent_name, seed, index))
        summary.add(challenge.play_challenge(max_battles=max_battles))
    summary.elapsed_seconds = time.perf_counter() - start
    return summary


# --nejiki-bug を足す（CLIの各モードでも使う）
def add_nejiki_bug_argument(parser: argparse.ArgumentParser):
    parser.add_argument("--nejiki-bug", action="store_true",
                        help="21戦目のネジキが49戦目用のセットを使う、プラチナの一部の版のバグを再現する")


# --opponent を足す（CLIの各モードでも使う）
def add_opponent_argument(parser: argparse.ArgumentParser):
    parser.add_argument("--opponent", choices=sorted(AGENTS), default=None,
                        help="相手トレーナーにする Agent（省くと、原作の相手トレーナーの思考）")


# コマンドラインの引数用。1以上の整数だけを受け付ける
def positive_int(text: str) -> int:
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError(f"1以上の整数を指定してください: {text}")
    return value


def main():
    parser = argparse.ArgumentParser(description="Agent にバトルファクトリーを多数回挑戦させて成績を出す")
    parser.add_argument("--agent", choices=sorted(AGENTS), default="random")
    parser.add_argument("--challenges", type=positive_int, default=1000)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--max-battles", type=positive_int, default=None, help="1回の挑戦を打ち切る戦数")
    add_nejiki_bug_argument(parser)
    add_opponent_argument(parser)
    args = parser.parse_args()
    print(evaluate(args.agent, args.challenges, args.seed, args.max_battles, args.nejiki_bug,
                   args.opponent).format())


if __name__ == "__main__":
    main()
