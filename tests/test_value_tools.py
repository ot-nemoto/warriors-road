"""強さの調整用ツール（tools/battle_sim）のテスト。
ゲームのデータや戦いの処理を変えたとき、ツールが壊れていないことを確かめる（戦う回数は少なくして、数秒で終わらせる）。"""

import contextlib
import io
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tools"))
import battle_sim as B  # noqa: E402
import world as W  # noqa: E402

WORLD = W.load_world()
DOG = WORLD["monsters"]["wild_dog"]
BOSS = WORLD["monsters"]["den_lord"]


def run(main, *argv):
  """main を、引数 argv・標準出力を捕まえて動かす。(終了コード, 出力) を返す。"""
  out = io.StringIO()
  with mock.patch.object(sys, "argv", ["tool", *argv]), contextlib.redirect_stdout(out):
    code = main()
  return code, out.getvalue()


def exits(main, *argv):
  """main が SystemExit で止まるときの、メッセージ。"""
  with mock.patch.object(sys, "argv", ["tool", *argv]), contextlib.redirect_stdout(io.StringIO()):
    try:
      main()
    except SystemExit as e:
      return str(e)
  raise AssertionError(f"引数 {argv} で止まらなかった")


class BattleSimToolTest(unittest.TestCase):
  def test_fight_is_repeatable(self):
    a = B.fight(WORLD, BOSS, "versatile", 20, [], 3, 20, party=4)  # 主は何人かで戦う（#72）
    self.assertEqual(a, B.fight(WORLD, BOSS, "versatile", 20, [], 3, 20, party=4))  # 種が決まっているので、同じ結果
    rate, lost = a
    self.assertTrue(0 <= rate <= 1 and 0 <= lost <= 1, a)

  def test_never_winning_has_no_hp_loss(self):
    self.assertEqual(B.fight(WORLD, BOSS, "versatile", 1, [], 0, 10), (0.0, None))

  def test_reach_level(self):
    self.assertEqual(B.reach_level({10: 0.1, 11: 0.4, 12: 0.5, 13: 0.9}), 12)
    self.assertIsNone(B.reach_level({10: 0.1, 11: 0.4}))
    self.assertEqual(B.reach_level({10: 0.4, 11: 0.9}, goal=0.3), 10)
    self.assertEqual(B.reach_level({20: 0.9, 10: 0.6}), 10)  # 低いレベルから探す

  def test_default_mode_prints_a_win_rate_per_trait(self):
    code, out = run(B.main, "-n", "10")
    self.assertEqual(code, 0)
    self.assertIn("酒呑童子 と戦う", out)
    for t in WORLD["season"]["hero_traits"].values():
      self.assertIn(t["name"], out)
    self.assertIn("勝率", out)

  def test_one_trait_gear_and_potions(self):
    _, out = run(
      B.main, "-n", "10", "--trait", "swift", "--gear", "iron_sword,iron_helm", "--potions", "1", "--level", "12"
    )
    self.assertIn("装備: 打刀・", out)
    self.assertIn("丸薬 1 個", out)
    self.assertIn("Lv12", out)
    self.assertEqual(out.count("Lv12"), 1)  # 特性は 1 つだけ

  def test_reach_mode_prints_the_level_table(self):
    _, out = run(B.main, "-n", "10", "--reach", "--trait", "versatile")
    self.assertIn("50%に届くLv", out)
    self.assertIn("自在", out)  # 指定した特性の行
    self.assertNotIn("怪力", out)

  def test_hp_loss_mode(self):
    _, out = run(B.main, "-n", "10", "--hp-loss", "--monster", "wild_dog", "--level", "5", "--potions", "0")
    self.assertIn("勝ったときに減る HP", out)
    _, out = run(B.main, "-n", "10", "--hp-loss", "--level", "1", "--potions", "0", "--trait", "versatile")  # 勝てない
    self.assertIn("—（勝てない）", out)

  def test_bad_arguments_stop_with_a_message(self):
    self.assertIn("物の怪 'nobody' がいません", exits(B.main, "--monster", "nobody"))
    self.assertIn("装備 'nothing' がありません", exits(B.main, "--gear", "nothing"))
    self.assertIn("特性 'nothing' がありません", exits(B.main, "--trait", "nothing"))
    self.assertIn("特性 'lucky' がありません", exits(B.main, "--trait", "lucky"))  # 強運はなくした（#446）


if __name__ == "__main__":
  unittest.main()
