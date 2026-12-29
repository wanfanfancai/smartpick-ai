<script setup lang="ts">
import { onMounted, ref } from "vue";
import { api } from "../shared/api";

const props = defineProps<{ storeId: number }>();
type Entry = {
  created: number;
  username: string;
  action: string;
  target: string;
  request_id: string;
};
const entries = ref<Entry[]>([]);
const loading = ref(false);
const error = ref("");
const labels: Record<string, string> = {
  "offer.update": "更新商品",
  "stock.import": "导入库存",
  "visit.note": "添加预约备注",
  "knowledge.upload": "上传资料",
  "knowledge.publish": "发布资料",
  "knowledge.archive": "下架资料",
  "knowledge.embed": "更新向量索引",
  "handoff.classify": "分类转交问题",
  "handoff.retest": "复测转交问题",
  "handoff.review": "人工核对复测结果",
};
async function refresh() {
  loading.value = true;
  error.value = "";
  try {
    entries.value = await api<Entry[]>("staff/" + props.storeId + "/audit");
  } catch (err) {
    error.value = err instanceof Error ? err.message : "无法读取审计记录";
  } finally {
    loading.value = false;
  }
}
onMounted(refresh);
</script>

<template>
  <section class="box pane">
    <div class="between">
      <h3>本店最近 100 条操作</h3>
      <button :disabled="loading" @click="refresh">刷新审计</button>
    </div>
    <p v-if="error" role="alert">{{ error }}</p>
    <p v-else-if="!entries.length && !loading">暂无操作记录。</p>
    <div
      v-for="entry in entries"
      :key="entry.request_id + entry.action"
      class="info"
    >
      <strong>{{
        labels[entry.action] ?? entry.action.replace(/^visit\./, "预约 · ")
      }}</strong>
      <p>
        {{ entry.username }} ·
        {{ new Date(entry.created).toLocaleString("zh-CN") }}
      </p>
      <small class="audit-id"
        >对象 {{ entry.target }} · 请求 {{ entry.request_id }}</small
      >
    </div>
  </section>
</template>

<style scoped>
.audit-id {
  overflow-wrap: anywhere;
}
</style>
