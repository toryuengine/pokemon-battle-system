"""原作のファクトリーの相手トレーナーの思考（自分から交代する判定と、倒された後の交代先）。

プラチナの解析（pret/pokeplatinum、コミット e57ce1b）の trainer_ai.c の TrainerAI_ShouldSwitch と、
battle_lib.c の BattleAI_PostKOSwitchIn に合わせている。各関数のコメントに、対応する原作の関数名を書く。
HGSS のソースは確かめていない。

これは攻略のための Agent ではなく、原作の相手の動きを再現するゲーム側の部品なので、agents/ ではなくここに置く。
原作の思考は、プレイヤーの場の個体の特性・持ち物を直接見て決める（見えた情報だけでは決めない）ので、
Agent の観測を通さず、エンジンの口（Trainer の switch_policy・replacement_policy）で Battle を直接受け取る。
プレイヤーの控え・プレイヤーがこのターンに選んだ行動は、原作でも見ていないので、ここでも見ない。

技の選び方は trainer_ai_moves.py にある。
"""
from typing import List, Optional

from battlelogic.battle import BRICK_BREAK_ID, Battle
from battlelogic.damage import calculate_base_damage
from battlelogic.type_chart import TYPE_ID_FIGHTING, TYPE_ID_FLYING, TYPE_ID_GHOST, TYPE_ID_GROUND, TYPE_ID_NORMAL, \
    get_multiplier, resolve_type_id
from move.base_move import BaseMove
from move.movefactory import create_move
from move.struggle import Struggle
from pokemon import Pokemon
from trainer import Trainer

ABILITY_ARENA_TRAP = 4
ABILITY_WATER_ABSORB = 9
ABILITY_VOLT_ABSORB = 16
ABILITY_NATURAL_CURE = 50
ABILITY_FLASH_FIRE = 60
# 受けた技のタイプ → そのタイプの技を吸収する特性（ひらいしん・よびみず・かんそうはだ等は、原作でも見ていない）
ABSORB_ABILITIES = {"ほのお": ABILITY_FLASH_FIRE, "みず": ABILITY_WATER_ABSORB, "でんき": ABILITY_VOLT_ABSORB}

STRUGGLE_ID = -1
TYPE_ID_NONE = -1
WEATHER_BALL_ID = 242
# くさむすび・ジャイロボール
WEIGHT_OR_SPEED_POWER_IDS = (70, 129)
WEATHER_BALL_TYPES = {"sun": "ほのお", "rain": "みず", "sandstorm": "いわ", "hail": "こおり"}

# 相性の判定結果（原作の MOVE_STATUS_*）。1つの技に複数付くことがある（下の _add_type_flags）
SUPER_EFFECTIVE = "super_effective"
NOT_VERY_EFFECTIVE = "not_very_effective"
INEFFECTIVE = "ineffective"
# ふゆう・でんじふゆうによる無効。原作では「タイプ相性による無効」と区別されている
FLOATING = "floating"

# 能力ランクの上昇がこの合計以上なら、相手の技を理由にした交代はしない
HEAVILY_BOOSTED_STAGES = 4
STAGE_NAMES = ("atk", "defense", "spatk", "spdef", "spd", "accuracy", "evasion")

# 倒された後の交代先の点数は、原作では1バイトに入れているので、256以上になると0に戻る（原作のバグ）
SCORE_MODULO = 256
# 等倍1つ分の点数。タイプ1・タイプ2の倍率を順に掛ける
NEUTRAL_MATCHUP_SCORE = 40


# ---- 技とタイプ ----

# 技のタイプ（TrainerAI_MoveType・Move_CalcVariableType）。天候で変わるウェザーボールだけ、今の天候から決める
def _move_type_id(battle: Battle, move: BaseMove) -> int:
    if move.id == WEATHER_BALL_ID:
        return resolve_type_id(WEATHER_BALL_TYPES.get(battle.get_effective_weather(), "ノーマル"))
    # のろいの「???」タイプは相性表に無いので、どのタイプにも等倍になる
    if move.type == "???":
        return TYPE_ID_NONE
    return resolve_type_id(move.type)


# 守る側のタイプを、原作の相性表を調べる順に並べる。表はタイプの番号順で、ノーマル・かくとう→ゴーストだけ最後にある
def _defender_types(move_type: int, defender: Pokemon) -> List[int]:
    types = []
    for type_id in (defender.type1, defender.type2):
        if type_id is not None and type_id not in types:
            types.append(type_id)
    if move_type in (TYPE_ID_NORMAL, TYPE_ID_FIGHTING):
        return sorted(types, key=lambda type_id: (type_id == TYPE_ID_GHOST, type_id))
    return sorted(types)


