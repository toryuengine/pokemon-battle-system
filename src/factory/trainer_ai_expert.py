"""原作のファクトリーの相手トレーナーの、技の効果ごとの細かい加点・減点（Expert フラグ。5周目以降とネジキ戦）。

プラチナの解析（pret/pokeplatinum、コミット e57ce1b）の trainer_ai/script.s の Expert_Main に合わせている。
HGSS のソースは確かめていない。

ここにある関数は、技の効果ごとに1つ（script.s の Expert_* の1つ分）。点数の増減を返す。
view.roll_under(n) は、n/256 の確率で True になる抽選で、原作と同じ順番・同じ回数だけ引いている。
原作の判定にあっても、ファクトリーのセットに出てこない技・特性・持ち物の分は省いている。
"""
from typing import Callable, Dict

from factory.trainer_ai import STAGE_NAMES, _has_super_effective_move, estimate_damage
from factory.trainer_ai_view import SPEED_FASTER, TurnView, compares_damage
from move.base_move import CATEGORY_PHYSICAL, CATEGORY_SPECIAL

ABILITY_ROCK_HEAD = 5
ABILITY_POISON_HEAL = 19
ABILITY_PRESSURE = 22
ABILITY_HYDRATION = 28
ABILITY_SWIFT_SWIM = 34
ABILITY_RAIN_DISH = 35
ABILITY_ICE_BODY = 38
ABILITY_KLUTZ = 40
ABILITY_LEAF_GUARD = 76
ABILITY_IMMUNITY = 82
ABILITY_TRUANT = 88
ABILITY_MAGIC_GUARD = 90

BLACK_SLUDGE_ID = 2
LUM_BERRY_ID = 16
CHESTO_BERRY_ID = 31
TOXIC_ORB_ID = 36
POWER_HERB_ID = 48
# こだわりメガネ・こだわりハチマキ・くろいてっきゅう・こだわりスカーフ：相手に押し付けると困らせられる持ち物
DISRUPTIVE_ITEMS = (32, 38, 41, 52)
# 相手がこれを持っていると分かっていれば、トリックを使わない持ち物
BAD_FOE_ITEMS = DISRUPTIVE_ITEMS + (TOXIC_ORB_ID, BLACK_SLUDGE_ID)
# おうじゃのしるし・どくどくだま・するどいキバ：なげつけると追加効果のある持ち物
FLINGABLE_ITEMS = (15, TOXIC_ORB_ID, 44)

SOLAR_BEAM_ID = 19
# まもる・みきり
PROTECT_MOVES = (65, 96)
# HPを半分回復する技：じこさいせい・かいふくしれい・ミルクのみ・なまける・タマゴうみ（はねやすめ・あさのひざし等は入らない）
HALF_RECOVERY_MOVES = (97, 154, 203, 255, 264)
# ねむらせる技
SLEEP_MOVES = (3, 110, 118, 128, 204, 208)
# どくどく・でんじは・しびれごな・おにび
STATUS_MOVES = SLEEP_MOVES + (41, 105, 240, 20)
CONFUSING_MOVES = (122, 160)
LEECH_SEED_ID = 6
ROAR_ID = 140
U_TURN_ID = 73

# アンコールで固定すると得な技（Encore_EncouragedMoveEffects）。変化技が中心で、ねこだまし・はたきおとす等も入る
# 順に：ドわすれ・ねをはる・やどりぎのタネ・おにび・にほんばれ・アクアリング・どくどく・ひかりのかべ・こらえる・りゅうのまい・まもる・
# ねこだまし・はたきおとす・すなあらし・みきり・でんじは・ゆめくい・ほろびのうた・くろいまなざし・あやしいひかり・メロメロ・あまごい・いばる・
# ほえる・なげつける・てんしのキッス・アンコール・ねむる・つるぎのまい・いえき・はきだす・のみこむ・たくわえる・でんじふゆう・いちゃもん・
# あられ・じこあんじ・トリックルーム・あくむ・おんねん・みらいよち・トリック・はらだいこ・つぼをつく・とおぼえ・じゅうでん・みやぶる・
# パワートリック・しびれごな・リサイクル・テクスチャー2・しんぴのまもり
ENCORE_TARGETS = frozenset((
    2, 5, 6, 20, 21, 35, 41, 44, 51, 56, 65, 74, 78, 87, 96, 105, 112, 113, 114, 122, 123, 125, 136, 140, 149, 160, 164,
    168, 176, 177, 178, 179, 180, 182, 188, 190, 193, 196, 197, 200, 201, 219, 227, 233, 234, 235, 237, 238, 240, 245,
    263, 272))

# まねっこで出したい技（Copycat_EncouragedMoves）。順に：ねむりごな・はかいこうせん・えんまく・こわいかお・どくどく・ばかぢから・
# いやなおと・じわれ・シャドーボール・でんじは・あくまのキッス・うそなき・さいみんじゅつ・あやしいひかり・メロメロ・ばくれつパンチ・
# キノコのほうし・いばる・ふいうち・クロスチョップ・てんしのキッス・ぜったいれいど・つのドリル・いちゃもん・うたう・くさぶえ・トリック・
# ハサミギロチン・すなかけ・シャドーパンチ・しんそく
COPYCAT_TARGETS = frozenset((
    3, 12, 16, 17, 41, 55, 58, 88, 99, 105, 110, 111, 118, 122, 123, 127, 128, 136, 144, 150, 160, 166, 167, 188, 204,
    208, 219, 229, 250, 257, 265))

# カウンター・ミラーコートが、技をまだ見ていないときに「物理（特殊）で来そう」と思うタイプ（第3世代までの分類）
PHYSICAL_TYPES = ("ノーマル", "かくとう", "ひこう", "どく", "じめん", "いわ", "むし", "ゴースト", "はがね")
SPECIAL_TYPES = ("ほのお", "みず", "くさ", "でんき", "エスパー", "こおり", "ドラゴン", "あく")

