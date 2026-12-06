<template>
  <div class="h-full flex flex-col min-h-0">
    <div ref="scroller" class="flex-1 overflow-y-auto bg-slate-50/50" :class="large ? 'px-6 py-6' : 'px-3 py-3'">
      <div :class="large ? 'max-w-4xl mx-auto space-y-5' : 'space-y-3'">
        <div v-if="!ai.messages.length" :class="large ? 'pt-10' : 'pt-4'">
          <div v-if="large" class="flex flex-col items-center text-center mb-6">
            <span class="w-14 h-14 rounded-full bg-slate-100 text-indigo-600 flex items-center justify-center mb-3">
              <i class="pi pi-sparkles text-2xl"></i>
            </span>
            <div class="text-lg font-semibold text-slate-800">Xin chào {{ firstName }}</div>
            <p class="text-sm text-slate-500 m-0 mt-1">Hỏi về doanh số, tồn kho, mua hàng, công nợ... Trợ lý chỉ đọc dữ liệu theo quyền của bạn.</p>
          </div>
          <div v-else class="text-xs text-slate-600 mb-2">Xin chào {{ firstName }}, bạn có thể hỏi ví dụ:</div>
          <div :class="large ? 'grid grid-cols-1 md:grid-cols-2 gap-2' : 'flex flex-col gap-1.5'">
            <Button
              v-for="s in suggestions"
              :key="s"
              type="button"
              severity="secondary"
              outlined
              :size="large ? 'small' : 'small'"
              class="!justify-start !text-left !font-normal !rounded-[6px] !bg-white !border-slate-200 !text-slate-700 hover:!bg-slate-50"
              :class="large ? '!text-sm !px-4 !py-3' : '!text-xs !px-3 !py-2'"
              :label="s"
              @click="send(s)"
            />
          </div>
        </div>

        <div v-for="(m, idx) in ai.messages" :key="idx" class="flex" :class="m.role === 'user' ? 'justify-end' : 'justify-start'">
          <div
            v-if="m.role === 'user'"
            class="max-w-[85%] rounded-[6px] bg-indigo-600 text-white whitespace-pre-wrap break-words"
            :class="textSize"
          >{{ m.content }}</div>
          <div
            v-else
            class="rounded-[6px] bg-white border border-slate-200 text-slate-800 break-words"
            :class="[textSize, large ? 'max-w-full w-full' : 'max-w-[95%]']"
          >
            <div v-if="m.error" class="text-rose-600 flex items-start gap-1.5">
              <i class="pi pi-exclamation-circle mt-0.5"></i><span>{{ m.content }}</span>
            </div>
            <div v-else class="leading-relaxed" :class="large ? 'ai-answer-lg' : ''" v-html="renderMarkdown(m.content)"></div>

            <!-- Generative UI Action Cards -->
            <ProcurementActionCard
              v-if="m.action_schema && m.action_schema.action_type === 'ACTION_CARD_PROCUREMENT' && !m.action_dismissed"
              :action="m.action_schema"
              @dismiss="m.action_dismissed = true"
            />
            <SalesActionCard
              v-else-if="m.action_schema && m.action_schema.action_type === 'ACTION_CARD_SALES_ORDER' && !m.action_dismissed"
              :action="m.action_schema"
              @dismiss="m.action_dismissed = true"
            />
            <RestockPlanActionCard
              v-else-if="m.action_schema && m.action_schema.action_type === 'ACTION_CARD_RESTOCK_PLAN' && !m.action_dismissed"
              :action="m.action_schema"
              @dismiss="m.action_dismissed = true"
            />

            <div v-if="m.tools?.length || (m.id && !m.error)" class="mt-2 flex items-center justify-between gap-2 text-slate-400" :class="large ? 'text-xs' : 'text-[10px]'">
              <span v-if="m.tools?.length" class="truncate">Nguồn: {{ m.tools.map((t) => TOOL_LABELS[t] || t).join(', ') }}</span>
              <span v-else></span>
              <div v-if="m.id && !m.error" class="flex items-center gap-1 shrink-0">
                <Button
                  icon="pi pi-thumbs-up"
                  text
                  size="small"
                  aria-label="Hài lòng"
                  :class="m.rating === 1 ? '!text-indigo-600' : '!text-slate-400'"
                  class="!w-6 !h-6 !p-0"
                  v-tooltip.top="'Hữu ích'"
                  @click="rate(m, 1)"
                />
                <Button
                  icon="pi pi-thumbs-down"
                  text
                  size="small"
                  aria-label="Chưa hài lòng"
                  :class="m.rating === -1 ? '!text-rose-600' : '!text-slate-400'"
                  class="!w-6 !h-6 !p-0"
                  v-tooltip.top="'Chưa chính xác'"
                  @click="rate(m, -1)"
                />
              </div>
            </div>
          </div>
        </div>

        <div v-if="ai.sending" class="flex justify-start">
          <div class="rounded-[6px] bg-white border border-slate-200 text-slate-500 flex items-center gap-2" :class="textSize">
            <i class="pi pi-spin pi-spinner text-indigo-600"></i> Đang tra cứu dữ liệu...
          </div>
        </div>
      </div>
    </div>

    <form class="border-t border-slate-200 shrink-0 bg-white" :class="large ? 'p-4' : 'p-2'" @submit.prevent="send()">
      <div class="flex items-end gap-2" :class="large ? 'max-w-4xl mx-auto' : ''">
        <Textarea
          ref="input"
          v-model="draft"
          :rows="large ? 2 : 1"
          auto-resize
          maxlength="2000"
          placeholder="Nhập câu hỏi... (Enter để gửi, Shift+Enter xuống dòng)"
          class="flex-1 rounded-[6px]"
          :class="large ? 'text-sm max-h-48' : 'text-xs max-h-28'"
          :disabled="ai.sending"
          @keydown.enter.exact.prevent="send()"
        />
        <Button
          type="submit"
          icon="pi pi-send"
          :size="large ? undefined : 'small'"
          :label="large ? 'Gửi' : undefined"
          :disabled="!draft.trim() || ai.sending"
        />
      </div>
    </form>
  </div>
