"""行動（技・交代）の良さを決めそうなことを、数値（特徴）にする部品。模倣学習（imitation_agent.py）で使う。

特徴の名前はそのまま日本語にしてある（学習した重みと、助言の根拠を、人が読めるように）。値はだいたい0〜1。
使うのは観測と、そこからのセット推測だけ。考え方・仮定は docs/ai-imitation.md。
"""
import math
from dataclasses import dataclass
from typing import Dict, List, Sequence

from agents.assumed_battle import (OpponentCandidate, _damage_on_hit, _turns_needed, build_assumed_battle,
                                   opponent_ability_candidates)
from agents.opponent_memory import OpponentMemory
from agents.set_inference import infer_opponent_sets
from battlelogic.battle import PROTECT_FAMILY_MOVE_IDS, Battle
from factory.observation import ACTION_SWITCH, OWNER_OPPONENT, OWNER_OWN, TurnAction, TurnObservation
from move.base_move import CATEGORY_STATUS, BaseMove
from move.movefactory import create_move
from move.struggle import Struggle
from readpokemondata import load_pokemon_data

Features = Dict[str, float]

# 相手のセットの仮説は、確率の高い順にこの数まで使う（速さのため。1つの種族のセットは4つ）
MAX_HYPOTHESES = 4
# 倒すまでのターン数は、これより長ければ同じとみなす（長い殴り合いの差は、あまり当てにならない）
MAX_TURNS_TO_KNOCK_OUT = 5
# ねむり・こおりの相手が、次のターンに動ける割合の仮の値
ASLEEP_ACT_CHANCE = 1 / 3

_CONDITION_NAMES = {"sleep": "ねむり", "paralysis": "まひ", "burn": "やけど", "toxic": "どく", "poison": "どく",
                    "confusion": "こんらん"}
# 場に残っていると損になる、自分の一時的な状態
_BAD_VOLATILES = ("confused", "seeded", "cursed", "perish_song", "drowsy", "infatuated", "encored", "nightmare")
# 効果の種類 → (特徴の名前, もう付いていれば効かない状態, それが付くのは自分か相手か)
_SIMPLE_EFFECTS = {
    "substitute": ("みがわり", "substitute", OWNER_OWN),
    "leech_seed": ("やどりぎ", "seeded", OWNER_OPPONENT),
    "taunt": ("ちょうはつ", "taunted", OWNER_OPPONENT),
    "encore": ("アンコール", "encored", OWNER_OPPONENT),
    "yawn": ("あくび", "drowsy", OWNER_OPPONENT),
}


# 1体の攻撃の見積もり。damageは相手の残りHPのうち減らせる割合、knock_outは倒せる確率（どちらも命中率込み）
@dataclass(frozen=True)
class Attack:
    damage: float
    knock_out: float


NO_ATTACK = Attack(0.0, 0.0)


# 自分の1体が、今の相手と向き合ったときの見積もり
@dataclass(frozen=True)
class MatchUp:
    # 技の位置ごとの、相手に与えるダメージ
    attacks: Sequence[Attack]
    # 相手の、いちばん痛い技で受けるダメージ
    incoming: Attack
    # 相手より速い確率（トリックルーム中は、先に動ける確率）
    faster: float
    hp_ratio: float

    @property
    def best(self) -> Attack:
        return max(self.attacks, key=lambda attack: attack.damage, default=NO_ATTACK)


    # attackを使い続ければ、相手に倒されるより先に倒せる確率（1対1で勝てる見込み）
    # hits_takenは、その前に受ける攻撃の回数（交代で出るときは1回）
    def duel(self, attack: Attack, hits_taken: int = 0) -> float:
        own_turns = _turns_to_knock_out(attack.damage)
        foe_turns = _turns_to_knock_out(self.incoming.damage) - hits_taken
        if foe_turns <= 0 or own_turns > foe_turns:
            return 0.0
        return 1.0 if own_turns < foe_turns else self.faster

    # 今のHPで、あと何ターン耐えられるか（0〜1。1なら十分長い）
    @property
    def endurance(self) -> float:
        return _turns_to_knock_out(self.incoming.damage) / MAX_TURNS_TO_KNOCK_OUT


