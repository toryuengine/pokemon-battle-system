"""原作の相手トレーナーの、技の効果ごとの細かい加点・減点（src/factory/trainer_ai_expert.py）のテスト。

side 1 がプレイヤー、side 2 が相手トレーナー。場面の作り方は test_trainer_ai_moves.py と同じ。
"""
import pytest

from ability.abilityfactory import create_ability
from battlelogic.events import BattleEvent
from battlelogic.type_chart import resolve_type_id
from factory import rules
from factory.trainer_ai_expert import _EXPERT_SCORER_BY_MOVE, COPYCAT_TARGETS, ENCORE_TARGETS
from factory.trainer_ai_moves import score_move
from factory.trainer_ai_view import TurnView
from item.itemfactory import create_item
from readpokemondata import load_move_data
from test_battle import ability_id_of, item_id_of, make, move_id_of
from test_trainer_ai_moves import make_battle

EXPERT = (rules.TRAINER_AI_EXPERT,)


# Expertだけで1番目の技に点数を付け、増減ごとの割合を数える
def rates(battle, times=3000):
    counts = {}
    for _ in range(times):
        value = score_move(battle, battle.trainer2, battle.pokemon2.moves[0], EXPERT) - 100
        counts[value] = counts.get(value, 0) + 1
    result = {}
    for value, count in counts.items():
        result[value] = count / times
    return result


# {増減: 256分のいくつか} と、割合が合っているか（書いていない増減は出てはいけない）
def assert_rates(battle, expected):
    actual = rates(battle)
    assert set(actual) == set(expected)
    for value, numerator in expected.items():
        assert actual[value] == pytest.approx(numerator / 256, abs=0.04)


def set_hp(pokemon, percent):
    pokemon.current_status.current_hp = pokemon.status.hp * percent // 100


# side（1=プレイヤー）が技を出したことにする
def record_move(battle, move_name, side=1):
    battle.events.append(BattleEvent(battle.turn, "move", side, {
        "party_index": 0, "move_id": move_id_of(move_name), "is_original": True}))


# 相手トレーナーが遅い・速い場面にする
def set_speed(battle, is_ai_faster):
    battle.pokemon1.status.spd, battle.pokemon2.status.spd = (50, 100) if is_ai_faster else (100, 50)
    return battle


# ---- 技の対応 ----

# 技のIDを振り直したときに気付けるように、判定ごとの代表の技を名前で確かめる
@pytest.mark.parametrize("scorer_name, move_names", [
    ("_sleep", ["さいみんじゅつ", "キノコのほうし"]), ("_paralyze", ["でんじは", "しびれごな"]),
    ("_toxic_or_leech_seed", ["どくどく", "やどりぎのタネ"]), ("_confuse", ["あやしいひかり", "てんしのキッス"]),
    ("_raise_speed", ["こうそくいどう"]), ("_raise_evasion", ["かげぶんしん", "ちいさくなる"]), ("_curse", ["のろい"]),
    ("_lower_accuracy", ["えんまく", "フラッシュ", "すなかけ"]), ("_rest", ["ねむる"]),
    ("_recover", ["じこさいせい", "かいふくしれい", "ミルクのみ", "なまける", "タマゴうみ", "はねやすめ", "のみこむ"]),
    ("_recover_by_weather", ["こうごうせい", "あさのひざし", "つきのひかり"]), ("_protect", ["まもる", "みきり"]),
    ("_hazard", ["まきびし", "どくびし", "ステルスロック"]), ("_bind", ["すなじごく", "まきつく", "マグマストーム", "くろいまなざし"]),
    ("_explosion", ["だいばくはつ", "おきみやげ"]), ("_charge", ["ソーラービーム", "ゴッドバード"]),
    ("_charge_with_evasion", ["あなをほる", "ダイビング", "そらをとぶ", "とびはねる"]),
    ("_recoil", ["フレアドライブ", "ウッドハンマー", "すてみタックル", "ブレイブバード", "ボルテッカー", "もろはのずつき"]),
    ("_recharge", ["ハードプラント", "はかいこうせん", "ブラストバーン", "ハイドロカノン", "ギガインパクト", "がんせきほう"]),
    ("_self_weakening_attack", ["リーフストーム", "オーバーヒート", "りゅうせいぐん", "インファイト"]),
    ("_reversal", ["きしかいせい", "じたばた"]), ("_revenge", ["ゆきなだれ", "リベンジ"]), ("_u_turn", ["とんぼがえり"]),
    ("_ohko", ["じわれ", "ぜったいれいど", "つのドリル", "ハサミギロチン"]), ("_fling", ["なげつける"])])
