import hashlib
import random

import pytest

from ability.abilityfactory import create_ability
from ability.base_ability import BaseAbility
from battlelogic import battle as battle_module
from battlelogic import damage as damage_module
from battlelogic.battle import Battle
from item.base_item import FLING_POWERS, BaseItem
from item.itemfactory import create_item
from ability import ability_014 as soundproof_module
from move import base_move as base_move_module
from move import move_008 as dig_module  # じしん（あなをほる中の相手に当たる）
from move import move_081 as dive_module  # なみのり（ダイビング中の相手に当たる）
from move import move_124 as thunder_module  # かみなり（そらをとぶ・とびはねる中の相手に当たる）
from move import move_126 as fly_module  # スカイアッパー（そらをとぶ・とびはねる中の相手に当たる）
from move import move_260 as twister_module  # たつまき（そらをとぶ・とびはねる中の相手に当たる）
from move.base_move import BaseMove
from move.movefactory import create_move
from pokemon import Pokemon
from readpokemondata import (load_ability_data, load_base_stats_data, load_item_data, load_move_data, load_pokemon_data,
                             load_nejiki_pool, load_round_data, load_round_pool)
from trainer import Trainer


def pokemon_id_of(name):
    return next(i for i, entry in enumerate(load_pokemon_data()) if entry["name"] == name)


# 技・持ち物は名前からIDを引く（データを作り直してIDが振り直されても、テストを書き換えずに済むように）
def move_id_of(name):
    return next(int(i) for i, data in load_move_data().items() if data["name"] == name)


def item_id_of(name):
    return next(int(i) for i, item_name in load_item_data().items() if item_name == name)


# ---- 周ごとのデータ ----

# 周ごとのセット数（オープンレベル。1〜4周目はグループ2のその周のバリエーションだけ（136種×1セット）、
# 5周目以降は全バリエーション＋伝説（150種×4セット））
def test_round_pool_sizes():
    assert len(load_round_data()["rounds"]) == 5
    assert [len(load_round_pool(r)) for r in range(5)] == [136, 136, 136, 136, 600]


# 1〜4周目は周の番号に対応するバリエーションのセットだけが出てくる（仕様書6.1・オープンレベル）
def test_round_pools_use_one_variation():
    data = load_pokemon_data()
    for r in range(4):
        assert {data[p]["indivisual"][s]["variation"] for p, s in load_round_pool(r)} == {r + 1}


# 6周目以降は5周目以降と同じプール（round.jsonの最後の項目）
def test_round_pool_after_last_round():
    assert load_round_pool(5) == load_round_pool(20) == load_round_pool(4)


# 伝説のポケモン（14種）は、5周目以降にだけ出てくる（仕様書6.1・オープンレベル）
def test_legendary_rounds():
    legendary_ids = {i for i, entry in enumerate(load_pokemon_data()) if entry["legendary"]}
    assert len(legendary_ids) == 14
    rounds_with_legendary = [r for r in range(5) if any(p in legendary_ids for p, _ in load_round_pool(r))]
    assert rounds_with_legendary == [4]


# ネジキ戦のプール（仕様書8節）：21戦目はグループ2・1番目のバリエーションで伝説なし、
# 49戦目はグループ2・4番目のバリエーション＋伝説（伝説はどのバリエーションでも可）
def test_nejiki_pools():
    data = load_pokemon_data()
    silver = load_nejiki_pool("silver")
    assert len(silver) == 136
    assert all(data[p]["indivisual"][s]["variation"] == 1 and not data[p]["legendary"] for p, s in silver)
    gold = load_nejiki_pool("gold")
    assert len(gold) == 136 + 14 * 4
    assert all(data[p]["indivisual"][s]["variation"] == 4 for p, s in gold if not data[p]["legendary"])
    assert {(p, s) for p, s in gold if data[p]["legendary"]} == \
        {(p, s) for p, entry in enumerate(data) if entry["legendary"] for s in range(4)}


