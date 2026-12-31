"""原作の相手トレーナーの思考（src/factory/trainer_ai.py）のテスト。

side 1 がプレイヤー、side 2 が相手トレーナー。ポケモンは test_battle.py の make() で、必要な技・特性だけを持たせて作る。
"""
import random
from collections import Counter

import pytest

from battlelogic.battle import Battle
from factory import trainer_ai
from factory.trainer_ai import INEFFECTIVE, SUPER_EFFECTIVE, choose_replacement, choose_switch, last_move_received
from move.movefactory import create_move
from test_battle import make, move_id_of
from trainer import Trainer


def make_battle(player, party):
    return Battle(Trainer([player]), Trainer(party), rng=random.Random(0))


# 相手トレーナーの場の個体が、行動した後にmove_nameを受けたことにする
def receive(battle, move_name):
    battle.record_move_event("move", battle.pokemon1, create_move(move_id_of(move_name)))
    battle.record_event("move_result", 1, {"charging": False})


# times回判定して、交代先ごとの回数を数える
def switch_rates(battle, times=6000):
    battle.rng = random.Random(0)
    counts = Counter(choose_switch(battle, battle.trainer2) for _ in range(times))
    return {index: count / times for index, count in counts.items()}


# ---- 相性の判定 ----

# 控えの技は、変化技でも「ばつぐん」になる。場の個体の変化技は「ばつぐん」にならないが、「効果なし」にはなる
def test_status_moves_and_effectiveness():
    grass = make("フシギバナ", ["まもる"])
    steel = make("ハガネール", ["まもる"])
    grass.type2 = None
    user = make("カビゴン", ["どくどく"])
    battle = make_battle(grass, [user])
    toxic = user.moves[0]
    assert trainer_ai._party_effectiveness(battle, toxic, user, grass) == {SUPER_EFFECTIVE}
    assert trainer_ai._field_effectiveness(battle, toxic, user, grass)[0] == set()
    assert trainer_ai._field_effectiveness(battle, toxic, user, steel)[0] == {INEFFECTIVE}


# じめん技は、はがね・ひこうの相手に「効果なし」かつ「ばつぐん」になる（原作の相性の数え方による思い込み）
def test_immunity_followed_by_weakness():
    skarmory = make("エアームド", ["まもる"])
    user = make("カビゴン", ["じしん", "10まんボルト", "かわらわり"])
    battle = make_battle(skarmory, [user])
    results = [trainer_ai._party_effectiveness(battle, move, user, skarmory) for move in user.moves]
    assert results == [{INEFFECTIVE, SUPER_EFFECTIVE}, {SUPER_EFFECTIVE}, set()]


# ---- 受けた技 ----

# 先に行動した個体が、その後に受けた技だけが残る
@pytest.mark.parametrize("ai_moves_first, expected", [(True, "かわらわり"), (False, None)])
def test_last_move_received_depends_on_turn_order(ai_moves_first, expected):
    player, ai = make("カビゴン", ["かわらわり"]), make("カビゴン", ["まもる"])
    ai.moves = [create_move(move_id_of("つるぎのまい"))]
    (ai if ai_moves_first else player).status.spd = 300
    battle = make_battle(player, [ai])
    battle.MAX_TURNS = 1
    battle.start_battle()
    received = last_move_received(battle, battle.trainer2)
    assert (received.name if received is not None else None) == expected


# 自分に使う技・溜め技の1ターン目は、受けた技にならない
@pytest.mark.parametrize("move_name", ["つるぎのまい", "あなをほる"])
def test_moves_not_received(move_name):
    player, ai = make("カビゴン", [move_name]), make("カビゴン", ["つるぎのまい"])
    ai.status.spd = 300
    battle = make_battle(player, [ai])
    battle.MAX_TURNS = 1
    battle.start_battle()
    assert last_move_received(battle, battle.trainer2) is None


# ---- 自分から交代する判定 ----

# 理由が無ければ交代しない。交代できる控えがいなければ判定しない
def test_no_reason_to_switch():
    battle = make_battle(make("カビゴン", ["のしかかり"]), [make("カビゴン", ["のしかかり"]), make("ゲンガー", ["シャドーボール"])])
    assert switch_rates(battle, 500) == {None: 1.0}
    battle.trainer2.party[1].current_status.current_hp = 0
    battle.pokemon2.current_status.perish_turns_remaining = 1
    assert choose_switch(battle, battle.trainer2) is None


