"""Prepare masked prose pairs, then decode real reviewers' independent responses."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import secrets
import unicodedata


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write(path, obj):
    with path.open("x", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)


def digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()


def field(row, name, context=""):
    s = row.get(name) if isinstance(row, dict) else None
    if not isinstance(s, str) or not s.strip():
        raise ValueError(f"{context}缺少非空字符串 {name}")
    return s


def normalized(s):
    return "".join(ch for ch in unicodedata.normalize("NFKC", s).casefold()
                   if ch.isalnum())


# Only mask punctuation for counting. Keep the original strings for reviewers.
MATH = re.compile(r"\$\$.*?\$\$|(?<!\\)\$[^$]+\$|\\\(.*?\\\)|\\\[.*?\\\]"
                  r"|\\begin\{((?:equation|align|gather)\*?)\}.*?\\end\{\1\}", re.S)
ABBREVIATION = re.compile(
    r"\b(?:[A-Z]\.\s*){1,4}(?=[A-Z][\w-]+\s+et\s+al\.)"
    r"|\b(?:Mr|Mrs|Ms|Dr|Prof)\.(?=\s+[A-Z])"
    r"|(?i:(?<![a-z])(?:figs?|eqs?|refs?|secs?|nos?|vol|wt|vs|cf|pp?(?=\.\s*\d)"
    r"|et\s+al|(?:[a-z]\.){1,5}[a-z])\.)")


def sentence_count(text):
    text = ABBREVIATION.sub("abbr", MATH.sub("formula", text))
    # A quoted question can be the subject of a sentence or precede a speech tag.
    text = re.sub(r"""[。！？!?]{1,3}["'”’」』](?=\s*(?:[,，、]|[a-z]|的|这一问题|这个问题))""", " ", text)
    chunks = re.split(r"""[。！？!?]+|\.(?=\s|$|["'”’」』）)\]】]|[\u3400-\u9fff])""", text)
    return sum(bool(normalized(chunk)) for chunk in chunks)


# Match complete stock replies only. A thank-you followed by substantive detail
# must still be checked by the editor, as must the actual topic of every pair.
THANKS = re.compile(
    r"(?:我们)?(?:非常|十分|衷心|再次|诚挚)?(?:感谢|谢谢|多谢)"
    r"(?:您|你|审稿人|审稿专家|专家|编辑|老师|提出|指出|给出|提供|的|宝贵|中肯|细致|专业|"
    r"建设性|有益|意见|建议|评论|指正|提醒|和|与|这条|这一|这个|问题)*"
    r"|(?:we|i)?(?:sincerely|greatly|wouldliketo)?(?:thanks?|appreciate)"
    r"(?:your|you|verymuch|for|their|these|the|this|his|her|reviewers?|editors?|valuable|helpful|"
    r"insightful|constructive|thoughtful|kind|comments?|suggestions?|feedback|pointingthisout|and)*")
REVISION = re.compile(
    r"(?:我们|作者|已经|已|按照|按|根据|依照|采纳|您|审稿人|专家|的|建议|意见|"
    r"据此|相应|对|进行了|进行|作了|做了|稿件|手稿|原文|论文|文中|在|中)*"
    r"(?:修改|修订|更正)了?(?:稿件|手稿|原文|论文|相关内容)?"
    r"|(?:(?:we|i)?have|the(?:manuscript|paper|text)hasbeen|we|i)?"
    r"(?:revised|modified|updated|amended|changed|corrected)"
    r"(?:(?:the|our)(?:manuscript|paper|text)|it)?"
    r"(?:accordingly|assuggested|asrequested|accordingtoyour(?:suggestions?|comments?))?")


def courtesy_reply(text):
    body = normalized(text)
    thanks = THANKS.match(body)
    if thanks:
        body = body[thanks.end():]
        if not body:
            return True
    return bool(REVISION.fullmatch(body))


