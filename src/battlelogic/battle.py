import random
from typing import List, Optional, Tuple

from ability.abilityfactory import create_ability
from ability.base_ability import NO_ABILITY, BaseAbility
from battlelogic.accuracy import check_hit
from battlelogic.cloning import clone_object
from battlelogic.damage import calculate_confusion_damage, calculate_damage, roll_critical
from battlelogic.events import BattleEvent
from battlelogic.stat_stage import StatStages, accuracy_stage_multiplier, stage_multiplier
from battlelogic.type_chart import (TYPE_ID_FLYING, TYPE_ID_GHOST, TYPE_ID_NORMAL, get_effectiveness, get_move_effectiveness,
                                    get_multiplier)
from battlelogic.volatile import get_volatile_names
from move.base_move import CATEGORY_PHYSICAL, CATEGORY_SPECIAL, CATEGORY_STATUS, DREAM_EATER_MOVE_ID, BaseMove
from move.movefactory import create_move
from move.recharge import Recharge
from move.struggle import Struggle
from pokemon import Pokemon, PokemonStatus
from readpokemondata import load_type_data
from trainer import Trainer

# わるあがきのID（技一覧に存在しない技）
STRUGGLE_ID = -1
MIMIC_ID = 117  # ものまね
# まねっこで出せない技のID（第4世代仕様）
COPYCAT_UNCOPYABLE_MOVE_IDS = {
    STRUGGLE_ID, 31, 33, 51, 65, 69,  # わるあがき・ミラーコート・きあいパンチ・こらえる・まもる・カウンター
    96, 116, MIMIC_ID, 155, 169, 219,  # みきり・まねっこ・ものまね・みちづれ・ねごと・トリック
}
# ものまねで写せない技のID（第4世代仕様）
MIMIC_UNCOPYABLE_MOVE_IDS = {STRUGGLE_ID, MIMIC_ID}
# コピーした技のPPは元の最大PPに関わらず固定でこの値になる
COPIED_MOVE_PP = 5

# 状態異常の効果値（第4世代仕様）
POISON_DAMAGE_RATIO = 1 / 8
# もうどくのダメージは最大HPの(カウンタ)/16。カウンタは15で頭打ちになる
TOXIC_DAMAGE_DENOMINATOR = 16
TOXIC_COUNTER_MAX = 15
BURN_DAMAGE_RATIO = 1 / 16
PARALYSIS_FULL_PARA_CHANCE = 0.25
FREEZE_THAW_CHANCE = 0.2
# こんらんの自傷確率（第4世代は1/2。第7世代以降の1/3とは異なる）
CONFUSION_SELF_HIT_CHANCE = 1 / 2
# まひ状態の素早さ倍率（第4世代仕様）
PARALYSIS_SPEED_MULTIPLIER = 0.25

# のろい（ゴーストタイプ使用時）の効果値
CURSE_DAMAGE_RATIO = 1 / 4
# じゅうでんの持続。使ったターンの終わりと次のターンの終わりに1ずつ減る
CHARGE_DURATION = 2
# たくわえるの上限回数
STOCKPILE_MAX = 3

# 天候ダメージ（すなあらし・あられ）の効果値と、免疫となるタイプID
WEATHER_DAMAGE_RATIO = 1 / 16
WEATHER_IMMUNE_TYPE_IDS = {
    "sandstorm": {8, 12, 16},  # じめん、いわ、はがね
    "hail": {5},  # こおり
}
WEATHER_DURATION = 5

# タイプによって、その状態異常にならないタイプID（もうどくは"poison"として判定する）
STATUS_IMMUNE_TYPE_IDS = {
    "poison": {7, 16},  # どく、はがね
    "burn": {1},  # ほのお
    "freeze": {5},  # こおり
}

# 天候によって必ず命中する技・命中率が変わる技（idで個別に判定する）
THUNDER_ID = 124  # かみなり
BLIZZARD_ID = 82  # ふぶき
SOLAR_BEAM_ID = 19  # ソーラービーム

# 設置技の効果値。まきびしは層数(1〜3)に応じてダメージ割合が変わる
STEALTH_ROCK_DAMAGE_RATIO = 1 / 8
SPIKES_DAMAGE_RATIOS = {1: 1 / 8, 2: 1 / 6, 3: 1 / 4}
TYPE_ID_ROCK = 12
TYPE_ID_POISON = 7

# 壁（リフレクター・ひかりのかべ）の持続ターン数
SCREEN_DURATION = 5
# しんぴのまもりの持続ターン数（使ったターンを含めて5ターン）
SAFEGUARD_DURATION = 5
# かわらわりは攻撃前に相手の場の壁を破壊する
BRICK_BREAK_ID = 77

# まもる・みきり・こらえる（本編仕様で連続成功の可否を共通の1つのカウンタで管理する）
PROTECT_FAMILY_MOVE_IDS = {51, 65, 96}  # こらえる、まもる、みきり
# 連続成功するたびに次回の成功率が1/2倍になっていき、1/8で下げ止まる（第4世代仕様。1/3ずつ下がるのは第6世代以降）
PROTECT_STALL_SUCCESS_RATIO = 1 / 2
PROTECT_STALL_MIN_SUCCESS_CHANCE = 1 / 8

# しめつけ系の技（まきつく・すなじごく・うずしお・マグマストーム）の毎ターンのダメージ（第4世代仕様）
BIND_DAMAGE_RATIO = 1 / 16
# あくむの毎ターンのダメージ
NIGHTMARE_DAMAGE_RATIO = 1 / 4
# ちょうはつ・アンコール・かなしばりの継続ターン数の範囲（第4世代仕様。使ったターンの終わりから1ずつ減る）
TAUNT_TURNS_RANGE = (3, 5)
ENCORE_TURNS_RANGE = (4, 8)
DISABLE_TURNS_RANGE = (4, 7)
# でんじふゆうの継続ターン数
MAGNET_RISE_DURATION = 5
# うらみで減らすPP（第4世代仕様）
SPITE_PP_REDUCTION = 4
# みらいよちは使ったターンを含めて3回目のターン終了時に攻撃する
FUTURE_SIGHT_DELAY = 3
# のみこむの回復量（たくわえた回数ごとの最大HPに対する割合）
SWALLOW_HEAL_RATIOS = {1: 1 / 4, 2: 1 / 2, 3: 1.0}
# アンコールで固定できない技（アンコール自身）。ものまね・わるあがきも固定できない
ENCORE_ID = 164
# みがわりで払うHPの、最大HPに対する割合
SUBSTITUTE_HP_RATIO = 1 / 4
# 相手に向けた効果のうち、みがわりを無視して届くもの（第4世代仕様: ほえる・ちょうはつ・アンコール・かなしばり・
# いちゃもん・うらみ・メロメロ・みやぶる）
SUBSTITUTE_BYPASS_EFFECT_KINDS = {"force_switch", "taunt", "encore", "disable", "torment", "spite", "attract", "identify"}

# 相手に向けた技のほかに、相手がプレッシャーならPPが余分に減る効果（第4世代仕様: 相手の場・場全体・相手を参照する技。
# 自分・自分の場に向けた技（壁・しんぴのまもり等）は減らない）
PRESSURE_EFFECT_KINDS = {"set_hazard", "set_weather", "clear_stats", "perish_song", "trick_room", "psych_up",
                         "type_change_resist"}

# 何も変わらなくても失敗にならない変化技の効果（能力ランクが元から同じでも、くろいきり・じこあんじは成功する）
ALWAYS_SUCCESSFUL_EFFECT_KINDS = {"clear_stats", "psych_up"}
# 変化技が何かを変えたかどうかを見るとき（_get_effect_state）に、比べない値（成功・失敗に関わらず変わる・変わらない内部の記録）
EFFECT_STATE_IGNORED_FIELDS = {"protect_stall_counter", "used_move_ids", "last_move_used_type"}

# ねをはる・アクアリングの毎ターンの回復量と、やどりぎのタネで毎ターン奪うHP（いずれも最大HPに対する割合）
INGRAIN_HEAL_RATIO = 1 / 16
AQUA_RING_HEAL_RATIO = 1 / 16
LEECH_SEED_DRAIN_RATIO = 1 / 8
TYPE_ID_GRASS = 4
# どのタイプでもない技のタイプ名（第4世代ののろい）。タイプの一覧・相性表には無い
TYPE_NAME_NONE = "???"
# あくびは使ったターンと次のターンの終わりに1ずつ減り、0になった時点でねむる
YAWN_DURATION = 2
# ねむるでねむるターン数（行動できないターン数。はやおきなら半分）
REST_SLEEP_TURNS = 2
# ほろびのうたは使ったターンの終わりにカウント3になり、以降毎ターン1ずつ減ってカウント0になったターンの終わりに瀕死になる
# (使ったターンを含めて4回目のターン終了時)
PERISH_SONG_DURATION = 4
# メロメロ状態で動けなくなる確率
INFATUATION_IMMOBILIZE_CHANCE = 1 / 2
# トリックルームは使ったターンを含めて5ターン続く
TRICK_ROOM_DURATION = 5
# ねむり状態で行動できないターン数の範囲（第4世代仕様。1〜3ターンになったのは第5世代以降）
SLEEP_TURNS_RANGE = (1, 4)
# はねやすめの回復量（最大HPに対する割合）
ROOST_HEAL_RATIO = 1 / 2
# つぼをつくで上がるランクと、その対象になる能力
ACUPRESSURE_STAGES = 2
ACUPRESSURE_STATS = ("atk", "defense", "spatk", "spdef", "spd", "accuracy", "evasion")


