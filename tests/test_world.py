import copy
import json
import random
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import game as G  # noqa: E402
import world as W  # noqa: E402

RAW = W.load_raw()
RAW_MONSTERS = {m["id"]: m for m in RAW["monsters"]}
WORLD = W.build(copy.deepcopy(RAW))


def road_monster(raw: dict, mid: str) -> dict:
  """読み込む前のデータの、道の物の怪。"""
  return next(m for m in raw["monsters"] if m["id"] == mid)


def den_lord(raw: dict) -> dict:
  """読み込む前のデータの、酒呑童子（主）。"""
  return next(m for m in raw["monsters"] if m["id"] == "den_lord")


def errors_after(change) -> list[str]:
  raw = copy.deepcopy(RAW)
  change(raw)
  return W.validate(raw)


class DataTest(unittest.TestCase):
  """world/ の下のデータに誤りがないこと（手で編集したら、まずこのテストが通るか確かめる）。"""

  def test_world_data_is_valid(self):
    self.assertEqual(W.validate(RAW), [])

  def test_quest_texts_do_not_use_game_terms(self):
    """依頼の文（作中の文）に、ゲームの用語を使わない。"""
    texts = []

    def walk(value):
      if isinstance(value, str):
        texts.append(value)
      elif isinstance(value, list):
        for v in value:
          walk(v)
      elif isinstance(value, dict):
        for v in value.values():
          walk(v)

    for key in ("hunts", "deliveries", "town_quests"):
      walk(RAW[key])
    self.assertGreater(len(texts), 40)
    for text in texts:
      for word in ("シーズン", "レベル", "経験値"):
        self.assertNotIn(word, text, text)  # ゲームの用語は、作中の文に出さない

  def test_load_world_builds_routes(self):
    world = W.load_world()
    start = world["starts"][0]
    for pid in world["towns"]:  # 町にはどこからでも陸路・航路で行ける
      self.assertIn(pid, world["dist"][start])
    self.assertEqual(world["dist"][start][start], 0)
    for pid in world["dungeons"]:  # 霊場へは（まだ）行けない
      self.assertNotIn(pid, world["dist"][start])

  def test_every_road_has_monsters(self):
    world = W.load_world()
    for key, info in world["road_info"].items():
      self.assertTrue(info["monsters"], key)
      ends = {world["places"][p]["area"] for p in key}
      for mid, weight in info["monsters"]:
        if info["sea"]:  # 航路は、その海域の物の怪（#347）
          self.assertEqual(world["monsters"][mid]["sea"], info["sea"])
        else:  # 両端の町の地方の物の怪（#265）
          self.assertIn(world["monsters"][mid]["area"], ends)
        self.assertIn(world["monsters"][mid]["terrain"], info["terrain"])  # 道の地形に住む物の怪（#267）
        self.assertGreater(weight, 0)

  def test_each_area_has_two_monsters_per_level(self):
    """道の物の怪は、陸の地方も海域も Lv ごとに 2 体ずつ（陸の地方は #354 でそろえた）。
    陸の地方は海に住む物の怪を持たない（海は海域。#347）。"""
    world = W.load_world()
    road = [m for m in world["monsters"].values() if W.on_road(m)]
    for area in world["areas"]:
      here = [m for m in road if m.get("area") == area]
      self.assertFalse([m["id"] for m in here if m["terrain"] == "sea"], area)
      self.assertEqual(sorted(m["level"] for m in here), sorted(list(range(1, 16)) * 2), area)
    for sea in world["seas"]:
      here = [m for m in road if m.get("sea") == sea]
      self.assertEqual(sorted(m["level"] for m in here), sorted(list(range(1, 16)) * 2), sea)
    names = [m["name"] for m in world["monsters"].values()]
    self.assertEqual(len(names), len(set(names)))  # 地方・海域どうしで名前が重ならない

  def test_hero_trait_favored_stat_matches_mult(self):
    # 自在以外の特性は、倍率を掛ける能力を得意（strong_stat）にする。装備選び（性格の「伸ばす」）と手引きの表に使う（#477）
    world = W.load_world()
    for tid, t in world["season"]["hero_traits"].items():
      if tid == "versatile":
        self.assertNotIn("strong_stat", t)
        continue
      with self.subTest(trait=tid):
        self.assertEqual([t.get("strong_stat")], list(t["mult"]))

  def test_road_monster_traits_vary_by_area(self):
    """道の物の怪の性質は、地方・海域ごとに振る（#355。坂東の型を写すのはやめた）。
    - 同じ地方（海域）の同じ Lv の 2 体は、性質が重ならない（どちらも性質なし、もない）
    - 同じ Lv で、性質の組み合わせが同じ地方・海域は 2 つまで
    - 地方・海域ごとに、どの性質も Lv1〜7 と Lv8〜15 の両方にいる
      金縛り・精気吸い（#368）は、地方・海域のうち 5 か所ずつにだけいる。いる所では Lv1〜7 と Lv8〜15 の両方にいる
      （性質が 11 あると、どこにも全部を置けば性質なしが 3 割を切るため）
      化かし・呼び寄せ・祟り（#370）は、地方・海域ごとにどれか 1 つだけが、1 体以上いる（3〜4 か所ずつ。Lv 帯は問わない。
      まんべんなく出すより、性質の種類をそろえておくため）
    - 性質なしは、道の物の怪全体の 25〜40%（#368 で、3 割から下げた。性質が 11 あると 3 割を保てないため）"""
    world = W.load_world()
    road = [m for m in world["monsters"].values() if W.on_road(m)]
    groups: dict[tuple, list] = {}
    for m in road:
      groups.setdefault((m.get("area") or m.get("sea"), m["level"]), []).append(m.get("trait"))
    combos: dict[tuple, int] = {}
    for (place, level), traits in groups.items():
      self.assertEqual(len(set(traits)), 2, (place, level, traits))
      key = (level, frozenset(traits))
      combos[key] = combos.get(key, 0) + 1
    self.assertEqual([k for k, n in combos.items() if n > 2], [])
    local = {"bind": 5, "drain": 5}  # 一部の地方・海域にだけいる性質と、いる所の数
    after = ("trick", "summon", "curse")  # 戦いのあとに効く性質（#370）
    places = [*world["areas"], *world["seas"]]
    for place in places:
      found = [m.get("trait") for m in road if (m.get("area") or m.get("sea")) == place and m.get("trait") in after]
      self.assertEqual(len(set(found)), 1, (place, found))  # どれか 1 つだけ（1 体以上）
    for trait in after:
      found = [p for p in places if any(trait in groups[(p, lv)] for lv in range(1, 16))]
      self.assertIn(len(found), (3, 4), trait)
    for trait in [t for t in world["traits"] if t not in after]:
      found = [p for p in places if any(trait in groups[(p, lv)] for lv in range(1, 16))]
      self.assertEqual(len(found), local.get(trait, len(places)), trait)
      for place in found:
        for low, high in ((1, 7), (8, 15)):
          self.assertTrue(any(trait in groups[(place, lv)] for lv in range(low, high + 1)), (place, trait, low, high))
    none = sum(1 for m in road if m.get("trait") is None)
    self.assertTrue(0.25 <= none / len(road) <= 0.4, none)

  def test_trait_logic_matches_the_code(self):
    """性質のしくみ（logic）に書いた数が、戦いのコードの数（game.TRAIT_STATS）と合う（#362・#447）。
    盗みの数はデータの名前で書く。"""
    world = W.load_world()
    traits = world["traits"]
    cases = {"fierce": ("攻撃", "防御"), "armored": ("攻撃", "防御"), "swarm": ("体力", "攻撃")}
    names = {"vit": "体力", "atk": "攻撃", "def": "防御"}
    for trait, shown in cases.items():
      mult, hits = G.TRAIT_STATS[trait]
      self.assertEqual(sorted(names[k] for k in mult), sorted(shown), trait)
      for k, v in mult.items():
        self.assertIn(f"{names[k]} × {v:g}", traits[trait]["logic"], trait)
      if hits > 1:
        self.assertIn(f"{hits} 回攻撃", traits[trait]["logic"], trait)
    for name in ("value", "steal", "gold_rate"):  # 盗みの数は書き写さず、データの名前で書く（手引きで値になる。#364）
      self.assertIn(name, traits["thief"]["logic"])

  def test_road_monster_names_match_their_traits(self):
    """名前が性質を表す道の物の怪は、その性質（#355）。「〜の群れ」は群れ、名前に「毒」があれば毒。"""
    world = W.load_world()
    for m in world["monsters"].values():
      if not W.on_road(m):
        continue
      if m["name"].endswith("の群れ"):
        self.assertEqual(m.get("trait"), "swarm", m["id"])
      if "毒" in m["name"]:
        self.assertEqual(m.get("trait"), "poison", m["id"])

  def test_every_road_has_a_foe_for_every_level_even_before_opening(self):
    raw = copy.deepcopy(RAW)
    raw["map"].pop("open", None)  # 開放していない道（航路も）でも、Lv1〜15 のどのもののふにも Lv −3〜+1 の相手がいる
    world = W.build(raw)
    low, high = world["season"]["encounter_levels"]
    for key, info in world["road_info"].items():
      for level in range(1, 16):
        levels = {world["monsters"][m]["level"] for m, _ in G.encounters(world, info["monsters"], level)}
        self.assertTrue(levels and all(level + low <= x <= level + high for x in levels), (key, level, levels))

  def test_every_terrain_has_a_foe_for_every_level(self):
    """道の地形ごとに、Lv1〜15 のどのもののふにも Lv −3〜+1 の物の怪が住む（#269）。陸路は両端の地方それぞれで、
    航路はその海域で（#347）。"""
    raw = copy.deepcopy(RAW)
    raw["map"].pop("open", None)  # 開放していない道も
    world = W.build(raw)
    low, high = world["season"]["encounter_levels"]
    road_foes = [m for m in world["monsters"].values() if W.on_road(m)]
    for r in raw["map"]["roads"]:
      if r.get("kind", "land") == "trail":
        continue
      areas = {world["places"][r["from"]]["area"], world["places"][r["to"]]["area"]}
      for t, _ in r["terrain"]:
        for level in range(1, 16):
          here = {
            m.get("area") or m.get("sea")
            for m in road_foes
            if m["terrain"] == t and level + low <= m["level"] <= level + high
          }
          if r.get("kind") == "sea":
            self.assertIn(r["sea"], here, (r["from"], r["to"], t, level))
          else:
            self.assertFalse(areas - here, (r["from"], r["to"], t, level))  # 北陸の雪原の Lv1 も #354 で埋めた

  def test_road_weights_follow_the_terrain_shares(self):
    world = W.load_world()
    info = world["road_info"][("kofu", "nagano")]  # 坂東の中の道。地形の割合 = その地形の物の怪の重みの合計
    road = next(r for r in RAW["map"]["roads"] if {r["from"], r["to"]} == {"kofu", "nagano"})
    total = sum(w for _, w in road["terrain"])
    for t, w in road["terrain"]:
      got = sum(x for m, x in info["monsters"] if world["monsters"][m]["terrain"] == t)
      self.assertAlmostEqual(got, w / total, msg=t)

  def test_terrain_without_monsters_is_left_out(self):
    raw = copy.deepcopy(RAW)
    road = next(r for r in raw["map"]["roads"] if {r["from"], r["to"]} == {"edo", "odawara"})
    road["terrain"] = [["plain", 1], ["wetland", 9]]  # 坂東に湿地の物の怪はいない
    info = W.build(raw)["road_info"][("edo", "odawara")]
    self.assertTrue(info["monsters"])
    self.assertAlmostEqual(sum(w for _, w in info["monsters"]), 1.0)  # 湿地の分は、住む物の怪のいる地形で分け直す
    self.assertEqual({RAW_MONSTERS[m]["terrain"] for m, _ in info["monsters"]}, {"plain"})

  def test_sea_route_has_only_its_sea_monsters(self):
    """航路に出るのは、その海域の物の怪だけ（両端の町の地方からは選ばない。#347）。開いていない航路も。"""
    raw = copy.deepcopy(RAW)
    raw["map"].pop("open", None)
    for r in raw["map"]["roads"]:
      r.pop("closed", None)
    world = W.build(raw)
    seas = {}
    for r in raw["map"]["roads"]:
      if r.get("kind") == "sea":
        info = world["road_info"][(r["from"], r["to"])]
        self.assertEqual({world["monsters"][m]["sea"] for m, _ in info["monsters"]}, {r["sea"]})
        self.assertEqual(len(info["monsters"]), 30)  # その海域の物の怪すべて
        self.assertAlmostEqual(sum(w for _, w in info["monsters"]), 1.0)
        seas.setdefault(r["sea"], []).append((r["from"], r["to"]))
    self.assertEqual(set(seas), set(world["seas"]))  # どの海域にも航路がある

  def test_broken_road_terrain_does_not_stop_the_quest_check(self):
    def change(r):
      road = next(x for x in r["map"]["roads"] if {x["from"], x["to"]} == {"kofu", "nagano"})
      road["terrain"] = [["plain", 0]]

    errors = errors_after(change)
    self.assertTrue(any("terrain" in e for e in errors), errors)
    self.assertFalse(any("調べきれません" in e for e in errors), errors)

  def test_cross_area_road_splits_between_areas(self):
    raw = copy.deepcopy(RAW)
    raw["map"].pop("open", None)  # 開放していない道も含めて
    world = W.build(raw)
    info = world["road_info"][("edo", "kurokawa")]  # 坂東と奥羽をまたぐ道
    share: dict = {}
    for mid, w in info["monsters"]:
      share[world["monsters"][mid]["area"]] = share.get(world["monsters"][mid]["area"], 0) + w
    self.assertEqual(set(share), {"bando", "ou"})
    for w in share.values():
      self.assertAlmostEqual(w, 0.5)