def check_unit(row, uid, kind, held):
    for name in ("draft", "text", "ref", "test_ref"):
        optional = name == "test_ref" or (name == "ref" and kind == "none")
        if optional and row.get(name) in (None, ""):
            continue
        count = sentence_count(field(row, name, f"{uid} "))
        if not 1 <= count <= 2:
            action = "请先按语义拆分" if count > 2 else "请补齐正文"
            raise ValueError(f"{uid} 的 {name} 有 {count} 句，每段限 1–2 句，{action}")
    if kind == "none":
        return
    field(row, "topic", f"{uid} 请写明两侧都能直接回答的同一具体问题，")
    if kind == "style":
        field(row, "difference", f"{uid} 请写明两侧区别，")
    if held:
        field(row, "test_difference", f"{uid} 请写明与留出参照的区别，")
    ref_name = "test_ref" if held else "ref"
    if courtesy_reply(row["text"]) != courtesy_reply(row[ref_name]):
        raise ValueError(f"{uid} 的 text 与 {ref_name} 仅一侧为致谢或笼统修改回复，"
                         "请选择同题参照或设为 relation=none")


def lock_count(text, token):
    # Avoid accepting "13%" for a locked "3%" or "40.5" for a locked "40".
    left = r"(?<![\d.+−-])" if token[0].isdigit() else ""
    right = r"(?!\d|\.\d)" if token[-1].isdigit() else ""
    return len(re.findall(left + re.escape(token) + right, text))


def extract(doc, confirm, *, strict=False):
    rows = doc.get("units") if isinstance(doc, dict) else None
    if not isinstance(rows, list) or not rows:
        raise ValueError("units 必须是非空数组")
    pairs, skipped, seen = {}, {}, set()
    for row in rows:
        uid = field(row, "id")
        if uid in seen:
            raise ValueError(f"重复编号 {uid}")
        seen.add(uid)
        draft, text = field(row, "draft", f"{uid} "), field(row, "text", f"{uid} ")
        keep = row.get("keep", False)
        if not isinstance(keep, bool):
            raise ValueError(f"{uid} 的 keep 须为布尔值")
        if keep and text != draft:
            raise ValueError(f"{uid} 作者选择保留初稿，请恢复原句")
        if "accepted" in row and field(row, "accepted") != text:
            raise ValueError(f"{uid} 与作者选定的修订版不符")
        locks = row.get("locks", [])
        if not isinstance(locks, list):
            raise ValueError(f"{uid} 的 locks 须为数组")
        for token in locks:
            if not isinstance(token, str) or not token.strip() or not lock_count(draft, token):
                raise ValueError(f"{uid} 无效的原文片段 {token!r}")
            if lock_count(draft, token) != lock_count(text, token):
                raise ValueError(f"{uid} 锁定片段出现次数改变 {token!r}")
        kind = field(row, "relation", f"{uid} ")
        if kind not in ("parallel", "style", "none"):
            raise ValueError(f"{uid} 的 relation 无效")
        held = bool(confirm and row.get("test_ref"))
        if strict:
            check_unit(row, uid, kind, held)
        if kind == "none":
            skipped[uid] = "无可比参照"
            continue
        ref = field(row, "ref")
        ref = field(row, "test_ref") if held else ref
        if normalized(ref) == normalized(text) or not normalized(text) or not normalized(ref):
            skipped[uid] = "两侧高度重复或无有效正文，须检查复用"
            continue
        pairs[uid] = {"ref": ref, "text": text, "held": held}
    if confirm:
        exposed = {normalized(row["ref"]) for row in rows if row.get("ref")}
        for uid, pair in pairs.items():
            if pair["held"] and normalized(pair["ref"]) in exposed:
                raise ValueError(f"{uid} 的留出参照已用于对照")
    return pairs, skipped


HUMAN = "哪一侧更像人写的？"
LEGACY = "哪一侧更有生成式 AI 的写作痕迹？"


PRIMARY = {
    "actor": "主体与动作",
    "data": "数据位置与信息组织",
    "cohesion": "逻辑衔接",
    "limits": "限定条件的位置",
    "redundancy": "冗余与模板化",
    "voice": "作者判断与措辞习惯",
    "defense": "防御性与假想问题",
    "imp": "不完美性",
    "pred": "可预测性",
    "readability": "流畅度与易读性",
}


def evidence(record, context="", *, schema=5):
    """Require individual observations, without assigning style scores."""
    notes = {k: field(record, k, context) for k in PRIMARY
             if schema >= 5 or k != "readability"}
    for name, value in notes.items():
        if value.strip().casefold() in {"-", "—", "n/a", "na", "无", "不适用", "同上", "a", "b"}:
            raise ValueError(f"{context}{name} 需说明具体依据，缺少线索时写明原因")
    return notes


