<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { api } from "../shared/api";
import type { Dashboard } from "../shared/types";
const props = defineProps<{ desk: Dashboard; storeId: number }>();
const report = computed(() => props.desk.insights);
const stages = computed(() => {
  const r = report.value;
  return r
    ? ([
        ["咨询访客", r.visitors],
        ["提交有效预约", r.booked],
        ["到店体验", r.arrived],
      ] as const)
    : [];
});
type Pilot = {
  queue: {
    total: number;
    pending: number;
    retested: number;
    reviewed_passed: number;
    first_response_seconds: number | null;
  };
  calls: { attempted: number; fallback: number };
  oldest_pending_seconds: number | null;
};
const pilot = ref<Pilot>();
const pilotError = ref("");
const pilotLoading = ref(false);
async function refreshPilot() {
  pilotLoading.value = true;
  pilotError.value = "";
  try {
    pilot.value = await api<Pilot>("staff/" + props.storeId + "/pilot");
  } catch (error) {
    pilotError.value =
      error instanceof Error ? error.message : "无法读取试点指标";
  } finally {
    pilotLoading.value = false;
  }
}
function duration(value: number | null) {
  if (value == null) return "—";
  return value < 60
    ? Math.round(value) + " 秒"
    : (value / 60).toFixed(1) + " 分钟";
}
onMounted(refreshPilot);
</script>
<template>
  <div class="split" v-if="report">
    <section class="box pane">
      <h3>咨询到店转化</h3>
      <p class="hint">本店累计 · 按浏览器去重 · 取消的预约不计入</p>
      <div v-for="[name, n] in stages" class="measure">
        <div class="between">
          {{ name
          }}<b
            >{{ n }} 人 ·
            {{
              report.visitors
                ? Math.round((n / report.visitors) * 100) + "%"
                : "—"
            }}</b
          >
        </div>
        <progress :value="n" :max="report.visitors || 1"></progress>
      </div>
      <p>其中 {{ report.matched }} 位访客获得过现货推荐。</p>
    </section>
    <section class="box pane">
      <h3>顾客关注点</h3>
      <p v-if="!report.preferences.length">本店暂无选机咨询。</p>
      <div class="info between" v-for="item in report.preferences">
        {{ item.focus }}<b>{{ item.n }} 次</b>
      </div>
    </section>
    <section class="box pane">
      <h3>选机服务</h3>
      <div v-for="item in report.modes" class="info between">
        {{ item.mode }}<b>{{ item.n }} 次</b>
      </div>
      <p class="hint">
        平均响应 {{ Math.round(desk.stats.latency || 0) }} ms ·
        含本地规则，不含评测请求
      </p>
    </section>
    <section class="box pane">
      <h3>预约进度</h3>
      <div
        class="info between"
        v-for="name in [
          '待确认',
          '已确认',
          '已到店',
          '已完成',
          '已取消',
          '未到店',
        ]"
      >
        {{ name
        }}<b>{{ desk.visits.filter((v) => v.status === name).length }} 单</b>
      </div>
    </section>
    <section class="box pane">
      <div class="between">
        <h3>本店试点指标</h3>
        <button :disabled="pilotLoading" @click="refreshPilot">刷新指标</button>
      </div>
      <p v-if="pilotError" role="alert">{{ pilotError }}</p>
      <template v-if="pilot">
        <p>待分类 {{ pilot.queue.pending }} / {{ pilot.queue.total }} 条</p>
        <p>最长待分类 {{ duration(pilot.oldest_pending_seconds) }}</p>
        <p>平均首次分类 {{ duration(pilot.queue.first_response_seconds) }}</p>
        <p>
          最近复测人工通过 {{ pilot.queue.reviewed_passed }} /
          {{ pilot.queue.retested }} 条
        </p>
        <p>
          模型规划降级 {{ pilot.calls.fallback }} /
          {{ pilot.calls.attempted }} 轮
        </p>
      </template>
    </section>
  </div>
</template>
