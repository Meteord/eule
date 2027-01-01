<script setup lang="ts">
import { computed } from "vue";
import { usePaperQuery } from "@/features/papers/hooks";

const props = defineProps<{ id: string }>();

const query = usePaperQuery(() => props.id);
const title = computed(() => query.data.value?.title || "Untitled paper");
const missing = computed(() => query.isError.value);
</script>

<template>
    <v-chip size="small" :color="missing ? 'warning' : undefined" variant="tonal" :data-testid="`paper-label-${id}`">
        {{ missing ? `Missing paper: ${id}` : title }}
    </v-chip>
</template>
