"""ユーザーが触る部分（src/interface/）と、そのために足した観測（見える出来事）・進行（play_next）のテスト。"""
import dataclasses
import io
import os
import random
import runpy
import subprocess
import sys
from pathlib import Path

import pytest

from agents.random_agent import RandomAgent
from battlelogic.volatile import VOLATILE_FLAGS
from factory.battle_runner import run_factory_battle, to_visible_event
from factory.challenge import FactoryChallenge
from factory.generation import generate_rental_candidates, make_factory_pokemon
from factory.state import FactoryState
from factory.observation import OWNER_OPPONENT, OWNER_OWN, FactoryContext, SideConditions, VisibleEvent
from interface import cli
from interface.human_agent import HumanAgent, PauseGame, QuitGame
from interface.narrator import Narrator
from interface.spectator import SpectatorAgent
from interface.text import VOLATILE_NAMES, move_name, pokemon_name, side_text
from readpokemondata import load_pokemon_data

CONTEXT = FactoryContext(round_number=1, battle_in_round=1, win_streak=0, battle_number=1, rent_trade_count=1,
                         is_nejiki=False)


def random_team(rng):
    ids = rng.sample(range(len(load_pokemon_data())), 3)
    return [make_factory_pokemon(pokemon_id, rng.randrange(4), 31, rng) for pokemon_id in ids]


# 見える出来事を全部集める Agent（判断はランダム）
class RecordingAgent(RandomAgent):
    def __init__(self, rng):
        super().__init__(rng)
        self.events = []
        self.end = None

    def choose_action(self, observation):
        self.events.extend(observation.new_events)
        return super().choose_action(observation)

    def choose_replacement(self, observation, reason):
        self.events.extend(observation.new_events)
        return super().choose_replacement(observation, reason)

    def on_battle_end(self, observation):
        self.events.extend(observation.new_events)
        self.end = observation


# ---- 見える出来事 ----

# 観測の new_events を順に繋ぐと、対戦の経過を漏れも重なりもなく見える形にしたものになり、最後は決着で終わる
@pytest.mark.parametrize("seed", range(10))
def test_new_events_cover_whole_battle_once(seed):
    rng = random.Random(seed)
    player_team, opponent_team = random_team(rng), random_team(rng)
    agent = RecordingAgent(random.Random(seed))
    result = run_factory_battle(player_team, agent, opponent_team, CONTEXT, None, rng)

    assert agent.events == [to_visible_event(event, 1) for event in result.battle.events]
    assert agent.events[-1].kind == "battle_end"
    assert agent.events[-1].data["won"] == result.won
    assert (agent.end.won, agent.end.turns) == (result.won, result.turns)


# 相手のセットの番号・相手に与えたダメージの実数・相手の実HPは、見える出来事に入らない
@pytest.mark.parametrize("seed", range(10))
def test_visible_events_hide_opponent_details(seed):
    rng = random.Random(seed)
    agent = RecordingAgent(random.Random(seed))
    run_factory_battle(random_team(rng), agent, random_team(rng), CONTEXT, None, rng)

    for event in agent.events:
        assert "indivisual_id" not in event.data
        assert "damage" not in event.data
        if event.kind == "hp" and event.owner == OWNER_OPPONENT:
            assert set(event.data) == {"before_ratio", "after_ratio"}
            assert all((ratio * 48).is_integer() for ratio in event.data.values())
        if event.kind == "hp" and event.owner == OWNER_OWN:
            assert {"before", "after", "max_hp"} <= set(event.data)


# 相手にも Agent を付けたときは、相手の Agent にも相手から見た勝敗で知らせる
def test_battle_end_is_told_to_both_sides():
    rng = random.Random(0)
    player, opponent = RecordingAgent(random.Random(1)), RecordingAgent(random.Random(2))
    result = run_factory_battle(random_team(rng), player, random_team(rng), CONTEXT, None, rng,
                                opponent_agent=opponent)
    assert player.end.won == result.won
    assert opponent.end.won == (not result.won)


# ---- 進行（play_next） ----

# play_next で1戦ずつ進めても、play_challenge と同じ挑戦になる
@pytest.mark.parametrize("seed", range(3))
def test_play_next_matches_play_challenge(seed):
    whole = FactoryChallenge(RandomAgent(random.Random(seed)), random.Random(seed)).play_challenge()

    challenge = FactoryChallenge(RandomAgent(random.Random(seed)), random.Random(seed))
    records = []
    while not records or records[-1].won:
        records.append(challenge.play_next())

    assert [(r.battle_number, r.won, r.turns, r.trade) for r in records] == \
        [(r.battle_number, r.won, r.turns, r.trade) for r in whole.battles]
    # 負けたら連勝が0に戻る
    assert challenge.state.win_streak == 0


