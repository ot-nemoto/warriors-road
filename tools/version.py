"""リリースのバージョンを決める（#315）。

バージョンはタグ（vX.Y.Z）だけで持つ（VERSION ファイルは使わない）。次のバージョンは、前のリリース
（いちばん大きいバージョンのタグ）のあとに取り込んだ PR のラベルで決める。

- enhancement の PR が 1 つでもあればマイナーを上げ、なければリビジョンを上げる
- リリース PR（master 宛て）の本文に「バージョン: vX.Y.Z」の 1 行があれば、その版にする。
  確かめるのは形式と、前のリリースより大きいことだけ（ラベルとの整合性は見ない）

使い方（結果の版を「v0.1.5」の形で出力する）:
- python tools/version.py --release [--pr N]  リリースの版。取り込んだ PR も版の指定もなければ止める
- python tools/version.py [--pr N]            本番・本番 PR のプレビューに表示する版
- python tools/version.py --dev               開発サイトに表示する版（次に出す予定の版に -dev。v0.1.5-dev）

--pr はリリース PR の番号（本番 PR のプレビューと release-check）。省くと、REV のコミットが
リリース PR のマージコミットなら、その PR を使う。PR の情報は gh api で取る（GH_TOKEN が要る）。
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys

Version = tuple[int, int, int]

TAG = re.compile(r"v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")
# 「バージョン:」の行。箇条書き（- ）や太字（**）が付いていても読む
SPEC = re.compile(r"^[ \t]*(?:[-*+][ \t]+)?(?:\*\*|__)?バージョン[ \t]*(?:\*\*|__)?[ \t]*[:：][ \t]*(?:\*\*|__)?")
# マージコミット（Merge pull request #N from …）と、Squash のコミット（… (#N)）から PR の番号を取る。
# 件名だけでは Issue の番号や PR の中のコミットも拾うので、PR のマージコミットがそのコミットかを API で確かめる
PR_SUBJECT = re.compile(r"^Merge pull request #([0-9]+) |\(#([0-9]+)\)$")
RELEASE_BASE = "master"


class VersionError(Exception):
  pass


def parse(tag: str) -> Version | None:
  match = TAG.fullmatch(tag.strip())
  return tuple(int(n) for n in match.groups()) if match else None  # type: ignore[return-value]


def show(version: Version) -> str:
  return "v{}.{}.{}".format(*version)


def latest(tags: list[str]) -> Version | None:
  versions = [v for v in map(parse, tags) if v]
  return max(versions) if versions else None


def bump(last: Version | None, labels: list[list[str]]) -> Version:
  if last is None:
    return (0, 1, 0)
  major, minor, patch = last
  if any("enhancement" in names for names in labels):
    return (major, minor + 1, 0)
  return (major, minor, patch + 1)


def specified(body: str | None) -> str | None:
  """リリース PR の本文の「バージョン: vX.Y.Z」。書いていなければ None。

  行の頭が「バージョン:」なら、その後ろを版として読む（形式が違えば decide で止まる。書き方の違いで黙って無視しない）。
  """
  found = []
  # Web で書いた本文は改行が CRLF になる
  for line in (body or "").replace("\r\n", "\n").split("\n"):
    match = SPEC.match(line)
    if match:
      found.append(line[match.end() :].strip().strip("*_`").strip())
  if len(found) > 1:
    raise VersionError("本文に「バージョン:」の行が 2 つ以上あります。1 つにしてください")
  return found[0] if found else None


def decide(last: Version | None, labels: list[list[str]], spec: str | None) -> Version:
  """リリースの版。labels は前のリリースのあとに取り込んだ PR ごとのラベル。"""
  if spec is not None:
    version = parse(spec)
    if not version:
      raise VersionError(f"「バージョン:」の版は v1.2.3 の形で書いてください: {spec}")
    if last and version <= last:
      raise VersionError(f"「バージョン:」の版 {spec} が、前のリリース {show(last)} より大きくありません")
    return version
  if not labels:
    raise VersionError("前のリリースのあとに取り込んだ PR がありません（公開する変更がありません）")
  return bump(last, labels)


def display(last: Version | None, labels: list[list[str]], spec: str | None, dev: bool) -> str:
  """サイトに表示する版。開発は、次に出す予定の版に -dev を付ける（本番と見分けられるように、いつも付ける）。"""
  if dev:
    return show(bump(last, labels)) + "-dev"
  if spec is None and not labels:
    return show(last or (0, 0, 0))
  return show(decide(last, labels, spec))


def pr_candidates(log: list[str]) -> list[tuple[str, int]]:
  """「<sha> <件名>」の行から、PR のマージコミットらしいものを (sha, 番号) で返す。"""
  found = []
  for line in log:
    sha, _, subject = line.partition(" ")
    match = PR_SUBJECT.search(subject)
    if match:
      found.append((sha, int(match.group(1) or match.group(2))))
  return found


def git(*args: str) -> str:
  return subprocess.run(["git", *args], check=True, text=True, stdout=subprocess.PIPE).stdout


def fetch_pr(number: int) -> dict | None:
  """PR の情報。その番号の PR がなければ（Issue の番号など）None。"""
  run = subprocess.run(
    [
      "gh",
      "api",
      f"repos/{{owner}}/{{repo}}/pulls/{number}",
      "--jq",
      "{number, base: .base.ref, labels: [.labels[].name], body, merge_commit_sha}",
    ],
    text=True,
    capture_output=True,
  )
  if run.returncode:
    if "HTTP 404" in run.stderr:
      return None
    raise SystemExit(f"PR #{number} を取得できませんでした: {run.stderr.strip()}")
  return json.loads(run.stdout)


def merged_prs(log: list[str]) -> list[dict]:
  """範囲のコミットのうち、PR のマージコミットであるもの。"""
  prs = []
  for sha, number in pr_candidates(log):
    pr = fetch_pr(number)
    if pr and pr["merge_commit_sha"] == sha and all(p["number"] != number for p in prs):
      prs.append(pr)
  return prs


def main() -> int:
  ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  mode = ap.add_mutually_exclusive_group()
  mode.add_argument("--release", action="store_true", help="リリースの版（取り込んだ PR も版の指定もなければ止める）")
  mode.add_argument("--dev", action="store_true", help="開発サイトに表示する版")
  ap.add_argument("--pr", type=int, help="リリース PR の番号")
  ap.add_argument("--rev", default="HEAD", help="対象のコミット（既定は HEAD）")
  a = ap.parse_args()

  tags = git("tag", "--list", "v*").split()
  last = latest(tags)
  # すでにリリースした（タグの付いた）コミットは、その版
  if not a.dev:
    own = latest(git("tag", "--list", "v*", "--points-at", a.rev).split())
    if own:
      print(show(own))
      return 0

  span = a.rev if last is None else f"{show(last)}..{a.rev}"
  prs = merged_prs(git("log", "--format=%H %s", span).splitlines())
  release = fetch_pr(a.pr) if a.pr else next((p for p in prs if p["base"] == RELEASE_BASE), None)
  labels = [p["labels"] for p in prs if p["base"] != RELEASE_BASE and (not release or p["number"] != release["number"])]
  try:
    spec = None if a.dev else specified(release["body"] if release else None)
    print(show(decide(last, labels, spec)) if a.release else display(last, labels, spec, a.dev))
  except VersionError as e:
    print(f"::error::{e}" if a.release else str(e), file=sys.stderr)
    return 1
  return 0


if __name__ == "__main__":
  sys.exit(main())