class MonsterRewardTest(unittest.TestCase):
  """物の怪の経験値とお金（#455）: 道は Lv ＋ 性質の Lv 換算から、大物・主は種類ごとに同じ。お金は経験値 × gold_rate。"""

  def test_road_rewards_follow_level_and_trait(self):
    cfg, traits, monsters = WORLD["season"]["monster_reward"], WORLD["traits"], WORLD["monsters"]
    dog = monsters["wild_dog"]  # Lv1・性質なし: 0.4444 × (1 + 3.3)^1.74 = 5.6 → 6
    self.assertEqual((dog["exp"], dog["gold"]), (6, 5))  # お金は 6 × 0.75 = 4.5 → 5
    bison = monsters["wild_bison"]  # Lv10・性質なし: 0.4444 × 13.3^1.74 = 40.1 → 40
    self.assertEqual(bison["exp"], 40)
    wounded = monsters["snow_bear"]  # Lv10・手負い（+1.1）: 0.4444 × 14.4^1.74 = 46.1 → 46
    self.assertEqual((wounded["level"], wounded["trait"], wounded["exp"]), (10, "wounded", 46))
    # 形は数えない: 同じ Lv・同じ性質なら、形が違っても同じ
    self.assertEqual(W.monster_reward(bison | {"form": "short"}, traits, cfg), W.monster_reward(bison, traits, cfg))
    # Lv 換算のない性質（化かしなど）は、性質なしと同じ
    trick = monsters["hokuriku_01a"]
    self.assertEqual(trick["trait"], "trick")
    self.assertEqual(trick["exp"], W.monster_reward(trick | {"trait": None}, traits, cfg)[0])
    # Lv が上がるほど、性質の Lv 換算が多いほど、経験値は多い
    for lv in range(1, 15):
      self.assertLess(
        W.monster_reward(dog | {"level": lv}, traits, cfg), W.monster_reward(dog | {"level": lv + 1}, traits, cfg)
      )
    self.assertGreater(W.monster_reward(dog | {"trait": "wounded"}, traits, cfg)[0], dog["exp"])

  def test_elites_and_bosses_get_a_fixed_reward(self):
    cfg, monsters = WORLD["season"]["monster_reward"], WORLD["monsters"]
    for m in monsters.values():
      if m.get("boss"):
        self.assertEqual(m["exp"], cfg["boss_exp"], m["id"])
      elif m.get("elite"):
        self.assertEqual(m["exp"], cfg["elite_exp"], m["id"])
      else:
        continue
      if m.get("trait") != "thief":
        self.assertEqual(m["gold"], W.half_up(m["exp"] * cfg["gold_rate"]), m["id"])

  def test_reward_rounds_half_up(self):
    self.assertEqual((W.half_up(4.5), W.half_up(10.5), W.half_up(10.49)), (5, 11, 10))
    cfg = {"exp_base": 1, "exp_shift": 0, "exp_power": 2, "elite_exp": 1, "boss_exp": 1, "gold_rate": 0.75}
    self.assertEqual(W.monster_reward({"level": 6}, {}, cfg), (36, 27))  # 36 × 0.75 = 27
    self.assertEqual(W.monster_reward({"level": 3}, {}, cfg | {"gold_rate": 0.5}), (9, 5))  # 4.5 → 5
    self.assertEqual(W.monster_reward({"level": 2, "trait": "x"}, {"x": {"level": 0.5}}, cfg), (6, 5))  # 2.5² = 6.25

  def test_thief_pays_more_gold(self):
    cfg, traits, monsters = WORLD["season"]["monster_reward"], WORLD["traits"], WORLD["monsters"]
    bandit = monsters["mountain_bandit"]  # 盗み
    rate = traits["thief"]["gold_rate"]
    self.assertGreater(rate, 1)
    exp, gold = W.monster_reward(bandit, traits | {"thief": {**traits["thief"], "gold_rate": 1}}, cfg)
    self.assertEqual(bandit["exp"], exp)  # 経験値は変わらない
    self.assertEqual(bandit["gold"], W.half_up(exp * cfg["gold_rate"] * rate))  # 四捨五入は最後に 1 回
    self.assertGreater(bandit["gold"], gold)