def test_scorer_of_move(scorer_name, move_names):
    for move_name in move_names:
        assert _EXPERT_SCORER_BY_MOVE[move_id_of(move_name)].__name__ == scorer_name


# 技のIDの表が、実在する技を指しているか
def test_move_ids_exist():
    move_ids = {int(move_id) for move_id in load_move_data()}
    assert (set(_EXPERT_SCORER_BY_MOVE) | ENCORE_TARGETS | COPYCAT_TARGETS) <= move_ids
    for move_name in ("アンコール", "つるぎのまい", "まもる", "ねむる", "トリックルーム"):
        assert move_id_of(move_name) in ENCORE_TARGETS
    for move_name in ("はかいこうせん", "どくどく", "しんそく", "トリック"):
        assert move_id_of(move_name) in COPYCAT_TARGETS


# 判定の無い技は変わらない
def test_move_without_scorer():
    assert rates(make_battle("のしかかり"), 20) == {0: 1.0}


# ---- 変化技 ----

# 回復技：満タンなら-3、先に行動できるなら-8、HPが減っていて遅ければ約92%で+2
def test_recover():
    battle = make_battle("じこさいせい")
    assert rates(battle, 50) == {-3: 1.0}
    set_hp(battle.pokemon2, 50)
    assert rates(set_speed(battle, True), 50) == {-8: 1.0}
    assert_rates(set_speed(battle, False), {2: 236, 0: 20})


# こうごうせいは、天候が悪ければさらに-2（晴れで多く回復することは考えない）
def test_recover_by_weather():
    battle = make_battle("こうごうせい")
    for weather, expected in ((None, -3), ("sun", -3), ("rain", -5), ("hail", -5)):
        battle.weather = weather
        assert rates(battle, 20) == {expected: 1.0}


# つるぎのまい：HP満タンなら1/2で+2、減っていれば減点
def test_raise_attack():
    battle = make_battle("つるぎのまい")
    assert_rates(battle, {0: 128, 2: 128})
    set_hp(battle.pokemon2, 80)
    assert rates(battle, 50) == {0: 1.0}
    set_hp(battle.pokemon2, 30)
    assert rates(battle, 50) == {-2: 1.0}


# てっぺき：HPが半分ほどのとき、最後に受けた技が特殊技なら必ず-2
def test_raise_defense_uses_last_move():
    battle = make_battle("てっぺき")
    set_hp(battle.pokemon2, 50)
    record_move(battle, "10まんボルト")
    assert rates(battle, 50) == {-2: 1.0}
    record_move(battle, "のしかかり")
    assert_rates(battle, {-2: 256 * (196 / 256) ** 2, 0: 256 - 256 * (196 / 256) ** 2})


# でんじは：遅ければ約92%で+3、速くてHPが減っていれば-1
def test_paralyze():
    battle = set_speed(make_battle("でんじは"), False)
    assert_rates(battle, {3: 236, 0: 20})
    set_speed(battle, True)
    assert rates(battle, 50) == {0: 1.0}
    set_hp(battle.pokemon2, 70)
    assert rates(battle, 50) == {-1: 1.0}


# いばる：じこあんじを覚えていて、プレイヤーの攻撃が大きく下がっていれば加点。普段は-5（原作の条件は逆に見える）
def test_swagger_with_psych_up():
    battle = make_battle("いばる", "じこあんじ")
    assert rates(battle, 20) == {-5: 1.0}
    battle.get_stages(battle.pokemon1).atk = -3
    assert rates(battle, 20) == {3: 1.0}
    battle.turn = 1
    assert rates(battle, 20) == {5: 1.0}


# まもる：2回続けて成功した後・自分がもうどくなら-2
def test_protect():
    battle = make_battle("まもる")
    battle.pokemon2.current_status.status_condition = "poison"
    battle.pokemon2.current_status.toxic_counter = 1
    assert rates(battle, 50) == {-2: 1.0}
    battle = make_battle("まもる")
    battle.pokemon2.current_status.protect_stall_counter = 2
    record_move(battle, "まもる", side=2)
    assert rates(battle, 50) == {-2: 1.0}
    # 他の技を出した・動けなかったターンの後は、連続していないことになる
    record_move(battle, "のしかかり", side=2)
    assert -2 not in rates(battle, 200)
    record_move(battle, "まもる", side=2)
    battle.events.append(BattleEvent(battle.turn, "cant_move", 2, {"party_index": 0}))
    assert -2 not in rates(battle, 200)


