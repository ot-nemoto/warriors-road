"""シーズン制 RPG の 1 日分の進行（もののふの状態・口入れ屋の依頼・戦闘・武具・シーズンの切り替え）。

もののふは毎日、決まった回数だけ行動する。場所は町だけで、町と町は陸路・航路でつながっている。
町の口入れ屋で依頼を受け、討伐なら依頼の道を行き来して物の怪を倒し、配達なら届け先の町へ向かう。
道を 1 行動進むごとに、道の地形に合った物の怪に出会ったり、宝箱を見つけたりする（乱数）。
物の怪は種類ごとにレベル（強さ）と性質（先手・毒・群れなど）があり、地方ごとに出る物の怪が違う。
依頼がなければ、となりの町へ旅をする。力尽きたら依頼は失敗になり、最後に寄った町で目を覚ます。
シーズンが変わると、武具（持ち物）以外は最初の状態に戻る。
乱数は「日付＋シーズン＋もののふの ID」を種にするので、同じ日に何度実行しても結果は同じ。
"""

from __future__ import annotations

import copy
import json
import math
import random
import re
from datetime import date, timedelta
from pathlib import Path

import world as W

JOURNAL_DAYS = 30


def rarity_mark(world: dict, rarity: str) -> str:
  """武具のレアリティの印。items.json の rarities の順に ★・★★・★★★…（依頼のレアリティと同じく ★ から始まる）。"""
  rarities = world["rarities"]
  return "★" * (rarities.index(rarity) + 1) if rarity in rarities else ""


# ---- シーズン -------------------------------------------------------------------------
def season_start(world: dict) -> date | None:
  """シーズン 1 の最初の日（season.json の start。書いていなければ None で、まだ試しのシーズン 0）。"""
  start = world["season"].get("start")
  return date.fromisoformat(start) if start else None


def season_of(world: dict, d: date) -> int:
  """d が何シーズン目か。start より前の日と、start がないときは、試しのシーズン 0（#383）。"""
  cfg = world["season"]
  start = season_start(world)
  if start is None or d < start:
    return 0
  months = (d.year - start.year) * 12 + d.month - start.month - (1 if d.day < start.day else 0)
  return 1 + months // cfg["months"]


def season_range(world: dict, season: int) -> tuple[date | None, date | None]:
  """シーズンの最初と最後の日（シーズン 1 の最初は start）。シーズン 0 は最初の日がなく（None）、
  最後の日は start の前の日（start がなければ None）。"""
  cfg = world["season"]
  start = season_start(world)
  if season == 0 or start is None:
    return None, (start - timedelta(days=1) if start else None)

  def shift(months: int) -> date:
    y, m = divmod(start.month - 1 + months, 12)
    return date(start.year + y, m + 1, start.day)

  return shift((season - 1) * cfg["months"]), shift(season * cfg["months"]) - timedelta(days=1)


# ---- 状態 -----------------------------------------------------------------------------
# 狩人の守りが効く、獣の性質（#412）
BEAST_TRAITS = ("armored", "regen", "swarm", "fierce", "wounded")
SPIRIT_TRAITS = ("phantom", "trick", "curse", "bind", "drain")  # 破邪流の性質（破魔の太刀・結界。#494）
WATCH_TRAITS = ("poison", "thief", "summon")  # 看破流の性質（看破の太刀・看破の眼・看破の構え・看破の御守。#494）


def level_stats(world: dict, trait_id: str | None, level: int) -> dict[str, float]:
  """レベルと特性で決まる能力（装備なし）: 伸びの表（season.json の growth）× 特性の倍率（hero_traits の mult）。
  小数のまま（#438・#446。伸びの表は整数だが、特性の倍率で小数になる。#479）。"""
  season = world["season"]
  mult = season["hero_traits"].get(trait_id, {}).get("mult", {})
  level = max(1, min(level, season["max_level"]))
  return {k: season["growth"][k][level - 1] * mult.get(k, 1) for k in W.HERO_STATS}


def hp_of(world: dict, vit: float) -> int:
  """体力から決まる最大 HP（体力 × combat.coef.hp_per_vit を四捨五入。1 より下にはならない）。"""
  return max(1, W.half_up(vit * world["season"]["combat"]["coef"]["hp_per_vit"]))


def set_max_hp(world: dict, state: dict) -> None:
  """もののふの最大 HP（装備なし）を、今のレベルと特性に合わせる（レベルアップ・読み込みのとき）。
  能力は状態に書かず、その場で作る（stats）。前の形式の base_atk などは消す（#446）。"""
  hero = state["hero"]
  hero["max_hp"] = hp_of(world, max(1.0, level_stats(world, state.get("trait"), hero["level"])["vit"]))
  for stat in ("atk", "def", "spd", "dex"):
    hero.pop(f"base_{stat}", None)


def new_hero(world: dict) -> dict:
  h = world["season"]["hero"]
  max_hp = hp_of(world, level_stats(world, None, 1)["vit"])  # 特性を付けたら、set_max_hp で合わせる
  return {
    "level": 1,
    "exp": 0,
    "max_hp": max_hp,
    "hp": max_hp,
    "gold": h["gold"],
    "potions": h["potions"],
    "stored": 0,  # 溜めた行動力（町で休んで溜める。シーズンが変わると 0 に戻る）
  }


def stone_name(world: dict, area: str) -> str:
  info = world["areas"].get(area, {})
  return info.get("stone") or (f"{info['name']}の原石" if info.get("name") else "原石")


def shard_name(world: dict, area: str) -> str:
  return f"{stone_name(world, area)}のかけら"


def renowned(world: dict, state: dict, town: str) -> bool:
  """その町の人望が first_call 以上か（大物・主の依頼を、その日のうちで先に選べる。#404）。"""
  return (state.get("renown") or {}).get(town, 0) >= world["season"]["renown"]["first_call"]


def stay_over(world: dict, state: dict, d: date) -> bool:
  """今いる町に着いた日から stay_days_max 日たったか（着いた日を 0 日目として数える。数え始めていなければ False。#231）。"""
  stay, limit = state.get("stay"), world["season"].get("stay_days_max")
  try:
    since = date.fromisoformat(stay["since"]) if stay.get("town") == state["place"] else None
  except (AttributeError, KeyError, TypeError, ValueError):
    since = None
  return bool(limit) and since is not None and (d - since).days >= limit


def pick_quest(world: dict, board: list, state: dict, rng: random.Random, taken=()) -> dict | None:
  """高札（board）から、もののふが選ぶ依頼（なければ None）。受付中で、まだ入っていない依頼のうち、性格の Lv の範囲に合う
  ものを、依頼の型の選び方で並べる（#427）。範囲に合う依頼がなければ、範囲より弱い依頼のうち範囲にいちばん近い Lv のもの
  （範囲より強い依頼は受けない。大物・主も、依頼の Lv（戦いでの Lv）が範囲の上限を超えれば受けない。#502）。性格がなければランダム。taken はその日に受けた依頼の ID。"""
  level, me = state["hero"]["level"], personality(world, state)
  levels = me.get("quest", {}).get("levels")
  open_ = [  # 受付中の依頼だけ（受注中のものは受けられない）
    e
    for e in board
    if e["status"] == "open"
    and e["id"] not in taken
    and state["id"] not in (e.get("members") or [])  # 何人かの依頼に、同じもののふが 2 度入らない
  ]
  entries = [e for e in open_ if suitable(e, level, quest_levels(world, e, levels))]
  if not entries and levels:
    others = [e for e in open_ if suitable(e, level, [None, levels[1]])]  # 下限だけを外して、ほかの決まりは同じ
    if others:
      near = min(level_gap(e, level, levels) for e in others)
      entries = [e for e in others if level_gap(e, level, levels) == near]
  if not entries:
    return None
  if me:  # 性格の依頼の型で並べ、同じなら高札の上のもの（ランダムはなし。#427）
    return min(entries, key=lambda e: quest_key(world, e, level, me["quest"]))
  return rng.choice(entries)


def auction_bidder(world: dict, state: dict, d: date, season: int) -> dict | None:
  """朝の糶に出るもののふの、糶で使う状態（出ないなら None）。町にいて、道の途中でなく、依頼を持たず、その日に力尽きて
  休むのでなく、同じ町に長くいて旅に出るのでないもののふが出る。シーズンが変わった最初の日のもののふは、写しを新しい
  シーズンにして（最初の町・Lv1）選ぶ（本当に切り替えるのは、そのもののふを進めるとき）。"""
  if state["last_date"] and d.isoformat() <= state["last_date"]:  # もう進めた日
    return None
  if state["season"] is None or season > state["season"]:
    state = copy.deepcopy(state)
    start_season(world, state, season)
  elif season < state["season"]:
    return None
  quest = state["quest"]
  trip_done = bool(quest) and quest.get("report") is None and quest.get("progress", 0) >= quest.get("count", 1)
  if (
    state["place"] not in world["towns"]
    or state["road"]
    or (quest is not None and not trip_done)  # 着き終えた旅は、次の行動で片付くので、依頼を持っていないのと同じ
    or state.get("fell_on") == d.isoformat()
    or stay_over(world, state, d)
  ):
    return None
  return state


def morning_auction(world: dict, guild: dict, d: date, states: dict[str, dict], order: list[str]) -> None:
  """毎朝の糶（#426）。町ごとに、糶に出るもののふ（auction_bidder）が依頼の型の選び方で 1 つずつ希望を出し、重なった依頼は
  くじで決める。何人かで受ける依頼は、残りの枠までは全員が入り、あふれたときだけ、その町の人望（renown.first_call 以上）の
  あるもののふを先に入れて、残りをくじにする（#404）。外れたもののふは、残りの依頼から選び直す（受けられる依頼がなくなるまで）。
  決まった依頼は guild["auction"] に入れ、そのもののふの番に受ける（その日だけで、保存しない）。糶に出なかったもののふは、
  その日は依頼を受けない。決まったもののふがその日に受けなかった依頼（力尽きて休んだ、など）は、受付中のまま次の朝の糶に戻る。
  order はもののふの順（くじと同じく、日付で決まる）。"""
  season = season_of(world, d)
  towns: dict[str, dict[str, dict]] = {}
  for hid in order:
    try:
      view = auction_bidder(world, states[hid], d, season)
      if view is not None:
        pick_quest(world, [], view, random.Random(0))  # 状態が壊れていて選べないもののふは、糶に出さない
    except Exception:  # noqa: BLE001  そのもののふは、自分の番で失敗として扱う（ほかのもののふの糶は続ける）
      view = None
    if view is not None:
      towns.setdefault(view["place"], {})[hid] = view
  auction: dict = {"bidders": [hid for views in towns.values() for hid in views], "won": {}, "notes": {}}
  guild["auction"] = auction
  if not towns:
    return
  refresh_guild(world, guild, d, season, sorted(towns))

  def note(hid: str, text: str) -> None:
    auction["notes"].setdefault(hid, []).append(text)

  for town, views in towns.items():
    name = world["places"][town]["name"]
    board = guild["towns"].get(town, [])
    room = {e["id"]: e.get("party", 1) - len(e.get("members") or []) for e in board if e["status"] == "open"}
    left, lost, rnd = list(views), set(), 0
    while left:
      rnd += 1
      bids: dict[str, list[str]] = {}
      for hid in left:
        rng = random.Random(f"auction-{d.isoformat()}-{hid}-{rnd}")  # 性格のないもののふの選び方
        e = pick_quest(world, [e for e in board if room.get(e["id"], 0) > 0], views[hid], rng)
        if e is not None:
          bids.setdefault(e["id"], []).append(hid)
        elif hid in lost:
          note(hid, f"{name}の糶で、くじに外れ続け、受けられる依頼がなくなった")
      left = []
      rng = random.Random(f"auction-{d.isoformat()}-{town}-{rnd}")
      for eid, hids in bids.items():
        e = next(x for x in board if x["id"] == eid)
        cap, many = room[eid], len(hids) > room[eid]
        famed = [h for h in hids if many and e.get("party", 1) > 1 and renowned(world, views[h], town)]
        rest = [h for h in hids if h not in famed]
        rng.shuffle(rest)
        winners = (famed + rest)[:cap]
        for h in winners:
          room[eid] -= 1
          auction["won"][h] = eid
          if h in famed:
            note(h, f"{name}での人望があるので、糶のくじより先に声がかかった")
          elif many:
            note(h, f"{name}の糶で、{e['name']}を {len(hids)} 人で取り合い、くじに当たった")
          elif h in lost:
            note(h, f"{name}の糶で、くじに外れ、{e['name']}にした")
          else:
            note(h, f"{name}の糶で、望みの{e['name']}に決まった")
        for h in hids:
          if h not in winners:
            lost.add(h)
            left.append(h)


def renown_counts(world: dict, state: dict) -> list[str]:
  """町ごとの人望の札（人望のある町だけ。多い順、同じなら町の順）。例:「長野: 3」（#404）。"""
  renown = state.get("renown") or {}
  towns = [t for t in world["towns"] if renown.get(t)]
  return [f"{world['places'][t]['name']}: {renown[t]}" for t in sorted(towns, key=lambda t: -renown[t])]


def stone_counts(world: dict, state: dict) -> list[str]:
  """地方ごとの原石とかけらの数の札（原石もかけらもない地方は出さない）。例:「玄岳鋼: 2個（かけら 3/10）」。
  かけらが per_stone 個以上あれば（鍛冶屋で原石にできる。#408）、「（かけら 12個）」と数だけ出す。"""
  stones, shards = state.get("stones") or {}, state.get("shards") or {}
  per = world["season"]["shards"]["per_stone"]
  out = []
  for area in sorted(set(stones) | set(shards)):
    n, k = stones.get(area, 0), shards.get(area, 0)
    if n or k:
      note = "" if not k else f"（かけら {k}/{per}）" if k < per else f"（かけら {k}個）"
      out.append(f"{stone_name(world, area)}: {n}個" + note)
  return out


def new_season_stats() -> dict:
  """今シーズンの数。kills・quests_done は合計で、kills は大物・主も含む。
  大物・主を倒した数と、討伐・配達ごとの依頼達成は別にも数える（番付。#396）。"""
  return {
    "quests_done": 0,
    "quests_failed": 0,
    "kills": 0,
    "deaths": 0,
    "rares": [],
    "elite_kills": 0,
    "boss_kills": 0,
    "hunts_done": 0,
    "delivers_done": 0,
  }


KILLED = re.compile(r"(.+?)(?:〔[^〕]*〕)?を倒した")
# 討伐の依頼の文は「〜を N体討伐」「〜を討つ」、配達は「〜へ〇〇を届ける」（quest_detail。前の形式も同じ）
HUNT_DONE = re.compile(r"^依頼達成！.*(体討伐|を討つ)）")
DELIVER_DONE = re.compile(r"^依頼達成！.*を届ける）")


def split_season_stats(world: dict, state: dict) -> None:
  """#396 より前の状態には、大物・主を倒した数と、討伐・配達ごとの依頼達成がない。今シーズンの冒険の記録と、
  まだ記録に届いていない出来事（inbox。一緒に戦った仲間の分など）から数える。記録は 30 日分（JOURNAL_DAYS）なので、
  それより前の日の分は数えられない（どちらにも入れない）。#396 の時点では、どのもののふも今シーズンの日が全部残っている。"""
  ss = state["season_stats"]
  kinds = {
    m["name"]: "elite_kills" if m.get("elite") else "boss_kills"
    for m in world["monsters"].values()
    if m.get("elite") or m.get("boss")
  }
  counts = {"elite_kills": 0, "boss_kills": 0, "hunts_done": 0, "delivers_done": 0}
  events = [
    event
    for entry in state.get("journal") or []
    if state["season"] is not None and season_of(world, date.fromisoformat(entry["date"])) == state["season"]
    for event in entry["text"].split(" / ")
  ] + list(state.get("inbox") or [])
  for event in events:
    killed = KILLED.match(event)
    if killed and killed.group(1) in kinds:
      counts[kinds[killed.group(1)]] += 1
    if HUNT_DONE.match(event):
      counts["hunts_done"] += 1
    elif DELIVER_DONE.match(event):
      counts["delivers_done"] += 1
  ss["elite_kills"] = min(counts["elite_kills"], ss["kills"])
  ss["boss_kills"] = min(counts["boss_kills"], ss["kills"] - ss["elite_kills"])
  ss["hunts_done"] = min(counts["hunts_done"], ss["quests_done"])
  ss["delivers_done"] = min(counts["delivers_done"], ss["quests_done"] - ss["hunts_done"])


def start_town(world: dict, hero_id: str, season: int | None) -> str:
  """最初の町（もののふとシーズンごとに、map.json の starts からランダムに決める）。"""
  return random.Random(f"start-{season or 0}-{hero_id}").choice(world["starts"])


def pick_trait(world: dict, hero_id: str) -> str:
  """もののふを作るときにランダムで付ける特性。もののふの ID で決まる（シーズンが変わっても同じ）。"""
  return random.Random(f"trait-{hero_id}").choice(sorted(world["season"]["hero_traits"]))


def pick_personality(world: dict, hero_id: str) -> str | None:
  """もののふを作るときにランダムで付ける性格（season.json の personalities）。もののふの ID で決まる（シーズンが変わっても同じ）。"""
  table = world["season"].get("personalities") or {}
  return random.Random(f"personality-{hero_id}").choice(sorted(table)) if table else None


def pick_style(world: dict, hero_id: str) -> str | None:
  """もののふを作るときにランダムで付ける流派（season.json の styles。#414）。もののふの ID で決まる。"""
  table = world["season"].get("styles") or {}
  return random.Random(f"style-{hero_id}").choice(sorted(table)) if table else None


def style(world: dict, state: dict) -> dict:
  """もののふの流派（season.json の styles。戦い方と、部位ごとの優先スキル。#414）。
  流派のないもののふ（シミュレーターなど）は空の dict（優先スキルなし）。"""
  return (world["season"].get("styles") or {}).get(state.get("style"), {})


def personality(world: dict, state: dict) -> dict:
  """もののふの性格（season.json の personalities）。性格のないもののふ（シミュレーターなど）は空の dict（今までの動き。
  ただし配達は、性格のないもののふも Lv を見ない。配達の Lv はいつも仮の値なので、前から Lv で外れることはなかった）。"""
  return (world["season"].get("personalities") or {}).get(state.get("personality"), {})


def stored_max(world: dict) -> int:
  """溜められる行動力の上限（stored_days 日分）。"""
  cfg = world["season"]
  return cfg.get("stored_days", 0) * cfg["actions_per_day"]


def new_state(world: dict, hero_id: str = "h1", name: str = "もののふ") -> dict:
  town = start_town(world, hero_id, None)
  state = {
    "id": hero_id,
    "name": name,
    "trait": pick_trait(world, hero_id),
    "personality": pick_personality(world, hero_id),
    "style": pick_style(world, hero_id),
    "season": None,
    "season_day": 0,
    "day": 0,
    "last_date": None,
    "hero": new_hero(world),
    "inventory": [],  # 持っている装備（1 つずつ {"id": 武具, "skills": [追加スキル, …]}。部位ごとに carry の数まで）
    "stones": {},  # 地方ごとの原石の個数
    "shards": {},  # 地方ごとの原石のかけらの個数（鍛冶屋で per_stone 個と代金を払うと原石 1 個。#401・#408）
    "renown": {},  # 町ごとの人望（社に ★ の武具を奉納するとたまる。シーズンが変わると 0。#404）
    "storage": [],  # 蔵（どの町の口入れ屋でも出し入れできる。持てる数を超えた分）
    "place": town,
    "home_town": town,
    "road": None,
    "quest": None,
    "taken": [],
    "stay": None,  # 今の町に着いた日 {"town": 町, "since": 日付}（同じ町に stay_days_max 日いたら旅に出る）
    "season_stats": new_season_stats(),
    "last": None,
    "journal": [],
    "seasons": [],
  }
  set_max_hp(world, state)  # 最大 HP は特性で変わる
  state["hero"]["hp"] = stats(world, state)["max_hp"]
  return state


