from item.base_item import BaseItem
from move.base_move import CATEGORY_PHYSICAL

LIFE_ORB_MULTIPLIER = 1.3
LIFE_ORB_RECOIL_RATIO = 1 / 10
EXPERT_BELT_MULTIPLIER = 1.2
METRONOME_BOOST_PER_USE = 0.1
METRONOME_MAX_MULTIPLIER = 2.0
THICK_CLUB_MULTIPLIER = 2.0
# ふといホネの効果を受けられる種族
THICK_CLUB_POKEMON_NAMES = {"カラカラ", "ガラガラ"}
FLINCH_ITEM_CHANCE = 0.1
# おうじゃのしるし・するどいキバでひるみ効果が付く技のID。第4世代では技ごとに決まっていて、規則では決められない
# (元から追加効果のある技は対象外のことが多いが、エアスラッシュ・ほうでん等の例外がある)
# 出典はPokémon Showdownの第4世代の実装。今のデータにある技だけを載せている
FLINCH_ITEM_MOVE_IDS = {
    0, 7, 8, 9, 11, 12,  # リーフストーム・タネばくだん・じしん・げきりん・ハードプラント・はかいこうせん
    15, 18, 19, 24, 25, 28,  # エアスラッシュ・オーバーヒート・ソーラービーム・ドラゴンクロー・ブラストバーン・ハイドロポンプ
    29, 32, 36, 37, 38, 39,  # シグナルビーム・たきのぼり・アクアテール・ゆきなだれ・しねんのずつき・ハイドロカノン
    43, 48, 49, 50, 52, 53,  # しぼりとる・シャドークロー・でんこうせっか・きしかいせい・つばめがえし・こおりのキバ
    57, 59, 60, 61, 63, 66,  # リーフブレード・シザークロス・つじぎり・りゅうのはどう・ストーンエッジ・アームハンマー
    67, 68, 70, 71, 72, 73,  # だくりゅう・だいちのちから・くさむすび・ウッドハンマー・インファイト・とんぼがえり
    75, 77, 79, 80, 81, 83,  # ダストシュート・かわらわり・ドリルくちばし・アクアジェット・なみのり・ラスターカノン
    85, 89, 90, 91, 93, 94,  # すなじごく・ギガインパクト・きりさく・ボーンラッシュ・アイアンヘッド・ドレインパンチ
    95, 101, 102, 104, 107, 108,  # どくづき・サイコカッター・ダイビング・おんがえし・ほのおのキバ・かみなりのキバ
    109, 120, 121, 126, 129, 130,  # しっぺがえし・チャージビーム・ほうでん・スカイアッパー・ジャイロボール・むしくい
    131, 135, 137, 138, 139, 141,  # リベンジ・あなをほる・だいばくはつ・すてみタックル・はがねのつばさ・そらをとぶ
    143, 144, 146, 147, 148, 150,  # ブレイブバード・ふいうち・おしおき・あばれる・つっぱり・クロスチョップ
    151, 152, 153, 157, 159, 162,  # ぎんいろのかぜ・エアカッター・あやしいかぜ・こうげきしれい・たたきつける・ボルテッカー
    171, 172, 173, 174, 175, 178,  # スピードスター・がむしゃら・どろばくだん・あくのはどう・やつあたり・はきだす
    183, 184, 187, 189, 194, 195,  # はっぱカッター・だましうち・みずのはどう・こおりのつぶて・ダブルアタック・とっておき
    198, 199, 202, 205, 206, 207,  # メガホーン・でんげきは・しおみず・ドラゴンダイブ・ゴッドバード・りゅうせいぐん
    210, 213, 215, 216, 220, 223,  # にどげり・クロスポイズン・パワージェム・マジカルリーフ・しんくうは・かげうち
    228, 230, 231, 232, 239, 242,  # じたばた・バレットパンチ・うずしお・もろはのずつき・まきつく・ウェザーボール
    243, 247, 252, 254, 256, 257,  # ついばむ・パワーウィップ・きりふだ・はどうだん・マグネットボム・シャドーパンチ
    259, 260, 261, 262, 265, 266,  # つつく・たつまき・ミラーショット・がんせきほう・しんそく・コメットパンチ
    269, 270, 271, 273,  # マグマストーム・にぎりつぶす・こうそくスピン・とびはねる
}


# ちからのハチマキ・ものしりメガネ: categoryの技の威力を上げる（第4世代では技の威力に掛かる）
class CategoryBoostItem(BaseItem):
    def __init__(self, id: int, category: int, multiplier: float):
        super().__init__(id)
        self.category = category
        self.multiplier = multiplier

    def get_power_multiplier(self, attacker, move) -> float:
        return self.multiplier if move.category == self.category else 1.0


# しんぴのしずく・さざなみのおこう等: move_typeの技の威力を上げる
class TypeBoostItem(BaseItem):
    def __init__(self, id: int, move_type: str, multiplier: float):
        super().__init__(id)
        self.move_type = move_type
        self.multiplier = multiplier

    def get_power_multiplier(self, attacker, move) -> float:
        return self.multiplier if move.type == self.move_type else 1.0


# ふといホネ: カラカラ・ガラガラが持つと攻撃の実数値が2倍
class ThickClub(BaseItem):
    def get_attack_stat_multiplier(self, attacker, move) -> float:
        if move.category == CATEGORY_PHYSICAL and attacker.name in THICK_CLUB_POKEMON_NAMES:
            return THICK_CLUB_MULTIPLIER
        return 1.0


# いのちのたま: ダメージ1.3倍、攻撃するたびに最大HPの1/10を失う（マジックガードなら失わない）
class LifeOrb(BaseItem):
    def get_damage_multiplier_before_random(self, attacker) -> float:
        return LIFE_ORB_MULTIPLIER

    def on_after_damage(self, battle, attacker, defender, move, total_damage: int):
        # マジックガードならHPが減らず、メッセージも出ない
        if battle.apply_indirect_damage(attacker, max(1, int(attacker.status.hp * LIFE_ORB_RECOIL_RATIO))):
            battle.reveal_item(attacker)


# たつじんのおび: 効果抜群の技のダメージ1.2倍
class ExpertBelt(BaseItem):
    def get_damage_multiplier(self, attacker, effectiveness: float) -> float:
        return EXPERT_BELT_MULTIPLIER if effectiveness > 1 else 1.0


# メトロノーム: 同じ技を連続で使い続けると、1ターンごとにダメージが1割ずつ上がる（最大2倍）
# 連続使用回数はBattle側がcurrent_status.consecutive_move_countに記録している
class Metronome(BaseItem):
    def get_damage_multiplier_before_random(self, attacker) -> float:
        multiplier = 1.0 + METRONOME_BOOST_PER_USE * attacker.current_status.consecutive_move_count
        return min(METRONOME_MAX_MULTIPLIER, multiplier)


# ピントレンズ・するどいツメ: 急所ランク+1
class CritBoostItem(BaseItem):
    def get_crit_stage_bonus(self, attacker) -> int:
        return 1


# おうじゃのしるし・するどいキバ: 決まった技（FLINCH_ITEM_MOVE_IDS）にだけ、10%のひるみ効果を付ける
class FlinchItem(BaseItem):
    def on_after_damage(self, battle, attacker, defender, move, total_damage: int):
        if battle.is_fainted(defender):
            return
        if move.id in FLINCH_ITEM_MOVE_IDS:
            battle.try_apply_flinch(defender, FLINCH_ITEM_CHANCE, source=attacker)

    # なげつけるで投げつけられた相手を必ずひるませる
    def on_flung(self, battle, target, source):
        battle.try_apply_flinch(target, 1.0, source=source)