# on_battle_end は交換を聞く前に、更新後の連勝で呼ばれる
def test_play_next_calls_on_battle_end_before_trade():
    calls = []

    class Agent(RandomAgent):
        def choose_trade(self, observation):
            calls.append("trade")
            return None

    challenge = FactoryChallenge(Agent(random.Random(0)), random.Random(0))
    record = challenge.play_next(on_battle_end=lambda r: calls.append(("end", challenge.state.win_streak)))
    if record.won:
        assert calls == [("end", 1), "trade"]
    else:
        assert calls == [("end", 0)]


# ---- 人間用の Agent ----

# 決まった入力を流し込む。prompt の中身で何を答えるかを決める
def scripted_input(answers=None, rentals="1 2 3", order="", action="1", trade="", again="n"):
    log = []
    queue = list(answers or [])

    def input_fn(prompt):
        log.append(prompt)
        if queue:
            return queue.pop(0)
        if "借りる" in prompt:
            return rentals
        if "並び順" in prompt:
            return order
        if "交換" in prompt:
            return trade
        if "もう一度" in prompt:
            return again
        return action
    return input_fn, log


# いつも最初の選択肢を選ぶ人間で、負けるまで遊べる（表示の途中で例外が起きない）
@pytest.mark.parametrize("seed", range(5))
def test_human_can_play_until_loss(seed):
    input_fn, prompts = scripted_input()
    output = []
    cli.play(seed, None, input_fn=input_fn, output_fn=output.append)

    text = "\n".join(output)
    assert f"seed={seed}" in text
    assert "負け】" in text
    assert any("行動を選んでください" in prompt for prompt in prompts)
    assert prompts[-1].startswith("もう一度")


# 同じシード・同じ入力なら、同じ挑戦になる
def test_human_play_is_reproducible():
    outputs = []
    for _ in range(2):
        input_fn, _ = scripted_input()
        output = []
        cli.play(7, None, input_fn=input_fn, output_fn=output.append)
        outputs.append(output)
    assert outputs[0] == outputs[1]


# 間違った入力は、正しい入力が来るまで聞き直す
def test_human_retries_invalid_input():
    input_fn, prompts = scripted_input(answers=["1 1 2", "7 1 2", "abc", "2 4 6"])
    agent = HumanAgent(input_fn, lambda line: None)
    challenge = FactoryChallenge(agent, random.Random(0))
    challenge.rent()

    assert sum("借りる" in prompt for prompt in prompts) == 4
    candidates_seen = challenge.state.player_team
    assert len(candidates_seen) == 3


def test_human_order_and_trade_parsing():
    input_fn, _ = scripted_input(order="3 1 2", trade="2 1")
    agent = HumanAgent(input_fn, lambda line: None)
    challenge = FactoryChallenge(agent, random.Random(1))
    challenge.rent()
    team = list(challenge.state.player_team)
    record = challenge.play_battle()

    assert record.player_team == [team[2], team[0], team[1]]
    assert challenge.offer_trade() == (1, 0)


# q で途中でやめられる
def test_human_can_quit():
    input_fn, _ = scripted_input(answers=["1 2 3", "q"])
    output = []
    cli.play(0, None, input_fn=input_fn, output_fn=output.append)
    assert output[-1].startswith("やめました")
    with pytest.raises(QuitGame):
        HumanAgent(lambda prompt: "q", lambda line: None).choose_rentals(_rental_observation())


def _rental_observation():
    from factory.generation import generate_rental_candidates
    from factory.observation import RentalObservation
    return RentalObservation(CONTEXT, tuple(generate_rental_candidates(1, 0, random.Random(0))))


# 根拠を持って選ぶ Agent（中身はランダムだが、根拠があると答える）
class ReasonedAgent(RandomAgent):
    def has_reason(self, decision):
        return True


# 助言の Agent を付けると、判断のたびにその選択が表示される（実際の選択は人間の入力のまま）
def test_advisor_is_shown():
    input_fn, _ = scripted_input(rentals="4 5 6")
    output = []
    agent = HumanAgent(input_fn, output.append, advisor=ReasonedAgent(random.Random(0)), advisor_name="test")
    chosen = agent.choose_rentals(_rental_observation())

    assert chosen == [3, 4, 5]
    (advice,) = [line for line in output if line.startswith("  助言（test）: ")]
    expected = ReasonedAgent(random.Random(0)).choose_rentals(_rental_observation())
    assert advice == "  助言（test）: " + " ".join(str(index + 1) for index in expected)


