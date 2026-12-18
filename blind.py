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


def field(row, name):
    s = row.get(name) if isinstance(row, dict) else None
    if not isinstance(s, str) or not s.strip():
        raise ValueError(f"缺少非空字符串 {name}")
    return s


def normalized(s):
    return "".join(ch for ch in unicodedata.normalize("NFKC", s).casefold()
                   if ch.isalnum())


def lock_count(text, token):
    # Avoid accepting "13%" for a locked "3%" or "40.5" for a locked "40".
    left = r"(?<![\d.+−-])" if token[0].isdigit() else ""
    right = r"(?!\d|\.\d)" if token[-1].isdigit() else ""
    return len(re.findall(left + re.escape(token) + right, text))


def extract(doc, confirm):
    rows = doc.get("units") if isinstance(doc, dict) else None
    if not isinstance(rows, list) or not rows:
        raise ValueError("units 必须是非空数组")
    pairs, skipped, seen = {}, {}, set()
    for row in rows:
        uid = field(row, "id")
        if uid in seen:
            raise ValueError(f"重复编号 {uid}")
        seen.add(uid)
        draft, text = field(row, "draft"), field(row, "text")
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
        kind = field(row, "relation")
        if kind not in ("parallel", "style", "none"):
            raise ValueError(f"{uid} 的 relation 无效")
        if kind == "none":
            skipped[uid] = "无可比参照"
            continue
        ref = field(row, "ref")
        held = bool(confirm and row.get("test_ref"))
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


def prepare(doc, folder, confirm):
    pairs, skipped = extract(doc, confirm)
    if not pairs:
        raise ValueError(f"没有可盲评的文本对 {skipped}")
    folder.mkdir(parents=True, exist_ok=False)
    rng = secrets.SystemRandom()
    sides = {uid: rng.choice(("A", "B")) for uid in pairs}
    key = {"confirm": confirm, "snapshot": digest(doc["units"]), "reviewers": []}
    for i in range(1, 3 if confirm else 2):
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
    return {"pairs": len(pairs), "skipped": skipped, "packets": len(key["reviewers"])}


def decode(folder, i, info, pairs):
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
        labels = {side: "选中待改稿", other: "选中参照", "?": "难分", "X": "不可比"}
        if pick not in labels:
            raise ValueError(f"无效选项 {pick!r}，只能是 A、B、? 或 X")
        decoded[uid] = {"reviewer": i, "candidate_side": side, "vote": labels[pick],
                        "reason": field(r, "reason"), "candidate_note": field(r, side),
                        "reference_note": field(r, other)}
    return decoded


def score(doc, folder):
    key = read(folder / "key.json")
    if digest(doc["units"]) != key["snapshot"]:
        raise ValueError("输入已变更，请使用制包时的原始快照")
    confirm = key["confirm"]
    pairs, skipped = extract(doc, confirm)
    if len(key["reviewers"]) != (2 if confirm else 1) or not pairs:
        raise ValueError("制包记录不完整")
    reviews = [decode(folder, i, info, pairs)
               for i, info in enumerate(key["reviewers"], 1)]
    details, votes = {}, Counter()
    for uid, pair in pairs.items():
        rows = [review[uid] for review in reviews]
        if confirm and rows[0]["candidate_side"] == rows[1]["candidate_side"]:
            raise ValueError("复核包未交换左右位置")
        picks = [r["vote"] for r in rows]
        votes.update(picks)
        if "不可比" in picks:
            result = "不可比"
        elif len(set(picks)) > 1:
            result = "意见不一"
        else:
            result = picks[0]
        details[uid] = {"result": result, "held_out": pair["held"], "reviews": rows}
    clear = not skipped and all(d["result"] == "难分" for d in details.values())
    return {"stage": "独立复核" if confirm else "诊断",
            "all_uncertain": clear, "votes": dict(votes), "skipped": skipped, "units": details}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    for action in ("prepare", "score"):
        cmd = sub.add_parser(action)
        cmd.add_argument("snapshot", type=Path)
        cmd.add_argument("folder", type=Path)
        if action == "prepare":
            cmd.add_argument("--confirm", action="store_true", help="交换左右，生成两份终审材料")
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
