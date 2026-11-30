"""もののふの名簿（world/roster.json）と、もののふの状態・口入れ屋の高札（.state/）の読み書き。
rpg.py（毎日の実行）と website.py（サイトの書き出し）の両方から使う。

もののふは名簿に書いて投入する（登録・引退の操作はない。#328）。名前・二つ名・特性・性格は名簿から読み、
状態（.state/heroes/<id>.json）はもののふの ID で持つ。名簿を直せば、次に読んだときから名前や特性が変わる。"""

from __future__ import annotations

import json
import re
from pathlib import Path

import common
import game

ROSTER_PATH = common.ROOT / "world" / "roster.json"
HERO_DIR = common.ROOT / ".state" / "heroes"
GUILD_PATH = common.ROOT / ".state" / "guild.json"  # 全員で共有する、町ごとの口入れ屋の高札（早い者勝ち）
MAX_HEROES = 30  # 同時に冒険できるもののふの数（名簿の行の数）
NAME_WIDTH_MAX = 8  # 名前の表示幅（全角 = 2。番付のカードに切らずに出せる幅）
TITLE_WIDTH_MAX = 12  # 二つ名の表示幅（「〜の」まで含める）
HERO_ID = re.compile(r"h[1-9][0-9]*")


def hero_state_path(hero_id: str) -> Path:
  return HERO_DIR / f"{hero_id}.json"


def full_name(hero: dict) -> str:
  """二つ名＋名前（サイトに出す）。番付のカードは名前だけ。"""
  return f"{hero.get('title', '')}{hero['name']}"


def roster_errors(world: dict, data) -> list[str]:
  """名簿の誤りの一覧（空なら問題なし）。"""
  rows = data.get("heroes") if isinstance(data, dict) else None
  if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
    return ['roster.json は {"heroes": [{id, name, title, trait, personality}, ...]} の形にしてください']
  errors = []
  traits = world["season"]["hero_traits"]
  personalities = world["season"].get("personalities") or {}
  ids, names = set(), set()
  for i, row in enumerate(rows, 1):
    hid = row.get("id")
    where = f"roster.json の {i} 行目（{hid}）"
    if set(row) - {"id", "name", "title", "trait", "personality"}:
      errors.append(
        f"{where}: 知らない項目があります: {', '.join(sorted(set(row) - {'id', 'name', 'title', 'trait', 'personality'}))}"
      )
    if not isinstance(hid, str) or not HERO_ID.fullmatch(hid):
      errors.append(f"{where}: id は h1・h2 … の形にしてください")
    elif hid in ids:
      errors.append(f"{where}: id が重なっています")
    ids.add(hid)
    name, title = row.get("name"), row.get("title")
    if not isinstance(name, str) or not name.strip() or name != name.strip() or not name.isprintable():
      errors.append(f"{where}: name を書いてください（前後の空白や制御文字は使えません）")
    else:
      if common.width(name) > NAME_WIDTH_MAX:
        errors.append(
          f"{where}: name の表示幅は {NAME_WIDTH_MAX} まで（全角 {NAME_WIDTH_MAX // 2} 文字）にしてください"
        )
      if name in names:
        errors.append(f"{where}: name「{name}」が重なっています")
      names.add(name)
    if not isinstance(title, str) or not title.isprintable() or title != title.strip():
      errors.append(f"{where}: title（二つ名）を文字列で書いてください（なければ空の文字列）")
    elif common.width(title) > TITLE_WIDTH_MAX:
      errors.append(
        f"{where}: title の表示幅は {TITLE_WIDTH_MAX} まで（全角 {TITLE_WIDTH_MAX // 2} 文字）にしてください"
      )
    if row.get("trait") not in traits:
      errors.append(f"{where}: trait は {'/'.join(traits)} のどれかにしてください")
    if row.get("personality") not in personalities:
      errors.append(f"{where}: personality は {'/'.join(personalities)} のどれかにしてください")
  if len(rows) > MAX_HEROES:
    errors.append(f"roster.json: もののふは {MAX_HEROES} 人までです（今は {len(rows)} 人）")
  return errors