class ValidateTest(unittest.TestCase):
  """誤ったデータを検出できること。"""

  def assertError(self, change, words):
    errors = errors_after(change)
    self.assertTrue(any(all(w in e for w in words) for e in errors), errors)

  def test_unknown_terrain_and_trait(self):
    self.assertError(lambda r: r["map"]["roads"][0]["terrain"].append(["lava_sea", 5]), ["terrain"])
    self.assertError(lambda r: r["monsters"][0].update(terrain="moon"), ["wild_dog", "terrain"])
    self.assertError(lambda r: r["monsters"][0].update(trait="laser"), ["wild_dog", "trait"])

  def test_seas_are_checked(self):
    """海域（#347）: 航路は海域を持ち、海の物の怪は地方ではなく海域に入れる。海域は原石を持たない。"""

    def road(r, kind):
      return next(x for x in r["map"]["roads"] if x.get("kind", "land") == kind)

    def monster(r, key):
      return next(m for m in r["monsters"] if key in m)

    self.assertError(lambda r: road(r, "sea").update(sea="moon"), ["sea", "海域"])
    self.assertError(lambda r: road(r, "sea").pop("sea"), ["sea", "海域"])
    self.assertError(lambda r: road(r, "land").update(sea="pacific"), ["航路にだけ"])
    self.assertError(lambda r: monster(r, "sea").update(sea="moon"), ["sea", "seas"])
    self.assertError(lambda r: monster(r, "sea").update(terrain="forest"), ["terrain は sea"])
    self.assertError(lambda r: monster(r, "sea").update(area="tokai"), ["area と sea"])
    self.assertError(lambda r: monster(r, "area").update(terrain="sea"), ["海域（sea）に入れて"])
    self.assertError(lambda r: r["map"]["seas"][0].update(stone="塩"), ["原石は陸の地方だけ"])
    self.assertError(lambda r: road(r, "sea").update(terrain=[["forest", 100]]), ["terrain は sea だけ"])
    first = next(i for i, m in enumerate(RAW["monsters"]) if "sea" in m)
    self.assertEqual(  # 形の誤りは、ほかの検査より先に知らせる（ほかの誤りが TypeError で隠れない）
      errors_after(lambda r: monster(r, "sea").update(sea=["pacific"])),
      [f"monsters.json の monsters[{first}]: sea は文字列にしてください"],
    )
    self.assertError(lambda r: road(r, "sea").update(sea=["pacific"]), ["sea は文字列"])
    self.assertError(lambda r: r["map"]["seas"][0].update(id="tokai"), ["地方の ID と違う"])

    def no_pacific(r):
      r["monsters"] = [m for m in r["monsters"] if m.get("sea") != "pacific"]

    self.assertError(no_pacific, ["pacific", "道の物の怪がいません"])

  def test_road_needs_a_monster_of_its_areas(self):
    def change(r):
      r["monsters"] = [m for m in r["monsters"] if m.get("area") != "bando"]

    self.assertError(change, ["roads", "物の怪がいません"])

  def test_monster_lives_on_a_terrain_of_its_area(self):
    self.assertError(
      lambda r: r["monsters"][0].update(terrain="wetland"), ["wild_dog", "wetland", "bando"]
    )  # 坂東に湿地はない

  def test_road_monster_needs_an_area(self):
    self.assertError(lambda r: r["monsters"][0].pop("area"), ["wild_dog", "area"])
    self.assertError(lambda r: r["monsters"][0].update(area="moon"), ["wild_dog", "area"])
    self.assertError(lambda r: r["monsters"][0].update(area=["bando"]), ["monsters[0]", "area は文字列"])  # 落ちない

  def test_broken_area_does_not_hide_other_monster_errors(self):
    def change(r):
      r["map"]["areas"].append({"id": ["x"], "name": "y"})
      r["monsters"][0]["level"] = 0

    errors = errors_after(change)
    self.assertTrue(any("areas[" in e for e in errors), errors)
    self.assertTrue(any("wild_dog" in e and "level" in e for e in errors), errors)  # 物の怪の検査も最後まで動く
    self.assertFalse(any("調べきれません" in e for e in errors), errors)

  def test_world_without_areas_needs_no_monster_area(self):
    def change(r):
      r["map"].pop("areas")
      for p in r["map"]["places"]:
        p.pop("area", None)
      for m in r["monsters"]:
        m.pop("area", None)

    self.assertFalse([e for e in errors_after(change) if "area" in e])  # 地方のない世界では、地方を調べない

  def test_duplicate_id(self):
    self.assertError(lambda r: r["monsters"].append(dict(r["monsters"][0])), ["重複", "wild_dog"])

  def test_disconnected_place(self):
    def change(r):
      r["map"]["places"].append(
        {"id": "island", "type": "town", "name": "離れ小島", "pos": [1, 1], "quests_per_day": 3, "area": "kinai"}
      )
      r["map"]["open"].append("island")

    self.assertError(change, ["island", "行けません"])

  def test_bad_road(self):
    self.assertError(lambda r: r["map"]["roads"].append({"from": "kyoto", "to": "x", "distance": 0}), ["distance"])

  def test_road_kinds_connect_the_right_places(self):
    def land_to_dungeon(r):
      r["map"]["roads"].append(
        {"from": "kyoto", "to": "kumano", "distance": 1, "kind": "land", "terrain": [["plain", 100]]}
      )

    self.assertError(land_to_dungeon, ["町どうし"])

    def trail_between_towns(r):
      r["map"]["roads"].append({"from": "kyoto", "to": "osaka", "distance": 1, "kind": "trail"})

    self.assertError(trail_between_towns, ["trail", "霊場"])

  def test_start_must_be_a_town(self):
    def change(r):
      r["map"]["starts"] = ["kumano"]

    self.assertError(change, ["starts", "kumano"])
    self.assertError(lambda r: r["map"].update(starts=["kyoto"]), ["starts", "kyoto", "開放"])

  def test_bad_areas_are_reported_not_crashed(self):
    self.assertError(lambda r: r["map"].update(areas=None), ["areas"])
    self.assertError(lambda r: r["map"]["areas"].append({"id": ["x"], "name": "y"}), ["areas", "id"])
    self.assertError(lambda r: r["map"]["areas"].append({"id": "x", "name": 1}), ["areas", "name"])
    self.assertError(lambda r: r["map"]["places"][0].update(area=["kinai"]), ["area", "地方"])

  def test_area_ids_do_not_clash_with_places(self):
    self.assertError(lambda r: r["map"]["areas"].append({"id": "odawara", "name": "x"}), ["areas", "町・霊場の ID"])
    self.assertError(lambda r: r["map"]["areas"].append({"id": "_other", "name": "x"}), ["areas", "_"])

  def test_elements_speed_and_personas_are_checked(self):
    self.assertError(lambda r: r["monsters"][0].update(element="light"), ["wild_dog", "element"])
    self.assertError(lambda r: r["monsters"][0].pop("level"), ["wild_dog", "level"])
    self.assertError(lambda r: r["items"][0].update(element="flame", slot="helmet"), ["element", "武器"])
    self.assertError(lambda r: r["items"][0].update(spd="速い"), ["spd"])
    self.assertError(lambda r: r["elements"]["flame"].update(strong="light"), ["elements", "flame"])
    self.assertError(lambda r: r["elements"]["flame"].update(ore=3), ["elements", "flame", "ore"])
    self.assertEqual({e["ore"] for e in RAW["elements"].values()}, {"熾焔鋼", "霧氷石", "紫電鉄"})  # 属性の鉱石
    self.assertError(lambda r: r["elements"]["flame"].update(strong="flame"), ["elements", "flame"])  # 自分には強くない
    self.assertError(lambda r: r["elements"]["flame"].update(strong=["ice"]), ["elements", "flame"])  # 落ちずに返す
    self.assertError(lambda r: r["monsters"][0].update(element=["flame"]), ["wild_dog", "element"])
    self.assertError(lambda r: r["season"]["element_rates"].pop("weak"), ["element_rates"])
    self.assertError(lambda r: r["season"]["hero_traits"]["strong"].update(mult={"atk": "2"}), ["strong", "mult"])
    self.assertError(lambda r: r["season"]["hero_traits"]["strong"].update(mult={"hp": 1.2}), ["strong", "mult"])
    self.assertError(lambda r: r["season"]["hero_traits"]["strong"].pop("mult"), ["strong", "mult"])
    self.assertError(lambda r: r["season"]["hero_traits"]["strong"].update(weak_stat=["x"]), ["strong", "weak_stat"])
    self.assertError(lambda r: r["season"]["hero_traits"]["strong"].update(weak_stat="hp"), ["strong", "weak_stat"])
    self.assertError(lambda r: r["season"]["growth"]["atk"].pop(), ["growth", "atk"])  # 最大レベルの数だけ要る
    self.assertError(lambda r: r["season"]["growth"]["def"].__setitem__(5, 1), ["growth", "def"])  # 下がらない
    self.assertError(lambda r: r["season"]["growth"]["ki"].pop(), ["growth", "ki"])  # 7 つの能力すべて（#446）
    self.assertError(lambda r: r["season"]["growth"].update(hp=[1] * 20), ["growth"])
    for key in W.OLD_MONSTER_STATS:  # 昔の能力は使っていないので、書いてあれば誤り（#459）
      self.assertError(lambda r, k=key: r["monsters"][0].update({k: 5}), ["wild_dog", key, "消して"])
      self.assertError(lambda r, k=key: r["monster_drafts"][0].update({k: 5}), ["drafts", key, "消して"])
    self.assertError(lambda r: r["season"].pop("max_level"), ["max_level"])
    self.assertError(lambda r: r["season"]["level_up"].pop("steep_from"), ["level_up", "steep_from"])
    self.assertError(
      lambda r: r["season"]["level_up"].update(steep_rate=0.9), ["level_up", "steep_rate"]
    )  # 軽くはしない
    self.assertError(lambda r: r["season"].update(hero_traits={}), ["hero_traits"])
    self.assertError(lambda r: r["season"].pop("growth"), ["growth"])

  def test_elite_needs_a_town_hunt_quest(self):
    self.assertError(lambda r: r["monsters"][1].update(elite=True), ["giant_rat", "大物"])  # 狙える依頼がない
    self.assertError(lambda r: den_lord(r).update(elite=True), ["den_lord", "elite"])  # 主には付けない

  def test_monster_drafts_are_kept_out_of_the_game(self):
    """出番待ちの大物・主（#421）は world の monsters に入らず、id・名前が物の怪と重ならない。"""
    world = W.load_world()
    drafts = RAW["monster_drafts"]
    self.assertTrue(drafts)
    self.assertFalse({d["id"] for d in drafts} & set(world["monsters"]))
    self.assertFalse({d["name"] for d in drafts} & {m["name"] for m in world["monsters"].values()})

  def test_monster_drafts_are_checked(self):
    self.assertError(lambda r: r["monster_drafts"][0].update(id="wild_dog"), ["drafts", "id"])  # 物の怪と重なる
    self.assertError(lambda r: r["monster_drafts"][1].update(name=r["monster_drafts"][0]["name"]), ["drafts", "name"])
    self.assertError(lambda r: r["monster_drafts"][0].update(kind="road"), ["drafts", "kind"])
    self.assertError(lambda r: r["monster_drafts"][0].update(home="moon"), ["drafts", "home"])
    self.assertError(lambda r: r["monster_drafts"][0].update(kind="elite", dungeon="fuji"), ["drafts", "dungeon"])
    self.assertError(lambda r: r["monster_drafts"][0].update(kind="boss", dungeon="edo"), ["drafts", "dungeon"])
    self.assertError(lambda r: r["monster_drafts"][0].update(kind="boss", dungeon=["fuji"]), ["drafts", "dungeon"])
    self.assertError(lambda r: r["monster_drafts"][0].update(home=["ou"]), ["drafts", "home"])
    self.assertError(
      lambda r: r["monster_drafts"][0].update(home="sea_of_japan", terrain="forest"), ["drafts", "terrain"]
    )
    self.assertError(lambda r: r["monster_drafts"][0].update(home="ou", terrain="sea"), ["drafts", "terrain"])
    self.assertError(lambda r: r["monster_drafts"][0].update(level=0), ["drafts", "level"])
    self.assertError(lambda r: r["monster_drafts"][0].update(trait="laser"), ["drafts", "trait"])
    self.assertError(lambda r: r["monster_drafts"][0].update(boss="fuji"), ["drafts", "boss", "書けません"])
    self.assertError(lambda r: r.update(monster_drafts={}), ["drafts"])

  def test_monster_reward_is_checked(self):
    self.assertError(lambda r: r["monsters"][0].update(exp=9), ["wild_dog", "exp", "計算"])  # 経験値は書かない
    self.assertError(lambda r: r["season"]["monster_reward"].update(exp_base=0), ["monster_reward"])
    self.assertError(lambda r: r["season"]["monster_reward"].pop("boss_exp"), ["monster_reward"])
    self.assertError(lambda r: r["season"]["monster_reward"].update(exp_shift=-1), ["monster_reward"])
    self.assertError(lambda r: r["season"].update(monster_reward=[1]), ["monster_reward"])
    self.assertError(lambda r: r["traits"]["poison"].update(level="1"), ["poison", "level"])
    self.assertError(lambda r: r["traits"]["poison"].update(level=-0.5), ["poison", "level"])
    self.assertError(lambda r: r["traits"]["poison"].update(level=float("inf")), ["poison", "level"])  # 有限の数
    self.assertError(lambda r: r["season"]["monster_reward"].update(exp_shift=float("nan")), ["monster_reward"])
    self.assertError(lambda r: r["season"]["monster_reward"].update(exp_power=1000), ["monster_reward"])
    self.assertError(lambda r: r["season"]["monster_reward"].update(elite_exp=3126.5), ["monster_reward"])  # 整数
    self.assertError(lambda r: r["traits"]["thief"].update(gold_rate=-1), ["thief", "gold_rate"])
    # 性質のしくみ（#362）: logic は必須、value は正の数、手負い・再生・幻は value が要る、再生・幻の value は 1 未満
    self.assertError(lambda r: r["traits"]["fierce"].pop("logic"), ["fierce", "logic"])
    self.assertError(lambda r: r["traits"]["regen"].pop("value"), ["regen", "value"])
    self.assertError(lambda r: r["traits"]["wounded"].update(value=0), ["wounded", "value"])
    self.assertError(lambda r: r["traits"]["phantom"].update(value=1), ["phantom", "value"])
    self.assertError(lambda r: r["traits"]["wounded"].update(value=0.8), ["wounded", "value"])  # 弱くなってしまう
    # 盗みの値（#364）
    self.assertError(lambda r: r["traits"]["thief"].update(value=1.5), ["thief", "value"])
    self.assertError(lambda r: r["traits"]["thief"].pop("value"), ["thief", "value"])
    self.assertError(lambda r: r["traits"]["thief"].update(steal=[20, 5]), ["thief", "steal"])
    self.assertError(lambda r: r["traits"]["thief"].update(steal=[5]), ["thief", "steal"])
    self.assertError(lambda r: r["traits"]["thief"].update(steal=[0, 20]), ["thief", "steal"])  # 0 文は盗まない
    self.assertError(lambda r: r["traits"]["thief"].pop("gold_rate"), ["thief", "gold_rate"])  # logic に名前がある

    def both(r):  # level と gold_rate の両方が誤りなら、両方を 1 度に知らせる
      r["traits"]["thief"].update(level="2", gold_rate=-1)

    self.assertError(both, ["thief", "level"])
    self.assertError(both, ["thief", "gold_rate"])

  def test_combat_is_checked(self):
    # 戦いの計算の係数と、物の怪の仮の能力の作り方（season.json の combat。#446）
    self.assertError(lambda r: r["season"]["combat"]["coef"].pop("damage"), ["combat.coef"])
    self.assertError(lambda r: r["season"]["combat"]["coef"].update(spread=1.5), ["combat.coef", "1 以下"])
    self.assertError(lambda r: r["season"]["combat"]["coef"].update(hp_per_vit=0.5), ["hp_per_vit"])
    self.assertError(lambda r: r["season"]["combat"]["coef"].update(damage=True), ["combat.coef"])
    self.assertError(lambda r: r["season"]["combat"]["coef"].update(damage=float("inf")), ["combat.coef"])  # 有限の数
    self.assertError(lambda r: r["season"]["growth"]["atk"].__setitem__(19, float("inf")), ["growth", "atk"])
    self.assertError(
      lambda r: r["season"]["hero_traits"]["strong"]["mult"].update(atk=float("nan")), ["strong", "mult"]
    )
    self.assertError(lambda r: r["season"]["combat"]["monsters"]["elite"].pop("level_offset"), ["monsters の elite"])
    self.assertError(lambda r: r["season"]["combat"]["monsters"]["boss"]["mult"].update(hp=2), ["monsters の boss"])
    self.assertError(lambda r: r["season"].pop("combat"), ["combat"])

  def test_huge_integers_are_reported_as_errors(self):
    # 小数にできないほど大きな整数は、「調べきれませんでした」ではなく、その項目の誤りにする（#460）
    self.assertFalse(W._num_ok(10**400))
    self.assertTrue(W._num_ok(10**300))  # 小数にできる大きさなら数として扱う

    def huge(r):
      r["season"]["combat"]["monsters"]["elite"]["mult"]["vit"] = 10**400
      r["season"]["combat"]["coef"]["spread"] = 1.5  # 同じ検査のほかの誤りも知らせる

    errors = errors_after(huge)
    self.assertFalse(any("調べきれません" in e for e in errors), errors)
    self.assertTrue(any("monsters の elite" in e for e in errors), errors)
    self.assertTrue(any("combat.coef" in e and "1 以下" in e for e in errors), errors)
    errors = errors_after(lambda r: den_lord(r)["battle"].update(vit=10**400))
    self.assertFalse(any("調べきれません" in e for e in errors), errors)
    self.assertTrue(any("den_lord" in e and "battle" in e for e in errors), errors)
    # 型だけでなく有限かも見る _num を使う項目も同じ
    self.assertFalse(W._num(10**400))
    self.assertFalse(W._num(float("inf")))
    errors = errors_after(lambda r: next(k for k in r["skills"] if k["id"] == "stat_atk").update(value=10**400))
    self.assertFalse(any("調べきれません" in e for e in errors), errors)
    self.assertTrue(any("stat_atk" in e for e in errors), errors)
    errors = errors_after(lambda r: r["season"]["monster_reward"].update(gold_rate=10**400))
    self.assertTrue(any("monster_reward" in e for e in errors), errors)

  def test_numbers_that_only_had_their_type_checked_must_be_finite(self):
    # 型だけを見ていた数の項目も、とても大きな整数・無限大をその項目の誤りにする（#468）
    def place(r):
      return r["map"]["places"][0]

    def road(r):
      return r["map"]["roads"][0]

    cases = {
      "pos": (lambda r, v: place(r).update(pos=[v, 1]), ["pos"]),
      "size": (lambda r, v: r["map"]["layout"].update(size=[v, 1]), ["layout", "size"]),
      "path": (lambda r, v: road(r)["path"].__setitem__(0, [v, 1]), ["path"]),
      "terrain": (lambda r, v: road(r)["terrain"][0].__setitem__(1, v), ["terrain"]),
      "item": (lambda r, v: r["quest_ranks"][0]["item"][0].__setitem__(1, v), ["ranks[1] の item"]),
      "road_events": (lambda r, v: r["season"]["road_events"].update(battle=v), ["road_events"]),
      "element_rates": (lambda r, v: r["season"]["element_rates"].update(weak=v), ["element_rates"]),
      "stroll_treasure": (lambda r, v: r["season"]["stroll_treasure"].update(common=v), ["stroll_treasure"]),
      "skill value": (lambda r, v: r["skills"][0].update(value=v), ["pierce", "value"]),
      "quest_ranks": (lambda r, v: r["quest_ranks"][0].update(reward=v), ["ranks[1]", "reward"]),
      "quest_reward": (lambda r, v: r["quest_reward"].update(exp=v), ["reward", "exp"]),
      "quests": (lambda r, v: r["quests"][0].update(weight=v), ["hunt", "weight"]),
    }
    for name, (change, words) in cases.items():
      for value in (10**400, float("inf"), float("nan")):
        with self.subTest(name, value=value):
          errors = errors_after(lambda r, c=change, v=value: c(r, v))
          self.assertFalse(any("調べきれません" in e for e in errors), errors)
          self.assertTrue(any(all(w in e for w in words) for e in errors), errors)
    self.assertError(lambda r: r["quests"][0].update(weight=True), ["hunt", "weight"])  # 真偽値は数にしない

  def test_monster_forms_are_checked(self):
    # 道の物の怪の形（season.json の combat.monsters.road.forms と、monsters.json の form。#453）
    forms = lambda r: r["season"]["combat"]["monsters"]["road"]["forms"]  # noqa: E731
    self.assertError(lambda r: forms(r).pop("standard"), ["road", "forms", "standard"])
    self.assertError(lambda r: forms(r)["sturdy"]["mult"].update(hp=2), ["forms の sturdy"])
    self.assertError(lambda r: forms(r)["sturdy"]["mult"].update(atk=0), ["forms の sturdy"])
    self.assertError(lambda r: forms(r)["sturdy"].pop("name"), ["forms の sturdy"])
    self.assertError(lambda r: forms(r).__setitem__("bad", 1), ["forms の bad"])
    self.assertError(lambda r: road_monster(r, "wild_dog").update(form="giant"), ["wild_dog", "form"])
    self.assertError(lambda r: den_lord(r).update(form="sturdy"), ["den_lord", "form"])  # 主・大物には形がない
    # 大物・主の能力の倍率（monsters.json の battle。#454）
    self.assertError(lambda r: den_lord(r).update(battle={"hp": 2}), ["den_lord", "battle"])
    self.assertError(lambda r: den_lord(r).update(battle={"vit": 0}), ["den_lord", "battle"])
    self.assertError(lambda r: den_lord(r).update(battle=[1]), ["den_lord", "battle"])
    self.assertError(lambda r: road_monster(r, "wild_dog").update(battle={"vit": 2}), ["wild_dog", "battle"])
    # combat が壊れていても、物の怪の検査は最後まで動く（形は空として扱う）
    self.assertError(lambda r: r["season"]["combat"].__setitem__("monsters", [1]), ["wild_dog", "form"])

  def test_every_road_monster_has_a_form(self):
    # 道の物の怪は、どれも形を書く（#453）。粘りは、再生・群れ・縛りの物の怪には付けない（Lv10 でも重くなりすぎる）
    for mid, m in WORLD["monsters"].items():
      if W.on_road(m):
        self.assertIn(m.get("form"), W.road_forms(WORLD["season"]), mid)
        if m["form"] == "tenacious":
          self.assertNotIn(m.get("trait"), ("regen", "swarm", "bind"), mid)
      else:
        self.assertNotIn("form", m, mid)

  def test_boss_needs_a_dungeon(self):
    self.assertError(lambda r: den_lord(r).update(boss="edo"), ["den_lord", "boss"])
    self.assertError(lambda r: den_lord(r).update(boss=["fuji"]), ["den_lord", "boss"])  # 落ちない

  def test_boss_has_no_area(self):
    self.assertError(lambda r: den_lord(r).update(area="bando"), ["den_lord", "area"])  # 主は道に出ない

  def test_hunt_quest_cannot_target_the_boss(self):
    def boss_quest(r):
      q = r["town_quests"]["nagano"][0]
      q["monster"] = den_lord(r)["id"]

    self.assertError(boss_quest, ["nagano_3", "主は狙えない"])

  def test_item_dex_is_checked(self):
    self.assertError(
      lambda r: next(i for i in r["items"] if i["id"] == "crimson_grass_charm").update(dex="2"),
      ["crimson_grass_charm", "dex"],
    )

  def test_every_terrain_has_a_japanese_name(self):
    self.assertEqual(set(W.TERRAIN_NAMES), set(W.TERRAINS))

  def test_areas_and_english_names(self):
    self.assertError(lambda r: r["map"]["places"][0].update(area="moon"), ["area", "地方"])
    self.assertError(lambda r: r["map"]["places"][0].pop("area"), ["area", "地方"])
    self.assertError(lambda r: r["map"]["areas"].append({"id": "kinai", "name": "x"}), ["areas", "重複"])
    self.assertError(lambda r: r["map"]["places"][0].update(en=""), ["en"])
    world = W.load_world()
    self.assertEqual(len(world["areas"]), 7)
    for p in world["places"].values():  # どの町・霊場にも地方と英語名がある
      self.assertIn(p["area"], world["areas"])
      self.assertTrue(p["en"])
    self.assertEqual({world["places"][t]["area"] for t in world["towns"]}, {"bando", "tokai"})

  def test_every_town_has_a_guild_size(self):
    self.assertError(lambda r: r["map"]["places"][0].pop("quests_per_day"), ["quests_per_day", "口入れ屋の規模"])

  def test_open_must_be_towns(self):
    self.assertError(lambda r: r["map"].update(open=["kumano"]), ["open", "kumano"])
    self.assertError(lambda r: r["map"].update(open=[]), ["open"])

  def test_closed_roads_are_not_used(self):
    world = W.load_world()
    opened = set(RAW["map"]["open"])
    self.assertEqual(set(world["towns"]), opened)
    for a, b in world["roads"]:
      self.assertTrue(a in opened and b in opened, (a, b))
    for r in world["trails"]:
      self.assertTrue({r["from"], r["to"]} & opened, r)
    # 江戸〜宇治山田の航路は開いている（#336 で閉じ、#347 で開けた）
    self.assertEqual(world["road_info"][("edo", "ujiyamada")]["kind"], "sea")
    self.assertEqual(len(world["places"]), len(RAW["map"]["places"]))  # 町・霊場は地図に出す

  def test_closed_road_stays_closed_even_if_both_towns_are_open(self):
    raw = copy.deepcopy(RAW)
    road = next(r for r in raw["map"]["roads"] if {r["from"], r["to"]} == {"ujiyamada", "edo"})
    self.assertNotIn("closed", road)  # 今は開いている（#347）
    road["closed"] = True
    self.assertNotIn(("edo", "ujiyamada"), W.build(raw)["roads"])
    road.pop("closed")
    self.assertEqual(W.build(raw)["roads"][("edo", "ujiyamada")], road["distance"])  # 外すと開く

    def bad(r):
      next(x for x in r["map"]["roads"] if {x["from"], x["to"]} == {"ujiyamada", "edo"})["closed"] = "yes"

    self.assertError(bad, ["closed"])

  def test_without_open_every_town_is_open(self):
    raw = copy.deepcopy(RAW)
    raw["map"].pop("open")
    world = W.build(raw)
    self.assertEqual(set(world["towns"]), {p["id"] for p in RAW["map"]["places"] if p["type"] == "town"})

  def test_shop_item_needs_price(self):
    def change(r):
      r["map"]["places"][0]["shop"].append("crimson_grass_charm")

    self.assertError(change, ["crimson_grass_charm", "price"])

  def test_bad_drop_table(self):
    def change(r):
      r["quest_ranks"][0]["item"] = [["mythic", 1]]

    self.assertError(change, ["mythic"])

  def test_drop_level_is_no_longer_used(self):
    self.assertError(lambda r: r["items"][5].update(drop_level=5), ["drop_level"])

  def test_fixed_skills_belong_to_the_same_slot_and_require_epic_rarity(self):
    def assign(raw, iid, skill):
      next(item for item in raw["items"] if item["id"] == iid)["fixed_skill"] = skill

    self.assertError(lambda r: assign(r, "cross_spear", "focus"), ["cross_spear", "fixed_skill", "部位"])
    # ★・★★ の固定スキルは能力のスキル（#483）。能力のスキルはどの部位にも付く
    self.assertError(lambda r: assign(r, "steel_sword", "pierce"), ["steel_sword", "fixed_skill", "能力のスキル"])
    self.assertError(
      lambda r: next(i for i in r["items"] if i["id"] == "iron_sword").pop("fixed_skill"), ["iron_sword", "fixed_skill"]
    )
    # ★★★ 以上の固定スキルは、能力のスキルでないスキル（能力のスキルは部位に合っても止める）
    self.assertError(
      lambda r: assign(r, "cross_spear", "stat_eva"), ["cross_spear", "fixed_skill", "能力のスキルでない"]
    )
    self.assertEqual(errors_after(lambda r: assign(r, "steel_sword", "stat_eva")), [])  # ★★ はどの能力のスキルでもよい

  def test_rare_items_need_quest_towns(self):
    def charm(raw):
      return next(i for i in raw["items"] if i["id"] == "crimson_grass_charm")

    self.assertError(lambda r: charm(r).pop("towns"), ["crimson_grass_charm", "towns"])
    self.assertError(lambda r: charm(r).update(towns=["kumano"]), ["towns", "kumano"])
    self.assertError(lambda r: r["items"][0].update(towns=["edo"]), ["iron_sword", "common"])
    self.assertError(lambda r: charm(r).update(towns=["kyoto"]), ["crimson_grass_charm", "kyoto", "開放"])
    for bad in (5, "edo", [["edo"]]):  # 型が違っても落ちずにエラーを返す
      self.assertError(lambda r, bad=bad: charm(r).update(towns=bad), ["crimson_grass_charm", "towns"])

  def test_every_town_needs_a_rare(self):
    def change(r):
      for it in r["items"]:
        if it["rarity"] == "rare" and "nagano" in it["towns"]:
          it["towns"].remove("nagano")

    self.assertError(change, ["nagano", "rare"])

  def test_party_quests_need_epic_rewards_when_rare_drops_are_enabled(self):
    for town in ("nagano", "kofu"):
      with self.subTest(town=town):
        raw = copy.deepcopy(RAW)
        for item in raw["items"]:
          if item["rarity"] == "epic" and town in item["towns"]:
            item["towns"].remove(town)
        self.assertTrue(any(town in e and "epic" in e for e in W.validate(raw)))
        raw["season"]["rare_drops"] = False
        self.assertEqual(W.validate(raw), [])

  def test_treasure_table_rejects_unknown_outcomes(self):
    self.assertError(lambda r: r["season"]["road_treasure"].update(unknown=1), ["road_treasure"])

  def test_every_town_quest_has_some_rare(self):
    towns = {tid for i in RAW["items"] if i["rarity"] == "rare" for tid in i["towns"]}
    self.assertEqual(towns, set(RAW["map"]["open"]))

  def test_every_slot_has_items_in_a_shop(self):
    sold = {sid for p in RAW["map"]["places"] for sid in p.get("shop", [])}
    items = {i["id"]: i for i in RAW["items"]}
    self.assertEqual({items[i]["slot"] for i in sold}, set(W.SLOTS))

  def test_town_quests_are_checked(self):
    base = {
      "id": "nagano_x",
      "rank": 1,
      "type": "hunt",
      "name": "試し",
      "to": "kofu",
      "monster": "ice_wolf",
      "count": 3,
    }

    def town_quest(**change):
      def apply(r):
        r["town_quests"]["nagano"].append(dict(base, **change))

      return apply

    self.assertEqual(errors_after(town_quest()), [])  # 町の討伐も書ける（今は大物だけ）
    self.assertError(town_quest(to="edo"), ["nagano_x", "直接つながる"])  # 道がない
    self.assertError(town_quest(monster="ou_01a"), ["nagano_x", "その道に出る"])  # その道にいない物の怪（奥羽の物の怪）
    self.assertError(town_quest(rank=9), ["nagano_x", "rank"])
    self.assertError(town_quest(count=0), ["nagano_x", "count"])
    self.assertError(town_quest(type="deliver", to="nagano"), ["nagano_x", "別の町"])
    self.assertError(town_quest(type="deliver", to="kyoto"), ["nagano_x", "開放した別の町"])
    self.assertError(town_quest(id="hunt"), ["重複"])  # 共通の依頼と同じ ID
    self.assertError(lambda r: r["town_quests"].update(kumano=[]), ["kumano", "町の ID"])
    self.assertError(lambda r: r["town_quests"].update(kyoto=[]), ["kyoto", "開放した町"])

  def test_bad_hunt_texts(self):
    self.assertError(lambda r: r["hunts"]["places"].update(nowhere=["x"]), ["nowhere"])
    self.assertError(lambda r: r["hunts"].update(texts=[["{monster}を倒して"]]), ["hunts の texts"])
    self.assertError(lambda r: r["hunts"].update(texts=[["{place}{monster}を{num}体"]]), ["hunts の texts"])
    self.assertError(lambda r: r["deliveries"]["dangers"][0].update(texts=["{to}へ{cargo}を{"]), ["texts"])

  def test_quest_reward_is_checked(self):
    self.assertError(lambda r: r["quest_reward"].pop("gold"), ["reward", "gold"])

  def test_quest_ranks_are_checked(self):
    self.assertError(lambda r: r["quest_ranks"][0].update(weight=0), ["ranks[1]", "weight"])
    self.assertError(lambda r: r["quest_ranks"].clear(), ["ranks"])

    # 共通の依頼の ★ は計算で決まる（rank は書けない）。共通の依頼が 1 つもなくてもいけない
    self.assertError(lambda r: r["quests"][0].update(rank=2), ["hunt", "rank は書かないでください"])
    self.assertError(lambda r: r["quests"].clear(), ["共通の依頼"])

  def test_every_town_has_a_quest_list(self):
    self.assertEqual(set(RAW["town_quests"]), set(RAW["map"]["open"]))  # 町の依頼は大物だけ（ない町もある）

  def test_item_text_is_checked(self):
    for bad in ("", "  ", 5, None, ["説明"], "あ" * (W.ITEM_TEXT_MAX + 1)):
      with self.subTest(bad=bad):
        self.assertError(lambda r, bad=bad: r["items"][0].update(text=bad), ["iron_sword", "text", "説明"])
    self.assertEqual(
      errors_after(lambda r: r["items"][0].update(text="あ" * W.ITEM_TEXT_MAX)), []
    )  # 上限ちょうどは通る
    self.assertEqual(errors_after(lambda r: r["items"][0].pop("text")), [])  # 説明は、書かなくてよい

  def test_every_item_has_a_text(self):
    for item in RAW["items"]:
      self.assertTrue(item.get("text"), item["id"])  # すべてに、説明がある

  def test_items_have_no_stat_values(self):
    # 武具の能力の値はなくし、能力のスキルにした（#483）。点数（item_points）も使わない
    def change(r):
      r["items"].append(
        {
          "id": "god_sword",
          "name": "神の剣",
          "slot": "weapon",
          "rarity": "legendary",
          "atk": 99,
          "fixed_skill": "pierce",
          "towns": ["edo"],
        }
      )

    self.assertError(change, ["god_sword", "能力の値", "atk", "#483"])
    self.assertError(lambda r: r["season"].update(item_points={}), ["item_points", "もう使いません"])

  def test_common_and_rare_items_carry_one_stat_skill(self):
    # ★ は能力のスキル 1 つ、★★ は能力のスキル（固定）＋ 追加 1 つ（#483）
    stats = {k["id"]: k["stat"] for k in RAW["skills"] if "stat" in k}
    self.assertEqual(sorted(stats.values()), sorted(W.HERO_STATS))  # 7 つの能力に 1 つずつ
    for k in RAW["skills"]:
      if "stat" in k:
        self.assertEqual((k["slot"], k["value"]), (W.ANY_SLOT, 1), k["id"])
    for it in WORLD["items"].values():
      self.assertFalse(any(k in it for k in W.HERO_STATS), it["id"])
      self.assertEqual(it["fixed_skill"] in stats, it["rarity"] in ("common", "rare"), it["id"])
      if it["rarity"] == "common":
        self.assertEqual(it["price"], 400, it["id"])  # ★ はどれも同じ強さなので、同じ値段
    self.assertEqual(
      set(stats[it["fixed_skill"]] for it in WORLD["items"].values() if it["rarity"] == "common"), set(W.HERO_STATS)
    )

    def common_element(r):
      next(i for i in r["items"] if i["id"] == "iron_sword")["element"] = "flame"

    self.assertError(common_element, ["iron_sword", "属性", "common"])
    bad = lambda r: next(k for k in r["skills"] if k["id"] == "stat_atk").update(slot="weapon")  # noqa: E731
    self.assertError(bad, ["stat_atk", "能力のスキル"])
    self.assertError(lambda r: next(k for k in r["skills"] if k["id"] == "stat_atk").update(stat="luck"), ["stat_atk"])

  def test_tokai_legendary_forge_has_one_item_per_slot(self):
    self.assertTrue(WORLD["places"]["hamamatsu"]["legendary_forge"])
    items = [item for item in WORLD["items"].values() if item.get("forge_town") == "hamamatsu"]
    self.assertEqual({item["slot"] for item in items}, set(W.SLOTS))
    self.assertEqual(len(items), 4)
    self.assertTrue(all(item["rarity"] == "legendary" for item in items))

  def test_bando_legendary_forge_has_one_item_per_slot(self):
    self.assertEqual(
      {aid: area["stone"] for aid, area in WORLD["areas"].items()},
      {
        "ou": "霧氷石",
        "bando": "玄岳鋼",
        "tokai": "潮風銀",
        "hokuriku": "星鏡鉱",
        "kinai": "紫電鉄",
        "saigoku": "常盤玉",
        "kyushu": "熾焔鋼",
      },
    )
    self.assertTrue(all(area.get("stone_effect") for area in WORLD["areas"].values()))
    self.assertError(lambda raw: raw["map"]["areas"][0].update(stone_effect=[]), ["stone_effect"])
    forge = WORLD["places"]["odawara"]
    self.assertTrue(forge["legendary_forge"])
    items = [item for item in WORLD["items"].values() if item.get("forge_town") == "odawara"]
    self.assertEqual(len(items), 4)
    self.assertEqual({item["slot"] for item in items}, set(W.SLOTS))
    self.assertTrue(all(item["rarity"] == "legendary" for item in items))
    self.assertError(
      lambda raw: next(item for item in raw["items"] if item["id"] == "gengaku_odachi").update(slot=["weapon"]),
      ["gengaku_odachi", "slot"],
    )

  def test_season_start_day_must_exist_in_every_month(self):
    def change(r):
      r["season"]["start"] = "2027-01-31"

    self.assertError(change, ["start", "1〜28"])

  def test_season_start_may_be_left_out(self):
    """start は null でよい（試しのシーズン 0）。書くなら YYYY-MM-DD（#383）。"""
    self.assertFalse([e for e in errors_after(lambda r: r["season"].update(start=None)) if "start" in e])
    self.assertError(lambda r: r["season"].update(start="12/1"), ["start", "null"])
    self.assertError(lambda r: r["season"].pop("start"), ["start がありません"])

  def test_season_keys_are_checked(self):
    def typo(r):
      r["season"]["deliver_rang"] = r["season"].pop("deliver_range")

    self.assertError(typo, ["deliver_range"])

    def bad_events(r):
      r["season"]["road_events"] = {"battle": -1}

    self.assertError(bad_events, ["road_events"])

    for bad in ([1, -3], [-3], "x", [-3, 1.5]):  # 下 > 上・2 つでない・整数でない
      self.assertError(lambda r, bad=bad: r["season"].update(encounter_levels=bad), ["encounter_levels"])

    def no_battle(r):
      r["season"]["road_events"] = {"battle": 0, "nothing": 10}

    self.assertError(no_battle, ["road_events", "battle"])

    def bad_scenery(r):
      r["season"]["terrain_scenery"] = ["草原"]

    self.assertError(bad_scenery, ["terrain_scenery"])

  def test_personality_settings(self):
    self.assertError(lambda r: r["season"].update(stroll_events={"fight": 1}), ["stroll_events"])
    self.assertError(lambda r: r["season"].update(stroll_treasure={"item": -1}), ["stroll_treasure"])
    self.assertError(lambda r: r["season"].update(stroll_strong_levels=[3, 2]), ["stroll_strong_levels"])
    self.assertError(lambda r: r["season"].update(inn={"price": -1}), ["inn"])
    self.assertError(lambda r: r["season"].update(stored_days=-1), ["stored_days"])
    self.assertError(lambda r: r["season"].update(stay_days_max="7"), ["stay_days_max"])
    self.assertError(lambda r: r["season"].update(carry={"weapon": 3}), ["carry"])
    self.assertError(lambda r: r["season"].update(treasure_gold=[30, 10]), ["treasure_gold"])
    self.assertError(lambda r: r["season"].update(shards={"rare": 1, "epic": 3}), ["shards"])
    self.assertError(lambda r: r["season"].update(shards={"rare": 1, "epic": 3, "per_stone": 10}), ["shards", "price"])
    self.assertError(lambda r: r["season"]["potion"].update(buy=4), ["potion", "buy"])
    self.assertError(lambda r: r["season"]["potion"].pop("buy"), ["potion", "buy"])
    self.assertError(lambda r: r["season"].update(renown={"offer": 1}), ["renown"])
    self.assertError(lambda r: r["season"].update(renown={"offer": 1, "first_call": 0}), ["renown"])
    self.assertError(lambda r: r["season"].update(shards={"rare": 0, "epic": 3, "per_stone": 10}), ["shards"])
    self.assertError(lambda r: r["season"].pop("legendary_forge"), ["legendary_forge"])  # #491
    self.assertError(lambda r: r["season"].update(legendary_forge={"stones": 5}), ["legendary_forge", "price"])
    self.assertError(lambda r: r["season"].update(legendary_forge={"stones": 0, "price": 5000}), ["legendary_forge"])
    self.assertError(lambda r: r["season"].update(legendary_forge={"stones": 5, "price": 5000.0}), ["legendary_forge"])
    self.assertError(lambda r: r["skills"][0].update(slot="boots"), ["skills", "slot"])
    self.assertError(lambda r: r["skills"][0].update(counter={"trait": "laser"}), ["skills", "counter"])
    self.assertError(lambda r: r["skill_prices"].update(common=1), ["skill_prices"])
    # 追加スキルの数（#484）: skill_prices と同じ珍しさに、1 以上の整数
    self.assertError(lambda r: r["extra_skills"].update(legendary=0), ["extra_skills"])
    self.assertError(lambda r: r["extra_skills"].pop("epic"), ["extra_skills"])
    self.assertError(lambda r: r.pop("extra_skills"), ["extra_skills"])
    self.assertError(lambda r: r["skills"][1].pop("value"), ["skills", "value"])  # しくみに value を使うのに値がない
    self.assertError(  # 優先スキルは流派に書く（#414）
      lambda r: r["season"]["personalities"]["brave"]["skill"].update(prefer={"weapon": ["combo"]}), ["brave", "skill"]
    )
    self.assertError(
      lambda r: r["season"]["personalities"]["brave"]["skill"].update(**{"from": "common"}), ["brave", "skill.from"]
    )
    self.assertError(lambda r: r["season"]["styles"]["issen"]["prefer"].update(weapon=["haggle"]), ["issen", "prefer"])
    self.assertError(lambda r: r["season"]["styles"]["issen"]["prefer"].update(weapon=[]), ["issen", "prefer"])
    self.assertError(lambda r: r["season"]["styles"]["issen"]["prefer"].pop("helmet"), ["issen", "prefer"])
    # 優先スキルは部位ごとに 2 つで、流派の間で重ねない（#488）
    self.assertError(lambda r: r["season"]["styles"]["issen"]["prefer"].update(weapon=["crit_art"]), ["issen", "2 つ"])
    self.assertError(
      lambda r: r["season"]["styles"]["issen"]["prefer"].update(weapon=["crit_art", "iai", "flurry"]), ["issen", "2 つ"]
    )
    self.assertError(
      lambda r: r["season"]["styles"]["issen"]["prefer"].update(weapon=["crit_art", "crit_art"]), ["issen", "2 つ"]
    )
    self.assertError(
      lambda r: r["season"]["styles"]["issen"]["prefer"].update(weapon=["crit_art", "combo"]), ["combo", "重なって"]
    )
    self.assertError(lambda r: r["season"]["styles"]["issen"]["prefer"].update(weapon=[["crit_art"], "iai"]), ["issen"])
    self.assertError(lambda r: r["season"]["styles"]["issen"].update(kind="magic"), ["issen", "kind"])
    self.assertError(lambda r: r["season"]["styles"]["issen"].pop("reading"), ["issen", "reading"])
    self.assertError(lambda r: r["season"].update(styles={}), ["styles"])
    self.assertError(lambda r: r["season"].update(personalities={}), ["personalities"])
    types = lambda r: r["season"]["personality_types"]  # noqa: E731
    self.assertError(lambda r: types(r)["prep"]["careful"].update(inn_below=2), ["prep", "careful", "inn_below"])
    self.assertError(lambda r: types(r)["quest"]["safe"].update(levels=[1, 0]), ["quest", "safe", "levels"])
    self.assertError(
      lambda r: types(r)["quest"]["safe"].update(order=["level_high"]), ["quest", "safe", "order", "書けません"]
    )
    for key in ("kind", "level", "rank"):  # 依頼の型の選び方（#427）
      self.assertError(lambda r, k=key: types(r)["quest"]["safe"].update({k: "fast"}), ["quest", "safe", key])
      self.assertError(lambda r, k=key: types(r)["quest"]["safe"].pop(k), ["quest", "safe", key])
      self.assertError(lambda r, k=key: types(r)["quest"]["safe"].update({k: ["hunt"]}), ["quest", "safe", key])
    self.assertError(lambda r: types(r)["spare"]["rest"].update(spare="sleep"), ["spare", "rest", "spare"])
    self.assertError(lambda r: types(r)["spare"]["rest"].update(when_full="rest"), ["spare", "rest", "when_full"])
    self.assertError(lambda r: types(r)["spare"]["judge"].update(stroll_hp=2), ["spare", "judge", "stroll_hp"])
    self.assertError(lambda r: types(r)["spare"]["wander"].update(when_full="stroll"), ["spare", "wander", "when_full"])
    self.assertError(
      lambda r: types(r)["prep"]["careful"].update(gear="grow"), ["prep", "careful", "gear", "書けません"]
    )
    self.assertError(lambda r: types(r)["prep"]["normal"].pop("name"), ["prep", "normal", "name"])
    self.assertError(lambda r: types(r).pop("spare"), ["personality_types"])
    self.assertError(lambda r: r["season"].pop("personality_types"), ["personality_types"])
    self.assertError(
      lambda r: r["season"]["personalities"]["brave"]["types"].update(quest="x"), ["brave", "types", "quest"]
    )
    self.assertError(lambda r: r["season"]["personalities"]["brave"]["types"].pop("prep"), ["brave", "types"])
    self.assertError(lambda r: r["season"]["personalities"]["brave"].update(inn_below=0.5), ["brave", "inn_below"])
    self.assertError(lambda r: r["season"]["personalities"]["brave"].update(gear="x"), ["brave", "gear"])
    self.assertError(
      lambda r: r["season"]["hero_traits"]["strong"].update(strong_stat="luck"), ["strong", "strong_stat"]
    )

    def bad_hero(r):
      del r["season"]["hero"]["gold"]

    self.assertError(bad_hero, ["hero", "gold"])

    def bad_rate(r):
      r["season"]["potion"]["heal_rate"] = 2

    self.assertError(bad_rate, ["potion", "heal_rate"])

    def no_texts(r):
      r["season"]["rest"] = []

    self.assertError(no_texts, ["rest"])

  def test_bad_region(self):
    def change(r):
      r["map"]["places"][0]["region"] = ""

    self.assertError(change, ["region"])

  def test_bad_pos_and_layout(self):
    def bad_pos(r):
      r["map"]["places"][0]["pos"] = [1]

    self.assertError(bad_pos, ["pos"])

    def bad_layout(r):
      del r["map"]["layout"]["size"]

    self.assertError(bad_layout, ["layout", "size"])

    def no_pos(r):
      del r["map"]["places"][0]["pos"]

    self.assertError(no_pos, ["tosaminato", "pos"])

    def bad_quests_per_day(r):
      r["map"]["places"][0]["quests_per_day"] = 0

    self.assertError(bad_quests_per_day, ["tosaminato", "quests_per_day"])

    def bad_path(r):
      r["map"]["roads"][0]["path"] = [[1, 2]]

    self.assertError(bad_path, ["path"])

  def test_bad_deliveries(self):
    def no_any(r):
      del r["deliveries"]["cargo"]["_any"]

    self.assertError(no_any, ["_any"])
    self.assertError(lambda r: r["deliveries"].update(ranks=[8, 4]), ["deliveries の ranks"])
    self.assertError(lambda r: r["deliveries"]["dangers"][0].update(texts=["{cargo}を運ぶ"]), ["texts"])
    self.assertError(lambda r: r["deliveries"]["cargo"].update(nowhere=[[], [], []]), ["nowhere"])
    self.assertError(lambda r: r["deliveries"]["cargo"].update(edo=[["塩"]]), ["edo"])

  def test_bad_season(self):
    def change(r):
      r["season"]["months"] = 0

    self.assertError(change, ["months"])


