import { describe, expect, it } from "vitest";
import {
    canonicalTypes,
    createDefaultSearchState,
    hasInvalidYearRange,
    parseSearchQuery,
    searchStateToParams,
    serializeSearchState
} from "@/features/search/composables/useSearchUrlState";
import { draftToState, stateToDraft } from "@/features/search/form";

describe("search URL state", () => {
    it("parses defaults from an empty query", () => {
        const state = parseSearchQuery({});
        expect(state).toEqual(createDefaultSearchState());
        expect(searchStateToParams(state)).toBeNull();
        expect(serializeSearchState(state)).toEqual({});
    });

    it("parses valid query state and canonicalizes types", () => {
        const state = parseSearchQuery({
            q: "  attention  ",
            mode: "keyword",
            types: "figure,paper",
            category: "c1",
            year_from: "2015",
            year_to: "2020",
            author: "vaswani",
            paper_id: "p1",
            section_kind: "methods",
            debug: "1"
        });
        expect(state).toMatchObject({
            q: "attention",
            mode: "keyword",
            types: ["paper", "figure"],
            category: "c1",
            year_from: 2015,
            year_to: 2020,
            author: "vaswani",
            paper_id: "p1",
            section_kind: "methods",
            debug: true
        });
        expect(serializeSearchState(state)).toEqual({
            q: "attention",
            mode: "keyword",
            types: "paper,figure",
            category: "c1",
            year_from: "2015",
            year_to: "2020",
            author: "vaswani",
            paper_id: "p1",
            section_kind: "methods",
            debug: "1"
        });
    });

    it("drops invalid enum, year, boolean and type values", () => {
        const state = parseSearchQuery({
            q: "eule",
            mode: "bogus",
            types: "paper,unknown",
            year_from: "nope",
            year_to: "10000",
            section_kind: "appendix",
            debug: "0"
        });
        expect(state.mode).toBe("hybrid");
        expect(state.types).toEqual(["paper"]);
        expect(state.year_from).toBeNull();
        expect(state.year_to).toBeNull();
        expect(state.section_kind).toBeNull();
        expect(state.debug).toBe(false);
    });

    it("falls back to all types when no valid type remains", () => {
        const state = parseSearchQuery({ types: "bogus" });
        expect(state.types).toEqual(["paper", "web_page", "note", "figure"]);
    });

    it("omits default mode, all types and false debug when serializing", () => {
        const state = createDefaultSearchState("eule");
        state.debug = false;
        expect(serializeSearchState({ ...state, mode: "hybrid", types: ["paper", "web_page", "note", "figure"] })).toEqual({ q: "eule" });
        expect(serializeSearchState({ ...state, mode: "semantic" })).toEqual({ q: "eule", mode: "semantic" });
    });

    it("builds API params and omits defaults", () => {
        const state = parseSearchQuery({ q: "eule", mode: "hybrid", debug: "1", year_from: "2020" });
        expect(searchStateToParams(state)).toEqual({ q: "eule", year_from: 2020, debug: true });
    });

    it("returns null API params when q is blank or year range is invalid", () => {
        expect(searchStateToParams(parseSearchQuery({ q: "   " }))).toBeNull();
        const invalid = parseSearchQuery({ q: "eule", year_from: "2022", year_to: "2020" });
        expect(hasInvalidYearRange(invalid)).toBe(true);
        expect(searchStateToParams(invalid)).toBeNull();
    });

    it("canonicalizes types in fixed order without duplicates", () => {
        expect(canonicalTypes(["figure", "paper", "figure", "note"])).toEqual(["paper", "note", "figure"]);
    });
});

describe("search form validation", () => {
    it("converts a draft to state and trims text fields", () => {
        const draft = stateToDraft(createDefaultSearchState(" attention "));
        draft.mode = "keyword";
        draft.types = ["figure", "paper"];
        draft.category = "c1";
        draft.year_from = "2015";
        draft.year_to = "2020";
        draft.author = " vaswani ";
        draft.paper_id = " p1 ";
        draft.section_kind = "methods";
        draft.debug = true;
        const { state, errors } = draftToState(draft);
        expect(errors).toEqual({ q: "", types: "", year_from: "", year_to: "" });
        expect(state).toMatchObject({
            q: "attention",
            mode: "keyword",
            types: ["paper", "figure"],
            category: "c1",
            year_from: 2015,
            year_to: 2020,
            author: "vaswani",
            paper_id: "p1",
            section_kind: "methods",
            debug: true
        });
    });

    it("reports validation errors for blank q, no types, bad year and reversed years", () => {
        const draft = stateToDraft(createDefaultSearchState(""));
        draft.types = [];
        draft.year_from = "2020";
        draft.year_to = "2010";
        const { state, errors } = draftToState(draft);
        expect(state).toBeNull();
        expect(errors.q).toContain("Enter a search query");
        expect(errors.types).toContain("Select at least one");
        expect(errors.year_to).toContain("greater than or equal");
    });

    it("rejects queries longer than 1000 characters and non-integer years", () => {
        const draft = stateToDraft(createDefaultSearchState("x".repeat(1001)));
        draft.year_from = "20.5";
        const { state, errors } = draftToState(draft);
        expect(state).toBeNull();
        expect(errors.q).toContain("1000");
        expect(errors.year_from).toContain("integer");
    });
});