</template>

<script setup>
import { computed, nextTick, onMounted, ref, watch } from 'vue';
import Button from 'primevue/button';
import Textarea from 'primevue/textarea';
import { useToast } from 'primevue/usetoast';
import { useAiStore } from '../../stores/aiStore';
import { hasPermission, canView } from '../../utils/rbac';
import { renderMarkdown } from './aiMarkdown';
import ProcurementActionCard from './ProcurementActionCard.vue';
import SalesActionCard from './SalesActionCard.vue';
import RestockPlanActionCard from './RestockPlanActionCard.vue';

const props = defineProps({
  currentUser: { type: Object, default: null },
  large: { type: Boolean, default: false }
});

const TOOL_LABELS = {
  sales_report: 'Báo cáo doanh số',
  compare_sales: 'So sánh doanh số',
  inventory_status: 'Tồn kho',
  product_info: 'Danh mục sản phẩm',
  product_trend: 'Xu hướng sản phẩm',
  customer_info: 'Khách hàng',
  receivables_report: 'Công nợ',
  purchase_report: 'Mua hàng',
  supplier_info: 'Nhà cung cấp',
  stock_card_trace: 'Thẻ kho',
  purchase_price_variance_alert: 'Biến động giá mua',
  order_list: 'Đơn bán hàng',
  demand_forecast: 'Dự báo doanh số ML',
  rfm_customer_segmentation: 'Phân cụm khách hàng RFM',
  credit_risk_radar: 'Đánh giá rủi ro tín dụng',
  suggest_restock_plan: 'Kế hoạch nhập kho tự động',
  slow_moving_deadstock_radar: 'Hàng tồn chậm luân chuyển',
  search_company_policy: 'Tài liệu nội bộ',
  suggest_churn_retention: 'Kế hoạch giữ chân khách hàng',
  suggest_credit_action: 'Đề xuất xử lý công nợ',
  procurement_fast_order: 'Nguồn hàng & Đặt mua nhanh',
  instant_quote_check: 'Báo giá sỉ & Kiểm tra tín dụng',
  supplier_scorecard_evaluate: 'Xếp hạng KPI/SLA nhà cung cấp',
  resolve_matching_discrepancy: 'Đối soát sai lệch PO ↔ Nhập kho',
  inter_warehouse_transfer_plan: 'Đề xuất điều chuyển liên kho',
  warehouse_slotting_rebalance: 'Phân loại ABC & Vị trí kho',
  cycle_count_dispatcher: 'Lệnh kiểm kê đột xuất',
  create_sales_order_nlp: 'Lên đơn bán hàng đa dòng',
  suggest_accessory_bundle: 'Gợi ý bán kèm phụ kiện',
  credit_risk_precheck: 'Thẩm định tín dụng trước xuất',
  cash_flow_forecast_30d: 'Dự báo dòng tiền 30 ngày',
  ledger_subledger_reconcile: 'Đối soát sổ cái & sổ chi tiết',
  executive_root_cause_bi: 'Phân tích nguyên nhân biến động BI',
  eoffice_doc_summarizer_dispatch: 'Tóm tắt tờ trình & Tuyến duyệt'
};

