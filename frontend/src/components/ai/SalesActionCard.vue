<template>
  <div class="mt-3 rounded-[6px] border border-slate-200 bg-white p-4 text-slate-700">
    <div class="flex items-start justify-between gap-2 border-b border-slate-200 pb-3">
      <div class="flex flex-col gap-1">
        <div class="flex flex-wrap items-center gap-2">
          <Tag value="Trợ lý AI" severity="info" class="rounded-[6px]" />
          <span class="text-xs text-slate-500">KH {{ action.customer_code }} ({{ action.customer_type }})</span>
          <span class="text-xs text-slate-500">· Internal Code {{ action.sku }}</span>
        </div>
        <span class="text-sm font-semibold text-slate-900">{{ action.customer_name }}</span>
        <span class="text-xs text-slate-500">{{ action.product_name }}</span>
      </div>
      <Button v-if="!submitted" icon="pi pi-times" severity="secondary" text size="small" aria-label="Đóng thẻ" @click="$emit('dismiss')" />
    </div>

    <div v-if="submitted" class="flex flex-col gap-3 pt-3">
      <Message severity="success" :closable="false">
        {{ createdType === 'ORDER' ? 'Đã tạo đơn bán nháp' : 'Đã tạo báo giá nháp' }}
        <strong>{{ createdDocNumber || `#${createdDocId}` }}</strong> cho {{ action.customer_name }}.
        <router-link :to="createdType === 'ORDER' ? '/sales/orders' : '/sales/quotations'" class="font-medium text-indigo-600">
          {{ createdType === 'ORDER' ? 'Mở danh sách đơn bán' : 'Mở danh sách báo giá' }}
        </router-link>
      </Message>
    </div>

    <div v-else class="flex flex-col gap-4 pt-3">
      <div class="flex flex-wrap gap-2">
        <Tag
          :value="action.is_stock_sufficient ? 'Đủ tồn kho khả dụng' : 'Thiếu hụt tồn kho'"
          :severity="action.is_stock_sufficient ? 'success' : 'danger'"
          :icon="action.is_stock_sufficient ? 'pi pi-check-circle' : 'pi pi-exclamation-triangle'"
          class="rounded-[6px]"
        />
        <Tag
          :value="action.is_credit_ok ? 'Hạn mức tín dụng an toàn' : 'Có nợ quá hạn hoặc vượt hạn mức'"
          :severity="action.is_credit_ok ? 'success' : 'danger'"
          :icon="action.is_credit_ok ? 'pi pi-credit-card' : 'pi pi-exclamation-circle'"
          class="rounded-[6px]"
        />
        <Tag :value="marginLabel" :severity="marginSeverity" icon="pi pi-percentage" class="rounded-[6px]" />
      </div>

      <div class="grid grid-cols-1 gap-4 sm:grid-cols-2">
        <div class="flex flex-col gap-2">
          <label class="text-xs text-slate-500">Số lượng đặt bán ({{ action.unit || 'Bộ' }})</label>
          <InputNumber v-model="quantity" :min="1" show-buttons button-layout="horizontal" size="small" input-class="w-full text-center" fluid />
        </div>
        <div class="flex flex-col gap-2">
          <label class="text-xs text-slate-500">Tỷ lệ chiết khấu (%)</label>
          <InputNumber
            v-model="discountPercent"
            :min="0"
            :max="50"
            :step="0.5"
            :min-fraction-digits="0"
            :max-fraction-digits="1"
            suffix="%"
            size="small"
            input-class="w-full text-right"
            fluid
          />
        </div>
      </div>

      <Message v-if="liveMarginStatus === 'LO_VON'" severity="error" :closable="false">
        Đơn giá chốt ({{ formatCurrency(discountedUnitPrice) }}) thấp hơn giá vốn ({{ formatCurrency(costPrice) }}), biên lãi {{ liveGrossMarginPct }}%.
      </Message>
      <Message v-else-if="liveMarginStatus === 'CANH_BAO_BIEN_THAP'" severity="warn" :closable="false">
        Biên lợi nhuận gộp {{ liveGrossMarginPct }}% thấp hơn ngưỡng sàn {{ marginFloorPct }}%. Cần Trưởng phòng kinh doanh duyệt ngoại lệ.
      </Message>

      <div class="flex flex-col items-end gap-1 border-t border-slate-200 pt-3 text-xs">
        <span>Giá niêm yết: {{ formatCurrency(action.list_price) }} · đơn giá chốt: <strong class="text-slate-900">{{ formatCurrency(discountedUnitPrice) }}</strong></span>
        <span>Tạm tính: {{ formatCurrency(subtotal) }} · VAT {{ Math.round(vatRate * 100) }}%: {{ formatCurrency(vatAmount) }}</span>
        <span class="text-sm">Tổng thanh toán: <strong class="text-slate-900">{{ formatCurrency(totalAmount) }}</strong></span>
      </div>

      <Message v-if="!action.can_execute || !canCreateQuotation" severity="warn" :closable="false" icon="pi pi-lock">
        <span v-if="!action.can_execute && !canCreateQuotation">
          Tài khoản chưa có quyền order.create và quotation.create nên chỉ xem được báo giá. Liên hệ quản trị để được cấp quyền.
        </span>
        <span v-else-if="!action.can_execute">
          Tài khoản chưa có quyền order.create để tạo đơn bán hàng.
        </span>
        <span v-else>
          Tài khoản chưa có quyền quotation.create để lập báo giá.
        </span>
      </Message>

      <div class="flex flex-wrap justify-end gap-2 border-t border-slate-200 pt-3">
        <Button label="Bỏ qua" severity="secondary" outlined size="small" @click="$emit('dismiss')" />
        <Button
          label="Lập báo giá"
          icon="pi pi-file-edit"
          severity="secondary"
          outlined
          size="small"
          :loading="isSubmitting && createdType === 'QUOTATION'"
          :disabled="isSubmitting || !canCreateQuotation"
          @click="submitCreate('QUOTATION')"
        />
        <Button
          label="Tạo đơn bán nháp"
          icon="pi pi-shopping-bag"
          size="small"
          :loading="isSubmitting && createdType === 'ORDER'"
          :disabled="isSubmitting || !action.can_execute"
          @click="submitCreate('ORDER')"
        />
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, ref } from 'vue';
import Button from 'primevue/button';
import InputNumber from 'primevue/inputnumber';
import Message from 'primevue/message';
import Tag from 'primevue/tag';
import { useToast } from 'primevue/usetoast';
import { salesApi } from '../../api/sales.api';

