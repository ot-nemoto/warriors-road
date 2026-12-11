import ast
import copy
import re
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from datetime import date, timedelta
from html import escape
from html.parser import HTMLParser
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import game  # noqa: E402
import mapsvg  # noqa: E402
import rpg  # noqa: E402
import store  # noqa: E402
import training  # noqa: E402
import view  # noqa: E402
import website  # noqa: E402
import world as W  # noqa: E402

WORLD = rpg.load_world()
# season.json の start は未定（null。試しのシーズン 0）なので、テストではシーズン 1 の始まりを決めて動かす（#383）
WORLD["season"]["start"] = "2026-12-01"
DAY = date.fromisoformat(WORLD["season"]["start"])


def party(n=3, days=5):
  """n 人のもののふを、口入れ屋を共有して days 日進める。(entries, guild, 最後の日)"""
  entries = [
    ({"id": f"h{i}", "name": f"もののふ{i}"}, game.new_state(WORLD, f"h{i}", f"もののふ{i}")) for i in range(1, n + 1)
  ]
  guild = game.new_guild()
  for k in range(days):
    for _, state in entries:
      game.advance(WORLD, state, DAY + timedelta(days=k), None, guild)
  return entries, guild, DAY + timedelta(days=days - 1)


class Links(HTMLParser):
  def __init__(self):
    super().__init__()
    self.hrefs = []

  def handle_starttag(self, tag, attrs):
    if tag == "a":
      self.hrefs.append(dict(attrs).get("href"))


