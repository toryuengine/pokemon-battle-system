"""相手の各個体が、その種族の4つのセットのどれかを、見えた情報から確率で出す（ベイズの定理）。

考え方・数式・前提・限界は docs/ai-set-inference.md。使うのは観測だけ。
"""
import dataclasses
import itertools
import random
from collections import Counter
from dataclasses import dataclass
from typing import Collection, Dict, List, Optional, Sequence, Tuple, Union

from factory import rules
from factory.generation import FactoryPokemon, make_factory_pokemon, pick_set, round_pool
from factory.hint import Hint, most_common_type
from factory.observation import FactoryContext, TurnObservation
from readpokemondata import load_nejiki_pool, load_pokemon_data

# 相手の手持ちの出どころ。何周目の構成・個体値か、ネジキ戦なら"silver"/"gold"
Source = Union[int, str]


# 相手の1体についての、1つの仮説（どのセットで、個体値はいくつか）と、その確率
@dataclass(frozen=True)
class SetHypothesis:
    indivisual_id: int
    iv: int
    probability: float


# 出どころの事前確率。相手トレーナーは範囲の中から同じ確率で選ばれるので、人数の割合になる
# （周の中で同じ人は2度出ないので、本当は戦うごとに少しずつ変わるが、無視する）
def source_prior(context: FactoryContext) -> Dict[Source, float]:
    if context.is_nejiki:
        return {rules.nejiki_kind(context.battle_number): 1.0}
    trainers = rules.opponent_trainer_ids(context.round_number, context.battle_in_round)
    counts = Counter(rules.round_of_trainer(trainer_id) for trainer_id in trainers)
    return {source: count / len(trainers) for source, count in counts.items()}


def _pool_of(source: Source) -> List[Tuple[int, int]]:
    return load_nejiki_pool(source) if source in rules.NEJIKI_IV else round_pool(source)


def _iv_of(source: Source) -> int:
    return rules.NEJIKI_IV[source] if source in rules.NEJIKI_IV else rules.iv_for_round(source)


# 手持ちの位置ごとに、見えた情報（種族・技・持ち物）をまとめたもの
@dataclass
class _Evidence:
    pokemon_id: int
    move_ids: set
    item_id: Optional[int] = None
    first_move_id: Optional[int] = None

    # このセットだとしたら、見えた情報と矛盾しないか
    def allows(self, set_data: dict) -> bool:
        return (self.move_ids <= set(set_data["move"])
                and (self.item_id is None or self.item_id == set_data["item"])
                and (self.first_move_id is None or self.first_move_id == set_data["move"][0]))


# 観測とヒントから、分かっている個体の情報を集める。まだ場に出ていなくても、ヒントで名前が分かっていれば入れる
def _collect_evidence(observation: TurnObservation) -> Dict[int, _Evidence]:
    evidence = {}
    for view in observation.opponent_seen:
        evidence[view.party_index] = _Evidence(view.pokemon_id, set(view.revealed_move_ids), view.revealed_item_id)
    _add_hint(evidence, observation.hint)
    return evidence


# 対戦前ヒントで分かること（種族・先発の1番目の技）を足す
def _add_hint(evidence: Dict[int, _Evidence], hint: Optional[Hint]):
    if hint is None:
        return
    for party_index, pokemon_id in enumerate(hint.pokemon_ids or ()):
        evidence.setdefault(party_index, _Evidence(pokemon_id, set()))
    # 技のヒントは、先発（手持ちの先頭）の1番目の技
    if hint.move_id is not None and 0 in evidence:
        evidence[0].first_move_id = hint.move_id


# 出どころが分からないとき（Agent が相手トレーナーの側にいる）・説明できる仮説が1つも無いとき（ネジキのバグ等）の代わり
# 出どころは考えず、見えた情報と矛盾しないセットを、どれも同じ確率とする
def _infer_without_source(evidence: Dict[int, _Evidence], iv: int) -> Dict[int, List[SetHypothesis]]:
    result = {}
    for party_index, known in evidence.items():
        sets = load_pokemon_data()[known.pokemon_id]["indivisual"]
        possible = [index for index, set_data in enumerate(sets) if known.allows(set_data)] or list(range(len(sets)))
        result[party_index] = [SetHypothesis(index, iv, 1 / len(possible)) for index in possible]
    return result


# 自分の3体の持ち物と、excluded_items。相手はこれを持っていない
def _unavailable_items(observation: TurnObservation, excluded_items: Collection[int]) -> set:
    items = set(excluded_items) | {view.pokemon.item_id for view in observation.own_team}
    items.discard(None)
    return items


