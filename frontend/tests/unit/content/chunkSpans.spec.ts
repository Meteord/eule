import { describe, expect, it } from "vitest";
import type { SectionChunk } from "@/api/types";
import { describeChunks } from "@/features/content/chunkSpans";

function makeChunk(overrides: Partial<SectionChunk> & Pick<SectionChunk, "text" | "char_start" | "char_end">): SectionChunk {
    return {
        id: "ch",
        order: 0,
        token_count: 1,
        ...overrides
    };
}

describe("describeChunks", () => {
    it("orders chunks and splits overlap from the chunk text", () => {
        const second = makeChunk({ id: "ch2", order: 1, text: "beta gamma delta", token_count: 3, char_start: 6, char_end: 22 });
        const first = makeChunk({ id: "ch1", order: 0, text: "alpha beta gamma", token_count: 3, char_start: 0, char_end: 16 });

        const described = describeChunks([second, first]);

        expect(described.map(entry => entry.chunk.id)).toEqual(["ch1", "ch2"]);
        expect(described[0]).toMatchObject({
            overlapChars: 0,
            overlapText: "",
            bodyText: "alpha beta gamma",
            gapChars: 0,
            segments: [{ text: "alpha beta gamma", overlap: false }]
        });
        expect(described[1]).toMatchObject({
            overlapChars: 10,
            overlapText: "beta gamma",
            bodyText: " delta",
            gapChars: 0,
            segments: [
                { text: "beta gamma", overlap: true },
                { text: " delta", overlap: false }
            ]
        });
    });

    it("reports whitespace gaps between non-overlapping chunks", () => {
        const described = describeChunks([
            makeChunk({ id: "first", order: 0, text: "hello", char_start: 0, char_end: 5 }),
            makeChunk({ id: "second", order: 1, text: "world", char_start: 7, char_end: 12 })
        ]);

        expect(described[1]).toMatchObject({
            overlapChars: 0,
            overlapText: "",
            bodyText: "world",
            gapChars: 2,
            segments: [{ text: "world", overlap: false }]
        });
    });

    it("treats touching spans as neither overlap nor gap", () => {
        const described = describeChunks([
            makeChunk({ id: "first", order: 0, text: "hello", char_start: 0, char_end: 5 }),
            makeChunk({ id: "second", order: 1, text: "world", char_start: 5, char_end: 10 })
        ]);

        expect(described[1]).toMatchObject({ overlapChars: 0, gapChars: 0 });
    });

    it("measures overlap against the furthest covered end", () => {
        const described = describeChunks([
            makeChunk({ id: "first", order: 0, text: "abcdefghij", char_start: 0, char_end: 10 }),
            makeChunk({ id: "second", order: 1, text: "fghijklmno", char_start: 5, char_end: 15 }),
            makeChunk({ id: "third", order: 2, text: "ijklmnopqr", char_start: 8, char_end: 18 })
        ]);

        expect(described[2]).toMatchObject({
            overlapChars: 7,
            overlapText: "ijklmno",
            bodyText: "pqr",
            gapChars: 0
        });
    });

    it("never highlights a chunk whose span does not match its text length", () => {
        const described = describeChunks([
            makeChunk({ id: "first", order: 0, text: "hello", char_start: 0, char_end: 5 }),
            makeChunk({ id: "second", order: 1, text: "short", char_start: 4, char_end: 12 })
        ]);

        expect(described[1]).toMatchObject({
            overlapChars: 0,
            overlapText: "",
            bodyText: "short",
            gapChars: 0,
            segments: [{ text: "short", overlap: false }]
        });
    });

    it("returns an empty list for no chunks", () => {
        expect(describeChunks([])).toEqual([]);
    });
});
