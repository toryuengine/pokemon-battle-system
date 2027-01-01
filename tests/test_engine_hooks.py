"""対戦エンジンに Agent を繋ぐための口（乱数の差し替え・技選択と交代先のポリシー・引き分けの扱い・イベントの記録）のテスト。"""
import random

import pytest

from ability.base_ability import NO_ABILITY
from battlelogic.battle import Battle
from move.movefactory import create_move
from pokemon import Pokemon
from readpokemondata import load_move_data, load_pokemon_data
from trainer import Trainer, random_switch_policy


def pokemon_id_of(name):
    return next(i for i, entry in enumerate(load_pokemon_data()) if entry["name"] == name)


def move_id_of(name):
    return next(int(i) for i, data in load_move_data().items() if data["name"] == name)


# 種族名・技名のリストからポケモンを作る（特性なし・持ち物なし）
def make(name, moves, level=50):
    pokemon = Pokemon(pokemon_id_of(name), 0, level=level, iv=31, rng=random.Random(0))
    pokemon.moves = [create_move(move_id_of(move_name)) for move_name in moves]
    pokemon.ability = NO_ABILITY
    pokemon.item = None
    return pokemon


# seedから3体ずつの手持ちを作り、同じseedの乱数で対戦させる
def run_seeded_battle(seed):
    rng = random.Random(seed)
    pokemon_count = len(load_pokemon_data())
    parties = [[Pokemon(rng.randrange(pokemon_count), rng.randrange(4), rng=rng) for _ in range(3)] for _ in range(2)]
    battle = Battle(Trainer(parties[0]), Trainer(parties[1]), rng=rng)
    battle.start_battle()
    return battle


def event_tuples(battle):
    return [(event.turn, event.kind, event.side, sorted(event.data.items())) for event in battle.events]


# ---- 乱数 ----

# 同じシードなら、経過（イベント）まで含めて全く同じ対戦になる
@pytest.mark.parametrize("seed", range(20))
def test_same_seed_reproduces_battle(seed):
    first = run_seeded_battle(seed)
    second = run_seeded_battle(seed)

    assert event_tuples(first) == event_tuples(second)
    assert first.turn == second.turn


# シードが違えば、違う対戦になる（乱数が本当に差し替わっている）
def test_different_seeds_give_different_battles():
    results = {tuple(map(str, event_tuples(run_seeded_battle(seed)))) for seed in range(10)}
    assert len(results) > 1


# ---- 技選択のポリシー ----

# move_policyには選べる技だけが渡され、選んだ技がそのまま使われる
def test_move_policy_chooses_move():
    seen = []

    def policy(battle, trainer, moves):
        seen.append([move.id for move in moves])
        return next(move for move in moves if move.id == move_id_of("てっぺき"))

    user = make("カビゴン", ["だましうち", "てっぺき"])
    battle = Battle(Trainer([user], move_policy=policy), make("ハピナス", ["てっぺき"]), rng=random.Random(0))
    battle.MAX_TURNS = 3
    battle.start_battle()

    assert seen and all(sorted(ids) == sorted([move_id_of("だましうち"), move_id_of("てっぺき")]) for ids in seen)
    used = [event.data["move_id"] for event in battle.events if event.kind == "move" and event.side == 1]
    assert used == [move_id_of("てっぺき")] * 3


# ちょうはつ等で選べない技は、move_policyに渡されない
def test_move_policy_receives_only_selectable_moves():
    seen = []

    def policy(battle, trainer, moves):
        seen.append([move.id for move in moves])
        return moves[0]

    user = make("カビゴン", ["だましうち", "てっぺき"])
    battle = Battle(Trainer([user], move_policy=policy), make("ハピナス", ["てっぺき"]), rng=random.Random(0))
    user.current_status.taunt_turns_remaining = 3

    battle.select_move(user)

    assert seen == [[move_id_of("だましうち")]]


# 選べない技を返すポリシーは誤り
def test_move_policy_invalid_choice_raises():
    user = make("カビゴン", ["だましうち"])
    battle = Battle(Trainer([user], move_policy=lambda battle, trainer, moves: create_move(move_id_of("だましうち"))),
                    make("ハピナス", ["てっぺき"]))

    with pytest.raises(ValueError):
        battle.select_move(user)


# ---- 交代先のポリシー ----

# 瀕死の交代先はreplacement_policyで選ぶ
def test_replacement_policy_on_faint():
    calls = []

    def policy(battle, trainer, candidates, reason):
        calls.append((candidates, reason))
        return candidates[-1]

    party = [make("カビゴン", ["だましうち"]), make("ハピナス", ["だましうち"]), make("ハガネール", ["だましうち"])]
    battle = Battle(Trainer(party, replacement_policy=policy), make("ハピナス", ["てっぺき"]))
    party[0].current_status.current_hp = 0

    battle.resolve_faints()

    assert calls == [([1, 2], "faint")]
    assert battle.pokemon1 is party[2]
    switch_events = [event for event in battle.events if event.kind == "switch_in"]
    assert switch_events[-1].side == 1 and switch_events[-1].data["party_index"] == 2
    assert switch_events[-1].data["reason"] == "faint"


