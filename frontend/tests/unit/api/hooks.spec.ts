import { describe, expect, it, vi } from "vitest";
import { defineComponent, h, ref } from "vue";
import { flushPromises } from "@vue/test-utils";
import { useCategories, useCreateCategory } from "@/api/hooks/categories";
import { usePaper, usePapers } from "@/api/hooks/papers";
import { useSearch } from "@/api/hooks/search";
import { ApiError } from "@/api/client";
import { queryKeys } from "@/api/queryKeys";
import { errorEnvelope, mockResponse, stubFetch } from "../../helpers/fetch";
import { createTestQueryClient, mountWithPlugins } from "../../helpers/mount";

const PAPER = {
    id: "p1",
    title: "Attention Is All You Need",
    venue: "NeurIPS",
    year: 2017,
    abstract: null,
    manual_fields: [],
    doi: null,
    arxiv_id: null,
    openalex_id: null,
    zotero_key: null,
    external_ids: {},
    status: "ready",
    source: "arxiv",
    has_pdf: true,
    ingest_error: null,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
    category_ids: [],
    rating: null
};

describe("paper hooks", () => {
    it("usePapers fetches and caches the list", async () => {
        const fetchMock = stubFetch(() => mockResponse({ items: [PAPER], limit: 2, offset: 0, total: 1 }));
        const queryClient = createTestQueryClient();

        const TestComponent = defineComponent({
            setup() {
                const query = usePapers({ limit: 2, offset: 0 });
                return () => h("div", query.data.value?.items.map(paper => paper.title).join(",") ?? "");
            }
        });

        const wrapper = await mountWithPlugins(TestComponent, { queryClient });
        await vi.waitFor(() => expect(wrapper.text()).toBe("Attention Is All You Need"));
        expect(fetchMock.mock.calls[0][0]).toBe("/api/v1/papers?limit=2&offset=0");
        expect(queryClient.getQueryData(queryKeys.papers.list({ limit: 2, offset: 0 }))).toMatchObject({ total: 1 });
    });

    it("usePaper sends the id and exposes a typed 404 error", async () => {
        const fetchMock = stubFetch(() => errorEnvelope(404, "not_found", "Paper not found", { id: "a/b" }));
        let queryError: unknown;

        const TestComponent = defineComponent({
            setup() {
                const query = usePaper("a/b");
                return () => {
                    queryError = query.error.value;
                    return h("div", query.error.value ? "error" : "loading");
                };
            }
        });

        const wrapper = await mountWithPlugins(TestComponent);
        await vi.waitFor(() => expect(wrapper.text()).toBe("error"));
        expect(fetchMock.mock.calls[0][0]).toBe("/api/v1/papers/a%2Fb");
        expect(queryError).toBeInstanceOf(ApiError);
        expect(queryError).toMatchObject({ status: 404, code: "not_found" });
    });
});

describe("search hook", () => {
    it("is disabled without q and sends query params once q is set", async () => {
        const fetchMock = stubFetch(() =>
            mockResponse({
                query: "eule",
                mode: "hybrid",
                top_k: 10,
                offset: 0,
                total: 0,
                hits: []
            })
        );
        const q = ref("");

        const TestComponent = defineComponent({
            setup() {
                const query = useSearch(() => ({ q: q.value, mode: "hybrid" as const, types: ["paper", "note"] as const }));
                return () => h("div", query.data.value?.query ?? "");
            }
        });

        const wrapper = await mountWithPlugins(TestComponent);
        await flushPromises();
        expect(fetchMock).not.toHaveBeenCalled();

        q.value = "eule";
        await vi.waitFor(() => expect(wrapper.text()).toBe("eule"));

        const url = new URL(fetchMock.mock.calls[0][0], "http://localhost");
        expect(url.pathname).toBe("/api/v1/search");
        expect(url.searchParams.get("q")).toBe("eule");
        expect(url.searchParams.get("mode")).toBe("hybrid");
        expect(url.searchParams.getAll("types")).toEqual(["paper", "note"]);
    });
});

describe("category hooks", () => {
    it("useCategories fetches the category tree", async () => {
        stubFetch(() =>
            mockResponse({
                items: [{ id: "c1", name: "Machine Learning", description: null, parent_id: null, children: [] }],
                total: 1
            })
        );
        const queryClient = createTestQueryClient();

        const TestComponent = defineComponent({
            setup() {
                const query = useCategories();
                return () => h("div", query.data.value?.items[0]?.name ?? "");
            }
        });

        const wrapper = await mountWithPlugins(TestComponent, { queryClient });
        await vi.waitFor(() => expect(wrapper.text()).toBe("Machine Learning"));
        expect(queryClient.getQueryData(queryKeys.categories.tree())).toMatchObject({ total: 1 });
    });

    it("useCreateCategory posts the payload and invalidates the category cache", async () => {
        const fetchMock = stubFetch(() => mockResponse({ id: "c1", name: "NLP", description: null, parent_id: null }, { status: 201 }));
        const queryClient = createTestQueryClient();
        const invalidateSpy = vi.spyOn(queryClient, "invalidateQueries");
        let createCategory!: ReturnType<typeof useCreateCategory>;

        const TestComponent = defineComponent({
            setup() {
                createCategory = useCreateCategory();
                return () => h("div");
            }
        });

        await mountWithPlugins(TestComponent, { queryClient });
        const created = await createCategory.mutateAsync({ name: "NLP" });

        expect(created).toMatchObject({ id: "c1", name: "NLP" });
        expect(fetchMock).toHaveBeenCalledWith(
            "/api/v1/categories",
            expect.objectContaining({
                method: "POST",
                body: JSON.stringify({ name: "NLP" })
            })
        );
        expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: queryKeys.categories.all });
    });
});
