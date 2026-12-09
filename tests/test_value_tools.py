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
import stat_value as V  # noqa: E402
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


class StatValueToolTest(unittest.TestCase):
  """能力と特性の効き目を測る道具（#440）。回数は少なくして、数秒で終わらせる。"""

  def test_probe_traits_raise_one_stat(self):
    w = V.probe_world(WORLD)
    self.assertEqual(w["season"]["hero_traits"]["x_dex"]["mult"], {"dex": 1.2})
    self.assertEqual(w["season"]["hero_traits"][V.NONE]["mult"], {})
    self.assertNotIn(V.NONE, WORLD["season"]["hero_traits"])  # もとの世界は変えない

  def test_yardsticks(self):
    w, m, party, level = V.big_world(WORLD, "elite3")
    self.assertEqual((party, level), (3, 15))
    self.assertNotIn("trait", m)
    self.assertNotIn("element", m)
    self.assertNotIn("battle", m)  # ゲームの大物・主の 1 体ずつの倍率は、物差しに入れない（#454）
    hp = __import__("game").battle_monster(w, m)["max_hp"]
    self.assertEqual(hp, 956)  # 体力 39 × 2.45 × 10 ＝ 955.5
    self.assertEqual(WORLD["season"]["combat"]["monsters"]["elite"]["mult"]["vit"], 1.156)  # ゲームの大物は変えない
    growth = WORLD["season"]["growth"]
    for name, party, level in (("elite2", 2, 15), ("boss", 3, 20)):
      w, m, *rest = V.big_world(WORLD, name)
      self.assertEqual(rest, [party, level])
      self.assertEqual(
        __import__("game").battle_monster(w, m)["dex"], growth["dex"][level - 1]
      )  # もののふと同じ Lv の表
    road = V.road_monster(WORLD, 7)
    self.assertEqual(road["level"], 7)
    self.assertFalse(road.get("trait") or road.get("element"))

  def test_reports_run(self):
    lines = V.road_report(WORLD, 15, 1)
    self.assertIn("能力 × 1.2 の効き目（攻撃 ＝ 1）: 体力", lines[1])
    self.assertIn("特性の強さ（怪力 ＝ 1）:", lines[2])
    w = V.probe_world(WORLD)
    left = V.road_left(w, V.NONE, 10, 15)
    self.assertTrue(0.5 < left < 1, left)  # 道の物の怪には勝ち、HP は 2 割ほど減る
    self.assertGreater(V.road_left(w, "x_atk", 10, 15), left)  # 攻撃 × 1.2 で、減る HP が少なくなる
    self.assertIn("自在の残り HP: Lv5", lines[3])
    road = V.road_monster(WORLD, 10)
    self.assertEqual(road["form"], "standard")  # 物差しは標準の形（#453）
    lines = V.form_report(WORLD, 15, 1)
    self.assertIn("道の物の怪の形（自在のもののふ", lines[0])
    self.assertEqual(len(lines), 1 + len(W.road_forms(WORLD["season"])))
    self.assertIn("堅牢（", lines[2])
    self.assertIn("Lv10", lines[2])
    lines = V.game_road_report(WORLD, 15, 1)  # ゲームの道の物の怪（性質込み。#462）
    self.assertIn("ゲームの道の物の怪（性質込み", lines[0])
    self.assertIn("Lv1 ", lines[1])
    self.assertIn("Lv15 ", lines[1])
    lines = V.big_report(WORLD, 15, 1, ("elite2",))
    self.assertIn("基準の大物（2 人・Lv15）: 自在", lines[1])

  def test_game_bigs(self):
    # ゲームの大物・主の目安（#454）: 自在は目標 ±2 ポイント、得意は 1.2 倍以上、どれも 0.75 倍以上（2 人の不屈は 0.6 倍）
    ok = dict.fromkeys(WORLD["season"]["hero_traits"], 0.2) | {"versatile": 0.2, "steadfast": 0.13, "swift": 0.25}
    self.assertEqual(V.big_ok(ok, "great_eagle", 2), [])  # 目標 19.2%・得意 俊足
    self.assertIn(
      "steadfast が自在の 0.75 倍に届かない", V.big_ok(ok, "akiba_sanjakubo", 3)
    )  # 3 人の主では不屈も 0.75 倍
    self.assertIn("得意な特性", V.big_ok(ok | {"swift": 0.23}, "great_eagle", 2)[0])
    self.assertIn("目標", V.big_ok(ok | {"versatile": 0.25, "swift": 0.31}, "great_eagle", 2)[0])
    self.assertEqual(set(V.BIG_GOALS), {m for m, _, _ in __import__("training").TARGETS})
    self.assertEqual(set(V.BIG_FAVORED), set(V.BIG_GOALS))
    lines = V.game_big_report(WORLD, 15, 1)
    self.assertEqual(len(lines), 1 + len(V.BIG_GOALS))
    self.assertIn("海坊主（2 人 Lv15、目標 20.7%、得意 不屈）: 自在", lines[1])

  def test_main(self):
    code, out = run(V.main, "--part", "big", "-n", "15", "--workers", "1")
    self.assertEqual(code, 0)
    self.assertIn("基準の主（3 人・Lv20）", out)
    self.assertNotIn("道中", out)
    self.assertIn("1 以上", exits(V.main, "-n", "0"))


if __name__ == "__main__":
  unittest.main()
