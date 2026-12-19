"""Render a self-contained comparison report. Usage: report.py input.json out.html"""

import argparse
from collections import Counter
import json
from html import escape
from pathlib import Path

from blind import extract, HUMAN, LEGACY, field, PRIMARY, evidence, reading_choice


RELATIONS = {
    "parallel": "同义对照",
    "style": "仅文体参照",
    "none": "缺参照",
}

CSS = """
* { box-sizing: border-box }
body { margin: auto; max-width: 1440px; padding: 3rem 4%; color: #202d39;
       font: 16px/1.75 system-ui, "Microsoft YaHei", sans-serif; overflow-wrap: anywhere }
h1,h2,h3,p { margin: 0 }
h1 { font-size: 1.85em; line-height: 1.4 }
h2 { font-size: 1.3em; margin: 2em 0 .8em }
h3 { font-size: 1em; display: flex; gap: .75em; flex-wrap: wrap; align-items: baseline }
nav { display: flex; flex-wrap: wrap; gap: 1.5em; margin-block: 1em; font-size: .92em }
a,b { color: #12675f }
a { text-underline-offset: .3em }
article { border-top: 1px solid #a9b9c1; padding: 1em 0 1.8em }
small { font-size: .86em; font-weight: 500; color: #526371 }
h3 small { margin-left: auto }
.columns { display: grid; grid-template-columns: repeat(3,minmax(0,1fr)); margin-block: 1em }
.columns div { padding-inline: 1.25em; border-left: 1px solid #dae1e5 }
.columns div:first-child { padding-left: 0; border: 0 }
.columns div:last-child { padding-right: 0 }
.columns b { display: block; margin-bottom: .4em; font-size: .88em; color: #526371 }
.columns div:last-child b { color: #12675f }
p,small { white-space: pre-wrap }
.prose { font-family: Georgia, "Songti SC", SimSun, serif; font-size: 1.09em; line-height: 1.85 }
aside { padding: .8em 1em; border-left: 3px solid #43847f; background: #f1f7f6; font-size: .93em }
aside p + p, article > p, .columns small { display: block; margin-top: .55em }
.reading { margin: auto; max-width: 48rem }
.reading > p { user-select: all }
details { padding: .6em .9em; border-bottom: 1px solid #d7e4e1; margin-top:.7em }
summary { cursor:pointer; font-weight:600; color:#14504b }
details p { margin-top:.5em }
.no-ref { grid-template-columns: repeat(2,minmax(0,1fr)) }
.old { background:#f7f3ec }
@media screen and (max-width: 850px) {
  body { padding: 1.5rem 5% }
  .columns { display: block }
  .columns div { border: 0; padding: 0; margin-top: 1em }
}
@media print {
  @page { size: A4 landscape; margin: 14mm }
  body { padding: 0; font-size: 10pt; max-width: none }
  nav { display: none }
  h2,h3 { break-after: avoid }
  article,aside { break-inside: avoid }
  .reading { max-width: 42em }
  #final { break-before: page }
}
"""


def note(label, value):
    return f"<p><b>{escape(label)}</b>　{escape(value)}</p>" if value else ""