def load_state(world: dict, path: Path, hero_id: str = "h1", name: str = "もののふ") -> dict:
  """状態を読む。足りない項目は補い、world/ から消えた場所・武具・依頼の参照は安全な値に戻す。
  前の形式（一本道の RPG）の状態なら、新しい形式で最初から作り直す。"""
  try:
    loaded = json.loads(path.read_text(encoding="utf-8"))
  except FileNotFoundError:
    return new_state(world, hero_id, name)
  except json.JSONDecodeError as e:
    raise SystemExit(f"{path} が JSON として読めません（マージ衝突などを確認してください）: {e}") from e
  if "season" not in loaded:  # 前の形式
    return new_state(world, loaded.get("id", hero_id), loaded.get("name", name))
  state = {**new_state(world, hero_id, name), **loaded}
  state["hero"] = {**new_hero(world), **state["hero"]}
  if state.get("trait") not in world["season"]["hero_traits"]:  # 前の形式・world/ から消えた特性は、付け直す
    state["trait"] = pick_trait(world, state["id"])
  if state.get("personality") not in (world["season"].get("personalities") or {}):  # 前の形式・消えた性格は付け直す
    state["personality"] = pick_personality(world, state["id"])
  if state.get("style") not in (world["season"].get("styles") or {}):  # 前の形式・消えた流派は付け直す（#414）
    state["style"] = pick_style(world, state["id"])
  hero = state["hero"]
  if not isinstance(hero.get("stored"), int) or isinstance(hero["stored"], bool):
    hero["stored"] = 0
  hero["stored"] = max(0, min(hero["stored"], stored_max(world)))
  state["hero"]["level"] = max(1, min(state["hero"]["level"], world["season"]["max_level"]))
  old_rate = (
    None  # 前の形式（base_atk などがある。#446 より前）の HP の割合。最大 HP の式が変わったので、割合で引き継ぐ
  )
  if any(k.startswith("base_") for k in hero) and isinstance(hero.get("max_hp"), int) and hero["max_hp"] > 0:
    old_rate = max(0.0, min(1.0, hero.get("hp", 0) / hero["max_hp"]))
  set_max_hp(world, state)  # 能力の伸び方が変わっても、今のレベルと特性に合わせる
  split = "hunts_done" not in state["season_stats"]  # #396 より前の状態
  state["season_stats"] = {**new_season_stats(), **state["season_stats"]}
  renumber_season(world, state, state["last_date"])
  if split:
    split_season_stats(world, state)
  places = world["places"]
  fallback = start_town(world, state["id"], state["season"])
  state["inventory"] = [x for x in carried(state) if x["id"] in world["items"]]
  state["storage"] = [x for x in stored(state) if x["id"] in world["items"]]
  for x in owned(
    state
  ):  # 固定と同じ・重なった・消えたスキルと、珍しさの数（extra_skills）を超えた追加スキルは外す（#484）
    extras = equipment_skills(world, {"id": x["id"], "skills": extra_list(x)})[1]
    x["skills"] = [e for e in extras if e in (world.get("skills") or {})][: extra_slots(world, x["id"])]
  state["season_stats"]["rares"] = [i for i in state["season_stats"]["rares"] if i in world["items"]]
  if state["place"] not in world["towns"]:
    state.update(place=fallback, road=None)
  if state["home_town"] not in world["towns"]:  # 開放していない町も、戻る町にはしない
    state["home_town"] = fallback
  road = state["road"]
  if road and (road.get("to") not in places or (state["place"], road["to"]) not in world["roads"]):
    state["road"] = None
  quest = state["quest"]
  if quest and not quest_ok(world, quest):
    state["quest"] = None
    if quest.get("name"):  # 黙って消さず、次に進めた日の日誌に残す
      state.setdefault("inbox", []).append(f"受けていた「{quest['name']}」は、決まりが変わったので取り下げられた")
  if state["quest"]:
    quest = state["quest"]
    renew_quest_texts(world, quest)
    rank = quest.get("rank", 0)
    if isinstance(quest.get("reward"), dict) and isinstance(rank, int) and 1 <= rank <= len(world["quest_ranks"]):
      quest["reward"]["item"] = None if quest.get("party") else world["quest_ranks"][rank - 1]["item"]
  stay = state.get("stay")
  try:  # 今の町に着いた日（壊れていたら数え直す）
    ok = isinstance(stay, dict) and stay.get("town") == state["place"] and bool(date.fromisoformat(stay["since"]))
  except (KeyError, TypeError, ValueError):
    ok = False
  if not ok:
    state["stay"] = None
  hp_max = stats(world, state)["max_hp"]
  if old_rate is not None:  # 倒れていた（HP 0）なら 0 のまま。そうでなければ 1 以上
    state["hero"]["hp"] = max(1, W.half_up(hp_max * old_rate)) if old_rate > 0 else 0
  state["hero"]["hp"] = min(state["hero"]["hp"], hp_max)
  return state


# 物の怪の前の名前 → 今の名前（#253）。名前を変える前に貼られた・受けられた依頼の文を直す（長い名前から順に置き換える）
OLD_NAMES = {
  "ケンタウロス": "鎌鼬",
  "溶岩スライム": "釣瓶火",
  "リザードマン": "河童",
  "吸血コウモリ": "野衾",
  "草原の大蛇": "野槌",
  "荒くれ野牛": "輪入道",
  "グリフォン": "以津真天",
  "森オオカミ": "山犬",
  "岩ゴーレム": "だいだらぼっち",
  "雪原の白熊": "鬼熊",
  "密林の大蛇": "うわばみ",
  "砂漠の盗賊": "砂狐",
  "雪男の牙": "雪女の簪",
  "大ネズミ": "鉄鼠",
  "ゴブリン": "小鬼",
  "人食い花": "人面樹",
  "霜の巨人": "霜の大入道",
  "サハギン": "七人ミサキ",
  "火トカゲ": "火鼠",
  "沼トカゲ": "大山椒魚",
  "毒ガエル": "大蝦蟇",
  "砂サソリ": "砂蠍",
  "岩トカゲ": "石蜥蜴",
  "暴れ猪": "鎧猪",
  # #421: 伝説の名前を大物・主の出番待ち（monsters.json の drafts）へ移し、道・海の枠の名前を変えた。
  # 足したのは、開放している道・航路に出ていた 3 体だけ（ほかは依頼に出ていない）。出番待ちを monsters に移すときは、
  # その名前の行を消す（残すと、依頼の文の名前が書き換わる。test_game の test_old_names_are_not_current_names が知らせる）
  "猪笹王": "鎧猪",
  "鈴鹿の鬼": "峠の鬼",
  "赤潮の主": "赤潮の怪",
  "野盗団": "野伏せり",
  "オーク": "赤鬼",
  "オーガ": "青鬼",
  "大蜘蛛": "女郎蜘蛛",
  "氷の精": "雪ん子",
  "大ダコ": "蛸入道",
  "炎の鳥": "青鷺火",
  "沼ヒル": "山蛭",
  "沼蛭": "山蛭",  # 森に住むので名前を変えた（#269）
  "泥人形": "泥田坊",
  "ヒドラ": "蛟",
  "野犬": "送り犬",
  "地竜": "落ち武者",
  "山賊": "狒々",
  "雷鳥": "雷獣",
  "大鷲": "大天狗",
  "雪男": "雪女",
  "氷狼": "雪狼",
  "海賊": "船幽霊",
}
_OLD_NAMES_RE = re.compile("|".join(re.escape(k) for k in OLD_NAMES))


def renew_quest_texts(world: dict, quest: dict) -> None:
  """依頼の名前・説明・荷物を、今の world/ の言葉に合わせる。町の決まった依頼は quests.json から作り直し、
  共通の依頼は、物の怪の前の名前（OLD_NAMES）を今の名前に置き換える。"""
  template = next(
    (q for q in world["town_quests"].get(quest.get("town"), []) if q["id"] == quest.get("template")), None
  )
  if template is not None:
    quest.update(name=template["name"], text=template.get("text", ""))
    return
  for key in ("name", "text", "cargo"):
    if isinstance(quest.get(key), str):
      quest[key] = _OLD_NAMES_RE.sub(lambda m: OLD_NAMES[m.group(0)], quest[key])


QUEST_TYPES = ("hunt", "deliver", "patrol")


def hunt_steps_ok(quest: dict) -> bool:
  """討伐の段取りが、進み（progress）と合っているか。段取りが空なのに倒し終えていない、討伐の段取りが残っているのに
  倒し終えている・残っていないのに倒し終えていない、などは壊れている（前に高札と段取りを共有していたころに壊れた依頼）。
  討伐の段取りの行動力は問わない（前の形式の「1 体 1 行動」の段取りも、そのまま 1 行動で残りを連戦する）。"""
  steps, progress, count = quest.get("steps"), quest.get("progress", 0), quest.get("count")
  if not isinstance(steps, list) or not steps or not isinstance(count, int) or not isinstance(progress, int):
    return False
  if not all(isinstance(p, list) and len(p) == 2 and isinstance(p[1], int) and p[1] > 0 for p in steps):
    return False
  hunting = any(phase == "hunt" for phase, _ in steps)
  return progress < count if hunting else progress >= count


def party_size(world: dict, monster: dict) -> int:
  """何人で受ける依頼か（大物・主は season.json の party。ほかは 1 人。#72）。"""
  party = world["season"].get("party") or {}
  if monster.get("boss"):
    return party.get("boss", 1)
  if monster.get("elite"):
    return party.get("elite", 1)
  return 1


def boss_town(world: dict, monster: dict) -> str | None:
  """主の依頼を出す町（主のいる霊場への山道がつながる、開放した町）。"""
  return W.boss_town(world["trails"], world["towns"], monster.get("boss"))


def elite_ok(world: dict, quest: dict) -> bool:
  """大物・主の討伐が、今の決まりで作られた依頼か（依頼の Lv が戦いでの Lv（battle_level）で、受けられる Lv の下限がなく、倒す数が町の依頼と同じで、
  人数・★・必要な行動力・達成報酬が今の決まり）。決まりを変える前に貼られた・受けられた依頼は捨てる
  （#297 で ★・行動力・報酬を変えた雪女の依頼、#344 で物の怪を替えた東海の大物の依頼など）。大物・主でなければ True。"""
  target = world["monsters"].get(quest.get("monster"), {})
  if not target.get("elite") and not target.get("boss"):
    return True
  if target.get("boss"):
    count, rank = 1, len(world["quest_ranks"])
    ok = quest.get("place") == target["boss"] and quest.get("report") == boss_town(world, target)
  else:
    template = next(
      (q for q in world["town_quests"].get(quest.get("town"), []) if q["id"] == quest.get("template")), None
    )
    count, rank = (template["count"], template["rank"]) if template else (None, None)
    ok = (
      template is not None
      and template["monster"] == quest.get("monster")  # 町の依頼の物の怪が替わった（#344）
      and (quest.get("report"), quest.get("place")) in world["roads"]
    )
  if not ok:
    return False
  cost = sum(n for _, n in hunt_steps(world, quest["report"], quest["place"]))
  gold = world["quest_reward"]["party_gold"]["boss" if target.get("boss") else "elite"]
  return (
    quest.get("rank") == rank
    and quest.get("cost") == cost
    and (quest.get("reward") or {}).get("gold") == gold
    and "min_level" not in quest  # 受けるかは性格の範囲で決める（#502）
    and quest.get("count") == count
    and quest.get("level") == [battle_level(world, target)] * 2
    and quest.get("party", 1) == party_size(world, target)
  )


def quest_ok(world: dict, quest: dict, steps: bool = True) -> bool:
  """依頼の参照先が今の world/ にあるか（行き先・報告先・依頼を出した町は開放した町、討伐は報告先からの道と物の怪）。
  steps が True なら、討伐の段取りが壊れていないかも確かめる。"""
  towns = set(world["towns"])
  boss = world["monsters"].get(quest.get("monster") or "", {}).get("boss") if quest.get("type") == "hunt" else None
  if quest.get("type") not in QUEST_TYPES or (quest.get("place") not in towns and not boss):
    return False
  for key in ("report", "town"):
    if quest.get(key) is not None and quest[key] not in towns:
      return False
  if quest["type"] == "hunt":  # 前の形式（段取りのない討伐）は捨てる
    target = world["monsters"].get(quest.get("monster"))
    return (
      target is not None
      and ((quest.get("report"), quest["place"]) in world["roads"] or bool(target.get("boss")))  # 主は霊場へ
      and elite_ok(world, quest)
      and (hunt_steps_ok(quest) if steps else isinstance(quest.get("steps"), list))
    )
  return True


def save_state(state: dict, path: Path) -> None:
  path.parent.mkdir(parents=True, exist_ok=True)
  path.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


# ---- 装備と能力値 ----------------------------------------------------------------------
def skill_stat(world: dict, sid: str | None) -> str | None:
  """能力のスキルなら、上げる能力の名前（vit・atk など）。ほかのスキル・スキルなしは None（#483）。"""
  sk = (world.get("skills") or {}).get(sid) if sid else None
  return sk.get("stat") if sk else None


def gear_bonus(world: dict, instance: dict) -> dict[str, float]:
  """装備 1 つの、能力のスキル（固定・追加）で上がる能力（{能力: 値}。#483）。"""
  out: dict[str, float] = {}
  for sid in all_skills(world, instance):
    stat = skill_stat(world, sid)
    if stat:
      out[stat] = out.get(stat, 0) + world["skills"][sid]["value"]
  return out


def extra_list(instance: dict) -> list[str]:
  """装備 1 つの追加スキルの一覧（状態に書いたまま）。前の形式 {"skill": スキルか None} も読む（#484）。"""
  xs = instance.get("skills")
  if isinstance(xs, list):
    return [x for x in xs if isinstance(x, str)]
  x = instance.get("skill")
  return [x] if isinstance(x, str) else []


def instances(value) -> list[dict]:
  """持ち物・蔵を、1 つずつの {"id", "skills"} の一覧にする。前の形式（{ID: 個数}、追加スキル 1 つの {"id", "skill"}）も
  読める（#484。テストでも使う）。"""
  if isinstance(value, dict):
    return [{"id": k, "skills": []} for k, n in value.items() for _ in range(n if isinstance(n, int) and n > 0 else 1)]
  if not isinstance(value, list):
    return []
  out = []
  for x in value:
    if isinstance(x, str):
      out.append({"id": x, "skills": []})
    elif isinstance(x, dict) and isinstance(x.get("id"), str):
      out.append({"id": x["id"], "skills": extra_list(x)})
  return out


def _instances_ok(xs) -> bool:
  return isinstance(xs, list) and all(
    isinstance(x, dict) and isinstance(x.get("id"), str) and isinstance(x.get("skills"), list) and "skill" not in x
    for x in xs
  )


def carried(state: dict) -> list[dict]:
  """持っている装備（前の形式なら、ここで 1 つずつの一覧に直す）。"""
  if not _instances_ok(state.get("inventory")):
    state["inventory"] = instances(state.get("inventory"))
  return state["inventory"]


def stored(state: dict) -> list[dict]:
  """蔵の装備。"""
  if not _instances_ok(state.get("storage")):
    state["storage"] = instances(state.get("storage"))
  return state["storage"]


def extra_slots(world: dict, iid: str) -> int:
  """武具 iid に付けられる追加スキルの数（items.json の extra_skills。珍しさごと。#484）。"""
  return (world.get("extra_skills") or {}).get(world["items"][iid]["rarity"], 0)


def owned(state: dict) -> list[dict]:
  """持っている装備と蔵の装備（どこにあっても自分のもの）。"""
  return carried(state) + stored(state)


def owns(state: dict, iid: str) -> bool:
  return any(x["id"] == iid for x in owned(state))


def carry_limit(world: dict, slot: str) -> int:
  """部位ごとに持てる数（season.json の carry）。"""
  return world["season"].get("carry", {}).get(slot, 99)


def equipment_skills(world: dict, instance: dict) -> tuple[str | None, list[str]]:
  """装備 1 つの固定スキルと、追加スキルの一覧（#484）。追加枠に固定スキルと同じスキルがあれば固定枠で効き、
  同じスキルが 2 つあれば 1 つだけ効く（重ねない）。"""
  fixed = world["items"][instance["id"]].get("fixed_skill")
  extras: list[str] = []
  for x in extra_list(instance):
    if x != fixed and x not in extras:
      extras.append(x)
  return fixed, extras


def all_skills(world: dict, instance: dict) -> list[str]:
  """装備 1 つで効くスキル（固定と追加）。"""
  fixed, extras = equipment_skills(world, instance)
  return ([fixed] if fixed else []) + extras


def equipment_skill_note(world: dict, instance: dict) -> str:
  """日誌と武具の表示に使う、装備ごとのスキルの札。"""
  skills = world.get("skills") or {}
  fixed_id, extra_ids = equipment_skills(world, instance)
  fixed = skills.get(fixed_id)
  # ★・★★ の固定の能力のスキル（攻撃 +1 など。#483）は「固定」を付けずに出す
  text = (f"〔{fixed['name']}〕" if fixed.get("stat") else f"〔固定 {fixed['name']}〕") if fixed else ""
  label = "追加 " if fixed else ""
  for extra in (skills.get(x) for x in extra_ids):  # 追加スキルは付けた順に並べる（★★★★ は 2 つ。#484）
    if extra:
      text += f"〔{label}{extra['name']}〕"
  return text


def gear_stat(world: dict, state: dict | None) -> str | None:
  """同じ ★ の装備を選ぶときに重んじる能力: 特性の得意（strong_stat。#244）。得意のない特性（自在）は None。
  （#499: 性格の装備の選び方（伸ばす・補う・無難）はなくした。どの性格も得意な能力で選ぶ）"""
  if not state:
    return None
  return hero_trait(world, state).get("strong_stat")


def gear_key(world: dict, item: dict, state: dict | None = None) -> tuple:
  """装備の優先順（大きいほど先）: ★ の多さ → 特性の得意な能力（gear_stat）の固定の能力のスキルか。
  （#237: ★ の多い装備を優先する。#244: 同じ ★ なら、特性で選ぶ。#483: 武具の強さは ★ の数とスキルで決める。
  #499: 値段では比べない）"""
  rank = {r: i for i, r in enumerate(world["rarities"])}
  stat = gear_stat(world, state)  # 能力の名前（vit・atk・def・spd・dex・eva・ki）
  fixed = item.get("fixed_skill")
  value = world["skills"][fixed]["value"] if stat and skill_stat(world, fixed) == stat else 0
  return (rank[item["rarity"]], value)


def instance_order(x: dict) -> tuple:
  """持ち物を見る順（ID → 追加スキル）。同じ強さなら、この順で先のものを選ぶ。"""
  return (x["id"], extra_list(x))


def worn(world: dict, state: dict) -> dict[str, dict | None]:
  """部位ごとに、ふだん着ける装備（なければ None）。★ の多いもの → 重んじる能力のスキル（gear_key）、すべて同じなら
  流派の優先スキルの付いたもの → ID の順。戦いの武器と御守は、戦いごとに選び直す（pick_gear）。"""
  best: dict[str, dict | None] = {slot: None for slot in W.SLOTS}
  best_key: dict[str, tuple] = {}
  for x in sorted(carried(state), key=instance_order):
    item = world["items"][x["id"]]
    fixed, extras = equipment_skills(world, x)
    k = (gear_key(world, item, state), -prefer_index(world, state, x), len(extras) if fixed else 0)
    if best[item["slot"]] is None or k > best_key[item["slot"]]:
      best[item["slot"]], best_key[item["slot"]] = x, k
  return best


def equipment(world: dict, state: dict) -> dict[str, str | None]:
  """部位ごとに、ふだん着ける装備の ID（なければ None。worn）。"""
  return {slot: (x["id"] if x else None) for slot, x in worn(world, state).items()}


def hero_trait(world: dict, state: dict) -> dict:
  return world["season"]["hero_traits"].get(state.get("trait"), {})


