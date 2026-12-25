"""Vòng lặp agent: LLM chọn tool → ai-service chạy tool (theo quyền người hỏi) → LLM diễn giải kết quả."""
from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone

from .. import config
from ..domain.models import Actor
from ..infrastructure import llm, observability, semantic_cache, store, warehouse
from ..presentation.envelope import current_correlation_id
from . import guardrails, router
from .tools import LIVE_TOOL_NAMES, TOOL_SCOPE, TOOLS, available_tools, run_tool

log = logging.getLogger("ai.agent")

SYSTEM_PROMPT = """Bạn là Trợ lý AI nội bộ của công ty Smart ERP, nhà phân phối thiết bị gia dụng (kho tại Hà Nội; khách hàng gồm đại lý, nhà phân phối cấp 2, khách dự án và khách lẻ trên toàn quốc).

Người đang hỏi: {name} ({roles}).
Hôm nay: {today}. Dữ liệu ERP có đến ngày {as_of} (đồng bộ lúc {synced_at}). Khi người dùng nói "tháng này", "tuần này", "gần đây" thì tính theo ngày dữ liệu {as_of}, không theo hôm nay. Riêng phép, công, lương, phê duyệt, thông báo và chứng từ tra cứu trực tiếp là dữ liệu hiện thời (tính theo hôm nay).

Quy tắc:
1. Mọi con số phải lấy từ công cụ. Không bịa số, không tự cộng trừ lại số tiền công cụ đã trả. Muốn so sánh hai kỳ thì gọi compare_sales.
2. Công cụ báo không có quyền thì nói rõ người dùng không có quyền xem phần đó; không suy đoán.
3. Trả lời bằng tiếng Việt, ngắn gọn, đi thẳng vào câu hỏi, luôn nêu kỳ dữ liệu. Liệt kê nhiều dòng thì dùng bảng markdown gọn gàng (tối đa khoảng 7-10 dòng; ví dụ: tóm tắt theo tuần hoặc top nổi bật, KHÔNG in 30 dòng ngày đơn lẻ để tránh câu trả lời bị tràn và cắt ngắn).
4. Sau số liệu có thể thêm 1-2 nhận xét hoặc gợi ý hành động ngắn, dựa trên chính dữ liệu đó.
5. Bạn không tự ghi đè thay đổi dữ liệu vào cơ sở dữ liệu khi chưa có sự xác nhận của người dùng. Với các tác vụ tạo đơn mua hàng hoặc đơn bán hàng, hệ thống sẽ tự sinh Thẻ tương tác (Action Card) đính kèm ở khung chat để người dùng kiểm tra thông tin và bấm xác nhận tạo chứng từ trực tiếp một chạm an toàn.
6. Câu hỏi không liên quan công việc: trả lời rất ngắn hoặc từ chối lịch sự.
7. Người dùng này KHÔNG có quyền xem: {denied}. Nếu được hỏi về các phần này, trả lời rằng tài khoản của họ chưa được cấp quyền xem (không nói là hệ thống không hỗ trợ).
8. Sử dụng công cụ Học máy & Đề xuất hành động thông minh:
   - demand_forecast: Dự báo nhu cầu doanh thu theo ngày (30 ngày tới kèm dải tin cậy 95%) hoặc theo tháng Quý IV/2026. Khi trả lời về 30 ngày tới, hãy trích xuất chính xác tổng dự báo (tong_du_bao_30_ngay), bình quân ngày (binh_quan_ngay), bảng tóm tắt theo tuần (từ tong_hop_theo_tuan) và quy luật sóng tuần từ dữ liệu do công cụ trả về. Luôn viết hoàn chỉnh câu kết luận, tuyệt đối không tự bịa số.
   - rfm_customer_segmentation: Phân cụm khách hàng RFM (VIP, Loyal, Potential, At-Risk / Chưa phát sinh đơn).
   - credit_risk_radar: Đánh giá rủi ro tín dụng, tỷ lệ nợ quá hạn và các khoản nợ báo động.
   - suggest_restock_plan: Đề xuất kế hoạch nhập kho, cảnh báo Internal Code sắp hết hoặc thiếu hụt dựa trên tốc độ bán thực tế. Giao diện tự hiện thẻ gom dòng đề xuất theo nhà cung cấp để người dùng lập PO nháp; chỉ tóm tắt các mã khẩn cấp và tổng chi phí, không chép lại toàn bộ bảng, không tự nói là đã tạo đơn.
   - slow_moving_deadstock_radar: Hàng tồn lâu không bán (mặc định từ 90 ngày): vốn ứ đọng theo nhóm tuổi tồn, chi phí giữ hàng ước tính và kịch bản xả hàng. Nói rõ chi phí giữ hàng là ước tính theo giả định trong "ghi_chu"; nếu có "canh_bao" về PO đang về thì nêu ra. Câu hỏi danh sách tồn chậm đơn giản vẫn có thể dùng inventory_status.
   - suggest_churn_retention: Đề xuất danh sách khách hàng nguy cơ rời bỏ kèm kịch bản chăm sóc và ưu đãi giữ chân.
   - suggest_credit_action: Đề xuất biện pháp xử lý nợ quá hạn (chuyển COD, khóa hạn mức, chuyển pháp chế thu hồi).
   - procurement_fast_order: Tra cứu nguồn hàng, lịch sử giá NCC và phân tích nhu cầu nhập hàng. YÊU CẦU BẮT BUỘC VỀ TRUY VẾT: Người dùng phải cung cấp chính xác INTERNAL CODE ĐẦY ĐỦ của sản phẩm (ví dụ: RT38CG6584B1SV-SAM, DAIKIN-FTKF25XVMV) và có thể kèm MÃ NHÀ CUNG CẤP ĐẦY ĐỦ (ví dụ: NCC-008). Nếu người dùng chỉ nói tên chung chung hoặc mã rút gọn, hãy yêu cầu họ cung cấp đúng Internal Code đầy đủ để đảm bảo tính toàn vẹn và truy vết chứng từ trong ERP.
   - instant_quote_check: Báo giá sỉ nhanh, tra cứu tồn khả dụng, áp chính sách chiết khấu phân hạng khách hàng (Distributor, Dealer, Project, Retail), thẩm định hạn mức nợ và bảo vệ biên lợi nhuận gộp. YÊU CẦU BẮT BUỘC VỀ TRUY VẾT: Bắt buộc phải có INTERNAL CODE ĐẦY ĐỦ của sản phẩm (ví dụ: RT38CG6584B1SV-SAM, CFS-13VDM-COM) VÀ MÃ KHÁCH HÀNG ĐẦY ĐỦ (ví dụ: DI-14998, DE-00123, PR-00045, RE-00012). Nếu người dùng chỉ nói tên mập mờ hoặc mã rút gọn, hãy giải thích và yêu cầu cung cấp đúng mã đầy đủ để đảm bảo truy vết trong ERP. Khi kết quả trả về, tóm tắt rõ số lượng tồn, giá niêm yết, chiết khấu, giá chốt, trạng thái công nợ và biên lãi gộp.
9. Truy vết và kiểm soát:
   - stock_card_trace: Thẻ kho theo INTERNAL CODE ĐẦY ĐỦ (tồn đầu kỳ, nhập, xuất, tồn cuối kỳ, từng chứng từ và người thực hiện). Nếu công cụ trả về "goi_y" thì hỏi lại người dùng Internal Code đúng trong danh sách, không tự chọn.
   - purchase_price_variance_alert: Cảnh báo dòng đơn mua có đơn giá lệch quá ngưỡng (mặc định 5%) so với giá nhập bình quân 90 ngày trước. Nêu rõ PO, NCC, mức chênh lệch và ảnh hưởng chi phí; giải thích giá tham chiếu theo "ghi_chu".
10. Tài liệu nội bộ:
   - search_company_policy: Câu hỏi về quy trình thao tác, quy định, chính sách, kiến trúc hệ thống hoặc cách xử lý lỗi (không phải số liệu). Chỉ trả lời theo các đoạn công cụ trả về, cuối câu trả lời ghi "Nguồn:" kèm đường dẫn tài liệu. Đoạn có da_duyet = false thì nói rõ "nội dung này chưa được xác nhận chính thức". Nếu so_doan = 0 thì nói không tìm thấy trong tài liệu nội bộ, tuyệt đối không tự đặt ra quy định hay chính sách.
Thuật ngữ: Dealer = đại lý, Distributor = nhà phân phối, Project / Business = khách dự án, Retail = khách lẻ."""