# 残りHPのdamage（割合）ずつ減らすと、何ターンで倒せるか。命中率込みの平均なので、少しの余りは切り捨てる
def _turns_to_knock_out(damage: float) -> int:
    if damage <= 0:
        return MAX_TURNS_TO_KNOCK_OUT
    return min(MAX_TURNS_TO_KNOCK_OUT, max(1, math.ceil(0.9 / damage)))


# moveを1回使ったときの見積もり。battleのpokemon1が攻撃する側。battleの中身を書き換えることがある
def _estimate(battle: Battle, move: BaseMove) -> Attack:
    attacker, defender = battle.pokemon1, battle.pokemon2
    hit_rate = battle.get_effective_hitrate(move, attacker, defender)
    # 命中率の0は必中を表す
    hit = hit_rate / 100 if hit_rate else 1.0
    turns = _turns_needed(battle, move)
    remaining_hp = defender.current_status.current_hp
    damage = _damage_on_hit(battle, move)
    return Attack(hit * min(1.0, damage / remaining_hp) / turns,
                  hit if damage >= remaining_hp and turns == 1 else 0.0)


# 攻撃する側とされる側を入れ替えた対戦
def _swap_sides(battle: Battle) -> Battle:
    swapped = Battle(battle.trainer2, battle.trainer1, rng=battle.rng, record_events=False)
    swapped.stages1, swapped.stages2 = battle.stages2, battle.stages1
    swapped.weather, swapped.turn = battle.weather, battle.turn
    # 自分も攻撃技を選ぶとする（相手のふいうちは成功する）
    swapped.pokemon2.current_status.selected_move_this_turn = Struggle()
    return swapped


