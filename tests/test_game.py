import copy
import json
import random
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import game as G  # noqa: E402
import world as W  # noqa: E402

WORLD = W.load_world()
# season.json の start は未定（null。試しのシーズン 0）なので、テストではシーズン 1 の始まりを決めて動かす（#383）
WORLD["season"]["start"] = "2026-12-01"
START = date.fromisoformat(WORLD["season"]["start"])
TOWN = WORLD["starts"][0]


def play(days, hero_id="h1", actions=None, first=START):
  state = G.new_state(WORLD, hero_id)
  for i in range(days):
    G.advance(WORLD, state, first + timedelta(days=i), actions)
  return state


def ids(state):
  """持っている装備の ID（並べたもの）。"""
  return sorted(x["id"] for x in G.carried(state))


def extra(x: dict):
  """装備 x の最初の追加スキル（なければ None。#484 で追加スキルを一覧にした）。"""
  return (G.extra_list(x) or [None])[0]


def day_of(state, d=START, seed="t"):
  return G.Day(WORLD, state, d, random.Random(seed))


def a_hunt(town=TOWN):
  """town の高札から、1 人で受ける討伐の依頼を 1 つ（大物は何人かで受けるので除く）。"""
  return next(
    q
    for i in range(60)
    for q in G.board(WORLD, town, START + timedelta(days=i), 1)
    if q["type"] == "hunt" and not q.get("party")
  )


def common_hunt(town=TOWN, rank=1, seed=0):
  """town の高札に出る共通の討伐を 1 つ（★ は rank）。"""
  t = next(t for t in WORLD["quests"] if t["type"] == "hunt")
  return G.make_quest(WORLD, t, town, START, random.Random(seed), rank)


def with_rares():
  """江戸に抽選確認用の epic・legendary を置いた世界。"""
  world = copy.deepcopy(WORLD)
  world["season"]["rare_drops"] = True  # レアの配布を止めていても、しくみは確かめる
  for item in world[
    "items"
  ].values():  # 江戸・小田原の大物の ★★★ 武具は外す（江戸は試しの武具だけ、小田原は epic なし）
    if item.get("rarity") == "epic" and isinstance(item.get("towns"), list):
      item["towns"] = [t for t in item["towns"] if t not in ("edo", "odawara")]
  world["items"]["x_epic"] = {
    "id": "x_epic",
    "name": "試しの鎧",
    "slot": "shield",
    "rarity": "epic",
    "def": 1,
    "towns": ["edo"],
  }
  world["items"]["x_legend"] = {
    "id": "x_legend",
    "name": "試しの剣",
    "slot": "weapon",
    "rarity": "legendary",
    "atk": 1,
    "towns": ["edo"],
  }
  return world


def everything_open():
  """開放していない町も含めた世界（航路などを確かめるため）。"""
  raw = W.load_raw()
  raw["map"].pop("open")
  return W.build(raw)


STRONG = {
  "id": "x",
  "name": "魔王",
  "level": 30,
  "exp": 1,
  "gold": 1,
  "terrain": "plain",
}


class SeasonTest(unittest.TestCase):
  def test_season_of(self):
    months = WORLD["season"]["months"]
    self.assertEqual(G.season_of(WORLD, START), 1)
    self.assertEqual(G.season_of(WORLD, START - timedelta(days=1)), 0)  # 始まる前は試しのシーズン 0（#383）
    y, m = divmod(START.month - 1 + months, 12)
    nxt = date(START.year + y, m + 1, START.day)
    self.assertEqual(G.season_of(WORLD, nxt - timedelta(days=1)), 1)
    self.assertEqual(G.season_of(WORLD, nxt), 2)

  def test_season_range(self):
    first, last = G.season_range(WORLD, 1)
    self.assertEqual(first, START)
    self.assertEqual(G.season_of(WORLD, last), 1)
    self.assertEqual(G.season_of(WORLD, last + timedelta(days=1)), 2)
    self.assertEqual(G.season_range(WORLD, 2)[0], last + timedelta(days=1))

  def test_season_zero_without_start(self):
    """start がなければ、どの日もシーズン 0。最後の日も決まらない（#383）。"""
    world = copy.deepcopy(WORLD)
    world["season"]["start"] = None
    for d in (START - timedelta(days=400), START, START + timedelta(days=800)):
      self.assertEqual(G.season_of(world, d), 0)
    self.assertEqual(G.season_range(world, 0), (None, None))
    self.assertEqual(G.season_range(WORLD, 0), (None, START - timedelta(days=1)))
    self.assertEqual(G.season_range(WORLD, 1)[0], START)

  def test_season_zero_moves_on_to_season_one(self):
    """シーズン 0 から 1 に変わるときも、記録を残して最初に戻る（#383）。"""
    state = G.new_state(WORLD)
    G.advance(WORLD, state, START - timedelta(days=2), 0)
    self.assertEqual((state["season"], state["season_day"]), (0, 1))
    state["hero"].update(level=7, gold=500)
    G.advance(WORLD, state, START - timedelta(days=1), 0)
    G.advance(WORLD, state, START, 0)
    self.assertEqual((state["season"], state["season_day"], state["hero"]["level"]), (1, 1, 1))
    (record,) = state["seasons"]
    self.assertEqual((record["season"], record["days"], record["level"]), (0, 2, 7))
    self.assertEqual(record["ended_on"], (START - timedelta(days=1)).isoformat())
    self.assertIn("シーズン1が始まった（レベルは 1 に戻り、持ち物はそのまま）", state["last"]["events"])

  def test_season_one_is_renumbered_to_zero(self):
    """シーズン 1 として進めた状態は、start を後ろにずらすと、進みをそのままにシーズン 0 に数え直す（#383）。"""
    world = copy.deepcopy(WORLD)
    world["season"]["start"] = None
    state = play(3)
    self.assertEqual(state["season"], 1)
    state["hero"]["level"] = 6
    with tempfile.TemporaryDirectory() as tmp:
      path = Path(tmp) / "a.json"
      G.save_state(state, path)
      loaded = G.load_state(world, path, state["id"])
      self.assertEqual((loaded["season"], loaded["season_day"], loaded["hero"]["level"]), (0, 3, 6))
      self.assertEqual(loaded["seasons"], [])
      self.assertEqual(G.load_state(WORLD, path, state["id"])["season"], 1)  # start が同じなら、そのまま
    G.advance(world, loaded, date.fromisoformat(loaded["last_date"]) + timedelta(days=1), 0)
    self.assertEqual((loaded["season"], loaded["season_day"], loaded["hero"]["level"]), (0, 4, 6))  # やり直さない

  def test_new_season_keeps_only_items(self):
    state = play(3)
    G.carried(state).append({"id": "steel_sword", "skill": None})
    state["hero"].update(level=15, gold=999)
    last = START + timedelta(days=2)
    state["last_date"] = last.isoformat()
    nxt = START
    while G.season_of(WORLD, nxt) == 1:
      nxt += timedelta(days=1)
    G.advance(WORLD, state, nxt, 0)
    self.assertEqual(state["season"], 2)
    self.assertEqual(state["season_day"], 1)
    self.assertEqual(
      (state["hero"]["level"], state["place"], state["quest"]), (1, G.start_town(WORLD, state["id"], 2), None)
    )
    self.assertIn("steel_sword", ids(state))
    (record,) = state["seasons"]
    self.assertEqual((record["season"], record["level"], record["days"]), (1, 15, 3))
    self.assertIn("シーズン2が始まった", state["last"]["events"][0])


class AdvanceTest(unittest.TestCase):
  def test_same_day_is_processed_once_and_deterministic(self):
    a, b = play(10), play(10)
    self.assertEqual(a, b)
    self.assertFalse(G.advance(WORLD, a, START + timedelta(days=9)))
    self.assertFalse(G.advance(WORLD, a, START))

  def test_hero_id_changes_the_dice(self):
    self.assertNotEqual(play(10, "h1")["journal"], play(10, "h2")["journal"])

  def test_actions_are_the_same_every_day(self):
    state = play(10)
    per_day = WORLD["season"]["actions_per_day"]
    self.assertEqual({e["actions"] for e in state["journal"]}, {per_day})

  def test_rest_day_heals_and_does_not_move(self):
    state = play(1, actions=0)
    state["hero"]["hp"] = 1
    place = state["place"]
    G.advance(WORLD, state, START + timedelta(days=1), 0)
    self.assertGreater(state["hero"]["hp"], 1)
    self.assertEqual(state["place"], place)

  def test_first_day_shops_and_takes_a_quest(self):
    state = play(1, actions=1)
    self.assertEqual(state["inventory"], [])  # 最初の手持ち（60文）では、★ の装備（240文〜）はまだ買えない（#245）
    self.assertIsNotNone(state["quest"])

  def test_journal_is_capped(self):
    self.assertEqual(len(play(G.JOURNAL_DAYS + 5)["journal"]), G.JOURNAL_DAYS)

  def test_quests_have_no_deadline(self):
    state = play(1, actions=0)
    state["quest"] = a_hunt()
    self.assertIsNone(state["quest"]["deadline"])
    for i in range(1, 30):
      G.advance(WORLD, state, START + timedelta(days=i), 0)  # 何日たっても失敗しない
    self.assertEqual(state["season_stats"]["quests_failed"], 0)


class QuestTest(unittest.TestCase):
  def test_board_is_shared_and_deterministic(self):
    town = TOWN
    self.assertEqual(G.board(WORLD, town, START, 1), G.board(WORLD, town, START, 1))
    self.assertTrue(G.board(WORLD, town, START, 1))

  def test_board_quests_are_reachable_and_well_formed(self):
    for town in WORLD["towns"]:
      for i in range(20):
        for q in G.board(WORLD, town, START + timedelta(days=i), 1):
          self.assertIn(q["place"], WORLD["towns"])
          self.assertIn(q["report"], WORLD["towns"])
          self.assertIsNone(q["deadline"])
          self.assertGreater(q["cost"], 0)
          self.assertTrue(G.quest_ok(WORLD, q))
          if q["type"] == "hunt":  # 討伐は町から出る道で、その道に出る物の怪（大物は町ごとに決まった大物）
            self.assertEqual(q["report"], town)
            target = WORLD["monsters"][q["monster"]]
            if target.get("elite"):  # 大物の地形は道の地形と合わなくてよい（海坊主は海。行動回数は道によらない。#297）
              # 依頼の Lv は戦いでの Lv（物の怪のレベル ＋ level_offset）。受け始める Lv は性格で決まる（#502）
              self.assertEqual(q["level"], [target["level"] + 2] * 2)
              self.assertNotIn("min_level", q)
            else:
              pool = [m for m, _ in WORLD["road_info"][(town, q["place"])]["monsters"]]
              self.assertIn(q["monster"], pool)
              self.assertNotIn("min_level", q)

  def test_big_quest_level_is_the_battle_level(self):
    """大物・主の依頼の Lv は、戦いでの能力を作る伸びの表の Lv（物の怪の Lv ＋ level_offset。最大レベルまで。#502）。"""
    level = lambda world, mid: G.quest_level(world, {"type": "hunt", "monster": mid})  # noqa: E731
    self.assertEqual((level(WORLD, "yeti"), level(WORLD, "den_lord"), level(WORLD, "wild_dog")), (15, 20, 1))
    world = copy.deepcopy(WORLD)
    world["season"]["combat"]["monsters"]["boss"]["level_offset"] = 5
    self.assertEqual(level(world, "den_lord"), world["season"]["max_level"])

  def test_big_quests_start_at_the_personality_reach(self):
    """大物（Lv15）・主（Lv20）を受け始める Lv は、通常の討伐と同じく性格の範囲の上限で決まる（#502）。"""
    town = "nagano"
    q = G.make_town_quest(WORLD, next(q for q in WORLD["town_quests"][town] if q.get("monster") == "yeti"), town, START)
    for personality, start in (("careful", 15), ("thrifty", 14), ("adventurous", 13), ("brave", 12)):
      state = G.new_state(WORLD, "h")
      state["personality"] = personality
      for level, ok in ((start - 1, False), (start, True), (20, True)):  # 上の Lv でも受ける（下限は見ない）
        state["hero"]["level"] = level
        picked = G.pick_quest(WORLD, [dict(q, status="open", id="q1")], state, random.Random(0))
        self.assertEqual(picked is not None, ok, (personality, level))
        self.assertEqual(G.quest_reach(WORLD, state) >= 15, ok, (personality, level))

  def test_elites_are_not_on_roads_and_need_their_level(self):
    elites = [mid for mid, m in WORLD["monsters"].items() if m.get("elite")]
    self.assertEqual(
      set(elites),
      {"sea_monk", "yeti", "rock_golem", "great_eagle", "nue", "tenryu_serpent", "giant_centipede", "ushi_oni"},
    )
    on_roads = {m for i in WORLD["road_info"].values() for m, _ in i["monsters"]}
    self.assertFalse(on_roads & set(elites))  # 道では出会わない
    offset = WORLD["season"]["combat"]["monsters"]["elite"]["level_offset"]
    for town, quests in WORLD["town_quests"].items():  # どの大物の依頼も、Lv は能力がそろう Lv（＋ level_offset。#502）
      for quest in quests:
        if quest.get("monster") not in elites:
          continue
        lv = WORLD["monsters"][quest["monster"]]["level"]
        q = G.make_town_quest(WORLD, quest, town, START)
        self.assertEqual((q.get("min_level"), q["level"], q["count"]), (None, [lv + offset] * 2, 1), quest["id"])
        self.assertFalse(G.suitable(q, lv + offset - 1, [None, 0]))
        self.assertTrue(G.suitable(q, lv + offset, [None, 0]))
        self.assertTrue(G.quest_ok(WORLD, q, steps=False))
    targets = {q.get("monster") for qs in WORLD["town_quests"].values() for q in qs}
    self.assertLessEqual(set(elites), targets)  # どの大物も、町の依頼で狙える
    quest = next(q for q in WORLD["town_quests"]["nagano"] if q.get("monster") == "yeti")
    q = G.make_town_quest(WORLD, quest, "nagano", START)
    # 大物にする前に貼られた依頼（Lv の決まりがなく、数も多い）は捨てる（高札からも、もののふの状態からも）
    old = {k: v for k, v in q.items() if k != "min_level"} | {"count": 5, "level": [2, 2]}
    self.assertFalse(G.quest_ok(WORLD, old, steps=False))
    self.assertFalse(G.quest_ok(WORLD, q | {"count": 5}, steps=False))
    # 受けられる Lv を変える前（物の怪の Lv から受けられた）の依頼も捨てる（#502）
    self.assertFalse(G.quest_ok(WORLD, q | {"min_level": 13}, steps=False))

  def test_board_has_town_quests_once_a_day(self):
    names = {q["name"] for t in WORLD["town_quests"].values() for q in t}
    seen = 0
    for town in WORLD["towns"]:
      for i in range(10):
        board = G.board(WORLD, town, START + timedelta(days=i), 1)
        own = [q["template"] for q in board if q["template"] in {x["id"] for x in WORLD["town_quests"][town]}]
        self.assertEqual(len(own), len(set(own)))  # 同じ町の依頼は 1 日に 1 度だけ
        seen += len(own)
        for q in board:
          self.assertTrue(q["name"] in names or q["template"] in {t["id"] for t in WORLD["quests"]})
    self.assertGreater(seen, 0)

  def test_quest_rank_sets_reward_and_items(self):
    a, b = common_hunt("edo", 1), common_hunt("edo", 3)
    per = lambda q: q["reward"]["gold"] / q["cost"]  # noqa: E731  1 行動あたりの報酬（お金）
    self.assertEqual(per(b) / per(a), WORLD["quest_ranks"][2]["reward"] / WORLD["quest_ranks"][0]["reward"])
    self.assertEqual(b["reward"]["item"], WORLD["quest_ranks"][2]["item"])
    name = WORLD["monsters"][b["monster"]]["name"]
    self.assertEqual(b["name"], f"{name}の討伐")  # 名前は「{物の怪}の討伐」
    self.assertTrue(G.quest_text(WORLD, b).startswith(f"★★★ {name}の討伐（"))
    self.assertIn(name, b["text"])  # 説明は町の困りごとと ★ ごとの頼み方から作る
    hs = WORLD["hunts"]
    self.assertTrue(any(p in b["text"] for p in hs["places"]["edo"] + hs["places"]["_any"]), b["text"])

  def test_reward_is_gold_by_cost_and_delivery_pays_more(self):
    base, mult = WORLD["quest_reward"], [r["reward"] for r in WORLD["quest_ranks"]]
    self.assertEqual(base["exp"], 0)  # 依頼の報酬はお金だけ（経験値は物の怪を倒したときだけ）
    for town, qs in WORLD["town_quests"].items():
      for q in qs:
        x = G.make_town_quest(WORLD, q, town, START)
        rate = base["deliver_rate"] if q["type"] == "deliver" else 1  # 配達は 1 行動あたりのお金が多い
        self.assertEqual(x["reward"]["exp"], 0, q["id"])
        if x.get("party"):  # 大物の達成報酬は、★と行動力によらない決まった額（#297）
          self.assertEqual(x["reward"]["gold"], base["party_gold"]["elite"], q["id"])
          continue
        self.assertEqual(x["reward"]["gold"], round(base["gold"] * x["cost"] * mult[q["rank"] - 1] * rate), q["id"])

  def test_hunt_rank_by_level_and_count(self):
    cases = {(7, 1): 1, (5, 2): 1, (2, 5): 1, (6, 2): 2, (3, 5): 2, (12, 1): 2, (10, 3): 2, (11, 3): 3, (15, 5): 3}
    for (lv, n), rank in cases.items():  # 点数 = Lv ×（数 + 1）。15 以下 ★、40 以下 ★★、それより上 ★★★
      self.assertEqual(G.hunt_rank(WORLD, lv, n), rank, (lv, n))
    t = next(t for t in WORLD["quests"] if t["type"] == "hunt")
    for rank in (1, 2, 3):
      for i in range(40):
        q = G.make_quest(WORLD, t, "edo", START, random.Random(i), rank)
        self.assertEqual(q["rank"], rank)  # ほしい ★ の討伐を作る
        self.assertEqual(G.hunt_rank(WORLD, WORLD["monsters"][q["monster"]]["level"], q["count"]), rank)
        self.assertTrue(1 <= q["count"] <= 5)
    seen = {G.make_quest(WORLD, t, "edo", START, random.Random(i), 4)["rank"] for i in range(20)}
    self.assertEqual(seen, {3})  # ★★★★ は作れないので ★★★ に下げる（★★★★ は WORLD・RAID 用）
    world = copy.deepcopy(WORLD)  # Lv8 以上の物の怪しかいない道では ★ は作れないので、★★ に上げて作る
    for info in world["road_info"].values():
      info["monsters"] = [(m, w) for m, w in info["monsters"] if world["monsters"][m]["level"] >= 8]
    self.assertEqual(G.make_quest(world, t, "edo", START, random.Random(0), 1)["rank"], 2)

  def test_rank_falls_back_to_what_the_town_has(self):
    for i in range(60):  # 町に大物を受けられるもののふがいなければ、★★★★ の大物の依頼は出ない
      for q in G.draw_quests(WORLD, "odawara", START + timedelta(days=i), 1, 3, levels=[]):
        self.assertLessEqual(q["rank"], 3)  # 共通の依頼では ★★★★ は作らない（★★★ に下げる）

  def test_hunt_report_gives_reward(self):
    state = play(1, actions=0)
    quest = a_hunt()
    quest["progress"] = quest["count"]
    state["quest"] = quest
    gold = state["hero"]["gold"]
    with mock.patch.object(G.Day, "shop"):  # 買い物はしない
      day_of(state).visit_town(TOWN)
    self.assertIsNone(state["quest"])
    self.assertEqual(state["season_stats"]["quests_done"], 1)
    self.assertEqual((state["season_stats"]["hunts_done"], state["season_stats"]["delivers_done"]), (1, 0))  # #396
    self.assertGreaterEqual(state["hero"]["gold"], gold + quest["reward"]["gold"])

  def test_deliver_completes_on_arrival(self):
    state = play(1, actions=0)
    to = WORLD["towns"][1]
    state["quest"] = {
      "type": "deliver",
      "name": "配達",
      "template": "deliver",
      "town": TOWN,
      "place": to,
      "report": to,
      "monster": None,
      "count": 1,
      "progress": 0,
      "level": [1, 5],
      "deadline": "2099-01-01",
      "reward": {"exp": 5, "gold": 5, "item": None},
    }
    day_of(state).visit_town(to)
    self.assertIsNone(state["quest"])
    self.assertEqual(state["home_town"], to)
    self.assertEqual((state["season_stats"]["hunts_done"], state["season_stats"]["delivers_done"]), (0, 1))  # #396

  def test_same_quest_is_not_taken_twice_a_day(self):
    state = play(1, actions=0)
    state["hero"]["level"] = 99  # どの依頼も合わない…ことがないよう、高札の依頼をすべて受けられるようにする
    quests = G.board(WORLD, TOWN, START, 1)
    state["hero"]["level"] = max((q["level"][0] for q in quests if q["level"]), default=1)
    day = day_of(state)
    ids = []
    for _ in range(len(quests) + 1):
      state["quest"] = None
      day.take_quest(TOWN)
      if state["quest"]["type"] != "patrol":
        ids.append(state["quest"]["id"])
    self.assertEqual(len(ids), len(set(ids)))
    self.assertEqual(state["quest"]["type"], "patrol")  # 受けられる依頼が尽きたら見回り

  def test_quests_taken_by_others_cannot_be_taken(self):
    guild = G.new_guild()
    a, b = play(1, "a", actions=0), play(1, "b", actions=0)
    town = a["place"]
    b["place"] = town
    G.refresh_guild(WORLD, guild, START, 1)
    posted = [e["id"] for e in guild["towns"][town]]
    self.assertEqual(len(posted), G.quests_per_day(WORLD, town))
    a["hero"]["level"] = b["hero"]["level"] = 99
    a["personality"] = b["personality"] = None  # 性格の Lv の範囲で選り好みしない（高札の決まりだけを見る）
    ids = []
    for state in [a, b] * len(posted):
      if len(ids) == len(posted):
        break
      state["quest"] = None
      G.Day(WORLD, state, START, random.Random(len(ids)), guild).take_quest(town)
      ids.append(state["quest"]["id"])
    self.assertEqual(sorted(ids), sorted(posted))  # 全部の依頼が 1 度ずつ受けられた
    # 何人かで受ける大物の依頼は、受けた人を members に入れる（ほかは holder）
    held = {h for e in guild["towns"][town] for h in (e.get("members") or [e["holder"]])}
    self.assertEqual(held, {"a", "b"})
    self.assertTrue(all(e["status"] == "held" for e in guild["towns"][town] if e.get("party", 1) == 1))
    self.assertTrue(all(k not in a["quest"] for k in G.GUILD_FIELDS))  # もののふの依頼には高札の項目を持たせない
    a["quest"] = None
    day = G.Day(WORLD, a, START, random.Random(0), guild)
    day.take_quest(town)  # もう残っていない
    self.assertEqual(a["quest"]["type"], "patrol")
    self.assertIn("旅に出る", day.events[-1])

  def test_quests_per_day_depends_on_the_town(self):
    self.assertEqual(G.quests_per_day(WORLD, "kyoto"), 6)
    self.assertEqual(G.quests_per_day(WORLD, "imaicho"), 3)
    self.assertTrue(
      all(
        G.quests_per_day(WORLD, t) == WORLD["places"][t]["quests_per_day"]
        for t, p in WORLD["places"].items()
        if p["type"] == "town"
      )
    )  # どの町にも書いてある

  def test_taken_quests_reset_the_next_day(self):
    state = play(1, actions=1)
    self.assertTrue(state["taken"])
    G.advance(WORLD, state, START + timedelta(days=1), 0)
    self.assertEqual(state["taken"], [])

  def test_patrol_travels_to_a_neighbor(self):
    state = G.new_state(WORLD)
    for seed in range(10):
      trip = G.patrol(WORLD, state, random.Random(seed))
      self.assertIn(trip["place"], WORLD["neighbors"][state["place"]])
      self.assertIsNone(trip["report"])

  def test_patrol_ends_on_arrival(self):
    state = play(1, actions=0)
    to = WORLD["neighbors"][state["place"]][0]
    state["quest"] = G.patrol(WORLD, state, random.Random(0)) | {"place": to}
    day_of(state).visit_town(to)
    self.assertEqual(state["quest"]["progress"], 1)

  def test_suitable(self):
    q = {"level": [10, 10]}
    self.assertFalse(G.suitable(q, 1))
    self.assertTrue(G.suitable(q, 10))
    self.assertTrue(G.suitable(q, 30))  # 物の怪の強さはどこでも同じなので、弱い依頼も受ける


