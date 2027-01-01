import { api } from "./client";
import type { CategoryCreateRequest, CategoryListResponse, CategoryResponse, CategoryUpdateRequest, PageParams, PaperListResponse } from "./types";

export function listCategories(signal?: AbortSignal): Promise<CategoryListResponse> {
    return api.get<CategoryListResponse>("/categories", { signal });
}

export function createCategory(body: CategoryCreateRequest): Promise<CategoryResponse> {
    return api.post<CategoryResponse>("/categories", body);
}

export function updateCategory(id: string, body: CategoryUpdateRequest): Promise<CategoryResponse> {
    return api.patch<CategoryResponse>(`/categories/${encodeURIComponent(id)}`, body);
}

export function deleteCategory(id: string): Promise<void> {
    return api.delete(`/categories/${encodeURIComponent(id)}`);
}

export function listCategoryPapers(categoryId: string, page: PageParams, signal?: AbortSignal): Promise<PaperListResponse> {
    return api.get<PaperListResponse>("/papers", {
        query: {
            category: categoryId,
            limit: page.limit,
            offset: page.offset
        },
        signal
    });
}

export function addPaperCategory(paperId: string, categoryId: string): Promise<void> {
    return api.post<void>(`/papers/${encodeURIComponent(paperId)}/categories/${encodeURIComponent(categoryId)}`);
}

export function removePaperCategory(paperId: string, categoryId: string): Promise<void> {
    return api.delete(`/papers/${encodeURIComponent(paperId)}/categories/${encodeURIComponent(categoryId)}`);
}

export function addNoteCategory(noteId: string, categoryId: string): Promise<void> {
    return api.post<void>(`/notes/${encodeURIComponent(noteId)}/categories/${encodeURIComponent(categoryId)}`);
}

export function removeNoteCategory(noteId: string, categoryId: string): Promise<void> {
    return api.delete(`/notes/${encodeURIComponent(noteId)}/categories/${encodeURIComponent(categoryId)}`);
}
