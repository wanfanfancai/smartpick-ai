<script setup lang="ts">
import { Check, Sparkles, ArrowRight } from "lucide-vue-next";
import Device from "../shared/Device.vue";
import { money, type Product } from "../shared/types";
defineProps<{ p: Product; selected: boolean }>();
const emit = defineEmits<{
  toggle: [id: number];
  open: [product: Product, action: string];
}>();
</script>
<template>
  <article class="product box">
    <div class="visual">
      <small class="deal" v-if="p.stock && p.discount"
        >直降 ¥{{ p.discount }}</small
      ><small v-else class="deal neutral">{{
        p.stock ? "门店现货" : "暂时缺货"
      }}</small>
      <button
        class="check"
        :class="{ selected: selected }"
        @click="emit('toggle', p.id)"
      >
        <span><Check v-if="selected" /></span>对比
      </button>
      <button
        class="pair"
        @click="emit('open', p, '商品详情')"
        :aria-label="p.name"
      >
        <Device :tone="p.tone" /><Device :tone="p.tone" face />
      </button>
    </div>
    <div class="content">
      <div class="between">
        <button class="name" @click="emit('open', p, '商品详情')">
          {{ p.name }}</button><small
          class="stock"
          :class="{ out: !p.stock }"
          >{{ p.stock ? "有货" : "缺货" }}</small
        >
      </div>
      <p>{{ p.color }} · {{ p.gb }}GB · {{ p.chip }}</p>
      <div class="reason" v-if="p.reason"><Sparkles />{{ p.reason }}</div>
      <div class="between bottom">
        <div>
          <strong>{{ money(p.price) }}</strong>
          <del v-if="p.discount">{{ money(p.base) }}</del>
        </div>
        <button
          class="primary"
          :disabled="!p.stock"
          @click="emit('open', p, '预约体验')"
        >
          预约体验<ArrowRight />
        </button>
      </div>
    </div>
  </article>
</template>