# 両者が同時に瀕死になったら、相手の交代先を見ないまま両者が選ぶ
def test_simultaneous_faint_choices_do_not_see_each_other():
    seen_opponent = []

    def policy2(battle, trainer, candidates, reason):
        seen_opponent.append(battle.trainer1.active_index)
        return candidates[0]

    party1 = [make("カビゴン", ["だましうち"]), make("ハピナス", ["だましうち"])]
    party2 = [make("カビゴン", ["だましうち"]), make("ハピナス", ["だましうち"])]
    battle = Battle(Trainer(party1), Trainer(party2, replacement_policy=policy2))
    party1[0].current_status.current_hp = 0
    party2[0].current_status.current_hp = 0

    battle.resolve_faints()

    assert seen_opponent == [0]
    assert battle.pokemon1 is party1[1] and battle.pokemon2 is party2[1]


# とんぼがえり・バトンタッチの交代先もreplacement_policyで選ぶ
@pytest.mark.parametrize("move_name, reason", [("とんぼがえり", "u_turn"), ("バトンタッチ", "baton_pass")])
def test_replacement_policy_on_self_switch(move_name, reason):
    calls = []

    def policy(battle, trainer, candidates, reason):
        calls.append(reason)
        return candidates[-1]

    party = [make("ハッサム", [move_name]), make("ハピナス", ["てっぺき"]), make("ハガネール", ["てっぺき"])]
    battle = Battle(Trainer(party, replacement_policy=policy), make("カビゴン", ["てっぺき"]), rng=random.Random(0))
    battle.MAX_TURNS = 1
    battle.start_battle()

    assert calls == [reason]
    assert battle.pokemon1 is party[2]


# 交代先に選べない個体を返すポリシーは誤り
def test_replacement_policy_invalid_choice_raises():
    party = [make("カビゴン", ["だましうち"]), make("ハピナス", ["だましうち"])]
    battle = Battle(Trainer(party, replacement_policy=lambda battle, trainer, candidates, reason: 0),
                    make("ハピナス", ["てっぺき"]))
    party[0].current_status.current_hp = 0

    with pytest.raises(ValueError):
        battle.resolve_faints()


# ---- 引き分け ----

# 同時全滅はdraw_winnerに渡したトレーナーの勝ち（ファクトリーでは相手を渡してプレイヤーの負けにする）
def test_draw_winner():
    trainer1 = Trainer([make("カビゴン", ["だましうち"])])
    trainer2 = Trainer([make("ハピナス", ["だましうち"])])
    battle = Battle(trainer1, trainer2)
    trainer1.active.current_status.current_hp = 0
    trainer2.active.current_status.current_hp = 0

    assert battle.get_winning_trainer() is None
    assert battle.get_winning_trainer(draw_winner=trainer2) is trainer2


def test_winning_trainer():
    trainer1 = Trainer([make("カビゴン", ["だましうち"])])
    trainer2 = Trainer([make("ハピナス", ["だましうち"])])
    battle = Battle(trainer1, trainer2)
    assert battle.get_winning_trainer() is None

    trainer2.active.current_status.current_hp = 0
    assert battle.get_winning_trainer(draw_winner=trainer2) is trainer1


# ---- イベント ----

# 対戦の経過は先発の登場で始まり、battle_endで終わる。HPの変化は途切れずに繋がり、瀕死の数も合う
@pytest.mark.parametrize("seed", range(20))
def test_events_are_consistent(seed):
    battle = run_seeded_battle(seed)
    events = battle.events

    assert [(event.kind, event.side, event.data["reason"]) for event in events[:2]] == [
        ("switch_in", 1, "lead"), ("switch_in", 2, "lead")]
    assert events[-1].kind == "battle_end"
    winner = battle.get_winning_trainer()
    assert events[-1].data["winner_side"] == (None if winner is None else battle.get_side(winner))

    hp = {}
    for side, trainer in ((1, battle.trainer1), (2, battle.trainer2)):
        for index, pokemon in enumerate(trainer.party):
            hp[(side, index)] = pokemon.status.hp
    for event in events:
        if event.kind == "hp":
            key = (event.side, event.data["party_index"])
            assert event.data["before"] == hp[key]
            hp[key] = event.data["after"]
    for side, trainer in ((1, battle.trainer1), (2, battle.trainer2)):
        for index, pokemon in enumerate(trainer.party):
            assert hp[(side, index)] == pokemon.current_status.current_hp

    faint_count = sum(1 for event in events if event.kind == "faint")
    fainted = sum(1 for trainer in (battle.trainer1, battle.trainer2) for pokemon in trainer.party
                  if pokemon.current_status.current_hp == 0)
    assert faint_count == fainted


