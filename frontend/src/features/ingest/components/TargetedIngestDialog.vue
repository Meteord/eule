<script setup lang="ts">
import { computed, watch } from "vue";
import type { Paper, PaperIngestResponse } from "@/api/types";
import PaperStatusChip from "@/components/PaperStatusChip.vue";
import { paperDisplayTitle, type IdentifierContradiction } from "../validation";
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

const flow = useTargetedIngest(() => props.paper);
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

const title = computed(() => (props.paper.status === "failed" ? "Change source" : "Ingest this paper"));
const submitLabel = computed(() => {
    if (isPending.value) return "Submitting...";
    return props.paper.status === "failed" ? "Change source" : "Ingest this paper";
});
const targetMetaLine = computed(() => {
    const parts: string[] = [];
    if (props.paper.venue) parts.push(props.paper.venue);
    if (props.paper.year !== null) parts.push(String(props.paper.year));
    return parts.join(" · ");
});
const hasIdentifiers = computed(() => Boolean(props.paper.doi || props.paper.arxiv_id || props.paper.openalex_id));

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

watch(
    () => props.modelValue,
    open => {
        if (open) reset();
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
                        <PaperStatusChip :status="paper.status" :has-pdf="paper.has_pdf" />
                    </div>
                    <div class="text-subtitle-1 font-weight-medium mt-1" data-testid="target-paper-title">{{ paperDisplayTitle(paper) }}</div>
                    <div v-if="targetMetaLine" class="text-body-2 text-medium-emphasis" data-testid="target-paper-meta">{{ targetMetaLine }}</div>
                    <div class="text-body-2 mt-1 d-flex flex-wrap ga-3" data-testid="target-paper-identifiers">
                        <span v-if="paper.doi">DOI: {{ paper.doi }}</span>
                        <span v-if="paper.arxiv_id">arXiv: {{ paper.arxiv_id }}</span>
                        <span v-if="paper.openalex_id">OpenAlex: {{ paper.openalex_id }}</span>
                        <span v-if="!hasIdentifiers" class="text-medium-emphasis">No known identifiers</span>
                    </div>
                    <div class="text-caption text-medium-emphasis mt-1">
                        Paper ID: <code>{{ paper.id }}</code>
                    </div>
                </div>

                <v-alert type="info" variant="tonal" density="compact" class="mb-4" data-testid="target-upgrade-note">
                    This source upgrades the existing paper in place and keeps its notes, categories, ratings, metadata and citations.
                </v-alert>

                <v-alert
                    v-if="paper.status === 'failed' && paper.ingest_error"
                    type="error"
                    variant="tonal"
                    density="compact"
                    class="mb-4"
                    data-testid="target-last-failure"
                >
                    <div class="font-weight-medium">Last ingestion failure</div>
                    <div>{{ paper.ingest_error }}</div>
                </v-alert>

                <v-alert v-if="blockReason === 'active'" type="info" variant="tonal" class="mb-4" data-testid="target-active-job-alert">
                    <div class="font-weight-medium">Active ingestion job</div>
                    <p class="text-body-2 mb-1">
                        This paper already has an active ingestion job{{ paperStatusActive ? ` (${paper.status})` : "" }}. Its source cannot be replaced while
                        the job is active.
                    </p>
                    <p v-if="activeJobId" class="text-body-2 mb-0">
                        Job <code>{{ activeJobId }}</code>
                    </p>
                </v-alert>
                <v-alert v-else-if="blockReason === 'ineligible'" type="warning" variant="tonal" class="mb-4" data-testid="target-ineligible-alert">
                    Only stub or failed papers can be ingested from this flow. This paper is {{ paper.status }}.
                </v-alert>

                <JobProgressCard v-if="followJobId" :paper-id="paper.id" :job-id="followJobId" />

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
                            :hint="
                                showPrefillHint
                                    ? 'Prefilled from this paper. Review and confirm before submitting.'
                                    : 'Accepted: DOI, arXiv ID or OpenAlex work ID.'
                            "
                            persistent-hint
                            :disabled="formDisabled"
                            :error-messages="fieldError('identifier')"
                            hide-details="auto"
                            autocomplete="off"
                            @blur="touched.identifier = true"
                        />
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
</template>

<style scoped>
.target-paper {
    border-color: rgba(0, 0, 0, 0.12);
}
</style>
