import { computed, reactive, ref, toValue, type MaybeRefOrGetter } from "vue";
import { useIngestPaperTarget } from "@/api/hooks/ingest";
import type { IngestInput, Paper, PaperIngestResponse } from "@/api/types";
import { useNotifications } from "@/composables/useNotifications";
import { useIngestJobs } from "./useIngestJobs";
import {
    isActiveJobState,
    isActivePaperStatus,
    isTargetEligibleStatus,
    mapApiError,
    validateFile,
    validateHttpUrl,
    validateIdentifier,
    type IngestField,
    type IngestMode,
    type MappedIngestError
} from "./validation";

export type TargetBlockReason = "active" | "ineligible" | null;

export function useTargetedIngest(paperSource: MaybeRefOrGetter<Paper>) {
    const paper = computed(() => toValue(paperSource));
    const paperId = computed(() => paper.value.id);
    const { mutateAsync, isPending } = useIngestPaperTarget(paperId);
    const { notifyError } = useNotifications();
    const registry = useIngestJobs();

    const mode = ref<IngestMode>("upload");
    const file = ref<File | null>(null);
    const fileRejectError = ref<string | null>(null);
    const url = ref("");
    const identifier = ref("");
    const touched = reactive<Partial<Record<IngestField, boolean>>>({});
    const serverError = ref<MappedIngestError | null>(null);
    const prefilled = ref(false);

    const existingIdentifier = computed<string | null>(() => {
        const current = paper.value;
        if (current.doi) return current.doi;
        if (current.arxiv_id) return current.arxiv_id;
        if (current.openalex_id) return current.openalex_id;
        return null;
    });

    const fileError = computed(() => validateFile(file.value));
    const urlError = computed(() => validateHttpUrl(url.value));
    const identifierError = computed(() => validateIdentifier(identifier.value));

    const modeValid = computed(() => {
        if (mode.value === "upload") return fileError.value === null;
        if (mode.value === "url") return urlError.value === null;
        return identifierError.value === null;
    });

    const trackedEntry = computed(() => registry.trackedJobForPaper(paperId.value));

    const paperStatus = computed(() => paper.value.status);
    const paperStatusActive = computed(() => isActivePaperStatus(paperStatus.value));
    const targetEligible = computed(() => isTargetEligibleStatus(paperStatus.value));

    const activeJobId = computed<string | null>(() => {
        const entry = trackedEntry.value;
        if (entry && !entry.dismissed) {
            if (!entry.missing && (entry.state === null || isActiveJobState(entry.state))) return entry.jobId;
            return null;
        }
        return serverError.value?.activeJobId ?? null;
    });

    const followJobId = computed<string | null>(() => {
        const entry = trackedEntry.value;
        if (entry && !entry.dismissed && !entry.missing) return entry.jobId;
        return serverError.value?.activeJobId ?? null;
    });

    const hasActiveJob = computed(() => paperStatusActive.value || activeJobId.value !== null);

    const blockReason = computed<TargetBlockReason>(() => {
        if (hasActiveJob.value) return "active";
        if (!targetEligible.value) return "ineligible";
        return null;
    });

    const blocked = computed(() => blockReason.value !== null);
    const formDisabled = computed(() => isPending.value || blocked.value);
    const canSubmit = computed(() => !isPending.value && !blocked.value && modeValid.value);
    const showPrefillHint = computed(() => prefilled.value && mode.value === "identifier" && identifier.value === (existingIdentifier.value ?? ""));

    const formErrors = computed(() => serverError.value?.formErrors ?? []);
    const conflictPaperIds = computed(() => serverError.value?.conflictPaperIds ?? []);
    const conflictIdentifiers = computed(() => Object.entries(serverError.value?.conflictIdentifiers ?? {}));
    const contradictions = computed(() => Object.entries(serverError.value?.contradictions ?? {}));

    function fieldError(field: IngestField): string | undefined {
        const server = serverError.value?.fieldErrors[field];
        if (server) return server;
        if (field === "file") {
            if (fileRejectError.value) return fileRejectError.value;
            return touched.file ? (fileError.value ?? undefined) : undefined;
        }
        if (field === "url") return touched.url || url.value.trim().length > 0 ? (urlError.value ?? undefined) : undefined;
        if (field === "identifier") return touched.identifier || identifier.value.trim().length > 0 ? (identifierError.value ?? undefined) : undefined;
        return undefined;
    }

    function reset() {
        const prefill = existingIdentifier.value;
        mode.value = prefill ? "identifier" : "upload";
        prefilled.value = prefill !== null;
        file.value = null;
        fileRejectError.value = null;
        url.value = "";
        identifier.value = prefill ?? "";
        touched.file = false;
        touched.url = false;
        touched.identifier = false;
        serverError.value = null;
    }

    function onFileSelected(selected: File | null) {
        file.value = selected;
        fileRejectError.value = null;
        if (selected) touched.file = true;
    }

    function onFileReject(message: string) {
        touched.file = true;
        fileRejectError.value = message;
    }

    async function submit(): Promise<PaperIngestResponse | null> {
        if (isPending.value || blocked.value) return null;
        touched.file = true;
        touched.url = true;
        touched.identifier = true;
        if (!modeValid.value) return null;
        serverError.value = null;

        let input: IngestInput;
        if (mode.value === "upload") {
            if (!file.value) return null;
            input = { mode: "upload", file: file.value };
        } else if (mode.value === "url") {
            input = { mode: "url", value: url.value.trim() };
        } else {
            input = { mode: "identifier", value: identifier.value.trim() };
        }

        try {
            return await mutateAsync(input);
        } catch (error) {
            const mapped = mapApiError(error, mode.value, { targetPaperId: paperId.value });
            serverError.value = mapped;
            if (mapped.activeJobId) {
                registry.track(paperId.value, mapped.activeJobId, paperStatus.value);
            }
            if (mapped.notify) notifyError(error);
            return null;
        }
    }

    return {
        paper,
        paperId,
        mode,
        file,
        url,
        identifier,
        touched,
        isPending,
        serverError,
        prefilled,
        existingIdentifier,
        showPrefillHint,
        fileError,
        urlError,
        identifierError,
        modeValid,
        canSubmit,
        formDisabled,
        blocked,
        targetEligible,
        paperStatus,
        paperStatusActive,
        activeJobId,
        followJobId,
        hasActiveJob,
        blockReason,
        formErrors,
        conflictPaperIds,
        conflictIdentifiers,
        contradictions,
        fieldError,
        reset,
        onFileSelected,
        onFileReject,
        submit
    };
}
