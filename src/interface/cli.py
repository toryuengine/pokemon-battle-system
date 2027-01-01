"""バトルファクトリーのCLI。進め方は3つあり、どれも同じ FactoryChallenge の上で Agent だけを差し替える（CLAUDE.md 4節）。

    cd src
    python main.py                                                     人間が遊ぶ（下のplayと同じ。main.py）
    python -m interface.cli play  [--seed N] [--advisor greedy]       人間が遊ぶ（advisorを付けるとAIの助言を表示）
    python -m interface.cli watch [--agent random] [--seed N] [--pause]  AIの挑戦を表示しながら見る
    python -m interface.cli auto  [--agent random] [--challenges N] [--seed N]  AIに表示なしで多数回挑戦させて成績を出す

auto は experiments/evaluate.py と同じ処理（学習・比較用の自動プレイ）。
play では、対戦の合間に s で中断でき（「やすむ」）、次に play を始めると続きから遊べる（interface/save_file.py）。
--seed を省くと毎回違う挑戦になる（使ったシードは最初に表示するので、同じ挑戦をやり直せる）。
"""
import argparse
import random
from pathlib import Path
from typing import Callable, Optional, Sequence

from agents.base import FactoryAgent
from agents.registry import AGENTS, make_agent
from agents.win_rate import WinRateEstimator
from factory import rules
from factory.challenge import BattleRecord, FactoryChallenge
from interface import play_log, save_file
from interface.human_agent import QUIT_COMMANDS, HumanAgent, PauseGame, QuitGame
from interface.save_file import SaveError, read_save, restore_rng, restore_state, take_snapshot, write_save
from interface.spectator import SpectatorAgent

# 勝率の見積もりで、行動を選ぶたびに試す対戦の回数（100回で約0.5秒）
WIN_RATE_BATTLES = 100


# 1戦の結果のまとめ（勝敗・連勝・周クリアのBP）。対戦の直後（交換の前・負けたときの連勝のリセットの前）に作る
def battle_summary(record: BattleRecord, challenge: FactoryChallenge) -> list:
    if not record.won:
        return [f"【{record.battle_number}戦目で負け】 連勝は {record.battle_number - 1} で終わりました"
                f"（BP 合計 {challenge.state.bp}）"]
    lines = [f"【{record.battle_number}戦目 勝ち】 連勝 {challenge.state.win_streak}"]
    if record.nejiki is not None:
        lines.append(f"ネジキに勝った！ {'銀' if record.nejiki == 'silver' else '金'}のプリントをもらった")
    if record.battle_in_round == rules.BATTLES_PER_ROUND:
        lines.append(f"{record.round_number}周目 クリア！ BP +{rules.bp_for_round(record.round_number)}"
                     f"（合計 {challenge.state.bp}）")
    return lines


# 負けるまで1戦ずつ進め、結果を出す。max_battlesで打ち切れる。最後の戦の記録を返す（1戦もしなければNone）
# before_battleを渡すと、1戦ごとに、レンタル・並び順より前に呼ぶ
def run_challenge(challenge: FactoryChallenge, output_fn: Callable[[str], None],
                  max_battles: Optional[int] = None,
                  before_battle: Optional[Callable[[], None]] = None) -> Optional[BattleRecord]:
    record = None
    played = 0
    while max_battles is None or played < max_battles:
        if before_battle is not None:
            before_battle()
        record = challenge.play_next(
            on_battle_end=lambda result: [output_fn(line) for line in battle_summary(result, challenge)])
        played += 1
        if not record.won:
            break
    return record


def _seed(seed: Optional[int]) -> int:
    return seed if seed is not None else random.SystemRandom().randrange(10 ** 9)


# 相手トレーナーにする Agent。名前がNoneなら、原作の相手トレーナーの思考を使う（None）
def _make_opponent(name: Optional[str], seed: int) -> Optional[FactoryAgent]:
    return make_agent(name, random.Random(f"opponent-{seed}")) if name else None


