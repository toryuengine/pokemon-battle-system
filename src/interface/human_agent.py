"""人間がCLIで判断する FactoryAgent。

観測を文字列にして見せ、入力で選ばせる。AIと同じ FactoryAgent を実装するので、FactoryChallenge からは区別されない
（CLAUDE.md 3.2節）。入力と出力は関数で差し替えられる（テストでは決まった入力を流し込む）。

advisor に別の Agent を渡すと、判断のたびにその Agent の選択を「助言」として見せる（CLAUDE.md 4節の助言）。
助言の Agent は同じ観測を受け取るだけで、実際の選択には使わない。
"""
import re
from typing import Callable, List, Optional, Sequence, Tuple

from agents.base import (DECISION_ACTION, DECISION_ORDER, DECISION_RENTALS, DECISION_REPLACEMENT, DECISION_TRADE,
                         FactoryAgent)
from agents.win_rate import WinRateEstimator
from experiments.stats import win_rate_interval
from factory import rules
from factory.observation import (BattleEndObservation, OrderObservation, RentalObservation, TradeObservation,
                                 TurnAction, TurnObservation)
from interface.narrator import Narrator
from interface.text import action_text, battle_state, context_text, hint_text, pokemon_detail, pokemon_name

QUIT_COMMANDS = ("q", "quit", "exit")
PAUSE_COMMANDS = ("s", "save")
HELP_TEXT = "（q: やめる  d: 自分の手持ちの詳細）"


# 入力で「やめる」が選ばれたとき。挑戦の途中で抜けるために投げる
class QuitGame(Exception):
    pass


# 入力で「やすむ」が選ばれたとき。対戦の合間（レンタル・並び順を決めるとき）にだけ選べる
# before_rentalがTrueなら、レンタルを選ぶ前に中断した
class PauseGame(Exception):
    def __init__(self, before_rental: bool):
        super().__init__()
        self.before_rental = before_rental


def _parse_numbers(text: str) -> Optional[List[int]]:
    tokens = [token for token in re.split(r"[\s,、]+", text.strip()) if token]
    if not tokens or not all(token.isdigit() for token in tokens):
        return None
    return [int(token) for token in tokens]


