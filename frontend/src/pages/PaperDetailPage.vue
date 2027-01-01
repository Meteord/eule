<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { useQueryClient } from "@tanstack/vue-query";
import { formatApiError, isNotFound } from "@/api/client";
import { papersKeys } from "@/api/queryKeys";
import type { CitationItem } from "@/api/types";
import ErrorState from "@/components/ErrorState.vue";
import LoadingState from "@/components/LoadingState.vue";
import CitationList from "@/features/content/components/CitationList.vue";
import FigureDialog from "@/features/content/components/FigureDialog.vue";
import PaperReader from "@/features/content/components/PaperReader.vue";
import { usePaperCitationsQuery, usePaperReferencesQuery, useSectionQuery } from "@/features/content/hooks";
import JobProgressCard from "@/features/ingest/components/JobProgressCard.vue";
import TargetedIngestDialog from "@/features/ingest/components/TargetedIngestDialog.vue";
import { useIngestJobs } from "@/features/ingest/useIngestJobs";
import { isActiveJobState, isActivePaperStatus, isTerminalJobState } from "@/features/ingest/validation";
import PaperHeader from "@/features/papers/components/PaperHeader.vue";
import PaperMetadataEditDialog from "@/features/papers/components/PaperMetadataEditDialog.vue";
import RelatedPaperList from "@/features/papers/components/RelatedPaperList.vue";
import NoteTree from "@/features/notes/NoteTree.vue";
import { usePaperUrlState, type PaperTab } from "@/features/papers/composables/usePaperUrlState";
import { usePaperNotesQuery, usePaperOutlineQuery, usePaperQuery, usePaperRatingMutation, usePaperRelatedQuery } from "@/features/papers/hooks";
import { useCategoriesQuery } from "@/features/categories/hooks";

const props = defineProps<{ id: string }>();

const paperQuery = usePaperQuery(() => props.id);
const categoriesQuery = useCategoriesQuery();
const { state, setTab, setSection, setFigure } = usePaperUrlState();
const ingestRegistry = useIngestJobs();
const queryClient = useQueryClient();

const paper = computed(() => paperQuery.data.value ?? null);
const paperError = computed(() => paperQuery.error.value);
const paperLoaded = computed(() => paperQuery.isSuccess.value && paper.value !== null);
const categories = computed(() => categoriesQuery.data.value?.items ?? []);
const paperNotFound = computed(() => isNotFound(paperError.value));

const outlineQuery = usePaperOutlineQuery(
    () => props.id,
    computed(() => paperLoaded.value)
);
const outline = computed(() => outlineQuery.data.value ?? null);
const activeSectionId = computed<string | null>(() => {
    if (state.value.section) return state.value.section;
    return outline.value?.sections[0]?.id ?? null;
});
const sectionQuery = useSectionQuery(
    activeSectionId,
    computed(() => paperLoaded.value && activeSectionId.value !== null)
);

const previewPage = { limit: 5, offset: 0 };
const notesPreviewQuery = usePaperNotesQuery(
    () => props.id,
    previewPage,
    computed(() => paperLoaded.value)
);
const notesTotal = computed<number | null>(() => notesPreviewQuery.data.value?.total ?? null);

const referencesOffset = ref(0);
const citationsOffset = ref(0);
const relatedOffset = ref(0);
const referencesLimit = 20;
const citationsLimit = 20;
const relatedLimit = 10;

const referencesPage = computed(() => ({ limit: referencesLimit, offset: referencesOffset.value }));
const citationsPage = computed(() => ({ limit: citationsLimit, offset: citationsOffset.value }));
const relatedPage = computed(() => ({ limit: relatedLimit, offset: relatedOffset.value }));

watch([() => props.id, () => state.value.tab], () => {
    referencesOffset.value = 0;
    citationsOffset.value = 0;
    relatedOffset.value = 0;
});

const referencesQuery = usePaperReferencesQuery(
    () => props.id,
    referencesPage,
    computed(() => paperLoaded.value && state.value.tab === "references")
);
const citationsQuery = usePaperCitationsQuery(
    () => props.id,
    citationsPage,
    computed(() => paperLoaded.value && state.value.tab === "citations")
);
const relatedQuery = usePaperRelatedQuery(
    () => props.id,
    relatedPage,
    computed(() => paperLoaded.value && state.value.tab === "related")
);
const ratingMutation = usePaperRatingMutation(() => props.id);