# セットはバリエーション番号の順に並ぶ（indivisual_id = バリエーション - 1）
def test_sets_are_ordered_by_variation():
    assert all([s["variation"] for s in entry["indivisual"]] == [1, 2, 3, 4] for entry in load_pokemon_data())


# 全セットのデータ：150種・各4セット
def test_pokemon_data_contains_every_set_once():
    data = load_pokemon_data()
    assert len(data) == 150
    assert all(len(entry["indivisual"]) == 4 for entry in data)
    assert set(load_round_pool(4)) == {(p, s) for p in range(150) for s in range(4)}


# 伝説の種族値は第4世代の値（クレセリアは第9世代で防御・特防が下がっているので、その前の値になっていること）
def test_legendary_base_stats():
    cresselia = load_pokemon_data()[pokemon_id_of("クレセリア")]
    assert cresselia["base_stats"] == {"hp": 120, "atk": 70, "def": 120, "spatk": 75, "spdef": 130, "spd": 85}
    assert cresselia["female_rate"] == 1.0
    assert load_pokemon_data()[pokemon_id_of("レジギガス")]["female_rate"] is None


# 種族値表（data/base_stats.csv → data/base_stats.json）は図鑑番号1〜493の全種族を持つ
def test_base_stats_covers_all_gen4_species():
    data = load_base_stats_data()
    assert sorted(map(int, data)) == list(range(1, 494))
    assert data["1"]["name"] == "フシギダネ" and data["493"]["name"] == "アルセウス"
    # 単タイプはtype2がnull
    assert data["26"]["type2"] is None


# 第6世代以降に種族値が変わった種族は、第4世代の値になっていること
@pytest.mark.parametrize("dex_no, key, expected", [
    ("26", "spd", 100),     # ライチュウ（第6世代で素早さ110）
    ("65", "spdef", 85),    # フーディン（第6世代で特防95）
    ("18", "spd", 91),      # ピジョット（第6世代で素早さ101）
    ("12", "spatk", 80),    # バタフリー（第6世代で特攻90）
])
def test_base_stats_are_gen4_values(dex_no, key, expected):
    assert load_base_stats_data()[dex_no]["base_stats"][key] == expected


# 種族値表に、出てこない種族（ファクトリーのデータに無い進化前など）も入っていること
def test_base_stats_has_species_outside_factory_data():
    factory_dex_numbers = {entry["dex_no"] for entry in load_pokemon_data()}
    assert len(factory_dex_numbers) == 150
    assert len(set(map(int, load_base_stats_data())) - factory_dex_numbers) == 343


# データに出てくる技・特性・持ち物は全て、効果を実装したクラスがある（汎用の基底クラスのままのものが無い）
def test_every_move_ability_item_has_class():
    for move_id, data in load_move_data().items():
        move = create_move(int(move_id))
        assert type(move) is not BaseMove and move.name == data["name"], data["name"]
    for ability_id, name in load_ability_data().items():
        ability = create_ability(int(ability_id))
        assert type(ability) is not BaseAbility and ability.name == name, name
    for item_id, name in load_item_data().items():
        item = create_item(int(item_id))
        assert type(item) is not BaseItem and item.name == name, name


# 全セットのポケモンを作れる
def test_every_set_can_be_created():
    rng = random.Random(0)
    for pokemon_id, entry in enumerate(load_pokemon_data()):
        for indivisual_id in range(len(entry["indivisual"])):
            pokemon = Pokemon(pokemon_id, indivisual_id, level=50, iv=31, rng=rng)
            assert len(pokemon.moves) == 4


# 種族のデータにある特性は、どれを引いても実装がある（上のテストは、特性を1つしか引かない）
def test_every_species_ability_is_implemented():
    for entry in load_pokemon_data():
        for ability_id in entry["ability"]:
            assert create_ability(ability_id).id == ability_id, entry["name"]


