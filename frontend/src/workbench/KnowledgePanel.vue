<script setup lang="ts">
import { onMounted, ref } from "vue";
import HandoffPanel from "./HandoffPanel.vue";
import Citation from "../shared/Citation.vue";
import { api } from "../shared/api";

const props = defineProps<{
  storeId: number;
  live: boolean;
  canWrite: boolean;
  canHandoff: boolean;
}>();
const emit = defineEmits<{ message: [text: string] }>();
const base = "staff/" + props.storeId + "/knowledge";
const labels = {
  draft: "草稿",
  published: "已发布",
  archived: "已下架",
  expired: "已过期",
  quarantined: "已隔离",
};
type Doc = {
  id: string;
  title: string;
  version: number;
  parts: number;
  status: keyof typeof labels;
  expires: string;
  remote: number;
  source: string;
  channel: "dealer" | "official" | "all";
  store_scope: number;
};
type Part = { body: string; seq: number; page: number; section?: string };
type Reply = {
  answer: string;
  source: string;
  citation: (Part & { url?: string }) | null;
  mode: string;
  ms: number;
  tokens: number;
};
type Report = {
  samples: number;
  answerable: number;
  answered: number;
  recall3: number;
  grounded: number | null;
  refusal: number;
  false_refusal: number;
  ms: number;
  degraded: number;
  p95_ms: number;
  corpus: string;
  rows: Check[];
};
const report = ref<Report>();
function percent(rate: number | null) {
  return rate === null ? "—" : (100 * rate).toFixed(1) + "%";
}
type Check = {
  retrieved: boolean;
  answerable: boolean;
  grounded: boolean;
  refused: boolean;
  ms: number;
  question: string;
  expected: string;
  actual: string;
  ok: boolean;
};
const tabs = [
  "文档管理",
  "检索测试",
  "检索评测",
  ...(props.canHandoff ? ["转人工"] : []),
];
const tab = ref(0),
  busy = ref(false),
  docs = ref<Doc[]>([]),
  preview = ref<Part[]>([]),
  selected = ref("");
const question = ref("iPhone 17 刷新率是多少"),
  online = ref(false),
  reply = ref<Reply>(),
  checks = ref<Check[]>([]);
