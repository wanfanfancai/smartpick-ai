<script setup lang="ts">
import Citation from "./shared/Citation.vue";
import { ref, computed, onMounted } from "vue";
import {
  Sparkles,
  Store,
  ChevronDown,
  ArrowUp,
  ArrowLeft,
  CalendarDays,
  Check,
  SlidersHorizontal,
  X,
  GitCompareArrows,
  MapPin,
  RefreshCw,
  ChevronRight,
  RotateCcw,
  Smartphone,
  Camera,
  Gamepad2,
  BatteryCharging,
  Feather,
} from "lucide-vue-next";
import Advisor from "./advisor/Advisor.vue";
import type { ChatCard } from "./advisor/chat";
import "./advisor/advisor.css";
import TradeIn from "./shopping/TradeIn.vue";
import FollowUp from "./workbench/FollowUp.vue";
import KnowledgePanel from "./workbench/KnowledgePanel.vue";
import AuditPanel from "./workbench/AuditPanel.vue";
import Insights from "./workbench/Insights.vue";
import Device from "./shared/Device.vue";
import ProductCard from "./shopping/ProductCard.vue";
import EvalPanel from "./workbench/EvalPanel.vue";
import { api } from "./shared/api";
import {
  money,
  type Product,
  type Shop,
  type Recommendation,
  type Visit,
  type Dashboard,
} from "./shared/types";
const data = ref<Shop>({
  live: false,
  demo: false,
  items: [],
  stores: [],
  slots: [],
});
const storeId = ref(Number(sessionStorage.getItem("smartpick-store")) || 0);
const tab = ref(location.hash === "#advisor" ? "AI 导购" : "智能选机");
const modal = ref("");
const input = ref("");
const query = ref("");
const result = ref<Recommendation | null>(null);
const busy = ref(false);
const notice = ref("");
const order = ref("推荐排序");
const compare = ref<number[]>([]);
const product = ref<Product>();
const slot = ref("");
const nick = ref("");
const consent = ref(false);
const key = ref("");
const mine = ref<Visit[]>([]);
type StaffSession = { username: string; role: string; permissions: string[] };
const employee = ref<StaffSession>();
const admin = computed(() => !!employee.value);
const can = (permission: string) =>
  employee.value?.permissions.includes(permission) ?? false;
const username = ref("");
const pin = ref("");
const desk = ref<Dashboard>({ visits: [], stats: {} });
const onlyStock = ref(false);
const edited = ref<Product>();
const saving = ref(false);
const online = ref(true);
const focusedVisit = ref<Visit>();
const tradeSummary = ref("");
const turns = ref<{ question: string; answer: string }[]>([]);
const consumer = ["智能选机", "商品对比", "我的预约", "换新估价", "AI 导购"],
  staff = [
    "预约管理",
    "商品库存",
    "导购评测",
    "经营看板",
    "知识库",
    "操作审计",
  ];
