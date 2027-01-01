import { api } from "./client";
import type { RatingResponse } from "./types";

export function setPaperRating(paperId: string, relevance: 1 | 2 | 3 | 4 | 5): Promise<RatingResponse> {
    return api.put<RatingResponse>(`/papers/${encodeURIComponent(paperId)}/rating`, { relevance });
}

export function setNoteRating(noteId: string, relevance: 1 | 2 | 3 | 4 | 5): Promise<RatingResponse> {
    return api.put<RatingResponse>(`/notes/${encodeURIComponent(noteId)}/rating`, { relevance });
}
