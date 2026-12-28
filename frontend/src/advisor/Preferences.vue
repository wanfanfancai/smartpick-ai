<script setup lang="ts">
import { ref } from "vue";
import { SlidersHorizontal } from "lucide-vue-next";
import { api } from "../shared/api";
const props = defineProps<{ storeId: number }>();
const path = "shop/" + props.storeId + "/preferences";
type Fields = {
  budget?: number | string;
  capacity?: number | string;
  focus?: string;
  model?: string;
};
type Saved = {
  needs: Fields;
  active: boolean;
  version: string;
  expires: number;
  updated: number;
};
const modal = ref<HTMLDialogElement>();
const saved = ref<Saved | null>(null);
const fields = ref<Fields>({});
const busy = ref(false),
  consent = ref(false),
  ready = ref(false),
  error = ref("");
async function run(action: "open" | "save" | "revoke" | "delete") {
  if (busy.value) return;
  if (
    action === "delete" &&
    !confirm("永久删除本商户的长期偏好？已有对话记录将保留。")
  )
    return;
  if (action === "open") {
    ready.value = false;
    modal.value?.showModal();
  }
  busy.value = true;
  error.value = "";
  try {
    const body =
      action === "save"
        ? {
            ...Object.fromEntries(
              Object.entries(fields.value).filter(([, v]) => v !== ""),
            ),
            consent: consent.value,
            version: saved.value?.version ?? "",
          }
        : action === "open"
          ? undefined
          : {};
    saved.value = await api<Saved | null>(
      path + (action === "revoke" ? "/revoke" : ""),
      body,
      action === "save" ? "PUT" : action === "delete" ? "DELETE" : "POST",
    );
    fields.value = { focus: "", model: "", ...saved.value?.needs };
    consent.value = false;
    ready.value = true;
  } catch (e) {
    error.value = e instanceof Error ? e.message : "操作失败";
  } finally {
    busy.value = false;
  }
}
</script>
<template>
  <button class="prefs-link" @click="run('open')">
    <SlidersHorizontal />购机偏好
  </button>
  <Teleport to="body">
    <dialog ref="modal" aria-label="购机偏好">
      <form @submit.prevent="run('save')">
        <div class="row">
          <strong>购机偏好</strong
          ><button type="button" @click="modal?.close()">关闭</button>
        </div>
        <small
          >仅此浏览器的访客身份可用。同一商户各门店共享，当前对话明确提出的条件优先。撤回后停止使用，删除不影响历史对话。</small
        >
        <template v-if="ready">
          <small role="status">{{
            saved
              ? (saved.active ? "已启用" : "已停用") +
                " · 手动保存于 " +
                new Date(saved.updated * 1000).toLocaleDateString() +
                " · 有效至 " +
                new Date(saved.expires * 1000).toLocaleDateString()
              : "未保存长期偏好"
          }}</small>
          <label
            >预算上限（元）<input
              v-model.number="fields.budget"
              type="number"
              min="1"
              max="1000000"
              placeholder="不限"
          /></label>
          <label
            >最低容量（GB）<input
              v-model.number="fields.capacity"
              type="number"
              min="1"
              max="2048"
              placeholder="不限"
          /></label>
          <label
            >使用重点<select v-model="fields.focus">
              <option value="">不限</option>
              <option
                v-for="v in ['拍照', '游戏', '轻薄', '续航', '性价比', '均衡']"
                :key="v"
              >
                {{ v }}
              </option>
            </select></label
          >
          <label
            >目标机型<select v-model="fields.model">
              <option value="">不限</option>
              <option
                v-for="v in ['17 Pro', '17', 'Air', '16', '17 Pro Max', '16e']"
                :key="v"
                :value="v.toLowerCase().replaceAll(' ', '')"
              >
                iPhone {{ v }}
              </option>
            </select></label
          >
          <label
            ><input type="checkbox" v-model="consent" />同意保存并跨会话使用 30
            天</label
          >
          <button class="primary" :disabled="busy || !consent">保存偏好</button>
          <div v-if="saved" class="row">
            <button
              v-if="saved.active"
              type="button"
              :disabled="busy"
              @click="run('revoke')"
            >
              撤回授权</button
            ><button type="button" :disabled="busy" @click="run('delete')">
              删除偏好
            </button>
          </div>
        </template>
        <small v-if="error" role="alert">{{ error }}</small>
      </form>
    </dialog>
  </Teleport>
</template>
<style scoped>
.prefs-link {
  width: 100%;
  margin-top: 12px;
  min-height: 38px;
  color: #31588b;
}
dialog {
  margin: auto;
  width: min(420px, 94vw);
  border: 0;
  border-radius: 20px;
  padding: 24px;
  color: #172539;
}
dialog::backdrop {
  background: #11244266;
}
form {
  display: grid;
  gap: 16px;
  font-size: 14px;
}
small {
  line-height: 1.6;
  color: #526179;
}
.row,
label {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
input:not([type="checkbox"]),
select {
  width: 52%;
  border: 1px solid #cdd7e9;
  border-radius: 8px;
  padding: 8px;
  background: white;
}
input[type="checkbox"] {
  width: auto;
}
label:has(input[type="checkbox"]) {
  justify-content: flex-start;
}
[role="alert"] {
  color: #b32424;
}
</style>
