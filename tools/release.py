"""master 宛ての PR（develop からのリリース）のマージ結果を検査する（GitHub Actions の release-check）。

リリースは develop から master への PR で行い、release ブランチは作らない（#313）。
ゲームの状態（.state/）は Cloudflare R2 に置くので、リポジトリには入れない（#301）。
"""

from __future__ import annotations

import argparse
import re
import subprocess


def git(*args: str, check: bool = True) -> subprocess.CompletedProcess:
  return subprocess.run(["git", *args], check=check, text=True, stdout=subprocess.PIPE)


def next_version(version: str) -> str:
  match = re.fullmatch(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)", version.strip())
  if not match:
    raise SystemExit("VERSION は 0.1.0 の形式で指定してください")
  major, minor, patch = match.groups()
  return f"{major}.{minor}.{int(patch) + 1}"


def check_candidate(base: str, candidate: str) -> None:
  if git("ls-tree", "-r", "--name-only", candidate, "--", ".state/").stdout:
    raise SystemExit("master 宛ての PR に .state/ が含まれています（ゲームの状態は R2 に置く）")
  old = git("show", f"{base}:VERSION", check=False)
  new = git("show", f"{candidate}:VERSION").stdout.strip()
  if old.returncode:
    if new != "0.1.0":
      raise SystemExit("初回の VERSION は 0.1.0 にしてください")
    return
  if new != next_version(old.stdout):
    raise SystemExit("VERSION の末尾を master より 1 つ上げてください")


def main() -> None:
  ap = argparse.ArgumentParser(description=__doc__)
  ap.add_argument(
    "--check",
    nargs=2,
    metavar=("BASE", "CANDIDATE"),
    required=True,
    help="マージ結果に .state/ がないことと VERSION を検査する",
  )
  args = ap.parse_args()
  check_candidate(*args.check)


if __name__ == "__main__":
  main()
