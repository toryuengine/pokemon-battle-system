"""原作のファクトリーの相手トレーナーの、技の選び方。

プラチナの解析（pret/pokeplatinum、コミット e57ce1b）の trainer_ai/trainer_ai.c と trainer_ai/script.s に合わせている。
HGSS のソースは確かめていない。

4つの技にそれぞれ100点を付け、相手が持つ「フラグ」ごとの判定で加点・減点して、一番点数の高い技を選ぶ（同点ならランダム）。
どの周の相手がどのフラグを持つかは rules.trainer_ai_flags にある。
- Basic: 効果が無い・意味が無い技を減点する（_score_basic。script.s の Basic_Main）
- EvalAttack: 倒せる技に加点し、ダメージが一番大きくない技を減点する（_score_eval_attack。EvalAttack_Main）
- Expert: まだ実装していない（Issue 75）。フラグがあっても点数は変わらない

原作の思考は、プレイヤーの特性を「画面で判明していれば本物、まだなら、その種族が持ちうる特性のどれか」と思い込む。
一方、タイプ相性の判定（ふゆうを含む）・素早さ・持ち物は、本物を見ている。
"""
from typing import Callable, Dict, Iterable, List, Optional

from battlelogic.battle import Battle
from battlelogic.type_chart import resolve_type_id
from factory import rules
from factory.trainer_ai import ABILITY_ARENA_TRAP, ABILITY_VOLT_ABSORB, ABILITY_WATER_ABSORB, ABILITY_FLASH_FIRE, FLOATING, \
    INEFFECTIVE, STAGE_NAMES, WEATHER_BALL_ID, _field_effectiveness, estimate_damage
from move.base_move import BaseMove
from pokemon import Pokemon
from readpokemondata import load_pokemon_data
from trainer import Trainer

ABILITY_DAMP = 8
ABILITY_OBLIVIOUS = 12
ABILITY_SOUNDPROOF = 14
ABILITY_POISON_HEAL = 19
ABILITY_STURDY = 20
ABILITY_KEEN_EYE = 21
ABILITY_GUTS = 26
ABILITY_HYDRATION = 28
ABILITY_STICKY_HOLD = 29
ABILITY_STENCH = 31
ABILITY_SWIFT_SWIM = 34
ABILITY_ICE_BODY = 38
ABILITY_KLUTZ = 40
ABILITY_PICKUP = 43
ABILITY_INSOMNIA = 44
ABILITY_OWN_TEMPO = 45
ABILITY_LEVITATE = 46
ABILITY_SUCTION_CUPS = 55
ABILITY_RUN_AWAY = 59
ABILITY_HYPER_CUTTER = 61
ABILITY_MOLD_BREAKER = 62
ABILITY_WATER_VEIL = 64
ABILITY_NO_GUARD = 67
ABILITY_CLEAR_BODY = 69
ABILITY_SPEED_BOOST = 73
ABILITY_LEAF_GUARD = 76
ABILITY_MAGNET_PULL = 78
ABILITY_IMMUNITY = 82
ABILITY_MOTOR_DRIVE = 85
ABILITY_TRUANT = 88
ABILITY_SLOW_START = 89
ABILITY_MAGIC_GUARD = 90
ABILITY_VITAL_SPIRIT = 91

THUNDER_WAVE_ID = 105
SWALLOW_ID = 179
EXPLOSION_ID = 137
FUTURE_SIGHT_ID = 201
TOXIC_ORB_ID = 36

# 技1つの最初の点数
INITIAL_SCORE = 100
MAX_STAGE = 6
MIN_STAGE = -6

# 相性による減点を最初に調べる技かどうかの例外。原作では、技の「効果」の番号で決めている
# 威力があっても調べない技（sNoDamageCalcMoveEffects）：だいばくはつ・ゆめくい・ゴッドバード・反動で動けなくなる技・
# ソーラービーム・はきだす・きあいパンチ・ばかぢから・ふいうち・もろはのずつき
SKIPS_DAMAGE_CHECK = frozenset((137, 112, 206, 11, 12, 25, 39, 89, 262, 19, 178, 33, 55, 144, 232))
# 威力のデータが1でも調べる技（sAltPowerMoveEffects）：くさむすび・おんがえし・ジャイロボール・やつあたり
VARIABLE_POWER = frozenset((70, 104, 129, 175))
# 一撃必殺のうち、最初に相性を調べる2つ（じわれ・つのドリル）
CHECKED_OHKO = frozenset((88, 167))

