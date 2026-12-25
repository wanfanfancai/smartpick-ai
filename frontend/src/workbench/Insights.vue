<script setup lang="ts">
import { computed } from "vue";
import type { Dashboard } from "../shared/types";
const props = defineProps<{ desk: Dashboard }>();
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
  </div>
</template>
