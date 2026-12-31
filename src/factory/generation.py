"""ファクトリーのポケモン生成（レンタル候補・相手のチーム）。

ポケモンは「どのセットか・レベル・個体値・性別・特性」だけを FactoryPokemon に持ち、対戦のたびに
build() で Pokemon を作り直す。勝利後の全回復（HP・PP・状態異常・消費した持ち物・ものまねで覚えた技等が元に戻る）は、
作り直すことで行う。
"""
import random
from dataclasses import dataclass
from typing import Iterable, List, Optional, Sequence, Tuple, Union

from factory import rules
from pokemon import Pokemon, _roll_gender
from readpokemondata import load_nejiki_pool, load_pokemon_data, load_rental_pool, load_round_pool


# ファクトリーの1体。対戦ごとに build() で Pokemon を作る
# source_roundは、どの周の構成・個体値で作ったか（ネジキ戦のポケモンは"silver"/"gold"）。表示・分析用
@dataclass(frozen=True)
class FactoryPokemon:
    pokemon_id: int
    indivisual_id: int
    level: int
    iv: int
    gender: Optional[str]
    ability_id: int
    source_round: object = None

    def build(self) -> Pokemon:
        return Pokemon(self.pokemon_id, self.indivisual_id, level=self.level, iv=self.iv,
                       gender=self.gender, ability_id=self.ability_id)

    @property
    def _entry(self) -> dict:
        return load_pokemon_data()[self.pokemon_id]

    @property
    def _set_data(self) -> dict:
        return self._entry["indivisual"][self.indivisual_id]

    @property
    def name(self) -> str:
        return self._entry["name"]

    @property
    def item_id(self) -> Optional[int]:
        return self._set_data["item"]

    @property
    def move_ids(self) -> List[int]:
        return list(self._set_data["move"])

    @property
    def types(self) -> Tuple[int, Optional[int]]:
        return self._entry["type1"], self._entry["type2"]

    @property
    def is_legendary(self) -> bool:
        return self._entry["legendary"]


# セット（pokemon_id, indivisual_id）から、性別・特性を乱数で決めて FactoryPokemon を作る
def make_factory_pokemon(pokemon_id: int, indivisual_id: int, iv: int, rng: random.Random,
                         level: int = rules.OPEN_LEVEL, source_round=None) -> FactoryPokemon:
    entry = load_pokemon_data()[pokemon_id]
    set_data = entry["indivisual"][indivisual_id]
    gender = set_data["gender"] if "gender" in set_data else _roll_gender(entry.get("female_rate"), rng)
    ability_id = rng.choice(entry["ability"])
    return FactoryPokemon(pokemon_id, indivisual_id, level, iv, gender, ability_id, source_round)


# 周の番号 → レンタル候補に出てくるセットの一覧（5〜7周目は、相手と違って1・2番目のバリエーションが出ない）
def rental_pool(round_number: int) -> List[Tuple[int, int]]:
    return load_rental_pool(rules.round_pool_index(round_number))


# 周の番号 → その周の相手が使うセットの一覧
def round_pool(round_number: int) -> List[Tuple[int, int]]:
    return load_round_pool(rules.round_pool_index(round_number))


# poolから、種族も持ち物もused_species・used_itemsと重ならないセットを1つ選ぶ（種族クローズ・アイテムクローズ）
def _pick_set(pool: Sequence[Tuple[int, int]], used_species: set, used_items: set,
              rng: random.Random) -> Tuple[int, int]:
    entries = load_pokemon_data()
    candidates = [(pokemon_id, indivisual_id) for pokemon_id, indivisual_id in pool
                  if pokemon_id not in used_species
                  and entries[pokemon_id]["indivisual"][indivisual_id]["item"] not in used_items]
    if not candidates:
        raise RuntimeError("種族・持ち物が重ならないセットが残っていません")
    return rng.choice(candidates)