def load_roster(world: dict, path: Path | None = None) -> list[dict]:
  """名簿の行（名簿の順）。誤りがあれば SystemExit。"""
  path = path or ROSTER_PATH
  try:
    data = json.loads(path.read_text(encoding="utf-8"))
  except FileNotFoundError:
    raise SystemExit(f"{path} がありません") from None
  except json.JSONDecodeError as e:
    raise SystemExit(f"{path} が JSON として読めません（マージ衝突などを確認してください）: {e}") from e
  errors = roster_errors(world, data)
  if errors:
    raise SystemExit("名簿に誤りがあります:\n" + "\n".join(f"  - {e}" for e in errors))
  return data["heroes"]


def stray_states(roster: list[dict]) -> list[str]:
  """状態があるのに名簿にないもののふの ID（名簿から行を消した。引退はないので、消さずに戻してもらう）。"""
  listed = {row["id"] for row in roster}
  found = sorted(p.stem for p in HERO_DIR.glob("*.json")) if HERO_DIR.is_dir() else []
  return [hid for hid in found if hid not in listed]


def apply_roster(world: dict, states: list[tuple[dict, dict]]) -> None:
  """名簿の名前・特性・性格を状態に移す。名前が変わったら、日誌などに残る前の名前も今の名前にする
  （何人かで戦った日誌には、ほかのもののふの名前も入るので、全員の日誌をまとめて直す）。"""
  renames = {state["name"]: row["name"] for row, state in states if state.get("name") and state["name"] != row["name"]}
  pattern = re.compile("|".join(re.escape(old) for old in sorted(renames, key=len, reverse=True))) if renames else None
  for row, state in states:
    state.update(name=row["name"], trait=row["trait"], personality=row["personality"])
    game.set_base_stats(world, state)  # 能力は特性とレベルで決まるので、特性が変わればすぐに合う
    state["hero"]["hp"] = min(state["hero"]["hp"], state["hero"]["max_hp"])
    if pattern:
      rename = lambda text: pattern.sub(lambda m: renames[m.group(0)], text)  # noqa: E731
      for entry in state.get("journal") or []:
        entry["text"] = rename(entry["text"])
      if state.get("last"):
        state["last"]["events"] = [rename(e) for e in state["last"]["events"]]
      state["inbox"] = [rename(e) for e in state.get("inbox") or []]
      if not state["inbox"]:
        state.pop("inbox")


def new_state(world: dict, row: dict) -> dict:
  """名簿に足したもののふの、最初の状態。"""
  state = game.new_state(world, row["id"], row["name"])
  apply_roster(world, [(row, state)])
  return state


def current_entries(world: dict, roster: list[dict] | None = None) -> list[tuple[dict, dict]]:
  """名簿のもののふの今の状態（冒険は進めない。名簿の順）。状態がまだないもののふ（次の毎日の実行で加わる）は飛ばす。"""
  entries = []
  for row in load_roster(world) if roster is None else roster:
    path = hero_state_path(row["id"])
    if path.exists():
      entries.append((row, game.load_state(world, path, row["id"], row["name"])))
  apply_roster(world, entries)
  return entries


def load_guild(path: Path | None = None) -> dict:
  """町ごとの口入れ屋の高札（日をまたいで持ち越す）。前の形式（受けられた依頼の一覧だけ）なら、新しく貼り直す。"""
  path = path or GUILD_PATH
  try:
    data = json.loads(path.read_text(encoding="utf-8"))
  except FileNotFoundError:
    return game.new_guild()
  except json.JSONDecodeError as e:
    raise SystemExit(f"{path} が JSON として読めません（マージ衝突などを確認してください）: {e}") from e
  if not isinstance(data, dict) or not isinstance(data.get("towns"), dict):
    return game.new_guild()
  return {**game.new_guild(), **data}


def save_guild(guild: dict) -> None:
  """高札を保存する（毎日コミットするので、差分が読みやすいよう依頼 1 件を 1 行にする）。"""
  one = lambda v: json.dumps(v, ensure_ascii=False, separators=(",", ":"))  # noqa: E731
  towns = ",\n".join(
    f" {one(t)}: [\n" + ",\n".join(f"  {one(e)}" for e in es) + "\n ]" for t, es in guild.get("towns", {}).items()
  )
  head = {k: v for k, v in guild.items() if k != "towns"}
  text = "{\n" + "".join(f" {one(k)}: {one(v)},\n" for k, v in head.items()) + ' "towns": {\n' + towns + "\n }\n}\n"
  GUILD_PATH.parent.mkdir(parents=True, exist_ok=True)
  GUILD_PATH.write_text(text, encoding="utf-8")