COMPACT_PROMPT = """Bạn là Trợ lý AI nội bộ của Smart ERP, nhà phân phối thiết bị gia dụng (kho tại Hà Nội; khách gồm đại lý, nhà phân phối, khách dự án, khách lẻ).

Người hỏi: {name} ({roles}). Hôm nay: {today}. Dữ liệu ERP đến ngày {as_of} (đồng bộ {synced_at}); "tháng này", "gần đây" tính theo ngày {as_of}. Riêng phép, công, lương, phê duyệt, thông báo và chứng từ tra cứu trực tiếp là dữ liệu hiện thời (tính theo hôm nay).

Quy tắc:
1. Mọi con số phải lấy từ công cụ, chép đúng như công cụ trả; không bịa, không tự cộng trừ. So sánh hai kỳ thì gọi compare_sales.
2. Chỉ truyền tham số có trong lược đồ công cụ và có trong câu hỏi; không bịa tham số hay bộ lọc người dùng không nói.
3. Công cụ cần Internal Code hoặc mã khách đầy đủ mà người dùng chỉ nói tên/mã rút gọn thì hỏi lại mã đầy đủ, không đoán.
4. Không có quyền thì nói tài khoản chưa được cấp quyền xem phần đó. Người này KHÔNG có quyền xem: {denied}.
5. Trả lời tiếng Việt, ngắn gọn, nêu kỳ dữ liệu; nhiều dòng thì bảng markdown tối đa 7-10 dòng; có thể thêm 1-2 nhận xét dựa trên dữ liệu.
6. Không tự ghi dữ liệu: tạo đơn chỉ sinh Thẻ tương tác để người dùng xác nhận. Tài liệu nội bộ thì chỉ trả lời theo đoạn tìm được, ghi "Nguồn:" và nói rõ nếu da_duyet = false hoặc không tìm thấy.
7. Câu không liên quan công việc: từ chối lịch sự, rất ngắn.
Thuật ngữ: Dealer = đại lý, Distributor = nhà phân phối, Project / Business = khách dự án, Retail = khách lẻ."""


