<script setup lang="ts">
import { computed, reactive, ref, watch } from "vue";
import { Camera, RefreshCw, ArrowRight, ShieldCheck } from "lucide-vue-next";
import { api } from "../shared/api";
import { money, type Product } from "../shared/types";
import Device from "../shared/Device.vue";

const props = defineProps<{
  storeId: number;
  items: Product[];
  live: boolean;
}>();
const emit = defineEmits<{
  book: [product: Product, summary: string];
  message: [text: string];
}>();
const condition = reactive({
  model: 13,
  capacity: 128,
  battery: 86,
  wear: "外观完好",
  functional: true,
});
const selected = ref(
  props.items.find((p) => p.stock && p.name === "iPhone 17")?.id ??
    props.items.find((p) => p.stock)?.id,
);
const target = computed(() =>
  props.items.find((p) => p.id === selected.value && p.stock),
);
const quote = ref<{
  base: number;
  wear: number;
  battery: number;
  credit: number | null;
}>();
const preview = ref(""),
  analysis = ref(""),
  consent = ref(false),
  busy = ref(false);
let sequence = 0;
watch(
  condition,
  async () => {
    const revision = ++sequence;
    quote.value = undefined;
    try {
      const result = await api<NonNullable<typeof quote.value>>(
        "shop/" + props.storeId + "/estimate",
        condition,
      );
      if (revision === sequence) quote.value = result;
    } catch {
      emit("message", "估价服务暂不可用");
    }
  },
  { immediate: true },
);
async function upload(event: Event) {
  const input = event.target as HTMLInputElement;
  const file = input.files?.[0];
  if (!file) return;
  input.value = "";
  preview.value = "";
  analysis.value = "";
  consent.value = false;
  if (file.size > 8 * 1024 * 1024)
    return emit("message", "请选择小于 8 MB 的照片");
  try {
    const bitmap = await createImageBitmap(file);
    const ratio = Math.min(1, 960 / Math.max(bitmap.width, bitmap.height));
    const canvas = document.createElement("canvas");
    canvas.width = Math.round(bitmap.width * ratio);
    canvas.height = Math.round(bitmap.height * ratio);
    canvas
      .getContext("2d")!
      .drawImage(bitmap, 0, 0, canvas.width, canvas.height);
    bitmap.close();
    preview.value = canvas.toDataURL("image/jpeg", 0.78);
  } catch {
    emit("message", "无法读取照片，请使用 JPG 或 PNG");
  }
}
async function inspect() {
  busy.value = true;
  try {
    const res = await api<{ wear: string }>(
      "shop/" + props.storeId + "/inspect",
      { image: preview.value.split(",")[1], consent: consent.value },
    );
    analysis.value = res.wear;
  } catch (e) {
    emit("message", String(e));
  } finally {
    busy.value = false;
  }
}
function book() {
  if (!target.value || !quote.value) return;
  const credit = quote.value.credit;
  emit(
    "book",
    target.value,
    "旧机 iPhone " +
      condition.model +
      " " +
      condition.capacity +
      "GB · " +
      condition.wear +
      " · " +
      (credit === null ? "需验机" : "预估抵扣 " + money(credit)),
  );
}
</script>
<template>
  <div class="title">
    <h2>以旧换新 <small>预估抵扣金额，到店验机确认</small></h2>
  </div>
  <section class="split">
    <div class="box pane">
      <h3>旧机情况</h3>
      <div class="fields">
        <label
          >机型<select v-model="condition.model">
            <option v-for="n in [12, 13, 14, 15, 16]" :value="n">
              iPhone {{ n }}
            </option>
          </select></label
        >
        <label
          >容量<select v-model="condition.capacity">
            <option v-for="n in [128, 256, 512]" :value="n">{{ n }} GB</option>
          </select></label
        >
      </div>
      <div class="between">
        <b>电池健康度</b><b>{{ condition.battery }}%</b>
      </div>
      <input
        class="range"
        type="range"
        aria-label="电池健康度"
        v-model.number="condition.battery"
        min="1"
        max="100"
      />
      <div class="between">
        <b>外观成色</b
        ><label class="photo"
          ><Camera />照片初筛<input
            type="file"
            hidden
            accept="image/jpeg,image/png"
            :disabled="busy"
            @change="upload"
        /></label>
      </div>
      <div class="options">
        <button
          v-for="wear in ['外观完好', '轻微划痕', '明显破损']"
          :aria-pressed="condition.wear === wear"
          @click="condition.wear = wear"
        >
          {{ wear }}
        </button>
      </div>
      <div v-if="preview" class="inspection">
        <img :src="preview" alt="旧机预览" /><button
          :disabled="busy"
          @click="
            preview = '';
            analysis = '';
          "
        >
          移除照片
        </button>
        <template v-if="live"
          ><label
            ><input type="checkbox" v-model="consent" />同意向 Qwen
            发送这张照片。请勿包含人脸或个人信息。</label
          >
          <button class="plain" :disabled="busy || !consent" @click="inspect">
            <RefreshCw v-if="busy" class="spin" />分析外观
          </button>
          <p v-if="analysis">
            初筛结果 · {{ analysis }}
            <button
              v-if="analysis !== '无法判断'"
              @click="condition.wear = analysis"
            >
              采用此结果
            </button>
          </p></template
        >
        <p v-else>未配置在线模型，请手动选择成色。</p>
      </div>
      <label
        ><input type="checkbox" v-model="condition.functional" />
        设备可正常开机，主要功能正常</label
      >
      <p class="hint">
        仅支持标准版机型模拟估价。照片初筛可选，本站不保存图片。
      </p>
    </div>
    <div class="box pane" v-if="quote">
      <div class="exchange">
        <Device :tone="target?.tone || 'blue'" />
        <div>
          旧机预估抵扣<strong>{{
            quote.credit === null ? "需人工验机" : money(quote.credit)
          }}</strong>
        </div>
      </div>
      <div
        class="info between"
        v-for="[l, v] in [
          ['基础估值', quote.base],
          ['电池扣减', -quote.battery],
          ['外观扣减', -quote.wear],
        ]"
      >
        {{ l }}<b>{{ money(Number(v) || 0) }}</b>
      </div>
      <label class="choice"
        >想换的机型<select v-model="selected">
          <option v-for="p in items.filter((p) => p.stock)" :value="p.id">
            {{ p.name }} · {{ p.gb }}GB · {{ money(p.price) }}
          </option>
        </select></label
      >
      <template v-if="target"
        ><div class="between">
          <b>预计补差</b
          ><strong class="amount">{{
            quote.credit === null
              ? "待验机"
              : money(Math.max(0, target.price - quote.credit))
          }}</strong>
        </div>
        <button class="primary full" @click="book">
          预约到店验机 <ArrowRight /></button
      ></template>
      <p v-else>暂无现货，请切换门店。</p>
      <p class="hint"><ShieldCheck />估价仅供参考，预约不锁价、不收款。</p>
    </div>
  </section>
</template>
