import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import version as V  # noqa: E402


class VersionTest(unittest.TestCase):
  def test_latest_is_the_largest_version_tag(self):
    self.assertEqual(V.latest(["v0.1.9", "v0.1.10", "v0.2.0-rc", "x", "v0.1.2"]), (0, 1, 10))
    self.assertIsNone(V.latest(["v1", "test"]))

  def test_enhancement_bumps_minor(self):
    self.assertEqual(V.decide((0, 1, 4), [["ci"], ["enhancement"]], None), (0, 2, 0))

  def test_other_labels_bump_patch(self):
    self.assertEqual(V.decide((0, 1, 4), [["ci"], ["fix", "testing"], []], None), (0, 1, 5))

  def test_first_release_is_0_1_0(self):
    self.assertEqual(V.decide(None, [["fix"]], None), (0, 1, 0))

  def test_no_prs_stops_the_release(self):
    with self.assertRaisesRegex(V.VersionError, "取り込んだ PR がありません"):
      V.decide((0, 1, 4), [], None)

  def test_specified_version_wins_over_labels(self):
    self.assertEqual(V.decide((0, 1, 4), [["enhancement"]], "v1.0.0"), (1, 0, 0))
    # ラベルとの整合性は見ない（大きければよい）
    self.assertEqual(V.decide((0, 1, 4), [["enhancement"]], "v0.1.5"), (0, 1, 5))
    self.assertEqual(V.decide((0, 1, 4), [], "v3.0.0"), (3, 0, 0))

  def test_specified_version_must_be_valid_and_larger(self):
    for spec in ("1.0.0", "v1.0", "v01.0.0", ""):
      with self.subTest(spec=spec), self.assertRaisesRegex(V.VersionError, "v1.2.3 の形"):
        V.decide((0, 1, 4), [["fix"]], spec)
    for spec in ("v0.1.4", "v0.1.3"):
      with self.subTest(spec=spec), self.assertRaisesRegex(V.VersionError, "大きくありません"):
        V.decide((0, 1, 4), [["fix"]], spec)

  def test_specified_reads_the_body_line(self):
    self.assertEqual(V.specified("Closes #1\r\n\r\nバージョン: v1.0.0\r\n"), "v1.0.0")
    self.assertEqual(V.specified("バージョン：v2.0.0"), "v2.0.0")
    self.assertIsNone(V.specified("Closes #1"))
    self.assertIsNone(V.specified(None))
    with self.assertRaisesRegex(V.VersionError, "2 つ以上"):
      V.specified("バージョン: v1.0.0\nバージョン: v2.0.0")

  def test_display(self):
    self.assertEqual(V.display((0, 1, 4), [["ci"]], None, dev=True), "v0.1.5-dev")
    self.assertEqual(V.display((0, 1, 4), [["enhancement"]], None, dev=True), "v0.2.0-dev")
    self.assertEqual(V.display((0, 1, 4), [], None, dev=True), "v0.1.4")
    self.assertEqual(V.display((0, 1, 4), [], None, dev=False), "v0.1.4")
    self.assertEqual(V.display((0, 1, 4), [["fix"]], None, dev=False), "v0.1.5")
    self.assertEqual(V.display((0, 1, 4), [["fix"]], "v1.0.0", dev=False), "v1.0.0")

  def test_pr_numbers_from_merge_and_squash_subjects(self):
    subjects = [
      "Merge pull request #318 from ot-nemoto/feature/317-master-ruleset",
      "SETUP.md を直す",
      "Fix the build (#42)",
      "Merge pull request #318 from ot-nemoto/feature/317-master-ruleset",
      "Merge 1234 into 5678",
    ]
    self.assertEqual(V.pr_numbers(subjects), [318, 42])


if __name__ == "__main__":
  unittest.main()
