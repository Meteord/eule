import { describe, expect, it, vi } from "vitest";
import { defineComponent, h } from "vue";
import { ApiError } from "@/api/client";
import { queryKeys } from "@/api/queryKeys";
import { useCreateNote, useDeleteNote, useNoteRatingMutation, useUpdateNote } from "@/features/notes/hooks";
import { NOTE } from "../../helpers/fixtures";
import { errorEnvelope, mockResponse, stubFetch } from "../../helpers/fetch";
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

describe("note mutation hooks", () => {
    it("creates a note and invalidates notes, papers and search", async () => {
        const fetchMock = stubFetch(() => mockResponse({ ...NOTE, id: "n2" }, { status: 201 }));
        const { result: mutation, queryClient } = await mountHook(() => useCreateNote());
        const invalidateSpy = vi.spyOn(queryClient, "invalidateQueries");
        const payload = {
            kind: "claim" as const,
            title: "New note",
            body: "",
            parent: { type: "paper" as const, id: "p1" },
            citations: ["p2"],
            links: []
        };
        await mutation.mutateAsync(payload);
        expect(fetchMock).toHaveBeenCalledWith("/api/v1/notes", expect.objectContaining({ method: "POST", body: JSON.stringify(payload) }));
        expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: queryKeys.notes.all });
        expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: queryKeys.papers.all });
        expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: queryKeys.searchAll });
    });

    it("updates a note, caches the detail and invalidates dependent queries", async () => {
        const updated = { ...NOTE, title: "Updated" };
        const fetchMock = stubFetch(() => mockResponse(updated));
        const { result: mutation, queryClient } = await mountHook(() => useUpdateNote());
        const invalidateSpy = vi.spyOn(queryClient, "invalidateQueries");
        await mutation.mutateAsync({ id: "n1", body: { title: "Updated" } });
        expect(fetchMock).toHaveBeenCalledWith("/api/v1/notes/n1", expect.objectContaining({ method: "PATCH", body: JSON.stringify({ title: "Updated" }) }));
        expect(queryClient.getQueryData(queryKeys.notes.detail("n1"))).toEqual(updated);
        expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: queryKeys.notes.all });
        expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: queryKeys.searchAll });
    });

    it("deletes a note with a 204 response and invalidates lists on 409 children", async () => {
        const fetchMock = stubFetch(() => mockResponse(undefined, { status: 204 }));
        const { result: mutation, queryClient } = await mountHook(() => useDeleteNote());
        const invalidateSpy = vi.spyOn(queryClient, "invalidateQueries");
        await expect(mutation.mutateAsync("n1")).resolves.toBeUndefined();
        expect(fetchMock).toHaveBeenCalledWith("/api/v1/notes/n1", expect.objectContaining({ method: "DELETE" }));
        expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: queryKeys.notes.all });

        stubFetch(() => errorEnvelope(409, "note_has_children", "Note has children", { id: "n1", child_ids: ["n2"] }));
        await expect(mutation.mutateAsync("n1")).rejects.toBeInstanceOf(ApiError);
        expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: queryKeys.notes.lists() });
    });

    it("sets a note rating and invalidates note queries without touching the old value on error", async () => {
        const fetchMock = stubFetch(() => mockResponse({ relevance: 5, created_at: "2026-01-01T00:00:00Z" }));
        const { result: mutation, queryClient } = await mountHook(() => useNoteRatingMutation("n1"));
        queryClient.setQueryData(queryKeys.notes.detail("n1"), { ...NOTE, rating: 2 });
        const invalidateSpy = vi.spyOn(queryClient, "invalidateQueries");
        await mutation.mutateAsync(5);
        expect(fetchMock).toHaveBeenCalledWith("/api/v1/notes/n1/rating", expect.objectContaining({ method: "PUT", body: JSON.stringify({ relevance: 5 }) }));
        expect(queryClient.getQueryData<{ rating: number | null }>(queryKeys.notes.detail("n1"))?.rating).toBe(5);
        expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: queryKeys.notes.all });
        expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: queryKeys.papers.all });

        stubFetch(() => errorEnvelope(422, "validation_error", "Invalid relevance"));
        await expect(mutation.mutateAsync(1)).rejects.toBeInstanceOf(ApiError);
        expect(queryClient.getQueryData<{ rating: number | null }>(queryKeys.notes.detail("n1"))?.rating).toBe(5);
    });
});
