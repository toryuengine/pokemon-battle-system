"""探索（search）の選び方を真似る重みを作る（模倣学習。docs/ai-imitation.md）。

    cd src
    # 1. 手本を集める（1戦に数秒掛かるので、partsで分けて並列に走らせる）
    python -m experiments.train_imitation collect --battles 400 --seed 0 --part 0 --parts 4 --out ../training/a0.jsonl
    # 2. 重みを学習して、data/imitation_weights.json に書く
    python -m experiments.train_imitation fit ../training/a*.jsonl
"""
import argparse
import json
import math
import random
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from agents.action_features import SituationReader
from agents.base import DECISION_ACTION, DECISION_REPLACEMENT
from agents.imitation_agent import WEIGHTS_PATH, Weights, choice_probabilities, load_weights, score
from agents.search_agent import SearchAgent
from agents.team_evaluation import CandidateResult
from experiments.compare import make_context, make_teams
from experiments.evaluate import SEED_STRIDE, current_commit, positive_int
from factory.battle_runner import run_factory_battle
from factory.hint import make_hint
from factory.observation import OrderObservation, TurnAction, TurnObservation

# 手本を集める対戦の条件（順番に繰り返す）
CONDITIONS = (1, 2, 3, 4, 5, "silver", 6, "gold")
# 手本を集めるとき、1つの行動を試す回数
TRIALS_PER_ACTION = 30
# 検証に回す対戦の割合（1/5）。同じ対戦の場面が学習と検証に分かれないよう、対戦ごとに分ける
VALIDATION_EVERY = 5


# ---- 手本を集める ----

# 探索しながら、行動ごとの特徴と勝率を記録する Agent
# weightsを渡すと、探索は手本として記録するだけにして、実際の行動はその重みで選ぶ
# （真似る側が自分で招いた場面の手本も集めるため。DAgger と呼ばれる方法）
class RecordingAgent(SearchAgent):
    def __init__(self, rng: random.Random, weights: Optional[Weights] = None, trials: int = TRIALS_PER_ACTION):
        super().__init__(rng)
        self._trials = trials
        self._weights = weights
        self.records: List[dict] = []

    # レンタル・並び順は選ばない（チームは集める側が決める）
    def choose_order(self, observation: OrderObservation) -> Sequence[int]:
        self._forget_battle()
        self._memory.start_battle()
        self._memory.excluded_items = [pokemon.item_id for pokemon in observation.team]
        return range(len(observation.team))

    # 全部の行動を同じ回数ずつ試す。探索の逐次半減法では、早く落とした行動の勝率が、数回だけの、低めに偏った値になり、
    # 行動ごとの勝率を手本にするには向かないため
    def _compare(self, count: int, play: Callable[[int, int], bool]) -> List[CandidateResult]:
        results = []
        for index in range(count):
            wins = 0
            for k in range(self._trials):
                wins += play(index, k)
            results.append(CandidateResult(index, wins, self._trials))
        return sorted(results, key=lambda result: (-result.wins, result.index))

    def _search(self, observation: TurnObservation, actions, advance) -> TurnAction:
        chosen = super()._search(observation, actions, advance)
        reader = SituationReader(observation, self._memory, self._used_move_ids)
        results = {}
        for action, result in self.last_search:
            results[action] = result
        options = [reader.features(action) for action in actions]
        self.records.append({
            "decision": self._decision,
            # actionsの先頭は、貪欲法の選択
            "options": options,
            "rates": [results[action].rate for action in actions],
            "chosen": list(actions).index(chosen),
        })
        if self._weights is None:
            return chosen
        scores = [score(self._weights[self._decision], features) for features in options]
        return actions[scores.index(max(scores))]

    def choose_action(self, observation: TurnObservation) -> TurnAction:
        self._decision = DECISION_ACTION
        return super().choose_action(observation)

    def choose_replacement(self, observation: TurnObservation, reason: str) -> int:
        self._decision = DECISION_REPLACEMENT
        return super().choose_replacement(observation, reason)


# index番目の対戦を行い、手本の一覧を返す
def record_battle(index: int, seed: int, weights: Optional[Weights]) -> List[dict]:
    condition = CONDITIONS[index % len(CONDITIONS)]
    context = make_context(condition)
    own_team, opponent_team = make_teams(condition, random.Random(f"imitation-{seed}-{index}"))
    hint = make_hint(context.round_number, opponent_team)
    agent = RecordingAgent(random.Random(f"imitation-agent-{seed}-{index}"), weights)
    agent.choose_order(OrderObservation(context, tuple(own_team), hint))
    run_factory_battle(own_team, agent, opponent_team, context, hint, random.Random(f"imitation-battle-{seed}-{index}"))
    for record in agent.records:
        record["battle"] = f"{seed}-{index}"
        record["condition"] = condition
    return agent.records


def collect(arguments):
    weights = load_weights() if arguments.actor == "imitation" else None
    path = Path(arguments.out)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as file:
        for index in range(arguments.part, arguments.battles, arguments.parts):
            for record in record_battle(index, arguments.seed, weights):
                file.write(json.dumps(record, ensure_ascii=False) + "\n")
            file.flush()


# ---- 学習 ----

# 手本の割合。勝率の高い行動ほど大きくする。temperatureが小さいほど、いちばん良い行動だけを手本にする
# 勝率がほぼ同じ行動は、どちらを選んでも手本どおりとみなすため（探索の勝率にも誤差がある）
def target_shares(rates: Sequence[float], temperature: float) -> List[float]:
    return choice_probabilities([rate / temperature for rate in rates])