# 中断した挑戦があれば、続きから始めるかを聞く。続きから始めるならその中身、新しく始めるならNoneを返す
# どちらを選んでも、セーブは消す（続きを何度もやり直せないように。本編と同じ）
def _ask_resume(save_path: Path, input_fn, output_fn) -> Optional[dict]:
    snapshot = read_save(save_path)
    if snapshot is None:
        return None
    state = snapshot["state"]
    output_fn(f"中断した挑戦があります（連勝 {state['win_streak']}・BP {state['bp']}）")
    while True:
        answer = input_fn("y: 続きから  n: 中断した挑戦を消して新しく始める  q: やめる > ").strip().lower()
        if answer in QUIT_COMMANDS:
            raise QuitGame()
        if answer in ("y", "n"):
            save_path.unlink()
            return snapshot if answer == "y" else None


# save_pathは「やすむ」のセーブファイル（省くと save/play.json）。続きから始めるときは、乱数・ネジキのバグ・相手の Agent は
# 中断したときのものを使い、seed・nejiki_bug・opponent_name は使わない
# is_recordedなら、観測と選んだ行動を records/ に記録する（interface/play_log.py）
def play(seed: Optional[int], advisor_name: Optional[str], input_fn=input, output_fn=print,
         nejiki_bug: bool = False, opponent_name: Optional[str] = None, save_path: Optional[Path] = None,
         is_recorded: bool = True):
    save_path = save_path if save_path is not None else save_file.SAVE_PATH
    try:
        snapshot = _ask_resume(save_path, input_fn, output_fn)
    except SaveError as error:
        output_fn(f"中断した挑戦のセーブ {save_path} を読めません: {error}")
        output_fn("新しく始めるには、このファイルを別の場所に移すか、消してください")
        return
    except (QuitGame, EOFError, KeyboardInterrupt):
        output_fn("やめました（中断した挑戦は残っています）")
        return

    seed = _seed(seed)
    if snapshot is None:
        output_fn(f"バトルファクトリー（シングル・オープンレベル）  seed={seed}")
        rng, state = random.Random(seed), None
    else:
        output_fn("バトルファクトリー（シングル・オープンレベル）  続きから")
        rng, state = restore_rng(snapshot), restore_state(snapshot)
        nejiki_bug, opponent_name = snapshot["nejiki_bug"], snapshot["opponent"]
    advisor = make_agent(advisor_name, random.Random(f"advisor-{seed}")) if advisor_name else None
    # 勝率の見積もりは、助言の一部として出す。乱数を分けて、挑戦の中身・助言の選択に影響しないようにする
    win_rate = WinRateEstimator(random.Random(f"win-rate-{seed}"), WIN_RATE_BATTLES) if advisor_name else None
    agent = HumanAgent(input_fn, output_fn, advisor=advisor, advisor_name=advisor_name or "AI", can_pause=True,
                       win_rate=win_rate)
    if is_recorded:
        from experiments.evaluate import current_commit
        started_at = play_log.now()
        # 続きから始めたときは、シードから同じ挑戦を作り直せないので、シードは残さない
        settings = play_log.make_settings(started_at, current_commit(), seed if snapshot is None else None,
                                          advisor_name, opponent_name, nejiki_bug, snapshot is not None)
        agent = play_log.RecordingAgent(agent, play_log.new_log_path(started_at), settings, output_fn)
    challenge = FactoryChallenge(agent, rng, state, nejiki_bug=nejiki_bug,
                                 opponent_agent=_make_opponent(opponent_name, seed))
    # 今の戦に入る前（レンタルの前）の状態。レンタルの途中で中断したら、候補を作る前に戻して保存する
    before_battle = {}

    def remember():
        before_battle["snapshot"] = take_snapshot(challenge, opponent_name)

    try:
        while True:
            run_challenge(challenge, output_fn, before_battle=remember)
            if input_fn("もう一度挑戦しますか？ (y/N) > ").strip().lower() != "y":
                break
    except PauseGame as pause:
        write_save(before_battle["snapshot"] if pause.before_rental else take_snapshot(challenge, opponent_name),
                   save_path)
        output_fn(f"中断しました（連勝 {challenge.state.win_streak}・BP {challenge.state.bp}）。"
                  "次に play を始めると、続きから遊べます")
    except (QuitGame, EOFError, KeyboardInterrupt) as reason:
        # Ctrl-C・入力の終わりは、入力待ちの行の途中で抜けるので、先に改行する
        if not isinstance(reason, QuitGame):
            output_fn("")
        output_fn(f"やめました（連勝 {challenge.state.win_streak}・BP {challenge.state.bp}）")


