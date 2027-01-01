import { describe, expect, it } from "vitest";
import type { NoteResponse } from "@/api/types";
import {
    buildCreatePayload,
    buildUpdatePayload,
    hasFormErrors,
    uniqueLinks,
    uniqueStrings,
    validateNoteForm,
    type NoteFormState
} from "@/features/notes/notePayload";
import { NOTE } from "../../helpers/fixtures";

function form(overrides: Partial<NoteFormState> = {}): NoteFormState {
    return {
        kind: "note",
        title: "My note",
        body: "Body",
        parent: { type: "paper", id: "p1" },
        citations: [],
        links: [],
        ...overrides
    };
}

function initial(overrides: Partial<NoteResponse> = {}): NoteResponse {
    return {
        ...NOTE,
        kind: "note",
        title: "My note",
        body: "Body",
        parent: { type: "paper", id: "p1" },
        citations: [],
        links: [],
        ...overrides
    };
}

describe("note payload helpers", () => {
    it("builds a create payload with trimmed title and arrays", () => {
        const payload = buildCreatePayload(
            form({
                title: "  Title  ",
                citations: ["p1", "p1", "p2"],
                links: [
                    { type: "SUPPORTS", note_id: "n2" },
                    { type: "SUPPORTS", note_id: "n2" }
                ]
            })
        );
        expect(payload).toEqual({
            kind: "note",
            title: "Title",
            body: "Body",
            parent: { type: "paper", id: "p1" },
            citations: ["p1", "p2"],
            links: [{ type: "SUPPORTS", note_id: "n2" }]
        });
    });

    it("validates blank titles, self parent and self link", () => {
        expect(validateNoteForm(form({ title: "   " })).title).toBe("Title is required.");
        expect(validateNoteForm(form({ parent: { type: "note", id: "n1" }, links: [{ type: "RELATED_TO", note_id: "n1" }] }), "n1")).toEqual({
            parent: "A note cannot be its own parent.",
            links: "A note cannot link to itself."
        });
        expect(hasFormErrors(validateNoteForm(form()))).toBe(false);
    });

    it("dedupes strings and links", () => {
        expect(uniqueStrings(["a", "", "a", "b"])).toEqual(["a", "b"]);
        expect(
            uniqueLinks([
                { type: "RELATED_TO", note_id: "n1" },
                { type: "RELATED_TO", note_id: "n1" },
                { type: "SUPPORTS", note_id: "n1" }
            ])
        ).toHaveLength(2);
    });

    it("returns an empty update payload when nothing changed", () => {
        const start = initial({
            citations: ["c1", "c2"],
            links: [{ type: "RELATED_TO", note_id: "n2" }]
        });
        const payload = buildUpdatePayload(
            start,
            form({
                citations: ["c2", "c1"],
                links: [{ type: "RELATED_TO", note_id: "n2" }]
            })
        );
        expect(payload).toEqual({});
    });

    it("includes only changed scalar fields and never sends null", () => {
        const payload = buildUpdatePayload(initial(), form({ kind: "claim", title: "Renamed", body: "Body" }));
        expect(payload).toEqual({ kind: "claim", title: "Renamed" });
        expect(Object.values(payload).every(value => value !== null)).toBe(true);
    });

    it("compares citations and links as sets and sends [] to clear", () => {
        const withSets = initial({
            citations: ["c1", "c2"],
            links: [{ type: "RELATED_TO", note_id: "n2" }]
        });
        expect(buildUpdatePayload(withSets, form({ citations: ["c2", "c1"], links: [{ type: "RELATED_TO", note_id: "n2" }] }))).toEqual({});
        expect(buildUpdatePayload(withSets, form({ citations: ["c1"], links: [{ type: "RELATED_TO", note_id: "n2" }] }))).toEqual({ citations: ["c1"] });
        expect(buildUpdatePayload(withSets, form({ citations: ["c1", "c2"], links: [] }))).toEqual({ links: [] });
        expect(buildUpdatePayload(withSets, form({ citations: [], links: [{ type: "RELATED_TO", note_id: "n2" }] }))).toEqual({ citations: [] });
    });

    it("sends parent only on change or explicit reattach confirmation", () => {
        const detached = initial({ detached_from_type: "section", detached_from_id: "s9", detached_from_label: "Old" });
        expect(buildUpdatePayload(detached, form())).toEqual({});
        expect(buildUpdatePayload(detached, form(), true)).toEqual({ parent: { type: "paper", id: "p1" } });
        expect(buildUpdatePayload(detached, form({ parent: { type: "section", id: "s1" } }), false)).toEqual({ parent: { type: "section", id: "s1" } });
        expect(buildUpdatePayload(initial(), form({ parent: { type: "paper", id: "p1" } }), true)).toEqual({});
    });
});