const editOpen = ref(false);
const ingestOpen = ref(false);

const citationTarget = ref<CitationItem | null>(null);
const citationTargetId = computed(() => citationTarget.value?.paper_id ?? "");
const citationTargetQuery = usePaperQuery(citationTargetId);
const citationTargetPaper = computed(() => citationTargetQuery.data.value ?? null);
const citationTargetError = computed(() => (citationTargetQuery.isError.value ? citationTargetQuery.error.value : null));
const citationTargetLoading = computed(() => {
    return citationTarget.value !== null && citationTargetPaper.value === null && citationTargetError.value === null;
});

const trackedIngest = computed(() => ingestRegistry.trackedJobForPaper(props.id));
const trackedIngestId = computed(() => {
    const entry = trackedIngest.value;
    if (!entry || entry.dismissed || entry.missing) return null;
    return entry.jobId;
});
const trackedIngestActive = computed(() => {
    const entry = trackedIngest.value;
    if (!entry || entry.dismissed || entry.missing) return false;
    return entry.state === null || isActiveJobState(entry.state);
});
const showIngestProgress = computed(() => {
    if (!paper.value) return false;
    return isActivePaperStatus(paper.value.status) || trackedIngestActive.value;
});
const ingestProgressStatus = computed(() => {
    if (paper.value && isActivePaperStatus(paper.value.status)) return paper.value.status;
    const entry = trackedIngest.value;
    if (entry?.paperStatus && isActivePaperStatus(entry.paperStatus)) return entry.paperStatus;
    return "queued";
});

async function setRating(value: 1 | 2 | 3 | 4 | 5) {
    try {
        await ratingMutation.mutateAsync(value);
    } catch {
        // API errors are surfaced in the snackbar by useApiMutation; keep the previous rating.
    }
}

function selectTab(tab: unknown) {
    if (typeof tab === "string") void setTab(tab as PaperTab);
}

function setReferencesPage(offset: number) {
    referencesOffset.value = offset;
}

function setCitationsPage(offset: number) {
    citationsOffset.value = offset;
}

function setRelatedPage(offset: number) {
    relatedOffset.value = offset;
}

function openCitationIngest(item: CitationItem) {
    citationTarget.value = item;
}

function closeCitationIngest() {
    citationTarget.value = null;
}

function onCitationDialogToggle(value: boolean) {
    if (!value) closeCitationIngest();
}

function refreshCitationLists() {
    return Promise.all([
        queryClient.invalidateQueries({ queryKey: papersKeys.references(props.id, referencesPage.value) }),
        queryClient.invalidateQueries({ queryKey: papersKeys.citations(props.id, citationsPage.value) })
    ]);
}

function refreshAfterCitationJob(paperId: string) {
    return Promise.all([
        refreshCitationLists(),
        queryClient.invalidateQueries({ queryKey: papersKeys.detail(paperId) }),
        queryClient.invalidateQueries({ queryKey: papersKeys.lists() })
    ]);
}

function onCitationIngestSuccess() {
    void refreshCitationLists();
}

const handledTerminalCitationJobs = new Set<string>();
const visibleCitationPaperIds = computed(() => {
    const ids = new Set<string>();
    for (const item of referencesQuery.data.value?.items ?? []) ids.add(item.paper_id);
    for (const item of citationsQuery.data.value?.items ?? []) ids.add(item.paper_id);
    if (citationTarget.value) ids.add(citationTarget.value.paper_id);
    return ids;
});
const terminalTrackedJobs = computed(() =>
    ingestRegistry.trackedJobs.value
        .filter(entry => !entry.missing && entry.state !== null && isTerminalJobState(entry.state))
        .map(entry => ({ paperId: entry.paperId, jobId: entry.jobId, state: entry.state }))
);
watch(
    [terminalTrackedJobs, visibleCitationPaperIds],
    ([entries, visibleIds]) => {
        for (const entry of entries) {
            if (!visibleIds.has(entry.paperId)) continue;
            const key = `${entry.paperId}:${entry.jobId}:${entry.state}`;
            if (handledTerminalCitationJobs.has(key)) continue;
            handledTerminalCitationJobs.add(key);
            void refreshAfterCitationJob(entry.paperId);
        }
    },
    { immediate: true }
);

