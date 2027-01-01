"""原作の相手トレーナーの技の選び方（src/factory/trainer_ai_moves.py）のテスト。

side 1 がプレイヤー、side 2 が相手トレーナー。ポケモンは test_battle.py の make() で、必要な技・特性だけを持たせて作る。
"""
import random
from collections import Counter

import pytest

from battlelogic.battle import Battle
from battlelogic.damage import calculate_damage
from factory import rules
from factory.trainer_ai import estimate_damage
from factory.trainer_ai_moves import make_move_policy, score_move
from readpokemondata import load_move_data
from test_battle import ability_id_of, item_id_of, make, move_id_of
from ability.abilityfactory import create_ability
from item.itemfactory import create_item
from trainer import Trainer

BASIC = (rules.TRAINER_AI_BASIC,)


# 相手トレーナー（カビゴン）が、プレイヤー（既定はカビゴン）に向けて技を選ぶ場面を作る
def make_battle(*move_names, player="カビゴン", ai="カビゴン", ai_ability=None, player_bench=1, ai_bench=1):
    player_party = [make(player, ["のしかかり"])]
    for _ in range(player_bench):
        player_party.append(make("カビゴン", ["のしかかり"]))
    ai_party = [make(ai, list(move_names), ability=ai_ability)]
    for _ in range(ai_bench):
        ai_party.append(make("カビゴン", ["のしかかり"]))
    battle = Battle(Trainer(player_party), Trainer(ai_party), rng=random.Random(0))
    battle.turn = 5
    battle.record_switch_in(battle.trainer1, "lead")
    battle.record_switch_in(battle.trainer2, "lead")
    return battle


# 1番目の技の、100点からの増減
def delta(battle):
    return score_move(battle, battle.trainer2, battle.pokemon2.moves[0], BASIC) - 100


# 何度も点数を付けて、増減ごとの割合を数える
def delta_rates(battle, times=4000):
    counts = Counter()
    for _ in range(times):
        counts[delta(battle)] += 1
    return {value: count / times for value, count in counts.items()}


# ---- フラグ ----

@pytest.mark.parametrize("round_number, is_nejiki, count", [
    (1, False, 0), (2, False, 0), (3, False, 1), (4, False, 1), (5, False, 3), (9, False, 3), (3, True, 3), (7, True, 3)])
def test_trainer_ai_flags(round_number, is_nejiki, count):
    all_flags = (rules.TRAINER_AI_BASIC, rules.TRAINER_AI_EVAL_ATTACK, rules.TRAINER_AI_EXPERT)
    assert rules.trainer_ai_flags(round_number, is_nejiki) == all_flags[:count]


def test_trainer_ai_flags_reject_invalid_round():
    with pytest.raises(ValueError):
        rules.trainer_ai_flags(0)


# フラグの無い相手は、エンジンのランダムな選び方のまま
def test_no_flags_means_random():
    assert make_move_policy(()) is None


# ---- 選び方 ----

# 一番点数の高い技の中からランダムに選ぶ
def test_choose_among_best_moves():
    battle = make_battle("シャドーボール", "のしかかり", "あくび", "じこさいせい")
    policy = make_move_policy(BASIC)
    counts = Counter(policy(battle, battle.trainer2, battle.pokemon2.moves).name for _ in range(2000))
    # シャドーボールはノーマルタイプに無効、じこさいせいはHPが満タン
    assert set(counts) == {"のしかかり", "あくび"}
    assert min(counts.values()) > 800


# 全部の技が減点されていても、使える技の中から選ぶ
def test_choose_least_bad_move():
    battle = make_battle("シャドーボール", "じこさいせい")
    chosen = make_move_policy(BASIC)(battle, battle.trainer2, battle.pokemon2.moves)
    assert chosen.name == "じこさいせい"


# ---- 相性・特性による無効 ----

