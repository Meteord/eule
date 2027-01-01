<script setup lang="ts">
const props = defineProps<{
    rating: number | null;
    pending?: boolean;
}>();

const emit = defineEmits<{ set: [value: 1 | 2 | 3 | 4 | 5] }>();

const values: (1 | 2 | 3 | 4 | 5)[] = [1, 2, 3, 4, 5];
</script>

<template>
    <div class="d-flex align-center ga-2" data-testid="rating-control">
        <span class="text-body-2 text-medium-emphasis">{{ props.rating === null ? "Not rated" : `Rating: ${props.rating}/5` }}</span>
        <div class="d-flex align-center">
            <v-btn
                v-for="value in values"
                :key="value"
                :data-testid="`rate-${value}`"
                :aria-label="`Set rating to ${value}`"
                icon
                size="small"
                variant="text"
                :color="props.rating !== null && value <= props.rating ? 'primary' : undefined"
                :disabled="props.pending"
                @click="emit('set', value)"
            >
                <v-icon>{{ props.rating !== null && value <= props.rating ? "mdi-star" : "mdi-star-outline" }}</v-icon>
            </v-btn>
        </div>
    </div>
</template>