function outlineLoading() {
    return outlineQuery.isLoading.value;
}

function sectionLoading() {
    return activeSectionId.value !== null && sectionQuery.isLoading.value;
}

const outlineError = computed(() => (outlineQuery.isError.value ? outlineQuery.error.value : null));
const sectionError = computed(() => (sectionQuery.isError.value ? sectionQuery.error.value : null));
const referencesError = computed(() => (referencesQuery.isError.value ? referencesQuery.error.value : null));
const citationsError = computed(() => (citationsQuery.isError.value ? citationsQuery.error.value : null));
const relatedError = computed(() => (relatedQuery.isError.value ? relatedQuery.error.value : null));
</script>

<template>
    <section>
        <div class="mb-3">
            <v-btn variant="text" prepend-icon="mdi-arrow-left" :to="{ name: 'search' }">Back to search</v-btn>
        </div>

        <LoadingState v-if="paperQuery.isLoading.value" label="Loading paper..." />

        <div v-else-if="paperNotFound" data-testid="paper-not-found">
            <h1 class="text-h5 mb-2">Paper not found</h1>
            <v-alert type="error" variant="tonal" class="mb-3">{{ formatApiError(paperError) }}</v-alert>
            <p class="text-body-2 text-medium-emphasis">
                Paper ID: <code>{{ id }}</code>
            </p>
            <v-btn color="primary" :to="{ name: 'search' }">Back to search</v-btn>
        </div>

        <div v-else-if="paperQuery.isError.value">
            <ErrorState :error="paperError" title="Could not load paper" retryable @retry="paperQuery.refetch()" />
            <v-btn variant="text" class="mt-3" :to="{ name: 'search' }">Back to search</v-btn>
        </div>

        <template v-else-if="paper">
            <PaperHeader
                :paper="paper"
                :categories="categories"
                :rating-pending="ratingMutation.isPending.value"
                @rate="setRating"
                @edit="editOpen = true"
                @ingest="ingestOpen = true"
            />

            <div v-if="showIngestProgress" class="mb-4" data-testid="paper-ingest-progress">
                <v-card variant="outlined">
                    <v-card-text>
                        <div class="d-flex align-center flex-wrap ga-3">
                            <v-progress-circular indeterminate size="20" color="primary" />
                            <span class="text-subtitle-2">Ingesting paper: {{ ingestProgressStatus }}</span>
                        </div>
                        <v-progress-linear indeterminate color="primary" class="mt-3" aria-label="Ingestion in progress" />
                    </v-card-text>
                </v-card>
            </div>

            <JobProgressCard v-if="trackedIngestId" :paper-id="id" :job-id="trackedIngestId" />

            <v-tabs :model-value="state.tab" class="mb-4" @update:model-value="selectTab">
                <v-tab value="reader" data-testid="tab-reader">Reader</v-tab>
                <v-tab value="references" data-testid="tab-references">References</v-tab>
                <v-tab value="citations" data-testid="tab-citations">Citations</v-tab>
                <v-tab value="related" data-testid="tab-related">Related</v-tab>
                <v-tab value="notes" data-testid="tab-notes">
                    Notes
                    <v-chip v-if="notesTotal !== null" size="x-small" class="ml-2" data-testid="notes-count">{{ notesTotal }}</v-chip>
                </v-tab>
            </v-tabs>

            <div v-if="state.tab === 'reader'" data-testid="tab-panel-reader">
                <PaperReader
                    :outline="outline"
                    :outline-loading="outlineLoading()"
                    :outline-error="outlineError"
                    :active-section-id="activeSectionId"
                    :section="sectionQuery.data.value ?? null"
                    :section-loading="sectionLoading()"
                    :section-error="sectionError"
                    :paper-id="id"
                    :paper-title="paper.title ?? undefined"
                    :categories="categories"
                    @retry-outline="outlineQuery.refetch()"
                    @select-section="sectionId => setSection(sectionId)"
                    @retry-section="sectionQuery.refetch()"
                    @open-figure="figureId => setFigure(figureId)"
                />
            </div>

            <div v-else-if="state.tab === 'references'" data-testid="tab-panel-references">
                <CitationList
                    title="References"
                    :items="referencesQuery.data.value?.items ?? []"
                    :total="referencesQuery.data.value?.total ?? 0"
                    :limit="referencesQuery.data.value?.limit ?? referencesLimit"
                    :offset="referencesQuery.data.value?.offset ?? referencesOffset"
                    :loading="referencesQuery.isLoading.value"
                    :fetching="referencesQuery.isFetching.value"
                    :error="referencesError"
                    empty-title="No references found"
                    @retry="referencesQuery.refetch()"
                    @page="setReferencesPage"
                    @ingest="openCitationIngest"
                />
            </div>

            <div v-else-if="state.tab === 'citations'" data-testid="tab-panel-citations">
                <CitationList
                    title="Citations"
                    :items="citationsQuery.data.value?.items ?? []"
                    :total="citationsQuery.data.value?.total ?? 0"
                    :limit="citationsQuery.data.value?.limit ?? citationsLimit"
                    :offset="citationsQuery.data.value?.offset ?? citationsOffset"
                    :loading="citationsQuery.isLoading.value"
                    :fetching="citationsQuery.isFetching.value"
                    :error="citationsError"
                    empty-title="No citations found"
                    @retry="citationsQuery.refetch()"
                    @page="setCitationsPage"
                    @ingest="openCitationIngest"
                />
            </div>

            <div v-else-if="state.tab === 'related'" data-testid="tab-panel-related">
                <RelatedPaperList
                    :items="relatedQuery.data.value?.items ?? []"
                    :total="relatedQuery.data.value?.total ?? 0"
                    :limit="relatedQuery.data.value?.limit ?? relatedLimit"
                    :offset="relatedQuery.data.value?.offset ?? relatedOffset"
                    :loading="relatedQuery.isLoading.value"
                    :fetching="relatedQuery.isFetching.value"
                    :error="relatedError"
                    @retry="relatedQuery.refetch()"
                    @page="setRelatedPage"
                />
            </div>

            <div v-else-if="state.tab === 'notes'" data-testid="tab-panel-notes">
                <NoteTree :parent="{ type: 'paper', id }" :categories="categories" :paper-id="id" :paper-title="paper.title ?? undefined" />
            </div>

            <PaperMetadataEditDialog v-model="editOpen" :paper="paper" />
            <TargetedIngestDialog v-model="ingestOpen" :paper="paper" />

            <v-dialog :model-value="citationTarget !== null && !citationTargetPaper" max-width="480" persistent @update:model-value="onCitationDialogToggle">
                <v-card :title="citationTarget?.status === 'failed' ? 'Change source' : 'Ingest this paper'" data-testid="citation-target-dialog">
                    <v-card-text>
                        <div v-if="citationTargetLoading" class="d-flex align-center ga-2 text-body-2" role="status" data-testid="citation-target-loading">
                            <v-progress-circular indeterminate size="18" color="primary" />
                            <span>Loading paper details...</span>
                        </div>
                        <v-alert v-else-if="citationTargetError" type="error" variant="tonal" data-testid="citation-target-error">
                            Could not load paper details: {{ formatApiError(citationTargetError) }}
                        </v-alert>
                    </v-card-text>
                    <v-card-actions>
                        <v-btn
                            v-if="citationTargetError"
                            variant="text"
                            type="button"
                            data-testid="citation-target-retry"
                            @click="citationTargetQuery.refetch()"
                        >
                            Retry
                        </v-btn>
                        <v-spacer />
                        <v-btn variant="text" type="button" data-testid="citation-target-cancel" @click="closeCitationIngest">Cancel</v-btn>
                    </v-card-actions>
                </v-card>
            </v-dialog>

            <TargetedIngestDialog
                v-if="citationTarget && citationTargetPaper"
                :key="citationTargetPaper.id"
                :model-value="citationTarget !== null"
                :paper="citationTargetPaper"
                @update:model-value="onCitationDialogToggle"
                @success="onCitationIngestSuccess"
            />

            <FigureDialog :figure-id="state.figure" :paper-id="id" :paper-title="paper.title ?? undefined" :categories="categories" @close="setFigure(null)" />
        </template>
    </section>
</template>