# ほえる：プレイヤーの能力が大きく上がっている・罠があるなら加点、どちらも無ければ-3
def test_force_switch():
    battle = make_battle("ほえる")
    assert rates(battle, 50) == {-3: 1.0}
    battle.trainer1.stealth_rock = True
    assert_rates(battle, {0: 128, 2: 128})
    battle.trainer1.stealth_rock = False
    battle.pokemon1.current_status.turns_on_field = 5
    assert_rates(battle, {0: 32, 2: 128, 4: 96})


# アンコール：先に行動できて、最後の技が変化技なら加点する
def test_encore():
    battle = set_speed(make_battle("アンコール"), True)
    assert rates(battle, 50) == {-2: 1.0}
    record_move(battle, "つるぎのまい")
    assert_rates(battle, {3: 226, 0: 30})
    record_move(battle, "のしかかり")
    assert rates(battle, 50) == {-2: 1.0}


# カウンター：最後の技が特殊技なら-1、物理技なら約61%で+1
def test_counter():
    battle = make_battle("カウンター")
    record_move(battle, "10まんボルト")
    assert rates(battle, 50) == {-1: 1.0}
    record_move(battle, "のしかかり")
    assert_rates(battle, {1: 156, 0: 100})


# みやぶる：プレイヤーではなく、自分がゴーストタイプなら加点する（原作のバグ）
def test_foresight_checks_own_type():
    assert rates(make_battle("みやぶる", player="ゲンガー"), 50) == {-2: 1.0}
    assert set(rates(make_battle("みやぶる", ai="ゲンガー"), 200)) == {0, 2}


# トリック：困る持ち物を押し付けられるなら+5。プレイヤーの持ち物が困る持ち物だと分かっていれば-3
@pytest.mark.parametrize("item_name, player, expected", [
    ("こだわりスカーフ", "カビゴン", 5), ("たべのこし", "カビゴン", -3), ("くろいヘドロ", "ライチュウ", 5)])
def test_trick(item_name, player, expected):
    battle = make_battle("トリック", player=player, ai="ライチュウ")
    battle.pokemon2.item = create_item(item_id_of(item_name))
    assert rates(battle, 50) == {expected: 1.0}


def test_trick_with_known_item():
    battle = make_battle("トリック")
    battle.pokemon2.item = create_item(item_id_of("こだわりスカーフ"))
    battle.events.append(BattleEvent(battle.turn, "item_activate", 1, {
        "party_index": 0, "item_id": item_id_of("くろいヘドロ")}))
    assert rates(battle, 50) == {-3: 1.0}


# ねごと：眠っていれば+10、起きていれば-5
def test_sleep_talk():
    battle = make_battle("ねごと")
    assert rates(battle, 20) == {-5: 1.0}
    battle.pokemon2.current_status.status_condition = "sleep"
    assert rates(battle, 20) == {10: 1.0}


# ---- 攻撃技 ----

# 半減される相手には減点する
@pytest.mark.parametrize("move_name, player, expected", [
    ("はかいこうせん", "ゲンガー", -1), ("インファイト", "ゲンガー", -1), ("ソーラービーム", "ゲンガー", -2),
    ("ふいうち", "カイリキー", -1), ("あなをほる", "ゲンガー", 1)])
def test_resisted(move_name, player, expected):
    battle = make_battle(move_name, player=player)
    if move_name == "あなをほる":
        battle.pokemon1.type1, battle.pokemon1.type2 = resolve_type_id("くさ"), None
    assert expected in rates(battle, 50)


# インファイト：HPが十分に残っていなければ-1。遅いほど多く残っている必要がある
def test_self_weakening_attack():
    battle = make_battle("インファイト")
    set_hp(battle.pokemon2, 70)
    assert rates(set_speed(battle, True), 50) == {0: 1.0}
    assert rates(set_speed(battle, False), 50) == {-1: 1.0}


# すてみタックル：いしあたまなら+1
def test_recoil():
    assert rates(make_battle("すてみタックル"), 20) == {0: 1.0}
    assert rates(make_battle("すてみタックル", ai_ability="いしあたま"), 20) == {1: 1.0}


# からげんき：自分ではなく、プレイヤーの状態異常で加点する（原作のバグ）
def test_facade_checks_foe():
    battle = make_battle("からげんき")
    battle.pokemon2.current_status.status_condition = "burn"
    assert rates(battle, 20) == {0: 1.0}
    battle.pokemon1.current_status.status_condition = "burn"
    assert rates(battle, 20) == {1: 1.0}


# ストーンエッジ：等倍なら1/4、ばつぐんなら1/2で+1
def test_high_critical():
    assert_rates(make_battle("ストーンエッジ"), {1: 64, 0: 192})
    assert_rates(make_battle("ストーンエッジ", player="リザードン"), {1: 128, 0: 128})