# 分かっている個体全員のセットの組み合わせを、あり得るもの全部、(重み, 出どころ, {手持ちの位置: セット})で返す
#   P(出どころ, 3体のセット | 見えた情報) ∝ P(出どころ) × Π(1 ÷ 出どころのセットの数) × [矛盾しなければ1、するなら0]
def _joint_hypotheses(context: FactoryContext, evidence: Dict[int, _Evidence],
                      unavailable_items: set) -> List[Tuple[float, Source, Dict[int, int]]]:
    entries = load_pokemon_data()
    joints = []
    for source, prior in source_prior(context).items():
        pool = _pool_of(source)
        pool_size = sum(entries[pokemon_id]["indivisual"][index]["item"] not in unavailable_items
                        for pokemon_id, index in pool)
        # 個体ごとに、この出どころであり得るセット
        candidates: List[Sequence[int]] = []
        for known in evidence.values():
            sets = entries[known.pokemon_id]["indivisual"]
            candidates.append([index for pokemon_id, index in pool if pokemon_id == known.pokemon_id
                               and sets[index]["item"] not in unavailable_items and known.allows(sets[index])])
        # 3体の組み合わせを全部調べ、持ち物が重なるもの（アイテムクローズ）を除く
        weight = prior / pool_size ** len(evidence)
        for combination in itertools.product(*candidates):
            items = [entries[known.pokemon_id]["indivisual"][index]["item"]
                     for known, index in zip(evidence.values(), combination)]
            if len(set(items)) == len(items):
                joints.append((weight, source, dict(zip(evidence, combination))))
    return joints


# 相手の手持ちの位置 → 仮説の一覧（確率の高い順。合計は1）
# excluded_itemsは、相手が持っていないと分かっている持ち物（自分の3体の分は、渡さなくても除く）
def infer_opponent_sets(observation: TurnObservation,
                        excluded_items: Collection[int] = ()) -> Dict[int, List[SetHypothesis]]:
    evidence = _collect_evidence(observation)
    # ヒントが無いのは、相手トレーナーの側から、プレイヤーのレンタルを見ているとき。出どころが分からない
    joints = [] if observation.hint is None else \
        _joint_hypotheses(observation.context, evidence, _unavailable_items(observation, excluded_items))
    if not joints:
        return _infer_without_source(evidence, rules.iv_for_round(observation.context.round_number))
    weights: Dict[int, Counter] = {party_index: Counter() for party_index in evidence}
    for weight, source, assignment in joints:
        for party_index, index in assignment.items():
            weights[party_index][(index, _iv_of(source))] += weight
    total = sum(weight for weight, _, _ in joints)
    result = {}
    for party_index, counter in weights.items():
        result[party_index] = [SetHypothesis(index, iv, weight / total)
                               for (index, iv), weight in counter.most_common()]
    return result