class BattleAndItemTest(unittest.TestCase):
  def test_fall_fails_quest_and_returns_to_town(self):
    state = play(1, actions=0)
    state["quest"] = a_hunt()
    state["road"] = {"to": state["quest"]["place"], "left": 1}
    day = day_of(state)
    day.fall()
    self.assertEqual(state["place"], state["home_town"])
    self.assertIsNone(state["quest"])
    self.assertEqual(state["season_stats"]["deaths"], 1)
    self.assertEqual(state["hero"]["hp"], G.stats(WORLD, state)["max_hp"])

  def low_hp_on_road(self, origin, to, left):
    state = G.new_state(WORLD)
    state.update(season=1, place=origin, road={"to": to, "left": left})
    state["hero"].update(hp=1, potions=0)
    return state

  def test_keeps_going_on_the_road_when_hp_is_low(self):
    # 甲府 →（3 行動）→ 長野 の 1 歩目。HP 1・丸薬なしでも引き返さずに進む
    state = self.low_hp_on_road("kofu", "nagano", 3)
    day = day_of(state)
    day.road_event = lambda a, b, stroll=False: True  # 道の出来事は何も起きない
    day.act()
    self.assertEqual((state["place"], state["road"]), ("kofu", {"to": "nagano", "left": 2}))
    self.assertFalse(any("引き返" in e for e in day.events))

  def test_start_town_is_random_per_hero_and_season(self):
    towns = {G.start_town(WORLD, f"h{i}", None) for i in range(30)}
    self.assertEqual(towns, set(WORLD["starts"]))  # どの候補の町からも始まる
    self.assertEqual(G.start_town(WORLD, "h1", 1), G.start_town(WORLD, "h1", 1))
    state = G.new_state(WORLD, "h7")
    self.assertEqual(state["place"], G.start_town(WORLD, "h7", None))
    G.advance(WORLD, state, START, 0)
    self.assertEqual(state["place"], G.start_town(WORLD, "h7", None))  # 最初のシーズンは登録した町から

  def test_strong_monster_beats_a_new_hero(self):
    state = G.new_state(WORLD)
    state["hero"]["potions"] = 0
    self.assertFalse(day_of(state).battle(STRONG))

  def test_best_item_is_equipped(self):
    state = G.new_state(WORLD)
    state.update(personality="diligent", trait="versatile")  # 自在（得意なし）: 同じ ★ なら ID の順
    state["inventory"] = {"wooden_helm": 1, "iron_helm": 1, "steel_sword": 1}  # 頭の品はどちらも ★ で 400文
    worn = G.equipment(WORLD, state)
    self.assertEqual((worn["weapon"], worn["helmet"], worn["accessory"]), ("steel_sword", "iron_helm", None))
    s, base = G.stats(WORLD, state), G.stats(WORLD, state, gear=False)
    self.assertEqual(s["ki"], base["ki"] + 1)  # 鉢金は〔気力 +1〕（#483）
    self.assertEqual(s["atk"], base["atk"] + 1)  # 業物の太刀は〔攻撃 +1〕
    self.assertEqual(s["def"], base["def"])
    state.update(trait="elusive")  # 空蝉: 見切りの上がる編笠（#244）
    self.assertEqual(G.equipment(WORLD, state)["helmet"], "wooden_helm")
    state.update(trait="strong")  # 怪力: 頭には攻撃の上がる品がないので、ID の順
    self.assertEqual(G.equipment(WORLD, state)["helmet"], "iron_helm")

  def test_rare_item_is_recorded(self):
    state = G.new_state(WORLD)
    day = day_of(state)
    day.obtain("steel_sword", "宝箱から")
    self.assertEqual(state["season_stats"]["rares"], ["steel_sword"])
    self.assertIn("★★「業物の太刀」", day.events[0])
    day.obtain("iron_sword", "宝箱から")
    self.assertIn("宝箱から★「打刀」を手に入れた", day.events[1])  # ふつうの装備も ★
    self.assertFalse(day.events[1].endswith("！"))  # ！はレアだけ
    self.assertIn("装備した", day.events[0])

  def test_rares_drop_only_from_their_towns(self):
    world = with_rares()
    day = G.Day(world, G.new_state(world), START, random.Random("t"))  # Lv.1 でも出る（レベルの制限はない）
    self.assertEqual({day.draw([["legendary", 1]], "edo") for _ in range(50)}, {"x_legend"})
    self.assertEqual({day.draw([["epic", 1]], "edo") for _ in range(50)}, {"x_epic"})
    # 小田原には epic・legendary がないので、rare（鍬形の兜）まで下げる
    self.assertEqual({day.draw([["legendary", 1]], "odawara") for _ in range(20)}, {"steel_helm"})
    self.assertEqual({day.draw([["rare", 1]], None) for _ in range(20)}, {None})  # 宝箱（町なし）では出ない
    commons = {day.draw([["common", 1]]) for _ in range(300)}
    sold = {iid for t in WORLD["towns"] for iid in WORLD["places"][t]["shop"]}  # 開放した町の店の品だけ
    self.assertEqual(commons, sold)
    self.assertIsNone(day.draw([["none", 1]]))
    self.assertEqual(day.draw([["x_legend", 1]], "edo"), "x_legend")
    self.assertIsNone(day.draw([["x_legend", 1]], "nagano"))  # ID を直接書いても、その町のものだけ
    self.assertEqual(day.draw([["iron_sword", 1]], "nagano"), "iron_sword")

  def test_items_sold_only_in_closed_towns_do_not_drop(self):
    raw = W.load_raw()
    raw["items"].append({"id": "x_far", "name": "遠くの剣", "slot": "weapon", "rarity": "common", "atk": 1, "price": 1})
    next(p for p in raw["map"]["places"] if p["id"] == "kyoto")["shop"].append("x_far")  # 開放していない京都だけで売る
    world = W.build(raw)
    day = G.Day(world, G.new_state(world), START, random.Random("t"))
    self.assertNotIn("x_far", world["region_items"])
    self.assertNotIn("x_far", {day.draw([["common", 1]]) for _ in range(300)})
    self.assertIsNone(day.draw([["x_far", 1]], "edo"))  # ID を直接書いても出ない

  def test_every_town_gives_something_for_every_rarity(self):
    world = copy.deepcopy(WORLD)
    world["season"]["rare_drops"] = True
    day = G.Day(world, G.new_state(world), START, random.Random("t"))
    for town in world["towns"]:
      for rarity in world["rarities"]:
        self.assertIsNotNone(day.draw([[rarity, 1]], town), (town, rarity))

  def test_rare_drops_can_be_stopped(self):
    world = with_rares()
    world["season"]["rare_drops"] = False
    day = G.Day(world, G.new_state(world), START, random.Random("t"))
    for key in ("rare", "epic", "legendary", "x_epic"):  # レアは当たっても何も出ない（ID を直接書いても）
      self.assertEqual({day.draw([[key, 1]], "edo") for _ in range(20)}, {None}, key)
    self.assertIsNotNone(day.draw([["common", 1]], "edo"))  # common は出る

  def test_quest_reward_uses_the_quest_town(self):
    world = with_rares()
    state = play(1, actions=0)
    quest = a_hunt() | {"progress": 99, "town": "edo", "reward": {"exp": 0, "gold": 0, "item": [["legendary", 1]]}}
    state["quest"] = quest
    G.Day(world, state, START, random.Random("t")).report(quest)
    self.assertIn("x_legend", ids(state))

  def test_rarity_marks_follow_the_rarities(self):
    self.assertEqual([G.rarity_mark(WORLD, r) for r in WORLD["rarities"]], ["★", "★★", "★★★", "★★★★"])
    world = {**WORLD, "rarities": WORLD["rarities"] + ["mythic"]}  # 増やしても ★ が 1 つずつ増える
    self.assertEqual(G.rarity_mark(world, "mythic"), "★★★★★")

  def test_four_slots_are_equipped(self):
    self.assertEqual(W.SLOTS, ("weapon", "helmet", "shield", "accessory"))  # 胴の部位の ID は shield のまま
    state = G.new_state(WORLD)
    state["inventory"] = {"iron_sword": 1, "iron_helm": 1, "iron_shield": 1, "lifeblood_charm": 1, "wooden_shield": 1}
    worn = G.equipment(WORLD, state)
    # 同じ ★ は ID の順
    self.assertEqual(list(worn.values()), ["iron_sword", "iron_helm", "iron_shield", "lifeblood_charm"])
    s, base = G.stats(WORLD, state), G.stats(WORLD, state, gear=False)
    self.assertEqual(  # 打刀〔攻撃 +1〕・鉢金〔気力 +1〕・鎖帷子〔見切り +1〕（#483）
      (s["atk"] - base["atk"], s["ki"] - base["ki"], s["eva"] - base["eva"], s["def"] - base["def"]), (1, 1, 1, 0)
    )
    self.assertEqual(s["max_hp"], G.hp_of(WORLD, base["vit"] + 1))  # 延命の御守は〔体力 +1〕（HP +10）

  def test_same_rarity_items_follow_the_trait(self):
    state = G.new_state(WORLD)
    state["inventory"] = {"iron_axe": 1, "iron_sword": 1}  # 鉞〔体力 +1〕と打刀〔攻撃 +1〕。どちらも ★ で 400文
    state.update(personality="diligent", trait="versatile")  # 自在（得意なし）: ID の順
    self.assertEqual(G.equipment(WORLD, state)["weapon"], "iron_axe")
    state.update(trait="strong")  # 怪力: 攻撃の上がる打刀（#244・#483）
    self.assertEqual(G.equipment(WORLD, state)["weapon"], "iron_sword")
    for p in WORLD["season"]["personalities"]:  # どの性格でも同じ（#499: 性格の装備の選び方はなくした）
      self.assertEqual(G.equipment(WORLD, dict(state, personality=p))["weapon"], "iron_sword", p)
    state.update(trait="sturdy")  # 頑丈: 体力の上がる鉞
    self.assertEqual(G.equipment(WORLD, state)["weapon"], "iron_axe")
    key = lambda iid: G.gear_key(WORLD, WORLD["items"][iid], state)  # noqa: E731
    self.assertGreater(key("steel_shield"), key("iron_axe"))  # ★ の多さが先
    self.assertEqual(key("iron_axe"), (0, 1))  # ★ の位・得意な能力のスキルの値（#499: 値段では比べない）

  def test_extra_stat_skills_add_to_the_stats(self):
    state = G.new_state(WORLD)
    state["inventory"] = [{"id": "steel_sword", "skill": "stat_dex"}]  # 業物の太刀〔攻撃 +1〕に追加の〔器用さ +1〕
    s, base = G.stats(WORLD, state), G.stats(WORLD, state, gear=False)
    self.assertEqual((s["atk"], s["dex"]), (base["atk"] + 1, base["dex"] + 1))
    self.assertEqual(G.gear_bonus(WORLD, state["inventory"][0]), {"atk": 1, "dex": 1})
    self.assertEqual(G.equipment_skill_note(WORLD, state["inventory"][0]), "〔攻撃 +1〕〔追加 器用さ +1〕")
    # 固定と同じ能力のスキルは追加に付かない（付いていても重ねて効かない）
    state["inventory"] = [{"id": "steel_sword", "skill": "stat_atk"}]
    self.assertEqual(G.gear_bonus(WORLD, state["inventory"][0]), {"atk": 1})


class RoadTest(unittest.TestCase):
  def test_road_battles_have_one_monster(self):
    state = play(1, actions=0)
    state["hero"].update(max_hp=999, hp=999)
    world = copy.deepcopy(WORLD)
    world["season"]["road_events"] = {"battle": 1}
    day = G.Day(world, state, START, random.Random(0))
    day.gain_exp = lambda exp: None  # レベルが上がると HP が戻るので、育てない
    town = state["place"]
    for _ in range(10):  # 道の戦いは 1 体だけ（何体かと戦うのは討伐の依頼だけ）
      before = len(day.events)
      self.assertTrue(day.road_event(town, world["neighbors"][town][0]))
      self.assertEqual(sum("を倒した" in e for e in day.events[before:]), 1)

  def test_encounters_follow_the_hero_level(self):
    road = WORLD["road_info"][("nagano", "kofu")]["monsters"]
    lv = WORLD["monsters"]
    for level in (1, 5, 8, 15, 18, 20):
      got = G.encounters(WORLD, road, level)
      levels = {lv[m]["level"] for m, _ in got}
      if level <= 18:  # Lv18 なら Lv15〜19（Lv15 がいる）
        self.assertTrue(levels and all(level - 3 <= x <= level + 1 for x in levels), (level, levels))
      else:  # 道の物の怪は Lv15 まで。Lv17〜21 にはいないので、いちばん近い Lv15
        self.assertEqual(levels, {15})
      self.assertEqual([m for m, _ in got], [m for m, _ in road if m in dict(got)])  # 道の並びのまま

      def share(pairs, got=got):  # 地方ごとの割合（残った物の怪のいる地方だけで比べる）
        areas = {lv[m]["area"] for m, _ in got}
        out = {}
        for m, w in pairs:
          if lv[m]["area"] in areas:
            out[lv[m]["area"]] = out.get(lv[m]["area"], 0) + w
        return {t: round(v / sum(out.values()), 6) for t, v in out.items()}

      self.assertEqual(share(got), share(road), level)  # 地方ごとの割合は道のまま
    self.assertEqual({lv[m]["level"] for m, _ in G.encounters(WORLD, road, 1)}, {1, 2})

  def test_hunt_targets_spread_over_levels(self):
    # 共通の討伐の依頼で狙う物の怪の Lv は、その ★ になる Lv から均等に選ぶ（平原に多い Lv にかたよらない）
    t = next(t for t in WORLD["quests"] if t["type"] == "hunt")
    levels = {G.make_quest(WORLD, t, "edo", START, random.Random(i), 2)["monster"] for i in range(300)}
    lv = {WORLD["monsters"][m]["level"] for m in levels}
    self.assertGreater(len(lv), 5)  # ★★ になる Lv（3〜20 の点数になる Lv）の物の怪がいろいろ出る

  def test_every_road_has_monsters_for_every_level(self):
    top = max(WORLD["monsters"][m]["level"] for i in WORLD["road_info"].values() for m, _ in i["monsters"])
    for (a, b), info in WORLD["road_info"].items():  # 平原はどの道にもあるので、Lv1〜15 のどのもののふにも相手がいる
      for level in range(1, top + 1):
        levels = {WORLD["monsters"][m]["level"] for m, _ in G.encounters(WORLD, info["monsters"], level)}
        self.assertTrue(all(level - 3 <= x <= level + 1 for x in levels), (a, b, level, levels))

  def test_every_step_on_a_road_has_an_event_and_arrival_visits_the_town(self):
    state = play(1, actions=0)
    to = WORLD["neighbors"][state["place"]][0]
    state["quest"] = G.patrol(WORLD, state, random.Random(0)) | {"place": to}
    day = day_of(state)
    steps = WORLD["roads"][(state["place"], to)]
    for _ in range(steps):
      before = len(day.events)
      self.assertTrue(day.act())
      self.assertGreater(len(day.events), before)  # 1 行動ごとに何か起きる
    self.assertEqual((state["place"], state["road"]), (to, None))
    self.assertTrue(any("に着いた" in e for e in day.events))

  def test_deliver_to_the_town_you_are_in_completes(self):
    state = play(1, actions=0)
    town = state["place"]
    state["quest"] = {
      "type": "deliver",
      "name": "配達",
      "template": "deliver",
      "town": "x",
      "place": town,
      "report": town,
      "monster": None,
      "count": 1,
      "progress": 0,
      "level": [1, 1],
      "deadline": "2099-01-01",
      "reward": {"exp": 1, "gold": 1, "item": None},
    }
    day = day_of(state)
    self.assertTrue(day.act())
    self.assertEqual(state["season_stats"]["quests_done"], 1)

  def test_hunt_takes_go_hunt_and_back(self):
    state = play(1, actions=0)
    state.update(place="kofu", home_town="kofu")  # 甲府から出る道は、どれも 3 行動
    quest = next(  # 長い道（3 行動）の、弱い物の怪の討伐（道の長さによらず 3 行動になるか）
      q
      for i in range(200)
      for q in [common_hunt(state["place"], 1, i)]
      if WORLD["roads"][(q["report"], q["place"])] >= 3 and WORLD["monsters"][q["monster"]]["level"] <= 2
    )
    town, road = quest["report"], WORLD["roads"][(quest["report"], quest["place"])]
    self.assertEqual(road, 3)
    self.assertEqual(quest["steps"], [["go", 1], ["hunt", 1], ["back", 1]])  # 道の長さによらず、何体いても 3 行動
    self.assertEqual(quest["cost"], 3)
    state["quest"] = quest
    day = day_of(state)
    target = WORLD["monsters"][quest["monster"]]["name"]
    weak = {"vit": 0.01, "atk": 0.01}  # 道の物の怪を弱くして負けないようにし、段取りどおりに進むか確かめる
    with mock.patch.dict(WORLD["season"]["combat"]["monsters"]["road"], mult=weak):
      for _ in range(quest["cost"]):
        self.assertIsNotNone(state["quest"])
        self.assertTrue(day.act())
        self.assertEqual(state["place"], town)  # 町からは動かない（狩り場は町の近く）
    self.assertIsNone(state["quest"])  # ちょうど必要な行動力で終わる
    self.assertEqual(sum(f"{target}" in e and "を倒した" in e for e in day.events), quest["count"])
    self.assertEqual(state["season_stats"]["quests_done"], 1)

  def test_one_quest_a_day_then_stroll(self):
    state = play(1, actions=0)
    state["personality"] = "brave"  # 残りの行動は散策
    state["hero"].update(max_hp=999, hp=999)
    town = state["place"]
    quest = next(
      q for i in range(50) for q in [common_hunt(town, 1, i)] if WORLD["monsters"][q["monster"]]["level"] <= 2
    )
    state.update(quest=quest, taken=["x"])
    day = day_of(state)
    for _ in range(quest["cost"] + 3):
      self.assertTrue(day.act())
    self.assertIsNone(state["quest"])  # 終わったあと、その日はもう受けない
    self.assertTrue(any("の周りを散策した" in e for e in day.events))

  def test_deliver_cost_is_the_distance(self):
    t = next(x for x in WORLD["quests"] if x["type"] == "deliver")
    quests = [G.make_quest(WORLD, t, "edo", START, random.Random(i), r) for i in range(40) for r in (1, 2, 3)]
    for q in quests:
      self.assertEqual(q["cost"], WORLD["dist"]["edo"][q["place"]])
    nagano = next(q for q in quests if q["place"] == "nagano")
    self.assertGreater(nagano["cost"], WORLD["roads"].get(("edo", "nagano"), 0))  # 直接の道はなく、経由する

  def test_delivery_rank_danger_and_cargo(self):
    cases = {(2, 0): 1, (4, 0): 1, (2, 1): 1, (6, 0): 2, (4, 1): 2, (2, 2): 2, (6, 1): 3, (4, 2): 3, (6, 2): 3}
    for (d, danger), rank in cases.items():  # 点数 = 距離 ×（危なさ + 1）。4 以下 ★、8 以下 ★★、それより上 ★★★
      self.assertEqual(G.deliver_rank(WORLD, d, danger), rank, (d, danger))
    t = next(x for x in WORLD["quests"] if x["type"] == "deliver")
    dv = WORLD["deliveries"]
    for rank in (1, 2, 3):
      for i in range(30):
        q = G.make_quest(WORLD, t, "edo", START, random.Random(i), rank)
        self.assertEqual(q["rank"], rank)
        self.assertEqual(G.deliver_rank(WORLD, q["cost"], q["danger"]), rank)
        self.assertIn(q["cargo"], dv["cargo"]["edo"][q["danger"]] + dv["cargo"]["_any"][q["danger"]])
        self.assertEqual(q["name"], f"{q['cargo']}の配達")
        self.assertIn(q["cargo"], q["text"])
        self.assertIn(WORLD["places"][q["place"]]["name"], q["text"])
        self.assertEqual(q.get("min_level", 0), dv["dangers"][q["danger"]]["min_level"])  # 危なさ 2 は Lv5 から
        self.assertEqual(q["reward"]["exp"], 0)

  def test_dangerous_delivery_needs_its_min_level(self):
    """危なさ 2 の配達は Lv5 から受ける。危なさ 0・1 は Lv1 でも受ける。配達の Lv の範囲は見ない（#504）。"""
    t = next(x for x in WORLD["quests"] if x["type"] == "deliver")
    found = {}
    for i in range(200):
      q = G.make_quest(WORLD, t, "edo", START, random.Random(i), 3 if i % 2 else 1)
      found.setdefault(q["danger"], q)
    self.assertEqual(set(found), {0, 1, 2})
    for danger, start in ((0, 1), (1, 1), (2, 5)):
      q = found[danger]
      for personality, levels in (("brave", [None, 3]), ("careful", [None, 0]), (None, None)):
        self.assertEqual(G.suitable(q, start, levels), True, (danger, personality))
        if start > 1:
          self.assertFalse(G.suitable(q, start - 1, levels), (danger, personality))
      state = G.new_state(WORLD, "h")
      state["personality"] = "careful"
      for level in range(max(1, start - 1), start + 1):  # 高札の選び方（範囲に合わないときの選び直しを含む）でも同じ
        state["hero"]["level"] = level
        picked = G.pick_quest(WORLD, [dict(q, status="open", id="q1")], state, random.Random(0))
        self.assertEqual(picked is not None, level >= start, (danger, level))

  def test_delivery_danger_raises_monster_levels_on_the_way(self):
    t = next(x for x in WORLD["quests"] if x["type"] == "deliver")
    quest = next(
      q for i in range(200) for q in [G.make_quest(WORLD, t, "edo", START, random.Random(i), 3)] if q["danger"] == 2
    )
    state = G.new_state(WORLD)
    state.update(season=1, place="edo", quest=quest)
    state["hero"]["level"] = 6
    day = G.Day(WORLD, state, START, random.Random(0))
    self.assertEqual(day.danger_shift(), 4)  # 運んでいる間は、出会う物の怪の Lv を 4 上げる
    quest["progress"] = 1
    self.assertEqual(day.danger_shift(), 0)  # 届けたあとは上げない
    state["quest"] = None
    self.assertEqual(day.danger_shift(), 0)

  def test_sea_route_has_monsters_of_its_sea(self):
    world = everything_open()
    (a, b), info = next((k, i) for k, i in world["road_info"].items() if i["kind"] == "sea")
    state = G.new_state(world)
    state.update(season=1, place=a)
    day = G.Day(world, state, START, random.Random("sea"))
    for _ in range(30):
      day.road_event(a, b)
    names = {
      m["name"] for m in world["monsters"].values() if m.get("sea") == info["sea"]
    }  # 航路は、その海域の物の怪（#347）
    fought = [e for e in day.events if "を倒した" in e]
    self.assertTrue(fought)
    self.assertTrue(all(any(n in e for n in names) for e in fought), fought)


class AfterBattleTraitTest(unittest.TestCase):
  """戦いのあとに効く性質: 化かし・呼び寄せ・祟り（#370）と、それを破るスキル。
  確率は 0.999 にして必ず起こし、物の怪は弱くして必ず勝つ。"""

  def setUp(self):
    self.patches = [
      mock.patch.dict(WORLD["traits"]["trick"], value=0.999),
      mock.patch.dict(WORLD["traits"]["summon"], value=0.999),
    ]
    for p in self.patches:
      p.start()

  def tearDown(self):
    for p in self.patches:
      p.stop()

  def hero(self, inventory=(), seed="a", today=START):
    state = G.new_state(WORLD, "h")
    state["hero"]["level"] = 15
    G.set_max_hp(WORLD, state)
    state["hero"].update(hp=G.stats(WORLD, state)["max_hp"], potions=3)
    state["inventory"] = gear(*inventory)
    return day_of(state, d=today, seed=seed)

  def foe(self, trait):
    return dict(WORLD["monsters"]["wild_dog"], trait=trait)

  def road_fight(self, day, trait, stroll=False, go=False, kind="battle", run=None, **kw):
    """道の出来事で、trait の弱い物の怪と必ず戦う（kind は出来事の種類）。go なら、となりの町への道に出て 1 行動進む
    （返り値は道）。run を渡すと、道の出来事の代わりに run() を呼ぶ（依頼の段取りなど）。"""
    monster = dict(self.foe(trait), id="test_foe")
    with (
      mock.patch.dict(WORLD["monsters"], test_foe=monster),
      mock.patch.object(G, "encounters", return_value=[("test_foe", 1)]),
      mock.patch.object(day, "event_weights", return_value={kind: 1}),
    ):
      if run:
        self.assertTrue(run())
        return None
      if go:
        town = day.state["place"]
        to = next(b for (a, b), n in WORLD["roads"].items() if a == town and n >= 2)
        self.assertTrue(day.go(to))
        return day.state["road"], WORLD["roads"][(town, to)]
      town = day.state["place"]
      self.assertTrue(day.road_event(town, WORLD["neighbors"][town][0], stroll=stroll, **kw))
    return None

  def test_trick_makes_the_hero_lose_the_way_on_the_road(self):
    day = self.hero()
    road, length = self.road_fight(day, "trick", go=True)
    self.assertEqual(road["left"], length)  # 1 行動進んだのに、道の残りが減っていない
    self.assertTrue(any("道に迷った" in e for e in day.events))
    day = self.hero(inventory=(("iron_helm", "pathfinder"),))
    road, length = self.road_fight(day, "trick", go=True)
    self.assertEqual(road["left"], length - 1)  # 道しるべ: 迷わない
    self.assertFalse(any("道に迷った" in e for e in day.events))

  def test_trick_does_nothing_on_a_stroll_or_a_hunt(self):
    day = self.hero()
    self.road_fight(day, "trick", stroll=True)
    self.assertFalse(day.lost_way)
    self.assertTrue(day.battle(self.foe("trick")))  # 討伐の連戦（道の出来事でない戦い）
    self.assertFalse(day.lost_way)

  def test_trick_on_the_way_to_a_hunt_holds_the_quest_back(self):
    day = self.hero()
    quest = dict(common_hunt(day.state["place"], 1, 0), steps=[["go", 2], ["hunt", 1], ["back", 2]], away=0, progress=0)
    self.road_fight(day, "trick", run=lambda: day.hunt_step(quest))
    self.assertEqual((quest["away"], quest["steps"][0]), (0, ["go", 2]))  # 迷って、狩り場に近づいていない
    self.assertFalse(day.lost_way)
    day = self.hero()
    quest = dict(common_hunt(day.state["place"], 1, 0), steps=[["back", 2]], away=2, progress=1, party=2)
    self.road_fight(day, "trick", run=lambda: day.hunt_step(quest))  # 何人かで受ける依頼の帰りでは迷わない
    self.assertEqual((quest["away"], quest["steps"][0]), (1, ["back", 1]))
    day = self.hero()
    self.road_fight(day, "trick", can_lose_way=False)  # 何人かで受ける依頼の行き帰りでは迷わない
    self.assertFalse(day.lost_way)
    self.assertFalse(any("道に迷った" in e for e in day.events))

  def test_summon_brings_one_more_foe(self):
    day = self.hero()
    kills = day.state["season_stats"]["kills"]
    self.road_fight(day, "summon")
    self.assertEqual(day.state["season_stats"]["kills"] - kills, 2)  # 呼ばれた 1 体は呼ばない
    self.assertEqual(sum("もう 1 体現れた" in e for e in day.events), 1)
    self.assertEqual(sum("仲間を呼んだ" in e for e in day.events), 1)
    day = self.hero(inventory=(("iron_sword", "silence"),))
    kills = day.state["season_stats"]["kills"]
    self.road_fight(day, "summon", stroll=True)
    self.assertEqual(day.state["season_stats"]["kills"] - kills, 1)  # 口封じ: 呼ばない
    day = self.hero()
    kills = day.state["season_stats"]["kills"]
    self.road_fight(day, "summon", stroll=True, kind="strong_battle")  # 散策の強い物の怪は呼ばない
    self.assertEqual(day.state["season_stats"]["kills"] - kills, 1)
    day = self.hero()
    kills = day.state["season_stats"]["kills"]
    self.assertTrue(day.battle(self.foe("summon")))  # 討伐の連戦では呼ばない
    self.assertEqual(day.state["season_stats"]["kills"] - kills, 1)