# 技を出すたびにmoveとmove_resultが対になって記録される
def test_move_events_are_paired():
    battle = run_seeded_battle(0)
    kinds = [event.kind for event in battle.events if event.kind in ("move", "move_result")]
    assert kinds == ["move", "move_result"] * (len(kinds) // 2)


# record_events=Falseなら何も記録しない
def test_record_events_disabled():
    battle = Battle(make("カビゴン", ["だましうち"]), make("ハピナス", ["だましうち"]), record_events=False)
    battle.MAX_TURNS = 2
    battle.start_battle()
    assert battle.events == []


# ---- 1ターンずつの進行と、状態の複製 ----

def random_policies(trainer):
    trainer.switch_policy = random_switch_policy(0.15)
    return trainer


def make_random_battle(seed):
    rng = random.Random(seed)
    parties = []
    for _ in range(2):
        party = []
        for _ in range(3):
            party.append(Pokemon(rng.randrange(len(load_pokemon_data())), rng.randrange(4), rng=rng))
        parties.append(party)
    return Battle(random_policies(Trainer(parties[0])), random_policies(Trainer(parties[1])), rng=rng)


# 1ターンずつ進めても、start_battleで一気に進めたのと同じ対戦になる
@pytest.mark.parametrize("seed", range(10))
def test_stepping_equals_start_battle(seed):
    whole = make_random_battle(seed)
    whole.start_battle()

    stepped = make_random_battle(seed)
    stepped.begin_battle()
    for _ in range(whole.turn):
        assert not stepped.is_battle_over()
        is_over = stepped.play_turn()
    assert is_over
    assert event_tuples(stepped) == event_tuples(whole)[:-1]  # 最後の"battle_end"は run_to_end が記録する


# 複製は、乱数を渡さなければ元と同じ展開になる。複製を最後まで進めても、元の対戦は変わらない
@pytest.mark.parametrize("seed", range(40))
def test_clone_replays_and_does_not_touch_original(seed):
    battle = make_random_battle(seed)
    battle.begin_battle()
    endings = []
    while True:
        clone = battle.clone()
        # ポリシーは引き継がない
        for trainer in (clone.trainer1, clone.trainer2):
            assert (trainer.switch_policy, trainer.move_policy, trainer.replacement_policy) == (None, None, None)
            random_policies(trainer)
        clone.run_to_end()
        endings.append(event_tuples(clone))
        if battle.play_turn():
            break
    battle.record_event("battle_end")
    final = event_tuples(battle)[:-1]
    for ending in endings:
        assert ending[:-1] == final


# 違う乱数を渡せば、同じ状態から違う展開になる
def test_clone_with_other_rng_diverges():
    battle = make_random_battle(1)
    battle.begin_battle()
    endings = set()
    for seed in range(10):
        clone = battle.clone(random.Random(seed))
        clone.run_to_end()
        endings.add(str(event_tuples(clone)))
    assert len(endings) > 1 and battle.turn == 0


# 中から参照している、書き換わり得るものを全部集める
def collect_mutable(value, found):
    if value is None or isinstance(value, (int, float, str)) or id(value) in found:
        return found
    if isinstance(value, tuple):
        children = value
    else:
        found[id(value)] = value
        if isinstance(value, dict):
            children = value.values()
        elif isinstance(value, (list, set)):
            children = value
        else:
            children = vars(value).values() if hasattr(value, "__dict__") else ()
    for child in children:
        collect_mutable(child, found)
    return found


# 複製と元は、記録済みの出来事（書き換えない）以外に、共有しているものが無い
@pytest.mark.parametrize("seed", range(10))
def test_clone_shares_nothing(seed):
    battle = make_random_battle(seed)
    battle.begin_battle()
    for _ in range(4):
        if battle.play_turn():
            break
    clone = battle.clone()
    assert event_tuples(clone) == event_tuples(battle)
    for target in (battle, clone):
        target.trainer1.switch_policy = target.trainer2.switch_policy = None
        target.events = []
    shared = collect_mutable(battle, {}).keys() & collect_mutable(clone, {}).keys()
    assert not shared


# 個体どうしの参照（締め付けている相手）・場の技への参照は、複製の中のものを指す
def test_clone_keeps_references_inside():
    battle = Battle(make("カビゴン", ["のしかかり"]), make("ハガネール", ["だましうち"]), rng=random.Random(0))
    own = battle.pokemon1
    own.current_status.bound_by = battle.pokemon2
    own.current_status.choice_locked_move = own.moves[0]
    clone = battle.clone()
    assert clone.pokemon1.current_status.bound_by is clone.pokemon2
    assert clone.pokemon1.current_status.choice_locked_move is clone.pokemon1.moves[0]
    assert clone.pokemon1 is not own


# 行動を選ぶポリシーの中で複製し、選んだ技でターンの残りだけを進められる（探索の使い方）
def test_resolve_turn_from_policy():
    predictions = []

    def policy(battle, trainer, moves):
        clone = battle.clone()
        before = clone.turn
        move = clone.pokemon1.moves[trainer.active.moves.index(moves[0])]
        clone.resolve_turn(None, None, move, clone.select_move(clone.pokemon2))
        assert clone.turn == before == battle.turn
        predictions.append([pokemon.current_status.current_hp for pokemon in (clone.pokemon1, clone.pokemon2)])
        return moves[0]

    battle = Battle(Trainer([make("カビゴン", ["のしかかり", "ねむる"])], move_policy=policy),
                    make("ハガネール", ["てっぺき", "のしかかり"]), rng=random.Random(3))
    battle.begin_battle()
    for _ in range(3):
        battle.play_turn()
        actual = [pokemon.current_status.current_hp for pokemon in (battle.pokemon1, battle.pokemon2)]
        assert predictions[-1] == actual


# 瀕死の交代先を選ぶポリシーの中で複製し、交代した後の続きを進められる
def test_resolve_faints_from_policy():
    seen = []

    def policy(battle, trainer, candidates, reason):
        for index in candidates:
            clone = battle.clone()
            clone.trainer1.replacement_policy = lambda *args, chosen=index: chosen if chosen in args[2] else args[2][0]
            clone.resolve_faints()
            seen.append((index, clone.trainer1.active_index))
        return candidates[-1]

    team = Trainer([make("カビゴン", ["のしかかり"]), make("ハピナス", ["のしかかり"]), make("ハガネール", ["のしかかり"])],
                   replacement_policy=policy)
    battle = Battle(team, make("カビゴン", ["のしかかり"]), rng=random.Random(0))
    team.active.current_status.current_hp = 0
    battle.resolve_faints()
    assert seen == [(1, 1), (2, 2)]
    assert team.active_index == 2


# とんぼがえり・バトンタッチの交代先を選ぶポリシーの中で複製し、続きを進めると、元と同じ展開になる
# （相手が先に行動したとき・まだのとき・持ち物や特性・設置技が絡むときを含む）
@pytest.mark.parametrize("move_name", ["とんぼがえり", "バトンタッチ"])
def test_resume_self_switch_from_policy(move_name):
    def choose_last(battle, trainer, candidates, reason):
        return candidates[-1]

    compared = {True: 0, False: 0}
    for seed in range(60):
        clones = []

        def policy(battle, trainer, candidates, reason):
            if reason != "faint":
                clone = battle.clone()
                clone.trainer1.replacement_policy = clone.trainer2.replacement_policy = choose_last
                own = clone.trainer1 if trainer is battle.trainer1 else clone.trainer2
                opponent_acts = clone.will_still_act(clone.get_opponent(own.active))
                is_over = clone.resume_self_switch(own, candidates[-1], reason)
                clones.append((battle.turn, clone, is_over, opponent_acts))
            return candidates[-1]

        battle = make_random_battle(seed)
        for trainer in (battle.trainer1, battle.trainer2):
            trainer.switch_policy, trainer.replacement_policy = None, policy
            for pokemon in trainer.party:
                pokemon.moves[0] = create_move(move_id_of(move_name))
        battle.begin_battle()
        is_over = False
        while not is_over and battle.turn < 30:
            is_over = battle.play_turn()
            # 複製では、とんぼがえり自体の"move_result"だけが記録されない
            actual = [entry for entry in event_tuples(battle) if entry[1] != "move_result"]
            for turn, clone, clone_is_over, opponent_acts in clones:
                if turn == battle.turn:
                    assert [entry for entry in event_tuples(clone) if entry[1] != "move_result"] == actual
                    assert clone_is_over == is_over
                    assert clone.rng.getstate() == battle.rng.getstate()
                    compared[opponent_acts] += 1
    assert min(compared.values()) > 30


# 乱数を省略しても複製できる。複製できないものが状態に紛れ込んだら、黙って共有せずにエラーになる
def test_clone_without_rng_and_with_unsupported_value():
    battle = Battle(make("カビゴン", ["のしかかり"]), make("ハガネール", ["のしかかり"]))
    assert battle.clone().pokemon1.name == "カビゴン"
    battle.pokemon1.current_status.extra = lambda: None
    with pytest.raises(TypeError):
        battle.clone()
