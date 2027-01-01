import { api } from "./client";
import type { NoteListResponse, NoteParent, NoteResponse, NoteCreateRequest, NoteUpdateRequest } from "./types";

export interface NoteListParams {
    parent: NoteParent | string;
    limit?: number;
    offset?: number;
}

export function formatParentRef(parent: NoteParent): string {
    return `${parent.type}:${parent.id}`;
}

function parentParam(parent: NoteParent | string): string {
    return typeof parent === "string" ? parent : formatParentRef(parent);
}

export function listNotes(params: NoteListParams, signal?: AbortSignal): Promise<NoteListResponse> {
    return api.get<NoteListResponse>("/notes", {
        query: {
            parent: parentParam(params.parent),
            limit: params.limit,
            offset: params.offset
        },
        signal
    });
}

export function getNote(id: string, signal?: AbortSignal): Promise<NoteResponse> {
    return api.get<NoteResponse>(`/notes/${encodeURIComponent(id)}`, { signal });
}

export function createNote(body: NoteCreateRequest): Promise<NoteResponse> {
    return api.post<NoteResponse>("/notes", body);
}

export function updateNote(id: string, body: NoteUpdateRequest): Promise<NoteResponse> {
    return api.patch<NoteResponse>(`/notes/${encodeURIComponent(id)}`, body);
}

export function deleteNote(id: string): Promise<void> {
    return api.delete(`/notes/${encodeURIComponent(id)}`);
}
