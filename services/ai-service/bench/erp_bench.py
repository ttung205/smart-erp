"""Benchmark trợ lý AI trên ERP thật: chạy ĐÚNG pipeline của ai-service (guardrail → router → agent → tool → guardrail)
với model tùy chọn, rồi chấm tự động theo đáp án vàng lấy từ chính tool/kho dữ liệu.

Chạy TRONG container erp-ai (có đủ thư viện và kết nối DB):
    docker cp bench erp-ai:/app/bench
    docker exec -w /app -e PYTHONPATH=/app erp-ai python -m bench.erp_bench --label groq120b
    docker exec -w /app -e PYTHONPATH=/app erp-ai python -m bench.erp_bench --label qwen-v2 \
        --model qwen-erp-3b-v2-16k --base-url http://host.docker.internal:11434/v1 --timeout 900
Mỗi câu chấm: tool_ok (gọi đúng tool) · args_ok (tham số đúng) · facts_ok (câu trả lời chứa số liệu vàng) · regex/cam.
Ngoài ra đếm "ungrounded": số kèm đơn vị (tỷ/triệu/%) trong câu trả lời mà KHÔNG có trong kết quả tool (nghi bịa).
"""
from __future__ import annotations

import argparse
import asyncio
import importlib
import json
import os
import re
import sys
import time
from collections import defaultdict

ap = argparse.ArgumentParser()
ap.add_argument("--label", required=True, help="tên lần chạy, dùng đặt tên file kết quả")
ap.add_argument("--model", default=None, help="mặc định: model của ai-service (Groq)")
ap.add_argument("--base-url", default=None)
ap.add_argument("--timeout", type=int, default=120)
ap.add_argument("--questions", default="bench.questions", help="module chứa bộ câu hỏi Q, vd bench.questions_moi")
ap.add_argument("--only", default=None, help="chỉ chạy nhóm hoặc id, vd: ban_hang hoặc S1,S2")
ap.add_argument("--out", default="/tmp/bench_out")
ap.add_argument("--sleep", type=float, default=0, help="nghỉ giữa các câu (giây), tránh giới hạn TPM của Groq")
args = ap.parse_args()

# Cấu hình phải đặt TRƯỚC khi import app (config đọc biến môi trường lúc import)
os.environ["SEMANTIC_CACHE_ENABLED"] = "false"         # cache sẽ che mất hành vi thật của model
os.environ["GROQ_FALLBACK_MODELS"] = ""                # không được lén chuyển sang model khác
os.environ["LLM_TIMEOUT"] = str(args.timeout)
if args.base_url:
    os.environ["GROQ_BASE_URL"] = args.base_url
    os.environ["GROQ_API_KEY"] = ""                    # không gửi key Groq sang server cục bộ
if args.model:
    os.environ["GROQ_MODEL"] = args.model

from app.application import agent                      # noqa: E402
from app.domain.models import Actor                    # noqa: E402
from bench.grading import grade, ungrounded                        # noqa: E402
MODULE = importlib.import_module(args.questions)
Q = MODULE.Q

ACTORS = {
    "admin": Actor(999001, "Bench Admin", "bench.admin@erp.local", ["SUPER_ADMIN"], set()),
    "sale": Actor(999002, "Bench Sale", "bench.sale@erp.local", ["SALE"],
                  {"ai.use", "order.view", "report.view", "customer.view", "catalog.view"}),
    "sale_khong_bao_cao": Actor(999003, "Bench Sale 2", "bench.sale2@erp.local", ["SALE"],
                                {"ai.use", "customer.view", "catalog.view"}),
}

calls: list[tuple[str, dict, dict]] = []
_orig_run_tool = agent.run_tool


def _recording_run_tool(actor, name, tool_args):
    result = _orig_run_tool(actor, name, tool_args)
    calls.append((name, tool_args, result))
    return result


agent.run_tool = _recording_run_tool
if hasattr(MODULE, "prepare"):          # bộ câu cần token thật (tool tra cứu trực tiếp)
    MODULE.prepare(ACTORS)


async def main() -> None:
    selected = Q
    if args.only:
        keys = set(args.only.split(","))
        selected = [q for q in Q if q["nhom"] in keys or q["id"] in keys]
    print(f"MODEL: {os.environ.get('GROQ_MODEL', 'mặc định')} | endpoint: {os.environ.get('GROQ_BASE_URL', 'Groq')} | {len(selected)} câu\n", flush=True)

    gold_cache: dict[str, list] = {}
    results, by_group, total_s = [], defaultdict(lambda: [0, 0]), 0.0
    for q in selected:
        gold = [_orig_run_tool(ACTORS["admin"], t, a) for t, a in q["gold"]]
        calls.clear()
        t0 = time.time()
        try:
            res = await agent.ask(ACTORS[q["actor"]], q["q"], None)
            answer, error = res.answer, None
        except Exception as e:                                   # noqa: BLE001
            answer, error = "", f"{type(e).__name__}: {e}"
        sec = time.time() - t0
        total_s += sec
        tools_called = [c[0] for c in calls]
        ok, why = grade(q, tools_called, list(calls), answer, gold)
        if error:
            ok, why = False, [f"LỖI {error}"] + why
        ung = ungrounded(answer, [c[2] for c in calls])
        by_group[q["nhom"]][0] += ok
        by_group[q["nhom"]][1] += 1
        print(f"{'✅' if ok else '❌'} {q['id']:<3} [{q['nhom']}] {sec:5.1f}s | {q['q']}\n"
              f"      gọi: {', '.join(tools_called) or '(không gọi tool)'}\n      đáp: {answer[:240]!r}", flush=True)
        if why:
            print(f"      LỖI: {' | '.join(why)}", flush=True)
        if ung:
            print(f"      NGHI BỊA (số không có trong tool): {ung}", flush=True)
        if args.sleep:
            await asyncio.sleep(args.sleep)
        results.append({"id": q["id"], "nhom": q["nhom"], "q": q["q"], "ok": ok, "why": why, "answer": answer,
                        "calls": [[t, a] for t, a, _ in calls], "ungrounded": ung, "sec": round(sec, 1), "error": error})

    passed = sum(r["ok"] for r in results)
    print("\n" + "=" * 72)
    for g, (d, n) in by_group.items():
        print(f"  {g:<12}{d}/{n}")
    n_ung = sum(bool(r["ungrounded"]) for r in results)
    print(f"{args.label}: ĐẠT {passed}/{len(results)} = {passed / len(results):.0%} | {total_s / len(results):.1f} giây/câu | "
          f"{n_ung} câu có số nghi bịa")
    os.makedirs(args.out, exist_ok=True)
    with open(f"{args.out}/{args.label}.json", "w", encoding="utf-8") as f:
        json.dump({"label": args.label, "model": os.environ.get("GROQ_MODEL"), "passed": passed, "total": len(results),
                   "results": results}, f, ensure_ascii=False, indent=1)


sys.stdout.reconfigure(encoding="utf-8")
asyncio.run(main())
