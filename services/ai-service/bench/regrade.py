"""Chấm lại offline các file kết quả bằng bộ chấm/câu hỏi hiện tại (đáp án vàng chạy lại từ tool thật).

    python -m bench.regrade /tmp/bench_out/groq.json [--patch /tmp/bench_out/groq-rerun.json]
--patch: các câu trong file này thay thế câu cùng id (dùng để chạy lại câu bị lỗi hạ tầng, vd. 429 của Groq).
"""
import json
import sys
from collections import defaultdict

from app.application.tools import run_tool
from app.domain.models import Actor
from bench.grading import grade, ungrounded
from bench.questions import Q

files = [a for a in sys.argv[1:] if not a.startswith("--")]
patch = sys.argv[sys.argv.index("--patch") + 1] if "--patch" in sys.argv else None
if patch:
    files.remove(patch)
admin = Actor(999001, "Bench Admin", "bench.admin@erp.local", ["SUPER_ADMIN"], set())
sys.stdout.reconfigure(encoding="utf-8")
for path in files:
    data = json.load(open(path, encoding="utf-8"))
    rows = {r["id"]: r for r in data["results"]}
    if patch:
        rows.update({r["id"]: r for r in json.load(open(patch, encoding="utf-8"))["results"]})
    by_id = {q["id"]: q for q in Q}
    groups, passed, out = defaultdict(lambda: [0, 0]), 0, []
    for qid, r in rows.items():
        q = by_id[qid]
        gold = [run_tool(admin, t, a) for t, a in q["gold"]]
        tool_calls = [(t, a, {}) for t, a in r["calls"]]
        ok, why = grade(q, [c[0] for c in tool_calls], tool_calls, r["answer"], gold)
        if r.get("error"):
            ok, why = False, [f"LỖI {r['error']}"] + why
        infra = bool(r.get("error")) or (not r["answer"].strip() and not r["calls"] == [] and False)
        r.update(ok=ok, why=why)
        groups[r["nhom"]][0] += ok
        groups[r["nhom"]][1] += 1
        passed += ok
        out.append(r)
    print(f"== {data['label']}{' + ' + patch if patch else ''}: {passed}/{len(rows)}")
    for g, (d, n) in groups.items():
        print(f"   {g:<11}{d}/{n}")
    for r in out:
        if not r["ok"]:
            print(f"   ❌ {r['id']} {r['q'][:55]} | gọi {[c[0] for c in r['calls']]} | {' | '.join(r['why'])[:200]}")
    json.dump({**data, "passed": passed, "total": len(rows), "results": out}, open(path.replace(".json", ".regraded.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
