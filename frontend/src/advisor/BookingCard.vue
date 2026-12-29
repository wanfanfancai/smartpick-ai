<script setup lang="ts">
import { computed, ref } from "vue";
import { CalendarDays } from "lucide-vue-next";
import type { ToolResult, BookingAction } from "./chat";
import { money } from "../shared/types";
const props = defineProps<{
  result: ToolResult;
  stores: string[];
  active: boolean;
  busy: boolean;
  restored?: boolean;
}>();
const emit = defineEmits<{
  send: [text: string];
  confirm: [action: BookingAction];
}>();
const nick = ref("");
const consent = ref(false);
const choice = computed(() => props.result.target ?? props.result.draft);
const cancel = computed(() => props.result.tool === "cancel");
const actionable = computed(
  () => cancel.value || props.result.tool === "confirm",
);
function submit() {
  if (!props.active || props.busy) return;
  if (cancel.value) emit("confirm", { action: "cancel" });
  else if (consent.value && nick.value.trim())
    emit("confirm", {
      action: "create",
      nick: nick.value.trim(),
      consent: true,
    });
}
</script>
<template>
  <section class="booking" v-if="choice || result.visits?.length">
    <small role="status" v-if="active && restored"
      >已恢复预约进度，请核对后继续。</small
    >
    <template v-if="choice">
      <strong><CalendarDays :size="17" />{{ stores[choice.s] }}</strong>
      <div v-if="choice.name">
        {{ choice.name }} · {{ choice.gb }} GB
        <b v-if="choice.price != null">{{ money(choice.price) }}</b>
      </div>
      <div v-if="choice.slot">{{ choice.slot }}（北京时间）</div>
      <small v-if="result.target"
        >编号 {{ result.target.id }} · {{ result.target.status }}</small
      >
    </template>
    <div class="visit-row" v-for="(visit, i) in result.visits" :key="visit.id">
      <b>{{ i + 1 }}. {{ stores[visit.s] }} · {{ visit.name }}</b>
      <div>{{ visit.slot }} · {{ visit.status }}</div>
      <small>{{ visit.id }}</small>
      <button
        v-if="active && ['待确认', '已确认'].includes(visit.status)"
        :disabled="busy"
        @click="emit('send', '取消第' + (i + 1) + '条预约')"
      >
        取消这条预约
      </button>
    </div>
    <template v-if="active">
      <div class="choices" v-if="result.alternatives?.length">
        <button
          type="button"
          v-for="(item, index) in result.alternatives"
          :key="item.s + '-' + item.i"
          :disabled="busy"
          @click="emit('send', '选第' + (index + 1) + '个方案')"
        >
          {{ index + 1 }}. {{ stores[item.s] }} · {{ item.name }}
          {{ item.gb }}GB · {{ money(item.price) }}
        </button>
      </div>
      <div class="choices" v-if="result.slots.length">
        <button
          v-for="slot in result.slots"
          :key="slot"
          :disabled="busy"
          @click="emit('send', '选时段 ' + slot)"
        >
          {{ slot.slice(5) }}
        </button>
      </div>
      <form v-if="actionable" @submit.prevent="submit">
        <template v-if="!cancel">
          <label
            >到店昵称<input
              v-model="nick"
              maxlength="16"
              required
              placeholder="仅用于门店接待"
              autocomplete="off"
          /></label>
          <label
            ><input
              type="checkbox"
              v-model="consent"
            />同意向该门店提供昵称和预约信息，用于到店接待</label
          >
        </template>
        <div class="choices">
          <button
            class="primary"
            type="submit"
            :disabled="busy || (!cancel && (!nick.trim() || !consent))"
          >
            {{ cancel ? "确认取消" : "确认提交" }}
          </button>
          <button
            type="button"
            v-if="!cancel"
            :disabled="busy"
            @click="emit('send', '修改信息')"
          >
            修改信息
          </button>
          <button
            type="button"
            :disabled="busy"
            @click="emit('send', cancel ? '放弃取消' : '放弃预约')"
          >
            {{ cancel ? "保留预约" : "放弃预约" }}
          </button>
        </div>
      </form>
      <button
        v-else-if="result.draft?.booking || result.selecting"
        :disabled="busy"
        @click="emit('send', '放弃预约')"
      >
        放弃预约
      </button>
    </template>
    <small v-else>历史记录 · 以最新信息为准</small>
  </section>
</template>
<style scoped>
.booking,
form,
.visit-row {
  display: grid;
  gap: 9px;
}
.booking {
  padding: 16px;
  border: 1px solid #dce5f7;
  border-radius: 16px;
  background: #f6f9ff;
  color: #233855;
  font-size: 14px;
  overflow-wrap: anywhere;
}
strong,
label,
.choices {
  display: flex;
  align-items: center;
  gap: 8px;
}
.choices {
  flex-wrap: wrap;
}
b {
  color: #234fc5;
}
label {
  font-size: 13px;
}
input:not([type="checkbox"]) {
  min-width: 0;
  flex: 1;
  padding: 9px;
  border: 1px solid #cbd8ef;
  border-radius: 9px;
}
input[type="checkbox"] {
  width: 16px;
  height: 16px;
  flex: none;
  accent-color: #315ff6;
}
button {
  padding: 9px 12px;
  border-radius: 10px;
  justify-self: start;
  font-size: 13px;
}
button:not(.primary) {
  background: white;
  border: 1px solid #d3def3;
  color: #284b93;
}
button:not(.primary):hover {
  background: #ecf2ff;
}
.visit-row + .visit-row {
  border-top: 1px solid #dce5f7;
  padding-top: 10px;
}
</style>