@pytest.mark.parametrize("move_name, player, expected", [
    ("じしん", "リザードン", -10), ("のしかかり", "ゲンガー", -10), ("おんがえし", "ゲンガー", -10), ("じわれ", "リザードン", -10),
    ("じしん", "カビゴン", 0), ("れいとうビーム", "ハガネール", 0),
    # ソーラービーム等の、ダメージを比べない技は相性を調べない。きあいパンチは技の効果の側で調べる
    ("ソーラービーム", "カビゴン", 0), ("ふいうち", "カビゴン", 0), ("きあいパンチ", "ゲンガー", -10),
    # のみこむは、自分に使う技なのにゴーストタイプの前では減点される
    ("のみこむ", "ゲンガー", -10)])
def test_type_immunity(move_name, player, expected):
    battle = make_battle(move_name, player=player)
    battle.pokemon2.current_status.stockpile_count = 1
    battle.pokemon2.current_status.current_hp -= 10
    # 特性の思い込みで減点されないように、判明したことにする
    battle.reveal_ability(battle.pokemon1)
    assert delta(battle) == expected


# 特性が分かっていなければ、種族が持ちうる2つの特性から1/2ずつで思い込む。本当の特性は関係ない
def test_guess_unrevealed_ability():
    battle = make_battle("10まんボルト", player="ランターン")  # ちくでん・はっこう
    rates = delta_rates(battle)
    assert set(rates) == {-12, 0}
    assert rates[-12] == pytest.approx(0.5, abs=0.04)


# 判明した特性は確かに知っている。交代すると忘れる
def test_revealed_ability_is_known_until_switch():
    battle = make_battle("10まんボルト", player="ランターン")
    battle.pokemon1.ability = create_ability(ability_id_of("ちくでん"))
    battle.reveal_ability(battle.pokemon1)
    assert delta_rates(battle, 200) == {-12: 1.0}
    battle.record_switch_in(battle.trainer1, "manual")
    assert set(delta_rates(battle, 200)) == {-12, 0}


# かたやぶりなら、相手の特性を気にしない。いえきで消えた特性も気にしない
def test_ability_ignored():
    battle = make_battle("10まんボルト", player="ランターン", ai_ability="かたやぶり")
    assert delta_rates(battle, 200) == {0: 1.0}
    battle = make_battle("10まんボルト", player="ランターン")
    battle.pokemon1.current_status.is_ability_suppressed = True
    assert delta_rates(battle, 200) == {0: 1.0}


# ぼうおんで減点する音の技に、ハイパーボイスは入っていない
@pytest.mark.parametrize("move_name, expected", [("ほえる", -10), ("むしのさざめき", -10), ("ハイパーボイス", 0)])
def test_soundproof(move_name, expected):
    battle = make_battle(move_name)
    battle.pokemon1.ability = create_ability(ability_id_of("ぼうおん"))
    battle.reveal_ability(battle.pokemon1)
    assert delta(battle) == expected


# ---- 技の効果ごとの判定 ----