# 能力ランクの大きな変化を調べる5つの能力（素早さ・命中率は、原作でも見ていない）
WATCHED_STAGES = ("atk", "defense", "spatk", "spdef", "evasion")


# 能力ランクのどれかがvalue以上か
def _has_stage_at_least(stages, value: int) -> bool:
    for stat in WATCHED_STAGES:
        if getattr(stages, stat) >= value:
            return True
    return False


# プレイヤーの場の個体が、放っておいても弱っていく状態か（もうどく・のろい・ほろびのうた・メロメロ）
def _foe_is_worn_down(view: TurnView) -> bool:
    return (view.foe_is_badly_poisoned() or view.foe_status.is_cursed or view.foe_status.perish_turns_remaining > 0
            or view.foe_is_infatuated())


# プレイヤーの場の個体が、うまく動けない状態か（ねむり・メロメロ・こんらん）
def _foe_may_not_act(view: TurnView) -> bool:
    return view.foe_is_asleep() or view.foe_is_infatuated() or view.foe_is_confused()


# ---- 状態異常・こんらんにする技 ----

# ねむらせる技。ゆめくい・あくむも覚えていれば加点する
def _sleep(view: TurnView) -> int:
    return 1 if view.i_know(112, 197) and not view.roll_under(128) else 0


# やどりぎのタネ・どくどく。自分に攻撃技があれば、どちらかのHPが少ないときは減点する
def _toxic_or_leech_seed(view: TurnView) -> int:
    score = 0
    if any(move.power for move in view.me.moves):
        if view.my_hp_percent() <= 50 and not view.roll_under(50):
            score -= 3
        if view.foe_hp_percent() <= 50 and not view.roll_under(50):
            score -= 3
    if view.i_know(*PROTECT_MOVES) and not view.roll_under(60):
        score += 2
    return score


# でんじは・しびれごな
def _paralyze(view: TurnView) -> int:
    if view.is_slower():
        return 0 if view.roll_under(20) else 3
    return -1 if view.my_hp_percent() <= 70 else 0


# あやしいひかり・てんしのキッス。プレイヤーのHPが少ないほど減点する
def _confuse(view: TurnView) -> int:
    if view.foe_hp_percent() > 70:
        return 0
    score = 0 if view.roll_under(128) else -1
    if view.foe_hp_percent() <= 50:
        score -= 1
        if view.foe_hp_percent() <= 30:
            score -= 1
    return score


# いばる。じこあんじを覚えていれば、上げた攻撃を写すつもりで選ぶ
def _swagger(view: TurnView) -> int:
    if view.i_know(193):
        if view.foe_stages.atk > -3:
            return -5
        return 5 if view.battle.turn <= 1 else 3
    bonus = 0 if view.roll_under(128) else 1
    return bonus + _confuse(view)


# ---- 能力ランクを変える技 ----

# 攻撃・特攻を上げる技。HPが減っているほど減点する
def _raise_offense(stat: str, keep_chance: int) -> Callable[[TurnView], int]:
    def score_move(view: TurnView) -> int:
        score = _score_current_stage(view, stat)
        if view.my_hp_percent() > 70:
            return score
        if view.my_hp_percent() >= 40 and view.roll_under(keep_chance):
            return score
        return score - 2
    return score_move


# 能力を上げる技に共通の判定。もう3段階以上上がっていれば減点、HPが満タンなら加点することがある
def _score_current_stage(view: TurnView, stat: str) -> int:
    if getattr(view.my_stages, stat) >= 3:
        return 0 if view.roll_under(100) else -1
    if view.my_hp_percent() == 100:
        return 0 if view.roll_under(128) else 2
    return 0


# 防御・特防を上げる技。useless_categoryは、その能力では防げない技の分類
def _raise_defense(stat: str, useless_category: int) -> Callable[[TurnView], int]:
    def score_move(view: TurnView) -> int:
        score = _score_current_stage(view, stat)
        if view.my_hp_percent() >= 70 and view.roll_under(200):
            return score
        if view.my_hp_percent() < 40:
            return score - 2
        last_move = view.foe_last_move()
        if last_move.power:
            if last_move.category == useless_category:
                return score - 2
            if view.roll_under(60):
                return score
        return score if view.roll_under(60) else score - 2
    return score_move


# こうそくいどう
def _raise_speed(view: TurnView) -> int:
    if not view.is_slower():
        return -3
    return 0 if view.roll_under(70) else 3


# りゅうのまい
def _dragon_dance(view: TurnView) -> int:
    if view.is_slower():
        return 0 if view.roll_under(128) else 1
    if view.my_hp_percent() > 50:
        return 0
    return 0 if view.roll_under(70) else -1


# かげぶんしん・ちいさくなる。プレイヤーが弱っていく状態・自分が回復していく状態なら、粘れるので加点する
def _raise_evasion(view: TurnView) -> int:
    score = 0
    if view.my_hp_percent() >= 90 and not view.roll_under(100):
        score += 3
    if view.my_stages.evasion >= 3 and not view.roll_under(128):
        score -= 1
    if view.foe_is_badly_poisoned():
        if (view.my_hp_percent() > 50 or not view.roll_under(80)) and not view.roll_under(50):
            score += 3
    if view.foe_status.is_seeded and not view.roll_under(70):
        score += 3
    if (view.my_status.is_ingrained or view.my_status.has_aqua_ring) and not view.roll_under(128):
        score += 2
    if view.foe_status.is_cursed and not view.roll_under(70):
        score += 3

    if view.my_hp_percent() > 70 or view.my_stages.evasion == 0:
        return score
    if view.my_hp_percent() < 40 or view.foe_hp_percent() < 40 or not view.roll_under(70):
        score -= 2
    return score


