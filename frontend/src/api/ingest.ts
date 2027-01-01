import { api } from "./client";
import type { IdentifierLookupResponse, IngestInput, IngestJsonRequest, PaperIngestOutcomeResponse, PaperIngestResponse, UploadMetadata } from "./types";

const METADATA_TEXT_KEYS = ["title", "venue", "abstract", "doi", "arxiv_id", "openalex_id"] as const;

function appendUploadMetadata(form: FormData, metadata?: UploadMetadata) {
    if (!metadata) return;
    for (const key of METADATA_TEXT_KEYS) {
        const value = metadata[key]?.trim();
        if (value) form.append(key, value);
    }
    if (metadata.year !== undefined && metadata.year !== null && Number.isFinite(metadata.year)) {
        form.append("year", String(metadata.year));
    }
}

function postIngest<T extends PaperIngestResponse>(path: string, input: IngestInput): Promise<T> {
    if (input.mode === "upload") {
        const form = new FormData();
        form.append("file", input.file, input.file.name);
        appendUploadMetadata(form, input.metadata);
        // Let the browser set the multipart Content-Type with its boundary.
        return api.post<T>(path, form);
    }

    const body: IngestJsonRequest = { source: input.mode, value: input.value.trim() };
    return api.post<T>(path, body);
}

export function ingestPaper(input: IngestInput): Promise<PaperIngestOutcomeResponse> {
    return postIngest<PaperIngestOutcomeResponse>("/papers/ingest", input);
}

export function ingestPaperTarget(paperId: string, input: IngestInput): Promise<PaperIngestResponse> {
    return postIngest<PaperIngestResponse>(`/papers/${encodeURIComponent(paperId)}/ingest`, input);
}

export function reingestPaper(paperId: string): Promise<PaperIngestResponse> {
    return api.post<PaperIngestResponse>(`/papers/${encodeURIComponent(paperId)}/reingest`);
}

export function lookupIdentifierCandidates(paperId: string, signal?: AbortSignal): Promise<IdentifierLookupResponse> {
    return api.get<IdentifierLookupResponse>(`/papers/${encodeURIComponent(paperId)}/identifier-candidates`, { signal });
}
