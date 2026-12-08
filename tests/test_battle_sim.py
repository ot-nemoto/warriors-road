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
    state = B.make_hero(WORLD, "strong", 15, [], 3)
    self.assertEqual((state["hero"]["level"], state["hero"]["potions"], state["inventory"]), (15, 3, []))
    self.assertEqual(state["hero"]["hp"], 108)  # 装備なし、怪力は HP の伸びが 0.7 倍（30 + 8×14×0.7 = 108.4）

  def test_gear_can_carry_an_additional_skill(self):
    """「装備 ID:スキル ID」で、追加スキル付きの装備を持たせて測れる（#412）。"""
    state = B.make_hero(WORLD, "lucky", 10, ["steel_sword:crit_art", "tosei_gusoku"], 3)
    self.assertEqual(
      state["inventory"], [{"id": "steel_sword", "skill": "crit_art"}, {"id": "tosei_gusoku", "skill": None}]
    )
    self.assertIsNone(state["style"])  # 試しのもののふには流派（優先スキル）がない（#414）
    self.assertEqual(B.gear_name(WORLD, "steel_sword:crit_art"), "業物の太刀〔会心の心得〕")
    self.assertEqual(
      B.make_hero(WORLD, "lucky", 10, ["steel_sword:"], 3)["inventory"], [{"id": "steel_sword", "skill": None}]
    )

  def test_boss_and_elites_need_a_party(self):
    # ふつう（能力の伸びない強運）・装備なし・丸薬 3 個、性格は 1 人ずつ順に（#72）:
    # 主は Lv20 の 3 人で 2 割くらい、大物は Lv15 の 2 人で 2 割くらい。どちらも 1 人では勝てない
    pers = sorted(WORLD["season"]["personalities"])
    boss = WORLD["monsters"]["den_lord"]
    self.assertTrue(0.12 <= B.win_rate(WORLD, boss, "lucky", 20, [], 3, 600, 3, pers) <= 0.3)
    self.assertLess(B.win_rate(WORLD, boss, "lucky", 20, [], 3, 200, 1, pers), 0.02)
    for mid in ("yeti", "rock_golem", "great_eagle"):
      elite = WORLD["monsters"][mid]
      self.assertTrue(0.12 <= B.win_rate(WORLD, elite, "lucky", 15, [], 3, 600, 2, pers) <= 0.3, mid)
      self.assertLess(B.win_rate(WORLD, elite, "lucky", 15, [], 3, 200, 1, pers), 0.02, mid)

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
    out = self.run_main("--monster", "nue", "--level", "15", "--party", "2", "--trait", "lucky", "-n", "300")
    self.assertIn("2 人、性格 all、450 回ずつ", out)  # 225 通りの倍数
    out = self.run_main("--monster", "nue", "--level", "15", "--trait", "lucky", "--personality", "none", "-n", "10")
    self.assertIn("1 人、性格 none、10 回ずつ", out)  # 性格なし（ゲームにはない）は、切り上げない
    out = self.run_main("--monster", "den_lord", "--level", "20", "--party", "3", "--trait", "lucky", "-n", "10")
    self.assertIn("組み合わせ 3,375 通りは試しきれない", out)  # 4 人以上でも、知らせなしに桁違いに増やさない
    self.assertIn("3 人、性格 all、15 回ずつ", out)
    out = self.run_main("--monster", "wild_dog", "--fit-hp-loss", "0.2", "--personality", "none")
    self.assertIn("送り犬", out)  # --fit-hp-loss はもともと性格なしなので、none は付けてもよい
    with mock.patch.object(sys, "argv", ["battle_sim.py", "--fit-hp-loss", "0.2", "--personality", "all"]):
      with self.assertRaises(SystemExit):
        B.main()  # --fit-hp-loss は性格を使わない測り方なので、--personality は指定できない

  def test_rules_option_selects_the_new_rules(self):
    # --rules v2 で、新しい計算で測る。特性は combat_v2.json のもの（#446）
    out = self.run_main(
      "--rules",
      "v2",
      "--monster",
      "wild_dog",
      "--level",
      "1",
      "--potions",
      "0",
      "--hp-loss",
      "--trait",
      "versatile",
      "-n",
      "30",
    )
    self.assertIn("自在", out)
    for args in (["--strength"], ["--fit-hp-loss", "0.2"], ["--trait", "lucky"]):
      with mock.patch.object(sys, "argv", ["battle_sim.py", "--rules", "v2", *args]):
        with self.assertRaises(SystemExit):
          B.main()  # 物の怪の今の値を変えて探す測り方と、新しい計算にない特性は使えない

  def test_stat_traits_help_against_the_boss(self):
    boss = WORLD["monsters"]["den_lord"]
    base = B.even_strength(WORLD, boss, "lucky", 15, [], 3, 60)
    gains = {t: B.even_strength(WORLD, boss, t, 15, [], 3, 60) / base for t in ("strong", "sturdy", "guard", "skilled")}
    for t, g in gains.items():  # 能力の伸びる特性は、ふつうと同じか、より強い相手と五分に戦える
      self.assertGreaterEqual(g, 1.0, t)

  def test_shaped_keeps_the_ratio_and_other_stats(self):
    dog = WORLD["monsters"]["wild_dog"]
    m = B.shaped(dog, 0.5)
    self.assertEqual((m["hp"], m["atk"], m["def"]), (10, 4, 1))  # 20・7・2 の半分（四捨五入。3.5 → 4）
    self.assertEqual(B.shaped(dog, 0.625)["hp"], 13)  # 12.5 → 13（偶数に丸めない）
    self.assertEqual((m["spd"], m["dex"], m.get("trait")), (dog["spd"], dog["dex"], dog.get("trait")))
    self.assertEqual(B.shaped(dog, 0.01)["hp"], 1)  # HP と攻撃は 1 より下げない
    self.assertEqual(B.shaped(dog, 0.01)["def"], 0)

  def test_road_monsters_meet_the_hp_loss_goal(self):
    # 道の物の怪は、同じ Lv のもののふ（強運・装備なし・丸薬なし）が勝つと HP が 20% 減る強さ（docs/BALANCE.md の 7）。
    # 20:7:2 の比のまま整数にすると外れる物の怪は HP・攻撃を少しずらしたので、fit_hp_loss の結果ではなく、
    # 勝率 99% 以上・減る HP 18〜22% を確かめる（#355）
    ids = {m for i in WORLD["road_info"].values() for m, _ in i["monsters"]}
    for mid in ids:
      m = WORLD["monsters"][mid]
      rate, lost = B.fight(WORLD, m, "lucky", m["level"], [], 0, 2000)
      self.assertGreaterEqual(rate, 0.99, mid)
      self.assertTrue(lost is not None and 0.18 <= lost <= 0.22, (mid, lost))

  @unittest.skipUnless(os.environ.get("CRYEPIS_SLOW_TESTS"), "遅いテスト（1 分ほど）。CRYEPIS_SLOW_TESTS=1 で動かす")
  def test_every_road_monster_meets_the_hp_loss_goal(self):
    # 開放していない地方・海域の物の怪も、同じ基準（#355 で地方ごとに値を変えたので、開放した道だけでは確かめられない）
    for mid, m in WORLD["monsters"].items():
      if not W.on_road(m):
        continue
      rate, lost = B.fight(WORLD, m, "lucky", m["level"], [], 0, 2000)
      self.assertGreaterEqual(rate, 0.99, mid)
      self.assertTrue(lost is not None and 0.18 <= lost <= 0.22, (mid, lost))

  def test_fit_finds_the_goal_for_a_road_monster(self):
    dog = WORLD["monsters"]["wild_dog"]  # 送り犬は、20:7:2 の比のままで基準に合う
    fit, capped = B.fit_hp_loss(WORLD, dog, 1, 0.2)
    self.assertFalse(capped)
    self.assertEqual((fit["hp"], fit["atk"], fit["def"]), (dog["hp"], dog["atk"], dog["def"]))

  def test_meets_goal(self):
    self.assertTrue(B.meets_goal(1.0, 0.18, 0.2))
    self.assertTrue(B.meets_goal(0.99, 0.22, 0.2))
    self.assertFalse(B.meets_goal(1.0, 0.229, 0.2))  # 減る HP が目標 ± 2% の外
    self.assertFalse(B.meets_goal(0.98, 0.2, 0.2))  # 勝率が 99% 未満
    self.assertFalse(B.meets_goal(0.0, None, 0.2))  # 一度も勝てない

  def test_fit_reports_when_the_goal_is_out_of_range(self):
    dog = WORLD["monsters"]["wild_dog"]
    fit, capped = B.fit_hp_loss(WORLD, dog, 1, 0.001)  # いちばん弱くしても、HP が 0.1% より多く減る
    self.assertTrue(capped)
    self.assertLessEqual(fit["hp"], B.shaped(dog, B.FIT_LOW * 1.01)["hp"])

  def test_is_capped(self):
    self.assertTrue(B.is_capped(B.HIGH))
    self.assertTrue(B.is_capped(B.LOW))
    self.assertFalse(B.is_capped(1.0))

  def test_reach_level(self):
    self.assertEqual(B.reach_level({14: 0.0, 15: 0.55, 16: 1.0}), 15)
    self.assertIsNone(B.reach_level({14: 0.0, 15: 0.4}))


if __name__ == "__main__":
  unittest.main()