# のろい
def _curse(view: TurnView) -> int:
    if view.i_have_type("ゴースト"):
        return -1 if view.my_hp_percent() <= 80 else 0
    stage = view.my_stages.defense
    if stage > 3:
        return 0
    score = 0
    # ジャイロボール・トリックルームを覚えていれば、遅くなるのも得なので加点しやすい
    is_blocked = False
    if view.i_know(129, 196):
        is_blocked = view.roll_under(32)
        score += 0 if is_blocked else 1
    if not is_blocked and not view.roll_under(128):
        score += 1
    if stage <= 1:
        if not view.roll_under(128):
            score += 1
        if stage <= 0 and not view.roll_under(128):
            score += 1
    return score


# はらだいこ
def _belly_drum(view: TurnView) -> int:
    return -2 if view.my_hp_percent() < 90 else 0


# つぼをつく
def _acupressure(view: TurnView) -> int:
    if view.my_hp_percent() < 51:
        return -1
    if view.my_hp_percent() <= 90 and view.roll_under(128):
        return 0
    return 0 if view.roll_under(64) else 1


# パワートリック。HPが多いほど加点しやすい
def _power_trick(view: TurnView) -> int:
    for hp_percent, threshold in ((90, 96), (60, 128), (30, 164)):
        if view.my_hp_percent() > hp_percent:
            return 0 if view.roll_under(threshold) else 1
    return -2


# じこあんじ。プレイヤーの能力が大きく上がっていて、自分の能力が上がっていないなら加点する
def _psych_up(view: TurnView) -> int:
    if not _has_stage_at_least(view.foe_stages, 3):
        return -2
    for stat in WATCHED_STAGES:
        if getattr(view.my_stages, stat) <= 0:
            return 2 if stat == "evasion" else 1
    return 0 if view.roll_under(50) else -2


# あまえる。攻撃が下がり始めていれば減点する
def _lower_attack(view: TurnView) -> int:
    score = 0
    if view.foe_stages.atk != 0:
        score -= 1
        if view.my_hp_percent() <= 90:
            score -= 1
        if view.foe_stages.atk <= -3 and not view.roll_under(50):
            score -= 2
    if view.foe_hp_percent() <= 70:
        score -= 2
    if view.foe_last_move().category == CATEGORY_SPECIAL and not view.roll_under(128):
        score -= 2
    return score


# いやなおと・うそなき
def _lower_defense(stat: str) -> Callable[[TurnView], int]:
    def score_move(view: TurnView) -> int:
        score = 0
        if (view.my_hp_percent() < 70 or getattr(view.foe_stages, stat) <= -3) and not view.roll_under(50):
            score -= 2
        return score - 2 if view.foe_hp_percent() <= 70 else score
    return score_move


# こわいかお
def _lower_speed(view: TurnView) -> int:
    if not view.is_slower():
        return -3
    return 0 if view.roll_under(70) else 2


# こごえるかぜ。半減されないなら、素早さを下げる変化技と同じように考える
def _speed_down_hit(view: TurnView) -> int:
    return 0 if view.is_resisted() else _lower_speed(view)


# 命中率を下げる技。考え方は回避率を上げる技と同じ
def _lower_accuracy(view: TurnView) -> int:
    score = 0
    if (view.my_hp_percent() < 70 or view.foe_hp_percent() <= 70) and not view.roll_under(100):
        score -= 1
    # 下げる相手ではなく、自分の命中率を見ている（原作のバグと思われる）
    if view.my_stages.accuracy <= -2 and not view.roll_under(80):
        score -= 2
    if view.foe_is_badly_poisoned() and not view.roll_under(70):
        score += 2
    if view.foe_status.is_seeded and not view.roll_under(70):
        score += 2
    if (view.my_status.is_ingrained or view.my_status.has_aqua_ring) and not view.roll_under(128):
        score += 1
    if view.foe_status.is_cursed and not view.roll_under(70):
        score += 2

    if view.my_hp_percent() > 70 or view.foe_stages.accuracy == 0:
        return score
    if view.my_hp_percent() < 40 or view.foe_hp_percent() < 40 or not view.roll_under(70):
        score -= 2
    return score


# ---- 回復・場・交代の技 ----

# HPを半分回復する技。先に行動できるなら選ばない
def _recover(view: TurnView) -> int:
    if view.my_hp_percent() == 100:
        return -3
    if not view.is_slower():
        return -8
    if view.my_hp_percent() >= 70 and not view.roll_under(30):
        return -3
    return 0 if view.roll_under(20) else 2


# こうごうせい・あさのひざし・つきのひかり
def _recover_by_weather(view: TurnView) -> int:
    return (-2 if view.battle.weather in ("hail", "rain", "sandstorm") else 0) + _recover(view)


# ねむる。先に行動できるときは、HPがもっと減ってから使う
def _rest(view: TurnView) -> int:
    if view.is_slower():
        low, high, threshold = 60, 70, 50
    else:
        if view.my_hp_percent() == 100:
            return -8
        low, high, threshold = 40, 50, 70
    if view.my_hp_percent() > high or (view.my_hp_percent() >= low and not view.roll_under(threshold)):
        return -3
    return 0 if view.roll_under(10) else 3


# リフレクター・ひかりのかべ。防げる分類の技を受けていれば加点する
def _screen(category: int) -> Callable[[TurnView], int]:
    def score_move(view: TurnView) -> int:
        if view.my_hp_percent() < 50:
            return -2
        score = 0
        if view.my_hp_percent() >= 90 and not view.roll_under(128):
            score += 1
        if view.foe_last_move().category == category and not view.roll_under(64):
            score += 1
        return score
    return score_move