def stats(world: dict, state: dict, held: dict[str, dict | None] | None = None, gear: bool = True) -> dict:
  """能力: 伸びの表（Lv）× 特性の倍率 ＋ 装備の能力のスキル（固定・追加。#483）（小数のまま。どれも 1 より下にはならない）と、
  最大 HP（体力から。hp_of）。状態には書かず、その場で作る（#438・#446）。
  held を渡すと、その部位だけ持ち替えた能力（{"weapon": 装備か None}。戦いで武器を持ち替えたとき）。gear が False なら装備なし。"""
  out = level_stats(world, state.get("trait"), state["hero"]["level"])
  for x in (worn(world, state) | (held or {})).values() if gear else ():
    if x:
      for k, v in gear_bonus(world, x).items():
        out[k] += v
  out = {k: max(1.0, x) for k, x in out.items()}
  out["max_hp"] = hp_of(world, out["vit"])
  return out


def shown_stats(world: dict, state: dict) -> tuple[dict, dict]:
  """表示用の能力（装備込み, 装備なし）。小数を四捨五入した値。"""

  def rounded(s: dict) -> dict:
    return {k: W.half_up(x) for k, x in s.items()}

  return rounded(stats(world, state)), rounded(stats(world, state, gear=False))


def attack_element(world: dict, weapon: str | None, accessory: str | None) -> str | None:
  """武器 weapon（None は素手）と御守 accessory で攻めるときの属性。
  武器に属性がなければ、御守の属性（なければ None）。"""
  items = world["items"]
  if weapon and items[weapon].get("element"):
    return items[weapon]["element"]
  return items[accessory].get("element") if accessory else None


def element_rate(world: dict, attack: str | None, guard: str | None) -> float:
  """属性の相性の倍率。攻める属性が守る属性に強ければ strong、守る属性が攻める属性に強ければ weak、ほかは 1。"""
  elements, rates = world["elements"], world["season"]["element_rates"]
  if not attack or not guard or attack == guard or attack not in elements or guard not in elements:
    return 1.0  # 属性なし・同じ属性どうしは 1 倍
  if elements[attack]["strong"] == guard:
    return rates["strong"]
  if elements[guard]["strong"] == attack:
    return rates["weak"]
  return 1.0


def exp_need(world: dict, level: int) -> int:
  """Lv level から次の Lv に上がるのに要る経験値。steep_from の Lv から、1 Lv ごとに steep_rate 倍ずつ重ねて重くする（#149）。"""
  up = world["season"]["level_up"]
  steep = up["steep_rate"] ** max(0, level - up["steep_from"] + 1)
  return round(up["exp_base"] * level ** up["exp_power"] * steep)


def quest_level(world: dict, quest: dict) -> int | None:
  """依頼のレベル。討伐は狙う物の怪のレベル。大物・主は、戦いでの能力の Lv（物の怪の Lv ＋ level_offset。battle_level。
  大物 15・主 20）にして、通常の討伐と同じく、性格の範囲で受ける Lv が決まるようにする（#502）。
  配達は Lv を持たない（None。選ぶときも Lv を見ない。#150）。"""
  target = world["monsters"].get(quest.get("monster")) if quest.get("type") == "hunt" else None
  if not target:
    return None
  return battle_level(world, target) if target.get("elite") or target.get("boss") else target["level"]


# ---- 口入れ屋の依頼 ---------------------------------------------------------------------
def board(world: dict, town: str, d: date, season: int) -> list[dict]:
  """町 town に、日付 d に新しく出る依頼（枠をすべて埋めるとき）。"""
  return draw_quests(world, town, d, season, quests_per_day(world, town))


def draw_quests(
  world: dict, town: str, d: date, season: int, n: int, exclude: set | None = None, levels: list | None = None
) -> list[dict]:
  """町 town に、日付 d に新しく出す依頼を n 件まで作る（全員共通。日付と町で決まる）。
  枠ごとにレアリティ（★〜）を重みで選び、その町の依頼から選ぶ。その町に当たったレアリティの依頼がなければ
  1 つ下に落とす。町の依頼は高札に 1 度に 1 つだけ出て（exclude は高札に残っている町の依頼の ID）、
  足りない枠には共通の依頼（templates）が入る。
  levels（その町にいるもののふたちが受ける討伐の Lv の上限。town_levels）を渡すと、何人かで受ける大物の依頼は、
  その町に受けるもののふが人数分いるときだけ出す（#72・#297・#502）。"""
  ranks = world["quest_ranks"]
  rng = random.Random(f"board-{d.isoformat()}-{season}-{town}")

  def ready(q: dict) -> bool:  # 大物の依頼を受けられるもののふが、人数分いるか
    target = world["monsters"].get(q.get("monster") or "", {})
    if levels is None or q["type"] != "hunt" or not target.get("elite"):
      return True
    return sum(reach >= battle_level(world, target) for reach in levels) >= party_size(world, target)

  own = [q for q in world["town_quests"].get(town, []) if q["id"] not in (exclude or set()) and ready(q)]
  quests = []
  for i in range(n):
    rank = rng.choices(range(1, len(ranks) + 1), [r["weight"] for r in ranks])[0]
    while True:
      mine = [q for q in own if q["rank"] == rank]
      common = [
        t for t in world["quests"] if rank <= computed_max(world, t)
      ]  # 区切りの数 + 1（★★★）までのどの ★ にもなれる
      if mine or common or rank == 1:
        break
      rank -= 1
    if mine and (not common or rng.random() < 0.8):  # 町の依頼を優先する
      q = rng.choice(mine)
      own.remove(q)
      quest = make_town_quest(world, q, town, d)
    else:
      quest = make_quest(world, rng.choices(common, [t["weight"] for t in common])[0], town, d, rng, rank)
    if quest:
      quest["id"] = f"{d.isoformat()}-{town}-{i}"
      quests.append(quest)
  return quests


def quests_per_day(world: dict, town: str) -> int:
  """町の口入れ屋の規模（高札の依頼の枠の数。map.json の quests_per_day。どの町にも書く）。"""
  return world["places"][town]["quests_per_day"]


# ---- 口入れ屋の高札（全員で共有。.state/guild.json に保存して、日をまたいで持ち越す）----------------------
# 高札の依頼は、町ごとの枠（quests_per_day）に貼られ、次のどれかの状態になる:
#   open（受付中）: 誰でも受けられる。誰も受けないまま quest_open_days 日たつと、新しい依頼に入れ替わる
#   held（受注中）: もののふが受けて、こなしている（ほかのもののふは受けられない。期限はない）
#   done（達成）/ failed（失敗）: 翌日の朝、達成なら新しい依頼に入れ替わり、失敗なら同じ依頼が受付中に戻る
GUILD_FIELDS = ("posted", "status", "holder", "returned", "members", "arrived", "gather_until")
# 何人かで受ける依頼（party。#72）は、受けたもののふを members、狩り場（霊場）に着いたもののふを arrived に入れる。
# 人数がそろうまでは open（受付中）のまま。最初の 1 人が受けた日から gather_days 日（gather_until まで）に、全員が狩り場に
# そろって戦えなければ流れる（受注中でも。仲間の 1 人が進められなくなったときに、ほかの仲間が待ち続けないように）。
# そろったら held。物の怪を倒したら done、全員が倒れたら failed（翌朝、受付中に戻る）。


def new_guild() -> dict:
  return {"season": None, "towns": {}, "refreshed": {}}


def quest_reach(world: dict, state: dict) -> int:
  """もののふが受ける討伐の Lv の上限（Lv ＋ 性格の範囲の上限。性格がなければ Lv ＋ 3。suitable と同じ）。"""
  levels = personality(world, state).get("quest", {}).get("levels")
  return state["hero"]["level"] + (levels[1] if levels else 3)


def town_levels(world: dict, states) -> dict[str, list[int]]:
  """町ごとの、その町にいるもののふが受ける討伐の Lv の上限（quest_reach。大物の依頼を高札に出すかの抽選に使う。#297・#502）。
  道の途中のもののふ（road がある）は、どの町にもいないとして数えない。別の依頼を受けているもののふは数える。"""
  levels: dict[str, list[int]] = {}
  for st in states:
    if not st.get("road") and isinstance(st.get("place"), str):
      levels.setdefault(st["place"], []).append(quest_reach(world, st))
  return {town: sorted(lvs) for town, lvs in sorted(levels.items())}


def last_open_day(world: dict, entry: dict) -> date:
  """受付中の依頼を受けられる最後の日（貼られた日から quest_open_days 日）。"""
  return date.fromisoformat(entry["posted"]) + timedelta(days=world["season"]["quest_open_days"] - 1)


def renumber_season(world: dict, data: dict, last: str | None) -> None:
  """シーズンの始まり（season.json の start）を後ろにずらしたとき、状態や高札の season が、最後に進めた日 last の
  シーズンより大きければ、その番号に数え直す（進みはそのまま。シーズン 1 を試しのシーズン 0 にしたとき。#383）。
  数え直すのは今の season だけで、終えたシーズンの記録（seasons）は直さない。シーズン 1 を終える前（記録がシーズン 0
  までしかない）に start を後ろにずらす場合だけを考えている。start を前（過去の日）にずらしたときも、数え直さない
  （次に進めた日に、ふつうの切り替えでシーズンが変わる）ので、start は次に進める日より後の日にする。"""
  if data.get("season") is not None and last:
    data["season"] = min(data["season"], season_of(world, date.fromisoformat(last)))


def refresh_guild(world: dict, guild: dict, d: date, season: int, towns: list[str] | None = None) -> None:
  """日付 d の朝の高札にする（towns を省くと全部の町。町ごとに、その日の最初の 1 回だけ）。
  達成された依頼と、受付が終わった依頼をはがし、失敗した依頼は受付中に戻して、空いた枠に新しい依頼を貼る。
  シーズンが変わったら全部貼り直す。高札より前の日（遅れているもののふがさかのぼって進めるとき）は貼り替えない
  （同じ依頼の ID が二重にできたり、今の高札が消えたりしないように）。"""
  if guild.get("season") is not None and season < guild["season"]:
    return
  if guild.get("season") != season:
    guild.update(season=season, towns={}, refreshed={}, elite_kills={}, awake=[])
  boards, refreshed = guild.setdefault("towns", {}), guild.setdefault("refreshed", {})
  for town in [t for t in boards if t not in world["towns"]]:
    del boards[town]
    refreshed.pop(town, None)
  for town in towns or world["towns"]:
    if refreshed.get(town, "") >= d.isoformat():
      continue
    kept = []
    for e in boards.get(town, []):
      if e.get("status") == "failed":
        e.update(status="open", holder=None, posted=d.isoformat(), returned=True)
        if e.get("party", 1) > 1:
          e.update(members=[], arrived=[], gather_until=None)
        if quest_ok(world, e, steps=False):  # 受付に戻すときは、段取り・行動力・報酬を最初の状態に作り直す
          finish_quest(world, e, e["town"])
      # 高札の段取りは見ない（受けるときに作り直す。受注中の進みはもののふの状態のほう）
      if e.get("status") not in ("open", "held") or not quest_ok(world, e, steps=False):
        continue  # 達成された依頼（と、world/ から消えた依頼）ははがす
      if e.get("gather_until") and e["status"] in ("open", "held") and date.fromisoformat(e["gather_until"]) < d:
        continue  # 期限までに全員がそろって戦えなかったので流れた（受けていたもののふは、自分の番で引き返す）
      if e["status"] == "open" and not e.get("members") and last_open_day(world, e) < d:
        continue  # 誰も受けないまま受付が終わった
      renew_quest_texts(world, e)  # 物の怪の名前が変わったら、文も合わせる
      if e["status"] == "open":  # 物の怪のレベルが変わったら、依頼のレベルも合わせる（大物・主は battle_level）
        lv = quest_level(world, e)
        e["level"] = [lv, lv] if lv is not None else None
      kept.append(e)
    exclude = {e["template"] for e in kept}
    slots = max(0, quests_per_day(world, town) - sum(not str(e["template"]).startswith("boss-") for e in kept))
    levels = guild.get("levels")  # 町ごとの、その町にいるもののふが受ける討伐の Lv の上限（ないときは人数を問わない）
    new = draw_quests(world, town, d, season, slots, exclude, None if levels is None else levels.get(town, []))
    for mid in guild.get("awake") or []:  # 目覚めた主の依頼（高札の枠とは別に貼る）
      target = world["monsters"].get(mid, {})
      if f"boss-{mid}" not in exclude and boss_town(world, target) == town:
        boss = make_boss_quest(world, mid, d)
        if boss:
          new.append(boss)
    for i, q in enumerate(new):
      if not str(q["template"]).startswith("boss-"):
        q["id"] = f"{d.isoformat()}-{town}-{i}"
      q.update(posted=d.isoformat(), status="open", holder=None, returned=False)
      if q.get("party", 1) > 1:
        q.update(members=[], arrived=[], gather_until=None)
    boards[town] = kept + new
    refreshed[town] = d.isoformat()


def guild_entry(guild: dict, quest: dict) -> dict | None:
  """もののふが持っている依頼の、高札の上の依頼。"""
  return next((e for e in guild.get("towns", {}).get(quest.get("town"), []) if e["id"] == quest.get("id")), None)


def release_orphans(guild: dict, states: dict[str, dict], keep: set | frozenset = frozenset()) -> int:
  """受注中なのに、受けたもののふがもうその依頼を持っていない（引退した・状態が戻ったなど）依頼を失敗にする
  （翌日、受付中に戻る）。states はもののふの ID → 状態。keep のもののふ（状態を読めなかったなど）の依頼はそのまま。
  戻した件数を返す。"""
  n = 0
  for entries in guild.get("towns", {}).values():
    for e in entries:
      if e.get("party", 1) > 1:  # 何人かの依頼: いなくなったもののふだけを外す（人数が欠けたら受付中に戻す）
        if e["status"] not in ("open", "held"):
          continue
        mine = [
          h
          for h in e.get("members") or []
          if h in keep or ((states.get(h) or {}).get("quest") or {}).get("id") == e["id"]
        ]
        if mine != (e.get("members") or []):
          n += len(e["members"]) - len(mine)
          e["members"] = mine
          e["arrived"] = [h for h in e.get("arrived") or [] if h in mine]
          e["status"] = "open"
          if not mine:
            e["gather_until"] = None
        continue
      state = states.get(e.get("holder"))
      if (
        e["status"] == "held"
        and e.get("holder") not in keep
        and (state is None or (state.get("quest") or {}).get("id") != e["id"])
      ):
        e["status"] = "failed"
        n += 1
  return n


HUNT_TRIP = 1  # 討伐の狩り場までの行動回数（狩り場は町の近く。道の長さによらず 1。#297）


def hunt_steps(world: dict, town: str, to: str) -> list[list]:
  """討伐の段取り: 行き（狩り場まで）→ 討伐（何体いても 1 行動で連戦）→ 帰り。[[段取り, 残りの行動力], ...]。
  町の近くの狩り場（通常の討伐・大物）へは行き帰り 1 行動ずつ。霊場（主）へは、山道の行動回数そのまま行き帰りする。"""
  if (town, to) in world["roads"]:
    trip = HUNT_TRIP
  else:
    trip = next(r["distance"] for r in world["trails"] if {r["from"], r["to"]} == {town, to})
  return [["go", trip], ["hunt", 1], ["back", trip]]


def finish_quest(world: dict, quest: dict, town: str) -> dict:
  """必要な行動力と、報酬（1 行動あたりの報酬 × 必要な行動力 × レアリティの倍率）をつける（期限はない）。
  討伐も配達も、行動力が同じなら報酬も同じ（討伐は別に、1 体ごとの戦闘の経験値とお金が入る）。
  何人かで受ける大物・主の達成報酬のお金は、★や行動力によらない決まった額（quests.json の reward の party_gold。#297）。"""
  lvl, rank = quest_level(world, quest), quest["rank"]
  base, cfg = world["quest_reward"], world["quest_ranks"][rank - 1]
  if quest["type"] == "hunt":
    quest["steps"] = hunt_steps(world, town, quest["place"])
    target = world["monsters"].get(quest["monster"], {})
    if target.get("elite") or target.get("boss"):  # 大物・主は、何人かで受ける（受ける Lv は性格の範囲で決まる。#502）
      quest["party"] = party_size(world, target)
    quest["away"] = 0  # 町から何行動ぶん離れているか（地図に描く位置）
    cost = sum(n for _, n in quest["steps"])
  else:
    cost = world["dist"][town][quest["place"]]
  gold = round(base["gold"] * cost * cfg["reward"] * (base.get("deliver_rate", 1) if quest["type"] == "deliver" else 1))
  if quest.get("party"):
    gold = base["party_gold"]["boss" if target.get("boss") else "elite"]
  quest.update(
    town=town,
    progress=0,
    level=[lvl, lvl] if lvl is not None else None,
    deadline=None,
    cost=cost,
    reward={
      "exp": round(base["exp"] * cost * cfg["reward"]),
      "gold": gold,
      "item": None if quest.get("party") else cfg["item"],
    },
  )
  return quest


def make_town_quest(world: dict, q: dict, town: str, d: date) -> dict:
  """町の依頼（quests.json の towns）から、高札に出す依頼を作る。"""
  if q["type"] == "hunt":
    quest = {"type": "hunt", "place": q["to"], "report": town, "monster": q["monster"], "count": q["count"]}
  else:
    quest = {"type": "deliver", "place": q["to"], "report": q["to"], "monster": None, "count": 1}
  quest.update(template=q["id"], name=q["name"], rank=q["rank"], text=q.get("text", ""))
  return finish_quest(world, quest, town)


def elite_kills(guild: dict) -> dict[str, int]:
  """地方ごとの、大物を討った数（地方の ID → 数。高札の elite_kills。#345）。
  #345 より前の高札は地方を分けずに数えていた。数のままなら坂東の数にする（本番では、東海を開放する前で坂東の大物しか
  いなかった。開発のゲームでは #344 からの東海の大物も混じりうるが、2026-12-03 の R2 の高札には、どちらもまだ数がなかった）。"""
  kills = guild.get("elite_kills")
  if not isinstance(kills, dict):
    kills = {"bando": kills} if isinstance(kills, int) and kills > 0 else {}
    guild["elite_kills"] = kills
  return kills


def make_boss_quest(world: dict, mid: str, d: date) -> dict | None:
  """主の討伐の依頼（主が目覚めたら、霊場への山道がつながる町に出す。#72）。"""
  target = world["monsters"][mid]
  town = boss_town(world, target)
  if town is None:
    return None
  name = f"{world['places'][target['boss']]['name']}の{target['name']}"
  quest = {"type": "hunt", "place": target["boss"], "report": town, "monster": mid, "count": 1}
  quest.update(template=f"boss-{mid}", name=name, rank=len(world["quest_ranks"]), text=target.get("text", ""))
  quest = finish_quest(world, quest, town)
  quest["id"] = f"{d.isoformat()}-{town}-boss-{mid}"
  return quest


def hunt_rank(world: dict, level: int, count: int) -> int:
  """共通の討伐の ★ の数。点数 = 物の怪の Lv ×（数 + 1）を、quests.json の hunt_ranks の区切りと比べる
  （[15, 40] なら 15 以下は ★、40 以下は ★★、それより上は ★★★）。"""
  score = level * (count + 1)
  return 1 + sum(1 for limit in world["hunt_ranks"] if score > limit)


def rank_hunt(world: dict, t: dict, town: str, rank: int, rng: random.Random) -> dict | None:
  """★ が rank になる共通の討伐（町から出る道の 1 本で、その道に出る物の怪を数体）。道を均等に選び、
  その道で rank になる物の怪の Lv を均等に選び、同じ Lv の中は道の重み（地方と地形の割合）で物の怪を選び、数は rank になるものから均等に選ぶ。
  どの道でも作れなければ、★ を 1 つずつ下げて探し、それでもなければ上げて探す（どの ★ でも作れなければ None）。"""
  low, high = t["count"]
  top = len(world["hunt_ranks"]) + 1
  for r in [*range(rank, 0, -1), *range(rank + 1, top + 1)]:  # ★ を下げて探し、なければ上げて探す
    combos = [
      (other, mid, w, n)
      for other in world["neighbors"][town]
      for mid, w in world["road_info"][(town, other)]["monsters"]
      for n in range(low, high + 1)
      if hunt_rank(world, world["monsters"][mid]["level"], n) == r
    ]
    if not combos:
      continue
    other = rng.choice(sorted({c[0] for c in combos}))
    here = [c for c in combos if c[0] == other]
    level = rng.choice(sorted({world["monsters"][c[1]]["level"] for c in here}))
    pool = {c[1]: c[2] for c in here if world["monsters"][c[1]]["level"] == level}
    mid = rng.choices(sorted(pool), [pool[m] for m in sorted(pool)])[0]
    count = rng.choice([c[3] for c in here if c[1] == mid])
    hs = world.get("hunts") or {}
    places = hs.get("places", {}).get(town, []) + hs.get("places", {}).get("_any", [])
    texts = hs.get("texts", [])
    name = world["monsters"][mid]["name"]
    text = ""
    if places and len(texts) >= r and texts[r - 1]:  # 町の困りごとと、★ ごとの頼み方から説明を作る
      text = rng.choice(texts[r - 1]).format(place=rng.choice(places), monster=name, count=count)
    return {
      "type": "hunt",
      "place": other,
      "report": town,
      "monster": mid,
      "count": count,
      "rank": r,
      "name": f"{name}の討伐",
      "text": text,
    }
  return None


