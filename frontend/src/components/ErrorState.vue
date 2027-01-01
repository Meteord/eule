<script setup lang="ts">
import { computed, getCurrentInstance } from "vue";
import { formatApiError } from "@/api/client";

const props = withDefaults(
    defineProps<{
        error: unknown;
        title?: string;
        retryLabel?: string;
        retryable?: boolean;
    }>(),
    {
        title: "Something went wrong",
        retryLabel: "Retry",
        retryable: false
    }
);

const emit = defineEmits<{ retry: [] }>();

const instance = getCurrentInstance();
const message = computed(() => formatApiError(props.error));
const showRetry = computed(() => props.retryable || typeof instance?.vnode.props?.onRetry === "function");
</script>

<template>
    <v-alert type="error" variant="tonal" :title="title">
        <p class="mb-2">{{ message }}</p>
        <v-btn v-if="showRetry" variant="text" color="error" @click="emit('retry')">{{ retryLabel }}</v-btn>
    </v-alert>
</template>