# みがわり
def _substitute(view: TurnView) -> int:
    score = 0
    # きあいパンチを覚えている
    if view.i_know(33) and not view.roll_under(96):
        score += 1
    # HPが少ないほど、減点の抽選の回数が増える
    for hp_percent in (90, 70, 50):
        if view.my_hp_percent() <= hp_percent and not view.roll_under(100):
            score -= 1
    if view.is_slower():
        return score
    # プレイヤーが最後に出したのが状態異常の技なら加点する。まだ掛かっていないかを見る相手が、自分ではなくプレイヤーになっている
    last_move_id = view.foe_last_move_id()
    is_worth_blocking = ((last_move_id in STATUS_MOVES and not view.foe_has_status())
                         or (last_move_id in CONFUSING_MOVES and not view.foe_is_confused())
                         or (last_move_id == LEECH_SEED_ID and not view.foe_status.is_seeded))
    return score + 1 if is_worth_blocking and not view.roll_under(100) else score


# まもる・みきり。続けて使うほど減点する
def _protect(view: TurnView) -> int:
    chain = view.my_protect_chain()
    if chain > 1:
        return -2
    # 自分の方が弱っていく・プレイヤーが回復できるなら、時間を稼いでも得にならない
    if (view.my_status.visible_status_condition == "toxic" or view.my_status.is_cursed
            or view.my_status.perish_turns_remaining > 0 or view.my_status.infatuated_by is not None
            or view.my_status.is_seeded or view.my_status.yawn_turns_remaining > 0
            or view.foe_is_known_to_have(*HALF_RECOVERY_MOVES)):
        return -2
    score = 0
    if (_foe_is_worn_down(view) or view.foe_status.is_seeded or view.foe_status.yawn_turns_remaining > 0
            or view.roll_under(85)):
        score += 2
    if not view.roll_under(128):
        score -= 1
    if chain > 0:
        score -= 1
        if not view.roll_under(128):
            score -= 1
    return score


# こらえる
def _endure(view: TurnView) -> int:
    if not 4 <= view.my_hp_percent() < 35:
        return -1
    return 0 if view.roll_under(70) else 1


# まきびし・どくびし・ステルスロック。ほえるも覚えていれば加点しやすい
def _hazard(view: TurnView) -> int:
    if view.roll_under(128):
        return 0
    return 2 if view.i_know(ROAR_ID) and not view.roll_under(64) else 1


# ほえる。長く居座られている・罠が撒いてある・能力が大きく上がっているなら加点する
def _force_switch(view: TurnView) -> int:
    score = 0
    if view.foe_status.turns_on_field > 4:
        if not view.roll_under(64):
            score += 2
    elif not (view.foe_trainer.spikes or view.foe_trainer.stealth_rock or view.foe_trainer.toxic_spikes
              or _has_stage_at_least(view.foe_stages, 3)):
        return -3
    return score if view.roll_under(128) else score + 2


# バトンタッチ。能力が上がっていなければ減点する
def _baton_pass(view: TurnView) -> int:
    if _has_stage_at_least(view.my_stages, 3):
        limit = 70 if view.is_slower() else 60
        if view.my_hp_percent() > limit:
            return 0
        return 0 if view.roll_under(80) else 2
    if _has_stage_at_least(view.my_stages, 2):
        if view.is_slower():
            return 0 if view.my_hp_percent() < 70 else -2
        return -2 if view.my_hp_percent() > 60 else 0
    return -2


# あまごい
def _rain_dance(view: TurnView) -> int:
    if view.compare_speed() != SPEED_FASTER and view.my_ability == ABILITY_SWIFT_SWIM:
        return 1
    if view.my_hp_percent() < 40:
        return -1
    if view.battle.weather in ("hail", "sun", "sandstorm") or view.my_ability == ABILITY_RAIN_DISH:
        return 1
    return 1 if view.my_ability == ABILITY_HYDRATION and view.my_status.status_condition is not None else 0


# にほんばれ
def _sunny_day(view: TurnView) -> int:
    if view.my_hp_percent() < 40:
        return -1
    if view.battle.weather in ("hail", "rain", "sandstorm"):
        return 1
    return 1 if view.my_ability == ABILITY_LEAF_GUARD and view.my_status.status_condition is not None else 0


# あられ。他の天候を書き換えるときだけ加点する。ふぶきを覚えている・アイスボディならさらに加点する
def _hail(view: TurnView) -> int:
    if view.my_hp_percent() < 40:
        return -1
    if view.battle.weather not in ("sun", "rain", "sandstorm"):
        return 0
    return 1 + (2 if view.i_know(82) else 0) + (2 if view.my_ability == ABILITY_ICE_BODY else 0)


# トリックルーム
def _trick_room(view: TurnView) -> int:
    if view.my_hp_percent() <= 30 and view.my_bench_count() == 0:
        return 0
    if not view.is_slower():
        return -1
    return 0 if view.roll_under(64) else 3


# アクアリング
def _aqua_ring(view: TurnView) -> int:
    return 0 if view.my_hp_percent() < 30 or view.roll_under(128) else 1


# でんじふゆう。じめん技（じしん・だいちのちから・じわれ）を見た・プレイヤーがじめんタイプなら加点する
def _magnet_rise(view: TurnView) -> int:
    if view.my_hp_percent() < 50:
        return 0
    score = 1 if view.foe_is_known_to_have(8, 68, 88) else 0
    return score + 1 if view.foe_has_type("じめん") or not view.roll_under(128) else score


# リサイクル。取り戻せるのがラムのみ・カゴのみなら加点する
def _recycle(view: TurnView) -> int:
    item = view.me.consumed_item
    if item is None or item.id not in (LUM_BERRY_ID, CHESTO_BERRY_ID):
        return -2
    return 0 if view.roll_under(50) else 1


# ---- プレイヤーの行動を縛る・逆手に取る技 ----

# すなじごく・まきつく・マグマストーム・くろいまなざし。弱っていく状態の相手を逃がさない
def _bind(view: TurnView) -> int:
    return 1 if _foe_is_worn_down(view) and not view.roll_under(128) else 0


# かなしばり
def _disable(view: TurnView) -> int:
    if view.is_slower():
        return 0
    if view.foe_last_move().power:
        return 1
    return 0 if view.roll_under(100) else -1


