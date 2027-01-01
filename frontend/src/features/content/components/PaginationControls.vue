<script setup lang="ts">
import { computed } from "vue";

const props = withDefaults(
    defineProps<{
        total: number;
        limit: number;
        offset: number;
        disabled?: boolean;
    }>(),
    { disabled: false }
);

const emit = defineEmits<{ change: [offset: number] }>();

const rangeStart = computed(() => (props.total === 0 ? 0 : props.offset + 1));
const rangeEnd = computed(() => Math.min(props.offset + props.limit, props.total));
const hasPrevious = computed(() => props.offset > 0);
const hasNext = computed(() => props.offset + props.limit < props.total);

function previous() {
    emit("change", Math.max(0, props.offset - props.limit));
}

function next() {
    emit("change", props.offset + props.limit);
}
</script>

<template>
    <div class="d-flex align-center justify-space-between flex-wrap ga-2 mt-4">
        <span class="text-body-2 text-medium-emphasis">
            <template v-if="total > 0">{{ rangeStart }}–{{ rangeEnd }} of {{ total }}</template>
            <template v-else>0 results</template>
        </span>
        <div class="d-flex ga-2">
            <v-btn variant="outlined" size="small" :disabled="disabled || !hasPrevious" @click="previous">Previous</v-btn>
            <v-btn variant="outlined" size="small" :disabled="disabled || !hasNext" @click="next">Next</v-btn>
        </div>
    </div>
</template>