def computed_max(world: dict, t: dict) -> int:
  """共通の依頼の、いちばん多い ★ の数（★ は計算で決める）。"""
  limits = world["hunt_ranks"] if t["type"] == "hunt" else (world.get("deliveries") or {}).get("ranks", [])
  return len(limits) + 1


def deliver_rank(world: dict, distance: int, danger: int) -> int:
  """配達の ★ の数。点数 = 距離 ×（危なさ + 1）を、quests.json の deliveries の ranks の区切りと比べる
  （[4, 8] なら 4 以下は ★、8 以下は ★★、それより上は ★★★）。"""
  score = distance * (danger + 1)
  return 1 + sum(1 for limit in world["deliveries"]["ranks"] if score > limit)


def rank_deliver(world: dict, town: str, rank: int, rng: random.Random) -> dict | None:
  """★ が rank になる配達（届け先は season.json の deliver_range 以内の町）。届け先を均等に選び、危なさは
  rank になるものから均等に選ぶ。荷物は、町の荷物とどの町でも使う荷物（_any）のうち、危なさに合うものから選ぶ。
  作れなければ ★ を 1 つずつ下げて探し、それでもなければ上げて探す（どの ★ でも作れなければ None）。"""
  cfg, dist, dv = world["season"], world["dist"][town], world["deliveries"]
  towns = [p for p in world["towns"] if p != town and dist.get(p, cfg["deliver_range"] + 1) <= cfg["deliver_range"]]
  top = len(dv["ranks"]) + 1
  for r in [*range(rank, 0, -1), *range(rank + 1, top + 1)]:  # ★ を下げて探し、なければ上げて探す
    combos = [(to, d) for to in towns for d in range(len(dv["dangers"])) if deliver_rank(world, dist[to], d) == r]
    if not combos:
      continue
    to = rng.choice(sorted({c[0] for c in combos}))
    danger = rng.choice([d for t, d in combos if t == to])
    cargo = rng.choice(dv["cargo"].get(town, [[]] * len(dv["dangers"]))[danger] + dv["cargo"]["_any"][danger])
    text = rng.choice(dv["dangers"][danger]["texts"]).format(cargo=cargo, to=world["places"][to]["name"])
    quest = {"type": "deliver", "place": to, "report": to, "monster": None, "count": 1, "rank": r}
    quest.update(danger=danger, cargo=cargo, name=f"{cargo}の配達", text=text)
    if dv["dangers"][danger]["min_level"]:
      quest["min_level"] = dv["dangers"][danger]["min_level"]  # 危ない配達は、この Lv から受けられる
    return quest
  return None


def make_quest(world: dict, t: dict, town: str, d: date, rng: random.Random, rank: int | None = None) -> dict | None:
  """共通の依頼。★ は計算で決める（rank はほしい ★）。討伐は物の怪の Lv と数、配達は距離と危なさで決まり、
  討伐は町から出る道の 1 本で、その道に出る物の怪を倒す。配達は近くの町へ、町の荷物を届ける。"""
  if t["type"] == "hunt":
    quest = rank_hunt(world, t, town, rank or 1, rng)
  else:
    quest = rank_deliver(world, town, rank or 1, rng)
  if not quest:
    return None
  quest["template"] = t["id"]
  return finish_quest(world, quest, town)


def quest_gap(quest: dict, level: int) -> int:
  """依頼の Lv ともののふの Lv の差。配達は Lv を見ない（道中の物の怪はもののふの Lv で決まり、危なさは ★ に入っている。#228）ので 0。"""
  if quest.get("type") == "deliver" or not quest.get("level"):  # Lv を持たない依頼（配達・旅）は、自分と同じ Lv
    return 0
  return quest["level"][0] - level


def suitable(quest: dict, level: int, levels: list | None = None) -> bool:
  """受けられる依頼か。levels（性格の [下, 上]。もののふの Lv との差。None は下限なし）があれば、依頼の Lv がその範囲のものだけ。
  なければ、依頼のレベルが自分のレベル＋3 を超える、強すぎる依頼だけを避ける（弱すぎる依頼も受ける）。
  配達は Lv を見ない（いつも範囲に入る）。大物・主の討伐の Lv は戦いでの Lv（quest_level。#502）。
  min_level があれば、配達も討伐も、その Lv から受ける（危なさ 2 の配達は Lv5 から。#504）。"""
  if level < quest.get("min_level", 0):
    return False
  if quest.get("type") == "deliver":  # 配達は Lv の範囲を見ない（どんな範囲でも入る）
    return True
  low, high = levels if levels else (None, 3)
  gap = quest_gap(quest, level)
  return (low is None or gap >= low) and gap <= high


def level_gap(quest: dict, level: int, levels: list) -> int:
  """依頼の Lv が、性格の範囲（levels。もののふの Lv との差 [下, 上]、下は None で下限なし）からどれだけ外れているか（範囲内は 0）。"""
  if quest.get("type") == "deliver":  # 配達はいつも範囲に入る
    return 0
  low, high = levels
  gap = quest_gap(quest, level)
  return max(0 if low is None else low - gap, gap - high, 0)


# 依頼の型の選び方（#427）。どの型も 主 ＞ 大物 を先にし、そのあと種類（kind）・Lv（level）・★（rank）の順に選ぶ。
# 値が小さいほうを先に選ぶ。Lv は依頼の Lv ともののふの Lv の差（配達は 0）で比べる
QUEST_LEVEL = {
  "high": lambda gap: (-gap,),  # Lv の高いもの
  "low": lambda gap: (gap,),  # Lv の低いもの
  "near": lambda gap: (abs(gap), -gap),  # 自分にいちばん近いもの（差が同じなら高いほう）
}
QUEST_RANK = {"many": lambda rank: -rank, "few": lambda rank: rank}  # ★の多いもの・少ないもの


def quest_big(world: dict, quest: dict) -> int:
  """主の討伐は 0、大物の討伐は 1、ほかは 2（依頼の型で、主 ＞ 大物 を先に選ぶ。#427）。"""
  target = world["monsters"].get(quest.get("monster") or "", {}) if quest.get("type") == "hunt" else {}
  return 0 if target.get("boss") else 1 if target.get("elite") else 2


def quest_key(world: dict, quest: dict, level: int, rule: dict) -> tuple:
  """依頼の型（rule。kind・level・rank）で並べるときの値。小さいほうを先に選ぶ（#427）。"""
  return (
    quest_big(world, quest),
    0 if quest.get("type") == rule["kind"] else 1,
    QUEST_LEVEL[rule["level"]](quest_gap(quest, level)),
    QUEST_RANK[rule["rank"]](quest.get("rank", 1)),
  )


def quest_levels(world: dict, quest: dict, levels: list | None) -> list | None:
  """依頼の型の Lv の範囲を、その依頼に当てはめたもの。主・大物は下限を見ない（Lv が上がっても受けられるように。
  受け始める Lv は、上限（依頼の Lv − 上限。#502）で決まる。#427）。"""
  if levels and quest_big(world, quest) < 2:
    return [None, levels[1]]
  return levels


def encounters(world: dict, monsters: list, level: int, window: list | None = None) -> list:
  """道で出会う物の怪（[ID, 重み], ...）のうち、もののふの Lv に合うもの。Lv が「もののふの Lv + encounter_levels」の範囲
  （season.json。[-3, 1] なら Lv −3〜+1）の物の怪だけにする。範囲に 1 体もいなければ、範囲にいちばん近い Lv の物の怪。
  地方と地形ごとの割合は道のまま（地方をまたぐ道は半分ずつ、地方の中は道の地形の割合。残った物の怪で、その地方・地形の重みを
  分け直す。残った物の怪のいない地方・地形は出ない）。
  window（[下, 上]）を渡すと、encounter_levels の代わりにその範囲を使う（散策の強い物の怪）。"""
  low, high = (level + d for d in (window or world["season"]["encounter_levels"]))
  lv = world["monsters"]

  def gap(mid: str) -> int:
    return max(low - lv[mid]["level"], lv[mid]["level"] - high, 0)

  near = min(gap(mid) for mid, _ in monsters)
  kept = [(mid, w) for mid, w in monsters if gap(mid) == near]

  def home(mid: str) -> tuple:  # 物の怪の住む地方（海の物の怪は海域。#347）と地形
    return lv[mid].get("area") or lv[mid].get("sea"), lv[mid]["terrain"]

  total: dict[tuple, float] = {}  # 地方・地形ごとの重み（道のまま）と、残った物の怪の重み
  left: dict[tuple, float] = {}
  for mid, w in monsters:
    total[home(mid)] = total.get(home(mid), 0) + w
  for mid, w in kept:
    left[home(mid)] = left.get(home(mid), 0) + w
  return [(mid, w * total[home(mid)] / left[home(mid)]) for mid, w in kept]


def patrol(world: dict, state: dict, rng: random.Random) -> dict:
  """合う依頼がないときの旅（報酬なし）。となりの町のどれかへ向かう。"""
  to = rng.choice(world["neighbors"][state["place"]])
  return {
    "type": "patrol",
    "name": "旅",
    "template": None,
    "town": None,
    "place": to,
    "report": None,
    "monster": None,
    "count": 1,
    "progress": 0,
    "deadline": None,
    "reward": None,
    "cost": world["roads"][(state["place"], to)],
  }


def quest_detail(world: dict, quest: dict) -> str:
  places = world["places"]
  place = places[quest["place"]]["name"]
  if quest["type"] == "hunt" and places[quest["place"]]["type"] == "dungeon":
    return f"{place}の{world['monsters'][quest['monster']]['name']}を討つ"
  if quest["type"] == "hunt":
    return (
      f"{places[quest['report']]['name']}と{place}の間の道で"
      f"{world['monsters'][quest['monster']]['name']}を{quest['count']}体討伐"
    )
  if quest["type"] == "deliver":
    return f"{place}へ{quest.get('cargo', '荷物')}を届ける"
  return f"{place}へ旅をする"


def quest_text(world: dict, quest: dict) -> str:
  """依頼の表示。レアリティと名前があれば「★★ 砂狐の討伐（〜を 6 体討伐）」の形にする。"""
  detail = quest_detail(world, quest)
  if quest["type"] == "patrol":
    return detail
  rank = quest.get("rank", 1)
  marks = world["quest_ranks"]
  mark = marks[rank - 1]["mark"] if 1 <= rank <= len(marks) else ""
  return f"{mark} {quest.get('name', '依頼')}（{detail}）"


# ---- スキルの順位（#235） ---------------------------------------------------------------
def counters_monster(sk: dict | None, monster: dict) -> bool:
  counter = sk.get("counter") if sk else None
  if not counter:
    return False
  return counter.get("trait") == monster.get("trait") or (
    counter.get("element") is True and bool(monster.get("element"))
  )


def prefer_index(world: dict, state: dict, x: dict) -> int:
  """装備 x のスキルが、流派の優先スキル（prefer の部位の一覧。#414）の何番目か（0 が一番）。優先スキルでなければ 99。"""
  slot = world["items"][x["id"]]["slot"]
  prefer = style(world, state).get("prefer", {}).get(slot, [])
  _, extras = equipment_skills(world, x)
  return min((prefer.index(e) for e in extras if e in prefer), default=99)