# アンコール。先に行動できて、最後に出した技が変化技等なら加点する
def _encore(view: TurnView) -> int:
    if view.foe_status.disable_turns_remaining == 0:
        if view.is_slower() or view.foe_last_move_id() not in ENCORE_TARGETS:
            return -2
    return 0 if view.roll_under(30) else 3


# カウンター・ミラーコート。other_move_idは、もう一方の技
def _counter(category: int, other_move_id: int, types: tuple) -> Callable[[TurnView], int]:
    def score_move(view: TurnView) -> int:
        if _foe_may_not_act(view):
            return -1
        score = _score_low_hp(view)
        if not view.i_know(other_move_id):
            last_move = view.foe_last_move()
            if view.foe_status.taunt_turns_remaining > 0 and not view.roll_under(100):
                score += 1
            if last_move.power:
                if last_move.category != category:
                    return score - 1
                return score if view.roll_under(100) else score + 1
            # 攻撃技をまだ見ていない。そのタイプの相手なら、何もしない（原作の条件は、逆のつもりだったと思われる）
            if view.foe_has_type(*types) or view.roll_under(50):
                return score
        return score if view.roll_under(100) else score + 4
    return score_move


# カウンター系の技に共通の判定。受けると倒れそうなHPなら減点する
def _score_low_hp(view: TurnView) -> int:
    score = 0
    if view.my_hp_percent() <= 30 and not view.roll_under(10):
        score -= 1
    if view.my_hp_percent() <= 50 and not view.roll_under(100):
        score -= 1
    return score


# メタルバースト
def _metal_burst(view: TurnView) -> int:
    # ゆきなだれ・リベンジ・きあいパンチ（後に行動する技）を見た
    if _foe_may_not_act(view) or view.foe_is_known_to_have(37, 131, 33):
        return -1
    score = _score_low_hp(view)
    if not view.roll_under(192):
        score += 1
    if view.foe_status.taunt_turns_remaining > 0:
        if view.foe_last_move().power and not view.roll_under(100):
            score += 1
        if not view.roll_under(100):
            score += 1
    return score


# みちづれ
def _destiny_bond(view: TurnView) -> int:
    if view.is_slower() or view.my_hp_percent() > 70:
        return -1
    score = -1 if view.roll_under(128) else 0
    if view.my_hp_percent() > 50:
        return score
    if not view.roll_under(128):
        score += 1
    if view.my_hp_percent() > 30:
        return score
    return score if view.roll_under(100) else score + 2


# いたみわけ
def _pain_split(view: TurnView) -> int:
    if view.foe_hp_percent() < 80:
        return -1
    return 1 if view.my_hp_percent() <= (60 if view.is_slower() else 40) else -1


# がむしゃら
def _endeavor(view: TurnView) -> int:
    if view.foe_hp_percent() < 70:
        return -1
    return 1 if view.my_hp_percent() <= (50 if view.is_slower() else 40) else -1


# いえき
def _gastro_acid(view: TurnView) -> int:
    if view.roll_under(64):
        return 0
    return 1 + _confuse(view)


# みやぶる。ゴーストタイプなら加点するが、見ているのはプレイヤーではなく自分のタイプ（原作のバグ）
def _foresight(view: TurnView) -> int:
    if view.i_have_type("ゴースト"):
        return 0 if view.roll_under(80) or view.roll_under(80) else 2
    if view.foe_stages.evasion >= 3:
        return 0 if view.roll_under(80) else 2
    return -2


# トリック。自分に得な持ち物を持っているときは使わない
def _trick(view: TurnView) -> int:
    item_id = view.me.item.id if view.me.item is not None else None
    if item_id not in BAD_FOE_ITEMS or view.known_foe_item_id() in BAD_FOE_ITEMS:
        return -3
    if item_id in DISRUPTIVE_ITEMS:
        return 5
    if item_id == TOXIC_ORB_ID:
        return 5 if _toxic_orb_hurts_foe(view) or _toxic_orb_hurts_me(view) else -3
    # くろいヘドロ
    if not view.foe_has_type("どく"):
        if view.guess_foe_ability() != ABILITY_MAGIC_GUARD:
            return 5
        return 5 if _toxic_orb_hurts_me(view) else -3
    if view.i_have_type("どく") or view.my_ability in (ABILITY_MAGIC_GUARD, ABILITY_KLUTZ):
        return -3
    return 5


# どくどくだまを渡せば、プレイヤーがもうどくになりそうか
def _toxic_orb_hurts_foe(view: TurnView) -> bool:
    if view.foe_has_status() or view.foe_is_safeguarded() or view.foe_has_type("はがね", "どく"):
        return False
    # 特性の思い込みは、原作と同じく1回だけ調べる
    return view.guess_foe_ability() not in (ABILITY_IMMUNITY, ABILITY_MAGIC_GUARD, ABILITY_POISON_HEAL)


# どくどくだまを持ったままだと、自分がもうどくになるか
def _toxic_orb_hurts_me(view: TurnView) -> bool:
    if view.my_status.status_condition is not None or view.trainer.safeguard_turns_remaining > 0:
        return False
    if view.i_have_type("はがね", "どく"):
        return False
    return view.my_ability not in (ABILITY_IMMUNITY, ABILITY_MAGIC_GUARD, ABILITY_POISON_HEAL, ABILITY_KLUTZ)


# まねっこ。プレイヤーが最後に出した技が、自分のどの技よりダメージが大きい・出したい技なら加点する
def _copycat(view: TurnView) -> int:
    is_slower = view.is_slower()
    is_strong = _foe_last_move_is_stronger(view)
    is_wanted = view.foe_last_move_id() in COPYCAT_TARGETS
    if not is_slower:
        if is_strong:
            return 0 if view.roll_under(32) else 2
        if is_wanted:
            return 0 if view.roll_under(128) else 2
    if is_strong or is_wanted:
        return 0
    return 0 if view.roll_under(80) else -1


