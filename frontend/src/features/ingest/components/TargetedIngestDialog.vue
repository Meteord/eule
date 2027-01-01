<script setup lang="ts">
import { computed, ref, watch } from "vue";
import type { IdentifierLookupCandidate, Paper, PaperIngestResponse } from "@/api/types";
import PaperStatusChip from "@/components/PaperStatusChip.vue";
import PaperMetadataEditDialog from "@/features/papers/components/PaperMetadataEditDialog.vue";
import { paperDisplayTitle, type IdentifierContradiction } from "../validation";
import { useIdentifierLookup } from "../useIdentifierLookup";
import { useTargetedIngest } from "../useTargetedIngest";
import FileDropZone from "./FileDropZone.vue";
import JobProgressCard from "./JobProgressCard.vue";

const props = defineProps<{
    modelValue: boolean;
    paper: Paper;
}>();

const emit = defineEmits<{
    "update:modelValue": [value: boolean];
    success: [result: PaperIngestResponse];
}>();

const currentPaper = ref<Paper>(props.paper);
watch(
    () => props.paper,
    value => {
        currentPaper.value = value;
    }
);
const target = computed(() => currentPaper.value);

const flow = useTargetedIngest(() => currentPaper.value);
const {
    mode,
    file,
    url,
    identifier,
    touched,
    isPending,
    serverError,
    showPrefillHint,
    canSubmit,
    formDisabled,
    blocked,
    blockReason,
    targetEligible,
    paperStatusActive,
    activeJobId,
    followJobId,
    formErrors,
    conflictPaperIds,
    conflictIdentifiers,
    contradictions,
    fieldError,
    reset,
    onFileSelected,
    onFileReject,
    submit
} = flow;

const lookup = useIdentifierLookup(() => currentPaper.value);
const {
    status: lookupStatus,
    candidates: lookupCandidates,
    provider: lookupProvider,
    error: lookupError,
    hasIdentifiers,
    needsTitle: lookupNeedsTitle,
    canLookup,
    lookup: runIdentifierLookup,
    reset: resetLookup
} = lookup;

type LookupIdentifierKind = "doi" | "arxiv_id" | "openalex_id";

interface CandidateIdentifierOption {
    kind: LookupIdentifierKind;
    value: string;
    label: string;
}

const selectedLookupIdentifier = ref<string | null>(null);
const metadataEditOpen = ref(false);

const title = computed(() => (currentPaper.value.status === "failed" ? "Change source" : "Ingest this paper"));
const submitLabel = computed(() => {
    if (isPending.value) return "Submitting...";
    return currentPaper.value.status === "failed" ? "Change source" : "Ingest this paper";
});
const targetMetaLine = computed(() => {
    const parts: string[] = [];
    if (currentPaper.value.venue) parts.push(currentPaper.value.venue);
    if (currentPaper.value.year !== null) parts.push(String(currentPaper.value.year));
    return parts.join(" · ");
});
const identifierHint = computed(() => {
    if (showPrefillHint.value) return "Prefilled from this paper. Review and confirm before submitting.";
    if (selectedLookupIdentifier.value !== null && selectedLookupIdentifier.value === identifier.value.trim()) {
        return "Filled from a lookup candidate. Review and confirm before submitting.";
    }
    return "Accepted: DOI, arXiv ID or OpenAlex work ID.";
});

const CONTRADICTION_LABELS: Record<string, string> = {
    doi: "DOI",
    arxiv_id: "arXiv ID",
    openalex_id: "OpenAlex ID"
};

function contradictionLabel(name: string): string {
    return CONTRADICTION_LABELS[name] ?? name;
}

function contradictionDetail(entry: IdentifierContradiction): string {
    if (entry.values && entry.values.length > 0) return entry.values.join(" vs ");
    if (entry.existing !== undefined && entry.candidate !== undefined) return `existing ${entry.existing}, supplied ${entry.candidate}`;
    if (entry.existing !== undefined) return `existing ${entry.existing}`;
    if (entry.candidate !== undefined) return `supplied ${entry.candidate}`;
    return "";
}

