<script setup lang="ts">
import EmptyState from "@/components/EmptyState.vue";
import ErrorState from "@/components/ErrorState.vue";
import LoadingState from "@/components/LoadingState.vue";
import type { CategoryTreeNode, PaperOutlineResponse, SectionResponse } from "@/api/types";
import AnchorNotes from "@/features/notes/AnchorNotes.vue";
import FigureAnchorList from "./FigureAnchorList.vue";
import SectionContentView from "./SectionContentView.vue";
import SectionOutline from "./SectionOutline.vue";

withDefaults(
    defineProps<{
        outline: PaperOutlineResponse | null;
        outlineLoading?: boolean;
        outlineError?: unknown | null;
        activeSectionId: string | null;
        section: SectionResponse | null;
        sectionLoading?: boolean;
        sectionError?: unknown | null;
        paperId?: string;
        paperTitle?: string;
        categories?: CategoryTreeNode[];
    }>(),
    {
        outlineLoading: false,
        sectionLoading: false,
        paperId: undefined,
        paperTitle: undefined,
        categories: () => []
    }
);

const emit = defineEmits<{
    "retry-outline": [];
    "select-section": [id: string];
    "retry-section": [];
    "open-figure": [id: string];
}>();
</script>

<template>
    <div data-testid="paper-reader">
        <LoadingState v-if="outlineLoading && !outline" label="Loading outline..." />
        <ErrorState v-else-if="outlineError && !outline" :error="outlineError" title="Could not load outline" retryable @retry="emit('retry-outline')" />
        <template v-else-if="outline">
            <v-row>
                <v-col cols="12" md="4">
                    <SectionOutline :sections="outline.sections" :active-id="activeSectionId" @select="id => emit('select-section', id)" />
                </v-col>
                <v-col cols="12" md="8">
                    <SectionContentView :section="section" :loading="sectionLoading" :error="sectionError" @retry="emit('retry-section')" />
                    <AnchorNotes
                        v-if="section && paperId"
                        :parent="{ type: 'section', id: section.id }"
                        :label="`Section: ${section.title || section.kind}`"
                        :paper-id="paperId"
                        :paper-title="paperTitle"
                        :categories="categories"
                    />
                </v-col>
            </v-row>
            <FigureAnchorList :figures="outline.figures" @open="id => emit('open-figure', id)" />
            <EmptyState
                v-if="outline.sections.length === 0 && outline.figures.length === 0"
                title="No structured sections available for this paper"
                description="This paper has no parsed sections or figures yet."
                icon="mdi-book-open-page-variant-outline"
            />
        </template>
    </div>
</template>