def reading_choice(record, side, context=""):
    read_pick = field(record, "read_pick", context)
    if read_pick not in ("A", "B"):
        raise ValueError(f"{context}read_pick 必须选 A 或 B")
    transfer = field(record, "transfer", context)
    if transfer.strip() in {"无", "同上", "—", "-", "A", "B", "不适用"}:
        raise ValueError(f"{context}需说明流畅度与易读性如何影响最终选择")
    return {"read_pick": read_pick, "transfer": transfer,
            "reading": "本稿更顺" if read_pick == side else "参照更顺"}


def prepare(doc, folder, confirm):
    pairs, skipped = extract(doc, confirm, strict=True)
    if not pairs:
        raise ValueError(f"没有可盲评的文本对 {skipped}")
    folder.mkdir(parents=True, exist_ok=False)
    rng = secrets.SystemRandom()
    sides = {uid: rng.choice(("A", "B")) for uid in pairs}
    key = {"schema": 6, "question": HUMAN, "primary": PRIMARY,
           "priority": "readability", "confirm": confirm,
           "snapshot": digest(doc["units"]), "reviewers": []}
    for i in range(1, 4 if confirm else 2):
        if i == 3:
            sides = {uid: rng.choice(("A", "B")) for uid in pairs}
        packet, mapping = [], {}
        order = list(pairs)
        rng.shuffle(order)
        for uid in order:
            pair = pairs[uid]
            tag = secrets.token_hex(6)
            side = sides[uid]
            other = "B" if side == "A" else "A"
            a, b = pair["text"], pair["ref"]
            if side == "B":
                a, b = b, a
            # Both keys must always appear in A,B order, regardless of the answer.
            packet.append({"id": tag, "A": a, "B": b})
            mapping[tag] = [uid, side]
            sides[uid] = other
        write(folder / f"packet-{i}.json", packet)
        key["reviewers"].append({"mapping": mapping, "hash": digest(packet)})
    write(folder / "key.json", key)
    return {"question": HUMAN, "choices": ["A", "B"], "primary": PRIMARY, "priority": "readability",
            "pairs": len(pairs), "skipped": skipped,
            "packets": len(key["reviewers"])}


def decode(folder, i, info, pairs, *, schema=1):
    packet = read(folder / f"packet-{i}.json")
    if digest(packet) != info["hash"]:
        raise ValueError(f"packet-{i} 已变更，请重新制包")
    mapping = info["mapping"]
    answers = read(folder / f"answer-{i}.json")
    if not isinstance(answers, list) or len(answers) != len(mapping):
        raise ValueError(f"answer-{i} 应包含 {len(mapping)} 条答复")
    by_id = {field(r, "id"): r for r in answers}
    if set(by_id) != set(mapping):
        raise ValueError(f"answer-{i} 编号重复、缺失或不属于本包")
    decoded = {}
    for q in packet:
        uid, side = mapping[q["id"]]
        other = "B" if side == "A" else "A"
        if q[side] != pairs[uid]["text"] or q[other] != pairs[uid]["ref"]:
            raise ValueError("制包映射不符")
        r = by_id[q["id"]]
        pick = field(r, "pick")
        labels = {side: "本稿更像人写的", other: "参照更像人写的"}
        if schema < 3:
            labels.update({"?": "难分", "X": "不可比"})
        if schema == 1:
            labels.update({side: "选中待改稿", other: "选中参照"})
        if pick not in labels:
            if schema >= 3:
                raise ValueError(f"answer-{i} {q['id']} 必须明确选 A 或 B，请原评审补全判断")
            raise ValueError(f"无效选项 {pick!r}，只能是 A、B、? 或 X")
        decoded[uid] = {"reviewer": i, "candidate_side": side, "vote": labels[pick],
                        "reason": field(r, "reason"), "candidate_note": field(r, side),
                        "reference_note": field(r, other)}
        decoded[uid].update(pick=pick, question=HUMAN if schema >= 2 else LEGACY, schema=schema)
        if schema >= 4:
            decoded[uid].update(evidence(r, f"answer-{i} {q['id']} ", schema=schema))
            if schema >= 6:
                decoded[uid].update(reading_choice(r, side, f"answer-{i} {q['id']} "))
        elif schema >= 2:
            context = f"answer-{i} {q['id']} "
            decoded[uid].update(imp=field(r, "imp", context),
                                pred=field(r, "pred", context))
    return decoded