# (周の番号 or ネジキの種類, プール, 個体値) の並びから、1体ずつ種族・持ち物が重ならないように選んで作る
# 持ち物を持たないセット（item=None）は、持ち物の重なりを見ない
def _pick_team(slots: Iterable[Tuple[object, Sequence[Tuple[int, int]], int]], rng: random.Random,
               excluded_species: Iterable[int] = (), excluded_items: Iterable[int] = ()) -> List[FactoryPokemon]:
    used_species = set(excluded_species)
    used_items = {item for item in excluded_items if item is not None}
    team = []
    for source_round, pool, iv in slots:
        pokemon_id, indivisual_id = _pick_set(pool, used_species, used_items, rng)
        pokemon = make_factory_pokemon(pokemon_id, indivisual_id, iv, rng, source_round=source_round)
        team.append(pokemon)
        used_species.add(pokemon_id)
        if pokemon.item_id is not None:
            used_items.add(pokemon.item_id)
    return team


# 4・6.3 レンタル候補6体。全員が別種族・別の持ち物。
# 「強いポケモン」（rules.strong_rental_count）の分は次の周の構成・個体値で作る。
# 強いポケモンは候補の後ろの方に作り、最後に5番目・6番目をそれぞれ、6体のどれかと入れ替える。
# 原作どおりなので、完全には混ざらない（強いポケモンが3体以上なら、4番目より前の強いポケモンはあまり動かない）
def generate_rental_candidates(round_number: int, rent_trade_count: int, rng: random.Random) -> List[FactoryPokemon]:
    strong_count = rules.strong_rental_count(rent_trade_count)
    strong_slot = (round_number + 1, rental_pool(round_number + 1), rules.iv_for_round(round_number + 1))
    normal_slot = (round_number, rental_pool(round_number), rules.iv_for_round(round_number))
    slots = [normal_slot] * (rules.RENTAL_CANDIDATE_COUNT - strong_count) + [strong_slot] * strong_count
    candidates = _pick_team(slots, rng)
    for index in (4, 5):
        other = rng.randrange(rules.RENTAL_CANDIDATE_COUNT)
        candidates[index], candidates[other] = candidates[other], candidates[index]
    return candidates


# 6.4・8 周の7戦分の相手トレーナーを、周の始めにまとめて選ぶ。同じ人は周の中で2度出ない。
# トレーナーの番号（rules.opponent_trainer_ids）か、ネジキ戦なら"silver"/"gold"を、第1戦から順に並べて返す
def pick_opponent_trainers(round_number: int, rng: random.Random) -> List[Union[int, str]]:
    trainers = []
    for battle_in_round in range(1, rules.BATTLES_PER_ROUND + 1):
        battle_number = (round_number - 1) * rules.BATTLES_PER_ROUND + battle_in_round
        trainer = rules.nejiki_kind(battle_number)
        while trainer is None or trainer in trainers:
            trainer = rng.choice(rules.opponent_trainer_ids(round_number, battle_in_round))
        trainers.append(trainer)
    return trainers


# 5・6.4・8 相手のチーム3体。trainerはpick_opponent_trainersの値で、チーム全員がそのトレーナーの周の構成・個体値になる。
# excludedと同じ種族・同じ持ち物は除外し、チームの中でも種族・持ち物は重ならない。
# excludedに渡すのは、第1戦ならレンタル候補の6体、第2戦以降なら交換する前の自分の3体と直前の相手の3体
# nejiki_bug=Trueなら、プラチナの一部の版のバグ（仕様書11節）を再現する。オープンレベルでは、21戦目のネジキが
# 49戦目用のセット（伝説を含む）を使う。個体値は21戦目の12のままで、49戦目は変わらない
def generate_opponent_team(trainer: Union[int, str], excluded: Sequence[FactoryPokemon],
                           rng: random.Random, nejiki_bug: bool = False) -> List[FactoryPokemon]:
    if trainer in rules.NEJIKI_IV:
        pool = load_nejiki_pool("gold" if nejiki_bug else trainer)
        slot = (trainer, pool, rules.NEJIKI_IV[trainer])
    else:
        source_round = rules.round_of_trainer(trainer)
        slot = (source_round, round_pool(source_round), rules.iv_for_round(source_round))
    return _pick_team([slot] * rules.TEAM_SIZE, rng,
                      excluded_species=[pokemon.pokemon_id for pokemon in excluded],
                      excluded_items=[pokemon.item_id for pokemon in excluded])