# (技, 状況を作る関数, 増減)
CASES = [
    ("さいみんじゅつ", lambda b: setattr(b.pokemon1.current_status, "status_condition", "burn"), -10),
    ("さいみんじゅつ", lambda b: setattr(b.trainer1, "safeguard_turns_remaining", 3), -10),
    ("おにび", lambda b: setattr(b.pokemon1.current_status, "status_condition", "burn"), -10),
    ("でんじは", lambda b: setattr(b.pokemon1.current_status, "status_condition", "burn"), -10),
    ("あやしいひかり", lambda b: setattr(b.pokemon1.current_status, "confusion_turns_remaining", 2), -5),
    ("つるぎのまい", lambda b: setattr(b.stages2, "atk", 5), 0),
    ("つるぎのまい", lambda b: setattr(b.stages2, "atk", 6), -10),
    ("りゅうのまい", lambda b: setattr(b.stages2, "spd", 6), -8),
    ("りゅうのまい", lambda b: setattr(b, "trick_room_turns_remaining", 3), -10),
    ("めいそう", lambda b: setattr(b.stages2, "spdef", 6), -8),
    ("のろい", lambda b: setattr(b.stages2, "defense", 6), -8),
    ("いやなおと", lambda b: setattr(b.stages1, "defense", -6), -10),
    ("じこあんじ", lambda b: None, -10),
    ("じこあんじ", lambda b: setattr(b.stages1, "atk", 1), 0),
    ("じこあんじ", lambda b: setattr(b.stages2, "atk", -1), 0),
    ("じこさいせい", lambda b: None, -8),
    ("じこさいせい", lambda b: setattr(b.pokemon2.current_status, "current_hp", 10), 0),
    ("はらだいこ", lambda b: setattr(b.pokemon2.current_status, "current_hp", b.pokemon2.status.hp // 2), -10),
    ("みがわり", lambda b: setattr(b.pokemon2.current_status, "current_hp", b.pokemon2.status.hp // 4), -10),
    ("みがわり", lambda b: setattr(b.pokemon2.current_status, "substitute_hp", 10), -8),
    ("ねごと", lambda b: None, -8),
    ("ねごと", lambda b: setattr(b.pokemon2.current_status, "status_condition", "sleep"), 0),
    ("ゆめくい", lambda b: None, -8),
    ("ゆめくい", lambda b: setattr(b.pokemon1.current_status, "status_condition", "sleep"), 0),
    ("リフレクター", lambda b: setattr(b.trainer2, "reflect_turns_remaining", 3), -8),
    ("ひかりのかべ", lambda b: setattr(b.trainer2, "reflect_turns_remaining", 3), 0),
    ("まきびし", lambda b: setattr(b.trainer1, "spikes", 2), 0),
    ("まきびし", lambda b: setattr(b.trainer1, "spikes", 3), -10),
    ("ステルスロック", lambda b: setattr(b.trainer1, "stealth_rock", True), -10),
    ("すなあらし", lambda b: setattr(b, "weather", "sandstorm"), -8),
    ("にほんばれ", lambda b: setattr(b, "weather", "rain"), 0),
    ("みらいよち", lambda b: setattr(b.trainer1, "future_sight_turns_remaining", 2), -12),
    ("ねこだまし", lambda b: setattr(b.pokemon2.current_status, "turns_on_field", 1), 0),
    ("ねこだまし", lambda b: setattr(b.pokemon2.current_status, "turns_on_field", 2), -10),
    ("はたきおとす", lambda b: None, -10),
    ("はたきおとす", lambda b: setattr(b.pokemon1, "item", create_item(item_id_of("たべのこし"))), 0),
    ("なげつける", lambda b: None, -10),
    ("なげつける", lambda b: setattr(b.pokemon2, "item", create_item(item_id_of("たべのこし"))), 0),
    ("とっておき", lambda b: None, -10),
    ("アンコール", lambda b: setattr(b.pokemon1.current_status, "encore_move", b.pokemon1.moves[0]), -8),
    # 効果が重なっても減点されない技
    ("まもる", lambda b: None, 0),
    ("ちょうはつ", lambda b: setattr(b.pokemon1.current_status, "taunt_turns_remaining", 2), 0),
    ("ねむる", lambda b: None, 0),
]


@pytest.mark.parametrize("move_name, setup, expected", CASES)
def test_move_checks(move_name, setup, expected):
    battle = make_battle(move_name)
    battle.reveal_ability(battle.pokemon1)
    setup(battle)
    assert delta(battle) == expected


# どくどくは、はがね・どくタイプに減点。おにびは、ほのおタイプに減点
@pytest.mark.parametrize("move_name, player, expected", [
    ("どくどく", "ハガネール", -10), ("どくどく", "ゲンガー", -10), ("どくどく", "カビゴン", 0),
    ("おにび", "リザードン", -10), ("やどりぎのタネ", "フシギバナ", -10), ("でんじは", "ハガネール", -10)])
def test_type_checks_of_status_moves(move_name, player, expected):
    battle = make_battle(move_name, player=player)
    battle.reveal_ability(battle.pokemon1)
    assert delta(battle) == expected


# だいばくはつは、自分の控えがいなければ減点。プレイヤーの控えもいなければ1点だけ
@pytest.mark.parametrize("ai_bench, player_bench, expected", [(1, 1, 0), (0, 1, -10), (0, 0, -1)])
def test_explosion(ai_bench, player_bench, expected):
    battle = make_battle("だいばくはつ", ai_bench=ai_bench, player_bench=player_bench)
    battle.reveal_ability(battle.pokemon1)
    assert delta(battle) == expected


# プレイヤーの控えがいなければ、ほえる・設置技は意味が無い
@pytest.mark.parametrize("move_name", ["ほえる", "まきびし", "どくびし", "ステルスロック"])
def test_moves_need_player_bench(move_name):
    battle = make_battle(move_name, player_bench=0)
    battle.reveal_ability(battle.pokemon1)
    assert delta(battle) == -10


# メロメロは、性別が違うときだけ
@pytest.mark.parametrize("genders, expected", [
    (("male", "female"), 0), (("female", "male"), 0), (("male", "male"), -10), ((None, "female"), -10), ((None, None), -10)])
def test_attract(genders, expected):
    battle = make_battle("メロメロ")
    battle.reveal_ability(battle.pokemon1)
    battle.pokemon1.gender, battle.pokemon2.gender = genders
    assert delta(battle) == expected


# トリックルームは、遅いときだけ使う。素早さが同じなら3/4で減点する
def test_trick_room():
    battle = make_battle("トリックルーム")
    battle.pokemon2.status.spd = battle.pokemon1.status.spd - 1
    assert delta_rates(battle, 200) == {0: 1.0}
    battle.pokemon2.status.spd = battle.pokemon1.status.spd + 1
    assert delta_rates(battle, 200) == {-10: 1.0}
    battle.pokemon2.status.spd = battle.pokemon1.status.spd
    assert delta_rates(battle)[-10] == pytest.approx(0.75, abs=0.04)


# まねっこは、対戦の最初のターンに先に行動するときだけ減点する
@pytest.mark.parametrize("turn, speed_gap, expected", [(1, 1, -10), (1, -1, 0), (2, 1, 0)])
def test_copycat(turn, speed_gap, expected):
    battle = make_battle("まねっこ")
    battle.turn = turn
    battle.pokemon2.status.spd = battle.pokemon1.status.spd + speed_gap
    assert delta(battle) == expected


# どの技でも、いろいろな相手に点数を付けられる
def test_every_move_can_be_scored():
    for data in load_move_data().values():
        for player in ("カビゴン", "ゲンガー", "エアームド"):
            assert -30 <= delta(make_battle(data["name"], player=player)) <= 3


# ---- EvalAttack ----

EVAL_ATTACK = (rules.TRAINER_AI_EVAL_ATTACK,)


# EvalAttackだけで点数を付け、1番目の技の増減ごとの割合を数える
def eval_rates(battle, times=4000):
    counts = Counter()
    for _ in range(times):
        counts[score_move(battle, battle.trainer2, battle.pokemon2.moves[0], EVAL_ATTACK) - 100] += 1
    return {value: count / times for value, count in counts.items()}


# ダメージが一番大きい技でなければ1点減らす。変化技・ダメージを比べない技は減らさない
@pytest.mark.parametrize("move_names, expected", [
    (("のしかかり", "おどろかす", "かわらわり"), -1), (("かわらわり", "おどろかす"), 0), (("つるぎのまい", "かわらわり"), 0),
    (("はかいこうせん", "かわらわり"), 0), (("のしかかり", "はかいこうせん"), 0)])
def test_highest_damage(move_names, expected):
    assert eval_rates(make_battle(*move_names), 50) == {expected: 1.0}


# 倒せる技は+4、先制技なら+6。一番大きいダメージでなくてもよい。HPちょうどのダメージでも倒せる
def test_kill_bonus():
    battle = make_battle("のしかかり", "かわらわり")
    damage = estimate_damage(battle, battle.pokemon2, battle.pokemon1, battle.pokemon2.moves[0])
    battle.pokemon1.current_status.current_hp = damage
    assert eval_rates(battle, 50) == {4: 1.0}
    battle.pokemon1.current_status.current_hp = damage + 1
    assert eval_rates(battle, 50) == {-1: 1.0}
    battle = make_battle("でんこうせっか", "かわらわり")
    battle.pokemon1.current_status.current_hp = 1
    assert eval_rates(battle, 50) == {6: 1.0}


# みらいよちは、倒せるときに約1/3で+4。だいばくはつは、倒せるかどうかを考えない
def test_kill_bonus_exceptions():
    battle = make_battle("みらいよち")
    battle.pokemon1.current_status.current_hp = 1
    assert eval_rates(battle)[4] == pytest.approx(86 / 256, abs=0.04)
    battle = make_battle("だいばくはつ")
    battle.pokemon1.current_status.current_hp = 1
    assert eval_rates(battle)[-2] == pytest.approx(205 / 256, abs=0.04)


# 4倍の相性なら、約69%で+2。たつじんのおびを持っていると、4倍だと気付かない
def test_quadruple_bonus():
    battle = make_battle("れいとうビーム", player="カイリュー")
    assert eval_rates(battle)[2] == pytest.approx(176 / 256, abs=0.04)
    battle.pokemon2.item = create_item(item_id_of("たつじんのおび"))
    assert eval_rates(battle, 200) == {0: 1.0}
    # タイプ一致（1.5倍）は戻して比べる
    battle = make_battle("れいとうビーム", player="カイリュー", ai="ユキメノコ")
    battle.pokemon1.current_status.current_hp = 9999  # 倒せる技の加点にならないように
    assert eval_rates(battle)[2] == pytest.approx(176 / 256, abs=0.04)


# てきおうりょくのタイプ一致は、2倍の相性を4倍だと思う
def test_adaptability_looks_quadruple():
    battle = make_battle("のしかかり", player="カビゴン", ai_ability="てきおうりょく")
    assert eval_rates(battle, 200) == {0: 1.0}
    battle = make_battle("10まんボルト", player="ギャラドス", ai="ライチュウ", ai_ability="てきおうりょく")
    battle.pokemon1.type2 = None
    battle.pokemon1.current_status.current_hp = 9999  # 倒せる技の加点にならないように
    assert eval_rates(battle)[2] == pytest.approx(176 / 256, abs=0.04)


# ダメージの見積もり：無効なら0、くさむすびは相手の重さで変わる、ウェザーボールは天候が変わってもノーマル・威力50のまま
def test_estimate_damage():
    battle = make_battle("のしかかり", "くさむすび", "ウェザーボール", player="ゲンガー")
    normal, grass_knot, weather_ball = battle.pokemon2.moves
    assert estimate_damage(battle, battle.pokemon2, battle.pokemon1, normal) == 0
    battle = make_battle("くさむすび", "ウェザーボール")
    me, foe = battle.pokemon2, battle.pokemon1
    heavy = estimate_damage(battle, me, foe, me.moves[0])
    foe.weight = 5
    assert estimate_damage(battle, me, foe, me.moves[0]) < heavy
    before = estimate_damage(battle, me, foe, me.moves[1])
    battle.weather = "sun"
    me.moves[1].prepare_for_use(battle, me, foe)
    assert estimate_damage(battle, me, foe, me.moves[1]) == before


# 見積もりは、急所無し・乱数最大の本当のダメージと同じになる（いのちのたま等の無いとき）
# カイリュー・リザードンは、片方のタイプに2倍・もう片方に半減になり、倍率を掛ける順番で結果が変わる
@pytest.mark.parametrize("player", ["カビゴン", "ギャラドス", "ドサイドン", "カイリュー", "リザードン"])
def test_estimate_matches_real_damage(player):
    battle = make_battle("のしかかり", "10まんボルト", "れいとうビーム", "かわらわり", player=player, ai="ライチュウ")
    me, foe = battle.pokemon2, battle.pokemon1
    for move in me.moves:
        damages = []
        for seed in range(200):
            damages.append(calculate_damage(me, foe, move, is_critical=False, battle=battle, rng=random.Random(seed)))
        assert estimate_damage(battle, me, foe, move) == max(damages)
