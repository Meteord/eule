<script setup lang="ts">
import type { OutlineSection } from "@/api/types";

defineProps<{
    sections: OutlineSection[];
    activeId: string | null;
}>();

const emit = defineEmits<{ select: [id: string] }>();
</script>

<template>
    <div data-testid="section-outline">
        <h2 class="text-subtitle-1 mb-2">Outline</h2>
        <div v-if="sections.length === 0" class="text-body-2 text-medium-emphasis">No sections in the outline.</div>
        <v-list v-else density="compact" class="pa-0">
            <v-list-item
                v-for="section in sections"
                :key="section.id"
                :active="section.id === activeId"
                :data-testid="`outline-section-${section.id}`"
                rounded="lg"
                @click="emit('select', section.id)"
            >
                <v-list-item-title class="text-body-2 font-weight-medium">{{ section.title }}</v-list-item-title>
                <v-list-item-subtitle class="text-caption"> {{ section.kind }} · {{ section.chunk_count }} chunk(s) </v-list-item-subtitle>
            </v-list-item>
        </v-list>
    </div>
</template>
