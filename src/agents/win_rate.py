"""今の勝率の見積もり（モンテカルロ法）。考え方・前提・限界は docs/ai-win-rate.md。

観測と、推測した相手のセットから「今の状態の仮の対戦」を組み立て、決着まで何度も進めて、勝った割合を出す。
"""
import random
from dataclasses import dataclass
from typing import Optional, Sequence, Tuple

from agents.base import FactoryAgent
from agents.assumed_battle import build_own_pokemon
from agents.greedy_agent import GreedyAgent
from agents.opponent_memory import OpponentMemory
from agents.set_inference import OpponentSampler
from battlelogic.battle import (SCREEN_DURATION, SLEEP_TURNS_RANGE, TOXIC_COUNTER_MAX, WEATHER_DURATION,
                                Battle)
from battlelogic.stat_stage import StatStages
from factory.battle_runner import AgentSide, make_original_trainer
from factory.generation import FactoryPokemon
from factory.observation import HP_BAR_STEPS, OWNER_OPPONENT, OWNER_OWN, SideConditions, TurnObservation
from item.duration import EXTENDED_SCREEN_DURATION
from item.itemfactory import create_item
from pokemon import Pokemon
from trainer import Trainer

# 付いているかどうかだけで決まる一時的な状態（観測での名前 → CurrentStatusの属性と値）
# 残りターン数が見えないものは、続く長さの真ん中くらいの値にする
_VOLATILE_VALUES = {
    "seeded": ("is_seeded", True),
    "cursed": ("is_cursed", True),
    "ingrained": ("is_ingrained", True),
    "aqua_ring": ("has_aqua_ring", True),
    "taunted": ("taunt_turns_remaining", 2),
    "tormented": ("is_tormented", True),
    "perish_song": ("perish_turns_remaining", 2),
    "drowsy": ("yawn_turns_remaining", 1),
    "recharging": ("must_recharge", True),
    "identified": ("is_identified", True),
    "magnet_rise": ("magnet_rise_turns_remaining", 3),
    "nightmare": ("has_nightmare", True),
    "charged": ("charge_turns_remaining", 1),
    "stockpiled": ("stockpile_count", 1),
    "ability_suppressed": ("is_ability_suppressed", True),
    "power_trick": ("is_power_trick_active", True),
    "destiny_bond": ("is_destiny_bond_active", True),
    "grudge": ("is_grudge_active", True),
}


# 見積もりの結果。battles回進めて、wins回勝った
@dataclass(frozen=True)
class WinRateEstimate:
    wins: int
    battles: int

    @property
    def rate(self) -> float:
        return self.wins / self.battles


class WinRateEstimator:
    def __init__(self, rng: random.Random, battles: int = 100):
        self.rng = rng
        self.battles = battles
        # 呼び出し側が、判断のたびに観測を見せる（see_rentals・see_trade・start_battle・see_events）
        self.memory = OpponentMemory()

    # 行動を選ぶときの観測から、今の勝率を見積もる
    # 自分は貪欲法、相手は原作の相手トレーナーの思考で、決着まで進める
    def estimate(self, observation: TurnObservation) -> WinRateEstimate:
        sampler = OpponentSampler.from_turn(observation, self.memory.excluded_items)
        wins = 0
        for _ in range(self.battles):
            battle = build_current_battle(observation, sampler.sample(self.rng), self.memory, self.rng)
            # 観測はターンの頭（start_turnの後）のものなので、そのターンの行動から始める
            if not battle.resolve_turn(*battle.choose_actions()):
                battle.run_to_end()
            wins += battle.get_winning_trainer(draw_winner=battle.trainer2) is battle.trainer1
        return WinRateEstimate(wins, self.battles)


# 観測のとおりの状態の、仮の対戦を組み立てる。opponent_teamは、くじで決めた相手の3体
# own_agentは自分の側の判断をする Agent（省略すると貪欲法）
def build_current_battle(observation: TurnObservation, opponent_team: Sequence[FactoryPokemon], memory: OpponentMemory,
                         rng: random.Random, own_agent: Optional[FactoryAgent] = None) -> Battle:
    own = AgentSide(own_agent or GreedyAgent(rng), 1, [view.pokemon for view in observation.own_team], observation.context,
                    observation.hint).make_trainer()
    own.party = [build_own_pokemon(view) for view in observation.own_team]
    own.active_index = observation.own_active_index
    opponent = make_original_trainer(opponent_team, observation.context)
    for view in observation.opponent_seen:
        _apply_opponent_view(opponent.party[view.party_index], view, memory)
    opponent.active_index = observation.opponent_active_index
    for pokemon in own.party + opponent.party:
        _fill_status_turns(pokemon, rng)

    battle = Battle(own, opponent, rng=rng)
    battle.turn = observation.turn
    battle.stages1, battle.stages2 = StatStages(**observation.own_stages), StatStages(**observation.opponent_stages)
    _apply_side(own, observation.own_side)
    _apply_side(opponent, observation.opponent_side)
    battle.weather = observation.weather
    battle.weather_turns_remaining = _remaining_weather_turns(observation, memory)
    battle.trick_room_turns_remaining = observation.trick_room_turns
    for owner, pokemon, other, volatiles in (
            (OWNER_OWN, own.active, opponent.active, observation.own_volatile),
            (OWNER_OPPONENT, opponent.active, own.active, observation.opponent_volatile)):
        _apply_volatiles(pokemon, other, volatiles, rng)
        if owner == OWNER_OPPONENT and "power_trick" in volatiles:
            # 自分の実数値は、入れ替わった後のものが観測に入っている
            pokemon.status.atk, pokemon.status.defense = pokemon.status.defense, pokemon.status.atk
        status = pokemon.current_status
        status.turns_on_field = observation.turn - memory.switched_in_turns.get(owner, 0)
        if status.toxic_counter > 0:
            status.toxic_counter = min(TOXIC_COUNTER_MAX, max(1, status.turns_on_field))
        status.last_move_used_id = memory.last_move_ids.get(owner)
        _apply_last_move(pokemon, volatiles)

    # ここまでの書き換えを、対戦の経過として残さない。その後で、場の個体が出てきた記録だけを作る
    # （貪欲法・相手の思考が、いつ場に出たか・何が見えているかを、対戦の経過から読むため）
    battle.record_state_changes()
    battle.events.clear()
    for owner, trainer in ((OWNER_OWN, own), (OWNER_OPPONENT, opponent)):
        battle.turn = memory.switched_in_turns.get(owner, 0)
        battle.record_switch_in(trainer, "lead")
    battle.turn = observation.turn
    return battle


