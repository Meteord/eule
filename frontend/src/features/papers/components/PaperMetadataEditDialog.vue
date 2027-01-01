<script setup lang="ts">
import { reactive, ref, watch } from "vue";
import { formatApiError, getFieldErrors } from "@/api/client";
import type { EditableField, Paper, PaperUpdateRequest } from "@/api/types";
import { usePaperMetadataMutation } from "../hooks";

const props = defineProps<{
    modelValue: boolean;
    paper: Paper;
}>();

const emit = defineEmits<{
    "update:modelValue": [value: boolean];
    updated: [paper: Paper];
}>();

const editableFields: EditableField[] = ["title", "venue", "year", "abstract"];

const draft = reactive<Record<EditableField, string>>({ title: "", venue: "", year: "", abstract: "" });
const restore = reactive<Record<EditableField, boolean>>({ title: false, venue: false, year: false, abstract: false });
const fieldErrors = reactive<Record<EditableField, string[]>>({ title: [], venue: [], year: [], abstract: [] });
const generalError = ref<string | null>(null);

const { mutateAsync, isPending } = usePaperMetadataMutation(() => props.paper.id);

function resetForm() {
    draft.title = props.paper.title ?? "";
    draft.venue = props.paper.venue ?? "";
    draft.year = props.paper.year === null ? "" : String(props.paper.year);
    draft.abstract = props.paper.abstract ?? "";
    for (const field of editableFields) {
        restore[field] = false;
        fieldErrors[field] = [];
    }
    generalError.value = null;
}

watch(
    () => props.modelValue,
    open => {
        if (open) resetForm();
    },
    { immediate: true }
);

function isManual(field: EditableField): boolean {
    return props.paper.manual_fields.includes(field);
}

function clearFieldError(field: EditableField) {
    fieldErrors[field] = [];
    generalError.value = null;
}

function onDraftInput(field: EditableField, value: unknown) {
    draft[field] = value === null || value === undefined ? "" : String(value);
    restore[field] = false;
    clearFieldError(field);
}

function onRestore(field: EditableField) {
    restore[field] = true;
    clearFieldError(field);
}

function close() {
    emit("update:modelValue", false);
}

function onUpdateOpen(value: boolean) {
    if (!value) close();
}

function buildPayload(): PaperUpdateRequest | null {
    const payload: PaperUpdateRequest = {};
    let valid = true;
    for (const field of editableFields) {
        fieldErrors[field] = [];
        if (restore[field]) {
            if (field === "year") payload.year = null;
            else payload[field] = null;
            continue;
        }
        if (field === "year") {
            const raw = draft.year.trim();
            if (!raw) {
                if (props.paper.year !== null) {
                    fieldErrors.year = ["Enter a year or use Restore automatic to clear it."];
                    valid = false;
                }
                continue;
            }
            if (!/^\d+$/.test(raw)) {
                fieldErrors.year = ["Year must be an integer between 1 and 9999."];
                valid = false;
                continue;
            }
            const parsed = Number(raw);
            if (!Number.isInteger(parsed) || parsed < 1 || parsed > 9999) {
                fieldErrors.year = ["Year must be an integer between 1 and 9999."];
                valid = false;
                continue;
            }
            if (parsed !== props.paper.year) payload.year = parsed;
            continue;
        }
        const original = props.paper[field] ?? "";
        const raw = draft[field];
        if (raw.trim() === original.trim()) continue;
        if (!raw.trim()) {
            fieldErrors[field] = ["This field cannot be blank; use Restore automatic to clear a manual value."];
            valid = false;
            continue;
        }
        if (field === "abstract") payload.abstract = raw;
        else payload[field] = raw.trim();
    }
    return valid ? payload : null;
}

async function save() {
    generalError.value = null;
    const payload = buildPayload();
    if (!payload) return;
    if (Object.keys(payload).length === 0) {
        close();
        return;
    }
    try {
        const updated = await mutateAsync(payload);
        emit("updated", updated);
        close();
    } catch (error) {
        generalError.value = formatApiError(error);
        const mapped = getFieldErrors(error);
        for (const field of editableFields) {
            if (mapped[field]?.length) fieldErrors[field] = mapped[field];
        }
    }
}
</script>