def ballot(v):
    side = field(v, "candidate_side")
    if side not in ("A", "B"):
        raise ValueError("候选侧须为 A 或 B")
    other = "B" if side == "A" else "A"
    question = v.get("question", LEGACY)
    if question not in (HUMAN, LEGACY):
        raise ValueError("未知评审问题")
    current = question == HUMAN
    vote = {side: "本稿更像人写的", other: "参照更像人写的", "?": "难分", "X": "不可比"}
    if not current:
        vote.update({side: "选中待改稿", other: "选中参照"})
    pick = v.get("pick")
    if v.get("schema", 1) >= 3 and (not current or pick not in ("A", "B")):
        raise ValueError("每张新票必须选 A 或 B，并且题意必须是更像人写的")
    if pick is None and not current:
        pick = next((s for s, label in vote.items() if label == v["vote"]), None)
    if pick not in vote or vote[pick] != v["vote"]:
        raise ValueError("问题、原始投票与解盲结果不符")
    names = {side: "本稿", other: "参照"}
    label = vote[pick]
    if pick in names:
        label = pick + "（" + names[pick] + "）" + ("更像人写的" if current else "更像 AI")
    stage = str(v.get("round", "本次复核" if current else "旧题留档"))
    if current:
        field(v, "imp")
        field(v, "pred")
    legacy_keys = ("imp", "pred")
    if v.get("schema", 1) >= 5:
        notes = evidence(v, "导出评语 ")
        analysis = ["<h4>十项主要判断</h4>"]
        criteria = PRIMARY if v["schema"] == 6 else dict(PRIMARY, readability="易读性")
        for i, (k, title) in enumerate(criteria.items(), 1):
            if k == "readability" and v["schema"] == 6:
                title += "（最高权重）"
            analysis.append(note(f"{i}. {title}", notes[k]))
        if v["schema"] == 6:
            fluency = reading_choice(v, side, "导出评语 ")
            if v.get("reading") != fluency["reading"]:
                raise ValueError("易读性选择与左右映射不符")
            analysis.append(note("读起来更顺", fluency["read_pick"] + " · " + fluency["reading"]))
            analysis.append(note("对最终选择的影响", fluency["transfer"]))
    elif v.get("schema") == 4:
        notes = evidence(v, "导出评语 ", schema=4)
        analysis = ["<h4>旧版主要判断</h4>"]
        analysis.extend(note(f"{i}. {title}", notes[k]) for i, (k, title) in enumerate(PRIMARY.items(), 1)
                        if k not in legacy_keys and k != "readability")
        analysis.append("<h4>补充观察</h4>")
        analysis.extend(note(PRIMARY[k], notes[k]) for k in legacy_keys)
    else:
        analysis = [note(PRIMARY[k], v.get(k)) for k in legacy_keys]
    details = [
        note("评审问题", question),
        note("当轮本稿", v.get("text")),
        note("当轮参照", v.get("ref")),
        note("参照出处", v.get("source")),
        note("当轮参照差异", v.get("difference")),
        *analysis,
        note("综合判断依据", field(v, "reason")),
        note(side + " · 本稿", field(v, "candidate_note")),
        note(other + " · 参照", field(v, "reference_note")),
    ]
    title = f"{stage} · 评审 {v['reviewer']}　{label}　A 为{names['A']}，B 为{names['B']}"
    return (f'<details class="{"new" if current else "old"}"><summary>{escape(title)}</summary>'
            + "".join(details) + "</details>")


def show_reviews(rows):
    groups = {}
    for v in rows:
        if v.get("schema", 1) >= 3:
            groups.setdefault((v["schema"], v.get("round", "独立复核")), []).append(v)
    lines = []
    for (schema, stage), group in groups.items():
        ids = {v["reviewer"] for v in group}
        label = stage if schema == 6 else "旧版 · " + stage
        if schema >= 4:
            if any(type(v.get("confirm")) is not bool for v in group) or len({v["confirm"] for v in group}) != 1:
                raise ValueError("请按制包时的阶段分别导出初评和终审")
            diagnostic = not group[0]["confirm"]
            if diagnostic and (len(group) != 1 or ids != {1}):
                raise ValueError("每轮诊断应有一位评审，请分开记录各轮")
        else:
            diagnostic = stage != "独立复核"
        if len(group) == 1 and ids == {1} and diagnostic:
            lines.append(note(label, group[0]["vote"]))
            continue
        if len(group) != 3 or ids != {1, 2, 3}:
            raise ValueError("每轮终审须有三位评审的完整答复")
        if len({v["candidate_side"] for v in group if v["reviewer"] in (1, 2)}) != 2:
            raise ValueError("前两票必须互换左右位置")
        winner, count = Counter(v["vote"] for v in group).most_common(1)[0]
        if schema == 6:
            readable, n = Counter(v["reading"] for v in group).most_common(1)[0]
            lines.append(note(label + " · 阅读", f"{readable}　{n}∶{3-n}"))
        lines.append(note(label, f"{winner}　{count}∶{3-count}"))
    return "".join(lines) + "".join(ballot(v) for v in rows)