# ランダムに選んだだけの判断は、助言の中身を出さずに、そう断る
# 貪欲法なら、レンタル・並び順・交換がそうで、行動と交代先は中身が出る
def test_random_decisions_are_not_shown_as_advice():
    input_fn, _ = scripted_input(trade="2 1")
    output = []
    cli.play(69, "greedy", input_fn=input_fn, output_fn=output.append)
    advice = {}
    section = None
    for line in output:
        if line.startswith("==="):
            section = line.split()[1]
        elif line.startswith("  助言（greedy）: "):
            advice.setdefault(section, set()).add("ランダムにしか選べません" in line)
    assert advice["レンタル"] == advice["交換"] == {True}
    assert False in advice["対戦前"] and True in advice["対戦前"]  # 並び順と、その後の対戦中の行動


# ---- 観戦 ----

# 表示しながら進めても、表示しない自動プレイと同じ挑戦になる（判断も乱数の進み方も変えない）
@pytest.mark.parametrize("seed", range(3))
def test_spectator_does_not_change_challenge(seed):
    plain = FactoryChallenge(RandomAgent(random.Random(seed)), random.Random(seed)).play_challenge()
    output = []
    spectator = SpectatorAgent(RandomAgent(random.Random(seed)), output.append)
    watched = FactoryChallenge(spectator, random.Random(seed)).play_challenge()

    assert [(r.won, r.turns, r.trade) for r in watched.battles] == [(r.won, r.turns, r.trade) for r in plain.battles]
    assert any(line.startswith("  → ") for line in output)


def test_watch_command_runs():
    output = []
    cli.watch("random", 0, 2, False, output_fn=output.append)
    assert output[0] == "観戦: agent=random seed=0"
    assert any(line.startswith("【1戦目") for line in output)


# ---- メッセージ ----

# どの出来事も、例外なくメッセージにできる（名前が引けない個体は出てこない）
@pytest.mark.parametrize("seed", range(10))
def test_narrator_handles_all_events(seed):
    rng = random.Random(seed)
    agent = RecordingAgent(random.Random(seed))
    run_factory_battle(random_team(rng), agent, random_team(rng), CONTEXT, None, rng)
    lines = Narrator().narrate(agent.events)

    assert lines[0].startswith("ゆけっ！")
    assert not any("？" in line for line in lines)


# ねごと等で呼び出した技と、ちょうはつ等で出せなかった技は、画面に技の名前が出る
def test_narrator_shows_called_and_blocked_moves():
    narrator = Narrator()
    narrator.narrate([VisibleEvent(1, "switch_in", OWNER_OPPONENT, 0, {"pokemon_id": 0, "reason": "lead"})])
    name = pokemon_name(0)
    lines = narrator.narrate([
        VisibleEvent(1, "called_move", OWNER_OPPONENT, 0, {"move_id": 0, "is_original": True}),
        VisibleEvent(1, "cant_move", OWNER_OPPONENT, 0, {"move_id": 0, "is_original": True}),
        VisibleEvent(1, "cant_move", OWNER_OPPONENT, 0, {}),
    ])
    assert lines == [f"相手の {name} の {move_name(0)}！", f"相手の {name} は {move_name(0)}が 出せない！",
                     f"相手の {name} は 動けない！"]


# 壁は張られてからの経過ターン数、しんぴのまもりは残りターン数で表示する（張ったばかりの壁も出る）
def test_side_text_shows_screens():
    side = SideConditions(reflect_elapsed_turns=0, light_screen_elapsed_turns=None, safeguard_turns=3,
                          stealth_rock=False, spikes=0, toxic_spikes=0)
    assert side_text(side) == "リフレクター（0ターン経過） しんぴのまもり（残り3ターン）"


# 能力変化・一時的な状態・天候・行動できなかった理由・変化技の失敗が、画面に出る
@pytest.mark.parametrize("kind, data, expected", [
    ("stat_stage", {"stat": "atk", "before": 0, "after": 2}, "{name} の 攻撃が ぐーんと あがった！"),
    ("stat_stage", {"stat": "spd", "before": 0, "after": -1}, "{name} の 素早さが さがった！"),
    ("volatile", {"name": "confused", "active": True}, "{name}: こんらん"),
    ("volatile", {"name": "confused", "active": False}, "{name}: こんらん が とけた"),
    ("volatile", {"name": "charging", "active": True}, None),
    ("weather", {"before": None, "after": "rain"}, "天候が あめ に なった！"),
    ("weather", {"before": "rain", "after": None}, "あめ が おわった"),
    ("cant_move", {"reason": "flinch"}, "{name} は ひるんで うごけない！"),
    ("move_result", {"hit": True, "failed": True}, "  しかし うまく 決まらなかった！"),
    ("move_result", {"hit": False, "missed": True}, "  しかし 当たらなかった！"),
])
def test_narrator_shows_added_events(kind, data, expected):
    narrator = Narrator()
    narrator.narrate([VisibleEvent(1, "switch_in", OWNER_OWN, 0, {"pokemon_id": 0, "reason": "lead"})])
    owner = None if kind == "weather" else OWNER_OWN
    lines = narrator.narrate([VisibleEvent(1, kind, owner, 0, data)])
    assert lines == ([] if expected is None else [expected.format(name=pokemon_name(0))])