# ほろびのうたで、このターンの終わりに倒れるときだけ、必ず交代する
@pytest.mark.parametrize("turns, expected", [(1, 1), (2, None), (0, None)])
def test_switch_before_perish_song(turns, expected):
    battle = make_battle(make("カビゴン", ["のしかかり"]), [make("カビゴン", ["のしかかり"]), make("カビゴン", ["のしかかり"])])
    battle.pokemon2.current_status.perish_turns_remaining = turns
    assert choose_switch(battle, battle.trainer2) == expected


# 攻撃技が2つ以上あり、どれも効果が無ければ、ばつぐんの技を持つ控えに交代する（2/3の判定を2回するので8/9）
def test_switch_when_all_attacks_are_ineffective():
    ghost = make("ゲンガー", ["シャドーボール"])
    active = make("カビゴン", ["のしかかり", "かわらわり", "あくび"])
    bench = make("カビゴン", ["シャドーボール"])
    rates = switch_rates(make_battle(ghost, [active, bench]))
    assert rates[1] == pytest.approx(8 / 9, abs=0.02)
    # 攻撃技が1つだけなら交代しない
    active.moves = active.moves[1:]
    assert switch_rates(make_battle(ghost, [active, bench]), 500) == {None: 1.0}


# ばつぐんの技が無くても、等倍の攻撃技を持つ控えには、1/2の判定を2回（3/4）で交代する
def test_switch_to_neutral_member():
    ghost = make("ゲンガー", ["シャドーボール"])
    party = [make("カビゴン", ["のしかかり", "かわらわり"]), make("カビゴン", ["かみなりパンチ"])]
    assert switch_rates(make_battle(ghost, party))[1] == pytest.approx(3 / 4, abs=0.02)


# ふゆうで当たらない技は「効果がある」と数えるので、じめん技しか無くても交代しない
def test_levitate_is_not_counted_as_ineffective():
    levitating = make("カビゴン", ["のしかかり"], ability="ふゆう")
    party = [make("カビゴン", ["じしん", "あなをほる"]), make("カビゴン", ["かわらわり"])]
    assert switch_rates(make_battle(levitating, party), 500) == {None: 1.0}


# 受けた技を吸収する特性の控えに、1/2で交代する。ばつぐんの技を持っていれば、判定するのは1/3だけ
def test_switch_to_absorb_ability():
    player = make("カビゴン", ["10まんボルト"])
    party = [make("カビゴン", ["のしかかり"]), make("カビゴン", ["のしかかり"], ability="ちくでん")]
    battle = make_battle(player, party)
    assert switch_rates(battle, 500) == {None: 1.0}
    receive(battle, "10まんボルト")
    assert switch_rates(battle)[1] == pytest.approx(1 / 2, abs=0.02)

    party[0].moves = [create_move(move_id_of("かわらわり"))]
    assert switch_rates(battle)[1] == pytest.approx(1 / 6, abs=0.02)


# しぜんかいふくの個体がねむっていて、HPが半分以上なら交代する（受けた技が無ければ7/8）
def test_switch_for_natural_cure():
    party = [make("カビゴン", ["のしかかり"], ability="しぜんかいふく"), make("カビゴン", ["のしかかり"])]
    battle = make_battle(make("カビゴン", ["のしかかり"]), party)
    party[0].current_status.status_condition = "sleep"
    assert switch_rates(battle)[1] == pytest.approx(7 / 8, abs=0.02)
    receive(battle, "のしかかり")
    assert switch_rates(battle)[1] == pytest.approx(1 / 2, abs=0.02)
    party[0].current_status.current_hp = party[0].status.hp // 2 - 1
    assert switch_rates(battle, 500) == {None: 1.0}


# 受けた技が効かない控えが、ばつぐんの技を持っていれば1/2、いまひとつになる控えなら1/3で交代する
@pytest.mark.parametrize("move_name, member, rate", [("のしかかり", "ヨノワール", 1 / 2), ("のしかかり", "ハガネール", 1 / 3)])
def test_switch_to_resisting_member(move_name, member, rate):
    party = [make("カビゴン", ["のしかかり"]), make(member, ["かわらわり"])]
    battle = make_battle(make("カビゴン", [move_name]), party)
    receive(battle, move_name)
    assert switch_rates(battle)[1] == pytest.approx(rate, abs=0.02)

    # 能力ランクの上昇が合計4以上なら交代しない（下がっている分は引かない）
    battle.stages2.atk, battle.stages2.spd, battle.stages2.defense = 2, 2, -6
    assert switch_rates(battle, 500) == {None: 1.0}
    battle.stages2.atk = 1
    assert None in switch_rates(battle, 500) and 1 in switch_rates(battle, 500)

    # 自分がばつぐんの技を持っていれば、1/10で見落としたときだけ交代する
    battle.stages2.atk = 0
    party[0].moves = [create_move(move_id_of("かわらわり"))]
    assert switch_rates(battle)[1] == pytest.approx(rate / 10, abs=0.015)


