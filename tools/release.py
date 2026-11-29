"""master 宛ての PR（develop からのリリース）のマージ結果を検査する（GitHub Actions の release-check）。

リリースは develop から master への PR で行い、release ブランチは作らない（#313）。
ゲームの状態（.state/）は Cloudflare R2 に置くので、リポジトリには入れない（#301）。
バージョンは tools/version.py で確かめる（#315）。
"""

from __future__ import annotations

import argparse
import subprocess


def git(*args: str, check: bool = True) -> subprocess.CompletedProcess:
  return subprocess.run(["git", *args], check=check, text=True, stdout=subprocess.PIPE)


def check_candidate(candidate: str) -> None:
  if git("ls-tree", "-r", "--name-only", candidate, "--", ".state/").stdout:
    raise SystemExit("master 宛ての PR に .state/ が含まれています（ゲームの状態は R2 に置く）")


def main() -> None:
  ap = argparse.ArgumentParser(description=__doc__)
  ap.add_argument("--check", metavar="CANDIDATE", required=True, help="マージ結果に .state/ がないことを検査する")
  args = ap.parse_args()
  check_candidate(args.check)


if __name__ == "__main__":
  main()