function candidateIdentifierOptions(candidate: IdentifierLookupCandidate): CandidateIdentifierOption[] {
    const options: CandidateIdentifierOption[] = [];
    if (candidate.doi) options.push({ kind: "doi", value: candidate.doi, label: `DOI ${candidate.doi}` });
    if (candidate.arxiv_id) options.push({ kind: "arxiv_id", value: candidate.arxiv_id, label: `arXiv ${candidate.arxiv_id}` });
    if (candidate.openalex_id) options.push({ kind: "openalex_id", value: candidate.openalex_id, label: `OpenAlex ${candidate.openalex_id}` });
    return options;
}

function candidateMetaLine(candidate: IdentifierLookupCandidate): string {
    const parts: string[] = [];
    if (candidate.year !== null) parts.push(String(candidate.year));
    if (candidate.venue) parts.push(candidate.venue);
    return parts.join(" · ");
}

function selectLookupIdentifier(option: CandidateIdentifierOption) {
    mode.value = "identifier";
    identifier.value = option.value;
    touched.identifier = true;
    selectedLookupIdentifier.value = option.value;
}

async function runLookup() {
    selectedLookupIdentifier.value = null;
    await runIdentifierLookup();
}

function openMetadataEdit() {
    metadataEditOpen.value = true;
}

function onMetadataUpdated(updated: Paper) {
    currentPaper.value = updated;
    metadataEditOpen.value = false;
    resetLookup();
    selectedLookupIdentifier.value = null;
}

watch(identifier, value => {
    if (selectedLookupIdentifier.value !== null && value.trim() !== selectedLookupIdentifier.value) {
        selectedLookupIdentifier.value = null;
    }
});

watch(
    () => props.modelValue,
    open => {
        if (open) {
            currentPaper.value = props.paper;
            reset();
        }
        resetLookup();
        selectedLookupIdentifier.value = null;
        metadataEditOpen.value = false;
    },
    { immediate: true }
);

function close() {
    if (isPending.value) return;
    emit("update:modelValue", false);
}

function onUpdateOpen(value: boolean) {
    if (!value) close();
}

async function onSubmit() {
    const response = await submit();
    if (!response) return;
    emit("success", response);
    emit("update:modelValue", false);
}
</script>

