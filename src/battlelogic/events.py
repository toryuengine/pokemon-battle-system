from dataclasses import dataclass, field
from typing import Optional

# 対戦の経過を表すイベント。Battleが起きた順にBattle.eventsへ積む（対戦中にprintせず、表示・ログ・観測は呼び出し側で作る）
# ここに入るのは真の状態（相手の正確なHP・持ち物のID等）なので、Agentに渡す観測はfactory/agents側で見える情報だけに絞る
#
# kindと、dataに入る値:
#   "switch_in"   場に出た。party_index・pokemon_id・indivisual_id・reason
#                 (reasonは"lead"（対戦開始）/"manual"（手動交代）/"faint"/"u_turn"/"baton_pass"/"forced"（ほえる等）)
#   "turn_start"  ターンの始まり（dataは空）
#   "move"        技を出した。party_index・move_id（実際に出した技。アンコールで置き換わったら固定された技。わるあがきは-1）・
#                 is_original（元の技構成の技か。ものまねで写した技・まねっこで出した溜め技の2ターン目・わるあがき等ならFalse）
#   "called_move" ねごと・まねっこで技を呼び出した（"move"と"move_result"の間に入る）。party_index・move_id（呼び出した技）・
#                 is_original（ねごとで呼び出した自分の技ならTrue、まねっこで出した技ならFalse）
#   "move_result" 技を出した結果。use_moveが返す結果（hit・damage・effectiveness・hit_count等）をそのまま入れる
#                 missed（外れた）・failed（変化技が何も起こさず失敗した。相手に防がれた場合は blocked_by_… で分かる）を含む
#   "cant_move"   ねむり・まひ・ひるみ等で行動できなかった。party_index・
#                 reason（"sleep"/"freeze"/"paralysis"/"flinch"/"confusion"/"infatuation"/"recharge"/"truant"）
#                 選んだ後にちょうはつ・かなしばり等を受けて技を出せなかったときは、move_id（出せなかった技）・is_originalも入る
#                 (reasonは"taunted"/"disabled"/"tormented")
#   "hp"          HPが変わった。party_index・before・after・max_hp
#   "faint"       瀕死になった。party_index
#   "status"      状態異常が変わった。party_index・before・after（status_conditionと同じ。もうどくだけは"toxic"）
#   "item"        持ち物が変わった（消費・はたきおとす・トリック等）。party_index・before・after（持ち物のID。無ければNone）
#   "ability"     特性が発動し、画面のメッセージで判明した（いかく・プレッシャー・ちくでん等。テクニシャンのように
#                 メッセージが出ない特性は入らない）。party_index・ability_id・
#                 is_original（元の特性か。トレース・へんしんでコピーした特性ならFalse）
#   "item_activate" 持ち物が消費されずに発動し、画面のメッセージで判明した（たべのこし・いのちのたま・きあいのハチマキ等）。
#                 party_index・item_id（消費した・奪われた持ち物は"item"で分かるので、こちらには入れない）
#   "stat_stage"  場の個体の能力ランクが変わった。party_index・stat・before・after（交代でリセットされたときは出さない）
#   "volatile"    場の個体の一時的な状態（こんらん・みがわり等。volatile.pyのVOLATILE_FLAGS）が付いた・解けた。
#                 party_index・name・active（交代で無くなった・バトンタッチで引き継いだときは出さない）
#   "weather"     天候が変わった。before・after（"sun"/"rain"/"sandstorm"/"hail"。無ければNone）
#   "battle_end"  対戦が終わった。winner_side（1/2。引き分け・ターン上限ならNone）・is_draw


@dataclass
class BattleEvent:
    turn: int
    kind: str
    # どちらの側のイベントか（1=trainer1, 2=trainer2）。場全体のイベントならNone
    side: Optional[int] = None
    data: dict = field(default_factory=dict)
