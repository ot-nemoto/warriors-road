"""能力と特性の効き目を、ゲームの戦い（game.party_battle。スキル・性質・丸薬・性格が入る）で測る（#440）。

#438 で決めた目安を、ゲームの計算で確かめるための道具。もののふは伸びの表だけで作り（装備なし）、
性格はゲームにいる性格を同じ回数ずつ入れる（training.fight）。

- 道中: 同じ Lv の道の物の怪（性質・属性なし）と 1 対 1、丸薬なし。
  - 能力 × 1.2 の効き目: 特性のないもののふの能力を 1 つだけ × 1.2 にして、Lv5・10・15・20 の残り HP の伸びを足し、攻撃 ＝ 1 とした比
    （#438 の step41 と同じ測り方）。目安は、気力を除いて 0.9〜1.1（気力は道中では弱い設計）
  - 特性の強さ: 同じ測り方で、怪力 ＝ 1 とした比。目安は、不屈を除いて 0.8 以上（#445）
  - 自在のもののふの残り HP（性質のない物の怪。性質の分だけ多めに残る。#462）
- ゲームの道の物の怪（#462）: 自在のもののふが、ゲームにいる道の物の怪（性質・属性込み）と同じ Lv で 1 対 1（丸薬なし）で
  戦ったときの、Lv ごとの残り HP の平均。目安は Lv1〜15 のどれでも 77〜83%（減る HP 20% ± 3 ポイント）
- 道の物の怪の形（#453）: 形ごとに、自在のもののふが同じ Lv の道の物の怪と 1 対 1（丸薬なし）で戦ったときの残り HP。
  目安は、どの形も標準とそろうこと（± 2 ポイント。粘りの Lv1 だけ 5 ポイントほど低い）。伸びの表を 1 Lv ごとに同じ倍率にしたので、
  Lv によらずそろう（#462）
- ゲームの大物・主（#454）: 調練と同じ条件（training.TARGETS。丸薬 1 人 3 個）で、特性ごとの勝率。目安は
  - 自在が、前の戦いの計算での調練の基準勝率（BIG_GOALS）の ±2 ポイント
  - 得意な特性（BIG_FAVORED）が、自在の 1.2 倍以上
  - どの特性も、自在の 0.75 倍以上（2 人で受ける大物の不屈だけは 0.6 倍以上）
- 基準の大物・基準の主: 特性ごとの勝率（丸薬 1 人 3 個）。目安は、怪力とそろい、自在で約 20%
  - 基準の大物（3 人、Lv15）: ゲームにはいない物差し。体力・攻撃以外は Lv15 の表の値（ゲームの大物と同じ作り方）で、
    HP は自在の 3 人で勝率 20% になるように、体力を表の値の ELITE3_VIT 倍にした（#440 で合わせた。#438 の試作の HP 645 では 12.6% だった）
  - 基準の大物（2 人、Lv15）: ゲームの大物と同じ（season.json の combat.monsters の elite）
  - 基準の主（3 人、Lv20）: ゲームの主と同じ（combat.monsters の boss）

使い方:
  python tools/stat_value.py                  # 全部（8 プロセスで数秒〜数十秒）
  python tools/stat_value.py --part road      # 道中だけ
  python tools/stat_value.py --part forms     # 道の物の怪の形だけ
  python tools/stat_value.py --part roadgame  # ゲームの道の物の怪（性質込み）だけ
  python tools/stat_value.py --part bigs      # ゲームの大物・主だけ
  python tools/stat_value.py --part big -n 600
"""

from __future__ import annotations

import argparse
import copy
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import world as W  # noqa: E402
from training import TARGETS, even_trials, fight  # noqa: E402