# ---- 1 日分を進める -------------------------------------------------------------------
class Day:
  """1 日分の出来事を記録しながら進める。"""

  def __init__(
    self,
    world: dict,
    state: dict,
    today: date,
    rng: random.Random,
    guild: dict | None = None,
    others: dict | None = None,
  ):
    self.world, self.state, self.today, self.rng = world, state, today, rng
    self.cfg = world["season"]
    self.hero = state["hero"]
    self.events: list[str] = []
    self.fallen = False
    self.strolled = False
    self.reported = False  # 今日、依頼を報告したか（長くいた町から旅に出るのは、次の日の朝にする）
    self.gear: list | None = None  # 戦いの中で着けている装備（スキルを見る。戦いの外は None）
    # 踏ん張り・身代わりを今日もう使ったか（1 日 1 回。仲間の番で一緒に戦うときも数えるので、状態に残す）
    used = state.get("used_today") or {}
    same_day = used.get("date") == today.isoformat()
    self.endured = bool(same_day and used.get("endured"))
    self.decoyed = bool(same_day and used.get("decoyed"))
    self.cursed = bool(same_day and used.get("cursed"))  # 今日、祟られたか（その日の残りの戦いで攻撃が下がる。#370）
    self.on_road: str | None = (
      None  # 道の出来事の戦いか（"road"＝道を進む途中で化かしも起きる・"other"＝散策など。呼び寄せ）
    )
    self.lost_way = False  # 化かしで道に迷ったか（その行動では道が進まない）
    self.summoned = False  # 呼び寄せで仲間を呼ばれたか（勝ったあと、もう 1 体と戦う）
    self.hunting = False  # 討伐の連戦の途中か（スキルの息継ぎ）
    self.chain_kills = 0  # 討伐の連戦で、これまでに倒した数（気炎・不退の構え。#493）
    self.smithed = False  # 今日、鍛冶屋でスキルを付けたか（1 日 1 回）
    self.forged = bool(same_day and used.get("forged"))  # 今日、★★★★武具を生成したか（1 日 1 回）
    self.refined = bool(same_day and used.get("refined"))  # 今日、かけらを原石にしたか（1 日 1 回。#408）
    self.rested = False
    self.guild = guild if guild is not None else new_guild()  # 全員で共有する高札（None なら、このもののふだけの高札）
    self.others = others or {}  # ほかのもののふの状態（ID → 状態。何人かで受ける依頼で、一緒に戦う。#72）
    self.waiting = False  # 今日、仲間を待ったか（待つ日は溜めた行動力を使わない）

  def log(self, text: str) -> None:
    self.events.append(text)

  def remember(self, flag: str) -> None:
    """1 日 1 回のスキル（踏ん張り・身代わり）を使ったことを、状態に残す（同じ日に仲間の番で戦うときも使えない）。"""
    used = self.state.get("used_today") or {}
    if used.get("date") != self.today.isoformat():
      used = {"date": self.today.isoformat()}
    used[flag] = True
    self.state["used_today"] = used

  def forget(self, flag: str) -> None:
    """remember で残した今日の印を消す（勝ち鬨の御守を次の戦いで使った。#493）。"""
    used = self.state.get("used_today") or {}
    if used.get("date") == self.today.isoformat():
      used.pop(flag, None)

  @property
  def stats(self) -> dict:
    return stats(self.world, self.state)

  # 戦闘 ----------------------------------------------------------------------------
  # スキル ----------------------------------------------------------------------------
  def worn_set(self) -> list[dict]:
    """ふだん着けている装備（部位ごとに 1 つ）。"""
    return [x for x in worn(self.world, self.state).values() if x]

  def skill(self, sid: str, pool: list | None = None):
    """スキル sid が、着けている装備に付いていれば、その value（value がなければ True）。付いていなければ None。
    pool を渡すとその装備から探す。渡さなければ、戦いの中ならその戦いの装備（self.gear）、それ以外はふだんの装備。"""
    sk = self.world.get("skills", {}).get(sid)
    if not sk:
      return None
    gear = pool if pool is not None else (self.gear if self.gear is not None else self.worn_set())
    if any(x and sid in all_skills(self.world, x) for x in gear):
      return sk.get("value", True)
    return None

  def price(self, base: int) -> int:
    """店・旅籠・鍛冶屋の値段（スキルの値切りで安くなる。切り上げ）。"""
    cut = self.skill("haggle")
    return math.ceil(base * cut) if cut else base

  def pick_weapon(self, monster: dict) -> tuple[str | None, float, dict, str | None]:
    """pick_gear の、武器と御守を ID にしたもの。"""
    w, rate, s, acc = self.pick_gear(monster)
    return (w["id"] if w else None), rate, s, (acc["id"] if acc else None)

  def pick_gear(self, monster: dict) -> tuple[dict | None, float, dict, dict | None]:
    """この物の怪に、いちばん効く武器（持ち物の武器か、持たないか。持ち物は部位ごとに carry の数までなので、
    今は持ち替えはなく、外すかどうかだけ。#405）と、属性の倍率と、その武器を持ったときの能力（stats）と、
    その戦いで着ける御守。効き目は、攻撃 × 属性の倍率（弱点突きなら、その倍率）で比べる。
    武器を持たない（None）ほうが効くとき（苦手な属性の武器しかないとき）は、武器を持たずに戦う。
    攻める属性は武器の属性。武器に属性がなければ（素手も）、御守の属性（attack_element）。
    御守は、ふだんの御守（worn）のまま戦う。ただし、物の怪の弱点を突ける属性の御守か、物の怪の性質に効くスキル（対策）の
    御守を持っていれば、その戦いだけ着け替える。ふだんの御守の属性が物の怪に苦手なときは、属性のない御守に着け替えるか、外す。
    候補の中からどれにするかは、物の怪の性質に効くスキルの数（#234）→ 効き目で決める（同じなら、ふだんの御守・武器）。"""
    items = self.world["items"]
    usual = worn(self.world, self.state)
    usual_acc, usual_wpn, enemy = usual["accessory"], usual["weapon"], monster.get("element")
    mine = sorted(carried(self.state), key=instance_order)
    accessories = [usual_acc]
    for x in mine:  # 弱点を突ける属性・性質に効くスキルの御守
      if items[x["id"]]["slot"] == "accessory" and x is not usual_acc:
        if element_rate(self.world, items[x["id"]].get("element"), enemy) > 1 or self.counters(x, monster):
          accessories.append(x)
    if usual_acc and element_rate(self.world, items[usual_acc["id"]].get("element"), enemy) < 1:  # 苦手な相手
      accessories += [x for x in mine if items[x["id"]]["slot"] == "accessory" and not items[x["id"]].get("element")]
      accessories.append(None)
    best = None
    for acc in accessories:
      for w in [*(x for x in mine if items[x["id"]]["slot"] == "weapon"), None]:
        wid, aid = (w["id"] if w else None), (acc["id"] if acc else None)
        s = stats(self.world, self.state, {"weapon": w, "accessory": acc})
        rate = element_rate(self.world, attack_element(self.world, wid, aid), enemy)
        if rate > 1 and self.skill("weak_point", [w]):  # 弱点突き
          rate = self.skill("weak_point", [w])
        key = (
          self.counters(w, monster) + self.counters(acc, monster),
          s["atk"] * rate,
          acc is usual_acc,
          w is usual_wpn,
        )
        if best is None or key > best[0]:
          best = (key, w, rate, s, acc)
    return best[1], best[2], best[3], best[4]

  def counters(self, x: dict | None, monster: dict) -> int:
    """装備 x の固定・追加スキルのどちらかが、物の怪の性質・属性に効く対策なら1。"""
    if x is None:
      return 0
    skills = self.world.get("skills", {})
    return int(any(counters_monster(skills.get(sid), monster) for sid in all_skills(self.world, x)))

  def battle(self, monster: dict) -> bool:
    """勝てば True。丸薬が尽きて HP が 0 になったら False（1 人で戦う。何人かで戦うのは party_battle）。
    武器と御守は、持ち物の中からその戦いでいちばん効くものを選ぶ（苦手な属性なら外す。能力は、選んだ武器のもの）。"""
    return party_battle([self], monster)

  def win(self, monster: dict, c: dict) -> None:
    """物の怪を倒したあと（経験値・お金・スキル・毒・盗み・化かし・呼び寄せ・祟り）。c は party_battle の支度。
    何人かで戦ったときは、経験値は全員が満額、お金は物の怪のお金を人数で割った額（切り捨て。合計が物の怪のお金を超えない。#72）。"""
    hero, trait, sk = self.hero, monster.get("trait"), self.skill
    value = self.world["traits"].get(trait, {}).get("value")  # 化かし・呼び寄せの確率（#370）
    items, usual_wpn = self.world["items"], equipment(self.world, self.state)["weapon"]
    rate, weapon, accessory = c["rate"], c["weapon"], c["accessory"]
    exp = monster["exp"]
    gold = monster["gold"] // c["party"]
    if sk("keen_eye"):
      gold = W.half_up(gold * sk("keen_eye"))
    if sk("kanpa_charm") and trait in WATCH_TRAITS:  # 看破の御守（#494）
      gold = W.half_up(gold * sk("kanpa_charm"))
    hero["gold"] += gold
    ss = self.state["season_stats"]
    ss["kills"] += 1
    if monster.get("elite") or monster.get("boss"):  # 大物・主は別にも数える（番付。#396）
      ss["boss_kills" if monster.get("boss") else "elite_kills"] += 1
    note = ""
    if rate > 1:
      if weapon and items[weapon["id"]].get("element"):  # 弱点を突いたのは武器の属性
        note = f"（{items[weapon['id']]['name']}で弱点を突いた）" if weapon["id"] != usual_wpn else "（弱点を突いた）"
      elif accessory and accessory["id"] != equipment(self.world, self.state)["accessory"]:  # 着け替えた御守の属性
        note = f"（{items[accessory['id']]['name']}で弱点を突いた）"
      else:
        note = "（弱点を突いた）"
    for factor, ok in (
      (sk("study"), True),
      (sk("training"), monster.get("level", 0) > hero["level"]),
      (sk("hardship"), c["taken"] >= c["max_hp"] * 0.5),  # 受けたダメージの合計（途中の丸薬を差し引かない）
      (sk("inspiration"), c.get("killer") and c["killing_crit"]),  # とどめの一撃が会心（悟り）
    ):
      if factor and ok:
        exp *= factor
    exp = W.half_up(exp)
    self.log(f"{self.monster_name(monster)}を倒した{note} (+{exp}EXP)")
    if sk("lifesteal"):
      self.heal(sk("lifesteal"))
    if sk("breath") and hero["hp"] < c["max_hp"] * 0.3:
      self.heal(sk("breath"))
    if sk("second_wind") and self.hunting:
      self.heal(sk("second_wind"))
    if self.hunting:  # 連戦で倒した数（気炎・不退の構え。#493）
      self.chain_kills += 1
    if sk("war_cry_charm"):  # 勝ち鬨の御守: その日の次の戦いの、最初の攻撃が強くなる（仲間の番の戦いでも。#493）
      self.remember("war_cry")
    if trait == "poison" and not sk("antidote"):  # 毒: 倒したあとも HP が減る（0 にはならない）
      lost = max(1, self.stats["max_hp"] // 10)
      if sk("poison_seal"):  # 毒封じ: 減りを小さくする（#494）
        lost = W.half_up(lost * sk("poison_seal"))
      lost = min(hero["hp"] - 1, lost)
      if lost > 0:
        hero["hp"] -= lost
        self.log(f"毒で HP が {lost} 減った")
        self.use_potion()
    elif (
      trait == "trick" and self.on_road == "road" and not sk("pathfinder") and self.rng.random() < value
    ):  # 化かし（#370）
      self.lost_way = True
      self.log("化かされて、道に迷った")
    elif trait == "summon" and self.on_road and not sk("silence") and self.rng.random() < value:  # 呼び寄せ
      self.summoned = True
      self.log("倒れぎわに、仲間を呼んだ")
    elif trait == "curse" and not sk("purify") and not self.cursed:  # 祟り: その日の残りの戦いで攻撃が下がる
      self.cursed = True
      self.remember("cursed")
      self.log("祟られて、力が出なくなった")
    elif (  # 盗み: 盗む確率と銭の範囲は traits.thief（#364）
      trait == "thief"
      and not sk("anti_theft")
      and hero["gold"] > 0
      and self.rng.random() < self.world["traits"]["thief"]["value"]
    ):
      stolen = min(hero["gold"], self.rng.randint(*self.world["traits"]["thief"]["steal"]))
      hero["gold"] -= stolen
      self.log(f"逃げ際に {stolen}文盗まれた")
    self.gain_exp(exp)

  def heal(self, rate: float) -> None:
    """最大 HP の rate 回復する（最大 HP は超えない）。"""
    max_hp = self.stats["max_hp"]
    self.hero["hp"] = min(max_hp, self.hero["hp"] + max(1, int(max_hp * rate)))

  def spend_potion(self) -> None:
    """丸薬を 1 個使う（スキルの薬の節約なら、ときどき減らない）。"""
    saver = self.skill("potion_saver")
    if saver and self.rng.random() < saver:
      self.log("丸薬を節約した")
      return
    self.hero["potions"] -= 1

  def potion_heal(self) -> None:
    """丸薬 1 個ぶん回復する（最大 HP の heal_rate、スキル「気付け」（revive_art）ならその割合。最大 HP は超えない）。"""
    max_hp = self.stats["max_hp"]
    rate = self.skill("revive_art") or self.cfg["potion"]["heal_rate"]
    self.hero["hp"] = min(max_hp, self.hero["hp"] + int(max_hp * rate))

  def find_potion(self) -> None:
    """宝箱の丸薬。potion.keep 個（持てる数の上限）に満たなければ持つ。持ちきれなければ、
    HP が減っていればその場で使い（丸薬を使うときと同じ回復。持っている丸薬は減らない）、減っていなければ捨てる（#382）。"""
    hero, max_hp = self.hero, self.stats["max_hp"]
    if hero["potions"] < self.cfg["potion"]["keep"]:
      hero["potions"] += 1
      self.log("宝箱から丸薬を見つけた")
    elif hero["hp"] < max_hp:
      self.potion_heal()
      self.log(f"宝箱から丸薬を見つけた。持ちきれないので、その場で使った（HP {hero['hp']}/{max_hp}）")
    else:
      self.log("宝箱から丸薬を見つけた。持ちきれないので捨てた")

  def use_potion(self, biggest: int = 0) -> None:
    """性格の potion_below（HP の割合）を下回ったら、丸薬を 1 個使う（最大 HP の heal_rate ぶん回復。最大 HP は超えない）。
    biggest（その戦いで受けたいちばん大きな一撃）以下まで HP が減ったときも、割合より上でも使う（次の一撃で倒れないように。#433）。"""
    below, hero = personality(self.world, self.state).get("potion_below"), self.hero
    max_hp = self.stats["max_hp"]
    if (
      below is not None
      and hero["potions"]
      and 0 < hero["hp"] < max_hp
      and (hero["hp"] < max_hp * below or hero["hp"] <= biggest)
    ):
      self.spend_potion()
      self.potion_heal()
      self.log(f"丸薬を使った（HP {hero['hp']}/{max_hp}）")

  def monster_name(self, monster: dict) -> str:
    trait = self.world["traits"].get(monster.get("trait"), {})
    return f"{monster['name']}〔{trait['name']}〕" if trait else monster["name"]

  def gain_exp(self, exp: int) -> None:
    hero = self.hero
    if hero["level"] >= self.cfg["max_level"]:
      hero["exp"] = 0  # 最大レベルでは経験値をためない
      return
    hero["exp"] += exp
    while hero["level"] < self.cfg["max_level"] and hero["exp"] >= exp_need(self.world, hero["level"]):
      hero["exp"] -= exp_need(self.world, hero["level"])
      hero["level"] += 1
      set_max_hp(self.world, self.state)
      hero["hp"] = self.stats["max_hp"]
      self.log(f"レベルが上がった！ Lv.{hero['level']}")
    if hero["level"] >= self.cfg["max_level"]:
      hero["exp"] = 0

  # 武具 -------------------------------------------------------------------------
  def draw(self, table: list | None, town: str | None = None) -> str | None:
    """ドロップ表から抽選する。"""
    return self.draw_once(table, town)

  def draw_once(self, table: list | None, town: str | None = None) -> str | None:
    """ドロップ表から抽選する。珍しさが当たったら、その珍しさの武具から均等に選ぶ。
    common は、開放した地域のもの（開放した町の店で売っている品）だけ。
    レア（common 以外）は、指定した町に対応する武具（items.json の towns）だけ。
    season.json の rare_drops が false なら、レアが当たっても何も出ない（配布を止めている）。
    その町にない珍しさが当たったら、1 つ下の珍しさに落として選び直す（どの町にも rare は必ずある）。"""
    if not table:
      return None
    keys, weights = zip(*table)
    key = self.rng.choices(keys, weights)[0]
    if key == W.NONE:
      return None
    items, region = self.world["items"], self.world["region_items"]
    if not self.cfg.get("rare_drops", True) and (items[key]["rarity"] if key in items else key) != W.COMMON:
      return None  # レアの配布は止めている（season.json の rare_drops）。当たっても何も出ない

    def here(iid: str) -> bool:  # 出せる武具か（common は開放した地域のもの、レアはその町のもの）
      item = items[iid]
      return iid in region if item["rarity"] == W.COMMON else town in item.get("towns", [])

    if key in items:  # 武具の ID を直接書いたとき
      return key if here(key) else None
    rarities = self.world["rarities"]
    for rarity in reversed(rarities[rarities.index(W.COMMON) : rarities.index(key) + 1]):
      pool = sorted(i for i, it in items.items() if it["rarity"] == rarity and here(i))
      if pool:
        return self.rng.choice(pool)
      if rarity == rarities[rarities.index(W.COMMON) + 1]:
        return None  # rare もない（宝箱など、町のない抽選）なら何も出ない
    return None

  def random_item_skill(self, iid: str, instance: dict | None = None) -> str | None:
    """武具 iid に付ける追加スキル（ランダム）。固定スキルと、instance に付いているほかの追加スキルは除く（重ねない。#484）。"""
    item = self.world["items"][iid]
    taken = {item.get("fixed_skill"), *(equipment_skills(self.world, instance)[1] if instance else [])}
    pool = sorted(
      sid for sid, sk in self.world["skills"].items() if W.skill_fits(sk, item["slot"]) and sid not in taken
    )
    return self.rng.choice(pool) if pool else None

  def obtain(self, iid: str, source: str, skill: str | None = None) -> None:
    item = self.world["items"][iid]
    before = equipment(self.world, self.state)[item["slot"]]
    instance = {"id": iid, "skills": [skill] if skill else []}
    carried(self.state).append(instance)
    self.trim(item["slot"])
    mark = rarity_mark(self.world, item["rarity"])
    if item["rarity"] != "common":
      self.state["season_stats"]["rares"].append(iid)
    text = f"{source}{mark}「{item['name']}」を手に入れた"
    if equipment(self.world, self.state)[item["slot"]] == iid and before != iid:
      text += "（装備した）"
    text += equipment_skill_note(self.world, instance)
    self.log(text + ("！" if item["rarity"] != W.COMMON else ""))

  def trim(self, slot: str) -> None:
    """持ち物がその部位の持てる数（carry）を超えたら、持つ順（carry_key）の低いものを蔵に回す（#405）。
    町の外で武具を手に入れたときも、部位ごとに持てる数のまま戦う。手放すかどうかは、次に寄る町の口入れ屋で決める。"""
    items, state = self.world["items"], self.state
    mine = [x for x in carried(state) if items[x["id"]]["slot"] == slot]
    n = carry_limit(self.world, slot)
    if len(mine) <= n:
      return
    foes = self.quest_foes(state.get("quest"))
    extra = sorted(mine, key=lambda x: self.carry_key(x, foes), reverse=True)[n:]
    state["inventory"] = [x for x in carried(state) if not any(x is y for y in extra)]
    stored(state).extend(extra)

  def obtain_stones(self, town: str, count: int, source: str) -> None:
    area = self.world["places"][town].get("area") or ""
    stones = self.state.setdefault("stones", {})
    stones[area] = stones.get(area, 0) + count
    self.log(f"{source}{stone_name(self.world, area)}を {count} つ手に入れた")

  def obtain_shards(self, town: str, count: int) -> None:
    """手放した ★★・★★★ の武具を、町の地方の原石のかけらにする（#401）。原石にするのは鍛冶屋（refine。#408）。"""
    area = self.world["places"][town].get("area") or ""
    shards = self.state.setdefault("shards", {})
    shards[area] = shards.get(area, 0) + count
    self.log(f"手放した武具を打ち直し、{shard_name(self.world, area)}を {count} つ手に入れた")

  def refine(self, town: str) -> None:
    """町の鍛冶屋で、原石のかけら per_stone 個と代金（shards の price）で、原石を 1 個作る（1 日 1 回。どの町でもできる。#408）。
    かけらのいちばん多い地方から作る。旅籠 1 泊分は残し、払えなければ、かけらのまま貯めておく。"""
    cfg, shards = self.cfg["shards"], self.state.get("shards") or {}
    ready = sorted(area for area, n in shards.items() if n >= cfg["per_stone"])
    cost = self.price(cfg["price"])
    if self.refined or not ready or self.hero["gold"] < cost + self.inn_reserve():
      return
    area = max(ready, key=lambda a: shards[a])
    shards[area] -= cfg["per_stone"]
    if not shards[area]:
      del shards[area]
    stones = self.state.setdefault("stones", {})
    stones[area] = stones.get(area, 0) + 1
    self.hero["gold"] -= cost
    self.refined = True
    self.remember("refined")
    self.log(
      f"{self.world['places'][town]['name']}の鍛冶屋で{shard_name(self.world, area)}を {cfg['per_stone']} 個打ち直し、"
      f"{stone_name(self.world, area)}を 1 つ作った（-{cost}文）"
    )

  def inn_reserve(self) -> int:
    """お金を使うときに残す、旅籠 1 泊分（#408）。性格のないもののふ（シミュレーター）は旅籠に泊まらないので 0。"""
    return self.price(self.cfg["inn"]["price"]) if personality(self.world, self.state) else 0

  # 町 --------------------------------------------------------------------------------
  def visit_town(self, town: str) -> None:
    """町に着いた: 依頼の報告と買い物（HP は旅籠で休憩しないと回復しない）。"""
    state, hero = self.state, self.hero
    state["home_town"] = town
    self.mark_stay(town)
    quest = state["quest"]
    if quest and quest["type"] in ("deliver", "patrol") and quest["place"] == town:
      quest["progress"] = quest["count"]
    if quest and quest["report"] == town and quest["progress"] >= quest["count"]:
      self.report(quest)
    if not personality(self.world, state):  # 性格のないもののふだけ、町に着くと全回復する（性格があれば旅籠で休憩する）
      hero["hp"] = self.stats["max_hp"]
    # お金の優先順（#408）: 旅籠代を残す → 丸薬（buy 個まで）→ かけらを原石に → ★★★★ の生成 → 店の武具 → 鍛冶
    potions_before = hero["potions"]
    self.buy_potions()
    self.refine(town)
    self.forge_legendary(town)
    self.shop(town, potions_before)
    self.arrange(town, state["quest"])
    self.smith(town)
    self.arrange(town, state["quest"])

  def forge_legendary(self, town: str) -> None:
    """地方の名工の鍛冶屋で、原石と代金（season.json の legendary_forge。#491）を使って ★★★★ 武具を生成する（1 日 1 回）。"""
    if self.forged or self.state["place"] != town or not self.world["places"][town].get("legendary_forge"):
      return
    area = self.world["places"][town].get("area")
    stones = self.state.setdefault("stones", {})
    pool = sorted(
      iid
      for iid, item in self.world["items"].items()
      if item.get("forge_town") == town and item["rarity"] == "legendary"
    )
    need = self.cfg["legendary_forge"]["stones"]
    if len(pool) != 4 or stones.get(area, 0) < need:
      return
    cost = self.price(self.cfg["legendary_forge"]["price"])
    if self.hero["gold"] < cost + self.inn_reserve():  # 旅籠 1 泊分は残す（#408）
      return
    iid = self.rng.choice(pool)
    stones[area] -= need
    if not stones[area]:
      del stones[area]
    self.hero["gold"] -= cost
    self.forged = True
    self.remember("forged")
    stone = stone_name(self.world, area)
    self.obtain(iid, f"{self.world['places'][town]['name']}の鍛冶屋で{stone}を打ち", None)
    self.log(f"{stone}を {need} 個使った（-{cost}文）")

  def arrange(self, town: str, quest: dict | None = None) -> None:
    """町の口入れ屋で、持ち物と蔵を入れ替える（部位ごとに carry の数まで持ち、残りは蔵。#232・#234・#405）。
    持つ順は carry_key（依頼の物の怪に効く対策スキル → 依頼の物の怪の弱点を突ける属性 → 装備の強さ → 流派の優先スキル）。
    余った装備は、次の順で処分する（#405）。★ は社に奉納し（#404）、★★・★★★ は原石のかけらにする（#401）。★★★★ は処分しない。
    1. 同じ装備の重なり（追加スキルなし）の 2 つ目から
    2. 追加スキル・属性がなく、固定スキルも能力のスキルだけで、同じ部位に ★ の数が同じか上の装備があるもの（上位の装備がある）
    3. 部位ごとに、蔵の上限（storage_cap）を超えた分を、持つ順の低いものから"""
    state, items = self.state, self.world["items"]
    foes = self.quest_foes(quest)
    rank = {r: i for i, r in enumerate(self.world["rarities"])}
    keep: list[dict] = []
    store: list[dict] = []
    gone: list[dict] = []  # 処分する装備
    for slot in W.SLOTS:
      mine = sorted(
        (x for x in owned(state) if items[x["id"]]["slot"] == slot),
        key=lambda x: self.carry_key(x, foes),
        reverse=True,
      )
      kept: list[dict] = []
      for x in mine:
        if items[x["id"]]["rarity"] != "legendary" and (self.duplicate(x, kept) or self.outclassed(x, mine, rank)):
          gone.append(x)
        else:
          kept.append(x)
      n = carry_limit(self.world, slot)
      keep += kept[:n]
      spare = kept[n:]
      cap = self.cfg["storage_cap"]
      over = [x for x in spare if items[x["id"]]["rarity"] != "legendary"][cap:]  # ★★★★ は上限に数えない
      store += [x for x in spare if not any(x is y for y in over)]
      gone += over
    moved = len([x for x in store if any(x is y for y in carried(state))])
    state["inventory"], state["storage"] = keep, store
    if moved:
      self.log(f"{self.world['places'][town]['name']}の口入れ屋の蔵に、装備を {moved} つ預けた")
    offered = [x for x in gone if items[x["id"]]["rarity"] == W.COMMON]
    if offered:
      self.offer(town, offered)
    melted = [x for x in gone if items[x["id"]]["rarity"] != W.COMMON]
    if melted:
      self.log(f"{'・'.join(items[x['id']]['name'] for x in melted)}を手放した")
      self.obtain_shards(town, sum(self.cfg["shards"].get(items[x["id"]]["rarity"], 0) for x in melted))

  def duplicate(self, x: dict, kept: list[dict]) -> bool:
    """同じ装備（追加スキルなし）を、もう持つと決めているか（処分の 1。#405）。"""
    plain = lambda y: not equipment_skills(self.world, y)[1]  # noqa: E731
    return plain(x) and any(y["id"] == x["id"] and plain(y) for y in kept)

  def outclassed(self, x: dict, mine: list[dict], rank: dict) -> bool:
    """上位の装備がある（処分の 2。#405）: x に追加スキル・属性がなく、固定スキルも能力のスキル（#483）だけで、同じ部位に ★ の数が
    同じか上の装備がほかにあるか。どちらも当てはまる 2 つは、持つ順の高いほう（先に見たほう）を残す（互いを理由に両方を処分しない）。"""
    items = self.world["items"]

    def plain(y: dict) -> bool:
      fixed, extras = equipment_skills(self.world, y)
      return (
        not extras
        and not items[y["id"]].get("element")
        and (fixed is None or skill_stat(self.world, fixed) is not None)
      )

    if not plain(x):
      return False
    item = items[x["id"]]

    def better(y: dict) -> bool:
      return rank[items[y["id"]]["rarity"]] >= rank[item["rarity"]]

    before = mine[: next(i for i, y in enumerate(mine) if y is x)]
    # x より持つ順の低い plain な装備は、x を処分する理由にしない（そちらが x を理由に処分される）
    return any(better(y) for y in before) or any(better(y) for y in mine if y is not x and not plain(y))

  def offer(self, town: str, xs: list[dict]) -> None:
    """口入れ屋で手放す ★ の武具を、町の社に奉納して、その町の人望を上げる（#404・#405）。"""
    gain = self.cfg["renown"]["offer"] * len(xs)
    renown = self.state.setdefault("renown", {})
    renown[town] = renown.get(town, 0) + gain
    names = "・".join(self.world["items"][x["id"]]["name"] for x in xs)
    self.log(f"{self.world['places'][town]['name']}の社に{names}を奉納した（人望 +{gain}）")

  def carry_key(self, x: dict, foes: list[dict] | None = None) -> tuple:
    """持つ装備の順（大きいほうを先に持つ。#405）: 依頼の物の怪（foes）に効く対策スキルの割合 → 依頼の物の怪の弱点を突ける
    属性の割合（この 2 つは依頼があるときだけ）→ 装備の優先順（gear_key: ★ の多さ → 特性の得意な能力のスキル）
    → 流派の優先スキル（prefer の前のほうが先）→ 固定スキルがあれば、追加スキルの数 → ID。"""
    hit = sum(self.counters(x, m) for m in foes) / len(foes) if foes else 0.0
    element = self.world["items"][x["id"]].get("element")
    weak = (
      sum(element_rate(self.world, element, m.get("element")) > 1 for m in foes) / len(foes)
      if foes and element
      else 0.0
    )
    fixed, extras = equipment_skills(self.world, x)
    return (
      hit,
      weak,
      gear_key(self.world, self.world["items"][x["id"]], self.state),
      -prefer_index(self.world, self.state, x),
      len(extras) if fixed else 0,
      x["id"],
    )

  def quest_foes(self, quest: dict | None) -> list[dict]:
    """依頼で戦う物の怪（討伐はその物の怪、配達は通る道の物の怪）。入れ替えでスキルを選ぶのに使う（#234）。"""
    if not quest:
      return []
    monsters = self.world["monsters"]
    if quest.get("type") == "hunt":
      return [monsters[quest["monster"]]] if quest.get("monster") in monsters else []
    if quest.get("type") != "deliver" or quest.get("town") not in self.world["towns"]:
      return []
    path = [quest["town"]]
    while path[-1] != quest["place"] and len(path) <= len(self.world["towns"]):  # 最短経路（world の next）
      path.append(self.world["next"][path[-1]][quest["place"]])
    foes = []
    for a, b in zip(path, path[1:], strict=False):
      info = self.world["road_info"].get((a, b))
      foes += [monsters[mid] for mid, _ in (info or {}).get("monsters", [])]
    return foes

  def smith(self, town: str) -> None:
    """町の鍛冶屋で、装備にスキルを付ける（1 日 1 回。行動力は使わない。#233・#235・#237）。
    付ける装備の珍しさの下限は性格の skill.from、優先スキルは流派の prefer（部位ごと。#414）で決める。
    持っている装備を優先順（★ の多いもの → 重んじる能力のスキル）に見て、付け直せる追加枠（slot_to_fill）のある最初の装備に付ける。
    追加枠の数は珍しさで決まる（★★★★ は 2 つ。#484）。付けるスキルは、固定スキルとほかの追加スキルを除く同部位の候補からランダム。
    払うのは、代金を払っても旅籠 1 泊分が残るとき（#408）。"""
    cfg = personality(self.world, self.state).get("skill")
    prices, skills = self.world.get("skill_prices") or {}, self.world.get("skills") or {}
    if not cfg or self.smithed or not skills:
      return
    rarities, items = self.world["rarities"], self.world["items"]
    low = rarities.index(cfg["from"]) if cfg["from"] in rarities else len(rarities)
    able = sorted(
      (
        x
        for x in carried(self.state)  # 持っている装備だけ（蔵の装備には付けない）
        if items[x["id"]]["rarity"] in prices and rarities.index(items[x["id"]]["rarity"]) >= low
      ),
      key=lambda x: (gear_key(self.world, items[x["id"]], self.state), x["id"]),
      reverse=True,
    )
    target = next((x for x in able if self.slot_to_fill(x) is not None), None)
    if target is None:
      return
    cost = self.price(prices[items[target["id"]]["rarity"]])
    if self.hero["gold"] < cost + self.inn_reserve():
      return
    extra = self.random_item_skill(target["id"], target)
    if extra is None:
      return
    self.hero["gold"] -= cost
    self.smithed = True
    _, extras = equipment_skills(self.world, target)
    at = self.slot_to_fill(target)
    target["skills"] = extras[:at] + [extra] + extras[at + 1 :]
    star = (
      "（優先スキル）"
      if extra in style(self.world, self.state).get("prefer", {}).get(items[target["id"]]["slot"], [])
      else ""
    )
    self.log(
      f"{self.world['places'][town]['name']}の鍛冶屋で{items[target['id']]['name']}にスキルを付けた"
      f"（-{cost}文）: 〔{skills[extra]['name']}〕{star}"
    )

  def slot_to_fill(self, x: dict) -> int | None:
    """鍛冶屋で、装備 x の追加スキルを付ける枠の番号（#484）。空いている枠があればそこ。なければ、流派の優先スキルでも、
    今の依頼の物の怪に効く対策でもない追加スキルのうち、先に付けたもの。どれも付け直さなくてよければ None。"""
    _, extras = equipment_skills(self.world, x)
    n = extra_slots(self.world, x["id"])
    if len(extras) < n:
      return len(extras)
    prefer = style(self.world, self.state).get("prefer", {}).get(self.world["items"][x["id"]]["slot"], [])
    foes = self.quest_foes(self.state["quest"])
    skills = self.world.get("skills") or {}
    for i, e in enumerate(extras[:n]):
      if e not in prefer and not any(counters_monster(skills.get(e), m) for m in foes):
        return i
    return None

  def settle(self, quest: dict, status: str) -> None:
    """高札の依頼を、達成（done）か失敗（failed）にする（翌日の朝に入れ替わる・受付中に戻る）。
    何人かの依頼は、物の怪と戦った結果で決まる（party_hunt）。戦う前に 1 人が失敗したら、その人だけ外れる（枠が空く）。"""
    entry = guild_entry(self.guild, quest)
    me = self.state["id"]
    if entry and entry.get("party", 1) > 1:
      if status == "failed" and entry["status"] in ("open", "held") and me in (entry.get("members") or []):
        entry["members"].remove(me)
        entry["arrived"] = [h for h in entry.get("arrived") or [] if h != me]
        entry["status"] = "open"
        if not entry["members"]:
          entry["gather_until"] = None
      return
    if entry and entry["status"] == "held" and entry["holder"] == me:
      entry["status"] = status

  def report(self, quest: dict) -> None:
    self.reported = True
    self.settle(quest, "done")
    reward = dict(quest["reward"])
    bonus = (
      self.skill("hunter") if quest["type"] == "hunt" else self.skill("escort") if quest["type"] == "deliver" else None
    )
    if bonus:  # 手柄・荷守り: 報酬のお金が増える
      reward["gold"] = W.half_up(reward["gold"] * bonus)
    self.hero["gold"] += reward["gold"]
    self.state["season_stats"]["quests_done"] += 1
    if quest["type"] in ("hunt", "deliver"):  # 討伐・配達ごとにも数える（番付。#396）
      self.state["season_stats"]["hunts_done" if quest["type"] == "hunt" else "delivers_done"] += 1
    self.state["quest"] = None
    gain = ([f"+{reward['exp']}EXP"] if reward["exp"] else []) + [f"+{reward['gold']}文"]
    self.log(f"依頼達成！{quest_text(self.world, quest)}（{' '.join(gain)}）")
    iid = self.draw(reward.get("item"), quest["town"]) if not quest.get("party") else None
    if iid:
      self.obtain(iid, "報酬で")
    self.gain_exp(reward["exp"])

  def buy_potions(self) -> None:
    """町の店で、丸薬を buy 個になるまで買う（それより多くは買わない。旅籠 1 泊分は残す。#408）。"""
    hero, potion = self.hero, self.cfg["potion"]
    while (
      hero["potions"] < min(potion["buy"], potion["keep"])
      and hero["gold"] >= self.price(potion["price"]) + self.inn_reserve()
    ):
      hero["gold"] -= self.price(potion["price"])
      hero["potions"] += 1

  def shop(self, town: str, potions_before: int | None = None) -> None:
    """町の店で、丸薬（buy_potions）と、今より強い武具を買う（旅籠 1 泊分は残す。#408）。
    potions_before: 丸薬を先に買ったときの、買う前の数（丸薬も武具と同じ行に、買った数を残す。#382）。"""
    hero, items, bought = self.hero, self.world["items"], []
    potions_before = hero["potions"] if potions_before is None else potions_before
    self.buy_potions()
    reserve = self.inn_reserve()
    key = lambda i: gear_key(self.world, items[i], self.state)  # noqa: E731  装備を選ぶとき（worn）と同じ比べ方（★ → 能力のスキル）
    best_owned: dict[str, str | None] = {slot: None for slot in W.SLOTS}  # 蔵も含めて、部位ごとにいちばん強い品
    for x in owned(self.state):
      slot = items[x["id"]]["slot"]
      if best_owned[slot] is None or key(x["id"]) > key(best_owned[slot]):
        best_owned[slot] = x["id"]
    # 強い品から順に見る（買える中でいちばん強い品を買い、それより弱い品は買わない）
    for iid in sorted(self.world["places"][town].get("shop", []), key=key, reverse=True):
      item, cur = items[iid], best_owned[items[iid]["slot"]]
      better = cur is None or key(iid) > key(cur)  # 買い替えるのは、強いときだけ（同じ強さは買い直さない）
      # まだ持っていない属性の武器も買う（依頼の物の怪の弱点を突けるように、蔵に置いて依頼に合わせて持つ）。
      # ただし、蔵の上限（storage_cap）を超えて口入れ屋で手放すことになるときは買わない（#405）
      weapons = [x for x in owned(self.state) if items[x["id"]]["slot"] == "weapon"]
      elements = {items[x["id"]].get("element") for x in weapons}
      legendary = sum(items[x["id"]]["rarity"] == "legendary" for x in weapons)  # ★★★★ は先に持ち、蔵の上限に数えない
      room = len(weapons) - legendary - max(0, carry_limit(self.world, "weapon") - legendary) < self.cfg["storage_cap"]
      better = better or (item["slot"] == "weapon" and item.get("element") and item["element"] not in elements and room)
      if better and not owns(self.state, iid) and hero["gold"] >= self.price(item["price"]) + reserve:
        hero["gold"] -= self.price(item["price"])
        carried(self.state).append({"id": iid, "skills": []})
        best_owned[item["slot"]] = iid
        bought.append(item["name"])
    if hero["potions"] > potions_before:  # 丸薬も、装備と同じ行に買った数を残す（#382）
      bought.append(f"丸薬{hero['potions'] - potions_before}個")
    name = self.world["places"][town]["name"]
    if bought:
      self.log(f"{name}で{'と'.join(bought)}を買った")

  def mark_stay(self, town: str) -> None:
    """町にいる日を数え始める（別の町に着いたときだけ。同じ町に戻っても数え直さない）。"""
    stay = self.state.get("stay")
    try:
      ok = isinstance(stay, dict) and stay.get("town") == town and bool(date.fromisoformat(stay["since"]))
    except (KeyError, TypeError, ValueError):  # 着いた日が壊れていたら、今日から数え直す
      ok = False
    if not ok:
      self.state["stay"] = {"town": town, "since": self.today.isoformat()}

  def stayed_too_long(self, town: str) -> bool:
    """町に着いた日から stay_days_max 日たったか（着いた日を 0 日目として数える。その日は依頼を受けず、となりの町へ旅に出る。#231）。"""
    self.mark_stay(town)  # 数え始めていなければ、今日から
    return stay_over(self.world, self.state, self.today)

  def take_quest(self, town: str) -> None:
    if self.stayed_too_long(town):  # 居ついたので、依頼を受けずに旅に出る（依頼の途中なら、帰ってきた次の日の朝）
      if self.reported:  # 今日、依頼から帰ってきたばかり: 今日は残りの行動をして、旅は次の日の朝
        self.state["taken"].append(f"{self.today.isoformat()}-back")
        return
      quest = patrol(self.world, self.state, self.rng)
      self.state["taken"].append(f"{self.today.isoformat()}-patrol")
      self.log(
        f"{self.world['places'][town]['name']}に長くいたので、{self.world['places'][quest['place']]['name']}へ旅に出る"
      )
      self.state["quest"] = quest
      return
    refresh_guild(self.world, self.guild, self.today, season_of(self.world, self.today), [town])
    board, auction, name = (
      self.guild["towns"].get(town, []),
      self.guild.get("auction"),
      self.world["places"][town]["name"],
    )
    if auction is None:  # 糶をしないとき（もののふを 1 人ずつ動かすテストなど）は、早い者勝ち
      entry = pick_quest(self.world, board, self.state, self.rng, self.state["taken"])
    else:  # 依頼は毎朝の糶で決まる（#426）
      hid = self.state["id"]
      if hid not in auction["bidders"]:  # 朝の糶に出ていない（1 日の途中で帰ってきた、など）: 次の朝まで受けない
        self.state["taken"].append(f"{self.today.isoformat()}-wait")
        self.log(f"{name}の口入れ屋の糶は朝のうちに終わっていた。次の朝の糶を待つ")
        return
      for note in auction["notes"].get(hid, []):
        self.log(note)
      won = auction["won"].get(hid)
      entry = next((e for e in board if e["id"] == won and e["status"] == "open"), None)
    if entry:
      if entry.get("party", 1) > 1:  # 何人かの依頼: 枠に入る（そろったら受注中）
        entry.setdefault("members", []).append(self.state["id"])
        if not entry.get("gather_until"):
          days = self.cfg["party"]["gather_days"]
          entry["gather_until"] = (self.today + timedelta(days=days - 1)).isoformat()
        if len(entry["members"]) >= entry["party"]:
          entry["status"] = "held"
      else:
        entry.update(status="held", holder=self.state["id"])
      # 深く写す（高札の依頼と段取りの一覧を共有しない）。段取り・進み・行動力・報酬は最初の状態から作り直す
      # （前に受けたもののふが力尽きて戻ってきた依頼でも、今の world/ の道の長さで、最初の状態で受ける）
      quest = finish_quest(self.world, copy.deepcopy({k: v for k, v in entry.items() if k not in GUILD_FIELDS}), town)
      self.state["taken"].append(quest["id"])
      party = (
        f"、{quest['party']} 人で受ける依頼。{len(entry['members'])}/{quest['party']} 人"
        if quest.get("party", 1) > 1
        else ""
      )
      self.log(f"{name}の口入れ屋で依頼を受けた: {quest_text(self.world, quest)}（行動力 {quest['cost']}{party}）")
      self.arrange(town, quest)  # 依頼に合わせて、蔵の装備と入れ替える（#234）
    else:  # 受けられる依頼がない（どれも性格の範囲より強い・ほかのもののふに取られた）ので、旅に出る
      quest = patrol(self.world, self.state, self.rng)
      self.state["taken"].append(f"{self.today.isoformat()}-patrol")  # 旅もその日の 1 回に数える
      self.log(f"{name}の口入れ屋には受けられる依頼がない。{self.world['places'][quest['place']]['name']}へ旅に出る")
    self.state["quest"] = quest

  def fail_quest(self, why: str) -> None:
    quest = self.state["quest"]
    self.state["quest"] = None
    if quest and quest["type"] != "patrol":
      self.settle(quest, "failed")
      self.state["season_stats"]["quests_failed"] += 1
      self.log(f"依頼失敗（{why}）: {quest_text(self.world, quest)}")

  # 道 --------------------------------------------------------------------------------
  def event_weights(self, stroll: bool) -> dict[str, float]:
    """道・散策の出来事の重み（スキルの忍び足・宝探し・物見で変わる。減った分は「何もない」へ）。"""
    weights = dict(self.cfg["stroll_events" if stroll else "road_events"])
    before = sum(weights.values())
    if self.skill("stealth"):
      for k in ("battle", "strong_battle"):
        if k in weights:
          weights[k] *= self.skill("stealth")
    if stroll and self.skill("alert") and "strong_battle" in weights:
      weights["strong_battle"] = min(weights["strong_battle"], self.skill("alert"))
    if self.skill("treasure_hunt") and "treasure" in weights:
      weights["treasure"] *= self.skill("treasure_hunt")
    weights["nothing"] = max(0, weights.get("nothing", 0) + before - sum(weights.values()))
    return weights

  def danger_shift(self) -> int:
    """配達を運んでいる途中なら、その配達の危なさで、道で出会う物の怪の Lv を上げる量（quests.json の deliveries）。"""
    quest = self.state["quest"]
    if not quest or quest.get("type") != "deliver" or quest.get("progress", 0) >= quest.get("count", 1):
      return 0
    dangers = (self.world.get("deliveries") or {}).get("dangers", [])
    danger = quest.get("danger", 0)
    shift = dangers[danger]["shift"] if 0 <= danger < len(dangers) else 0
    return max(0, shift - (self.skill("caution") or 0)) if shift else 0  # 用心: 上がる Lv を小さくする

  def road_event(self, a: str, b: str, stroll: bool = False, can_lose_way: bool = True) -> bool:
    """道を 1 行動進んだときの出来事。力尽きたら False。
    stroll（散策）なら散策の表（stroll_events・stroll_treasure）。強い物の怪（strong_battle）は、もののふの Lv + stroll_strong_levels の物の怪。
    can_lose_way が False なら、化かしで道に迷わない（何人かで受ける依頼の行き帰り。仲間を待たせないように。#370）。"""
    info = self.world["road_info"].get((a, b)) or self.trail_info(a, b)
    kinds, weights = zip(*self.event_weights(stroll).items())
    kind = self.rng.choices(kinds, weights)[0]
    if kind in ("battle", "strong_battle"):  # 道の戦いは 1 体だけ（呼び寄せでもう 1 体と続けて戦うことはある。#370）
      level = self.hero["level"] + self.danger_shift()
      window = self.cfg["stroll_strong_levels"] if kind == "strong_battle" else None
      mids, mw = zip(*encounters(self.world, info["monsters"], level, window))
      monster = self.world["monsters"][self.rng.choices(mids, mw)[0]]
      if kind == "strong_battle" and self.skill("escape") and self.rng.random() < self.skill("escape"):  # 逃げ足
        self.log(f"{self.monster_name(monster)}から逃げた")
        return True
      gap = self.skill("clear_path")
      if gap and monster["level"] <= self.hero["level"] - gap:  # 露払い: 弱い物の怪は戦わずに追い払う
        self.log(f"{self.monster_name(monster)}を追い払った")
        return True
      # 化かしで迷うのは、道を進む途中だけ。呼び寄せは、散策の強い物の怪（Lv が高い）では起きない
      self.on_road = None if kind == "strong_battle" else ("road" if not stroll and can_lose_way else "other")
      try:
        if not self.battle(monster):
          return False
        if self.summoned:  # 呼び寄せ: 同じ物の怪がもう 1 体。HP は減ったまま続けて戦う（呼ばれた 1 体は呼ばない。#370）
          self.log(f"{self.monster_name(monster)}がもう 1 体現れた")
          self.on_road = None
          if not self.battle(monster):
            return False
      finally:
        self.on_road, self.summoned = None, False
    elif kind == "treasure":
      chances = self.cfg["stroll_treasure" if stroll else "road_treasure"]
      found = self.rng.choices(list(chances), list(chances.values()))[0]
      iid = self.draw_once([[found, 1]], a) if found in (W.COMMON, "rare") else None  # ★・★★ の武具（#405）
      if iid:
        self.obtain(iid, "宝箱から")
      elif found == "stone":
        self.obtain_stones(a, 1, "宝箱から")
      elif found == "potion":
        self.find_potion()
      else:  # 武具の配布が止まっている場合もお金
        gold = self.rng.randint(*self.cfg["treasure_gold"])  # 宝箱のお金（Lv に関係なく決まった範囲。#150）
        self.hero["gold"] += gold
        self.log(f"宝箱から{gold}文を見つけた")
    else:
      texts = [t for k in info["terrain"] for t in self.cfg.get("terrain_scenery", {}).get(k, [])]
      self.log(self.rng.choice(texts or self.cfg["scenery"]))
    return True

  def trail_info(self, a: str, b: str) -> dict:
    """霊場への山道の、道の情報（出る物の怪・地形。主の依頼で通る）。"""
    road = next(r for r in self.world["trails"] if {r["from"], r["to"]} == {a, b})
    monsters = W.road_monsters(road, self.world["places"], list(self.world["monsters"].values()))
    return {"kind": "trail", "terrain": [t for t, _ in road["terrain"]], "monsters": monsters}

  def fall(self) -> None:
    state, hero = self.state, self.hero
    state["season_stats"]["deaths"] += 1
    state.update(place=state["home_town"], road=None)
    town = self.world["places"][state["home_town"]]["name"]
    self.log(f"力尽きた… {town}で目を覚ました")
    self.fail_quest("力尽きた")
    hero["hp"] = self.stats["max_hp"]
    self.fallen = True

  # 行動 --------------------------------------------------------------------------------
  def step(self, road: dict) -> bool:
    """今の道を 1 行動ぶん進む（出来事が起き、残りが 0 なら町に着く）。力尽きたら False。"""
    state = self.state
    origin = state["place"]
    road["left"] -= 1
    state["road"] = road
    if not self.road_event(origin, road["to"]):
      return False
    if self.lost_way:  # 化かし: 道に迷って、この行動では進まない（#370）
      self.lost_way = False
      road["left"] += 1
    if road["left"] > 0:  # まだ道の途中
      return True
    state.update(place=road["to"], road=None)
    self.log(f"{self.world['places'][road['to']]['name']}に着いた")
    self.visit_town(road["to"])
    return True

  def go(self, to: str) -> bool:
    """となりの町 to への道に出て、1 行動ぶん進む。"""
    return self.step({"to": to, "left": self.world["roads"][(self.state["place"], to)]})

  def move_toward(self, target: str) -> bool:
    """target へ最短経路で 1 行動ぶん進む。"""
    if self.state["road"]:
      return self.step(self.state["road"])
    return self.go(self.world["next"][self.state["place"]][target])

  def hunt_step(self, quest: dict) -> bool:
    """討伐の依頼を 1 行動ぶん進める（行き・帰りは道の出来事。討伐は 1 行動で、残りの目的の物の怪と 1 体ずつ連戦する。
    HP は減ったまま次の物の怪へ。倒すたびに経験値・お金が入り、途中で力尽きても倒した分は残る）。"""
    if not quest.get("steps"):  # 段取りが壊れている（読み込みで捨てるので、ふつうは起きない）。止まらずに失敗にする
      self.fail_quest("段取りが壊れていた")
      return True
    phase = quest["steps"][0]
    if quest.get("party", 1) > 1 and phase[0] != "back":
      entry = guild_entry(self.guild, quest)
      if not entry or self.state["id"] not in (entry.get("members") or []) or entry["status"] not in ("open", "held"):
        self.log(f"仲間がそろわず、依頼が流れた: {quest_text(self.world, quest)}")  # 失敗にはしない
        quest["steps"] = [["back", quest["away"]]] if quest.get("away") else []
        quest["flowed"] = True  # 町に戻ったら、報告せずに依頼を終える
        if not quest["steps"]:
          self.state["quest"] = None
          return True
        phase = quest["steps"][0]
      elif phase[0] == "hunt":
        return self.party_hunt(quest, entry)
    if phase[0] == "hunt":
      left = quest["count"] - quest["progress"]
      if left > 1:
        self.log(f"{self.world['monsters'][quest['monster']]['name']}が{left}体現れた")
      self.hunting = True  # 連戦の途中（息継ぎ）
      self.chain_kills = 0
      try:
        while quest["progress"] < quest["count"]:
          if not self.battle(self.world["monsters"][quest["monster"]]):
            return False
          quest["progress"] += 1
      finally:
        self.hunting = False
        self.chain_kills = 0
      self.log(f"討伐の目標を果たした（{quest['count']}体）")
      phase[1] = 1  # 何体いても 1 行動（前の形式の段取りも、ここで終わる）
    else:
      if not self.road_event(quest["report"], quest["place"], can_lose_way=quest.get("party", 1) <= 1):
        return False
      if self.lost_way:  # 化かし: 道に迷って、この行動では進まない（#370）
        self.lost_way = False
        return True
      quest["away"] += 1 if phase[0] == "go" else -1
    phase[1] -= 1
    if phase[1] <= 0:
      quest["steps"].pop(0)
    if not quest["steps"]:  # 町に帰ってきた
      quest["away"] = 0
      self.log(f"{self.world['places'][quest['report']]['name']}に戻った")
      if quest.get("flowed"):  # 流れた依頼は、報告せずに終える（失敗にはしない）
        self.state["quest"] = None
      self.visit_town(quest["report"])
    return True

  def party_hunt(self, quest: dict, entry: dict) -> bool:
    """何人かで受ける依頼の討伐（#72）。狩り場（霊場）に着いたら仲間を待ち、全員がそろったら一緒に戦う
    （最後に着いたもののふの番で、ほかの仲間の状態も進める）。全員が倒れたら False（このもののふは力尽きる）。"""
    me = self.state["id"]
    arrived = entry.setdefault("arrived", [])
    if me not in arrived:
      arrived.append(me)
    members = entry.get("members") or []
    ready = len(members) >= quest["party"] and all(h in arrived for h in members)
    others = {h: self.others.get(h) for h in members if h != me}
    if not ready or any(st is None or (st.get("quest") or {}).get("id") != quest["id"] for st in others.values()):
      if not self.waiting:
        self.waiting = True
        places = self.world["places"]
        where = places[quest["place"]]["name"]  # 霊場か、町と町の間の道（大物の狩り場）
        if places[quest["place"]]["type"] != "dungeon":
          where = f"{places[quest['report']]['name']}と{where}の間の道"
        self.log(f"{where}で仲間を待っている（{len(arrived)}/{quest['party']} 人）")
      return True
    days = {me: self}
    for h, st in others.items():
      days[h] = Day(self.world, st, self.today, random.Random(f"{self.today.isoformat()}-party-{h}"), self.guild)
    order = [days[h] for h in members]
    target = self.world["monsters"][quest["monster"]]
    names = "・".join(d.state["name"] for d in order)
    for d in order:
      d.log(f"{names}で{self.monster_name(target)}に挑んだ")
    won = party_battle(order, dict(target))
    entry["status"] = "done" if won else "failed"
    if won:
      self.party_loot(order, quest["town"], "boss" if target.get("boss") else "elite")
      kills = elite_kills(self.guild)
      if target.get("boss"):  # 主を倒したら、その地方の大物を数え直す
        self.guild["awake"] = [m for m in self.guild.get("awake") or [] if m != quest["monster"]]
        kills.pop(self.world["places"][target["boss"]].get("area"), None)
      elif target.get("elite"):  # 大物を地方ごとに数える。決まった数を討つと、その地方の霊場の主が目覚める（#345）
        area = self.world["places"][quest["town"]].get("area")
        kills[area] = kills.get(area, 0) + 1
        if kills[area] >= self.cfg["party"]["boss_after_elites"]:
          del kills[area]
          for mid, m in self.world["monsters"].items():
            if (
              m.get("boss")
              and self.world["places"][m["boss"]].get("area") == area
              and boss_town(self.world, m)
              and mid not in self.guild.setdefault("awake", [])
            ):
              self.guild["awake"].append(mid)
              for d in order:
                d.log(f"大物が討たれ続け、{self.world['places'][m['boss']]['name']}の{m['name']}が目覚めた")
      for d in order:
        q = d.state["quest"]
        q["progress"] = q["count"]
        q["steps"].pop(0)
        d.log(f"討伐の目標を果たした（{len(order)} 人で）")
    for h, d in days.items():
      if h == me:
        continue
      if not won:
        d.fall()
        if d.state.get("last_date") != self.today.isoformat():  # まだ今日の分を進めていなければ、今日は休む
          d.state["fell_on"] = self.today.isoformat()
      deliver_events(d.state, d.events, self.today)
    return won

  def party_loot(self, members: list[Day], town: str, kind: str) -> None:
    """参加した全員に、原石（party_stones の個数）と、依頼元の町の ★★★ 武具 1 つ（追加スキルなし）を渡す（#491）。"""
    pool = W.party_gear(self.world["items"], town) if self.cfg.get("rare_drops", True) else []
    for member in members:
      member.obtain_stones(town, self.cfg["party_stones"][kind], "討伐の褒美で")
      if pool:
        member.obtain(member.rng.choice(pool), "討伐の褒美で", None)

  def stroll(self, town: str) -> bool:
    """その日はもう依頼を受けたので、町の周りを散策する（道の出来事だけが起きる。町からは動かない）。"""
    if not self.strolled:
      self.strolled = True
      self.log(f"{self.world['places'][town]['name']}の周りを散策した")
    return self.road_event(town, self.rng.choice(self.world["neighbors"][town]), stroll=True)

  def wants_inn(self) -> bool:
    """性格の inn_below（HP の割合）を下回っていて、旅籠代があるか。"""
    below = personality(self.world, self.state).get("inn_below")
    hero = self.hero
    return (
      below is not None
      and hero["hp"] < self.stats["max_hp"] * below
      and hero["gold"] >= self.price(self.cfg["inn"]["price"])
    )

  def rest_at_inn(self, town: str) -> bool:
    """旅籠で休憩する（1 行動と旅籠代で HP が全回復する）。"""
    cost = self.price(self.cfg["inn"]["price"])
    self.hero["gold"] -= cost
    self.hero["hp"] = self.stats["max_hp"]
    self.log(f"{self.world['places'][town]['name']}の旅籠で休んだ（-{cost}文、HP 全回復）")
    return True

  def spare(self, town: str) -> bool:
    """その日の依頼が終わったあとの 1 行動（性格の spare）。休む（行動力を溜める）・散策する・となりの町へ移動する。
    溜まりきっていたら、休む代わりに when_full。策士（stroll_hp）は HP がその割合以上なら散策する。"""
    me, hero = personality(self.world, self.state), self.hero
    choice = me.get("spare", "stroll")
    if "stroll_hp" in me and hero["hp"] >= self.stats["max_hp"] * me["stroll_hp"]:
      choice = "stroll"
    if choice == "rest":
      if hero["stored"] < stored_max(self.world):
        hero["stored"] += 1
        if self.skill("camper"):  # 野宿上手: 休むと少し回復する
          self.heal(self.skill("camper"))
        if not self.rested:
          self.rested = True
          self.log(f"{self.world['places'][town]['name']}で休んで、行動力を溜めた")
        return True
      choice = me.get("when_full", "stroll")
    if choice == "move":
      return self.go(self.rng.choice(self.world["neighbors"][town]))
    return self.stroll(town)

  def act(self) -> bool:
    """1 行動。力尽きたら False。依頼を受けるのは 1 日 1 回で、受けるのに行動回数は使わない。"""
    state = self.state
    for _ in range(5):  # 町での受注・報告は行動回数を使わない
      if state["road"]:  # 道の途中は、HP が減っても引き返さずに進む
        return self.step(state["road"])
      place, quest = state["place"], state["quest"]
      if quest is None:
        if self.wants_inn():  # 依頼を持っていないときだけ、旅籠で休憩する
          return self.rest_at_inn(place)
        if state["taken"]:  # 今日はもう依頼を受けた（旅に出た）
          return self.spare(place)
        self.take_quest(place)
        continue
      if quest["type"] == "hunt":
        return self.hunt_step(quest)
      if quest["progress"] >= quest["count"]:
        if quest["report"] is None:  # 旅は報告しない
          state["quest"] = None
          continue
        if place == quest["report"]:
          self.visit_town(place)
          continue
        return self.move_toward(quest["report"])
      if place == quest["place"]:  # もう目的の町にいる（地図が変わって町に戻されたときなど）
        self.visit_town(place)
        continue
      return self.move_toward(quest["place"])
    return True


# ---- 戦い（#438 の仕様、#446） ---------------------------------------------------------
def monster_form(monster: dict) -> str:
  """道の物の怪の形の ID（monsters.json の form。書いていなければ標準。#453）。"""
  return monster.get("form", "standard")


def battle_level(world: dict, monster: dict) -> int:
  """物の怪の、戦いでの能力を作る伸びの表の Lv（Lv ＋ level_offset。1〜最大レベル）。"""
  season = world["season"]
  kind = "boss" if monster.get("boss") else "elite" if monster.get("elite") else "road"
  return max(1, min(monster["level"] + season["combat"]["monsters"][kind]["level_offset"], season["max_level"]))


def battle_monster(world: dict, monster: dict) -> dict:
  """物の怪の、戦いでの能力と最大 HP: 道・大物・主ごとに、Lv ＋ level_offset の伸びの表の値に mult を掛けたもの
  （season.json の combat.monsters）。道の物の怪は、さらに形（form。書いていなければ標準）の倍率を掛ける（#453）。
  大物・主は、さらに 1 体ずつの倍率（monsters.json の battle。得意な特性が活きる配分。#454）を掛ける。"""
  season = world["season"]
  kind = "boss" if monster.get("boss") else "elite" if monster.get("elite") else "road"
  rule = season["combat"]["monsters"][kind]
  level = battle_level(world, monster)
  mult = dict(rule["mult"])
  own = rule["forms"][monster_form(monster)]["mult"] if kind == "road" else monster.get("battle", {})
  for k, v in own.items():
    mult[k] = mult.get(k, 1) * v
  out = {k: season["growth"][k][level - 1] * mult.get(k, 1) for k in W.HERO_STATS}
  out["max_hp"] = hp_of(world, out["vit"])
  return out


def _gmean(units: list[dict], keys: tuple[str, ...]) -> float:
  return math.exp(sum(math.log(u[k]) for u in units for k in keys) / (len(units) * len(keys)))


# 性質で変わる、物の怪の能力の倍率と、1 回の行動での攻撃の回数（凶暴・硬い・群れ）。
# どの性質も、Lv が 0.5〜1 上の物の怪と同じくらいの手強さになるように、#447 で測って決めた
TRAIT_STATS = {
  "fierce": ({"atk": 1.3, "def": 0.8}, 1),
  "armored": ({"atk": 0.9, "def": 1.3}, 1),
  "swarm": ({"vit": 1.2, "atk": 0.5}, 2),
}


def trait_battle_monster(world: dict, monster: dict) -> tuple[dict, int]:
  """性質で変えた、物の怪の戦いでの能力と最大 HP と、1 回の行動での攻撃の回数（TRAIT_STATS。#447）。
  戦いの規模 G・物差し P は、変える前の能力（battle_monster）で計算する（#447 の決定）。"""
  m = dict(battle_monster(world, monster))
  mult, hits = TRAIT_STATS.get(monster.get("trait"), ({}, 1))
  for k, v in mult.items():
    m[k] *= v
  m["max_hp"] = hp_of(world, m["vit"])
  return m, hits


def party_battle(days: list[Day], monster: dict) -> bool:
  """もののふ（days。1 人でも何人でも）が力を合わせて物の怪と戦う。誰かが物の怪を倒せば True（全員の勝ち）、
  全員が倒れたら False（#438 の仕様。スキルと物の怪の性質は #447）。
  - 武器と御守は、それぞれが選ぶ（pick_gear）。丸薬は、それぞれの性格のとおりに使う
  - 倒れたもののふは、その戦いではもう動かない
  - 勝てば、倒れたもののふも含めて全員がもらう。経験値は満額、お金は人数で割る（倒れていたもののふは HP 1 で起き上がる）"""
  world, trait = days[0].world, monster.get("trait")
  base = battle_monster(world, monster)
  m, hits = trait_battle_monster(world, monster)
  try:
    sides = []
    for d in days:
      weapon, rate, s, accessory = d.pick_gear(monster)
      d.gear = [weapon, accessory, worn(d.world, d.state)["helmet"], worn(d.world, d.state)["shield"]]
      sk = d.skill
      scale = s  # 戦いの規模 G・物差し P は、祟りで下げる前の能力で計算する（性質と同じく、狙った能力だけを変える）
      if d.cursed:  # 祟り: その日の残りの戦いは、攻撃が下がる（#370）
        s = dict(s, atk=s["atk"] * world["traits"]["curse"]["value"])
      if sk("fervor") and d.hunting and d.chain_kills:  # 気炎: 連戦で倒した数だけ素早さが上がる（#493）
        s = dict(s, spd=s["spd"] + sk("fervor") * d.chain_kills)
      used = d.state.get("used_today") or {}
      war_cry = bool(used.get("date") == d.today.isoformat() and used.get("war_cry") and sk("war_cry_charm"))
      d.forget("war_cry")  # 勝ち鬨の御守は、倒したあとの次の戦いだけ（#493）
      guard = m["def"] * ((sk("vital_eye") or 1) if trait == "armored" else 1)  # 急所見（#412）
      sides.append(
        {
          "day": d,
          "weapon": weapon,
          "accessory": accessory,
          "rate": rate,
          "s": s,
          "scale": scale,
          "party": len(days),
          "guard": guard,  # このもののふが攻めるときの物の怪の防御
          "matk": base["atk"] if trait == "fierce" and sk("deflect") else m["atk"],  # 受け流し: 凶暴の増え分を 0
          "hits": max(1, hits - 1) if trait == "swarm" and sk("swarm_guard") else hits,  # 群れ払い
          # 二の太刀・身軽・追い風の御守: 続けて攻撃するかの判定だけ
          "quick": (sk("combo") or 1) * (sk("light_step") or 1) * (sk("tailwind_charm") or 1),
          "crit_mult": sk("crit_art") or None,  # 会心の心得
          "crit_p": (sk("focus") or 1) * (sk("crit_charm") or 1),  # 心眼・会心の御守
          "sharp": sk("sharp_eye") or 1,  # 鋭眼: 会心の確率を決めるときの器用さの倍率（#493）
          "war_cry": war_cry,  # 勝ち鬨の御守: 最初の攻撃が強くなる（#493）
          "attacked": False,  # もう攻撃したか（居合）
          "single": False,  # この行動では 1 回しか攻撃しないか（一刀の構え）
          "mirror": False,  # 物の怪の攻撃をかわし、次の攻撃の会心が出やすいか（明鏡）
          "riposte": False,  # 攻撃を受け、次の攻撃が強くなるか（切り返し）
          "hit_taken": False,  # この戦いで、もうダメージを受けたか（鉢金の守り）
          "crit_guard": sk("crit_guard") or None,  # 守りの心得
          "pierce": (sk("pierce") or 1) if trait == "armored" else 1,  # 鎧通し
          "beast_hunt": (sk("beast_hunt") or 1) if trait in BEAST_TRAITS else 1,  # 狩人の守り（#412）
          # 破魔の太刀・看破の太刀（#494）
          "trait_blade": (sk("exorcist_blade") or 1)
          if trait in SPIRIT_TRAITS
          else (sk("kanpa_blade") or 1)
          if trait in WATCH_TRAITS
          else 1,
          # 結界・狩りの心得・看破の構え: その性質の物の怪から受けるダメージ（#494）
          "trait_guard": (sk("barrier") or 1)
          if trait in SPIRIT_TRAITS
          else (sk("hunt_lore") or 1)
          if trait in BEAST_TRAITS
          else (sk("kanpa_stance") or 1)
          if trait in WATCH_TRAITS
          else 1,
          "trait_eva": (sk("kanpa_eye") or 1) if trait in WATCH_TRAITS else 1,  # 看破の眼（#494）
          "zanshin": sk("zanshin"),  # 残心（#412）
          "after_crit": False,  # 自分の会心のあと、まだ物の怪に攻撃されていないか（残心）
          "calm_beast": trait == "wounded" and bool(sk("calm_beast")),  # 鎮め
          "sever": trait == "regen" and bool(sk("sever")),  # 断ち切り
          "see_through": trait == "phantom" and bool(sk("see_through")),  # 見破り
          "ward_bind": trait == "bind" and bool(sk("ward_bind")),  # 護符（#368）
          "seal_drain": trait == "drain" and bool(sk("seal_drain")),  # 精気封じ
          "insight": bool(sk("insight")),  # 機先
          "first_move": bool(sk("first_move"))
          or (trait in BEAST_TRAITS and bool(sk("beast_sense"))),  # 先駆け・獣の気配
          "bound": False,  # 金縛りで、次の自分の行動を休むか
          "was_bound": False,  # 金縛りにかかったか（日誌に 1 回だけ残す）
          "missed": False,  # 幻で攻撃が外れたか（日誌に 1 回だけ残す）
          "taken": 0,
          "max_hp": d.stats["max_hp"],
          "biggest": 0,
          "killing_crit": False,
          "down": False,
        }
      )
    won = _fight(sides, monster, base, m)
    if won:  # 勝ったあとも、その戦いの装備のスキルで（self.gear を入れたまま）
      for c in sides:
        if c["down"]:
          c["day"].hero["hp"] = 1
          c["day"].log("仲間が物の怪を討ち取り、起き上がった")
        c["day"].win(monster, c)
    return won
  finally:
    for d in days:
      d.gear = None


def _fight(sides: list[dict], monster: dict, base: dict, m: dict) -> bool:
  """party_battle の戦いの部分（勝てば True）。#438 の仕様のとおり:
  - 戦いの規模 G（双方の 7 つの能力の相乗平均の相乗平均）と、会心・回避の物差し P（器用さ・見切りで同じく）。
    物の怪は、性質で変える前の能力（base）で計算する。戦うときの能力は、性質で変えたもの（m）
  - 動く順は「次に動く時刻」の早い順。疲れで、動くたびに間隔がのびる（気力が高いほどのびにくい）
  - 疲れで、攻撃と防御も下がる（ダメージだけ。会心・回避・続けての攻撃には効かない。#474）
  - 1 回の行動で 1 回攻撃し、相手より速ければ、確率で 2 回。攻撃ごとに、回避 → ダメージ（四捨五入、最低 1）→ 会心
  - スキルと物の怪の性質（#447）
  乱数は 1 人目のもののふのもの（d.rng）を使う。"""
  world, rng = sides[0]["day"].world, sides[0]["day"].rng
  cf = world["season"]["combat"]["coef"]
  trait = monster.get("trait")
  value = world["traits"].get(trait, {}).get("value")  # 手負い・再生・幻・金縛り・精気吸いの倍率・割合・確率
  hp = full = m["max_hp"]
  big = W.HERO_STATS
  G = math.sqrt(_gmean([c["scale"] for c in sides], big) * _gmean([base], big))
  P = math.sqrt(_gmean([c["scale"] for c in sides], ("dex", "eva")) * _gmean([base], ("dex", "eva")))
  mon = {"s": m, "monster": True}
  actors = [*sides, mon]
  for a in actors:
    a["t"] = rng.random() / G
  for c in sides:  # 先駆け: 戦いの始まりに、もののふが最初に動く
    if c["first_move"]:
      c["t"] = 0.0
  # 先手: 戦いの始まりに、物の怪が最初に動く（先駆けより先。誰かが機先を持っていれば打ち消す）
  first = trait == "first_strike" and not any(c["insight"] for c in sides)
  if first:
    mon["t"] = 0.0
  alive = list(sides)
  clock = 0.0  # 今の時刻（いま動いている者の時刻）

  def tau(x: dict) -> float:  # 疲れにくさ（気力が高いほど大きい）
    return cf["fatigue_acts"] * (x["s"]["ki"] / G) ** cf["fatigue_pow"]

  def worn(x: dict) -> float:  # 疲れで攻撃・防御に掛ける倍率（始まりは 1。時がたつほど下がる。#474）
    return (1 + clock * G / tau(x)) ** -cf["fatigue_dmg"]

  def extra(spd: float, foe: float) -> float:  # 続けて攻撃する確率
    return min(1.0, cf["extra_k"] * max(0.0, spd / foe - 1) ** cf["extra_pow"])

  def strike(
    a: dict,
    d: dict,
    guard: float,
    mult: float,
    crit_mult: float,
    crit_p: float,
    least: int,
    evade: float = 1.0,
    eva: float = 1.0,
    sharp: float = 1.0,
  ):
    """1 回の攻撃。(ダメージ, 会心か)。かわされたら (None, False)。mult はスキル・性質・属性の倍率、
    crit_mult は会心の倍率、crit_p は会心の確率の倍率、least はダメージの最小。
    evade はかわす確率の倍率、eva はかわすかを決めるときの見切りの倍率、sharp は会心を決めるときの器用さの倍率（#493）。"""
    if rng.random() < min(cf["evade_max"], max(0.0, 1 - (1 - cf["evade_base"]) * P / (d["eva"] * eva)) * evade):
      return None, False
    x = cf["damage"] * G * a["atk"] / guard * (1 + rng.uniform(-cf["spread"], cf["spread"]))
    r = a["dex"] * sharp / P
    p = cf["crit_base"] * min(1.0, r) ** cf["crit_low_pow"] + cf["crit_k"] * max(0.0, r - 1) ** cf["crit_pow"]
    crit = rng.random() < min(cf["crit_max"], p * crit_p)
    return max(least, W.half_up(x * (crit_mult if crit else 1) * mult)), crit

  def hero_hit(c: dict, second: bool = False) -> bool:  # もののふの 1 回の攻撃。物の怪を倒したら True
    nonlocal hp
    d, sk = c["day"], c["day"].skill
    mult = c["rate"] * c["pierce"] * c["beast_hunt"] * c["trait_blade"] * worn(c) / worn(mon)  # 疲れ（#474）
    crit_p = c["crit_p"]
    if d.skill("finisher") and hp <= full * 0.2:  # とどめ
      mult *= d.skill("finisher")
    if sk("swift_blade") and c["s"]["spd"] > m["spd"]:  # 疾風の太刀（#493）
      mult *= sk("swift_blade")
    if sk("last_stand") and d.hero["hp"] < c["max_hp"] * 0.3:  # 起死回生
      mult *= sk("last_stand")
    if second and sk("flurry"):  # 乱れ打ち: 続けて攻撃した 2 回目
      mult *= sk("flurry")
    if c["riposte"]:  # 切り返し: 攻撃を受けたあとの、次の攻撃
      mult *= sk("riposte")
      c["riposte"] = False
    if c["war_cry"]:  # 勝ち鬨の御守: 最初の攻撃
      mult *= sk("war_cry_charm")
      c["war_cry"] = False
    if not c["attacked"] and sk("iai"):  # 居合: 最初の攻撃
      crit_p *= sk("iai")
    if sk("keen_sight") and hp <= full * 0.2:  # 疾見
      crit_p *= sk("keen_sight")
    if c["single"] and sk("single_stroke"):  # 一刀の構え: 1 回しか攻撃しない行動
      crit_p *= sk("single_stroke")
    if c["mirror"]:  # 明鏡: かわしたあとの、次の攻撃
      crit_p *= sk("clear_mirror")
      c["mirror"] = False
    c["attacked"] = True
    if trait == "phantom" and not c["see_through"] and rng.random() < value:  # 幻: 外れる（回避とは別）
      c["killing_crit"] = False
      if not c["missed"]:
        c["missed"] = True
        d.log("攻撃がすり抜けた")
      return False
    dmg, crit = strike(c["s"], m, c["guard"], mult, c["crit_mult"] or cf["crit_mult"], crit_p, 1, sharp=c["sharp"])
    if dmg is None:
      return False
    hp -= dmg
    c["killing_crit"] = crit  # 最後の攻撃が会心か（とどめを刺したもののふのものだけ、悟りに使う）
    c["after_crit"] = c["after_crit"] or crit
    if hp <= 0:
      c["killer"] = True
      return True
    return False

  def monster_hit(
    c: dict, zanshin: bool
  ) -> bool | None:  # 物の怪の 1 回の攻撃。物の怪を倒したら True、全員倒れたら False
    nonlocal hp
    d, hero, sk = c["day"], c["day"].hero, c["day"].skill
    atk = c["matk"]
    if trait == "wounded" and hp <= full * 0.5 and not c["calm_beast"]:  # 手負い: 半分を切ると攻撃が強くなる
      atk *= value
    mult = worn(mon) / worn(c)  # 疲れ（#474）
    if sk("element_guard") and monster.get("element"):  # 魔除け
      mult *= sk("element_guard")
    if sk("parry") and c["s"]["spd"] >= m["spd"]:  # 受け太刀
      mult *= sk("parry")
    if sk("calm") and hero["hp"] < c["max_hp"] * 0.3:  # 平常心
      mult *= sk("calm")
    if zanshin:  # 残心
      mult *= c["zanshin"]
    mult *= c["trait_guard"]  # 結界・狩りの心得・看破の構え（#494）
    if sk("blade_lock"):  # 鍔迫り（#493）
      mult *= sk("blade_lock")
    if sk("unbowed") and hero["hp"] < c["max_hp"] * 0.3:  # 不撓
      mult *= sk("unbowed")
    if sk("unyielding") and d.hunting and d.chain_kills:  # 不退の構え: 連戦の 2 体目から
      mult *= sk("unyielding")
    if sk("brow_guard") and not c["hit_taken"]:  # 鉢金の守り: 最初に受けるダメージ
      mult *= sk("brow_guard")
    evade = sk("water_charm") or 1  # 水面の御守
    if sk("wind_cloak") and c["s"]["spd"] > m["spd"]:  # 風の衣
      evade *= sk("wind_cloak")
    least = 0 if sk("sturdy") else 1  # 金剛
    dmg, _ = strike(
      dict(m, atk=atk),
      c["s"],
      c["s"]["def"],
      mult,
      c["crit_guard"] or cf["crit_mult"],
      1,
      least,
      evade=evade,
      eva=(sk("water_moon") or 1) * c["trait_eva"],  # 水月・看破の眼
    )
    if dmg is None:  # かわした
      if sk("clear_mirror"):  # 明鏡: 次の攻撃の会心が出やすい
        c["mirror"] = True
      if not c["bound"] and sk("swallow_cut") and rng.random() < sk("swallow_cut"):  # 燕返し（金縛りの間は出ない）
        if hero_hit(c):
          return True
      return None
    if not dmg:  # 金剛でダメージ 0 のときは、何も起きない
      return None
    if sk("firm_charm") and rng.random() < sk("firm_charm"):  # 堅固の御守: ダメージを半分に
      dmg = max(least, W.half_up(dmg * 0.5))
    limit = c["max_hp"] * 0.3
    if sk("break_fall") and dmg > limit:  # 受け身: 最大 HP の 30% を超えた分を減らす
      dmg = W.half_up(limit + (dmg - limit) * sk("break_fall"))
    if sk("decoy") and not d.decoyed:  # 身代わり: 1 日 1 回、受けたダメージを 0
      d.decoyed = True
      d.remember("decoyed")
      d.log("身代わりが攻撃を受けた")
      return None
    hero["hp"] -= dmg
    c["taken"] += dmg
    c["hit_taken"] = True
    c["riposte"] = bool(sk("riposte"))  # 切り返し: 次の攻撃が強くなる
    c["biggest"] = max(c["biggest"], dmg)  # その戦いで受けたいちばん大きな一撃（丸薬を使う目安。#433）
    if trait == "drain" and not c["seal_drain"]:  # 精気吸い: 与えたダメージの一部だけ戻る（#368）
      hp = min(full, hp + dmg * value)
    if hero["hp"] <= 0 and sk("endure") and not d.endured:  # 踏ん張り: 1 日 1 回、HP 1 で耐える
      d.endured = True
      d.remember("endured")
      hero["hp"] = 1
      d.log("踏ん張って倒れずに耐えた")
    below = personality(d.world, d.state).get("potion_below")
    if below is None and hero["hp"] <= 0 and hero["potions"]:  # 性格がなければ、倒れる前に丸薬を使う
      d.spend_potion()
      hero["hp"] = max(1, int(d.stats["max_hp"] * (sk("revive_art") or d.cfg["potion"]["heal_rate"])))
      return None
    if hero["hp"] <= 0:  # 性格があれば、HP が 0 になったら丸薬があっても倒れる
      hero["hp"] = 0
      c["down"] = True
      alive.remove(c)
      d.log(f"{d.monster_name(monster)}に敗れた" if len(sides) == 1 else f"{d.monster_name(monster)}に倒された")
      return False
    if trait == "bind" and not c["ward_bind"] and rng.random() < value:  # 金縛り: 次の行動を休むことがある
      if not c["was_bound"]:
        c["was_bound"] = True
        d.log("金縛りで体が動かなくなった")
      c["bound"] = True
    back = W.half_up(dmg * sk("mirror_stance")) if sk("mirror_stance") else 0  # 鏡の構え: 受けたダメージの一部を返す
    if back:
      hp -= back
      if hp <= 0:
        c["killer"], c["killing_crit"] = True, False
        return True
    d.use_potion(c["biggest"])
    if not c["bound"] and sk("counter") and rng.random() < sk("counter"):  # 返し技（金縛りの間は出ない）
      if hero_hit(c):
        return True
    if not c["bound"] and sk("retort_charm") and rng.random() < sk("retort_charm"):  # 反撃の御守（#493）
      if hero_hit(c):
        return True
    return None

  while True:
    a = min((x for x in actors if x is mon or not x["down"]), key=lambda x: (x["t"], not (x is mon and first)))
    clock = a["t"]
    if a is mon:
      c = alive[0] if len(alive) == 1 else rng.choice(alive)
      zanshin = bool(c["zanshin"] and c["after_crit"])  # 残心: 自分の会心のあと、次にこのもののふが攻撃されるとき
      c["after_crit"] = False
      result = None
      for _ in range(1 + (rng.random() < extra(m["spd"], c["s"]["spd"]))):
        for _ in range(c["hits"]):
          result = monster_hit(c, zanshin)
          if result is not None or c["down"]:
            break
        if result is not None or c["down"]:
          break
      if result is True:
        return True
      if result is False and not alive:
        return False
      if trait == "regen" and hp < full and not any(x["sever"] for x in alive):  # 再生: 物の怪が動くたびに戻る
        hp = min(full, hp + full * value)
    elif a["bound"]:  # 金縛り: この行動は休む（時刻は進む）
      a["bound"] = False
    else:
      times = 1 + (rng.random() < extra(a["s"]["spd"] * a["quick"], m["spd"]))
      a["single"] = times == 1  # 一刀の構え（#493）
      for i in range(times):
        if hero_hit(a, second=i == 1):
          return True
      a["single"] = False  # 返し技などの攻撃には効かない
    k = tau(a)
    a["t"] = ((1 + a["t"] * G / k) * math.exp(1 / k) - 1) * k / G


def deliver_events(state: dict, events: list[str], today: date) -> None:
  """ほかのもののふの番で起きた出来事（一緒に戦った、など）を、そのもののふの日誌に届ける。
  今日の分をもう進めていれば今日の日誌に足し、まだなら次に進めるときの最初に足す（inbox）。"""
  if not events:
    return
  last = state.get("last") or {}
  if state.get("last_date") == today.isoformat() and last.get("date") == today.isoformat():
    last["events"] = list(last.get("events") or []) + list(events)
    if state.get("journal") and state["journal"][0].get("date") == today.isoformat():
      state["journal"][0]["text"] = " / ".join(last["events"])
  else:
    state.setdefault("inbox", []).extend(events)


def start_season(world: dict, state: dict, season: int) -> None:
  """シーズンを切り替える: 記録を残し、持ち物以外を最初の状態に戻す。"""
  if state["season"] is not None and state["season_day"] > 0:
    stats_ = state["season_stats"]
    state["seasons"].append(
      {
        "season": state["season"],
        "days": state["season_day"],
        "level": state["hero"]["level"],
        **stats_,
        "ended_on": state["last_date"],
      }
    )
  # 最初のシーズンは、登録したときに決めた町から。シーズンが変わったら最初の町を決め直す
  town = state["place"] if state["season"] is None else start_town(world, state["id"], season)
  state.update(
    season=season,
    season_day=0,
    hero=new_hero(world),
    place=town,
    home_town=town,
    road=None,
    quest=None,
    season_stats=new_season_stats(),
    stay=None,
    renown={},
  )
  set_max_hp(world, state)
  state["hero"]["hp"] = stats(world, state)["max_hp"]


def advance(
  world: dict,
  state: dict,
  today: date,
  actions: int | None = None,
  guild: dict | None = None,
  others: dict | None = None,
) -> bool:
  """today の分を進める（actions を省くと season.json の actions_per_day。毎日同じ回数で、出来事が乱数で決まる）。処理済み（last_date 以前の日付）なら何もせず False。"""
  if state["last_date"] and today.isoformat() <= state["last_date"]:
    return False
  season = season_of(world, today)
  new_season = state["season"] is not None and season > state["season"]
  if state["season"] is None or new_season:
    start_season(world, state, season)
  rng = random.Random(f"{today.isoformat()}-{season}-{state['id']}")
  state["day"] += 1
  state["season_day"] += 1
  state["last_date"] = today.isoformat()
  state["taken"] = []
  if guild is not None:  # 朝の高札にする（前の日の達成・失敗は、ここで入れ替わる・受付中に戻る）
    refresh_guild(world, guild, today, season)
  day = Day(world, state, today, rng, guild, others)
  day.events.extend(state.pop("inbox", None) or [])  # ほかのもののふの番で起きた出来事（一緒に戦った、など）
  fell = state.pop("fell_on", None) == today.isoformat()  # ほかのもののふの番で、一緒に戦って力尽きた日は動かない
  if new_season:
    day.log(f"シーズン{season}が始まった（レベルは 1 に戻り、持ち物はそのまま）")
  if actions is None:
    actions = world["season"]["actions_per_day"]
  if fell:
    day.log("仲間と戦って力尽きたので、今日は休んだ")
    actions = 0
  town = state["place"]
  if state["season_day"] == 1 and world["places"][town]["type"] == "town" and not state["road"]:
    day.visit_town(town)  # 旅立ちの日は最初の町で支度する
  if actions == 0 and not fell:
    hero = state["hero"]
    hero["hp"] = min(day.stats["max_hp"], hero["hp"] + int(day.stats["max_hp"] * world["season"]["rest_heal_rate"]))
    day.log(rng.choice(world["season"]["rest"]))
  for _ in range(actions):
    if not day.act():
      day.fall()
      break
  else:
    # 溜めた行動力: 依頼の途中で今日の行動回数を使い切ったら使う（旅籠の休憩にも使う）。1 日に使う量に上限はない。
    # 旅（受けられる依頼がないとき）や、残りの行動でとなりの町へ向かう道には使わない。休みの日（行動回数 0）も使わない
    hero, rest_day = state["hero"], actions == 0

    def on_quest() -> bool:  # 仲間を待っている日は、溜めた行動力を使わない
      quest = state["quest"]
      return bool(quest) and quest["type"] != "patrol" and not day.waiting

    while (
      not rest_day
      and not day.waiting  # 仲間を待っている日は、溜めた行動力を使わない（旅籠にも行かない）
      and hero.get("stored", 0) > 0
      and (on_quest() or (personality(world, state) and not state["road"] and day.wants_inn()))
    ):
      hero["stored"] -= 1
      actions += 1
      if not day.act():
        day.fall()
        break
  state["last"] = {"date": today.isoformat(), "actions": actions, "events": day.events}
  state["journal"] = (
    [{"date": today.isoformat(), "actions": actions, "text": " / ".join(day.events)}] + state["journal"]
  )[:JOURNAL_DAYS]
  return True
