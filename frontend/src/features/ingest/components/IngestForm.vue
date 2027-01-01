<script setup lang="ts">
import { computed, reactive, ref, watch } from "vue";
import { useIngestPaper } from "@/api/hooks/ingest";
import type { IngestInput, PaperIngestOutcomeResponse, UploadMetadata } from "@/api/types";
import { useNotifications } from "@/composables/useNotifications";
import FileDropZone from "./FileDropZone.vue";
import {
    mapApiError,
    validateFile,
    validateHttpUrl,
    validateIdentifier,
    validateYear,
    type IngestField,
    type IngestMode,
    type MappedIngestError
} from "../validation";

const emit = defineEmits<{ success: [result: PaperIngestOutcomeResponse] }>();

const { mutateAsync, isPending } = useIngestPaper();
const { notifyError } = useNotifications();

const mode = ref<IngestMode>("upload");
const file = ref<File | null>(null);
const fileRejectError = ref<string | null>(null);
const url = ref("");
const identifier = ref("");
const metadata = reactive({
    title: "",
    venue: "",
    year: "",
    abstract: "",
    doi: "",
    arxiv_id: "",
    openalex_id: ""
});
const touched = reactive<Partial<Record<IngestField, boolean>>>({});
const serverError = ref<MappedIngestError | null>(null);

const fileError = computed(() => validateFile(file.value));
const yearError = computed(() => validateYear(metadata.year));
const urlError = computed(() => validateHttpUrl(url.value));
const identifierError = computed(() => validateIdentifier(identifier.value));

const modeValid = computed(() => {
    if (mode.value === "upload") return fileError.value === null && yearError.value === null;
    if (mode.value === "url") return urlError.value === null;
    return identifierError.value === null;
});

const canSubmit = computed(() => !isPending.value && modeValid.value);
const submitLabel = computed(() => (isPending.value ? "Submitting..." : "Add paper"));

watch(mode, () => {
    serverError.value = null;
    touched.file = false;
    touched.url = false;
    touched.identifier = false;
    fileRejectError.value = null;
});

function fieldError(field: IngestField): string | undefined {
    const server = serverError.value?.fieldErrors[field];
    if (server) return server;
    if (field === "file") {
        if (fileRejectError.value) return fileRejectError.value;
        return touched.file ? (fileError.value ?? undefined) : undefined;
    }
    if (field === "url") return touched.url || url.value.trim().length > 0 ? (urlError.value ?? undefined) : undefined;
    if (field === "identifier") return touched.identifier || identifier.value.trim().length > 0 ? (identifierError.value ?? undefined) : undefined;
    if (field === "year") return touched.year || metadata.year.trim().length > 0 ? (yearError.value ?? undefined) : undefined;
    return undefined;
}

const formErrors = computed(() => serverError.value?.formErrors ?? []);
const conflictPaperIds = computed(() => serverError.value?.conflictPaperIds ?? []);
const conflictIdentifiers = computed(() => Object.entries(serverError.value?.conflictIdentifiers ?? {}));

function onFileSelected(selected: File | null) {
    file.value = selected;
    fileRejectError.value = null;
    if (selected) touched.file = true;
}

function onFileReject(message: string) {
    touched.file = true;
    fileRejectError.value = message;
}

function buildMetadata(): UploadMetadata | undefined {
    const result: UploadMetadata = {};
    for (const key of ["title", "venue", "abstract", "doi", "arxiv_id", "openalex_id"] as const) {
        const value = metadata[key].trim();
        if (value) result[key] = value;
    }
    const year = metadata.year.trim();
    if (year) result.year = Number(year);
    return Object.keys(result).length > 0 ? result : undefined;
}

async function submit() {
    if (isPending.value) return;
    touched.file = true;
    touched.url = true;
    touched.identifier = true;
    touched.year = true;
    if (!modeValid.value) return;
    serverError.value = null;

    let input: IngestInput;
    if (mode.value === "upload") {
        if (!file.value) return;
        input = { mode: "upload", file: file.value, metadata: buildMetadata() };
    } else if (mode.value === "url") {
        input = { mode: "url", value: url.value.trim() };
    } else {
        input = { mode: "identifier", value: identifier.value.trim() };
    }

    try {
        const response = await mutateAsync(input);
        emit("success", response);
    } catch (error) {
        const mapped = mapApiError(error, mode.value);
        serverError.value = mapped;
        if (mapped.notify) notifyError(error);
    }
}

function reset() {
    mode.value = "upload";
    file.value = null;
    fileRejectError.value = null;
    url.value = "";
    identifier.value = "";
    metadata.title = "";
    metadata.venue = "";
    metadata.year = "";
    metadata.abstract = "";
    metadata.doi = "";
    metadata.arxiv_id = "";
    metadata.openalex_id = "";
    touched.file = false;
    touched.url = false;
    touched.identifier = false;
    touched.year = false;
    serverError.value = null;
}

defineExpose({ reset });
</script>

