import { computed } from "vue";
import { useRoute, useRouter } from "vue-router";

export const PAPER_TABS = ["reader", "references", "citations", "related", "notes"] as const;
export type PaperTab = (typeof PAPER_TABS)[number];

export interface PaperUrlState {
    tab: PaperTab;
    section: string | null;
    figure: string | null;
}

function firstQueryValue(value: unknown): string | null {
    if (typeof value === "string") return value.trim() || null;
    if (Array.isArray(value)) {
        for (const item of value) {
            if (typeof item === "string" && item.trim()) return item.trim();
        }
    }
    return null;
}

export function parsePaperQuery(query: Record<string, unknown>): PaperUrlState {
    const tabRaw = firstQueryValue(query.tab);
    const tab = PAPER_TABS.includes(tabRaw as PaperTab) ? (tabRaw as PaperTab) : "reader";
    return {
        tab,
        section: firstQueryValue(query.section),
        figure: firstQueryValue(query.figure)
    };
}

export function serializePaperQuery(state: PaperUrlState): Record<string, string> {
    const query: Record<string, string> = {};
    if (state.tab !== "reader") query.tab = state.tab;
    if (state.section) query.section = state.section;
    if (state.figure) query.figure = state.figure;
    return query;
}

export function usePaperUrlState() {
    const route = useRoute();
    const router = useRouter();

    const id = computed(() => {
        const raw = route.params.id;
        return Array.isArray(raw) ? (raw[0] ?? "") : (raw ?? "");
    });
    const state = computed<PaperUrlState>(() => parsePaperQuery(route.query as Record<string, unknown>));

    function apply(patch: Partial<PaperUrlState>) {
        const next: PaperUrlState = { ...state.value, ...patch };
        const query: Record<string, string> = {};
        for (const [key, value] of Object.entries(route.query)) {
            if (key === "tab" || key === "section" || key === "figure") continue;
            if (typeof value === "string") query[key] = value;
        }
        Object.assign(query, serializePaperQuery(next));
        return router.replace({ name: "paper-detail", params: { id: id.value }, query });
    }

    function setTab(tab: PaperTab) {
        return apply({ tab, figure: null });
    }

    function setSection(section: string | null) {
        return apply({ section });
    }

    function setFigure(figure: string | null) {
        return apply({ figure });
    }

    return { id, state, setTab, setSection, setFigure };
}