class BrokenDataTest(unittest.TestCase):
  """手で編集したデータの形が違っても、validate はスタックトレースではなく、読める誤りの一覧を返す。"""

  def test_validate_never_raises(self):
    """world/ の項目を 1 つずつ、削除・null・数・文字列・空・真偽値などに変えても、validate は例外を出さない。"""
    paths = []

    def walk(o, p=()):
      if p and p[0] != "background":  # ベースの地図のバイト列は、ファイルから読んだ中身（JSON ではない）
        paths.append(p)
      for k, v in o.items() if isinstance(o, dict) else enumerate(o) if isinstance(o, list) else ():
        walk(v, p + (k,))

    walk(RAW)
    values = [None, 0, -1, "x", "", [], {}, True, [1, 2], 10**6]
    rng = random.Random(0)
    shallow = [p for p in paths if len(p) <= 2]  # 浅いところは全部の項目
    deep = rng.sample([p for p in paths if len(p) > 2], 150)  # 深いところは一部（毎回同じ。全部を試すには時間がかかる）
    flagged = 0
    for p in shallow + deep:
      for value in rng.sample(values, 3):
        for delete in (False, True):
          raw = copy.deepcopy(RAW)
          parent = raw
          for key in p[:-1]:
            parent = parent[key]
          if delete:
            parent.pop(p[-1])
          else:
            parent[p[-1]] = copy.deepcopy(value)
          try:
            errors = W.validate(raw)
          except Exception as e:  # noqa: BLE001
            self.fail(f"{p} を {'削除' if delete else repr(value)} にしたら {type(e).__name__}: {e}")
          self.assertTrue(all(isinstance(e, str) and e for e in errors), (p, errors))
          flagged += bool(errors)
    self.assertGreater(flagged, 100)  # 壊したデータは、たいてい誤りとして見つかる（検査が空振りしていない）

  def test_wrong_shapes_are_reported_in_readable_words(self):
    self.assertEqual(
      errors_after(lambda r: r["monsters"].__setitem__(33, None)),
      ["monsters.json の monsters は、辞書の一覧にしてください（辞書でないのは [33]）"],  # どの行か分かる
    )
    for change, words in (
      (lambda r: r["map"]["places"][0]["shop"].append([]), ["places[0]", "shop", "文字列の一覧"]),
      (lambda r: r["map"]["roads"][0].update({"from": []}), ["roads[0]", "from", "文字列"]),
      (lambda r: r["map"]["roads"][0].update(terrain=[[["plain"], 5]]), ["roads[0]", "terrain"]),
      (lambda r: r["monsters"][0].update(terrain=[]), ["monsters[0]", "terrain", "文字列"]),
      (lambda r: r.update(rarities=[1, 2]), ["rarities", "文字列の一覧"]),
      (lambda r: r.update(map=[]), ["map.json", "辞書"]),
      (lambda r: r["town_quests"]["kofu"][0].update(to=[]), ["kofu", "to", "文字列"]),
      (lambda r: r["map"].update(open=[[]]), ["open", "文字列の一覧"]),
    ):
      with self.subTest(words):
        errors = errors_after(change)
        self.assertTrue(any(all(w in e for w in words) for e in errors), errors)
        self.assertFalse(any("調べきれませんでした" in e for e in errors), errors)  # 想定した形の誤りは、個別に知らせる

  def test_unhashable_ids_and_tables_are_reported(self):
    self.assertTrue(
      any("ID は文字列" in e for e in errors_after(lambda r: r["map"]["places"][0].update(id=[]))),
    )
    for change in (
      lambda r: r["season"].update(road_treasure=[[[], 1]]),
      lambda r: r["season"].update(road_treasure=-1),
      lambda r: r["map"].update(roads=None),
      lambda r: r["map"]["places"][0].update(shop=None),
      lambda r: r.update(traits=None),
    ):
      errors = errors_after(change)
      self.assertFalse(any("調べきれませんでした" in e for e in errors), errors)

  def test_unexpected_failures_become_errors(self):
    """形の検査で拾えなかった想定外のデータで検査が落ちても、どの検査かを添えた誤りにする（残りの検査は続ける）。"""

    def boom(c):
      """テスト用の検査。"""
      raise AttributeError("'NoneType' object has no attribute 'get'")

    c = W._Check(copy.deepcopy(RAW))
    self.assertIsNone(W._run(c, boom))
    self.assertEqual(len(c.errors), 1)
    self.assertIn("テスト用の検査", c.errors[0])
    self.assertIn("AttributeError", c.errors[0])

  def test_missing_keys_in_the_files_are_reported(self):
    with tempfile.TemporaryDirectory() as tmp:
      d = Path(tmp)
      shutil.copytree(W.WORLD_DIR, d, dirs_exist_ok=True)
      for file, key in (("monsters.json", "monsters"), ("items.json", "rarities"), ("quests.json", "templates")):
        data = json.loads((W.WORLD_DIR / file).read_text(encoding="utf-8"))
        data.pop(key)
        (d / file).write_text(json.dumps(data), encoding="utf-8")
        with self.subTest(file), self.assertRaises(SystemExit) as cm:
          W.load_raw(d)
        self.assertIn(f"{file} に {key}", str(cm.exception))
        shutil.copy(W.WORLD_DIR / file, d / file)
      (d / "map.json").write_text("[]", encoding="utf-8")
      with self.assertRaises(SystemExit) as cm:
        W.load_raw(d)
      self.assertIn("map.json", str(cm.exception))


class ItemStatsTest(unittest.TestCase):
  """武具の能力の値はなく、能力は能力のスキルで上げる（#446・#483）。"""

  def test_items_have_no_hp_or_stats(self):
    for it in RAW["items"]:
      self.assertNotIn("hp", it, it["id"])  # HP は体力（vit）にした
    errors = errors_after(lambda r: r["items"][0].update(hp=5))
    self.assertTrue(any("hp はもう使いません" in e for e in errors), errors)
    errors = errors_after(lambda r: r["items"][0].update(eva=0.5))
    self.assertTrue(any("能力の値" in e and "eva" in e for e in errors), errors)


if __name__ == "__main__":
  unittest.main()
