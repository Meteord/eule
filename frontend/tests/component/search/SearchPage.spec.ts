import { describe, expect, it, vi } from "vitest";
import { flushPromises } from "@vue/test-utils";
import SearchPage from "@/pages/SearchPage.vue";
import { CATEGORIES, FIGURE_HIT, FIGURE_HIT as FIGURE_WITHOUT_PAPER, NOTE_HIT, PAPER_HIT, searchResponse } from "../../helpers/fixtures";
import { errorEnvelope, mockResponse, stubFetch } from "../../helpers/fetch";
import { createTestRouter, mountWithPlugins } from "../../helpers/mount";

function parseUrl(url: string): URL {
    return new URL(url, "http://localhost");
}

function imageResponse() {
    return mockResponse(undefined, { contentType: "image/png", blob: new Blob(["image"], { type: "image/png" }) });
}

function createSearchFetch(handler: (url: URL, init?: RequestInit) => Response) {
    return stubFetch((rawUrl, init) => {
        const url = parseUrl(rawUrl);
        if (url.pathname === "/api/v1/categories") return mockResponse(CATEGORIES);
        if (url.pathname === "/api/v1/figures/f1/image") return imageResponse();
        if (url.pathname === "/api/v1/search") return handler(url, init);
        return mockResponse({}, { status: 404 });
    });
}