const ai = useAiStore();
const toast = useToast();
const draft = ref('');
const scroller = ref(null);
const input = ref(null);

const textSize = computed(() => (props.large ? 'text-sm px-4 py-3' : 'text-xs px-3 py-2'));
const firstName = computed(() => (props.currentUser?.name || '').split(' ').pop());

// Gợi ý câu hỏi theo quyền của người dùng
const suggestions = computed(() => {
  const u = props.currentUser;
  const list = [];
  if (canView('order', u) || hasPermission('report.view', u)) {
    list.push('Doanh thu tháng 9 theo ngành hàng so với tháng 8?');
    list.push('Top 5 đại lý mua nhiều nhất quý 3?');
  }
  if (canView('inventory', u)) list.push('Những mã nào sắp hết hàng cần nhập thêm?');
  if (canView('finance', u)) list.push('Khách nào đang nợ quá hạn nhiều nhất?');
  if (canView('purchase', u)) list.push('Nhà cung cấp nào hay giao trễ nhất?');
  if (canView('catalog', u)) list.push('Tra cứu giá và tồn kho điều hòa Daikin 1 HP');
  return list.slice(0, props.large ? 6 : 5);
});

async function scrollToEnd() {
  await nextTick();
  if (scroller.value) scroller.value.scrollTop = scroller.value.scrollHeight;
}

function focus() {
  nextTick(() => (input.value?.$el || input.value)?.focus?.());
}

async function rate(message, rating) {
  try {
    await ai.rateMessage(message, rating);
    toast.add({
      severity: 'info',
      summary: 'Đã ghi nhận đánh giá',
      detail: rating === 1 ? 'Cảm ơn phản hồi tích cực của bạn.' : 'Cảm ơn góp ý, nhóm kỹ thuật sẽ kiểm tra để cải thiện.',
      life: 2500
    });
  } catch (e) {
    toast.add({ severity: 'error', summary: 'Không lưu được đánh giá', detail: e.message, life: 4000 });
  }
}

async function send(text) {
  const message = (text ?? draft.value).trim();
  if (!message || ai.sending) return;
  draft.value = '';
  const pending = ai.send(message);
  scrollToEnd();
  await pending;
  scrollToEnd();
  focus();
}

watch(() => ai.messages.length, scrollToEnd);
watch(() => ai.conversationId, () => { scrollToEnd(); focus(); });

onMounted(() => {
  scrollToEnd();
  focus();
});

defineExpose({ focus });
</script>

<style scoped>
.ai-answer-lg :deep(table) {
  font-size: 13px;
}
</style>
