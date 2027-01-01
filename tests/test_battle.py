"""対戦エンジンの既知のバグ（README「既知のバグ」「本編と違う箇所」）を直したときの再現テスト。

ポケモンは make() で作り、技・特性・持ち物をテストごとに必要なものだけにして、他の効果が混ざらないようにする。
"""
import random

import pytest

from ability.abilityfactory import create_ability
from ability.base_ability import NO_ABILITY
from battlelogic import battle as battle_module
from battlelogic import damage as damage_module
from battlelogic.battle import Battle
from battlelogic.damage import calculate_damage, get_weather_power_multiplier
from battlelogic.type_chart import get_multiplier, resolve_type_id, sort_by_chart_order
from factory.battle_runner import OpponentKnowledge
from item.itemfactory import create_item
from move.movefactory import create_move
from pokemon import Pokemon
from readpokemondata import load_ability_data, load_item_data, load_move_data, load_pokemon_data
from trainer import Trainer

TYPE_ID_FLYING = 9
TYPE_ID_STEEL = 16


def pokemon_id_of(name):
    return next(i for i, entry in enumerate(load_pokemon_data()) if entry["name"] == name)


def move_id_of(name):
    return next(int(i) for i, data in load_move_data().items() if data["name"] == name)


def item_id_of(name):
    return next(int(i) for i, item_name in load_item_data().items() if item_name == name)


def ability_id_of(name):
    return next(int(i) for i, ability_name in load_ability_data().items() if ability_name == name)


# 種族名・技名のリストからポケモンを作る。特性は指定しなければ「特性なし」、持ち物は指定しなければ持たない
def make(name, moves, ability=None, item=None, level=50):
    pokemon = Pokemon(pokemon_id_of(name), 0, level=level, iv=31, rng=random.Random(0))
    pokemon.moves = [create_move(move_id_of(move_name)) for move_name in moves]
    pokemon.ability = create_ability(ability_id_of(ability)) if ability is not None else NO_ABILITY
    pokemon.item = create_item(item_id_of(item)) if item is not None else None
    return pokemon


# 1ターンだけ進める
def play_one_turn(battle):
    battle.MAX_TURNS = 1
    battle.start_battle()


# ---- 対戦の進行 ----

# 先攻の攻撃で後攻が瀕死になっても、そのターンのターン終了時の処理（どく・天候ダメージ・天候の残りターン）が行われる。
# 瀕死になった個体の代わりはターン終了時の処理の後に出るので、交代してきた個体は天候ダメージを受けない
def test_end_of_turn_runs_when_second_mover_faints():
    attacker = make("ジュカイン", ["だましうち"])
    attacker.current_status.status_condition = "poison"
    fainting = make("ハガネール", ["だましうち"])
    fainting.current_status.current_hp = 1
    replacement = make("カビゴン", ["だましうち"])
    battle = Battle(Trainer([attacker]), Trainer([fainting, replacement]))
    battle.weather = "sandstorm"
    battle.weather_turns_remaining = 3

    play_one_turn(battle)

    max_hp = attacker.status.hp
    assert attacker.current_status.current_hp == max_hp - max_hp // 8 - max_hp // 16
    assert battle.weather_turns_remaining == 2
    assert battle.pokemon2 is replacement
    assert replacement.current_status.current_hp == replacement.status.hp


# 先攻がいのちのたまの反動で瀕死になっても、代わりの個体はターン終了時まで出てこないので、
# 後攻の技は対象がいなくて失敗する（交代してきた個体に当たらない）
def test_replacement_is_not_hit_after_self_faint():
    attacker = make("ジュカイン", ["だましうち"], item="いのちのたま")
    attacker.current_status.current_hp = 1
    replacement = make("カビゴン", ["だましうち"])
    defender = make("ハガネール", ["だましうち"])
    battle = Battle(Trainer([attacker, replacement]), Trainer([defender]))

    play_one_turn(battle)

    assert attacker.current_status.current_hp == 0
    assert battle.pokemon1 is replacement
    assert replacement.current_status.current_hp == replacement.status.hp


# おいうちで瀕死になった個体は交代せず、代わりはターン終了時に出る
def test_pursuit_faint_defers_replacement():
    switcher = make("ムウマージ", ["だましうち"])
    switcher.current_status.current_hp = 1
    bench = make("カビゴン", ["だましうち"])
    pursuer = make("ハガネール", [load_move_data()[str(move_id)]["name"] for move_id in [_pursuit_id()]])
    trainer1 = Trainer([switcher, bench], switch_policy=lambda battle, trainer: 1)
    battle = Battle(trainer1, Trainer([pursuer]))

    play_one_turn(battle)

    assert switcher.current_status.current_hp == 0
    assert battle.pokemon1 is bench


def _pursuit_id():
    return move_id_of("おいうち")


# たいねつのやけどダメージは最大HPの1/32だけ（通常の1/16が重ねて掛からない）
def test_heatproof_burn_damage_is_not_doubled():
    bronzong = make("ドータクン", ["だましうち"], ability="たいねつ")
    battle = Battle(bronzong, make("カビゴン", ["だましうち"]))
    bronzong.current_status.status_condition = "burn"

    battle.apply_end_of_turn_status_damage()

    assert bronzong.status.hp - bronzong.current_status.current_hp == bronzong.status.hp // 32


# ねむりで行動できないターン数は1〜4（第4世代）
def test_sleep_turns_are_one_to_four():
    random.seed(0)
    seen = set()
    for _ in range(200):
        target = make("カビゴン", ["だましうち"])
        battle = Battle(make("ハガネール", ["だましうち"]), target)
        battle.try_apply_status(target, "sleep", 1.0)
        seen.add(target.current_status.sleep_turns_remaining)
    assert seen == {1, 2, 3, 4}


# まもるの連続成功率は1/2ずつ下がり、1/8で下げ止まる
@pytest.mark.parametrize("stall_count, roll, succeeds", [
    (1, 0.49, True), (1, 0.51, False),
    (2, 0.24, True), (2, 0.26, False),
    (5, 0.12, True), (5, 0.13, False),
])
def test_protect_success_chance(monkeypatch, stall_count, roll, succeeds):
    user = make("カビゴン", ["まもる"])
    battle = Battle(user, make("ハガネール", ["だましうち"]))
    user.current_status.protect_stall_counter = stall_count
    monkeypatch.setattr(battle_module.random, "random", lambda: roll)
    battle.perform_protect(user)
    assert user.current_status.is_protected is succeeds


# 一撃必殺技の命中率は「30＋レベル差」で、ランク補正を受けず、相手の方がレベルが高いと必ず失敗する
def test_ohko_accuracy_uses_level_difference():
    attacker = make("ハガネール", ["じわれ"], level=60)
    defender = make("カビゴン", ["だましうち"], level=50)
    battle = Battle(attacker, defender)
    fissure = attacker.moves[0]
    assert battle.get_effective_hitrate(fissure, attacker, defender) == 40
    battle.stages1.accuracy = -6
    battle.stages2.evasion = 6
    assert battle.get_effective_hitrate(fissure, attacker, defender) == 40


def test_ohko_fails_against_higher_level(monkeypatch):
    attacker = make("ハガネール", ["じわれ"], ability="ノーガード", level=50)
    defender = make("カビゴン", ["だましうち"], level=51)
    battle = Battle(attacker, defender)
    result = battle.use_move(attacker, defender, attacker.moves[0])
    assert not result["hit"]
    assert defender.current_status.current_hp == defender.status.hp


# こおり状態の相手は、ほのお技を受けると解ける
def test_fire_move_thaws_target(monkeypatch):
    attacker = make("ゴウカザル", ["かえんほうしゃ"])
    defender = make("カビゴン", ["だましうち"])
    battle = Battle(attacker, defender)
    defender.current_status.status_condition = "freeze"
    monkeypatch.setattr(battle_module.random, "random", lambda: 0.99)  # やけどの追加効果を出さない
    battle.use_move(attacker, defender, attacker.moves[0])
    assert defender.current_status.status_condition is None


# にほんばれの間はこおり状態にならない
def test_no_freeze_in_sun():
    target = make("カビゴン", ["だましうち"])
    battle = Battle(make("ハガネール", ["だましうち"]), target)
    battle.weather = "sun"
    assert not battle.try_apply_status(target, "freeze", 1.0)
    assert target.current_status.status_condition is None


# フレアドライブはこおり状態でも使え、自分のこおりが解ける
def test_flare_blitz_thaws_user(monkeypatch):
    user = make("ゴウカザル", ["フレアドライブ"])
    battle = Battle(user, make("カビゴン", ["だましうち"]))
    user.current_status.status_condition = "freeze"
    monkeypatch.setattr(battle_module.random, "random", lambda: 0.99)  # 自然には解けない
    assert battle.can_act(user, user.moves[0])
    assert user.current_status.status_condition is None


# ソーラービームの威力は、雨・すなあらし・あられで半分になる
@pytest.mark.parametrize("weather, multiplier", [
    (None, 1.0), ("sun", 1.0), ("rain", 0.5), ("sandstorm", 0.5), ("hail", 0.5),
])
def test_solar_beam_weather_power(weather, multiplier):
    assert get_weather_power_multiplier(create_move(move_id_of("ソーラービーム")), weather) == multiplier


# そらをとぶ・ダイビング・あなをほるの最中に当たる技と、威力が2倍になる技
@pytest.mark.parametrize("move_name, charging_name, doubled", [
    ("かみなり", "そらをとぶ", False),
    ("たつまき", "そらをとぶ", True),
    ("うずしお", "ダイビング", True),
    ("じわれ", "あなをほる", False),
])
def test_moves_hitting_charging_target(move_name, charging_name, doubled):
    move = create_move(move_id_of(move_name))
    defender = make("カビゴン", ["だましうち"])
    battle = Battle(make("ハガネール", ["だましうち"]), defender)
    defender.current_status.charging_move = create_move(move_id_of(charging_name))
    defender.current_status.is_invulnerable = True
    assert battle.hits_charging_target(move, defender)
    if not move.is_ohko:
        assert move.get_power(battle, None, defender) == move.power * (2 if doubled else 1)


# ---- 技のデータ ----

def test_shock_wave_has_no_paralysis():
    move = create_move(move_id_of("でんげきは"))
    assert move.effects == []
    assert move.hitrate == 0