const staffTabs = computed(() =>
  staff.filter((_, index) =>
    can(
      ["visits", "offers", "desk", "desk", "knowledge_read", "audit"][index]!,
    ),
  ),
);
const presets = [
  ["6000 以内，拍照好", Camera],
  ["适合玩游戏", Gamepad2],
  ["长续航", BatteryCharging],
  ["轻薄手感", Feather],
] as const;
let timer: ReturnType<typeof setTimeout>;
function toast(t: string) {
  notice.value = t;
  clearTimeout(timer);
  timer = setTimeout(() => (notice.value = ""), 3400);
}
async function run(fn: () => Promise<void>) {
  if (saving.value) return;
  saving.value = true;
  try {
    await fn();
  } catch (e) {
    toast(e instanceof Error ? e.message : String(e));
  } finally {
    saving.value = false;
  }
}
const shop = () => "shop/" + storeId.value;
const work = () => "staff/" + storeId.value;
const loadError = ref("");
async function load() {
  try {
    data.value = await api<Shop>(shop());
    loadError.value = "";
  } catch (err) {
    data.value = { ...data.value, items: [], slots: [] };
    loadError.value = err instanceof Error ? err.message : "门店数据暂不可用";
    throw err;
  }
}
const knowledgeRevision = ref(0);
async function refresh() {
  if (tab.value === staff[4]) knowledgeRevision.value++;
  await load();
  if (can("desk")) desk.value = await api<Dashboard>(work());
  else if (!admin.value) mine.value = await api<Visit[]>("mine");
}
onMounted(() =>
  run(async () => {
    if (
      location.hash !== "#advisor" &&
      sessionStorage.getItem("smartpick-workbench") === "1"
    ) {
      try {
        employee.value = await api<StaffSession>(work() + "/session");
        tab.value = staffTabs.value[0]!;
      } catch {
        sessionStorage.removeItem("smartpick-workbench");
      }
    }
    await refresh();
  }),
);
const reset = () => {
  turns.value = [];
  result.value = null;
  query.value = "";
  input.value = "";
  order.value = "推荐排序";
  onlyStock.value = false;
};
function go(t: string) {
  if (saving.value || busy.value) return;
  modal.value = "";
  tab.value = t;
  history.replaceState(
    null,
    "",
    location.pathname + (t === consumer[4] ? "#advisor" : ""),
  );
  run(refresh);
  window.scrollTo(0, 0);
}
async function switchTo(i: number) {
  if (busy.value) return;
  await run(async () => {
    storeId.value = i;
    sessionStorage.setItem("smartpick-store", String(i));
    reset();
    compare.value = [];
    modal.value = "";
    await refresh();
  });
}
async function ask(t: string) {
  if (!t.trim() || busy.value || saving.value) return;
  busy.value = true;
  try {
    await load();
    const response = await api<Recommendation>(shop() + "/ask", {
      text: t,
      live: data.value.live && online.value,
      prior: result.value?.needs || {},
    });
    if (response.source && result.value) response.cards = result.value.cards;
    result.value = response;
    turns.value = [
      ...turns.value,
      { question: t, answer: response.response },
    ].slice(-8);
    query.value = t;
    input.value = "";
    order.value = "推荐排序";
  } catch (e) {
    toast(e instanceof Error ? e.message : String(e));
  } finally {
    busy.value = false;
  }
}
const items = computed(() => data.value.items);
const shown = computed(() => {
  let a = items.value.slice();
  if (
    result.value &&
    (!result.value.retrieval || result.value.cards.length) &&
    tab.value === consumer[0]
  )
    a = result.value.cards
      .map((r) => ({ ...items.value[r.id], reason: r.reason }))
      .filter((p: Product) => p.stock > 0);
  if (onlyStock.value) a = a.filter((p: Product) => p.stock);
  if (order.value === "价格从低到高")
    a.sort((x: Product, y: Product) => x.price - y.price);
  if (order.value === "价格从高到低")
    a.sort((x: Product, y: Product) => y.price - x.price);
  return a;
});
function toggle(i: number) {
  if (compare.value.includes(i))
    compare.value = compare.value.filter((x) => x !== i);
  else if (compare.value.length < 3) compare.value.push(i);
  else toast("最多对比 3 款，请先移除一款");
}
async function bookFromChat(card: ChatCard, details: string) {
  await run(async () => {
    const updated = await api<Shop>("shop/" + card.store);
    const fresh = updated.items.find((p) => p.id === card.product.id);
    if (!fresh || !fresh.stock) throw new Error("这款商品已售罄，请重新查询");
    if (fresh.v !== card.product.v || fresh.price !== card.product.price)
      throw new Error("报价或库存有变化，请重新查询后预约");
    if (
      card.store !== storeId.value &&
      !confirm("切换到" + updated.stores[card.store] + "继续预约？")
    )
      return;
    if (card.store !== storeId.value) {
      storeId.value = card.store;
      sessionStorage.setItem("smartpick-store", String(card.store));
      compare.value = [];
    }
    data.value = updated;
    reset();
    open(fresh, "预约体验");
    tradeSummary.value = details || "AI 导购选机";
  });
}
function bookTrade(p: Product, summary: string) {
  open(p, "预约体验");
  tradeSummary.value = summary;
}
function open(p: Product, m: string) {
  tradeSummary.value = "";
  product.value = p;
  modal.value = m;
  if (m === "预约体验") {
    slot.value = "";
    nick.value = "";
    consent.value = false;
    key.value = crypto.randomUUID();
  }
}
const summary = computed(() => {
  const n = result.value?.needs || {};
  return [
    n.budget != null ? "预算 " + n.budget + " 元" : "",
    n.capacity ? n.capacity + " GB 起" : "",
    n.focus,
    n.model,
  ]
    .filter(Boolean)
    .join(" · ");
});
function reserve() {
  run(async () => {
    const p = product.value!;
    try {
      await api(shop() + "/visits", {
        i: p.id,
        v: p.v,
        slot: slot.value,
        nick: nick.value.trim(),
        key: key.value,
        summary: tradeSummary.value || summary.value,
        consent: consent.value,
      });
    } catch (e) {
      modal.value = "";
      await load();
      reset();
      throw e;
    }
    await refresh();
    modal.value = "";
    tab.value = consumer[2];
    history.replaceState(null, "", location.pathname);
    toast("预约已提交，等待门店确认");
    window.scrollTo(0, 0);
  });
}
function change(v: Visit, status: string) {
  run(async () => {
    await api("shop/" + v.s + "/visits/" + v.id, { status }, "PATCH");
    await refresh();
    toast("预约状态已更新");
  });
}
function login() {
  run(async () => {
    const secret = pin.value;
    pin.value = "";
    employee.value = await api<StaffSession>(
      work() + "/login",
      username.value.trim()
        ? { username: username.value.trim(), password: secret }
        : { code: secret },
    );
    sessionStorage.setItem("smartpick-workbench", "1");
    history.replaceState(null, "", location.pathname);
    tab.value = staffTabs.value[0]!;
    modal.value = "";
    await refresh();
    window.scrollTo(0, 0);
  });
}
function logout() {
  run(async () => {
    await api("logout", {});
    employee.value = undefined;
    sessionStorage.removeItem("smartpick-workbench");
    desk.value = { visits: [], stats: {} };
    tab.value = consumer[0];
    reset();
    await refresh();
  });
}
function save() {
  run(async () => {
    await api(work() + "/offer/" + edited.value!.id, edited.value, "PUT");
    modal.value = "";
    await refresh();
    toast("库存和报价已更新");
  });
}
const actions = (v: Visit) =>
  admin.value
    ? (
        {
          待确认: ["已确认", "已取消"],
          已确认: ["已到店", "未到店", "已取消"],
          已到店: ["已完成"],
        } as Record<string, string[]>
      )[v.status] || []
    : ["待确认", "已确认"].includes(v.status)
      ? ["已取消"]
      : [];