def unit_html(unit):
    relation = RELATIONS[unit["relation"]]
    label = escape(unit.get("ref_label") or "人写参照")
    result_label = "保留初稿" if unit["draft"] == unit["text"] else "最终改写"
    ref = escape(unit.get("ref", ""))
    if bool(ref.strip()) != (unit["relation"] != "none"):
        raise ValueError(f"{unit['id']} 的参照内容与对照类型不符")
    source = f'<small>出处　{escape(unit["source"])}</small>' if unit.get("source") else ""
    locks = "、".join(escape(item) for item in unit.get("locks", []))
    locked = f"<p><b>逐字保留</b>　{locks}</p>" if locks else ""
    if not ref and unit.get("reviews"):
        raise ValueError("缺参照的单元不能包含盲评票")
    samples = f'<div><b>{label}</b><p class="prose">{ref}</p>{source}</div>' if ref else ""
    evidence = "".join(note(header, unit.get(key)) for header, key in (
        ("同一问题", "topic"), ("内容差异", "difference"),
        ("缺参照原因", "gap"), *((f"编辑观察 · {label}", k) for k, label in
                           PRIMARY.items())))
    reviews = show_reviews(unit.get("reviews", []))
    reading = note("易读性与采用建议", unit.get("reading_note"))
    suggestion = note("另拟表达 · 未参与上述盲评", unit.get("suggestion"))
    return f"""<article>
<h3><b>{escape(unit["id"])}</b>{escape(unit["role"])}<small>{relation}</small></h3>
{evidence}
<div class="columns{'' if ref else ' no-ref'}">
{samples}
<div><b>待改初稿</b><p class="prose">{escape(unit["draft"])}</p></div>
<div><b>{result_label}</b><p class="prose">{escape(unit["text"])}</p></div>
</div>
<aside><p><b>具体反馈</b>　{escape(unit["feedback"])}</p>{locked}{reading}{suggestion}</aside>{reviews}
</article>"""


def render(data):
    extract(data, confirm=False, strict=any("topic" in u or "gap" in u for u in data["units"]))
    title = escape(data.get("title") or "学术写作对照报告")
    joined = "".join(u["text"] for u in data["units"])
    if not joined.strip() or "".join(joined.split()) != "".join(data["final"].split()):
        raise ValueError("终稿须与各单元的最终改写按顺序拼接后相同，允许空白差异。标题请填写在 title 字段。")
    units = "\n".join(unit_html(u) for u in data["units"])
    history = "\n".join(
        f'<article><h3>{escape(r["round"])}</h3>'
        f'<p><b>盲评结果</b>　{escape(r["result"])}</p>'
        f'<p><b>处理与原因</b>　{escape(r["action"])}</p></article>'
        for r in data["history"]
    )
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title><style>{CSS}</style></head>
<body><header><h1>{title}</h1>
<p><b>评审问题　{HUMAN}</b>　新版十项主要标准中，流畅度与易读性权重最高。每位评审逐项分析后综合选 A 或 B，终审按三票多数裁定。</p>
<nav><a href="#compare">逐段对照</a><a href="#final">终稿全文</a><a href="#history">盲评记录</a></nav>
<aside><p><b>终审结论</b>　{escape(data["status"])}</p></aside></header>
<main><h2 id="compare">逐段对照</h2>
{units}
<section class="reading"><h2 id="final">终稿全文</h2>
<p class="prose">{escape(data["final"])}</p>
<h2 id="history">盲评记录</h2>
{history or "<p>暂无轮次记录</p>"}
</section></main></body></html>
"""


def main():
    parser = argparse.ArgumentParser(description="生成离线学术写作对照报告")
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        page = render(json.loads(args.input.read_text(encoding="utf-8-sig")))
        with args.output.open("x", encoding="utf-8", newline="\n") as out:
            out.write(page)
    except FileExistsError:
        parser.error(f"输出文件已存在，请另选路径 {args.output}")
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
