"""原作のファクトリーの相手トレーナーが、技を選ぶときに見ている対戦の様子。

技の選び方（trainer_ai_moves.py と trainer_ai_expert.py）が共通で使う。どちらも、プラチナの解析（pret/pokeplatinum、
コミット e57ce1b）の trainer_ai/trainer_ai.c に合わせている。
"""
from typing import Dict, Iterable, Optional, Set, Tuple

from battlelogic.battle import Battle
from battlelogic.type_chart import resolve_type_id
from factory.trainer_ai import ABILITY_ARENA_TRAP, FLOATING, INEFFECTIVE, STRUGGLE_ID, _field_effectiveness, estimate_damage
from move.base_move import BaseMove
from move.movefactory import create_move
from move.struggle import Struggle
from pokemon import Pokemon
from readpokemondata import load_pokemon_data
from trainer import Trainer

ABILITY_MAGNET_PULL = 78

# 相性による減点を最初に調べる技かどうかの例外。原作では、技の「効果」の番号で決めている
# 威力があっても調べない技（sNoDamageCalcMoveEffects）：だいばくはつ・ゆめくい・ゴッドバード・反動で動けなくなる技・
# ソーラービーム・はきだす・きあいパンチ・ばかぢから・ふいうち・もろはのずつき
SKIPS_DAMAGE_CHECK = frozenset((137, 112, 206, 11, 12, 25, 39, 89, 262, 19, 178, 33, 55, 144, 232))
# 威力のデータが1でも調べる技（sAltPowerMoveEffects）：くさむすび・おんがえし・ジャイロボール・やつあたり
VARIABLE_POWER = frozenset((70, 104, 129, 175))

# まもる・みきり・こらえる（続けて出すと失敗しやすくなる技）
PROTECTING_MOVES = frozenset((65, 96, 51))

# 相性を数で表すときの値（TYPE_MULTI_*_DAMAGE）。等倍が40
EFFECTIVENESS_BASE = 40
EFFECTIVENESS_QUARTER = 10
EFFECTIVENESS_HALF = 20
EFFECTIVENESS_DOUBLE = 80
EFFECTIVENESS_QUADRUPLE = 160
# タイプ一致の1.5倍が掛かった値 → 掛かっていない値（等倍の60だけは、原作でも戻していない）
_WITHOUT_STAB = {15: EFFECTIVENESS_QUARTER, 30: EFFECTIVENESS_HALF, 120: EFFECTIVENESS_DOUBLE,
                 240: EFFECTIVENESS_QUADRUPLE}

# まだ調べていないことを表す値（Noneは「無し」と分かったことを表す）
_UNKNOWN = object()

# 原作の抽選は、0〜255の乱数で行う
RANDOM_RANGE = 256

SPEED_FASTER = "faster"
SPEED_SLOWER = "slower"
SPEED_TIE = "tie"