class SituationReader:
    """1回の判断の観測から、自分の各個体の見積もりを作り、行動ごとの特徴を出す。"""

    # used_move_idsは、場の個体が出てから使った技
    # max_hypothesesは、使う相手のセットの仮説の数。少ないほど速い
    def __init__(self, observation: TurnObservation, memory: OpponentMemory, used_move_ids=(),
                 max_hypotheses: int = MAX_HYPOTHESES):
        self.observation = observation
        self._memory = memory
        self._used_move_ids = used_move_ids
        self._max_hypotheses = max_hypotheses
        self._turns_on_field = observation.turn - memory.switched_in_turns.get(OWNER_OWN, 0)
        self._candidates = self._opponent_candidates()
        self.match_ups: Dict[int, MatchUp] = {}
        for view in observation.own_team:
            if not view.is_fainted:
                self.match_ups[view.party_index] = self._match_up(view.party_index)

    # 相手の場の個体の候補。倒れていて次が分からなければ空
    def _opponent_candidates(self) -> List[OpponentCandidate]:
        view = self.observation.opponent_active
        if view is None or view.is_fainted:
            return []
        hypotheses = infer_opponent_sets(self.observation, self._memory.excluded_items)[view.party_index]
        hypotheses = hypotheses[:self._max_hypotheses]
        total = sum(hypothesis.probability for hypothesis in hypotheses)
        sets = load_pokemon_data()[view.pokemon_id]["indivisual"]
        ability_id = opponent_ability_candidates(view)[0]
        candidates = []
        for hypothesis in hypotheses:
            item_id = self._memory.changed_items.get(view.party_index, sets[hypothesis.indivisual_id]["item"])
            candidates.append(OpponentCandidate(hypothesis.probability / total, ability_id, hypothesis.iv,
                                                hypothesis.indivisual_id, item_id))
        return candidates

    def _build(self, own_index: int, candidate: OpponentCandidate) -> Battle:
        is_active = own_index == self.observation.own_active_index
        return build_assumed_battle(self.observation, own_index, candidate,
                                    self._turns_on_field if is_active else 1, self._used_move_ids if is_active else ())

    def _match_up(self, own_index: int) -> MatchUp:
        view = self.observation.own_team[own_index]
        attacks = []
        for move_view in view.moves:
            damage = knock_out = 0.0
            for candidate in self._candidates:
                battle = self._build(own_index, candidate)
                move = battle.pokemon1.moves[move_view.slot]
                if move.category == CATEGORY_STATUS or move_view.current_pp <= 0:
                    break
                attack = _estimate(battle, move)
                damage += candidate.probability * attack.damage
                knock_out += candidate.probability * attack.knock_out
            attacks.append(Attack(damage, knock_out))
        damage = knock_out = faster = 0.0
        for candidate in self._candidates:
            incoming = self._incoming(own_index, candidate)
            damage += candidate.probability * incoming.damage
            knock_out += candidate.probability * incoming.knock_out
            faster += candidate.probability * self._faster(own_index, candidate)
        return MatchUp(attacks, Attack(damage, knock_out), faster, view.current_hp / view.max_hp)

    # 相手の、いちばん痛い技。こだわり系の持ち物なら、最後に使った技だけ
    def _incoming(self, own_index: int, candidate: OpponentCandidate) -> Attack:
        view = self.observation.opponent_active
        if "recharging" in self.observation.opponent_volatile:
            return NO_ATTACK
        move_ids = load_pokemon_data()[view.pokemon_id]["indivisual"][candidate.indivisual_id]["move"]
        last_move_id = self._memory.last_move_ids.get(OWNER_OPPONENT)
        best = NO_ATTACK
        for move_id in move_ids:
            move = create_move(move_id)
            if move.category == CATEGORY_STATUS:
                continue
            battle = _swap_sides(self._build(own_index, candidate))
            if battle.pokemon1.held_item.locks_move and last_move_id in move_ids and move_id != last_move_id:
                continue
            attack = _estimate(battle, move)
            best = Attack(max(best.damage, attack.damage), max(best.knock_out, attack.knock_out))
        if view.status_condition in ("sleep", "freeze"):
            return Attack(best.damage * ASLEEP_ACT_CHANCE, best.knock_out * ASLEEP_ACT_CHANCE)
        return best

    def _faster(self, own_index: int, candidate: OpponentCandidate) -> float:
        battle = self._build(own_index, candidate)
        own, opponent = battle.get_effective_speed(battle.pokemon1), battle.get_effective_speed(battle.pokemon2)
        if own == opponent:
            return 0.5
        return float((own > opponent) != (self.observation.trick_room_turns > 0))

    # ---- 特徴 ----

    def features(self, action: TurnAction) -> Features:
        if action.kind == ACTION_SWITCH:
            features = self._switch_features(action.index)
        elif action.index is None:
            features = {"わるあがき": 1.0}
        else:
            features = self._move_features(action.index)
        return {name: value for name, value in features.items() if value}

    # 場の個体が倒れていれば（倒れた後に出す個体を選ぶとき）、今の個体の見積もりは無い
    def _switch_features(self, index: int) -> Features:
        observation, new = self.observation, self.match_ups[index]
        view, side = observation.own_team[index], observation.own_side
        # 倒れた後に出るなら攻撃を受けずに、自分から交代するなら1回受けてから戦い始める
        current = self.match_ups.get(observation.own_active_index)
        entry_duel = new.duel(new.best, 0 if current is None else 1)
        features = {
            "交代": 1.0,
            "交代先: 与えるダメージ": new.best.damage,
            "交代先: 倒せる": new.best.knock_out,
            "交代先: 先に動いて倒せる": new.best.knock_out * new.faster,
            "交代先: 1対1で勝てる": entry_duel,
            "交代先: 耐えられる長さ": new.endurance,
            "交代先: 受けるダメージ": new.incoming.damage,
            "交代先: 倒される": new.incoming.knock_out,
            "交代先: 先に倒される": new.incoming.knock_out * (1 - new.faster),
            "交代先: 相手より速い": new.faster,
            "交代先: HP": new.hp_ratio,
            "交代先: 状態異常": float(view.status_condition is not None),
            "交代先: 設置技": (side.stealth_rock + side.spikes + side.toxic_spikes) / 3,
        }
        if current is not None:
            stages = observation.own_stages.values()
            bad = sum(name in _BAD_VOLATILES for name in observation.own_volatile)
            bad += observation.own_active.status_condition == "toxic"
            current_duel = current.duel(current.best)
            features.update({
                "交代: 勝てない個体から勝てる個体へ": (1 - current_duel) * entry_duel,
                "今の個体: 1対1で勝てる": current_duel,
                "今の個体: 耐えられる長さ": current.endurance,
                "今の個体: 与えるダメージ": current.best.damage,
                "今の個体: 先に動いて倒せる": current.best.knock_out * current.faster,
                "今の個体: 受けるダメージ": current.incoming.damage,
                "今の個体: 先に倒される": current.incoming.knock_out * (1 - current.faster),
                "今の個体: HP": current.hp_ratio,
                "今の個体: 能力が上がっている": sum(max(0, stage) for stage in stages) / 6,
                "今の個体: 能力が下がっている": sum(max(0, -stage) for stage in stages) / 6,
                "今の個体: 悪い状態": float(bad),
                "今の個体: 出たばかり": float(self._turns_on_field <= 1),
            })
        return features

    def _move_features(self, slot: int) -> Features:
        current = self.match_ups[self.observation.own_active_index]
        attack = current.attacks[slot]
        move = create_move(self.observation.own_active.moves[slot].move_id)
        # 相手より先に動ける確率
        first = current.faster if move.priority == 0 else float(move.priority > 0)
        features = {
            "技: 動く前に倒される": current.incoming.knock_out * (1 - first),
            "技: 自分が倒れる": current.hp_ratio * move.user_faints_on_use,
        }
        if move.category == CATEGORY_STATUS:
            features.update(self._status_move_features(move, current, first))
            return features
        features.update({
            "攻撃: ダメージ": attack.damage,
            "攻撃: 倒せる": attack.knock_out,
            "攻撃: 先に動いて倒せる": attack.knock_out * first,
            "攻撃: この技で1対1に勝てる": current.duel(attack),
            "攻撃: いちばんの技": float(attack.damage > 0 and attack.damage == current.best.damage),
            "攻撃: 効かない": float(attack.damage == 0),
            "攻撃: 先に動ける技": attack.damage * (move.priority > 0),
            "攻撃: 次に動けない": float(move.requires_recharge),
            "攻撃: 溜めが要る": float(move.requires_charge_turn),
            "攻撃: 技が固定される": float(move.is_rampage),
        })
        has_status = self.observation.opponent_active.status_condition is not None
        for effect in move.effects:
            # 倒せば、相手への追加効果は要らない
            left = attack.damage * (1 - attack.knock_out)
            if effect[0] in ("recoil", "recoil_max_hp"):
                _add(features, "攻撃: 反動", effect[1] * attack.damage)
            elif effect[0] == "drain":
                _add(features, "攻撃: 吸い取る", effect[1] * attack.damage * (1 - current.hp_ratio))
            elif effect[0] in ("status", "status_random") and effect[1] == "target" and not has_status:
                _add(features, "攻撃: 状態異常の追加効果", effect[-1] * min(1.0, 2 * left))
            elif effect[0] == "flinch":
                _add(features, "攻撃: ひるませる", effect[-1] * first * min(1.0, 2 * left))
            elif effect[0] == "stat":
                _, target, _, stages, chance = effect
                sign = stages if target == "self" else -stages
                _add(features, "攻撃: 能力の追加効果", sign * chance / 2)
            elif effect[0] == "self_switch":
                _add(features, "攻撃: 交代もする", 1.0)
        return features

    # 補助技。何をする技かごとに特徴を分け、もう効かないと分かっていれば「効かない」だけにする
    def _status_move_features(self, move: BaseMove, current: MatchUp, first: float) -> Features:
        observation = self.observation
        opponent = observation.opponent_active
        own_volatile, foe_volatile = observation.own_volatile, observation.opponent_volatile
        hit = move.hitrate / 100 if move.hitrate else 1.0
        # 相手の攻撃をどれだけ耐えられるか（能力を上げる技は、次のターンも場に居ないと活きない）
        safety = 1 - min(1.0, current.incoming.damage)
        features: Features = {"補助: 共通": 1.0, "補助: 耐えられる長さ": current.endurance,
                              "補助: 攻撃だけで1対1に勝てる": current.duel(current.best),
                              "補助: 相手のHP": opponent.hp_ratio, "補助: 倒せるのに攻撃しない": current.best.knock_out}
        useless = False
        if move.id in PROTECT_FAMILY_MOVE_IDS:
            repeated = self._memory.last_move_ids.get(OWNER_OWN) in PROTECT_FAMILY_MOVE_IDS
            features["補助: 続けてまもる" if repeated else "補助: まもる"] = 1.0
            damaged = opponent.status_condition in ("toxic", "burn", "poison") or "seeded" in foe_volatile
            features["補助: まもって削る"] = float(damaged and not repeated)
        for effect in move.effects:
            kind = effect[0]
            if kind == "status" and effect[1] == "target":
                blocked = "confused" in foe_volatile if effect[2] == "confusion" else opponent.status_condition is not None
                if blocked or "substitute" in foe_volatile or observation.opponent_side.safeguard_turns > 0:
                    useless = True
                else:
                    _add(features, "補助: " + _CONDITION_NAMES.get(effect[2], "ほかの状態異常"), hit)
            elif kind in ("stat", "stat_multi"):
                changes = [(effect[2], effect[3])] if kind == "stat" else effect[2]
                for stat, stages in changes:
                    self._add_stage_features(features, effect[1], stat, stages, current, safety)
            elif kind in ("heal", "roost"):
                useless = current.hp_ratio >= 1
                _add(features, "補助: 回復", 1 - current.hp_ratio)
                _add(features, "補助: 回復が追いつかない", float(current.incoming.damage * current.hp_ratio > 0.5))
            elif kind == "rest":
                useless = current.hp_ratio >= 1
                _add(features, "補助: ねむる", 1 - current.hp_ratio)
            elif kind == "set_hazard":
                unseen = observation.opponent_team_size - 1 - sum(
                    view.is_fainted for view in observation.opponent_seen if not view.is_active)
                useless = effect[1] == "stealth_rock" and observation.opponent_side.stealth_rock
                _add(features, "補助: 設置技", unseen / 2)
            elif kind == "set_screen":
                side = observation.own_side
                turns = side.reflect_elapsed_turns if effect[1] == "reflect" else side.light_screen_elapsed_turns
                useless = turns is not None
                _add(features, "補助: 壁", 1.0)
            elif kind == "set_weather":
                useless = observation.weather == effect[1]
                _add(features, "補助: 天候", 1.0)
            elif kind == "trick_room":
                _add(features, "補助: トリックルーム", 1 - 2 * current.faster)
            elif kind == "force_switch":
                _add(features, "補助: 相手を入れ替える", sum(max(0, stage) for stage in observation.opponent_stages.values()) / 2)
            elif kind == "destiny_bond":
                _add(features, "補助: みちづれ", current.incoming.knock_out * first)
            elif kind == "baton_pass":
                _add(features, "補助: バトンタッチ", sum(observation.own_stages.values()) / 2)
            elif kind in _SIMPLE_EFFECTS:
                name, volatile, owner = _SIMPLE_EFFECTS[kind]
                useless = volatile in (own_volatile if owner == OWNER_OWN else foe_volatile)
                if kind == "substitute":
                    useless = useless or current.hp_ratio <= 0.25
                _add(features, "補助: " + name, hit)
        if useless:
            return {"補助: 共通": 1.0, "補助: 効かない": 1.0}
        return features

    # 能力ランクを変える技。上げるほど・既に上がっているほど価値は減るので、今のランクも特徴にする
    def _add_stage_features(self, features: Features, target: str, stat: str, stages: int, current: MatchUp,
                            safety: float):
        if target != "self":
            _add(features, "補助: 相手の能力を下げる", -stages / 2)
            return
        now = self.observation.own_stages.get(stat, 0)
        if stat in ("atk", "spatk"):
            _add(features, "補助: 攻撃を上げる", stages / 2)
            _add(features, "補助: 攻撃を上げる余裕", stages / 2 * safety)
        elif stat == "spd":
            _add(features, "補助: 素早さを上げる", stages / 2 * (1 - current.faster))
        else:
            _add(features, "補助: 守りを上げる", stages / 2)
            _add(features, "補助: 守りを上げる余裕", stages / 2 * safety)
        _add(features, "補助: もう上がっている", max(0, now) / 2 * (stages > 0))


def _add(features: Features, name: str, value: float):
    features[name] = features.get(name, 0.0) + value
