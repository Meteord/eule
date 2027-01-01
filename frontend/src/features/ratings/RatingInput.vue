<script setup lang="ts">
const props = withDefaults(
    defineProps<{
        modelValue: number | null;
        pending?: boolean;
        testId?: string;
        label?: string;
    }>(),
    {
        pending: false,
        testId: "rating",
        label: "Relevance 1 to 5"
    }
);

const emit = defineEmits<{ set: [value: 1 | 2 | 3 | 4 | 5] }>();

const values: (1 | 2 | 3 | 4 | 5)[] = [1, 2, 3, 4, 5];
</script>

<template>
    <div class="d-flex align-center ga-2" data-testid="rating-control" :aria-label="label">
        <span class="text-body-2 text-medium-emphasis">{{ props.modelValue === null ? "Not rated" : `Rating: ${props.modelValue}/5` }}</span>
        <div class="d-flex align-center">
            <v-btn
                v-for="value in values"
                :key="value"
                :data-testid="`${props.testId}-${value}`"
                :aria-label="`Set rating to ${value}`"
                icon
                size="small"
                variant="text"
                :color="props.modelValue !== null && value <= props.modelValue ? 'primary' : undefined"
                :disabled="props.pending"
                @click="emit('set', value)"
            >
                <v-icon>{{ props.modelValue !== null && value <= props.modelValue ? "mdi-star" : "mdi-star-outline" }}</v-icon>
            </v-btn>
        </div>
    </div>
</template>
