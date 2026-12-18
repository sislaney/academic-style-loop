"""Render a self-contained comparison report. Usage: report.py input.json out.html"""

import argparse
import json
from html import escape
from pathlib import Path

from blind import extract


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


def unit_html(unit):
    relation = RELATIONS[unit["relation"]]
    label = escape(unit.get("ref_label") or "人写参照")
    result_label = "保留初稿" if unit["draft"] == unit["text"] else "最终改写"
    ref = escape(unit["ref"])
    if bool(ref.strip()) != (unit["relation"] != "none"):
        raise ValueError(f"{unit['id']} 的参照内容与对照类型不符")
    source = f'<small>出处　{escape(unit["source"])}</small>' if unit.get("source") else ""
    locks = "、".join(escape(item) for item in unit.get("locks", []))
    locked = f"<p><b>逐字保留</b>　{locks}</p>" if locks else ""
    return f"""<article>
<h3><b>{escape(unit["id"])}</b>{escape(unit["role"])}<small>{relation}</small></h3>
<div class="columns">
<div><b>{label}</b><p class="prose">{ref or "未提供"}</p>{source}</div>
<div><b>AI 初稿</b><p class="prose">{escape(unit["draft"])}</p></div>
<div><b>{result_label}</b><p class="prose">{escape(unit["text"])}</p></div>
</div>
<aside><p><b>具体反馈</b>　{escape(unit["feedback"])}</p>{locked}</aside>
</article>"""


def render(data):
    extract(data, confirm=False)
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