const actionName: Record<string, string> = {
  已确认: "确认接待",
  已到店: "登记到店",
  已取消: "取消预约",
  未到店: "标记未到店",
  已完成: "完成接待",
};
const specs = {
  gb: "存储容量 (GB)",
  screen: "屏幕 (英寸)",
  chip: "芯片",
  lens: "后置相机",
  hours: "视频播放 (小时)",
  weight: "机身重量 (g)",
  stock: "库存 (台)",
};
</script>
<template>
  <header>
    <div class="wrap bar">
      <button class="brand" @click="go(admin ? staffTabs[0]! : consumer[0])">
        <span class="logo"><Sparkles :size="23" fill="white" /></span>SmartPick
        <strong>智选</strong>
      </button>
      <nav>
        <button
          v-for="t in admin ? staffTabs : consumer"
          :disabled="saving || busy"
          :class="{ active: tab === t }"
          @click="go(t)"
        >
          {{ t
          }}<b v-if="t === consumer[1] && compare.length">{{
            compare.length
          }}</b>
        </button>
      </nav>
      <div class="right">
        <button
          class="location"
          @click="!admin && (modal = '选择门店')"
          :disabled="busy"
        >
          <MapPin />{{ data.stores[storeId]
          }}<ChevronDown v-if="!admin" :size="15" />
        </button>
        <button
          class="staff"
          @click="admin ? logout() : (modal = '门店工作台')"
        >
          <component :is="admin ? ArrowLeft : Store" />{{
            admin ? "返回选机" : "门店工作台"
          }}
        </button>
      </div>
    </div>
  </header>
  <section class="wrap box" v-if="loadError" role="alert">
    <p>{{ loadError }}</p>
    <button class="plain" :disabled="saving" @click="run(refresh)">
      重新核验
    </button>
  </section>
  <main class="wrap" v-if="items.length">
    <p v-if="items[0]?.observed">
      外部报价与库存快照 ·
      {{ new Date(items[0].observed * 1000).toLocaleString() }} · 提交时重新核验
    </p>
    <Advisor
      v-if="tab === consumer[4]"
      :key="storeId"
      :store-id="storeId"
      :stores="data.stores"
      :online="online"
      :available="data.live"
      @book="bookFromChat"
      @trade="go(consumer[3])"
      @switch-mode="online = !online"
      @message="toast"
    />
    <template v-if="tab === consumer[0]">
      <section class="hero">
        <div class="art" aria-hidden="true">
          <div class="halo"></div>
          <Device tone="purple" /><Device tone="indigo" face /><Device
            tone="orange"
          /><span class="tw">✦</span><span class="tw two">✦</span>
        </div>
        <div class="intro">
          <div class="eyebrow">
            <Sparkles :size="17" fill="currentColor" /> AI 选机助手 <i></i>
            <button
              v-if="data.live"
              @click="
                online = !online;
                reset();
              "
              :disabled="busy"
            >
              {{ online ? "Qwen 在线" : "本地规则" }}
              <RefreshCw style="width: 13px" /></button
            ><span v-else>本地规则演示</span>
          </div>
          <h1>哪款 iPhone <span>适合你？</span></h1>
          <p>说说你的预算和使用习惯，结合本店库存与优惠，为你挑选。</p>
          <form class="prompt" @submit.prevent="ask(input)">
            <input
              v-model="input"
              maxlength="350"
              :placeholder="
                result
                  ? '继续补充需求，如：容量至少 256G'
                  : '例如：预算 6000 元，爱拍照，想要 256G'
              "
              aria-label="购机需求"
            /><button aria-label="提交需求" :disabled="busy">
              <RefreshCw v-if="busy" class="spin" /><ArrowUp v-else />
            </button>
          </form>
          <div class="quick">
            <button
              v-for="[t, ic] in presets"
              @click="ask(String(t))"
              :disabled="busy"
            >
              <component :is="ic" />{{ t }}
            </button>
          </div>
        </div>
      </section>
      <div class="shortcuts">
        <button @click="go(consumer[4])"><Sparkles />进入 AI 对话</button>
        <button @click="go(consumer[3])"><RefreshCw />旧机能抵多少？</button>
        <button @click="ask('预约能改期吗？')">预约能改期吗？</button>
        <button @click="ask('预约需要定金吗？')">需要定金吗？</button>
        <button @click="ask('优惠能叠加吗？')">优惠能叠加吗？</button>
      </div>
      <div v-if="busy" class="answer">
        <RefreshCw class="spin" />正在分析需求并查询本店现货…
      </div>
      <div class="answer" v-else-if="result">
        <Sparkles />
        <div>
          <small>{{ result.mode }} · {{ summary || query }}</small>
          <p>{{ result.response }}</p>
          <Citation
            :source="result.source"
            :citation="result.citation"
            :mode="result.retrieval"
          />
          <details v-if="turns.length > 1">
            <summary>查看本轮对话（{{ turns.length }}）</summary>
            <div v-for="turn in turns" class="info">
              <b>{{ turn.question }}</b>
              <p>{{ turn.answer }}</p>
            </div>
          </details>
        </div>
        <button @click="reset"><RotateCcw />重选</button>
      </div>
      <div class="title">
        <h2>
          {{ result?.cards.length ? "为你推荐" : "门店精选" }}
          <small>{{ shown.length }} 款</small>
        </h2>
        <div class="tools">
          <label><input type="checkbox" v-model="onlyStock" />仅看有货</label>
          <div class="select">
            <SlidersHorizontal /><select v-model="order" aria-label="排序">
              <option>推荐排序</option>
              <option>价格从低到高</option>
              <option>价格从高到低</option></select
            ><ChevronDown />
          </div>
        </div>
      </div>
    </template>
    <TradeIn
      v-if="tab === consumer[3]"
      :key="storeId"
      :store-id="storeId"
      :items="items"
      :live="data.live && online"
      @message="toast"
      @book="bookTrade"
    />
    <template v-if="tab === consumer[1]">
      <div class="title">
        <h2>
          商品对比 <small>{{ compare.length }} / 3</small>
        </h2>
        <button class="plain" @click="compare = []">清空选择</button>
      </div>
      <div class="table box" v-if="compare.length">
        <table>
          <thead>
            <tr>
              <th>本店在售</th>
              <th v-for="i in compare">
                <button @click="toggle(i)">{{ items[i].name }} <X /></button>
                <div class="mini"><Device :tone="items[i].tone" /></div>
                {{ money(items[i].price) }}
              </th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="(label, k) in specs">
              <td>{{ label }}</td>
              <td v-for="i in compare">{{ items[i][k] }}</td>
            </tr>
            <tr>
              <td>到店体验</td>
              <td v-for="i in compare">
                <button
                  class="primary"
                  :disabled="!items[i].stock"
                  @click="open(items[i], '预约体验')"
                >
                  {{ items[i].stock ? "预约体验" : "暂无库存" }}
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <h3>
        {{
          compare.length
            ? "添加或更换机型"
            : "请选择 2–3 款机型，比较规格与到手价"
        }}
      </h3>
    </template>
    <section class="grid" v-if="tab === consumer[0] || tab === consumer[1]">
      <ProductCard
        v-for="p in tab === consumer[1] ? items : shown"
        :key="p.id"
        :p="p"
        :selected="compare.includes(p.id)"
        @toggle="toggle"
        @open="open"
      />
    </section>
    <div v-if="!shown.length && tab === consumer[0]" class="empty box">
      <Smartphone />暂无匹配商品<button class="primary" @click="reset">
        查看全部
      </button>
    </div>
    <aside v-if="tab === consumer[0] && compare.length">
      <span>已选 {{ compare.length }} 款</span
      ><button @click="go(consumer[1])"><GitCompareArrows />查看对比</button
      ><button @click="compare = []" aria-label="清空"><X /></button>
    </aside>
    <template v-if="admin || tab === consumer[2]">
      <div class="title">
        <h2>{{ tab }}</h2>
        <button class="plain" @click="run(refresh)"><RefreshCw />刷新</button>
      </div>
      <div class="metrics" v-if="can('desk')">
        <div
          class="box"
          v-for="m in [
            ['本店咨询', desk.stats.n || 0],
            ['预约总数', desk.visits.length],
            ['待确认', desk.visits.filter((v) => v.status === '待确认').length],
            ['模型 Token', desk.stats.tokens || 0],
          ]"
        >
          {{ m[0] }}<strong>{{ m[1] }}</strong>
        </div>
      </div>
      <Insights v-if="tab === staff[3]" :desk="desk" :store-id="storeId" />
      <AuditPanel v-if="tab === staff[5]" :store-id="storeId" />
      <KnowledgePanel
        v-if="tab === staff[4]"
        :key="storeId + '-' + knowledgeRevision"
        :store-id="storeId"
        :live="data.live"
        :can-write="can('knowledge_write')"
        :can-handoff="can('handoffs')"
        @message="toast"
      />
      <template v-if="tab === staff[0] || !admin">
        <div v-if="!(admin ? desk.visits : mine).length" class="empty box">
          <CalendarDays />暂无预约<button
            v-if="!admin"
            class="primary"
            @click="go(consumer[0])"
          >
            去选机
          </button>
        </div>
        <div
          class="box visit"
          v-for="v in admin ? desk.visits : mine"
          :key="v.id"
        >
          <div class="mini"><Device :tone="items[v.i].tone" /></div>
          <div>
            <b>{{ items[v.i].name }} · {{ v.nick }}</b>
            <small class="tag">{{ v.status }}</small>
            <p>{{ data.stores[v.s] }} · {{ v.slot }} · {{ money(v.price) }}</p>
            <small>{{ v.summary || "到店体验" }} · #{{ v.id.slice(-6) }}</small>
          </div>
          <div class="row">
            <button
              v-if="admin"
              class="plain"
              @click="
                focusedVisit = v;
                modal = '客户跟进';
              "
            >
              客户跟进
            </button>
            <button
              v-for="a in actions(v)"
              class="plain"
              :disabled="saving"
              @click="change(v, a)"
            >
              {{ actionName[a] }}
            </button>
          </div>
        </div>
      </template>
      <template v-if="tab === staff[1]">
        <div class="box visit" v-for="p in items">
          <div class="mini"><Device :tone="p.tone" /></div>
          <div>
            <b>{{ p.name }} · {{ p.gb }}GB</b>
            <p>
              {{ money(p.price) }} · 优惠 {{ p.discount }} 元 · 库存
              {{ p.stock }} 台
            </p>
          </div>
          <button
            v-if="!p.source"
            class="plain"
            @click="
              edited = { ...p };
              modal = '管理商品';
            "
          >
            编辑
          </button>
        </div>
      </template>
      <template v-if="tab === staff[2]">
        <EvalPanel :store-id="storeId" :live="data.live" @message="toast" />
      </template>
    </template>
    <footer>
      SmartPick 智选 ·
      {{
        items[0]?.source
          ? "门店与商品规格为演示数据，报价和库存来自外部快照。"
          : "独立演示项目，商品图为示意图，门店、价格、规格与库存均为模拟数据。"
      }}
    </footer>
  </main>
  <div v-if="modal" class="overlay" @click.self="modal = ''">
    <section class="box dialog" role="dialog" :aria-label="modal">
      <div class="between">
        <h2>{{ modal }}</h2>
        <button @click="modal = ''" aria-label="关闭"><X /></button>
      </div>
      <template v-if="modal === '选择门店'"
        ><button
          class="store"
          v-for="(n, i) in data.stores"
          @click="switchTo(i)"
        >
          <MapPin />{{ n }}<small>{{ i < 2 ? "星辰数码" : "启明数码" }}</small
          ><Check v-if="i === storeId" /><ChevronRight v-else /></button
      ></template>
      <form v-else-if="modal === '门店工作台'" @submit.prevent="login">
        <p>{{ data.stores[storeId] }} · 员工登录</p>
        <label
          >员工账号
          <input
            v-model="username"
            autocomplete="username"
            maxlength="64"
            :required="!data.demo"
          />
        </label>
        <label
          >{{ data.demo && !username ? "门店体验码" : "密码" }}
          <input
            type="password"
            v-model="pin"
            autocomplete="current-password"
            required
            maxlength="128"
          />
        </label>
        <p v-if="data.demo && !username">
          演示模式可留空账号，使用配置的体验码。
        </p>
        <button class="primary">进入工作台</button>
      </form>
      <form v-else-if="modal === '管理商品' && edited" @submit.prevent="save">
        <h3>{{ edited.name }}</h3>
        <label
          v-for="(l, k) in {
            base: '原价（元）',
            discount: '直降（元）',
            stock: '可售库存（台）',
          }"
          >{{ l
          }}<input
            v-model.number="edited[k]"
            type="number"
            min="0"
            required /></label
        ><button class="primary">保存修改</button>
      </form>
      <FollowUp
        v-else-if="modal === '客户跟进' && focusedVisit && admin"
        :visit="focusedVisit"
        :product="items[focusedVisit.i]"
        @message="toast"
      />
      <template v-else-if="product">
        <div class="visit">
          <div class="mini"><Device :tone="product.tone" /></div>
          <div>
            <b>{{ product.name }} · {{ product.gb }}GB</b>
            <p>
              {{ product.color }} · {{ money(product.price) }}（已减
              {{ product.discount }} 元）
            </p>
          </div>
        </div>
        <template v-if="modal === '商品详情'"
          ><div class="info between" v-for="(l, k) in specs">
            {{ l }}<b>{{ product[k] }}</b>
          </div>
          <button
            class="primary"
            :disabled="!product.stock"
            @click="open(product, '预约体验')"
          >
            预约体验
          </button></template
        >
        <form v-else @submit.prevent="reserve">
          <b>{{ data.stores[storeId] }}</b>
          <p>选择体验时段 · 北京时间</p>
          <div class="slots">
            <button
              type="button"
              v-for="t in data.slots"
              @click="slot = t"
              :class="{ chosen: slot === t }"
            >
              {{ t.slice(5) }}
            </button>
          </div>
          <p v-if="!data.slots.length">暂无时段，请切换门店</p>
          <label
            >称呼<input
              placeholder="仅填昵称，请勿填写个人联系方式"
              v-model="nick"
              required
              maxlength="16"
          /></label>
          <p>仅预约体验，不锁库存，不收取费用。{{ tradeSummary || summary }}</p>
          <label class="agree"
            ><input
              type="checkbox"
              v-model="consent"
            />同意将昵称、机型和上述需求摘要分享给本店</label
          ><button
            class="primary"
            :disabled="!consent || !slot || !nick.trim() || saving"
          >
            确认预约
          </button>
        </form></template
      >
    </section>
  </div>
  <div v-if="notice" class="toast" role="status">{{ notice }}</div>
</template>