ELITE3_VIT = 2.45  # 基準の大物（3 人）の体力の倍率（Lv15 の表の値 × 2.45。#440。#479 のあとは HP 956）
ROAD_LEVELS = (5, 10, 15, 20)
# ゲームの大物・主の目安（#454）。自在の勝率の目標は、前の戦いの計算での調練の基準勝率（%。#441 の調査）
BIG_GOALS = {
  "sea_monk": 20.7,
  "great_eagle": 19.2,
  "rock_golem": 15.7,
  "yeti": 18.2,
  "nue": 20.5,
  "tenryu_serpent": 20.2,
  "giant_centipede": 18.4,
  "ushi_oni": 19.7,
  "den_lord": 15.3,
  "akiba_sanjakubo": 17.1,
}
BIG_FAVORED = {  # 得意な特性（ユーザーの決定。#454）
  "sea_monk": "steadfast",
  "great_eagle": "swift",
  "rock_golem": "guard",
  "yeti": "elusive",
  "nue": "skilled",
  "tenryu_serpent": "sturdy",
  "giant_centipede": "strong",
  "ushi_oni": "guard",
  "den_lord": "strong",
  "akiba_sanjakubo": "swift",
}
BIG_GOAL_GAP = 2.0  # 自在の勝率の、目標からのずれの上限（ポイント）
FAVORED_MIN = 1.2  # 得意な特性の、自在との比の下限
TRAIT_MIN = 0.75  # どの特性も、自在との比の下限
STEADFAST_PAIR_MIN = 0.6  # 2 人で受ける大物の不屈だけの下限（もともと 0.72 倍前後。#454）
FORM_LEVELS = (1, 3, 5, 10, 15, 20)  # 形の残り HP を測る Lv
GAME_ROAD_LEVELS = tuple(range(1, 16))  # ゲームの道の物の怪を測る Lv（道の物の怪は Lv1〜15）
GAME_ROAD_LEFT = (0.77, 0.83)  # ゲームの道の物の怪の、自在の残り HP の目安（#462）
STAT_NAMES = {
  "vit": "体力",
  "atk": "攻撃",
  "def": "防御",
  "spd": "素早さ",
  "dex": "器用さ",
  "eva": "見切り",
  "ki": "気力",
}
NONE = "x_none"  # 特性のないもののふ（倍率なし）
BIG = {  # 物差しの名前: (もとにする物の怪の種類, 人数, もののふの Lv)
  "elite3": ("elite", 3, 15),
  "elite2": ("elite", 2, 15),
  "boss": ("boss", 3, 20),
}
BIG_NAMES = {
  "elite3": "基準の大物（3 人・Lv15）",
  "elite2": "基準の大物（2 人・Lv15）",
  "boss": "基準の主（3 人・Lv20）",
}


def probe_world(world: dict) -> dict:
  """測るための世界: 特性のないもののふ（x_none）と、能力を 1 つだけ × 1.2 にした特性（x_<能力>）を足す。"""
  w = copy.deepcopy(world)
  traits = w["season"]["hero_traits"]
  traits[NONE] = {"name": "なし", "text": "", "mult": {}}
  for k in W.HERO_STATS:
    traits[f"x_{k}"] = {"name": f"{STAT_NAMES[k]}×1.2", "text": "", "mult": {k: 1.2}}
  return w


def road_monster(world: dict, level: int) -> dict:
  """道の物の怪（性質・属性なし。ID の順で最初のもの）を、標準の形・Lv level にしたもの。戦いの能力は Lv と形だけで決まる（#453）。"""
  base = next(
    m
    for m in sorted(world["monsters"].values(), key=lambda m: m["id"])
    if W.on_road(m) and not m.get("trait") and not m.get("element")
  )
  return dict(base, level=level, form="standard")


def road_left(world: dict, trait: str, level: int, n: int, form: str = "standard") -> float:
  """形 form の道の物の怪と 1 対 1（丸薬なし）で戦ったときの残り HP の割合の平均（負けた戦いは 0 として数える）。"""
  pers = sorted(world["season"]["personalities"])
  monster = dict(road_monster(world, level), form=form)
  rate, lost = fight(world, monster, trait, level, [], 0, even_trials(n, len(pers), 1), 1, pers)
  return 0.0 if lost is None else rate * (1 - lost)


def big_world(world: dict, name: str) -> tuple[dict, dict, int, int]:
  """基準の大物・主の (世界, 物の怪, 人数, もののふの Lv)。物の怪はゲームの大物・主から性質・属性・1 体ずつの倍率を外したもの。
  戦いの能力は、ゲームの大物・主と同じく combat.monsters で作る（体力・攻撃は倍率を掛け、ほかはもののふと同じ Lv の表の値）。
  物の怪の Lv ＋ level_offset が、もののふの Lv にならなければ止める（データが変わって物差しがずれないように）。"""
  kind, party, level = BIG[name]
  w = copy.deepcopy(world)
  if name == "elite3":
    w["season"]["combat"]["monsters"]["elite"]["mult"]["vit"] = ELITE3_VIT
  base = next(m for m in sorted(w["monsters"].values(), key=lambda m: m["id"]) if m.get(kind))
  monster = {k: v for k, v in base.items() if k not in ("trait", "element", "battle")}  # 1 体ずつの倍率も外す（#454）
  if monster["level"] + w["season"]["combat"]["monsters"][kind]["level_offset"] != level:
    raise SystemExit(f"{BIG_NAMES[name]}の物の怪（{monster['id']}）の Lv が、もののふの Lv{level} に合いません")
  return w, monster, party, level


def big_rate(world: dict, name: str, trait: str, n: int, level: int | None = None) -> float:
  """基準の大物・主に、特性 trait のもののふが何人かで挑んだときの勝率（丸薬 1 人 3 個）。"""
  w, monster, party, lv = big_world(world, name)
  pers = sorted(w["season"]["personalities"])
  return fight(w, monster, trait, level or lv, [], 3, even_trials(n, len(pers), party), party, pers)[0]