# 手本の割合とのずれ（交差エントロピー）を小さくする重みを、勾配降下法で求める
#   ずれ = -Σ_手本 Σ_行動 手本の割合 × log(選ぶ確率) ÷ 手本の数 + 正則化 × Σ 重み^2 ÷ 2
#   傾き = Σ_手本 Σ_行動 (選ぶ確率 - 手本の割合) × 特徴の値 ÷ 手本の数 + 正則化 × 重み
# 歩幅は、特徴ごとに、これまでの傾きの大きさで割って決める（AdaGrad）。値の大きさや出やすさが違っても進み方が揃う
def fit_weights(records: Sequence[dict], temperature: float = 0.05, steps: int = 300, rate: float = 0.3,
                regularization: float = 0.001) -> Dict[str, float]:
    weights: Dict[str, float] = {}
    targets = []
    for record in records:
        targets.append(target_shares(record["rates"], temperature))
        for features in record["options"]:
            for name in features:
                weights.setdefault(name, 0.0)
    squares = dict.fromkeys(weights, 1e-8)
    for _ in range(steps):
        gradient = {name: regularization * value for name, value in weights.items()}
        for record, target in zip(records, targets):
            probabilities = choice_probabilities([score(weights, features) for features in record["options"]])
            for features, probability, share in zip(record["options"], probabilities, target):
                error = (probability - share) / len(records)
                for name, value in features.items():
                    gradient[name] += error * value
        for name, slope in gradient.items():
            squares[name] += slope * slope
            weights[name] -= rate * slope / math.sqrt(squares[name])
    return weights


# 手本と同じ行動を選んだ割合と、選んだ行動の勝率が手本よりどれだけ低いか（どちらも探索の見積もりで測る）
# weightsがNoneなら、貪欲法の選択（先頭）を調べる
def measure_fit(records: Sequence[dict], weights: Optional[Dict[str, float]]) -> Tuple[float, float]:
    agreed = loss = 0.0
    for record in records:
        index = 0
        if weights is not None:
            scores = [score(weights, features) for features in record["options"]]
            index = scores.index(max(scores))
        agreed += index == record["chosen"]
        loss += record["rates"][record["chosen"]] - record["rates"][index]
    return agreed / len(records), loss / len(records)


def split_records(records: Sequence[dict]) -> Tuple[List[dict], List[dict]]:
    training, validation = [], []
    for record in records:
        index = int(record["battle"].split("-")[1])
        # CONDITIONSの並びと重ならないように、条件の数ごとにまとめて分ける
        is_validation = index // len(CONDITIONS) % VALIDATION_EVERY == 0
        (validation if is_validation else training).append(record)
    return training, validation


def load_records(paths: Sequence[str]) -> List[dict]:
    records = []
    for path in paths:
        with open(path, encoding="utf-8") as file:
            for line in file:
                records.append(json.loads(line))
    return records


def fit(arguments):
    records = load_records(arguments.data)
    weights: Weights = {}
    counts = {}
    for decision in (DECISION_ACTION, DECISION_REPLACEMENT):
        chosen = [record for record in records if record["decision"] == decision]
        training, validation = split_records(chosen)
        weights[decision] = fit_weights(training, arguments.temperature, arguments.steps)
        counts[decision] = len(training)
        print(f"{decision}: 学習 {len(training)}・検証 {len(validation)}")
        for name, used in (("貪欲法", None), ("学習した重み", weights[decision])):
            agreement, loss = measure_fit(validation, used)
            print(f"  {name}: 手本と同じ行動 {agreement:.1%}、手本との勝率の差 {loss:.1%}")
    rounded = {}
    for decision, values in weights.items():
        rounded[decision] = {name: round(values[name], 4) for name in sorted(values)}
    # 書き込むファイル自体の変更で"-dirty"が付かないよう、開く前に調べる
    commit = current_commit()
    with open(arguments.out, "w", encoding="utf-8") as file:
        json.dump({"info": {"commit": commit, "temperature": arguments.temperature, "steps": arguments.steps,
                            "examples": counts}, "weights": rounded}, file, ensure_ascii=False, indent=2)
        file.write("\n")


def main():
    parser = argparse.ArgumentParser(description="探索の選び方を真似る重みを作る")
    commands = parser.add_subparsers(dest="command", required=True)
    collector = commands.add_parser("collect", help="手本を集める")
    collector.add_argument("--battles", type=positive_int, default=400)
    collector.add_argument("--seed", type=int, default=0)
    collector.add_argument("--part", type=int, default=0)
    collector.add_argument("--parts", type=positive_int, default=1)
    collector.add_argument("--actor", choices=("search", "imitation"), default="search",
                           help="実際の行動を選ぶ側（imitationなら、今の重みで行動した場面の手本を集める）")
    collector.add_argument("--out", required=True)
    collector.set_defaults(run=collect)
    fitter = commands.add_parser("fit", help="重みを学習する")
    fitter.add_argument("data", nargs="+")
    fitter.add_argument("--temperature", type=float, default=0.05)
    fitter.add_argument("--steps", type=positive_int, default=300)
    fitter.add_argument("--out", default=str(WEIGHTS_PATH))
    fitter.set_defaults(run=fit)
    arguments = parser.parse_args()
    arguments.run(arguments)


if __name__ == "__main__":
    main()
