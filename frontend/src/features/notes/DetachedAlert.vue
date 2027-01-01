<script setup lang="ts">
import type { NoteResponse } from "@/api/types";

const props = defineProps<{ note: NoteResponse }>();
const emit = defineEmits<{ reattach: [] }>();

function label(): string {
    const note = props.note;
    if (!note.detached_from_type) return "";
    const anchor = note.detached_from_label ? `: ${note.detached_from_label}` : "";
    return `Detached from ${note.detached_from_type}${anchor}`;
}
</script>

<template>
    <v-alert v-if="note.detached_from_type" type="warning" variant="tonal" density="compact" class="mt-2" data-testid="detached-alert">
        <div class="d-flex align-center justify-space-between flex-wrap ga-2">
            <div>
                <div class="font-weight-medium">{{ label() }}</div>
                <div v-if="note.detached_from_snapshot" class="text-caption mt-1">{{ note.detached_from_snapshot }}</div>
            </div>
            <v-btn size="small" variant="tonal" color="warning" data-testid="reattach-button" @click="emit('reattach')">Reattach</v-btn>
        </div>
    </v-alert>
</template>
