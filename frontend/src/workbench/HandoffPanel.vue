<script setup lang="ts">
import { onMounted, ref } from "vue";
import { api } from "../shared/api";
import Citation from "../shared/Citation.vue";

const props = defineProps<{ storeId: number }>();
const emit = defineEmits<{ message: [text: string] }>();
const base = "staff/" + props.storeId + "/handoffs";
const reasons = {
  missing: "缺少资料",
  outdated: "资料过期",
  manual: "需人工判断",
};

type RequestRow = {
  id: string;
  question: string;
  reason: keyof typeof reasons | null;
  note: string | null;
  created: number;
  checked_at: number | null;
  revision: number;
  review: "accepted" | "rejected" | null;
  checked: {
    answer: string;
    source: string;
    citation: { body: string; url?: string | null } | null;
  } | null;
};

const rows = ref<RequestRow[]>([]);
const drafts = ref<Record<string, { reason: string; note: string }>>({});
const busy = ref(false);

async function refresh() {
  rows.value = await api<RequestRow[]>(base);
  drafts.value = Object.fromEntries(
    rows.value.map((row) => [
      row.id,
      { reason: row.reason ?? "", note: row.note ?? "" },
    ]),
  );
}

async function run(action?: () => Promise<unknown>) {
  if (busy.value) return;
  busy.value = true;
  try {
    if (action) await action();
    await refresh();
  } catch (error) {
    emit("message", error instanceof Error ? error.message : "操作失败");
  } finally {
    busy.value = false;
  }
}

function classify(row: RequestRow) {
  const draft = drafts.value[row.id];
  if (draft?.reason) {
    run(() =>
      api(base + "/" + row.id, { ...draft, revision: row.revision }, "PATCH"),
    );
  }
}

function retest(row: RequestRow) {
  run(() => api(base + "/" + row.id + "/retest", { revision: row.revision }));
}

function review(row: RequestRow, relevant: boolean) {
  run(() =>
    api(base + "/" + row.id + "/review", { relevant, revision: row.revision }),
  );
}

onMounted(() => run());
</script>

<template>
  <section>
    <div class="handoff-header">
      <h3>门店待处理问题</h3>
      <button :disabled="busy" @click="run()">刷新</button>
    </div>
    <p v-if="!rows.length && !busy">暂无顾客转交的问题。</p>
    <article v-for="row in rows" :key="row.id">
      <strong>{{ row.question }}</strong>
      <small
        >{{ row.reason ? reasons[row.reason] : "待分类" }} ·
        {{ new Date(row.created * 1000).toLocaleString("zh-CN") }}</small
      >
      <form v-if="drafts[row.id]" @submit.prevent="classify(row)">
        <label
          >问题原因
          <select v-model="drafts[row.id]!.reason" required :disabled="busy">
            <option value="" disabled>选择原因</option>
            <option
              v-for="(label, value) in reasons"
              :key="value"
              :value="value"
            >
              {{ label }}
            </option>
          </select>
        </label>
        <label
          >处理备注
          <input
            v-model="drafts[row.id]!.note"
            maxlength="350"
            :disabled="busy"
          />
        </label>
        <button :disabled="busy || !drafts[row.id]?.reason">保存分类</button>
      </form>
      <button v-if="row.reason" :disabled="busy" @click="retest(row)">
        用原问题复测
      </button>
      <div v-if="row.checked" aria-live="polite">
        <small
          >最近复测
          {{
            new Date((row.checked_at ?? 0) * 1000).toLocaleString("zh-CN")
          }}</small
        >
        <p>{{ row.checked.answer }}</p>
        <Citation
          :source="row.checked.source"
          :citation="row.checked.citation"
        />
        <div v-if="row.checked.citation" class="handoff-actions">
          <button
            :disabled="busy || row.review === 'accepted'"
            @click="review(row, true)"
          >
            确认引用相关
          </button>
          <button
            :disabled="busy || row.review === 'rejected'"
            @click="review(row, false)"
          >
            标记引用不相关
          </button>
        </div>
        <small v-if="row.review">{{
          row.review === "accepted" ? "已人工验证" : "引用需改进"
        }}</small>
      </div>
    </article>
  </section>
</template>

<style scoped>
.handoff-header,
.handoff-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.75rem;
}
.handoff-header {
  justify-content: space-between;
}
article {
  overflow-wrap: anywhere;
}
article > small {
  display: block;
}
form label {
  display: grid;
  gap: 0.25rem;
}
</style>