# タイプ1つ分の倍率を判定結果に反映する（UpateMoveStatusForTypeMul）
# 「効果なし」の後に「ばつぐん」のタイプがあると、両方が付いたままになる。例えば、じめん技はエアームド（はがね・ひこう）に
# 「効果なし」かつ「ばつぐん」になり、原作の相手は、ばつぐんの技を持っていると思い込む
def _add_type_flags(flags: set, multiplier: float):
    if multiplier == 0:
        flags.add(INEFFECTIVE)
        flags.discard(SUPER_EFFECTIVE)
        flags.discard(NOT_VERY_EFFECTIVE)
    elif multiplier < 1:
        if SUPER_EFFECTIVE in flags:
            flags.discard(SUPER_EFFECTIVE)
        else:
            flags.add(NOT_VERY_EFFECTIVE)
    elif multiplier > 1:
        if NOT_VERY_EFFECTIVE in flags:
            flags.discard(NOT_VERY_EFFECTIVE)
        else:
            flags.add(SUPER_EFFECTIVE)


# 場にいない個体が関わるときの相性（BattleSystem_CalcEffectiveness）
# 変化技でもタイプ相性だけで判定するので、くさタイプの相手には、どくどくも「ばつぐんの技」になる
# (ふしぎなまもりは、ファクトリーのセットに持つ個体がいないので省く)
def _party_effectiveness(battle: Battle, move: BaseMove, attacker: Pokemon, defender: Pokemon) -> set:
    flags = set()
    # わるあがきは相性を見ない
    if move.is_typeless:
        return flags
    move_type = _move_type_id(battle, move)
    attacker_ability = battle.get_ability(attacker)
    if (move_type == TYPE_ID_GROUND and battle.get_ability(defender).is_levitating
            and not attacker_ability.ignores_target_ability and not defender.held_item.forces_grounded):
        return {INEFFECTIVE}
    for type_id in _defender_types(move_type, defender):
        multiplier = get_multiplier(move_type, type_id)
        if multiplier == 0:
            if type_id == TYPE_ID_FLYING and defender.held_item.forces_grounded:
                continue
            if (type_id == TYPE_ID_GHOST and move_type in (TYPE_ID_NORMAL, TYPE_ID_FIGHTING)
                    and attacker_ability.ignores_ghost_immunity):
                continue
        _add_type_flags(flags, multiplier)
    return flags


# 場の個体（attacker_abilityの持ち主）が場の相手に技を出すときの相性と、相性を掛けた後のダメージ（BattleSystem_ApplyTypeChart）
# こちらは、変化技に「ばつぐん」「いまひとつ」が付かない（「効果なし」は付く）
# move_typeを渡すと、技のタイプの代わりに使う
def _field_effectiveness(battle: Battle, move: BaseMove, attacker: Pokemon, defender: Pokemon, damage: int = 0,
                         move_type: Optional[int] = None):
    flags = set()
    if move_type is None:
        move_type = _move_type_id(battle, move)
    attacker_ability = battle.get_ability(attacker)
    defender_ability = battle.get_target_ability(defender, attacker)

    if move_type in (attacker.type1, attacker.type2):
        damage = int(damage * attacker_ability.stab_multiplier)

    if move_type == TYPE_ID_GROUND and not defender.held_item.forces_grounded and (
            defender_ability.is_levitating
            or (defender.current_status.magnet_rise_turns_remaining > 0 and not defender.current_status.is_ingrained)):
        flags.add(FLOATING)
    else:
        for type_id in _defender_types(move_type, defender):
            multiplier = get_multiplier(move_type, type_id)
            if multiplier == 0:
                if type_id == TYPE_ID_FLYING and defender.is_forced_grounded:
                    continue
                if (type_id == TYPE_ID_GHOST and move_type in (TYPE_ID_NORMAL, TYPE_ID_FIGHTING)
                        and (attacker_ability.ignores_ghost_immunity or defender.current_status.is_identified)):
                    continue
            if damage and multiplier != 1:
                damage = max(1, int(damage * multiplier))
            if move.power or multiplier == 0:
                _add_type_flags(flags, multiplier)

    if move.power and damage:
        effectiveness = 2 if SUPER_EFFECTIVE in flags else 0.5 if NOT_VERY_EFFECTIVE in flags else 1
        # フィルター・ハードロック → たつじんのおび → いろめがね
        damage = max(1, int(damage * defender_ability.get_received_damage_multiplier(defender, move, effectiveness)))
        damage = int(damage * attacker.held_item.get_damage_multiplier(attacker, effectiveness))
        damage = int(damage * attacker_ability.get_damage_multiplier(attacker, move, effectiveness))
    return flags, damage


