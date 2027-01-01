import { computed } from "vue";
import { useRoute, useRouter } from "vue-router";
import type { SearchMode, SearchParams, SearchType, SectionKind } from "@/api/types";

export const SEARCH_MODES: SearchMode[] = ["hybrid", "keyword", "semantic"];
export const SEARCH_TYPES_ORDER: SearchType[] = ["paper", "web_page", "note", "figure"];
export const SECTION_KINDS: SectionKind[] = ["abstract", "introduction", "methods", "results", "discussion", "references", "other"];

export interface SearchState {
    q: string;
    mode: SearchMode;
    types: SearchType[];
    category: string | null;
    year_from: number | null;
    year_to: number | null;
    author: string;
    paper_id: string;
    section_kind: SectionKind | null;
    debug: boolean;
}

export function defaultTypes(): SearchType[] {
    return [...SEARCH_TYPES_ORDER];
}

export function createDefaultSearchState(q = ""): SearchState {
    return {
        q,
        mode: "hybrid",
        types: defaultTypes(),
        category: null,
        year_from: null,
        year_to: null,
        author: "",
        paper_id: "",
        section_kind: null,
        debug: false
    };
}

export function canonicalTypes(types: SearchType[]): SearchType[] {
    return SEARCH_TYPES_ORDER.filter(type => types.includes(type));
}

export function isAllTypes(types: SearchType[]): boolean {
    const canonical = canonicalTypes(types);
    return canonical.length === SEARCH_TYPES_ORDER.length;
}

function firstQueryValue(value: unknown): string | undefined {
    if (typeof value === "string") return value;
    if (Array.isArray(value)) {
        const first = value.find(item => typeof item === "string" && item.length > 0);
        return typeof first === "string" ? first : undefined;
    }
    return undefined;
}

function parseTypes(value: unknown): SearchType[] {
    if (value === undefined || value === null) return defaultTypes();
    const rawValues = Array.isArray(value) ? value : [value];
    const selected: SearchType[] = [];
    for (const raw of rawValues) {
        if (typeof raw !== "string") continue;
        for (const part of raw.split(",")) {
            const item = part.trim();
            if ((SEARCH_TYPES_ORDER as string[]).includes(item) && !selected.includes(item as SearchType)) {
                selected.push(item as SearchType);
            }
        }
    }
    return selected.length > 0 ? canonicalTypes(selected) : defaultTypes();
}

function parsePositiveInt(value: unknown): number | null {
    const raw = firstQueryValue(value)?.trim();
    if (!raw || !/^\d+$/.test(raw)) return null;
    const parsed = Number(raw);
    return Number.isInteger(parsed) && parsed >= 1 && parsed <= 9999 ? parsed : null;
}

export function parseSearchQuery(query: Record<string, unknown>): SearchState {
    const defaults = createDefaultSearchState();
    const q = firstQueryValue(query.q)?.trim() ?? "";
    const modeRaw = firstQueryValue(query.mode)?.trim();
    const mode = SEARCH_MODES.includes(modeRaw as SearchMode) ? (modeRaw as SearchMode) : defaults.mode;
    const categoryRaw = firstQueryValue(query.category)?.trim();
    const author = firstQueryValue(query.author)?.trim() ?? "";
    const paperId = firstQueryValue(query.paper_id)?.trim() ?? "";
    const sectionKindRaw = firstQueryValue(query.section_kind)?.trim();
    const sectionKind = SECTION_KINDS.includes(sectionKindRaw as SectionKind) ? (sectionKindRaw as SectionKind) : null;
    const debugRaw = firstQueryValue(query.debug)?.trim().toLowerCase();
    const debug = debugRaw === "1" || debugRaw === "true";

    return {
        q,
        mode,
        types: parseTypes(query.types),
        category: categoryRaw ? categoryRaw : null,
        year_from: parsePositiveInt(query.year_from),
        year_to: parsePositiveInt(query.year_to),
        author,
        paper_id: paperId,
        section_kind: sectionKind,
        debug
    };
}

export function serializeSearchState(state: SearchState): Record<string, string> {
    const query: Record<string, string> = {};
    const q = state.q.trim();
    if (q) query.q = q;
    if (state.mode !== "hybrid") query.mode = state.mode;
    const types = canonicalTypes(state.types);
    if (types.length > 0 && !isAllTypes(types)) query.types = types.join(",");
    if (state.category?.trim()) query.category = state.category.trim();
    if (state.year_from !== null) query.year_from = String(state.year_from);
    if (state.year_to !== null) query.year_to = String(state.year_to);
    if (state.author.trim()) query.author = state.author.trim();
    if (state.paper_id.trim()) query.paper_id = state.paper_id.trim();
    if (state.section_kind) query.section_kind = state.section_kind;
    if (state.debug) query.debug = "1";
    return query;
}

export function hasInvalidYearRange(state: Pick<SearchState, "year_from" | "year_to">): boolean {
    return state.year_from !== null && state.year_to !== null && state.year_from > state.year_to;
}

export function searchStateToParams(state: SearchState): SearchParams | null {
    if (!state.q.trim() || state.types.length === 0 || hasInvalidYearRange(state)) return null;
    const params: SearchParams = { q: state.q.trim() };
    if (state.mode !== "hybrid") params.mode = state.mode;
    const types = canonicalTypes(state.types);
    if (!isAllTypes(types)) params.types = types;
    if (state.category) params.category = state.category;
    if (state.year_from !== null) params.year_from = state.year_from;
    if (state.year_to !== null) params.year_to = state.year_to;
    if (state.author) params.author = state.author;
    if (state.paper_id) params.paper_id = state.paper_id;
    if (state.section_kind) params.section_kind = state.section_kind;
    if (state.debug) params.debug = true;
    return params;
}

export function useSearchUrlState() {
    const route = useRoute();
    const router = useRouter();

    const state = computed<SearchState>(() => parseSearchQuery(route.query as Record<string, unknown>));
    const invalidYearRange = computed(() => hasInvalidYearRange(state.value));
    const params = computed<SearchParams | null>(() => searchStateToParams(state.value));

    function apply(patch: Partial<SearchState>, options: { replace?: boolean } = {}) {
        const next: SearchState = {
            ...state.value,
            ...patch,
            types: patch.types ? canonicalTypes(patch.types) : canonicalTypes(state.value.types)
        };
        const query = serializeSearchState(next);
        const current = serializeSearchState(state.value);
        if (!options.replace && JSON.stringify(query) === JSON.stringify(current)) {
            return Promise.resolve();
        }
        const location = { name: "search", query };
        if (options.replace) {
            return router.replace(location);
        }
        return router.push(location);
    }

    return { state, params, invalidYearRange, apply };
}