def test_volt_tackle_paralysis():
    assert ("status", "target", "paralysis", 0.1) in create_move(move_id_of("ボルテッカー")).effects


def test_blaze_kick_high_crit():
    assert create_move(move_id_of("ブレイズキック")).high_crit


@pytest.mark.parametrize("move_name, priority", [
    ("こらえる", 3), ("しんそく", 1), ("こおりのつぶて", 1), ("ふいうち", 1), ("だましうち", 0),
])
def test_priorities(move_name, priority):
    assert create_move(move_id_of(move_name)).priority == priority


@pytest.mark.parametrize("move_name, contact", [
    ("こおりのつぶて", False), ("くさむすび", True), ("しぼりとる", True), ("にぎりつぶす", True),
])
def test_contact(move_name, contact):
    assert create_move(move_id_of(move_name)).makes_contact is contact


# はねやすめを使ったターンの間はひこうタイプが無くなり、ターンの終わりに戻る。HPが満タンなら失敗する
def test_roost_removes_flying_type_for_the_turn():
    skarmory = make("エアームド", ["はねやすめ"])
    battle = Battle(skarmory, make("カビゴン", ["だましうち"]))
    skarmory.current_status.current_hp = 1

    battle.use_move(skarmory, battle.pokemon2, skarmory.moves[0])
    assert (skarmory.type1, skarmory.type2) == (TYPE_ID_STEEL, None)
    assert skarmory.current_status.current_hp == 1 + skarmory.status.hp // 2

    battle.process_end_of_turn()
    assert (skarmory.type1, skarmory.type2) == (TYPE_ID_STEEL, TYPE_ID_FLYING)

    skarmory.current_status.current_hp = skarmory.status.hp
    battle.use_move(skarmory, battle.pokemon2, skarmory.moves[0])
    assert TYPE_ID_FLYING in (skarmory.type1, skarmory.type2)


# じこさいせい・タマゴうみ等の回復技は、HPが満タンなら失敗する（減っていれば最大HPの1/2を回復する）
@pytest.mark.parametrize("name, move_name", [
    ("スターミー", "じこさいせい"), ("ハピナス", "タマゴうみ"), ("フシギバナ", "こうごうせい"),
    ("ムクホーク", "はねやすめ"),
])
def test_heal_move_fails_at_full_hp(name, move_name):
    user = make(name, [move_name])
    battle = Battle(user, make("カビゴン", ["だましうち"]))

    assert not user.moves[0].try_execute(battle, user, battle.pokemon2)
    result = battle.use_move(user, battle.pokemon2, user.moves[0])
    assert not result["hit"]
    assert user.current_status.current_hp == user.status.hp

    user.current_status.current_hp = 1
    assert user.moves[0].try_execute(battle, user, battle.pokemon2)
    battle.use_move(user, battle.pokemon2, user.moves[0])
    assert user.current_status.current_hp == 1 + user.status.hp // 2


# くさむすびの威力は相手の体重で決まる
@pytest.mark.parametrize("name, power", [("ムウマージ", 20), ("ライチュウ", 60), ("カビゴン", 120), ("ジュゴン", 100)])
def test_grass_knot_power_by_weight(name, power):
    assert create_move(move_id_of("くさむすび")).get_power(None, None, make(name, ["だましうち"])) == power


# ---- 本編と違っていた技 ----

# ふいうち: 相手が攻撃技を選んでいて、まだ行動していなければ成功する
@pytest.mark.parametrize("selected, has_moved, succeeds", [
    ("だましうち", False, True),
    ("まもる", False, False),
    (None, False, False),
    ("だましうち", True, False),
])
def test_sucker_punch_conditions(selected, has_moved, succeeds):
    attacker = make("アブソル", ["ふいうち"])
    defender = make("カビゴン", ["だましうち", "まもる"])
    battle = Battle(attacker, defender)
    defender.current_status.selected_move_this_turn = (
        next(m for m in defender.moves if m.name == selected) if selected is not None else None)
    defender.current_status.has_moved_this_turn = has_moved
    result = battle.use_move(attacker, defender, attacker.moves[0])
    assert result["hit"] is succeeds


# ねこだまし: 場に出た最初のターンにひるみ等で行動できなかった場合も、最初の行動の機会は終わった扱いで、次のターンは失敗する
def test_fake_out_fails_after_missing_first_turn():
    fast = make("マニューラ", ["ねこだまし"], level=100)
    slow = make("カビゴン", ["ねこだまし"], level=100)
    battle = Battle(fast, slow, rng=random.Random(0))
    battle.MAX_TURNS = 2
    battle.start_battle()
    results = [(event.turn, event.side, event.data["hit"]) for event in battle.events if event.kind == "move_result"]
    cant_moves = [(event.turn, event.side) for event in battle.events if event.kind == "cant_move"]
    # 1ターン目: 速い側だけ成功し、遅い側はひるんで動けない。2ターン目: 両者とも失敗する
    assert results == [(1, 1, True), (2, 1, False), (2, 2, False)]
    assert cant_moves == [(1, 2)]


# がむしゃら: 相手の残りHPを自分の残りHPと同じにする。自分の方がHPが多ければ失敗し、ゴーストタイプには当たらない
def test_endeavor():
    attacker = make("カビゴン", ["がむしゃら"])
    defender = make("ハガネール", ["だましうち"])
    battle = Battle(attacker, defender)
    attacker.current_status.current_hp = 10
    battle.use_move(attacker, defender, attacker.moves[0])
    assert defender.current_status.current_hp == 10

    attacker.current_status.current_hp = 50
    result = battle.use_move(attacker, defender, attacker.moves[0])
    assert not result["hit"]
    assert defender.current_status.current_hp == 10

    ghost = make("ムウマージ", ["だましうち"])
    battle = Battle(attacker, ghost)
    attacker.current_status.current_hp = 1
    battle.use_move(attacker, ghost, attacker.moves[0])
    assert ghost.current_status.current_hp == ghost.status.hp


# ---- 細かいもの ----