def watch(agent_name: str, seed: Optional[int], max_battles: Optional[int], pause: bool,
          input_fn=input, output_fn=print, nejiki_bug: bool = False,
          opponent_name: Optional[str] = None):
    seed = _seed(seed)
    output_fn(f"観戦: agent={agent_name} seed={seed}")
    pause_fn = (lambda: input_fn("")) if pause else None
    agent = SpectatorAgent(make_agent(agent_name, random.Random(f"agent-{seed}")), output_fn, pause_fn)
    try:
        challenge = FactoryChallenge(agent, random.Random(seed), nejiki_bug=nejiki_bug,
                                     opponent_agent=_make_opponent(opponent_name, seed))
        run_challenge(challenge, output_fn, max_battles)
    except (EOFError, KeyboardInterrupt):
        output_fn("")


# argumentsを省くと、コマンドラインの引数を使う
def main(arguments: Optional[Sequence[str]] = None):
    # 自動プレイは評価スクリプトと同じものを使う（interface から experiments への依存はこの入口だけ）
    from experiments.evaluate import add_nejiki_bug_argument, add_opponent_argument, evaluate, positive_int

    parser = argparse.ArgumentParser(description="バトルファクトリー（シングル・オープンレベル）のCLI")
    sub = parser.add_subparsers(dest="mode", required=True)

    play_parser = sub.add_parser("play", help="人間が遊ぶ")
    play_parser.add_argument("--seed", type=int, default=None)
    play_parser.add_argument("--advisor", choices=sorted(AGENTS), default=None, help="助言を表示する Agent")
    play_parser.add_argument("--save-file", type=Path, default=None, help="「やすむ」で保存するファイル（省くと save/play.json）")
    play_parser.add_argument("--no-record", action="store_true", help="プレイの記録（records/）を残さない")

    watch_parser = sub.add_parser("watch", help="AIの挑戦を表示しながら見る")
    watch_parser.add_argument("--agent", choices=sorted(AGENTS), default="random")
    watch_parser.add_argument("--seed", type=int, default=None)
    watch_parser.add_argument("--max-battles", type=positive_int, default=None, help="この戦数で打ち切る")
    watch_parser.add_argument("--pause", action="store_true", help="1ターンごとにEnterを待つ")

    auto_parser = sub.add_parser("auto", help="AIに表示なしで多数回挑戦させて成績を出す")
    auto_parser.add_argument("--agent", choices=sorted(AGENTS), default="random")
    auto_parser.add_argument("--challenges", type=positive_int, default=1000)
    auto_parser.add_argument("--seed", type=int, default=0)
    auto_parser.add_argument("--max-battles", type=positive_int, default=None, help="1回の挑戦を打ち切る戦数")

    for mode_parser in (play_parser, watch_parser, auto_parser):
        add_nejiki_bug_argument(mode_parser)
        add_opponent_argument(mode_parser)

    args = parser.parse_args(arguments)
    if args.mode == "play":
        play(args.seed, args.advisor, nejiki_bug=args.nejiki_bug, opponent_name=args.opponent,
             save_path=args.save_file, is_recorded=not args.no_record)
    elif args.mode == "watch":
        watch(args.agent, args.seed, args.max_battles, args.pause, nejiki_bug=args.nejiki_bug,
              opponent_name=args.opponent)
    else:
        print(evaluate(args.agent, args.challenges, args.seed, args.max_battles, args.nejiki_bug,
                       args.opponent).format())


if __name__ == "__main__":
    main()
