import { computed, ref, watch } from "vue";
import type { PaperStatus } from "@/api/types";
import { validateYear } from "./validation";

export const PAPER_STATUS_OPTIONS: { title: string; value: PaperStatus | "all" }[] = [
    { title: "All", value: "all" },
    { title: "Stub", value: "stub" },
    { title: "Queued", value: "queued" },
    { title: "Fetching", value: "fetching" },
    { title: "Parsing", value: "parsing" },
    { title: "Embedding", value: "embedding" },
    { title: "Ready", value: "ready" },
    { title: "Failed", value: "failed" }
];

export const PAGE_SIZE_OPTIONS = [10, 20, 50];

export function usePaperListControls() {
    const page = ref(1);
    const limit = ref(20);
    const statusFilter = ref<PaperStatus | "all">("all");
    const yearInput = ref("");

    const status = computed<PaperStatus | null>(() => (statusFilter.value === "all" ? null : statusFilter.value));
    const yearError = computed(() => validateYear(yearInput.value));
    const year = computed<number | null>(() => {
        if (yearError.value !== null) return null;
        const trimmed = yearInput.value.trim();
        if (!trimmed) return null;
        return Number(trimmed);
    });
    const hasActiveFilters = computed(() => status.value !== null || yearInput.value.trim().length > 0);
    const offset = computed(() => (page.value - 1) * limit.value);
    const params = computed(() => ({
        limit: limit.value,
        offset: offset.value,
        status: status.value,
        year: year.value
    }));

    watch([status, year, limit], () => {
        page.value = 1;
    });

    function clearFilters() {
        statusFilter.value = "all";
        yearInput.value = "";
        page.value = 1;
    }

    return {
        page,
        limit,
        statusFilter,
        yearInput,
        status,
        year,
        yearError,
        hasActiveFilters,
        offset,
        params,
        clearFilters
    };
}
