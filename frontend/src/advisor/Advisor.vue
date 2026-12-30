<script setup lang="ts">
import Preferences from "./Preferences.vue";
import BookingCard from "./BookingCard.vue";
import Citation from "../shared/Citation.vue";
import { computed, ref, onMounted, onBeforeUnmount, nextTick } from "vue";
import {
  Plus,
  ArrowUp,
  Trash2,
  MessagesSquare,
  MessageSquare,
  MapPin,
  Sparkles,
  RefreshCw,
  ChartNoAxesColumn,
  Camera,
  GitCompareArrows,
  CalendarDays,
  Repeat2,
  ArrowRight,
} from "lucide-vue-next";
import Device from "../shared/Device.vue";
import { api, ApiError } from "../shared/api";
import {
  streamTurn,
  toolNames,
  type BookingAction,
  type Thread,
  type Conversation,
  type ChatCard,
  type Turn,
  type ToolResult,
} from "./chat";
import { money } from "../shared/types";
const props = defineProps<{
  storeId: number;
  stores: string[];
  online: boolean;
  available: boolean;
}>();
const emit = defineEmits<{
  book: [card: ChatCard, summary: string];
  trade: [];
  message: [msg: string];
  switchMode: [];
}>();
const base = "shop/" + props.storeId + "/chats";
const remembered = "advisor:" + props.storeId;
const chats = ref<Thread[]>([]);
const current = ref<Conversation>();
const pending = ref<Turn>();
const input = ref("");
const progress = ref("");
const error = ref("");
const loading = ref(false);
const expanded = ref(false);
const pane = ref<HTMLElement>();
const handingOff = ref("");

async function handoff(turn: Turn) {
  const thread = current.value;
  if (!thread || handingOff.value || thread.handoffs.includes(turn.id)) return;
  const revision = thread.turns.findIndex((item) => item.id === turn.id) + 1;
  if (!revision || !confirm("将这条问题发给当前门店处理？只发送本轮问题。"))
    return;
  handingOff.value = turn.id;
  try {
    await api(base + "/" + thread.id + "/handoff", {
      revision,
      turn_id: turn.id,
      consent: true,
    });
    thread.handoffs.push(turn.id);
  } catch (err) {
    error.value = err instanceof Error ? err.message : "转交失败，请重试";
  } finally {
    handingOff.value = "";
  }
}

const controller = new AbortController();
const runId = ref("");
const stopping = ref(false);
let running: AbortController | undefined;
async function stopQuery() {
  const chat = current.value;
  if (!chat || !runId.value || stopping.value) return;
  const active = running;
  stopping.value = true;
  try {
    await api(base + "/" + chat.id + "/stop/" + runId.value, {});
    active?.abort();
    const latest = await api<Conversation>(base + "/" + chat.id);
    if (current.value?.id === chat.id) current.value = latest;
  } catch (e) {
    showError(e);
  } finally {
    stopping.value = false;
  }
}
const prompts = [
  {
    icon: Camera,
    title: "按预算选机",
    question: "预算 6000 元，拍照好，至少 256GB",
  },
  {
    icon: GitCompareArrows,
    title: "比较两款手机",
    question: "对比 iPhone 17 和 17 Pro",
  },
  {
    icon: MapPin,
    title: "查其他门店",
    question: "附近的门店有 256GB 现货吗？",
  },
  {
    icon: CalendarDays,
    title: "安排到店体验",
    question: "今天还有哪些可预约时段？",
  },
];
const turns = computed(() => [
  ...(current.value?.turns ?? []),
  ...(pending.value ? [pending.value] : []),
]);
const needs = computed(() => current.value?.turns.at(-1)?.needs);
const canCompare = computed(() => {
  for (const turn of [...turns.value].reverse()) {
    const cards = turn.results.find((r) => r.cards.length)?.cards;
    if (cards) return cards.length >= 2;
  }
  return false;
});
const summary = computed(() => {
  const n = needs.value;
  if (!n) return "";
  return [
    n.budget != null ? money(n.budget) + " 以内" : "",
    n.capacity ? n.capacity + "GB 起" : "",
    n.focus,
    n.model,
  ]
    .filter(Boolean)
    .join(" · ");
});
async function bottom() {
  await nextTick();
  if (pane.value) pane.value.scrollTop = pane.value.scrollHeight;
}
function showError(e: unknown) {
  error.value = e instanceof Error ? e.message : "请求失败，请重试";
}
async function select(id: string) {
  if (loading.value || pending.value) return;
  loading.value = true;
  error.value = "";
  try {
    const path = base + "/" + id;
    const thread = await api<Conversation>(path);
    current.value = { ...thread, pending_task: false };
    if (thread.pending_task) {
      current.value = await api<Conversation>(
        path + "/resume?revision=" + thread.revision,
        {},
      );
    }

    const last = thread.turns.at(-1)?.results[0];
    if (
      !thread.pending_task &&
      (last?.draft || last?.target || last?.selecting)
    )
      error.value = "预约任务已失效，请重新发起。";
    localStorage.setItem(remembered, id);
    expanded.value = false;
    input.value = "";
    await bottom();
  } catch (e) {
    showError(e);
  } finally {
    loading.value = false;
  }
}
function clear() {
  if (loading.value || pending.value) return;
  current.value = undefined;
  localStorage.removeItem(remembered);
  input.value = "";
  expanded.value = false;
  error.value = "";
}
async function remove(id: string) {
  if (
    loading.value ||
    pending.value ||
    !confirm("删除这段对话和关联的推荐记录？已提交的预约将保留。")
  )
    return;
  try {
    await api(base + "/" + id, {}, "DELETE");
    chats.value = chats.value.filter((c) => c.id !== id);
    if (id === current.value?.id) clear();
  } catch (e) {
    showError(e);
  }
}
onMounted(async () => {
  loading.value = true;
  try {
    chats.value = await api<Thread[]>(base);
    const id = localStorage.getItem(remembered);
    loading.value = false;
    if (id && chats.value.some((c) => c.id === id)) await select(id);
  } catch (e) {
    showError(e);
  } finally {
    loading.value = false;
  }
});
onBeforeUnmount(() => controller.abort());