class HumanAgent(FactoryAgent):
    def __init__(self, input_fn: Callable[[str], str] = input, output_fn: Callable[[str], None] = print,
                 advisor: Optional[FactoryAgent] = None, advisor_name: str = "AI",
                 can_pause: bool = False, win_rate: Optional[WinRateEstimator] = None):
        self.input_fn = input_fn
        self.output_fn = output_fn
        self.advisor = advisor
        self.advisor_name = advisor_name
        # 渡すと、行動を選ぶたびに今の勝率の見積もりを出す
        self.win_rate = win_rate
        # 「やすむ」を選べるようにするか（PauseGame を受け取って保存する呼び出し側だけがTrueにする）
        self.can_pause = can_pause
        # 直前の判断で見せた助言。見せていなければNone、見せたなら (中身,) で、中身は判断の戻り値と同じ形
        # （「交換しない」という助言の中身もNoneなので、助言が無いときと区別できるように包む）
        self.shown_advice: Optional[tuple] = None
        self.narrator = Narrator()
        # 今の連勝数（直近の観測のもの）。「q」でやめるときに、消えてしまうことを知らせる
        self._win_streak = 0
        # 対戦中に「d」で見せる自分の手持ち（直近の観測のもの）
        self._last_team = ()

    # ---- 入出力 ----

    def show(self, *lines: str):
        for line in lines:
            self.output_fn(line)

    # やめてよいか。連勝しているときだけ確かめる（やめると連勝は残らないので、「s」と押し間違えても戻れるように）
    def _confirm_quit(self, can_pause_now: bool) -> bool:
        if self._win_streak == 0:
            return True
        hint = "（続きを残すなら、n の後に s: やすむ）" if can_pause_now else ""
        answer = self.input_fn(f"やめると、{self._win_streak}連勝の記録は残りません{hint}。やめますか？ (y/N) > ")
        return answer.strip().lower() == "y"

    def _ask(self, prompt: str, can_pause_now: bool = False) -> str:
        while True:
            text = self.input_fn(prompt).strip()
            if text.lower() in QUIT_COMMANDS:
                if self._confirm_quit(can_pause_now):
                    raise QuitGame()
                continue
            if text.lower() == "d":
                for pokemon in self._last_team:
                    self.show(*pokemon_detail(pokemon))
                continue
            return text

    # 対戦の合間の入力。「やすむ」も選べる
    def _ask_between_battles(self, prompt: str, before_rental: bool) -> str:
        if not self.can_pause:
            return self._ask(f"{prompt} > ")
        text = self._ask(f"{prompt}（s: やすむ） > ", can_pause_now=True)
        if text.lower() in PAUSE_COMMANDS:
            raise PauseGame(before_rental)
        return text

    # 助言を見せる。ランダムに選んだだけの判断は、根拠があるように見えないよう、中身を見せない
    # valueは助言の中身（プレイの記録に残す）
    def _advise(self, decision: str, value, text: str):
        if self.advisor.has_reason(decision):
            self.shown_advice = (value,)
        else:
            text = "なし（この判断はランダムにしか選べません）"
        self.show(f"  助言（{self.advisor_name}）: {text}")

    # レンタル・並び順・交換の助言の根拠（勝率の高い候補）を、助言の下に出す
    def _show_team_reasons(self):
        self.show(*[f"    {line}" for line in self.advisor.explain_team()])

    # ---- 判断 ----

    def choose_rentals(self, observation: RentalObservation) -> Sequence[int]:
        self._win_streak = observation.context.win_streak
        self.shown_advice = None
        if self.win_rate is not None:
            self.win_rate.memory.see_rentals(observation)
        self.show("", f"=== レンタル  {context_text(observation)} ===", "最初の相手のヒント: " + hint_text(observation.hint))
        for number, pokemon in enumerate(observation.candidates, 1):
            lines = pokemon_detail(pokemon)
            self.show(f"{number}. {lines[0]}", *lines[1:])
        if self.advisor is not None:
            # 助言を見せないときも、観測は渡す（相手の持ち物の推測等に使う Agent があるため）
            advice = self.advisor.choose_rentals(observation)
            self._advise(DECISION_RENTALS, list(advice), " ".join(str(index + 1) for index in advice))
            self._show_team_reasons()
        count = len(observation.candidates)
        while True:
            numbers = _parse_numbers(self._ask_between_battles(
                f"借りる{rules.TEAM_SIZE}体を、先発から順に番号で（例: 1 3 5）", before_rental=True))
            if numbers and len(numbers) == rules.TEAM_SIZE and len(set(numbers)) == rules.TEAM_SIZE \
                    and all(1 <= number <= count for number in numbers):
                self._last_team = tuple(observation.candidates[number - 1] for number in numbers)
                return [number - 1 for number in numbers]
            self.show(f"1〜{count}の番号を、重ならないように{rules.TEAM_SIZE}つ入れてください")

    def choose_order(self, observation: OrderObservation) -> Sequence[int]:
        self._win_streak = observation.context.win_streak
        self.shown_advice = None
        if self.win_rate is not None:
            self.win_rate.memory.start_battle()
        self.narrator.reset()
        self._last_team = observation.team
        self.show("", f"=== 対戦前  {context_text(observation)} ===", "ヒント: " + hint_text(observation.hint))
        for number, pokemon in enumerate(observation.team, 1):
            lines = pokemon_detail(pokemon)
            self.show(f"{number}. {lines[0]}", *lines[1:])
        if self.advisor is not None:
            advice = self.advisor.choose_order(observation)
            self._advise(DECISION_ORDER, list(advice), " ".join(str(index + 1) for index in advice))
            self._show_team_reasons()
        size = len(observation.team)
        while True:
            text = self._ask_between_battles(f"並び順を番号で（例: 2 1 3。空ならこのまま）{HELP_TEXT}",
                                             before_rental=False)
            if not text:
                return list(range(size))
            numbers = _parse_numbers(text)
            if numbers and sorted(numbers) == list(range(1, size + 1)):
                return [number - 1 for number in numbers]
            self.show(f"1〜{size}を1つずつ並べてください")

    def _show_turn(self, observation: TurnObservation):
        self._win_streak = observation.context.win_streak
        self.shown_advice = None
        if self.win_rate is not None:
            self.win_rate.memory.see_events(observation.new_events)
        self._last_team = tuple(view.pokemon for view in observation.own_team)
        self.show(*self.narrator.narrate(observation.new_events))
        self.show("", *battle_state(observation))

    def _choose_from(self, observation: TurnObservation, actions: Sequence[TurnAction], prompt: str,
                     decision: str, advice: Optional[TurnAction], reasons: Sequence[str] = ()) -> TurnAction:
        for number, action in enumerate(actions, 1):
            self.show(f"  {number}. {action_text(action, observation)}")
        if advice is not None:
            self._advise(decision, advice if decision == DECISION_ACTION else advice.index,
                         action_text(advice, observation))
            self.show(*[f"    {line}" for line in reasons])
        while True:
            numbers = _parse_numbers(self._ask(f"{prompt} {HELP_TEXT} > "))
            if numbers and len(numbers) == 1 and 1 <= numbers[0] <= len(actions):
                return actions[numbers[0] - 1]
            self.show(f"1〜{len(actions)}の番号を1つ入れてください")

    # 今の勝率の見積もりと、試した回数による誤差の範囲（95%信頼区間）を出す
    def _show_win_rate(self, observation: TurnObservation):
        estimate = self.win_rate.estimate(observation)
        low, high = win_rate_interval(estimate.wins, estimate.battles)
        self.show(f"  今の勝率の見積もり: 約{estimate.rate:.0%}（{low:.0%}〜{high:.0%}。"
                  f"この先ダメージ重視で技を選んだ場合を{estimate.battles}回試した結果）")

    def choose_action(self, observation: TurnObservation) -> TurnAction:
        self._show_turn(observation)
        if self.win_rate is not None:
            self._show_win_rate(observation)
        advice = self.advisor.choose_action(observation) if self.advisor is not None else None
        reasons = self.advisor.explain_action() if self.advisor is not None else ()
        return self._choose_from(observation, observation.legal_actions, "行動を選んでください", DECISION_ACTION, advice,
                                 reasons)

    def choose_replacement(self, observation: TurnObservation, reason: str) -> int:
        self._show_turn(observation)
        advice = None
        if self.advisor is not None:
            advice = TurnAction.switch(self.advisor.choose_replacement(observation, reason))
        prompt = {"faint": "次に出すポケモンは？", "u_turn": "とんぼがえりで交代するポケモンは？",
                  "baton_pass": "バトンタッチで交代するポケモンは？"}.get(reason, "交代するポケモンは？")
        return self._choose_from(observation, observation.legal_actions, prompt, DECISION_REPLACEMENT, advice).index

    def choose_trade(self, observation: TradeObservation) -> Optional[Tuple[int, int]]:
        self._win_streak = observation.context.win_streak
        self.shown_advice = None
        if self.win_rate is not None:
            self.win_rate.memory.see_trade(observation)
        self._last_team = observation.team
        self.show("", f"=== 交換  次は {context_text(observation)} ===", "次の相手のヒント: " + hint_text(observation.hint))
        self.show("自分の手持ち:")
        for number, pokemon in enumerate(observation.team, 1):
            self.show(f"  {number}. {pokemon_detail(pokemon)[0]}")
        self.show("相手の3体（技・持ち物は分からない）:")
        for number, pokemon_id in enumerate(observation.opponent_pokemon_ids, 1):
            self.show(f"  {number}. {pokemon_name(pokemon_id)}")
        if self.advisor is not None:
            advice = self.advisor.choose_trade(observation)
            self._advise(DECISION_TRADE, advice, "交換しない" if advice is None else
                         f"{advice[0] + 1} と {advice[1] + 1} を交換")
            self._show_team_reasons()
        team_size, opponent_size = len(observation.team), len(observation.opponent_pokemon_ids)
        while True:
            text = self._ask(f"交換するなら「自分の番号 相手の番号」（例: 1 2）、しないなら空 {HELP_TEXT} > ")
            if not text or text.lower() == "n":
                return None
            numbers = _parse_numbers(text)
            if numbers and len(numbers) == 2 and 1 <= numbers[0] <= team_size and 1 <= numbers[1] <= opponent_size:
                return numbers[0] - 1, numbers[1] - 1
            self.show(f"自分は1〜{team_size}、相手は1〜{opponent_size}の番号を入れてください")

    def on_battle_end(self, observation: BattleEndObservation):
        # 最後のターンに見えたことも、助言の Agent に渡す（交換の助言の推測に使う）
        if self.advisor is not None:
            self.advisor.on_battle_end(observation)
        self.show(*self.narrator.narrate(observation.new_events))
        if observation.timed_out:
            self.show("（ターン上限に達したので、負けとして扱います）")
        elif observation.is_draw:
            self.show("（同時に全滅したので、負けとして扱います）")