const props = defineProps({
  action: { type: Object, required: true }
});

const emit = defineEmits(['order-created', 'dismiss']);
const toast = useToast();

const quantity = ref(props.action.quantity || 1);
const discountPercent = ref(props.action.discount_percent || 0);
const isSubmitting = ref(false);
const submitted = ref(false);
const createdType = ref('');
const createdDocId = ref(null);
const createdDocNumber = ref('');

const vatRate = computed(() => Number(props.action.vat_rate ?? 0.08));
const marginFloorPct = computed(() => Number(props.action.margin_floor_pct ?? 5.0));
const canCreateQuotation = computed(() => props.action.can_create_quotation ?? props.action.can_execute);

const costPrice = computed(() => {
  if (props.action.cost_price != null) return Number(props.action.cost_price);
  const baseUnit = Number(props.action.unit_price || 0);
  const baseMargin = Number(props.action.gross_margin_pct || 0);
  return baseUnit > 0 ? Math.round(baseUnit * (1 - baseMargin / 100)) : 0;
});

const discountedUnitPrice = computed(() => {
  const listPrice = Number(props.action.list_price || 0);
  const pct = Number(discountPercent.value) || 0;
  return Math.round(listPrice * (1.0 - pct / 100.0));
});

const subtotal = computed(() => discountedUnitPrice.value * (Number(quantity.value) || 0));
const vatAmount = computed(() => Math.round(subtotal.value * vatRate.value));
const totalAmount = computed(() => subtotal.value + vatAmount.value);

