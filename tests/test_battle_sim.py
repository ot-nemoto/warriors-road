import collections
import contextlib
import io
import itertools
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tools"))
import battle_sim as B  # noqa: E402
import training  # noqa: E402
import world as W  # noqa: E402

WORLD = W.load_world()


class BattleSimTest(unittest.TestCase):
  def test_boss_is_not_on_roads(self):
    boss = WORLD["monsters"]["den_lord"]
    self.assertEqual(boss["boss"], "fuji")
    self.assertFalse(any(m == "den_lord" for i in WORLD["road_info"].values() for m, _ in i["monsters"]))

  def test_make_hero_grows_by_trait(self):
    state = B.make_hero(WORLD, "sturdy", 15, [], 3)
    self.assertEqual((state["hero"]["level"], state["hero"]["potions"], state["inventory"]), (15, 3, []))
    self.assertEqual(state["hero"]["hp"], 298)  # 装備なし、頑丈は体力 × 1.19（Lv15 の体力 25 × 1.19 × 10 = 297.5）

  def test_gear_can_carry_an_additional_skill(self):
    """「装備 ID:スキル ID」で、追加スキル付きの装備を持たせて測れる（#412）。"""
    state = B.make_hero(WORLD, "versatile", 10, ["steel_sword:crit_art", "tosei_gusoku"], 3)
    self.assertEqual(
      state["inventory"], [{"id": "steel_sword", "skill": "crit_art"}, {"id": "tosei_gusoku", "skill": None}]
    )
    self.assertIsNone(state["style"])  # 試しのもののふには流派（優先スキル）がない（#414）
    self.assertEqual(B.gear_name(WORLD, "steel_sword:crit_art"), "業物の太刀〔会心の心得〕")
    self.assertEqual(
      B.make_hero(WORLD, "versatile", 10, ["steel_sword:"], 3)["inventory"], [{"id": "steel_sword", "skill": None}]
    )

  def test_boss_and_elites_need_a_party(self):
    # 自在・装備なし・丸薬 3 個、性格は 1 人ずつ順に（#72・#438）:
    # 性質のない主は Lv20 の 3 人で 2 割くらい、大物は Lv15 の 2 人で 2 割くらい。どちらも 1 人では勝てない。
    # 性質は、Lv が 0.5〜1 上の物の怪と同じくらいの手強さにする（#447）ので、性質を外して物差しを確かめる
    pers = sorted(WORLD["season"]["personalities"])
    plain = lambda mid: {k: v for k, v in WORLD["monsters"][mid].items() if k != "trait"}  # noqa: E731
    boss = plain("den_lord")
    self.assertTrue(0.12 <= B.win_rate(WORLD, boss, "versatile", 20, [], 3, 600, 3, pers) <= 0.3)
    self.assertLess(B.win_rate(WORLD, boss, "versatile", 20, [], 3, 200, 1, pers), 0.02)
    for mid in ("yeti", "rock_golem", "great_eagle"):
      elite = plain(mid)
      self.assertTrue(0.12 <= B.win_rate(WORLD, elite, "versatile", 15, [], 3, 600, 2, pers) <= 0.3, mid)
      self.assertLess(B.win_rate(WORLD, elite, "versatile", 15, [], 3, 200, 1, pers), 0.02, mid)
    # 性質のある大物は、性質のないときより勝ちにくいが、Lv が 1〜2 上がれば勝てる
    for mid in ("yeti", "rock_golem"):
      elite = WORLD["monsters"][mid]
      self.assertLess(B.win_rate(WORLD, elite, "versatile", 15, [], 3, 600, 2, pers), 0.2, mid)
      self.assertGreater(B.win_rate(WORLD, elite, "versatile", 17, [], 3, 600, 2, pers), 0.5, mid)

  def test_personality_combinations_are_even(self):
    # 性格の数 ** 人数 回戦えば、並びも含めたすべての組み合わせがちょうど 1 回ずつ出る（#432）
    pers = sorted(WORLD["season"]["personalities"])
    for party in (1, 2, 3):
      n = len(pers) ** party
      seen = [tuple(training.personality_of(pers, i, k) for k in range(party)) for i in range(n)]
      self.assertEqual(sorted(seen), sorted(itertools.product(pers, repeat=party)), party)
    self.assertEqual([training.personality_of(pers, i, 0) for i in range(16)], pers + pers[:1])  # 1 人なら今までと同じ
    # 組み合わせを試しきれない回数（3 人・600 戦）でも、どの人にもどの性格も同じ回数ずつ出る
    for k in range(3):
      counts = collections.Counter(training.personality_of(pers, i, k) for i in range(600))
      self.assertEqual(set(counts.values()), {600 // len(pers)}, k)

  def test_even_trials(self):
    self.assertEqual(training.even_trials(2000, 15, 2), 2025)
    self.assertEqual(training.even_trials(2000, 15, 3), 2010)  # 3375 通りは試しきれないので、15 の倍数
    self.assertEqual(training.even_trials(3375, 15, 3), 3375)
    self.assertEqual(training.even_trials(225, 15, 2), 225)
    self.assertEqual(training.even_trials(7, 15, 1), 15)

  def test_training_trials_cover_every_combination_evenly(self):
    # 調練の戦う回数は、どの相手の人数でも、性格の組み合わせがちょうど同じ回数ずつ出る回数（#432）
    kinds = len(WORLD["season"]["personalities"])
    for mid, _, party in training.TARGETS:
      self.assertEqual(training.TRIALS % kinds**party, 0, mid)

  def run_main(self, *args: str) -> str:
    out = io.StringIO()
    with mock.patch.object(sys, "argv", ["battle_sim.py", *args]), contextlib.redirect_stdout(out):
      self.assertEqual(B.main(), 0)
    return out.getvalue()

  def test_main_uses_personalities_by_default(self):
    # 既定は、ゲームと同じく性格のあるもののふ。-n は組み合わせが同じ回数ずつ出る回数に切り上げる（#432）
    out = self.run_main("--monster", "nue", "--level", "15", "--party", "2", "--trait", "versatile", "-n", "300")
    self.assertIn("2 人、性格 all、450 回ずつ", out)  # 225 通りの倍数
    out = self.run_main(
      "--monster", "nue", "--level", "15", "--trait", "versatile", "--personality", "none", "-n", "10"
    )
    self.assertIn("1 人、性格 none、10 回ずつ", out)  # 性格なし（ゲームにはない）は、切り上げない
    out = self.run_main("--monster", "den_lord", "--level", "20", "--party", "3", "--trait", "versatile", "-n", "10")
    self.assertIn("組み合わせ 3,375 通りは試しきれない", out)  # 4 人以上でも、知らせなしに桁違いに増やさない
    self.assertIn("3 人、性格 all、15 回ずつ", out)

  def test_road_monsters_meet_the_hp_loss_goal(self):
    # 道の物の怪は、同じ Lv のもののふ（自在・装備なし・丸薬なし）が勝つと HP が 20% ほど減る強さ（#438 の物差し）。
    # 今は Lv から作る仮の値（season.json の combat.monsters。#446）。勝率 99% 以上・減る HP 18〜22% を確かめる。
    # 性質のある物の怪は、その分だけ手強い（#447）ので、減る HP は 18〜35%（Lv1 の群れがいちばん多い）。
    # 毒は、勝ったあとに HP が減るので除く
    ids = {m for i in WORLD["road_info"].values() for m, _ in i["monsters"]}
    for mid in ids:
      m = WORLD["monsters"][mid]
      if m.get("trait") == "poison":
        continue
      rate, lost = B.fight(WORLD, m, "versatile", m["level"], [], 0, 2000)
      self.assertGreaterEqual(rate, 0.99, mid)
      high = 0.35 if m.get("trait") else 0.22
      self.assertTrue(lost is not None and 0.18 <= lost <= high, (mid, lost))

  @unittest.skipUnless(os.environ.get("CRYEPIS_SLOW_TESTS"), "遅いテスト（1 分ほど）。CRYEPIS_SLOW_TESTS=1 で動かす")
  def test_every_road_monster_meets_the_hp_loss_goal(self):
    # 開放していない地方・海域の物の怪も、同じ基準
    for mid, m in WORLD["monsters"].items():
      if not W.on_road(m) or m.get("trait") == "poison":
        continue
      rate, lost = B.fight(WORLD, m, "versatile", m["level"], [], 0, 2000)
      self.assertGreaterEqual(rate, 0.99, mid)
      high = 0.35 if m.get("trait") else 0.22
      self.assertTrue(lost is not None and 0.18 <= lost <= high, (mid, lost))

  def test_reach_level(self):
    self.assertEqual(B.reach_level({14: 0.0, 15: 0.55, 16: 1.0}), 15)
    self.assertIsNone(B.reach_level({14: 0.0, 15: 0.4}))


if __name__ == "__main__":
  unittest.main()
