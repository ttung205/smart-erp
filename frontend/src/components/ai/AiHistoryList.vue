<template>
  <div class="overflow-y-auto">
    <div v-if="ai.loadingHistory && !ai.history.length" class="p-6 text-center text-xs text-slate-500">
      <i class="pi pi-spin pi-spinner"></i>
    </div>
    <div v-else-if="!ai.history.length" class="p-6 text-center text-xs text-slate-500">Chưa có cuộc trò chuyện nào.</div>
    <div
      v-for="c in ai.history"
      :key="c.id"
      class="group px-3 py-2.5 border-b border-slate-100 cursor-pointer flex items-center gap-2"
      :class="c.id === ai.conversationId ? 'bg-slate-100' : 'hover:bg-slate-50'"
      @click="emit('select', c.id)"
    >
      <i class="pi pi-comment text-xs" :class="c.id === ai.conversationId ? 'text-indigo-600' : 'text-slate-400'"></i>
      <div class="flex-1 min-w-0">
        <div class="text-xs text-slate-800 truncate">{{ c.title }}</div>
        <div class="text-[10px] text-slate-400">{{ formatTime(c.updated_at) }}</div>
      </div>
      <Button
        icon="pi pi-trash"
        severity="danger"
        text
        size="small"
        aria-label="Xóa hội thoại"
        class="!w-7 !h-7 !p-0 opacity-0 group-hover:opacity-100"
        v-tooltip.left="'Xóa'"
        @click.stop="remove(c.id)"
      />
    </div>
  </div>
</template>

<script setup>
import Button from 'primevue/button';
import { useToast } from 'primevue/usetoast';
import { useAiStore } from '../../stores/aiStore';

const emit = defineEmits(['select', 'removed']);
const ai = useAiStore();
const toast = useToast();

// Hiển thị giờ địa phương từ ISO 8601 UTC (2026-10-05T14:30:00Z) hoặc định dạng cũ
const formatTime = (value) => {
  if (!value) return '';
  const date = new Date(value.includes('T') ? value : value.replace(' ', 'T') + 'Z');
  if (Number.isNaN(date.getTime())) return value;
  return new Intl.DateTimeFormat('vi-VN', {
    day: '2-digit', month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false
  }).format(date);
};

async function remove(id) {
  try {
    await ai.removeConversation(id);
    emit('removed', id);
  } catch (e) {
    toast.add({ severity: 'error', summary: 'Lỗi', detail: e.message, life: 4000 });
  }
}
</script>