def _road_job(job: tuple) -> tuple:
  world, trait, level, n = job
  return (trait, level), road_left(world, trait, level, n)


def _form_job(job: tuple) -> tuple:
  world, form, level, n = job
  return (form, level), road_left(world, "versatile", level, n, form)


def game_big_rate(world: dict, mid: str, trait: str, n: int) -> float:
  """ゲームの大物・主に、調練と同じ人数・Lv（training.TARGETS）で、特性 trait のもののふが挑んだときの勝率（丸薬 1 人 3 個）。"""
  level, party = next((lv, p) for m, lv, p in TARGETS if m == mid)
  pers = sorted(world["season"]["personalities"])
  return fight(world, world["monsters"][mid], trait, level, [], 3, even_trials(n, len(pers), party), party, pers)[0]


def big_ok(rates: dict, mid: str, party: int) -> list[str]:
  """ゲームの大物・主の勝率（{特性: 勝率}）が目安に入らない理由の一覧（空なら入る）。"""
  base = rates["versatile"]
  out = []
  if abs(base * 100 - BIG_GOALS[mid]) > BIG_GOAL_GAP:
    out.append(f"自在が目標 {BIG_GOALS[mid]:.1f}% から {BIG_GOAL_GAP:g} ポイントより離れている")
  if rates[BIG_FAVORED[mid]] < base * FAVORED_MIN:
    out.append(f"得意な特性が自在の {FAVORED_MIN:g} 倍に届かない")
  for t, r in rates.items():
    low = STEADFAST_PAIR_MIN if t == "steadfast" and party == 2 else TRAIT_MIN
    if r < base * low:
      out.append(f"{t} が自在の {low:g} 倍に届かない")
  return out


def _game_big_job(job: tuple) -> tuple:
  world, mid, trait, n = job
  return (mid, trait), game_big_rate(world, mid, trait, n)


def game_big_report(world: dict, n: int, workers: int) -> list[str]:
  """ゲームの大物・主ごとの、特性ごとの勝率と、目安に入るか（#454）。"""
  table = world["season"]["hero_traits"]
  rates = run([(world, mid, t, n) for mid, _, _ in TARGETS for t in table], _game_big_job, workers)
  lines = [f"ゲームの大物・主（調練と同じ人数・Lv、丸薬 1 人 3 個、{n} 回ずつ。かっこの中は自在との比）"]
  for mid, level, party in TARGETS:
    got = {t: rates[(mid, t)] for t in table}
    base = got["versatile"]
    fav = BIG_FAVORED[mid]
    bad = big_ok(got, mid, party)
    lines.append(
      f"  {world['monsters'][mid]['name']}（{party} 人 Lv{level}、目標 {BIG_GOALS[mid]:.1f}%、得意 {table[fav]['name']}）: "
      + "・".join(
        f"{table[t]['name']} {r:.1%}" + ("" if t == "versatile" else f"（{r / base:.2f}）" if base else "")
        for t, r in got.items()
      )
      + ("" if not bad else " ← " + "、".join(bad))
    )
  return lines


def _big_job(job: tuple) -> tuple:
  world, name, trait, n, level = job
  return (name, trait), big_rate(world, name, trait, n, level)


def run(jobs: list, fn, workers: int) -> dict:
  if workers <= 1:
    return dict(map(fn, jobs))
  with ProcessPoolExecutor(max_workers=workers) as pool:
    return dict(pool.map(fn, jobs))


def road_report(world: dict, n: int, workers: int) -> list[str]:
  """道中の表（能力 × 1.2 の効き目・特性の強さ・自在の残り HP）。"""
  w = probe_world(world)
  traits = [t for t in world["season"]["hero_traits"]]
  names = [NONE, *(f"x_{k}" for k in W.HERO_STATS), *traits]
  left = run([(w, t, lv, n) for t in names for lv in ROAD_LEVELS], _road_job, workers)

  def gain(t: str) -> float:
    return sum(left[(t, lv)] - left[(NONE, lv)] for lv in ROAD_LEVELS)

  atk = gain("x_atk")
  lines = [
    f"道中（同じ Lv の道の物の怪、丸薬なし、Lv{'・'.join(map(str, ROAD_LEVELS))} の残り HP の伸びの合計。{n} 回ずつ）"
  ]
  lines.append(
    "  能力 × 1.2 の効き目（攻撃 ＝ 1）: "
    + "・".join(f"{STAT_NAMES[k]} {gain(f'x_{k}') / atk:.2f}" for k in W.HERO_STATS)
  )
  table = world["season"]["hero_traits"]
  if "strong" in traits:  # 特性の強さは、怪力（攻撃 × 1.2）を 1 とする
    ref = gain("strong")
    lines.append(
      f"  特性の強さ（{table['strong']['name']} ＝ 1）: "
      + "・".join(f"{table[t]['name']} {gain(t) / ref:.2f}" for t in traits)
    )
  if "versatile" in traits:
    lines.append("  自在の残り HP: " + "・".join(f"Lv{lv} {left[('versatile', lv)]:.1%}" for lv in ROAD_LEVELS))
  return lines


