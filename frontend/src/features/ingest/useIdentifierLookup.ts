import { computed, onBeforeUnmount, ref, toValue, watch, type MaybeRefOrGetter } from "vue";
import { isApiError } from "@/api/client";
import { lookupIdentifierCandidates } from "@/api/ingest";
import type { IdentifierLookupCandidate, Paper } from "@/api/types";
import { isTargetEligibleStatus } from "./validation";

export type IdentifierLookupStatus = "idle" | "loading" | "loaded" | "error";

export interface IdentifierLookupError {
    title: string;
    message: string;
    retryable: boolean;
    code: string | null;
}

function isAbortError(error: unknown): boolean {
    return typeof error === "object" && error !== null && "name" in error && (error as { name?: unknown }).name === "AbortError";
}

function mapLookupError(error: unknown): IdentifierLookupError {
    if (isApiError(error)) {
        const retryable = error.details.retryable !== false;
        if (error.status === 429 || error.code === "lookup_rate_limited") {
            return { title: "Rate limit reached", message: error.message, retryable, code: error.code };
        }
        if (error.code === "lookup_timeout") {
            return { title: "Lookup timed out", message: error.message, retryable, code: error.code };
        }
        return { title: "Lookup failed", message: error.message, retryable, code: error.code };
    }
    const message = error instanceof Error && error.message ? error.message : "Lookup failed. Try again.";
    return { title: "Lookup failed", message, retryable: true, code: null };
}

export function useIdentifierLookup(paperSource: MaybeRefOrGetter<Paper>) {
    const paper = computed(() => toValue(paperSource));
    const status = ref<IdentifierLookupStatus>("idle");
    const candidates = ref<IdentifierLookupCandidate[]>([]);
    const provider = ref<string | null>(null);
    const error = ref<IdentifierLookupError | null>(null);

    let controller: AbortController | null = null;
    let requestToken = 0;

    const hasIdentifiers = computed(() => Boolean(paper.value.doi || paper.value.arxiv_id || paper.value.openalex_id));
    const targetEligible = computed(() => isTargetEligibleStatus(paper.value.status));
    const hasTitle = computed(() => Boolean(paper.value.title?.trim()));
    const needsTitle = computed(() => targetEligible.value && !hasIdentifiers.value && !hasTitle.value);
    const canLookup = computed(() => targetEligible.value && !hasIdentifiers.value && hasTitle.value && status.value !== "loading");

    function abortActive() {
        controller?.abort();
        controller = null;
    }

    function reset() {
        requestToken += 1;
        abortActive();
        status.value = "idle";
        candidates.value = [];
        provider.value = null;
        error.value = null;
    }

    async function lookup() {
        if (!canLookup.value) return;
        abortActive();
        const token = ++requestToken;
        const currentController = new AbortController();
        controller = currentController;
        status.value = "loading";
        error.value = null;
        candidates.value = [];
        try {
            const response = await lookupIdentifierCandidates(paper.value.id, currentController.signal);
            if (token !== requestToken) return;
            provider.value = response.provider;
            candidates.value = response.items;
            status.value = "loaded";
        } catch (caught) {
            if (token !== requestToken || isAbortError(caught)) return;
            error.value = mapLookupError(caught);
            status.value = "error";
        } finally {
            if (controller === currentController) controller = null;
        }
    }

    watch(() => paper.value.id, reset);
    onBeforeUnmount(reset);

    return {
        status,
        candidates,
        provider,
        error,
        hasIdentifiers,
        targetEligible,
        needsTitle,
        canLookup,
        lookup,
        reset
    };
}