async function run(action: () => Promise<void>) {
  if (busy.value) return;
  busy.value = true;
  try {
    await action();
  } catch (error) {
    emit("message", error instanceof Error ? error.message : "操作失败");
  } finally {
    busy.value = false;
  }
}
async function refresh() {
  docs.value = await api<Doc[]>(base);
  checks.value = [];
  reply.value = undefined;
}
onMounted(() => run(refresh));
function upload(event: Event) {
  const form = event.currentTarget as HTMLFormElement;
  const data = new FormData(form);
  if (!data.get("expires")) data.delete("expires");
  run(async () => {
    const res = await fetch("/api/" + base, { method: "POST", body: data });
    const result = await res.json();
    if (!res.ok)
      throw new Error(
        typeof result.detail === "string"
          ? result.detail
          : "请检查文档和有效期",
      );
    form.reset();
    await refresh();
    if (docs.value.find((doc) => doc.id === result)?.status === "quarantined") {
      emit("message", "资料含可疑指令或敏感信息，请核对后重新导入");
    } else await show(result);
  });
}
async function show(id: string) {
  preview.value = await api<Part[]>(base + "/" + id + "/parts");
  selected.value = id;
}
function update(d: Doc, index = false) {
  const published = d.status !== "published";
  if (
    index &&
    !confirm(
      "将文档全文发送给 Qwen 生成向量，在线检索时还会发送问题和相关片段。确认已获得授权？",
    )
  )
    return;
  if (
    !index &&
    published &&
    !confirm(
      "确认资料允许在设置的门店和渠道对客展示？同范围的同名旧版会自动下架。",
    )
  )
    return;
  run(async () => {
    if (index) await api(base + "/" + d.id + "/embed", { consent: true });
    else await api(base + "/" + d.id, { published }, "PATCH");
    await refresh();
  });
}
function ask() {
  reply.value = undefined;
  run(async () => {
    reply.value = await api<Reply>(base + "/query", {
      text: question.value,
      live: online.value,
    });
  });
}
function evaluate() {
  run(async () => {
    report.value = await api<Report>(base + "/report", {});
    checks.value = report.value.rows;
  });
}
</script>
<template>
  <section class="library">
    <header>
      <div>
        <h2>商户知识库</h2>
        <small
          >同一商户的门店共享 ·
          {{ docs.filter((d) => d.status === "published").length }}
          份生效中</small
        >
      </div>
      <a :href="'/api/' + base + '/reference'">下载 Apple 资料摘要 ↓</a>
    </header>
    <div class="switch">
      <button
        v-for="(name, i) in tabs"
        :key="name"
        :aria-pressed="tab === i"
        @click="tab = i"
      >
        {{ name }}
      </button>
    </div>
    <p v-if="busy" role="status">处理中…</p>
    <template v-if="tab === 0">
      <form v-if="canWrite" @submit.prevent="upload">
        <strong>导入草稿</strong>
        <input
          required
          maxlength="80"
          name="title"
          placeholder="文档名称，同名创建新版"
        />
        <input
          type="file"
          name="document"
          required
          accept=".txt,.md,.pdf,.docx"
        />
        <label>有效期至 <input type="date" name="expires" /></label>
        <label
          ><input type="checkbox" name="local_only" value="true" />
          仅适用于本门店</label
        >
        <label
          >适用渠道
          <select name="channel">
            <option value="dealer">授权经销商</option>
            <option value="official">Apple Store 直营</option>
            <option value="all">两种渠道</option>
          </select>
        </label>
        <button class="primary" :disabled="busy">上传并预览</button>
        <small
          >支持文字 PDF、DOCX、Markdown、TXT，最大 5
          MB。默认本地处理，请仅上传可对客公开的资料。</small
        >
      </form>
      <article v-for="d in docs" :key="d.id">
        <div class="row">
          <div class="meta">
            <strong>{{ d.title }} · v{{ d.version }}</strong
            ><small
              >{{ labels[d.status] }} · {{ d.parts }} 个片段 ·
              {{ d.remote ? "已向量化" : "本地索引" }} ·
              {{ d.expires || "长期有效" }} ·
              {{ d.store_scope < 0 ? "全商户" : "本门店" }} ·
              {{
                d.channel === "official"
                  ? "直营"
                  : d.channel === "dealer"
                    ? "经销商"
                    : "两种渠道"
              }}
              <template v-if="d.source"> · {{ d.source }}</template></small
            >
          </div>
          <button
            v-if="d.status !== 'quarantined'"
            @click="selected === d.id ? (selected = '') : run(() => show(d.id))"
          >
            {{ selected === d.id ? "收起" : "预览" }}
          </button>
          <button
            v-if="
              canWrite &&
              live &&
              !d.remote &&
              d.status !== 'expired' &&
              d.status !== 'quarantined'
            "
            :disabled="busy"
            @click="update(d, true)"
          >
            Qwen 向量化
          </button>
          <button
            v-if="
              canWrite && d.status !== 'expired' && d.status !== 'quarantined'
            "
            :disabled="busy"
            :class="{ primary: d.status !== 'published' }"
            @click="update(d)"
          >
            {{ d.status === "published" ? "下架" : "发布" }}
          </button>
        </div>
        <div v-if="selected === d.id" class="parts">
          <p v-for="p in preview" :key="p.seq">
            <small
              >第 {{ p.page }} 页 · 片段 {{ p.seq
              }}<template v-if="p.section"> · {{ p.section }}</template></small
            >{{ p.body }}
          </p>
        </div>
      </article>
    </template>
    <template v-else-if="tab === 1">
      <form @submit.prevent="ask">
        <input
          v-model.trim="question"
          maxlength="350"
          required
          aria-label="检索问题"
        />
        <label v-if="live"
          ><input type="checkbox" v-model="online" /> 允许向 Qwen
          发送问题</label
        >
        <button class="primary" :disabled="busy">查询资料</button>
        <small
          >仅检索已发布且有效的资料。顾客可以在 AI
          对话中输入“查资料”加问题。</small
        >
      </form>
      <article v-if="reply">
        <small
          >{{ reply.mode }} · {{ reply.ms }} ms · 摘录模型
          {{ reply.tokens }} tokens</small
        >
        <p>{{ reply.answer }}</p>
        <Citation :source="reply.source" :citation="reply.citation" />
      </article>
    </template>
    <template v-else-if="tab === 2">
      <form @submit.prevent="evaluate">
        <strong>本地检索回归</strong
        ><button class="primary" :disabled="busy">运行评测</button>
        <small>使用当前生效资料，按预设关键短语核对回答和引文。</small>
      </form>
      <h3 v-if="checks.length">
        通过 {{ checks.filter((c) => c.ok).length }} / {{ checks.length }}
      </h3>
      <p v-if="report && checks.length">
        可答 {{ report.answerable }} 题 · 已答 {{ report.answered }} 题 ·
        Recall@3 {{ percent(report.recall3) }} · 依据正确率
        {{ percent(report.grounded) }} · 应拒答命中率
        {{ percent(report.refusal) }} · 误拒答率
        {{ percent(report.false_refusal) }} · P95 {{ report.p95_ms }} ms · 降级
        {{ report.degraded }} 次 · 语料 {{ report.corpus }}
      </p>
      <article v-for="c in checks" :key="c.question">
        <strong>{{ c.ok ? "✓ 通过" : "需检查" }} · {{ c.question }}</strong
        ><small
          >实际 {{ c.actual }} · 预期 {{ c.expected }} ·
          {{ c.answerable ? (c.retrieved ? "已召回" : "漏召回") : "应拒答" }} ·
          {{ c.refused ? "拒答" : c.grounded ? "依据匹配" : "依据未匹配" }} ·
          {{ c.ms }} ms</small
        >
      </article>
    </template>
    <HandoffPanel
      v-else
      :store-id="storeId"
      @message="emit('message', $event)"
    />
  </section>