# プレイヤーが最後に出した技のダメージが、自分のどの技よりも大きいか（AICmd_IfBattlerDealsMoreDamage）
# 原作は受ける側を取り違えていて、プレイヤーがその技を自分自身に当てたときのダメージで比べている
def _foe_last_move_is_stronger(view: TurnView) -> bool:
    damage = estimate_damage(view.battle, view.foe, view.foe, view.foe_last_move())
    return damage > max(view.get_damages().values())


# ---- 攻撃技 ----

# ギガドレイン・ドレインパンチ
def _drain(view: TurnView) -> int:
    return -3 if view.is_resisted() and not view.roll_under(50) else 0


# だいばくはつ・おきみやげ。HPが少ないほど選びやすい
def _explosion(view: TurnView) -> int:
    score = 0
    if view.foe_stages.evasion >= 1:
        score -= 1
        if view.foe_stages.evasion >= 4 and not view.roll_under(128):
            score -= 1
    if view.my_hp_percent() >= 80 and not view.is_slower():
        return score if view.roll_under(50) else score - 3
    if view.my_hp_percent() > 50:
        return score if view.roll_under(50) else score - 1
    if not view.roll_under(128):
        score += 1
    if view.my_hp_percent() <= 30 and not view.roll_under(50):
        score += 1
    return score


# ゆめくい
def _dream_eater(view: TurnView) -> int:
    if view.is_resisted():
        return -1
    return 3 if view.foe_is_asleep() and not view.roll_under(51) else 0


# 必中技。命中率が大きく下がっている・相手の回避率が大きく上がっているほど加点する
def _never_miss(view: TurnView) -> int:
    gap = max(view.foe_stages.evasion, -view.my_stages.accuracy)
    if gap < 3:
        return 0
    return (1 if gap >= 5 else 0) + (0 if view.roll_under(100) else 1)


# 一撃必殺
def _ohko(view: TurnView) -> int:
    return 0 if view.roll_under(192) else 1


# ソーラービーム・ゴッドバード
def _charge(view: TurnView) -> int:
    if view.is_resisted():
        return -2
    if (view.move.id == SOLAR_BEAM_ID and view.battle.weather == "sun") or _has_power_herb(view):
        return 2
    if view.foe_is_known_to_have(*PROTECT_MOVES):
        return -2
    return -1 if view.my_hp_percent() <= 38 else 0


def _has_power_herb(view: TurnView) -> bool:
    return view.me.item is not None and view.me.item.id == POWER_HERB_ID


# あなをほる・ダイビング・そらをとぶ・とびはねる
def _charge_with_evasion(view: TurnView) -> int:
    if _has_power_herb(view):
        return 2
    if view.foe_is_known_to_have(*PROTECT_MOVES):
        return -1
    # 半減・無効なのに加点している（原作のバグと思われる）
    if view.is_resisted():
        return 1
    is_waiting_useful = (
        view.foe_is_badly_poisoned() or view.foe_status.is_cursed or view.foe_status.is_seeded
        or (view.battle.weather == "sandstorm" and view.i_have_type("じめん", "いわ", "はがね"))
        or (view.battle.weather == "hail" and view.i_have_type("こおり")))
    if not is_waiting_useful and view.is_slower():
        return 0
    return 0 if view.roll_under(80) else 1


# 急所に当たりやすい技
def _high_critical(view: TurnView) -> int:
    if view.is_resisted():
        return 0
    if not view.is_super_effective() and view.roll_under(128):
        return 0
    return 0 if view.roll_under(128) else 1


# 反動のある技。反動を受けない特性なら加点する
def _recoil(view: TurnView) -> int:
    return 1 if not view.is_resisted() and view.my_ability in (ABILITY_ROCK_HEAD, ABILITY_MAGIC_GUARD) else 0


# はかいこうせん等、次のターンに動けない技
def _recharge(view: TurnView) -> int:
    if view.is_resisted():
        return -1
    if view.my_ability == ABILITY_TRUANT:
        return 0 if view.roll_under(80) else 1
    if view.is_slower():
        return 0 if view.my_hp_percent() < 60 else -1
    return -1 if view.my_hp_percent() > 40 else 0


# ばかぢから
def _superpower(view: TurnView) -> int:
    if view.is_resisted() or view.my_stages.atk < 0:
        return -1
    if view.is_slower():
        return 0 if view.my_hp_percent() < 60 else -1
    return -1 if view.my_hp_percent() > 40 else 0


# リーフストーム・オーバーヒート・りゅうせいぐん・インファイト
def _self_weakening_attack(view: TurnView) -> int:
    if view.is_resisted():
        return -1
    return 0 if view.my_hp_percent() > (80 if view.is_slower() else 60) else -1


# アームハンマー
def _hammer_arm(view: TurnView) -> int:
    if view.is_resisted():
        return -1
    return 1 if view.is_slower() else 0


# きしかいせい・じたばた
def _reversal(view: TurnView) -> int:
    hp_percent = view.my_hp_percent()
    score = 0
    if view.is_slower():
        if hp_percent > 40:
            return -1 if hp_percent > 60 else 0
    else:
        if hp_percent > 20:
            return -1 if hp_percent > 33 else 0
        if hp_percent < 8:
            score += 1
    return score if view.roll_under(100) else score + 1


# おいうち。とんぼがえりを見ていれば加点する。場に出た最初のターン・ゴーストかエスパーの相手にも加点する
def _pursuit(view: TurnView) -> int:
    score = 0
    if (view.is_my_first_turn() or view.foe_has_type("ゴースト", "エスパー")) and not view.roll_under(128):
        score += 1
    if view.foe_is_known_to_have(U_TURN_ID) and not view.roll_under(128):
        score += 1
    return score


# ねこだまし
def _fake_out(view: TurnView) -> int:
    return 2


# はきだす
def _spit_up(view: TurnView) -> int:
    return 2 if view.my_status.stockpile_count >= 2 and not view.roll_under(80) else 0


