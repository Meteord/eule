import type { SectionChunk } from "@/api/types";

export interface ChunkTextSegment {
    text: string;
    overlap: boolean;
}

export interface DescribedChunk {
    chunk: SectionChunk;
    overlapChars: number;
    overlapText: string;
    bodyText: string;
    gapChars: number;
    segments: ChunkTextSegment[];
}

/**
 * Order chunks and describe how they overlap or leave whitespace gaps.
 *
 * Chunk spans reference the canonical normalized section text, not the
 * reconstructed `section.text`, so overlap is derived from the spans and the
 * chunk's own text. Malformed spans never produce a highlight.
 */
export function describeChunks(chunks: readonly SectionChunk[]): DescribedChunk[] {
    const ordered = [...chunks].sort((first, second) => first.order - second.order);
    const described: DescribedChunk[] = [];
    let coveredEnd = 0;
    let hasCovered = false;

    for (const chunk of ordered) {
        const spanLength = chunk.char_end - chunk.char_start;
        const validSpan =
            Number.isInteger(chunk.char_start) &&
            Number.isInteger(chunk.char_end) &&
            chunk.char_start >= 0 &&
            spanLength > 0 &&
            spanLength === chunk.text.length;

        let overlapChars = 0;
        let gapChars = 0;
        if (hasCovered) {
            if (validSpan) {
                overlapChars = Math.min(chunk.text.length, Math.max(0, coveredEnd - chunk.char_start));
                gapChars = Math.max(0, chunk.char_start - coveredEnd);
            } else {
                gapChars = Math.max(0, chunk.char_start - coveredEnd);
            }
        }

        const overlapText = overlapChars > 0 ? chunk.text.slice(0, overlapChars) : "";
        const bodyText = chunk.text.slice(overlapChars);
        const segments: ChunkTextSegment[] = [];
        if (overlapText) segments.push({ text: overlapText, overlap: true });
        if (bodyText) segments.push({ text: bodyText, overlap: false });

        described.push({
            chunk,
            overlapChars,
            overlapText,
            bodyText,
            gapChars,
            segments
        });

        if (validSpan) {
            coveredEnd = Math.max(coveredEnd, chunk.char_end);
            hasCovered = true;
        }
    }

    return described;
}
