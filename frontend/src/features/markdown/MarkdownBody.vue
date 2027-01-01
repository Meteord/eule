<script setup lang="ts">
import { computed } from "vue";
import { renderMarkdown } from "./markdown";

const props = withDefaults(defineProps<{ source: string; emptyText?: string }>(), { emptyText: "" });

const html = computed(() => renderMarkdown(props.source));
</script>

<template>
    <div v-if="source.trim()" class="markdown-body" v-html="html" />
    <p v-else-if="emptyText" class="text-body-2 text-medium-emphasis">{{ emptyText }}</p>
</template>

<style scoped>
.markdown-body :deep(p) {
    margin-bottom: 0.75rem;
}

.markdown-body :deep(p:last-child) {
    margin-bottom: 0;
}

.markdown-body :deep(pre) {
    background: rgba(0, 0, 0, 0.05);
    padding: 0.75rem;
    border-radius: 4px;
    overflow-x: auto;
}

.markdown-body :deep(code) {
    font-family: monospace;
}

.markdown-body :deep(blockquote) {
    border-left: 4px solid rgba(0, 0, 0, 0.15);
    padding-left: 0.75rem;
    color: rgba(0, 0, 0, 0.65);
}

.markdown-body :deep(table) {
    border-collapse: collapse;
    margin-bottom: 0.75rem;
}

.markdown-body :deep(th),
.markdown-body :deep(td) {
    border: 1px solid rgba(0, 0, 0, 0.15);
    padding: 0.25rem 0.5rem;
}
</style>
