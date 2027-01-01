<script setup lang="ts">
import { computed } from "vue";
import type { Paper } from "@/api/types";

const props = defineProps<{ paper: Paper }>();

const identifiers = computed(() => {
    const items: { label: string; value: string; href?: string }[] = [];
    if (props.paper.doi) {
        items.push({
            label: "DOI",
            value: props.paper.doi,
            href: `https://doi.org/${encodeURIComponent(props.paper.doi)}`
        });
    }
    if (props.paper.arxiv_id) {
        items.push({
            label: "arXiv",
            value: props.paper.arxiv_id,
            href: `https://arxiv.org/abs/${encodeURIComponent(props.paper.arxiv_id)}`
        });
    }
    if (props.paper.openalex_id) {
        items.push({
            label: "OpenAlex",
            value: props.paper.openalex_id
        });
    }
    return items;
});
</script>

<template>
    <div v-if="identifiers.length > 0" class="d-flex flex-wrap ga-4 mt-2 text-body-2" data-testid="paper-identifiers">
        <div v-for="identifier in identifiers" :key="identifier.label" class="d-flex align-center ga-1">
            <span class="font-weight-medium">{{ identifier.label }}:</span>
            <a v-if="identifier.href" :href="identifier.href" target="_blank" rel="noopener noreferrer" class="text-decoration-none">
                {{ identifier.value }}
            </a>
            <span v-else>{{ identifier.value }}</span>
        </div>
    </div>
</template>
