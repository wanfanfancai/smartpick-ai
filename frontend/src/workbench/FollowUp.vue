<script setup lang="ts">
import { computed, ref, onMounted } from "vue";
import { api } from "../shared/api";
import { money, type Product, type Visit } from "../shared/types";
const props = defineProps<{ visit: Visit; product: Product }>();
const emit = defineEmits<{ message: [text: string] }>();
const notes = ref<{ id: string; note: string; created: number }[]>([]),
  text = ref(""),
  busy = ref(false);
const endpoint = "staff/" + props.visit.s + "/notes/" + props.visit.id;
const advice = computed(() => {
  const { visit, product } = props;
  if (!product.stock)
    return "预约款目前没有现货，请先核实调货时间，再征求顾客是否愿意更换机型。";
  if (product.price !== visit.price)
    return (
      "当前报价 " +
      money(product.price) +
      "，与预约记录不一致。请先说明价格变动，再确认到店意愿。"
    );
  if (visit.summary.includes("旧机"))
    return "安排旧机验机，核对外观、电池和功能。旧机抵扣以现场复核为准。";
  if (visit.summary.includes("拍照"))
    return "准备同一场景的对比样张，请顾客体验人像、夜景与变焦效果。";
  if (visit.summary.includes("续航"))
    return "了解日常亮屏与充电习惯，说明视频播放测试时长与实际续航的区别。";
  return "先核对容量和预算，再现场演示顾客最常用的功能。";
});
const draft = ref("");
const draftMode = ref("");
async function suggest() {
  busy.value = true;
  try {
    const res = await api<{ mode: string; text: string }>(
      "staff/" + props.visit.s + "/draft/" + props.visit.id,
      {},
    );
    draft.value = res.text;
    draftMode.value = res.mode;
  } catch (e) {
    emit("message", String(e));
  } finally {
    busy.value = false;
  }
}
async function copyDraft() {
  try {
    await navigator.clipboard.writeText(draft.value);
    emit("message", "已复制，请核对后使用");
  } catch {
    emit("message", "请手动复制草稿");
  }
}
async function load() {
  try {
    notes.value = await api(endpoint);
  } catch (e) {
    emit("message", String(e));
  }
}
async function save() {
  busy.value = true;
  try {
    await api(endpoint, { note: text.value });
    text.value = "";
    await load();
  } catch (e) {
    emit("message", String(e));
  } finally {
    busy.value = false;
  }
}
onMounted(load);
</script>
<template>
  <h3>{{ visit.nick }} · {{ product.name }}</h3>
  <p>{{ visit.summary || "到店体验" }}</p>
  <div class="inspection">
    <b>接待建议 · 业务规则</b>
    <p>{{ advice }}</p>
  </div>
  <button class="plain" :disabled="busy" @click="suggest">
    {{ busy ? "处理中…" : "生成邀约草稿" }}
  </button>
  <div v-if="draft" class="info">
    <small>{{ draftMode }} · 仅供编辑，不会自动发送</small>
    <textarea v-model="draft" rows="3" aria-label="邀约草稿" />
    <button @click="copyDraft">复制草稿</button>
  </div>
  <form @submit.prevent="save">
    <textarea
      v-model.trim="text"
      placeholder="记录沟通结果和下一步安排，请勿填写联系方式"
      required
      maxlength="300"
      rows="3"
    /><button class="primary" :disabled="busy || !text">保存跟进记录</button>
  </form>
  <div v-for="entry in notes" :key="entry.id" class="info">
    <small>{{ new Date(entry.created).toLocaleString("zh-CN") }}</small>
    <p style="overflow-wrap: anywhere">{{ entry.note }}</p>
  </div>
</template>
