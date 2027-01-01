"""観測だけから「仮の対戦」を組み立て、技のダメージを見積もる部品。

Agent は相手の Pokemon を見られないので、分からないところを仮定で埋めた相手を作り、対戦エンジンの計算をそのまま使う
（CLAUDE.md 3.3節の、仮の状態での計算）。仮定・数式・限界は docs/ai-greedy.md に書いてある。
"""
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence

from ability.abilityfactory import create_ability
from battlelogic.battle import BRICK_BREAK_ID, SOLAR_BEAM_ID, Battle
from battlelogic.damage import calculate_damage
from battlelogic.stat_stage import StatStages
from battlelogic.type_chart import get_move_effectiveness
from factory import rules
from factory.observation import OpponentPokemonView, OwnPokemonView, SideConditions, TurnObservation
from item.itemfactory import create_item
from move.base_move import CATEGORY_STATUS, BaseMove
from move.movefactory import create_move
from move.struggle import Struggle
from nature import calc_stats
from pokemon import Pokemon, _parse_status
from readpokemondata import load_move_data, load_pokemon_data
from trainer import Trainer

# 相手の努力値・性格は見えないので、合計510を6つの能力に等分し、無補正の性格だと仮定する
ASSUMED_EV = 85
ASSUMED_NATURE = "まじめ"

FOCUS_PUNCH_ID = 33

# ダメージの計算に関わる一時的な状態（観測での名前 → CurrentStatusの属性）
_DAMAGE_VOLATILES = {
    "charged": "charge_turns_remaining",
    "ability_suppressed": "is_ability_suppressed",
    "identified": "is_identified",
    "ingrained": "is_ingrained",
    "magnet_rise": "magnet_rise_turns_remaining",
}


# 相手の場の個体の、見えないところの候補の1つ。probabilityは、候補どうしの重み（合計1）
# indivisual_idがNoneなら、どのセットか分からないので、ASSUMED_EV・ASSUMED_NATUREで代わりにする
# item_idは今持っている物（Noneなら、無い・分からない）
@dataclass(frozen=True)
class OpponentCandidate:
    probability: float
    ability_id: int
    iv: int
    indivisual_id: Optional[int] = None
    item_id: Optional[int] = None


# ダメージの乱数（85〜100%）の代わりに、真ん中の値を返す
class _MiddleRoll:
    def randint(self, low: int, high: int) -> int:
        return (low + high) // 2


# 場の状態のうち、ダメージに関わるもの（壁）を写す
def _apply_side(trainer: Trainer, side: SideConditions):
    trainer.reflect_turns_remaining = 0 if side.reflect_elapsed_turns is None else 1
    trainer.light_screen_turns_remaining = 0 if side.light_screen_elapsed_turns is None else 1


def _apply_status(pokemon: Pokemon, condition: Optional[str], volatiles):
    status = pokemon.current_status
    # もうどくは、エンジンの中では「どく＋カウンタ」で表す
    status.status_condition = "poison" if condition == "toxic" else condition
    status.toxic_counter = 1 if condition == "toxic" else 0
    for name in volatiles:
        if name in _DAMAGE_VOLATILES:
            setattr(status, _DAMAGE_VOLATILES[name], 1)


# 自分の1体を、観測のとおりに作る
def build_own_pokemon(view: OwnPokemonView, volatiles=()) -> Pokemon:
    pokemon = view.pokemon.build()
    stats = view.stats
    pokemon.status.hp, pokemon.status.atk, pokemon.status.defense = stats["hp"], stats["atk"], stats["defense"]
    pokemon.status.spatk, pokemon.status.spdef, pokemon.status.spd = stats["spatk"], stats["spdef"], stats["spd"]
    pokemon.item = create_item(view.item_id) if view.item_id is not None else None
    pokemon.ability = create_ability(view.ability_id)
    pokemon.moves = []
    for move_view in view.moves:
        move = create_move(move_view.move_id)
        move.current_pp = move_view.current_pp
        pokemon.moves.append(move)
    pokemon.current_status.current_hp = view.current_hp
    _apply_status(pokemon, view.status_condition, volatiles)
    return pokemon