</template>
<style scoped>
.library {
  margin: 22px auto;
  max-width: 1060px;
  color: #172539;
  overflow-wrap: anywhere;
}
header,
.switch,
.row,
form {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}
header {
  justify-content: space-between;
  background: none;
  position: static;
  height: auto;
  padding: 0;
}
h2 {
  margin: 0;
}
small {
  display: block;
  color: #58697e;
  margin-top: 6px;
  line-height: 1.6;
}
a {
  color: #1465bf;
  font-size: 14px;
}
.switch {
  margin: 20px 0;
  gap: 4px;
}
button,
input {
  border-radius: 10px;
  padding: 10px 12px;
  background: #fff;
  color: inherit;
  border: 1px solid #dce4ed;
  max-width: 100%;
  min-width: 0;
  font-size: 14px;
}
button:hover,
button[aria-pressed="true"] {
  background: #e2efff;
  color: #115bb3;
}
button.primary {
  background: #1064c5;
  color: white;
}
form,
article {
  background: white;
  border: 1px solid #dfe7ef;
  border-radius: 16px;
  padding: 18px;
  margin: 12px 0;
}
form {
  background: #f1f6fc;
}
form small {
  width: 100%;
}
form > input,
.meta {
  flex: 1 1 210px;
  min-width: 0;
}
label {
  font-size: 13px;
}
.parts {
  max-height: 380px;
  overflow: auto;
}
p {
  white-space: pre-wrap;
  line-height: 1.7;
}
@media (max-width: 620px) {
  .meta,
  form > input {
    flex-basis: 100%;
  }
  .switch button {
    font-size: 13px;
    padding: 9px;
  }
  .row {
    gap: 6px;
  }
}
</style>