# ぼうおんの相手に減点する技：いやなおと・ほえる・うたう・くさぶえ・むしのさざめき（ハイパーボイスは、原作でも抜けている）
SOUND_MOVES = frozenset((58, 140, 204, 208, 248))

# 判明していない特性の思い込みで、タイプごと無効と判断する特性。でんきエンジン・ちくでん→でんき、のように引く
# かんそうはだ→みず も入れるつもりだったようだが、原作は条件をふゆうと書き間違えていて、働かない（原作のバグ）
ABSORBED_TYPES = {
    ABILITY_VOLT_ABSORB: "でんき",
    ABILITY_MOTOR_DRIVE: "でんき",
    ABILITY_WATER_ABSORB: "みず",
    ABILITY_FLASH_FIRE: "ほのお",
    ABILITY_LEVITATE: "じめん",
}

# 必ず先に行動できる技のうち、倒せるときにさらに加点する技：でんこうせっか・アクアジェット・こおりのつぶて・しんくうは・かげうち・
# バレットパンチ・しんそく（ねこだまし・ふいうちは入らない）
PRIORITY_ATTACKS = frozenset((49, 80, 189, 220, 223, 230, 265))
# 失敗しやすい・代償が大きいので、ダメージでは比べず、減点することが多い技：だいばくはつ・きあいパンチ・ふいうち
RISKY_ATTACKS = frozenset((EXPLOSION_ID, 33, 144))

# 相性を数で表すときの、等倍の値（TYPE_MULTI_BASE_DAMAGE）と、4倍の値
EFFECTIVENESS_BASE = 40
EFFECTIVENESS_QUADRUPLE = 160

# 原作の抽選は、0〜255の乱数で行う
RANDOM_RANGE = 256

SPEED_FASTER = "faster"
SPEED_SLOWER = "slower"
SPEED_TIE = "tie"


