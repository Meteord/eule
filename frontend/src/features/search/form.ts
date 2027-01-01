import type { SearchMode, SearchType, SectionKind } from "@/api/types";
import { canonicalTypes, parseSearchQuery, type SearchState } from "./composables/useSearchUrlState";

export interface SearchDraft {
    q: string;
    mode: SearchMode;
    types: SearchType[];
    category: string | null;
    year_from: string;
    year_to: string;
    author: string;
    paper_id: string;
    section_kind: SectionKind | null;
    debug: boolean;
}

export interface SearchDraftErrors {
    q: string;
    types: string;
    year_from: string;
    year_to: string;
}

function parseYearInput(value: string): number | null | "invalid" {
    const trimmed = value.trim();
    if (!trimmed) return null;
    if (!/^\d+$/.test(trimmed)) return "invalid";
    const parsed = Number(trimmed);
    if (!Number.isInteger(parsed) || parsed < 1 || parsed > 9999) return "invalid";
    return parsed;
}

export function stateToDraft(state: SearchState): SearchDraft {
    return {
        q: state.q,
        mode: state.mode,
        types: [...state.types],
        category: state.category,
        year_from: state.year_from === null ? "" : String(state.year_from),
        year_to: state.year_to === null ? "" : String(state.year_to),
        author: state.author,
        paper_id: state.paper_id,
        section_kind: state.section_kind,
        debug: state.debug
    };
}

export function draftToState(draft: SearchDraft): { state: SearchState | null; errors: SearchDraftErrors } {
    const errors: SearchDraftErrors = { q: "", types: "", year_from: "", year_to: "" };
    const q = draft.q.trim();
    if (!q) errors.q = "Enter a search query.";
    else if (q.length > 1000) errors.q = "Query must be at most 1000 characters.";
    if (draft.types.length === 0) errors.types = "Select at least one result type.";

    const yearFrom = parseYearInput(draft.year_from);
    const yearTo = parseYearInput(draft.year_to);
    if (yearFrom === "invalid") errors.year_from = "Year must be an integer between 1 and 9999.";
    if (yearTo === "invalid") errors.year_to = "Year must be an integer between 1 and 9999.";
    if (typeof yearFrom === "number" && typeof yearTo === "number" && yearFrom > yearTo) {
        errors.year_to = "Year to must be greater than or equal to year from.";
    }

    if (errors.q || errors.types || errors.year_from || errors.year_to) {
        return { state: null, errors };
    }

    const state: SearchState = {
        q,
        mode: draft.mode,
        types: canonicalTypes(draft.types),
        category: draft.category?.trim() ? draft.category.trim() : null,
        year_from: yearFrom as number | null,
        year_to: yearTo as number | null,
        author: draft.author.trim(),
        paper_id: draft.paper_id.trim(),
        section_kind: draft.section_kind,
        debug: draft.debug
    };
    return { state, errors };
}

export function draftFromQuery(query: Record<string, unknown>): SearchDraft {
    return stateToDraft(parseSearchQuery(query));
}
