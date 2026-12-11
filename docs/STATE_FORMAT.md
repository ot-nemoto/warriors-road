# .state/ のデータ形式

`.state/` 配下のファイルに、どんなデータがどの JSON 構成で入っているかをまとめます。
どの workflow がいつ書き込むかは [DATA_FLOW.md](DATA_FLOW.md) を参照してください。

| ファイル | 書き込み元 | 中身 |
|---|---|---|
| [`members.json`](#membersjson) | `scripts/rpg.py`（毎日の実行） | 加わったもののふと、これまでの名前 |
| [`guild.json`](#guildjson) | `scripts/rpg.py`（毎日の実行） | 町ごとの口入れ屋の高札（日をまたいで残る。依頼は毎朝の糶で決まる） |
| [`heroes/<id>.json`](#heroesidjson) | `scripts/rpg.py` | もののふごとの状態・持ち物・日誌・シーズンの記録 |

共通の決まり:

- 日付はすべて JST の `YYYY-MM-DD`（文字列）
- インデント（2 スペース）付きの整形済み JSON（UTF-8）で保存する
- リポジトリにはコミットせず、`.state/` の中身を tar.gz にまとめて Cloudflare R2 に置く（[SETUP.md](SETUP.md) の「4. ゲームの状態を R2 に置く」）。
  状態を直すときは R2 の最新を直す（取得して直し、置き換える）
- 以前は最終実行日を `last-run` に書いていた（keepalive のコミット）。今は書かず、どこからも読まない（#325）。前の状態に残っていても使わない
- 以前はもののふの一覧を `heroes.json` に持っていた（登録・引退）。今は名簿（`world/roster.json`）で代え、どこからも読まない（#328）。前の状態に残っていても使わない
- 以前は番付の Gist の ID と URL を `board.json` に持っていた。Gist をやめたので、今は書かず、どこからも読まない（#331）。前の状態に残っていても使わない

---

## members.json

名簿（`world/roster.json`）から加わったもののふの ID と、これまでの名前（最後が今の名前）です。毎日の実行で書き換えます（#328）。

```json
{"heroes": {"h1": ["GOLD HILDR", "千代"], "h26": ["孫市"]}}
```

- ここにあるのに状態のファイル（`heroes/<id>.json`）がないもののふは、作り直さずに失敗にする（取得やマージで消えた。R2 のスナップショットから戻す）。ここにないもののふは、名簿に足したもののふとして状態を作る
- 名前を変えると、日誌（何人かで戦った「A・Bで○○に挑んだ」）に残る前の名前を、読むたびに今の名前にする。置き換えるのは、名前の区切り（行の頭・「・」・空白のあとから「・」「で」の前まで）でまるごと一致するものだけ。前の名前が別のもののふの名前と同じなら置き換えない
- ファイルがなければ（#328 より前の状態）、状態のファイルがあるもののふを加わったものとし、状態の名前を前の名前として記録する

---

## guild.json

町ごとの口入れ屋の高札です。全員で共有し、日をまたいで残ります（依頼は毎朝の糶で決まります。糶の結果はその日だけで、保存しません）。毎日の実行で書き換えます（依頼 1 件を 1 行で書きます）。

| 項目 | 内容 |
|---|---|
| `season` | 高札のシーズン。シーズンが変わったら全部貼り直す |
| `refreshed` | 町の ID → その町の高札を朝の状態に貼り替えた日（町ごとに 1 日 1 回） |
| `towns` | 町の ID → 貼られている依頼の一覧。依頼の項目はもののふの `quest` と同じで、下の項目が増える |
| `elite_kills` | 地方ごとの、大物を討った数（地方の ID → 数。例: `{"bando": 3, "tokai": 1}`）。大物の地方は、依頼を出した町の地方。`season.json` の `party.boss_after_elites` 体で、その地方の霊場の主が目覚め、その地方の数が消える（主を倒したときも、その地方の数が消える）。数が 0 の地方は書かない（どの地方も 0 なら空の `{}` か、項目がない）。#345 より前は地方を分けない数で、読むときは坂東の数にする（#72・#345） |
| `awake` | 目覚めている主の物の怪の ID の一覧（霊場への山道がつながる町に、主の依頼が出る。倒すと外れる） |

| 依頼に増える項目 | 内容 |
|---|---|
| `posted` | 貼られた日（失敗して戻ったときは戻った日）。この日から `quest_open_days` 日、受け付ける |
| `status` | `open`（受付中）/ `held`（受注中）/ `done`（達成。翌朝はがして新しい依頼を貼る）/ `failed`（失敗。翌朝、受付中に戻す） |
| `holder` | 受けたもののふの ID（受付中は null） |
| `returned` | 前のもののふが失敗して、受付中に戻った依頼なら true |
| `members` | 何人かで受ける依頼（`party` が 2 以上）の、受けたもののふの ID（`holder` は使わない） |
| `arrived` | 何人かで受ける依頼の、狩り場（霊場）に着いて仲間を待っているもののふの ID |
| `gather_until` | 何人かで受ける依頼の、集まる期限（最初の 1 人が受けた日から `party.gather_days` 日）。過ぎても全員そろって戦えなければ（受注中でも）、翌朝はがす（流れる） |

依頼の ID は「貼られた日付-町の ID-番号」です。受けたもののふがその依頼を持っていない（名簿にいない・状態が戻ったなど）受注中の依頼は、毎日の実行の最後に失敗にします（翌朝、受付中に戻ります）。
前の形式（`{"taken": {...}}`）や、消した場合は、新しく貼り直します（受注中のもののふは依頼を続けられますが、高札には出なくなります）。

```json
{
 "season": 1,
 "refreshed": {"edo":"2026-12-03"},
 "towns": {
 "edo": [
  {"type":"deliver","place":"kofu","report":"kofu",…,"id":"2026-12-01-edo-1","posted":"2026-12-01","status":"held","holder":"h2","returned":false},
  {"type":"hunt","place":"odawara","report":"edo",…,"id":"2026-12-03-edo-0","posted":"2026-12-03","status":"open","holder":null,"returned":false}
 ]
 }
}
```

---

## `heroes/<id>.json`

もののふごとの状態です（テキスト RPG は [README](../README.md#もののふの冒険テキスト-rpg)）。`scripts/rpg.py` が毎日 1 日分進めて上書きします。
世界の設定（MAP・敵・武具・依頼）は `world/` にあり、ここにはもののふの状態だけを持ちます。場所・敵・武具は `world/` の ID で参照します。

```json
{
  "id": "h1",
  "name": "アリス",
  "season": 2,
  "season_day": 40,
  "day": 130,
  "last_date": "2027-04-09",
  "trait": "swift",
  "personality": "careful",
  "style": "hayate",
  "hero": {"level": 12, "exp": 120, "max_hp": 210, "hp": 207, "gold": 1587, "potions": 3, "stored": 2},
  "inventory": [{"id": "steel_sword", "skills": ["pierce"]}, {"id": "iron_sword", "skills": []}, {"id": "gengaku_odachi", "skills": ["crit_art", "combo"]}],
  "storage": [{"id": "wooden_helm", "skills": []}],
  "place": "edo",
  "home_town": "edo",
  "road": null,
  "quest": {"type": "hunt", "name": "討伐", "template": "hunt", "town": "edo", "place": "odawara",
            "report": "edo", "monster": "wild_dog", "count": 4, "progress": 1, "level": [1, 1],
            "deadline": null, "reward": {"exp": 112, "gold": 140, "item": [["none", 85], ["common", 10], ["rare", 5]]}},
  "season_stats": {"quests_done": 12, "quests_failed": 1, "kills": 61, "deaths": 0, "rares": []},
  "last": {"date": "2027-04-09", "actions": 3, "events": ["送り犬を倒した (+17EXP)", "…"]},
  "journal": [{"date": "2027-04-09", "actions": 3, "text": "送り犬を倒した (+17EXP) / …"}],
  "seasons": [{"season": 1, "days": 90, "level": 21, "quests_done": 30, "quests_failed": 2, "kills": 144,
               "deaths": 1, "rares": ["blue_flame_sword"], "ended_on": "2027-02-28"}]
}
```

| 項目 | 中身 |
|---|---|
| `id` / `name` | もののふの ID と名前（名前は名簿 `world/roster.json` のもの。読むたびに名簿に合わせる） |
| `season` / `season_day` | 今のシーズンの番号（まだ一度も進めていなければ `null`。試しのシーズンは `0`。#383）/ そのシーズンで進めた日数 |
| `day` | 通算の日数（シーズンをまたいで数える） |
| `last_date` | 最後に進めた日（JST）。この日以前の日付では進めない（同じ日に再実行しても進まない） |
| `hero` | レベル、経験値（次のレベルまでの途中の値）、HP、基本の最大 HP（装備なし。体力 × 10）、所持金、丸薬、溜めた行動力（`stored`。シーズンが変わると 0）。攻撃などの能力は書かず、レベル・特性・装備からその場で作る（#446。前の形式の `base_atk` などは、読み込むときに消す） |
| `inventory` | 持っている装備（1 つずつ `{"id": 武具, "skills": [追加スキル, …]}`。追加スキルは付けた順で、珍しさごとの数（`items.json` の `extra_skills`。★★★★ は 2 つ）まで。#484）。部位ごとに `season.json` の `carry` の数まで。**シーズンをまたいで持ち越す**。ふだん着ける装備は、持ち物から部位ごとにいちばん強いものを毎回選ぶ（状態には持たない）。前の形式（ID → 個数、追加スキル 1 つの `{"id": 武具, "skill": スキルか null}`）も読める。読み込むときに、消えたスキルと数を超えた追加スキルは外す |
| `stones` | 地方ごとの原石の個数（`{地方: 個数}`）。シーズンをまたいで持ち越す |
| `shards` | 地方ごとの原石のかけらの個数（`{地方: 個数}`。町の鍛冶屋で `season.json` の `shards` の `per_stone` 個と `price` 文を払うと原石 1 個になり、その分を引く。1 日 1 回。#401・#408）。シーズンをまたいで持ち越す |
| `renown` | 町ごとの人望（`{町: 数}`）。手放す ★ の武具を社に奉納するとたまる。シーズンが変わると `{}` に戻る（#404） |
| `storage` | 蔵の装備（形は `inventory` と同じ）。持てる数を超えた分を、町の口入れ屋で預ける。部位ごとに `season.json` の `storage_cap` まで（★★★★ は数えない。#405）。シーズンをまたいで持ち越す |
| `place` | 今いる町の ID（道の途中なら出発した町） |
| `home_town` | 最後に寄った町（力尽きたらここで目を覚ます） |
| `trait` | 特性の ID（season.json の `hero_traits`）。名簿のもの（読むたびに名簿に合わせ、能力も合わせる） |
| `stay` | 今の町に着いた日 `{"town": 町, "since": 日付}`（最後に別の町に着いた日。討伐で同じ町に戻っても変わらない）。着いた日から `stay_days_max` 日たったら（着いた日を 0 日目として数える）旅に出る。シーズンが変わると `null` |
| `personality` | 性格の ID（season.json の `personalities`）。名簿のもの（読むたびに名簿に合わせる） |
| `style` | 流派の ID（season.json の `styles`。#414）。名簿のもの（読むたびに名簿に合わせる）。部位ごとの優先スキルを決める |
| `road` | 道を進んでいる途中なら `{"to": 行き先の町, "left": 残りの行動回数}`、町にいれば `null` |
| `quest` | 受けている依頼（なければ `null`）。`type` は `hunt`（討伐）/ `deliver`（配達）/ `patrol`（となりの町への旅。報酬なし）。`place` が目的地（討伐は依頼の道の向こうの町）、`report` が報告する町（旅は `null`）、`progress` / `count` が進み具合、`cost` が必要な行動力、`steps` が討伐の残りの段取り（`[["go"/"hunt"/"back", 残りの行動力], ...]`）、`away` が討伐で町から何行動ぶん離れているか、`deadline` は使わない（`null`。期限はない）、`level` が依頼の Lv（討伐は狙う物の怪の Lv。大物・主は戦いでの Lv（物の怪の Lv ＋ `level_offset`。#502）。配達は Lv を持たず `null`。旅は持たない）、`rank` がレアリティ（1〜4。★ の数）、`name` が依頼の名前、`text` が口入れ屋の言葉（町の依頼だけ）。大物・主の討伐は `party`（何人で受けるか）を持ち（受け始める Lv は性格の範囲で決まる。#502 の前は `min_level` を持っていた）、主の討伐の `place` は霊場。流れた依頼は `flowed` が true（戻ったら報告せずに終える） |
| `inbox` | ほかのもののふの番で起きた出来事（一緒に戦った、など）。次に進めるときに、その日の出来事の最初に入れて消す |
| `used_today` | 1 日 1 回のスキル（踏ん張り `endured`・身代わり `decoyed`）や、1 日 1 回の鍛冶屋（★★★★ の生成 `forged`・かけらを原石にする `refined`。#408）を使った日 `{"date": 日付, ...}`（仲間の番で一緒に戦うときも、同じ日にはもう使えない）。勝ち鬨の御守で、次の戦いの最初の攻撃が強くなる印 `war_cry` もここに残し、次の戦いで消す（#493） |
| `fell_on` | ほかのもののふの番で一緒に戦って力尽きた日（その日の分をまだ進めていなかったとき）。その日は動かずに休む |
| `season_stats` | 今のシーズンの成績（達成・失敗した依頼の数、倒した敵の数、力尽きた回数、手に入れたレア武具の ID） |
| `last` | 最後に進めた日の結果（`date` は進めた日、`actions` はその日の行動回数（season.json の actions_per_day）、`events` は出来事） |
| `journal` | 日誌。新しい順に直近 30 日分（`JOURNAL_DAYS`） |
| `seasons` | 終わったシーズンの記録（日数、最後のレベル、成績、終わった日）。無制限に残す |

- シーズンが変わった最初の実行で、`seasons` に記録を足し、`inventory`・`storage` 以外（`hero`・`place`・`quest`・`season_stats` など）を最初の状態に戻します。
- workflow が動かなかった日は、次の実行で `last_date` の翌日から 1 日ずつ進めます（最大 7 日分。`CATCH_UP_DAYS`）。
- 読み込むときに、足りない項目は初期値で補います。`world/` から消えた場所にいれば最初の町に戻し、消えた武具は持ち物から外し、
  消えた場所・町・敵を参照する依頼は取り消します。
- 前の形式（一本道の RPG。`season` がない）の状態は、読み込むときに新しい形式で最初から作り直します（ID と名前だけ引き継ぐ）。

---

## 読み方の例

```python
import json

with open(".state/heroes/h1.json", encoding="utf-8") as f:
  state = json.load(f)
hero = state["hero"]
print(f"シーズン{state['season']} {state['season_day']}日目 Lv.{hero['level']} 所持金 {hero['gold']}文")
print("持ち物:", ", ".join(x["id"] + "".join(f"〔{s}〕" for s in x["skills"]) for x in state["inventory"]))
for r in state["seasons"]:
  print(f"シーズン{r['season']}: Lv.{r['level']} 依頼達成 {r['quests_done']}")
```