def score(doc, folder):
    key = read(folder / "key.json")
    schema = key.get("schema", 1)
    if schema not in (1, 2, 3, 4, 5, 6):
        raise ValueError(f"未知制包版本 {schema!r}")
    if (schema == 6 and (key.get("primary") != PRIMARY or key.get("priority") != "readability")
            or schema == 5 and key.get("primary") != dict(PRIMARY, readability="易读性")
            or schema < 6 and "priority" in key or schema < 5 and "primary" in key):
        raise ValueError("主评标准与制包版本不一致，请核对原始评审包")
    question = HUMAN if schema >= 2 else LEGACY
    if key.get("question", LEGACY) != question:
        raise ValueError("评审问题和制包版本不一致，请使用原始映射，勿翻转旧票")
    if digest(doc["units"]) != key["snapshot"]:
        raise ValueError("输入已变更，请使用制包时的原始快照")
    confirm = key["confirm"]
    pairs, skipped = extract(doc, confirm)
    expected = (3 if schema >= 3 else 2) if confirm else 1
    if len(key["reviewers"]) != expected or not pairs:
        raise ValueError("制包记录不完整")
    reviews = [decode(folder, i, info, pairs, schema=schema)
               for i, info in enumerate(key["reviewers"], 1)]
    details, votes = {}, Counter()
    sources = {u["id"]: u for u in doc["units"]}
    for uid, pair in pairs.items():
        rows = [review[uid] for review in reviews]
        if confirm and rows[0]["candidate_side"] == rows[1]["candidate_side"]:
            raise ValueError("复核包未交换左右位置")
        picks = [r["vote"] for r in rows]
        votes.update(picks)
        if schema >= 3:
            for row in rows:
                row["round"] = "独立复核" if confirm else "诊断"
                if schema >= 4:
                    row["confirm"] = bool(confirm)
                    if pair["held"]:
                        row["ref"] = pair["ref"]
                        row["source"] = sources[uid].get("test_source") or "留出参照"
                        row["difference"] = sources[uid].get("test_difference")
            winner, count = Counter(picks).most_common(1)[0]
            if count * 2 <= expected:
                raise ValueError(f"{uid} 没有形成多数，请核实答卷完整性")
            details[uid] = {"result": winner, "margin": f"{count}∶{expected-count}",
                            "held_out": pair["held"], "reviews": rows}
            if schema == 6:
                readable, n = Counter(r["reading"] for r in rows).most_common(1)[0]
                details[uid].update(reading=readable, reading_margin=f"{n}∶{expected-n}")
            continue
        if "不可比" in picks:
            result = "不可比"
        elif len(set(picks)) > 1:
            result = "意见不一"
        else:
            result = picks[0]
        details[uid] = {"result": result, "held_out": pair["held"], "reviews": rows}
    if schema >= 3:
        return {"stage": "独立复核" if confirm else "诊断", "question": question,
                "schema": schema, "choices": ["A", "B"], "votes": dict(votes),
                **({"primary": key["primary"]} if schema >= 5 else {}),
                **({"priority": "readability",
                    "reading_verdicts": dict(Counter(d["reading"] for d in details.values()))}
                   if schema == 6 else {}),
                "verdicts": dict(Counter(d["result"] for d in details.values())),
                "skipped": skipped, "units": details}
    clear = not skipped and all(d["result"] == "难分" for d in details.values())
    return {"stage": "独立复核" if confirm else "诊断", "question": question,
            "all_uncertain": clear, "votes": dict(votes), "skipped": skipped, "units": details}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    for action in ("prepare", "score"):
        cmd = sub.add_parser(action)
        cmd.add_argument("snapshot", type=Path)
        cmd.add_argument("folder", type=Path)
        if action == "prepare":
            cmd.add_argument("--confirm", action="store_true", help="生成三份终审材料，前两份换位，第三份独立随机")
    args = parser.parse_args()
    try:
        doc = read(args.snapshot)
        if args.action == "prepare":
            result = prepare(doc, args.folder, args.confirm)
        else:
            result = score(doc, args.folder)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except (OSError, ValueError, TypeError, KeyError, AttributeError, IndexError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