# きあいパンチ：みがわりがあれば+5
def test_focus_punch():
    battle = make_battle("きあいパンチ")
    battle.pokemon2.current_status.substitute_hp = 10
    assert rates(battle, 20) == {5: 1.0}


# とんぼがえり：控えがいなければ変わらない。控えに強い技があれば、減点されにくい
def test_u_turn():
    battle = make_battle("とんぼがえり", ai_bench=0)
    assert rates(battle, 50) == {0: 1.0}
    weak = make_battle("とんぼがえり", "ギガインパクト")
    weak.trainer2.party[1] = make("カビゴン", ["おどろかす"])
    strong = make_battle("とんぼがえり")
    assert rates(weak).get(-2, 0) == pytest.approx(192 / 256, abs=0.04)
    assert rates(strong).get(-2, 0) == 0


# おしおき：上がった能力ランクの合計が7以上なら、+4・+3・+2・+1を1/2ずつで足す
def test_punishment():
    battle = make_battle("おしおき")
    assert rates(battle, 50) == {0: 1.0}
    battle.get_stages(battle.pokemon1).atk = 6
    battle.get_stages(battle.pokemon1).spd = 1
    assert max(rates(battle)) == 10


# なげつける：くろいてっきゅう（威力130）は加点、威力の低い持ち物は-2
def test_fling():
    battle = make_battle("なげつける")
    battle.pokemon2.item = create_item(item_id_of("くろいてっきゅう"))
    assert set(rates(battle)) == {0, 1, 2}
    battle.pokemon2.item = create_item(item_id_of("たべのこし"))
    assert rates(battle, 50) == {-2: 1.0}


# ---- 見えている情報 ----

# 覚えているのは、場に出てから見た技だけ。交代すると忘れる。動けなかったターンの後は、最後の技が無くなる
def test_foe_move_memory():
    battle = make_battle("のしかかり")
    record_move(battle, "まもる")
    record_move(battle, "じしん")
    view = TurnView(battle, battle.trainer2, battle.pokemon2.moves[0])
    assert view.foe_last_move_id() == move_id_of("じしん")
    assert view.foe_is_known_to_have(move_id_of("まもる"))

    battle.events.append(BattleEvent(battle.turn, "cant_move", 1, {"party_index": 0}))
    view = TurnView(battle, battle.trainer2, battle.pokemon2.moves[0])
    assert view.foe_last_move_id() is None
    assert view.foe_last_move().power == 0
    assert view.foe_is_known_to_have(move_id_of("じしん"))

    battle.record_switch_in(battle.trainer1, "manual")
    view = TurnView(battle, battle.trainer2, battle.pokemon2.moves[0])
    assert not view.foe_is_known_to_have(move_id_of("じしん"))


# 使い切った持ち物も、まだ持っていると思っている
def test_consumed_item_is_remembered():
    battle = make_battle("のしかかり")
    lum = item_id_of("ラムのみ")
    battle.events.append(BattleEvent(battle.turn, "item", 1, {"party_index": 0, "before": lum, "after": None}))
    # 控えの持ち物の変化は関係ない
    battle.events.append(BattleEvent(battle.turn, "item", 1, {"party_index": 1, "before": 0, "after": None}))
    assert TurnView(battle, battle.trainer2, battle.pokemon2.moves[0]).known_foe_item_id() == lum


# はねやすめ等の特性に関わる値が、データの名前と合っているか
@pytest.mark.parametrize("constant, name", [
    ("ABILITY_ROCK_HEAD", "いしあたま"), ("ABILITY_PRESSURE", "プレッシャー"), ("ABILITY_HYDRATION", "うるおいボディ"),
    ("ABILITY_SWIFT_SWIM", "すいすい"), ("ABILITY_RAIN_DISH", "あめうけざら"), ("ABILITY_ICE_BODY", "アイスボディ"),
    ("ABILITY_KLUTZ", "ぶきよう"), ("ABILITY_LEAF_GUARD", "リーフガード"), ("ABILITY_IMMUNITY", "めんえき"),
    ("ABILITY_TRUANT", "なまけ"), ("ABILITY_MAGIC_GUARD", "マジックガード"), ("ABILITY_POISON_HEAL", "ポイズンヒール")])
def test_ability_ids(constant, name):
    from factory import trainer_ai_expert
    assert getattr(trainer_ai_expert, constant) == ability_id_of(name)
    assert create_ability(ability_id_of(name)).id == ability_id_of(name)