describe("SearchPage", () => {
    it("shows the landing prompt without firing a search request when q is absent", async () => {
        const fetchMock = createSearchFetch(() => mockResponse(searchResponse()));
        const wrapper = await mountWithPlugins(SearchPage, { router: createTestRouter("/") });
        await flushPromises();
        expect(wrapper.text()).toContain("Search papers, notes and figures");
        expect(fetchMock.mock.calls.some(([url]) => String(url).startsWith("/api/v1/search"))).toBe(false);
    });

    it("submits a query from the form and updates the URL to render results", async () => {
        const fetchMock = createSearchFetch(() => mockResponse(searchResponse()));
        const router = createTestRouter("/");
        const wrapper = await mountWithPlugins(SearchPage, { router });

        const input = wrapper.find('[data-testid="search-query"] input');
        await input.setValue("attention");
        await wrapper.find("form").trigger("submit");

        await vi.waitFor(() => expect(router.currentRoute.value.query.q).toBe("attention"));
        await vi.waitFor(() => expect(wrapper.text()).toContain("Attention Is All You Need"));
        const searchCall = fetchMock.mock.calls.find(([url]) => String(url).startsWith("/api/v1/search"));
        expect(searchCall).toBeDefined();
        const searchUrl = parseUrl(String(searchCall![0]));
        expect(searchUrl.searchParams.get("q")).toBe("attention");
        expect(searchUrl.searchParams.get("top_k")).toBe("10");
        expect(searchUrl.searchParams.get("offset")).toBe("0");
        expect(searchUrl.searchParams.has("mode")).toBe(false);
    });

    it("renders paper, note and figure cards with links and a content-API thumbnail", async () => {
        const fetchMock = createSearchFetch(() => mockResponse(searchResponse()));
        const wrapper = await mountWithPlugins(SearchPage, { router: createTestRouter("/?q=attention") });

        await vi.waitFor(() => expect(wrapper.text()).toContain("Attention Is All You Need"));
        expect(wrapper.text()).toContain("Attention note");
        expect(wrapper.text()).toContain("Figure 1");
        expect(wrapper.find('[data-hit-type="paper"] a').attributes("href")).toBe("/papers/p1?section=s1");
        expect(wrapper.findAll("a").some(link => link.attributes("href") === "/papers/p1?tab=notes")).toBe(true);
        expect(wrapper.findAll("a").some(link => link.attributes("href") === "/papers/p1?note=n1")).toBe(true);
        expect(wrapper.findAll("a").some(link => link.attributes("href") === "/papers/p1?tab=reader&figure=f1")).toBe(true);

        await vi.waitFor(() => expect(wrapper.find('[data-hit-type="figure"] img').exists()).toBe(true));
        expect(wrapper.find('[data-hit-type="figure"] img').attributes("src")).toMatch(/^blob:/);
        expect(fetchMock.mock.calls.some(([url]) => url === "/api/v1/figures/f1/image")).toBe(true);
        expect(wrapper.text()).not.toContain("text_fulltext");
        expect(wrapper.text()).not.toContain("Debug —");
    });

    it("shows debug details only when enabled", async () => {
        createSearchFetch(() => mockResponse(searchResponse()));
        const wrapper = await mountWithPlugins(SearchPage, { router: createTestRouter("/?q=attention&debug=1") });
        await vi.waitFor(() => expect(wrapper.text()).toContain("text_fulltext"));
        expect(wrapper.text()).toContain("Debug — fused score");
        expect(wrapper.text()).toContain("0.0160");
    });

    it("round-trips mode and supported filters through the API", async () => {
        const fetchMock = createSearchFetch(() => mockResponse(searchResponse({ mode: "keyword" })));
        const router = createTestRouter(
            "/?q=attention&mode=keyword&types=paper&category=c1&year_from=2015&year_to=2020&author=vaswani&paper_id=p1&section_kind=introduction&debug=1"
        );
        await mountWithPlugins(SearchPage, { router });
        await vi.waitFor(() => expect(fetchMock.mock.calls.some(([url]) => String(url).startsWith("/api/v1/search"))).toBe(true));
        const searchUrl = parseUrl(String(fetchMock.mock.calls.find(([url]) => String(url).startsWith("/api/v1/search"))![0]));
        expect(searchUrl.searchParams.get("mode")).toBe("keyword");
        expect(searchUrl.searchParams.getAll("types")).toEqual(["paper"]);
        expect(searchUrl.searchParams.get("category")).toBe("c1");
        expect(searchUrl.searchParams.get("year_from")).toBe("2015");
        expect(searchUrl.searchParams.get("year_to")).toBe("2020");
        expect(searchUrl.searchParams.get("author")).toBe("vaswani");
        expect(searchUrl.searchParams.get("paper_id")).toBe("p1");
        expect(searchUrl.searchParams.get("section_kind")).toBe("introduction");
        expect(searchUrl.searchParams.get("debug")).toBe("true");
    });

    it("validates blank queries and reversed year ranges without calling search", async () => {
        const fetchMock = createSearchFetch(() => mockResponse(searchResponse()));
        const wrapper = await mountWithPlugins(SearchPage, { router: createTestRouter("/") });
        await wrapper.find("form").trigger("submit");
        await vi.waitFor(() => expect(wrapper.text()).toContain("Enter a search query"));
        expect(fetchMock.mock.calls.some(([url]) => String(url).startsWith("/api/v1/search"))).toBe(false);

        const invalidRouter = createTestRouter("/?q=attention&year_from=2022&year_to=2020");
        const invalidWrapper = await mountWithPlugins(SearchPage, { router: invalidRouter });
        await flushPromises();
        expect(invalidWrapper.text()).toContain("Year from must be less than or equal to year to");
        expect(fetchMock.mock.calls.filter(([url]) => String(url).startsWith("/api/v1/search"))).toHaveLength(0);
    });

    it("loads more results with offset/top_k and appends pages", async () => {
        const firstPage = Array.from({ length: 10 }, (_, index) => ({
            ...PAPER_HIT,
            id: `p${index + 1}`,
            payload: {
                ...PAPER_HIT.payload,
                paper: { ...PAPER_HIT.payload.paper, id: `p${index + 1}`, title: `Paper ${index + 1}` },
                section: null
            }
        }));
        const secondPage = [
            {
                ...PAPER_HIT,
                id: "p11",
                payload: {
                    ...PAPER_HIT.payload,
                    paper: { ...PAPER_HIT.payload.paper, id: "p11", title: "Paper 11" },
                    section: null
                }
            }
        ];
        const fetchMock = createSearchFetch(url => {
            const offset = Number(url.searchParams.get("offset") ?? "0");
            return mockResponse(
                searchResponse({
                    offset,
                    total: offset + (offset === 0 ? 10 : 1),
                    hits: offset === 0 ? firstPage : secondPage
                })
            );
        });
        const wrapper = await mountWithPlugins(SearchPage, { router: createTestRouter("/?q=attention") });
        await vi.waitFor(() => expect(wrapper.text()).toContain("Showing 10 of 10"));
        expect(wrapper.text()).toContain("Paper 10");

        const loadMore = wrapper.findAll("button").find(button => button.text().trim() === "Load more");
        expect(loadMore).toBeDefined();
        await loadMore!.trigger("click");

        await vi.waitFor(() => expect(wrapper.text()).toContain("Paper 11"));
        expect(wrapper.text()).toContain("Showing 11 of 11");
        const offsets = fetchMock.mock.calls
            .map(([url]) => String(url))
            .filter(url => url.startsWith("/api/v1/search"))
            .map(url => parseUrl(url).searchParams.get("offset"));
        expect(offsets).toEqual(["0", "10"]);
        expect(wrapper.findAll("button").some(button => button.text().trim() === "Load more")).toBe(false);
    });

    it("shows the semantic empty-state hint and can switch to keyword mode", async () => {
        const fetchMock = createSearchFetch(url => {
            const mode = url.searchParams.get("mode") ?? "hybrid";
            if (mode === "semantic") {
                return mockResponse({ query: "attention", mode: "semantic", top_k: 10, offset: 0, total: 0, hits: [] });
            }
            return mockResponse(searchResponse({ mode: "keyword" }));
        });
        const router = createTestRouter("/?q=attention&mode=semantic");
        const wrapper = await mountWithPlugins(SearchPage, { router });

        await vi.waitFor(() => expect(wrapper.text()).toContain("No semantic matches found"));
        expect(wrapper.text()).toContain("EULE_EMBEDDING_SPACES");
        const switchButton = wrapper.findAll("button").find(button => button.text().trim() === "Search in keyword mode");
        expect(switchButton).toBeDefined();
        await switchButton!.trigger("click");
        await vi.waitFor(() => expect(router.currentRoute.value.query.mode).toBe("keyword"));
        await vi.waitFor(() => expect(wrapper.text()).toContain("Attention Is All You Need"));
        expect(fetchMock.mock.calls.some(([url]) => String(url).includes("mode=keyword"))).toBe(true);
    });

    it("handles a 502 embedding_error with a retry path and keyword switch", async () => {
        const fetchMock = createSearchFetch(url => {
            if (url.searchParams.get("mode") === "keyword") return mockResponse(searchResponse({ mode: "keyword" }));
            return errorEnvelope(502, "embedding_error", "Query embedding failed for space 'text'", { space: "text" });
        });
        const router = createTestRouter("/?q=attention&mode=semantic");
        const wrapper = await mountWithPlugins(SearchPage, { router });

        await vi.waitFor(() => expect(wrapper.text()).toContain("Query embedding failed for space 'text'"));
        expect(wrapper.findAll("button").some(button => button.text().trim() === "Retry")).toBe(true);
        const switchButton = wrapper.findAll("button").find(button => button.text().trim() === "Switch to keyword search");
        expect(switchButton).toBeDefined();
        await switchButton!.trigger("click");
        await vi.waitFor(() => expect(router.currentRoute.value.query.mode).toBe("keyword"));
        await vi.waitFor(() => expect(fetchMock.mock.calls.filter(([url]) => String(url).includes("mode=keyword")).length).toBeGreaterThan(0));
    });

    it("shows a clearable empty state when filters yield no results", async () => {
        const fetchMock = createSearchFetch(url => {
            if (url.searchParams.has("author")) {
                return mockResponse(searchResponse({ total: 0, hits: [] }));
            }
            return mockResponse(searchResponse());
        });
        const router = createTestRouter("/?q=attention&author=nobody");
        const wrapper = await mountWithPlugins(SearchPage, { router });

        await vi.waitFor(() => expect(wrapper.text()).toContain("No results with the current filters"));
        const clearButton = wrapper.findAll("button").find(button => button.text().trim() === "Clear filters");
        expect(clearButton).toBeDefined();
        await clearButton!.trigger("click");
        await vi.waitFor(() => expect(router.currentRoute.value.query.author).toBeUndefined());
        await vi.waitFor(() => expect(wrapper.text()).toContain("Attention Is All You Need"));
        expect(fetchMock.mock.calls.filter(([url]) => String(url).startsWith("/api/v1/search")).length).toBeGreaterThanOrEqual(2);
    });

    it("shows figure image errors with a retry action", async () => {
        let imageAttempts = 0;
        stubFetch(url => {
            if (url === "/api/v1/categories") return mockResponse(CATEGORIES);
            if (url.startsWith("/api/v1/search")) return mockResponse(searchResponse({ hits: [FIGURE_HIT] }));
            if (url === "/api/v1/figures/f1/image") {
                imageAttempts += 1;
                if (imageAttempts === 1) return errorEnvelope(404, "not_found", "Figure image not found");
                return imageResponse();
            }
            return mockResponse({}, { status: 404 });
        });
        const wrapper = await mountWithPlugins(SearchPage, { router: createTestRouter("/?q=attention") });
        await vi.waitFor(() => expect(wrapper.text()).toContain("Figure image not found"));
        const retry = wrapper.findAll("button").find(button => button.text().trim() === "Retry");
        expect(retry).toBeDefined();
        await retry!.trigger("click");
        await vi.waitFor(() => expect(wrapper.find('[data-hit-type="figure"] img').exists()).toBe(true));
        expect(imageAttempts).toBe(2);
    });

    it("opens a figure dialog for figure hits without a paper", async () => {
        stubFetch(url => {
            if (url === "/api/v1/categories") return mockResponse(CATEGORIES);
            if (url.startsWith("/api/v1/search")) {
                return mockResponse(
                    searchResponse({
                        hits: [
                            {
                                ...FIGURE_WITHOUT_PAPER,
                                payload: { ...FIGURE_WITHOUT_PAPER.payload, paper: null }
                            }
                        ]
                    })
                );
            }
            if (url === "/api/v1/figures/f1/image") return imageResponse();
            if (url === "/api/v1/figures/f1") {
                return mockResponse({
                    id: "f1",
                    paper_id: "p1",
                    label: "Figure 1",
                    caption: "Transformer architecture",
                    ocr_text: "Encoder Decoder",
                    page: 2,
                    bbox: [0, 0, 10, 10],
                    order: 0,
                    image_url: "/api/v1/figures/f1/image"
                });
            }
            return mockResponse({}, { status: 404 });
        });
        const wrapper = await mountWithPlugins(SearchPage, { router: createTestRouter("/?q=attention") });
        await vi.waitFor(() => expect(wrapper.text()).toContain("Figure 1"));
        const figureButton = wrapper.findAll('[data-hit-type="figure"] button').find(button => button.text().includes("Figure 1"));
        expect(figureButton).toBeDefined();
        await figureButton!.trigger("click");
        await flushPromises();
        expect(document.body.textContent).toContain("Transformer architecture");
    });

    it("links standalone note hits to the global note query", async () => {
        createSearchFetch(() =>
            mockResponse(
                searchResponse({
                    total: 1,
                    hits: [
                        {
                            ...NOTE_HIT,
                            payload: { ...NOTE_HIT.payload, paper: null }
                        }
                    ]
                })
            )
        );
        const wrapper = await mountWithPlugins(SearchPage, { router: createTestRouter("/?q=attention") });
        await vi.waitFor(() => expect(wrapper.text()).toContain("Attention note"));
        expect(wrapper.findAll("a").some(link => link.attributes("href") === "/?note=n1")).toBe(true);
    });
});