class Battle:
    # 現在HPはBattleではなくPokemon側(current_status.current_hp)で管理する
    # (交代しても引き継がれる状態のため)
    # side1/side2はTrainerを渡す想定だが、単体のPokemonを渡した場合は
    # 手持ち1体だけのTrainerとして扱う（今までのBattle(pokemon1, pokemon2)呼び出しと互換）
    # rngは対戦中の乱数（random.Randomのインスタンス）。シードを固定したrandom.Randomを渡せば同じ対戦を再現できる。
    # 省略すると、毎回違う乱数を新しく作る
    # record_events=Falseなら、対戦の経過（self.events）を記録しない（大量に対戦を回すときの速度のため）
    def __init__(self, side1, side2, rng=None, record_events: bool = True):
        self.trainer1: Trainer = side1 if isinstance(side1, Trainer) else Trainer([side1])
        self.trainer2: Trainer = side2 if isinstance(side2, Trainer) else Trainer([side2])
        self.rng = rng if rng is not None else random.Random()

        # 対戦の経過（BattleEventのリスト）と、今のターン数（対戦開始時の処理は0ターン目）
        self.record_events = record_events
        self.events: list = []
        self.turn = 0
        # 前回イベントを記録した時点の、手持ち全員のHP・状態異常・持ち物。差分から"hp"等のイベントを作る
        self._last_snapshot = self._take_snapshot()

        self.stages1 = StatStages()
        self.stages2 = StatStages()

        # 天候（None/"sun"/"rain"/"sandstorm"/"hail"）と残りターン数
        self.weather = None
        self.weather_turns_remaining = 0

        # トリックルームの残りターン数（0なら無し）。0より大きい間は、同じ優先度の中で素早さの遅い順に行動する
        self.trick_room_turns_remaining = 0

        # 今処理している攻撃を、みがわりが受け止めた相手（Noneなら無し）。攻撃で身代わりが壊れた場合も、
        # その攻撃の追加効果・持ち物の効果（おうじゃのしるし等）は本体に届かないため、攻撃の処理中だけ保持する
        self.substitute_absorbed_target = None

        # 場で最後に使われた技のID（どちらが使ったかは問わない）。まねっこが出す技を決めるのに使う。
        # まねっこ・ねごとが呼び出した技ではなく、まねっこ・ねごと自身を記録する。まだ誰も技を使っていなければNone
        self.last_used_move_id = None

        # 場の個体の能力ランク・一時的な状態と天候も、前回記録した時点との差分で変化を拾う（record_state_changes）
        self._last_active_states = {1: self._get_active_state(1), 2: self._get_active_state(2)}
        self._last_weather = self.weather

    # 双方が回復技しか選ばない等でHPが減らないケースがあるため、無限ループ防止に上限を設ける
    MAX_TURNS = 1000

    # 場に出ている現在の1体目。手持ちが交代してもここは常に「今出ている個体」を指す
    @property
    def pokemon1(self) -> Pokemon:
        return self.trainer1.active

    # 場に出ている現在の2体目
    @property
    def pokemon2(self) -> Pokemon:
        return self.trainer2.active

    # 対戦を、開始から決着（またはターン上限）まで行う
    def start_battle(self):
        self.begin_battle()
        self.run_to_end()

    # 対戦開始時の処理。先発を出し、特性・持ち物を発動させる
    def begin_battle(self):
        for trainer in (self.trainer1, self.trainer2):
            self.record_switch_in(trainer, "lead")
        # 対戦開始時に場に出ている両者の特性（いかく・すなおこし等）を発動させる
        self.activate_switch_in_abilities([self.pokemon1, self.pokemon2])
        self.activate_held_items_on_field()
        self.record_state_changes()

    # 今の状態から、決着するか、あとMAX_TURNSターン経つまで進める（begin_battleの後、またはターンとターンの間で呼ぶ）
    def run_to_end(self):
        for _ in range(self.MAX_TURNS):
            if self.play_turn():
                break

        winner = self.get_winning_trainer()
        self.record_event("battle_end", data={
            "winner_side": None if winner is None else self.get_side(winner),
            "is_draw": self.trainer1.is_defeated() and self.trainer2.is_defeated(),
        })

    # 1ターン進める。対戦が終わればTrueを返す
    def play_turn(self) -> bool:
        self.start_turn()
        return self.resolve_turn(*self.choose_actions())

    # ターンの頭の処理（行動を選ぶ前まで）
    def start_turn(self):
        self.turn += 1
        self.record_event("turn_start")
        # まもる・みきり・こらえる・ひるみの効果は使ったそのターン限りなので、新しいターンの頭でリセットする
        # (後攻の技でひるんだ先攻側が、次のターンに行動不能にならないようにするため、ひるみもここで解除する)
        for pokemon in (self.pokemon1, self.pokemon2):
            pokemon.current_status.is_protected = False
            pokemon.current_status.is_enduring = False
            pokemon.current_status.is_flinched = False
            pokemon.current_status.has_moved_this_turn = False
            pokemon.current_status.selected_move_this_turn = None
            pokemon.current_status.damaged_by_this_turn = None
            pokemon.current_status.last_damage_taken_this_turn = 0
            pokemon.current_status.last_damage_category_this_turn = None
            pokemon.current_status.turns_on_field += 1

    # 両者の行動を、Trainerのポリシーに聞いて決める。(交代先1, 交代先2, 技1, 技2)を返す。交代先と技は、どちらか一方がNone
    def choose_actions(self):
        # 手動で交代するかどうかを先に決め、交代しない側だけが技を選ぶ
        switch1 = self.choose_switch(self.trainer1)
        switch2 = self.choose_switch(self.trainer2)
        move1 = self.select_move(self.pokemon1) if switch1 is None else None #技のインスタンスが入っている
        move2 = self.select_move(self.pokemon2) if switch2 is None else None #技のインスタンスが入っている
        return switch1, switch2, move1, move2

    # 決まった行動でターンの残りを最後まで進める。対戦が終わればTrueを返す
    # 引数はchoose_actionsの戻り値と同じ。技は、この対戦の場の個体が持っているインスタンス（select_moveの戻り値等）を渡す
    # ポリシーの中で複製した対戦（clone）は、start_turnまで済んでいるので、ここから進められる
    def resolve_turn(self, switch1, switch2, move1, move2) -> bool:
        # ふいうちが「相手が攻撃技を選んだか」を見られるよう、選んだ技を記録しておく
        self.pokemon1.current_status.selected_move_this_turn = move1
        self.pokemon2.current_status.selected_move_this_turn = move2

        if switch1 is not None or switch2 is not None:
            # 片方だけが交代する場合の、技を出す側（両者が交代するなら誰も技を出さない）
            mover = self.pokemon1 if move1 is not None else self.pokemon2
            mover_move = move1 if move1 is not None else move2
            # 交代は技より先に行う（おいうちは交代する相手に、交代の前に当たる）
            if self.perform_manual_switches(switch1, switch2, move1, move2):
                return True
            # 技を出す側が、おいうちで既に行動した・ほえる等で入れ替わった場合は、もう行動しない
            if (mover_move is not None and not mover.current_status.has_moved_this_turn
                    and mover in (self.pokemon1, self.pokemon2)):
                if self.execute_move_action(mover, mover_move):
                    return True
        else:
            first_mover, second_mover = self.get_attacker_and_defender(move1, move2)  # 優先度→素早さで先行後攻を取得
            first_move = move1 if first_mover is self.pokemon1 else move2
            second_move = move2 if first_mover is self.pokemon1 else move1
            second_trainer = self.trainer1 if second_mover is self.pokemon1 else self.trainer2

            if self.execute_move_action(first_mover, first_move):
                return True

            # 後攻側が先攻の技（ほえる等）で別の個体に入れ替わっていたら、入れ替わった個体は今ターン行動しない
            # (後攻側が瀕死になっていた場合は、execute_move_actionの中で行動せずに終わる)
            if second_trainer.active is second_mover:
                if self.execute_move_action(second_mover, second_move):
                    return True

        return self.process_end_of_turn()

    # 今の状態の複製を作る。複製を進めても、元の対戦には影響しない（探索で先を試すため）
    # - Trainerのポリシーは引き継がない（Agent・観測の記録まで複製しないため）。必要なら、作った後に設定する
    # - rngを渡せば、複製はその乱数を使う。省略すると今の乱数の状態を写すので、同じ行動なら元と同じ展開になる
    # - 複製してよいのは、ターンとターンの間・行動を選ぶとき（続きはresolve_turn）・瀕死の交代先を選ぶとき
    #   （続きはresolve_faints）・とんぼがえり/バトンタッチの交代先を選ぶとき（続きはresume_self_switch）
    def clone(self, rng: Optional[random.Random] = None) -> "Battle":
        if rng is None:
            rng = random.Random()
            rng.setstate(self.rng.getstate())
        # 差し替えるものを先に「複製済み」として登録しておく
        memo = {id(self.rng): rng, id(self.events): list(self.events)}
        for trainer in (self.trainer1, self.trainer2):
            for policy in (trainer.switch_policy, trainer.move_policy, trainer.replacement_policy):
                if policy is not None:
                    memo[id(policy)] = None
        return clone_object(self, memo)

    # とんぼがえり・バトンタッチの交代先を選ぶところから、そのターンの残りを最後まで進める。対戦が終わればTrueを返す
    # trainerが技を使った側、reasonは"u_turn"/"baton_pass"。replacement_policyの中で複製した対戦（clone）の続きに使う
    # 普通の進行は技の処理の奥（perform_self_switch等）から戻ってくるので、ここには来ない。
    # 交代の後に残っている処理（技の後始末 → 相手の行動 → ターン終了時の処理）を、同じ順番で行う
    def resume_self_switch(self, trainer: Trainer, new_index: int, reason: str) -> bool:
        # 技の後始末。身代わりが受けた記録は技の処理中だけのもの。まねっこが参照する「前に使われた技」はこの技になる
        self.substitute_absorbed_target = None
        self.last_used_move_id = trainer.active.current_status.last_move_used_id
        self.switch_in(trainer, new_index, baton_pass=reason == "baton_pass", reason=reason)
        self.activate_held_items_on_field()
        self.record_state_changes()
        if self.is_battle_over():
            return True
        # 相手がまだ行動していなければ、選んでいた技を、出てきた個体に向けて出す
        opponent = self.get_opponent(trainer.active)
        if self.will_still_act(opponent):
            if self.execute_move_action(opponent, opponent.current_status.selected_move_this_turn):
                return True
        return self.process_end_of_turn()

    # ターン終了時の処理。対戦が終われば（全滅した側がいれば）Trueを返す
    # 決着を調べるタイミングは、プラチナの解析（pret/pokeplatinum の battle_controller_player.c）に合わせている
    # 本編どおり、瀕死になった個体の代わりはターン終了時の処理が全部終わってから出す
    # (ターンの途中で瀕死になった個体は、ターン終了時の処理を受けない。各処理が瀕死の個体を飛ばす)
    def process_end_of_turn(self) -> bool:
        # はねやすめで無くしたひこうタイプは、そのターンの終わりに戻る
        for pokemon in (self.pokemon1, self.pokemon2):
            self.restore_roost_types(pokemon)

        # 処理の順番は第4世代仕様（Pokémon Showdownの第4世代の実装に合わせている）
        # 1. 壁・しんぴのまもり・天候。天候は先に残りターンを減らすので、終わるターンにはダメージが無い
        self.tick_screens()
        self.tick_weather()
        self.apply_end_of_turn_weather_damage()
        if self.finish_end_of_turn_step():
            return True

        # 2. 場の個体ごとの処理。先に行動する側の処理を全部終えてから、もう片方の処理をする
        for pokemon in self.get_speed_order():
            # ねをはる・アクアリングの回復 → かそく等の特性 → たべのこし・くろいヘドロ → やどりぎのタネ
            # → どく・やけど・あくむ・のろい・しめつけのダメージ
            # 本編では1つ処理するごとに決着を調べるので、先の個体が倒れて全滅したら、後の個体は処理を受けない
            # （両者がどくで倒れるHPでも、先に処理される側だけが倒れて負けになる）
            for apply_step in (self.apply_end_of_turn_recovery, self.apply_end_of_turn_abilities,
                               self.apply_end_of_turn_items, self.apply_end_of_turn_leech_seed,
                               self.apply_end_of_turn_status_damage):
                apply_step([pokemon])
                if self.is_battle_over():
                    self.record_state_changes()
                    return True
            # かなしばり・アンコール・ちょうはつ・でんじふゆう・あくびの残りターン → どくどくだま
            self.tick_volatile_statuses([pokemon])
            self.apply_end_of_turn_orbs([pokemon])
        self.tick_charge()
        if self.finish_end_of_turn_step():
            return True

        # 3. みらいよちの攻撃。本編ではここから先は最後にだけ決着を調べるので、全滅してもほろびのうたまで処理する
        # （みらいよちで片方が、ほろびのうたでもう片方が全滅すれば、同時全滅になる）
        self.apply_future_sight()
        self.finish_end_of_turn_step()

        # 4. ほろびのうたのカウント、トリックルームの残りターン
        self.apply_perish_song()
        self.tick_trick_room()
        if self.finish_end_of_turn_step():
            return True

        # 瀕死になった個体の代わりを出す（設置技もここで発動する）
        self.resolve_faints()
        return self.is_battle_over()

    # ターン終了時の各処理の対象。targetsを省略すると、場に出ている両者を先に行動する順に処理する
    def get_end_of_turn_targets(self, targets):
        return self.get_speed_order() if targets is None else targets

    # ターン終了時の処理の区切りごとに、きのみ等の発動と記録をする。対戦が終わっていればTrueを返す
    def finish_end_of_turn_step(self) -> bool:
        self.activate_held_items_on_field()
        self.record_state_changes()
        return self.is_battle_over()

    # どちらかのトレーナーが全滅していれば対戦は終了（get_winner()は引き分けの場合Noneを返すため、
    # 「決着したか」の判定にはget_winner()ではなくこちらを使う）
    def is_battle_over(self) -> bool:
        return self.trainer1.is_defeated() or self.trainer2.is_defeated()

    # 場に出ているポケモンが瀕死なら、交代先（trainer.replacement_policyで選ぶ）に交代させる
    # (交代先も設置技等で瀕死になる可能性があるため、生きている個体が出るか手持ちが尽きるまで繰り返す)
    # 両者が同時に瀕死になった場合は、本編どおり相手の交代先を見ずに選べるよう、両者が選び終えてから交代する
    # また相手の交代先が出る前に特性（いかく等）が発動しないよう、特性は両者の交代が済んでからまとめて発動させる
    def resolve_faints(self):
        switched_trainers = []
        while True:
            choices = []
            for trainer in (self.trainer1, self.trainer2):
                if self.is_fainted(trainer.active) and not trainer.is_defeated():
                    next_index = self.choose_replacement(trainer, "faint")
                    if next_index is not None:
                        choices.append((trainer, next_index))
            if not choices:
                break
            for trainer, next_index in choices:
                self.switch_in(trainer, next_index, activate_ability=False, reason="faint")
                if trainer not in switched_trainers:
                    switched_trainers.append(trainer)

        if switched_trainers:
            self.activate_switch_in_abilities([trainer.active for trainer in switched_trainers])
            self.activate_held_items_on_field()
            self.record_state_changes()

    # trainerが瀕死・とんぼがえり・バトンタッチで次に出す個体の、手持ちのインデックスを返す（交代先がいなければNone）
    # reasonは"faint"/"u_turn"/"baton_pass"。trainer.replacement_policyがNoneなら手持ち順で最初の生存個体を選ぶ
    def choose_replacement(self, trainer: Trainer, reason: str):
        candidates = trainer.find_switch_candidates()
        if not candidates:
            return None
        if trainer.replacement_policy is None:
            return candidates[0]
        index = trainer.replacement_policy(self, trainer, candidates, reason)
        # 交代先は必ず出さなければならないので、不正な値は手動交代のように無視せず誤りとして扱う
        if index not in candidates:
            raise ValueError(f"replacement_policy returned {index!r}, which is not in {candidates!r}")
        return index

    # pokemonがmoveを出し、その結果（持ち物の発動）を処理する。対戦が終わればTrueを返す
    # 瀕死になった個体の代わりはターン終了時に出すので、ここでは交代させない。
    # 瀕死の個体は行動せず、相手が瀕死なら相手に向けた技は失敗する（use_moveで判定する）
    def execute_move_action(self, pokemon: Pokemon, move: BaseMove) -> bool:
        if self.is_fainted(pokemon):
            return self.is_battle_over()
        trainer = self.get_trainer(pokemon)
        side = self.get_side(trainer)
        party_index = trainer.active_index
        # check_action_blockerが反動硬直・ひるみ・状態異常（ねむり/こおり/まひ/こんらん）による行動不能を
        # まとめて判定する。行動不能ならその技は不発のまま次に進む
        blocker = self.check_action_blocker(pokemon, move)
        if blocker is None:
            # こんらんの自傷等、行動できるかの判定で起きた変化を、技より前のイベントとして記録する
            self.record_state_changes()
            self.use_move(pokemon, self.get_opponent(pokemon), move)
        else:
            # げきりん・あばれるの固定中に行動できなければ、こんらんせずに固定が解ける
            self.end_rampage(pokemon)
            # 溜め技の溜め中に行動できなければ、技は中断され、隠れていた個体は姿を現す
            self.end_charge(pokemon)
            self.record_state_changes()
            self.record_event("cant_move", side, {"party_index": party_index, "reason": blocker})
        pokemon.current_status.has_moved_this_turn = True
        # HPが減った・状態異常になった・能力が下がった等で、きのみ・しろいハーブが発動する
        self.activate_held_items_on_field()
        self.record_state_changes()
        return self.is_battle_over()

    # ---- 手動の交代 ----

    # pokemonが自分の意思で交代できるかどうか。溜め中・げきりん等の固定中・反動で動けないターンは交代できず、
    # くろいまなざし・しめつけ系の技・ねをはる・相手のありじごく/じりょくでも交代できない
    def can_switch_out(self, pokemon: Pokemon) -> bool:
        status = pokemon.current_status
        if status.charging_move is not None or status.rampage_move is not None or status.must_recharge:
            return False
        if self.is_trapped(pokemon):
            return False
        opponent = self.get_opponent(pokemon)
        if not self.is_fainted(opponent) and self.get_ability(opponent).traps_opponent(self, pokemon):
            return False
        return True

    # trainerがこのターン手動で交代するなら、交代先の手持ちのインデックスを返す（交代しないならNone）
    # 交代の判断はtrainer.switch_policyに任せ、交代できない状態・交代先として不正なインデックスなら交代しない
    def choose_switch(self, trainer: Trainer):
        if trainer.switch_policy is None or not self.can_switch_out(trainer.active):
            return None
        candidates = trainer.find_switch_candidates()
        if not candidates:
            return None
        index = trainer.switch_policy(self, trainer)
        if index not in candidates:
            return None
        return index

    # 手動の交代を、技より先に行う。対戦が終われば（おいうちで決着がついた等）Trueを返す
    # 相手がおいうちを選んでいれば、交代する前に威力2倍のおいうちを受ける（瀕死になれば交代しない）
    # 両者が交代する場合は、素早さが高い方から交代する（同速ならランダム）
    def perform_manual_switches(self, switch1, switch2, move1, move2) -> bool:
        switches = [(self.trainer1, self.pokemon1, switch1, move2), (self.trainer2, self.pokemon2, switch2, move1)]
        switches = [entry for entry in switches if entry[2] is not None]
        switches.sort(key=lambda entry: (self.get_effective_speed(entry[1]), self.rng.random()), reverse=True)

        for trainer, outgoing, new_index, opponent_move in switches:
            if opponent_move is not None and opponent_move.hits_switching_target:
                opponent = self.get_opponent(outgoing)
                outgoing.current_status.is_switching_out = True
                battle_over = self.execute_move_action(opponent, opponent_move)
                outgoing.current_status.is_switching_out = False
                if battle_over:
                    return True
                # おいうちで瀕死になった場合は交代しない（代わりの個体はターン終了時に出る）
                if self.is_fainted(outgoing):
                    continue

            self.switch_in(trainer, new_index)
            self.activate_held_items_on_field()
            # 交代先が設置技で瀕死になった場合も、代わりの個体はターン終了時に出る
            if self.is_battle_over():
                return True
        return False

    # 場に出たpokemonsの特性を、素早さが高い順に発動させる（同速ならランダム）
    def activate_switch_in_abilities(self, pokemons):
        ordered = sorted(pokemons, key=lambda p: (self.get_effective_speed(p), self.rng.random()), reverse=True)
        for pokemon in ordered:
            if pokemon is not self.pokemon1 and pokemon is not self.pokemon2:
                continue
            if self.is_fainted(pokemon):
                continue
            self.get_ability(pokemon).on_switch_in(self, pokemon)

    # trainerの場のポケモンをnew_indexの個体に交代させる。能力ランクをリセットし、設置技の効果を適用する
    # activate_ability=Falseなら、場に出た時の特性は呼び出し側でまとめて発動させる
    # baton_pass=Trueなら、能力ランク・こんらん等のバトンタッチで引き継がれる状態を交代先に引き継ぐ
    # reasonはイベントに記録する交代の理由（"manual"/"faint"/"u_turn"/"baton_pass"/"forced"）
    def switch_in(self, trainer: Trainer, new_index: int, activate_ability: bool = True, baton_pass: bool = False,
                  reason: str = "manual"):
        # 交代の前に起きた変化（とんぼがえりのダメージ等）を、交代より前のイベントとして記録しておく
        self.record_state_changes()
        outgoing = trainer.active
        outgoing_status = outgoing.current_status

        # バトンタッチで引き継ぐ状態（第4世代仕様: 能力ランク・こんらん・のろい・くろいまなざし・でんじふゆう・いえき・
        # みがわり・ねをはる・アクアリング・やどりぎのタネ・ほろびのうた）
        passed_stages = self.get_stages(outgoing) if baton_pass else None
        passed_status = {
            "confusion_turns_remaining": outgoing_status.confusion_turns_remaining,
            "is_cursed": outgoing_status.is_cursed,
            "trapped_by": outgoing_status.trapped_by,
            "magnet_rise_turns_remaining": outgoing_status.magnet_rise_turns_remaining,
            "is_ability_suppressed": outgoing_status.is_ability_suppressed,
            "substitute_hp": outgoing_status.substitute_hp,
            "is_ingrained": outgoing_status.is_ingrained,
            "has_aqua_ring": outgoing_status.has_aqua_ring,
            "is_seeded": outgoing_status.is_seeded,
            "perish_turns_remaining": outgoing_status.perish_turns_remaining,
        } if baton_pass else None
        passed_power_trick = baton_pass and outgoing_status.is_power_trick_active

        # しぜんかいふく等、場を退く時に発動する特性（瀕死で退く場合は発動しない）
        if not self.is_fainted(outgoing):
            self.get_ability(outgoing).on_switch_out(self, outgoing)
        # はねやすめで無くしたひこうタイプは、場を退くと戻る
        # (変身した後にはねやすめを使った場合に、変身後のタイプで元の姿のタイプを上書きしないよう、変身より先に戻す)
        self.restore_roost_types(outgoing)
        # ものまねで写した技・へんしんで変身した姿は、場を退くと元に戻る
        # (トレースした後に変身した場合に、トレースした特性→トレースの順で戻るよう、トレースより先に戻す)
        self.restore_copied_state(outgoing)
        # トレースでコピーした特性は、場を退くと元のトレースに戻る
        if outgoing_status.ability_before_trace is not None:
            outgoing.ability = outgoing_status.ability_before_trace
            outgoing_status.ability_before_trace = None
        # みやぶるの「見破られた」状態、まもる・みきり・こらえるの連続成功カウンタは、場を退くと解除される
        outgoing_status.is_identified = False
        outgoing_status.protect_stall_counter = 0
        # もうどくは交代してももうどくのままだが、ダメージのカウンタは最初に戻る
        if outgoing_status.toxic_counter > 0:
            outgoing_status.toxic_counter = 1
        # こんらん・じゅうでん・のろい・たくわえる・いえきの効果も、場を退くと解除される
        outgoing_status.confusion_turns_remaining = 0
        outgoing_status.charge_turns_remaining = 0
        outgoing_status.is_cursed = False
        outgoing_status.stockpile_count = 0
        outgoing_status.is_ability_suppressed = False
        # こだわり系の持ち物による技の固定と、メトロノームの連続使用回数も、場を退くと解除される
        outgoing_status.choice_locked_move = None
        outgoing_status.consecutive_move_count = 0
        # 交代・拘束・技の制限に関する状態も、場を退くと解除される
        self.clear_volatile_statuses(outgoing)
        # 退いた個体が締め付けていた・逃げられなくしていた・メロメロにしていた相手は解放される
        # (くろいまなざしは、バトンタッチで退いた場合だけ第4世代仕様で交代先が引き続き逃げられなくする)
        opponent_trainer = self.trainer2 if trainer is self.trainer1 else self.trainer1
        opponent_status = opponent_trainer.active.current_status
        if opponent_status.bound_by is outgoing:
            opponent_status.bound_turns_remaining = 0
            opponent_status.bound_by = None
        if opponent_status.trapped_by is outgoing:
            opponent_status.trapped_by = trainer.party[new_index] if baton_pass else None
        if opponent_status.infatuated_by is outgoing:
            opponent_status.infatuated_by = None

        trainer.active_index = new_index
        self.record_switch_in(trainer, reason)
        # 場に出てきた個体は、このターンまだ行動しておらず技も選んでいない（前に場にいたときの値が残らないようにする）
        trainer.active.current_status.has_moved_this_turn = False
        trainer.active.current_status.selected_move_this_turn = None
        new_stages = passed_stages if passed_stages is not None else StatStages()
        if trainer is self.trainer1:
            self.stages1 = new_stages
        else:
            self.stages2 = new_stages
        if passed_status is not None:
            for name, value in passed_status.items():
                setattr(trainer.active.current_status, name, value)
        # パワートリックをバトンタッチで引き継いだ場合は、交代先の攻撃と防御の実数値を入れ替える
        if passed_power_trick:
            self.perform_power_trick(trainer.active)
        # 能力ランク・一時的な状態の変化は、出てきた時点（バトンタッチで引き継いだ後）からの差分で記録する
        side = self.get_side(trainer)
        self._last_active_states[side] = self._get_active_state(side)
        self.apply_entry_hazards(trainer)
        if not self.is_fainted(trainer.active):
            if activate_ability:
                self.get_ability(trainer.active).on_switch_in(self, trainer.active)
            # どくびしでどくになった直後にラムのみで回復する、といった持ち物の発動
            # (いかくで下がった攻撃をしろいハーブで戻す等、特性の発動後に判定する)
            self.activate_held_items_on_field()
        self.record_state_changes()

    # trainerが持つ罠(ステルスロック・まきびし・どくびし)を、今場に出ている個体に適用する
    def apply_entry_hazards(self, trainer: Trainer):
        pokemon = trainer.active
        if self.is_fainted(pokemon):
            return

        # ひこうタイプ・ふゆうは地面にいないので、まきびし・どくびしを受けない（くろいてっきゅうを持っていれば受ける）
        is_grounded = self.is_grounded(pokemon)

        if trainer.spikes > 0 and is_grounded:
            ratio = SPIKES_DAMAGE_RATIOS[trainer.spikes]
            damage = max(1, int(pokemon.status.hp * ratio))
            self.apply_indirect_damage(pokemon, damage)

        if trainer.stealth_rock:
            effectiveness = get_effectiveness(TYPE_ID_ROCK, pokemon.type1, pokemon.type2)
            damage = max(1, int(pokemon.status.hp * STEALTH_ROCK_DAMAGE_RATIO * effectiveness))
            self.apply_indirect_damage(pokemon, damage)

        if trainer.toxic_spikes > 0 and is_grounded:
            if TYPE_ID_POISON in (pokemon.type1, pokemon.type2):
                # どくタイプが出ると、どくびしはその場から消滅する
                trainer.toxic_spikes = 0
            elif (pokemon.current_status.status_condition is None and self.can_receive_status(pokemon, "poison")
                  and not self.has_substitute(pokemon) and not self.is_safeguarded(pokemon) and not self.get_ability(pokemon).prevents_indirect_damage):
                # 1層ならどく、2層ならもうどくになる
                # しんぴのまもりの場、マジックガード・バトンタッチで引き継いだみがわり（第4世代だけの仕様）ならどくにならない
                self.inflict_poison(pokemon, badly=trainer.toxic_spikes >= 2)

    # pokemonが地面にいるかどうか（まきびし・どくびしを受けるか）。くろいてっきゅうを持っている、
    # またはねをはるで根を張っていれば常に地面にいる扱い
    def is_grounded(self, pokemon: Pokemon) -> bool:
        if pokemon.is_forced_grounded:
            return True
        if pokemon.current_status.magnet_rise_turns_remaining > 0:
            return False
        if self.get_ability(pokemon).is_levitating:
            return False
        return TYPE_ID_FLYING not in (pokemon.type1, pokemon.type2)

    # pokemonの今有効な特性。いえきで消されていれば「特性なし」(NO_ABILITY)を返す
    def get_ability(self, pokemon: Pokemon) -> BaseAbility:
        if pokemon.current_status.is_ability_suppressed:
            return NO_ABILITY
        return pokemon.ability

    # sourceの技・特性の効果を受けるtargetの特性。sourceがかたやぶりなら、受ける側で働く特性(is_breakable)を無視する
    def get_target_ability(self, target: Pokemon, source: Pokemon = None) -> BaseAbility:
        ability = self.get_ability(target)
        if source is None or source is target:
            return ability
        if ability.is_breakable and self.get_ability(source).ignores_target_ability:
            return NO_ABILITY
        return ability

    # pokemonの対戦相手（場に出ている方）
    def get_opponent(self, pokemon: Pokemon) -> Pokemon:
        if pokemon is self.pokemon1:
            return self.pokemon2
        if pokemon is self.pokemon2:
            return self.pokemon1
        raise ValueError("pokemon is not part of this battle")

    # 天候の効果を判定する時に使う天候。場にノーてんきのポケモンがいれば、天候は無いものとして扱う
    # (天候そのものは消えず、ターン経過も続く)
    def get_effective_weather(self):
        for pokemon in (self.pokemon1, self.pokemon2):
            if not self.is_fainted(pokemon) and self.get_ability(pokemon).negates_weather:
                return None
        return self.weather

    # pokemonがconditionの状態異常にかかるかどうか（タイプ・特性による無効化）
    # sourceがかたやぶりなら特性は無視するが、タイプによる無効化は無視できない
    def can_receive_status(self, pokemon: Pokemon, condition: str, source: Pokemon = None) -> bool:
        if self.is_status_immune_by_type(pokemon, condition):
            return False
        return self.get_target_ability(pokemon, source).can_receive_status(self, pokemon, condition)

    def is_status_immune_by_type(self, pokemon: Pokemon, condition: str) -> bool:
        immune_type_ids = STATUS_IMMUNE_TYPE_IDS.get(condition, ())
        return pokemon.type1 in immune_type_ids or pokemon.type2 in immune_type_ids

    # conditionの状態異常にならなかったのが、タイプではなく特性（ふみん・めんえき等）のせいなら、その特性が判明したことを記録する
    def reveal_status_immunity_ability(self, pokemon: Pokemon, condition: str, source: Pokemon = None):
        if self.is_status_immune_by_type(pokemon, condition):
            return
        ability = self.get_target_ability(pokemon, source)
        if not ability.can_receive_status(self, pokemon, condition):
            self.reveal_ability(pokemon, ability)

    # targetのトレーナー（罠等を管理している側）を返す
    def get_trainer(self, target: Pokemon) -> Trainer:
        if target is self.pokemon1:
            return self.trainer1
        if target is self.pokemon2:
            return self.trainer2
        raise ValueError("target is not part of this battle")

    # hazard_typeをtrainerの場に設置する（まきびしは3層、どくびしは2層まで重ねがけできる）
    def add_hazard(self, trainer: Trainer, hazard_type: str):
        if hazard_type == "stealth_rock":
            trainer.stealth_rock = True
        elif hazard_type == "spikes":
            trainer.spikes = min(3, trainer.spikes + 1)
        elif hazard_type == "toxic_spikes":
            trainer.toxic_spikes = min(2, trainer.toxic_spikes + 1)

    # 壁(リフレクター/ひかりのかべ)をtrainerの場に張る（5ターン継続。使ったポケモンがひかりのねんどを持っていれば8ターン）
    # 同じ壁が既に効果中なら失敗する（残りターンは延びない）
    def set_screen(self, trainer: Trainer, screen_type: str, user: Pokemon = None):
        duration = SCREEN_DURATION
        if user is not None:
            duration = user.held_item.get_screen_duration(duration)

        if screen_type == "reflect" and trainer.reflect_turns_remaining <= 0:
            trainer.reflect_turns_remaining = duration
            trainer.reflect_duration = duration
        elif screen_type == "light_screen" and trainer.light_screen_turns_remaining <= 0:
            trainer.light_screen_turns_remaining = duration
            trainer.light_screen_duration = duration

    # trainerの場の壁(リフレクター/ひかりのかべ)を壊す（かわらわり）
    def break_screens(self, trainer: Trainer):
        trainer.reflect_turns_remaining = 0
        trainer.light_screen_turns_remaining = 0

    # 両トレーナーの壁・しんぴのまもりの残りターンを1減らす
    def tick_screens(self):
        for trainer in (self.trainer1, self.trainer2):
            if trainer.reflect_turns_remaining > 0:
                trainer.reflect_turns_remaining -= 1
            if trainer.light_screen_turns_remaining > 0:
                trainer.light_screen_turns_remaining -= 1
            if trainer.safeguard_turns_remaining > 0:
                trainer.safeguard_turns_remaining -= 1

    # しんぴのまもり: trainerの場を5ターンの間、相手からの状態異常・こんらんから守る。既に効果中なら失敗する
    def set_safeguard(self, trainer: Trainer):
        if trainer.safeguard_turns_remaining > 0:
            return
        trainer.safeguard_turns_remaining = SAFEGUARD_DURATION

    # pokemonがこのターン、まだこれから行動するかどうか（しっぺがえし・フォーカスレンズの判定に使う）
    # 既に行動した個体のほか、このターンに交代で出てきた個体（技を選んでいない）も、もう行動しない
    def will_still_act(self, pokemon: Pokemon) -> bool:
        status = pokemon.current_status
        return status.selected_move_this_turn is not None and not status.has_moved_this_turn

    # pokemonの場がしんぴのまもりで守られているか
    def is_safeguarded(self, pokemon: Pokemon) -> bool:
        return self.get_trainer(pokemon).safeguard_turns_remaining > 0

    # moveのカテゴリに対応する壁が、defenderの場に張られているかどうか
    def is_screen_active(self, defender: Pokemon, move: BaseMove) -> bool:
        trainer = self.get_trainer(defender)
        if move.category == CATEGORY_PHYSICAL:
            return trainer.reflect_turns_remaining > 0
        if move.category == CATEGORY_SPECIAL:
            return trainer.light_screen_turns_remaining > 0
        return False

    # pokemonが今ターン行動できるかどうかを判定する。判定と同時に必要な状態更新も行う
    # (反動硬直・ひるみの解除、ねむり/こおりの残りターン処理、まひの判定、こんらんの自傷など)
    # moveはこのターン使おうとしている技（ねごとのように、ねむり状態でも使える技の判定に使う）
    def can_act(self, pokemon: Pokemon, move: BaseMove = None) -> bool:
        return self.check_action_blocker(pokemon, move) is None

    # can_actの本体。行動できない理由（"cant_move"イベントのreason）を返す。行動できるならNone
    def check_action_blocker(self, pokemon: Pokemon, move: BaseMove = None) -> Optional[str]:
        status = pokemon.current_status
        ability = self.get_ability(pokemon)

        # みちづれ・おんねんは「次に自分が行動しようとするまで」有効なので、行動しようとした時点で解除する
        status.is_destiny_bond_active = False
        status.is_grudge_active = False

        # なまけ: 行動した次のターンはなまけて行動できない（反動硬直のターンと重なった場合は硬直も解除される）
        if not ability.on_before_action(self, pokemon):
            status.must_recharge = False
            return "truant"

        # 反動硬直中（はかいこうせん等を使った直後）は必ず行動不能。このターン限りなので解除する
        if status.must_recharge:
            status.must_recharge = False
            return "recharge"

        # ひるみは1ターンだけの行動不能。判定と同時に解除する
        if status.is_flinched:
            status.is_flinched = False
            # ふくつのこころ: ひるむと素早さが上がる
            ability.on_flinched(self, pokemon)
            return "flinch"

        condition = status.status_condition

        if condition == "sleep":
            if status.sleep_turns_remaining <= 0:
                status.status_condition = None
            else:
                # はやおきなら残りターンが2倍の速さで減る
                status.sleep_turns_remaining -= ability.sleep_turn_decrement
                # ねごとはねむったまま使える
                if move is None or not move.usable_while_asleep:
                    return "sleep"

        # フレアドライブはこおり状態でも使え、自分のこおりが解ける
        if condition == "freeze":
            if (move is not None and move.thaws_user) or self.rng.random() < FREEZE_THAW_CHANCE:
                status.status_condition = None
            else:
                return "freeze"

        # こんらんはstatus_conditionとは別枠なので、どく・まひ等と重複していても判定する
        # 残りターンが尽きていれば、このターンの行動前に解ける
        if status.confusion_turns_remaining > 0:
            status.confusion_turns_remaining -= 1
            if status.confusion_turns_remaining > 0 and self.rng.random() < CONFUSION_SELF_HIT_CHANCE:
                self.apply_damage(pokemon, calculate_confusion_damage(pokemon, self.get_stages(pokemon), self.rng))
                return "confusion"

        # メロメロ状態なら、1/2の確率で動けない
        if status.infatuated_by is not None and self.rng.random() < INFATUATION_IMMOBILIZE_CHANCE:
            return "infatuation"

        # マジックガードは第4世代だけの仕様で、まひで動けなくなることが無い（素早さは下がる）
        if (condition == "paralysis" and not ability.prevents_indirect_damage
                and self.rng.random() < PARALYSIS_FULL_PARA_CHANCE):
            return "paralysis"

        return None

    # 両者が瀕死でなければ、どく・やけどの残りHPダメージをこのターンの終わりに適用する
    def apply_end_of_turn_status_damage(self, targets=None):
        for pokemon in self.get_end_of_turn_targets(targets):
            if self.is_fainted(pokemon):
                continue
            condition = pokemon.current_status.status_condition
            # ポイズンヒール・たいねつは、どく・やけどのダメージの代わりに独自の処理をする
            if condition in ("poison", "burn") and self.get_ability(pokemon).on_residual_status(self, pokemon, condition):
                pass
            elif condition == "poison" and pokemon.current_status.toxic_counter > 0:
                damage = max(1, pokemon.status.hp * pokemon.current_status.toxic_counter // TOXIC_DAMAGE_DENOMINATOR)
                self.apply_indirect_damage(pokemon, damage)
            elif condition == "poison":
                damage = max(1, int(pokemon.status.hp * POISON_DAMAGE_RATIO))
                self.apply_indirect_damage(pokemon, damage)
            elif condition == "burn":
                damage = max(1, int(pokemon.status.hp * BURN_DAMAGE_RATIO))
                self.apply_indirect_damage(pokemon, damage)
            # もうどくのカウンタは、ポイズンヒールでダメージを受けなかったターンも増える
            if condition == "poison" and 0 < pokemon.current_status.toxic_counter < TOXIC_COUNTER_MAX:
                pokemon.current_status.toxic_counter += 1

            # あくむ状態なら、ねむっている間は最大HPの1/4を失う（目覚めていれば解除される）
            status = pokemon.current_status
            if status.has_nightmare and status.status_condition != "sleep":
                status.has_nightmare = False
            if status.has_nightmare and not self.is_fainted(pokemon):
                self.apply_indirect_damage(pokemon, max(1, int(pokemon.status.hp * NIGHTMARE_DAMAGE_RATIO)))

            # のろい状態なら、どく・やけどとは別に最大HPの1/4を失う
            if pokemon.current_status.is_cursed and not self.is_fainted(pokemon):
                damage = max(1, int(pokemon.status.hp * CURSE_DAMAGE_RATIO))
                self.apply_indirect_damage(pokemon, damage)

            # しめつけ系の技で締め付けられていれば、最大HPの1/16を失う
            if status.bound_turns_remaining > 0 and not self.is_fainted(pokemon):
                self.apply_indirect_damage(pokemon, max(1, int(pokemon.status.hp * BIND_DAMAGE_RATIO)))
                status.bound_turns_remaining -= 1
                if status.bound_turns_remaining <= 0:
                    status.bound_by = None

    # 天候を変える（5ターン継続）。にほんばれ・あまごい・すなあらし・あられから呼ばれる
    # 使ったポケモンが対応する岩（あついいわ・しめったいわ・つめたいいわ）を持っていれば8ターン継続する
    # permanent=True（すなおこし・ゆきふらし）なら、第4世代仕様でターン経過では終わらない（残りターンをNoneにする）
    # 技で今と同じ天候にしようとすると失敗する（残りターンは延びず、特性による永続の天候も縮まない）
    # 特性なら、技による同じ天候を永続に変えられる（第4世代仕様）
    def set_weather(self, weather, user: Pokemon = None, permanent: bool = False):
        if self.weather == weather and not permanent:
            return
        self.weather = weather
        self.weather_turns_remaining = WEATHER_DURATION
        if permanent:
            self.weather_turns_remaining = None
        elif user is not None:
            self.weather_turns_remaining = user.held_item.get_weather_duration(weather, WEATHER_DURATION)

    # 天候の残りターンを1減らし、0になったら天候を晴天(なし)に戻す
    def tick_weather(self):
        if self.weather is None or self.weather_turns_remaining is None:
            return
        self.weather_turns_remaining -= 1
        if self.weather_turns_remaining <= 0:
            self.weather = None

    # 天候で発動する特性（あめうけざら・アイスボディ・かんそうはだ）を処理し、
    # すなあらし・あられの間、免疫タイプ・特性（すながくれ等）以外に毎ターン終了時ダメージを与える
    def apply_end_of_turn_weather_damage(self):
        weather = self.get_effective_weather()
        if weather is None:
            return
        immune_type_ids = WEATHER_IMMUNE_TYPE_IDS.get(weather)

        for pokemon in self.get_speed_order():
            if self.is_fainted(pokemon):
                continue
            self.get_ability(pokemon).on_weather_residual(self, pokemon, weather)
            if immune_type_ids is None:
                continue
            if pokemon.type1 in immune_type_ids or pokemon.type2 in immune_type_ids:
                continue
            if weather in self.get_ability(pokemon).weather_immunities:
                continue
            damage = max(1, int(pokemon.status.hp * WEATHER_DAMAGE_RATIO))
            self.apply_indirect_damage(pokemon, damage)

    # ターン終了時に発動する特性（うるおいボディ・かそく・スロースタート）
    def apply_end_of_turn_abilities(self, targets=None):
        for pokemon in self.get_end_of_turn_targets(targets):
            if self.is_fainted(pokemon):
                continue
            self.get_ability(pokemon).on_end_of_turn(self, pokemon)

    # attackerが持つ技のうちPPが残っているものから1つ選ぶ。全て0ならわるあがきを選ぶ
    # 溜め中（ソーラービーム等の1ターン目を終えた状態）なら、選択せず溜めていた技を強制的に返す
    # かなしばり・ちょうはつ・いちゃもんで選べない技は除き、アンコール中はその技しか選べない
    # 選べる技の中からどれを選ぶかはトレーナーのmove_policyに聞く（Noneならランダムに選ぶ）
    def select_move(self, attacker: Pokemon) -> BaseMove:
        status = attacker.current_status
        if status.charging_move is not None:
            return status.charging_move
        # げきりん・あばれるで固定されていれば、固定が終わるまでその技を出し続ける
        if status.rampage_move is not None:
            return status.rampage_move
        # はかいこうせん等の反動で動けないターンは、技を選ばない（本編では選ぶ画面が出ない）
        if status.must_recharge:
            return Recharge()

        # アンコールで固定されていれば、その技しか選べない（PPが尽きるか技構成から消えたらアンコールが解ける）
        # その技が かなしばり・ちょうはつ・いちゃもんで使えない間は、わるあがきになる（アンコールは解けない）
        encore_move = status.encore_move
        if encore_move is not None:
            if encore_move.current_pp > 0 and any(move is encore_move for move in attacker.moves):
                return encore_move if self.is_move_selectable(attacker, encore_move) else Struggle()
            status.encore_move = None
            status.encore_turns_remaining = 0

        # こだわり系の持ち物で技が固定されていれば、その技しか選べない（PPが尽きたらわるあがき）
        # ものまね等で固定された技が技構成から消えた・こだわり系の持ち物の効果が無くなった（はたきおとす・ぶきよう等）なら、固定を解除する
        locked_move = status.choice_locked_move
        if locked_move is not None:
            if attacker.held_item.locks_move and any(move is locked_move for move in attacker.moves):
                if locked_move.current_pp > 0 and self.is_move_selectable(attacker, locked_move):
                    return locked_move
                return Struggle()
            status.choice_locked_move = None

        usable_moves = self.get_usable_moves(attacker)
        if not usable_moves:
            return Struggle()
        trainer = self.get_trainer(attacker)
        if trainer.move_policy is None:
            return self.rng.choice(usable_moves)
        chosen = trainer.move_policy(self, trainer, usable_moves)
        # 技は必ず選ばなければならないので、不正な値は手動交代のように無視せず誤りとして扱う
        if not any(move is chosen for move in usable_moves):
            raise ValueError(f"move_policy returned {chosen!r}, which is not a selectable move")
        return chosen

    # 固定されていないときに、pokemonが選べる技（PPが残っていて、かなしばり・ちょうはつ・いちゃもんの制限を受けない技）の一覧
    def get_usable_moves(self, pokemon: Pokemon) -> List[BaseMove]:
        return [move for move in pokemon.moves if move.current_pp > 0 and self.is_move_selectable(pokemon, move)]

    # pokemonがこのターンに出せる技の一覧と、それが固定されているか（選ぶ余地が無いか）を、状態を書き換えずに返す。
    # select_moveと同じ順で判定する（溜め技・げきりん等→反動→アンコール→こだわり系→制限）。一覧が空ならわるあがき。
    # Agentに「このターンに選べる行動」を見せるために使う
    def get_selectable_moves(self, pokemon: Pokemon) -> Tuple[List[BaseMove], bool]:
        status = pokemon.current_status
        if status.charging_move is not None:
            return [status.charging_move], True
        if status.rampage_move is not None:
            return [status.rampage_move], True
        if status.must_recharge:
            return [Recharge()], True
        encore_move = status.encore_move
        if encore_move is not None and encore_move.current_pp > 0 and any(move is encore_move for move in pokemon.moves):
            if self.is_move_selectable(pokemon, encore_move):
                return [encore_move], True
            return [], True
        locked_move = status.choice_locked_move
        if locked_move is not None and pokemon.held_item.locks_move and any(move is locked_move for move in pokemon.moves):
            if locked_move.current_pp > 0 and self.is_move_selectable(pokemon, locked_move):
                return [locked_move], True
            return [], True
        return self.get_usable_moves(pokemon), False

    # かなしばり・ちょうはつ・いちゃもんの制限を受けず、pokemonがmoveを選べるかどうか（PPの残りは見ない）
    def is_move_selectable(self, pokemon: Pokemon, move: BaseMove) -> bool:
        return self.get_move_restriction(pokemon, move) is None

    # pokemonがmoveを選べない・出せない理由（かなしばり・ちょうはつ・いちゃもん）を返す。制限が無ければNone
    def get_move_restriction(self, pokemon: Pokemon, move: BaseMove) -> Optional[str]:
        status = pokemon.current_status
        if status.disabled_move is move:
            return "disabled"
        if status.taunt_turns_remaining > 0 and move.category == CATEGORY_STATUS:
            return "taunted"
        if status.is_tormented and move.id == status.last_move_used_id:
            return "tormented"
        return None

    # まず技の優先度を比較し、同じ優先度なら素早さを比較して先攻・後攻を決める（同速なら五分五分でランダム）
    # トリックルームの間は、同じ優先度の中で素早さの遅い方が先に行動する（せんせいのツメは今まで通り先に行動できる）
    def get_attacker_and_defender(self, move1: BaseMove, move2: BaseMove):
        if move1.priority != move2.priority:
            if move1.priority > move2.priority:
                return self.pokemon1, self.pokemon2
            return self.pokemon2, self.pokemon1

        # せんせいのツメは、同じ優先度の中でだけ20%の確率で先に行動できる（両方発動した場合は素早さで比べる）
        quick_claw1 = self.pokemon1.held_item.try_move_first(self)
        quick_claw2 = self.pokemon2.held_item.try_move_first(self)
        if quick_claw1 != quick_claw2:
            if quick_claw1:
                return self.pokemon1, self.pokemon2
            return self.pokemon2, self.pokemon1

        return self.get_speed_order()

    # 場に出ている両者を、素早さの速い順に返す（同速なら五分五分でランダム。ターン終了時の処理の順番にも使う）
    def get_speed_order(self):
        speed1 = self.get_effective_speed(self.pokemon1)
        speed2 = self.get_effective_speed(self.pokemon2)
        # トリックルームの間は、素早さの遅い方が先に行動する
        if self.trick_room_turns_remaining > 0:
            speed1, speed2 = -speed1, -speed2
        if speed1 > speed2:
            return self.pokemon1, self.pokemon2
        if speed2 > speed1:
            return self.pokemon2, self.pokemon1
        return self.rng.sample([self.pokemon1, self.pokemon2], 2)

    # 素早さランク・持ち物（こだわりスカーフ1.5倍・くろいてっきゅう1/2）・特性（すいすい等）・まひ(1/4)を反映した、
    # 行動順の判定に使う素早さを返す
    def get_effective_speed(self, pokemon: Pokemon) -> int:
        ability = self.get_ability(pokemon)
        speed = int(pokemon.status.spd * stage_multiplier(self.get_stages(pokemon).spd))
        speed = int(speed * pokemon.held_item.get_speed_multiplier())
        speed = int(speed * ability.get_speed_multiplier(self, pokemon))
        if pokemon.current_status.status_condition == "paralysis" and not ability.ignores_paralysis_speed_drop:
            speed = int(speed * PARALYSIS_SPEED_MULTIPLIER)
        return speed

    # targetがpokemon1/pokemon2のどちらかを見て、対応する残りHPを返す
    def get_current_hp(self, target: Pokemon) -> int:
        if target is not self.pokemon1 and target is not self.pokemon2:
            raise ValueError("target is not part of this battle")
        return target.current_status.current_hp

    # targetの残りHPからdamage分を引く（0未満にはならない）
    def apply_damage(self, target: Pokemon, damage: int):
        if target is not self.pokemon1 and target is not self.pokemon2:
            raise ValueError("target is not part of this battle")
        target.current_status.current_hp = max(0, target.current_status.current_hp - damage)

    # 技による攻撃以外の、状態異常・天候・罠・反動・持ち物等によるダメージ。マジックガードなら受けない
    # 実際にダメージを受けたかどうかを返す
    def apply_indirect_damage(self, target: Pokemon, damage: int) -> bool:
        if self.get_ability(target).prevents_indirect_damage:
            return False
        self.apply_damage(target, damage)
        return True

    # 残りHPが0以下なら瀕死。交代でベンチに下がった後の個体にも呼べるよう、
    # get_current_hpの「今場に出ているか」チェックは経由せず直接HPを見る
    def is_fainted(self, target: Pokemon) -> bool:
        return target.current_status.current_hp <= 0

    # 天候・命中率/回避率ランクを考慮した実際の命中率を返す
    # hitrate=0は「必ず命中する」という既存の規約なので、必中にしたい場合はそのまま流用できる
    def get_effective_hitrate(self, move: BaseMove, attacker: Pokemon, defender: Pokemon) -> int:
        # ノーガード: 自分が出す技・自分が受ける技は必ず命中する
        if self.is_no_guard_active(attacker, defender):
            return 0

        # 一撃必殺技の命中率は「30＋（自分のレベル−相手のレベル）」で、命中率・回避率のランクや持ち物・特性の補正を受けない
        # (相手の方がレベルが高い場合は、命中判定の前に失敗する。_resolve_move_hitで判定する)
        if move.is_ohko:
            return max(1, min(100, move.hitrate + attacker.level - defender.level))

        weather = self.get_effective_weather()
        base_hitrate = move.hitrate
        if move.id == THUNDER_ID:
            if weather == "rain":
                base_hitrate = 0
            elif weather == "sun":
                base_hitrate = 50
        elif move.id == BLIZZARD_ID and weather == "hail":
            base_hitrate = 0

        if base_hitrate == 0:
            return 0

        # みやぶるで見破られている相手には、回避ランクを無視して命中判定する
        accuracy_stage = self.get_stages(attacker).accuracy
        if defender.current_status.is_identified:
            evasion_stage = 0
        else:
            evasion_stage = self.get_stages(defender).evasion

        combined_stage = max(-6, min(6, accuracy_stage - evasion_stage))
        effective_hitrate = base_hitrate * accuracy_stage_multiplier(combined_stage)

        # 持ち物による命中率の補正。フォーカスレンズは相手が既にこのターン行動していれば発動する
        effective_hitrate *= attacker.held_item.get_accuracy_multiplier(self, attacker, defender)
        effective_hitrate *= defender.held_item.get_received_accuracy_multiplier()

        # 特性による命中率の補正（はりきり・すながくれ・ゆきがくれ）
        effective_hitrate *= self.get_ability(attacker).get_accuracy_multiplier(attacker, move)
        effective_hitrate *= self.get_target_ability(defender, attacker).get_evasion_multiplier(self, defender)

        # hitrate=0は「必中」を表す既存の規約と衝突しないよう、下限を1にクランプする
        return max(1, min(100, round(effective_hitrate)))

    # attacker・defenderのどちらかがノーガードかどうか
    def is_no_guard_active(self, attacker: Pokemon, defender: Pokemon) -> bool:
        return self.get_ability(attacker).always_hits or self.get_ability(defender).always_hits

    # move.min_hits/max_hitsから今回のヒット回数を決める
    # 2〜5回攻撃(ボーンラッシュ等)は3/8, 3/8, 1/8, 1/8という第4世代仕様の確率分布、それ以外(固定回数)はそのまま使う
    def roll_hit_count(self, move: BaseMove) -> int:
        if move.min_hits == 2 and move.max_hits == 5:
            return self.rng.choices([2, 3, 4, 5], weights=[3, 3, 1, 1])[0]
        return self.rng.randint(move.min_hits, move.max_hits)

    # attackerがdefenderにmoveを撃つ。命中判定→(変化技でなければ)ダメージ計算・適用の順で行い、結果を返す
    # 複数回攻撃技は命中判定を1回だけ行い、そのあと決めたヒット回数分ダメージを繰り返し与える（相手が瀕死になったら打ち切り）
    def use_move(self, attacker: Pokemon, defender: Pokemon, move: BaseMove) -> dict:
        result = {"hit": False, "damage": 0, "effectiveness": 1.0, "hit_count": 0, "charging": False,
                  "blocked_by_protect": False, "blocked_by_ability": False, "blocked_by_substitute": False,
                  "hit_substitute": False, "missed": False, "failed": False}

        # 1ターン目（溜め開始）かどうか。charging_moveが同じ技を指していれば、今回は2ターン目(攻撃)
        is_releasing_charge = attacker.current_status.charging_move is move
        # げきりん・あばれるの2ターン目以降かどうか（固定中はPPを消費せず、アンコール等の判定も受けない）
        is_continuing_rampage = attacker.current_status.rampage_move is move

        # 技を選んだ後、行動する前にアンコール・かなしばり・ちょうはつ・いちゃもんを受けた場合の処理
        # (わるあがきや溜め技の2ターン目のように、技構成から選んだのではない技は対象外)
        if not is_releasing_charge and not is_continuing_rampage and any(m is move for m in attacker.moves):
            # アンコールされていれば、選んでいた技の代わりに固定された技を使う
            encore_move = attacker.current_status.encore_move
            if encore_move is not None and encore_move.current_pp > 0:
                move = encore_move
            # 使えなくなった技は失敗する（PPは減らない）
            # 本編では「ちょうはつされて〇〇が出せない」のように技の名前が出るので、出せなかった技も記録する
            if not self.is_move_selectable(attacker, move):
                self.record_move_event("cant_move", attacker, move, reason=self.get_move_restriction(attacker, move))
                return result

        # 実際に出す技が決まった所で記録する（アンコールされていれば、選んだ技ではなく固定された技になる）
        side, _ = self.locate(attacker)
        self.record_move_event("move", attacker, move)

        # メトロノーム用に、同じ技を連続で使ったターン数を数える（溜め技の溜めターン・攻撃ターンもそれぞれ1ターンとして数える）
        if attacker.current_status.last_move_used_id == move.id:
            attacker.current_status.consecutive_move_count += 1
        else:
            attacker.current_status.consecutive_move_count = 0

        # ものまね・アンコール・かなしばり等が参照できるよう、使った技のIDを記録しておく
        attacker.current_status.last_move_used_id = move.id
        # とっておきの判定用に、場に出てから技構成の中のどの技を使ったかを記録しておく
        if any(m is move for m in attacker.moves):
            attacker.current_status.used_move_ids.add(move.id)

        # まもる・みきり・こらえる以外の技を使ったら、連続成功カウンタをリセットする
        if move.id not in PROTECT_FAMILY_MOVE_IDS:
            attacker.current_status.protect_stall_counter = 0

        # ねごとの判定用に、この技を出す前からこだわり系の持ち物で固定されていたかを残しておく
        was_choice_locked = attacker.held_item.locks_move and attacker.current_status.choice_locked_move is not None
        # こだわり系の持ち物を持っていれば、最初に出した技に固定される（わるあがき等、技構成に無い技は対象外）
        if attacker.held_item.locks_move and any(m is move for m in attacker.moves):
            attacker.current_status.choice_locked_move = move

        result = self._execute_move(attacker, defender, move, result, was_choice_locked=was_choice_locked)
        # まねっこが参照するのは「前に使われた技」なので、技の処理が終わってから記録する
        self.last_used_move_id = move.id
        # 変化技が、防がれた・外れた・効果が無い以外の理由で何も起こさなかったら「失敗した」とする
        if move.category == CATEGORY_STATUS and not result["hit"] and not (
                result["charging"] or result["missed"] or result["blocked_by_protect"] or result["blocked_by_ability"]
                or result["blocked_by_substitute"] or result["effectiveness"] == 0):
            result["failed"] = True
        self.record_state_changes()
        self.record_event("move_result", side, dict(result))
        return result

    # use_moveのうち、PPの消費・溜めターン・自分が瀕死になる処理・技の固定と、技の本体の処理
    # まねっこが出す技もここを通すので、溜め技・げきりん等も普通に選んだときと同じように働く
    # (その場合はconsumes_pp=False。出した技のPPは減らない)
    # was_choice_lockedは、この技を出す前からこだわり系の持ち物で固定されていたか（ねごとの判定に使う）
    def _execute_move(self, attacker: Pokemon, defender: Pokemon, move: BaseMove, result: dict,
                      consumes_pp: bool = True, was_choice_locked: bool = False) -> dict:
        is_releasing_charge = attacker.current_status.charging_move is move
        is_continuing_rampage = attacker.current_status.rampage_move is move
        # テクスチャー2が参照できるよう、実際に出した技のタイプを記録しておく（外れた・防がれた技も含む）
        attacker.current_status.last_move_used_type = move.type

        # ソーラービームは晴れの間だけ、溜めターンを省略していきなり攻撃する
        skip_charge_turn = move.id == SOLAR_BEAM_ID and self.get_effective_weather() == "sun"

        # パワフルハーブを持っていれば、1回だけ溜めターンを省略する（晴れのソーラービーム等、元々溜めない場合は消費しない）
        if (move.requires_charge_turn and not is_releasing_charge and not skip_charge_turn
                and attacker.held_item.try_skip_charge_turn(self, attacker)):
            skip_charge_turn = True

        if move.requires_charge_turn and not is_releasing_charge and not skip_charge_turn:
            # 溜めターン: PPだけ消費し、攻撃せずに次のターンに備える（あなをほる等は回避状態にもなる）
            if consumes_pp:
                self.consume_pp(attacker, defender, move)
            attacker.current_status.charging_move = move
            if move.charge_is_invulnerable:
                attacker.current_status.is_invulnerable = True
            result["charging"] = True
            return result

        if is_releasing_charge:
            # 2ターン目: 溜め状態・回避状態を解除して攻撃に移る（PPは1ターン目で消費済みなのでここでは減らさない）
            self.end_charge(attacker)
        elif is_continuing_rampage:
            # げきりん・あばれるの2ターン目以降は、PPを消費しない
            pass
        elif consumes_pp:
            # PPは命中/失敗に関わらず、使った時点で1消費する
            self.consume_pp(attacker, defender, move)

        # 相手が既に瀕死（先に行動した側の技・反動等で倒れ、代わりがまだ出ていない）なら、相手に向けた技は失敗する
        if self.is_fainted(defender) and self.is_move_blocked_by_protect(move, attacker):
            return result

        # だいばくはつは、場にしめりけのポケモンがいると失敗する（PPは消費し、自分も瀕死にならない）
        if move.is_explosive and self.is_explosion_prevented(attacker):
            return result

        # おきみやげ・だいばくはつ等は命中・失敗に関わらず、使った時点で自分が瀕死になる（第4世代仕様）
        if move.user_faints_on_use:
            attacker.current_status.current_hp = 0

        # げきりん・あばれるは、最初に使った時点で2〜3ターンの間その技に固定される
        if move.is_rampage and not is_continuing_rampage:
            attacker.current_status.rampage_move = move
            attacker.current_status.rampage_turns_remaining = self.rng.randint(2, 3)

        if move.calls_own_random_move:
            # ねごと: 自分の他の技をランダムに1つ呼び出して使う
            # こだわり系の持ち物で固定された後（最初の1回は使える）・アンコール中は失敗する（第4世代仕様）
            if not was_choice_locked and attacker.current_status.encore_move is None:
                result = self.perform_sleep_talk(attacker, defender, move, result)
        elif move.copies_last_used_move:
            # まねっこ: 場で最後に使われた技をその場で出す
            result = self.perform_copycat(attacker, defender, move, result)
        elif move.is_delayed_attack:
            # みらいよち: このターンは攻撃せず、2ターン後に攻撃する
            result = self.perform_future_sight(attacker, defender, move, result)
        else:
            result = self._resolve_move_hit(attacker, defender, move, result)

        # じゅうでん状態は、でんき技を使った時点で消費される（威力2倍はダメージ計算で反映済み）
        if move.type == "でんき" and move.category != CATEGORY_STATUS:
            attacker.current_status.charge_turns_remaining = 0

        # げきりん・あばれるの固定ターンを1減らし、最後のターンを終えたら疲れてこんらんする
        # 外れた・まもるで防がれた・タイプや特性で無効にされた場合は、その時点でこんらんせずに固定が解ける（第4世代仕様）
        if attacker.current_status.rampage_move is move and not result["hit"]:
            self.end_rampage(attacker)
        elif attacker.current_status.rampage_move is move:
            attacker.current_status.rampage_turns_remaining -= 1
            if attacker.current_status.rampage_turns_remaining <= 0:
                self.end_rampage(attacker)
                if not self.is_fainted(attacker):
                    self.try_apply_status(attacker, "confusion", 1.0)

        return result

    # げきりん・あばれるによる技の固定を解除する（こんらんはさせない）
    def end_rampage(self, pokemon: Pokemon):
        pokemon.current_status.rampage_move = None
        pokemon.current_status.rampage_turns_remaining = 0

    # 溜め技の溜め状態と、あなをほる等の回避状態を解除する
    def end_charge(self, pokemon: Pokemon):
        pokemon.current_status.charging_move = None
        pokemon.current_status.is_invulnerable = False

    # 場にいるどちらかのポケモンがしめりけなら、だいばくはつは失敗する（使う側がかたやぶりなら相手のしめりけは無視する）
    # 失敗するときは「しめりけで使えない」とメッセージが出るので、しめりけが判明したことも記録する
    def is_explosion_prevented(self, attacker: Pokemon) -> bool:
        opponent = self.get_opponent(attacker)
        if self.get_ability(attacker).prevents_self_destruct:
            self.reveal_ability(attacker)
            return True
        if self.get_target_ability(opponent, attacker).prevents_self_destruct:
            self.reveal_ability(opponent)
            return True
        return False

    # 場にいるどちらかのポケモンがしめりけなら、ゆうばくは発動しない
    def is_damp_active(self) -> bool:
        return any(self.get_ability(pokemon).prevents_self_destruct for pokemon in (self.pokemon1, self.pokemon2))

    # defenderが回避状態（溜め中）でも、moveが当たるかどうか（じしん→あなをほる、なみのり→ダイビング）
    def hits_charging_target(self, move: BaseMove, defender: Pokemon) -> bool:
        charging_move = defender.current_status.charging_move
        return charging_move is not None and charging_move.id in move.hits_during_charge_move_ids

    # moveを使うと、相手(defender)のプレッシャーでPPが余分に減るかどうか
    def is_pressured(self, attacker: Pokemon, defender: Pokemon, move: BaseMove) -> bool:
        if not self.get_ability(defender).increases_opponent_pp_usage:
            return False
        return (self.is_move_blocked_by_protect(move, attacker)
                or any(effect[0] in PRESSURE_EFFECT_KINDS for effect in move.effects))

    # ねごと・まねっこ(caller_move)で出した技がプレッシャーの対象なら、出した技の代わりにねごと・まねっこのPPが余分に減る
    # (1はねごと・まねっこを使った時点で消費済み)
    def consume_pressure_pp_for_called_move(self, attacker: Pokemon, defender: Pokemon, caller_move: BaseMove,
                                            called_move: BaseMove):
        if self.is_pressured(attacker, defender, called_move):
            caller_move.current_pp = max(0, caller_move.current_pp - 1)

    # moveのPPを1消費する。プレッシャーの対象になる技ならさらに1消費する
    def consume_pp(self, attacker: Pokemon, defender: Pokemon, move: BaseMove):
        pp_cost = 1
        if self.is_pressured(attacker, defender, move):
            pp_cost += 1
        move.current_pp = max(0, move.current_pp - pp_cost)

    # use_moveのうち、命中判定以降（回避状態・まもる・命中・ダメージ・追加効果）の処理
    def _resolve_move_hit(self, attacker: Pokemon, defender: Pokemon, move: BaseMove, result: dict) -> dict:
        # ウェザーボールのタイプ等、技を出す直前に決まる性質をここで確定させる
        move.prepare_for_use(self, attacker, defender)
        attacker.current_status.last_move_used_type = move.type

        # 相手に向けた技かどうか（自分自身・場に向けた変化技は、相手の回避状態やまもるの影響を受けない）
        targets_opponent = self.is_move_blocked_by_protect(move, attacker)

        # 相手が既に瀕死なら、相手に向けた技は失敗する（ねごとで呼び出した技など、use_moveの判定を通らない場合のため）
        if targets_opponent and self.is_fainted(defender):
            return result

        # 相手が回避状態（あなをほる等で溜め中）なら、命中率に関わらず必ず外れる
        # (ノーガードなら当たる。じしん→あなをほる等、溜めている技に対応する技も当たる)
        if (defender.current_status.is_invulnerable and targets_opponent
                and not self.is_no_guard_active(attacker, defender)
                and not self.hits_charging_target(move, defender)):
            result["missed"] = True
            return result

        # 相手がまもる・みきりで守っていれば、命中率に関わらず技が防がれる（まもるを無視するのろいは除く）
        if defender.current_status.is_protected and targets_opponent and not move.bypasses_protect:
            result["blocked_by_protect"] = True
            return result

        # ちくでん・ふゆう・がんじょう等、相手の特性で技が無効化される（かたやぶりなら無視する）
        attacker_ability = self.get_ability(attacker)
        defender_ability = self.get_target_ability(defender, attacker)
        if targets_opponent and defender_ability.on_try_hit(self, attacker, defender, move):
            result["blocked_by_ability"] = True
            return result

        # でんじふゆう中の相手には、じめんのダメージ技が当たらない
        if targets_opponent and self.is_floating_against_ground_move(defender, move):
            return result

        # タイプ相性で効果が無い(0倍)相手には、ダメージ技は追加効果も含めて失敗する
        # 変化技は、タイプ相性を見る技（でんじは→じめんタイプ）だけが失敗する
        # (みやぶる済み・きもったまなら、ノーマル/かくとう技はゴーストタイプにも当たる)
        ignore_ghost_immunity = defender.current_status.is_identified or attacker_ability.ignores_ghost_immunity
        if (targets_opponent and (move.category != CATEGORY_STATUS or move.checks_type_immunity)
                and get_move_effectiveness(move, defender, ignore_ghost_immunity) == 0):
            result["effectiveness"] = 0.0
            # かわらわりは、第4世代仕様で相手がゴーストタイプ（効果なし）でも壁を壊す
            if move.id == BRICK_BREAK_ID and check_hit(self.get_effective_hitrate(move, attacker, defender), self.rng):
                self.break_screens(self.get_trainer(defender))
            return result

        # なげつける（持ち物が無い）・はきだす（たくわえていない）等、技を出せる条件を満たしていなければ失敗する
        if not move.try_execute(self, attacker, defender):
            return result

        # みがわりがいる相手には、相手に向けた変化技（ほえる・ちょうはつ等を除く）が効かず、
        # ゆめくいも失敗する（第4世代仕様）
        if targets_opponent and self.has_substitute(defender) and self.is_move_blocked_by_substitute(move, attacker):
            result["blocked_by_substitute"] = True
            return result

        # 一撃必殺技は、相手の方がレベルが高いと必ず失敗する（ノーガードでも当たらない）
        if move.is_ohko and defender.level > attacker.level:
            return result

        if not check_hit(self.get_effective_hitrate(move, attacker, defender), self.rng):
            result["missed"] = True
            return result

        result["hit"] = True
        total_damage = 0
        # 変化技は、当たっても何も変わらなければ失敗なので、効果の前後で比べるために今の状態を覚えておく
        state_before = None
        if self.record_events and move.category == CATEGORY_STATUS:
            state_before = self._get_effect_state()

        # かわらわりはダメージを与える前に、相手の場の壁(リフレクター/ひかりのかべ)を破壊する
        if move.id == BRICK_BREAK_ID:
            self.break_screens(self.get_trainer(defender))

        # 変化技(CATEGORY_STATUS)はダメージを与えないので、物理・特殊技の時だけダメージ計算する
        if move.category != CATEGORY_STATUS:
            screen_active = self.is_screen_active(defender, move)
            effectiveness = get_move_effectiveness(move, defender, ignore_ghost_immunity)
            hit_count = self.roll_hit_count(move)
            # 最後のヒットをみがわりが受け止めたかどうか（受け止めていれば、追加効果は本体に届かない）
            last_hit_absorbed = False
            # きあいのタスキの判定用に、技を受ける前にHPが満タンだったかと、持ち物で耐えたかを記録する
            had_full_hp = defender.current_status.current_hp == defender.status.hp
            endured_by_item = False
            for _ in range(hit_count):
                if self.is_fainted(defender):
                    break

                # みがわりがいれば、攻撃は身代わりが受ける（複数回攻撃で途中で壊れたら、残りは本体に当たる）
                hits_substitute = self.has_substitute(defender)

                # 半減実は効果抜群の対応タイプの技を受けたときに1回だけ発動する（複数回攻撃なら最初の1回だけ）
                # みがわりが受けた攻撃では発動しない
                defender_item = defender.held_item
                # 固定ダメージ技（カウンター等）は半減実で軽減されない
                received_multiplier = (1.0 if hits_substitute or move.has_fixed_damage
                                       else defender_item.get_received_damage_multiplier(defender, move, effectiveness))

                # いかりのつぼの判定のため、急所判定はダメージ計算の外で行う
                is_critical = roll_critical(attacker, move, attacker_ability, defender_ability, self.rng)
                damage = calculate_damage(
                    attacker, defender, move, self.get_effective_weather(), screen_active, ignore_ghost_immunity,
                    self.get_stages(attacker), self.get_stages(defender), received_multiplier,
                    attacker_ability, defender_ability, is_critical, battle=self, rng=self.rng,
                )
                if received_multiplier != 1.0 and damage > 0:
                    defender_item.on_received_damage_reduced(self, defender)

                last_hit_absorbed = hits_substitute
                if hits_substitute:
                    # 身代わりのHPを超えた分のダメージは本体に届かない（反動・かいがらのすずは身代わりに与えた分で計算する）
                    total_damage += self.apply_substitute_damage(defender, damage)
                    # いかりのつぼは、第4世代仕様で身代わりが急所を受けたときも発動する
                    if is_critical and damage > 0:
                        self.get_ability(defender).on_critical_hit_received(self, defender)
                    result["hit_count"] += 1
                    result["hit_substitute"] = True
                    continue

                damage, endured = self.apply_survival_effects(defender, damage, had_full_hp)
                endured_by_item = endured_by_item or endured

                self.apply_damage(defender, damage)
                total_damage += damage
                result["hit_count"] += 1
                # ゆきなだれ・リベンジ・きあいパンチの判定用に、このターン誰から本体にダメージを受けたかを記録する
                # (カウンター・ミラーコート・メタルバースト用に、受けたダメージ量と技の分類も記録する)
                if damage > 0:
                    defender.current_status.damaged_by_this_turn = attacker
                    defender.current_status.last_damage_taken_this_turn = damage
                    defender.current_status.last_damage_category_this_turn = move.category

                if is_critical and damage > 0 and not self.is_fainted(defender):
                    self.get_ability(defender).on_critical_hit_received(self, defender)

                # せいでんき・ほのおのからだ・ゆうばく等、接触技を受けると発動する特性（かたやぶりの相手にも発動する）
                if move.makes_contact and not self.is_fainted(attacker):
                    self.get_ability(defender).on_contact_received(self, defender, attacker, move)
                    # ゆうばくで瀕死になったら、複数回攻撃の残りは出さない
                    if self.is_fainted(attacker):
                        break

            result["damage"] = total_damage
            result["effectiveness"] = effectiveness

            # はかいこうせん等は、当たったときだけ次のターンに反動で動けなくなる（相手を倒した・みがわりに当たった場合も含む。
            # 外れた・まもるや特性で防がれた・タイプ相性で無効だった場合は、反動が無い）
            if move.requires_recharge and result["hit_count"] > 0:
                attacker.current_status.must_recharge = True

            if endured_by_item:
                self.consume_survival_item(defender)

            # みちづれ・おんねん: この攻撃で相手が瀕死になったら発動する
            if result["hit_count"] > 0 and self.is_fainted(defender):
                self.apply_faint_retaliation(attacker, defender, move)

            # こおり状態の相手は、ほのおタイプの攻撃技を本体に受けると、こおりが解ける
            if (result["hit_count"] > 0 and not last_hit_absorbed and move.type == "ほのお" and not move.is_typeless
                    and defender.current_status.status_condition == "freeze" and not self.is_fainted(defender)):
                defender.current_status.status_condition = None

            # 身代わりが受け止めた攻撃の追加効果・持ち物の効果は、相手本体には届かない
            if last_hit_absorbed:
                self.substitute_absorbed_target = defender

            # かいがらのすず・いのちのたま・おうじゃのしるし等、ダメージを与えた後に発動する持ち物
            # (とんぼがえりで交代する前に発動させるため、追加効果より先に処理する)
            if total_damage > 0:
                self.apply_after_damage_items(attacker, defender, move, total_damage)

        # 命中していれば、技固有の追加効果を発動させる（無い技はBaseMoveのデフォルトで何もしない）
        move.apply_effect(self, attacker, defender, total_damage)
        self.substitute_absorbed_target = None
        if (state_before is not None and state_before == self._get_effect_state()
                and not any(effect[0] in ALWAYS_SUCCESSFUL_EFFECT_KINDS for effect in move.effects)):
            result["failed"] = True

        return result

    # 瀕死になるはずの攻撃ダメージを、こらえる・きあいのタスキ・きあいのハチマキでHP1残りに抑える
    # こらえるが優先され、その場合きあいのタスキは消費しない
    # had_full_hpは、その技を受ける前にHPが満タンだったかどうか
    # (実際に受けるダメージ, 持ち物で耐えたか) を返す。使い切りの持ち物は、技が終わった後に
    # consume_survival_itemで消費する（複数回攻撃の間は効果が続くため）
    # can_endure=Falseなら、こらえるでは耐えられない（みらいよち）
    def apply_survival_effects(self, defender: Pokemon, damage: int, had_full_hp: bool,
                               can_endure: bool = True) -> Tuple[int, bool]:
        current_hp = defender.current_status.current_hp
        if damage < current_hp:
            return damage, False

        if can_endure and defender.current_status.is_enduring:
            return max(0, current_hp - 1), False
        if defender.held_item.try_endure_fatal_hit(self, defender, had_full_hp):
            return max(0, current_hp - 1), True
        return damage, False

    # 技を耐えるのに使った持ち物が、使い切りのもの（きあいのタスキ）なら消費する
    def consume_survival_item(self, defender: Pokemon):
        if defender.held_item.consumed_after_enduring:
            self.consume_item(defender)

    # attackerがdefenderにダメージを与えた後に発動する、attacker側の持ち物の効果
    def apply_after_damage_items(self, attacker: Pokemon, defender: Pokemon, move: BaseMove, total_damage: int):
        if self.is_fainted(attacker):
            return
        attacker.held_item.on_after_damage(self, attacker, defender, move, total_damage)

    # pokemonの持ち物を消費する（きのみを食べる等）。消費した持ち物はリサイクル用にconsumed_itemに記録する
    def consume_item(self, pokemon: Pokemon):
        pokemon.consumed_item = pokemon.item
        pokemon.item = None
        # かるわざ: 持ち物を消費すると素早さが上がる
        self.get_ability(pokemon).on_item_consumed(self, pokemon)

    # 場に出ている両者について、条件を満たしていれば特性（めんえき等の状態異常の回復）と持ち物（きのみ・しろいハーブ）を発動させる
    def activate_held_items_on_field(self):
        for pokemon in (self.pokemon1, self.pokemon2):
            self.activate_update_ability(pokemon)
            self.activate_held_items(pokemon)

    # 状態を見て発動する特性の処理（BaseAbility.on_update）。持ち物より先に判定するので、
    # めんえきで治るどくにラムのみを使ってしまうことは無い
    def activate_update_ability(self, pokemon: Pokemon):
        if self.is_fainted(pokemon):
            return
        self.get_ability(pokemon).on_update(self, pokemon)

    # 状態異常・残りHP・能力ランクの低下に反応して発動する持ち物の処理（きのみ・しろいハーブ。発動したら消費する）
    def activate_held_items(self, pokemon: Pokemon):
        if self.is_fainted(pokemon):
            return
        pokemon.held_item.activate(self, pokemon)

    # status_condition（どく・まひ・ねむり等）を回復する
    def cure_status(self, pokemon: Pokemon):
        pokemon.current_status.status_condition = None
        pokemon.current_status.sleep_turns_remaining = 0
        pokemon.current_status.toxic_counter = 0

    # pokemonをどく（badly=Trueならもうどく）にする。特性・既存の状態異常による判定は呼び出し側で行う
    def inflict_poison(self, pokemon: Pokemon, badly: bool = False):
        pokemon.current_status.status_condition = "poison"
        pokemon.current_status.toxic_counter = 1 if badly else 0

    # ターン終了時の、たべのこし・くろいヘドロの回復/ダメージ
    def apply_end_of_turn_items(self, targets=None):
        for pokemon in self.get_end_of_turn_targets(targets):
            if not self.is_fainted(pokemon):
                pokemon.held_item.on_end_of_turn(self, pokemon)

    # ターン終了時の最後に発動する持ち物（どくどくだま）
    def apply_end_of_turn_orbs(self, targets=None):
        for pokemon in self.get_end_of_turn_targets(targets):
            if not self.is_fainted(pokemon):
                pokemon.held_item.on_end_of_turn_late(self, pokemon)

    # どちらかの手持ち全員が瀕死なら、もう片方の場のポケモンを返す。両方全滅/両方生存中ならNone
    def get_winner(self):
        trainer1_defeated = self.trainer1.is_defeated()
        trainer2_defeated = self.trainer2.is_defeated()

        if trainer1_defeated and trainer2_defeated:
            return None
        if trainer1_defeated:
            return self.pokemon2
        if trainer2_defeated:
            return self.pokemon1
        return None

    # 勝ったトレーナーを返す。決着していなければ（ターン上限に達した場合も）None
    # 引き分け（同時全滅）ならdraw_winnerを返す。バトルファクトリーでは引き分けはプレイヤーの負けなので
    # （仕様書10節）、ファクトリー側は相手のトレーナーを渡す。省略すると引き分けはNone
    def get_winning_trainer(self, draw_winner: Trainer = None):
        trainer1_defeated = self.trainer1.is_defeated()
        trainer2_defeated = self.trainer2.is_defeated()
        if trainer1_defeated and trainer2_defeated:
            return draw_winner
        if trainer1_defeated:
            return self.trainer2
        if trainer2_defeated:
            return self.trainer1
        return None

    # trainerがどちらの側か（trainer1なら1、trainer2なら2）
    def get_side(self, trainer: Trainer) -> int:
        if trainer is self.trainer1:
            return 1
        if trainer is self.trainer2:
            return 2
        raise ValueError("trainer is not part of this battle")

    # ---- 対戦の経過（イベント）の記録 ----

    def record_event(self, kind: str, side: int = None, data: dict = None):
        if self.record_events:
            self.events.append(BattleEvent(self.turn, kind, side, data if data is not None else {}))

    # pokemonが出した技・呼び出した技・出せなかった技（kindで区別する）を、元の技構成の技かどうかを付けて記録する
    # extraは、dataに足す値（出せなかった理由）
    def record_move_event(self, kind: str, pokemon: Pokemon, move: BaseMove, **extra):
        side, party_index = self.locate(pokemon)
        self.record_event(kind, side, {"party_index": party_index, "move_id": move.id,
                                       "is_original": self.is_original_move(pokemon, move), **extra})

    # trainerの場に今出ている個体が出てきたことを記録する
    def record_switch_in(self, trainer: Trainer, reason: str):
        pokemon = trainer.active
        self.record_event("switch_in", self.get_side(trainer), {
            "party_index": trainer.active_index, "pokemon_id": pokemon.pokemon_id,
            "indivisual_id": pokemon.indivisual_id, "reason": reason,
        })

    # pokemonが今どちらの側の、手持ちの何番目にいるか（場に出ていない個体も探す）
    def locate(self, pokemon: Pokemon) -> Tuple[int, int]:
        for side, trainer in ((1, self.trainer1), (2, self.trainer2)):
            for index, member in enumerate(trainer.party):
                if member is pokemon:
                    return side, index
        raise ValueError("pokemon is not part of this battle")

    # pokemonの特性abilityが発動して、画面のメッセージで判明したことを記録する（特性の側から呼ぶ）
    # 本編でメッセージが出る場面だけで呼ぶ。テクニシャン等の倍率だけの特性や、追加効果を黙って防ぐ場面では呼ばない
    def reveal_ability(self, pokemon: Pokemon, ability: BaseAbility = None):
        if not self.record_events:
            return
        ability = ability if ability is not None else pokemon.ability
        side, index = self.locate(pokemon)
        self.record_event("ability", side, {"party_index": index, "ability_id": ability.id,
                                            "is_original": ability.id == pokemon.original_ability_id})

    # pokemonの持ち物が消費されずに発動して、画面のメッセージで判明したことを記録する（たべのこし・いのちのたま等）
    def reveal_item(self, pokemon: Pokemon):
        if not self.record_events or pokemon.item is None:
            return
        side, index = self.locate(pokemon)
        self.record_event("item_activate", side, {"party_index": index, "item_id": pokemon.item.id})

    # 手持ち全員の(HP, 状態異常, 持ち物のID)を、(側, 手持ちのインデックス)をキーにして取る
    def _take_snapshot(self) -> dict:
        snapshot = {}
        for side, trainer in ((1, self.trainer1), (2, self.trainer2)):
            for index, pokemon in enumerate(trainer.party):
                item_id = pokemon.item.id if pokemon.item is not None else None
                snapshot[(side, index)] = (pokemon.current_status.current_hp,
                                           pokemon.current_status.visible_status_condition, item_id)
        return snapshot

    # 前回記録した時点からの、HP・状態異常・持ち物の変化をイベントとして記録する
    # (HPを変える処理は技・特性・持ち物のあちこちにあるので、変える側ではなく差分で拾う)
    def record_state_changes(self):
        if not self.record_events:
            return
        snapshot = self._take_snapshot()
        for key, (hp, condition, item_id) in snapshot.items():
            last_hp, last_condition, last_item_id = self._last_snapshot[key]
            side, index = key
            if hp != last_hp:
                max_hp = self.get_party(side)[index].status.hp
                self.record_event("hp", side, {"party_index": index, "before": last_hp, "after": hp, "max_hp": max_hp})
                if hp <= 0 < last_hp:
                    self.record_event("faint", side, {"party_index": index})
            if condition != last_condition:
                self.record_event("status", side, {"party_index": index, "before": last_condition, "after": condition})
            if item_id != last_item_id:
                self.record_event("item", side, {"party_index": index, "before": last_item_id, "after": item_id})
        self._last_snapshot = snapshot

        # 場に出ている個体の、能力ランク・一時的な状態
        for side in (1, 2):
            last_stages, last_volatile = self._last_active_states[side]
            stages, volatile = active_state = self._get_active_state(side)
            if active_state == (last_stages, last_volatile):
                continue
            index = (self.trainer1 if side == 1 else self.trainer2).active_index
            for stat, before in last_stages.items():
                if stages[stat] != before:
                    self.record_event("stat_stage", side, {"party_index": index, "stat": stat, "before": before,
                                                           "after": stages[stat]})
            for name in last_volatile:
                if name not in volatile:
                    self.record_event("volatile", side, {"party_index": index, "name": name, "active": False})
            for name in volatile:
                if name not in last_volatile:
                    self.record_event("volatile", side, {"party_index": index, "name": name, "active": True})
            self._last_active_states[side] = active_state

        if self.weather != self._last_weather:
            self.record_event("weather", None, {"before": self._last_weather, "after": self.weather})
            self._last_weather = self.weather

    # sideの場に出ている個体の、(能力ランク, 見える一時的な状態の名前)
    def _get_active_state(self, side: int) -> tuple:
        trainer, stages = (self.trainer1, self.stages1) if side == 1 else (self.trainer2, self.stages2)
        return dict(vars(stages)), get_volatile_names(trainer.active.current_status)

    # 変化技が何かを変えたかどうかを比べるための、対戦の状態の写し
    def _get_effect_state(self) -> list:
        state = [self.weather, self.weather_turns_remaining, self.trick_room_turns_remaining,
                 dict(vars(self.stages1)), dict(vars(self.stages2))]
        for trainer in (self.trainer1, self.trainer2):
            state.append({name: value for name, value in vars(trainer).items() if name != "party"})
            for pokemon in trainer.party:
                state.append((pokemon.current_status.current_hp, pokemon.current_status.status_condition))
            active = trainer.active
            state.append({name: value for name, value in vars(active.current_status).items()
                          if name not in EFFECT_STATE_IGNORED_FIELDS})
            state.append((active.type1, active.type2, active.item, active.ability, active.status.atk,
                          active.status.defense, [(move, move.current_pp) for move in active.moves]))
        return state

    def get_party(self, side: int):
        return (self.trainer1 if side == 1 else self.trainer2).party

    # targetがpokemon1/pokemon2のどちらかを見て、対応するランク補正(StatStages)を返す
    def get_stages(self, target: Pokemon) -> StatStages:
        if target is self.pokemon1:
            return self.stages1
        elif target is self.pokemon2:
            return self.stages2
        else:
            raise ValueError("target is not part of this battle")

    # 両者の能力ランクを全て0にリセットする（はきなど）
    def reset_all_stages(self):
        self.stages1 = StatStages()
        self.stages2 = StatStages()

    # targetのstatランクをchangeだけ変更する（-6〜6にクランプ）
    def change_stage(self, target: Pokemon, stat: str, change: int):
        stages = self.get_stages(target)
        current_stage = getattr(stages, stat)
        new_stage = max(-6, min(6, current_stage + change))
        setattr(stages, stat, new_stage)

    # chanceの確率でstat_nameのランクをstage_amountだけ変える（かみくだくの防御ダウンなどで使う）
    # sourceは効果の発生元。相手(source)にランクを下げられる場合は、クリアボディ等の特性で防がれる
    def try_apply_stat_change(self, target, stat_name, stage_amount, chance, source=None):
        return self.try_apply_stat_multi_change(target, [(stat_name, stage_amount)], chance, source)

    # 相手(source)によるstat_nameのランクダウンが、targetの特性で防がれるかどうか
    def is_stat_drop_prevented(self, target, stat_name, stage_amount, source) -> bool:
        if stage_amount >= 0 or source is None or source is target:
            return False
        return self.get_target_ability(target, source).prevents_stat_drop(stat_name)

    # みやぶるでtargetを「見破った」状態にする。以後、相手の回避ランクを無視して命中判定し、
    # ノーマル/かくとう技に対するゴーストタイプの無効化も無視する（対象が場を退くと解除）
    def perform_identify(self, target):
        target.current_status.is_identified = True

    # moveがまもる・みきりで防がれる対象（＝相手に向けた技）かどうかを判定する
    # (ゴーストタイプののろいのように、相手に向けた技でもまもるを無視する技はmove.bypasses_protectで別に判定する)
    # ダメージを与える技は常に防がれる。変化技は「相手(target)」に向けた効果を持つものだけ防がれ、
    # 自分自身への効果（つるぎのまい等）や天候・設置技・壁など場に対する効果は本編仕様通り防がれない
    # のろいはゴーストタイプが使った場合だけ相手に向けた技になるため、使用者(attacker)も見て判定する
    def is_move_blocked_by_protect(self, move: BaseMove, attacker: Pokemon = None) -> bool:
        if move.category != CATEGORY_STATUS:
            return True
        return any(self.is_opponent_directed_effect(effect, attacker) for effect in move.effects)

    # 変化技の効果が「相手」に向けたものかどうか（まもる・みがわりで防がれる対象の判定に使う）
    def is_opponent_directed_effect(self, effect, attacker: Pokemon = None) -> bool:
        kind = effect[0]
        if kind in ("status", "status_random", "stat", "stat_multi", "flinch") and effect[1] == "target":
            return True
        # いたみわけ・いえき等は相手のHP・特性・技・持ち物を直接書き換えるので、相手に向けた効果として防がれる
        if kind in ("pain_split", "suppress_ability", "force_switch", "taunt", "encore", "disable", "torment",
                    "nightmare", "mean_look", "trick", "spite", "leech_seed", "yawn", "attract", "mimic", "identify"):
            return True
        if kind == "curse" and attacker is not None and self.is_ghost_type(attacker):
            return True
        return False

    # 相手に向けたmoveが、みがわりで防がれるかどうか（相手にみがわりがいるかどうかは呼び出し側で判定する）
    # ダメージ技は身代わりが受ける（防がれるのではない）ので対象外だが、ゆめくいは第4世代仕様で失敗する
    # (ギガドレイン等のほかの吸収技は身代わりに当たり、回復もする)
    # 変化技は、相手に向けた効果がほえる・ちょうはつ等のみがわりを無視する効果だけなら防がれない
    def is_move_blocked_by_substitute(self, move: BaseMove, attacker: Pokemon = None) -> bool:
        if move.category != CATEGORY_STATUS:
            return move.id == DREAM_EATER_MOVE_ID
        return any(self.is_opponent_directed_effect(effect, attacker) and effect[0] not in SUBSTITUTE_BYPASS_EFFECT_KINDS
                   for effect in move.effects)

    # まもる・みきり・こらえるの連続使用による成功率の減衰を判定し、成功していればis_protected/is_enduringを立てる
    # 第4世代仕様: 初回100%、以降連続成功するたびに1/2倍（1/8で下げ止まる）。失敗、またはこれら以外の技を使うと0に戻る
    def attempt_protect_family_move(self, attacker: Pokemon, is_endure: bool):
        stall_count = attacker.current_status.protect_stall_counter
        success_chance = max(PROTECT_STALL_MIN_SUCCESS_CHANCE, PROTECT_STALL_SUCCESS_RATIO ** stall_count)

        if self.rng.random() < success_chance:
            if is_endure:
                attacker.current_status.is_enduring = True
            else:
                attacker.current_status.is_protected = True
            attacker.current_status.protect_stall_counter = stall_count + 1
        else:
            attacker.current_status.protect_stall_counter = 0

    # まもる・みきり（このターンの間、相手の技をほぼ全て防ぐ）
    def perform_protect(self, attacker: Pokemon):
        self.attempt_protect_family_move(attacker, is_endure=False)

    # こらえる（このターンの間、瀕死になるはずの攻撃をHP1で耐える）
    def perform_endure(self, attacker: Pokemon):
        self.attempt_protect_family_move(attacker, is_endure=True)

    # chanceの確率で複数の能力ランクを同時に変える（げんしのちからのような複合効果用。1回の判定で全部まとめて適用する）
    # 特性で防がれた能力だけは変化しない
    def try_apply_stat_multi_change(self, target, stat_changes, chance, source=None):
        if self.is_fainted(target) or self.is_shielded_by_substitute(target, source):
            return False
        if self.rng.random() < chance:
            for stat_name, stage_amount in stat_changes:
                if self.is_stat_drop_prevented(target, stat_name, stage_amount, source):
                    # 必ず発動する効果（なきごえ・いかく等）を防いだときは「クリアボディで下がらない」等のメッセージが出る
                    if chance >= 1:
                        self.reveal_ability(target, self.get_target_ability(target, source))
                    continue
                self.change_stage(target, stat_name, stage_amount)
            return True
        return False

    # chanceの確率でtargetに状態異常を付与する（既に何か状態異常が付いている場合は上書きしない）
    # ねむり・こんらんは残りターン数もあわせて設定する
    # こんらんだけはstatus_conditionとは別枠で管理し、他の状態異常と重複できる（既にこんらん中なら上書きしない）
    # conditionが"toxic"ならもうどくにする（status_conditionは"poison"で、toxic_counterを1にする）
    # sourceは状態異常にした相手。めんえき等の特性で防がれる判定（かたやぶり）と、シンクロの発動に使う
    # bypass_substituteがTrueなら、targetのみがわりに防がれない（せいでんき等、接触技を受けて発動する特性）
    # 相手(source)からの状態異常・こんらんは、しんぴのまもりで防がれる。bypass_safeguardがTrueなら防がれない
    # (第4世代では、せいでんき等の接触技を受けて発動する特性はしんぴのまもりで防げない)
    def try_apply_status(self, target, condition, chance, source=None, bypass_substitute=False, bypass_safeguard=False):
        badly_poisoned = condition == "toxic"
        if badly_poisoned:
            condition = "poison"
        # 瀕死の相手には状態異常が付かない（シンクロも発動しない）
        if self.is_fainted(target):
            return False
        if not bypass_substitute and self.is_shielded_by_substitute(target, source):
            return False
        if (not bypass_safeguard and source is not None and source is not target
                and self.is_safeguarded(target)):
            return False
        # にほんばれの間は、こおり状態にならない
        if condition == "freeze" and self.get_effective_weather() == "sun":
            return False
        if not self.can_receive_status(target, condition, source):
            # 状態異常にする技（必ず発動する効果）が特性で防がれたときは「ふみんで眠らない」等のメッセージが出る
            # (追加効果が確率で発動する技は、防がれても何も表示されないので判明しない)
            if chance >= 1:
                self.reveal_status_immunity_ability(target, condition, source)
            return False

        if condition == "confusion":
            if target.current_status.confusion_turns_remaining > 0:
                return False
            if self.rng.random() < chance:
                # 行動前に1減らしてから判定するため、実際に混乱したまま行動する1〜4ターン分+1を設定する
                target.current_status.confusion_turns_remaining = self.rng.randint(2, 5)
                return True
            return False

        if target.current_status.status_condition is not None:
            return False
        if self.rng.random() < chance:
            target.current_status.status_condition = condition
            target.current_status.toxic_counter = 1 if badly_poisoned else 0
            if condition == "sleep":
                target.current_status.sleep_turns_remaining = self.rng.randint(*SLEEP_TURNS_RANGE)
            self.get_ability(target).on_status_inflicted(self, target, condition, source)
            return True
        return False

    # chanceの確率でtargetをひるませる（そのターンだけ行動不能。start_battle側で判定・解除する）
    # せいしんりょくならひるまない（sourceがかたやぶりなら無視する）
    def try_apply_flinch(self, target, chance, source=None):
        if self.is_fainted(target) or self.is_shielded_by_substitute(target, source):
            return False
        if self.get_target_ability(target, source).prevents_flinch:
            return False
        if self.rng.random() < chance:
            target.current_status.is_flinched = True
            return True
        return False

    # attacker自身がdamageのratio分だけ反動ダメージを受ける（フレアドライブなど）
    # いしあたまなら反動を受けない
    def apply_recoil(self, attacker, damage, ratio):
        if self.get_ability(attacker).prevents_recoil:
            return
        recoil_damage = max(1, int(damage * ratio))
        self.apply_indirect_damage(attacker, recoil_damage)

    # attacker自身が最大HPのratio分だけ反動ダメージを受ける（わるあがきなど、与ダメージに依存しない反動）
    # 第4世代でも、わるあがきの反動はマジックガードで防げない
    def apply_max_hp_recoil(self, attacker, ratio):
        recoil_damage = max(1, int(attacker.status.hp * ratio))
        self.apply_damage(attacker, recoil_damage)

    # attacker自身がdamageのratio分だけHPを回復する（ギガドレインなど）
    # おおきなねっこを持っていれば回復量が1.3倍になる。吸った相手(target。ゆめくいなら渡さない)がヘドロえきなら、回復する代わりに同じ量のダメージを受ける
    def apply_drain(self, attacker, damage, ratio, target=None):
        # ゆうばく・みちづれで瀕死になっていれば回復しない
        if self.is_fainted(attacker):
            return
        heal_amount = int(damage * ratio)
        heal_amount = int(heal_amount * attacker.held_item.get_drain_multiplier())
        # マジックガードなら、ヘドロえきのダメージを受けない（回復もしない）
        if target is not None and self.get_ability(target).damages_drainer:
            self.reveal_ability(target, self.get_ability(target))
            self.apply_indirect_damage(attacker, heal_amount)
            return
        max_hp = attacker.status.hp
        attacker.current_status.current_hp = min(max_hp, attacker.current_status.current_hp + heal_amount)

    # attacker自身が最大HPのratio分だけ回復する（じこさいせいなど）
    def apply_heal(self, attacker, ratio):
        max_hp = attacker.status.hp
        heal_amount = int(max_hp * ratio)
        attacker.current_status.current_hp = min(max_hp, attacker.current_status.current_hp + heal_amount)

    # ねむる: HPを全回復し、今の状態異常（どく・まひ等）を治してから、REST_SLEEP_TURNSターンねむる
    # こんらん等のstatus_condition以外の状態は治さない。失敗の条件はRest.try_executeで判定済み
    def perform_rest(self, attacker: Pokemon):
        self.cure_status(attacker)
        attacker.current_status.status_condition = "sleep"
        attacker.current_status.sleep_turns_remaining = REST_SLEEP_TURNS
        attacker.current_status.current_hp = attacker.status.hp

    # いたみわけ: attackerとtargetの残りHPを合計し、半分(端数切り捨て)ずつ分け合う
    # 分け合った値が最大HPを超える側は最大HPまでしか回復しない
    def perform_pain_split(self, attacker: Pokemon, target: Pokemon):
        shared_hp = (attacker.current_status.current_hp + target.current_status.current_hp) // 2
        attacker.current_status.current_hp = min(attacker.status.hp, shared_hp)
        target.current_status.current_hp = min(target.status.hp, shared_hp)

    def is_ghost_type(self, pokemon: Pokemon) -> bool:
        return TYPE_ID_GHOST in (pokemon.type1, pokemon.type2)

    # はらだいこ: 最大HPの半分(端数切り捨て)を削り、攻撃ランクを最大(+6)にする
    # 残りHPが最大HPの半分以下、または既に攻撃ランクが+6なら失敗する（HPも減らない）
    def perform_belly_drum(self, attacker: Pokemon):
        max_hp = attacker.status.hp
        stages = self.get_stages(attacker)
        if attacker.current_status.current_hp <= max_hp // 2 or stages.atk >= 6:
            return
        self.apply_damage(attacker, max_hp // 2)
        stages.atk = 6

    # のろい: ゴーストタイプが使うと、自分の最大HPの半分(端数切り捨て)を削って相手をのろい状態にする
    # (自分のHPが足りなければそのまま瀕死になる。相手が既にのろい状態なら失敗しHPも減らない)
    # ゴーストタイプ以外が使うと、自分の攻撃・防御+1、素早さ-1
    def perform_curse(self, attacker: Pokemon, target: Pokemon):
        if self.is_ghost_type(attacker):
            if target.current_status.is_cursed:
                return
            self.apply_damage(attacker, max(1, attacker.status.hp // 2))
            target.current_status.is_cursed = True
        else:
            self.try_apply_stat_multi_change(attacker, [("atk", 1), ("defense", 1), ("spd", -1)], 1.0)

    # じゅうでん: 次のターンの終わりまで、でんき技の威力が2倍になる。あわせて自分の特防+1（第4世代以降）
    def perform_charge(self, attacker: Pokemon):
        attacker.current_status.charge_turns_remaining = CHARGE_DURATION
        self.change_stage(attacker, "spdef", 1)

    # 場に出ている両者のじゅうでんの残りターンを1減らす
    def tick_charge(self):
        for pokemon in (self.pokemon1, self.pokemon2):
            if pokemon.current_status.charge_turns_remaining > 0:
                pokemon.current_status.charge_turns_remaining -= 1

    # たくわえる: 自分の防御・特防+1。3回まで使え、4回目以降は失敗する（交代するとカウントは0に戻る）
    # はきだす・のみこむで元に戻せるよう、実際に上がったランク（+6で頭打ちなら上がらない）を記録しておく
    def perform_stockpile(self, attacker: Pokemon):
        status = attacker.current_status
        if status.stockpile_count >= STOCKPILE_MAX:
            return
        status.stockpile_count += 1
        stages = self.get_stages(attacker)
        defense_before, spdef_before = stages.defense, stages.spdef
        self.try_apply_stat_multi_change(attacker, [("defense", 1), ("spdef", 1)], 1.0)
        status.stockpile_defense_boost += stages.defense - defense_before
        status.stockpile_spdef_boost += stages.spdef - spdef_before

    # はきだす・のみこむの後、たくわえた回数を0に戻し、たくわえるで上がった防御・特防のランクを元に戻す
    def release_stockpile(self, attacker: Pokemon):
        status = attacker.current_status
        self.change_stage(attacker, "defense", -status.stockpile_defense_boost)
        self.change_stage(attacker, "spdef", -status.stockpile_spdef_boost)
        status.stockpile_count = 0
        status.stockpile_defense_boost = 0
        status.stockpile_spdef_boost = 0

    # のみこむ: たくわえた回数に応じて回復し（1回: 1/4、2回: 1/2、3回: 全回復）、たくわえた効果を解除する
    # (たくわえていなければ技自体が失敗する。BaseMove.try_executeで判定済み)
    def perform_swallow(self, attacker: Pokemon):
        self.apply_heal(attacker, SWALLOW_HEAL_RATIOS[attacker.current_status.stockpile_count])
        self.release_stockpile(attacker)

    # いえき: targetの特性を消す（交代するまで）。消されている間、get_abilityは「特性なし」(NO_ABILITY)を返す
    def perform_suppress_ability(self, target: Pokemon):
        target.current_status.is_ability_suppressed = True

    # まねっこ: 場で最後に使われた技（自分が使った技も含む）を、その場で出す
    # まだ誰も技を使っていない、または出せない技（まもる・カウンター・ねごと等）なら失敗する
    # 命中・まもる・みがわり等は普通の技と同じ処理を通す。出した技のPPの代わりに、まねっこのPPが減る
    def perform_copycat(self, attacker: Pokemon, defender: Pokemon, copycat_move: BaseMove, result: dict) -> dict:
        move_id = self.last_used_move_id
        if move_id is None or move_id in COPYCAT_UNCOPYABLE_MOVE_IDS:
            return result

        called_move = create_move(move_id)
        self.record_move_event("called_move", attacker, called_move)
        self.consume_pressure_pp_for_called_move(attacker, defender, copycat_move, called_move)
        # きりふだの威力・おんねんのように技の残りPPを使う処理は、まねっこのPPで行う
        called_move.current_pp = copycat_move.current_pp
        result = self._execute_move(attacker, defender, called_move, result, consumes_pp=False)
        copycat_move.current_pp = min(copycat_move.current_pp, called_move.current_pp)
        return result

    # ものまね: targetが直前に使った技を、attackerの技構成の中のmimic_move(ものまね自身)の枠に写し、次から使えるようにする
    # 写した技のPPは固定5。targetがまだ技を使っていない、写せない技(わるあがき・ものまね)、既に覚えている技なら失敗する
    # 場を退くと元の技構成に戻る（Battle.restore_copied_state）
    def perform_mimic(self, attacker: Pokemon, target: Pokemon, mimic_move: BaseMove):
        last_move_id = target.current_status.last_move_used_id
        if last_move_id is None or last_move_id in MIMIC_UNCOPYABLE_MOVE_IDS:
            return
        if any(move.id == last_move_id for move in attacker.moves):
            return

        for index, move in enumerate(attacker.moves):
            if move is mimic_move:
                self.save_moves_before_copy(attacker)
                copied_move = create_move(last_move_id)
                copied_move.pp = COPIED_MOVE_PP
                copied_move.current_pp = COPIED_MOVE_PP
                attacker.moves[index] = copied_move
                break

    # へんしん（今のデータには使うセットが無い）: attackerがtargetに変身する。タイプ・実数値(HPを除く)・技構成(各PP5)・特性をコピーする
    # 現在HP・状態異常・持ち物はコピーしない
    # 場を退くと元の姿（タイプ・特性・実数値・技構成）に戻る（Battle.restore_copied_state）
    def perform_transform(self, attacker: Pokemon, target: Pokemon):
        status = attacker.current_status
        # 2回目以降の変身では、最初の変身の前の姿を残しておく
        if status.form_before_transform is None:
            original_stats = attacker.status
            # パワートリックで入れ替えていた攻撃と防御は、入れ替える前の実数値に戻して残す
            # (変身で入れ替えた状態は無くなるので、場を退いた時に入れ替え後の実数値のまま戻らないようにする)
            if status.is_power_trick_active:
                original_stats = PokemonStatus(
                    hp=original_stats.hp,
                    atk=original_stats.defense,
                    defense=original_stats.atk,
                    spatk=original_stats.spatk,
                    spdef=original_stats.spdef,
                    spd=original_stats.spd,
                )
            status.form_before_transform = (attacker.type1, attacker.type2, attacker.ability, original_stats)
        self.save_moves_before_copy(attacker)

        attacker.type1 = target.type1
        attacker.type2 = target.type2
        # 特性ごとの状態（もらいびの発動済み等）は引き継がず、同じ特性の新しいインスタンスを持つ
        attacker.ability = create_ability(target.ability.id)

        attacker.status = PokemonStatus(
            hp=attacker.status.hp,  # HPは変身前のまま変わらない
            atk=target.status.atk,
            defense=target.status.defense,
            spatk=target.status.spatk,
            spdef=target.status.spdef,
            spd=target.status.spd,
        )
        # 実数値ごと置き換えるので、変身前のパワートリックの入れ替えは無くなる（相手の入れ替え後の実数値をコピーする）
        attacker.current_status.is_power_trick_active = False

        copied_moves = []
        for move in target.moves:
            copied_move = create_move(move.id)
            copied_move.pp = COPIED_MOVE_PP
            copied_move.current_pp = COPIED_MOVE_PP
            copied_moves.append(copied_move)
        attacker.moves = copied_moves

    # ものまね・へんしんで技構成が変わる前の技構成を残しておく（既にコピー・変身していれば、最初の技構成のまま）
    # 技のインスタンスごと残すので、ものまね自身などの減ったPPも元に戻した時にそのまま残る
    def save_moves_before_copy(self, pokemon: Pokemon):
        if pokemon.current_status.moves_before_copy is None:
            pokemon.current_status.moves_before_copy = list(pokemon.moves)

    # ものまねで写した技・へんしんで変身した姿を、コピー・変身する前に戻す（場を退く時に呼ぶ）
    # 第4世代仕様: 交代で手持ちに戻ると、写した技はものまねに、変身した姿は元の姿に戻る
    def restore_copied_state(self, pokemon: Pokemon):
        status = pokemon.current_status
        if status.moves_before_copy is not None:
            pokemon.moves = status.moves_before_copy
            status.moves_before_copy = None
        if status.form_before_transform is not None:
            pokemon.type1, pokemon.type2, pokemon.ability, pokemon.status = status.form_before_transform
            status.form_before_transform = None
            # 変身した後にパワートリックで入れ替えていても、入れ替えたのは変身後の実数値なので、元の姿では入れ替えていない
            status.is_power_trick_active = False

    # moveがpokemonの元の技構成の技かどうか（ものまねで写した技・まねっこで出した溜め技の2ターン目・わるあがき等ならFalse）
    def is_original_move(self, pokemon: Pokemon, move: BaseMove) -> bool:
        original_moves = pokemon.current_status.moves_before_copy
        if original_moves is None:
            original_moves = pokemon.moves
        return any(original_move is move for original_move in original_moves)

    # とんぼがえり: 攻撃したpokemon自身が、手持ちの生きている個体に強制的に交代する
    # (交代先はswitch_policyではなく、瀕死のときと同じreplacement_policyに聞く)
    # 手持ちに他に生きている個体がいなければ何もしない（交代せず攻撃だけで終わる）
    def perform_self_switch(self, pokemon: Pokemon):
        # 攻撃の反動・さめはだ等で瀕死になっていれば交代しない（代わりの個体はターン終了時に出る）
        if self.is_fainted(pokemon):
            return
        trainer = self.get_trainer(pokemon)
        next_index = self.choose_replacement(trainer, "u_turn")
        if next_index is None:
            return
        self.switch_in(trainer, next_index, reason="u_turn")

    # テクスチャー2: 相手が最後に使った技のタイプを半減または無効にするタイプの中から1つ選び、単一タイプに変わる
    # (現在自分が持っているタイプは候補から除く)。変化技・外れた技・ねごと等で出した技も対象になる（第4世代仕様）
    # 相手が場に出てからまだ技を使っていない、相手が瀕死、候補が無い（第4世代の「???」タイプののろい等）場合は失敗する
    def perform_type_change_resist(self, attacker: Pokemon):
        opponent = self.get_opponent(attacker)
        move_type = opponent.current_status.last_move_used_type
        if move_type is None or move_type == TYPE_NAME_NONE or self.is_fainted(opponent):
            return

        current_types = {attacker.type1, attacker.type2}
        candidates = []
        for type_id_str in load_type_data():
            type_id = int(type_id_str)
            if type_id in current_types:
                continue
            if get_multiplier(move_type, type_id) <= 0.5:
                candidates.append(type_id)

        if not candidates:
            return

        attacker.type1 = self.rng.choice(candidates)
        attacker.type2 = None

    # ---- 交代・拘束・特殊なターン管理が必要な効果 ----

    # 場を退くpokemonの、交代・拘束・技の制限に関する状態を解除する
    def clear_volatile_statuses(self, pokemon: Pokemon):
        status = pokemon.current_status
        status.stockpile_defense_boost = 0
        status.stockpile_spdef_boost = 0
        status.bound_turns_remaining = 0
        status.bound_by = None
        status.trapped_by = None
        status.taunt_turns_remaining = 0
        status.encore_move = None
        status.encore_turns_remaining = 0
        status.disabled_move = None
        status.disable_turns_remaining = 0
        status.is_tormented = False
        status.has_nightmare = False
        status.is_destiny_bond_active = False
        status.is_grudge_active = False
        status.magnet_rise_turns_remaining = 0
        status.substitute_hp = 0
        status.is_ingrained = False
        status.has_aqua_ring = False
        status.is_seeded = False
        status.yawn_turns_remaining = 0
        status.perish_turns_remaining = 0
        status.infatuated_by = None
        status.used_move_ids = set()
        status.turns_on_field = 0
        # 直前に使った技（アンコール・かなしばり・メトロノーム等）の記録も消える
        status.last_move_used_id = None
        status.last_move_used_type = None
        # 反動硬直・ひるみ・まもる・こらえるも、場を退くと解除される
        status.must_recharge = False
        status.is_flinched = False
        status.is_protected = False
        status.is_enduring = False
        self.end_rampage(pokemon)
        self.end_charge(pokemon)
        # パワートリックで入れ替えた攻撃と防御の実数値を元に戻す
        if status.is_power_trick_active:
            self.perform_power_trick(pokemon)

    # 場に出ている両者の、ちょうはつ・アンコール・かなしばり・でんじふゆう・あくびの残りターンを1減らす
    # あくびの残りターンが0になったら、その時点でねむり状態にする（既に他の状態異常になっていればねむらない）
    def tick_volatile_statuses(self, targets=None):
        for pokemon in self.get_end_of_turn_targets(targets):
            status = pokemon.current_status
            if status.taunt_turns_remaining > 0:
                status.taunt_turns_remaining -= 1
            if status.encore_turns_remaining > 0:
                status.encore_turns_remaining -= 1
                if status.encore_turns_remaining <= 0:
                    status.encore_move = None
            if status.disable_turns_remaining > 0:
                status.disable_turns_remaining -= 1
                if status.disable_turns_remaining <= 0:
                    status.disabled_move = None
            if status.magnet_rise_turns_remaining > 0:
                status.magnet_rise_turns_remaining -= 1
            if status.yawn_turns_remaining > 0:
                status.yawn_turns_remaining -= 1
                if status.yawn_turns_remaining <= 0 and not self.is_fainted(pokemon):
                    self.try_apply_status(pokemon, "sleep", 1.0)

    # pokemonが直前に使った技を、技構成の中から探す（まだ技を使っていない、わるあがき・コピーで消えた技ならNone）
    def find_last_used_move(self, pokemon: Pokemon):
        last_move_id = pokemon.current_status.last_move_used_id
        if last_move_id is None:
            return None
        for move in pokemon.moves:
            if move.id == last_move_id:
                return move
        return None

    # でんじふゆう中で、moveがじめんのダメージ技なら当たらない（くろいてっきゅうを持っていれば当たる）
    def is_floating_against_ground_move(self, defender: Pokemon, move: BaseMove) -> bool:
        if move.is_typeless or move.type != "じめん" or move.category == CATEGORY_STATUS:
            return False
        return defender.current_status.magnet_rise_turns_remaining > 0 and not defender.is_forced_grounded

    # pokemonが持ち物を失った（消費以外で手放した）ときの処理。かるわざは、はたきおとす・トリックで持ち物を失っても発動する
    def on_item_lost(self, pokemon: Pokemon):
        self.get_ability(pokemon).on_item_consumed(self, pokemon)

    # みちづれ・おんねん: attackerの攻撃でdefenderが瀕死になったとき、defenderがみちづれ状態ならattackerも瀕死になり、
    # おんねん状態ならattackerがその攻撃に使った技のPPが0になる
    def apply_faint_retaliation(self, attacker: Pokemon, defender: Pokemon, move: BaseMove):
        status = defender.current_status
        if status.is_destiny_bond_active:
            attacker.current_status.current_hp = 0
        if status.is_grudge_active:
            move.current_pp = 0
        status.is_destiny_bond_active = False
        status.is_grudge_active = False

    # みちづれ: 次に自分が行動しようとするまでの間に、相手の攻撃で瀕死になると相手も瀕死にする
    def perform_destiny_bond(self, attacker: Pokemon):
        attacker.current_status.is_destiny_bond_active = True

    # おんねん: 次に自分が行動しようとするまでの間に、相手の攻撃で瀕死になるとその技のPPを0にする
    def perform_grudge(self, attacker: Pokemon):
        attacker.current_status.is_grudge_active = True

    # はたきおとす: 相手の持ち物をはたき落とす（対戦中は戻らず、リサイクルでも取り戻せない）。ねんちゃくなら落とせない
    # 第4世代仕様で、落とされた個体は以後トリックで持ち物を受け取れない（交代しても続く）
    def perform_knock_off(self, attacker: Pokemon, target: Pokemon):
        if self.is_shielded_by_substitute(target, attacker):
            return
        if target.item is None:
            return
        if self.get_target_ability(target, attacker).prevents_item_removal:
            self.reveal_ability(target)
            return
        target.item = None
        target.is_item_knocked_off = True
        self.on_item_lost(target)

    # むしくい・ついばむ: 相手の持っているきのみを奪って食べ、その効果を自分が得る（HP等の発動条件に関係なく食べる）
    # 第4世代では相手がねんちゃくでも奪える（ねんちゃくが防ぐようになったのは第5世代から）。
    # 食べられたきのみは相手のリサイクルでも取り戻せない
    # 半減実のように、食べても効果が無いきのみは奪うだけになる
    def perform_eat_berry(self, attacker: Pokemon, target: Pokemon):
        if self.is_shielded_by_substitute(target, attacker):
            return
        berry = target.item
        if berry is None or not berry.is_berry:
            return
        target.item = None
        self.on_item_lost(target)
        if not self.is_fainted(attacker):
            berry.on_flung(self, attacker, attacker)

    # トリック: 自分と相手の持ち物を入れ替える。両者とも持ち物が無い、相手がねんちゃく、
    # またはどちらかが持ち物をはたきおとされていれば失敗する
    # 入れ替えた後は、こだわり系の持ち物による技の固定を解除する（受け取った側は次に使った技に固定される）
    def perform_trick(self, attacker: Pokemon, target: Pokemon):
        if attacker.item is None and target.item is None:
            return
        if attacker.is_item_knocked_off or target.is_item_knocked_off:
            return
        if self.get_target_ability(target, attacker).prevents_item_removal:
            self.reveal_ability(target)
            return
        attacker.item, target.item = target.item, attacker.item
        for pokemon in (attacker, target):
            pokemon.current_status.choice_locked_move = None
            if pokemon.item is None:
                self.on_item_lost(pokemon)

    # リサイクル: 最後に消費した持ち物を取り戻す。持ち物を持っている、または消費した持ち物が無ければ失敗する
    def perform_recycle(self, attacker: Pokemon):
        if attacker.item is not None or attacker.consumed_item is None:
            return
        attacker.item = attacker.consumed_item
        attacker.consumed_item = None

    # なげつける: 投げつけた持ち物（技を出した時点で手放し済み）の追加効果を、相手に与える
    # (きのみ・しろいハーブは相手が食べた・使った扱いになり、どくどくだまはもうどく、おうじゃのしるし・するどいキバはひるませる)
    def apply_flung_item_effect(self, target: Pokemon, item, source: Pokemon):
        if item is None or self.is_fainted(target) or self.is_shielded_by_substitute(target, source):
            return
        item.on_flung(self, target, source)

    # しめつけ系の技（まきつく・すなじごく・うずしお・マグマストーム）: 相手を2〜5ターン（ねばりのかぎづめなら5ターン）締め付ける
    # 既に締め付けられていれば、ターン数は延長しない
    def perform_bind(self, attacker: Pokemon, target: Pokemon):
        status = target.current_status
        if self.is_fainted(target) or status.bound_turns_remaining > 0 or self.is_shielded_by_substitute(target, attacker):
            return
        turns = self.rng.choices([2, 3, 4, 5], weights=[3, 3, 1, 1])[0]
        status.bound_turns_remaining = attacker.held_item.get_binding_turns(turns)
        status.bound_by = attacker

    # くろいまなざし: 相手を逃げられなくする（使ったポケモンが場を退くまで。バトンタッチで退いた場合は交代先に引き継ぐ）。
    # 既に逃げられない状態なら失敗する。まもる・みがわりで防がれる
    # 逃げられない間は手動で交代できない（とんぼがえり・バトンタッチ・ほえるによる交代は、第4世代仕様でも防げない）
    def perform_mean_look(self, attacker: Pokemon, target: Pokemon):
        if target.current_status.trapped_by is not None:
            return
        target.current_status.trapped_by = attacker

    # pokemonが自分の意思で交代できない状態か（くろいまなざし・しめつけ系の技・ねをはる）。相手の特性による拘束はcan_switch_outで判定する
    def is_trapped(self, pokemon: Pokemon) -> bool:
        status = pokemon.current_status
        return status.trapped_by is not None or status.bound_turns_remaining > 0 or status.is_ingrained

    # ほえる: 相手を強制的に交代させる。交代先は手持ちの生きている個体からランダムに選ぶ
    # 交代できる個体がいない、相手がきゅうばん、またはねをはるで根を張っていれば失敗する
    def perform_force_switch(self, attacker: Pokemon, target: Pokemon):
        if self.is_fainted(target):
            return
        if self.get_target_ability(target, attacker).prevents_forced_switch:
            self.reveal_ability(target)
            return
        if target.current_status.is_ingrained:
            return
        trainer = self.get_trainer(target)
        candidates = [index for index, pokemon in enumerate(trainer.party)
                      if index != trainer.active_index and not self.is_fainted(pokemon)]
        if not candidates:
            return
        self.switch_in(trainer, self.rng.choice(candidates), reason="forced")

    # バトンタッチ: 能力ランク等を引き継いで、手持ちの生きている個体に交代する（いなければ失敗）
    # 交代先はreplacement_policyに聞く
    def perform_baton_pass(self, pokemon: Pokemon):
        if self.is_fainted(pokemon):
            return
        trainer = self.get_trainer(pokemon)
        next_index = self.choose_replacement(trainer, "baton_pass")
        if next_index is None:
            return
        self.switch_in(trainer, next_index, baton_pass=True, reason="baton_pass")

    # ちょうはつ: 相手を3〜5ターンの間、変化技を使えなくする。既にちょうはつ状態なら失敗する
    def perform_taunt(self, target: Pokemon):
        if target.current_status.taunt_turns_remaining > 0:
            return
        target.current_status.taunt_turns_remaining = self.rng.randint(*TAUNT_TURNS_RANGE)

    # アンコール: 相手が直前に使った技を、4〜8ターンの間それしか出せなくする
    # 既にアンコール状態、まだ技を使っていない、その技のPPが無い、固定できない技（アンコール・ものまね・
    # わるあがき）なら失敗する
    def perform_encore(self, target: Pokemon):
        status = target.current_status
        if status.encore_move is not None:
            return
        move = self.find_last_used_move(target)
        if move is None or move.current_pp <= 0 or move.id == ENCORE_ID:
            return
        if move.id == MIMIC_ID:
            return
        status.encore_move = move
        status.encore_turns_remaining = self.rng.randint(*ENCORE_TURNS_RANGE)

    # かなしばり: 相手が直前に使った技を、4〜7ターンの間使えなくする
    # 既にかなしばり状態、まだ技を使っていない、その技のPPが無いなら失敗する
    def perform_disable(self, target: Pokemon):
        status = target.current_status
        if status.disabled_move is not None:
            return
        move = self.find_last_used_move(target)
        if move is None or move.current_pp <= 0:
            return
        status.disabled_move = move
        status.disable_turns_remaining = self.rng.randint(*DISABLE_TURNS_RANGE)

    # いちゃもん: 相手が同じ技を2回続けて出せなくする（交代するまで）。既にいちゃもん状態なら失敗する
    def perform_torment(self, target: Pokemon):
        target.current_status.is_tormented = True

    # あくむ: ねむっている相手を、ねむっている間毎ターン最大HPの1/4ずつ削る状態にする
    # 相手がねむっていない、または既にあくむ状態なら失敗する
    def perform_nightmare(self, target: Pokemon):
        status = target.current_status
        if status.status_condition != "sleep" or status.has_nightmare:
            return
        status.has_nightmare = True

    # うらみ: 相手が直前に使った技のPPを4減らす。まだ技を使っていない、その技のPPが無いなら失敗する
    def perform_spite(self, target: Pokemon):
        move = self.find_last_used_move(target)
        if move is None or move.current_pp <= 0:
            return
        move.current_pp = max(0, move.current_pp - SPITE_PP_REDUCTION)

    # でんじふゆう: 5ターンの間、じめん技・まきびし・どくびしを受けなくなる。既に浮いている、またはねをはるで根を張っていれば失敗する
    def perform_magnet_rise(self, attacker: Pokemon):
        if attacker.current_status.magnet_rise_turns_remaining > 0 or attacker.current_status.is_ingrained:
            return
        attacker.current_status.magnet_rise_turns_remaining = MAGNET_RISE_DURATION

    # ねごと: ねむっている間だけ使え、自分の他の技からランダムに1つ選んで使う（呼び出した技のPPは減らない）
    # ねごと自身・溜め技・きあいパンチ等は呼び出せない。ねむっていない、または呼び出せる技が無ければ失敗する
    def perform_sleep_talk(self, attacker: Pokemon, defender: Pokemon, sleep_talk_move: BaseMove, result: dict) -> dict:
        if attacker.current_status.status_condition != "sleep":
            return result
        candidates = [move for move in attacker.moves
                      if not move.cannot_be_called_by_sleep_talk and not move.requires_charge_turn]
        if not candidates:
            return result

        called_move = self.rng.choice(candidates)
        self.record_move_event("called_move", attacker, called_move)
        attacker.current_status.last_move_used_type = called_move.type
        self.consume_pressure_pp_for_called_move(attacker, defender, sleep_talk_move, called_move)
        if called_move.is_explosive and self.is_explosion_prevented(attacker):
            return result
        if called_move.user_faints_on_use:
            attacker.current_status.current_hp = 0
        if called_move.is_delayed_attack:
            return self.perform_future_sight(attacker, defender, called_move, result)
        return self._resolve_move_hit(attacker, defender, called_move, result)

    # みらいよち: 使ったターンを含めて3回目のターン終了時に、相手の場に出ているポケモンを攻撃する
    # 第4世代仕様で、ダメージは使った時点の能力で計算し（タイプなし扱いで相性・タイプ一致の影響を受けず、急所にも当たらない）、
    # 命中判定は攻撃する時に行う。相手の場に既にみらいよちが向けられていれば失敗する
    def perform_future_sight(self, attacker: Pokemon, defender: Pokemon, move: BaseMove, result: dict) -> dict:
        trainer = self.get_trainer(defender)
        if trainer.future_sight_turns_remaining > 0 or self.is_fainted(defender):
            return result

        damage = calculate_damage(
            attacker, defender, move, self.get_effective_weather(), self.is_screen_active(defender, move), False,
            self.get_stages(attacker), self.get_stages(defender), 1.0,
            self.get_ability(attacker), self.get_target_ability(defender, attacker), is_critical=False, rng=self.rng,
        )
        trainer.future_sight_turns_remaining = FUTURE_SIGHT_DELAY
        trainer.future_sight_damage = damage
        trainer.future_sight_hitrate = move.hitrate
        result["hit"] = True
        return result

    # ターン終了時、みらいよちの残りターンを1減らし、0になったらその時点で場に出ている個体を攻撃する
    # 第4世代仕様で、まもるでは防げないが、身代わりは無視しない（身代わりが受け、超えた分は本体に届かない）
    def apply_future_sight(self):
        for pokemon in self.get_speed_order():
            trainer = self.get_trainer(pokemon)
            if trainer.future_sight_turns_remaining <= 0:
                continue
            trainer.future_sight_turns_remaining -= 1
            if trainer.future_sight_turns_remaining > 0:
                continue

            target = trainer.active
            if self.is_fainted(target) or not check_hit(trainer.future_sight_hitrate, self.rng):
                continue
            if self.has_substitute(target):
                self.apply_substitute_damage(target, trainer.future_sight_damage)
                continue
            had_full_hp = target.current_status.current_hp == target.status.hp
            # 第4世代仕様で、みらいよちのダメージはこらえるでは耐えられない（きあいのタスキ等の持ち物では耐える）
            damage, endured_by_item = self.apply_survival_effects(target, trainer.future_sight_damage, had_full_hp,
                                                                  can_endure=False)
            self.apply_damage(target, damage)
            if endured_by_item:
                self.consume_survival_item(target)

    # ---- みがわり・じこあんじ・パワートリック ----

    # pokemonの前に身代わりがいるかどうか
    def has_substitute(self, pokemon: Pokemon) -> bool:
        return pokemon.current_status.substitute_hp > 0

    # 相手(source)からtargetへの効果（状態異常・能力ランクダウン・ひるみ・はたきおとす等）が、みがわりで防がれるかどうか
    # 身代わりがいる間に加え、今処理している攻撃を身代わりが受け止めた場合（その攻撃で壊れた場合を含む）も防ぐ
    # いかく等の特性も、効果の発生元(source)が相手なら防がれる
    def is_shielded_by_substitute(self, target: Pokemon, source: Pokemon = None) -> bool:
        if source is None or source is target:
            return False
        return self.has_substitute(target) or target is self.substitute_absorbed_target

    # みがわり: 最大HPの1/4（端数切り捨て）を払って、そのHPを持つ身代わりを作る
    # 既に身代わりがいる、残りHPが払うHP以下（使うと瀕死になる）、払うHPが0（最大HP1のヌケニン等）なら失敗する
    def perform_substitute(self, attacker: Pokemon):
        status = attacker.current_status
        cost = int(attacker.status.hp * SUBSTITUTE_HP_RATIO)
        if self.has_substitute(attacker) or cost <= 0 or status.current_hp <= cost:
            return
        self.apply_damage(attacker, cost)
        status.substitute_hp = cost

    # 身代わりにdamageを与え、実際に身代わりが受けたダメージ（身代わりの残りHPが上限）を返す。残りHPが0になると身代わりは壊れる
    def apply_substitute_damage(self, target: Pokemon, damage: int) -> int:
        status = target.current_status
        absorbed = min(damage, status.substitute_hp)
        status.substitute_hp -= absorbed
        return absorbed

    # じこあんじ: targetの能力ランク（命中率・回避率を含む）を、そのままattackerにコピーする
    # (まもる・みがわりに防がれない。第4世代仕様で、急所ランクはコピーしない)
    def perform_psych_up(self, attacker: Pokemon, target: Pokemon):
        copied = StatStages(**vars(self.get_stages(target)))
        if attacker is self.pokemon1:
            self.stages1 = copied
        else:
            self.stages2 = copied

    # パワートリック: pokemonの攻撃と防御の実数値を入れ替える。もう一度使うと元に戻る
    # 能力ランクは入れ替えない。入れ替えた状態は交代すると元に戻る（バトンタッチでは引き継ぐ）
    def perform_power_trick(self, pokemon: Pokemon):
        status = pokemon.status
        status.atk, status.defense = status.defense, status.atk
        pokemon.current_status.is_power_trick_active = not pokemon.current_status.is_power_trick_active

    # ---- 毎ターンの回復・吸収（ねをはる・アクアリング・やどりぎのタネ） ----

    # pokemonのHPをamountだけ回復する（最大HPを超えない）
    def restore_hp(self, pokemon: Pokemon, amount: int):
        pokemon.current_status.current_hp = min(pokemon.status.hp, pokemon.current_status.current_hp + amount)

    # ねをはる: 根を張り、毎ターン終了時に最大HPの1/16を回復する。自分の意思で交代できず、ほえるも受けなくなり、
    # 地面にいる扱いになる（ひこうタイプ・ふゆうでもじめん技が当たる）。既に根を張っていれば失敗する
    def perform_ingrain(self, attacker: Pokemon):
        attacker.current_status.is_ingrained = True

    # アクアリング: 毎ターン終了時に最大HPの1/16を回復する。既にアクアリングを張っていれば失敗する
    def perform_aqua_ring(self, attacker: Pokemon):
        attacker.current_status.has_aqua_ring = True

    # やどりぎのタネ: 相手に種を植え、毎ターン終了時に相手の最大HPの1/8を奪って自分の場のポケモンを回復する
    # くさタイプ、既に種を植えられている相手には失敗する（みがわり・まもるで防がれる）
    def perform_leech_seed(self, target: Pokemon):
        if self.is_fainted(target) or TYPE_ID_GRASS in (target.type1, target.type2):
            return
        target.current_status.is_seeded = True

    # ターン終了時の、アクアリング・ねをはるの回復（おおきなねっこを持っていれば回復量1.3倍）
    def apply_end_of_turn_recovery(self, targets=None):
        for pokemon in self.get_end_of_turn_targets(targets):
            if self.is_fainted(pokemon):
                continue
            status = pokemon.current_status
            multiplier = pokemon.held_item.get_drain_multiplier()
            if status.is_ingrained:
                self.restore_hp(pokemon, max(1, int(int(pokemon.status.hp * INGRAIN_HEAL_RATIO) * multiplier)))
            if status.has_aqua_ring:
                self.restore_hp(pokemon, max(1, int(int(pokemon.status.hp * AQUA_RING_HEAL_RATIO) * multiplier)))

    # ターン終了時の、やどりぎのタネの吸収。種を植えられた側が最大HPの1/8（残りHPが上限）を失い、
    # 同じ量だけ相手の場のポケモンが回復する（おおきなねっこなら1.3倍。植えられた側がヘドロえきなら、回復する代わりにダメージを受ける）
    # 種を植えた個体が交代していても、今相手の場に出ている個体が回復する
    def apply_end_of_turn_leech_seed(self, targets=None):
        for pokemon in self.get_end_of_turn_targets(targets):
            if not pokemon.current_status.is_seeded or self.is_fainted(pokemon):
                continue
            receiver = self.get_opponent(pokemon)
            drained = min(pokemon.current_status.current_hp, max(1, int(pokemon.status.hp * LEECH_SEED_DRAIN_RATIO)))
            # マジックガードならHPを奪われず、相手も回復しない
            if not self.apply_indirect_damage(pokemon, drained):
                continue
            if self.is_fainted(receiver):
                continue
            amount = int(drained * receiver.held_item.get_drain_multiplier())
            if self.get_ability(pokemon).damages_drainer:
                self.apply_indirect_damage(receiver, amount)
            else:
                self.restore_hp(receiver, amount)

    # ---- あくび・ほろびのうた・メロメロ ----

    # あくび: 相手をねむけ状態にし、次のターンの終わりにねむらせる
    # 相手が既に状態異常・ねむけ状態、またはねむり状態にならない（ふみん等。かたやぶりなら無視）なら失敗する
    # (みがわり・まもるで防がれる)
    def perform_yawn(self, attacker: Pokemon, target: Pokemon):
        status = target.current_status
        if self.is_fainted(target) or status.status_condition is not None or status.yawn_turns_remaining > 0:
            return
        if not self.can_receive_status(target, "sleep", attacker):
            self.reveal_status_immunity_ability(target, "sleep", attacker)
            return
        # しんぴのまもりの場では、ねむけ状態にならない（既にねむけ状態なら、しんぴのまもりを張ってもねむる）
        if self.is_safeguarded(target):
            return
        status.yawn_turns_remaining = YAWN_DURATION

    # ほろびのうた: 使った本人を含む場の全員に、ほろびのカウントを付ける（カウント0になったターンの終わりに瀕死）
    # 既にカウントがある個体はカウントし直さない。使った本人以外は、ぼうおんで防げる（かたやぶりなら無視）
    # まもる・みがわりには防がれない
    def perform_perish_song(self, attacker: Pokemon, move: BaseMove):
        for pokemon in (attacker, self.get_opponent(attacker)):
            status = pokemon.current_status
            if self.is_fainted(pokemon) or status.perish_turns_remaining > 0:
                continue
            # ぼうおんなら、使った本人でもカウントが付かない
            if self.get_target_ability(pokemon, attacker).on_try_hit(self, attacker, pokemon, move):
                continue
            status.perish_turns_remaining = PERISH_SONG_DURATION

    # ターン終了時、ほろびのうたのカウントを1減らし、0になった個体を瀕死にする
    def apply_perish_song(self):
        for pokemon in self.get_speed_order():
            status = pokemon.current_status
            if status.perish_turns_remaining <= 0 or self.is_fainted(pokemon):
                continue
            status.perish_turns_remaining -= 1
            if status.perish_turns_remaining <= 0:
                status.current_hp = 0

    # メロメロ: 性別が違う相手をメロメロ状態にし、行動するたびに1/2の確率で動けなくする
    # どちらかが性別不明、同じ性別、相手が既にメロメロ状態、またはどんかん（かたやぶりなら無視）なら失敗する
    # (まもるで防がれるが、みがわりは無視する)
    def perform_attract(self, attacker: Pokemon, target: Pokemon):
        if attacker.gender is None or target.gender is None or attacker.gender == target.gender:
            return
        if target.current_status.infatuated_by is not None:
            return
        if self.get_target_ability(target, attacker).prevents_infatuation:
            self.reveal_ability(target)
            return
        target.current_status.infatuated_by = attacker
        # あかいいと: メロメロにされた側が持っていれば、メロメロにした相手もメロメロにする
        target.held_item.on_infatuated(self, target, attacker)

    # ---- こうそくスピン ----

    # こうそくスピン: 自分にかかっているしめつけ系の技・やどりぎのタネと、自分の場のまきびし・どくびし・ステルスロックを取り除く
    # (反動等で瀕死になっていれば何もしない)
    def perform_rapid_spin(self, attacker: Pokemon):
        if self.is_fainted(attacker):
            return
        status = attacker.current_status
        status.bound_turns_remaining = 0
        status.bound_by = None
        status.is_seeded = False
        trainer = self.get_trainer(attacker)
        trainer.stealth_rock = False
        trainer.spikes = 0
        trainer.toxic_spikes = 0

    # ---- はねやすめ ----

    # はねやすめ: 最大HPの1/2を回復し、そのターンの終わりまでひこうタイプが無くなる（HPが満タンなら失敗する。Roost.try_executeで判定済み）
    # ひこう・他のタイプの2タイプなら他のタイプだけの単タイプになる。ひこう単タイプはノーマルタイプとして扱う（推測。第4世代のデータに該当する種族はいない）
    def perform_roost(self, attacker: Pokemon):
        self.apply_heal(attacker, ROOST_HEAL_RATIO)
        status = attacker.current_status
        if TYPE_ID_FLYING not in (attacker.type1, attacker.type2) or status.roost_original_types is not None:
            return
        status.roost_original_types = (attacker.type1, attacker.type2)
        remaining_types = [t for t in (attacker.type1, attacker.type2) if t is not None and t != TYPE_ID_FLYING]
        attacker.type1 = remaining_types[0] if remaining_types else TYPE_ID_NORMAL
        attacker.type2 = None

    # はねやすめで無くしたひこうタイプを元に戻す（ターンの終わり・場を退いたとき）
    def restore_roost_types(self, pokemon: Pokemon):
        status = pokemon.current_status
        if status.roost_original_types is None:
            return
        pokemon.type1, pokemon.type2 = status.roost_original_types
        status.roost_original_types = None

    # ---- トリックルーム・つぼをつく ----

    # トリックルーム: 使ったターンを含めて5ターンの間、同じ優先度の中で素早さの遅い順に行動する。効果中に使うと解除される
    def perform_trick_room(self):
        if self.trick_room_turns_remaining > 0:
            self.trick_room_turns_remaining = 0
        else:
            self.trick_room_turns_remaining = TRICK_ROOM_DURATION

    # トリックルームの残りターンを1減らす
    def tick_trick_room(self):
        if self.trick_room_turns_remaining > 0:
            self.trick_room_turns_remaining -= 1

    # つぼをつく: 攻撃・防御・特攻・特防・素早さ・命中率・回避率のうち、+6でないものからランダムに1つ選んでランクを+2する
    # 全て+6なら失敗する。第4世代仕様で、自分にみがわりがいると失敗する
    def perform_acupressure(self, attacker: Pokemon):
        if self.has_substitute(attacker):
            return
        stages = self.get_stages(attacker)
        candidates = [stat for stat in ACUPRESSURE_STATS if getattr(stages, stat) < 6]
        if not candidates:
            return
        self.change_stage(attacker, self.rng.choice(candidates), ACUPRESSURE_STAGES)