# ダメージは第4世代の式の順番どおりに、補正のたびに切り捨てる
def test_damage_formula_rounding(monkeypatch):
    attacker = make("ゴウカザル", ["かえんほうしゃ"])
    defender = make("ハガネール", ["だましうち"])
    move = attacker.moves[0]
    monkeypatch.setattr(damage_module.random, "randint", lambda low, high: 100)
    damage = calculate_damage(attacker, defender, move, weather="sun", is_critical=False)

    expected = (2 * 50 // 5 + 2) * move.power * attacker.status.spatk // 50 // defender.status.spdef
    expected = int(expected * 1.5) + 2  # 晴れ
    expected = int(expected * 1.5)  # タイプ一致
    expected = int(int(expected * 2) * 1)  # はがね×2、じめん×1
    assert damage == expected


# 瀕死の相手には状態異常・能力ランクの変化・ひるみが付かない
def test_no_effects_on_fainted_target():
    target = make("カビゴン", ["だましうち"])
    source = make("ハガネール", ["だましうち"])
    battle = Battle(source, target)
    target.current_status.current_hp = 0
    assert not battle.try_apply_status(target, "paralysis", 1.0, source=source)
    assert not battle.try_apply_stat_change(target, "atk", -1, 1.0, source=source)
    assert not battle.try_apply_flinch(target, 1.0, source=source)
    assert target.current_status.status_condition is None


# ---- げきりん・あばれる ----

# 外れた・まもるで防がれた・タイプで無効にされた場合は、その時点でこんらんせずに固定が解ける
@pytest.mark.parametrize("disruption", ["miss", "protect", "immune"])
def test_rampage_ends_when_disrupted(monkeypatch, disruption):
    user = make("カイリュー", ["あばれる"])
    target = make("ゲンガー", ["だましうち"], level=100)
    battle = Battle(user, target)
    move = user.moves[0]
    # 1ターン目は当てて固定させる（ゴーストタイプにノーマル技を当てるため、みやぶる状態にしておく）
    target.current_status.is_identified = True
    battle.use_move(user, target, move)
    assert user.current_status.rampage_move is move
    assert user.current_status.rampage_turns_remaining >= 1
    target.current_status.current_hp = target.status.hp

    if disruption == "miss":
        monkeypatch.setattr(battle_module, "check_hit", lambda hitrate, rng: False)
    elif disruption == "protect":
        target.current_status.is_protected = True
    else:
        target.current_status.is_identified = False
    result = battle.use_move(user, target, move)
    assert not result["hit"]
    assert user.current_status.rampage_move is None
    assert user.current_status.rampage_turns_remaining == 0
    assert user.current_status.confusion_turns_remaining == 0


# 当たり続ければ、最後のターンを終えたところで固定が解けてこんらんする
def test_rampage_confuses_after_last_turn():
    user = make("カイリュー", ["げきりん"])
    target = make("カビゴン", ["だましうち"], level=100)
    battle = Battle(user, target, rng=random.Random(0))
    move = user.moves[0]
    battle.use_move(user, target, move)
    turns = user.current_status.rampage_turns_remaining
    for _ in range(turns):
        target.current_status.current_hp = target.status.hp
        battle.use_move(user, target, move)
    assert user.current_status.rampage_move is None
    assert user.current_status.confusion_turns_remaining > 0


# ---- みらいよち ----

# みらいよちを使ってから攻撃が来るターン終了時まで進める（命中判定は必ず当たるようにする）
def run_future_sight(monkeypatch, battle, user, target):
    monkeypatch.setattr(battle_module, "check_hit", lambda hitrate, rng: True)
    battle.use_move(user, target, user.moves[0])
    trainer = battle.get_trainer(target)
    damage = trainer.future_sight_damage
    for _ in range(battle_module.FUTURE_SIGHT_DELAY):
        battle.apply_future_sight()
    return damage


# 第4世代では、まもるで防げない（使ったターン・攻撃が来るターンのどちらに守っていても当たる）
def test_future_sight_ignores_protect(monkeypatch):
    user = make("フーディン", ["みらいよち"])
    target = make("カビゴン", ["だましうち"])
    battle = Battle(user, target, rng=random.Random(0))
    target.current_status.is_protected = True
    damage = run_future_sight(monkeypatch, battle, user, target)
    assert damage > 0
    assert target.current_status.current_hp == target.status.hp - damage


# 第4世代では、身代わりは無視しない。身代わりが受け、身代わりの残りHPを超えた分は本体に届かない
@pytest.mark.parametrize("substitute_hp", [1, 9999])
def test_future_sight_hits_substitute(monkeypatch, substitute_hp):
    user = make("フーディン", ["みらいよち"])
    target = make("カビゴン", ["だましうち"], item="きあいのタスキ")
    battle = Battle(user, target, rng=random.Random(0))
    target.current_status.substitute_hp = substitute_hp
    damage = run_future_sight(monkeypatch, battle, user, target)
    assert target.current_status.current_hp == target.status.hp
    assert target.current_status.substitute_hp == max(0, substitute_hp - damage)
    assert target.item is not None


# 第4世代では、ねんちゃくはむしくい・ついばむを防げない（防ぐのは第5世代から）。
# きのみは奪われ、使った側がその効果（オボンのみなら最大HPの1/4回復）を得る
@pytest.mark.parametrize("move_name", ["むしくい", "ついばむ"])
def test_sticky_hold_does_not_prevent_bug_bite(move_name):
    user = make("ムクホーク", [move_name])
    target = make("カビゴン", ["だましうち"], ability="ねんちゃく", item="オボンのみ")
    battle = Battle(user, target, rng=random.Random(0))
    user.current_status.current_hp = 1

    battle.perform_eat_berry(user, target)
    assert target.item is None
    assert user.current_status.current_hp == 1 + user.status.hp // 4
    assert not [event for event in battle.events if event.kind == "ability"]


# ---- ものまね・へんしん ----

# ものまねで写した技は、交代して手持ちに戻ると元のものまねに戻る（ものまねを使って減ったPPもそのまま）
def test_mimic_reverts_on_switch_out():
    mimicker = make("バリヤード", ["サイコキネシス", "ものまね"])
    bench = make("カビゴン", ["のしかかり"])
    target = make("カビゴン", ["じしん"])
    battle = Battle(Trainer([mimicker, bench]), Trainer([target]), rng=random.Random(0))
    target.current_status.last_move_used_id = move_id_of("じしん")
    original_moves = list(mimicker.moves)
    mimic_move = mimicker.moves[1]

    battle.execute_move_action(mimicker, mimic_move)
    assert mimicker.moves[1].id == move_id_of("じしん")

    battle.switch_in(battle.trainer1, 1)
    assert mimicker.moves == original_moves
    assert mimicker.moves[1] is mimic_move
    assert mimic_move.current_pp == mimic_move.pp - 1
    assert mimicker.current_status.moves_before_copy is None


# へんしんで変身した姿（タイプ・特性・実数値・技構成）は、交代して手持ちに戻ると元に戻る
def test_transform_reverts_on_switch_out():
    transformer = make("バリヤード", ["つるぎのまい"], ability="ぼうおん")
    # へんしんを使うセットは無いので、効果だけを付けた技で代用する
    transformer.moves[0].effects = [("transform",)]
    bench = make("カビゴン", ["のしかかり"])
    target = make("カビゴン", ["じしん", "のしかかり"], ability="めんえき")
    battle = Battle(Trainer([transformer, bench]), Trainer([target]), rng=random.Random(0))
    original = (transformer.type1, transformer.type2, transformer.ability, transformer.status, list(transformer.moves))

    battle.execute_move_action(transformer, transformer.moves[0])
    assert transformer.ability.id == ability_id_of("めんえき")
    assert [move.id for move in transformer.moves] == [move_id_of("じしん"), move_id_of("のしかかり")]

    battle.switch_in(battle.trainer1, 1)
    assert (transformer.type1, transformer.type2, transformer.ability, transformer.status,
            transformer.moves) == original
    assert transformer.current_status.form_before_transform is None


# パワートリックで攻撃と防御を入れ替えてから変身・変身してからパワートリックを使った場合も、
# 交代すると入れ替える前の元の実数値に戻る
@pytest.mark.parametrize("power_trick_before_transform", [True, False])
def test_transform_with_power_trick_reverts_to_original_stats(power_trick_before_transform):
    transformer = make("バリヤード", ["サイコキネシス"])
    bench = make("カビゴン", ["のしかかり"])
    target = make("カビゴン", ["じしん"])
    battle = Battle(Trainer([transformer, bench]), Trainer([target]), rng=random.Random(0))
    original_atk, original_def = transformer.status.atk, transformer.status.defense

    if power_trick_before_transform:
        battle.perform_power_trick(transformer)
    battle.perform_transform(transformer, target)
    if not power_trick_before_transform:
        battle.perform_power_trick(transformer)

    battle.switch_in(battle.trainer1, 1)
    assert (transformer.status.atk, transformer.status.defense) == (original_atk, original_def)
    assert not transformer.current_status.is_power_trick_active


# ---- Issueに登録したバグ（54・49・50・55・56・52）の再現テスト ----

# しねんのずつきのひるみ率は20%
def test_zen_headbutt_flinch_chance():
    assert create_move(move_id_of("しねんのずつき")).effects == [("flinch", "target", 0.2)]


# 溜め中にねむり等で動けなかったら、溜めは中断され、隠れていた個体は姿を現す
def test_charge_is_cancelled_when_unable_to_act():
    user = make("ダグトリオ", ["あなをほる"])
    battle = Battle(user, make("カビゴン", ["つるぎのまい"]), rng=random.Random(0))
    play_one_turn(battle)
    assert user.current_status.is_invulnerable

    user.current_status.status_condition = "sleep"
    user.current_status.sleep_turns_remaining = 3
    play_one_turn(battle)
    assert user.current_status.charging_move is None
    assert not user.current_status.is_invulnerable


# 場を退くと、溜め・回避・反動硬直・直前に使った技・受けた技の記録が消える
def test_switching_out_clears_charge_recharge_and_last_move():
    user = make("ダグトリオ", ["あなをほる"])
    trainer = Trainer([user, make("カビゴン", ["つるぎのまい"])])
    battle = Battle(trainer, make("カビゴン", ["つるぎのまい"]), rng=random.Random(0))
    play_one_turn(battle)
    status = user.current_status
    status.must_recharge = True
    status.last_move_used_type = "ノーマル"
    assert status.last_move_used_id is not None

    battle.switch_in(trainer, 1)
    battle.switch_in(trainer, 0)
    assert status.charging_move is None
    assert not status.is_invulnerable
    assert not status.must_recharge
    assert status.last_move_used_id is None
    assert status.last_move_used_type is None


# きあいのタスキは、満タンで受けた複数回攻撃を最後まで耐えてから消費する。満タンでなければ耐えない
@pytest.mark.parametrize("missing_hp, survives", [(0, True), (1, False)])
def test_focus_sash_lasts_through_multi_hit(monkeypatch, missing_hp, survives):
    monkeypatch.setattr(battle_module, "check_hit", lambda hitrate, rng: True)
    user = make("カイロス", ["ダブルアタック"])
    user.status.atk = 9999
    target = make("フーディン", ["つるぎのまい"], item="きあいのタスキ")
    target.current_status.current_hp -= missing_hp
    battle = Battle(user, target, rng=random.Random(0))

    result = battle.use_move(user, target, user.moves[0])
    assert result["hit_count"] == (2 if survives else 1)
    assert target.current_status.current_hp == (1 if survives else 0)
    assert (target.item is None) is survives


# おうじゃのしるし・するどいキバは、決まった技にだけひるみ効果を付ける
@pytest.mark.parametrize("item", ["おうじゃのしるし", "するどいキバ"])
@pytest.mark.parametrize("move_name, can_flinch", [
    ("じしん", True), ("なみのり", True), ("インファイト", True), ("はどうだん", True),
    ("サイコキネシス", False), ("10まんボルト", False), ("れいとうビーム", False), ("のしかかり", False),
])
def test_flinch_item_only_affects_listed_moves(monkeypatch, item, move_name, can_flinch):
    monkeypatch.setattr("item.attack.FLINCH_ITEM_CHANCE", 1.0)
    monkeypatch.setattr(battle_module, "check_hit", lambda hitrate, rng: True)
    user = make("カビゴン", [move_name], item=item)
    target = make("ハガネール", ["つるぎのまい"], level=100)
    target.type1, target.type2 = 0, None
    battle = Battle(user, target, rng=random.Random(0))
    battle.use_move(user, target, user.moves[0])
    assert target.current_status.is_flinched is can_flinch


# たべのこしの回復は、どくのダメージより先
def test_leftovers_heals_before_poison_damage():
    holder = make("カビゴン", ["つるぎのまい"], item="たべのこし")
    max_hp = holder.status.hp
    holder.current_status.current_hp = max_hp // 8
    holder.current_status.status_condition = "poison"
    battle = Battle(holder, make("カビゴン", ["つるぎのまい"]), rng=random.Random(0))
    battle.process_end_of_turn()
    assert holder.current_status.current_hp == max_hp // 8 + max_hp // 16 - max_hp // 8


# 天候は先に残りターンを減らすので、終わるターンにはダメージも天候による回復も無い
def test_no_weather_damage_on_final_turn():
    target = make("カビゴン", ["つるぎのまい"])
    battle = Battle(target, make("カビゴン", ["つるぎのまい"]), rng=random.Random(0))
    battle.weather = "sandstorm"
    battle.weather_turns_remaining = 2
    battle.process_end_of_turn()
    hp = target.current_status.current_hp
    assert hp == target.status.hp - target.status.hp // 16
    battle.process_end_of_turn()
    assert battle.weather is None
    assert target.current_status.current_hp == hp


# ターン終了時の処理は素早い側から行う（トリックルーム中は遅い側から）
@pytest.mark.parametrize("trick_room_turns, expected", [
    (0, ["ダグトリオ", "カビゴン"]), (3, ["カビゴン", "ダグトリオ"]),
])
def test_end_of_turn_goes_in_speed_order(monkeypatch, trick_room_turns, expected):
    slow = make("カビゴン", ["つるぎのまい"])
    fast = make("ダグトリオ", ["つるぎのまい"])
    battle = Battle(slow, fast, rng=random.Random(0))
    battle.trick_room_turns_remaining = trick_room_turns
    for pokemon in (slow, fast):
        pokemon.current_status.status_condition = "poison"
    order = []
    monkeypatch.setattr(battle, "apply_indirect_damage", lambda pokemon, damage: order.append(pokemon.name))
    battle.process_end_of_turn()
    assert order == expected


# みらいよちは、どく等のダメージより後に当たる
def test_future_sight_hits_after_status_damage(monkeypatch):
    monkeypatch.setattr(battle_module, "check_hit", lambda hitrate, rng: True)
    target = make("カビゴン", ["つるぎのまい"], item="オボンのみ")
    max_hp = target.status.hp
    target.current_status.current_hp = max_hp // 2 + 1
    target.current_status.status_condition = "poison"
    battle = Battle(make("フーディン", ["つるぎのまい"]), target, rng=random.Random(0))
    battle.trainer2.future_sight_turns_remaining = 1
    battle.trainer2.future_sight_damage = max_hp // 2 + 1
    battle.trainer2.future_sight_hitrate = 100
    battle.process_end_of_turn()
    # どくでHPが1/2以下になってオボンのみで回復してから、みらいよちを受けるので倒れない
    assert target.current_status.current_hp == max_hp // 4 - max_hp // 8


# ---- Issueに登録したバグ（53・51・57・58・48）の再現テスト ----

# じたばた・きしかいせいの威力は、残りHP×64÷最大HP（切り捨て）で決まる（最大HP271での境目）
@pytest.mark.parametrize("current_hp, power", [
    (1, 200), (8, 200), (9, 150), (25, 150), (26, 100), (55, 100), (56, 80), (93, 80),
    (94, 40), (182, 40), (183, 20), (271, 20),
])
def test_hp_based_power_thresholds(current_hp, power):
    user = make("カビゴン", ["じたばた"])
    user.status.hp = 271
    user.current_status.current_hp = current_hp
    assert damage_module.get_hp_based_power(user) == power


# 壁は、同じ壁が効果中なら張り直せない（もう片方の壁は張れる）。効果が切れれば張り直せる
@pytest.mark.parametrize("move_name, attribute, other_name, other_attribute", [
    ("リフレクター", "reflect_turns_remaining", "ひかりのかべ", "light_screen_turns_remaining"),
    ("ひかりのかべ", "light_screen_turns_remaining", "リフレクター", "reflect_turns_remaining"),
])
def test_screen_fails_while_active(move_name, attribute, other_name, other_attribute):
    user = make("バリヤード", [move_name, other_name])
    target = make("カビゴン", ["つるぎのまい"])
    battle = Battle(user, target, rng=random.Random(0))
    setattr(battle.trainer1, attribute, 2)

    battle.use_move(user, target, user.moves[0])
    battle.use_move(user, target, user.moves[1])
    assert getattr(battle.trainer1, attribute) == 2
    assert getattr(battle.trainer1, other_attribute) == 5

    setattr(battle.trainer1, attribute, 0)
    battle.use_move(user, target, user.moves[0])
    assert getattr(battle.trainer1, attribute) == 5


# 天候を変える技は、同じ天候の間は失敗する（永続の天候も縮まない）。違う天候には変えられる
@pytest.mark.parametrize("move_name, weather", [
    ("にほんばれ", "sun"), ("あまごい", "rain"), ("すなあらし", "sandstorm"), ("あられ", "hail"),
])
@pytest.mark.parametrize("turns", [2, None])
def test_weather_move_fails_during_same_weather(move_name, weather, turns):
    user = make("カビゴン", [move_name])
    target = make("カビゴン", ["つるぎのまい"])
    battle = Battle(user, target, rng=random.Random(0))
    battle.weather, battle.weather_turns_remaining = weather, turns
    battle.use_move(user, target, user.moves[0])
    assert (battle.weather, battle.weather_turns_remaining) == (weather, turns)

    battle.weather = "rain" if weather != "rain" else "sun"
    battle.use_move(user, target, user.moves[0])
    assert (battle.weather, battle.weather_turns_remaining) == (weather, 5)


# すなおこしは、技による残り2ターンのすなあらしを永続に変える（第4世代仕様）
def test_weather_ability_makes_same_weather_permanent():
    setter = make("カバルドン", ["つるぎのまい"], ability="すなおこし")
    battle = Battle(setter, make("カビゴン", ["つるぎのまい"]), rng=random.Random(0))
    battle.weather, battle.weather_turns_remaining = "sandstorm", 2
    battle.activate_switch_in_abilities([setter])
    assert (battle.weather, battle.weather_turns_remaining) == ("sandstorm", None)


# はかいこうせん等の反動は、当たったときだけ付く（みがわりに当たった・相手を倒した場合も付く）
@pytest.mark.parametrize("situation, recharges", [
    ("hit", True), ("substitute", True), ("ko", True),
    ("miss", False), ("protect", False), ("immune", False),
])
def test_recharge_only_after_hit(monkeypatch, situation, recharges):
    monkeypatch.setattr(battle_module, "check_hit", lambda hitrate, rng: situation != "miss")
    user = make("カビゴン", ["ギガインパクト"])
    target = make("ゲンガー" if situation == "immune" else "ハガネール", ["つるぎのまい"])
    battle = Battle(user, target, rng=random.Random(0))
    if situation == "substitute":
        target.current_status.substitute_hp = 10
    elif situation == "ko":
        target.current_status.current_hp = 1
    elif situation == "protect":
        target.current_status.is_protected = True

    battle.use_move(user, target, user.moves[0])
    assert user.current_status.must_recharge is recharges


# ねごとで呼び出した場合も、反動は当たったときだけ付く
@pytest.mark.parametrize("hits", [True, False])
def test_recharge_after_sleep_talk(monkeypatch, hits):
    monkeypatch.setattr(battle_module, "check_hit", lambda hitrate, rng: hits)
    user = make("カビゴン", ["ねごと", "ギガインパクト"])
    user.current_status.status_condition = "sleep"
    target = make("ハガネール", ["つるぎのまい"])
    battle = Battle(user, target, rng=random.Random(0))
    battle.use_move(user, target, user.moves[0])
    assert user.current_status.must_recharge is hits


# ふいうちは、反動で動けない相手には失敗する（動ける相手が攻撃技を選んでいれば成功する）
@pytest.mark.parametrize("must_recharge", [True, False])
def test_sucker_punch_fails_against_recharging_target(monkeypatch, must_recharge):
    monkeypatch.setattr(battle_module, "check_hit", lambda hitrate, rng: True)
    user = make("アブソル", ["ふいうち"])
    target = make("カビゴン", ["ギガインパクト"])
    target.current_status.must_recharge = must_recharge
    play_one_turn(Battle(user, target, rng=random.Random(0)))
    assert (target.current_status.current_hp == target.status.hp) is must_recharge


# ねごとは、こだわり系の持ち物で固定された後は失敗する（固定される前の最初の1回は使える）
def test_sleep_talk_fails_after_choice_lock(monkeypatch):
    monkeypatch.setattr(battle_module, "check_hit", lambda hitrate, rng: True)
    user = make("カビゴン", ["ねごと", "のしかかり"], item="こだわりハチマキ")
    user.current_status.status_condition = "sleep"
    target = make("ハガネール", ["つるぎのまい"])
    battle = Battle(user, target, rng=random.Random(0))
    sleep_talk = user.moves[0]

    assert battle.use_move(user, target, sleep_talk)["hit"]
    assert user.current_status.choice_locked_move is sleep_talk
    hp = target.current_status.current_hp
    assert not battle.use_move(user, target, sleep_talk)["hit"]
    assert target.current_status.current_hp == hp
    # 失敗してもPPは減る
    assert sleep_talk.current_pp == sleep_talk.pp - 2


# ねごとは、ねごとをアンコールされている間は失敗する
def test_sleep_talk_fails_while_encored(monkeypatch):
    monkeypatch.setattr(battle_module, "check_hit", lambda hitrate, rng: True)
    user = make("カビゴン", ["ねごと", "のしかかり"])
    user.current_status.status_condition = "sleep"
    target = make("ハガネール", ["アンコール"])
    battle = Battle(user, target, rng=random.Random(0))
    assert battle.use_move(user, target, user.moves[0])["hit"]
    battle.use_move(target, user, target.moves[0])
    assert user.current_status.encore_move is user.moves[0]
    assert not battle.use_move(user, target, user.moves[0])["hit"]


# アンコールで固定された技が他の制限で使えない間は、わるあがきになる。制限が無ければその技を出す
@pytest.mark.parametrize("restriction", ["disable", "taunt", "torment", None])
def test_encored_move_becomes_struggle_when_not_selectable(restriction):
    user = make("カビゴン", ["つるぎのまい", "のしかかり"])
    battle = Battle(user, make("ハガネール", ["つるぎのまい"]), rng=random.Random(0))
    status = user.current_status
    status.encore_move = user.moves[0]
    status.encore_turns_remaining = 5
    if restriction == "disable":
        status.disabled_move = user.moves[0]
    elif restriction == "taunt":
        status.taunt_turns_remaining = 3
    elif restriction == "torment":
        status.is_tormented = True
        status.last_move_used_id = user.moves[0].id

    selected = battle.select_move(user)
    if restriction is None:
        assert selected is user.moves[0]
        assert battle.get_selectable_moves(user) == ([user.moves[0]], True)
    else:
        assert selected.id == battle_module.STRUGGLE_ID
        assert battle.get_selectable_moves(user) == ([], True)
    assert status.encore_move is user.moves[0]


# まねっこは、場で最後に使われた技をその場で出す。技構成は変わらず、減るのはまねっこのPPだけ
def test_copycat_uses_last_move_on_the_spot():
    user = make("バリヤード", ["まねっこ"])
    target = make("ハガネール", ["つるぎのまい"])
    battle = Battle(user, target, rng=random.Random(0))
    copycat = user.moves[0]
    battle.use_move(target, user, target.moves[0])
    battle.use_move(user, target, copycat)

    assert battle.get_stages(user).atk == 2
    assert user.moves == [copycat]
    assert copycat.current_pp == copycat.pp - 1
    assert target.moves[0].current_pp == target.moves[0].pp - 1


# まねっこは、自分が最後に使った技も出す。続けて使うと、最後に使われた技がまねっこなので失敗する
def test_copycat_copies_own_move_but_not_itself():
    user = make("バリヤード", ["つるぎのまい", "まねっこ"])
    target = make("ハガネール", ["つるぎのまい"])
    battle = Battle(user, target, rng=random.Random(0))
    battle.use_move(user, target, user.moves[0])
    battle.use_move(user, target, user.moves[1])
    assert battle.get_stages(user).atk == 4
    battle.get_stages(user).atk = 0
    battle.use_move(user, target, user.moves[1])
    assert battle.get_stages(user).atk == 0


# まねっこは、まだ誰も技を使っていない・出せない技の後では失敗する
@pytest.mark.parametrize("move_name", [
    None, "わるあがき", "まねっこ", "ものまね", "ねごと", "まもる", "みきり", "こらえる", "カウンター", "ミラーコート",
    "きあいパンチ", "みちづれ", "トリック",
])
def test_copycat_fails_for_uncopyable_moves(monkeypatch, move_name):
    user = make("バリヤード", ["まねっこ"])
    target = make("ハガネール", ["つるぎのまい"])
    battle = Battle(user, target, rng=random.Random(0))
    if move_name is not None:
        battle.last_used_move_id = -1 if move_name == "わるあがき" else move_id_of(move_name)

    def fail(move_id):
        raise AssertionError("技を出してはいけない")

    monkeypatch.setattr(battle_module, "create_move", fail)
    assert not battle.use_move(user, target, user.moves[0])["hit"]
    assert user.moves[0].current_pp == user.moves[0].pp - 1


# まねっこで出した技も、まもる・みがわりで普通の技と同じように防がれる
def test_copycat_respects_protect_and_substitute(monkeypatch):
    monkeypatch.setattr(battle_module, "check_hit", lambda hitrate, rng: True)
    user = make("バリヤード", ["まねっこ"])
    target = make("ハガネール", ["つるぎのまい"])
    battle = Battle(user, target, rng=random.Random(0))

    battle.last_used_move_id = move_id_of("サイコキネシス")
    target.current_status.is_protected = True
    assert battle.use_move(user, target, user.moves[0])["blocked_by_protect"]

    target.current_status.is_protected = False
    target.current_status.substitute_hp = 500
    battle.last_used_move_id = move_id_of("サイコキネシス")
    assert battle.use_move(user, target, user.moves[0])["hit_substitute"]
    battle.last_used_move_id = move_id_of("どくどく")
    assert battle.use_move(user, target, user.moves[0])["blocked_by_substitute"]
    assert target.current_status.current_hp == target.status.hp


# まねっこで溜め技を出すと、次のターンに攻撃する。その間もまねっこ以外のPPは減らず、
# 溜め技の2ターン目は元の技構成の技として記録しない
def test_copycat_charge_move_attacks_next_turn(monkeypatch):
    monkeypatch.setattr(battle_module, "check_hit", lambda hitrate, rng: True)
    user = make("バリヤード", ["まねっこ"])
    target = make("ハガネール", ["つるぎのまい"])
    battle = Battle(user, target, rng=random.Random(0))
    battle.last_used_move_id = move_id_of("あなをほる")

    battle.execute_move_action(user, battle.select_move(user))
    assert user.current_status.is_invulnerable
    assert target.current_status.current_hp == target.status.hp
    battle.execute_move_action(user, battle.select_move(user))
    assert not user.current_status.is_invulnerable
    assert target.current_status.current_hp < target.status.hp
    assert battle.select_move(user) is user.moves[0]
    assert user.moves[0].current_pp == user.moves[0].pp - 1
    moves = [(event.data["move_id"], event.data["is_original"]) for event in battle.events if event.kind == "move"]
    assert moves == [(move_id_of("まねっこ"), True), (move_id_of("あなをほる"), False)]


# まねっこでげきりんを出すと、普通に使ったときと同じように固定され、最後にこんらんする
def test_copycat_rampage_locks_then_confuses(monkeypatch):
    monkeypatch.setattr(battle_module, "check_hit", lambda hitrate, rng: True)
    user = make("バリヤード", ["まねっこ"])
    target = make("カビゴン", ["つるぎのまい"], level=100)
    battle = Battle(user, target, rng=random.Random(0))
    battle.last_used_move_id = move_id_of("げきりん")
    battle.use_move(user, target, user.moves[0])
    turns = 1
    while user.current_status.rampage_move is not None:
        battle.use_move(user, target, battle.select_move(user))
        turns += 1
    assert turns in (2, 3)
    assert user.current_status.confusion_turns_remaining > 0
    assert user.moves[0].current_pp == user.moves[0].pp - 1


# まねっこでプレッシャーの相手に向けた技を出すと、まねっこのPPが2減る（自分に向けた技なら1）
@pytest.mark.parametrize("move_name, cost", [("サイコキネシス", 2), ("つるぎのまい", 1)])
def test_copycat_pressure(move_name, cost):
    user = make("バリヤード", ["まねっこ"])
    target = make("ハガネール", ["つるぎのまい"], ability="プレッシャー")
    battle = Battle(user, target, rng=random.Random(0))
    battle.last_used_move_id = move_id_of(move_name)
    battle.use_move(user, target, user.moves[0])
    assert user.moves[0].current_pp == user.moves[0].pp - cost


# ものまねは、相手が直前に使った技を写すだけで、変身はしない。写した技のPPは5
def test_mimic_copies_only_the_move():
    user = make("バリヤード", ["サイコキネシス", "ものまね"])
    target = make("カビゴン", ["じしん"], ability="めんえき")
    battle = Battle(user, target, rng=random.Random(0))
    before = (user.type1, user.type2, user.ability, user.status)
    battle.use_move(target, user, target.moves[0])
    user.current_status.current_hp = user.status.hp
    battle.use_move(user, target, user.moves[1])
    assert [move.id for move in user.moves] == [move_id_of("サイコキネシス"), move_id_of("じしん")]
    assert user.moves[1].current_pp == 5
    assert (user.type1, user.type2, user.ability, user.status) == before


# ものまねは、写せない技・既に覚えている技・まもる・みがわりの相手には失敗する
@pytest.mark.parametrize("situation", ["no_move", "struggle", "mimic", "known", "protect", "substitute"])
def test_mimic_fails(situation):
    user = make("バリヤード", ["サイコキネシス", "ものまね"])
    target = make("カビゴン", ["じしん"])
    battle = Battle(user, target, rng=random.Random(0))
    last_move_ids = {"no_move": None, "struggle": -1, "mimic": move_id_of("ものまね"),
                     "known": move_id_of("サイコキネシス")}
    target.current_status.last_move_used_id = last_move_ids.get(situation, move_id_of("じしん"))
    target.current_status.is_protected = situation == "protect"
    target.current_status.substitute_hp = 50 if situation == "substitute" else 0
    original_moves = list(user.moves)
    battle.use_move(user, target, user.moves[1])
    assert user.moves == original_moves


# ものまねで写した技は、相手のセットの技として観測に入らない
def test_mimicked_move_is_not_revealed_as_set_move():
    user = make("バリヤード", ["ものまね"])
    battle = Battle(user, make("カビゴン", ["じしん"], level=1), rng=random.Random(0))
    battle.record_switch_in(battle.trainer1, "lead")
    battle.pokemon2.current_status.last_move_used_id = move_id_of("じしん")
    battle.execute_move_action(user, user.moves[0])
    battle.execute_move_action(user, user.moves[0])
    moves = [event.data["move_id"] for event in battle.events if event.kind == "move"]
    assert moves == [move_id_of("ものまね"), move_id_of("じしん")]

    knowledge = OpponentKnowledge(1)
    knowledge.update(battle)
    assert knowledge.records[0].revealed_move_ids == [move_id_of("ものまね")]


# とっておきをまねっこで出しても、自分がとっておきを覚えていなければ失敗する
def test_copycat_last_resort_fails():
    user = make("バリヤード", ["まねっこ"])
    target = make("カビゴン", ["つるぎのまい"])
    battle = Battle(user, target, rng=random.Random(0))
    battle.last_used_move_id = move_id_of("とっておき")
    assert not battle.use_move(user, target, user.moves[0])["hit"]


# ---- Issueに登録したバグ（60）の再現テスト ----

# ほえる・くろいまなざし・みやぶるはまもるで防がれ、ゴーストタイプののろいはまもるを無視する
@pytest.mark.parametrize("move_name, blocked", [("ほえる", True), ("くろいまなざし", True), ("みやぶる", True), ("のろい", False)])
def test_moves_against_protect(move_name, blocked):
    user = make("ゲンガー", [move_name])
    target = make("カビゴン", ["つるぎのまい"])
    battle = Battle(user, Trainer([target, make("ハガネール", ["つるぎのまい"])]), rng=random.Random(0))
    target.current_status.is_protected = True
    result = battle.use_move(user, target, user.moves[0])
    assert result["blocked_by_protect"] is blocked
    affected = (battle.pokemon2 is not target or target.current_status.trapped_by is not None
                or target.current_status.is_cursed or target.current_status.is_identified)
    assert affected is not blocked


# ゴーストタイプののろいはみがわりで防がれ、自分のHPも減らない
def test_ghost_curse_blocked_by_substitute():
    user = make("ゲンガー", ["のろい"])
    target = make("カビゴン", ["つるぎのまい"])
    target.current_status.substitute_hp = 10
    battle = Battle(user, target, rng=random.Random(0))
    assert battle.use_move(user, target, user.moves[0])["blocked_by_substitute"]
    assert not target.current_status.is_cursed
    assert user.current_status.current_hp == user.status.hp


# メロメロはみがわりを無視する
def test_attract_ignores_substitute():
    user = make("カビゴン", ["メロメロ"])
    target = make("カビゴン", ["つるぎのまい"])
    user.gender, target.gender = "female", "male"
    target.current_status.substitute_hp = 10
    battle = Battle(user, target, rng=random.Random(0))
    battle.use_move(user, target, user.moves[0])
    assert target.current_status.infatuated_by is user


# ギガドレイン・ドレインパンチはみがわりに当たり、身代わりに与えた分の半分を回復する
@pytest.mark.parametrize("move_name", ["ギガドレイン", "ドレインパンチ"])
def test_drain_move_hits_substitute_and_heals(monkeypatch, move_name):
    monkeypatch.setattr(battle_module, "check_hit", lambda hitrate, rng: True)
    user = make("ジュカイン", [move_name])
    user.current_status.current_hp = 1
    target = make("カビゴン", ["つるぎのまい"])
    target.current_status.substitute_hp = 20
    battle = Battle(user, target, rng=random.Random(0))
    result = battle.use_move(user, target, user.moves[0])
    assert (result["hit_substitute"], result["damage"]) == (True, 20)
    assert user.current_status.current_hp == 1 + 10
    assert target.current_status.current_hp == target.status.hp


# ゆめくいは、みがわりがいる相手には失敗する
def test_dream_eater_fails_against_substitute():
    user = make("ゲンガー", ["ゆめくい"])
    target = make("カビゴン", ["つるぎのまい"])
    target.current_status.status_condition = "sleep"
    target.current_status.substitute_hp = 20
    battle = Battle(user, target, rng=random.Random(0))
    assert battle.use_move(user, target, user.moves[0])["blocked_by_substitute"]
    assert target.current_status.substitute_hp == 20


# どくびしは、バトンタッチでみがわりを引き継いだ個体には効かない。どくタイプなら、引き継いでいてもどくびしを消す
@pytest.mark.parametrize("name, has_substitute, condition, layers_left", [
    ("カビゴン", True, None, 2), ("カビゴン", False, "poison", 2), ("ゲンガー", True, None, 0),
])
def test_toxic_spikes_with_passed_substitute(name, has_substitute, condition, layers_left):
    passer = make("カビゴン", ["バトンタッチ"])
    receiver = make(name, ["つるぎのまい"])
    trainer = Trainer([passer, receiver])
    battle = Battle(trainer, make("カビゴン", ["つるぎのまい"]), rng=random.Random(0))
    trainer.toxic_spikes = 2
    passer.current_status.substitute_hp = 20 if has_substitute else 0
    battle.use_move(passer, battle.pokemon2, passer.moves[0])
    assert battle.pokemon1 is receiver
    assert receiver.current_status.status_condition == condition
    assert trainer.toxic_spikes == layers_left


# ---- Issueに登録したバグ（61）の再現テスト ----

# みらいよちのダメージは、こらえるでは耐えられない（きあいのタスキでは耐える）
@pytest.mark.parametrize("item, remaining_hp", [(None, 0), ("きあいのタスキ", 1)])
def test_endure_does_not_stop_future_sight(monkeypatch, item, remaining_hp):
    monkeypatch.setattr(battle_module, "check_hit", lambda hitrate, rng: True)
    target = make("カビゴン", ["こらえる"], item=item)
    battle = Battle(make("フーディン", ["つるぎのまい"]), target, rng=random.Random(0))
    target.current_status.is_enduring = True
    battle.trainer2.future_sight_turns_remaining = 1
    battle.trainer2.future_sight_damage = 9999
    battle.trainer2.future_sight_hitrate = 100
    battle.apply_future_sight()
    assert target.current_status.current_hp == remaining_hp


# ゆめくいは、ヘドロえきの相手からも回復できる。ギガドレインはダメージを受ける
@pytest.mark.parametrize("move_name, heals", [("ゆめくい", True), ("ギガドレイン", False)])
def test_dream_eater_ignores_liquid_ooze(monkeypatch, move_name, heals):
    monkeypatch.setattr(battle_module, "check_hit", lambda hitrate, rng: True)
    user = make("フーディン", [move_name])
    user.current_status.current_hp = 60
    target = make("カビゴン", ["つるぎのまい"], ability="ヘドロえき")
    target.current_status.status_condition = "sleep"
    battle = Battle(user, target, rng=random.Random(0))
    battle.use_move(user, target, user.moves[0])
    assert (user.current_status.current_hp > 60) is heals
    assert user.current_status.current_hp != 60


# テクスチャー2は、相手が最後に使った技のタイプで決まる（変化技・外れた技でもよい）
@pytest.mark.parametrize("move_name", ["10まんボルト", "でんじは"])
def test_conversion2_uses_opponents_last_move(monkeypatch, move_name):
    monkeypatch.setattr(battle_module, "check_hit", lambda hitrate, rng: hitrate == 0)
    user = make("ポリゴン2", ["テクスチャー2"])
    target = make("カビゴン", [move_name])
    battle = Battle(user, target, rng=random.Random(0))
    original_type = user.type1
    battle.use_move(user, target, user.moves[0])
    assert user.type1 == original_type

    battle.use_move(target, user, target.moves[0])
    battle.use_move(user, target, user.moves[0])
    assert user.type1 != original_type
    assert get_multiplier("でんき", user.type1) <= 0.5


# テクスチャー2は、ねごとで出した技ならその技のタイプを、ウェザーボールなら変わった後のタイプを見る。
# タイプの無い（???）のろいの後は失敗する
def test_conversion2_with_called_and_typeless_moves():
    user = make("ポリゴン2", ["テクスチャー2"])
    target = make("カビゴン", ["ねごと", "10まんボルト"])
    target.current_status.status_condition = "sleep"
    battle = Battle(user, target, rng=random.Random(0))
    battle.use_move(target, user, target.moves[0])
    assert target.current_status.last_move_used_type == "でんき"

    battle.weather = "rain"
    battle.use_move(target, user, create_move(move_id_of("ウェザーボール")))
    assert target.current_status.last_move_used_type == "みず"

    battle.use_move(target, user, create_move(move_id_of("のろい")))
    original_type = user.type1
    battle.use_move(user, target, user.moves[0])
    assert user.type1 == original_type


# はたきおとされた個体は、自分から使っても相手から使われても、トリックで持ち物を得られない（交代しても続く）
@pytest.mark.parametrize("knocked_off_side_uses_trick", [True, False])
def test_trick_fails_after_knock_off(knocked_off_side_uses_trick):
    attacker = make("カビゴン", ["はたきおとす", "トリック"], item="たべのこし")
    target = make("カビゴン", ["トリック"], item="オボンのみ")
    trainer = Trainer([target, make("ハガネール", ["つるぎのまい"])])
    battle = Battle(attacker, trainer, rng=random.Random(0))
    battle.perform_knock_off(attacker, target)
    battle.switch_in(trainer, 1)
    battle.switch_in(trainer, 0)
    held_item = attacker.item

    if knocked_off_side_uses_trick:
        battle.use_move(target, attacker, target.moves[0])
    else:
        battle.use_move(attacker, target, attacker.moves[1])
    assert attacker.item is held_item
    assert target.item is None


# プレッシャーの相手がいると、相手の場・場全体に向けた技のPPも2減る。自分・自分の場に向けた技は1だけ減る
@pytest.mark.parametrize("move_name, cost", [
    ("ステルスロック", 2), ("まきびし", 2), ("どくびし", 2), ("あまごい", 2), ("ほろびのうた", 2),
    ("トリックルーム", 2), ("じこあんじ", 2), ("テクスチャー2", 2), ("サイコキネシス", 2), ("でんじは", 2),
    ("リフレクター", 1), ("しんぴのまもり", 1), ("つるぎのまい", 1), ("まもる", 1),
])
def test_pressure_pp_cost(move_name, cost):
    user = make("カビゴン", [move_name])
    target = make("カビゴン", ["つるぎのまい"], ability="プレッシャー")
    battle = Battle(user, target, rng=random.Random(0))
    battle.use_move(user, target, user.moves[0])
    assert user.moves[0].current_pp == user.moves[0].pp - cost


# ねごとでプレッシャーの相手に向けた技を出すと、ねごとのPPが2減る（呼び出した技のPPは減らない）
@pytest.mark.parametrize("called_name, cost", [("サイコキネシス", 2), ("つるぎのまい", 1)])
def test_sleep_talk_pressure(called_name, cost):
    user = make("カビゴン", ["ねごと", called_name])
    user.current_status.status_condition = "sleep"
    target = make("カビゴン", ["つるぎのまい"], ability="プレッシャー")
    battle = Battle(user, target, rng=random.Random(0))
    battle.use_move(user, target, user.moves[0])
    assert user.moves[0].current_pp == user.moves[0].pp - cost
    assert user.moves[1].current_pp == user.moves[1].pp


# ---- Issueに登録したバグ（64）の再現テスト ----

# userに技を出させ、相手から見えた技（revealed_move_ids）とイベントの(kind, move_id)を返す
def act_and_observe_moves(battle, user, move):
    battle.record_switch_in(battle.trainer1, "lead")
    battle.execute_move_action(user, move)
    knowledge = OpponentKnowledge(1)
    knowledge.update(battle)
    kinds = ("move", "called_move", "move_result", "cant_move")
    events = [(event.kind, event.data.get("move_id")) for event in battle.events if event.kind in kinds]
    return knowledge.records[0].revealed_move_ids, events


# アンコールで技が置き換わったら、選んでいた技ではなく、実際に出た技が見える
def test_encored_move_is_revealed_instead_of_chosen_move():
    user = make("カビゴン", ["つるぎのまい", "じしん"])
    battle = Battle(user, make("ハガネール", ["つるぎのまい"]), rng=random.Random(0))
    user.current_status.encore_move = user.moves[0]
    user.current_status.encore_turns_remaining = 3
    revealed, events = act_and_observe_moves(battle, user, user.moves[1])
    assert revealed == [move_id_of("つるぎのまい")]
    assert events == [("move", move_id_of("つるぎのまい")), ("move_result", None)]


# ねごとで呼び出した技は、相手のセットの技として見える
def test_sleep_talk_reveals_called_move():
    user = make("カビゴン", ["ねごと", "じしん"])
    user.current_status.status_condition = "sleep"
    user.current_status.sleep_turns_remaining = 3
    battle = Battle(user, make("ハガネール", ["つるぎのまい"]), rng=random.Random(0))
    revealed, events = act_and_observe_moves(battle, user, user.moves[0])
    assert revealed == [move_id_of("ねごと"), move_id_of("じしん")]
    assert events == [("move", move_id_of("ねごと")), ("called_move", move_id_of("じしん")), ("move_result", None)]


# まねっこで出した技は経過には出るが、相手のセットの技としては見えない
def test_copycat_move_is_recorded_but_not_revealed():
    user = make("バリヤード", ["まねっこ"])
    battle = Battle(user, make("ハガネール", ["つるぎのまい"]), rng=random.Random(0))
    battle.last_used_move_id = move_id_of("じしん")
    revealed, events = act_and_observe_moves(battle, user, user.moves[0])
    assert revealed == [move_id_of("まねっこ")]
    assert events == [("move", move_id_of("まねっこ")), ("called_move", move_id_of("じしん")), ("move_result", None)]


# 選んだ後にちょうはつされて出せなかった技は、「出した」ではなく「出せなかった」と記録し、名前は見える
def test_taunted_move_is_recorded_as_not_used():
    user = make("カビゴン", ["つるぎのまい", "じしん"])
    battle = Battle(user, make("ハガネール", ["つるぎのまい"]), rng=random.Random(0))
    user.current_status.taunt_turns_remaining = 3
    revealed, events = act_and_observe_moves(battle, user, user.moves[0])
    assert events == [("cant_move", move_id_of("つるぎのまい"))]
    assert revealed == [move_id_of("つるぎのまい")]


# ひるみ等で動けなかったときは、選んでいた技は見えない
def test_flinched_move_is_not_revealed():
    user = make("カビゴン", ["つるぎのまい", "じしん"])
    battle = Battle(user, make("ハガネール", ["つるぎのまい"]), rng=random.Random(0))
    user.current_status.is_flinched = True
    revealed, events = act_and_observe_moves(battle, user, user.moves[0])
    assert events == [("cant_move", None)]
    assert revealed == []


# ---- Issueに登録したバグ（59）の再現テスト ----

# シンクロは、もうどくにされた場合も、相手を通常のどくにする
def test_synchronize_passes_toxic_as_regular_poison():
    user = make("カビゴン", ["どくどく"])
    target = make("サーナイト", ["つるぎのまい"], ability="シンクロ")
    battle = Battle(user, target, rng=random.Random(0))
    assert battle.try_apply_status(target, "toxic", 1.0, source=user)
    assert target.current_status.toxic_counter == 1
    assert (user.current_status.status_condition, user.current_status.toxic_counter) == ("poison", 0)


# リーフガードは、晴れていてもねむるを使える（ふみんは使えない）
@pytest.mark.parametrize("ability, sleeps", [("リーフガード", True), ("ふみん", False)])
def test_rest_with_leaf_guard_in_sun(ability, sleeps):
    user = make("カビゴン", ["ねむる"], ability=ability)
    user.current_status.current_hp = 1
    battle = Battle(user, make("カビゴン", ["つるぎのまい"]), rng=random.Random(0))
    battle.weather = "sun"
    battle.use_move(user, battle.pokemon2, user.moves[0])
    assert (user.current_status.status_condition == "sleep") is sleeps
    assert (user.current_status.current_hp == user.status.hp) is sleeps


# いかりのつぼは、みがわりが急所を受けたときも発動する
@pytest.mark.parametrize("is_critical, stage", [(True, 6), (False, 0)])
def test_anger_point_with_substitute(monkeypatch, is_critical, stage):
    monkeypatch.setattr(battle_module, "check_hit", lambda hitrate, rng: True)
    monkeypatch.setattr(battle_module, "roll_critical", lambda *args: is_critical)
    user = make("カビゴン", ["じしん"])
    target = make("カビゴン", ["つるぎのまい"], ability="いかりのつぼ")
    target.current_status.substitute_hp = 10
    battle = Battle(user, target, rng=random.Random(0))
    battle.use_move(user, target, user.moves[0])
    assert battle.stages2.atk == stage


# ダウンロード・いかくは、相手にみがわりがいると発動せず、特性も判明しない
@pytest.mark.parametrize("ability", ["ダウンロード", "いかく"])
@pytest.mark.parametrize("has_substitute", [True, False])
def test_switch_in_ability_against_substitute(ability, has_substitute):
    user = make("ポリゴン2", ["つるぎのまい"], ability=ability)
    target = make("カビゴン", ["つるぎのまい"])
    target.current_status.substitute_hp = 10 if has_substitute else 0
    battle = Battle(user, target, rng=random.Random(0))
    battle.activate_switch_in_abilities([user])
    changed = battle.stages1.atk + battle.stages1.spatk + abs(battle.stages2.atk)
    assert changed == (0 if has_substitute else 1)
    assert any(event.kind == "ability" for event in battle.events) is not has_substitute


# もらいびは、自分がこおり状態のときは発動せず、ほのお技を受けてこおりが解ける
def test_flash_fire_does_not_work_while_frozen(monkeypatch):
    monkeypatch.setattr(battle_module, "check_hit", lambda hitrate, rng: True)
    user = make("カビゴン", ["かえんほうしゃ"])
    target = make("ウインディ", ["つるぎのまい"], ability="もらいび")
    target.current_status.status_condition = "freeze"
    battle = Battle(user, target, rng=random.Random(0))
    assert not battle.use_move(user, target, user.moves[0])["blocked_by_ability"]
    assert target.current_status.current_hp < target.status.hp
    assert target.current_status.status_condition != "freeze"
    assert battle.use_move(user, target, user.moves[0])["blocked_by_ability"]


# かるわざは、持ち物を持ち直している間は元の素早さに戻る
def test_unburden_stops_while_holding_item():
    user = make("フワライド", ["リサイクル"], ability="かるわざ", item="オボンのみ")
    battle = Battle(user, make("カビゴン", ["つるぎのまい"]), rng=random.Random(0))
    speed = battle.get_effective_speed(user)
    user.current_status.current_hp = 1
    battle.activate_held_items(user)
    assert user.item is None
    assert battle.get_effective_speed(user) == speed * 2
    battle.use_move(user, battle.pokemon2, user.moves[0])
    assert user.item is not None
    assert battle.get_effective_speed(user) == speed


# ---- 推測で決めていた技の仕様（Issue 79）を確かめて直したもの ----

# しっぺがえしの威力・フォーカスレンズの命中率は、相手がこのターンもう行動しないなら上がる（交代してきた相手も含む）
@pytest.mark.parametrize("situation, boosted", [("not_moved", False), ("moved", True), ("switched_in", True)])
def test_payback_and_zoom_lens(situation, boosted):
    user = make("カビゴン", ["しっぺがえし"], item="フォーカスレンズ")
    target = make("カビゴン", ["つるぎのまい"])
    trainer = Trainer([make("ハガネール", ["つるぎのまい"]), target])
    battle = Battle(user, trainer, rng=random.Random(0))
    battle.switch_in(trainer, 1)
    if situation != "switched_in":
        target.current_status.selected_move_this_turn = target.moves[0]
        target.current_status.has_moved_this_turn = situation == "moved"
    payback = user.moves[0]
    assert payback.get_power(battle, user, target) == payback.power * (2 if boosted else 1)
    assert user.held_item.get_accuracy_multiplier(battle, user, target) == (1.2 if boosted else 1.0)


# なげつけるは、まもるで防がれた・外れた場合も持ち物を失う（リサイクルで取り戻せる扱い）
@pytest.mark.parametrize("situation", ["protect", "miss"])
def test_fling_loses_item_even_if_it_fails_to_hit(monkeypatch, situation):
    monkeypatch.setattr(battle_module, "check_hit", lambda hitrate, rng: situation != "miss")
    user = make("カビゴン", ["なげつける"], item="たべのこし")
    target = make("カビゴン", ["つるぎのまい"])
    target.current_status.is_protected = situation == "protect"
    battle = Battle(user, target, rng=random.Random(0))
    assert not battle.use_move(user, target, user.moves[0])["hit"]
    assert user.item is None
    assert user.consumed_item is not None
    assert target.current_status.current_hp == target.status.hp


# かわらわりは、ゴーストタイプ（効果なし）の相手の壁も壊す。まもるで防がれたら壊さない
@pytest.mark.parametrize("name, is_protected, broken", [
    ("ゲンガー", False, True), ("カビゴン", False, True), ("ゲンガー", True, False),
])
def test_brick_break_against_ghost(monkeypatch, name, is_protected, broken):
    monkeypatch.setattr(battle_module, "check_hit", lambda hitrate, rng: True)
    user = make("カビゴン", ["かわらわり"])
    target = make(name, ["つるぎのまい"])
    target.current_status.is_protected = is_protected
    battle = Battle(user, target, rng=random.Random(0))
    battle.set_screen(battle.trainer2, "reflect")
    battle.set_screen(battle.trainer2, "light_screen")
    battle.use_move(user, target, user.moves[0])
    assert (battle.trainer2.reflect_turns_remaining == 0) is broken
    assert (battle.trainer2.light_screen_turns_remaining == 0) is broken


# ほろびのうたは、ぼうおんなら使った本人もカウントを受けない
def test_perish_song_does_not_affect_soundproof_user():
    user = make("カビゴン", ["ほろびのうた"], ability="ぼうおん")
    target = make("カビゴン", ["つるぎのまい"])
    battle = Battle(user, target, rng=random.Random(0))
    battle.use_move(user, target, user.moves[0])
    assert user.current_status.perish_turns_remaining == 0
    assert target.current_status.perish_turns_remaining > 0


# カウンターは、複数回攻撃の最後の1回分のダメージを2倍にして返す
def test_counter_returns_last_hit_of_multi_hit_move(monkeypatch):
    monkeypatch.setattr(battle_module, "check_hit", lambda hitrate, rng: True)
    damages = iter([30, 20, 10])
    monkeypatch.setattr(battle_module, "calculate_damage", lambda *args, **kwargs: next(damages))
    monkeypatch.setattr(Battle, "roll_hit_count", lambda self, move: 3)
    user = make("カビゴン", ["カウンター"])
    attacker = make("カビゴン", ["ボーンラッシュ"])
    battle = Battle(user, attacker, rng=random.Random(0))
    battle.use_move(attacker, user, attacker.moves[0])
    assert user.moves[0].get_fixed_damage(battle, user, attacker) == 20


# もらいびの1.5倍は、実数値ではなくダメージ式の途中（＋2の前）に掛かる
def test_flash_fire_boost_is_applied_in_damage_formula():
    user = make("カビゴン", ["かえんほうしゃ"], ability="もらいび", level=100)
    target = make("カビゴン", ["つるぎのまい"], level=100)
    move = user.moves[0]
    # 乱数を最大（100%）に固定し、式を手で計算した値と比べる（タイプ一致・相性の補正は無い）
    rng = random.Random(0)
    rng.randint = lambda low, high: high
    # 切り捨ての位置の違いは特攻によっては現れないので、いくつもの特攻で確かめる
    for spatk in range(100, 140):
        user.status.spatk = spatk
        base = (2 * 100 // 5 + 2) * move.power * spatk // 50 // target.status.spdef
        for is_active, expected in ((False, base + 2), (True, int(base * 1.5) + 2)):
            user.ability.is_active = is_active
            damage = calculate_damage(user, target, move, attacker_ability=user.ability, is_critical=False, rng=rng)
            assert damage == expected


# ---- 対戦の経過に足した出来事（Issue 67） ----

# battleに記録されたイベントのうち、kindのもののdataを返す
def event_data(battle, kind):
    return [event.data for event in battle.events if event.kind == kind]


# 能力ランクの変化は、変わった能力ごとに前後の値で記録される
def test_stat_stage_events():
    user = make("カビゴン", ["つるぎのまい"])
    battle = Battle(user, make("カビゴン", ["つるぎのまい"]), rng=random.Random(0))
    battle.execute_move_action(user, user.moves[0])
    assert event_data(battle, "stat_stage") == [{"party_index": 0, "stat": "atk", "before": 0, "after": 2}]


# 交代で能力ランク・一時的な状態がリセットされたことや、バトンタッチで引き継いだことは、変化として記録しない
@pytest.mark.parametrize("baton_pass", [False, True])
def test_switching_does_not_record_stage_changes(baton_pass):
    trainer = Trainer([make("カビゴン", ["つるぎのまい"]), make("ハガネール", ["つるぎのまい"])])
    battle = Battle(trainer, make("カビゴン", ["つるぎのまい"]), rng=random.Random(0))
    battle.stages1.atk = 2
    battle.pokemon1.current_status.substitute_hp = 10
    battle.record_state_changes()
    battle.events.clear()
    battle.switch_in(trainer, 1, baton_pass=baton_pass)
    battle.record_state_changes()
    assert battle.stages1.atk == (2 if baton_pass else 0)
    assert event_data(battle, "stat_stage") == event_data(battle, "volatile") == []


# 一時的な状態が付いた・解けたことと、天候の開始・終了が記録される
def test_volatile_and_weather_events():
    user = make("カビゴン", ["みがわり", "あまごい"])
    battle = Battle(user, make("カビゴン", ["つるぎのまい"]), rng=random.Random(0))
    battle.execute_move_action(user, user.moves[0])
    battle.execute_move_action(user, user.moves[1])
    battle.apply_substitute_damage(user, 9999)
    battle.weather_turns_remaining = 1
    battle.tick_weather()
    battle.record_state_changes()
    assert event_data(battle, "volatile") == [{"party_index": 0, "name": "substitute", "active": True},
                                              {"party_index": 0, "name": "substitute", "active": False}]
    assert event_data(battle, "weather") == [{"before": None, "after": "rain"}, {"before": "rain", "after": None}]


# 行動できなかった理由が記録される
@pytest.mark.parametrize("reason", ["sleep", "freeze", "paralysis", "flinch", "confusion", "infatuation", "recharge",
                                    "truant"])
def test_cant_move_reason(monkeypatch, reason):
    user = make("カビゴン", ["つるぎのまい"], ability="なまけ" if reason == "truant" else None)
    battle = Battle(user, make("カビゴン", ["つるぎのまい"]), rng=random.Random(0))
    # 確率の判定は、必ず動けない側にする（こおりだけは、解けない側）
    monkeypatch.setattr(battle.rng, "random", lambda: 0.99 if reason == "freeze" else 0.0)
    status = user.current_status
    status.sleep_turns_remaining = 3
    if reason in ("sleep", "freeze", "paralysis"):
        status.status_condition = reason
    status.is_flinched = reason == "flinch"
    status.confusion_turns_remaining = 3 if reason == "confusion" else 0
    status.infatuated_by = battle.pokemon2 if reason == "infatuation" else None
    status.must_recharge = reason == "recharge"
    if reason == "truant":
        battle.execute_move_action(user, user.moves[0])
    battle.execute_move_action(user, user.moves[0])
    assert event_data(battle, "cant_move") == [{"party_index": 0, "reason": reason}]


# 選んだ後に制限を受けて出せなかった技にも、理由が付く
def test_restricted_move_reason():
    user = make("カビゴン", ["つるぎのまい"])
    battle = Battle(user, make("カビゴン", ["つるぎのまい"]), rng=random.Random(0))
    user.current_status.taunt_turns_remaining = 3
    battle.execute_move_action(user, user.moves[0])
    assert event_data(battle, "cant_move")[0]["reason"] == "taunted"


# 変化技が何も起こさなければ「失敗した」、命中判定で外れたら「外れた」になる
@pytest.mark.parametrize("move_name, setup, failed", [
    ("つるぎのまい", lambda b: None, False),
    ("つるぎのまい", lambda b: setattr(b.stages1, "atk", 6), True),
    ("でんじは", lambda b: None, False),
    ("でんじは", lambda b: setattr(b.pokemon2.current_status, "status_condition", "burn"), True),
    ("ねむる", lambda b: None, True),
    ("あまごい", lambda b: setattr(b, "weather", "rain"), True),
    ("ステルスロック", lambda b: None, False),
    ("ステルスロック", lambda b: setattr(b.trainer2, "stealth_rock", True), True),
    ("まもる", lambda b: None, False),
    ("じこあんじ", lambda b: None, False),
    ("ねごと", lambda b: None, True),
    ("うらみ", lambda b: None, True),
])
def test_status_move_failure_is_recorded(monkeypatch, move_name, setup, failed):
    monkeypatch.setattr(battle_module, "check_hit", lambda hitrate, rng: True)
    user = make("カビゴン", [move_name])
    target = make("カビゴン", ["つるぎのまい"])
    battle = Battle(user, target, rng=random.Random(0))
    setup(battle)
    result = battle.use_move(user, target, user.moves[0])
    assert (result["failed"], result["missed"]) == (failed, False)


def test_missed_move_is_not_a_failure(monkeypatch):
    monkeypatch.setattr(battle_module, "check_hit", lambda hitrate, rng: False)
    user = make("カビゴン", ["でんじは"])
    battle = Battle(user, make("カビゴン", ["つるぎのまい"]), rng=random.Random(0))
    result = battle.use_move(user, battle.pokemon2, user.moves[0])
    assert (result["failed"], result["missed"]) == (False, True)


# ---- ターン終了時の決着（Issue 62） ----

# 最後の1体どうしの対戦を作る（user側が必ず速い）
def last_pokemon_battle():
    fast, slow = make("カビゴン", ["つるぎのまい"]), make("カビゴン", ["つるぎのまい"])
    fast.status.spd = slow.status.spd + 100
    for pokemon in (fast, slow):
        pokemon.current_status.current_hp = 1
    return Battle(fast, slow, rng=random.Random(0))


# 両者がどくで倒れるHPでも、先に処理される（速い）側が倒れた時点で決着し、同時全滅にはならない
def test_poison_defeats_only_the_faster_side():
    battle = last_pokemon_battle()
    for pokemon in (battle.pokemon1, battle.pokemon2):
        pokemon.current_status.status_condition = "poison"
    assert battle.process_end_of_turn()
    assert battle.pokemon2.current_status.current_hp == 1
    assert battle.get_winning_trainer() is battle.trainer2


# 天候のダメージは両者にまとめて入ってから決着を調べるので、同時全滅になる
def test_weather_damage_can_defeat_both_sides():
    battle = last_pokemon_battle()
    battle.weather, battle.weather_turns_remaining = "hail", 5
    assert battle.process_end_of_turn()
    assert battle.trainer1.is_defeated() and battle.trainer2.is_defeated()


# みらいよちの後は決着を調べず、ほろびのうたまで処理するので、同時全滅になる
def test_future_sight_and_perish_song_can_defeat_both_sides():
    battle = last_pokemon_battle()
    battle.trainer1.future_sight_turns_remaining = 1
    battle.trainer1.future_sight_damage = 100
    battle.trainer1.future_sight_hitrate = 100
    battle.pokemon2.current_status.perish_turns_remaining = 1
    assert battle.process_end_of_turn()
    assert battle.trainer1.is_defeated() and battle.trainer2.is_defeated()


# ---- タイプ相性の倍率を掛ける順番 ----

# 守る側のタイプは、原作の相性表の順に並ぶ（タイプ1・タイプ2のどちらに書いてあっても同じ）
# こおり→ほのお、ノーマル・かくとう・ゴースト→ゴーストだけは、番号順ではなく最後になる
@pytest.mark.parametrize("attack, first, last", [
    ("でんき", "ひこう", "ドラゴン"), ("くさ", "みず", "ひこう"), ("いわ", "ほのお", "かくとう"),
    ("こおり", "ひこう", "ほのお"), ("こおり", "じめん", "ほのお"), ("ほのお", "ほのお", "いわ"),
    ("ゴースト", "あく", "ゴースト"), ("かくとう", "あく", "ゴースト"), ("あく", "ゴースト", "あく")])
def test_type_chart_order(attack, first, last):
    attack, first, last = resolve_type_id(attack), resolve_type_id(first), resolve_type_id(last)
    assert sort_by_chart_order(attack, (first, last)) == [first, last]
    assert sort_by_chart_order(attack, (last, first)) == [first, last]
    assert sort_by_chart_order(attack, (first, None)) == [first]


# カイリュー（ドラゴン・ひこう）へのでんき技は、2倍→半減の順なので、奇数のダメージでも1減らない
# リザードン（ほのお・ひこう）へのこおり技も同じ
@pytest.mark.parametrize("name, move_name", [("カイリュー", "10まんボルト"), ("リザードン", "れいとうビーム")])
def test_opposite_effectiveness_does_not_lose_damage(name, move_name):
    attacker, defender = make("カビゴン", [move_name]), make(name, ["ねむる"])
    neutral = make(name, ["ねむる"])
    neutral.type1, neutral.type2 = resolve_type_id("ノーマル"), None
    damages = set()
    for seed in range(60):
        damage = calculate_damage(attacker, defender, attacker.moves[0], is_critical=False, rng=random.Random(seed))
        assert damage == calculate_damage(attacker, neutral, attacker.moves[0], is_critical=False, rng=random.Random(seed))
        damages.add(damage % 2)
    assert damages == {0, 1}