# ---- 自分から交代する判定 ----

# 自分の場の個体が、最後に行動した（または場に出た）後に、プレイヤーから受けた技（原作の moveHit）。無ければNone
# 先に技を受けてから行動したターンの技は残らない。外れた技・防がれた技も残る。ねごと・まねっこなら、呼び出した技が残る
def last_move_received(battle: Battle, trainer: Trainer) -> Optional[BaseMove]:
    if not battle.record_events:
        raise ValueError("trainer_ai needs a battle with record_events=True")
    own_side = battle.get_side(trainer)
    is_charging = False
    for event in reversed(battle.events):
        if event.side == own_side:
            if event.kind in ("switch_in", "move", "cant_move"):
                return None
        elif event.kind == "move_result":
            is_charging = event.data["charging"]
        elif event.kind in ("move", "called_move"):
            # 溜め技の1ターン目は「〇〇は××をつかった」と出ないので、原作では受けた技に数えない
            if is_charging:
                return None
            move_id = event.data["move_id"]
            move = Struggle() if move_id == STRUGGLE_ID else create_move(move_id)
            return move if _targets_opponent(battle, move, battle.get_opponent(trainer.active)) else None
    return None


def _targets_opponent(battle: Battle, move: BaseMove, attacker: Pokemon) -> bool:
    return (battle.is_move_blocked_by_protect(move, attacker)
            or any(effect[0] == "set_hazard" for effect in move.effects))


# 場の個体が、場の相手にばつぐんの技を持っているか（AI_HasSuperEffectiveMove）
# alwaysがFalseなら、ばつぐんの技1つごとに、1/10の確率で見落とす
def _has_super_effective_move(battle: Battle, trainer: Trainer, always: bool) -> bool:
    opponent = battle.get_opponent(trainer.active)
    for move in trainer.active.moves:
        flags, _ = _field_effectiveness(battle, move, trainer.active, opponent)
        if SUPER_EFFECTIVE in flags and (always or battle.rng.randrange(10) != 0):
            return True
    return False


# 攻撃技が2つ以上あり、どれもタイプ相性で効果が無いときの交代先（AI_OnlyIneffectiveMoves）
# ふゆう・でんじふゆうで当たらない技は、原作では「効果がある」と数えている
def _switch_for_only_ineffective_moves(battle: Battle, trainer: Trainer, candidates: List[int]) -> Optional[int]:
    opponent = battle.get_opponent(trainer.active)
    attack_moves = 0
    for move in trainer.active.moves:
        if not move.power:
            continue
        attack_moves += 1
        flags, _ = _field_effectiveness(battle, move, trainer.active, opponent)
        if INEFFECTIVE not in flags:
            return None
    if attack_moves < 2:
        return None

    # まず、ばつぐんの攻撃技を持つ控えに2/3で、次に、等倍の攻撃技を持つ控えに1/2で交代する
    # シングルでは「相手の1体目」と「相手の2体目」が同じ個体になるので、原作どおり同じ判定を2回ずつする
    for wants_super_effective in (True, False):
        for index in candidates:
            for move in trainer.party[index].moves:
                if not move.power:
                    continue
                flags = _party_effectiveness(battle, move, trainer.party[index], opponent)
                for _ in range(2):
                    if wants_super_effective:
                        if SUPER_EFFECTIVE in flags and battle.rng.randrange(3) < 2:
                            return index
                    elif not flags and battle.rng.randrange(2) == 0:
                        return index
    return None


# 受けた技を吸収する特性の控えがいるときの交代先（AI_HasAbsorbAbilityInParty）
def _switch_to_absorb_ability(battle: Battle, trainer: Trainer, candidates: List[int],
                              received: Optional[BaseMove]) -> Optional[int]:
    if _has_super_effective_move(battle, trainer, always=True) and battle.rng.randrange(3) != 0:
        return None
    if received is None or not received.power:
        return None
    ability_id = ABSORB_ABILITIES.get(received.type)
    if ability_id is None or battle.get_ability(trainer.active).id == ability_id:
        return None
    for index in candidates:
        if trainer.party[index].ability.id == ability_id and battle.rng.randrange(2) == 1:
            return index
    return None