<template>
    <v-dialog :model-value="modelValue" max-width="720" persistent @update:model-value="onUpdateOpen">
        <v-card :title="title" data-testid="targeted-ingest-dialog">
            <v-card-text>
                <div class="target-paper rounded border pa-3 mb-4" data-testid="target-paper-summary">
                    <div class="d-flex flex-wrap align-center ga-2">
                        <span class="text-caption text-medium-emphasis">Target paper</span>
                        <PaperStatusChip :status="target.status" :has-pdf="target.has_pdf" />
                    </div>
                    <div class="text-subtitle-1 font-weight-medium mt-1" data-testid="target-paper-title">{{ paperDisplayTitle(target) }}</div>
                    <div v-if="targetMetaLine" class="text-body-2 text-medium-emphasis" data-testid="target-paper-meta">{{ targetMetaLine }}</div>
                    <div class="text-body-2 mt-1 d-flex flex-wrap ga-3" data-testid="target-paper-identifiers">
                        <span v-if="target.doi">DOI: {{ target.doi }}</span>
                        <span v-if="target.arxiv_id">arXiv: {{ target.arxiv_id }}</span>
                        <span v-if="target.openalex_id">OpenAlex: {{ target.openalex_id }}</span>
                        <span v-if="!hasIdentifiers" class="text-medium-emphasis">No known identifiers</span>
                    </div>
                    <div class="text-caption text-medium-emphasis mt-1">
                        Paper ID: <code>{{ target.id }}</code>
                    </div>
                </div>

                <v-alert type="info" variant="tonal" density="compact" class="mb-4" data-testid="target-upgrade-note">
                    This source upgrades the existing paper in place and keeps its notes, categories, ratings, metadata and citations.
                </v-alert>

                <v-alert
                    v-if="target.status === 'failed' && target.ingest_error"
                    type="error"
                    variant="tonal"
                    density="compact"
                    class="mb-4"
                    data-testid="target-last-failure"
                >
                    <div class="font-weight-medium">Last ingestion failure</div>
                    <div>{{ target.ingest_error }}</div>
                </v-alert>

                <v-alert v-if="blockReason === 'active'" type="info" variant="tonal" class="mb-4" data-testid="target-active-job-alert">
                    <div class="font-weight-medium">Active ingestion job</div>
                    <p class="text-body-2 mb-1">
                        This paper already has an active ingestion job{{ paperStatusActive ? ` (${target.status})` : "" }}. Its source cannot be replaced while
                        the job is active.
                    </p>
                    <p v-if="activeJobId" class="text-body-2 mb-0">
                        Job <code>{{ activeJobId }}</code>
                    </p>
                </v-alert>
                <v-alert v-else-if="blockReason === 'ineligible'" type="warning" variant="tonal" class="mb-4" data-testid="target-ineligible-alert">
                    Only stub or failed papers can be ingested from this flow. This paper is {{ target.status }}.
                </v-alert>

                <JobProgressCard v-if="followJobId" :paper-id="target.id" :job-id="followJobId" />

                <v-alert v-if="serverError" type="error" variant="tonal" class="mb-4" role="alert" :title="serverError.title" data-testid="target-ingest-error">
                    <p v-for="(message, index) in formErrors" :key="index" class="mb-1">{{ message }}</p>
                    <div v-if="serverError.identityMismatch && contradictions.length > 0" class="mt-2" data-testid="target-identity-mismatch">
                        <div class="text-body-2 font-weight-medium mb-1">Conflicting identifiers on this paper:</div>
                        <ul class="pl-5">
                            <li v-for="[name, entry] in contradictions" :key="name">{{ contradictionLabel(name) }}: {{ contradictionDetail(entry) }}</li>
                        </ul>
                    </div>
                    <div v-if="conflictPaperIds.length > 0" class="mt-2" data-testid="target-conflict-papers">
                        <div class="text-body-2 font-weight-medium mb-1">Existing paper with this identifier:</div>
                        <ul class="pl-5">
                            <li v-for="paperId in conflictPaperIds" :key="paperId">
                                <router-link :to="{ name: 'paper-detail', params: { id: paperId } }">{{ paperId }}</router-link>
                            </li>
                        </ul>
                    </div>
                    <div v-if="conflictIdentifiers.length > 0" class="text-caption mt-2">
                        <span v-for="([key, paperId], index) in conflictIdentifiers" :key="key">
                            {{ key }} → {{ paperId }}<span v-if="index < conflictIdentifiers.length - 1">, </span>
                        </span>
                    </div>
                    <div v-if="serverError.activeJobId" class="text-body-2 mt-2">
                        Active job: <code>{{ serverError.activeJobId }}</code> (not replaced)
                    </div>
                </v-alert>

                <form novalidate @submit.prevent="onSubmit">
                    <v-btn-toggle v-model="mode" mandatory divided color="primary" :disabled="formDisabled" class="mb-4" aria-label="Ingest source mode">
                        <v-btn value="upload" type="button" :disabled="formDisabled" prepend-icon="mdi-file-upload-outline">PDF upload</v-btn>
                        <v-btn value="url" type="button" :disabled="formDisabled" prepend-icon="mdi-link-variant">URL</v-btn>
                        <v-btn value="identifier" type="button" :disabled="formDisabled" prepend-icon="mdi-identifier">Identifier</v-btn>
                    </v-btn-toggle>

                    <v-progress-linear v-if="isPending" indeterminate color="primary" class="mb-4" aria-label="Submitting ingestion request" />

                    <template v-if="mode === 'upload'">
                        <FileDropZone
                            :model-value="file"
                            :disabled="formDisabled"
                            :error="fieldError('file')"
                            @update:model-value="onFileSelected"
                            @reject="onFileReject"
                        />
                    </template>

                    <v-text-field
                        v-else-if="mode === 'url'"
                        v-model="url"
                        label="PDF URL"
                        data-field="url"
                        placeholder="https://example.org/paper.pdf"
                        hint="Direct link to a PDF (http or https)"
                        persistent-hint
                        :disabled="formDisabled"
                        :error-messages="fieldError('url')"
                        hide-details="auto"
                        autocomplete="off"
                        @blur="touched.url = true"
                    />

                    <div v-else>
                        <v-text-field
                            v-model="identifier"
                            label="DOI, arXiv or OpenAlex ID"
                            data-field="identifier"
                            placeholder="10.1000/example, arXiv:2101.00001 or W2741809807"
                            :hint="identifierHint"
                            persistent-hint
                            :disabled="formDisabled"
                            :error-messages="fieldError('identifier')"
                            hide-details="auto"
                            autocomplete="off"
                            @blur="touched.identifier = true"
                        />

                        <div v-if="!hasIdentifiers && targetEligible" class="identifier-lookup rounded border pa-3 mt-4" data-testid="identifier-lookup">
                            <div class="d-flex flex-wrap align-start justify-space-between ga-3">
                                <div>
                                    <div class="text-subtitle-2 font-weight-medium">Find an identifier</div>
                                    <div class="text-caption text-medium-emphasis">
                                        Searches OpenAlex with this paper's title, authors and year. Nothing changes and nothing is submitted until you choose
                                        an identifier and confirm ingestion.
                                    </div>
                                </div>
                                <v-btn
                                    type="button"
                                    variant="tonal"
                                    prepend-icon="mdi-magnify"
                                    data-testid="identifier-lookup-button"
                                    :loading="lookupStatus === 'loading'"
                                    :disabled="formDisabled || !canLookup"
                                    @click="runLookup"
                                >
                                    Look up this paper
                                </v-btn>
                            </div>

                            <v-alert
                                v-if="lookupNeedsTitle"
                                type="info"
                                variant="tonal"
                                density="compact"
                                class="mt-3"
                                data-testid="identifier-lookup-title-hint"
                            >
                                Add a title before looking up this paper.
                                <v-btn size="small" variant="text" type="button" data-testid="identifier-lookup-edit-metadata" @click="openMetadataEdit">
                                    Edit metadata
                                </v-btn>
                            </v-alert>

                            <div v-if="lookupStatus === 'loading'" class="mt-3" data-testid="identifier-lookup-loading">
                                <v-progress-linear indeterminate color="primary" class="mb-1" aria-label="Looking up identifier candidates" />
                                <span class="text-caption text-medium-emphasis">Searching for candidates...</span>
                            </div>

                            <v-alert
                                v-else-if="lookupStatus === 'error' && lookupError"
                                type="error"
                                variant="tonal"
                                density="compact"
                                class="mt-3"
                                role="alert"
                                data-testid="identifier-lookup-error"
                            >
                                <div class="font-weight-medium">{{ lookupError.title }}</div>
                                <div class="mb-2">{{ lookupError.message }}</div>
                                <div class="d-flex flex-wrap ga-2">
                                    <v-btn size="small" type="button" data-testid="identifier-lookup-retry" @click="runLookup">Retry</v-btn>
                                    <v-btn size="small" variant="text" type="button" data-testid="identifier-lookup-edit-metadata" @click="openMetadataEdit">
                                        Edit metadata
                                    </v-btn>
                                </div>
                            </v-alert>

                            <div v-else-if="lookupStatus === 'loaded' && lookupCandidates.length === 0" class="mt-3" data-testid="identifier-lookup-empty">
                                <v-alert type="info" variant="tonal" density="compact">
                                    <div class="font-weight-medium">No identifiable candidates found</div>
                                    <div class="mb-2">Check the paper's title, venue and year, edit the metadata if needed, then look up again.</div>
                                    <div class="d-flex flex-wrap ga-2">
                                        <v-btn size="small" type="button" data-testid="identifier-lookup-retry" @click="runLookup">Look up again</v-btn>
                                        <v-btn
                                            size="small"
                                            variant="text"
                                            type="button"
                                            data-testid="identifier-lookup-edit-metadata"
                                            @click="openMetadataEdit"
                                        >
                                            Edit metadata
                                        </v-btn>
                                    </div>
                                </v-alert>
                            </div>

                            <div v-else-if="lookupStatus === 'loaded' && lookupCandidates.length > 0" class="mt-3" data-testid="identifier-lookup-results">
                                <div class="text-caption text-medium-emphasis mb-2">
                                    Candidates from {{ lookupProvider }}. Choose an identifier to fill the field; you still need to confirm ingestion below.
                                </div>
                                <div
                                    v-for="(candidate, index) in lookupCandidates"
                                    :key="`${candidate.openalex_id ?? candidate.doi ?? candidate.arxiv_id ?? index}`"
                                    class="lookup-candidate rounded border pa-3 mb-2"
                                    :data-testid="`lookup-candidate-${index}`"
                                >
                                    <div class="font-weight-medium">{{ candidate.title || "Untitled candidate" }}</div>
                                    <div v-if="candidate.authors.length > 0" class="text-body-2 text-medium-emphasis">{{ candidate.authors.join(", ") }}</div>
                                    <div v-if="candidateMetaLine(candidate)" class="text-body-2 text-medium-emphasis">{{ candidateMetaLine(candidate) }}</div>
                                    <div v-if="candidateIdentifierOptions(candidate).length > 0" class="d-flex flex-wrap ga-2 mt-2">
                                        <v-btn
                                            v-for="option in candidateIdentifierOptions(candidate)"
                                            :key="option.kind"
                                            type="button"
                                            size="small"
                                            :variant="selectedLookupIdentifier === option.value ? 'flat' : 'tonal'"
                                            :color="selectedLookupIdentifier === option.value ? 'primary' : undefined"
                                            :data-testid="`lookup-use-${index}-${option.kind}`"
                                            @click="selectLookupIdentifier(option)"
                                        >
                                            Use {{ option.label }}
                                        </v-btn>
                                    </div>
                                    <div v-else class="text-caption text-medium-emphasis mt-2">No canonical identifier - cannot be selected.</div>
                                </div>
                            </div>
                        </div>
                    </div>

                    <div class="d-flex flex-wrap align-center ga-3 mt-6">
                        <v-btn type="submit" color="primary" data-target-submit :loading="isPending" :disabled="!canSubmit">
                            {{ submitLabel }}
                        </v-btn>
                        <span v-if="blocked && !isPending" class="text-caption text-medium-emphasis">Source changes are unavailable.</span>
                        <span v-else-if="isPending" class="text-body-2 text-medium-emphasis">Submitting source...</span>
                    </div>
                </form>
            </v-card-text>
            <v-card-actions>
                <v-spacer />
                <v-btn variant="text" type="button" :disabled="isPending" data-target-cancel @click="close">Cancel</v-btn>
            </v-card-actions>
        </v-card>
    </v-dialog>
    <PaperMetadataEditDialog v-model="metadataEditOpen" :paper="target" @updated="onMetadataUpdated" />
</template>

<style scoped>
.target-paper,
.identifier-lookup,
.lookup-candidate {
    border-color: rgba(0, 0, 0, 0.12);
}
</style>
