<script setup lang="ts">
withDefaults(defineProps<{ label?: string }>(), { label: "Loading..." });
</script>

<template>
    <div class="d-flex flex-column align-center justify-center pa-6 text-medium-emphasis" role="status" aria-live="polite">
        <v-progress-circular indeterminate color="primary" />
        <span v-if="label" class="mt-3">{{ label }}</span>
    </div>
</template>