<template>
    <v-card id="ingest-form" variant="outlined" class="mb-6">
        <v-card-text>
            <form novalidate @submit.prevent="submit">
                <v-btn-toggle v-model="mode" mandatory divided color="primary" :disabled="isPending" class="mb-4" aria-label="Ingest source mode">
                    <v-btn value="upload" type="button" prepend-icon="mdi-file-upload-outline">PDF upload</v-btn>
                    <v-btn value="url" type="button" prepend-icon="mdi-link-variant">URL</v-btn>
                    <v-btn value="identifier" type="button" prepend-icon="mdi-identifier">Identifier</v-btn>
                </v-btn-toggle>

                <v-progress-linear v-if="isPending" indeterminate color="primary" class="mb-4" aria-label="Submitting ingestion request" />

                <v-alert v-if="serverError" type="error" variant="tonal" class="mb-4" role="alert" :title="serverError.title">
                    <p v-for="(message, index) in formErrors" :key="index" class="mb-1">{{ message }}</p>
                    <div v-if="conflictPaperIds.length > 0" class="mt-2">
                        <div class="text-body-2 font-weight-medium mb-1">Existing papers with conflicting identifiers:</div>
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
                </v-alert>

                <template v-if="mode === 'upload'">
                    <FileDropZone
                        :model-value="file"
                        :disabled="isPending"
                        :error="fieldError('file')"
                        @update:model-value="onFileSelected"
                        @reject="onFileReject"
                    />
                    <v-card variant="outlined" class="mt-4">
                        <v-card-title class="text-subtitle-2">Metadata (optional)</v-card-title>
                        <v-card-text>
                            <p class="text-caption text-medium-emphasis mb-3">
                                Only exact identifiers (DOI, arXiv or OpenAlex) are matched against existing papers; conflicting identifiers return a conflict
                                error. Titles are never used to attach or merge papers.
                            </p>
                            <div class="metadata-grid">
                                <v-text-field
                                    v-model="metadata.title"
                                    label="Title"
                                    data-field="title"
                                    :disabled="isPending"
                                    :error-messages="fieldError('title')"
                                    hide-details="auto"
                                />
                                <v-text-field
                                    v-model="metadata.venue"
                                    label="Venue"
                                    data-field="venue"
                                    :disabled="isPending"
                                    :error-messages="fieldError('venue')"
                                    hide-details="auto"
                                />
                                <v-text-field
                                    v-model="metadata.year"
                                    label="Year"
                                    data-field="year"
                                    type="number"
                                    min="1"
                                    max="9999"
                                    :disabled="isPending"
                                    :error-messages="fieldError('year')"
                                    hide-details="auto"
                                    @blur="touched.year = true"
                                />
                                <v-text-field
                                    v-model="metadata.doi"
                                    label="DOI"
                                    data-field="doi"
                                    placeholder="10.1000/example"
                                    :disabled="isPending"
                                    :error-messages="fieldError('doi')"
                                    hide-details="auto"
                                />
                                <v-text-field
                                    v-model="metadata.arxiv_id"
                                    label="arXiv ID"
                                    data-field="arxiv_id"
                                    placeholder="2101.00001"
                                    :disabled="isPending"
                                    :error-messages="fieldError('arxiv_id')"
                                    hide-details="auto"
                                />
                                <v-text-field
                                    v-model="metadata.openalex_id"
                                    label="OpenAlex ID"
                                    data-field="openalex_id"
                                    placeholder="W2741809807"
                                    :disabled="isPending"
                                    :error-messages="fieldError('openalex_id')"
                                    hide-details="auto"
                                />
                            </div>
                            <v-text-field
                                v-model="metadata.abstract"
                                label="Abstract"
                                data-field="abstract"
                                multiline
                                rows="2"
                                :disabled="isPending"
                                :error-messages="fieldError('abstract')"
                                hide-details="auto"
                                class="mt-2"
                            />
                        </v-card-text>
                    </v-card>
                </template>

                <v-text-field
                    v-else-if="mode === 'url'"
                    v-model="url"
                    label="PDF URL"
                    data-field="url"
                    placeholder="https://example.org/paper.pdf"
                    hint="Direct link to a PDF (http or https)"
                    persistent-hint
                    :disabled="isPending"
                    :error-messages="fieldError('url')"
                    hide-details="auto"
                    autocomplete="off"
                    @blur="touched.url = true"
                />

                <v-text-field
                    v-else
                    v-model="identifier"
                    label="DOI, arXiv or OpenAlex ID"
                    data-field="identifier"
                    placeholder="10.1000/example, arXiv:2101.00001 or W2741809807"
                    hint="Accepted: DOI (10.xxxx/... or doi:...), arXiv (arXiv:2101.00001 or arxiv.org URL) or OpenAlex (W2741809807)."
                    persistent-hint
                    :disabled="isPending"
                    :error-messages="fieldError('identifier')"
                    hide-details="auto"
                    autocomplete="off"
                    @blur="touched.identifier = true"
                />

                <div class="d-flex align-center ga-3 mt-6">
                    <v-btn type="submit" color="primary" data-submit :loading="isPending" :disabled="!canSubmit">{{ submitLabel }}</v-btn>
                    <span v-if="isPending" class="text-body-2 text-medium-emphasis">Uploading and queuing ingestion...</span>
                </div>
            </form>
        </v-card-text>
    </v-card>
</template>

<style scoped>
.metadata-grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
    gap: 0 12px;
}
</style>