# 見える一時的な状態には、すべて画面用の名前がある
def test_all_volatiles_have_names():
    for name, _ in VOLATILE_FLAGS:
        assert name in VOLATILE_NAMES


# 遊んでいる途中の「q」・Ctrl-C・入力の終わりは、どれも連勝・BPを表示して普通に終わる
@pytest.mark.parametrize("error", [None, KeyboardInterrupt, EOFError])
def test_play_can_be_stopped(error):
    def input_fn(prompt):
        if error is not None:
            raise error()
        return "q"

    output = []
    cli.play(0, None, input_fn=input_fn, output_fn=output.append)
    assert output[-1] == "やめました（連勝 0・BP 0）"


# python main.py は、何も指定しなければファクトリーを遊ぶ画面になり、cli と同じ引数も使える
def test_main_script_starts_play(monkeypatch, capsys):
    script = Path(__file__).resolve().parent.parent / "src" / "main.py"

    def run(*arguments):
        return subprocess.run([sys.executable, str(script), *arguments], input="q\n", capture_output=True, text=True,
                              encoding="utf-8", env={**os.environ, "PYTHONIOENCODING": "utf-8"}, timeout=60)

    # 引数なしの方は、遊んでいる人のセーブを触らないように（conftest.py の差し替えが効くように）、同じプロセスで動かす
    monkeypatch.setattr(sys, "argv", [str(script)])
    monkeypatch.setattr(sys, "stdin", io.StringIO("q\n"))
    runpy.run_path(str(script), run_name="__main__")
    output = capsys.readouterr().out
    assert "=== レンタル" in output and "やめました" in output
    result = run("watch", "--seed", "1", "--max-battles", "1")
    assert result.returncode == 0, result.stderr
    assert "観戦: agent=random seed=1" in result.stdout


# ---- 「q」の確認 ----

# 連勝しているときに「q」を入れると、確かめてからやめる。断れば、同じ質問に戻る。連勝が無ければ、確かめずにやめる
@pytest.mark.parametrize("win_streak, answers, expected", [
    (0, ["q"], None), (3, ["q", "y"], None), (3, ["q", "n", "1"], 0), (3, ["q", "", "q", "s", "2"], 1)])
def test_quit_is_confirmed_during_streak(win_streak, answers, expected):
    observation = _turn_observation(win_streak)
    prompts = []

    def input_fn(prompt):
        prompts.append(prompt)
        return answers[len(prompts) - 1]

    agent = HumanAgent(input_fn, lambda line: None, can_pause=True)
    if expected is None:
        with pytest.raises(QuitGame):
            agent.choose_action(observation)
    else:
        assert agent.choose_action(observation).index == expected
    assert len(prompts) == len(answers)
    confirmations = [prompt for prompt in prompts if "やめますか" in prompt]
    assert len(confirmations) == (answers.count("q") if win_streak else 0)
    # 対戦中は中断できないので、「やすむ」は勧めない
    assert all("3連勝" in prompt and "やすむ" not in prompt for prompt in confirmations)


def _turn_observation(win_streak):
    from test_greedy_agent import observe
    observation = observe(["カビゴン"], "ギャラドス")
    return dataclasses.replace(observation, context=dataclasses.replace(observation.context, win_streak=win_streak))


# 対戦の合間なら、「やすむ」で続きを残せることも知らせる。断った後に「s」で中断できる
def test_quit_confirmation_suggests_pause():
    state = FactoryState(win_streak=2, player_team=generate_rental_candidates(1, 0, random.Random(0))[:3])
    answers = iter(["q", "n", "s"])
    prompts = []

    def input_fn(prompt):
        prompts.append(prompt)
        return next(answers)

    agent = HumanAgent(input_fn, lambda line: None, can_pause=True)
    with pytest.raises(PauseGame):
        FactoryChallenge(agent, random.Random(0), state).play_next()
    assert "2連勝" in prompts[1] and "やすむ" in prompts[1]