# 相手の1体を、見えている情報と候補（見えないところの仮定）から作る
def build_assumed_opponent(view: OpponentPokemonView, candidate: OpponentCandidate, volatiles=()) -> Pokemon:
    # セットが分からなければ仮に0番で作り、セットで決まる値（努力値・性格）を置き換える
    pokemon = Pokemon(view.pokemon_id, candidate.indivisual_id or 0, iv=candidate.iv, gender=None,
                      ability_id=candidate.ability_id)
    if candidate.indivisual_id is None:
        base_stats = load_pokemon_data()[view.pokemon_id]["base_stats"]
        ev = dict.fromkeys(base_stats, ASSUMED_EV)
        pokemon.status = _parse_status(calc_stats(base_stats, ev, iv=candidate.iv, level=pokemon.level,
                                                  nature=ASSUMED_NATURE))
        pokemon.nature = ASSUMED_NATURE
    pokemon.type1, pokemon.type2 = view.types
    pokemon.item = create_item(candidate.item_id) if candidate.item_id is not None else None
    pokemon.moves = []
    pokemon.current_status.current_hp = max(1, int(pokemon.status.hp * view.hp_ratio))
    _apply_status(pokemon, view.status_condition, volatiles)
    # 相手は毎ターン攻撃してくると仮定する（ふいうちは成功する）
    pokemon.current_status.selected_move_this_turn = Struggle()
    return pokemon


# 相手の特性の候補。判明していればそれだけ、していなければその種族の特性を全部（どれも同じ確率と考える）
def opponent_ability_candidates(view: OpponentPokemonView) -> List[int]:
    if view.revealed_ability_id is not None:
        return [view.revealed_ability_id]
    return list(load_pokemon_data()[view.pokemon_id]["ability"])


# セットを推測しないときの候補。持ち物は分からないので無しとし、個体値は今の周のものとする
def default_opponent_candidates(observation: TurnObservation) -> List[OpponentCandidate]:
    ability_ids = opponent_ability_candidates(observation.opponent_active)
    iv = rules.iv_for_round(observation.context.round_number)
    return [OpponentCandidate(1 / len(ability_ids), ability_id, iv) for ability_id in ability_ids]


# 自分のown_index番目が場にいるとして、仮の対戦を作る。場にいない個体なら、交代で出てきた直後（能力ランク等は無し）とする
# turns_on_field・used_move_idsは、場の個体が出てから何ターン目か・どの技を使ったか（ねこだまし・とっておき用）
def build_assumed_battle(observation: TurnObservation, own_index: int, candidate: OpponentCandidate,
                         turns_on_field: int = 1, used_move_ids=()) -> Battle:
    is_active = own_index == observation.own_active_index
    own = build_own_pokemon(observation.own_team[own_index], observation.own_volatile if is_active else ())
    own.current_status.turns_on_field = turns_on_field
    own.current_status.used_move_ids = set(used_move_ids)
    if is_active and "substitute" in observation.own_volatile:
        own.current_status.substitute_hp = 1
    opponent = build_assumed_opponent(observation.opponent_active, candidate, observation.opponent_volatile)
    battle = Battle(own, opponent, rng=_MiddleRoll(), record_events=False)
    battle.stages1 = StatStages(**(observation.own_stages if is_active else {}))
    battle.stages2 = StatStages(**observation.opponent_stages)
    battle.weather = observation.weather
    battle.turn = observation.turn
    _apply_side(battle.trainer1, observation.own_side)
    _apply_side(battle.trainer2, observation.opponent_side)
    return battle


