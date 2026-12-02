import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import common  # noqa: E402


class DisplayTest(unittest.TestCase):
  def test_width_counts_wide_chars_as_two(self):
    self.assertEqual(common.width("aあ🗻"), 5)
    self.assertEqual(common.width("★★木の剣"), 10)  # ★ も全角として数える（日本語のフォントでは全角で出ることが多い）

  def test_bar(self):
    self.assertEqual(common.bar(0, 100, 4), "    ")
    self.assertEqual(common.bar(0, 0, 4), "    ")
    self.assertEqual(common.bar(1, 100, 4), "█   ")
    self.assertEqual(common.bar(100, 100, 4), "████")


if __name__ == "__main__":
  unittest.main()