# 相手がありじごくなら、ひこうタイプで本当は交代できても交代しない
def test_arena_trap_stops_flying_types():
    party = [make("エアームド", ["のしかかり"]), make("カビゴン", ["のしかかり"])]
    battle = make_battle(make("カビゴン", ["のしかかり"], ability="ありじごく"), party)
    party[0].current_status.perish_turns_remaining = 1
    assert battle.can_switch_out(party[0])
    assert choose_switch(battle, battle.trainer2) is None


# ---- 倒された後の交代先 ----

def replacement(player, party):
    battle = make_battle(player, party)
    battle.pokemon2.current_status.current_hp = 0
    return choose_replacement(battle, battle.trainer2, battle.trainer2.find_switch_candidates())


# タイプの相性が良く、ばつぐんの技を持つ控えを選ぶ。技を持たなければ次に相性の良い控えを見る
def test_replacement_prefers_type_matchup_with_super_effective_move():
    player = make("カビゴン", ["のしかかり"])
    fainted = make("カビゴン", ["のしかかり"])
    neutral = make("ギャラドス", ["かわらわり"])
    fighting = make("カイリキー", ["かわらわり"])
    assert replacement(player, [fainted, neutral, fighting]) == 2
    fighting.moves = [create_move(move_id_of("じしん"))]
    assert replacement(player, [fainted, neutral, fighting]) == 1


# タイプ1・タイプ2とも4倍になる控えは、320点が1バイトに収まらず64点になるので、等倍（80点）の控えに負ける
def test_replacement_score_overflow():
    player = make("バンギラス", ["のしかかり"])
    fainted = make("カビゴン", ["のしかかり"])
    fighting = make("カイリキー", ["かわらわり"])
    normal = make("カビゴン", ["かわらわり"])
    normal.type1 = trainer_ai.resolve_type_id("でんき")
    normal.type2 = None
    assert replacement(player, [fainted, fighting, normal]) == 2
    assert replacement(player, [fainted, fighting]) == 1


# ばつぐんの技が無ければ、技のダメージで選ぶ。ダメージは控えではなく、倒れた個体が技を出したものとして計算する
def test_replacement_by_damage_uses_fainted_pokemon():
    player = make("カビゴン", ["のしかかり"], level=100)
    fainted = make("カビゴン", ["のしかかり"], level=20)
    weak = make("カイリキー", ["のしかかり"], level=20)
    strong = make("カビゴン", ["すてみタックル"], level=20)
    assert replacement(player, [fainted, weak, strong]) == 2

    battle = make_battle(player, [fainted, weak, strong])
    move = weak.moves[0]
    from_fainted = trainer_ai._score_move_damage(battle, fainted, player, move)
    fainted.status.atk *= 2
    assert trainer_ai._score_move_damage(battle, fainted, player, move) > from_fainted


# 変化技だけの控えにも、式の最後の+2の分の点数が付く。効果が無い技は0点
def test_status_and_immune_move_scores():
    ghost, user = make("ヨノワール", ["のしかかり"]), make("カビゴン", ["つるぎのまい", "のしかかり", "めいそう"])
    battle = make_battle(ghost, [user])
    scores = [trainer_ai._score_move_damage(battle, user, ghost, move) for move in user.moves]
    # つるぎのまいはノーマルタイプなので、ゴーストには効果なし。めいそうは等倍のエスパー
    assert scores == [0, 0, 2]


# どの控えにも点数が付かなければ、手持ちの順で最初の控えを出す
def test_replacement_falls_back_to_party_order():
    ghost = make("ヨノワール", ["のしかかり"])
    party = [make("カビゴン", ["のしかかり"]), make("カビゴン", ["のしかかり"]), make("カビゴン", ["のしかかり"])]
    assert replacement(ghost, party) == 1
    party[1].current_status.current_hp = 0
    assert replacement(ghost, party) == 2


# 経過を記録しない対戦では、受けた技が分からないので使えない
def test_needs_events():
    trainer = Trainer([make("カビゴン", ["のしかかり"]), make("カビゴン", ["のしかかり"])])
    battle = Battle(Trainer([make("カビゴン", ["のしかかり"])]), trainer, rng=random.Random(0), record_events=False)
    with pytest.raises(ValueError):
        choose_switch(battle, trainer)