class PartyBattleTest(unittest.TestCase):
  """何人かで力を合わせて戦う（#72）。1 人なら Day.battle と同じ戦い。"""

  def party(self, n, level=20, personality="careful", potions=3, seed="p"):
    days = []
    for k in range(n):
      state = G.new_state(WORLD, f"h{k}")
      state.update(personality=personality)
      state["hero"]["level"] = level
      G.set_max_hp(WORLD, state)
      state["hero"].update(hp=G.stats(WORLD, state)["max_hp"], potions=potions, exp=0)
      days.append(day_of(state, seed=f"{seed}{k}"))
    return days

  def test_solo_is_the_same_as_battle(self):
    boss = WORLD["monsters"]["den_lord"]
    for seed in range(20):
      a, b = self.party(1, level=15, seed=seed), self.party(1, level=15, seed=seed)
      self.assertEqual(a[0].battle(dict(boss)), G.party_battle(b, dict(boss)))
      self.assertEqual((a[0].state["hero"], a[0].events), (b[0].state["hero"], b[0].events))

  def test_skills_of_the_gear_for_the_battle_work_after_winning(self):
    # 毒の物の怪には、毒よけの御守に着け替えて戦う。勝ったあとの毒も、着け替えた御守のスキルで防ぐ（ふだんの御守ではない）
    for seed in range(10):
      state = self.party(1, level=15, seed=seed)[0].state
      state["inventory"] = [
        {"id": "lifeblood_charm", "skill": "stat_atk"},
        {"id": "soaring_leaf_charm", "skill": "antidote"},
      ]  # 同じ ★ でどちらも追加スキル付きなら、ID の順で延命の御守がふだんの御守
      self.assertNotEqual(extra(G.worn(WORLD, state)["accessory"]), "antidote")  # ふだんは毒よけではない
      day = day_of(state, seed=seed)
      self.assertTrue(day.battle(dict(WORLD["monsters"]["venom_moth"])))
      self.assertFalse(any("毒で HP" in e for e in day.events), day.events)
      self.assertIsNone(day.gear)

  def test_only_the_one_who_finishes_gets_the_inspiration_bonus(self):
    boss = WORLD["monsters"]["den_lord"]
    days = self.party(3, seed="i")
    for d in days:  # 悟り: とどめの一撃が会心なら経験値が増える
      d.state["inventory"] = [{"id": "iron_sword", "skill": "inspiration"}]
    sides = []
    for d in days:  # 戦いの支度（party_battle の sides と同じ形）
      d.gear = G.Day.worn_set(d)
      sides.append(
        {"day": d, "weapon": None, "accessory": None, "rate": 1.0, "party": 3, "taken": 0, "killing_crit": True}
        | {"max_hp": d.stats["max_hp"]}
      )
    sides[0]["killer"] = True
    try:
      for d, c in zip(days, sides):
        d.gain_exp = lambda exp, d=d: d.hero.__setitem__("exp", exp)
        d.win(dict(boss, exp=100), c)
    finally:
      for d in days:
        d.gear = None
    factor = WORLD["skills"]["inspiration"]["value"]
    self.assertEqual([d.hero["exp"] for d in days], [W.half_up(100 * factor), 100, 100])

  def test_together_they_win_and_share_the_gold(self):
    boss = WORLD["monsters"]["den_lord"]
    wins = 0
    for seed in range(30):
      days = self.party(3, seed=seed)
      gold = [d.hero["gold"] for d in days]
      if not G.party_battle(days, dict(boss)):
        continue
      wins += 1
      for d, g in zip(days, gold):
        self.assertEqual(d.hero["gold"] - g, boss["gold"] // 3)  # お金は人数で割る（切り捨て）
        self.assertGreaterEqual(d.hero["hp"], 1)  # 倒れていたもののふも起き上がる
        self.assertTrue(any("酒呑童子〔硬い〕を倒した" in e for e in d.events))
        self.assertEqual(d.state["season_stats"]["kills"], 1)
    self.assertGreater(wins, 0)
    solo = sum(G.party_battle(self.party(1, seed=seed), dict(boss)) for seed in range(30))
    self.assertLess(solo, wins)  # 3 人のほうが勝ちやすい

  def test_monster_attacks_everyone_and_all_down_is_a_loss(self):
    boss = WORLD["monsters"]["den_lord"]
    days = self.party(3, potions=0)
    self.assertFalse(G.party_battle(days, boss))
    for d in days:  # 全員が倒れるまで戦う（物の怪はみんなを攻撃する）
      self.assertEqual(d.hero["hp"], 0)
      self.assertTrue(any("酒呑童子〔硬い〕に倒された" in e for e in d.events), d.events)
      self.assertIsNone(d.gear)  # 戦いの外では、その戦いの装備を外す

  def test_battle_sim_party_is_repeatable(self):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
    import battle_sim as B

    boss = {k: v for k, v in WORLD["monsters"]["den_lord"].items() if k != "trait"}  # 性質のない主（#447）
    pers = sorted(WORLD["season"]["personalities"])
    a = B.fight(WORLD, boss, "versatile", 20, [], 3, 20, party=3, personalities=pers)
    self.assertEqual(a, B.fight(WORLD, boss, "versatile", 20, [], 3, 20, party=3, personalities=pers))
    self.assertGreater(a[0], B.fight(WORLD, boss, "versatile", 20, [], 3, 20, party=1, personalities=pers)[0])


class PartyQuestTest(unittest.TestCase):
  """大物は 2 人、主は 3 人で受ける依頼（#72）。"""

  def setUp(self):
    self.world = copy.deepcopy(WORLD)

  def easy(self, kind: str) -> None:
    """大物・主（kind）を、必ず勝てる弱さにする（戦いの能力は season.json の combat.monsters から作る。#446）。"""
    self.world["season"]["combat"]["monsters"][kind]["mult"] = {"vit": 0.01, "atk": 0.01}

  def hero(self, hid, level=20, place="nagano"):
    state = G.new_state(self.world, hid, hid)
    state.update(personality="careful", place=place, home_town=place, season=1)
    state["hero"]["level"] = level
    G.set_max_hp(self.world, state)
    state["hero"].update(hp=G.stats(self.world, state)["max_hp"], potions=3)
    return state

  def elite_entry(self, guild, mid="yeti", town="nagano"):
    q = next(q for q in self.world["town_quests"][town] if q.get("monster") == mid)
    e = G.make_town_quest(self.world, q, town, START)
    e.update(id="e1", posted=START.isoformat(), status="open", holder=None, returned=False)
    e.update(members=[], arrived=[], gather_until=None)
    guild.setdefault("towns", {}).setdefault(town, []).append(e)
    return e

  def at_the_hunt(self, state, entry):
    quest = copy.deepcopy({k: v for k, v in entry.items() if k not in G.GUILD_FIELDS})
    quest["steps"] = [["hunt", 1], ["back", 2]]
    quest["away"] = 2
    state["quest"] = quest

  def test_each_bando_town_has_its_own_elite(self):
    """坂東の 4 町に固有の大物を 1 体ずつ置く。どれも ★★★★・3 行動・決まった達成報酬（#297）。"""
    want = {"edo": "sea_monk", "odawara": "great_eagle", "kofu": "rock_golem", "nagano": "yeti"}
    gold = self.world["quest_reward"]["party_gold"]
    for town, mid in want.items():
      elites = [q for q in self.world["town_quests"][town] if self.world["monsters"][q["monster"]].get("elite")]
      self.assertEqual([q["monster"] for q in elites], [mid], town)
      e = G.make_town_quest(self.world, elites[0], town, START)
      self.assertEqual((e["rank"], e["cost"], e["party"]), (4, 3, 2), town)
      self.assertEqual(e["steps"], [["go", 1], ["hunt", 1], ["back", 1]], town)
      self.assertEqual(e["reward"]["gold"], gold["elite"], town)
    umi = self.world["monsters"]["sea_monk"]
    self.assertEqual(
      (umi["name"], umi["level"], umi["terrain"]), ("海坊主", 13, "sea")
    )  # 戦いの能力は Lv と battle から作る（#454）。昔の hp などは消した（#459）
    self.assertNotIn("element", umi)
    self.assertNotIn("trait", umi)
    for town in want:  # 大物の ★★★ 武具は、坂東の 4 町で同じ 4 種
      self.assertEqual(
        W.party_gear(self.world["items"], town),
        ["cross_spear", "iron_face_guard", "road_guard_charm", "yamabushi_robe"],
      )

  def test_each_tokai_town_has_its_own_elite(self):
    """東海の 4 町にも大物の依頼を 1 件ずつ置く（#336）。大物は東海だけのもの（#344）。★★★ 武具は東海の 4 種。"""
    want = {"sumpu": "nue", "hamamatsu": "tenryu_serpent", "kiyosu": "giant_centipede", "ujiyamada": "ushi_oni"}
    for town, mid in want.items():
      (q,) = self.world["town_quests"][town]
      self.assertEqual(q["monster"], mid, town)
      self.assertIn((town, q["to"]), self.world["roads"])  # 隣の開放した町への道で戦う
      e = G.make_town_quest(self.world, q, town, START)
      self.assertEqual((e["rank"], e["cost"], e["party"]), (4, 3, 2), town)
      self.assertEqual(
        W.party_gear(self.world["items"], town),
        ["funadama_charm", "haramaki_armor", "namikiri_kodachi", "tomi_helm"],
      )

  def test_elite_quests_made_before_297_are_dropped(self):
    """★・行動力・報酬の決まりを変える前（#297）に貼られた・受けられた大物の依頼は捨てる。黙って消さず日誌に残す。"""
    q = next(q for q in self.world["town_quests"]["nagano"] if q["monster"] == "yeti")
    e = G.make_town_quest(self.world, q, "nagano", START)
    self.assertTrue(G.quest_ok(self.world, e))
    old = copy.deepcopy(e) | {"rank": 2, "cost": 5, "steps": [["go", 2], ["hunt", 1], ["back", 2]]}
    old["reward"] = dict(e["reward"], gold=80)
    for bad in (
      old,
      e | {"rank": 2},
      e | {"cost": 5},
      e | {"reward": dict(e["reward"], gold=80)},
      e | {"template": "nagano_4"},
    ):
      self.assertFalse(G.quest_ok(self.world, bad, steps=False))
    boss = G.make_boss_quest(self.world, "den_lord", START)
    self.assertTrue(G.quest_ok(self.world, boss))
    self.assertFalse(G.quest_ok(self.world, boss | {"reward": dict(boss["reward"], gold=160)}))
    state = self.hero("a")
    state["quest"] = old
    with tempfile.TemporaryDirectory() as tmp:
      path = Path(tmp) / "a.json"
      G.save_state(state, path)
      loaded = G.load_state(self.world, path, "a")
    self.assertIsNone(loaded["quest"])
    self.assertEqual(loaded["inbox"], ["受けていた「吹雪の雪女」は、決まりが変わったので取り下げられた"])

  def test_tokai_elite_quests_made_before_344_are_dropped(self):
    """東海の大物を替える前（#344）に貼られた・受けられた依頼（坂東の大物を狙う）は捨て、日誌に残す。"""
    (q,) = self.world["town_quests"]["sumpu"]
    e = G.make_town_quest(self.world, q, "sumpu", START)
    self.assertTrue(G.quest_ok(self.world, e))
    old = e | {
      "monster": "yeti",
      "name": "富士の高嶺の雪女",
    }  # 雪女も鵺も Lv13 なので、レベルの決まりでは見分けられない
    self.assertFalse(G.quest_ok(self.world, old, steps=False))  # 高札に貼られていたもの
    state = self.hero("a")
    state["quest"] = old
    with tempfile.TemporaryDirectory() as tmp:
      path = Path(tmp) / "a.json"
      G.save_state(state, path)
      loaded = G.load_state(self.world, path, "a")
    self.assertIsNone(loaded["quest"])
    self.assertEqual(loaded["inbox"], ["受けていた「富士の高嶺の雪女」は、決まりが変わったので取り下げられた"])

  def test_boss_quest_reward_is_fixed(self):
    boss = G.make_boss_quest(self.world, "den_lord", START)
    self.assertEqual((boss["rank"], boss["party"]), (4, 3))
    self.assertEqual(boss["steps"], [["go", 2], ["hunt", 1], ["back", 2]])  # 霊場へは山道の行動回数で行き帰り
    self.assertEqual(boss["cost"], 5)
    self.assertEqual(boss["reward"]["gold"], self.world["quest_reward"]["party_gold"]["boss"])

  def test_town_levels_count_only_heroes_in_the_town(self):
    a, b, c, d = (self.hero(h, level) for h, level in (("a", 13), ("b", 14), ("c", 15), ("d", 2)))
    b["place"] = "kofu"
    c["road"] = {"to": "kofu", "left": 1}  # 道の途中のもののふは、どの町にも数えない
    a["quest"] = {"type": "deliver"}  # 別の依頼を受けていても数える
    self.assertEqual(G.town_levels(self.world, [a, b, c, d]), {"kofu": [14], "nagano": [2, 13]})  # 慎重は Lv のまま
    b["personality"] = "brave"  # 勇猛は Lv ＋ 3 の討伐まで受ける（#502）
    self.assertEqual(G.town_levels(self.world, [a, b, c, d]), {"kofu": [17], "nagano": [2, 13]})

  def test_elite_quests_need_enough_heroes_in_the_town(self):
    """Lv15 以上が 2 人いても、別の町にいれば大物の依頼は出ない。同じ町にそろえば、その町の高札にだけ出る（#297・#502）。"""

    def elites(levels):
      found = set()
      for day in range(60):
        guild = G.new_guild()
        guild["levels"] = levels
        G.refresh_guild(self.world, guild, START + timedelta(days=day), 1)
        for town, entries in guild["towns"].items():
          found |= {
            (town, e["monster"]) for e in entries if self.world["monsters"].get(e["monster"] or "", {}).get("elite")
          }
      return found

    self.assertEqual(elites({"nagano": [15], "kofu": [20]}), set())  # 別々の町にいる
    self.assertEqual(elites({"kofu": [15, 20], "edo": [3, 15], "nagano": [14, 20]}), {("kofu", "rock_golem")})

  def test_elite_quests_need_enough_heroes(self):
    def elites(levels):
      return [
        q
        for d in range(40)
        for q in G.draw_quests(self.world, "nagano", START + timedelta(days=d), 1, 3, levels=levels)
        if self.world["monsters"][q["monster"] or "wild_dog"].get("elite")
      ]

    self.assertFalse(
      elites([15, 14, 3])
    )  # Lv15（大物 Lv13 ＋ level_offset 2。#502）の討伐を受けるのが 1 人だけなら出ない
    found = elites([15, 20, 3])
    self.assertTrue(found)
    self.assertTrue(all(q["party"] == 2 and q["level"] == [15, 15] and "min_level" not in q for q in found))

  def test_joining_fills_the_party(self):
    guild = G.new_guild()
    G.refresh_guild(self.world, guild, START, 1)
    guild["towns"]["nagano"] = []
    entry = self.elite_entry(guild)
    a, b = self.hero("a"), self.hero("b")
    for st in (a, b):
      st["personality"] = None
      st["renown"] = {"nagano": 1}  # 人望があっても、糶でくじより先に入っていなければ日誌には出さない（#404・#426）
      day = G.Day(self.world, st, START, random.Random(0), guild)
      day.take_quest("nagano")
      self.assertFalse(any("先に声がかかった" in e for e in day.events))
    self.assertEqual(entry["members"], ["a", "b"])
    self.assertEqual(entry["status"], "held")
    self.assertEqual(entry["gather_until"], (START + timedelta(days=2)).isoformat())  # 3 日のうちに集まる
    self.assertTrue(all(k not in a["quest"] for k in G.GUILD_FIELDS))

  def auction(self, guild, states):
    G.morning_auction(self.world, guild, START, states, list(states))
    return guild["auction"]

  def test_renowned_heroes_win_the_party_lottery_first(self):
    """何人かで受ける依頼は、枠より多く希望が重なったときだけくじにし、その町の人望が first_call 以上のもののふを
    くじより先に入れる（#404・#426）。"""
    guild = G.new_guild()
    G.refresh_guild(self.world, guild, START, 1)
    guild["towns"]["nagano"] = []
    entry = self.elite_entry(guild)  # 大物は 2 人
    for seed in range(6):  # くじが変わっても、人望のある b はいつも入る
      a, b, c = self.hero(f"a{seed}"), self.hero("b"), self.hero(f"c{seed}")
      b["renown"] = {"nagano": 1}
      auction = self.auction(guild, {a["id"]: a, "b": b, c["id"]: c})
      winners = sorted(h for h, e in auction["won"].items() if e == "e1")
      self.assertEqual(len(winners), 2)
      self.assertIn("b", winners)
      self.assertIn("長野での人望があるので、糶のくじより先に声がかかった", auction["notes"]["b"])
      loser = ({a["id"], c["id"]} - set(winners)).pop()
      self.assertIn("長野の糶で、くじに外れ続け、受けられる依頼がなくなった", auction["notes"][loser])
    # 枠に入りきるなら、人望があってもなくても、くじなしで入る
    a, b = self.hero("a"), self.hero("b")
    b["renown"] = {"nagano": 1}
    auction = self.auction(guild, {"a": a, "b": b})
    self.assertEqual(auction["won"], {"a": "e1", "b": "e1"})
    self.assertFalse(any("人望" in n for ns in auction["notes"].values() for n in ns))
    for st in (b, a):  # それぞれの番で、糶で決まった依頼の枠に入る
      day = G.Day(self.world, st, START, random.Random(0), guild)
      day.take_quest("nagano")
      self.assertIn(f"長野の糶で、望みの{entry['name']}に決まった", day.events)
    self.assertEqual((entry["members"], entry["status"]), (["b", "a"], "held"))

  def test_auction_lottery_and_second_round(self):
    guild = G.new_guild()
    G.refresh_guild(self.world, guild, START, 1)
    guild["refreshed"]["nagano"] = START.isoformat()
    hunts = [
      dict(common_hunt("nagano", seed=i), id=f"q{i}", posted=START.isoformat(), status="open", holder=None)
      for i in range(2)
    ]
    hunts[0].update(level=[20, 20], rank=1, min_level=0)  # 慎重（安全）は Lv の近い ★ の少ないもの
    hunts[1].update(level=[20, 20], rank=2, min_level=0)
    guild["towns"]["nagano"] = hunts
    a, b = self.hero("a"), self.hero("b")
    first = self.auction(guild, {"a": a, "b": b})
    self.assertEqual(sorted(first["won"].values()), ["q0", "q1"])  # 外れたもののふは、2 巡目で残りの依頼
    winner = next(h for h, e in first["won"].items() if e == "q0")
    loser = "b" if winner == "a" else "a"
    self.assertEqual(first["notes"][winner], [f"長野の糶で、{hunts[0]['name']}を 2 人で取り合い、くじに当たった"])
    self.assertEqual(first["notes"][loser], [f"長野の糶で、くじに外れ、{hunts[1]['name']}にした"])
    self.assertEqual(self.auction(guild, {"a": a, "b": b}), first)  # くじは日付で決まる
    states = {"a": a, "b": b}
    for hid in (loser, winner):
      G.Day(self.world, states[hid], START, random.Random(0), guild).take_quest("nagano")
    self.assertEqual((hunts[0]["holder"], hunts[1]["holder"]), (winner, loser))

  def test_only_heroes_in_town_at_dawn_bid(self):
    guild = G.new_guild()
    G.refresh_guild(self.world, guild, START, 1)
    a, road, busy, fell, long, done = (self.hero(h) for h in ("a", "road", "busy", "fell", "long", "done"))
    road["road"] = {"to": "edo"}
    busy["quest"] = {"type": "patrol"}
    fell["fell_on"] = START.isoformat()  # 前の番で一緒に戦って力尽きた日は動かない
    long["stay"] = {"town": "nagano", "since": (START - timedelta(days=7)).isoformat()}  # 長くいたので旅に出る
    done["last_date"] = START.isoformat()  # もう進めた日
    states = {h["id"]: h for h in (a, road, busy, fell, long, done)}
    auction = self.auction(guild, states)
    self.assertEqual(auction["bidders"], ["a"])
    # 糶に出ていないもののふは、町に帰ってきても、その日は依頼を受けない（次の朝の糶を待つ）
    busy["quest"] = None
    day = G.Day(self.world, busy, START, random.Random(0), guild)
    day.take_quest("nagano")
    self.assertIsNone(busy["quest"])
    self.assertEqual(busy["taken"], [f"{START.isoformat()}-wait"])
    self.assertIn("長野の口入れ屋の糶は朝のうちに終わっていた。次の朝の糶を待つ", day.events)
    # シーズンが変わった最初の日のもののふは、新しいシーズンの最初の町・Lv1 として出る（状態は変えない）
    old = self.hero("old", place="nagano")
    old["season"] = 0
    view = G.auction_bidder(self.world, old, START, 1)
    self.assertEqual((view["place"], view["hero"]["level"]), (G.start_town(self.world, "old", 1), 1))
    self.assertEqual((old["season"], old["hero"]["level"]), (0, 20))
    self.assertFalse(G.stay_over(self.world, dict(a, stay={"town": "edo", "since": "2000-01-01"}), START))
    # 前の日の最後の行動で着き終えた旅は、依頼を持っていないのと同じ（次の行動で片付く）
    trip = self.hero("trip")
    trip["quest"] = {"type": "patrol", "place": "nagano", "report": None, "progress": 1, "count": 1}
    self.assertIsNotNone(G.auction_bidder(self.world, trip, START, 1))
    trip["quest"]["progress"] = 0  # 旅の途中
    self.assertIsNone(G.auction_bidder(self.world, trip, START, 1))
    # 状態が壊れたもののふは糶に出さず、ほかのもののふの糶は続ける
    broken = self.hero("broken")
    del broken["hero"]["level"]
    self.assertEqual(self.auction(guild, {"broken": broken, "a": a})["bidders"], ["a"])

  def test_together_at_the_hunting_ground(self):
    self.easy("elite")  # 必ず勝てる大物
    guild = G.new_guild()
    entry = self.elite_entry(guild)
    entry.update(members=["a", "b"], status="held", gather_until=START.isoformat())
    a, b = self.hero("a"), self.hero("b")
    for st in (a, b):
      self.at_the_hunt(st, entry)
    others = {"a": a, "b": b}
    day_a = G.Day(self.world, a, START, random.Random(1), guild, others)
    self.assertTrue(day_a.act())  # a が着いて、b を待つ
    self.assertIn("長野と甲府の間の道で仲間を待っている（1/2 人）", day_a.events)
    self.assertTrue(day_a.waiting)
    self.assertEqual(entry["arrived"], ["a"])
    gold_a = a["hero"]["gold"]
    day_b = G.Day(self.world, b, START, random.Random(2), guild, others)
    self.assertTrue(day_b.act())  # b が着いて、2 人で戦う
    self.assertEqual(entry["status"], "done")
    self.assertEqual(guild["elite_kills"], {"bando": 1})  # 長野の大物なので、坂東の数（#345）
    for st in (a, b):
      self.assertEqual(st["quest"]["steps"], [["back", 2]])  # 倒したので帰る
      self.assertEqual(st["quest"]["progress"], 1)
    self.assertEqual(a["hero"]["gold"] - gold_a, self.world["monsters"]["yeti"]["gold"] // 2)
    self.assertTrue(any("雪女〔凶暴〕を倒した" in e for e in a["inbox"]))  # a の日誌には、次に進めるときに届く
    for st in (a, b):  # 大物は討伐数の合計にも、大物の数にも入る（#396）
      ss = st["season_stats"]
      self.assertEqual((ss["elite_kills"], ss["boss_kills"]), (1, 0))
      self.assertGreaterEqual(ss["kills"], 1)

  def test_party_rewards_go_to_every_member(self):
    """大物・主に勝つと、参加した全員が原石（大物 1 個・主 5 個）と、追加スキルなしの ★★★ 武具 1 つを受け取る（#491）。"""
    for kind, size, stone_count in (("elite", 2, 1), ("boss", 3, 5)):
      with self.subTest(kind=kind):
        states = [self.hero(f"h{i}") for i in range(size)]
        days = [G.Day(self.world, st, START, random.Random(i)) for i, st in enumerate(states)]
        town = "nagano" if kind == "elite" else "kofu"
        days[0].party_loot(days, town, kind)
        for st in states:
          self.assertEqual(st["stones"], {"bando": stone_count})
          self.assertEqual(len(st["inventory"]), 1)
          obtained = st["inventory"][0]
          item = self.world["items"][obtained["id"]]
          self.assertEqual(item["rarity"], "epic")
          self.assertIn(town, item["towns"])
          fixed, extras = G.equipment_skills(self.world, obtained)
          self.assertEqual(fixed, item["fixed_skill"])
          self.assertEqual(extras, [])

  def test_party_rewards_without_rare_drops_are_stones_only(self):
    self.world["season"]["rare_drops"] = False
    states = [self.hero(f"h{i}") for i in range(2)]
    days = [G.Day(self.world, st, START, random.Random(i)) for i, st in enumerate(states)]
    days[0].party_loot(days, "nagano", "elite")
    for st in states:
      self.assertEqual(st["stones"], {"bando": 1})
      self.assertFalse(st["inventory"])

  def test_all_down_means_everyone_falls(self):
    self.world["season"]["combat"]["monsters"]["elite"]["mult"].update(vit=100, atk=100)  # 必ず負ける大物
    guild = G.new_guild()
    entry = self.elite_entry(guild)
    entry.update(members=["a", "b"], status="held", arrived=["a"], gather_until=START.isoformat())
    a, b = self.hero("a"), self.hero("b")
    for st in (a, b):
      self.at_the_hunt(st, entry)
    day_b = G.Day(self.world, b, START, random.Random(2), guild, {"a": a, "b": b})
    self.assertFalse(day_b.act())
    self.assertEqual(entry["status"], "failed")
    self.assertIsNone(a["quest"])  # 仲間も力尽きる
    self.assertEqual(a["season_stats"]["deaths"], 1)
    self.assertEqual(a["fell_on"], START.isoformat())  # まだ今日の分を進めていないので、今日は休む
    G.advance(self.world, a, START, guild=guild)
    self.assertIn("仲間と戦って力尽きたので、今日は休んだ", a["last"]["events"])
    self.assertEqual(a["last"]["actions"], 0)

  def test_party_that_never_gathers_flows_without_failing(self):
    guild = G.new_guild()
    G.refresh_guild(self.world, guild, START, 1)
    guild["towns"]["nagano"] = []
    entry = self.elite_entry(guild)
    entry.update(members=["a"], arrived=["a"], gather_until=START.isoformat())
    a = self.hero("a")
    self.at_the_hunt(a, entry)
    next_day = START + timedelta(days=1)
    guild["refreshed"]["nagano"] = START.isoformat()
    G.refresh_guild(self.world, guild, next_day, 1, ["nagano"])
    self.assertNotIn("e1", [e["id"] for e in guild["towns"]["nagano"]])  # 人数がそろわないまま流れた
    day = G.Day(self.world, a, next_day, random.Random(0), guild, {"a": a})
    for _ in range(4):
      day.act()
    self.assertTrue(any("依頼が流れた" in e for e in day.events))
    self.assertIn("長野に戻った", day.events)
    self.assertNotEqual(
      (a["quest"] or {}).get("id"), "e1"
    )  # 流れた依頼は終わった（戻ったあと、別の依頼を受けてもよい）
    self.assertEqual(a["season_stats"]["quests_failed"], 0)  # 失敗にはしない
    self.assertFalse(any("依頼失敗" in e for e in day.events))

  def win_elite(self, guild, mid="yeti", town="nagano"):
    """a と b の 2 人で、town の大物 mid を討つ（必ず勝てるように弱くする）。"""
    self.easy("elite")
    entry = self.elite_entry(guild, mid, town)
    entry.update(members=["a", "b"], status="held", arrived=["a"], gather_until=START.isoformat())
    a, b = self.hero("a", place=town), self.hero("b", place=town)
    for st in (a, b):
      self.at_the_hunt(st, entry)
    G.Day(self.world, b, START, random.Random(2), guild, {"a": a, "b": b}).act()
    self.assertEqual(entry["status"], "done")

  def test_boss_wakes_after_enough_elites(self):
    guild = G.new_guild()
    G.refresh_guild(self.world, guild, START, 1)
    need = self.world["season"]["party"]["boss_after_elites"]
    guild.update(elite_kills={"bando": need - 1, "tokai": need - 1})
    self.win_elite(guild)
    # 坂東の大物を討ったので、坂東の主（酒呑童子）だけが目覚め、坂東の数だけ数え直す（#345）
    self.assertEqual((guild["elite_kills"], guild["awake"]), ({"tokai": need - 1}, ["den_lord"]))
    G.refresh_guild(self.world, guild, START + timedelta(days=1), 1)
    boss = [e for e in guild["towns"]["kofu"] if e["monster"] == "den_lord"]
    self.assertEqual(len(boss), 1)  # 霊場への山道がつながる甲府に、主の依頼が出る（高札の枠とは別）
    self.assertEqual(
      (boss[0]["place"], boss[0]["party"], boss[0]["level"]), ("fuji", 3, [20, 20])
    )  # 主 Lv18 ＋ level_offset 2（#502）
    self.assertEqual(boss[0]["steps"], [["go", 2], ["hunt", 1], ["back", 2]])
    self.assertTrue(G.quest_ok(self.world, boss[0]))
    self.assertIn("富士山の酒呑童子を討つ", G.quest_text(self.world, boss[0]))

  def test_tokai_elites_wake_the_tokai_boss(self):
    """東海の大物を決まった数だけ討つと、秋葉山の秋葉三尺坊が目覚め、浜松に主の依頼が出る（#345）。"""
    guild = G.new_guild()
    G.refresh_guild(self.world, guild, START, 1)
    need = self.world["season"]["party"]["boss_after_elites"]
    guild.update(elite_kills={"bando": need - 1, "tokai": need - 1})
    self.win_elite(guild, "tenryu_serpent", "hamamatsu")
    self.assertEqual((guild["elite_kills"], guild["awake"]), ({"bando": need - 1}, ["akiba_sanjakubo"]))
    G.refresh_guild(self.world, guild, START + timedelta(days=1), 1)
    boss = [e for e in guild["towns"]["hamamatsu"] if e["monster"] == "akiba_sanjakubo"]
    self.assertEqual(len(boss), 1)
    self.assertEqual((boss[0]["place"], boss[0]["party"], boss[0]["level"]), ("akiba", 3, [20, 20]))
    self.assertTrue(G.quest_ok(self.world, boss[0]))
    self.assertIn("秋葉山の秋葉三尺坊を討つ", G.quest_text(self.world, boss[0]))
    self.assertFalse([e for t in guild["towns"].values() for e in t if e["monster"] == "den_lord"])

  def test_elite_kills_before_areas_count_for_bando(self):
    """#345 より前の高札は、大物を討った数が地方を分けない数なので、坂東の数として引き継ぐ。"""
    need = self.world["season"]["party"]["boss_after_elites"]
    self.assertEqual(G.elite_kills({"elite_kills": 3}), {"bando": 3})
    self.assertEqual(G.elite_kills({"elite_kills": 0}), {})
    self.assertEqual(G.elite_kills({}), {})  # まだ 1 体も討っていない（今の本番・開発の高札）
    guild = G.new_guild()
    G.refresh_guild(self.world, guild, START, 1)
    guild["elite_kills"] = need - 1  # 古い形
    self.win_elite(guild, "tenryu_serpent", "hamamatsu")  # 東海の大物を討っても、坂東の主は目覚めない
    self.assertEqual((guild["elite_kills"], guild.get("awake")), ({"bando": need - 1, "tokai": 1}, []))
    self.win_elite(guild)
    self.assertEqual((guild["elite_kills"], guild["awake"]), ({"tokai": 1}, ["den_lord"]))

  def test_defeating_a_boss_resets_only_its_area(self):
    """主を倒すと、その主の地方の大物だけを数え直す（ほかの地方の数と、目覚めている主は残る。#345）。"""
    guild = G.new_guild()
    G.refresh_guild(self.world, guild, START, 1)
    guild.update(elite_kills={"bando": 3, "tokai": 4}, awake=["den_lord", "akiba_sanjakubo"])
    self.easy("boss")
    entry = G.make_boss_quest(self.world, "akiba_sanjakubo", START)
    entry.update(posted=START.isoformat(), status="held", holder=None, returned=False)
    entry.update(members=["a", "b", "c"], arrived=["a", "b"], gather_until=START.isoformat())
    guild["towns"]["hamamatsu"].append(entry)
    heroes = {h: self.hero(h, place="hamamatsu") for h in ("a", "b", "c")}
    for st in heroes.values():
      self.at_the_hunt(st, entry)
    G.Day(self.world, heroes["c"], START, random.Random(2), guild, heroes).act()
    self.assertEqual(entry["status"], "done")
    self.assertEqual((guild["elite_kills"], guild["awake"]), ({"bando": 3}, ["den_lord"]))

  def test_old_solo_elite_quest_is_dropped(self):
    guild = G.new_guild()
    entry = self.elite_entry(guild)
    old = {k: v for k, v in entry.items() if k not in G.GUILD_FIELDS and k != "party"}
    self.assertFalse(G.quest_ok(self.world, old))  # 1 人で受ける前の大物の依頼は捨てる
    self.assertTrue(G.quest_ok(self.world, {k: v for k, v in entry.items() if k not in G.GUILD_FIELDS}))

  def test_waiting_does_not_spend_stored_actions(self):
    guild = G.new_guild()
    G.refresh_guild(self.world, guild, START, 1)
    entry = self.elite_entry(guild)
    entry.update(members=["a", "b"], status="held", gather_until=(START + timedelta(days=2)).isoformat())
    a = self.hero("a")
    self.at_the_hunt(a, entry)
    a["hero"].update(stored=5, gold=5000, hp=1)  # HP が低く、旅籠代もあるが、狩り場で待っている
    a["last_date"] = (START - timedelta(days=1)).isoformat()
    G.advance(self.world, a, START, guild=guild, others={"a": a})
    self.assertEqual(a["hero"]["stored"], 5)
    self.assertEqual(a["last"]["actions"], self.world["season"]["actions_per_day"])

  def test_cannot_join_the_same_party_twice(self):
    guild = G.new_guild()
    G.refresh_guild(self.world, guild, START, 1)
    guild["towns"]["nagano"] = []
    entry = self.elite_entry(guild)
    entry.update(members=["a"], gather_until=START.isoformat())
    a = self.hero("a")
    a["personality"] = None
    G.Day(self.world, a, START, random.Random(0), guild).take_quest("nagano")
    self.assertEqual(entry["members"], ["a"])  # すでに入っている依頼には入り直さない
    self.assertEqual(entry["status"], "open")

  def test_held_party_flows_after_the_deadline(self):
    guild = G.new_guild()
    G.refresh_guild(self.world, guild, START, 1)
    entry = self.elite_entry(guild)
    entry.update(members=["a", "b"], arrived=["a"], status="held", gather_until=START.isoformat())
    guild["refreshed"]["nagano"] = START.isoformat()
    G.refresh_guild(self.world, guild, START + timedelta(days=1), 1, ["nagano"])
    self.assertNotIn("e1", [e["id"] for e in guild["towns"]["nagano"]])  # 仲間が来られなくても、待ち続けない

  def test_once_a_day_skills_count_across_turns(self):
    a = self.hero("a")
    day = G.Day(self.world, a, START, random.Random(0))
    day.endured = True
    day.remember("endured")
    self.assertTrue(G.Day(self.world, a, START, random.Random(1)).endured)  # 同じ日に仲間の番で戦っても、もう使えない
    self.assertFalse(G.Day(self.world, a, START + timedelta(days=1), random.Random(1)).endured)

  def test_release_orphans_frees_the_slot(self):
    guild = G.new_guild()
    entry = self.elite_entry(guild)
    entry.update(members=["a", "b"], arrived=["a"], status="held", gather_until=START.isoformat())
    a = self.hero("a")
    self.at_the_hunt(a, entry)
    G.release_orphans(guild, {"a": a, "b": self.hero("b")})  # b はもう依頼を持っていない
    self.assertEqual((entry["members"], entry["arrived"], entry["status"]), (["a"], ["a"], "open"))


class TraitTest(unittest.TestCase):
  """物の怪の性質のうち、勝ったあとに効くもの（毒・盗み・化かし・呼び寄せなど）。戦いの中の性質は SkillTraitCombatTest（#447）。"""

  def fight(self, trait, hp=None, potions=3, seed="t"):
    state = G.new_state(WORLD)
    state["hero"]["potions"] = potions
    if hp is not None:
      state["hero"]["hp"] = hp
    monster = dict(WORLD["monsters"]["wild_dog"]) | ({"trait": trait} if trait else {})
    day = day_of(state, seed=seed)
    return day.battle(monster), state, day

  def test_name_shows_the_trait(self):
    _, _, day = self.fight("poison")
    self.assertIn("送り犬〔毒〕を倒した", day.events[0])

  def test_poison_hurts_after_the_battle(self):
    won, state, day = self.fight("poison")
    self.assertTrue(won)
    self.assertTrue(any("毒で HP が" in e for e in day.events))
    self.assertGreaterEqual(state["hero"]["hp"], 1)

  def test_first_strike_attacks_before_the_hero(self):
    won, _, day = self.fight("first_strike", hp=1, potions=0)
    self.assertFalse(won)  # HP 1 では、先に攻撃されて負ける
    won, _, _ = self.fight(None, hp=1, potions=0, seed="x")
    self.assertIsInstance(won, bool)

  def test_thief_uses_the_data(self):
    # 盗む確率と盗む銭の範囲は traits.thief（#364）。確率 1・範囲 [7, 7] なら、必ず 7 文盗まれる
    world = copy.deepcopy(WORLD)
    world["traits"]["thief"].update(value=1, steal=[7, 7])
    state = G.new_state(world)
    state["hero"]["gold"] = 100
    day = G.Day(world, state, START, random.Random("t"))
    self.assertTrue(day.battle(dict(world["monsters"]["wild_dog"], trait="thief")))
    self.assertTrue(any("7文盗まれた" in e for e in day.events), day.events)

  def test_thief_can_steal_gold(self):
    stolen = 0
    for seed in range(20):
      _, state, day = self.fight("thief", seed=str(seed))
      stolen += any("盗まれた" in e for e in day.events)
    self.assertGreater(stolen, 0)


class StateFileTest(unittest.TestCase):
  def test_save_and_load(self):
    state = play(5)
    with tempfile.TemporaryDirectory() as d:
      path = Path(d) / "h1.json"
      G.save_state(state, path)
      self.assertEqual(G.load_state(WORLD, path), state)

  def test_load_splits_old_season_stats_from_the_journal(self):
    """#396 より前の状態は、今シーズンの冒険の記録から、大物・主を倒した数と討伐・配達の依頼達成を数える。"""
    state = play(3)
    for key in ("elite_kills", "boss_kills", "hunts_done", "delivers_done"):
      del state["season_stats"][key]
    state["season_stats"].update(kills=9, quests_done=4)
    day = START.isoformat()
    state["journal"] = [
      {
        "date": day,
        "actions": 3,
        "text": "雪女〔凶暴〕を倒した (+9EXP) / 野犬を倒した (+1EXP) / 依頼達成！★ 野犬の討伐（長野と甲府の間の道で野犬を1体討伐）（+24文）",
      },
      {
        "date": day,
        "actions": 3,
        "text": "酒呑童子を倒した (+9EXP) / 依頼達成！★ 海苔の配達（甲府へ海苔を届ける）（+48文）",
      },
      {"date": day, "actions": 3, "text": "依頼達成！★★ 主の討伐（大江山の酒呑童子を討つ）（+320文）"},
      {
        "date": day,
        "actions": 3,
        "text": "依頼達成！★ 討伐（カルンとエクエスの間の道で野犬を3体討伐）（+40G）",
      },  # 前の形式
      {
        "date": (START - timedelta(days=1)).isoformat(),
        "actions": 3,
        "text": "雪女を倒した / 依頼達成！★ 野犬の討伐（長野と甲府の間の道で野犬を1体討伐）",
      },
    ]  # 最後の日は前のシーズン（シーズン 0）なので数えない
    with tempfile.TemporaryDirectory() as d:
      path = Path(d) / "h1.json"
      G.save_state(state, path)
      ss = G.load_state(WORLD, path)["season_stats"]
      state["inbox"] = ["一緒に戦った", "雪女〔凶暴〕を倒した (+9EXP)"]  # まだ記録に届いていない、仲間と討った大物
      state["journal"] = state["journal"][1:2]  # 前の日の記録は消えている（数えられない分は、どちらにも入れない）
      G.save_state(state, path)
      short = G.load_state(WORLD, path)["season_stats"]
    self.assertEqual(
      {k: ss[k] for k in ("kills", "elite_kills", "boss_kills", "quests_done", "hunts_done", "delivers_done")},
      {"kills": 9, "elite_kills": 1, "boss_kills": 1, "quests_done": 4, "hunts_done": 3, "delivers_done": 1},
    )
    self.assertEqual(
      {k: short[k] for k in ("elite_kills", "boss_kills", "hunts_done", "delivers_done")},
      {"elite_kills": 1, "boss_kills": 1, "hunts_done": 0, "delivers_done": 1},
    )

  def test_load_renews_quest_texts_with_old_monster_names(self):
    """物の怪の名前を変える前（#253）に受けた依頼は、読み込むときに今の名前の文にする。"""
    state = play(1)
    quest = common_hunt()
    quest.update(name="野犬の討伐", text="道に野犬が出る。雪男の牙も運べ")
    state["quest"] = quest
    with tempfile.TemporaryDirectory() as d:
      path = Path(d) / "h1.json"
      G.save_state(state, path)
      loaded = G.load_state(WORLD, path)
    self.assertEqual(loaded["quest"]["name"], "送り犬の討伐")
    self.assertEqual(loaded["quest"]["text"], "道に送り犬が出る。雪女の簪も運べ")  # 長い名前（雪男の牙）から置き換える

  def test_load_repairs_references_removed_from_the_world(self):
    state = play(5)
    state.update(place="gone", home_town="gone", road={"to": "gone", "left": 1})
    G.carried(state).append({"id": "gone_item", "skill": None})
    state["quest"] = {"place": "gone", "report": None}
    with tempfile.TemporaryDirectory() as d:
      path = Path(d) / "h1.json"
      G.save_state(state, path)
      loaded = G.load_state(WORLD, path)
    self.assertEqual(
      (loaded["place"], loaded["home_town"], loaded["road"], loaded["quest"]),
      (G.start_town(WORLD, "h1", 1),) * 2 + (None, None),
    )
    self.assertNotIn("gone_item", ids(loaded))

  def test_load_drops_removed_items_from_rare_records(self):
    state = play(2)
    state["season_stats"]["rares"] = ["steel_sword", "gone_item"]
    with tempfile.TemporaryDirectory() as d:
      path = Path(d) / "h1.json"
      G.save_state(state, path)
      loaded = G.load_state(WORLD, path)
    self.assertEqual(loaded["season_stats"]["rares"], ["steel_sword"])

  def test_load_moves_heroes_out_of_closed_towns(self):
    state = play(2)
    closed = next(p for p, x in WORLD["places"].items() if x["type"] == "town" and p not in WORLD["towns"])
    state.update(
      place=closed,
      home_town=closed,
      quest={
        "type": "deliver",
        "name": "x",
        "template": "t",
        "town": state["place"],
        "place": closed,
        "report": closed,
        "monster": None,
        "count": 1,
        "progress": 0,
        "level": [1, 1],
        "deadline": None,
        "reward": {"exp": 1, "gold": 1, "item": None},
        "cost": 9,
      },
    )
    with tempfile.TemporaryDirectory() as d:
      path = Path(d) / "h1.json"
      G.save_state(state, path)
      loaded = G.load_state(WORLD, path)
    self.assertIn(loaded["place"], WORLD["towns"])
    self.assertIn(loaded["home_town"], WORLD["towns"])  # 力尽きたら戻る町も、開放した町
    self.assertIsNone(loaded["quest"])  # 開放していない町への依頼は捨てる
    day = day_of(loaded)
    day.fall()
    self.assertTrue(day.act())  # 戻った町から続けられる

  def test_load_drops_quests_whose_place_changed_type(self):
    play(2)
    base = {
      "name": "x",
      "template": "t",
      "town": TOWN,
      "report": TOWN,
      "count": 1,
      "progress": 0,
      "level": [1, 5],
      "deadline": None,
      "reward": None,
      "steps": [["hunt", 1]],
    }
    near = WORLD["neighbors"][TOWN][0]
    far = next(t for t in WORLD["towns"] if t != TOWN and (TOWN, t) not in WORLD["roads"])
    cases = [
      ({"type": "hunt", "place": near, "monster": "wild_dog"}, True),
      ({"type": "hunt", "place": far, "monster": "wild_dog"}, False),  # 道がない
      ({"type": "hunt", "place": near, "monster": "slime"}, False),  # 物の怪がいない
      ({"type": "hunt", "place": near, "monster": "den_lord"}, False),  # 主は道に出ない
      ({"type": "deliver", "place": "kumano", "monster": None}, False),  # 霊場へは配達しない
      ({"type": "deliver", "place": far, "monster": None}, True),
      ({"type": "teleport", "place": near, "monster": None}, False),
    ]
    no_report = {
      k: v for k, v in (base | {"type": "hunt", "place": near, "monster": "wild_dog"}).items() if k != "report"
    }
    self.assertFalse(G.quest_ok(WORLD, no_report))  # 報告先のない討伐は捨てる（エラーにしない）
    old = {k: v for k, v in (base | {"type": "hunt", "place": near, "monster": "wild_dog"}).items() if k != "steps"}
    self.assertFalse(G.quest_ok(WORLD, old))  # 前の形式（段取りのない討伐）は捨てる
    for quest, ok in cases:
      self.assertEqual(G.quest_ok(WORLD, base | quest), ok, quest)

  def test_old_format_starts_over(self):
    old = {"id": "h2", "name": "アリス", "day": 37, "lap": 1, "pos": 26, "hero": {"level": 7}}
    with tempfile.TemporaryDirectory() as d:
      path = Path(d) / "h2.json"
      path.write_text(json.dumps(old), encoding="utf-8")
      loaded = G.load_state(WORLD, path)
    self.assertEqual(loaded, G.new_state(WORLD, "h2", "アリス"))


class BalanceTest(unittest.TestCase):
  """もののふを何人か 1 シーズン動かして、狙いの範囲に収まるか確かめる（数値は world/ で調整する）。"""

  @classmethod
  def setUpClass(cls):
    # 本番と同じく、全員で 1 つの高札を使い、毎朝の糶で依頼を決める（もののふを進める順は日ごとに混ぜる。#426）
    cls.results = [G.new_state(WORLD, f"b{i}") for i in range(30)]
    guild, d = G.new_guild(), START
    while G.season_of(WORLD, d) == 1:
      order = random.Random(d.isoformat()).sample(cls.results, len(cls.results))
      G.morning_auction(WORLD, guild, d, {s["id"]: s for s in order}, [s["id"] for s in order])
      for state in order:
        G.advance(WORLD, state, d, guild=guild)
      d += timedelta(days=1)
    guild.pop("auction", None)

  def median(self, values):
    return sorted(values)[len(values) // 2]

  def test_season_end_level(self):
    levels = [s["hero"]["level"] for s in self.results]
    self.assertTrue(6 <= self.median(levels) <= 20, sorted(levels))

  def test_quest_success_rate(self):
    done = sum(s["season_stats"]["quests_done"] for s in self.results)
    failed = sum(s["season_stats"]["quests_failed"] for s in self.results)
    self.assertTrue(done >= 10 * len(self.results), done)  # 依頼をこなしている（1 シーズンに 1 人 10 件以上）
    self.assertTrue(0.6 <= done / (done + failed), (done, failed))

  def test_rare_items_are_rare_but_not_absent(self):
    if not WORLD["season"].get("rare_drops", True):
      self.skipTest("レアの配布を止めている（season.json の rare_drops）")
    rares = [len(s["season_stats"]["rares"]) for s in self.results]
    # 1 シーズンに数個（中央値 9 ほど。討伐が 1 行動になって、こなす依頼が増えた #165）
    self.assertTrue(1 <= self.median(rares) <= 12, sorted(rares))

  def test_heroes_drift_apart(self):
    self.assertGreater(len({s["place"] for s in self.results}), 2)


class GuildBoardTest(unittest.TestCase):
  TOWN = "edo"

  def setUp(self):
    self.guild = G.new_guild()
    G.refresh_guild(WORLD, self.guild, START, 1)
    self.board = self.guild["towns"][self.TOWN]

  def next_day(self, n=1):
    G.refresh_guild(WORLD, self.guild, START + timedelta(days=n), 1)
    self.board = self.guild["towns"][self.TOWN]
    return {e["id"]: e for e in self.board}

  def test_old_monster_names_on_the_board_are_renewed(self):
    """名前を変える前（#253）に貼られた依頼は、翌朝の貼り替えで今の文にする（町の決まった依頼は quests.json から）。"""
    town_q = next(q for q in WORLD["town_quests"]["nagano"] if q["monster"] == "yeti")
    entry = G.make_town_quest(WORLD, town_q, "nagano", START)
    entry.update(id="old-1", posted=START.isoformat(), status="held", holder="h1", returned=False)
    entry.update(name="吹雪の雪男", text="牙の冷たさを持ち出したものだ")
    common = common_hunt()
    common.update(id="old-2", posted=START.isoformat(), status="held", holder="h2", returned=False)
    common.update(name="ゴブリンの討伐", text="ゴブリンを追い払ってくれ")
    self.guild["towns"]["nagano"].append(entry)
    self.guild["towns"][self.TOWN].append(common)
    self.next_day()
    byid = {e["id"]: e for es in self.guild["towns"].values() for e in es}
    self.assertEqual((byid["old-1"]["name"], byid["old-1"]["text"]), (town_q["name"], town_q["text"]))
    self.assertEqual((byid["old-2"]["name"], byid["old-2"]["text"]), ("小鬼の討伐", "小鬼を追い払ってくれ"))

  def test_every_town_is_filled(self):
    for town in WORLD["towns"]:
      board = self.guild["towns"][town]
      self.assertLessEqual(len(board), G.quests_per_day(WORLD, town))
      self.assertGreaterEqual(len(board), 1)
      tids = [e["template"] for e in board if e["template"] in {q["id"] for q in WORLD["town_quests"].get(town, [])}]
      self.assertEqual(len(tids), len(set(tids)))  # 同じ町の依頼は同時に 1 つだけ

  def test_open_quests_stay_until_the_open_days_end(self):
    days = WORLD["season"]["quest_open_days"]
    first = {e["id"] for e in self.board}
    self.assertEqual(G.last_open_day(WORLD, self.board[0]), START + timedelta(days=days - 1))
    self.assertEqual(set(self.next_day(days - 1)) & first, first)  # 最後の日まで残る
    self.assertFalse(set(self.next_day(days)) & first)  # 次の日に入れ替わる
    self.assertEqual(len(self.board), G.quests_per_day(WORLD, self.TOWN))

  def test_hunt_quest_level_is_the_target_level(self):
    for town, quests in WORLD["town_quests"].items():
      for quest in quests:
        if quest["type"] == "hunt":
          lv = G.quest_level(WORLD, quest)  # 大物は戦いでの Lv（#502）
          self.assertEqual(G.make_town_quest(WORLD, quest, town, START)["level"], [lv, lv], quest["id"])
    q = next(q for i in range(200) for q in [common_hunt("kofu", 2, i)] if q["level"] == [5, 5])
    self.assertFalse(G.suitable(q, 1))  # Lv5 の物の怪の討伐: Lv1 では受けない、Lv2 から受ける
    self.assertTrue(G.suitable(q, 2))
    deliver = next(q for q in G.board(WORLD, self.TOWN, START, 1) if q["type"] == "deliver")
    self.assertIsNone(deliver["level"])  # 配達は Lv を持たない（#150）

  def test_open_quests_follow_the_monster_level(self):
    hunt = next(e for e in self.board if e["type"] == "hunt")
    hunt["level"] = [99, 99]  # 物の怪のレベルを変える前に貼られた依頼
    lv = WORLD["monsters"][hunt["monster"]]["level"]
    self.assertEqual(self.next_day()[hunt["id"]]["level"], [lv, lv])

  def test_refresh_once_a_day(self):
    self.board[0]["status"] = "done"
    G.refresh_guild(WORLD, self.guild, START, 1)  # 同じ日は貼り替えない
    self.assertEqual(self.guild["towns"][self.TOWN][0]["status"], "done")

  def test_held_quests_stay_and_done_ones_are_replaced_the_next_day(self):
    held, done = self.board[0], self.board[1]
    held.update(status="held", holder="h1")
    done.update(status="done", holder="h2")
    board = self.next_day(10)
    self.assertIn(held["id"], board)  # 受注中はずっと残る
    self.assertNotIn(done["id"], board)
    self.assertEqual(len(board), G.quests_per_day(WORLD, self.TOWN))

  def test_failed_quests_come_back_the_next_day(self):
    failed = self.board[0]
    failed.update(status="failed", holder="h1")
    board = self.next_day(2)
    back = board[failed["id"]]
    self.assertEqual((back["status"], back["holder"], back["returned"]), ("open", None, True))
    self.assertEqual(back["posted"], (START + timedelta(days=2)).isoformat())  # 受付の日数は戻った日から数える

  def test_report_and_fall_settle_the_board(self):
    state = play(1, "h1", actions=0)
    state["place"], state["hero"]["level"] = self.TOWN, 99
    day = G.Day(WORLD, state, START, random.Random(0), self.guild)
    day.take_quest(self.TOWN)
    entry = G.guild_entry(self.guild, state["quest"])
    self.assertEqual((entry["status"], entry["holder"]), ("held", "h1"))
    day.fall()
    self.assertEqual(entry["status"], "failed")
    state["quest"], state["taken"] = None, []
    day.take_quest(self.TOWN)
    entry = G.guild_entry(self.guild, state["quest"])
    state["quest"]["progress"] = state["quest"]["count"]
    day.report(state["quest"])
    self.assertEqual(entry["status"], "done")

  def test_taken_quest_does_not_share_the_steps_with_the_board(self):
    hunt = next(e for e in self.board if e["type"] == "hunt")
    for e in self.board:  # この討伐だけを受けられるようにする
      e["status"] = "open" if e is hunt else "done"
    fresh = [list(p) for p in hunt["steps"]]
    hunt["steps"] = [["back", 1]]  # 前に受けたもののふが進めたまま保存された段取り
    state = play(1, "h1", actions=0)
    state["place"], state["hero"]["level"] = self.TOWN, 99
    day = G.Day(WORLD, state, START, random.Random(0), self.guild)
    day.take_quest(self.TOWN)
    quest = state["quest"]
    self.assertEqual(quest["id"], hunt["id"])
    self.assertEqual(quest["steps"], fresh)  # 段取りは最初から作り直す
    self.assertEqual((quest["progress"], quest["away"]), (0, 0))
    quest["steps"][0][1] -= 1  # もののふが進めても、高札の依頼は変わらない
    self.assertEqual(hunt["steps"], [["back", 1]])
    self.assertIsNot(quest["reward"], hunt["reward"])

  def test_failed_quest_comes_back_fresh(self):
    hunt = next(e for e in self.board if e["type"] == "hunt")
    fresh = [list(p) for p in hunt["steps"]]
    hunt.update(status="failed", holder="h1", steps=[["back", 1]], away=1)  # 前に共有して減った段取り
    back = self.next_day()[hunt["id"]]
    self.assertEqual((back["status"], back["steps"], back["away"], back["progress"]), ("open", fresh, 0, 0))

  def test_broken_hunt_quest_is_dropped_on_load(self):
    state = play(1, "h1", actions=0)
    board = [e for es in self.guild["towns"].values() for e in es]
    quest = next(e for e in board if e["type"] == "hunt" and e["count"] >= 2)  # 2 体以上の討伐（どの町でもよい）
    ok = dict(quest, steps=[["hunt", 1], ["back", 1]], progress=1)
    self.assertTrue(G.quest_ok(WORLD, ok))
    self.assertTrue(G.quest_ok(WORLD, dict(ok, steps=[["hunt", quest["count"] - 1], ["back", 1]])))  # 前の形式も読める
    for broken in (
      dict(quest, steps=[], progress=0),  # 段取りが空なのに倒していない
      dict(quest, steps=[["back", 1]], progress=0),  # 討伐が残っていない
      dict(quest, steps=[["hunt", 1], ["back", 1]], progress=quest["count"]),  # 倒し終えたのに討伐が残っている
    ):
      self.assertFalse(G.quest_ok(WORLD, broken), broken["steps"])
      self.assertTrue(G.quest_ok(WORLD, broken, steps=False))  # 高札では段取りを見ない
      state["quest"] = broken
      with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "h1.json"
        G.save_state(state, path)
        self.assertIsNone(G.load_state(WORLD, path, "h1")["quest"])
    self.assertTrue(G.quest_ok(WORLD, dict(quest, steps=[["back", 1]], progress=quest["count"])))  # 倒し終えて帰り道

  def test_hunt_fights_all_targets_in_one_action(self):
    state = play(1, "h1", actions=0)
    state["hero"].update(max_hp=999, hp=999)
    quest = dict(
      next(q for i in range(50) for q in [common_hunt(self.TOWN, 1, i)] if q["level"][0] <= 2 and q["count"] >= 2),
      steps=[["hunt", 5], ["back", 1]],
      progress=1,
    )
    state["quest"] = quest
    day = G.Day(WORLD, state, START, random.Random(0), self.guild)
    self.assertTrue(day.hunt_step(quest))  # 前の形式の段取りでも、1 行動で残りを全部倒す
    self.assertEqual(quest["progress"], quest["count"])
    self.assertEqual(quest["steps"], [["back", 1]])
    name = WORLD["monsters"][quest["monster"]]["name"]
    self.assertEqual(sum(f"{name}" in e and "を倒した" in e for e in day.events), quest["count"] - 1)

  def test_hunt_keeps_rewards_of_defeated_targets_when_falling(self):
    state = play(1, "h1", actions=0)
    quest = dict(next(e for e in self.board if e["type"] == "hunt"), steps=[["hunt", 1], ["back", 1]], progress=0)
    quest["count"] = 3
    state["quest"] = quest
    day = G.Day(WORLD, state, START, random.Random(0), self.guild)
    wins = iter([True, False])
    gold = state["hero"]["gold"]

    def battle(monster):  # 1 体目は倒して（お金が入る）、2 体目で負ける
      won = next(wins)
      if won:
        day.hero["gold"] += 10
      return won

    day.battle = battle
    self.assertFalse(day.hunt_step(quest))
    self.assertEqual(quest["progress"], 1)
    self.assertEqual(state["hero"]["gold"], gold + 10)

  def test_hunt_step_with_no_steps_fails_the_quest(self):
    state = play(1, "h1", actions=0)
    quest = dict(next(e for e in self.board if e["type"] == "hunt"), steps=[], progress=0)
    state["quest"] = quest
    day = G.Day(WORLD, state, START, random.Random(0), self.guild)
    self.assertTrue(day.hunt_step(quest))  # 止まらない
    self.assertIsNone(state["quest"])
    self.assertIn("段取りが壊れていた", day.events[-1])

  def test_release_orphans(self):
    a, b, c = self.board[:3]
    a.update(status="held", holder="h1")
    b.update(status="held", holder="h2")
    c.update(status="held", holder="h3")
    states = {"h1": {"quest": {"id": a["id"]}}, "h2": {"quest": None}}
    self.assertEqual(G.release_orphans(self.guild, states, keep={"h3"}), 1)
    self.assertEqual([a["status"], b["status"], c["status"]], ["held", "failed", "held"])

  def test_older_days_do_not_rewind_the_board(self):
    board = self.next_day(2)
    snapshot = json.dumps(self.guild, sort_keys=True)
    G.refresh_guild(WORLD, self.guild, START + timedelta(days=1), 1)  # 遅れているもののふがさかのぼって進める
    G.refresh_guild(WORLD, self.guild, START, 0)  # 前のシーズンの日
    self.assertEqual(json.dumps(self.guild, sort_keys=True), snapshot)
    self.assertTrue(board)

  def test_new_season_reposts_everything(self):
    self.board[0].update(status="held", holder="h1")
    G.refresh_guild(WORLD, self.guild, START + timedelta(days=1), 2)
    self.assertTrue(all(e["status"] == "open" for e in self.guild["towns"][self.TOWN]))
    self.assertEqual(self.guild["season"], 2)


class BattleDepthTest(unittest.TestCase):
  """属性・素早さ・特性。"""

  def setUp(self):
    # 持ち替えの仕組みを確かめるための仮の武器（いつもの武器は大剣、持ち替える先は雷の武器の騎兵の槍）。
    # 武具の能力は能力のスキルで上がるので（#483）、攻撃の差がはっきり出る仮の能力のスキルを付ける
    test_skills = {
      f"x_atk{n}": {"id": f"x_atk{n}", "name": f"攻撃 +{n}", "slot": "any", "stat": "atk", "value": n}
      for n in (2, 4, 12, 14)
    }
    test_items = {
      "x_heavy": {"name": "試しの大剣", "fixed_skill": "x_atk14"},
      "x_lance": {"name": "騎兵の槍", "fixed_skill": "x_atk12", "element": "thunder"},
      "x_bow": {"name": "試しの弓", "fixed_skill": "x_atk2"},
      "x_flame": {"name": "試しの炎の剣", "fixed_skill": "x_atk4", "element": "flame", "rarity": "rare"},
      "x_flame_charm": {"name": "試しの炎の御守", "slot": "accessory", "element": "flame", "rarity": "rare"},
    }
    items = {
      k: {"id": k, "slot": "weapon", "rarity": "common", "price": 100} | v for k, v in test_items.items()
    }  # 毎回作り直す
    odawara = WORLD["places"]["odawara"]
    targets = (
      (WORLD["items"], items),
      (WORLD["skills"], test_skills),
      (odawara, {"shop": odawara["shop"] + ["x_lance"]}),
    )
    for target, values in targets:
      patch = mock.patch.dict(target, values)
      patch.start()
      self.addCleanup(patch.stop)

  def hero_state(self, gold=None, **base):
    """base（{"atk": 20} など）は Lv1・装備なしの能力。仮の特性の倍率で作る（能力は状態に書かないので。#446）。"""
    state = G.new_state(WORLD)
    growth = WORLD["season"]["growth"]
    mult = {k: v / growth[k][0] for k, v in base.items()}
    patch = mock.patch.dict(WORLD["season"]["hero_traits"], {"x_test": {"name": "試し", "text": "", "mult": mult}})
    patch.start()
    self.addCleanup(patch.stop)
    state["trait"] = "x_test"
    state["hero"].update(hp=999, potions=0)
    if gold is not None:
      state["hero"]["gold"] = gold
    return state

  def monster(self, **m):
    return {
      "id": "x",
      "name": "試し",
      "level": 2,
      "exp": 1,
      "gold": 0,
      "terrain": "plain",
    } | m

  def test_element_rates(self):
    rates = WORLD["season"]["element_rates"]
    self.assertEqual(G.element_rate(WORLD, "flame", "thunder"), rates["strong"])  # 炎は雷に強い
    self.assertEqual(G.element_rate(WORLD, "thunder", "flame"), rates["weak"])  # 逆は苦手
    self.assertEqual(G.element_rate(WORLD, "ice", "flame"), rates["strong"])  # 氷は炎に強い
    self.assertEqual(G.element_rate(WORLD, "thunder", "ice"), rates["strong"])  # 雷は氷に強い
    self.assertEqual(set(WORLD["elements"]), {"flame", "ice", "thunder"})  # 属性は炎・氷・雷の 3 つ
    self.assertEqual(G.element_rate(WORLD, None, "thunder"), 1.0)  # 属性なし
    self.assertEqual(G.element_rate(WORLD, "flame", None), 1.0)
    for eid, e in WORLD["elements"].items():  # どの属性も、強い相手と弱い相手が 1 つずつ
      self.assertIn(e["strong"], WORLD["elements"])
      self.assertEqual(sum(1 for x in WORLD["elements"].values() if x["strong"] == eid), 1)

  def test_hero_switches_to_the_weapon_that_works(self):
    state = self.hero_state()
    state["inventory"] = {"x_heavy": 1, "x_lance": 1}  # 大剣（攻 14）がいつもの武器、騎兵の槍（攻 12・雷）
    day = day_of(state)
    self.assertEqual(G.equipment(WORLD, state)["weapon"], "x_heavy")
    self.assertEqual(day.pick_weapon(self.monster(element="ice"))[0], "x_lance")  # 雷は氷に強い
    self.assertEqual(day.pick_weapon(self.monster())[0], "x_heavy")
    day.battle(self.monster(element="ice"))
    self.assertIn("騎兵の槍で弱点を突いた", day.events[-1])

  def test_speed_follows_the_weapon_in_hand(self):
    state = self.hero_state(spd=6)
    # いつもは大剣〔追加 体力 +1〕で素早さ 6。騎兵の槍〔追加 素早さ +1〕に持ち替えると素早さ 7
    state["inventory"] = [{"id": "x_heavy", "skill": "stat_vit"}, {"id": "x_lance", "skill": "stat_spd"}]
    day = day_of(state)
    self.assertEqual(G.equipment(WORLD, state)["weapon"], "x_heavy")
    self.assertEqual(day.stats["spd"], 6)
    weapon, rate, held, _ = day.pick_weapon(self.monster(element="ice"))
    self.assertEqual((weapon, held["spd"]), ("x_lance", 7))

  def test_hero_fights_barehanded_rather_than_with_a_weak_element(self):
    state = self.hero_state(atk=20)
    state["inventory"] = {"x_flame": 1}  # 試しの炎の剣（攻 +4・炎・★★）は、氷の物の怪には 0.8 倍
    day = day_of(state)
    self.assertEqual(day.pick_weapon(self.monster(element="ice"))[:2], (None, 1.0))  # 24×0.8 = 19.2 < 20
    self.assertEqual(day.pick_weapon(self.monster(element="thunder"))[0], "x_flame")
    self.assertEqual(day.pick_weapon(self.monster())[0], "x_flame")

  def test_swapped_weapon_brings_all_its_stats(self):
    state = self.hero_state(atk=20, dex=1)
    # 試しの弓〔攻撃 +2〕〔追加 器用さ +1〕、試しの炎の剣〔攻撃 +4〕（炎・★★）
    state["inventory"] = [{"id": "x_bow", "skill": "stat_dex"}, {"id": "x_flame", "skill": None}]
    day = day_of(state)
    self.assertEqual(G.equipment(WORLD, state)["weapon"], "x_flame")  # ★ の多いほう
    weapon, _, held, _ = day.pick_weapon(self.monster(element="ice"))  # 氷には炎が苦手 → 試しの弓に持ち替える
    self.assertEqual(weapon, "x_bow")
    self.assertEqual((held["atk"], held["dex"]), (22, 2))  # 器用さも試しの弓のもの
    _, _, held, _ = day.pick_weapon(self.monster(element="thunder"))
    self.assertEqual(held["dex"], 1)  # 炎の剣のときは器用さ +0

  def test_accessory_element_goes_to_attacks_without_one(self):
    state = self.hero_state(atk=20)
    state["inventory"] = {"iron_sword": 1, "crimson_grass_charm": 1}  # 不動の御守（炎）
    day = day_of(state)
    self.assertEqual(G.attack_element(WORLD, "iron_sword", "crimson_grass_charm"), "flame")  # 属性のない武器にも炎
    self.assertEqual(G.attack_element(WORLD, None, "crimson_grass_charm"), "flame")  # 素手でも
    self.assertEqual(G.attack_element(WORLD, "x_lance", "crimson_grass_charm"), "thunder")  # 属性の武器なら、武器の属性
    _, rate, _, _ = day.pick_weapon(self.monster(element="thunder"))
    self.assertEqual(rate, WORLD["season"]["element_rates"]["strong"])  # 炎は雷に強い
    day.battle(self.monster(element="thunder"))
    self.assertIn("（弱点を突いた）", day.events[-1])
    state["inventory"] = [
      x for x in G.carried(state) if x["id"] != "iron_sword"
    ]  # 素手で弱点を突いても、名前を出さない（落ちない）
    day = day_of(state)
    day.battle(self.monster(element="thunder"))
    self.assertIn("（弱点を突いた）", day.events[-1])

  def test_elemental_accessory_is_worn_unless_the_foe_resists(self):
    state = self.hero_state(atk=20)
    state["inventory"] = {"iron_sword": 1, "soaring_leaf_charm": 1, "crimson_grass_charm": 1}
    # 韋駄天の御守は ★、不動の御守（炎属性）は ★★。★ の多い不動の御守がふだんの御守
    self.assertEqual(G.equipment(WORLD, state)["accessory"], "crimson_grass_charm")
    day = day_of(state)
    _, rate, _, acc = day.pick_weapon(self.monster(element="thunder"))  # 雷の相手: 着けたまま弱点を突く
    self.assertEqual((acc, rate), ("crimson_grass_charm", WORLD["season"]["element_rates"]["strong"]))
    _, rate, held, acc = day.pick_weapon(self.monster(element="ice"))  # 氷には炎が苦手 → 韋駄天の御守に着け替える
    self.assertEqual((acc, rate), ("soaring_leaf_charm", 1.0))
    self.assertEqual(held["spd"], G.stats(WORLD, state, gear=False)["spd"] + 1)  # 韋駄天の御守は〔素早さ +1〕
    _, rate, _, acc = day.pick_weapon(self.monster())  # 属性のない相手は、ふだんの御守のまま
    self.assertEqual((acc, rate), ("crimson_grass_charm", 1.0))

  def test_elemental_accessory_is_swapped_in_against_its_weak_foe(self):
    state = self.hero_state(atk=20)
    state["inventory"] = {
      "iron_sword": 1,
      "silkvine_charm": 1,
      "x_flame_charm": 1,
    }  # 試しの炎の御守は固定スキルのない ★
    WORLD["items"]["x_flame_charm"].update(rarity="common", price=1000)  # setUp で毎回作り直す仮の品
    state.update(personality="diligent")
    self.assertEqual(
      G.equipment(WORLD, state)["accessory"], "silkvine_charm"
    )  # 同じ ★ なら ID の順（得意のない特性。#499: 値段では比べない）
    day = day_of(state)
    _, rate, held, acc = day.pick_weapon(self.monster(element="thunder"))  # 雷の相手: その戦いだけ着け替える
    self.assertEqual((acc, rate), ("x_flame_charm", WORLD["season"]["element_rates"]["strong"]))
    self.assertEqual(held["dex"], G.stats(WORLD, state, gear=False)["dex"])  # その戦いは千手の御守の器 +2 がない
    day.battle(self.monster(element="thunder"))
    self.assertIn("（試しの炎の御守で弱点を突いた）", day.events[-1])
    for enemy in ("ice", "flame", None):  # 弱点を突けない相手では、ふだんの御守のまま
      _, rate, _, acc = day.pick_weapon(self.monster(element=enemy))
      self.assertEqual((acc, rate), ("silkvine_charm", 1.0), enemy)

  def test_elemental_accessory_stays_on_against_neutral_foes(self):
    state = self.hero_state(atk=20)
    state["inventory"] = {"iron_sword": 1, "silkvine_charm": 1, "crimson_grass_charm": 1}  # 器 +5 の御守もある
    day = day_of(state)
    for enemy in (None, "flame"):  # 苦手でない相手なら、器 +5 のほうが少し効いても、ふだんの不動の御守のまま
      self.assertEqual(day.pick_weapon(self.monster(element=enemy))[3], "crimson_grass_charm", enemy)

  def test_weak_spot_note_names_only_what_carried_the_element(self):
    state = self.hero_state(atk=20)
    state["inventory"] = {"x_lance": 1, "soaring_leaf_charm": 1, "crimson_grass_charm": 1}  # 雷の武器と炎の御守
    day = day_of(state)
    # 氷: 雷の槍で突く。攻める属性は槍の雷なので、炎の御守はふだんのまま（効き目は同じ）
    weapon, _, _, acc = day.pick_weapon(self.monster(element="ice"))
    self.assertEqual((weapon, acc), ("x_lance", "crimson_grass_charm"))
    day.battle(self.monster(element="ice"))
    self.assertNotIn("御守で弱点", day.events[-1])  # 弱点を突いたのは槍（ふだんの武器）
    self.assertIn("弱点を突いた", day.events[-1])

  def test_elemental_accessory_is_taken_off_against_a_strong_foe(self):
    state = self.hero_state(atk=20)
    state["inventory"] = {"crimson_grass_charm": 1}  # 御守は不動の御守だけ
    day = day_of(state)
    _, rate, _, acc = day.pick_weapon(self.monster(element="ice"))  # 氷には炎が苦手 → 外して戦う
    self.assertEqual((acc, rate), (None, 1.0))
    _, rate, _, acc = day.pick_weapon(self.monster())
    self.assertEqual((acc, rate), ("crimson_grass_charm", 1.0))  # 属性のない相手は、着けたまま

  def test_shop_buys_the_best_item_it_can_afford(self):
    state = self.hero_state()
    state["hero"]["gold"] = 10000
    state.update(personality="diligent")
    state["hero"]["potions"] = 3
    # 頭の品はどちらも ★ で 400 文（得意のない特性）。先に並ぶ編笠だけを買い、鉢金は買わない（買い直さない。#244）
    day_of(state).shop("edo")
    self.assertIn("wooden_helm", ids(state))
    self.assertNotIn("iron_helm", ids(state))
    calm = self.hero_state(gold=10000)
    calm.update(personality="brave", trait="steadfast")  # 不屈: 〔気力 +1〕の鉢金を買う（#483）
    calm["hero"]["potions"] = 3
    day_of(calm).shop("edo")
    self.assertIn("iron_helm", ids(calm))
    self.assertNotIn("wooden_helm", ids(calm))
    guard = self.hero_state(gold=10000)
    guard.update(personality="brave", trait="guard")  # 鉄壁: 〔防御 +1〕の刺子の着物を買う
    guard["hero"]["potions"] = 3
    day_of(guard).shop("edo")
    self.assertIn("wooden_shield", ids(guard))
    self.assertNotIn("iron_shield", ids(guard))
    owner = self.hero_state(gold=10000)  # 同じ強さの品は買い直さない（宝箱で鉢金を拾っていれば、編笠を買わない）
    owner.update(personality="diligent")
    owner["hero"]["potions"] = 3
    owner["inventory"] = {"iron_helm": 1}
    day_of(owner).shop("edo")
    self.assertNotIn("wooden_helm", ids(owner))
    poor = self.hero_state(gold=300)  # どの品も 400 文なので、300 文では買えない
    poor["hero"]["potions"] = 3
    day_of(poor).shop("edo")
    self.assertEqual(ids(poor), [])
    swap = self.hero_state(gold=10000)  # 編笠しかない不屈の侍は、〔気力 +1〕の鉢金に買い替える
    swap.update(personality="brave", trait="steadfast")
    swap["hero"]["potions"] = 3
    swap["inventory"] = {"wooden_helm": 1}
    day_of(swap).shop("edo")
    self.assertEqual(G.equipment(WORLD, swap)["helmet"], "iron_helm")
    rich = self.hero_state(gold=10000)
    rich["hero"]["potions"] = 3
    day_of(rich).shop("edo")
    charms = [i for i in ids(rich) if WORLD["items"][i]["slot"] == "accessory"]
    self.assertEqual(len(charms), 1)  # 同じ ★・同じ値段の御守は 1 つだけ買う

  def test_shop_buys_weapons_with_new_elements(self):
    state = self.hero_state()
    state["hero"]["gold"] = 10000
    state["inventory"] = {"x_heavy": 1}
    day_of(state).shop("odawara")  # 騎兵の槍（雷）は大剣より弱いが、雷の武器を持っていないので買う
    self.assertIn("x_lance", ids(state))
    # 蔵がいっぱいで、口入れ屋で手放すことになるときは買わない（買っては手放すのを繰り返さない。#405）
    for legendary in (0, 1):
      with self.subTest(legendary=legendary):
        state = self.hero_state(gold=10000)
        cap = WORLD["season"]["storage_cap"] + WORLD["season"]["carry"]["weapon"]
        state["inventory"] = G.instances({"x_heavy": cap, **({"gengaku_odachi": 1} if legendary else {})})
        day_of(state).shop("odawara")
        self.assertNotIn("x_lance", ids(state))
        state["inventory"] = G.instances({"x_heavy": cap - 1, **({"gengaku_odachi": 1} if legendary else {})})
        day_of(state).shop("odawara")
        self.assertEqual("x_lance" in ids(state), legendary == 0)  # ★★★★ を持つと、x_heavy はみな蔵に入り、空きがない

  def test_obtained_gear_beyond_the_carry_limit_goes_to_storage(self):
    """町の外で武具を手に入れても、部位ごとに持てる数のまま戦う。超えた分は蔵に回す（手放すのは口入れ屋。#405）。"""
    state = with_personality("diligent")
    state["inventory"] = gear(("iron_sword", None))
    day = day_of(state)
    day.obtain("steel_sword", "宝箱から")
    self.assertEqual([x["id"] for x in G.carried(state)], ["steel_sword"])
    self.assertEqual([x["id"] for x in G.stored(state)], ["iron_sword"])
    self.assertIn("（装備した）", day.events[-1])
    day.obtain("iron_axe", "宝箱から")
    self.assertEqual([x["id"] for x in G.carried(state)], ["steel_sword"])
    self.assertEqual(sorted(x["id"] for x in G.stored(state)), ["iron_axe", "iron_sword"])

  def test_same_element_is_neutral(self):
    self.assertEqual(G.element_rate(WORLD, "flame", "flame"), 1.0)

  def test_exp_does_not_shrink_with_level_gap(self):
    dog = WORLD["monsters"]["wild_dog"]
    state = G.new_state(WORLD)
    state["hero"]["level"] = 15  # 物の怪（Lv1）よりずっと高くても、経験値は減らない
    G.set_max_hp(WORLD, state)
    state["hero"]["hp"] = G.stats(WORLD, state)["max_hp"]
    day = day_of(state)
    got = []
    day.gain_exp = got.append
    self.assertTrue(day.battle(dict(dog)))
    self.assertEqual(got, [dog["exp"]])

  def test_exp_need_gets_steeper_from_steep_from(self):
    w = copy.deepcopy(WORLD)
    w["season"]["level_up"].update(exp_base=10, exp_power=1.5, steep_from=11, steep_rate=1.05)
    self.assertEqual(G.exp_need(w, 10), round(10 * 10**1.5))  # steep_from の手前は式のまま（316）
    self.assertEqual(G.exp_need(w, 11), round(10 * 11**1.5 * 1.05))  # Lv11 から 1.05 倍（383）
    self.assertEqual(G.exp_need(w, 13), round(10 * 13**1.5 * 1.05**3))  # 1 Lv ごとに重ねる
    w["season"]["level_up"]["steep_rate"] = 1
    self.assertEqual(G.exp_need(w, 19), round(10 * 19**1.5))  # 倍率 1 なら重くならない

  def test_exp_stops_at_max_level(self):
    state = G.new_state(WORLD)
    day = day_of(state)
    day.gain_exp(10**7)
    day.gain_exp(500)
    self.assertEqual((state["hero"]["level"], state["hero"]["exp"]), (WORLD["season"]["max_level"], 0))

  def test_old_names_are_not_current_names(self):
    """前の名前（OLD_NAMES）は、今の物の怪の名前ではない（出番待ちを monsters に移したら、その行を消す。#421）。
    置き換えた先は、今いる物の怪の名前を含む。"""
    names = {m["name"] for m in WORLD["monsters"].values()}
    self.assertFalse(set(G.OLD_NAMES) & names)
    for new in G.OLD_NAMES.values():
      self.assertTrue(any(n in new for n in names), new)

  def test_trait_is_random_and_kept(self):
    traits = {G.pick_trait(WORLD, f"h{i}") for i in range(40)}
    self.assertGreater(len(traits), 2)
    state = G.new_state(WORLD, "h7")
    self.assertEqual(state["trait"], G.pick_trait(WORLD, "h7"))
    self.assertEqual(state["personality"], G.pick_personality(WORLD, "h7"))
    nxt = START
    while G.season_of(WORLD, nxt) == 1:
      nxt += timedelta(days=1)
    G.advance(WORLD, state, START, 0)
    G.advance(WORLD, state, nxt, 0)  # シーズンが変わっても同じ
    self.assertEqual(state["trait"], G.pick_trait(WORLD, "h7"))

  def test_old_state_gets_a_trait(self):
    state = play(1)
    del state["trait"]
    state["hero"].update(base_atk=99, base_spd=99, max_hp=1)  # 前の形式の能力（#446 で使わなくなった）
    with tempfile.TemporaryDirectory() as d:
      path = Path(d) / "h1.json"
      G.save_state(state, path)
      loaded = G.load_state(WORLD, path)
    self.assertEqual(loaded["trait"], G.pick_trait(WORLD, "h1"))
    self.assertFalse(any(k.startswith("base_") for k in loaded["hero"]))  # 読み込みのときに消す
    vit = G.level_stats(WORLD, loaded["trait"], loaded["hero"]["level"])["vit"]
    self.assertEqual(loaded["hero"]["max_hp"], G.hp_of(WORLD, vit))

  def test_old_state_keeps_the_hp_rate(self):
    # 最大 HP の式が変わったので、前の形式の状態は HP の割合を引き継ぐ（#446 のレビュー）。今の形式は HP をそのまま
    for old_hp, old_max, new_state_format in ((29, 58, False), (0, 58, False), (1, 58, False), (29, 58, True)):
      state = G.new_state(WORLD, "h1")
      state["hero"].update(hp=old_hp, max_hp=old_max)
      if not new_state_format:
        state["hero"].update(base_atk=10, base_def=8, base_spd=9, base_dex=7)
      with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "h1.json"
        G.save_state(state, path)
        hero = G.load_state(WORLD, path, "h1")["hero"]
      top = G.stats(WORLD, {"trait": state["trait"], "hero": hero, "inventory": []})["max_hp"]
      want = old_hp if new_state_format else (0 if old_hp == 0 else max(1, W.half_up(top * old_hp / old_max)))
      self.assertEqual(hero["hp"], min(want, top), (old_hp, old_max, new_state_format))

  def grown(self, trait, level):
    state = G.new_state(WORLD)
    state["trait"] = trait
    day = day_of(state)
    while state["hero"]["level"] < level:
      day.gain_exp(G.exp_need(WORLD, state["hero"]["level"]))
    if level > 1:
      self.assertEqual(state["hero"]["hp"], G.stats(WORLD, state)["max_hp"])  # レベルが上がると HP が戻る
    s = G.shown_stats(WORLD, state)[0]
    return tuple(s[k] for k in ("max_hp", "atk", "def", "spd", "dex", "eva", "ki"))

  def test_traits_grow_on_level_up(self):
    # 伸びの表 × 特性の倍率（四捨五入して見る）。最大 HP は体力 × 10（#438・#446）
    self.assertEqual(self.grown("strong", 1), (260, 31, 26, 26, 26, 26, 26))  # 攻撃 26 × 1.2 = 31.2
    self.assertEqual(self.grown("versatile", 1), (268, 27, 27, 27, 27, 27, 27))  # どれも × 1.03（体力 26.78）
    self.assertEqual(self.grown("versatile", 20), (515, 52, 52, 52, 52, 52, 52))  # 50 × 1.03 ＝ 51.5
    self.assertEqual(self.grown("sturdy", 20), (600, 50, 50, 50, 50, 50, 50))  # 体力 × 1.2（#481）
    self.assertEqual(self.grown("strong", 20), (500, 60, 50, 50, 50, 50, 50))  # 攻撃 × 1.2
    self.assertEqual(self.grown("guard", 20), (500, 50, 60, 50, 50, 50, 50))  # 防御 × 1.2
    self.assertEqual(self.grown("swift", 20), (500, 50, 50, 60, 50, 50, 50))  # 素早さ × 1.2
    self.assertEqual(self.grown("skilled", 20), (500, 50, 50, 50, 60, 50, 50))  # 器用さ × 1.2
    self.assertEqual(self.grown("elusive", 20), (500, 50, 50, 50, 50, 60, 50))  # 見切り × 1.2
    self.assertEqual(self.grown("steadfast", 20), (500, 50, 50, 50, 50, 50, 60))  # 気力 × 1.2
    self.assertEqual(
      self.grown("versatile", 15), (433, 43, 43, 43, 43, 43, 43)
    )  # Lv15 の表 42 × 1.03 ＝ 43.26（HP 432.6）

  def test_level_stats_follow_the_growth_table(self):
    season = WORLD["season"]
    for stat in W.HERO_STATS:
      self.assertEqual([G.level_stats(WORLD, None, lv)[stat] for lv in range(1, 21)], season["growth"][stat])
    self.assertAlmostEqual(G.level_stats(WORLD, "strong", 2)["atk"], 32.4)  # 27 × 1.2（特性を掛けた値は小数のまま）
    growth = season["growth"]["atk"]  # Lv1 26 → Lv20 50 を 1 Lv ごとに同じ倍率で結び、四捨五入した整数（#479・#474）
    self.assertEqual(growth, [W.half_up(26 * (50 / 26) ** (i / 19)) for i in range(20)])
    self.assertEqual(G.level_stats(WORLD, None, 99), G.level_stats(WORLD, None, 20))  # 最大レベルまで

  def test_level_stops_at_the_max(self):
    state = G.new_state(WORLD)
    day = day_of(state)
    day.gain_exp(10**7)
    self.assertEqual(state["hero"]["level"], WORLD["season"]["max_level"])

  def test_nothing_drops_when_the_town_has_no_such_rare(self):
    world = with_rares()
    state = G.new_state(world)
    day = G.Day(world, state, START, random.Random(0))
    self.assertIsNone(day.draw_once([["rare", 1]], None))  # 町のない抽選（宝箱など）には、レアはない
    self.assertIsNone(day.draw_once([["epic", 1]], None))  # 上のレアがなく、その下のレアもなければ、何も出ない
    self.assertEqual(day.draw_once([["epic", 1]], "edo"), "x_epic")  # その町に置いてあれば出る


class FallPathsTest(unittest.TestCase):
  """力尽きる経路（道の途中・出発・討伐の行き帰り・旅）。力尽きたら依頼は失敗し、お金と持ち物は残り、
  最後に寄った町で目を覚まして、その日はもう行動しない。"""

  HOME = "edo"

  def hero_state(self, quest, place, road=None):
    state = G.new_state(WORLD)
    state.update(season=1, season_day=5, day=5, place=place, home_town=self.HOME, road=road, quest=quest)
    state["hero"].update(gold=123, potions=0)
    state["inventory"] = {"iron_sword": 1}
    return state

  def deliver(self, town, to):
    quest = {"type": "deliver", "place": to, "report": to, "monster": None, "count": 1}
    quest.update(template="deliver", name="配達", rank=1, text="")
    return G.finish_quest(WORLD, quest, town)

  def advance_until_fall(self, state):
    """1 日（3 行動）進める。最初の道の出来事で力尽きる。道の出来事が何回起きたかを返す。"""
    with mock.patch.object(G.Day, "road_event", autospec=True, return_value=False) as event:
      G.advance(WORLD, state, START, 3)
    return event.call_count

  def assert_fallen(self, state, failed=1):
    self.assertEqual((state["place"], state["road"], state["quest"]), (self.HOME, None, None))
    self.assertEqual(state["season_stats"]["deaths"], 1)
    self.assertEqual(state["season_stats"]["quests_failed"], failed)
    self.assertEqual(state["hero"]["gold"], 123)  # お金・持ち物は減らない
    self.assertEqual(ids(state), ["iron_sword"])
    self.assertEqual(state["hero"]["hp"], G.stats(WORLD, state)["max_hp"])
    self.assertTrue(any("力尽きた" in e for e in state["last"]["events"]))

  def test_fall_in_the_middle_of_a_long_road(self):
    # 甲府 →（3 行動）→ 長野 の途中で力尽きる
    state = self.hero_state(self.deliver("kofu", "nagano"), "kofu", {"to": "nagano", "left": 2})
    self.assertEqual(self.advance_until_fall(state), 1)  # 残りの行動回数があっても、その日はもう動かない
    self.assert_fallen(state)

  def test_fall_when_leaving_for_a_delivery(self):
    state = self.hero_state(self.deliver("edo", "odawara"), "edo")
    self.assertEqual(self.advance_until_fall(state), 1)
    self.assert_fallen(state)

  def test_fall_on_the_way_to_a_hunt(self):
    quest = copy.deepcopy(a_hunt())
    self.assertEqual(quest["steps"][0][0], "go")
    state = self.hero_state(quest, TOWN)
    self.assertEqual(self.advance_until_fall(state), 1)
    self.assert_fallen(state)

  def test_fall_on_the_way_back_from_a_hunt(self):
    quest = copy.deepcopy(a_hunt())
    quest.update(steps=[["back", 1]], progress=quest["count"], away=1)  # 討伐は終わって、帰り道
    state = self.hero_state(quest, TOWN)
    self.assertEqual(self.advance_until_fall(state), 1)
    self.assert_fallen(state)

  def test_fall_on_a_trip_is_not_a_failed_quest(self):
    state = self.hero_state(None, "edo")
    state["quest"] = G.patrol(WORLD, state, random.Random(0))
    self.assertEqual(state["quest"]["type"], "patrol")
    self.assertEqual(self.advance_until_fall(state), 1)
    self.assert_fallen(state, failed=0)  # 旅（報酬のない依頼）は、失敗に数えない

  def test_delivers_when_already_in_the_destination_town(self):
    # 地図が変わって、依頼の届け先の町に戻されたときなど
    state = self.hero_state(self.deliver("edo", "odawara"), "odawara")
    day = day_of(state)
    day.road_event = lambda a, b, stroll=False: True
    self.assertTrue(day.act())
    self.assertEqual(state["season_stats"]["quests_done"], 1)
    self.assertTrue(any("依頼達成" in e for e in day.events))

  def test_reports_when_the_finished_quest_is_in_the_report_town(self):
    # 進み終えた依頼が、報告先の町にいるとき（ふだんの配達は、着いたらその場で報告するので、念のための動き）
    quest = self.deliver("edo", "odawara")
    quest["progress"] = quest["count"]
    state = self.hero_state(quest, "odawara")
    day = day_of(state)
    day.road_event = lambda a, b, stroll=False: True
    self.assertTrue(day.act())
    self.assertEqual(state["season_stats"]["quests_done"], 1)

  def test_goes_to_the_report_town_when_the_quest_is_done_elsewhere(self):
    # 進み終えた依頼が、報告先とは別の町にいるとき（ふだんの配達は届け先で報告するので、念のための動き）
    quest = self.deliver("edo", "odawara")
    quest.update(place="edo", report="odawara", progress=1)
    state = self.hero_state(quest, "edo")
    day = day_of(state)
    day.road_event = lambda a, b, stroll=False: True
    self.assertTrue(day.act())
    self.assertEqual(state["road"]["to"], "odawara")

  def test_a_finished_trip_is_cleared_without_a_report(self):
    state = self.hero_state(None, "odawara")
    quest = G.patrol(WORLD, state, random.Random(0))
    quest.update(place="odawara", progress=quest["count"])  # 旅は報告しない（着いたら終わり）
    state.update(quest=quest, taken=["今日はもう受けた"])
    day = day_of(state)
    day.road_event = lambda a, b, stroll=False: True
    self.assertTrue(day.act())
    self.assertIsNone(state["quest"])


def with_personality(pid, hero_id="h1"):
  """性格 pid のもののふ（最初の町にいる。シーズン 1 の途中なので、advance で持ち物や溜めた行動力が戻らない）。"""
  state = G.new_state(WORLD, hero_id)
  state.update(personality=pid, season=G.season_of(WORLD, START), season_day=1)
  return state


class PersonalityTest(unittest.TestCase):
  """性格（season.json の personalities）と、旅籠・行動力を溜める・散策の表（Issue #95・#226）。"""

  def test_personality_is_random_kept_and_repaired(self):
    kinds = {G.pick_personality(WORLD, f"h{i}") for i in range(200)}
    self.assertEqual(kinds, set(WORLD["season"]["personalities"]))  # どの性格も付く
    styles = {G.pick_style(WORLD, f"h{i}") for i in range(200)}
    self.assertEqual(styles, set(WORLD["season"]["styles"]))  # どの流派も付く（#414）
    with tempfile.TemporaryDirectory() as d:
      path = Path(d) / "h3.json"
      state = G.new_state(WORLD, "h3")
      state.pop("personality")
      state["style"] = "gone"
      state["hero"]["stored"] = 99
      G.save_state(state, path)
      loaded = G.load_state(WORLD, path, "h3")
    self.assertEqual(loaded["personality"], G.pick_personality(WORLD, "h3"))  # ない・消えた性格は付け直す
    self.assertEqual(loaded["style"], G.pick_style(WORLD, "h3"))  # 消えた流派も付け直す
    self.assertEqual(loaded["hero"]["stored"], G.stored_max(WORLD))  # 溜めた行動力は上限まで

  def test_suitable_uses_the_level_range(self):
    q = {"level": [5, 5]}
    self.assertTrue(G.suitable(q, 5, [None, 0]))
    self.assertFalse(G.suitable(q, 4, [None, 0]))  # 自分より強い依頼は受けない（慎重）
    self.assertTrue(G.suitable(q, 2, [None, 3]))
    self.assertFalse(G.suitable(q, 8, [-2, 0]))  # 弱すぎる依頼も受けない（勤勉）
    self.assertFalse(G.suitable({"level": [5, 5], "min_level": 6}, 5, [None, 3]))  # min_level があれば、その Lv から
    self.assertFalse(G.suitable({"level": [15, 15]}, 14, [None, 0]))  # 大物（Lv15）: 慎重は Lv15 から（#502）
    self.assertTrue(G.suitable({"level": [15, 15]}, 12, [None, 3]))  # 勇猛は Lv12 から

  def board_pick(self, personality, levels, ranks):
    """討伐だけの高札（Lv と ★ を作り直す）から、Lv5 のもののふが受ける依頼と、高札の並び。"""
    guild = G.new_guild()
    state = with_personality(personality)
    town = state["place"]
    state["hero"]["level"] = 5
    G.refresh_guild(WORLD, guild, START, 1)
    entries = guild["towns"][town]
    hunt = next(e for e in entries if e["type"] == "hunt" and not e.get("party"))  # 配達は Lv を見ないので討伐だけ
    entries[:] = [dict(copy.deepcopy(hunt), id=f"{hunt['id']}-{i}") for i in range(len(levels))]
    for e, lv, rank in zip(entries, levels, ranks):  # 選び方だけを見る
      e.update(level=[lv, lv], rank=rank, min_level=0)
    G.Day(WORLD, state, START, random.Random(0), guild).take_quest(town)
    return next(e for e in entries if e["status"] == "held"), entries  # 受けた依頼（もののふの写しは Lv を作り直す）

  def test_take_quest_follows_the_type(self):
    # 勇猛は挑戦: 下限なし〜Lv +3。討伐 → Lv の高いもの → ★の多いもの（#427）。範囲より上（Lv9）は受けない
    picked, entries = self.board_pick("brave", [4, 5, 5, 9, 5], [2, 1, 2, 2, 2])
    self.assertEqual((picked["level"][0], picked["rank"]), (5, 2))
    self.assertIs(picked, entries[2])  # 同じ条件（Lv5・★2）なら高札の上のもの
    # 世話焼きは数こなし: Lv −1〜+1。Lv の低いもの → ★の少ないもの
    picked, entries = self.board_pick("caring", [5, 5, 6, 4, 4], [2, 3, 1, 2, 1])
    self.assertIs(picked, entries[4])
    # 勤勉は堅実: Lv −2〜0。自分に近い Lv → ★の少ないもの
    picked, entries = self.board_pick("diligent", [3, 4, 5, 5, 6], [1, 1, 3, 2, 1])
    self.assertIs(picked, entries[3])
    # 慎重は安全: 下限なし〜0。近い Lv（同じ差なら高いほう）
    picked, entries = self.board_pick("careful", [1, 3, 4, 2], [1, 1, 2, 1])
    self.assertIs(picked, entries[2])

  def test_quest_key_puts_boss_elite_and_kind_first(self):
    def pick(rule, quests, level=10):
      return min(quests, key=lambda q: G.quest_key(WORLD, q, level, rule))

    boss = next(m for m, x in WORLD["monsters"].items() if x.get("boss"))
    elite = next(m for m, x in WORLD["monsters"].items() if x.get("elite"))
    hunt = {"type": "hunt", "monster": "tokai_05a", "level": [10, 10], "rank": 4}
    deliver = {"type": "deliver", "level": [3, 3], "rank": 1}
    big = [
      hunt,
      deliver,
      {"type": "hunt", "monster": elite, "level": [8, 8], "rank": 1},
      {"type": "hunt", "monster": boss, "level": [8, 8], "rank": 1},
    ]
    rules = [
      {"kind": k, "level": lv, "rank": r} for k in ("hunt", "deliver") for lv in G.QUEST_LEVEL for r in G.QUEST_RANK
    ]
    for rule in rules:  # どの型も 主 ＞ 大物 を先に
      self.assertIs(pick(rule, big), big[3])
      self.assertIs(pick(rule, big[:3]), big[2])
    safe = {"kind": "deliver", "level": "near", "rank": "few"}
    steady = {"kind": "hunt", "level": "near", "rank": "few"}
    self.assertIs(pick(safe, [hunt, deliver]), deliver)  # 安全は配達が先、堅実は討伐が先（#425 では同じだった）
    self.assertIs(pick(steady, [hunt, deliver]), hunt)
    self.assertEqual(G.quest_key(WORLD, deliver, 15, steady)[2], (0, 0))  # 配達の Lv は自分と同じに数える
    self.assertEqual([G.quest_big(WORLD, q) for q in big], [2, 2, 1, 0])

  def test_elite_ignores_the_lower_level_limit(self):
    # 勤勉（堅実: Lv −2〜0）は Lv20 で、Lv15 の大物の討伐を、範囲の下限を見ずに受ける（#427・#502）
    elite = next(m for m, x in WORLD["monsters"].items() if x.get("elite") and not x.get("boss"))
    lv = G.battle_level(WORLD, WORLD["monsters"][elite])
    self.assertEqual(G.quest_levels(WORLD, {"type": "hunt", "monster": elite}, [-2, 0]), [None, 0])
    self.assertEqual(G.quest_levels(WORLD, {"type": "hunt", "monster": "tokai_05a"}, [-2, 0]), [-2, 0])
    self.assertIsNone(G.quest_levels(WORLD, {"type": "hunt", "monster": elite}, None))
    guild = G.new_guild()
    state = with_personality("diligent")
    town = state["place"]
    state["hero"]["level"] = 20
    G.refresh_guild(WORLD, guild, START, 1)
    guild["towns"][town] = [
      dict(common_hunt(town, seed=i), id=f"q{i}", posted=START.isoformat(), status="open", holder=None)
      for i in range(2)
    ]
    entries = guild["towns"][town]
    entries[0].update(level=[20, 20], rank=1, min_level=0)
    entries[1].update(monster=elite, level=[lv, lv], rank=1, party=G.party_size(WORLD, WORLD["monsters"][elite]))
    G.Day(WORLD, state, START, random.Random(0), guild).take_quest(town)
    self.assertEqual(entries[1].get("members"), [state["id"]])  # 大物の枠に入る
    self.assertEqual(entries[0]["status"], "open")
    # 依頼の Lv（戦いでの Lv）が範囲の上限を超えれば受けない（勤勉は上限 0。#502）
    entries[1].pop("members")
    state.update(quest=None, taken=[])
    state["hero"]["level"] = lv - 1
    G.Day(WORLD, state, START, random.Random(0), guild).take_quest(town)
    self.assertNotIn("members", entries[1])

  def test_take_quest_falls_back_to_the_nearest_level(self):
    guild = G.new_guild()
    state = with_personality("diligent")  # Lv −2〜0。Lv の高いもの
    town = state["place"]
    state["hero"]["level"] = 12
    G.refresh_guild(WORLD, guild, START, 1)
    # 高札を討伐だけにする（配達は Lv を見ないので、いつも範囲に入る）
    guild["towns"][town] = [
      dict(common_hunt(town, seed=i), id=f"q{i}", posted=START.isoformat(), status="open", holder=None)
      for i in range(5)
    ]
    entries = guild["towns"][town]
    for e in entries:  # 範囲（Lv10〜12）に合う依頼がない
      e.update(level=[2, 2], rank=1, min_level=0)
    entries[0].update(level=[5, 5])
    entries[1].update(level=[7, 7])
    entries[2].update(level=[15, 15])  # 範囲より強い依頼は、近くても受けない
    G.Day(WORLD, state, START, random.Random(0), guild).take_quest(town)
    picked = next(e for e in entries if e["status"] == "held")
    self.assertEqual(picked["level"][0], 7)  # 範囲より弱い依頼のうち、いちばん近い Lv7
    # min_level のある依頼は、範囲より弱い依頼でも Lv が足りなければ受けない
    for e in entries:
      e.update(status="open", holder=None)
    entries[1].update(level=[9, 9], min_level=13)
    entries[0].update(level=[7, 7])
    state.update(quest=None, taken=[])
    G.Day(WORLD, state, START, random.Random(0), guild).take_quest(town)
    self.assertIs(next(e for e in entries if e["status"] == "held"), entries[0])
    # 範囲からの外れが同じなら、性格の選び方（高札の上ではなく）
    caring = with_personality("caring")  # 数こなし: Lv −1〜+1（下限あり）。Lv の低いもの → ★の少ないもの
    caring["hero"]["level"] = 12
    for e in entries:
      e.update(status="open", holder=None, level=[2, 2], rank=1, min_level=0)
    entries[1].update(level=[5, 5], rank=3)
    entries[2].update(level=[5, 5], rank=1)
    G.Day(WORLD, caring, START, random.Random(0), guild).take_quest(town)
    self.assertIs(next(e for e in entries if e["status"] == "held"), entries[2])  # 同じ Lv5 なら ★ の少ないもの
    self.assertNotEqual(caring["quest"]["type"], "patrol")  # 旅には出ない
    self.assertEqual(G.level_gap({"level": [5, 5]}, 12, [-2, 0]), 5)
    deliver = {"type": "deliver", "level": [2, 2]}  # 配達は Lv を見ない（どの範囲にも入る）
    self.assertTrue(G.suitable(deliver, 15, [-2, 0]))
    self.assertEqual(G.level_gap(deliver, 15, [-1, 1]), 0)
    self.assertEqual(G.quest_gap({"type": "patrol"}, 15), 0)  # Lv を持たない旅でも落ちない
    self.assertEqual(G.level_gap({"level": [5, 5]}, 12, [None, 0]), 0)

  def test_stay_too_long_and_travel(self):
    limit = WORLD["season"]["stay_days_max"]
    state = with_personality("diligent")
    town = state["place"]
    day = G.Day(WORLD, state, START + timedelta(days=limit - 1), random.Random(0))
    state["stay"] = {"town": town, "since": START.isoformat()}
    day.take_quest(town)
    self.assertNotIn("長くいた", " ".join(day.events))  # 着いた日を 0 日目として、6 日目までは依頼を受ける
    state.update(quest=None, taken=[])
    day = G.Day(WORLD, state, START + timedelta(days=limit), random.Random(0))
    day.take_quest(town)
    self.assertEqual(state["quest"]["type"], "patrol")  # 7 日目（7 日たった日）は依頼を受けずに旅に出る
    self.assertIn(state["quest"]["place"], WORLD["neighbors"][town])
    self.assertIn("長くいたので", day.events[-1])
    day.visit_town(town)  # 討伐から同じ町に戻っても数え直さない
    self.assertEqual(state["stay"], {"town": town, "since": START.isoformat()})
    other = WORLD["neighbors"][town][0]
    day.visit_town(other)  # 別の町に着いたら、その日から数え直す
    self.assertEqual(state["stay"], {"town": other, "since": (START + timedelta(days=limit)).isoformat()})

  def test_stay_waits_until_the_morning_after_a_report(self):
    limit = WORLD["season"]["stay_days_max"]
    state = with_personality("diligent")
    town = state["place"]
    state["stay"] = {"town": town, "since": START.isoformat()}
    day = G.Day(WORLD, state, START + timedelta(days=limit + 1), random.Random(0))
    day.reported = True  # 今日、依頼から帰ってきた
    day.take_quest(town)
    self.assertIsNone(state["quest"])  # 今日は旅に出ない（残りの行動をする）
    self.assertTrue(state["taken"])
    state["stay"]["since"] = None  # 着いた日が壊れていても落ちない（今日から数え直す）
    self.assertFalse(day.stayed_too_long(town))

  def test_deliveries_fit_any_range(self):
    deliver = {"type": "deliver", "level": [2, 2]}
    self.assertTrue(G.suitable(deliver, 5, [1, 3]))  # 0 を含まない範囲でも入る
    self.assertEqual(G.level_gap(deliver, 5, [1, 3]), 0)

  def test_broken_stay_is_reset_on_load(self):
    with tempfile.TemporaryDirectory() as d:
      path = Path(d) / "h1.json"
      for bad in ({"town": "nowhere", "since": "2026-12-01"}, {"town": "edo", "since": "x"}, "x"):
        state = G.new_state(WORLD, "h1")
        state["stay"] = bad
        G.save_state(state, path)
        self.assertIsNone(G.load_state(WORLD, path, "h1")["stay"])

  def test_gear_stat_follows_the_trait(self):
    state = with_personality("brave")
    for trait, stat in (
      ("strong", "atk"),
      ("sturdy", "vit"),
      ("guard", "def"),
      ("swift", "spd"),
      ("skilled", "dex"),
      ("elusive", "eva"),  # #477
      ("steadfast", "ki"),
      ("versatile", None),
    ):
      state["trait"] = trait
      self.assertEqual(G.gear_stat(WORLD, state), stat, trait)
    state.update(personality="careful", trait="strong")  # 性格によらない（#499）
    self.assertEqual(G.gear_stat(WORLD, state), "atk")
    charms = G.instances({"soaring_leaf_charm": 1, "silkvine_charm": 1, "lifeblood_charm": 1})
    for pid, trait, want in (
      ("brave", "swift", "soaring_leaf_charm"),
      ("adventurous", "skilled", "silkvine_charm"),
      ("brave", "sturdy", "lifeblood_charm"),
    ):
      state.update(personality=pid, trait=trait, inventory=[dict(x) for x in charms])
      self.assertEqual(G.equipment(WORLD, state)["accessory"], want, (pid, trait))

  def test_carry_one_per_slot_and_dispose_the_rest(self):
    """どの部位も 1 つだけ持ち、残りは蔵。余った装備は処分する（#405）: 同じ装備の重なりと、固定スキル・追加スキル・属性が
    なく上位の装備があるもの。★ は社に奉納し、★★・★★★ はかけらにする。"""
    world = copy.deepcopy(WORLD)
    world["items"]["x_fire"] = {
      "id": "x_fire",
      "name": "炎の試し",
      "slot": "weapon",
      "rarity": "rare",
      "atk": 0,
      "element": "flame",
    }
    state = with_personality("diligent")
    town = state["place"]
    area = world["places"][town]["area"]
    state["inventory"] = gear(
      ("steel_sword", None),
      ("steel_sword", None),
      ("x_fire", None),
      ("sasaho_spear", "combo"),
      ("iron_sword", None),
      ("iron_axe", None),
      ("wooden_helm", None),
      ("steel_helm", None),
    )
    day = G.Day(world, state, START, random.Random(0))
    day.arrange(town)
    # 部位ごとに 1 つ。追加スキル付きの笹穂の槍は、★ が同じでスキルのない鋼の刀より上位
    self.assertEqual(sorted(x["id"] for x in G.carried(state)), ["sasaho_spear", "steel_helm"])
    self.assertEqual([x["id"] for x in G.stored(state)], ["x_fire"])  # 属性付きは蔵
    self.assertEqual(state["renown"], {town: 3})  # 打刀・鉞・編笠は、上位の装備があるので奉納
    self.assertIn(f"{world['places'][town]['name']}の社に", " ".join(day.events))
    self.assertIn("業物の太刀・業物の太刀を手放した", day.events)  # 重なりと、上位の装備がある ★★ は、かけらにする
    self.assertEqual(state["shards"], {area: 2 * world["season"]["shards"]["rare"]})
    self.assertTrue(G.owns(state, "x_fire"))  # 蔵にあっても自分のもの（店で買い直さない）
    G.start_season(world, state, 2)
    self.assertEqual(len(G.owned(state)), 3)  # 持ち物と蔵はシーズンをまたいで残る

  def test_quest_picks_the_gear_that_fits(self):
    """依頼があるときは、依頼の物の怪に効く対策スキル → 弱点を突ける属性 → 強さの順で持つ。依頼がなければ強さの順（#405）。"""
    world = copy.deepcopy(WORLD)
    ice = next(el for el in ("flame", "ice", "thunder") if G.element_rate(world, el, "flame") > 1)
    world["items"]["x_ice"] = {
      "id": "x_ice",
      "name": "試し",
      "slot": "weapon",
      "rarity": "rare",
      "atk": 1,
      "element": ice,
    }
    state = with_personality("brave")
    state["inventory"] = gear(("cross_spear", None), ("x_ice", None))
    day = G.Day(world, state, START, random.Random(0))
    day.arrange(state["place"])
    self.assertEqual([x["id"] for x in G.carried(state)], ["cross_spear"])
    day.quest_foes = lambda q: [{"element": "flame", "trait": None}]  # 炎の物の怪の依頼
    day.arrange(state["place"], {"type": "hunt"})
    self.assertEqual([x["id"] for x in G.carried(state)], ["x_ice"])  # 弱点を突ける属性の武器に持ち替える
    day.quest_foes = lambda q: [
      {"element": "flame", "trait": "armored"}
    ]  # 硬い物の怪には、鎧通し（十文字槍の固定スキル）
    day.arrange(state["place"], {"type": "hunt"})
    self.assertEqual([x["id"] for x in G.carried(state)], ["cross_spear"])

  def test_storage_cap_and_legendary_gear(self):
    """部位ごとの蔵の上限を超えた分は、持つ順の低いものから処分する。★★★★ は処分せず、上限にも数えない（#405）。"""
    world = copy.deepcopy(WORLD)
    world["season"]["storage_cap"] = 2
    for i in range(4):
      world["items"][f"x_s{i}"] = {
        "id": f"x_s{i}",
        "name": f"試し{i}",
        "slot": "weapon",
        "rarity": "rare",
        "fixed_skill": "stat_atk",
      }
    state = with_personality("diligent")
    area = world["places"][state["place"]]["area"]
    state["inventory"] = gear(
      ("gengaku_odachi", None), ("gengaku_odachi", None), *((f"x_s{i}", "combo") for i in range(4))
    )
    day = G.Day(world, state, START, random.Random(0))
    day.arrange(state["place"])
    self.assertEqual([x["id"] for x in G.carried(state)], ["gengaku_odachi"])
    stored = sorted(x["id"] for x in G.stored(state))
    self.assertEqual(
      stored, ["gengaku_odachi", "x_s2", "x_s3"]
    )  # ★★★★ の 2 つ目は残し、スキル付きは持つ順の上の 2 つまで
    self.assertEqual(state["shards"], {area: 2 * world["season"]["shards"]["rare"]})

  def test_shards_become_a_stone(self):
    """かけらは自動では原石にならず、町の鍛冶屋で per_stone 個と代金を払って原石にする（1 日 1 回。#408）。"""
    state = with_personality("diligent")
    area = WORLD["places"][state["place"]]["area"]
    cfg, inn = WORLD["season"]["shards"], WORLD["season"]["inn"]["price"]
    per = cfg["per_stone"]
    state.update(shards={area: per - 1}, stones={area: 2})
    state["inventory"] = G.instances({"sasaho_spear": 2})
    state["hero"]["gold"] = cfg["price"] + inn - 1  # 旅籠代を残すと 1 文足りない
    day = day_of(state)
    day.arrange(state["place"])
    self.assertEqual(state["shards"], {area: per})  # 手放しただけでは原石にならない
    self.assertEqual(state["stones"], {area: 2})
    day.refine("odawara")
    self.assertEqual(state["shards"], {area: per})  # 払えないので、かけらのまま
    state["shards"][area] = per * 2 + 1  # 10 個を超えても貯まる
    state["hero"]["gold"] += 1
    day.refine("odawara")  # 地方に関係なく、どの町の鍛冶屋でもできる
    self.assertEqual(state["stones"], {area: 3})
    self.assertEqual(state["shards"], {area: per + 1})
    self.assertEqual(state["hero"]["gold"], inn)
    self.assertEqual(
      day.events[-1],
      f"小田原の鍛冶屋で{G.shard_name(WORLD, area)}を {per} 個打ち直し、{G.stone_name(WORLD, area)}を 1 つ作った"
      f"（-{cfg['price']}文）",
    )
    state["hero"]["gold"] = 10**6
    day.refine("odawara")  # 1 日 1 回まで
    self.assertEqual(state["stones"], {area: 3})
    day_of(state).refine("odawara")  # 同じ日に、もう一度町に着いても作らない
    self.assertEqual(state["stones"], {area: 3})
    state["shards"] = {area: per, "tokai": per + 3}
    G.Day(WORLD, state, START + timedelta(days=1), random.Random(0)).refine("odawara")  # 次の日。いちばん多い地方から
    self.assertEqual(state["stones"], {area: 3, "tokai": 1})
    self.assertEqual(state["shards"], {area: per, "tokai": 3})
    state.update(shards={}, stones={area: 3})
    self.assertEqual(G.stone_counts(WORLD, state), [f"{G.stone_name(WORLD, area)}: 3個"])
    state["shards"] = {area: 4, "tokai": 1}
    self.assertEqual(
      G.stone_counts(WORLD, state),
      [f"{G.stone_name(WORLD, area)}: 3個（かけら 4/{per}）", f"{G.stone_name(WORLD, 'tokai')}: 0個（かけら 1/{per}）"],
    )
    state["shards"] = {area: per + 2}  # 原石にできる数あれば、数だけ出す（#408）
    self.assertEqual(G.stone_counts(WORLD, state), [f"{G.stone_name(WORLD, area)}: 3個（かけら {per + 2}個）"])
    state["shards"] = {area: 4, "tokai": 1}
    G.start_season(WORLD, state, 2)
    self.assertEqual(state["shards"], {area: 4, "tokai": 1})  # かけらもシーズンをまたいで残る

  def test_offering_raises_renown_until_the_season_ends(self):
    """余った ★ を社に奉納すると、その町の人望が上がる。シーズンが変わると 0 に戻る（#404）。"""
    state = with_personality("diligent")
    town = state["place"]
    state["inventory"] = G.instances({"wooden_helm": 1, "iron_helm": 1, "steel_helm": 1})
    day = day_of(state)
    day.arrange(town)
    self.assertEqual(ids(state), ["steel_helm"])
    self.assertEqual(G.stored(state), [])
    offer = WORLD["season"]["renown"]["offer"]
    self.assertEqual(state["renown"], {town: offer * 2})
    line = next(e for e in day.events if "の社に" in e)
    self.assertTrue(line.startswith(f"{WORLD['places'][town]['name']}の社に"), line)
    self.assertIn("編笠", line)
    self.assertIn("鉢金", line)
    self.assertTrue(line.endswith(f"を奉納した（人望 +{offer * 2}）"), line)
    self.assertEqual(G.renown_counts(WORLD, state), [f"{WORLD['places'][town]['name']}: {offer * 2}"])
    G.start_season(WORLD, state, 2)
    self.assertEqual(state["renown"], {})

  def test_old_inventory_format_is_read(self):
    with tempfile.TemporaryDirectory() as d:
      path = Path(d) / "h1.json"
      state = G.new_state(WORLD, "h1")
      state["inventory"] = {"iron_sword": 2, "gone": 1}
      state.pop("storage")
      G.save_state(state, path)
      loaded = G.load_state(WORLD, path, "h1")
    self.assertEqual(loaded["inventory"], [{"id": "iron_sword", "skills": []}] * 2)
    self.assertEqual(loaded["storage"], [])

  def test_potion_is_used_below_the_rate_and_zero_hp_falls(self):
    state = with_personality("careful")  # 丸薬は HP 50% 未満
    day = day_of(state)
    max_hp = day.stats["max_hp"]
    state["hero"].update(hp=max_hp // 2 - 1, potions=1)
    day.use_potion()
    self.assertEqual(state["hero"]["potions"], 0)
    self.assertEqual(state["hero"]["hp"], min(max_hp, max_hp // 2 - 1 + int(max_hp * 0.5)))
    strong = dict(WORLD["monsters"]["wild_dog"], level=20, boss="fuji")  # Lv1 には一撃で HP 0 になる強さ
    state["hero"].update(hp=max_hp, potions=3)
    self.assertFalse(day.battle(strong))  # 一撃で 0 になったら、丸薬があっても力尽きる
    self.assertEqual(state["hero"]["potions"], 3)

  def test_potion_is_used_before_a_hit_as_big_as_the_biggest_so_far(self):
    # 丸薬は割合を下回ったときのほか、その戦いで受けたいちばん大きな一撃以下まで HP が減ったら使う（#433）
    state = with_personality("brave")  # 粘り: 丸薬は HP 20% 未満
    day = day_of(state)
    max_hp = day.stats["max_hp"]
    state["hero"].update(hp=max_hp // 2, potions=1)
    day.use_potion(max_hp // 2 - 1)  # 一撃が今の HP より小さければ、まだ使わない
    self.assertEqual(state["hero"]["potions"], 1)
    day.use_potion(max_hp // 2)  # 次の一撃で倒れる HP なら、20% より上でも使う
    self.assertEqual(state["hero"]["potions"], 0)
    state["hero"].update(hp=max_hp, potions=1)
    day.use_potion(max_hp)  # HP が満タンなら使わない
    self.assertEqual(state["hero"]["potions"], 1)
    # 戦いの中では、受けた一撃のうちいちばん大きなものを渡して使う
    day = day_of(state)
    seen = []
    real = day.use_potion
    day.use_potion = lambda biggest=0: (seen.append(biggest), real(biggest))[1]
    state["hero"].update(hp=max_hp, potions=2)
    day.battle(dict(WORLD["monsters"]["wild_dog"]))
    self.assertTrue(seen and all(b > 0 for b in seen) and seen == sorted(seen), seen)

  def test_town_does_not_heal_but_the_inn_does(self):
    state = with_personality("careful")  # 旅籠は HP 70% 未満
    day = day_of(state)
    max_hp = day.stats["max_hp"]
    state["hero"].update(hp=1, gold=100)
    day.visit_town(state["place"])
    self.assertEqual(state["hero"]["hp"], 1)  # 町に着いても回復しない
    self.assertTrue(day.act())  # 依頼を持っていないので、旅籠で休憩する（1 行動）
    self.assertEqual(state["hero"]["hp"], max_hp)
    self.assertLessEqual(state["hero"]["gold"], 100 - WORLD["season"]["inn"]["price"])
    self.assertIn("旅籠で休んだ", " ".join(day.events))

  def test_spare_actions(self):
    town = TOWN
    state = with_personality("careful")  # 休む（溜める）→ 溜まりきったら散策
    state.update(place=town, taken=["x"])
    day = day_of(state)
    day.spare(town)
    self.assertEqual(state["hero"]["stored"], 1)
    state["hero"]["stored"] = G.stored_max(WORLD)
    day.road_event = lambda a, b, stroll=False: stroll or self.fail("散策ではない")
    self.assertTrue(day.spare(town))
    self.assertEqual(state["hero"]["stored"], G.stored_max(WORLD))
    mover = with_personality("adventurous")  # となりの町へ移動する
    mover.update(place=town, taken=["x"])
    mday = day_of(mover)
    mday.road_event = lambda a, b, stroll=False: True
    mday.spare(town)
    self.assertTrue(mover["road"] or mover["place"] in WORLD["neighbors"][town])
    tactician = with_personality("tactician")  # HP 70% 以上なら散策、未満なら溜める
    tactician.update(place=town, taken=["x"])
    tday = day_of(tactician)
    tday.road_event = lambda a, b, stroll=False: True
    tactician["hero"]["hp"] = 1
    tday.spare(town)
    self.assertEqual(tactician["hero"]["stored"], 1)

  def test_stored_actions_finish_a_quest(self):
    per_day = WORLD["season"]["actions_per_day"]
    state = with_personality("diligent")
    state["hero"]["stored"] = 6
    quest = common_hunt()
    G.finish_quest(WORLD, quest, TOWN)
    with mock.patch.object(G.Day, "act", lambda self: state.update(quest=quest) or True):  # 依頼が終わらない
      G.advance(WORLD, state, START)
    self.assertEqual((state["last"]["actions"], state["hero"]["stored"]), (per_day + 6, 0))  # 溜めた分を全部使う
    for trip, road in (
      ({"type": "patrol"}, None),
      (None, {"to": "odawara", "left": 2}),
    ):  # 旅・残りの行動の道には使わない
      walker = with_personality("diligent")
      walker["hero"]["stored"] = 6
      with mock.patch.object(G.Day, "act", lambda self, w=walker, t=trip, r=road: w.update(quest=t, road=r) or True):
        G.advance(WORLD, walker, START)
      self.assertEqual((walker["last"]["actions"], walker["hero"]["stored"]), (per_day, 6))
    rest = with_personality("diligent")  # 休みの日（行動回数 0）は使わない
    rest.update(quest=quest)
    rest["hero"]["stored"] = 6
    G.advance(WORLD, rest, START, actions=0)
    self.assertEqual(rest["hero"]["stored"], 6)

  def test_shop_without_personality_still_buys_potions(self):
    state = G.new_state(WORLD, "h1")
    state["personality"] = None
    price = WORLD["season"]["potion"]["price"]
    state["hero"].update(potions=0, gold=price * 2)
    day_of(state).shop(state["place"])
    self.assertEqual(
      state["hero"]["potions"], 2
    )  # 性格がなくても、丸薬は buy 個まで買う（旅籠に泊まらないので、旅籠代は残さない）
    self.assertEqual(state["hero"]["gold"], 0)

  def test_stored_actions_reset_each_season(self):
    state = with_personality("careful")
    state["hero"]["stored"] = 4
    G.start_season(WORLD, state, 2)
    self.assertEqual(state["hero"]["stored"], 0)

  def test_stroll_uses_its_own_table(self):
    state = with_personality("brave")
    state["hero"]["level"] = 5
    world = copy.deepcopy(WORLD)
    world["season"]["stroll_events"] = {"strong_battle": 1}
    day = G.Day(world, state, START, random.Random(0))
    seen = []
    day.battle = lambda m: seen.append(m["level"]) or True
    for _ in range(20):
      day.road_event(TOWN, WORLD["neighbors"][TOWN][0], stroll=True)
    road = WORLD["road_info"][(TOWN, WORLD["neighbors"][TOWN][0])]["monsters"]
    window = [5 + d for d in WORLD["season"]["stroll_strong_levels"]]
    levels = {WORLD["monsters"][m]["level"] for m, _ in road}
    if any(window[0] <= lv <= window[1] for lv in levels):
      self.assertTrue(all(window[0] <= lv <= window[1] for lv in seen), seen)  # 強い物の怪は Lv +2〜+3
    world["season"]["stroll_events"] = {"treasure": 1}
    world["season"]["stroll_treasure"] = {"potion": 1}
    day = G.Day(world, state, START, random.Random(0))
    potions = state["hero"]["potions"]
    day.road_event(TOWN, WORLD["neighbors"][TOWN][0], stroll=True)
    self.assertEqual(state["hero"]["potions"], potions + 1)

  def test_road_and_stroll_chests_award_a_regional_stone(self):
    for mode in ("road", "stroll"):
      with self.subTest(mode=mode):
        world = copy.deepcopy(WORLD)
        world["season"][f"{mode}_events"] = {"treasure": 1}
        world["season"][f"{mode}_treasure"] = {"stone": 1}
        state = G.new_state(world)
        day = G.Day(world, state, START, random.Random(0))
        day.road_event(TOWN, world["neighbors"][TOWN][0], stroll=mode == "stroll")
        self.assertEqual(state["stones"], {"bando": 1})
        self.assertFalse(state["inventory"])

  def test_chests_hold_common_and_rare_gear(self):
    """宝箱から ★ と ★★ の武具が出る。★★ の配布を止めているときは、★★ の分はお金になる（#405）。"""
    for kind, rare_drops, rarity in (("common", True, "common"), ("rare", True, "rare"), ("common", False, "common")):
      with self.subTest(kind=kind, rare_drops=rare_drops):
        world = copy.deepcopy(WORLD)
        world["season"].update(rare_drops=rare_drops, stroll_events={"treasure": 1}, stroll_treasure={kind: 1})
        state = G.new_state(world)
        day = G.Day(world, state, START, random.Random(0))
        day.road_event(TOWN, world["neighbors"][TOWN][0], stroll=True)
        self.assertEqual([world["items"][x["id"]]["rarity"] for x in G.owned(state)], [rarity])
    world = copy.deepcopy(WORLD)
    world["season"].update(rare_drops=False, stroll_events={"treasure": 1}, stroll_treasure={"rare": 1})
    state = G.new_state(world)
    gold = state["hero"]["gold"]
    day = G.Day(world, state, START, random.Random(0))
    day.road_event(TOWN, world["neighbors"][TOWN][0], stroll=True)
    self.assertFalse(G.owned(state))
    self.assertGreater(state["hero"]["gold"], gold)

  def test_stone_loot_works_in_worlds_without_areas(self):
    world = copy.deepcopy(WORLD)
    world["areas"] = {}
    for place in world["places"].values():
      place.pop("area", None)
    state = G.new_state(world)
    day = G.Day(world, state, START, random.Random(0))
    day.obtain_stones(TOWN, 1, "宝箱から")
    self.assertEqual(state["stones"], {"": 1})
    self.assertEqual(day.events[-1], "宝箱から原石を 1 つ手に入れた")

  def test_shop_buys_potions_first_and_keeps_inn_money(self):
    """丸薬は buy 個になるまで、武具より先に買う。どの性格も同じで、旅籠代は残す（HP が減っていなくても。#408）。"""
    buy, price, inn = (
      WORLD["season"]["potion"]["buy"],
      WORLD["season"]["potion"]["price"],
      WORLD["season"]["inn"]["price"],
    )
    for name in ("careful", "brave"):
      with self.subTest(name=name):
        state = with_personality(name)
        state["hero"].update(potions=0, gold=price * buy + inn + 100)  # 武具は買えない
        day_of(state).shop(state["place"])
        self.assertEqual(state["hero"]["potions"], buy)
        self.assertEqual(state["hero"]["gold"], inn + 100)
    poor = with_personality("brave")
    poor["hero"].update(potions=0, gold=price + inn)
    day_of(poor).shop(poor["place"])
    self.assertEqual((poor["hero"]["potions"], poor["hero"]["gold"]), (1, inn))  # 旅籠代は残す
    rich = with_personality("brave")
    rich["hero"].update(potions=0, gold=10_000)
    day_of(rich).shop(rich["place"])
    self.assertEqual(rich["hero"]["potions"], buy)  # 持てる数（keep）まで買い足さない
    self.assertTrue(rich["inventory"])

  def test_shop_logs_bought_potions(self):
    """丸薬を買ったら、装備と同じ行に買った数を残す（#382）。"""
    price, town = WORLD["season"]["potion"]["price"], WORLD["places"][TOWN]["name"]
    state = with_personality("careful")
    state["hero"].update(potions=0, gold=price * 2 + WORLD["season"]["inn"]["price"])  # 装備は買えない
    day = day_of(state)
    day.shop(TOWN)
    self.assertEqual(state["hero"]["potions"], 2)
    self.assertEqual(day.events[-1], f"{town}で丸薬2個を買った")
    brave = with_personality("brave")  # 装備も買う
    brave["hero"].update(potions=0, gold=10_000)
    day = day_of(brave)
    day.shop(TOWN)
    self.assertTrue(brave["inventory"])
    self.assertRegex(day.events[-1], rf"^{town}で.+と丸薬2個を買った$")
    full = with_personality("careful")  # もう 2 個あれば買わず、丸薬の行も出ない
    full["hero"].update(potions=2, gold=price * 2)
    day = day_of(full)
    day.shop(TOWN)
    self.assertFalse([e for e in day.events if "丸薬" in e])

  def test_treasure_potion_is_capped(self):
    """宝箱の丸薬: 上限（keep）未満なら持つ。持ちきれなければ、HP が減っていれば使い、減っていなければ捨てる（#382）。"""
    world = copy.deepcopy(WORLD)
    world["season"]["road_events"] = {"treasure": 1}
    world["season"]["road_treasure"] = {"potion": 1}
    keep, rate = world["season"]["potion"]["keep"], world["season"]["potion"]["heal_rate"]
    state = with_personality("careful")
    max_hp = G.stats(world, state)["max_hp"]
    cases = (  # (持っている数, HP) → (あとの数, あとの HP, 記録)
      (keep - 1, max_hp, keep, max_hp, "宝箱から丸薬を見つけた"),
      (keep, max_hp, keep, max_hp, "宝箱から丸薬を見つけた。持ちきれないので捨てた"),
      (
        keep,
        1,
        keep,
        1 + int(max_hp * rate),
        f"宝箱から丸薬を見つけた。持ちきれないので、その場で使った（HP {1 + int(max_hp * rate)}/{max_hp}）",
      ),
      (
        keep + 2,
        max_hp - 1,
        keep + 2,
        max_hp,
        f"宝箱から丸薬を見つけた。持ちきれないので、その場で使った（HP {max_hp}/{max_hp}）",
      ),
    )
    for potions, hp, after, hp_after, text in cases:
      with self.subTest(potions=potions, hp=hp):
        state["hero"].update(potions=potions, hp=hp)
        day = G.Day(world, state, START, random.Random(0))
        day.road_event(TOWN, WORLD["neighbors"][TOWN][0])
        self.assertEqual((state["hero"]["potions"], state["hero"]["hp"]), (after, hp_after))
        self.assertEqual(day.events[-1], text)


def gear(*pairs):
  """装備の一覧（(ID, 追加スキルか None) の組から。#484 の形式）。"""
  return [{"id": i, "skills": [k] if k else []} for i, k in pairs]


class SkillTest(unittest.TestCase):
  """装備のスキル（#233）・入れ替え（#234）・性格のルール（#235）。"""

  def test_every_slot_has_skills(self):
    by_slot = {}
    for sk in WORLD["skills"].values():
      by_slot.setdefault(sk["slot"], []).append(sk["id"])
    self.assertEqual(sorted(by_slot), sorted((*W.SLOTS, W.ANY_SLOT)))  # 能力のスキルはどの部位にも（#483）
    sizes = {
      "weapon": 21,
      "helmet": 22,
      "shield": 22,
      "accessory": 21,
      "any": 7,
    }  # 対策を #362・#368・#370、流派の分を #412・#493・#494、能力のスキルを #483 で足した
    for slot, ids in by_slot.items():
      self.assertEqual(len(ids), sizes[slot], slot)
    self.assertFalse([sk["id"] for sk in WORLD["skills"].values() if "kind" in sk])  # 系統はなくした（#366）
    self.assertFalse([k for k, t in WORLD["traits"].items() if "kind" in t])  # 物の怪の性質も同じ（#366）

  def test_smith_follows_the_personality(self):
    price = WORLD["skill_prices"]["rare"]
    brave = with_personality("brave")  # ★★ 以上・付け替える
    brave["inventory"] = gear(("steel_sword", None))
    brave["hero"]["gold"] = 10_000
    day = day_of(brave)
    day.smith(brave["place"])
    self.assertIsNotNone(extra(G.carried(brave)[0]))
    self.assertEqual(brave["hero"]["gold"], 10_000 - price)
    self.assertIn("鍛冶屋", day.events[-1])
    day.smith(brave["place"])  # 1 日 1 回まで
    self.assertEqual(brave["hero"]["gold"], 10_000 - price)
    inn = WORLD["season"]["inn"]["price"]
    for gold, done in ((price + inn - 1, False), (price + inn, True)):  # 旅籠代だけ残す（余裕の倍率はない。#408）
      with self.subTest(gold=gold):
        poor = with_personality("brave")
        poor["inventory"] = gear(("steel_sword", None))
        poor["hero"]["gold"] = gold
        day_of(poor).smith(poor["place"])
        self.assertEqual(extra(G.carried(poor)[0]) is not None, done)
    careful = with_personality("careful")  # ★★★ 以上なので、★★ には付けない
    careful["inventory"] = gear(("steel_sword", None))
    careful["hero"]["gold"] = 10_000
    day_of(careful).smith(careful["place"])
    self.assertIsNone(extra(G.carried(careful)[0]))
    common = with_personality("brave")  # ★ にはスキルを付けない
    common["inventory"] = gear(("iron_sword", None))
    common["hero"]["gold"] = 10_000
    day_of(common).smith(common["place"])
    self.assertIsNone(extra(G.carried(common)[0]))

  def test_bando_legendary_forge_uses_stones_and_gold_once_per_day(self):
    """原石 5 個と 5,000 文で ★★★★ 武具を 1 つ作る（season.json の legendary_forge。#491）。"""
    self.assertEqual(WORLD["season"]["legendary_forge"], {"stones": 5, "price": 5000})
    state = G.new_state(WORLD, "forge-test")
    state["place"] = state["home_town"] = "odawara"
    state["stones"] = {"bando": 10}
    reserve = WORLD["season"]["inn"]["price"]  # 旅籠 1 泊分だけ残す（#408）
    state["hero"]["gold"] = 10_000 + reserve
    day = day_of(state)
    day.forge_legendary("odawara")
    self.assertEqual(state["stones"], {"bando": 5})
    self.assertEqual(state["hero"]["gold"], 5_000 + reserve)
    self.assertEqual(len(G.carried(state)), 1)
    forged = G.carried(state)[0]
    self.assertEqual(WORLD["items"][forged["id"]]["rarity"], "legendary")
    self.assertIsNone(extra(forged))
    self.assertEqual(WORLD["items"][forged["id"]]["forge_town"], "odawara")
    resumed = day_of(state)  # 同じ日付で Day を作り直しても、保存済みの生成済み記録を使う
    resumed.forge_legendary("odawara")
    self.assertEqual(len(G.carried(state)), 1)
    self.assertEqual(state["stones"], {"bando": 5})
    self.assertEqual(state["hero"]["gold"], 5_000 + reserve)

  def test_town_spends_money_in_the_priority_order(self):
    """町に着いたら、丸薬 → かけらを原石に → ★★★★ の生成 → 店の武具 → 鍛冶 の順で払う（旅籠代は残す。#408）。"""
    cfg = WORLD["season"]
    per, inn = cfg["shards"]["per_stone"], cfg["inn"]["price"]
    potions = cfg["potion"]["price"] * cfg["potion"]["buy"]
    state = with_personality("brave")
    state["place"] = state["home_town"] = "odawara"
    state.update(stones={"bando": 4}, shards={"bando": per}, inventory=[])
    state["hero"].update(potions=0, gold=potions + cfg["shards"]["price"] + 5_000 + inn + 100)
    day = day_of(state)
    day.visit_town("odawara")
    self.assertEqual(state["hero"]["potions"], cfg["potion"]["buy"])
    self.assertEqual(state["stones"], {})  # かけらで 5 個にして、そのまま生成に使った
    self.assertEqual(state["shards"], {})
    owned = [WORLD["items"][x["id"]]["rarity"] for x in G.owned(state)]
    self.assertEqual(owned, ["legendary"])  # 店の武具は買えない（100 文しか残らない）
    self.assertEqual(state["hero"]["gold"], inn + 100)
    text = "\n".join(day.events)
    self.assertLess(text.index("打ち直し"), text.index("を 5 個使った"))

  def test_tokai_legendary_forge_in_hamamatsu_uses_tokai_stones(self):
    """東海の名工の鍛冶屋は浜松。潮風銀 5 個で、東海の ★★★★ 武具を作る（坂東の原石は使わない。#336）。"""
    state = G.new_state(WORLD, "tokai-forge")
    state["place"] = state["home_town"] = "hamamatsu"
    state["stones"] = {"bando": 5, "tokai": 5}
    state["hero"]["gold"] = 100_000
    day_of(state).forge_legendary("hamamatsu")
    self.assertEqual(state["stones"], {"bando": 5})
    (forged,) = G.carried(state)
    self.assertEqual(WORLD["items"][forged["id"]]["forge_town"], "hamamatsu")
    state = G.new_state(WORLD, "tokai-forge-2")
    state["place"] = state["home_town"] = "odawara"
    state["stones"] = {"tokai": 5}
    state["hero"]["gold"] = 100_000
    day_of(state).forge_legendary("odawara")  # 小田原では潮風銀は使えない
    self.assertEqual(state["stones"], {"tokai": 5})

  def test_town_visit_triggers_legendary_forge_automatically(self):
    state = G.new_state(WORLD, "automatic-forge")
    state.update(place="odawara", home_town="odawara", season=G.season_of(WORLD, START), season_day=0)
    state["stones"] = {"bando": 5}
    state["hero"]["gold"] = 100_000
    G.advance(WORLD, state, START, actions=0)
    forged = [x for x in G.owned(state) if WORLD["items"][x["id"]]["rarity"] == "legendary"]
    self.assertEqual(len(forged), 1)
    self.assertEqual(sum(state["stones"].values()), 0)
    self.assertTrue(any("玄岳鋼を 5 個使った" in e for e in state["last"]["events"]))

  def test_bando_legendary_forge_requires_materials_money_and_local_smithy(self):
    reserve = WORLD["season"]["inn"]["price"]  # 代金のほかに、旅籠 1 泊分が要る（#408）
    for town, stones, gold in (("odawara", 4, 20_000), ("odawara", 5, 5_000 + reserve - 1), ("edo", 5, 20_000)):
      with self.subTest(town=town, stones=stones, gold=gold):
        state = G.new_state(WORLD, f"forge-{town}-{stones}-{gold}")
        state["place"] = state["home_town"] = town
        state["stones"] = {"bando": stones}
        state["hero"]["gold"] = gold
        day_of(state).forge_legendary(town)
        self.assertFalse(G.carried(state))
        self.assertEqual(state["stones"], {"bando": stones})
        self.assertEqual(state["hero"]["gold"], gold)

  def test_smith_skips_gear_with_a_preferred_skill(self):
    brave = with_personality("brave")
    brave["style"] = "kibaori"  # 流派の武器の優先スキル: 鎧通し・断ち切り（#414）
    world = copy.deepcopy(WORLD)
    world["items"]["x_epic_sword"] = {
      "id": "x_epic_sword",
      "name": "試しの剣",
      "slot": "weapon",
      "rarity": "epic",
      "atk": 1,
    }
    brave["inventory"] = gear(("steel_sword", None), ("x_epic_sword", "pierce"))  # ★ の多い剣には優先スキル
    brave["hero"]["gold"] = 10_000
    day = G.Day(world, brave, START, random.Random(0))
    with mock.patch.object(day.rng, "choice", return_value="hunter"):
      day.smith(brave["place"])
    skills = {x["id"]: extra(x) for x in G.carried(brave)}
    self.assertEqual(skills, {"x_epic_sword": "pierce", "steel_sword": "hunter"})  # 優先スキルの剣は変えず、次の剣に
    self.assertNotIn("（優先スキル）", day.events[-1])
    day.smithed = False  # 次の日: 優先スキルでない手柄の刀は、また付け直す
    with mock.patch.object(day.rng, "choice", return_value="sever"):
      day.smith(brave["place"])
    self.assertEqual({x["id"]: extra(x) for x in G.carried(brave)}["steel_sword"], "sever")
    self.assertIn("（優先スキル）", day.events[-1])
    day.smithed = False  # 全部に優先スキルが付いたら、もう付けない
    gold = brave["hero"]["gold"]
    day.smith(brave["place"])
    self.assertEqual(brave["hero"]["gold"], gold)

  def test_smith_fills_two_slots_of_legendary_gear(self):
    """★★★★ は追加スキルが 2 つ。空いている枠から付け、優先スキルでない枠を先に付けたほうから付け直す（#484）。"""
    brave = with_personality("brave")
    brave["style"] = "kibaori"  # 武器の優先スキル: 鎧通し・断ち切り
    brave["inventory"] = gear(("gengaku_odachi", None))  # 玄岳の大太刀（固定 受け太刀）
    brave["hero"]["gold"] = 100_000
    sword = G.carried(brave)[0]
    day = G.Day(WORLD, brave, START, random.Random(0))

    def smith(skill):
      day.smithed = False
      with mock.patch.object(day.rng, "choice", return_value=skill) as choose:
        day.smith(brave["place"])
      return choose.call_args.args[0] if choose.call_args else None

    smith("hunter")  # 1 つ目の空き
    pool = smith("combo")  # 2 つ目の空き。固定スキルと付いているスキルは候補にない（重ねない）
    self.assertNotIn("parry", pool)
    self.assertNotIn("hunter", pool)
    self.assertEqual(G.equipment_skills(WORLD, sword), ("parry", ["hunter", "combo"]))
    smith("pierce")  # 空きがないので、優先スキルでない枠のうち先に付けた手柄を付け直す
    self.assertEqual(sword["skills"], ["pierce", "combo"])
    self.assertIn("（優先スキル）", day.events[-1])
    smith("sever")  # 鎧通しは残し、二の太刀を付け直す
    self.assertEqual(sword["skills"], ["pierce", "sever"])
    self.assertEqual(G.prefer_index(WORLD, brave, sword), 0)  # いちばん前の優先スキル（鎧通し）の順
    gold = brave["hero"]["gold"]
    self.assertIsNone(smith("combo"))  # 2 つとも優先スキルになったら、もう付けない
    self.assertEqual(brave["hero"]["gold"], gold)
    self.assertEqual(
      G.equipment_skill_note(WORLD, sword), "〔固定 受け太刀〕〔追加 鎧通し〕〔追加 断ち切り〕"
    )  # 日誌・サイトに 2 つ出る

  def test_old_single_skill_format_is_read_and_trimmed(self):
    """前の形式（"skill": X か null）を読み、珍しさの数を超えた追加スキルと、消えたスキルは外す（#484）。"""
    with tempfile.TemporaryDirectory() as d:
      path = Path(d) / "h1.json"
      state = G.new_state(WORLD, "h1")
      state["inventory"] = [{"id": "steel_sword", "skill": "crit_art"}, {"id": "iron_helm", "skill": None}]
      state["storage"] = [
        {"id": "gengaku_odachi", "skills": ["crit_art", "gone", "combo", "pierce"]},  # ★★★★ は 2 つまで
        {"id": "cross_spear", "skills": ["combo", "crit_art"]},  # ★★★ は 1 つまで
        {"id": "gengaku_odachi", "skills": ["parry", "parry", ["x"], "combo"]},  # 固定と同じ・壊れた値は先に外す
      ]
      G.save_state(state, path)
      loaded = G.load_state(WORLD, path, "h1")
    self.assertEqual(
      loaded["inventory"], [{"id": "steel_sword", "skills": ["crit_art"]}, {"id": "iron_helm", "skills": []}]
    )
    self.assertEqual(
      loaded["storage"],
      [
        {"id": "gengaku_odachi", "skills": ["crit_art", "combo"]},
        {"id": "cross_spear", "skills": ["combo"]},
        {"id": "gengaku_odachi", "skills": ["combo"]},
      ],
    )
    day = day_of(loaded)  # そのまま進められる
    day.smith(loaded["place"])

  def test_treasure_gold_is_a_fixed_range(self):
    state = with_personality("brave")
    state["hero"]["level"] = 18
    world = copy.deepcopy(WORLD)
    world["season"]["road_events"] = {"treasure": 1}
    world["season"]["road_treasure"] = {"gold": 1}
    day = G.Day(world, state, START, random.Random(0))
    for _ in range(30):
      gold = state["hero"]["gold"]
      day.road_event(TOWN, WORLD["neighbors"][TOWN][0])
      low, high = WORLD["season"]["treasure_gold"]
      self.assertTrue(low <= state["hero"]["gold"] - gold <= high)  # もののふの Lv に関係なく 10〜30文

  def test_prefer_index(self):
    # 優先スキルは流派で決まり、性格では変わらない（#414）
    for pid in ("brave", "careful"):
      state = with_personality(pid)
      state["style"] = "kibaori"  # 武器の優先スキル: 鎧通し・断ち切り
      self.assertEqual(G.prefer_index(WORLD, state, {"id": "steel_sword", "skill": "pierce"}), 0)
      self.assertEqual(G.prefer_index(WORLD, state, {"id": "steel_sword", "skill": "sever"}), 1)
      self.assertEqual(G.prefer_index(WORLD, state, {"id": "steel_sword", "skill": "crit_art"}), 99)
      self.assertEqual(G.prefer_index(WORLD, state, {"id": "steel_sword", "skill": None}), 99)
    state["style"] = None  # 流派のないもののふ（シミュレーターなど）には、優先スキルがない
    self.assertEqual(G.prefer_index(WORLD, state, {"id": "steel_sword", "skill": "pierce"}), 99)

  def test_arrange_brings_counters_for_the_quest(self):
    state = with_personality("tactician")
    helms = gear(("iron_helm", None), ("wooden_helm", "antidote"))  # 頭の品は 1 つしか持てない
    state["inventory"], state["storage"] = helms[:1], helms[1:]
    poison = next(m for m in WORLD["monsters"].values() if m.get("trait") == "poison")
    quest = {"type": "hunt", "monster": poison["id"]}
    day = day_of(state)
    day.arrange(state["place"], quest)
    self.assertEqual(extra(G.carried(state)[0]), "antidote")  # 毒の物の怪の討伐なので、毒よけの頭の品を持つ

  def test_review_fixes(self):
    # ふだん着ける装備は ★ の多いもの。★ が同じなら、流派の優先スキルの付いたもの
    state = with_personality("thrifty")
    state["style"] = "doto"  # 御守の優先スキル: 薬の節約
    state["inventory"] = gear(("crimson_grass_charm", None), ("lifeblood_charm", "potion_saver"))
    self.assertEqual(G.worn(WORLD, state)["accessory"]["id"], "crimson_grass_charm")  # ★★ を先に
    state["inventory"] = gear(("silkvine_charm", None), ("silkvine_charm", "potion_saver"))
    self.assertEqual(extra(G.worn(WORLD, state)["accessory"]), "potion_saver")
    state["inventory"] = gear(("silkvine_charm", "haggle"))
    self.assertEqual(day_of(state).price(100), 90)
    # 鍛冶屋は、蔵の装備には付けない
    state = with_personality("brave")
    state["inventory"], state["storage"] = [], gear(("steel_sword", None))
    state["hero"]["gold"] = 10_000
    day_of(state).smith(state["place"])
    self.assertIsNone(extra(G.stored(state)[0]))
    self.assertEqual(state["hero"]["gold"], 10_000)
    # 店は、蔵のもっと強い品より弱い品を買わない
    state = with_personality("brave")
    state["inventory"], state["storage"] = gear(("wooden_helm", "antidote")), gear(("iron_helm", None))
    state["hero"]["gold"] = 10_000
    day_of(state).shop(state["place"])
    self.assertFalse(G.owns(state, "x_none"))
    self.assertEqual(sum(WORLD["items"][x["id"]]["slot"] == "helmet" for x in G.owned(state)), 2)  # 頭の品は買わない
    # id のない持ち物は、読み込むときに捨てる
    with tempfile.TemporaryDirectory() as d:
      path = Path(d) / "h1.json"
      bad = G.new_state(WORLD, "h1")
      bad["inventory"] = [{"skill": "pierce"}, {"id": "iron_sword", "skill": None}]
      G.save_state(bad, path)
      self.assertEqual(G.load_state(WORLD, path, "h1")["inventory"], gear(("iron_sword", None)))

  def test_review_fixes_2(self):
    # 依頼がないときは、対策スキルのために強い胴の品を蔵にしまわない
    state = with_personality("brave")
    world = copy.deepcopy(WORLD)
    world["items"]["x_leg_shield"] = {
      "id": "x_leg_shield",
      "name": "伝説の鎧",
      "slot": "shield",
      "rarity": "legendary",
      "def": 1,
    }
    state["inventory"] = gear(("x_leg_shield", None), ("steel_shield", "swarm_guard"))
    G.Day(world, state, START, random.Random(0)).arrange(state["place"])
    self.assertEqual(G.carried(state)[0]["id"], "x_leg_shield")
    # 今の依頼の物の怪に効く対策スキルは、鍛冶屋で付け直さない
    careful = with_personality("brave")
    poison = next(m for m in WORLD["monsters"].values() if m.get("trait") == "poison")
    careful["quest"] = {"type": "hunt", "monster": poison["id"]}
    careful["inventory"] = gear(("steel_helm", "antidote"))
    careful["hero"]["gold"] = 10_000
    day = day_of(careful)
    day.smith(careful["place"])
    self.assertEqual(extra(G.carried(careful)[0]), "antidote")

  def test_battle_skills(self):
    state = with_personality("brave")
    day = day_of(state)
    poison = dict(WORLD["monsters"]["wild_dog"], trait="poison")
    state["inventory"] = gear(("iron_helm", "antidote"))
    self.assertTrue(day.battle(poison))
    self.assertNotIn("毒で HP", " ".join(day.events))  # 毒よけ（勝ったあとに効くスキル）

  def test_beast_hunt_traits_match_the_skill_text(self):
    """狩人の守りが効く性質（BEAST_TRAITS）は、どれも物の怪の性質にあり、スキルのしくみの文に名前が出る（#412）。"""
    logic = WORLD["skills"]["beast_hunt"]["logic"]
    for t in G.BEAST_TRAITS:
      self.assertIn(t, WORLD["traits"])
      self.assertIn(WORLD["traits"][t]["name"], logic)

  def test_trait_skill_groups_match_the_skill_text(self):
    """破邪流・牙折流・看破流の対策スキルが効く性質は、どれも物の怪の性質にあり、しくみの文に名前が出る（#494）。"""
    for traits, sids in (
      (G.SPIRIT_TRAITS, ("exorcist_blade", "barrier")),
      (G.BEAST_TRAITS, ("beast_sense", "hunt_lore")),
      (G.WATCH_TRAITS, ("kanpa_blade", "kanpa_eye", "kanpa_stance", "kanpa_charm")),
    ):
      for sid in sids:
        for t in traits:
          self.assertIn(t, WORLD["traits"])
          self.assertIn(WORLD["traits"][t]["name"], WORLD["skills"][sid]["logic"], sid)

  def test_fixed_and_additional_skills_both_apply(self):
    state = with_personality("brave")
    state["inventory"] = gear(
      ("cross_spear", "crit_art"),
      ("iron_face_guard", "focus"),
      ("yamabushi_robe", None),
      ("road_guard_charm", "haggle"),
    )
    day = day_of(state)
    self.assertEqual((day.skill("pierce"), day.skill("crit_art"), day.skill("focus")), (1.1, 3, 1.25))
    self.assertTrue(day.skill("insight"))
    self.assertEqual(day.skill("second_wind"), 0.05)
    self.assertEqual(day.event_weights(False)["battle"], WORLD["season"]["road_events"]["battle"] * 0.75)
    self.assertEqual(day.price(100), 90)

  def test_smith_excludes_fixed_skill_and_fills_old_duplicate_slot(self):
    state = with_personality("brave")
    state["hero"]["gold"] = 10_000
    state["inventory"] = gear(("cross_spear", "pierce"))
    day = day_of(state)
    obtained = state["inventory"][0]
    self.assertEqual(G.equipment_skills(WORLD, obtained), ("pierce", []))
    with mock.patch.object(day.rng, "choice", return_value="combo") as choose:
      day.smith(TOWN)
    self.assertNotIn("pierce", choose.call_args.args[0])
    self.assertEqual(G.equipment_skills(WORLD, obtained), ("pierce", ["combo"]))
    self.assertTrue(day.smithed)

  def test_money_and_travel_skills(self):
    state = with_personality("brave")
    state["inventory"] = gear(("lifeblood_charm", "haggle"))
    day = day_of(state)
    self.assertEqual(day.price(100), 90)  # 値切り
    state["inventory"] = gear(("lifeblood_charm", "stealth"))
    weights = day.event_weights(False)
    base = WORLD["season"]["road_events"]
    self.assertLess(weights["battle"], base["battle"])  # 忍び足
    self.assertAlmostEqual(sum(weights.values()), sum(base.values()))  # 減った分は「何もない」へ
    state["inventory"] = gear(("iron_sword", "hunter"))
    state["quest"] = common_hunt()
    G.finish_quest(WORLD, state["quest"], TOWN)
    gold = state["hero"]["gold"]
    day.report(state["quest"] | {"reward": {"exp": 0, "gold": 100, "item": None}})
    self.assertEqual(state["hero"]["gold"], gold + 120)  # 手柄


class NewCombatTest(unittest.TestCase):
  """戦いの計算（#438 の仕様、#446）。スキル・性質は SkillTraitCombatTest（#447）。"""

  world = WORLD

  def hero(self, hid="x1", trait="strong", level=15, gear=(), personality="careful", potions=0):
    state = G.new_state(self.world, hid)
    state.update(trait=trait, personality=personality, style=None)
    state["hero"]["level"] = level
    G.set_max_hp(self.world, state)
    state["inventory"] = [{"id": g, "skill": None} for g in gear]
    state["hero"].update(hp=G.stats(self.world, state)["max_hp"], potions=potions, exp=0)
    return state

  def test_stats_come_from_the_table_trait_and_gear(self):
    season = self.world["season"]
    state = self.hero()
    s = G.stats(self.world, state)
    self.assertAlmostEqual(s["atk"], season["growth"]["atk"][14] * 1.2)  # 怪力: 攻撃 × 1.2
    self.assertEqual(s["def"], season["growth"]["def"][14])
    self.assertEqual(s["max_hp"], W.half_up(season["growth"]["vit"][14] * 10))  # 最大 HP ＝ 体力 × 10（四捨五入）
    self.assertEqual(state["hero"]["max_hp"], s["max_hp"])  # 状態の max_hp は、装備なしの最大 HP
    self.assertFalse(any(k.startswith("base_") for k in state["hero"]))  # 能力は状態に書かない
    # 装備は、能力のスキルの値を足す（#483）: 延命の御守〔体力 +1〕、千手の御守〔器用さ +1〕
    s2 = G.stats(self.world, self.hero(gear=("lifeblood_charm",)))
    self.assertAlmostEqual(s2["vit"], s["vit"] + 1)
    self.assertEqual(s2["max_hp"], G.hp_of(self.world, s["vit"] + 1))
    s3 = G.stats(self.world, self.hero(gear=("silkvine_charm",)))
    self.assertAlmostEqual(s3["dex"], s["dex"] + 1)
    self.assertEqual(G.stats(self.world, self.hero(gear=("silkvine_charm",)), gear=False), s)

  def test_stats_never_go_below_one(self):
    state = self.hero(level=1, gear=("soaring_leaf_charm",))  # 韋駄天の御守〔素早さ +1〕
    world = copy.deepcopy(self.world)
    world["skills"]["stat_spd"]["value"] = -99  # 下げるスキルはないが、仮に大きく下げても 1 で止まる
    self.assertEqual(G.stats(world, state)["spd"], 1.0)

  def test_shown_stats_are_integers(self):
    # サイト・日誌には、四捨五入した値と、装備なしの値を「基本」として出す
    state = self.hero(trait="skilled", gear=("wooden_shield",))  # 刺子の着物〔防御 +1〕
    shown, base = G.shown_stats(self.world, state)
    self.assertTrue(all(isinstance(x, int) for x in (*shown.values(), *base.values())))
    self.assertEqual(shown["dex"], W.half_up(self.world["season"]["growth"]["dex"][14] * 1.2))
    self.assertEqual(shown["def"] - base["def"], 1)  # 42 + 1 = 43（基本は 42）

  def test_site_pages_can_be_built(self):
    import view
    import website

    state = self.hero("h1", trait="skilled", gear=("silkvine_charm",))
    self.assertIn("能力", website.hero_stats(self.world, state))
    line = next(x for x in view.build_text(self.world, state).splitlines() if x.startswith("最大HP "))
    self.assertNotIn(".", line)  # 能力は整数で出す
    self.assertIn("器用さ 51（基本 50）", line)  # 技巧: 器用さ 42 × 1.2 ＋ 千手の御守〔器用さ +1〕＝ 51.4（基本 50.4）
    for name in ("体力", "攻撃", "防御", "素早さ", "見切り", "気力"):  # 7 つの能力（#449）
      self.assertIn(f"{name} ", line)
    page = website.hero_stats(self.world, state)
    for name in ("最大HP", "体力", "見切り", "気力"):
      self.assertIn(f'<div class="k">{name}</div>', page)

  def test_traits_keep_the_stat_they_grow(self):
    # 同じ ★ の装備を選ぶときの、特性の得意な能力（#244・#499）
    state = self.hero(trait="strong")
    self.assertEqual(G.gear_stat(self.world, state), "atk")
    self.assertEqual(G.gear_stat(self.world, dict(state, trait="sturdy")), "vit")

  def test_roster_traits(self):
    # 名簿の付け替え（#445）: 天運の金太（h7。前は強運）は自在、霞（h2）は空蝉、権六（h9）は不屈
    roster = {r["id"]: r["trait"] for r in json.loads((ROOT / "world" / "roster.json").read_text())["heroes"]}
    self.assertEqual((roster["h7"], roster["h2"], roster["h9"]), ("versatile", "elusive", "steadfast"))
    self.assertNotIn("lucky", roster.values())
    self.assertEqual(set(roster.values()), set(self.world["season"]["hero_traits"]))  # どの特性も誰かが持つ

  def test_monster_values_come_from_level_and_form(self):
    season = self.world["season"]
    road = season["combat"]["monsters"]["road"]
    # 道の物の怪（Lv1。息切れ）: 体力 × 0.23・攻撃 × 0.855 に、形の倍率を掛ける（#453・#462）
    dog = self.world["monsters"]["wild_dog"]
    self.assertEqual(dog["form"], "winded")
    got = G.battle_monster(self.world, dog)
    form = road["forms"]["winded"]["mult"]
    self.assertAlmostEqual(got["vit"], season["growth"]["vit"][0] * 0.23 * form["vit"])
    self.assertAlmostEqual(got["atk"], season["growth"]["atk"][0] * road["mult"]["atk"] * form["atk"])
    self.assertAlmostEqual(got["ki"], season["growth"]["ki"][0] * form["ki"])
    self.assertEqual(got["max_hp"], W.half_up(got["vit"] * 10))
    # 形を書いていない物の怪は標準
    plain = {k: v for k, v in dog.items() if k != "form"}
    self.assertEqual(G.battle_monster(self.world, plain), G.battle_monster(self.world, dict(dog, form="standard")))
    monk = G.battle_monster(self.world, self.world["monsters"]["sea_monk"])  # 大物（Lv13）: 2 つ上の Lv15 の表から
    self.assertAlmostEqual(
      monk["atk"], season["growth"]["atk"][14] * season["combat"]["monsters"]["elite"]["mult"]["atk"]
    )
    self.assertEqual(monk["spd"], season["growth"]["spd"][14])
    # 大物・主は、さらに 1 体ずつの倍率（battle）を掛ける（#454。海坊主は体力・気力・見切り）
    battle = self.world["monsters"]["sea_monk"]["battle"]
    elite = season["combat"]["monsters"]["elite"]["mult"]
    self.assertAlmostEqual(monk["vit"], season["growth"]["vit"][14] * elite["vit"] * battle["vit"])
    self.assertAlmostEqual(monk["ki"], season["growth"]["ki"][14] * battle["ki"])

  def test_new_hero_starts_with_full_hp(self):
    state = G.new_state(self.world, "x1")
    self.assertEqual(state["hero"]["hp"], G.stats(self.world, state)["max_hp"])

  def test_battle_is_repeatable_and_hp_stays_an_integer(self):
    dog = self.world["monsters"]["forest_wolf"]
    results = []
    for _ in range(2):
      state = self.hero(level=dog["level"], potions=1)
      day = G.Day(self.world, state, START, random.Random("v2"))
      results.append((G.party_battle([day], dict(dog)), state["hero"]["hp"], day.events))
    self.assertEqual(results[0], results[1])
    self.assertIsInstance(results[0][1], int)
    self.assertTrue(results[0][0])

  def test_road_monsters_leave_about_80_percent(self):
    # #438 の基準: 自在のもののふが同じ Lv の道の物の怪と戦うと、残り HP は約 80%（丸薬なし）。
    # どの形も、Lv10 で合わせた（#453）。性質のない Lv10 の物の怪（輪入道）を、形だけ変えて確かめる
    base = self.world["monsters"]["wild_bison"]
    self.assertEqual((base["level"], base.get("trait")), (10, None))
    for form in W.road_forms(self.world["season"]):
      m = dict(base, form=form)
      left = []
      for seed in range(300):
        state = self.hero(trait="versatile", level=m["level"], personality="careful")
        self.assertTrue(G.party_battle([G.Day(self.world, state, START, random.Random(seed))], dict(m)))
        left.append(state["hero"]["hp"] / G.stats(self.world, state)["max_hp"])
      self.assertTrue(0.75 <= sum(left) / len(left) <= 0.85, (form, sum(left) / len(left)))

  def test_fatigue_lowers_attack_and_defense(self):
    # 疲れは、動く間隔のほかに攻撃と防御も下げる（#474）。気力の高い不屈は疲れにくいので、疲れの効きが強いほど、
    # 長い戦い（体力が多く疲れにくい、粘りの物の怪）での自在との差が大きくなる
    def left(fatigue, trait):
      world = copy.deepcopy(WORLD)
      world["season"]["combat"]["coef"]["fatigue_dmg"] = fatigue
      self.world = world
      m = dict(world["monsters"]["wild_bison"], form="tenacious")
      out = 0.0
      for seed in range(200):
        state = self.hero(trait=trait, level=m["level"])
        G.party_battle([G.Day(world, state, START, random.Random(seed))], dict(m))
        out += state["hero"]["hp"] / G.stats(world, state)["max_hp"]
      return out / 200

    try:
      weak = left(0.01, "steadfast") - left(0.01, "versatile")
      strong = left(0.6, "steadfast") - left(0.6, "versatile")
    finally:
      self.world = WORLD
    self.assertGreater(strong, weak + 0.05)

  def test_party_fights_the_boss(self):
    # 仮の主（酒呑童子。Lv18 → Lv20 の表から）: Lv20 の 3 人なら勝つこともあり、1 人ではまず勝てない
    boss = self.world["monsters"]["den_lord"]
    wins = {1: 0, 3: 0}
    for party in wins:
      for seed in range(60):
        days = [
          G.Day(self.world, self.hero(f"x{k}", "versatile", 20, potions=3), START, random.Random(f"{seed}-{k}"))
          for k in range(party)
        ]
        wins[party] += G.party_battle(days, dict(boss))
    self.assertEqual(wins[1], 0)
    self.assertGreater(wins[3], 0)


class SkillTraitCombatTest(unittest.TestCase):
  """戦いの中のスキルと物の怪の性質（#447）。同じ乱数の種で、スキル・性質のあり・なしを比べる
  （乱数を引かないスキル・性質は、効き目のほかは同じ戦いになる）。"""

  BASE = ("steel_sword", "steel_helm", "steel_shield", "harae_charm")
  SLOT = {"weapon": 0, "helmet": 1, "shield": 2, "accessory": 3}

  def setUp(self):
    self.world = copy.deepcopy(WORLD)

  def hero(self, skills=(), level=10, trait="versatile", gear=None, used=None):
    state = G.new_state(self.world, "x1")
    state.update(trait=trait, personality="careful", style=None)
    state["hero"]["level"] = level
    G.set_max_hp(self.world, state)
    gear = list(gear or self.BASE)
    inv = [{"id": g, "skill": None} for g in gear]
    for sid in skills:
      inv[self.SLOT[self.world["skills"][sid]["slot"]]]["skill"] = sid
    state["inventory"] = inv
    state["hero"].update(hp=G.stats(self.world, state)["max_hp"], potions=0, exp=0)
    if used:
      state["used_today"] = {"date": START.isoformat(), **used}
    return state

  def monster(self, trait=None, level=10, **kw):
    m = dict(self.world["monsters"]["wild_dog"], level=level, form="standard", **kw)  # 形は標準（#453）
    m.pop("trait", None)
    if trait:
      m["trait"] = trait
    return m

  def road(self, **mult):
    self.world["season"]["combat"]["monsters"]["road"]["mult"].update(mult)

  def fight(self, monster, seed, skills=(), **kw):
    """(勝ったか, 残り HP, 日誌, 状態)。"""
    state = self.hero(skills, **kw)
    day = G.Day(self.world, state, START, random.Random(seed))
    day.gain_exp = lambda exp: None
    won = G.party_battle([day], dict(monster))
    return won, state["hero"]["hp"], day.events, state

  def compare(self, monster, skills, seeds=range(40), monster_without=None, **kw):
    """種ごとの (スキルありの残り HP, なしの残り HP)。"""
    return [
      (self.fight(monster, s, skills, **kw)[1], self.fight(monster_without or monster, s, (), **kw)[1]) for s in seeds
    ]

  def assert_never_worse(self, pairs, better=True):
    self.assertTrue(all(a >= b for a, b in pairs), pairs)
    if better:
      self.assertGreater(sum(a for a, _ in pairs), sum(b for _, b in pairs))

  def assert_better_on_average(self, pairs):
    self.assertGreater(sum(a for a, _ in pairs), sum(b for _, b in pairs))

  # 物の怪の性質 --------------------------------------------------------------------
  def test_traits_change_the_monster_stats(self):
    base = G.battle_monster(self.world, self.monster())
    for trait, change, hits in (
      ("fierce", {"atk": 1.3, "def": 0.8}, 1),
      ("armored", {"atk": 0.9, "def": 1.3}, 1),
      ("swarm", {"vit": 1.2, "atk": 0.5}, 2),
      ("regen", {}, 1),
    ):
      m, n = G.trait_battle_monster(self.world, self.monster(trait))
      self.assertEqual(n, hits)
      for k in W.HERO_STATS:
        self.assertAlmostEqual(m[k], base[k] * change.get(k, 1), msg=(trait, k))
      self.assertEqual(m["max_hp"], G.hp_of(self.world, m["vit"]))
    self.assertGreater(G.trait_battle_monster(self.world, self.monster("swarm"))[0]["max_hp"], base["max_hp"])

  def test_scale_comes_from_the_stats_before_traits(self):
    # 決めたこと 1（#447）: 戦いの規模 G・物差し P は、性質で変える前の物の怪の能力で計算する
    m = self.monster("armored")
    with mock.patch.object(G, "_gmean", wraps=G._gmean) as gmean:
      self.fight(m, 1)
    monsters = [c.args[0] for c in gmean.call_args_list if c.args[0] and "monster" not in c.args[0][0]]
    self.assertIn([G.battle_monster(self.world, m)], monsters)
    self.assertNotIn([G.trait_battle_monster(self.world, m)[0]], monsters)

  def test_monster_traits_make_the_fight_harder(self):
    # 凶暴・硬い・群れ・手負い・再生・幻・金縛り・精気吸いは、性質のない物の怪よりもののふの残り HP が減る
    for trait in ("fierce", "armored", "swarm", "wounded", "regen", "phantom", "bind", "drain"):
      pairs = [(self.fight(self.monster(), s)[1], self.fight(self.monster(trait), s)[1]) for s in range(40)]
      self.assert_better_on_average(pairs)

  def test_wounded_hits_harder_below_half(self):
    pairs = [(self.fight(self.monster(), s)[1], self.fight(self.monster("wounded"), s)[1]) for s in range(30)]
    self.assert_never_worse(pairs)  # 乱数を引かないので、残り HP は性質がないときより多くならない
    # 一撃で倒せる物の怪は、半分を切ったまま攻撃してこないので、手負いでも性質がないときと同じ
    self.road(vit=0.01, dex=50)
    for s in range(20):
      self.assertEqual(self.fight(self.monster("wounded"), s)[:2], self.fight(self.monster(), s)[:2])

  def test_counter_skills_cancel_their_trait(self):
    # 乱数を引かない打ち消し（鎮め・断ち切り・精気封じ・見破り・護符）は、性質のない物の怪と同じ戦いになる
    for trait, sid in (
      ("wounded", "calm_beast"),
      ("regen", "sever"),
      ("drain", "seal_drain"),
      ("phantom", "see_through"),
      ("bind", "ward_bind"),
    ):
      for s in range(10):
        self.assertEqual(self.fight(self.monster(trait), s, (sid,))[:2], self.fight(self.monster(), s)[:2], trait)

  def test_phantom_and_bind_are_logged_once(self):
    self.world["traits"]["phantom"]["value"] = 0.9
    events = self.fight(self.monster("phantom"), 1)[2]
    self.assertEqual(events.count("攻撃がすり抜けた"), 1)
    self.world["traits"]["bind"]["value"] = 1.0
    events = self.fight(self.monster("bind"), 1)[2]
    self.assertEqual(events.count("金縛りで体が動かなくなった"), 1)

  def test_bind_skips_the_next_action(self):
    # 金縛りが必ずかかると、もののふは物の怪の攻撃のあと、1 回おきにしか動けない → 残り HP が減る
    self.world["traits"]["bind"]["value"] = 1.0
    pairs = [(self.fight(self.monster(), s)[1], self.fight(self.monster("bind"), s)[1]) for s in range(30)]
    self.assert_better_on_average(pairs)

  def test_regen_and_drain_heal_the_monster(self):
    # 再生 100% なら、毎回 HP が戻るので、まず倒せない（断ち切りがあれば倒せる）
    self.world["traits"]["regen"]["value"] = 1.0
    self.assertFalse(any(self.fight(self.monster("regen"), s)[0] for s in range(5)))
    self.assertTrue(all(self.fight(self.monster("regen"), s, ("sever",))[0] for s in range(5)))
    # 精気吸い: 乱数を引かないので、残り HP は性質がないときより多くならず、戻った分だけ長い戦いになる
    self.world["traits"]["drain"]["value"] = 1.0
    pairs = [(self.fight(self.monster(), s)[1], self.fight(self.monster("drain"), s)[1]) for s in range(30)]
    self.assert_never_worse(pairs)

  def test_first_strike_insight_and_first_move(self):
    # 一撃で倒し合う強さにすると、先に動いたほうが勝つ（器用さを上げて、どちらもかわせないようにする）
    self.road(atk=50, vit=0.01, dex=50)
    first = self.monster("first_strike")
    self.assertFalse(any(self.fight(first, s)[0] for s in range(10)))  # 先手: 物の怪が最初に動く
    self.assertFalse(any(self.fight(first, s, ("first_move",))[0] for s in range(10)))  # 先駆けより先
    self.assertTrue(all(self.fight(self.monster(), s, ("first_move",))[0] for s in range(10)))  # 先駆け: もののふが最初
    plain = [self.fight(self.monster(), s)[0] for s in range(40)]
    self.assertEqual([self.fight(first, s, ("insight",))[0] for s in range(40)], plain)  # 機先: 先手を打ち消す
    self.assertTrue(any(plain) and not all(plain))

  def test_curse_lowers_attack_for_the_rest_of_the_day(self):
    won, _, events, state = self.fight(self.monster("curse"), 1)
    self.assertTrue(won)
    self.assertIn("祟られて、力が出なくなった", events)
    self.assertTrue(state["used_today"]["cursed"])
    _, _, events, state = self.fight(self.monster("curse"), 1, ("purify",))
    self.assertNotIn("祟られて、力が出なくなった", events)
    self.assertNotIn("cursed", state.get("used_today") or {})
    pairs = [
      (self.fight(self.monster(), s)[1], self.fight(self.monster(), s, used={"cursed": True})[1]) for s in range(30)
    ]
    self.assert_better_on_average(pairs)  # 祟られていると、攻撃 × 0.9

  # スキル ------------------------------------------------------------------------
  def test_guard_skills_lower_the_damage(self):
    # 受け太刀（素早さが相手以上）・魔除け（属性のある物の怪）・守りの心得・残心・金剛は、乱数を引かない
    fire = self.monster(element="flame")
    self.assert_never_worse(self.compare(self.monster(), ("parry",)))
    self.assert_never_worse(self.compare(fire, ("element_guard",)))
    self.assert_never_worse(self.compare(self.monster(), ("crit_guard",)))
    self.assert_never_worse(self.compare(self.monster(), ("zanshin",)))
    self.assertEqual(self.compare(self.monster(), ("element_guard",)), self.compare(self.monster(), ()))
    self.road(spd=2)  # 物の怪のほうが速ければ、受け太刀は効かない
    self.assertEqual(
      self.compare(self.monster(), ("parry",), seeds=range(10)), self.compare(self.monster(), (), seeds=range(10))
    )

  def test_calm_works_below_30_percent(self):
    self.road(vit=1, atk=1.2)  # 長い戦いにして、HP が 30% を切るようにする（武具の能力は #483 で小さくなった）
    pairs = self.compare(self.monster(), ("calm",))
    self.assert_never_worse(pairs)

  def test_sturdy_can_take_no_damage(self):
    self.road(atk=0.001)  # どの攻撃も四捨五入で 0
    self.assertEqual(self.fight(self.monster(), 1, ("sturdy",))[1], G.stats(self.world, self.hero())["max_hp"])
    self.assertLess(self.fight(self.monster(), 1)[1], G.stats(self.world, self.hero())["max_hp"])

  def test_decoy_and_endure_once_a_day(self):
    _, hp, events, state = self.fight(self.monster(), 1, ("decoy",))
    self.assertIn("身代わりが攻撃を受けた", events)
    self.assertTrue(state["used_today"]["decoyed"])
    self.assertGreater(hp, self.fight(self.monster(), 1)[1])
    self.assertNotIn("身代わりが攻撃を受けた", self.fight(self.monster(), 1, ("decoy",), used={"decoyed": True})[2])
    # 踏ん張り: 先手の一撃で倒れるところを HP 1 で耐え、次の自分の一撃で倒す
    self.road(atk=50, vit=0.01, dex=50)
    won, hp, events, _ = self.fight(self.monster("first_strike"), 1, ("endure",))
    self.assertEqual((won, hp), (True, 1))
    self.assertIn("踏ん張って倒れずに耐えた", events)
    self.assertFalse(self.fight(self.monster("first_strike"), 1, ("endure",), used={"endured": True})[0])

  def test_attack_skills_end_the_fight_sooner(self):
    # 会心の心得・心眼・とどめ・二の太刀・身軽・返し技は、ダメージか攻撃の回数が増えて、受けるダメージが減る
    self.road(vit=1)
    for sid in ("crit_art", "focus", "finisher", "combo", "light_step", "counter"):
      self.assert_better_on_average(self.compare(self.monster(), (sid,), seeds=range(60), trait="swift"))
    for trait, sid in (("armored", "pierce"), ("armored", "vital_eye"), ("fierce", "beast_hunt")):
      self.assert_never_worse(self.compare(self.monster(trait), (sid,)))
    self.assertEqual(
      self.compare(self.monster(), ("pierce",)), self.compare(self.monster(), ())
    )  # 硬くなければ効かない

  def fight_on(self, monster, seed, skills=(), hunting=0, war_cry=False, **kw):
    """fight と同じ。討伐の連戦の途中（hunting 体目まで倒した）か、勝ち鬨の御守の効く戦いにして戦う（#493）。"""
    state = self.hero(skills, **kw)
    day = G.Day(self.world, state, START, random.Random(seed))
    day.gain_exp = lambda exp: None
    day.hunting, day.chain_kills = bool(hunting), hunting
    if war_cry:
      day.remember("war_cry")
    won = G.party_battle([day], dict(monster))
    return won, state["hero"]["hp"], day.events, day

  def test_style_guard_skills_lower_the_damage(self):
    # 鍔迫り・鉢金の守りは乱数を引かず、受けるダメージだけが減る（#493）
    for sid in ("blade_lock", "brow_guard"):
      self.assert_never_worse(self.compare(self.monster(), (sid,)))
    self.road(vit=1, atk=1.2)  # 長い戦いにして、HP が 30% を切るようにする
    self.assert_never_worse(self.compare(self.monster(), ("unbowed",)))  # 不撓

  def test_break_fall_cuts_big_hits(self):
    # 受け身: 1 回で最大 HP の 30% を超えるダメージだけが減る（#493）
    self.road(atk=8, vit=0.1)  # 大きな一撃を受けても勝てるよう、物の怪の HP を小さくする
    self.assert_never_worse(self.compare(self.monster(), ("break_fall",), seeds=range(20)))
    self.road(atk=0.5)  # 小さい一撃しか受けなければ、効かない
    self.assertEqual(self.compare(self.monster(), ("break_fall",)), self.compare(self.monster(), ()))

  def test_style_attack_skills_end_the_fight_sooner(self):
    # 会心・ダメージ・かわし・やり返しが増えて、戦いが短くなり、受けるダメージが減る（#493）
    self.road(vit=1)
    for sid in (
      "iai",
      "sharp_eye",
      "keen_sight",
      "single_stroke",
      "crit_charm",
      "flurry",
      "tailwind_charm",
      "riposte",
      "retort_charm",
      "firm_charm",
      "water_charm",
      "water_moon",
      "clear_mirror",
      "swallow_cut",
    ):
      with self.subTest(sid=sid):
        self.assert_better_on_average(self.compare(self.monster(), (sid,), seeds=range(60), trait="swift"))

  def test_mirror_stance_returns_part_of_big_hits(self):
    # 鏡の構え: 受けたダメージの value 倍（四捨五入）を返す。返す分が 0 なら、効かない（#493）
    self.road(vit=1)
    self.world["skills"]["mirror_stance"]["value"] = 0.2  # 道の物の怪の一撃でも返す分が出るようにする
    self.assert_better_on_average(self.compare(self.monster(), ("mirror_stance",), seeds=range(60)))
    self.world["skills"]["mirror_stance"]["value"] = 0.001
    self.assertEqual(self.compare(self.monster(), ("mirror_stance",)), self.compare(self.monster(), ()))

  def test_speed_skills_need_to_be_faster(self):
    # 疾風の太刀・風の衣は、素早さが物の怪より高いときだけ効く（#493）
    self.road(vit=1, spd=0.5)
    for sid in ("swift_blade", "wind_cloak"):
      self.assert_better_on_average(self.compare(self.monster(), (sid,), seeds=range(60)))
    self.road(spd=3)
    for sid in ("swift_blade", "wind_cloak"):
      self.assertEqual(
        self.compare(self.monster(), (sid,), seeds=range(10)), self.compare(self.monster(), (), seeds=range(10))
      )

  def test_last_stand_works_below_30_percent(self):
    self.road(vit=1, atk=1.2)  # 長い戦いにして、HP が 30% を切るようにする（#493）
    self.assert_better_on_average(self.compare(self.monster(), ("last_stand",), seeds=range(60)))

  def test_chain_skills_work_from_the_second_monster(self):
    # 気炎・不退の構え: 討伐の連戦で、1 体倒したあとから効く（#493）
    self.road(vit=1)
    for sid in ("fervor", "unyielding"):
      with self.subTest(sid=sid):
        first = [(self.fight_on(self.monster(), s, (sid,))[1], self.fight(self.monster(), s)[1]) for s in range(20)]
        self.assertEqual([a for a, _ in first], [b for _, b in first])  # 1 体目は効かない
        later = [
          (self.fight_on(self.monster(), s, (sid,), hunting=2)[1], self.fight_on(self.monster(), s, hunting=2)[1])
          for s in range(60)
        ]
        self.assert_better_on_average(later)

  def test_hunting_counts_kills_and_war_cry_charm_carries_to_the_next_fight(self):
    _, _, _, day = self.fight_on(self.monster(), 1, ("war_cry_charm",), hunting=1)
    self.assertEqual(day.chain_kills, 2)  # 連戦で倒した数が増える
    self.assertTrue(day.state["used_today"]["war_cry"])  # 勝ち鬨の御守: 次の戦いに効く（仲間の番の戦いでも）
    self.assertNotIn(
      "war_cry", self.fight_on(self.monster(), 1)[3].state.get("used_today") or {}
    )  # 御守がなければ効かない
    _, _, _, day = self.fight_on(self.monster(), 1, war_cry=True)  # 御守なしで戦うと、残っていた分も消える
    self.assertNotIn("war_cry", day.state["used_today"])
    self.road(vit=1)
    pairs = [
      (self.fight_on(self.monster(), s, ("war_cry_charm",), war_cry=True)[1], self.fight(self.monster(), s)[1])
      for s in range(40)
    ]
    self.assert_never_worse(pairs)  # 最初の攻撃だけが強くなる（乱数は引かない）

  def test_trait_skills_work_only_on_their_traits(self):
    # 破魔の太刀・結界（破邪流の性質）、狩りの心得（牙折流の性質）、看破の太刀・看破の構え・看破の眼（看破流の性質）（#494）
    self.road(vit=1)
    for sid, trait, other in (
      ("exorcist_blade", "bind", "poison"),
      ("barrier", "drain", "fierce"),
      ("hunt_lore", "fierce", "drain"),
      ("kanpa_blade", "poison", "bind"),
      ("kanpa_stance", "summon", "fierce"),
      ("kanpa_eye", "poison", "drain"),
    ):
      with self.subTest(sid=sid):
        self.assert_better_on_average(self.compare(self.monster(trait), (sid,), seeds=range(60)))
        self.assertEqual(
          self.compare(self.monster(other), (sid,), seeds=range(10)),
          self.compare(self.monster(other), (), seeds=range(10)),
        )

  def test_beast_sense_moves_first_against_beasts(self):
    # 獣の気配: 牙折流の性質の物の怪との戦いでは、もののふが最初に動く（#494）
    self.road(atk=50, vit=0.01, dex=50)  # 一撃で倒し合う強さにすると、先に動いたほうが勝つ
    beast = self.monster("armored")
    self.assertTrue(all(self.fight(beast, s, ("beast_sense",))[0] for s in range(10)))
    self.assertFalse(all(self.fight(beast, s)[0] for s in range(10)))
    plain = self.monster("poison")
    self.assertEqual(
      [self.fight(plain, s, ("beast_sense",))[0] for s in range(10)], [self.fight(plain, s)[0] for s in range(10)]
    )

  def test_poison_seal_and_kanpa_charm_after_the_fight(self):
    # 毒封じ: 毒の減りが半分（四捨五入）。看破の御守: 看破流の性質の物の怪から手に入るお金 × 1.2（#494）
    lost = lambda events: next(int(e.split("HP が ")[1].split(" ")[0]) for e in events if e.startswith("毒で HP が"))  # noqa: E731
    won, hp, events, state = self.fight(self.monster("poison"), 1, ("poison_seal",))
    full = max(1, G.stats(self.world, state)["max_hp"] // 10)  # 毒の減り（最大 HP の 1/10）
    self.assertTrue(won)
    self.assertEqual(lost(events), min(hp + lost(events) - 1, W.half_up(full * 0.5)))  # 残り HP 1 までに収める
    self.assertEqual(lost(self.fight(self.monster("poison"), 1)[2]), min(hp + lost(events) - 1, full))
    for trait, more in (("poison", True), ("drain", False)):
      with_charm = self.fight(self.monster(trait), 1, ("kanpa_charm",))[3]["hero"]["gold"]
      without = self.fight(self.monster(trait), 1)[3]["hero"]["gold"]
      self.assertEqual(with_charm > without, more, trait)

  def test_deflect_and_swarm_guard(self):
    # 受け流し: 凶暴の攻撃の増え分がなくなる（防御は下がったまま）ので、性質のない物の怪より楽になる
    self.assert_never_worse(self.compare(self.monster("fierce"), ("deflect",), monster_without=self.monster()))
    self.assert_better_on_average(self.compare(self.monster("swarm"), ("swarm_guard",)))

  def test_skill_values(self):
    sk = {s["id"]: s.get("value") for s in json.loads((ROOT / "world" / "items.json").read_text())["skills"]}
    self.assertEqual(
      [sk[k] for k in ("crit_art", "focus", "crit_guard", "combo", "parry", "calm")], [3, 1.25, 1.5, 1.1, 0.9, 0.8]
    )

  def test_weak_point_raises_the_element_rate(self):
    charm = "crimson_grass_charm"
    enemy = next(e for e in self.world["elements"] if G.element_rate(self.world, "flame", e) > 1)
    m = self.monster(element=enemy)
    gear = ("steel_sword", "steel_helm", "steel_shield", charm)
    day = G.Day(self.world, self.hero(gear=gear), START, random.Random(1))
    self.assertEqual(day.pick_gear(m)[1], self.world["season"]["element_rates"]["strong"])
    day = G.Day(self.world, self.hero(("weak_point",), gear=gear), START, random.Random(1))
    self.assertEqual(day.pick_gear(m)[1], 1.4)


if __name__ == "__main__":
  unittest.main()
