<script setup lang="ts">
import { computed } from "vue";
import ErrorState from "@/components/ErrorState.vue";
import LoadingState from "@/components/LoadingState.vue";
import LazyContentImage from "./LazyContentImage.vue";
import { useFigureQuery } from "../hooks";

const props = defineProps<{ figureId: string | null }>();
const emit = defineEmits<{ close: [] }>();

const open = computed(() => props.figureId !== null);
const figureQuery = useFigureQuery(() => props.figureId);

function onUpdateModelValue(value: boolean) {
    if (!value) emit("close");
}
</script>

<template>
    <v-dialog :model-value="open" max-width="860" scrollable @update:model-value="onUpdateModelValue">
        <v-card v-if="figureId" :title="figureQuery.data.value?.label || 'Figure'">
            <v-card-text>
                <LoadingState v-if="figureQuery.isPending.value" label="Loading figure..." />
                <ErrorState
                    v-else-if="figureQuery.isError.value"
                    :error="figureQuery.error.value"
                    title="Could not load figure"
                    retryable
                    @retry="figureQuery.refetch()"
                />
                <template v-else-if="figureQuery.data.value">
                    <LazyContentImage
                        :url="figureQuery.data.value.image_url"
                        :alt="figureQuery.data.value.caption ?? figureQuery.data.value.label ?? 'Figure'"
                        eager
                        height="320px"
                    />
                    <p v-if="figureQuery.data.value.caption" class="text-body-1 mt-3">{{ figureQuery.data.value.caption }}</p>
                    <p v-else-if="!figureQuery.data.value.image_url" class="text-body-2 text-medium-emphasis mt-3">No image available for this figure.</p>
                    <div class="text-caption text-medium-emphasis mt-2 d-flex flex-wrap ga-3">
                        <span v-if="figureQuery.data.value.label">Label: {{ figureQuery.data.value.label }}</span>
                        <span v-if="figureQuery.data.value.page !== null">Page {{ figureQuery.data.value.page }}</span>
                        <span v-if="figureQuery.data.value.bbox">BBox: {{ figureQuery.data.value.bbox.join(", ") }}</span>
                    </div>
                    <details v-if="figureQuery.data.value.ocr_text" class="mt-3">
                        <summary class="text-body-2">OCR text</summary>
                        <p class="text-body-2 mt-2 mb-0" style="white-space: pre-wrap">{{ figureQuery.data.value.ocr_text }}</p>
                    </details>
                </template>
            </v-card-text>
            <v-card-actions>
                <v-spacer />
                <v-btn variant="text" @click="emit('close')">Close</v-btn>
            </v-card-actions>
        </v-card>
    </v-dialog>
</template>