<template>
    <v-dialog :model-value="modelValue" max-width="720" persistent @update:model-value="onUpdateOpen">
        <v-card title="Edit metadata">
            <v-card-text>
                <v-alert v-if="generalError" type="error" variant="tonal" class="mb-4" data-testid="metadata-error">
                    {{ generalError }}
                </v-alert>

                <div class="mb-3">
                    <div class="d-flex align-center ga-2 mb-1">
                        <span class="text-body-2 font-weight-medium">Title</span>
                        <v-chip v-if="isManual('title')" size="x-small" color="secondary" variant="tonal">Manual</v-chip>
                        <v-btn v-if="isManual('title')" size="x-small" variant="text" data-testid="restore-title" @click="onRestore('title')">
                            Restore automatic
                        </v-btn>
                    </div>
                    <v-text-field
                        :model-value="draft.title"
                        data-testid="metadata-title"
                        label="Title"
                        :error-messages="fieldErrors.title"
                        hide-details="auto"
                        @update:model-value="value => onDraftInput('title', value)"
                    />
                    <div v-if="restore.title" class="text-caption text-warning mt-1">Automatic value will be restored on save.</div>
                </div>

                <div class="mb-3">
                    <div class="d-flex align-center ga-2 mb-1">
                        <span class="text-body-2 font-weight-medium">Venue</span>
                        <v-chip v-if="isManual('venue')" size="x-small" color="secondary" variant="tonal">Manual</v-chip>
                        <v-btn v-if="isManual('venue')" size="x-small" variant="text" data-testid="restore-venue" @click="onRestore('venue')">
                            Restore automatic
                        </v-btn>
                    </div>
                    <v-text-field
                        :model-value="draft.venue"
                        data-testid="metadata-venue"
                        label="Venue"
                        :error-messages="fieldErrors.venue"
                        hide-details="auto"
                        @update:model-value="value => onDraftInput('venue', value)"
                    />
                    <div v-if="restore.venue" class="text-caption text-warning mt-1">Automatic value will be restored on save.</div>
                </div>

                <div class="mb-3">
                    <div class="d-flex align-center ga-2 mb-1">
                        <span class="text-body-2 font-weight-medium">Year</span>
                        <v-chip v-if="isManual('year')" size="x-small" color="secondary" variant="tonal">Manual</v-chip>
                        <v-btn v-if="isManual('year')" size="x-small" variant="text" data-testid="restore-year" @click="onRestore('year')">
                            Restore automatic
                        </v-btn>
                    </div>
                    <v-text-field
                        :model-value="draft.year"
                        data-testid="metadata-year"
                        type="number"
                        label="Year"
                        min="1"
                        max="9999"
                        :error-messages="fieldErrors.year"
                        hide-details="auto"
                        @update:model-value="value => onDraftInput('year', value)"
                    />
                    <div v-if="restore.year" class="text-caption text-warning mt-1">Automatic value will be restored on save.</div>
                </div>

                <div class="mb-1">
                    <div class="d-flex align-center ga-2 mb-1">
                        <span class="text-body-2 font-weight-medium">Abstract</span>
                        <v-chip v-if="isManual('abstract')" size="x-small" color="secondary" variant="tonal">Manual</v-chip>
                        <v-btn v-if="isManual('abstract')" size="x-small" variant="text" data-testid="restore-abstract" @click="onRestore('abstract')">
                            Restore automatic
                        </v-btn>
                    </div>
                    <v-textarea
                        :model-value="draft.abstract"
                        data-testid="metadata-abstract"
                        label="Abstract"
                        rows="4"
                        auto-grow
                        :error-messages="fieldErrors.abstract"
                        hide-details="auto"
                        @update:model-value="value => onDraftInput('abstract', value)"
                    />
                    <div v-if="restore.abstract" class="text-caption text-warning mt-1">Automatic value will be restored on save.</div>
                </div>
            </v-card-text>
            <v-card-actions>
                <v-spacer />
                <v-btn variant="text" :disabled="isPending" @click="close">Cancel</v-btn>
                <v-btn color="primary" :loading="isPending" data-testid="metadata-save" @click="save">Save</v-btn>
            </v-card-actions>
        </v-card>
    </v-dialog>
</template>
