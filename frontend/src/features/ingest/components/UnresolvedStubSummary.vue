<script setup lang="ts">
import { computed } from "vue";
import { usePapers } from "@/api/hooks/papers";

const emit = defineEmits<{ "show-stubs": [] }>();

const { data, isPending, isError } = usePapers(() => ({ limit: 1, offset: 0, status: "stub" }));
const count = computed(() => data.value?.total ?? null);
const hasStubs = computed(() => (count.value ?? 0) > 0);
</script>

<template>
    <v-card variant="outlined" class="mb-4" data-stub-summary>
        <v-card-text class="d-flex flex-wrap align-center ga-3">
            <v-icon icon="mdi-link-variant-off" color="grey-darken-1" aria-hidden="true" />
            <div class="flex-grow-1">
                <div class="text-subtitle-2">Unresolved stubs</div>
                <div v-if="count !== null" class="text-body-2 text-medium-emphasis" data-stub-count>
                    {{ count }} unresolved {{ count === 1 ? "stub" : "stubs" }} in your library. Add a source to upgrade one in place.
                </div>
                <div v-else-if="isError" class="text-body-2 text-medium-emphasis" data-stub-count-error>Could not load unresolved stubs.</div>
                <div v-else-if="isPending" class="text-body-2 text-medium-emphasis" data-stub-count-loading>Checking unresolved stubs...</div>
            </div>
            <v-btn v-if="hasStubs" color="primary" variant="tonal" type="button" data-show-stubs @click="emit('show-stubs')"> Show unresolved stubs </v-btn>
        </v-card-text>
    </v-card>
</template>
