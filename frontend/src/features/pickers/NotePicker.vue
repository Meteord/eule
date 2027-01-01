<script setup lang="ts">
import type { SearchNoteHit, SearchPaperHit } from "@/api/types";
import SearchEntityPicker from "./SearchEntityPicker.vue";

withDefaults(defineProps<{ excludeIds?: string[]; label?: string }>(), { excludeIds: () => [], label: undefined });

const emit = defineEmits<{ select: [note: { id: string; title: string }] }>();

function onSelect(hit: SearchPaperHit | SearchNoteHit) {
    if (hit.type !== "note") return;
    emit("select", { id: hit.id, title: hit.payload.title || "Untitled note" });
}
</script>

<template>
    <SearchEntityPicker type="note" :label="label" :exclude-ids="excludeIds" @select="onSelect" />
</template>