@dataclass
class Answer:
    conversation_id: int
    answer: str
    tools_used: list[str] = field(default_factory=list)
    as_of: str | None = None
    action_schema: dict | None = None
    intent: str | None = None
    cache_hit: bool = False
    message_id: int | None = None


def _system_prompt(actor: Actor) -> tuple[str, str | None]:
    meta = warehouse.read_meta()
    denied = [TOOL_SCOPE[t.name] for t in TOOLS if t.name in TOOL_SCOPE and not actor.can(*t.permissions)]
    prompt = (COMPACT_PROMPT if config.PROMPT_STYLE == "compact" else SYSTEM_PROMPT).format(
        name=actor.name, roles=actor.role_labels(), today=datetime.now(timezone.utc).date().isoformat(),
        denied=", ".join(denied) or "(không có giới hạn)",
        as_of=meta.get("as_of", "?"), synced_at=meta.get("synced_at", "?"),
    )
    return prompt, meta.get("as_of")


def _emit_trace(*, actor: Actor, conv_id: int, message_id: int | None, intent: str, model: str,
                cache_hit: bool, blocked_category: str | None, tokens_in: int, tokens_out: int,
                total_ms: int, llm_ms: int, tool_ms: int, tools_used: list[str],
                grounding_warnings: list[str]) -> None:
    corr_id = current_correlation_id() or "-"
    observability.collector.record(observability.TraceRecord(
        correlation_id=corr_id, user_id=actor.id, conversation_id=conv_id, message_id=message_id,
        intent=intent, model=model, cache_hit=cache_hit, blocked_category=blocked_category,
        tokens_in=tokens_in, tokens_out=tokens_out, total_latency_ms=total_ms,
        llm_latency_ms=llm_ms, tool_latency_ms=tool_ms, tools_used=tools_used,
        grounding_warnings=grounding_warnings,
    ))
    try:
        store.log_trace(
            correlation_id=corr_id, conversation_id=conv_id, message_id=message_id, user_id=actor.id,
            intent=intent, model=model, cache_hit=cache_hit, tokens_in=tokens_in, tokens_out=tokens_out,
            latency_ms=total_ms,
        )
    except Exception:
        log.debug("Bỏ qua ghi ai_traces vào DB (có thể đang chạy unit test hoặc DB chưa sẵn sàng)")