const liveGrossMarginPct = computed(() => {
  if (discountedUnitPrice.value <= 0) return 0;
  return Math.round(((discountedUnitPrice.value - costPrice.value) / discountedUnitPrice.value) * 1000) / 10;
});

const liveMarginStatus = computed(() => {
  if (discountedUnitPrice.value < costPrice.value) return 'LO_VON';
  if (liveGrossMarginPct.value < marginFloorPct.value) return 'CANH_BAO_BIEN_THAP';
  return 'AN_TOAN';
});

const marginSeverity = computed(() => {
  if (liveMarginStatus.value === 'LO_VON') return 'danger';
  if (liveMarginStatus.value === 'CANH_BAO_BIEN_THAP') return 'warn';
  return 'success';
});

const marginLabel = computed(() => {
  if (liveMarginStatus.value === 'LO_VON') return `LO_VON: Bán lỗ ${liveGrossMarginPct.value}%`;
  if (liveMarginStatus.value === 'CANH_BAO_BIEN_THAP') return `Biên lãi thấp: ${liveGrossMarginPct.value}%`;
  return `Biên lãi gộp: ${liveGrossMarginPct.value}%`;
});

function formatCurrency(val) {
  return new Intl.NumberFormat('vi-VN', { style: 'currency', currency: 'VND', maximumFractionDigits: 0 }).format(val || 0);
}

async function submitCreate(type) {
  if (!quantity.value || quantity.value < 1) {
    toast.add({ severity: 'warn', summary: 'Số lượng không hợp lệ', detail: 'Số lượng đặt bán phải lớn hơn 0.', life: 3000 });
    return;
  }

  isSubmitting.value = true;
  createdType.value = type;

  try {
    if (type === 'ORDER') {
      const res = await salesApi.createOrder({
        customer_id: Number(props.action.customer_id),
        items: [{
          product_id: Number(props.action.product_id),
          sku: props.action.sku,
          quantity: Number(quantity.value),
          selling_price: discountedUnitPrice.value,
          vat_percent: Math.round(vatRate.value * 100)
        }]
      });
      const data = res?.data || res;
      createdDocId.value = data?.id;
      createdDocNumber.value = data?.order_number || '';
      submitted.value = true;
      toast.add({
        severity: 'success',
        summary: 'Đã tạo đơn bán nháp',
        detail: `Đơn ${createdDocNumber.value || `#${createdDocId.value}`} cho ${props.action.customer_name}.`,
        life: 5000
      });
      emit('order-created', data);
    } else {
      const res = await salesApi.createQuotation({
        customer_id: Number(props.action.customer_id),
        currency: 'VND',
        exchange_rate: 1.0,
        items: [{
          product_id: Number(props.action.product_id),
          sku: props.action.sku,
          quantity: Number(quantity.value),
          unit_price: discountedUnitPrice.value,
          discount_percent: Number(discountPercent.value) || 0
        }]
      });
      const data = res?.data || res;
      createdDocId.value = data?.id;
      createdDocNumber.value = data?.quotation_number || '';
      submitted.value = true;
      toast.add({
        severity: 'success',
        summary: 'Đã tạo báo giá nháp',
        detail: `Báo giá ${createdDocNumber.value || `#${createdDocId.value}`} cho ${props.action.customer_name}.`,
        life: 5000
      });
      emit('order-created', data);
    }
  } catch (err) {
    toast.add({
      severity: 'error',
      summary: 'Không tạo được chứng từ',
      detail: err.message || 'Tạo chứng từ bán hàng thất bại. Kiểm tra quyền hạn và dữ liệu rồi thử lại.',
      life: 5000
    });
  } finally {
    isSubmitting.value = false;
  }
}
</script>
