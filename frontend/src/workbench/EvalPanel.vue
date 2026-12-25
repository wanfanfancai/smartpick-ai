<script setup lang="ts">
import { ref } from "vue";
import { api } from "../shared/api";
import type { EvalRow } from "../shared/types";
const props = defineProps<{ storeId: number; live: boolean }>();
const emit = defineEmits<{ message: [message: string] }>();
const saving = ref(false),
  evaluations = ref<EvalRow[]>([]),
  liveRows = ref<EvalRow[]>([]);
const work = () => "staff/" + props.storeId;
async function evaluation(live: boolean) {
  if (
    live &&
    !confirm("将使用 12 条模拟需求调用 Qwen，产生少量 API 费用。继续吗？")
  )
    return;
  saving.value = true;
  try {
    evaluations.value = await api(work() + "/eval", {});
    liveRows.value = live ? await api(work() + "/eval?live=true", {}) : [];
    if (live && liveRows.value.some((r) => r.mode !== "大模型 + 规则"))
      emit("message", "模型不可用，已停止在线评测");
  } catch (error) {
    emit("message", String(error));
  } finally {
    saving.value = false;
  }
}
</script>
<template>
  <section class="box report">
    <h3>导购回归测试</h3>
    <p>固定商品快照 · 检查首选机型及无货判断，在线组额外使用大模型提取需求。</p>
    <div class="row">
      <button class="primary" :disabled="saving" @click="evaluation(false)">
        运行 12 条用例</button
      ><button
        v-if="live"
        class="plain"
        :disabled="saving"
        @click="evaluation(true)"
      >
        对照 Qwen 在线组
      </button>
    </div>
    <p v-if="saving">评测中，请稍候…</p>
    <template v-if="evaluations.length"
      ><h3>
        本地规则 ·
        <span
          >通过 {{ evaluations.filter((e) => e.ok).length }} /
          {{ evaluations.length }}</span
        >
      </h3>
      <p v-if="liveRows.length">
        在线组 · 通过
        {{ liveRows.filter((e) => e.ok && e.mode === "大模型 + 规则").length }}
        / 12 · 共 {{ liveRows.reduce((n, e) => n + e.tokens, 0) }} Token
      </p>
      <div class="table">
        <table>
          <thead>
            <tr>
              <th>需求</th>
              <th>预期</th>
              <th>实际</th>
              <th>结果</th>
              <th v-if="liveRows.length">在线组 / 耗时 / Token</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="(e, i) in evaluations">
              <td>{{ e.text }}</td>
              <td>{{ e.expected }}</td>
              <td>{{ e.actual }}</td>
              <td>{{ e.ok ? "通过" : "失败" }}</td>
              <td v-if="liveRows.length">
                {{
                  liveRows[i]?.mode === "大模型 + 规则"
                    ? liveRows[i].actual +
                      " / " +
                      liveRows[i].ms +
                      " ms / " +
                      liveRows[i].tokens
                    : "未完成"
                }}
              </td>
            </tr>
          </tbody>
        </table>
      </div></template
    >
  </section>
</template>