class SiteTest(unittest.TestCase):
  def setUp(self):
    tmp = tempfile.TemporaryDirectory()
    self.addCleanup(tmp.cleanup)
    self.out = Path(tmp.name) / "site"

  def test_pages_are_written_and_links_resolve(self):
    entries, guild, today = party()
    written = website.write_site(WORLD, entries, today, guild, self.out)
    rels = {p.relative_to(self.out).as_posix() for p in written}
    self.assertEqual(
      rels,
      {
        "index.html",
        "map.html",
        "ranking.html",
        "heroes.html",
        "guild.html",
        "items.html",
        "monsters.html",
        "guide.html",
        "training.html",
        "towns.html",
        "heroes/h1.html",
        "heroes/h2.html",
        "heroes/h3.html",
      },
    )
    for path in written:  # サイトの中のリンクは、すべて書き出したファイルを指す
      parser = Links()
      parser.feed(path.read_text(encoding="utf-8"))
      for href in parser.hrefs:
        if href.startswith("#"):  # 同じページの中の移動（手引きの項目へのボタン）は、その id があること
          self.assertIn(f'id="{href[1:]}"', path.read_text(encoding="utf-8"), f"{path.name} → {href}")
          continue
        target = (path.parent / href.split("#")[0]).resolve()
        self.assertTrue(target.is_file(), f"{path.name} → {href}")

  def test_training_page_shows_only_the_baseline_win_rates(self):
    report = training.build_report(WORLD, trials=12)
    html = website.build_training(WORLD, report)
    self.assertIn('<a href="training.html" class="on">調練</a>', html)
    self.assertIn("各条件 12 戦の勝率", html)
    self.assertIn("武具・スキルなし", html)
    self.assertIn("性格の組み合わせをすべて同じ回数ずつ試しています", html)  # #432
    names = [WORLD["monsters"][result["monster"]]["name"] for result in report["opponents"]]
    self.assertEqual(
      names,
      ["海坊主", "大天狗", "だいだらぼっち", "雪女", "鵺", "天竜川の大蛇", "大百足", "牛鬼", "酒呑童子", "秋葉三尺坊"],
    )
    for name, row in zip(names, report["opponents"], strict=True):
      self.assertIn(
        f'<th scope="row">{name}</th><td class="num">Lv{row["level"]}</td>'
        f'<td class="num">{row["party"]}人</td><td class="num">{row["baseline"] / 12:.2%}</td>',
        html,
      )
      self.assertNotIn("comparisons", row)
    self.assertNotIn("1人に適用", html)
    self.assertNotIn("全員に適用", html)

  def test_training_cache_is_reused_and_invalidated_by_key(self):
    path = self.out.parent / "training.json"
    expected = training.build_report(WORLD, trials=12)
    with mock.patch.object(training, "build_report", return_value=expected) as build:
      self.assertEqual(training.cached_report(WORLD, path), expected)
      self.assertEqual(training.cached_report(WORLD, path), expected)
      self.assertEqual(build.call_count, 1)
      changed = copy.deepcopy(WORLD)
      changed["skills"]["pierce"]["value"] = 1.2
      self.assertEqual(training.cached_report(changed, path), expected)
      self.assertEqual(build.call_count, 2)

  def test_site_rejects_a_training_cache_inside_the_output(self):
    self.out.mkdir()
    link = self.out / "linked-training.json"
    link.symlink_to(self.out.parent / "training.json")
    for cache in (self.out / "training.json", link):
      with (
        self.subTest(cache=cache),
        mock.patch.object(sys, "argv", ["website.py", str(self.out), "--training-cache", str(cache)]),
        mock.patch.object(training, "cached_report") as load,
        self.assertRaises(SystemExit),
      ):
        website.main()
      load.assert_not_called()

  def test_out_dir_is_rebuilt(self):
    website.write_site(WORLD, [], DAY, {}, self.out)
    (self.out / "old.html").write_text("x")
    website.write_site(WORLD, [], DAY, {}, self.out)
    self.assertFalse((self.out / "old.html").exists())
    self.assertIn("まだもののふがいません", (self.out / "heroes.html").read_text(encoding="utf-8"))

  def test_does_not_delete_other_directories(self):
    other = self.out.parent / "other"
    other.mkdir()
    (other / "keep.txt").write_text("x")
    for out in (other, rpg.common.ROOT, rpg.common.ROOT / "heroes", rpg.common.ROOT / ".state", rpg.common.ROOT.parent):
      with self.assertRaises(SystemExit):
        website.write_site(WORLD, [], DAY, {}, out)
    self.assertTrue((other / "keep.txt").exists())
    self.assertTrue((rpg.common.ROOT / "world" / "map.json").exists())
    (other / "keep.txt").unlink()  # 空のディレクトリには書き出せる
    website.write_site(WORLD, [], DAY, {}, other)
    self.assertTrue((other / "index.html").exists())

  def test_shown_day_is_the_last_advanced_day(self):
    entries, _, last = party(2, 3)
    self.assertEqual(website.shown_day(entries), last)
    entries[0][1]["last_date"] = None  # まだ進めていないもののふがいても、最後に進めた日
    self.assertEqual(website.shown_day(entries), last)

  def test_map_is_inline_svg_without_hero_marks(self):
    entries, _, today = party(1, 1)
    website.write_site(WORLD, entries, today, {}, self.out)
    html = (self.out / "index.html").read_text(encoding="utf-8")
    svg = html[html.index("<svg") : html.index("</svg>") + 6]
    root = ET.fromstring(svg)  # 正しい SVG として埋め込まれている
    self.assertEqual(list(root.iter("{http://www.w3.org/2000/svg}a")), [])  # 地図に名札（リンク）は出さない
    self.assertIsNone(root.find('.//{http://www.w3.org/2000/svg}g[@class="hero"]'))
    self.assertIn("街道と霊場", svg)
    self.assertNotIn("もののふがいる場所", svg)
    self.assertNotIn("まだ入れない", svg)
    self.assertNotIn("もののふの居場所", html)  # 地図のページにもののふの一覧は出さない（もののふのページで見る）
    self.assertNotIn('href="heroes/h1.html"', html)

  def test_ranking_shows_top_ten(self):
    entries = [
      ({"id": f"h{i}", "name": f"もののふ{i}"}, game.new_state(WORLD, f"h{i}", f"もののふ{i}")) for i in range(1, 15)
    ]
    for i, (_, state) in enumerate(entries):  # Lv が違う 14 人（1 人だけ 10 位と同じ Lv）
      state["season"] = 1
      state["hero"]["level"] = 20 - i if i != 10 else 11
    html = website.build_ranking(WORLD, entries, DAY)
    level = html[html.index("<h3>レベル</h3>") :]
    level = level[: level.index("</table>")]
    self.assertEqual(level.count("<tr>"), 10)  # 10 人で切る（同じ 10 位が 2 人でも、登録の早い 1 人だけ）
    self.assertIn("もののふ10<", level)
    self.assertNotIn("もののふ11<", level)
    self.assertNotIn("もののふ12<", level)
    titles = [t for t, *_ in view.RANKINGS]  # #396
    self.assertEqual(
      titles, ["レベル", "物の怪討伐数", "大物討伐数", "主討伐数", "依頼達成（討伐）", "依頼達成（配達）"]
    )
    for t in titles:
      self.assertIn(f"<h3>{t}</h3>", html)
    self.assertNotIn("珍しい武具", html)
    state = entries[0][1]
    state["season_stats"].update(kills=7, elite_kills=2, boss_kills=1)
    self.assertEqual(view.monster_kills(state), 4)  # 大物・主を除く
    kills = html[html.index("<h3>物の怪討伐数</h3>") :]
    self.assertEqual(kills[: kills.index("</table>")].count("<tr>"), 10)  # 全員 0 体（同率 1 位）でも 10 人

  def test_guild_board_is_sorted_by_stars(self):
    """町ごとの高札は ★ の多い順。同じ ★ なら高札に並んでいる順。高札のデータの順は変えない（#389）。"""
    entries, guild, today = party(4, 3)
    before = copy.deepcopy(guild)
    html = website.build_guild(WORLD, entries, today, guild)
    self.assertEqual(guild, before)
    for town, es in guild["towns"].items():
      card = html.split(f'<div class="card board" id="{town}">')[1].split("</table>")[0]
      shown = [int(r) for r in re.findall(r'<tr data-f="(\d+)"', card)]
      self.assertEqual(shown, [e["rank"] for e in sorted(es, key=lambda e: -e["rank"])], town)
      self.assertEqual(shown, sorted(shown, reverse=True), town)

  def test_guild_shows_who_took_todays_quests(self):
    entries, guild, today = party(4, 3)
    html = website.build_guild(WORLD, entries, today, guild)
    taken = [e for es in guild["towns"].values() for e in es if e["status"] != "open"]
    self.assertTrue(taken)
    self.assertEqual(html.count('<span class="taken">引受済</span>'), len(taken))  # 受付中と同じ書き方の赤字（#389）
    self.assertNotIn("stamp", html)
    self.assertNotIn("heroes/", html.split("<main")[1])  # 受けたもののふの名前は出さない
    self.assertNotIn("滞在中", html)
    total = sum(len(es) for es in guild["towns"].values())
    self.assertEqual(html.count("<tr data-f="), total)
    self.assertNotIn("町ごとに決まった数の依頼", html)  # 説明文は出さない
    self.assertNotIn('data-town="', html)  # 町の絞り込みはない
    self.assertEqual(html.count('class="chip" data-f='), len(WORLD["quest_ranks"]))  # レアリティで絞り込める
    self.assertIn('data-tab="bando" aria-selected="true" tabindex="0">坂東</button>', html)  # 地方のタブ
    self.assertIn('id="panel-bando"', html)
    self.assertNotIn('id="panel-kinai"', html)  # 開放した町のない地方のタブは出さない
    for town in WORLD["towns"]:  # 町の名前に英語名を添える
      p = WORLD["places"][town]
      self.assertIn(f'{p["name"]} <span class="en">{p["en"]}</span>', html)
      # 町ごとの高札は、対応する地方のタブにある
      panel = html[html.index(f'id="panel-{p["area"]}"') :]
      panel = panel[: panel.index("</section>")]
      self.assertIn(f'<div class="card board" id="{town}">', panel)
    days = WORLD["season"]["quest_open_days"]
    last = today + timedelta(days=days - 1)
    self.assertTrue(
      f"あと {days - 1} 日（{last.month}/{last.day} まで）" in html or "今日まで" in html or "あと 1 日" in html
    )  # 受付中の依頼には、受けられる残りの日数を出す

  def test_guild_page_for_a_later_day_than_the_board(self):
    entries, guild, today = party(2, 2)
    later = today + timedelta(days=WORLD["season"]["quest_open_days"] + 2)
    html = website.build_guild(WORLD, entries, later, guild)
    self.assertNotIn("受付終了", html)  # その日の朝の高札に貼り替えて見せる
    self.assertIn(f"あと {WORLD['season']['quest_open_days'] - 1} 日", html)
    self.assertEqual(guild["refreshed"][WORLD["towns"][0]], today.isoformat())  # 元の高札は変えない
    e = {"posted": (today - timedelta(days=10)).isoformat(), "status": "open"}
    self.assertIn("受付終了", website.guild_status(WORLD, e, today))

  def test_items_page_skips_empty_kinds(self):
    world = copy.deepcopy(WORLD)
    for town in world["towns"]:  # 開放した地域で頭の品を売らず、依頼でも出ないようにする
      p = world["places"][town]
      p["shop"] = [i for i in p["shop"] if world["items"][i]["slot"] != "helmet"]
    world["region_items"] = [i for i in world["region_items"] if world["items"][i]["slot"] != "helmet"]
    for it in world["items"].values():
      if it["slot"] == "helmet":
        it["towns"] = []
        it.pop("forge_town", None)
    html = website.build_items(world)
    self.assertNotIn('id="tab-helmet"', html)
    self.assertIn('id="tab-weapon"', html)

  def test_items_page_lists_the_open_region(self):
    html = website.build_items(WORLD)
    names = {it["name"] for it in WORLD["items"].values()}
    shown = {n for n in names if f"{n}<" in html or f"{n}</td>" in html}
    expected = {WORLD["items"][i]["name"] for i in WORLD["region_items"]} | {
      it["name"] for it in WORLD["items"].values() if it["rarity"] != "common"
    }
    self.assertEqual(shown, expected)
    self.assertNotIn('data-tab="armor"', html)  # armor という古いタブ ID は使わない（胴の部位の ID は shield）
    self.assertNotIn("data-slot=", html)  # 装備の種類の絞り込みはない
    self.assertNotIn("手に入る装備です", html)  # 説明文は出さない
    self.assertNotIn("丸薬", html)  # 丸薬は町の店の品ぞろえに出す
    for slot in ("weapon", "helmet", "shield", "accessory"):  # 装備の種類ごとのタブ
      self.assertIn(f'role="tab" id="tab-{slot}"', html)
      self.assertIn(f'id="panel-{slot}"', html)
    self.assertIn('data-tab="weapon" aria-selected="true" tabindex="0">⚔️ 武器</button>', html)  # 部位の先頭に絵文字
    self.assertIn('<h2 class="area">📿 御守</h2>', html)
    self.assertEqual(html.count('class="chip" data-f='), 4)  # ★〜★★★★
    charm = html.split("不動の御守")[1].split("</tr>")[0]  # ★★不動の御守（炎属性）
    self.assertIn('<td><a class="pill" href="towns.html#kofu">🏯 甲府</a></td>', charm)  # 依頼を出す町
    self.assertIn('<td class="icon"><span class="tag">炎属性</span></td>', charm)  # 属性の列（枠の札）
    # 武具に能力の値はないので、能力ごとの列はない。能力のスキルは固定スキルの列に出す（#483）
    self.assertIn('<th class="icon">属性</th><th class="num">値段</th><th>入手方法</th>', html)
    header = html.split("<th>名前</th>")[1].split("</tr>")[0]  # 表の見出しの行
    self.assertNotIn("性能", header)
    self.assertNotIn("手に入れ方", header)
    axe = html.split("<td>鉞")[1].split("</tr>")[0]  # 〔体力 +1〕、開放した 8 町の店で売っている
    self.assertIn('<td><span class="tag">体力 +1</span></td><td class="icon"></td><td class="num">400文</td>', axe)
    self.assertEqual(axe.count('class="pill"'), 8)  # 買える店
    self.assertNotIn("依頼の報酬", html)  # 入手方法の補足の文は出さない
    self.assertNotIn("宝箱", html)
    # 特産の列はない
    self.assertIn('<th>名前</th><th>固定スキル</th><th class="icon">属性</th><th class="num">値段</th>', html)
    self.assertNotIn("特産", html)
    sword = html.split("<td>打刀")[1].split("</tr>")[0]
    self.assertIn(
      '</span></td><td><span class="tag">攻撃 +1</span></td><td class="icon"></td><td class="num">400文</td>', sword
    )  # ★ は能力のスキル 1 つで、属性なし（名前の下に説明がある）
    self.assertNotIn("🏷️", html)  # 属性は絵文字にしない
    self.assertNotIn("🌪️", html)
    self.assertIn(website.html_star_icons('<td class="mark">★★</td><td>業物の太刀'), html)  # ★ は先頭の列
    for slot in ("weapon", "helmet", "shield", "accessory"):  # ★ の多い順
      marks = [len(game.rarity_mark(WORLD, r["item"]["rarity"])) for r in website.item_rows(WORLD)[slot]]
      self.assertEqual(marks, sorted(marks, reverse=True))

  def test_items_page_shows_descriptions_and_fixed_skills_in_separate_cells(self):
    html = website.build_items(WORLD)
    for it in WORLD["items"].values():  # すべてに説明があり、名前の下に出る
      row = html.split(f"<td>{escape(it['name'])}", 1)[1].split("</tr>", 1)[0]
      description, after = row.split("</td>", 1)
      self.assertIn(f'<br><span class="note">{escape(it["text"])}</span>', description)
      fixed = WORLD["skills"].get(it.get("fixed_skill"))
      skill = f'<span class="tag">{escape(fixed["name"])}</span>' if fixed else "—"
      self.assertTrue(after.startswith(f"<td>{skill}</td>"), row)

  def test_item_description_is_optional_and_escaped(self):
    world = copy.deepcopy(WORLD)
    world["items"]["iron_sword"]["text"] = "<b>剣</b> & 鎧"
    world["items"]["iron_axe"].pop("text")
    html = website.build_items(world)
    self.assertIn('<span class="note">&lt;b&gt;剣&lt;/b&gt; &amp; 鎧</span>', html)  # エスケープする
    self.assertNotIn("<b>剣</b>", html)
    axe = html.split("<td>鉞")[1].split("</tr>")[0]
    self.assertTrue(axe.startswith("</td>"), axe[:30])  # 説明がなければ、名前だけ
    self.assertNotIn('<span class="note">', axe.split("</td>")[0])

  def test_town_pill(self):
    world = copy.deepcopy(WORLD)
    world["places"]["kofu"].pop("emoji")
    self.assertEqual(website.town_pill(world, "kofu"), '<a class="pill" href="towns.html#kofu">甲府</a>')
    self.assertIn("--minus:#f87171", website.build_items(WORLD))  # ダークモードでは明るい赤

  def test_towns_page(self):
    html = website.build_towns(WORLD)
    towns = [t for t, p in WORLD["places"].items() if p["type"] == "town"]
    self.assertEqual(len(towns), 26)
    for town in towns:  # 全部の町を出す
      p = WORLD["places"][town]
      self.assertIn(f'id="{town}"', html)
      self.assertIn(p["text"], html)
      slots = p["quests_per_day"]
      card = html.split(f'id="{town}"', 1)[1].split("</table>", 1)[0]
      marks = " ".join(["📜"] * slots)
      self.assertIn(f'<span role="img" aria-label="依頼の枠 {slots} 件">{marks}</span>', card)
      self.assertNotIn(f'href="guild.html#{town}"', html)
    self.assertLess(html.index("坂東 <span"), html.index("畿内 <span"))  # 開放した地方が先
    self.assertNotIn("オルドラの町の一覧です", html)  # 説明文は出さない
    self.assertLess(html.index("<h2>町の情報</h2>"), html.index('class="tabs"'))  # タブは見出しのすぐ下
    self.assertIn('data-tab="bando" aria-selected="true" tabindex="0">坂東</button>', html)  # 最初は坂東
    for aid in WORLD["areas"]:  # 地方ごとのタブと、タブにつながる中身
      self.assertIn(f'id="tab-{aid}" aria-controls="panel-{aid}"', html)
      self.assertIn(f'role="tabpanel" id="panel-{aid}" aria-labelledby="tab-{aid}" data-tab="{aid}">', html)
    self.assertIn('<div class="tabs" role="tablist" hidden>', html)  # JavaScript がなければ全部の地方を見せる
    self.assertNotIn('data-tab="kinai" hidden', html)
    for area in WORLD["areas"].values():
      self.assertIn(f'{area["name"]} <span class="en">{area["en"]}</span>', html)
    self.assertIn('江戸 <span class="en">Edo</span>', html)
    kyoto = html[html.index('id="kyoto"') : html.index('id="azuchi"')]  # 開放していない町
    self.assertIn("未開放", kyoto)
    self.assertIn("依頼の枠 6 件", kyoto)
    self.assertNotIn("特産品", html)  # 町ごとの特産はない
    self.assertIn(website.html_star_icons("★★★★武具を生成"), html)
    self.assertIn("玄岳鋼 5 個・5,000文", html)
    self.assertNotIn("打刀", kyoto)

    kofu = html[html.index('id="kofu"') : html.index('id="nagano"')]  # 坂東の中は places の順
    self.assertIn("不動の御守", kofu.split("店の品ぞろえ")[0])  # レア
    self.assertIn("富士山（霊場）", kofu)
    self.assertIn("長野（陸路 3）", kofu)
    shop = kofu.split("店の品ぞろえ</th><td>")[1].split("</td>")[0]  # 種類の順、同じ種類なら値段の高い順
    *equips, potion = shop.split("<br>")  # 装備のあとに丸薬
    self.assertTrue(potion.startswith("丸薬<span"))
    names = [next(t for t in re.split(r"<[^>]+>", n) if t) for n in equips]  # 印（★ のアイコン）のあとの最初の文字
    by_name = {it["name"]: it for it in WORLD["items"].values()}
    keys = [(W.SLOTS.index(by_name[n]["slot"]), -by_name[n]["price"]) for n in names]
    self.assertEqual(keys, sorted(keys))
    self.assertEqual(names[:2], ["鉞", "打刀"])  # 武器が先、値段の高い順

  def test_legendary_forged_items_are_listed_with_fixed_skills(self):
    html = website.build_items(WORLD)
    for iid in ("gengaku_odachi", "gengaku_helmet", "gengaku_armor", "gengaku_charm"):
      item = WORLD["items"][iid]
      self.assertIn(item["name"], html)
      self.assertIn(WORLD["skills"][item["fixed_skill"]]["name"], html)
    self.assertIn('href="towns.html#odawara"', html)

  def test_guide_and_shop_tell_the_potion_cap(self):
    """丸薬は持てる数（keep）までで、拾って持ちきれなければ使うか捨てる（#382）。店では buy 個まで買う（#408）。"""
    keep, buy = WORLD["season"]["potion"]["keep"], WORLD["season"]["potion"]["buy"]
    html = website.build_guide(WORLD)
    self.assertIn(f"持てるのは {keep} 個まで。町の店では {buy} 個になるまで買い、それより多くは買わない", html)
    self.assertIn("宝箱で拾って持ちきれないときは", html)
    self.assertIn(f"持てるのは {keep} 個まで。町では {buy} 個になるまで買う", website.build_towns(WORLD))
    # お金の使い方の順（#408）
    self.assertIn(
      website.html_star_icons(
        f"丸薬（{buy} 個まで）→ 原石のかけらを原石にする → ★★★★武具の生成 → 店の武具 → 鍛冶屋で追加スキルを付ける"
      ),
      html,
    )

  def test_guide_lists_legendary_forge_probability(self):
    html = website.build_guide(WORLD)
    self.assertNotIn("入手時から追加スキル", html)  # 主の武具も追加スキルなしで出る（#491）
    for iid in ("gengaku_odachi", "gengaku_helmet", "gengaku_armor", "gengaku_charm"):
      self.assertIn(f"<td>{WORLD['items'][iid]['name']}</td><td>25%</td>", html)
    for area in WORLD["areas"].values():
      self.assertIn(f"<td>{area['name']}</td><td>{area['stone']}</td><td>{area['stone_effect']}</td>", html)
    self.assertIn("性質そのものに数値効果はなく", html)
    self.assertIn("現在は坂東の小田原（玄岳鋼）・東海の浜松（潮風銀）で生成できる。", html)
    for iid in ("shiokaze_tachi", "shiokaze_helmet", "shiokaze_armor", "shiokaze_charm"):
      self.assertIn(f"<td>{WORLD['items'][iid]['name']}</td><td>25%</td>", html)
    renown = WORLD["season"]["renown"]
    self.assertIn(f"1 つで、その町の人望が {renown['offer']} 上がる。", html)  # 社への奉納（#404）
    self.assertIn(
      f"その町の人望が {renown['first_call']} 以上のもののふは、朝の糶で大物・主の依頼の希望が", html
    )  # #426
    shards = WORLD["season"]["shards"]
    self.assertIn(  # 手放した★★・★★★はかけらになる（#401）
      website.html_star_icons(
        f"★★は {shards['rare']} 個、★★★は {shards['epic']} 個の、その町の地方の原石のかけらになり、"
        f"町の鍛冶屋で、かけら {shards['per_stone']} 個と {shards['price']:,} 文で原石 1 個にする"
      ),
      html,
    )

  def test_first_page_is_the_map(self):
    """ホームはなくして、最初のページ（index.html）は絵図（#261）。"""
    html = website.build_map(WORLD, DAY)
    self.assertIn("<title>絵図 | もののふ道中</title>", html)
    self.assertIn(
      '<h1><a href="index.html">もののふ道中 <span class="site-title-en" lang="en">Warriors on the Road</span></a></h1>',
      html,
    )
    self.assertIn('<a href="index.html" class="on">絵図</a><a href="ranking.html">番付</a>', html)  # メニューの最初
    self.assertIn("<h2>諸国絵図</h2>", html)
    self.assertNotIn("ホーム", html)
    self.assertNotIn("map.html", html)  # メニューに地図のページはない

  def test_map_can_hide_costs_and_names(self):
    """絵図の右上のボタンで、行動回数の札と町・霊場の名前を出し分ける（初めは両方出す。#338）。"""
    html = website.build_map(WORLD, DAY)
    self.assertIn('<button id="tcost" class="wide" aria-pressed="true"', html)
    self.assertIn('<button id="tname" class="wide" aria-pressed="true"', html)
    self.assertIn("#map.no-cost .road-cost,#map.no-name .place-name{display:none}", html)
    self.assertIn("['tcost','no-cost'],['tname','no-name']", html)
    self.assertIn('class="road-cost"', html)
    self.assertIn('class="place-name"', html)
    self.assertNotIn("localStorage", html)  # 切り替えた状態は覚えない

  def test_only_map_buttons_use_the_wide_class(self):
    """クラス wide の規則は、絵図のボタン（.zoom button.wide。文字に合った幅にする）だけ。全ページで CSS を共有するので、
    ほかの規則があると、絵図のボタンも広がる（#497）。"""
    css = "".join(re.findall(r"<style[^>]*>(.*?)</style>", website.build_map(WORLD, DAY), re.S))
    selectors = [r.split("{")[0] for r in re.findall(r"[^{}]+\{[^{}]*\}", css)]
    wide = [x.strip() for sel in selectors for x in sel.split(",") if re.search(r"\.wide(?![\w-])", x)]
    self.assertTrue(wide)
    self.assertTrue(all(x.startswith(".zoom button") for x in wide), wide)

  def test_personality_text_keeps_its_width(self):
    """手引きの性格の表の説明は、せまい画面でも細くならない（#424。クラス名は #497 で p-text に）。"""
    guide = website.build_guide(WORLD)
    self.assertIn('<span class="p-text">', guide)
    self.assertIn(".p-text{display:block;min-width:24em}", guide)

  def test_old_map_page_moves_to_the_first_page(self):
    """前の地図のページ（map.html）は、絵図（index.html）へ移すだけのページにする（ブックマークを 404 にしない）。"""
    self.assertIn('<meta http-equiv="refresh" content="0;url=index.html">', website.MOVED_MAP)
    self.assertIn('<a href="index.html">絵図</a>', website.MOVED_MAP)

  def test_heroes_page(self):
    entries, _, today = party(2, 2)
    html = website.build_heroes(WORLD, entries, today)
    self.assertIn('<a href="ranking.html">番付</a><a href="heroes.html" class="on">もののふ</a>', html)
    for h, _ in entries:  # もののふの一覧（詳細のページへのリンク）
      self.assertIn(f'<a href="heroes/{h["id"]}.html">{h["name"]}</a>', html)
    self.assertIn("流派: ", html)  # 性格と並べて流派も出す（#414）
    st = game.shown_stats(WORLD, entries[0][1])[0]
    self.assertIn(view.stat_line(st), html)  # 7 つの能力を短い名前で（#449）
    self.assertRegex(html, r"体\d+ 攻\d+ 防\d+ 速\d+ 器\d+ 見\d+ 気\d+")
    self.assertNotIn("<h2>もののふたち</h2>", website.build_ranking(WORLD, entries, today))  # 番付からは移した
    self.assertIn("まだもののふがいません", website.build_heroes(WORLD, [], today))

  def test_hero_pages_link_to_the_previous_and_next_heroes(self):
    """もののふのページの左右のボタンは、一覧と同じ順の前後へ。端は最初・最後につなぐ。1 人なら出さない（#388）。"""
    entries, guild, today = party(3, 1)
    website.write_site(WORLD, entries, today, guild, self.out)
    pages = {i: (self.out / "heroes" / f"h{i}.html").read_text() for i in (1, 2, 3)}
    for i, (p, n) in {1: (3, 2), 2: (1, 3), 3: (2, 1)}.items():
      self.assertIn(f'<a class="hn-side prev" href="h{p}.html" aria-label="前: もののふ{p}">', pages[i])
      self.assertIn(f'<a class="hn-side next" href="h{n}.html" aria-label="次: もののふ{n}">', pages[i])
      self.assertIn('<svg viewBox="0 0 24 24" aria-hidden="true"><polyline', pages[i])  # 矢印はアイコン（#394）
      self.assertNotIn("‹", pages[i])
    heroes = (self.out / "heroes.html").read_text()
    self.assertLess(heroes.index("heroes/h1.html"), heroes.index("heroes/h2.html"))  # 一覧も同じ順
    one, guild, today = party(1, 1)
    self.assertNotIn('class="hn-side', website.build_hero(WORLD, *one[0]))
    website.write_site(WORLD, one, today, guild, self.out)
    self.assertNotIn('class="hn-side', (self.out / "heroes" / "h1.html").read_text())

  def test_hero_portraits(self):
    """名簿に立ち絵があれば、一覧（64×96）ともののふのページ（176×264）に、背景 → 立ち絵 → オブジェクトの順に重ねて出す
    （#374・#399）。"""
    entries, _, today = party(2, 2)
    (h1, s1), (h2, s2) = entries[:2]
    h1 = {**h1, "portrait": "female-13-tsuru", "background": "08-pampas-moon"}
    h2 = {k: v for k, v in h2.items() if k not in ("portrait", "background")}
    html = website.build_heroes(WORLD, [(h1, s1), (h2, s2)], today)
    name = escape(store.full_name(h1))
    bg, fg = "img/backgrounds/08-pampas-moon.webp", "img/foregrounds/08-pampas-moon.webp"
    self.assertIn(
      '<div class="card hcard"><a class="por por-s" href="img/portraits/female-13-tsuru-352.webp" '
      f'style="background-image:url({bg})" data-bg="{bg}" data-fg="{fg}" data-name="{name}" '
      f'aria-label="{name}の立ち絵を大きく見る">'
      '<img src="img/portraits/female-13-tsuru-176.webp" alt="" width="64" height="96" loading="lazy">'
      f'<img class="fg" src="{fg}" alt="" width="64" height="96" loading="lazy"></a>'
      f'<div class="txt"><h3><a href="heroes/{h1["id"]}.html">',
      html,
    )
    self.assertIn(f'<div class="card"><h3><a href="heroes/{h2["id"]}.html">', html)  # 立ち絵がなければ今までどおり
    self.assertEqual(html.count('class="por '), 1)
    page_ = website.build_hero(WORLD, h1, s1)
    bg, fg = "../" + bg, "../" + fg
    self.assertIn(
      '<div class="hp-head"><a class="por por-l" href="../img/portraits/female-13-tsuru-352.webp" '
      f'style="background-image:url({bg})" data-bg="{bg}" data-fg="{fg}" data-name="{name}" '
      f'aria-label="{name}の立ち絵を大きく見る">'
      '<img src="../img/portraits/female-13-tsuru-176.webp" srcset="../img/portraits/female-13-tsuru-176.webp 1x, '
      f'../img/portraits/female-13-tsuru-352.webp 2x" alt="" width="176" height="264">'
      f'<img class="fg" src="{fg}" alt="" width="176" height="264"></a><div>',
      page_,
    )
    self.assertNotIn('<a class="por', website.build_hero(WORLD, h2, s2))
    # 背景がなければ、立ち絵だけを出す（オブジェクトも出さない）
    only = website.build_heroes(WORLD, [({**h2, "portrait": "male-01-matsu"}, s2)], today)
    self.assertIn('<a class="por por-s" href="img/portraits/male-01-matsu-352.webp" data-name=', only)
    self.assertNotIn('class="fg"', only)

  def test_portrait_zoom(self):
    """立ち絵のあるページにだけ、立ち絵を大きく見るモーダルを置く（#376）。"""
    entries, _, today = party(1, 1)
    (h1, s1) = entries[0]
    with_por = {**h1, "portrait": "female-13-tsuru", "background": "08-pampas-moon"}
    for html in (website.build_heroes(WORLD, [(with_por, s1)], today), website.build_hero(WORLD, with_por, s1)):
      self.assertEqual(html.count('<dialog id="pz"'), 1)
      self.assertIn(website.PORTRAIT_ZOOM_JS, html)
    for html in (website.build_heroes(WORLD, [(h1, s1)], today), website.build_hero(WORLD, h1, s1)):
      self.assertNotIn('<dialog id="pz"', html)
      self.assertNotIn(website.PORTRAIT_ZOOM_JS, html)
    # 名前に記号があっても、属性を壊さない
    odd = {**with_por, "name": '"><b>悪'}
    html = website.build_heroes(WORLD, [(odd, s1)], today)
    self.assertNotIn('"><b>悪', html)
    self.assertIn('data-name="&quot;&gt;&lt;b&gt;悪"', html)

  def test_portrait_files_are_copied_and_resolve(self):
    """書き出したサイトに絵をコピーし、一覧ともののふのページの画像がどれもある（#374）。"""
    entries, guild, today = party()
    rows = store.load_roster(WORLD)
    entries = [({**h, "portrait": r["portrait"], "background": r["background"]}, s) for (h, s), r in zip(entries, rows)]
    website.write_site(WORLD, entries, today, guild, self.out)
    self.assertFalse((self.out / "img" / "README.md").exists())  # 絵の説明はサイトに出さない
    pages = [self.out / "heroes.html", *(self.out / "heroes" / f"{h['id']}.html" for h, _ in entries)]
    found = 0
    for path in pages:
      text = path.read_text(encoding="utf-8")
      for ref in re.findall(r'(?:src="|href="|data-bg="|data-fg="|url\(|, )([^"),]*\.webp)', text):
        self.assertTrue((path.parent / ref.split(" ")[0]).resolve().is_file(), (path, ref))
        found += 1
    # 一覧 6（立ち絵 2・背景 2・オブジェクト 2）＋ページ 7（立ち絵 3・背景 2・オブジェクト 2）。
    # 立ち絵の href（大きく見る）と、背景の data-bg・オブジェクトの data-fg も数える（#399）
    self.assertGreaterEqual(found, len(entries) * 13)

  def test_monsters_page(self):
    html = website.build_monsters(WORLD)
    self.assertIn('<a href="monsters.html" class="on">物の怪</a>', html)
    self.assertIn('data-tab="bando" aria-selected="true" tabindex="0">坂東</button>', html)  # 地方のタブ
    south = html[html.index('id="panel-bando"') :]
    south = south[: south.index("</section>")]
    tokai = html[html.index('id="panel-tokai"') :]
    tokai = tokai[: tokai.index("</section>")]
    pacific = html[html.index('id="panel-pacific"') :]
    pacific = pacific[: pacific.index("</section>")]
    shown = {m for (a, b), i in WORLD["road_info"].items() for m, _ in i["monsters"]}
    for mid in shown:  # 開放した道に出る物の怪は、その地方・海域のタブに出る
      m = WORLD["monsters"][mid]
      panel = {"bando": south, "tokai": tokai, "pacific": pacific}[m.get("area") or m.get("sea")]
      self.assertIn(f"<td>{m['name']}</td>", panel)
    self.assertNotIn("<td>蛸入道</td>", south)  # 海の物の怪は、地方のタブに出さない（海域のタブ。#347）
    self.assertNotIn("<td>蛸入道</td>", tokai)
    self.assertIn("<td>蛸入道</td>", pacific)
    routes = pacific[pacific.index("<h3>航路</h3>") : pacific.index("<table")]  # 開いた航路は海域のタブに（#356）
    self.assertEqual(routes.count('<div class="road">'), 1)  # 街道と同じ形で、円グラフつき
    self.assertIn('<div class="name">江戸〜宇治山田（6）</div>', routes)
    self.assertIn("<svg", routes)
    self.assertIn(f"<li>{website.terrain_label('sea')} 100%</li>", routes)  # 航路の地形は海だけ
    self.assertNotIn('<p class="note">', routes)  # 街道・航路の説明は出さない
    self.assertNotIn("かっこの中は", south)
    self.assertNotIn("<h3>航路</h3>", south)
    for panel in (south, tokai):  # 地方のタブの「街道」には、航路を出さない（#356）
      self.assertNotIn("江戸〜宇治山田", panel)
    self.assertEqual(pacific.count("<tr data-f="), 30)
    self.assertIn('data-tab="pacific"', html)  # 海域のタブは地方のあと
    self.assertLess(html.index('data-tab="kyushu"'), html.index('data-tab="pacific"'))
    inland = html[html.index('id="panel-inland_sea"') :]
    inland = inland[: inland.index("</section>")]
    self.assertIn("まだ開放されていません", inland)  # 開いた航路のない海域も、物の怪の表を出す
    self.assertNotIn("<h3>航路</h3>", inland)
    self.assertEqual(inland.count("<tr data-f="), 30)
    self.assertIn("<h3>街道</h3>", tokai)  # 東海も開放した（#336）
    hokuriku = html[html.index('id="panel-hokuriku"') :]
    hokuriku = hokuriku[: hokuriku.index("</section>")]
    self.assertIn("まだ開放されていません", hokuriku)  # 開放していない地方も、その地方の物の怪の表を出す（#267）
    self.assertIn("<td>川獺</td>", hokuriku)
    self.assertEqual(
      hokuriku.count("<tr data-f="), 30
    )  # 陸の道の物の怪 30 体（海の 7 体は北海へ移し、空いた枠は #354 で埋めた。大物・主はまだいない）
    self.assertNotIn("<h3>街道</h3>", hokuriku)  # 通れる道がないので、街道の円グラフは出さない
    self.assertNotIn("江戸〜小田原（", south[south.index("<table") :])  # 物の怪の表には出る道と割合を出さない
    self.assertIn(
      '<tr data-f="plain"><td>送り犬</td><td class="num">1</td>'
      '<td><span class="tdot" style="background:var(--t-plain)"></span>草原</td>',
      south,
    )  # 名前の右に Lv と地形（街道の円グラフと同じ色の丸）
    head = html[: html.index('class="tabs"')]  # 地形の絞り込み（タブの上。表に出した物の怪の地形だけ）
    for t in ("plain", "mountain", "forest", "snow", "sea"):  # 海はまだ開放していない地方の物の怪
      self.assertIn(f'class="chip" data-f="{t}"', head)
    self.assertNotIn('data-f="wetland"', head)  # どの地方の道にもない地形の物の怪はいない（#267）
    self.assertIn('data-f="world" aria-pressed="false"><span class="habitat">大物</span>', head)
    self.assertIn('data-f="raid" aria-pressed="false"><span class="habitat">主</span>', head)
    self.assertIn(
      '<tr data-f="world"><td>雪女</td><td class="num">—</td><td><span class="habitat">大物</span></td>', south
    )
    self.assertIn(
      '<tr data-f="raid"><td>酒呑童子</td><td class="num">—</td><td><span class="habitat">主</span></td>', south
    )
    self.assertIn('<span class="f-label">生息地</span>', head)
    self.assertIn('id="f-none"', html)
    self.assertEqual(south.count('<div class="card board">'), 1)  # 大物・主も道の物の怪と同じ表（別の枠は作らない）
    self.assertNotIn('<h3 class="sub">', south)
    rows = south[south.index("<table") :]
    self.assertLess(rows.index("<td>送り犬</td>"), rows.index("<td>雪女</td>"))  # 道の物の怪 → 大物 → 主
    self.assertLess(rows.index("<td>雪女</td>"), rows.index("<td>酒呑童子</td>"))
    roads = south[: south.index("<table")]  # 物の怪の表の上に、この地方の街道と地形の割合
    self.assertIn("<h3>街道</h3>", roads)
    south_towns = {t for t, p in WORLD["places"].items() if p.get("area") == "bando"}
    roads_here = {
      frozenset(k) for k, i in WORLD["road_info"].items() if set(k) & south_towns and not i.get("sea")
    }  # 坂東の町につながる陸路（向きは 1 つ。航路は海域のタブ）
    self.assertEqual(roads.count('<div class="road">'), len(roads_here))
    self.assertIn("江戸〜小田原（2）", roads)  # 道の名前（行動回数）
    self.assertIn('<span class="tdot" style="background:var(--t-plain)"></span>草原 88%</li>', roads)
    self.assertIn('<span class="tdot" style="background:var(--t-snow)"></span>雪原 21%</li>', roads)
    self.assertLess(south.index("<td>送り犬</td>"), south.index("<td>鎧猪</td>"))  # Lv の順
    self.assertIn('<td class="icon"><span class="tag">群れ</span></td>', south)  # 性質は名前だけの枠の札
    self.assertNotIn("数が多く", south)  # 性質の説明は出さない
    self.assertIn('<th class="icon">属性</th><th>形</th><th class="num">HP</th>', html)
    dog = html[html.index("<td>送り犬</td>") :].split("</tr>")[0]  # 道の物の怪は形の名前（#453）
    self.assertIn("<td>息切れ</td>", dog)
    self.assertIn("<td></td>", html[html.index("<td>海坊主</td>") :].split("</tr>")[0])  # 大物・主には形がない
    # 能力は戦いの能力（性質の効果をかける前。#449）。見切り・気力の列もある
    self.assertIn(
      '<th class="num">速</th><th class="num">器</th><th class="num">見</th><th class="num">気</th><th class="num">EXP</th>',
      html,
    )
    monk = {k: W.half_up(v) for k, v in game.battle_monster(WORLD, WORLD["monsters"]["sea_monk"]).items()}
    row = html[html.index("<td>海坊主</td>") :].split("</tr>")[0]
    self.assertIn(f'<td class="num">{monk["max_hp"]}</td><td class="num">{monk["atk"]}</td>', row)
    for panel in html.split('id="panel-')[1:]:  # 地方・海域のどのタブにも、能力の決まり方の注を出す（#454）
      self.assertIn("1 体ずつ決めた能力の配分", panel)
    self.assertIn('<th>名前</th><th class="num">Lv</th><th>生息地</th><th class="icon">性質</th>', html)
    self.assertIn('<td class="icon"><span class="tag">氷属性</span></td>', south)  # 雪狼（武具と同じ枠の札）
    for name in ("雪女", "だいだらぼっち", "大天狗"):  # 大物（長野・甲府の討伐の依頼）も 1 度ずつ
      self.assertEqual(south.count(f"<td>{name}</td>"), 1)
    self.assertNotIn("属性の相性", html)  # 説明は手引きのページに
    self.assertIn('<a href="guide.html">手引き</a>', html)
    self.assertNotIn("性質の効果がかかる前", website.build_towns(WORLD))  # 物の怪の注記は町のページに出さない
    self.assertIn("性質の効果がかかる前", html)
    crown = html[html.index('id="panel-kinai"') :]
    self.assertIn("まだ開放されていません", crown[: crown.index("</section>")])
    self.assertEqual(html.count("<td>酒呑童子</td>"), 1)  # 主のいない地方・開放していない地方には出さない

  def test_guide_tells_sea_routes_use_their_sea(self):
    html = website.build_guide(WORLD)
    self.assertIn("航路では、両端の地方ではなく、その航路の海域（大海・北海・内海）の物の怪から出る", html)  # #347
    world = copy.deepcopy(WORLD)
    world["seas"] = {"pacific": {"id": "pacific", "name": "<海>"}}
    self.assertIn("海域（&lt;海&gt;）", website.build_guide(world))

  def test_guide_shows_skills_and_storage(self):
    html = website.build_guide(WORLD)
    self.assertIn("<h3>装備のスキル</h3>", html)
    self.assertIn("<h3>持てる数と蔵</h3>", html)
    self.assertIn("鎧通し", html)
    self.assertIn("会心のダメージの倍率 2.25 を 3 にする", html)  # しくみの value は値に置き換える
    self.assertIn("最大 HP の 5% 回復", html)  # HP の割合は %
    self.assertIn("スキルを付ける装備", html)  # 性格の表にスキルの行
    self.assertNotIn("スキルを付ける余裕", html)  # 余裕の倍率はなくした（#408）
    self.assertNotIn("装備より先に買う丸薬", html)
    self.assertIn("代金を払っても旅籠 1 泊分が残るときに付ける", html)
    self.assertIn("空いている追加枠か、流派の優先スキルでない追加枠のある装備", html)
    self.assertIn(
      website.html_star_icons("★★★★ は追加枠が 2 つあり、どちらも優先スキルになるまで付け直す"), html
    )  # #484
    # 性格は行の表（15 種類でも横に伸びない）、流派の表は部位ごとの優先スキル（#414）
    self.assertIn("<h3>もののふの性格</h3>", html)
    self.assertIn("<th>性格</th><th>身支度</th><th>依頼</th><th>余った行動</th><th>鍛冶</th>", html)
    for t in ("用心", "安全", "見極め", "数こなし"):  # 型の名前と中身の表（#423）
      self.assertIn(f"<td>{t}</td>", html)
    self.assertIn('<td><span class="nw">薬頼み</span></td>', html)  # 性格の表の型は折り返さない
    self.assertIn("選ぶ依頼の Lv は討伐だけで見る", html)
    # 依頼の型は、種類・Lv・★ の選び方（#427）
    self.assertIn("<th>型</th><th>選ぶ依頼の Lv（自分との差）</th><th>先に選ぶ種類</th><th>Lv</th><th>", html)
    self.assertIn("<td>安全</td><td>下限なし〜Lv +0</td><td>配達</td><td>自分に近いもの</td><td>少ないもの</td>", html)
    self.assertIn("<td>挑戦</td><td>下限なし〜Lv +3</td><td>討伐</td><td>高いもの</td><td>多いもの</td>", html)
    self.assertIn("先に主、次に大物の討伐を選び", html)
    self.assertIn("<td>朝の糶</td>", html)  # 依頼は毎朝の糶で決まる（#426）
    self.assertIn("次の朝の糶まで依頼を受けない", html)
    self.assertNotIn("早い者勝ち", html)
    self.assertNotIn("並べない（高札の上から）", html)
    self.assertIn("<th>型</th><th>旅籠に泊まる</th><th>丸薬を使う</th>", html)
    self.assertIn("その戦いで受けたいちばん大きな一撃以下まで HP が減ったら丸薬を使う", html)  # #433
    self.assertIn("<h3>もののふの流派</h3>", html)
    self.assertIn("<th>種類</th><th>流派</th><th>戦い方</th><th>優先スキル（武器）</th>", html)
    for p in WORLD["season"]["personalities"].values():
      self.assertIn(f'<td><span class="tag">{escape(p["name"])}</span></td>', html)  # 特性と同じ枠（#423）
    for st in WORLD["season"]["styles"].values():
      self.assertIn(f"{escape(st['name'])}<br><small>{escape(st['reading'])}</small>", html)
    self.assertNotIn("装備の選び方", html)  # 性格の装備の選び方はなくした（#499）
    self.assertNotIn("性格で重んじる", html)
    self.assertIn("が同じなら、特性の得意で選ぶ", html)
    self.assertIn("得意のない自在は、流派の優先スキル・追加スキルの数で選ぶ", html)
    self.assertNotIn("偏りを避ける", html)
    for name in ("残心", "身軽", "急所見", "狩人の守り"):  # 流派に合うスキル（#412）
      self.assertIn(name, html)
    self.assertIn(website.html_star_icons("★★ 200文"), html)
    items = website.build_items(WORLD)
    self.assertIn("鍛冶屋で追加スキルを付けられる", items)

  def test_hero_text_shows_skills_and_storage(self):
    state = game.new_state(WORLD, "h1")
    state["inventory"] = [{"id": "steel_sword", "skill": "pierce"}]
    state["storage"] = [{"id": "iron_sword", "skill": None}]
    text = view.build_text(WORLD, state)
    self.assertIn("業物の太刀〔攻撃 +1〕〔追加 鎧通し〕", text)  # ★★ は能力のスキル ＋ 追加スキル（#483）
    self.assertIn("── 蔵", text)

  def test_hero_displays_fixed_and_additional_skill(self):
    state = game.new_state(WORLD)
    state["inventory"] = [{"id": "cross_spear", "skill": "combo"}]
    self.assertIn("十文字槍〔固定 鎧通し〕〔追加 二の太刀〕", view.build_text(WORLD, state))

  def test_guide_page(self):
    html = website.build_guide(WORLD)
    self.assertIn('<a href="guide.html" class="on">手引き</a>', html)
    self.assertIn('<a href="monsters.html">物の怪</a><a href="guide.html" class="on">手引き</a>', html)  # 物の怪の次
    for t in WORLD["season"]["hero_traits"].values():  # もののふの特性
      self.assertIn(website.html_star_icons(f'<td><span class="tag">{t["name"]}</span></td><td>{t["text"]}</td>'), html)
    for t in WORLD["traits"].values():  # 物の怪の性質（説明はここだけに出す）
      self.assertIn(website.html_star_icons(f'<td><span class="tag">{t["name"]}</span></td><td>{t["text"]}</td>'), html)
    self.assertIn("相性（左が右に強い）: 炎→雷→氷→炎", html)
    # 道の物の怪の形（#453）。能力は標準の形と比べた倍率
    self.assertIn('<td><span class="tag">標準</span></td><td>癖のない物の怪</td><td>-</td>', html)
    self.assertIn("<td>体 ×2・攻 ×1.29・気 ×0.5</td>", html)  # 息切れ（#474 で攻撃を合わせ直した）
    self.assertIn("<td>攻 ×0.67・防 ×1.5</td>", html)  # 堅牢
    self.assertIn(
      '<td><span class="tag">雷属性</span></td><td>紫電鉄</td>', html
    )  # 属性・鉱石（強い・苦手は図で見せる）
    self.assertIn('aria-label="属性の三すくみ"', html)
    self.assertIn('<a class="pill" href="#g0">能力</a>', html)  # 上の移動ボタン
    self.assertIn('<div class="card" id="g0">', html)
    self.assertIn(f'<td class="num">{game.exp_need(WORLD, 1)}</td>', html)  # 次の Lv までの経験値
    self.assertIn("<th>固定スキル</th><th>追加スキル</th>", html)
    self.assertIn('<span class="tag">鎧通し</span>', html)  # スキルも札で囲む
    self.assertIn("ダメージが 2.25 倍になる", html)  # 会心の一撃（#438）
    self.assertIn("最大 HP の 50% ぶん回復", html)
    self.assertIn("<h3>依頼の進め方</h3>", html)
    self.assertIn("引き返さない。HP が減っても、依頼が終わるか力尽きるまで進む", html)
    self.assertIn("最大 HP は体力 × 10", html)
    self.assertIn("体は Lv1 で 26、Lv20 で 50", html)
    self.assertIn("<h3>物の怪の経験値とお金</h3>", html)
    # 珍しさごとの、能力のスキル・スキルの数（#483）
    item = html.split("<h3>武具の強さ</h3>")[1].split("</div></div>")[0]
    self.assertNotIn("点", item)  # 点数はもう使わない
    self.assertIn("能力のスキル（体力 +1 など。7 つの能力に 1 つずつ）は、どの部位にも付き", item)
    self.assertIn(
      website.html_star_icons("<tr><td>★</td><td>1（固定）</td><td>なし</td><td>0</td><td>0</td></tr>"), item
    )
    for rarity, stat, fixed, n, price in (
      ("★★", "1（固定）", 0, 1, 200),
      ("★★★", "0", 1, 1, 500),
      ("★★★★", "0", 1, 2, 1000),  # ★★★★ の追加スキルは 2 つ（#484）
    ):
      self.assertIn(
        website.html_star_icons(
          f"<tr><td>{rarity}</td><td>{stat}</td><td>付くことがある（武器・御守）</td>"
          f"<td>{fixed}</td><td>{n}（1 つ {price}文）</td></tr>"
        ),
        item,
      )
    self.assertIn("特性の倍率がかかる前の値。特性と装備で変わる", html)
    levels = html.split('<table class="levels">')[1].split("</table>")[0]  # Lv1〜20 の能力の表（#446）
    self.assertEqual(levels.count('<td class="num">Lv'), 20)
    row = lambda *v: "<tr>" + "".join(f'<td class="num">{x}</td>' for x in v) + "</tr>"  # noqa: E731
    self.assertIn(row("Lv1", 260, 26, 26, 26, 26, 26, 26, 26, game.exp_need(WORLD, 1)), levels)  # HP ＝ 体力 × 10
    self.assertIn(row("Lv20", 500, 50, 50, 50, 50, 50, 50, 50, "—"), levels)  # 最大 Lv は次の経験値なし
    self.assertIn(row("Lv10", 350, 35, 35, 35, 35, 35, 35, 35, 316), levels)  # 次の Lv まで 10×10^1.5
    for lv, vit in enumerate(
      WORLD["season"]["growth"]["vit"], 1
    ):  # 伸びの表は整数で、どの Lv も HP ＝ 体力 × 10（#479）
      self.assertIn(f'<tr><td class="num">Lv{lv}</td><td class="num">{vit * 10}</td><td class="num">{vit}</td>', levels)
    # 物の怪の経験値とお金（#455）
    self.assertIn("0.4444 ×（Lv ＋ 性質の Lv 換算 ＋ 3.3）の 1.74 乗（四捨五入）", html)
    self.assertIn(
      "先手 +0.1・毒 +1.3・群れ +0.5・凶暴 +0.4・硬い +0.6・手負い +1.1・再生 +0.8・幻 +0.9・金縛り +0.4・精気吸い +0.8。",
      html,
    )
    self.assertIn("大物は 3,126、主は 5,988", html)
    # 物の怪の性質のしくみ（logic の value を値にする。#362）
    self.assertIn("<th>しくみ</th>", html)
    self.assertIn("攻撃 × 1.5</td>", html)  # 手負い
    self.assertIn("戦いのはじめの HP の 1.5% 回復する", html)  # 再生（小数の % も出す）
    self.assertIn("1 回ごとに 25% の確率で外れる", html)  # 幻
    self.assertIn("攻撃 × 1.3・防御 × 0.8", html)  # 凶暴（前からある性質にも書く）
    # 系統の列はない（#366）。盗みのしくみは、データから作る（#364）
    self.assertIn("<th>性質</th><th>効果</th><th>しくみ</th>", html)
    self.assertIn("<th>スキル</th><th>効果</th><th>しくみ</th>", html)
    self.assertNotIn("<th>系統</th>", html)
    self.assertIn("倒したあと、40% の確率で銭を 5〜20 文盗んで逃げる。倒したときの銭は 1.5 倍", html)
    self.assertIn("性質「盗み」で銭を盗まれる確率を 0% にする", html)  # 盗みよけに数を書き写さない
    rate = WORLD["traits"]["thief"]["gold_rate"]
    self.assertIn(f"経験値 × 0.75（盗みの物の怪はさらに × {rate:g}）。最後に四捨五入", html)
    self.assertIn("攻は Lv1 で 26、Lv20 で 50・防は Lv1 で 26", html)  # 能力ごとの値

  def test_guide_page_follows_the_data(self):
    world = copy.deepcopy(WORLD)
    world["season"]["growth"]["def"][-1] = 70  # 防御だけ Lv20 の値を変える
    world["elements"]["ice"]["strong"] = "thunder"  # 雷に強い属性が 2 つ、炎に強い属性はなし
    html = website.build_guide(world)
    self.assertIn("防は Lv1 で 26、Lv20 で 70", html)
    self.assertIn("攻は Lv1 で 26、Lv20 で 50", html)
    self.assertNotIn('aria-label="属性の三すくみ"', html)  # 輪になっていなければ、三すくみの図は出さない
    world["season"]["combat"]["monsters"]["elite"]["level_offset"] = 3  # 大物の依頼の Lv の差（#502）
    self.assertIn("依頼の Lv は、物の怪のレベル ＋ 3（戦いでの能力", website.build_guide(world))
    self.assertIn("依頼の Lv は、物の怪のレベル ＋ 2（受け始める Lv は性格で変わる）", html)

  def test_boss_without_an_area_is_in_the_other_group(self):
    world = copy.deepcopy(WORLD)
    world["places"]["fuji"].pop("area")
    for t in world["towns"]:  # 開放した町も地方なし（その他のまとまり）
      world["places"][t].pop("area")
    html = website.build_monsters(world)
    other = html[html.index(f'id="panel-{website.OTHER_AREA}"') :]
    self.assertIn("<td>酒呑童子</td>", other[: other.index("</section>")])

  def test_guide_separates_chest_rates_from_chest_contents(self):
    """手引きは、1 行動で宝箱が出る確率と、宝箱の中身の割合を別の表に出す（#405）。"""
    html = website.build_guide(WORLD)
    self.assertIn("<th>行動</th><th>戦い</th><th>強い物の怪</th><th>宝箱</th><th>何もなし</th>", html)
    self.assertIn("<td>散策1行動</td><td>40%</td><td>5%</td><td>35%</td><td>20%</td>", html)
    self.assertIn("<td>移動1行動</td><td>40%</td><td>—</td><td>10%</td><td>50%</td>", html)
    self.assertIn(website.html_star_icons("<th>宝箱の中身</th><th>★武具</th><th>★★武具</th><th>原石1個</th>"), html)
    self.assertIn("<td>散策の宝箱</td><td>40%</td><td>20%</td><td>0%</td><td>20%</td><td>20%</td>", html)
    self.assertIn("<td>移動の宝箱</td><td>30%</td><td>10%</td><td>0%</td><td>30%</td><td>30%</td>", html)
    self.assertIn("戦いでは武具・原石は出ない（経験値とお金だけ）", html)
    self.assertIn(
      "<td>1</td><td>依頼の物の怪の性質に効く対策スキル（固定・追加）がある（依頼を受けているときだけ）</td>", html
    )
    self.assertIn(f"部位ごとに蔵に置けるのは {WORLD['season']['storage_cap']} つまで", html)
    self.assertIn(website.html_star_icons("<th>通常依頼の達成報告1回</th><th>★★武具</th></tr>"), html)
    self.assertIn(website.html_star_icons("<td>★★</td><td>10%</td></tr>"), html)

  def test_guide_shows_loot_when_chests_or_rares_are_disabled(self):
    world = copy.deepcopy(WORLD)
    for key in ("stroll_events", "road_events"):
      world["season"][key].pop("treasure")
    html = website.build_guide(world)
    self.assertIn("<td>散策1行動</td><td>61.5385%</td><td>7.6923%</td><td>0%</td><td>30.7692%</td>", html)
    self.assertIn("<td>移動1行動</td><td>44.4444%</td><td>—</td><td>0%</td><td>55.5556%</td>", html)

    world = copy.deepcopy(WORLD)
    world["season"]["rare_drops"] = False
    html = website.build_guide(world)
    self.assertIn(website.html_star_icons("今は★★以上の武具の配布を止めています"), html)
    # ★★ の分はお金になる（★ は出る）
    self.assertIn("<td>散策の宝箱</td><td>40%</td><td>0%</td><td>0%</td><td>20%</td><td>40%</td>", html)
    self.assertIn("<td>移動の宝箱</td><td>30%</td><td>0%</td><td>0%</td><td>30%</td><td>40%</td>", html)
    self.assertIn(website.html_star_icons("<td>★★★</td><td>0%</td></tr>"), html)
    self.assertIn("<td>大物</td><td>原石 1 個</td></tr>", html)  # 配布を止めると、原石だけ（#491）
    self.assertIn("<td>主</td><td>原石 5 個</td></tr>", html)
    self.assertIn("<p>原石の地方は依頼元の町で決まる。</p>", html)

  def test_guide_page_season_and_elements(self):
    html = website.build_guide(WORLD)
    self.assertIn("<h3>シーズン</h3>", html)
    self.assertIn(f"シーズンは {WORLD['season']['months']} か月ごと", html)
    # 属性と相性の表は、鉱石を world/ から引く
    self.assertIn('<td><span class="tag">炎属性</span></td><td>熾焔鋼</td>', html)
    self.assertIn('<td><span class="tag">氷属性</span></td><td>霧氷石</td>', html)
    for word in ("星の巡り", "竜の部位", "三つの徳", "ストーリー"):  # 物語はいったん外した（#249）
      self.assertNotIn(word, html)

  def test_guide_follows_the_elements(self):
    world = copy.deepcopy(WORLD)
    world["elements"]["flame"]["ore"] = "<b>火鋼</b>"
    world["season"]["months"] = 4
    html = website.build_guide(world)
    self.assertIn("<td>&lt;b&gt;火鋼&lt;/b&gt;</td>", html)
    self.assertIn("シーズンは 4 か月ごと", html)
    world["elements"].pop("ice")  # 氷属性のない世界でも、残りの行だけ出る
    html = website.build_guide(world)
    self.assertNotIn('<td><span class="tag">氷属性</span></td><td>霧氷石</td>', html)
    self.assertIn('<td><span class="tag">炎属性</span></td><td>&lt;b&gt;火鋼&lt;/b&gt;</td>', html)

  def test_guide_page_without_deliveries(self):
    world = copy.deepcopy(WORLD)
    world["deliveries"] = None  # 配達の設定がない世界でも落ちない（危ない配達の行は出さない）
    html = website.build_guide(world)
    self.assertNotIn("危ない配達", html)
    self.assertIn("危ない配達", website.build_guide(WORLD))
    self.assertIn("（危なさ 1 は +2・危なさ 2 は +4）。危なさ 2 は Lv5 から受ける", website.build_guide(WORLD))  # #504

  def test_guide_page_without_elements(self):
    world = copy.deepcopy(WORLD)
    world["elements"] = {}
    html = website.build_guide(world)  # 属性がなくても落ちない
    self.assertNotIn("属性と相性", html)

  def test_monster_page_chips_follow_the_rows(self):
    world = copy.deepcopy(WORLD)
    for qs in world["town_quests"].values():  # 大物の依頼がなければ、大物のボタンは出さない
      qs[:] = [q for q in qs if not world["monsters"].get(q.get("monster"), {}).get("elite")]
    html = website.build_monsters(world)
    self.assertNotIn('data-f="world"', html)
    self.assertIn('data-f="raid"', html)
    self.assertEqual(website.share_text(0.003), "1%未満")  # ごく少ない地形も 0% にしない
    self.assertEqual(website.share_text(0.126), "13%")

  def test_pie_and_terrain_shares(self):
    shares = website.terrain_shares(WORLD["monsters"], WORLD["road_info"][("nagano", "kofu")]["monsters"])
    self.assertAlmostEqual(sum(x for _, x in shares), 1.0)
    self.assertEqual([t for t, _ in shares], ["forest", "mountain", "snow", "plain"])  # 多い順
    svg = website.pie_svg(shares)
    self.assertEqual(svg.count("<path"), 4)
    self.assertIn("<title>森 39%</title>", svg)
    one = website.pie_svg([("plain", 1.0)])  # 1 つだけなら円
    self.assertIn("<circle", one)
    self.assertNotIn("<path", one)

  def test_opened_area_without_matching_foes_is_still_open(self):
    world = copy.deepcopy(WORLD)
    for info in world["road_info"].values():
      info["monsters"] = []  # 開放した道に、坂東の物の怪がひとりも住んでいなくても
    html = website.build_monsters(world)
    bando = html[html.index('id="panel-bando"') :]
    bando = bando[: bando.index("</section>")]
    self.assertNotIn("まだ開放されていません", bando)  # 開放した町のある地方は、開放した地方として出す
    self.assertIn("<td>雪女</td>", bando)  # 町の討伐で狙う大物も出す

  def test_monsters_page_edge_cases(self):
    world = copy.deepcopy(WORLD)
    world["areas"] = {}  # 地方がなくても、その他のまとまりに物の怪を出す
    html = website.build_monsters(world)
    other = html[html.index('id="panel-_other"') :]
    other = other[: other.index("</section>")]
    self.assertNotIn("<td>蛸入道</td>", other)  # 航路につながる町が地方になくても、海域の物の怪は海域のタブだけ（#347）
    self.assertIn("<td>蛸入道</td>", html[html.index('id="panel-pacific"') :])
    world["seas"] = {}  # 海域もない（開いた航路のない海域は「まだ開放されていません」と出すので外す）
    self.assertNotIn("まだ開放されていません", website.build_monsters(world))
    world = copy.deepcopy(WORLD)
    world["seas"] = {}
    self.assertNotIn("海域（", website.build_guide(world))  # 海域がなければ、手引きに航路の海域の文を出さない
    world = copy.deepcopy(WORLD)
    for key in (("edo", "odawara"), ("odawara", "edo")):
      world["road_info"][key]["monsters"] = [("wild_dog", 1.0), ("wild_dog", 1.0)]  # 同じ物の怪が 2 度出ても 1 行
    for key in [k for k in world["road_info"] if k not in (("edo", "odawara"), ("odawara", "edo"))]:
      del world["road_info"][key]
    html = website.build_monsters(world)
    self.assertEqual(html.count("<td>送り犬</td>"), 1)

  def test_guild_before_anyone_played(self):
    html = website.build_guild(WORLD, [], DAY, game.new_guild())
    self.assertIn('<span class="open">受付中</span>', html)
    self.assertNotIn("引受済</span>", html)
    for p in (WORLD["places"][t] for t in WORLD["towns"]):
      self.assertIn(p["name"], html)

  def test_guild_shows_each_boss_and_its_area(self):
    """高札の上に、主ごとに、目覚めているか、その地方の大物を討った数を出す（#345）。"""
    need = WORLD["season"]["party"]["boss_after_elites"]
    guild = game.new_guild()
    game.refresh_guild(WORLD, guild, DAY, 1)
    guild.update(elite_kills={"tokai": 4}, awake=["den_lord"])
    html = website.build_guild(WORLD, [], DAY, guild)
    self.assertIn("富士山の酒呑童子: 目覚めている（甲府に主の依頼が出る）", html)
    self.assertIn(f"秋葉山の秋葉三尺坊: 東海の大物を討った数 4/{need} 体", html)
    guild = game.new_guild()
    game.refresh_guild(WORLD, guild, DAY, 1)
    guild["elite_kills"] = 3  # #345 より前の形（坂東の数として読む）
    html = website.build_guild(WORLD, [], DAY, guild)
    self.assertIn(f"富士山の酒呑童子: 坂東の大物を討った数 3/{need} 体", html)
    self.assertIn(f"秋葉山の秋葉三尺坊: 東海の大物を討った数 0/{need} 体", html)
    self.assertEqual(guild["elite_kills"], 3)  # サイトの書き出しは高札を変えない

  def test_names_are_escaped(self):
    hero = {"id": "h1", "name": "<b>&悪</b>"}
    state = game.new_state(WORLD, "h1", hero["name"])
    for html in (
      website.build_ranking(WORLD, [(hero, state)], DAY),
      website.build_hero(WORLD, hero, state),
    ):
      self.assertNotIn("<b>&悪", html)
      self.assertIn("&lt;b&gt;&amp;悪", html)

  def test_hero_text_is_not_shortened(self):
    world = copy.deepcopy(WORLD)
    for item in world["items"].values():  # 名前を長くして、装備の行を長くする
      item["name"] *= 3
    hero = {"id": "h1", "name": "もののふ"}
    state = game.new_state(world, "h1", "もののふ")
    state["inventory"] = {"iron_sword": 1, "iron_helm": 1, "iron_shield": 1, "lifeblood_charm": 1}
    gear = "装備: " + view.gear_text(world, state)
    self.assertIn(gear, view.build_text(world, state))  # 毎日の実行のログでも詰めない
    html = website.build_hero(world, hero, state)
    for iid in game.equipment(world, state).values():  # もののふのページでも、武具の名前を詰めない
      if iid:
        self.assertIn(website.star_icons(escape(view.item_label(world, iid))), html)

  def test_hero_page_sections(self):
    """もののふのページは、ログと同じ情報をカードで出す。ID は出さない（#378）。"""
    entries, _, _ = party(1, 3)
    hero, state = {**entries[0][0], "title": "大槌の"}, entries[0][1]
    state["stones"] = {"bando": 2}
    state["shards"] = {"bando": 3}
    state["renown"] = {"edo": 2, "odawara": 5}
    state["inventory"] = [{"id": "steel_sword", "skill": None}]
    html = website.build_hero(WORLD, hero, state)
    self.assertIn('<div class="hp-sub">大槌の</div><h2 class="hp-name">もののふ1</h2>', html)
    self.assertNotIn("（h1）", html)
    for title in (
      "今日の出来事",
      "受けている依頼",
      "能力",
      "装備",
      "今シーズンの成績",
      "持ち物",
      "蔵",
      "原石",
      "人望",
      "冒険の記録",
    ):
      self.assertIn(f"<h3>{title}", html)
    trait, pers = game.hero_trait(WORLD, state), game.personality(WORLD, state)
    self.assertIn(
      website.html_star_icons(escape(trait["text"])), html
    )  # 特性・性格の説明は文章でも出す（スマートフォンでも読める）
    self.assertIn(website.html_star_icons(escape(pers["text"])), html)
    style = game.style(WORLD, state)  # 流派も出す（#414）
    self.assertIn(f'<span class="hp-chip">流派: {escape(style["name"])}</span>', html)
    self.assertIn(f"流派「{escape(style['name'])}」: {website.html_star_icons(escape(style['text']))}", html)
    per = WORLD["season"]["shards"]["per_stone"]
    self.assertIn(f"{escape(game.stone_name(WORLD, 'bando'))}: 2個（かけら 3/{per}）", html)  # #401
    self.assertIn(
      '<span class="hp-chip">小田原: 5</span><span class="hp-chip">江戸: 2</span>', html
    )  # 人望の多い順（#404）
    label = website.star_icons(escape(view.item_label(WORLD, "steel_sword")))
    self.assertIn(f'<span class="hp-chip hp-r2">{label}', html)  # ★★ の色
    for event in state["last"]["events"]:  # 今日の出来事は全部出す
      self.assertIn(f"<li>{website.star_icons(escape(event))}</li>", html)
    self.assertNotIn("<h3>歴代のシーズン", html)  # 終えたシーズンがなければ出さない

  def test_hero_page_gear_and_header(self):
    """装備のスキルの札を出す。装備で上がった能力は、基本との差を出す。立ち絵がなければ見出しを 1 列にする（#378 のレビュー）。"""
    entries, _, _ = party(1, 1)
    hero, state = entries[0]
    noted = next(
      {"id": iid, "skills": [sk] if sk else []}
      for iid in sorted(WORLD["items"])
      for sk in (None, *sorted(WORLD.get("skills") or {}))
      if game.equipment_skill_note(WORLD, {"id": iid, "skills": [sk] if sk else []})
    )
    slot = WORLD["items"][noted["id"]]["slot"]  # 〔素早さ +1〕の品（noted とは別の部位）
    fast = next(
      iid for iid, it in sorted(WORLD["items"].items()) if it.get("fixed_skill") == "stat_spd" and it["slot"] != slot
    )
    state["inventory"] = [noted, {"id": fast, "skills": []}]
    worn = game.worn(WORLD, state)
    html = website.build_hero(WORLD, hero, state)
    for x in worn.values():
      if x:
        label = view.item_label(WORLD, x["id"]) + game.equipment_skill_note(WORLD, x)
        self.assertIn(website.star_icons(escape(label)), html)
    self.assertEqual(worn[WORLD["items"][noted["id"]]["slot"]], noted)  # どちらも、その部位にはこれしか持っていない
    self.assertEqual(worn[WORLD["items"][fast]["slot"]]["id"], fast)
    self.assertIn(escape(game.equipment_skill_note(WORLD, noted)), html)
    st, base = (s["spd"] for s in game.shown_stats(WORLD, state))
    self.assertGreater(st, base)
    self.assertIn(f'<div class="d up">基本 {base} {st - base:+d}</div>', html)
    self.assertIn('<div class="hp-head no-por">', html)  # 名簿に立ち絵がない
    self.assertIn(
      '<div class="hp-head"><a class="por por-l"',
      website.build_hero(WORLD, {**hero, "portrait": "male-01-matsu"}, state),
    )

  def test_star_icons(self):
    """★ の並びを星のアイコンにする。色は依頼も武具も ★ の数で決まる（#380・#391）。"""
    star = website.STAR_SVG
    self.assertEqual(
      website.star_icons("★★ 砂狐の討伐"),
      f'<span class="stars hp-r2" role="img" aria-label="★★">{star * 2}</span> 砂狐の討伐',
    )
    self.assertEqual(
      website.star_icons("宝箱で★★★業物を見つけた"),
      f'宝箱で<span class="stars hp-r3" role="img" aria-label="★★★">{star * 3}</span>業物を見つけた',
    )
    self.assertIn('class="stars hp-r4"', website.star_icons("★★★★★"))  # 5 つ以上も ★★★★ の色
    self.assertEqual(website.star_icons("星はない"), "星はない")
    # タグ・属性・script・style・svg の中は変えない
    html = '<p title="★">★の多い<b>★★</b></p><script>"★"</script><style>/*★*/</style><svg><text>★</text></svg>'
    self.assertEqual(
      website.html_star_icons(html),
      f'<p title="★">{website.star_icons("★")}の多い<b>{website.star_icons("★★")}</b></p>'
      '<script>"★"</script><style>/*★*/</style><svg><text>★</text></svg>',
    )
    # コメントと、自己終了の svg のあとの本文
    self.assertEqual(website.html_star_icons("<!-- a>★ --><svg/>★"), f"<!-- a>★ --><svg/>{website.star_icons('★')}")

  def test_every_page_shows_stars_as_icons(self):
    """どのページも、本文に文字の ★ を残さない（アイコンの aria-label を除く。#391）。"""
    entries, guild, today = party(3, 3)
    entries[0][1]["inventory"] = [{"id": "steel_sword", "skill": None}]
    website.write_site(WORLD, entries, today, guild, self.out)
    for path in sorted(self.out.rglob("*.html")):
      main = path.read_text().split("<main", 1)[-1]
      main = re.sub(r'aria-label="★+"', "", main)
      main = re.sub(r"<script.*?</script>", "", main, flags=re.S)
      self.assertNotIn("★", main, path.name)
    self.assertIn('class="stars hp-r2"', (self.out / "items.html").read_text())

  def test_hero_pips(self):
    """丸薬は keep 個、溜めた行動力は上限までを枠にして、持っている数だけ色付きで並べる（#380）。"""
    entries, _, _ = party(1, 1)
    hero, state = entries[0]
    keep, top = WORLD["season"]["potion"]["keep"], game.stored_max(WORLD)
    for potions, stored in ((0, 0), (1, 2), (keep + 2, top)):
      state["hero"]["potions"], state["hero"]["stored"] = potions, stored
      facts = website.build_hero(WORLD, hero, state).split('<div class="hp-facts">')[1].split("</div>")[0]
      pills, glasses = facts.split('<span title="溜めた行動力')
      self.assertEqual(pills.count("<i>💊</i>"), potions)
      self.assertEqual(pills.count('<i class="off">💊</i>'), max(0, keep - potions))
      self.assertIn(f"<b>{potions}</b>", pills)
      self.assertEqual(glasses.count("<i>⏳</i>"), stored)
      self.assertEqual(glasses.count('<i class="off">⏳</i>'), top - stored)
      self.assertIn(f"<b>{stored}</b>/{top}", glasses)

  def test_season_zero_is_shown_as_season_zero(self):
    """試しのシーズン 0 は「シーズン0」と出し、「旅立ち前」と混ぜない（#383）。"""
    world = copy.deepcopy(WORLD)
    world["season"]["start"] = None
    hero = {"id": "h1", "name": "もののふ"}
    state = game.new_state(world, "h1", "もののふ")
    self.assertIn("旅立ち前", website.build_hero(world, hero, state))  # まだ進めていない
    game.advance(world, state, DAY, 0)
    self.assertEqual(state["season"], 0)
    page = website.build_hero(world, hero, state)
    self.assertIn('<span class="hp-chip">シーズン0 1日目</span>', page)
    self.assertNotIn("旅立ち前", page)
    self.assertIn("S0", view.build_text(world, state))
    ranking = website.build_ranking(world, [(hero, state)], DAY)
    self.assertIn("<h2>シーズン0</h2>", ranking)  # シーズン 1 の始まりが決まるまでは、期間を出さない（#394）
    self.assertNotIn("今日の出来事", ranking)
    self.assertIn("今は試しのシーズン 0。シーズン 1 の始まりは未定", website.build_guide(world))
    # start を決めると、その前の日までがシーズン 0
    day0 = DAY - timedelta(days=1)
    self.assertIn(f"<h2>シーズン0（{day0}まで）</h2>", website.build_ranking(WORLD, [(hero, state)], day0))
    self.assertIn(f"{DAY} より前は試しのシーズン 0", website.build_guide(WORLD))
    # 記録の区切りも「シーズン0」
    state["seasons"] = [{"season": 0, "days": 1, "level": 1, **game.new_season_stats(), "ended_on": DAY.isoformat()}]
    state["journal"].insert(0, {"date": (DAY + timedelta(days=1)).isoformat(), "actions": 0, "text": "x"})
    state["season"] = 1
    page = website.build_hero(WORLD, hero, state)
    self.assertIn('<li class="sep">ここからシーズン0</li>', page)
    self.assertIn("<td>シーズン0</td>", page)

  def test_hero_journal_folds_and_marks_seasons(self):
    """冒険の記録は直近 7 日を開き、それより前は「もっと見る」で開く。シーズンが変わった日に区切りを入れる（#378）。"""
    entries, _, _ = party(1, 10)
    hero, state = entries[0]
    days = [j["date"] for j in state["journal"]]  # 新しい順
    self.assertEqual(len(days), 10)
    html = website.build_hero(WORLD, hero, state)
    self.assertIn("もっと見る（3 日分）", html)
    head, more = html.split('<details class="hp-more">')
    self.assertEqual(sum(head.count(f'<div class="d">{d}<br>') for d in days), website.JOURNAL_OPEN_DAYS)
    self.assertEqual(sum(more.count(f'<div class="d">{d}<br>') for d in days), 10 - website.JOURNAL_OPEN_DAYS)
    self.assertNotIn('class="sep"', html)  # 同じシーズンだけなら区切りはない
    # 古い方の 5 日をシーズン 1、新しい方の 5 日をシーズン 2 にする
    state = {**state, "season": 2}
    state["seasons"] = [{"season": 1, "days": 5, "level": 3, **game.new_season_stats(), "ended_on": days[5]}]
    html = website.build_hero(WORLD, hero, state)
    self.assertEqual(html.count('<li class="sep">'), 1)
    self.assertIn(f'<li class="sep">ここからシーズン1</li><li><div class="d">{days[5]}<br>', html)
    self.assertIn("<h3>歴代のシーズン", html)
    self.assertEqual(website.journal_season(state, days[0]), 2)
    self.assertEqual(website.journal_season(state, days[5]), 1)
    # 記録がなければ、そう出す
    self.assertIn("まだない", website.build_hero(WORLD, hero, {**state, "journal": []}))

  def test_redirect_preserves_paths_query_and_fragment(self):
    files = website.write_site(WORLD, [], DAY, {}, self.out)
    website.redirect_pages(files, self.out, "https://example.pages.dev/")
    self.assertFalse((self.out / "img").exists())  # 案内のページでは絵を使わない
    guide = (self.out / "guide.html").read_text()
    self.assertIn('href="https://example.pages.dev/guide.html"', guide)
    self.assertIn('location.replace("https://example.pages.dev/guide.html" + location.search + location.hash)', guide)


class ImportsTest(unittest.TestCase):
  def test_website_does_not_depend_on_rpg(self):
    """サイトの書き出しは、毎日の実行（rpg.py）を読み込まない（表示は view.py、状態は store.py）。"""
    tree = ast.parse(Path(website.__file__).read_text(encoding="utf-8"))
    imported = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    imported |= {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
    self.assertNotIn("rpg", imported)


class MapTitleTest(unittest.TestCase):
  def test_places_have_titles(self):
    root = ET.fromstring(mapsvg.render(WORLD, []))
    ns = "{http://www.w3.org/2000/svg}"
    for g in root.iter(f"{ns}g"):
      if (g.get("id") or "").startswith("place-"):
        self.assertTrue(g.find(f"{ns}title").text)

  def test_no_links_without_links(self):
    town = WORLD["starts"][0]
    state = game.new_state(WORLD, "h1", "もののふ")
    state["place"] = town
    self.assertNotIn("<a ", mapsvg.render(WORLD, [({"id": "h1", "name": "もののふ"}, state)]))


if __name__ == "__main__":
  unittest.main()