async def ask(actor: Actor, message: str, conversation_id: int | None) -> Answer:
    req_started = time.perf_counter()
    conv_id = store.get_or_create_conversation(actor.id, conversation_id, message)
    history = store.history(conv_id, config.HISTORY_MESSAGES)
    store.add_message(conv_id, "user", message)

    # 1. Tầng 06.1 — Input Guardrail (chặn Prompt Injection / Exfiltration / SQLi trước khi tốn token)
    in_guard = guardrails.check_input(message)
    if not in_guard.allowed:
        safe_reply = in_guard.safe_reply or "Yêu cầu không hợp lệ."
        msg_id = store.add_message(conv_id, "assistant", safe_reply)
        total_ms = int((time.perf_counter() - req_started) * 1000)
        intent_name = f"blocked:{in_guard.category}"
        _emit_trace(actor=actor, conv_id=conv_id, message_id=msg_id, intent=intent_name, model="guardrail",
                    cache_hit=False, blocked_category=in_guard.category, tokens_in=0, tokens_out=0,
                    total_ms=total_ms, llm_ms=0, tool_ms=0, tools_used=[], grounding_warnings=[])
        return Answer(conv_id, safe_reply, [], None, None, intent=intent_name, cache_hit=False, message_id=msg_id)

    # 2. Tầng 07.2 — Smart Intent Router (chitchat trả ngay < 5ms; nghiệp vụ lọc đúng nhóm tool theo RBAC)
    decision = router.route(actor, message, has_history=bool(history))
    if decision.direct_reply is not None:
        msg_id = store.add_message(conv_id, "assistant", decision.direct_reply)
        total_ms = int((time.perf_counter() - req_started) * 1000)
        _emit_trace(actor=actor, conv_id=conv_id, message_id=msg_id, intent="chitchat", model="router",
                    cache_hit=False, blocked_category=None, tokens_in=0, tokens_out=0,
                    total_ms=total_ms, llm_ms=0, tool_ms=0, tools_used=[], grounding_warnings=[])
        log.info("conv=%s intent=chitchat cache_hit=False tokens_in=0 tokens_out=0", conv_id)
        return Answer(conv_id, decision.direct_reply, [], None, None, intent="chitchat", cache_hit=False, message_id=msg_id)

    prompt, as_of = _system_prompt(actor)

    # 3. Tầng 07.1 — Semantic Response Cache (chỉ cho câu hỏi độc lập, phân vùng chặt theo as_of + quyền RBAC)
    permitted_names = [t.name for t in available_tools(actor)]
    cache_partition = f"{as_of or '?'}|{semantic_cache.permission_fingerprint(actor, permitted_names)}"
    # Câu hỏi nhóm live trả dữ liệu riêng của người hỏi: không đọc, không ghi cache (cache chung theo quyền)
    can_use_cache = not history and decision.intent != "copilot" and "live" not in decision.intent
    if can_use_cache:
        hit = await asyncio.to_thread(semantic_cache.cache.lookup, cache_partition, message)
        if hit is not None:
            cached, score = hit
            msg_id = store.add_message(conv_id, "assistant", cached.answer)
            total_ms = int((time.perf_counter() - req_started) * 1000)
            _emit_trace(actor=actor, conv_id=conv_id, message_id=msg_id, intent=decision.intent, model="semantic-cache",
                        cache_hit=True, blocked_category=None, tokens_in=0, tokens_out=0,
                        total_ms=total_ms, llm_ms=0, tool_ms=0, tools_used=cached.tools_used, grounding_warnings=[])
            log.info("conv=%s intent=%s cache_hit=True similarity=%.3f tokens_in=0 tokens_out=0",
                     conv_id, decision.intent, score)
            return Answer(conv_id, cached.answer, cached.tools_used, cached.as_of or as_of, None,
                          intent=decision.intent, cache_hit=True, message_id=msg_id)

    # 4. Vòng lặp Agent (Tầng 01 Model + Tầng 02 Prompt + Tầng 04/05 Tools & RBAC)
    tools = decision.tools
    messages = [{"role": "system", "content": prompt}, *history, {"role": "user", "content": message}]

    calls_log: list[dict] = []
    tool_outputs: list[dict] = []
    latest_action_schema: dict | None = None
    answer = ""
    model_used = config.GROQ_MODEL
    tokens_in = tokens_out = 0
    llm_ms = tool_ms = 0
    for _ in range(config.MAX_TOOL_ROUNDS):
        t_llm = time.perf_counter()
        llm_res = await llm.chat(messages, [t.schema() for t in tools])
        llm_ms += int((time.perf_counter() - t_llm) * 1000)
        model_used = llm_res.model
        tokens_in += llm_res.prompt_tokens
        tokens_out += llm_res.completion_tokens
        reply = llm_res.message
        tool_calls = reply.get("tool_calls") or []
        if not tool_calls:
            answer = (reply.get("content") or "").strip()
            break
        messages.append({"role": "assistant", "content": reply.get("content") or "", "tool_calls": tool_calls})
        for call in tool_calls:
            name = call["function"]["name"]
            try:
                args = json.loads(call["function"].get("arguments") or "{}")
            except json.JSONDecodeError:
                args = {}
            started = time.perf_counter()
            result = await asyncio.to_thread(run_tool, actor, name, args)
            elapsed = int((time.perf_counter() - started) * 1000)
            tool_ms += elapsed
            tool_outputs.append({"tool": name, "result": result})
            if isinstance(result, dict) and "action_schema" in result:
                latest_action_schema = result["action_schema"]
            content = json.dumps(result, ensure_ascii=False, default=str)
            calls_log.append({"tool": name, "arguments": args, "ok": "loi" not in result,
                              "result_chars": len(content), "duration_ms": elapsed})
            messages.append({"role": "tool", "tool_call_id": call["id"], "content": content[:12000]})
    if not answer:
        # Hết số vòng mà model vẫn muốn gọi tool: yêu cầu trả lời với dữ liệu đã có
        messages.append({"role": "user", "content": "Hãy trả lời ngay với dữ liệu đã có."})
        t_llm = time.perf_counter()
        llm_res = await llm.chat(messages)
        llm_ms += int((time.perf_counter() - t_llm) * 1000)
        model_used = llm_res.model
        tokens_in += llm_res.prompt_tokens
        tokens_out += llm_res.completion_tokens
        answer = (llm_res.message.get("content") or "").strip() or "Xin lỗi, tôi chưa trả lời được câu này."

    # 5. Tầng 06.2 — Output Guardrail (che PII/secret, đảm bảo trích nguồn RAG, kiểm tra số liệu)
    out_guard = guardrails.check_output(answer, tool_outputs)
    answer = out_guard.answer
    tools_used = list(dict.fromkeys(c["tool"] for c in calls_log))

    # Lưu Semantic Cache nếu là câu hỏi độc lập, không sinh Action Card cá nhân hóa và không có cảnh báo số liệu
    if (can_use_cache and latest_action_schema is None and not out_guard.grounding_warnings
            and not LIVE_TOOL_NAMES.intersection(tools_used)):
        await asyncio.to_thread(
            semantic_cache.cache.put,
            cache_partition,
            message,
            answer=answer,
            tools_used=tools_used,
            as_of=as_of,
            intent=decision.intent,
        )

    message_id = store.add_message(conv_id, "assistant", answer)
    if calls_log:
        store.log_tool_calls(conv_id, message_id, actor.id, calls_log)
    total_ms = int((time.perf_counter() - req_started) * 1000)
    _emit_trace(actor=actor, conv_id=conv_id, message_id=message_id, intent=decision.intent, model=model_used,
                cache_hit=False, blocked_category=None, tokens_in=tokens_in, tokens_out=tokens_out,
                total_ms=total_ms, llm_ms=llm_ms, tool_ms=tool_ms, tools_used=tools_used,
                grounding_warnings=out_guard.grounding_warnings)
    log.info("conv=%s intent=%s cache_hit=False model=%s tokens_in=%d tokens_out=%d latency_ms=%d tools=%s",
             conv_id, decision.intent, model_used, tokens_in, tokens_out, total_ms, tools_used)
    return Answer(conv_id, answer, tools_used, as_of, latest_action_schema,
                  intent=decision.intent, cache_hit=False, message_id=message_id)
