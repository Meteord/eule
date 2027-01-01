import { describe, expect, it, vi } from "vitest";
import { defineComponent, h } from "vue";
import { queryKeys } from "@/api/queryKeys";
import {
    useAddNoteCategory,
    useAddPaperCategory,
    useCreateCategory,
    useDeleteCategory,
    useRemoveNoteCategory,
    useRemovePaperCategory,
    useUpdateCategory
} from "@/features/categories/hooks";
import { mockResponse, stubFetch } from "../../helpers/fetch";
import { createTestQueryClient, mountWithPlugins } from "../../helpers/mount";

function mountHook<T>(setup: () => T): Promise<{ result: T; queryClient: ReturnType<typeof createTestQueryClient> }> {
    const queryClient = createTestQueryClient();
    let result!: T;
    const TestComponent = defineComponent({
        setup() {
            result = setup();
            return () => h("div");
        }
    });
    return mountWithPlugins(TestComponent, { queryClient }).then(() => ({ result, queryClient }));
}

describe("category mutation hooks", () => {
    it("creates, updates and deletes categories with the documented invalidation matrix", async () => {
        stubFetch(() => mockResponse({ id: "c1", name: "NLP", description: null, parent_id: null }, { status: 201 }));
        const { result: create, queryClient } = await mountHook(() => useCreateCategory());
        const invalidateSpy = vi.spyOn(queryClient, "invalidateQueries");
        await create.mutateAsync({ name: "NLP", parent_id: null });
        expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: queryKeys.categories.all });
        expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: queryKeys.searchAll });

        const fetchMock = stubFetch((url, init = {}) => {
            const method = (init.method ?? "GET").toUpperCase();
            if (method === "PATCH") return mockResponse({ id: "c1", name: "Renamed", description: null, parent_id: null });
            if (method === "DELETE") return mockResponse(undefined, { status: 204 });
            return mockResponse({});
        });
        const { result: update, queryClient: updateClient } = await mountHook(() => useUpdateCategory());
        const updateInvalidate = vi.spyOn(updateClient, "invalidateQueries");
        await update.mutateAsync({ id: "c1", body: { name: "Renamed", description: null } });
        expect(fetchMock).toHaveBeenCalledWith(
            "/api/v1/categories/c1",
            expect.objectContaining({ method: "PATCH", body: JSON.stringify({ name: "Renamed", description: null }) })
        );
        expect(updateInvalidate).toHaveBeenCalledWith({ queryKey: queryKeys.categories.all });
        expect(updateInvalidate).toHaveBeenCalledWith({ queryKey: queryKeys.searchAll });
        expect(updateInvalidate).toHaveBeenCalledWith({ queryKey: queryKeys.papers.all });

        const { result: remove, queryClient: deleteClient } = await mountHook(() => useDeleteCategory());
        const deleteInvalidate = vi.spyOn(deleteClient, "invalidateQueries");
        await remove.mutateAsync("c1");
        expect(fetchMock).toHaveBeenCalledWith("/api/v1/categories/c1", expect.objectContaining({ method: "DELETE" }));
        expect(deleteInvalidate).toHaveBeenCalledWith({ queryKey: queryKeys.categories.all });
        expect(deleteInvalidate).toHaveBeenCalledWith({ queryKey: queryKeys.papers.all });
        expect(deleteInvalidate).toHaveBeenCalledWith({ queryKey: queryKeys.notes.all });
        expect(deleteInvalidate).toHaveBeenCalledWith({ queryKey: queryKeys.searchAll });
    });

    it("uses the four membership endpoints with 204 responses", async () => {
        const fetchMock = stubFetch(() => mockResponse(undefined, { status: 204 }));
        const { result: addPaper, queryClient } = await mountHook(() => useAddPaperCategory());
        const addPaperInvalidate = vi.spyOn(queryClient, "invalidateQueries");
        await addPaper.mutateAsync({ paperId: "p1", categoryId: "c1" });
        expect(fetchMock).toHaveBeenCalledWith("/api/v1/papers/p1/categories/c1", expect.objectContaining({ method: "POST" }));
        expect(addPaperInvalidate).toHaveBeenCalledWith({ queryKey: queryKeys.papers.all });
        expect(addPaperInvalidate).toHaveBeenCalledWith({ queryKey: queryKeys.searchAll });

        const { result: removePaper } = await mountHook(() => useRemovePaperCategory());
        await removePaper.mutateAsync({ paperId: "p1", categoryId: "c1" });
        expect(fetchMock).toHaveBeenCalledWith("/api/v1/papers/p1/categories/c1", expect.objectContaining({ method: "DELETE" }));

        const { result: addNote, queryClient: noteClient } = await mountHook(() => useAddNoteCategory());
        const addNoteInvalidate = vi.spyOn(noteClient, "invalidateQueries");
        await addNote.mutateAsync({ noteId: "n1", categoryId: "c1" });
        expect(fetchMock).toHaveBeenCalledWith("/api/v1/notes/n1/categories/c1", expect.objectContaining({ method: "POST" }));
        expect(addNoteInvalidate).toHaveBeenCalledWith({ queryKey: queryKeys.notes.all });
        expect(addNoteInvalidate).toHaveBeenCalledWith({ queryKey: queryKeys.searchAll });

        const { result: removeNote } = await mountHook(() => useRemoveNoteCategory());
        await removeNote.mutateAsync({ noteId: "n1", categoryId: "c1" });
        expect(fetchMock).toHaveBeenCalledWith("/api/v1/notes/n1/categories/c1", expect.objectContaining({ method: "DELETE" }));
    });
});