# 技の点数を付けている間、相手トレーナーから見える対戦の様子。moveは今点数を付けている技。
# me が相手トレーナーの場の個体、foe がプレイヤーの場の個体（原作の AI_BATTLER_ATTACKER と AI_BATTLER_DEFENDER）
class TurnView:
    def __init__(self, battle: Battle, trainer: Trainer, move: BaseMove):
        self.battle = battle
        self.trainer = trainer
        self.move = move
        self.me: Pokemon = trainer.active
        self.foe: Pokemon = battle.get_opponent(self.me)
        self.foe_trainer: Trainer = battle.get_trainer(self.foe)
        self.my_status = self.me.current_status
        self.foe_status = self.foe.current_status
        self.my_stages = battle.get_stages(self.me)
        self.foe_stages = battle.get_stages(self.foe)
        self.my_ability: int = battle.get_ability(self.me).id
        self._damages: Optional[Dict[int, int]] = None
        self._foe_records: Optional[Tuple[Optional[int], Set[int], Optional[int]]] = None

    # 256分のthresholdの確率でTrue（AICmd_IfRandomLessThan）
    def roll_under(self, threshold: int) -> bool:
        return self.battle.rng.randrange(RANDOM_RANGE) < threshold

    # 覚えている技のダメージの見積もり（技のID → ダメージ。比べない技は0）。技を選ぶ間は変わらないので1回だけ計算する
    # PPが無い・出せない技も入る（原作でも、出せない技とも比べている）
    def get_damages(self) -> Dict[int, int]:
        if self._damages is None:
            self._damages = {}
            for move in self.me.moves:
                damage = estimate_damage(self.battle, self.me, self.foe, move) if compares_damage(move) else 0
                self._damages[move.id] = damage
        return self._damages

    # プレイヤーの場の個体の特性だと思っているもの（AICmd_LoadBattlerAbility）。いえきで消されていればNone
    # 判明していなければ、種族が持ちうる特性から選ぶ。2つあるときは調べるたびにコインを投げ直す
    def guess_foe_ability(self) -> Optional[int]:
        if self.foe_status.is_ability_suppressed:
            return None
        if self._is_foe_ability_known():
            return self.foe.ability.id
        possible = load_pokemon_data()[self.foe.pokemon_id]["ability"]
        return possible[self.battle.rng.randrange(len(possible))] if len(possible) > 1 else possible[0]

    # プレイヤーの場の個体が、確かにその特性を持っていると言えるか（AICmd_CheckBattlerAbility）
    def is_sure_of_foe_ability(self, ability_id: int) -> bool:
        if self.foe_status.is_ability_suppressed:
            return False
        if self._is_foe_ability_known():
            return self.foe.ability.id == ability_id
        return load_pokemon_data()[self.foe.pokemon_id]["ability"] == [ability_id]

    # プレイヤーの場の個体の特性が、場に出てから画面のメッセージで判明したか。交代すると忘れる
    # 相手を逃がさない特性だけは、判明していなくても知っている
    def _is_foe_ability_known(self) -> bool:
        if self.foe.ability.id in (ABILITY_ARENA_TRAP, ABILITY_MAGNET_PULL):
            return True
        side = self.battle.get_side(self.foe_trainer)
        for event in reversed(self.battle.events):
            if event.side == side:
                if event.kind == "ability":
                    return True
                if event.kind == "switch_in":
                    return False
        return False

    # 技がタイプ相性・ふゆう・でんじふゆうで無効になるか（AICmd_IfMoveEffectivenessEquals の TYPE_MULTI_IMMUNE）
    def is_immune(self) -> bool:
        flags, _ = _field_effectiveness(self.battle, self.move, self.me, self.foe)
        return INEFFECTIVE in flags or FLOATING in flags

    # 相性を、等倍を40とした数で表す（AICmd_IfMoveEffectivenessEquals）。無効なら0、1/4・1/2・2・4倍なら10・20・80・160
    # タイプ一致（1.5倍）は戻してから返す。原作は他の倍率を戻し忘れているので、たつじんのおび・フィルター等では
    # どれとも一致しない数になり（2倍でも2倍と思わない）、てきおうりょくのタイプ一致（2倍）は、2倍の相性を4倍だと思う
    def effectiveness(self) -> int:
        flags, value = _field_effectiveness(self.battle, self.move, self.me, self.foe, EFFECTIVENESS_BASE)
        if INEFFECTIVE in flags or FLOATING in flags:
            return 0
        return _WITHOUT_STAB.get(value, value)

    # 4倍の相性か
    def is_quadruple(self) -> bool:
        return self.effectiveness() == EFFECTIVENESS_QUADRUPLE

    # 無効・いまひとつの相性か
    def is_resisted(self) -> bool:
        return self.effectiveness() in (0, EFFECTIVENESS_QUARTER, EFFECTIVENESS_HALF)

    # 2倍・4倍の相性か
    def is_super_effective(self) -> bool:
        return self.effectiveness() in (EFFECTIVENESS_DOUBLE, EFFECTIVENESS_QUADRUPLE)

    # HPの割合（%。端数切り捨て）
    def my_hp_percent(self) -> int:
        return self.my_status.current_hp * 100 // self.me.status.hp

    def foe_hp_percent(self) -> int:
        return self.foe_status.current_hp * 100 // self.foe.status.hp

    # 場の個体を除いた、生きている手持ちの数
    def my_bench_count(self) -> int:
        return len(self.trainer.find_switch_candidates())

    def foe_bench_count(self) -> int:
        return len(self.foe_trainer.find_switch_candidates())

    def foe_is_safeguarded(self) -> bool:
        return self.foe_trainer.safeguard_turns_remaining > 0

    def foe_has_status(self) -> bool:
        return self.foe_status.status_condition is not None

    def foe_is_asleep(self) -> bool:
        return self.foe_status.status_condition == "sleep"

    def foe_has_type(self, *type_names: str) -> bool:
        return _has_type(self.foe, type_names)

    def i_have_type(self, *type_names: str) -> bool:
        return _has_type(self.me, type_names)

    def foe_is_confused(self) -> bool:
        return self.foe_status.confusion_turns_remaining > 0

    def foe_is_infatuated(self) -> bool:
        return self.foe_status.infatuated_by is not None

    # もうどくか（ふつうのどくは含まない）
    def foe_is_badly_poisoned(self) -> bool:
        return self.foe_status.visible_status_condition == "toxic"

    # 場に出て最初のターンか（AICmd_LoadIsFirstTurnInBattle）
    def is_my_first_turn(self) -> bool:
        return self.my_status.turns_on_field <= 1

    def i_know(self, *move_ids: int) -> bool:
        return any(move.id in move_ids for move in self.me.moves)

    # プレイヤーの場の個体が出してきたことを、場に出てからの出来事で調べる。交代すると忘れる
    # 返すのは (最後に出した技のID, 見た技のIDの集合, 知っている持ち物のID)
    # 最後に出した技は、外れた・防がれた技も含む。まひ等で動けなかったターンの後は「無し」（None）になる。ねごと・まねっこなら、それ自身
    # 持ち物は、画面で名前が出たもの。使い切った・落とされた後も、まだ持っていると思っている（原作のとおり）
    def _get_foe_records(self) -> Tuple[Optional[int], Set[int], Optional[int]]:
        if self._foe_records is None:
            side = self.battle.get_side(self.foe_trainer)
            last_move_id, move_ids, item_id = _UNKNOWN, set(), None
            for event in reversed(self.battle.events):
                if event.side != side:
                    continue
                if event.kind == "switch_in":
                    break
                if event.kind == "move":
                    move_ids.add(event.data["move_id"])
                    if last_move_id is _UNKNOWN:
                        last_move_id = event.data["move_id"]
                elif event.kind == "cant_move" and last_move_id is _UNKNOWN:
                    last_move_id = None
                elif item_id is None and self._is_foe_active_event(event):
                    if event.kind == "item_activate":
                        item_id = event.data["item_id"]
                    elif event.kind == "item":
                        item_id = event.data["after"] if event.data["after"] is not None else event.data["before"]
            self._foe_records = (None if last_move_id is _UNKNOWN else last_move_id), move_ids, item_id
        return self._foe_records

    def _is_foe_active_event(self, event) -> bool:
        return event.data.get("party_index") == self.foe_trainer.active_index

    # プレイヤーの場の個体が最後に出した技（movePrevByBattler）。無ければ、ノーマル・物理・威力0の技として扱う（MOVE_NONE）
    def foe_last_move(self) -> BaseMove:
        move_id = self._get_foe_records()[0]
        if move_id is None:
            return _make_no_move()
        return Struggle() if move_id == STRUGGLE_ID else create_move(move_id)

    def foe_last_move_id(self) -> Optional[int]:
        return self._get_foe_records()[0]

    # プレイヤーの場の個体が、その技のどれかを使ったのを見たか
    def foe_is_known_to_have(self, *move_ids: int) -> bool:
        return not self._get_foe_records()[1].isdisjoint(move_ids)

    # プレイヤーの場の個体の、画面で判明した持ち物のID
    def known_foe_item_id(self) -> Optional[int]:
        return self._get_foe_records()[2]

    # 自分のまもる・みきり・こらえるが、直前まで何回続けて成功しているか（AICmd_LoadProtectChain）
    # 最後に出した技がこの3つでなければ0
    def my_protect_chain(self) -> int:
        side = self.battle.get_side(self.trainer)
        for event in reversed(self.battle.events):
            if event.side == side and event.kind in ("move", "cant_move", "switch_in"):
                is_protecting = event.kind == "move" and event.data["move_id"] in PROTECTING_MOVES
                return self.my_status.protect_stall_counter if is_protecting else 0
        return 0

    # 自分から見た素早さの比較（BattleSystem_CompareBattlerSpeed）。トリックルーム中は、遅い方を「速い」とする
    # 同じ素早さなら、1/2で「同じ」、1/2で「速い」になる。せんせいのツメが発動する個体は、発動しない個体より速い
    # (原作では、このターンの行動順に使う判定と同じ結果になる。ここでは別に判定する)
    def compare_speed(self) -> str:
        my_claw = self.me.held_item.try_move_first(self.battle)
        foe_claw = self.foe.held_item.try_move_first(self.battle)
        if my_claw != foe_claw:
            return SPEED_FASTER if my_claw else SPEED_SLOWER
        my_speed = self.battle.get_effective_speed(self.me)
        foe_speed = self.battle.get_effective_speed(self.foe)
        if self.battle.trick_room_turns_remaining > 0 and not my_claw:
            my_speed, foe_speed = -my_speed, -foe_speed
        if my_speed == foe_speed:
            return SPEED_TIE if self.battle.rng.randrange(2) == 1 else SPEED_FASTER
        return SPEED_FASTER if my_speed > foe_speed else SPEED_SLOWER

    def is_slower(self) -> bool:
        return self.compare_speed() == SPEED_SLOWER


def _has_type(pokemon: Pokemon, type_names: Iterable[str]) -> bool:
    for type_name in type_names:
        if resolve_type_id(type_name) in (pokemon.type1, pokemon.type2):
            return True
    return False


# 技を出していないとき（MOVE_NONE）の代わりの技。原作のデータでは、ノーマル・物理・威力0になっている
def _make_no_move() -> BaseMove:
    move = Struggle()
    move.power = 0
    move.is_typeless = False
    return move


# 原作の相手が、ダメージを計算して比べる技かどうか（AICmd_FlagMoveDamageScore の最初の判定）
def compares_damage(move: BaseMove) -> bool:
    return move.id in VARIABLE_POWER or (move.power > 1 and move.id not in SKIPS_DAMAGE_CHECK)
