<script setup lang="ts">
defineProps<{
  source?: string;
  mode?: string;
  citation?: { body: string; url?: string | null } | null;
}>();
</script>
<template>
  <details v-if="citation" class="evidence">
    <summary>
      <small>{{ source }}</small>
    </summary>
    <p>{{ citation.body }}</p>
    <small>{{ mode }}</small>
    <a
      v-if="citation.url?.startsWith('https://')"
      :href="citation.url"
      target="_blank"
      rel="noopener noreferrer"
      >查看 Apple 原文 ↗</a
    >
  </details>
  <small v-else-if="source">{{ source }}</small>
</template>
<style scoped>
.evidence {
  font-size: 14px;
  overflow-wrap: anywhere;
  line-height: 1.7;
}
summary,
a {
  color: #1761aa;
  cursor: pointer;
}
a {
  display: block;
}
.evidence p {
  white-space: pre-wrap;
  max-height: 260px;
  overflow: auto;
  background: #f3f6fa;
  color: #283c50;
  padding: 12px;
  border-radius: 12px;
}
</style>