# からげんき。自分ではなく、プレイヤーの状態異常を見ている（原作のバグ）
def _facade(view: TurnView) -> int:
    return 1 if view.foe_status.status_condition in ("poison", "burn", "paralysis") else 0


# きあいパンチ
def _focus_punch(view: TurnView) -> int:
    if view.is_resisted():
        return -1
    if view.my_status.substitute_hp > 0:
        return 5
    if view.foe_is_asleep():
        return 1
    if view.foe_is_infatuated() or view.foe_is_confused():
        return 0 if view.roll_under(100) else 1
    return 0 if view.is_my_first_turn() or view.roll_under(200) else 1


# ゆきなだれ・リベンジ
def _revenge(view: TurnView) -> int:
    return -2 if _foe_may_not_act(view) or view.roll_under(180) else 2


# かわらわり
def _brick_break(view: TurnView) -> int:
    has_screen = view.foe_trainer.reflect_turns_remaining > 0 or view.foe_trainer.light_screen_turns_remaining > 0
    return 1 if has_screen else 0


# はたきおとす
def _knock_off(view: TurnView) -> int:
    if view.foe_hp_percent() < 30 or view.is_my_first_turn():
        return 0
    return 0 if view.roll_under(180) else 1


# しおみず
def _brine(view: TurnView) -> int:
    if view.is_resisted():
        return -1
    if view.foe_hp_percent() > 50:
        return 0
    return 1 if view.roll_under(128) else 2


# むしくい・ついばむ
def _eat_berry(view: TurnView) -> int:
    if view.is_resisted():
        return -1
    score = 1 if view.is_my_first_turn() and not view.roll_under(64) else 0
    return score if view.roll_under(128) else score + 1


# しっぺがえし
def _payback(view: TurnView) -> int:
    if view.is_resisted():
        return -1
    if view.compare_speed() == SPEED_FASTER or view.my_hp_percent() < 30:
        return 0
    return 0 if view.roll_under(64) else 1


# ふいうち
def _sucker_punch(view: TurnView) -> int:
    if view.is_resisted():
        return -1
    return 0 if view.roll_under(64) else 1


# なげつける
def _fling(view: TurnView) -> int:
    item = view.me.item
    if view.is_resisted():
        return 0 if item is not None and item.id in FLINGABLE_ITEMS else -1
    power = item.fling_power if item is not None else 0
    if power < 30:
        return -2
    if power <= 60:
        return 0 if view.roll_under(128) else -1
    score = 0
    if power > 90:
        if view.is_super_effective():
            score += 4
        elif not view.roll_under(128):
            score += 1
    return score if view.roll_under(64) else score + 1


# きりふだ。残りPPが少ないほど加点する。必中なので、命中率・回避率も見る
def _trump_card(view: TurnView) -> int:
    if view.is_resisted():
        return -1
    if view.move.current_pp == 1:
        return 3
    score, is_encouraged = 0, view.move.current_pp in (2, 3)
    if view.move.current_pp == 2:
        score += 1
    if not is_encouraged:
        if view.guess_foe_ability() == ABILITY_PRESSURE and not view.roll_under(30):
            score += 1
        return score + _never_miss(view)
    return score if view.roll_under(100) else score + 1


# しぼりとる・にぎりつぶす。プレイヤーのHPが多いほど加点する
def _wring_out(view: TurnView) -> int:
    foe_hp_percent = view.foe_hp_percent()
    if view.is_resisted() or foe_hp_percent < 50:
        return -1
    if foe_hp_percent <= 85:
        return 0
    score = 0
    if foe_hp_percent == 100:
        score = 1 if view.is_slower() else 2
    return score if view.roll_under(25) else score + 1


# おしおき。プレイヤーの上がった能力ランクの合計が大きいほど、加点の抽選の回数が増える
def _punishment(view: TurnView) -> int:
    if view.is_resisted():
        return 0
    total = 0
    for stat in STAGE_NAMES:
        total += max(0, getattr(view.foe_stages, stat))
    score = 0
    for bonus, minimum in ((4, 7), (3, 6), (2, 5), (1, 3)):
        if total >= minimum and not view.roll_under(128):
            score += bonus
    return score


# とっておき
def _last_resort(view: TurnView) -> int:
    if view.is_resisted():
        return -1
    used_move_ids = view.my_status.used_move_ids - {view.move.id}
    return 1 if len(view.me.moves) > 1 and len(used_move_ids) >= len(view.me.moves) - 1 else 0


# ふぶき
def _blizzard(view: TurnView) -> int:
    if view.is_resisted():
        return 0 if view.roll_under(50) else -3
    return 1 if view.battle.weather == "hail" else 0


# ねごと
def _sleep_talk(view: TurnView) -> int:
    return 10 if view.my_status.status_condition == "sleep" else -5


# とんぼがえり。控えに、もっとダメージの大きい技を持つポケモンがいれば選びやすい
def _u_turn(view: TurnView) -> int:
    if view.is_resisted():
        return -1
    if view.my_bench_count() == 0:
        return 0
    score = 0
    if _has_super_effective_move(view.battle, view.trainer, always=True) and not view.roll_under(64):
        score -= 2
    if not _bench_deals_more_damage(view) and not view.roll_under(64):
        return score - 2

    foe_hp_percent = view.foe_hp_percent()
    if foe_hp_percent > 70 and not view.roll_under(64):
        score += 1
    if (foe_hp_percent > 30 or not view.roll_under(128)) and not view.roll_under(128):
        score += 1
    if view.compare_speed() == SPEED_FASTER or not view.roll_under(128):
        score += 1
    return score


