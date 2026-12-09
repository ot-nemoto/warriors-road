"""戦いを何度も試して、勝率を出す（強さの調整に使う。ゲームの状態は変えない）。

もののふはレベルアップの伸び（特性つき）だけで作り、装備は指定したものだけを持たせる。戦いの処理はゲームと同じ（game.party_battle）。
性格は、既定（--personality all）でゲームにいる性格を入れ、何人かなら並びも含めた組み合わせを同じ回数ずつ試す（丸薬の使い方が性格で変わる。#242・#432）。
そのため -n は「性格の数 ** 人数」の倍数に切り上げる（組み合わせの数が -n より多ければ、性格の数の倍数に切り上げ、そう表示する）。--personality none は、ゲームにはない性格のないもののふ（HP 0 で丸薬を使って起き上がる）。
--party で、何人かで力を合わせて戦う（霊場の主。#72）。

使い方:
  python tools/battle_sim.py                          # 酒呑童子に、Lv15・装備なし・丸薬 3 個で、特性ごとの勝率
  python tools/battle_sim.py --level 16 --gear steel_sword,cavalry_lance
  python tools/battle_sim.py --level 10 --gear steel_sword:crit_art,steel_shield:zanshin   # 追加スキル付き（#412）
  python tools/battle_sim.py --level 20 --gear gengaku_odachi:crit_art+combo   # ★★★★ は追加スキル 2 つ（#484）
  python tools/battle_sim.py --reach                  # 特性ごとに、勝率 50% に届くレベル（とレベルごとの勝率）
  python tools/battle_sim.py --monster wild_dog --level 1 --potions 0 --hp-loss  # 勝ったときに減る HP（道の物の怪の調整）
  python tools/battle_sim.py --monster rock_golem -n 5000
  python tools/battle_sim.py --level 20 --party 3 --trait versatile   # 3 人で主と戦う（性格の組み合わせを同じ回数ずつ）
  python tools/battle_sim.py --personality none        # 性格のないもののふ（ゲームにはない。#432 より前の表はこれで測った）
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import world as W  # noqa: E402
from training import DAY as DAY  # noqa: E402
from training import even_trials, fight  # noqa: E402
from training import make_hero as make_hero


def win_rate(
  world: dict,
  monster: dict,
  trait: str,
  level: int,
  gear: list[str],
  potions: int,
  n: int,
  party: int = 1,
  personalities: list[str] | None = None,
) -> float:
  """n 回戦って、勝った割合。"""
  return fight(world, monster, trait, level, gear, potions, n, party, personalities)[0]


def gear_name(world: dict, g: str) -> str:
  """「装備の ID:スキルの ID（+ でいくつか）」を「装備の名前〔スキルの名前〕…」にする。"""
  iid, _, spec = g.partition(":")
  return world["items"][iid]["name"] + "".join(f"〔{world['skills'][x]['name']}〕" for x in spec.split("+") if x)


def reach_level(rates: dict[int, float], goal: float = 0.5) -> int | None:
  """勝率が goal に届く、いちばん低いレベル（届かなければ None）。"""
  return next((lv for lv in sorted(rates) if rates[lv] >= goal), None)


def main() -> int:
  ap = argparse.ArgumentParser(description="戦いを何度も試して、勝率を出す")
  ap.add_argument(
    "--monster",
    default="den_lord",
    help="戦う物の怪の ID（既定: 酒呑童子）",
  )
  ap.add_argument("--level", type=int, help="もののふのレベル（既定: 15）")
  ap.add_argument("--trait", help="特性の ID（既定: 全部の特性）")
  ap.add_argument(
    "--gear",
    default="",
    help="装備の ID（追加スキルは「ID:スキル」、2 つなら「ID:A+B」）を , でつなぐ（既定: 装備なし）",
  )
  ap.add_argument("--potions", type=int, help="丸薬の数（既定: 3）")
  ap.add_argument("-n", type=int, default=2000, help="戦う回数（既定: 2000）")
  ap.add_argument("--party", type=int, default=1, help="何人で力を合わせて戦うか（既定: 1）")
  ap.add_argument(
    "--personality",
    help="性格の ID か、all（ゲームにいる性格の組み合わせを同じ回数ずつ。既定）、"
    "none（性格なし。HP 0 で丸薬を使う、ゲームにはないもののふ）",
  )
  ap.add_argument("--goal", type=float, default=0.5, help="--reach の目標の勝率（既定: 0.5）")
  ap.add_argument(
    "--reach", action="store_true", help="特性ごとに、勝率 --goal（既定 50%%）に届くレベルを出す（Lv10〜最大レベル）"
  )
  ap.add_argument("--hp-loss", action="store_true", help="特性ごとに、勝率と、勝ったときに減る HP の平均を出す")
  a = ap.parse_args()
  world = W.load_world()
  a.level = 15 if a.level is None else a.level
  a.personality = "all" if a.personality is None else a.personality
  a.trait = "all" if a.trait is None else a.trait
  a.potions = 3 if a.potions is None else a.potions
  if a.monster not in world["monsters"]:
    raise SystemExit(f"物の怪 {a.monster!r} がいません")
  gear = [g for g in a.gear.split(",") if g]
  for g in gear:
    iid, _, spec = g.partition(":")
    if iid not in world["items"]:
      raise SystemExit(f"装備 {iid!r} がありません")
    item = world["items"][iid]
    extras = [x for x in spec.split("+") if x]  # 追加スキルは + でつなぐ（★★★★ は 2 つまで。#484）
    if not extras:
      continue
    n = (world.get("extra_skills") or {}).get(item["rarity"], 0)
    if n == 0:
      raise SystemExit(f"{item['name']}には、追加のスキルが付きません（鍛冶で付けられる珍しさではない）")
    if len(extras) > n:
      raise SystemExit(f"{item['name']}に付けられる追加のスキルは {n} つまでです")
    for skill in extras:
      if skill not in world["skills"]:
        raise SystemExit(f"スキル {skill!r} がありません")
      if not W.skill_fits(world["skills"][skill], item["slot"]) or skill == item.get("fixed_skill"):
        raise SystemExit(f"スキル {skill!r} は、{item['name']}に付けられません（部位が違うか、固定のスキルと同じ）")
    if len(set(extras)) < len(extras):
      raise SystemExit(f"{item['name']}に、同じ追加のスキルを 2 つ付けることはできません")
  table = world["season"]["hero_traits"]
  if a.trait != "all" and a.trait not in table:
    raise SystemExit(f"特性 {a.trait!r} がありません（{'/'.join(sorted(table))}）")
  traits = sorted(table) if a.trait == "all" else [a.trait]
  pers_all = sorted(world["season"].get("personalities") or {})
  if a.personality == "all":
    pers = pers_all
  elif a.personality == "none":
    pers = None
  elif a.personality in pers_all:
    pers = [a.personality]
  else:
    raise SystemExit(f"性格 {a.personality!r} がありません（{'/'.join(pers_all)}・all・none）")
  if a.party < 1 or not 0 < a.goal < 1:
    raise SystemExit("--party は 1 以上、--goal は 0 より大きく 1 より小さい値にしてください")
  if pers:  # 組み合わせが同じ回数ずつ出るように切り上げる（#432）
    a.n = even_trials(a.n, len(pers), a.party)
    if len(pers) ** a.party > a.n:
      print(
        f"（性格の組み合わせ {len(pers) ** a.party:,} 通りは試しきれないので、どの人にもどの性格も同じ回数ずつ入れる。"
        f"すべての組み合わせを同じ回数ずつ試すには -n {len(pers) ** a.party}）"
      )
  opt = {"party": a.party, "personalities": pers}
  monster = world["monsters"][a.monster]
  names = table
  print(
    f"{monster['name']} と戦う（装備: {'・'.join(gear_name(world, g) for g in gear) or 'なし'}、"
    f"丸薬 {a.potions} 個、{a.party} 人、性格 {a.personality}、{a.n} 回ずつ）"
  )
  if a.hp_loss:
    for t in traits:
      rate, lost = fight(world, monster, t, a.level, gear, a.potions, a.n, **opt)
      shown = "—（勝てない）" if lost is None else f"{lost:.0%}"
      print(f"  {names[t]['name']:4s} Lv{a.level}: 勝率 {rate:.1%}  勝ったときに減る HP {shown}")
    return 0
  if not a.reach:
    for t in traits:
      print(
        f"  {names[t]['name']:4s} Lv{a.level}: "
        f"勝率 {win_rate(world, monster, t, a.level, gear, a.potions, a.n, **opt):.1%}"
      )
    return 0
  levels = range(10, world["season"]["max_level"] + 1)
  print(f"  特性   {a.goal:.0%}に届くLv  " + " ".join(f"Lv{lv:<4d}" for lv in levels))
  for t in traits:
    rates = {lv: win_rate(world, monster, t, lv, gear, a.potions, a.n, **opt) for lv in levels}
    reach = reach_level(rates, a.goal)
    print(
      f"  {names[t]['name']:4s}  {('Lv' + str(reach)) if reach else '届かない':>8s}    "
      + " ".join(f"{rates[lv]:5.0%} " for lv in levels)
    )
  return 0


if __name__ == "__main__":
  sys.exit(main())
