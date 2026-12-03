# もののふ道中の作業の決まり

このリポジトリで作業するときの決まり。遊び方と仕組みは [README.md](README.md)、セットアップとリリースの細かい手順は [docs/SETUP.md](docs/SETUP.md) を見る（ここには繰り返さない）。

## 進め方

- 作業は GitHub の Issue から始める。小さな直しでも Issue を作ってからコードを変える
- 何をするか・名前・数値は人が決める。エージェントは案を出し、Issue にするか・実装を始めるかは人の指示を待つ
- ラベルは次の 5 種だけを使い、Issue と PR に同じものを付ける。リポジトリにまだないラベルは、先に `gh label create <名前>` で作る

  | ラベル | 使うとき | ブランチ名 |
  | --- | --- | --- |
  | `enhancement` | 機能の追加・調整 | `feature/<番号>-<短い英語>` |
  | `fix` | 不具合の修正 | `fix/<番号>-<短い英語>` |
  | `testing` | テストだけの追加・修正 | `testing/<番号>-<短い英語>` |
  | `documentation` | ドキュメントだけ | `documentation/<番号>-<短い英語>` |
  | `ci` | GitHub Actions・Worker など | `ci/<番号>-<短い英語>` |

- ブランチは `gh issue develop <番号> --base develop --name <ブランチ名> --checkout` で作り、Issue に紐づける。基点も PR の送り先も `develop`
- コミットは意味のある単位に分け、メッセージの末尾に `Refs #<番号>` を付ける
- PR の本文には `Closes #<番号>`、変更内容、確認方法を書く
- Issue に「確認事項」があれば、確かめられたものだけチェックを付ける。確かめられないものは、理由と頼みたい確認を Issue にコメントする
- PR を作ったらレビュー（`/code-review --comment`）をして、指摘を直すか、直さない理由を返す。マージは人が行う
- ブランチを消すのは、人に聞いてから

## リリース

- 本番は `master`、開発は `develop`（デフォルトブランチ）。リリースは develop から master への PR で、**人に頼まれたときだけ**作る
- master に直接 push しない。マージは **Create a merge commit**。緊急で master を直接直すのは、人に指示されたときだけで、docs/SETUP.md の手順（Ruleset を一時的に止める）に従う
- 版はタグだけで持ち、`tools/version.py` が PR のラベルから決める（`enhancement` があればマイナー、なければリビジョン）。手順の細かいところは [docs/SETUP.md](docs/SETUP.md) の「2. 開発と本番リリース」

## コードとテスト

- Python 3.12、標準ライブラリだけ。インデントはスペース 2（`pyproject.toml`・`.editorconfig`）
- 変えたら次を通す（CI の `pages.yml` の `lint`・`test` と同じ）

  ```sh
  python -m unittest discover -s tests
  ruff check .
  ruff format --check .
  ```

- Ruff は、CI と同じ版（`.github/workflows/pages.yml` の `RUFF_VERSION`）を `pip install ruff==<版>` で入れる
- 地図（`tools/worldgen/`・`world/map.json`・`world/map-base.svg`）を変えたら、`python tools/worldgen/make.py` で作り直し（20 秒ほど）、遅いテスト（45 秒ほど）で、作り直した地図とコミットした地図が一致するかを確かめる。作り直したあとの `tools/worldgen/.cache/` はコミットしない

  ```sh
  CRYEPIS_SLOW_TESTS=1 python -m unittest tests.test_worldgen_stages.RegenerationTest
  ```

- `world/` のデータを変えたら、テスト（`tests/test_world.py` の検証、`tests/test_game.py` の BalanceTest）で確かめる。データに誤りがあると、毎日の実行が止まる
- 物の怪や戦闘の強さを変えたら、`tools/battle_sim.py` で勝率を測る。目安は、大物が「強運 Lv15 の 2 人で勝率 20%」、主が「強運 Lv20 の 3 人で勝率 20%」（性格は `--personality all` で 1 人ずつ順に入れる）。決め方と結果は [docs/BALANCE.md](docs/BALANCE.md) に書く

  ```sh
  python tools/battle_sim.py --monster <ID> --level 15 --party 2 --personality all --trait lucky -n 10008
  ```

- サイトの見た目を変えたら、`python scripts/website.py <出力先>` で書き出し、ブラウザで確かめる
- ゲームの状態（`.state/`）は Cloudflare R2 にあり、リポジトリにはない。手元で試すときは `python scripts/rpg.py --dry-run`

## 秘密の扱い

- Cloudflare の API トークンなどの Secret を、PR のコード（まだ取り込んでいないコード）を動かすジョブに渡さない
- トークンや Secret の値を、ログ・コメント・会話に出さない

## 資料

| 資料 | 中身 |
| --- | --- |
| [README.md](README.md) | 仕組み、`world/` のファイル、スクリプトの役割 |
| [docs/SETUP.md](docs/SETUP.md) | Secrets・R2・Worker のセットアップ、開発と本番リリース |
| [docs/DATA_FLOW.md](docs/DATA_FLOW.md) | ワークフロー・スクリプト・ファイルの関係 |
| [docs/STATE_FORMAT.md](docs/STATE_FORMAT.md) | `.state/` の形式 |
| [docs/WORLD.md](docs/WORLD.md) | 世界（町・道・物の怪・武具）の一覧 |
| [docs/BALANCE.md](docs/BALANCE.md) | 強さの決め方と測った結果 |
| [docs/SEASON_DESIGN.md](docs/SEASON_DESIGN.md) | シーズンとゲームの設計 |
| [docs/BASE_MAP.md](docs/BASE_MAP.md) | ベースの地図の作り方 |
