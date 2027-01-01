import { describe, expect, it, vi } from "vitest";
import { defineComponent, h } from "vue";
import { queryKeys } from "@/api/queryKeys";
import { ApiError } from "@/api/client";
import { usePaperMetadataMutation, usePaperRatingMutation } from "@/features/papers/hooks";
import { errorEnvelope, mockResponse, stubFetch } from "../../helpers/fetch";
import { PAPER } from "../../helpers/fixtures";
import { createTestQueryClient, mountWithPlugins } from "../../helpers/mount";

describe("paper mutations", () => {
    it("updates the cached rating and invalidates paper lists on success", async () => {
        const fetchMock = stubFetch(() => mockResponse({ relevance: 4, created_at: "2026-01-01T00:00:00Z" }));
        const queryClient = createTestQueryClient();
        queryClient.setQueryData(queryKeys.papers.detail("p1"), { ...PAPER });
        const invalidateSpy = vi.spyOn(queryClient, "invalidateQueries");
        let mutation!: ReturnType<typeof usePaperRatingMutation>;

        const TestComponent = defineComponent({
            setup() {
                mutation = usePaperRatingMutation("p1");
                return () => h("div");
            }
        });

        await mountWithPlugins(TestComponent, { queryClient });
        await mutation.mutateAsync(4);

        expect(fetchMock).toHaveBeenCalledWith("/api/v1/papers/p1/rating", expect.objectContaining({ method: "PUT", body: JSON.stringify({ relevance: 4 }) }));
        expect(queryClient.getQueryData<{ rating: number | null }>(queryKeys.papers.detail("p1"))?.rating).toBe(4);
        expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: queryKeys.papers.lists() });
    });

    it("leaves the cached rating unchanged when the rating request fails", async () => {
        stubFetch(() => errorEnvelope(422, "validation_error", "Relevance must be between 1 and 5"));
        const queryClient = createTestQueryClient();
        queryClient.setQueryData(queryKeys.papers.detail("p1"), { ...PAPER, rating: 2 });
        let mutation!: ReturnType<typeof usePaperRatingMutation>;

        const TestComponent = defineComponent({
            setup() {
                mutation = usePaperRatingMutation("p1");
                return () => h("div");
            }
        });

        await mountWithPlugins(TestComponent, { queryClient });
        await expect(mutation.mutateAsync(5)).rejects.toBeInstanceOf(ApiError);
        expect(queryClient.getQueryData<{ rating: number | null }>(queryKeys.papers.detail("p1"))?.rating).toBe(2);
    });

    it("sends explicit null restores and invalidates detail dependents on metadata update", async () => {
        const updated = { ...PAPER, title: "Automatic title", manual_fields: [] as string[] };
        const fetchMock = stubFetch(() => mockResponse(updated));
        const queryClient = createTestQueryClient();
        queryClient.setQueryData(queryKeys.papers.detail("p1"), { ...PAPER });
        const invalidateSpy = vi.spyOn(queryClient, "invalidateQueries");
        let mutation!: ReturnType<typeof usePaperMetadataMutation>;

        const TestComponent = defineComponent({
            setup() {
                mutation = usePaperMetadataMutation("p1");
                return () => h("div");
            }
        });

        await mountWithPlugins(TestComponent, { queryClient });
        await mutation.mutateAsync({ title: null, year: 2018 });

        expect(fetchMock).toHaveBeenCalledWith(
            "/api/v1/papers/p1",
            expect.objectContaining({ method: "PATCH", body: JSON.stringify({ title: null, year: 2018 }) })
        );
        expect(queryClient.getQueryData(queryKeys.papers.detail("p1"))).toEqual(updated);
        expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: queryKeys.papers.lists() });
        expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: queryKeys.papers.outline("p1") });
        expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: queryKeys.searchAll });
    });
});