const unresolved = ref<{
  chatId: string;
  revision: number;
  card: string;
  action: "create" | "cancel";
}>();

async function checkReceipt() {
  const attempt = unresolved.value;
  if (!attempt || current.value?.id !== attempt.chatId) return;
  loading.value = true;
  try {
    const path = base + "/" + attempt.chatId;
    const result = await api<{ state: "pending" | "recorded" | "stale" }>(
      path +
        "/confirmation/" +
        attempt.revision +
        "/" +
        attempt.card +
        "/" +
        attempt.action,
      undefined,
      "GET",
      AbortSignal.timeout(10000),
    );
    if (result.state !== "pending") {
      current.value = await api<Conversation>(
        path,
        undefined,
        "GET",
        AbortSignal.timeout(10000),
      );
    }
    unresolved.value = undefined;
    error.value =
      result.state === "recorded"
        ? "已找回确认结果，请查看对话中的回执。"
        : result.state === "pending"
          ? "暂未查到回执，可以用原确认卡重试。"
          : "确认卡已更新，请查看当前对话。";
    await bottom();
  } catch {
    error.value = "暂时无法核对确认结果，请恢复连接后查询。";
  } finally {
    loading.value = false;
  }
}

async function confirmCard(card: string, action: BookingAction) {
  const chat = current.value;
  if (!chat || loading.value || pending.value || card !== chat.turns.at(-1)?.id)
    return;
  loading.value = true;
  error.value = "";
  try {
    const reply = await api<Turn>(
      base + "/" + chat.id + "/confirm",
      {
        card,
        revision: chat.revision,
        ...action,
      },
      "POST",
      AbortSignal.timeout(10000),
    );
    unresolved.value = undefined;
    chat.pending_task = undefined;
    chat.turns.push(reply);
    chat.revision++;
    await bottom();
  } catch (err) {
    if (err instanceof ApiError && [400, 401, 403, 422].includes(err.status)) {
      showError(err);
      return;
    }
    unresolved.value = {
      chatId: chat.id,
      card,
      revision: chat.revision,
      action: action.action,
    };
    await checkReceipt();
  } finally {
    loading.value = false;
  }
}
async function send(message: string) {
  const text = message.trim();
  if (!text || pending.value || loading.value || stopping.value) return;
  progress.value = "连接门店服务";
  input.value = "";
  error.value = "";
  pending.value = {
    id: "pending",
    question: text,
    results: [],
    advice: "",
    trace: [],
    tokens: 0,
    mode: "",
    needs: {},
    ms: 0,
  };
  await bottom();
  try {
    if (!current.value) {
      const entry = await api<Thread>(base, {});
      current.value = { ...entry, turns: [], handoffs: [] };
      chats.value.unshift(entry);
      localStorage.setItem(remembered, entry.id);
    }
    const chat = current.value;
    running = new AbortController();
    await streamTurn(
      base + "/" + chat.id + "/stream",
      { text, live: props.online && props.available, revision: chat.revision },
      AbortSignal.any([controller.signal, running.signal]),
      (event) => {
        const draft = pending.value;
        if (!draft) return;
        switch (event.kind) {
          case "status":
            progress.value = event.data;
            break;
          case "plan":
            progress.value = event.data.tools
              .map((n) => toolNames[n])
              .join(" · ");
            draft.mode = event.data.mode;
            break;
          case "results":
            draft.results = event.data;
            progress.value = "整理选机建议";
            break;
          case "delta":
            draft.advice += event.data;
            break;
          case "done":
            chat.pending_task = undefined;
            chat.turns.push(event.data);
            if (!chat.revision) chat.title = event.data.question.slice(0, 22);
            chat.revision++;
            chats.value = [
              { title: chat.title, id: chat.id, revision: chat.revision },
              ...chats.value.filter((c) => c.id !== chat.id),
            ];
            pending.value = undefined;
        }
        bottom();
      },
      (id) => {
        runId.value = id;
      },
    );
  } catch (e) {
    input.value = text;
    if (stopping.value) error.value = "查询已停止，请核对当前对话。";
    else showError(e);
  } finally {
    runId.value = "";
    running = undefined;
    pending.value = undefined;
    progress.value = "";
  }
}
function book(card: ChatCard, turn: Turn) {
  const n = turn.needs;
  emit(
    "book",
    card,
    [
      n.focus,
      n.budget ? money(n.budget) + "以内" : "",
      n.capacity ? n.capacity + "GB 起" : "",
    ]
      .filter(Boolean)
      .join(" · "),
  );
}
function captions(r: ToolResult) {
  return r.tool === "compare" ? " · 含缺货款" : "";
}
</script>
<template>
  <div class="advisor">
    <div class="rail" :class="{ expanded }">
      <button
        class="primary new-chat"
        @click="clear"
        :disabled="!!pending || loading"
      >
        <Plus />新建对话
      </button>
      <Preferences :store-id="storeId" :key="storeId" />
      <div class="rail-label">本店历史会话</div>
      <p v-if="!chats.length">发起咨询后，可随时回到这里继续聊。</p>
      <div
        v-for="chat in chats"
        :key="chat.id"
        class="session"
        :class="{ current: chat.id === current?.id }"
      >
        <button @click="select(chat.id)" :disabled="!!pending">
          <MessageSquare /><span>{{ chat.title }}</span>
        </button>
        <button
          aria-label="删除会话"
          @click="remove(chat.id)"
          :disabled="!!pending"
        >
          <Trash2 />
        </button>
      </div>
    </div>
    <section class="chat-window">
      <div class="chat-top">
        <button class="mobile-history" @click="expanded = !expanded">
          <MessagesSquare />会话
        </button>
        <b>{{ current?.title || "AI 导购" }}</b>
        <button :disabled="!!pending || !available" @click="emit('switchMode')">
          <i :class="{ live: online && available }"></i
          >{{ online && available ? "Qwen 在线" : "本地规则" }}
        </button>
      </div>
      <div v-if="summary" class="preferences">当前偏好　{{ summary }}</div>
      <div ref="pane" class="transcript" aria-live="polite">
        <section v-if="!turns.length && !loading" class="welcome">
          <div class="phone-trio">
            <Device tone="purple" /><Device tone="indigo" face /><Device
              tone="orange"
            />
          </div>
          <h2>一起挑一部适合你的手机</h2>
          <p>从预算聊起，或直接查库存、比参数、约体验。</p>
          <div class="examples">
            <button
              v-for="sample in prompts"
              :key="sample.title"
              @click="send(sample.question)"
            >
              <component :is="sample.icon" />
              <div>
                <b>{{ sample.title }}</b><span>{{ sample.question }}</span>
              </div>
              <ArrowRight />
            </button>
          </div>
        </section>
        <section v-for="turn in turns" :key="turn.id" class="chat-turn">
          <div class="bubble">{{ turn.question }}</div>
          <div class="bot-name">
            <Sparkles />智选导购 <small>{{ turn.mode }}</small>
          </div>
          <div v-for="r in turn.results" :key="r.tool" class="tool-output">
            <p>{{ r.text }}</p>
            <div
              v-if="
                turn.id !== pending?.id &&
                r.tool === 'policy' &&
                r.needs_handoff
              "
            >
              <button
                v-if="!current?.handoffs.includes(turn.id)"
                class="plain"
                :disabled="!!handingOff"
                @click="handoff(turn)"
              >
                转交门店处理
              </button>
              <small v-else role="status">已转交当前门店</small>
            </div>
            <Citation
              :source="r.source"
              :citation="r.citation"
              :mode="r.retrieval"
            />
            <BookingCard
              v-if="r.draft || r.target || r.visits"
              :result="r"
              :stores="stores"
              :active="
                turn.id === current?.turns.at(-1)?.id &&
                (current?.pending_task !== false ||
                  (!r.draft && !r.target && !r.selecting))
              "
              :restored="current?.pending_task"
              :busy="loading || !!pending"
              @send="send"
              @confirm="confirmCard(turn.id, $event)"
            />
            <div class="chat-slots" v-else-if="r.slots.length">
              <span v-for="slot in r.slots">{{ slot.slice(5) }}</span>
            </div>
            <button
              v-if="r.tool === 'trade'"
              class="plain"
              @click="emit('trade')"
            >
              <Repeat2 />开始估价
            </button>
            <div class="chat-products" v-if="r.cards.length">
              <div
                class="chat-product"
                v-for="card in r.cards"
                :key="card.product.id"
              >
                <div class="chat-device">
                  <Device :tone="card.product.tone" />
                </div>
                <div class="card-spec">
                  <b>{{ card.product.name }}</b><small
                    >{{ card.product.gb }}GB · {{ card.product.color }}</small
                  >
                  <small>{{ card.reason }}</small>
                  <small v-if="r.tool === 'compare'"
                    >{{ card.product.chip }} · {{ card.product.weight }}g ·
                    视频约 {{ card.product.hours }}h</small
                  >
                  <small
                    >{{ stores[card.store] }} ·
                    {{ card.product.stock ? "有货" : "缺货" }}</small
                  >
                </div>
                <div class="card-price">
                  <strong>{{ money(card.product.price) }}</strong>
                  <button
                    :disabled="!card.product.stock || !!pending"
                    @click="book(card, turn)"
                  >
                    {{ card.product.stock ? "预约体验" : "暂无库存" }}
                  </button>
                </div>
              </div>
            </div>
            <small v-if="r.cards.length"
              >咨询时报价，预约前会重新核对{{ captions(r) }}</small
            >
          </div>
          <p v-if="turn.advice" class="advice">{{ turn.advice }}</p>
          <div class="progress-text" v-if="turn.id === 'pending'">
            <RefreshCw class="spin" />{{ progress }}
            <button
              v-if="runId"
              type="button"
              :disabled="stopping"
              @click="stopQuery"
            >
              停止查询
            </button>
          </div>
          <details v-else class="trace">
            <summary>
              <ChartNoAxesColumn />查看调用明细 · {{ turn.ms }} ms ·
              {{ turn.tokens }} Token
            </summary>
            <div v-for="step in turn.trace" class="trace-step">
              <b>{{ step.name }}</b><span>{{ step.mode || step.tool }}</span
              ><span>{{ step.ms }} ms</span>
            </div>
            <small
              >{{ turn.model || "本地处理" }} · 请求
              {{ turn.id.slice(0, 12) }}</small
            >
          </details>
        </section>
      </div>
      <button
        v-if="unresolved && unresolved.chatId === current?.id"
        :disabled="loading"
        class="plain"
        @click="checkReceipt"
      >
        查询确认结果
      </button>
      <div class="composer">
        <div class="chat-error" role="alert" v-if="error">{{ error }}</div>
        <div class="suggestions" v-if="turns.length && !pending">
          <button
            v-for="q in [
              canCompare ? '对比前两款' : '对比 17 和 16',
              '附近门店有货吗',
              '帮我预约体验',
              '我的预约',
              '以旧换新怎么算',
            ]"
            @click="send(q)"
          >
            {{ q }}
          </button>
        </div>
        <form class="chat-form" @submit.prevent="send(input)">
          <textarea
            v-model="input"
            :disabled="!!pending || loading || stopping"
            placeholder="告诉我你想怎么用手机…"
            maxlength="350"
            aria-label="对话输入"
            rows="2"
            @keydown.enter.exact="
              !$event.isComposing && ($event.preventDefault(), send(input))
            "
          />
          <button
            class="primary"
            :disabled="!input.trim() || !!pending || loading || stopping"
            aria-label="发送消息"
          >
            <ArrowUp />
          </button>
        </form>
        <small
          >请勿输入个人信息 · 预约需本人确认 · 库存及价格以提交时核验为准</small
        >
      </div>
    </section>
  </div>
</template>