# 実装の無いIDは、効果の無い技・特性・持ち物として黙って動かさず、エラーにする
@pytest.mark.parametrize("create, load", [
    (create_move, load_move_data), (create_ability, load_ability_data), (create_item, load_item_data)])
def test_unknown_id_raises(create, load):
    with pytest.raises(ValueError):
        create(len(load()))


# ---- IDの決まり（CLAUDE.md 3.5節）：一度付けたIDは変えず、新しいものは末尾に足す ----

# (IDを固定した数, その名前をID順に並べたもののハッシュ)。末尾に足しただけなら変わらない。
# これが落ちたら、既存のIDが変わっている（コードのファイル番号・ID定数とずれる）ので、データの方を直す。
# 表記の誤りを直しただけのときと、足した分も固定するときだけ、ここの値を更新する
FROZEN_IDS = {
    "move": (274, "f34d227f5bf3559d"),
    "item": (56, "d9f0824d65951a59"),
    "ability": (92, "9775a903f1796ef5"),
    "species": (150, "a0352f12df69d4d4"),
}


@pytest.mark.parametrize("kind", sorted(FROZEN_IDS))
def test_ids_are_not_renumbered(kind):
    if kind == "species":
        names = [entry["name"] for entry in load_pokemon_data()]
    else:
        data = {"move": load_move_data, "item": load_item_data, "ability": load_ability_data}[kind]()
        # IDは0からの続き番号
        assert sorted(map(int, data)) == list(range(len(data)))
        names = []
        for number in range(len(data)):
            value = data[str(number)]
            names.append(value["name"] if kind == "move" else value)
    count, expected = FROZEN_IDS[kind]
    assert hashlib.sha256("\n".join(names[:count]).encode()).hexdigest()[:16] == expected


# ---- コード中に書いているID（データのIDを振り直したときにずれていないか） ----

def test_move_id_constants():
    names = {move_id: data["name"] for move_id, data in load_move_data().items()}
    assert names[str(battle_module.THUNDER_ID)] == "かみなり"
    assert names[str(battle_module.BLIZZARD_ID)] == "ふぶき"
    assert names[str(battle_module.SOLAR_BEAM_ID)] == "ソーラービーム"
    assert names[str(damage_module.SOLAR_BEAM_ID)] == "ソーラービーム"
    assert names[str(battle_module.BRICK_BREAK_ID)] == "かわらわり"
    assert names[str(battle_module.ENCORE_ID)] == "アンコール"
    assert {names[str(i)] for i in battle_module.PROTECT_FAMILY_MOVE_IDS} == {"こらえる", "まもる", "みきり"}
    assert names[str(dig_module.DIG_ID)] == "あなをほる"
    assert names[str(dive_module.DIVE_ID)] == "ダイビング"
    assert names[str(fly_module.FLY_ID)] == "そらをとぶ"
    for module in (thunder_module, fly_module, twister_module):
        assert names[str(module.FLY_ID)] == "そらをとぶ"
        assert names[str(module.BOUNCE_ID)] == "とびはねる"
    assert {names[str(i)] for i in soundproof_module.SOUND_MOVE_IDS} == {
        "いやなおと", "うたう", "ほえる", "ハイパーボイス", "ほろびのうた", "くさぶえ", "むしのさざめき"}
    assert {names[str(i)] for i in base_move_module.WEATHER_HEAL_MOVE_IDS} == {"こうごうせい", "あさのひざし", "つきのひかり"}


def test_fling_powers():
    names = load_item_data()
    assert {names[str(item_id)]: power for item_id, power in FLING_POWERS.items()} == {
        "くろいヘドロ": 30, "ピントレンズ": 30, "しんぴのしずく": 30, "かいがらのすず": 30, "いのちのたま": 30, "あついいわ": 60,
        "ひかりのねんど": 30, "おうじゃのしるし": 30, "せんせいのツメ": 80, "するどいツメ": 80, "ねばりのかぎづめ": 90,
        "ふといホネ": 90, "どくどくだま": 30, "くろいてっきゅう": 130, "するどいキバ": 30, "しめったいわ": 60,
        "メトロノーム": 30, "つめたいいわ": 40,
    }


