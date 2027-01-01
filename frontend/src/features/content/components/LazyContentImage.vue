<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from "vue";
import { formatApiError } from "@/api/client";
import { useContentImageBlob } from "../hooks";

const props = withDefaults(
    defineProps<{
        url: string | null;
        alt?: string;
        eager?: boolean;
        height?: string;
    }>(),
    {
        alt: "",
        eager: false,
        height: "160px"
    }
);

const root = ref<HTMLElement | null>(null);
const visible = ref(props.eager || typeof IntersectionObserver === "undefined");
let observer: IntersectionObserver | null = null;
let objectUrl: string | null = null;

const { data, isPending, isError, error, refetch } = useContentImageBlob(() => props.url, { enabled: () => visible.value && Boolean(props.url) });
const imageSrc = ref<string | null>(null);

function revokeObjectUrl() {
    if (objectUrl && typeof URL !== "undefined" && typeof URL.revokeObjectURL === "function") {
        URL.revokeObjectURL(objectUrl);
    }
    objectUrl = null;
}

function updateObjectUrl(blob: Blob | null | undefined) {
    revokeObjectUrl();
    imageSrc.value = null;
    if (!blob) return;
    if (typeof URL !== "undefined" && typeof URL.createObjectURL === "function") {
        objectUrl = URL.createObjectURL(blob);
        imageSrc.value = objectUrl;
    }
}

watch(data, blob => updateObjectUrl(blob), { immediate: true });

onMounted(() => {
    if (!root.value || props.eager || visible.value) return;
    if (typeof IntersectionObserver === "undefined") {
        visible.value = true;
        return;
    }
    observer = new IntersectionObserver(
        entries => {
            if (entries.some(entry => entry.isIntersecting)) {
                visible.value = true;
                observer?.disconnect();
                observer = null;
            }
        },
        { rootMargin: "120px" }
    );
    observer.observe(root.value);
});

onBeforeUnmount(() => {
    observer?.disconnect();
    revokeObjectUrl();
});
</script>

<template>
    <div ref="root" class="lazy-content-image" :style="{ minHeight: height }">
        <div v-if="!url" class="d-flex flex-column align-center justify-center text-medium-emphasis pa-3" :style="{ minHeight: height }">
            <v-icon icon="mdi-image-off-outline" size="32" />
            <span class="text-caption">No image</span>
        </div>
        <div v-else-if="!visible" class="d-flex align-center justify-center bg-grey-lighten-4" :style="{ minHeight: height }" aria-hidden="true">
            <v-icon icon="mdi-image-outline" size="32" class="text-medium-emphasis" />
        </div>
        <div v-else-if="isPending" class="d-flex align-center justify-center" :style="{ minHeight: height }" role="status" aria-label="Loading image">
            <v-progress-circular indeterminate size="28" color="primary" />
        </div>
        <div v-else-if="isError" class="d-flex flex-column align-center justify-center text-center pa-2" :style="{ minHeight: height }">
            <v-icon icon="mdi-image-broken-variant" size="28" color="error" />
            <span class="text-caption text-error mt-1">{{ formatApiError(error) }}</span>
            <v-btn size="small" variant="text" color="primary" @click="refetch()">Retry</v-btn>
        </div>
        <img v-else-if="imageSrc" :src="imageSrc" :alt="alt" class="w-100 d-block" style="max-height: 360px; object-fit: contain" />
    </div>
</template>