def form_report(world: dict, n: int, workers: int) -> list[str]:
  """道の物の怪の形ごとの残り HP の表（自在のもののふ。#453 で合わせた基準）。"""
  w = probe_world(world)
  forms = W.road_forms(world["season"])
  left = run([(w, f, lv, n) for f in forms for lv in FORM_LEVELS], _form_job, workers)
  count = {f: 0 for f in forms}
  for m in world["monsters"].values():
    if W.on_road(m):
      count[m.get("form", "standard")] += 1
  lines = [f"道の物の怪の形（自在のもののふと同じ Lv で 1 対 1、丸薬なし、残り HP。{n} 回ずつ）"]
  for f, info in forms.items():
    lines.append(
      f"  {info['name']}（{count[f]} 体）: " + "・".join(f"Lv{lv} {left[(f, lv)]:.1%}" for lv in FORM_LEVELS)
    )
  return lines


def _game_road_job(job: tuple) -> tuple:
  world, mid, n = job
  m = world["monsters"][mid]
  pers = sorted(world["season"]["personalities"])
  rate, lost = fight(world, m, "versatile", m["level"], [], 0, even_trials(n, len(pers), 1), 1, pers)
  return mid, 0.0 if lost is None else rate * (1 - lost)


def game_road_report(world: dict, n: int, workers: int) -> list[str]:
  """ゲームの道の物の怪（大物・主のほか。性質・属性込み）と、自在のもののふが同じ Lv で 1 対 1（丸薬なし）で戦ったときの、
  Lv ごとの残り HP の平均（#462）。1 体あたり n / 25 回（性格の数の倍数に切り上げる）。"""
  road = [m for m in world["monsters"].values() if not m.get("elite") and not m.get("boss")]
  left = run([(world, m["id"], max(1, n // 25)) for m in road], _game_road_job, workers)
  lines = [
    f"ゲームの道の物の怪（性質込み。自在のもののふと同じ Lv で 1 対 1、丸薬なし、残り HP。目安 {GAME_ROAD_LEFT[0]:.0%}〜{GAME_ROAD_LEFT[1]:.0%}）"
  ]
  cells = []
  for lv in GAME_ROAD_LEVELS:
    got = [left[m["id"]] for m in road if m["level"] == lv]
    if got:
      x = sum(got) / len(got)
      cells.append(f"Lv{lv} {x:.1%}" + ("" if GAME_ROAD_LEFT[0] <= x <= GAME_ROAD_LEFT[1] else "（目安の外）"))
  lines.append("  " + "・".join(cells))
  return lines


def big_report(world: dict, n: int, workers: int, names: tuple[str, ...] = tuple(BIG)) -> list[str]:
  """基準の大物・主の、特性ごとの勝率の表。"""
  table = world["season"]["hero_traits"]
  traits = list(table)
  rates = run([(world, b, t, n, None) for b in names for t in traits], _big_job, workers)
  lines = [f"基準の大物・主（丸薬 1 人 3 個、{n} 回ずつ）"]
  for b in names:
    lines.append(f"  {BIG_NAMES[b]}: " + "・".join(f"{table[t]['name']} {rates[(b, t)]:.1%}" for t in traits))
  return lines


def main() -> int:
  ap = argparse.ArgumentParser(description="能力と特性の効き目を、ゲームの戦いで測る（#440）")
  ap.add_argument(
    "--part", choices=("all", "road", "forms", "roadgame", "bigs", "big"), default="all", help="測るもの（既定: all）"
  )
  ap.add_argument("-n", type=int, default=1500, help="1 つの条件で戦う回数（既定: 1500。性格の数の倍数に切り上げる）")
  ap.add_argument("--workers", type=int, default=8, help="同時に動かすプロセスの数（既定: 8。1 なら順に）")
  a = ap.parse_args()
  if a.n < 1 or a.workers < 1:
    raise SystemExit("-n と --workers は 1 以上にしてください")
  world = W.load_world()
  lines = []
  if a.part in ("all", "road"):
    lines += road_report(world, a.n, a.workers)
  if a.part in ("all", "forms"):
    lines += form_report(world, a.n, a.workers)
  if a.part in ("all", "roadgame"):
    lines += game_road_report(world, a.n, a.workers)
  if a.part in ("all", "bigs"):
    lines += game_big_report(world, a.n, a.workers)
  if a.part in ("all", "big"):
    lines += big_report(world, a.n, a.workers)
  print("\n".join(lines))
  return 0


if __name__ == "__main__":
  sys.exit(main())