# 相手の3体を、見えた情報から考えられる確率どおりに、くじで作る（仮の対戦を組み立てるため）
class OpponentSampler:
    # 「最も多いタイプ」のヒントに合うまで引き直す回数の上限
    MAX_TRIES = 200

    # evidenceは相手の手持ちの位置 → 見えた情報。species・itemsは、相手が持っていないと分かっている種族・持ち物
    # knows_source=Falseなら、相手の出どころを考えない（相手トレーナーの側から見ているとき）
    def __init__(self, context: FactoryContext, hint: Optional[Hint], evidence: Dict[int, _Evidence],
                 species: Collection[int], items: Collection[int], team_size: int = rules.TEAM_SIZE,
                 knows_source: bool = True):
        self._round_number = context.round_number
        self._hint = hint
        self._evidence = evidence
        self._species = set(species)
        self._items = set(items) - {None}
        self._team_size = team_size
        self._joints = _joint_hypotheses(context, evidence, self._items) if knows_source else []
        self._weights = [weight for weight, _, _ in self._joints]
        self._abilities: Dict[int, Optional[int]] = {}

    # 対戦中の観測から、今の相手を決めるとき
    @classmethod
    def from_turn(cls, observation: TurnObservation, excluded_items: Collection[int] = ()) -> "OpponentSampler":
        sampler = cls(observation.context, observation.hint, _collect_evidence(observation),
                      [view.pokemon.pokemon_id for view in observation.own_team],
                      _unavailable_items(observation, excluded_items), observation.opponent_team_size,
                      knows_source=observation.hint is not None)
        sampler._abilities = {view.party_index: view.revealed_ability_id for view in observation.opponent_seen}
        return sampler

    # これから戦う相手を決めるとき。ヒントがまだ無い先の相手なら、hintはNone
    @classmethod
    def before_battle(cls, context: FactoryContext, hint: Optional[Hint], species: Collection[int],
                      items: Collection[int]) -> "OpponentSampler":
        evidence: Dict[int, _Evidence] = {}
        _add_hint(evidence, hint)
        return cls(context, hint, evidence, species, items)

    # 戦い終わった相手を決めるとき（交換でもらう個体の中身）。observationはその対戦の最後の観測、
    # pokemon_idsは相手の3体の種族、late_movesは最後の観測より後に見えた (手持ちの位置, 技のID)
    @classmethod
    def after_battle(cls, observation: TurnObservation, pokemon_ids: Sequence[int],
                     late_moves: Sequence[Tuple[int, int]] = (),
                     excluded_items: Collection[int] = ()) -> "OpponentSampler":
        sampler = cls.from_turn(observation, excluded_items)
        for party_index, pokemon_id in enumerate(pokemon_ids):
            sampler._evidence.setdefault(party_index, _Evidence(pokemon_id, set()))
        for party_index, move_id in late_moves:
            sampler._evidence[party_index].move_ids.add(move_id)
        sampler._joints = _joint_hypotheses(observation.context, sampler._evidence, sampler._items)
        sampler._weights = [weight for weight, _, _ in sampler._joints]
        return sampler

    # 分かっている個体のセットを決めてから、残りを同じ出どころから、種族・持ち物が重ならないように選ぶ
    # （本当の相手を作る手順と同じ。factory.generation）
    def _draw(self, rng: random.Random) -> List[FactoryPokemon]:
        round_number = self._round_number
        if self._joints:
            _, source, assignment = rng.choices(self._joints, self._weights)[0]
            pool, iv = _pool_of(source), _iv_of(source)
        else:
            pool, iv = round_pool(round_number), rules.iv_for_round(round_number)
            assignment = {}
            for party_index, hypotheses in _infer_without_source(self._evidence, iv).items():
                assignment[party_index] = rng.choice(hypotheses).indivisual_id
        entries = load_pokemon_data()
        species = set(self._species)
        items = set(self._items)
        for party_index, index in assignment.items():
            pokemon_id = self._evidence[party_index].pokemon_id
            species.add(pokemon_id)
            items.add(entries[pokemon_id]["indivisual"][index]["item"])
        items.discard(None)
        team = []
        for party_index in range(self._team_size):
            if party_index in assignment:
                pokemon_id, index = self._evidence[party_index].pokemon_id, assignment[party_index]
            else:
                pokemon_id, index = pick_set(pool, species, items, rng)
                species.add(pokemon_id)
                items.add(entries[pokemon_id]["indivisual"][index]["item"])
                items.discard(None)
            pokemon = make_factory_pokemon(pokemon_id, index, iv, rng)
            if self._abilities.get(party_index) is not None:
                pokemon = dataclasses.replace(pokemon, ability_id=self._abilities[party_index])
            team.append(pokemon)
        return team

    def sample(self, rng: random.Random) -> List[FactoryPokemon]:
        hint = self._hint
        team = self._draw(rng)
        if hint is None or hint.kind != rules.HINT_MOST_COMMON_TYPE:
            return team
        # 「最も多いタイプ」のヒントに合わない3体は、あり得ないので引き直す
        for _ in range(self.MAX_TRIES):
            if most_common_type(team) == hint.type_id:
                break
            team = self._draw(rng)
        return team


# 仮説の一覧を、持ち物ごとの確率にまとめる（確率の高い順）
def item_probabilities(pokemon_id: int, hypotheses: Sequence[SetHypothesis]) -> List[Tuple[int, float]]:
    counter: Counter = Counter()
    for hypothesis in hypotheses:
        item_id = load_pokemon_data()[pokemon_id]["indivisual"][hypothesis.indivisual_id]["item"]
        counter[item_id] += hypothesis.probability
    return counter.most_common()


# まだ見ていない技を、持っている確率の高い順に並べる
def unseen_move_probabilities(pokemon_id: int, hypotheses: Sequence[SetHypothesis],
                              revealed_move_ids: Collection[int]) -> List[Tuple[int, float]]:
    counter: Counter = Counter()
    for hypothesis in hypotheses:
        for move_id in load_pokemon_data()[pokemon_id]["indivisual"][hypothesis.indivisual_id]["move"]:
            if move_id not in revealed_move_ids:
                counter[move_id] += hypothesis.probability
    return counter.most_common()
