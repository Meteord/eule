import { describe, expect, it } from "vitest";
import { parsePaperQuery, serializePaperQuery } from "@/features/papers/composables/usePaperUrlState";

describe("paper URL state", () => {
    it("defaults to the reader tab", () => {
        expect(parsePaperQuery({})).toEqual({ tab: "reader", section: null, figure: null });
        expect(serializePaperQuery({ tab: "reader", section: null, figure: null })).toEqual({});
    });

    it("parses tab, section and figure and serializes non-defaults", () => {
        const state = parsePaperQuery({ tab: "references", section: "s1", figure: "f1" });
        expect(state).toEqual({ tab: "references", section: "s1", figure: "f1" });
        expect(serializePaperQuery(state)).toEqual({ tab: "references", section: "s1", figure: "f1" });
    });

    it("falls back to reader for an invalid tab", () => {
        expect(parsePaperQuery({ tab: "bogus" }).tab).toBe("reader");
    });
});