# 控えのポケモンの技の中に、場の個体のどの技よりもダメージの大きいものがあるか（AICmd_IfPartyMemberDealsMoreDamage）
# 原作は攻撃する側を取り違えていて、控えの技を、場の個体が出したときのダメージで比べている
def _bench_deals_more_damage(view: TurnView) -> bool:
    my_damage = max(view.get_damages().values())
    for index in view.trainer.find_switch_candidates():
        for move in view.trainer.party[index].moves:
            if compares_damage(move) and estimate_damage(view.battle, view.me, view.foe, move) > my_damage:
                return True
    return False


# (判定, その判定を使う技のID)
_EXPERT_SCORERS = (
    (_sleep, SLEEP_MOVES),
    (_toxic_or_leech_seed, (LEECH_SEED_ID, 41)),
    (_paralyze, (105, 240)),
    (_confuse, CONFUSING_MOVES),
    (_swagger, (136,)),
    (_raise_offense("atk", 40), (176, 234)),  # つるぎのまい・とおぼえ
    (_raise_offense("spatk", 70), (161,)),  # わるだくみ
    (_raise_defense("defense", CATEGORY_SPECIAL), (211, 221, 225, 244)),  # てっぺき・ビルドアップ・とける・バリアー
    (_raise_defense("spdef", CATEGORY_PHYSICAL), (2, 100, 158)),  # ドわすれ・めいそう・ぼうぎょしれい
    (_raise_speed, (249,)),
    (_dragon_dance, (56,)),
    (_raise_evasion, (34, 224)),
    (_curse, (10,)),
    (_belly_drum, (227,)),
    (_acupressure, (233,)),
    (_power_trick, (238,)),
    (_psych_up, (193,)),
    (_lower_attack, (191,)),
    (_lower_defense("defense"), (58,)),
    (_lower_defense("spdef"), (111,)),
    (_lower_speed, (17,)),
    (_speed_down_hit, (30,)),
    (_lower_accuracy, (16, 181, 250)),  # えんまく・フラッシュ・すなかけ
    (_recover, HALF_RECOVERY_MOVES + (142, 179)),  # はねやすめ・のみこむも同じ
    (_recover_by_weather, (13, 251, 253)),
    (_rest, (168,)),
    (_screen(CATEGORY_PHYSICAL), (45,)),
    (_screen(CATEGORY_SPECIAL), (44,)),
    (_substitute, (42,)),
    (_protect, PROTECT_MOVES),
    (_endure, (51,)),
    (_hazard, (132, 133, 134)),
    (_force_switch, (ROAR_ID,)),
    (_baton_pass, (218,)),
    (_rain_dance, (125,)),
    (_sunny_day, (21,)),
    (_hail, (190,)),
    (_trick_room, (196,)),
    (_aqua_ring, (35,)),
    (_magnet_rise, (182,)),
    (_recycle, (245,)),
    (_bind, (85, 114, 239, 269)),
    (_disable, (165,)),
    (_encore, (164,)),
    (_counter(CATEGORY_PHYSICAL, 31, PHYSICAL_TYPES), (69,)),
    (_counter(CATEGORY_SPECIAL, 69, SPECIAL_TYPES), (31,)),
    (_metal_burst, (214,)),
    (_destiny_bond, (155,)),
    (_pain_split, (258,)),
    (_endeavor, (172,)),
    (_gastro_acid, (177,)),
    (_foresight, (237,)),
    (_trick, (219,)),
    (_copycat, (116,)),
    (_drain, (4, 94)),
    (_explosion, (137, 217)),
    (_dream_eater, (112,)),
    # つばめがえし・スピードスター・だましうち・でんげきは・マジカルリーフ・はどうだん・マグネットボム・シャドーパンチ
    (_never_miss, (52, 171, 184, 199, 216, 254, 256, 257)),
    (_ohko, (88, 166, 167, 229)),
    (_charge, (SOLAR_BEAM_ID, 206)),
    (_charge_with_evasion, (102, 135, 141, 273)),
    # シャドークロー・リーフブレード・つじぎり・ブレイズキック・ストーンエッジ・きりさく・サイコカッター・クロスチョップ・エアカッター・
    # こうげきしれい・はっぱカッター・クロスポイズン
    (_high_critical, (48, 57, 60, 62, 63, 90, 101, 150, 152, 157, 183, 213)),
    # フレアドライブ・ウッドハンマー・すてみタックル・ブレイブバード・ボルテッカー・もろはのずつき
    (_recoil, (22, 71, 138, 143, 162, 232)),
    (_recharge, (11, 12, 25, 39, 89, 262)),
    (_superpower, (55,)),
    (_self_weakening_attack, (0, 18, 72, 207)),
    (_hammer_arm, (66,)),
    (_reversal, (50, 228)),
    (_pursuit, (156,)),
    (_fake_out, (74,)),
    (_spit_up, (178,)),
    (_facade, (106,)),
    (_focus_punch, (33,)),
    (_revenge, (37, 131)),
    (_brick_break, (77,)),
    (_knock_off, (78,)),
    (_brine, (202,)),
    (_eat_berry, (130, 243)),
    (_payback, (109,)),
    (_sucker_punch, (144,)),
    (_fling, (149,)),
    (_trump_card, (252,)),
    (_wring_out, (43, 270)),
    (_punishment, (146,)),
    (_last_resort, (195,)),
    (_blizzard, (82,)),
    (_sleep_talk, (169,)),
    (_u_turn, (U_TURN_ID,)),
)


def _index_scorers() -> Dict[int, Callable[[TurnView], int]]:
    scorer_by_move = {}
    for scorer, move_ids in _EXPERT_SCORERS:
        for move_id in move_ids:
            if move_id in scorer_by_move:
                raise ValueError(f"move {move_id} has two scorers")
            scorer_by_move[move_id] = scorer
    return scorer_by_move


_EXPERT_SCORER_BY_MOVE = _index_scorers()


# Expert の点数の増減（Expert_Main）。判定の無い技は変わらない
def score_expert(view: TurnView) -> int:
    scorer = _EXPERT_SCORER_BY_MOVE.get(view.move.id)
    return scorer(view) if scorer is not None else 0
