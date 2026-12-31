# 原作のファクトリーの内部仕様（ソースで確かめたこと）

プラチナの解析プロジェクト [pret/pokeplatinum](https://github.com/pret/pokeplatinum)（コミット `e57ce1b`）を読んで確かめた。
HGSS のソースは読んでいない。

## ファクトリーのルール

| 項目 | 原作 | 見た所 |
|---|---|---|
| 相手の周 | 周の始めに、相手トレーナーを重複なしで全員選ぶ。手持ち3体の周（構成・個体値）は、そのトレーナーの番号で決まる（チーム単位） | `battle_factory_helpers.c` の `BattleFactory_PickOpponentTrainers`・`BattleFactory_GetPokemonPoolForTrainer` |
| 2〜7周目の第1〜6戦 | 39人から選ぶ。1つ前の周が20人、今の周が19人 | 同じファイルの `sBattleFactoryOpponentPools` |
| 8周目以降 | 200〜298番の99人。200〜219番の20人は個体値24、残りは31（第7戦も同じ） | 同上 |
| レンタルのセット | 5〜7周目は3・4番目のバリエーションと伝説だけ。相手は5周目から全部 | `sOpenLevelPlayerPools`・`sOpenLevelOpponentPools` |
| 強いポケモン | 数は累計回数で決まり、今から行うレンタルは含めない。候補の後ろに作り、最後に5・6番目だけを6体のどれかと入れ替える | `BattleFactory_SelectPokemonFromPool`、`battle_factory.c` の `SwapMonIndices` |
| 除く種族・持ち物 | 第1戦はレンタル候補の6体。第2戦以降は、交換前の自分の3体と直前の相手の3体。ネジキも同じ | `SetupTrainersAndInitialRentalOptions`・`BattleFactory_SetupNextOpponent` |
| ヒント | レンタル・交換を選ぶ**前**に出る。ネジキ戦も同じ周の普通のヒント。5周目以降で、2体以上に共通するタイプが無ければ「いろいろなタイプ」 | `frontier_scripts_battle_factory.s`、`frscrcmd_battle_factory.c` の `BF_FUNC_GET_COMMON_TYPE` |
| 引き分け | プレイヤーの負け | `field_battle_data_transfer.c` の `CheckPlayerWonBattle` |

銀ネジキのセットは、このソース（プラチナ）では伝説を含む759〜950番。このリポジトリは HGSS に合わせて351〜486番を使っている（README・仕様書11節）。`--nejiki-bug` を付けると、個体値12のまま759〜950番を使う。

## ターン終了時の決着（`battle_controller_player.c`）

- 壁・天候は、項目ごとに決着を調べる。天候のダメージは両者にまとめて入るので、同時全滅になりうる
- 場の個体ごとの処理（たべのこし・やどりぎのタネ・どく・やけど等）は、**1つ処理するごとに**決着を調べる。
  両者がどくで倒れるHPでも、先に処理される側だけが倒れて負けになる
- みらいよち・ほろびのうた・トリックルームの間は調べず、最後に1回だけ調べる
- 技で相手の最後の1体を倒したときは、その技の終わりに決着する（ターン終了時の処理は行わない）

## 相手トレーナーの思考（まだ実装していない。Issue 75）

- AIのフラグ：1・2周目は無し、3・4周目は Basic、5周目以降は Basic＋EvalAttack＋Expert。
  **ネジキは21戦目・49戦目とも3つ全部**（`BattleFactory_GetAIMask`）
- フラグが無いと全部の技が同じ点数になるので、技はランダムに選ばれる（`trainer_ai.c` の `TrainerAI_MainSingles`）
- 自分から交代するかの判定（`TrainerAI_ShouldSwitch`）はフラグを見ない。**1・2周目の相手も交代する**
- 技の点数の付け方は `trainer_ai/` のスクリプト、倒された後の交代先は `BattleAI_PostKOSwitchIn` にある。中身はまだ読んでいない