# ---- 新しく増えた技・特性・持ち物 ----

# にぎりつぶす: 威力 = 120 × 相手の残りHP ÷ 相手の最大HP + 1
def test_crush_grip_power():
    move = create_move(move_id_of("にぎりつぶす"))
    assert move.name == "にぎりつぶす"
    defender = Pokemon(0, 0, rng=random.Random(0))
    assert move.get_power(None, None, defender) == 121
    defender.current_status.current_hp = defender.status.hp // 2
    assert move.get_power(None, None, defender) == 120 * (defender.status.hp // 2) // defender.status.hp + 1
    defender.current_status.current_hp = 1
    assert move.get_power(None, None, defender) == 1


# スロースタート: 場に出てから5ターンの間、攻撃（物理技）と素早さが半分
def test_slow_start():
    regigigas = Pokemon(pokemon_id_of("レジギガス"), 0, rng=random.Random(0))
    assert regigigas.ability.name == "スロースタート"
    battle = Battle(regigigas, Pokemon(0, 0, rng=random.Random(0)))
    regigigas.ability.on_switch_in(battle, regigigas)
    physical = next(m for m in regigigas.moves if m.category == 0)

    slowed_speed = battle.get_effective_speed(regigigas)
    assert regigigas.ability.get_attack_stat_multiplier(regigigas, physical) == 0.5
    for _ in range(5):
        assert battle.get_effective_speed(regigigas) == slowed_speed
        battle.apply_end_of_turn_abilities()
    assert regigigas.ability.get_attack_stat_multiplier(regigigas, physical) == 1.0
    assert battle.get_effective_speed(regigigas) == regigigas.status.spd

    # 交代して出直すと、また5ターン半分になる
    regigigas.ability.on_switch_in(battle, regigigas)
    assert battle.get_effective_speed(regigigas) == slowed_speed


# スロースタート（プラチナ・HGSS）: いえきで消されている間はターン終了時のカウントが進まない
# いえきは場を退くまで解けず、出直すとカウントは最初から数え直しになるので、途中から再開することはない
def test_slow_start_count_while_suppressed():
    regigigas = Pokemon(pokemon_id_of("レジギガス"), 0, rng=random.Random(0))
    other = Pokemon(0, 0, rng=random.Random(0))
    battle = Battle(Trainer([regigigas, other]), Pokemon(0, 0, rng=random.Random(0)), rng=random.Random(0))
    regigigas.ability.on_switch_in(battle, regigigas)
    battle.apply_end_of_turn_abilities()
    battle.apply_end_of_turn_abilities()
    assert regigigas.ability.turns_remaining == 3

    battle.perform_suppress_ability(regigigas)
    assert battle.get_ability(regigigas).id is None
    for _ in range(3):
        battle.apply_end_of_turn_abilities()
    assert regigigas.ability.turns_remaining == 3

    # 引っ込めると、いえきが解けると同時にカウントも最初から数え直しになる
    battle.switch_in(battle.trainer1, 1)
    battle.switch_in(battle.trainer1, 0)
    assert not regigigas.current_status.is_ability_suppressed
    assert regigigas.ability.turns_remaining == 5


@pytest.mark.parametrize("name, stat_name", [("ミストボール", "spatk"), ("ラスターパージ", "spdef")])
def test_lati_moves_lower_stat(name, stat_name):
    move = create_move(move_id_of(name))
    assert move.name == name
    assert move.effects == [("stat", "target", stat_name, -1, 0.5)]


def test_magma_storm_binds():
    move = create_move(move_id_of("マグマストーム"))
    assert move.name == "マグマストーム"
    assert move.effects == [("bind",)]


def test_charti_berry():
    item = create_item(item_id_of("ヨロギのみ"))
    assert item.name == "ヨロギのみ"
    assert item.resist_type == "いわ"
