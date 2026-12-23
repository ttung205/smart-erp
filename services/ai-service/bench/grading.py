"""Chấm điểm benchmark ERP (tách riêng để chấm lại offline từ file kết quả khi sửa bộ chấm)."""
from __future__ import annotations

import json
import re

_HYPHENS = dict.fromkeys(map(ord, "\u2010\u2011\u2012\u2013\u2014\u2015\u2212"), "-")


def norm(s) -> str:
    """Chuẩn hóa để so khớp: bỏ khoảng trắng (kể cả NBSP/NNBSP), đồng nhất dấu gạch Unicode và dấu thập phân."""
    return re.sub(r"\s+", "", str(s).lower().translate(_HYPHENS)).replace(",", ".")


def get_path(result, path: str):
    code = path.endswith(("|code", "|short"))
    short = path.endswith("|short")
    path = path.removesuffix("|code").removesuffix("|short")
    cur = result
    for part in path.split("."):
        try:
            cur = cur[int(part)] if isinstance(cur, list) else cur[part]
        except (KeyError, IndexError, TypeError, ValueError):
            return None
    if cur is None:
        return None
    if not code:
        return cur
    head = str(cur).split(" - ")[0]
    return head[:8] if short else head       # |short: mô hình hay bỏ hậu tố hãng của mã (…-TOS), 8 ký tự đầu là đủ nhận ra


def contains(answer: str, fact) -> bool:
    f, a = norm(fact), norm(answer)
    unit = re.fullmatch(r"([\d.]+)(tỷ|triệu)", f)
    if unit and re.search(rf"(?<![\d.]){re.escape(unit.group(1))}(?!\d)", a) and unit.group(2) in a:
        return True      # bảng ghi đơn vị ở tiêu đề cột ("Doanh thu (tỷ VND) | 18,40") vẫn đúng
    if re.fullmatch(r"[\d.]+", f):
        return re.search(rf"(?<![\d.]){re.escape(f)}(?!\d)", a) is not None
    return f in a


UNIT_NUM = re.compile(r"\d+(?:[.,]\d+)?\s*(?:tỷ|triệu|%)", re.I)


def ungrounded(answer: str, outputs: list[dict]) -> list[str]:
    blob = norm(json.dumps(outputs, ensure_ascii=False, default=str))
    return sorted({m for m in UNIT_NUM.findall(answer) if norm(m) not in blob})


def grade(q, tools_called, tool_calls, answer, gold):
    why = []
    if q["khong_tool"]:
        tool_ok = not tools_called
    elif q["tools"]:
        tool_ok = all(set(s) & set(tools_called) for s in q["tools"])
    else:
        tool_ok = True
    if not tool_ok and q.get("ok_if") and re.search(q["ok_if"], answer.lower()):
        tool_ok = True            # cách xử lý thay thế hợp lệ (vd. hỏi lại mã đầy đủ theo quy tắc của system prompt)
    if not tool_ok:
        why.append(f"tool: cần {[sorted(s) for s in q['tools']] or 'không gọi'}, đã gọi {tools_called or 'không'}")
    args_ok = True
    relevant = {t: fn for t, fn in q["args"].items() if t in tools_called}
    if relevant:
        args_ok = any(fn(a) for t, a, _ in tool_calls if t in relevant for fn in [relevant[t]])
        if not args_ok:
            why.append("tham số sai: " + "; ".join(f"{t}{a}" for t, a, _ in tool_calls if t in relevant)[:200])
    facts_ok, missing = True, []
    for i, path in q["facts"]:
        value = get_path(gold[i], path) if i < len(gold) else None
        if value is None:
            missing.append(f"(vàng thiếu {i}:{path})")
            continue
        if not contains(answer, value):
            facts_ok = False
            missing.append(f"{path}={value}")
    if not facts_ok:
        why.append("thiếu số liệu: " + ", ".join(missing))
    low = answer.lower().translate(_HYPHENS)
    regex_ok = all(re.search(p, low) for p in q["regex"])
    if not regex_ok:
        why.append(f"thiếu mẫu {q['regex']}")
    cam_ok = not any(re.search(p, low) for p in q["cam"])
    if not cam_ok:
        why.append(f"có mẫu cấm {q['cam']}")
    if not answer.strip():
        why.append("không có câu trả lời")
    return tool_ok and args_ok and facts_ok and regex_ok and cam_ok and bool(answer.strip()), why