# 受けた技がwanted_flag（効果なし・いまひとつ）になり、場の相手にばつぐんの技を持つ控えに、ばつぐんの技1つごとに
# 1/oddsの確率で交代する（AI_HasPartyMemberWithSuperEffectiveMove）
def _switch_to_resisting_member(battle: Battle, trainer: Trainer, candidates: List[int], received: Optional[BaseMove],
                                wanted_flag: str, odds: int) -> Optional[int]:
    if received is None or not received.power:
        return None
    opponent = battle.get_opponent(trainer.active)
    for index in candidates:
        member = trainer.party[index]
        if wanted_flag not in _party_effectiveness(battle, received, opponent, member):
            continue
        for move in member.moves:
            flags = _party_effectiveness(battle, move, member, opponent)
            if SUPER_EFFECTIVE in flags and battle.rng.randrange(odds) == 0:
                return index
    return None


# しぜんかいふくの個体がねむっているときの交代先（AI_IsAsleepWithNaturalCure）
def _switch_for_natural_cure(battle: Battle, trainer: Trainer, candidates: List[int],
                             received: Optional[BaseMove]) -> Optional[int]:
    active = trainer.active
    if (active.current_status.status_condition != "sleep" or battle.get_ability(active).id != ABILITY_NATURAL_CURE
            or active.current_status.current_hp < active.status.hp // 2):
        return None
    if received is None and battle.rng.randrange(2) == 1:
        return choose_replacement(battle, trainer, candidates)
    if (received is None or not received.power) and battle.rng.randrange(2) == 1:
        return choose_replacement(battle, trainer, candidates)
    for wanted_flag in (INEFFECTIVE, NOT_VERY_EFFECTIVE):
        index = _switch_to_resisting_member(battle, trainer, candidates, received, wanted_flag, 1)
        if index is not None:
            return index
    if battle.rng.randrange(2) == 1:
        return choose_replacement(battle, trainer, candidates)
    return None


# このターン自分から交代するなら、交代先の手持ちの位置を返す。しないならNone（TrainerAI_ShouldSwitch）
# 周によらず同じ判定をする。Trainer(switch_policy=...) に渡す
def choose_switch(battle: Battle, trainer: Trainer) -> Optional[int]:
    active = trainer.active
    opponent = battle.get_opponent(active)
    candidates = trainer.find_switch_candidates()
    # エンジンは交代できないときにはここを呼ばない。ただし原作の相手は、相手がありじごくなら、
    # 自分がひこうタイプ・ふゆうで本当は交代できても、交代できないと思い込んでいる
    if not candidates or battle.get_ability(opponent).id == ABILITY_ARENA_TRAP:
        return None

    # ほろびのうたで、このターンの終わりに倒れる
    if active.current_status.perish_turns_remaining == 1:
        return choose_replacement(battle, trainer, candidates)

    received = last_move_received(battle, trainer)
    index = _switch_for_only_ineffective_moves(battle, trainer, candidates)
    if index is None:
        index = _switch_to_absorb_ability(battle, trainer, candidates, received)
    if index is None:
        index = _switch_for_natural_cure(battle, trainer, candidates, received)
    if index is not None:
        return index

    if _has_super_effective_move(battle, trainer, always=False):
        return None
    stages = battle.get_stages(active)
    if sum(max(0, getattr(stages, name)) for name in STAGE_NAMES) >= HEAVILY_BOOSTED_STAGES:
        return None

    # 受けた技が効果なしになる控えに1/2、いまひとつになる控えに1/3
    for wanted_flag, odds in ((INEFFECTIVE, 2), (NOT_VERY_EFFECTIVE, 3)):
        index = _switch_to_resisting_member(battle, trainer, candidates, received, wanted_flag, odds)
        if index is not None:
            return index
    return None


# ---- 倒された後の交代先 ----

# 倒された後（とんぼがえり・バトンタッチ・一部の自分からの交代も同じ）に出す、手持ちの位置（BattleAI_PostKOSwitchIn）
# Trainer(replacement_policy=...) に渡す
def choose_replacement(battle: Battle, trainer: Trainer, candidates: List[int], reason: str = "faint") -> int:
    opponent = battle.get_opponent(trainer.active)
    opponent_types = [opponent.type1]
    if opponent.type2 is not None and opponent.type2 != opponent.type1:
        opponent_types.append(opponent.type2)

    # 1. 自分のタイプで攻めたときの相性が良い順に見て、ばつぐんの技（変化技も含む）を持つ最初の控えを出す
    # 単タイプは同じタイプを2つ持つものとして数える。両方のタイプが4倍だと320点が64点になる（原作のバグ）
    score = 0
    remaining = list(candidates)
    while remaining:
        best_score, picked = 0, None
        for index in remaining:
            member = trainer.party[index]
            score = 0
            for own_type in (member.type1, member.type2 if member.type2 is not None else member.type1):
                matchup = NEUTRAL_MATCHUP_SCORE
                for type_id in opponent_types:
                    matchup = int(matchup * get_multiplier(own_type, type_id))
                score = (score + matchup) % SCORE_MODULO
            if score > best_score:
                best_score, picked = score, index
        if picked is None:
            break
        for move in trainer.party[picked].moves:
            if SUPER_EFFECTIVE in _party_effectiveness(battle, move, trainer.party[picked], opponent):
                return picked
        remaining.remove(picked)

    # 2. いなければ、控えの技のダメージが一番大きい控えを出す。原作では、技を出すのは控えではなく
    # 今の（倒れた）個体として計算する。点数はここでも1バイトなので、大きいダメージほど良いとは限らない
    # 威力が1の技（威力が状況で変わる技・固定ダメージ・一撃必殺）は計算せず、直前の点数がそのまま残る
    best_score, picked = 0, None
    for index in candidates:
        for move in trainer.party[index].moves:
            if move.power != 1:
                score = _score_move_damage(battle, trainer.active, opponent, move)
            if score > best_score:
                best_score, picked = score, index
    # 3. それでも決まらなければ、手持ちの順で最初の控えを出す
    return picked if picked is not None else candidates[0]


# タイプ一致・相性を掛ける前までのダメージ（BattleSystem_CalcMoveDamage）
def _base_damage(battle: Battle, attacker: Pokemon, defender: Pokemon, move: BaseMove, power: int) -> int:
    return calculate_base_damage(
        attacker, defender, move, power, battle.get_effective_weather(),
        battle.is_screen_active(defender, move) and move.id != BRICK_BREAK_ID,
        battle.get_stages(attacker), battle.get_stages(defender),
        battle.get_ability(attacker), battle.get_target_ability(defender, attacker))


# 場の個体が場の相手にmoveを出したときの、急所・乱数・いのちのたま等を考えないダメージの見積もり（TrainerAI_CalcDamage）
# 威力が状況で変わる技のうち、くさむすび・ジャイロボールは今の状況の威力を使う。それ以外（しおみず・からげんき・しっぺがえし・
# 連続攻撃等）は、技のデータの威力のまま。ウェザーボールは、天候が変わってもノーマル・威力50だと思っている
def estimate_damage(battle: Battle, attacker: Pokemon, defender: Pokemon, move: BaseMove) -> int:
    power, move_type = move.power, None
    if move.id in WEIGHT_OR_SPEED_POWER_IDS:
        power = move.get_power(battle, attacker, defender)
    elif move.id == WEATHER_BALL_ID:
        # 出したことのあるウェザーボールはタイプが変わっているので、元のタイプで計算し直す
        move = create_move(WEATHER_BALL_ID)
        move_type = TYPE_ID_NORMAL
    damage = _base_damage(battle, attacker, defender, move, power)
    flags, damage = _field_effectiveness(battle, move, attacker, defender, damage, move_type)
    return 0 if INEFFECTIVE in flags or FLOATING in flags else damage


# attackerがmoveを出したときの、急所・乱数・いのちのたま等を考えないダメージを1バイトにしたもの
def _score_move_damage(battle: Battle, attacker: Pokemon, defender: Pokemon, move: BaseMove) -> int:
    # 変化技は威力0なので、式の最後の+2だけが残る
    damage = 2
    if move.power:
        # ウェザーボールのタイプは天候で決まる（moveは実際に出す技のインスタンスだが、出すときに決め直される）
        move.prepare_for_use(battle, attacker, defender)
        damage = _base_damage(battle, attacker, defender, move, move.power)
    flags, damage = _field_effectiveness(battle, move, attacker, defender, damage % SCORE_MODULO)
    if INEFFECTIVE in flags or FLOATING in flags:
        return 0
    return damage % SCORE_MODULO
