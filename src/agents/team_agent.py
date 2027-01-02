"""レンタル・並び順・交換を、モンテカルロ対戦で評価して選ぶ Agent（CLAUDE.md 6節の3）。

対戦中の判断は GreedyAgent のままなので、greedy との成績の差が、そのままチームの選び方の差になる。
考え方・結果・限界は docs/ai-team-evaluation.md。
"""
import itertools
import random
from typing import List, Optional, Sequence, Tuple

from agents.base import DECISION_ORDER, DECISION_RENTALS, DECISION_TRADE
from agents.greedy_agent import GreedyAgent
from agents.opponent_memory import OpponentMemory
from agents.set_inference import OpponentSampler
from agents.team_evaluation import CandidateResult, UpcomingOpponents, compare_teams
from factory import rules
from factory.generation import FactoryPokemon
from factory.observation import (OWNER_OPPONENT, BattleEndObservation, OrderObservation, RentalObservation,
                                 TradeObservation, TurnObservation)
from readpokemondata import load_pokemon_data


class TeamEvaluatingAgent(GreedyAgent):
    # *_battlesは、1回の判断で試す対戦の合計。next_shareは、レンタル・交換の評価で次の相手を使う割合
    def __init__(self, rng: random.Random, rental_battles: int = 320, order_battles: int = 60,
                 trade_battles: int = 200, next_share: float = 0.5):
        super().__init__(rng)
        self.rental_battles = rental_battles
        self.order_battles = order_battles
        self.trade_battles = trade_battles
        self.next_share = next_share
        self._memory = OpponentMemory()
        # 次の相手が持っていないと分かっている種族（レンタル候補の6体、または、交換する前の自分と直前の相手の3体）
        self._excluded_species: List[int] = []
        # 直前の対戦の最後の観測と、それより後に見えた相手の技
        self._last_turn: Optional[TurnObservation] = None
        self._late_moves: List[Tuple[int, int]] = []
        # 直前のレンタル・並び順・交換の根拠
        self._team_reasons: List[str] = []

    def has_reason(self, decision: str) -> bool:
        return decision in (DECISION_RENTALS, DECISION_ORDER, DECISION_TRADE) or super().has_reason(decision)

    def explain_team(self) -> Sequence[str]:
        return tuple(self._team_reasons)

    # 上位3つの候補の勝率を、根拠として残す
    def _remember_reasons(self, results: Sequence[CandidateResult], names: Sequence[str]):
        self._team_reasons = []
        for result in results[:3]:
            self._team_reasons.append(f"{names[result.index]}: 仮の相手への勝率 約{result.rate:.0%}（{result.battles}戦）")

    # ---- レンタル ----

    def choose_rentals(self, observation: RentalObservation) -> Sequence[int]:
        candidates = observation.candidates
        self._memory.see_rentals(observation)
        self._excluded_species = [pokemon.pokemon_id for pokemon in candidates]
        choices = list(itertools.combinations(range(len(candidates)), rules.TEAM_SIZE))
        opponents = UpcomingOpponents(observation.context, observation.hint, self._excluded_species,
                                      self._memory.excluded_items, self.next_share)

        # 並び順は対戦ごとに選び直すので、先発を順番に回して平均する
        def make_team(index: int, k: int) -> List[FactoryPokemon]:
            team = [candidates[position] for position in choices[index]]
            return _with_lead(team, k % rules.TEAM_SIZE)

        results = compare_teams(len(choices), make_team, opponents, self.rng, self.rental_battles)
        names = []
        for choice in choices:
            names.append("・".join(candidates[position].name for position in choice))
        self._remember_reasons(results, names)
        return list(choices[results[0].index])

    # ---- 並び順 ----

    # 先発だけを選ぶ。残りの2体は、倒れたときに choose_replacement が相手を見て選ぶので、並びはほとんど影響しない
    def choose_order(self, observation: OrderObservation) -> Sequence[int]:
        self._forget_battle()
        self._memory.start_battle()
        self._last_turn = None
        self._late_moves = []
        team = observation.team
        species = self._excluded_species + [pokemon.pokemon_id for pokemon in team]
        items = self._memory.excluded_items + [pokemon.item_id for pokemon in team]
        opponents = UpcomingOpponents(observation.context, observation.hint, species, items, next_share=1.0)
        results = compare_teams(len(team), lambda index, k: _with_lead(team, index), opponents, self.rng,
                                self.order_battles)
        self._remember_reasons(results, [f"先発 {pokemon.name}" for pokemon in team])
        return _with_lead(range(len(team)), results[0].index)

    # ---- 対戦中に見えたこと（交換でもらう個体のセットの推測に使う） ----

    def _remember_events(self, observation: TurnObservation):
        super()._remember_events(observation)
        self._memory.see_events(observation.new_events)
        self._last_turn = observation

    def on_battle_end(self, observation: BattleEndObservation):
        self._late_moves = []
        for event in observation.new_events:
            if event.kind == "move" and event.owner == OWNER_OPPONENT and event.data["is_original"] \
                    and event.data["move_id"] >= 0:
                self._late_moves.append((event.party_index, event.data["move_id"]))

    # ---- 交換 ----

    # 「交換しない」と、自分の1体 × 相手の1体の9通りを比べる
    def choose_trade(self, observation: TradeObservation) -> Optional[Tuple[int, int]]:
        team = observation.team
        # 直前の相手は、この時点で覚えている持ち物（前の候補・前の自分の手持ち）を持っていなかった
        foes = OpponentSampler.after_battle(self._last_turn, observation.opponent_pokemon_ids, self._late_moves,
                                            self._memory.excluded_items)
        self._memory.see_trade(observation)
        self._excluded_species = [pokemon.pokemon_id for pokemon in team] + list(observation.opponent_pokemon_ids)
        opponents = UpcomingOpponents(observation.context, observation.hint, self._excluded_species,
                                      self._memory.excluded_items, self.next_share)
        choices: List[Optional[Tuple[int, int]]] = [None]
        choices.extend(itertools.product(range(len(team)), range(len(observation.opponent_pokemon_ids))))
        received: List[List[FactoryPokemon]] = []

        def make_team(index: int, k: int) -> List[FactoryPokemon]:
            while len(received) <= k:
                received.append(foes.sample(self.rng))
            new_team = list(team)
            if choices[index] is not None:
                own_index, foe_index = choices[index]
                new_team[own_index] = received[k][foe_index]
            return _with_lead(new_team, k % rules.TEAM_SIZE)

        results = compare_teams(len(choices), make_team, opponents, self.rng, self.trade_battles)
        entries = load_pokemon_data()
        names = []
        for choice in choices:
            names.append("交換しない" if choice is None else
                         f"{team[choice[0]].name} → {entries[observation.opponent_pokemon_ids[choice[1]]]['name']}")
        self._remember_reasons(results, names)
        return choices[results[0].index]


# lead番目を先頭に出し、残りは元の順のままにした並び
def _with_lead(members: Sequence, lead: int) -> list:
    members = list(members)
    return [members[lead]] + members[:lead] + members[lead + 1:]