# 場に出てから最後に使った技で決まる状態（こだわり系の固定・アンコール・溜め技の途中）を写す
def _apply_last_move(pokemon: Pokemon, volatiles: Sequence[str]):
    status = pokemon.current_status
    for move in pokemon.moves:
        if move.id != status.last_move_used_id:
            continue
        if pokemon.held_item.locks_move:
            status.choice_locked_move = move
        if "encored" in volatiles:
            status.encore_move, status.encore_turns_remaining = move, 3
        if "charging" in volatiles:
            status.charging_move, status.is_invulnerable = move, move.charge_is_invulnerable


# 相手の1体に、見えている状態（HP・状態異常・タイプ・変わった持ち物）を写す
def _apply_opponent_view(pokemon: Pokemon, view, memory: OpponentMemory):
    status = pokemon.current_status
    if view.hp_ratio <= 0:
        status.current_hp = 0
    elif view.hp_ratio < 1:
        # 見えるHPは1/48刻みの切り捨てなので、その幅の真ん中とみなす
        status.current_hp = max(1, int(pokemon.status.hp * (view.hp_ratio + 0.5 / HP_BAR_STEPS)))
    status.status_condition = "poison" if view.status_condition == "toxic" else view.status_condition
    status.toxic_counter = 1 if view.status_condition == "toxic" else 0
    if view.is_active:
        pokemon.type1, pokemon.type2 = view.types
    if view.party_index in memory.changed_items:
        item_id = memory.changed_items[view.party_index]
        pokemon.item = create_item(item_id) if item_id is not None else None


# ねむりの残りターンは見えないので、あり得る範囲から選ぶ
def _fill_status_turns(pokemon: Pokemon, rng: random.Random):
    if pokemon.current_status.status_condition == "sleep":
        pokemon.current_status.sleep_turns_remaining = rng.randint(*SLEEP_TURNS_RANGE)


# 壁の (全体のターン数, 残りターン数)。ふつうの長さより長く続いていれば、ひかりのねんどで延びているとみなす
def _screen_turns(elapsed: int) -> Tuple[int, int]:
    duration = SCREEN_DURATION if elapsed < SCREEN_DURATION else EXTENDED_SCREEN_DURATION
    return duration, max(1, duration - elapsed)


def _apply_side(trainer: Trainer, side: SideConditions):
    if side.reflect_elapsed_turns is not None:
        trainer.reflect_duration, trainer.reflect_turns_remaining = _screen_turns(side.reflect_elapsed_turns)
    if side.light_screen_elapsed_turns is not None:
        trainer.light_screen_duration, trainer.light_screen_turns_remaining = \
            _screen_turns(side.light_screen_elapsed_turns)
    trainer.safeguard_turns_remaining = side.safeguard_turns
    trainer.stealth_rock, trainer.spikes, trainer.toxic_spikes = side.stealth_rock, side.spikes, side.toxic_spikes


# 天候の残りターン。技の天候は5ターンなので、それより長く続いていれば、終わらない天候（特性によるもの）とみなす（None）
def _remaining_weather_turns(observation: TurnObservation, memory: OpponentMemory) -> Optional[int]:
    if observation.weather is None:
        return 0
    elapsed = observation.turn - memory.weather_turn
    return WEATHER_DURATION - elapsed if elapsed < WEATHER_DURATION else None


def _apply_volatiles(pokemon: Pokemon, other: Pokemon, volatiles: Sequence[str], rng: random.Random):
    status = pokemon.current_status
    for name in volatiles:
        if name in _VOLATILE_VALUES:
            attribute, value = _VOLATILE_VALUES[name]
            setattr(status, attribute, value)
    if "confused" in volatiles:
        status.confusion_turns_remaining = rng.randint(1, 4)
    if "substitute" in volatiles:
        status.substitute_hp = max(1, pokemon.status.hp // 4)
    if "infatuated" in volatiles:
        status.infatuated_by = other
    if "trapped" in volatiles:
        status.trapped_by = other
    if "bound" in volatiles:
        status.bound_by, status.bound_turns_remaining = other, 2
