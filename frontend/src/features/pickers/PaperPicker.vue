<script setup lang="ts">
import type { SearchNoteHit, SearchPaperHit } from "@/api/types";
import SearchEntityPicker from "./SearchEntityPicker.vue";

withDefaults(defineProps<{ excludeIds?: string[]; label?: string }>(), { excludeIds: () => [], label: undefined });

const emit = defineEmits<{ select: [paper: { id: string; title: string }] }>();

function onSelect(hit: SearchPaperHit | SearchNoteHit) {
    if (hit.type !== "paper") return;
    emit("select", { id: hit.id, title: hit.payload.paper.title || "Untitled paper" });
}
</script>

<template>
    <SearchEntityPicker type="paper" :label="label" :exclude-ids="excludeIds" @select="onSelect" />
</template>
