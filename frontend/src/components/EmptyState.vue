<script setup lang="ts">
withDefaults(
    defineProps<{
        title: string;
        description?: string;
        icon?: string;
    }>(),
    {
        description: undefined,
        icon: "mdi-inbox-outline"
    }
);
</script>

<template>
    <div class="d-flex flex-column align-center justify-center text-center pa-6">
        <v-icon :icon="icon" size="40" class="mb-2 text-medium-emphasis" />
        <div class="text-subtitle-1 font-weight-medium">{{ title }}</div>
        <p v-if="description" class="text-body-2 text-medium-emphasis mt-1 mb-3">{{ description }}</p>
        <div v-if="$slots.default" class="mt-2">
            <slot />
        </div>
    </div>
</template>
