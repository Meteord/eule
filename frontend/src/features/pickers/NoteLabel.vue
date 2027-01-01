<script setup lang="ts">
import { computed } from "vue";
import { useNoteQuery } from "@/features/notes/hooks";

const props = defineProps<{ id: string }>();

const query = useNoteQuery(() => props.id);
const title = computed(() => query.data.value?.title || "Untitled note");
const missing = computed(() => query.isError.value);
</script>

<template>
    <v-chip size="small" :color="missing ? 'warning' : undefined" variant="tonal" :data-testid="`note-label-${id}`">
        {{ missing ? `Missing note: ${id}` : title }}
    </v-chip>
</template>