# 当たったときに与えるダメージ（急所なし・乱数は真ん中・連続技は平均の回数）。効かない・失敗すると分かる技は0
# 判定の順番は Battle._resolve_move_hit に合わせている。battleの中身（持ち物・HP等）を書き換えることがある
def _damage_on_hit(battle: Battle, move: BaseMove) -> float:
    own, opponent = battle.pokemon1, battle.pokemon2
    # きりふだの威力は、PPが減った後の残りで決まる
    battle.consume_pp(own, opponent, move)
    if move.is_explosive and battle.is_explosion_prevented(own):
        return 0.0
    move.prepare_for_use(battle, own, opponent)
    own_ability = battle.get_ability(own)
    opponent_ability = battle.get_target_ability(opponent, own)
    if opponent_ability.on_try_hit(battle, own, opponent, move) or battle.is_floating_against_ground_move(opponent, move):
        return 0.0
    ignores_ghost = opponent.current_status.is_identified or own_ability.ignores_ghost_immunity
    if get_move_effectiveness(move, opponent, ignores_ghost) == 0:
        return 0.0
    if not move.try_execute(battle, own, opponent) or _will_lose_focus(battle, move):
        return 0.0
    is_screen_active = move.id != BRICK_BREAK_ID and battle.is_screen_active(opponent, move)

    def damage_of_hit(received_multiplier: float) -> int:
        return calculate_damage(own, opponent, move, battle.get_effective_weather(), is_screen_active, ignores_ghost,
                                battle.get_stages(own), battle.get_stages(opponent), received_multiplier, own_ability,
                                opponent_ability, is_critical=False, battle=battle, rng=battle.rng)

    damage = damage_of_hit(1.0) * _average_hit_count(move)
    # 相手が半減実を持っているなら、最初の1発だけ半分になる
    multiplier = 1.0
    if not move.has_fixed_damage:
        multiplier = opponent.held_item.get_received_damage_multiplier(
            opponent, move, get_move_effectiveness(move, opponent, ignores_ghost))
    if multiplier != 1.0:
        damage += damage_of_hit(multiplier) - damage_of_hit(1.0)
    return damage


# きあいパンチは、攻撃を受けると失敗する。相手は攻撃してくると仮定するので、みがわりがいるか、相手が動けないときだけ成功とみなす
def _will_lose_focus(battle: Battle, move: BaseMove) -> bool:
    if move.id != FOCUS_PUNCH_ID or battle.has_substitute(battle.pokemon1):
        return False
    return battle.pokemon2.current_status.status_condition not in ("sleep", "freeze")


# 2〜5回当たる技は 2回・3回が3/8、4回・5回が1/8 なので平均3回
def _average_hit_count(move: BaseMove) -> float:
    if move.min_hits == 2 and move.max_hits == 5:
        return 3.0
    return (move.min_hits + move.max_hits) / 2


# 技を1回使うのに掛かるターン数。溜め技・反動で動けなくなる技は2。みらいよちは、当たるまで次を撃てないので3
def _turns_needed(battle: Battle, move: BaseMove) -> int:
    if move.is_delayed_attack:
        return 3
    if move.requires_recharge:
        return 2
    if move.requires_charge_turn:
        is_skipped = ((move.id == SOLAR_BEAM_ID and battle.get_effective_weather() == "sun")
                      or battle.pokemon1.held_item.try_skip_charge_turn(battle, battle.pokemon1))
        return 1 if is_skipped else 2
    return 1


# 自分のown_index番目の、技ごとの「1ターンあたりに減らせる相手のHPの割合」の見積もり（技の位置 → 0〜1）
#   Σ(相手の候補) 候補の確率 × 命中率 × min(当たったときのダメージ, 相手の残りHP) ÷ 掛かるターン数 ÷ 相手の最大HP
# candidatesを省くと、特性だけを候補にする（default_opponent_candidates）
def estimate_damage_ratios(observation: TurnObservation, own_index: int, turns_on_field: int = 1,
                           used_move_ids=(),
                           candidates: Optional[Sequence[OpponentCandidate]] = None) -> Dict[int, float]:
    if candidates is None:
        candidates = default_opponent_candidates(observation)
    ratios = {}
    for move_view in observation.own_team[own_index].moves:
        if load_move_data()[str(move_view.move_id)]["category"] == CATEGORY_STATUS:
            ratios[move_view.slot] = 0.0
            continue
        total = 0.0
        for candidate in candidates:
            # 計算の途中で持ち物を使う等の変化が残るので、技ごとに作り直す
            battle = build_assumed_battle(observation, own_index, candidate, turns_on_field, used_move_ids)
            own, opponent = battle.pokemon1, battle.pokemon2
            move = own.moves[move_view.slot]
            remaining_hp = opponent.current_status.current_hp
            hit_rate = battle.get_effective_hitrate(move, own, opponent)
            turns = _turns_needed(battle, move)
            damage = min(_damage_on_hit(battle, move), remaining_hp)
            # 命中率の0は必中を表す
            total += (candidate.probability * (hit_rate / 100 if hit_rate else 1.0) * damage / turns
                      / opponent.status.hp)
        ratios[move_view.slot] = total
    return ratios