# 技の点数を付けている間、相手トレーナーから見える対戦の様子。moveは今点数を付けている技。
# me が相手トレーナーの場の個体、foe がプレイヤーの場の個体（原作の AI_BATTLER_ATTACKER と AI_BATTLER_DEFENDER）
class _View:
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

    # 256分のthresholdの確率でTrue（AICmd_IfRandomLessThan）
    def roll_under(self, threshold: int) -> bool:
        return self.battle.rng.randrange(RANDOM_RANGE) < threshold

    # 覚えている技のダメージの見積もり（技のID → ダメージ。比べない技は0）。技を選ぶ間は変わらないので1回だけ計算する
    # PPが無い・出せない技も入る（原作でも、出せない技とも比べている）
    def get_damages(self) -> Dict[int, int]:
        if self._damages is None:
            self._damages = {}
            for move in self.me.moves:
                damage = estimate_damage(self.battle, self.me, self.foe, move) if _compares_damage(move) else 0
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

    # 4倍の相性か（AICmd_IfMoveEffectivenessEquals の TYPE_MULTI_QUADRUPLE_DAMAGE）
    # タイプ一致（1.5倍）は戻してから比べる。たつじんのおび・フィルター等の倍率は戻していないので、4倍でも4倍と思わなくなり、
    # てきおうりょくのタイプ一致（2倍）は、2倍の相性を4倍だと思う（原作のバグ）
    def is_quadruple(self) -> bool:
        flags, value = _field_effectiveness(self.battle, self.move, self.me, self.foe, EFFECTIVENESS_BASE)
        if INEFFECTIVE in flags or FLOATING in flags:
            return False
        return value in (EFFECTIVENESS_QUADRUPLE, EFFECTIVENESS_QUADRUPLE * 3 // 2)

    # HPの割合（%。端数切り捨て）
    def my_hp_percent(self) -> int:
        return self.my_status.current_hp * 100 // self.me.status.hp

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


def _has_type(pokemon: Pokemon, type_names: Iterable[str]) -> bool:
    for type_name in type_names:
        if resolve_type_id(type_name) in (pokemon.type1, pokemon.type2):
            return True
    return False


# ---- Basic：効果が無い・意味が無い技を減点する ----
# 以下の _check_* は、技の効果ごとの判定（script.s の Basic_Check*）。点数の増減を返す。
# 原作の判定にあっても、ファクトリーのセットに出てこない技・特性・持ち物の分は省いている


# ねむらせる技
def _check_sleep(view: _View) -> int:
    if view.foe_has_status() or view.foe_is_safeguarded():
        return -10
    return -10 if view.guess_foe_ability() in (ABILITY_INSOMNIA, ABILITY_VITAL_SPIRIT) else 0


# だいばくはつ
def _check_explosion(view: _View) -> int:
    if view.is_immune():
        return -10
    if view.my_ability != ABILITY_MOLD_BREAKER and view.guess_foe_ability() == ABILITY_DAMP:
        return -10
    if view.my_bench_count() > 0:
        return 0
    # 最後の1体のとき。プレイヤーも最後の1体なら、引き分けになるので減点は小さい
    return -10 if view.foe_bench_count() > 0 else -1


# あくむ
def _check_nightmare(view: _View) -> int:
    if view.foe_status.has_nightmare:
        return -10
    if not view.foe_is_asleep():
        return -8
    return -10 if view.guess_foe_ability() == ABILITY_MAGIC_GUARD else 0


# ゆめくい
def _check_dream_eater(view: _View) -> int:
    if not view.foe_is_asleep():
        return -8
    return -10 if view.is_immune() else 0


# 自分の能力ランクを上げる技。(能力, 最大まで上がっているときの点数) を順に調べる
def _check_raise(*stats, blocked_by_trick_room: bool = False) -> Callable[[_View], int]:
    def check(view: _View) -> int:
        if blocked_by_trick_room and view.battle.trick_room_turns_remaining > 0:
            return -10
        for stat, score in stats:
            if getattr(view.my_stages, stat) >= MAX_STAGE:
                return score
        return 0
    return check


# はらだいこ
def _check_belly_drum(view: _View) -> int:
    if view.my_hp_percent() < 51 or view.my_stages.atk >= MAX_STAGE:
        return -10
    return 0


# 自分の回避率を上げる技
def _check_raise_evasion(view: _View) -> int:
    if view.guess_foe_ability() == ABILITY_NO_GUARD or view.my_ability == ABILITY_NO_GUARD:
        return -10
    return -10 if view.my_stages.evasion >= MAX_STAGE else 0


# プレイヤーの能力ランクを下げる技
def _check_lower(stat: str) -> Callable[[_View], int]:
    def check(view: _View) -> int:
        if stat == "spd" and view.battle.trick_room_turns_remaining > 0:
            return -10
        if getattr(view.foe_stages, stat) <= MIN_STAGE:
            return -10
        if stat == "atk" and view.guess_foe_ability() == ABILITY_HYPER_CUTTER:
            return -10
        if stat == "spd" and view.is_sure_of_foe_ability(ABILITY_SPEED_BOOST):
            return -10
        if stat == "accuracy" and (view.my_ability == ABILITY_NO_GUARD
                                   or view.guess_foe_ability() in (ABILITY_KEEN_EYE, ABILITY_NO_GUARD)):
            return -10
        return -10 if view.guess_foe_ability() == ABILITY_CLEAR_BODY else 0
    return check


# じこあんじ。自分のランクが下がっていず、プレイヤーのランクも上がっていないなら意味が無い
def _check_psych_up(view: _View) -> int:
    for stat in STAGE_NAMES:
        if getattr(view.my_stages, stat) < 0 or getattr(view.foe_stages, stat) > 0:
            return 0
    return -10


# ほえる
def _check_force_switch(view: _View) -> int:
    if view.foe_bench_count() == 0:
        return -10
    if view.my_ability != ABILITY_MOLD_BREAKER and view.guess_foe_ability() == ABILITY_SUCTION_CUPS:
        return -10
    return 0


# HPを回復する技
def _check_recover(view: _View) -> int:
    return -8 if view.my_hp_percent() == 100 else 0


# どくどく
def _check_poison(view: _View) -> int:
    if view.foe_has_type("はがね", "どく"):
        return -10
    ability = view.guess_foe_ability()
    if ability in (ABILITY_IMMUNITY, ABILITY_MAGIC_GUARD, ABILITY_POISON_HEAL):
        return -10
    if ability == ABILITY_LEAF_GUARD and view.battle.weather == "sun":
        return -10
    if view.guess_foe_ability() == ABILITY_HYDRATION and view.battle.weather == "rain":
        return -10
    return -10 if view.foe_has_status() or view.foe_is_safeguarded() else 0


# ひかりのかべ・リフレクター・しんぴのまもり。もう張ってあれば意味が無い
def _check_own_side(attribute: str) -> Callable[[_View], int]:
    def check(view: _View) -> int:
        return -8 if getattr(view.trainer, attribute) > 0 else 0
    return check


# 一撃必殺
def _check_ohko(view: _View) -> int:
    if view.is_immune():
        return -10
    if view.my_ability != ABILITY_MOLD_BREAKER and view.guess_foe_ability() == ABILITY_STURDY:
        return -10
    return -10 if view.me.level < view.foe.level else 0


# 威力・ダメージが特殊な技。相性で無効なら減点するだけ
def _check_immunity(view: _View) -> int:
    return -10 if view.is_immune() else 0


# こんらんさせる技（いばるも同じ）
def _check_confuse(view: _View) -> int:
    if view.foe_status.confusion_turns_remaining > 0:
        return -5
    return -10 if view.guess_foe_ability() == ABILITY_OWN_TEMPO or view.foe_is_safeguarded() else 0


# まひさせる技
def _check_paralyze(view: _View) -> int:
    if view.is_immune() or view.guess_foe_ability() == ABILITY_MAGIC_GUARD:
        return -10
    if (view.my_ability != ABILITY_MOLD_BREAKER and view.move.id == THUNDER_WAVE_ID
            and view.guess_foe_ability() in (ABILITY_MOTOR_DRIVE, ABILITY_VOLT_ABSORB)):
        return -10
    return -10 if view.foe_has_status() or view.foe_is_safeguarded() else 0


# おにび
def _check_burn(view: _View) -> int:
    if view.guess_foe_ability() in (ABILITY_WATER_VEIL, ABILITY_MAGIC_GUARD):
        return -10
    return -10 if view.foe_has_status() or view.foe_has_type("ほのお") or view.foe_is_safeguarded() else 0


# みがわり
def _check_substitute(view: _View) -> int:
    if view.my_status.substitute_hp > 0:
        return -8
    return -10 if view.my_hp_percent() < 26 else 0


# やどりぎのタネ
def _check_leech_seed(view: _View) -> int:
    if view.foe_status.is_seeded or view.foe_has_type("くさ"):
        return -10
    return -10 if view.guess_foe_ability() == ABILITY_MAGIC_GUARD else 0


# かなしばり
def _check_disable(view: _View) -> int:
    return -8 if view.foe_status.disabled_move is not None else 0


# アンコール
def _check_encore(view: _View) -> int:
    return -8 if view.foe_status.encore_move is not None else 0


# ねごと。自分がねむっていなければ使えない
def _check_sleep_talk(view: _View) -> int:
    return -8 if view.my_status.status_condition != "sleep" else 0


# くろいまなざし
def _check_mean_look(view: _View) -> int:
    return -10 if view.foe_status.trapped_by is not None else 0


# のろい
def _check_curse(view: _View) -> int:
    if view.i_have_type("ゴースト"):
        return -10 if view.foe_status.is_cursed or view.guess_foe_ability() == ABILITY_MAGIC_GUARD else 0
    return _check_raise(("atk", -10), ("defense", -8))(view)


# まきびし・どくびし・ステルスロック。もう最大まで撒いてある・プレイヤーの控えがいないなら意味が無い
def _check_hazard(attribute: str, max_layers: int) -> Callable[[_View], int]:
    def check(view: _View) -> int:
        return -10 if int(getattr(view.foe_trainer, attribute)) >= max_layers or view.foe_bench_count() == 0 else 0
    return check


# みやぶる
def _check_foresight(view: _View) -> int:
    return -10 if view.foe_status.is_identified else 0


# ほろびのうた
def _check_perish_song(view: _View) -> int:
    return -10 if view.foe_status.perish_turns_remaining > 0 else 0


# すなあらし
def _check_sandstorm(view: _View) -> int:
    return -8 if view.battle.weather == "sandstorm" else 0


# あまごい。自分がすいすい・うるおいボディでなければ、プレイヤーのうるおいボディも気にする
def _check_rain_dance(view: _View) -> int:
    if (view.my_ability not in (ABILITY_SWIFT_SWIM, ABILITY_HYDRATION)
            and view.guess_foe_ability() == ABILITY_HYDRATION and view.foe_has_status()):
        return -8
    return -8 if view.battle.weather == "rain" else 0


# にほんばれ。プレイヤーが状態異常のうるおいボディなら減点するのは、原作のバグと思われる
def _check_sunny_day(view: _View) -> int:
    if (view.my_ability != ABILITY_LEAF_GUARD and view.guess_foe_ability() == ABILITY_HYDRATION
            and view.foe_has_status()):
        return -10
    return -8 if view.battle.weather == "sun" else 0


# あられ。自分がアイスボディでも加点にはならず、プレイヤーのアイスボディによる減点が無くなるだけ
def _check_hail(view: _View) -> int:
    if view.battle.weather == "hail":
        return -8
    return -8 if view.guess_foe_ability() == ABILITY_ICE_BODY and view.my_ability != ABILITY_ICE_BODY else 0


# メロメロ
def _check_attract(view: _View) -> int:
    if view.foe_status.infatuated_by is not None or view.guess_foe_ability() == ABILITY_OBLIVIOUS:
        return -10
    # 性別が違わない・どちらかの性別が不明なら効かない
    return 0 if {view.me.gender, view.foe.gender} == {"male", "female"} else -10


# おきみやげ
def _check_memento(view: _View) -> int:
    if view.my_ability != ABILITY_MOLD_BREAKER and view.guess_foe_ability() == ABILITY_CLEAR_BODY:
        return -10
    if view.foe_stages.atk <= MIN_STAGE:
        return -10
    if view.foe_stages.spatk <= MIN_STAGE:
        return -8
    return -10 if view.my_bench_count() == 0 else 0


# バトンタッチ
def _check_baton_pass(view: _View) -> int:
    return -10 if view.my_bench_count() == 0 else 0


# みらいよち。どちらの場に向けたものでも、攻撃を待っている間は選ばない
def _check_future_sight(view: _View) -> int:
    waiting = view.foe_trainer.future_sight_turns_remaining > 0 or view.trainer.future_sight_turns_remaining > 0
    return -12 if waiting else 0


# ねこだまし。場に出て最初のターンだけ使える
def _check_fake_out(view: _View) -> int:
    return -10 if view.my_status.turns_on_field > 1 else 0


# たくわえる
def _check_stockpile(view: _View) -> int:
    return -10 if view.my_status.stockpile_count >= 3 else 0


# はきだす・のみこむ。のみこむも相性を見るので、ゴーストタイプの相手の前では減点される（原作のバグ）
def _check_release_stockpile(view: _View) -> int:
    if view.is_immune() or view.my_status.stockpile_count == 0:
        return -10
    return _check_recover(view) if view.move.id == SWALLOW_ID else 0


# いちゃもん
def _check_torment(view: _View) -> int:
    return -10 if view.foe_status.is_tormented else 0


# はたきおとす・トリック。プレイヤーの持ち物の有無は、判明していなくても知っている
def _check_remove_item(view: _View) -> int:
    return -10 if view.guess_foe_ability() == ABILITY_STICKY_HOLD or view.foe.item is None else 0


# ねをはる
def _check_ingrain(view: _View) -> int:
    return -10 if view.my_status.is_ingrained else 0


# アクアリング
def _check_aqua_ring(view: _View) -> int:
    return -10 if view.my_status.has_aqua_ring else 0


# リサイクル
def _check_recycle(view: _View) -> int:
    return -10 if view.me.consumed_item is None else 0


# つぼをつく。どれか1つでも最大まで上がっていれば減点する
def _check_acupressure(view: _View) -> int:
    for stat in STAGE_NAMES:
        if getattr(view.my_stages, stat) >= MAX_STAGE:
            return -10
    return 0


# メタルバースト。先に行動すると失敗する
def _check_metal_burst(view: _View) -> int:
    return -10 if view.is_immune() or view.compare_speed() == SPEED_FASTER else 0


# なげつける
def _check_fling(view: _View) -> int:
    if view.is_immune() or view.me.item is None:
        return -10
    if view.me.item.id != TOXIC_ORB_ID:
        return 0
    # どくどくだまは、プレイヤーをもうどくにできるなら減点しない
    can_poison = (not view.foe_is_safeguarded() and not view.foe_has_status() and view.my_ability != ABILITY_POISON_HEAL
                  and not view.foe_has_type("どく", "はがね")
                  and view.guess_foe_ability() not in (ABILITY_IMMUNITY, ABILITY_POISON_HEAL, ABILITY_MAGIC_GUARD))
    if can_poison:
        return 0
    # できないなら、自分がどくどくだまで困るときだけ手放そうとする
    if (view.trainer.safeguard_turns_remaining > 0 or view.my_status.status_condition is not None
            or view.i_have_type("どく", "はがね")
            or view.my_ability in (ABILITY_KLUTZ, ABILITY_IMMUNITY, ABILITY_POISON_HEAL, ABILITY_MAGIC_GUARD, ABILITY_GUTS)):
        return -5
    return 3


# パワートリック
def _check_power_trick(view: _View) -> int:
    return -10 if view.my_status.is_power_trick_active else 0


# いえき
def _check_gastro_acid(view: _View) -> int:
    if view.foe_status.is_ability_suppressed:
        return -10
    harmless = (ABILITY_TRUANT, ABILITY_SLOW_START, ABILITY_STENCH, ABILITY_RUN_AWAY, ABILITY_PICKUP)
    return -10 if view.guess_foe_ability() in harmless else 0


# まねっこ。対戦の最初のターンに先に行動すると、まねる技が無い
def _check_copycat(view: _View) -> int:
    return -10 if view.battle.turn <= 1 and view.compare_speed() == SPEED_FASTER else 0


# とっておき。他の技を全部使うまで失敗する
def _check_last_resort(view: _View) -> int:
    return 0 if view.move.try_execute(view.battle, view.me, view.foe) else -10


# でんじふゆう
def _check_magnet_rise(view: _View) -> int:
    if (view.my_status.magnet_rise_turns_remaining > 0 or view.my_ability == ABILITY_LEVITATE
            or view.i_have_type("ひこう")):
        return -10
    return 0


# トリックルーム。先に行動できるなら使わない
# 原作は「速い」と「同じ」を別々に判定するので、同じ素早さのときは3/4の確率で減点する
def _check_trick_room(view: _View) -> int:
    if view.compare_speed() == SPEED_FASTER or view.compare_speed() == SPEED_TIE:
        return -10
    return 0


# 技のID → 判定。原作は技の「効果」の番号で分けているので、同じ効果の技をまとめてある（無い技は減点されない）
_BASIC_CHECKS = (
    (_check_sleep, (3, 110, 118, 128, 204, 208, 103)),  # ねむりごな〜くさぶえ・あくび
    (_check_explosion, (137,)),
    (_check_dream_eater, (112,)),
    (_check_nightmare, (197,)),
    (_check_raise(("atk", -10)), (234, 176)),  # とおぼえ・つるぎのまい
    (_check_raise(("defense", -10)), (211, 225, 244)),  # てっぺき・とける・バリアー
    (_check_raise(("spatk", -10)), (161,)),  # わるだくみ
    (_check_raise(("spdef", -10)), (2,)),  # ドわすれ
    (_check_raise(("spd", -10), blocked_by_trick_room=True), (249,)),  # こうそくいどう
    (_check_raise(("atk", -10), ("defense", -8)), (221,)),  # ビルドアップ
    (_check_raise(("spatk", -10), ("spdef", -8)), (100,)),  # めいそう
    (_check_raise(("defense", -10), ("spdef", -8)), (158,)),  # ぼうぎょしれい
    (_check_raise(("atk", -10), ("spd", -8), blocked_by_trick_room=True), (56,)),  # りゅうのまい
    (_check_raise_evasion, (34, 224)),  # かげぶんしん・ちいさくなる
    (_check_belly_drum, (227,)),
    (_check_acupressure, (233,)),
    (_check_lower("atk"), (191,)),  # あまえる
    (_check_lower("defense"), (58,)),  # いやなおと
    (_check_lower("spdef"), (111,)),  # うそなき
    (_check_lower("spd"), (17,)),  # こわいかお
    (_check_lower("accuracy"), (16, 181, 250)),  # えんまく・フラッシュ・すなかけ
    (_check_psych_up, (193,)),
    (_check_force_switch, (140,)),
    (_check_recover, (13, 97, 142, 154, 203, 251, 253, 255, 264)),  # こうごうせい〜タマゴうみ（ねむるは入らない）
    (_check_poison, (41,)),
    (_check_paralyze, (THUNDER_WAVE_ID, 240)),  # でんじは・しびれごな
    (_check_burn, (20,)),
    (_check_confuse, (122, 160, 136)),  # あやしいひかり・てんしのキッス・いばる
    (_check_attract, (123,)),
    (_check_leech_seed, (6,)),
    (_check_own_side("light_screen_turns_remaining"), (44,)),
    (_check_own_side("reflect_turns_remaining"), (45,)),
    (_check_own_side("safeguard_turns_remaining"), (272,)),
    (_check_ohko, (88, 166, 167, 229)),
    # カウンター・ミラーコート・きりふだ・きあいパンチ・きしかいせい・じたばた・しぼりとる・にぎりつぶす・おしおき・くさむすび・
    # ばかぢから・おんがえし・やつあたり・ジャイロボール・反動で動けなくなる技・がむしゃら
    (_check_immunity, (69, 31, 252, 33, 50, 228, 43, 270, 146, 70, 55, 104, 175, 129, 11, 12, 25, 39, 89, 262, 172)),
    (_check_metal_burst, (214,)),
    (_check_substitute, (42,)),
    (_check_disable, (165,)),
    (_check_encore, (164,)),
    (_check_sleep_talk, (169,)),
    (_check_mean_look, (114,)),
    (_check_curse, (10,)),
    (_check_hazard("spikes", 3), (134,)),
    (_check_hazard("toxic_spikes", 2), (133,)),
    (_check_hazard("stealth_rock", 1), (132,)),
    (_check_foresight, (237,)),
    (_check_perish_song, (113,)),
    (_check_sandstorm, (87,)),
    (_check_rain_dance, (125,)),
    (_check_sunny_day, (21,)),
    (_check_hail, (190,)),
    (_check_memento, (217,)),
    (_check_baton_pass, (218,)),
    (_check_future_sight, (201,)),
    (_check_fake_out, (74,)),
    (_check_stockpile, (180,)),
    (_check_release_stockpile, (178, SWALLOW_ID)),
    (_check_torment, (188,)),
    (_check_remove_item, (78, 219)),  # はたきおとす・トリック
    (_check_ingrain, (5,)),
    (_check_aqua_ring, (35,)),
    (_check_recycle, (245,)),
    (_check_fling, (149,)),
    (_check_power_trick, (238,)),
    (_check_gastro_acid, (177,)),
    (_check_copycat, (116,)),
    (_check_last_resort, (195,)),
    (_check_magnet_rise, (182,)),
    (_check_trick_room, (196,)),
)


def _index_checks(checks) -> Dict[int, Callable[[_View], int]]:
    check_by_move = {}
    for check, move_ids in checks:
        for move_id in move_ids:
            if move_id in check_by_move:
                raise ValueError(f"move {move_id} has two checks")
            check_by_move[move_id] = check
    return check_by_move


_BASIC_CHECK_BY_MOVE = _index_checks(_BASIC_CHECKS)


# 原作の相手が、ダメージを計算して比べる技かどうか（AICmd_FlagMoveDamageScore の最初の判定）
def _compares_damage(move: BaseMove) -> bool:
    return move.id in VARIABLE_POWER or (move.power > 1 and move.id not in SKIPS_DAMAGE_CHECK)


# Basic の点数の増減（Basic_Main）。当てはまった最初の判定だけが効く
def _score_basic(view: _View) -> int:
    move = view.move
    if _compares_damage(move) or move.id in CHECKED_OHKO:
        if view.is_immune():
            return -10
        if view.my_ability != ABILITY_MOLD_BREAKER:
            # ウェザーボールは、天候で変わる前のタイプ（ノーマル）で判断している
            move_type = "ノーマル" if move.id == WEATHER_BALL_ID else move.type
            if ABSORBED_TYPES.get(view.guess_foe_ability()) == move_type:
                return -12
    if (move.id in SOUND_MOVES and view.guess_foe_ability() == ABILITY_SOUNDPROOF
            and view.my_ability != ABILITY_MOLD_BREAKER):
        return -10
    check = _BASIC_CHECK_BY_MOVE.get(move.id)
    return check(view) if check is not None else 0


# ---- EvalAttack：倒せる技・ダメージの大きい技を選ぶ ----

# EvalAttack の点数の増減（EvalAttack_Main）。ダメージは乱数が最大のときで比べる
def _score_eval_attack(view: _View) -> int:
    move = view.move
    if _compares_damage(move):
        damages = view.get_damages()
        if view.foe_status.current_hp <= damages[move.id]:
            # みらいよちは、倒せても1/3しか加点しない
            if move.id == FUTURE_SIGHT_ID and view.roll_under(170):
                return 0
            return 6 if move.id in PRIORITY_ATTACKS else 4
        if max(damages.values()) > damages[move.id]:
            return -1

    score = 0
    if move.id in RISKY_ATTACKS and not view.roll_under(51):
        score -= 2
    if view.is_quadruple() and not view.roll_under(80):
        score += 2
    return score


# フラグ → 点数の増減を返す関数。原作と同じ順に足していく（無いフラグはまだ実装していない）
_SCORERS = ((rules.TRAINER_AI_BASIC, _score_basic), (rules.TRAINER_AI_EVAL_ATTACK, _score_eval_attack))


# flagsを持つ相手が、moveに付ける点数
def score_move(battle: Battle, trainer: Trainer, move: BaseMove, flags: Iterable[str]) -> int:
    return _score_with_view(_View(battle, trainer, move), flags)


# view.moveに付ける点数。0より小さくはならない
def _score_with_view(view: _View, flags: Iterable[str]) -> int:
    score = INITIAL_SCORE
    for flag, scorer in _SCORERS:
        if flag in flags:
            score = max(0, score + scorer(view))
    return score


# flagsを持つ相手の技の選び方を作る（TrainerAI_MainSingles）。Trainer(move_policy=...) に渡す
# フラグが無ければ全部の技が同じ点数になるので、エンジンのランダムな選び方（None）をそのまま使う
def make_move_policy(flags: Iterable[str]) -> Optional[Callable[[Battle, Trainer, List[BaseMove]], BaseMove]]:
    flags = tuple(flags)
    if not flags:
        return None

    def choose_move(battle: Battle, trainer: Trainer, usable_moves: List[BaseMove]) -> BaseMove:
        best_score, best_moves = -1, []
        view = _View(battle, trainer, usable_moves[0])
        for move in usable_moves:
            view.move = move
            score = _score_with_view(view, flags)
            if score > best_score:
                best_score, best_moves = score, [move]
            elif score == best_score:
                best_moves.append(move)
        return battle.rng.choice(best_moves)
    return choose_move
