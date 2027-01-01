import { afterEach, describe, expect, it, vi } from "vitest";
import { flushPromises } from "@vue/test-utils";
import PaperDetailPage from "@/pages/PaperDetailPage.vue";
import { useNotifications } from "@/composables/useNotifications";
import { useIngestJobs } from "@/features/ingest/useIngestJobs";
import TargetedIngestDialog from "@/features/ingest/components/TargetedIngestDialog.vue";
import { errorEnvelope, mockResponse, stubFetch } from "../../helpers/fetch";
import {
    CATEGORIES,
    CITATION_ITEM,
    citationList,
    FIGURE,
    makeJob,
    makePaper,
    makeSection,
    NOTE,
    noteList,
    OUTLINE,
    PAPER,
    relatedList,
    SECTION
} from "../../helpers/fixtures";
import type { CitationItem, Paper } from "@/api/types";
import { createTestRouter, mountWithPlugins } from "../../helpers/mount";

afterEach(() => {
    vi.useRealTimers();
});

type Handler = (url: URL, init?: RequestInit) => Response | Promise<Response>;

function parseUrl(raw: string): URL {
    return new URL(raw, "http://localhost");
}

function imageResponse() {
    return mockResponse(undefined, { contentType: "image/png", blob: new Blob(["image"], { type: "image/png" }) });
}

function createPaperFetch(overrides: Record<string, Handler> = {}) {
    return stubFetch((rawUrl, init = {}) => {
        const url = parseUrl(rawUrl);
        const method = (init.method ?? "GET").toUpperCase();
        const key = `${method} ${url.pathname}`;
        if (overrides[key]) return overrides[key](url, init);
        switch (key) {
            case "GET /api/v1/papers/p1":
                return mockResponse(PAPER);
            case "GET /api/v1/categories":
                return mockResponse(CATEGORIES);
            case "GET /api/v1/papers/p1/outline":
                return mockResponse(OUTLINE);
            case "GET /api/v1/sections/s1":
                return mockResponse(SECTION);
            case "GET /api/v1/sections/s2":
                return mockResponse(
                    makeSection({
                        id: "s2",
                        title: "Methods",
                        kind: "methods",
                        order: 1,
                        text: "Methods paragraph.",
                        chunks: [{ id: "ch-m1", order: 0, text: "Methods paragraph.", token_count: 2, char_start: 0, char_end: 18 }]
                    })
                );
            case "GET /api/v1/figures/f1":
                return mockResponse(FIGURE);
            case "GET /api/v1/figures/f1/image":
                return imageResponse();
            case "GET /api/v1/notes": {
                const limit = Number(url.searchParams.get("limit") ?? "5");
                return mockResponse(noteList({ limit, offset: Number(url.searchParams.get("offset") ?? "0") }));
            }
            case "GET /api/v1/papers/p1/references":
                return mockResponse(
                    citationList({ limit: Number(url.searchParams.get("limit") ?? "20"), offset: Number(url.searchParams.get("offset") ?? "0") })
                );
            case "GET /api/v1/papers/p1/citations":
                return mockResponse(
                    citationList({
                        items: [{ ...CITATION_ITEM, paper_id: "p4", title: "Citing Paper" }],
                        limit: Number(url.searchParams.get("limit") ?? "20"),
                        offset: Number(url.searchParams.get("offset") ?? "0"),
                        total: 1
                    })
                );
            case "GET /api/v1/papers/p1/related":
                return mockResponse(relatedList());
            case "PUT /api/v1/papers/p1/rating":
                return mockResponse({ relevance: 4, created_at: "2026-01-01T00:00:00Z" });
            case "HEAD /api/v1/papers/p1/pdf":
                return mockResponse(undefined, { status: 200, contentType: "application/pdf" });
            default:
                return errorEnvelope(404, "not_found", "Not found");
        }
    });
}

async function mountPaper(path = "/papers/p1", extraStubs = true) {
    const router = createTestRouter(path);
    return mountWithPlugins(PaperDetailPage, {
        router,
        props: { id: "p1" },
        stubs: extraStubs ? { teleport: true } : undefined
    });
}

describe("PaperDetailPage header and errors", () => {
    it("renders metadata, abstract, identifiers, status and category chips", async () => {
        createPaperFetch();
        const wrapper = await mountPaper();
        await vi.waitFor(() => expect(wrapper.text()).toContain("Attention Is All You Need"));
        expect(wrapper.text()).toContain("The Transformer architecture.");
        expect(wrapper.text()).toContain("NeurIPS · 2017");
        expect(wrapper.text()).toContain("10.1000/xyz");
        expect(wrapper.text()).toContain("1706.03762");
        expect(wrapper.text()).toContain("W123");
        expect(wrapper.find('[data-testid="paper-status"]').text()).toContain("ready");
        await vi.waitFor(() => expect(wrapper.find('[data-testid="category-chips"]').text()).toContain("Machine Learning"));
        expect(wrapper.find('[data-testid="paper-authors"]').exists()).toBe(false);
    });

    it("renders optional authors when the API provides them", async () => {
        const withAuthors: Paper = {
            ...PAPER,
            authors: [
                { id: "a1", name: "Ashish Vaswani", orcid: null, openalex_id: null },
                { id: "a2", name: "Noam Shazeer", orcid: null, openalex_id: null }
            ]
        };
        createPaperFetch({ "GET /api/v1/papers/p1": () => mockResponse(withAuthors) });
        const wrapper = await mountPaper();
        await vi.waitFor(() => expect(wrapper.text()).toContain("Ashish Vaswani, Noam Shazeer"));
    });

    it("renders a readable not-found state without loading secondary endpoints", async () => {
        const fetchMock = createPaperFetch({
            "GET /api/v1/papers/p1": () => errorEnvelope(404, "not_found", "Paper not found", { id: "p1" })
        });
        const wrapper = await mountPaper();
        await vi.waitFor(() => expect(wrapper.text()).toContain("Paper not found"));
        expect(wrapper.text()).toContain("p1");
        const paths = fetchMock.mock.calls.map(([url]) => parseUrl(String(url)).pathname);
        expect(paths.some(path => path.endsWith("/outline"))).toBe(false);
        expect(paths.some(path => path.endsWith("/notes"))).toBe(false);
        expect(wrapper.find('[data-testid="paper-not-found"] a, [data-testid="paper-not-found"] button').exists()).toBe(true);
    });

    it("shows a retryable error for failed paper loads", async () => {
        let attempts = 0;
        createPaperFetch({
            "GET /api/v1/papers/p1": () => {
                attempts += 1;
                if (attempts === 1) return errorEnvelope(500, "blob_corrupt", "Stored content failed its integrity check");
                return mockResponse(PAPER);
            }
        });
        const wrapper = await mountPaper();
        await vi.waitFor(() => expect(wrapper.text()).toContain("Stored content failed its integrity check"));
        const retry = wrapper.findAll("button").find(button => button.text().trim() === "Retry");
        await retry!.trigger("click");
        await vi.waitFor(() => expect(wrapper.text()).toContain("Attention Is All You Need"));
        expect(attempts).toBe(2);
    });
});

describe("PaperDetailPage mutations and PDF", () => {
    it("sets a rating via PUT and updates the displayed value", async () => {
        const fetchMock = createPaperFetch();
        const wrapper = await mountPaper();
        await vi.waitFor(() => expect(wrapper.find('[data-testid="rate-4"]').exists()).toBe(true));
        await wrapper.find('[data-testid="rate-4"]').trigger("click");
        await vi.waitFor(() => expect(wrapper.text()).toContain("Rating: 4/5"));
        const call = fetchMock.mock.calls.find(([, init]) => init?.method === "PUT");
        expect(call?.[0]).toBe("/api/v1/papers/p1/rating");
        expect(call?.[1]?.body).toBe(JSON.stringify({ relevance: 4 }));
    });

    it("surfaces rating errors and keeps the previous value", async () => {
        createPaperFetch({
            "PUT /api/v1/papers/p1/rating": () => errorEnvelope(422, "validation_error", "Relevance must be between 1 and 5")
        });
        const wrapper = await mountPaper();
        await vi.waitFor(() => expect(wrapper.find('[data-testid="rate-5"]').exists()).toBe(true));
        await wrapper.find('[data-testid="rate-5"]').trigger("click");
        await vi.waitFor(() => expect(useNotifications().state.current?.text).toBe("Relevance must be between 1 and 5"));
        expect(wrapper.text()).toContain("Not rated");
        expect(useNotifications().state.current?.color).toBe("error");
    });

    it("sends only changed fields and explicit null restores when saving metadata", async () => {
        const manualPaper: Paper = { ...PAPER, manual_fields: ["venue", "year"] };
        let patchBody: unknown;
        createPaperFetch({
            "GET /api/v1/papers/p1": () => mockResponse(manualPaper),
            "PATCH /api/v1/papers/p1": (_url, init) => {
                patchBody = JSON.parse(String(init?.body));
                return mockResponse({ ...manualPaper, title: "Updated Title", venue: "Automatic venue", manual_fields: ["year"] });
            }
        });
        const wrapper = await mountPaper();
        await vi.waitFor(() => expect(wrapper.find('[data-testid="edit-metadata"]').exists()).toBe(true));
        await wrapper.find('[data-testid="edit-metadata"]').trigger("click");
        await vi.waitFor(() => expect(wrapper.text()).toContain("Edit metadata"));
        expect(wrapper.text()).toContain("Manual");

        const titleInput = wrapper.find('[data-testid="metadata-title"] input');
        await titleInput.setValue("Updated Title");
        await wrapper.find('[data-testid="restore-venue"]').trigger("click");
        await wrapper.find('[data-testid="metadata-save"]').trigger("click");

        await vi.waitFor(() => expect(wrapper.text()).toContain("Updated Title"));
        expect(patchBody).toEqual({ title: "Updated Title", venue: null });
    });

    it("keeps the metadata dialog open and shows mapped validation errors", async () => {
        createPaperFetch({
            "PATCH /api/v1/papers/p1": () =>
                errorEnvelope(422, "validation_error", "Request validation failed", {
                    errors: [{ loc: ["body", "title"], msg: "String should have at least 1 character" }]
                })
        });
        const wrapper = await mountPaper();
        await vi.waitFor(() => expect(wrapper.find('[data-testid="edit-metadata"]').exists()).toBe(true));
        await wrapper.find('[data-testid="edit-metadata"]').trigger("click");
        await vi.waitFor(() => expect(wrapper.find('[data-testid="metadata-title"] input').exists()).toBe(true));
        await wrapper.find('[data-testid="metadata-title"] input').setValue("Changed Title");
        await wrapper.find('[data-testid="metadata-save"]').trigger("click");
        await vi.waitFor(() => expect(wrapper.text()).toContain("Request validation failed"));
        expect(wrapper.text()).toContain("String should have at least 1 character");
        expect(wrapper.find('[data-testid="metadata-save"]').exists()).toBe(true);
    });

    it("renders the PDF link only after a successful HEAD and never renders blob keys", async () => {
        const fetchMock = createPaperFetch();
        const wrapper = await mountPaper();
        await vi.waitFor(() => expect(wrapper.text()).toContain("Open PDF"));
        const link = wrapper.findAll("a").find(anchor => anchor.text().includes("Open PDF"));
        expect(link?.attributes("href")).toBe("/api/v1/papers/p1/pdf");
        expect(link?.attributes("target")).toBe("_blank");
        expect(link?.attributes("rel")).toContain("noopener");
        expect(fetchMock.mock.calls.some(([url, init]) => String(url) === "/api/v1/papers/p1/pdf" && init?.method === "HEAD")).toBe(true);
        expect(wrapper.text()).not.toContain("pdf_blob");
    });

    it("disables PDF access when has_pdf is false", async () => {
        const fetchMock = createPaperFetch({
            "GET /api/v1/papers/p1": () => mockResponse({ ...PAPER, has_pdf: false })
        });
        const wrapper = await mountPaper();
        await vi.waitFor(() => expect(wrapper.text()).toContain("No PDF available"));
        expect(fetchMock.mock.calls.some(([, init]) => init?.method === "HEAD")).toBe(false);
        const button = wrapper.findAll("button").find(candidate => candidate.text().includes("No PDF available"));
        expect(button?.attributes("disabled")).toBeDefined();
    });

    it("shows PDF HEAD blob errors with a retry path", async () => {
        let attempts = 0;
        createPaperFetch({
            "HEAD /api/v1/papers/p1/pdf": () => {
                attempts += 1;
                if (attempts === 1) return errorEnvelope(502, "blob_store_error", "Blob storage read failed");
                return mockResponse(undefined, { status: 200, contentType: "application/pdf" });
            }
        });
        const wrapper = await mountPaper();
        await vi.waitFor(() => expect(wrapper.text()).toContain("Blob storage read failed"));
        const retry = wrapper.findAll("button").find(button => button.text().trim() === "Retry");
        await retry!.trigger("click");
        await vi.waitFor(() => expect(wrapper.text()).toContain("Open PDF"));
        expect(attempts).toBe(2);
    });
});

describe("PaperDetailPage reader", () => {
    it("loads outline and default section text, switches sections and renders plain text", async () => {
        createPaperFetch({
            "GET /api/v1/sections/s1": () =>
                mockResponse(
                    makeSection({
                        text: "<b>raw markup</b>\n\nSecond paragraph.",
                        chunks: [{ id: "ch1", order: 0, text: "<b>raw markup</b>", token_count: 2, char_start: 0, char_end: 17 }]
                    })
                ),
            "GET /api/v1/sections/s2": () =>
                mockResponse(
                    makeSection({
                        id: "s2",
                        title: "Methods",
                        kind: "methods",
                        order: 1,
                        text: "Methods paragraph.",
                        chunks: [{ id: "ch-m1", order: 0, text: "Methods paragraph.", token_count: 2, char_start: 0, char_end: 18 }]
                    })
                )
        });
        const router = createTestRouter("/papers/p1");
        const wrapper = await mountWithPlugins(PaperDetailPage, { router, props: { id: "p1" }, stubs: { teleport: true } });
        await vi.waitFor(() => expect(wrapper.text()).toContain("Introduction"));
        await vi.waitFor(() => expect(wrapper.text()).toContain("<b>raw markup</b>"));
        expect(wrapper.find('[data-testid="section-content"] b').exists()).toBe(false);
        expect(wrapper.text()).toContain("Second paragraph.");

        await wrapper.find('[data-testid="outline-section-s2"]').trigger("click");
        await vi.waitFor(() => expect(router.currentRoute.value.query.section).toBe("s2"));
        await vi.waitFor(() => expect(wrapper.text()).toContain("Methods paragraph."));
    });

    it("switches to the chunks view and resets to text when another section is selected", async () => {
        createPaperFetch();
        const router = createTestRouter("/papers/p1");
        const wrapper = await mountWithPlugins(PaperDetailPage, { router, props: { id: "p1" }, stubs: { teleport: true } });
        await vi.waitFor(() => expect(wrapper.find('[data-testid="section-view-toggle"]').exists()).toBe(true));

        await wrapper.find('[data-testid="section-view-chunks"]').trigger("click");
        await vi.waitFor(() => expect(wrapper.findAll('[data-testid="chunk-card"]')).toHaveLength(2));
        expect(wrapper.find('[data-testid="section-text"]').exists()).toBe(false);

        await wrapper.find('[data-testid="outline-section-s2"]').trigger("click");
        await vi.waitFor(() => expect(wrapper.text()).toContain("Methods paragraph."));
        expect(wrapper.find('[data-testid="section-text"]').exists()).toBe(true);
        expect(wrapper.find('[data-testid="section-chunks"]').exists()).toBe(false);
    });

    it("shows section errors with a retry path", async () => {
        let sectionAttempts = 0;
        createPaperFetch({
            "GET /api/v1/sections/s1": () => {
                sectionAttempts += 1;
                if (sectionAttempts === 1) return errorEnvelope(404, "not_found", "Section not found");
                return mockResponse(SECTION);
            }
        });
        const wrapper = await mountPaper();
        await vi.waitFor(() => expect(wrapper.text()).toContain("Section not found"));
        const retry = wrapper.findAll("button").find(button => button.text().trim() === "Retry");
        await retry!.trigger("click");
        await vi.waitFor(() => expect(wrapper.text()).toContain("Transformers changed natural language processing."));
        expect(sectionAttempts).toBe(2);
    });

    it("renders ordered figure anchors and opens/closes the figure dialog from the URL", async () => {
        const fetchMock = createPaperFetch();
        const router = createTestRouter("/papers/p1");
        const wrapper = await mountWithPlugins(PaperDetailPage, { router, props: { id: "p1" }, stubs: { teleport: true } });
        await vi.waitFor(() => expect(wrapper.find('[data-testid="figure-anchor-f1"]').exists()).toBe(true));
        expect(wrapper.text()).toContain("Transformer architecture");
        await vi.waitFor(() => expect(wrapper.find('[data-testid="figure-anchor-f1"] img').exists()).toBe(true));

        await wrapper.find('[data-testid="figure-anchor-f1"]').trigger("click");
        await vi.waitFor(() => expect(router.currentRoute.value.query.figure).toBe("f1"));
        await vi.waitFor(() => expect(fetchMock.mock.calls.some(([url]) => url === "/api/v1/figures/f1")).toBe(true));
        await vi.waitFor(() => expect(wrapper.text()).toContain("Encoder Decoder"));
        const closeButton = wrapper.findAll("button").find(button => button.text().trim() === "Close");
        await closeButton!.trigger("click");
        await vi.waitFor(() => expect(router.currentRoute.value.query.figure).toBeUndefined());
    });
});

describe("PaperDetailPage targeted ingestion", () => {
    it("ingests a stub from its detail page, shows progress and renders the upgraded content in place", async () => {
        vi.useFakeTimers();
        vi.setSystemTime(new Date("2026-01-01T00:00:00.000Z"));
        const stub = makePaper({
            id: "p1",
            title: "Attention Stub",
            abstract: null,
            status: "stub",
            source: null,
            has_pdf: false,
            doi: "10.1000/xyz",
            arxiv_id: null,
            openalex_id: null,
            category_ids: ["c1"],
            rating: 4
        });
        const ready = makePaper({
            id: "p1",
            title: "Attention Is All You Need",
            abstract: "The Transformer architecture.",
            status: "ready",
            source: "identifier",
            has_pdf: true,
            doi: "10.1000/xyz",
            arxiv_id: null,
            openalex_id: null,
            category_ids: ["c1"],
            rating: 4
        });
        let currentPaper = stub;
        let currentJob = makeJob({ id: "j1", paper_id: "p1", state: "queued", stage: "resolve" });
        const fetchMock = createPaperFetch({
            "GET /api/v1/papers/p1": () => mockResponse(currentPaper),
            "GET /api/v1/papers/p1/outline": () => mockResponse(currentPaper.status === "ready" ? OUTLINE : { ...OUTLINE, sections: [], figures: [] }),
            "GET /api/v1/sections/s1": () => mockResponse(SECTION),
            "GET /api/v1/jobs/j1": () => mockResponse(currentJob),
            "POST /api/v1/papers/p1/ingest": () => {
                currentPaper = { ...stub, status: "queued" };
                return mockResponse({ paper_id: "p1", job_id: "j1", status: "queued" }, { status: 202 });
            }
        });
        const router = createTestRouter("/papers/p1");
        const wrapper = await mountWithPlugins(PaperDetailPage, { router, props: { id: "p1" }, stubs: { teleport: true } });
        await vi.advanceTimersByTimeAsync(0);
        await flushPromises();
        expect(wrapper.find('[data-testid="ingest-paper-action"]').exists()).toBe(true);
        expect(wrapper.find('[data-testid="ingest-paper-action"]').text()).toContain("Ingest this paper");
        expect(wrapper.find('[data-testid="paper-ingest-progress"]').exists()).toBe(false);

        await wrapper.find('[data-testid="ingest-paper-action"]').trigger("click");
        await flushPromises();
        expect(wrapper.find('[data-testid="targeted-ingest-dialog"]').exists()).toBe(true);
        expect(wrapper.find('[data-field="identifier"] input').element).toHaveProperty("value", "10.1000/xyz");
        expect(fetchMock.mock.calls.some(([url, init]) => url === "/api/v1/papers/p1/ingest" && init?.method === "POST")).toBe(false);

        await wrapper.find('[data-testid="targeted-ingest-dialog"] form').trigger("submit");
        await flushPromises();
        await vi.advanceTimersByTimeAsync(0);
        await flushPromises();
        await vi.advanceTimersByTimeAsync(400);
        await flushPromises();
        expect(fetchMock.mock.calls.some(([url, init]) => url === "/api/v1/papers/p1/ingest" && init?.method === "POST")).toBe(true);
        expect(wrapper.findComponent(TargetedIngestDialog).props("modelValue")).toBe(false);
        expect(useIngestJobs().jobIdForPaper("p1")).toBe("j1");
        expect(wrapper.find('[data-testid="paper-ingest-progress"]').exists()).toBe(true);
        expect(wrapper.find('[data-testid="paper-ingest-progress"]').text()).toContain("queued");
        expect(router.currentRoute.value.fullPath).toBe("/papers/p1");

        currentPaper = { ...stub, status: "parsing" };
        currentJob = makeJob({ id: "j1", paper_id: "p1", state: "running", stage: "parse", attempt_count: 1 });
        await vi.advanceTimersByTimeAsync(2000);
        await flushPromises();
        expect(wrapper.find('[data-testid="paper-ingest-progress"]').text()).toContain("parsing");
        expect(wrapper.find("[data-job-card]").text()).toContain("parse");

        currentPaper = ready;
        currentJob = makeJob({ id: "j1", paper_id: "p1", state: "succeeded", stage: "finalize" });
        await vi.advanceTimersByTimeAsync(2000);
        await flushPromises();
        await vi.advanceTimersByTimeAsync(0);
        await flushPromises();
        expect(wrapper.text()).toContain("The Transformer architecture.");
        expect(wrapper.find('[data-testid="paper-status"]').text()).toContain("ready");
        expect(wrapper.find('[data-testid="paper-ingest-progress"]').exists()).toBe(false);
        expect(wrapper.find('[data-testid="paper-identifiers"]').text()).toContain("10.1000/xyz");
        expect(wrapper.find('[data-testid="category-chips"]').text()).toContain("Machine Learning");
        expect(wrapper.text()).toContain("Rating: 4/5");
        expect(router.currentRoute.value.fullPath).toBe("/papers/p1");
        expect(useIngestJobs().jobIdForPaper("p1")).toBe("j1");
        wrapper.unmount();
    });

    it("shows Change source and the last failure for a failed paper", async () => {
        const failed = makePaper({
            id: "p1",
            title: "Failed Stub",
            status: "failed",
            source: null,
            has_pdf: false,
            doi: null,
            arxiv_id: "2101.00001",
            openalex_id: null,
            ingest_error: "Source download failed: 404"
        });
        createPaperFetch({
            "GET /api/v1/papers/p1": () => mockResponse(failed),
            "GET /api/v1/papers/p1/outline": () => mockResponse({ ...OUTLINE, sections: [], figures: [] })
        });
        const wrapper = await mountPaper();
        await vi.waitFor(() => expect(wrapper.find('[data-testid="ingest-paper-action"]').exists()).toBe(true));
        expect(wrapper.find('[data-testid="ingest-paper-action"]').text()).toContain("Change source");
        expect(wrapper.text()).toContain("Ingestion error: Source download failed: 404");

        await wrapper.find('[data-testid="ingest-paper-action"]').trigger("click");
        await flushPromises();
        expect(wrapper.find('[data-testid="targeted-ingest-dialog"]').exists()).toBe(true);
        expect(wrapper.find('[data-testid="target-last-failure"]').text()).toContain("Source download failed: 404");
        expect(wrapper.find('[data-field="identifier"] input').element).toHaveProperty("value", "2101.00001");
    });

    it("does not offer the ingest action on a ready paper", async () => {
        createPaperFetch();
        const wrapper = await mountPaper();
        await vi.waitFor(() => expect(wrapper.text()).toContain("Attention Is All You Need"));
        expect(wrapper.find('[data-testid="ingest-paper-action"]').exists()).toBe(false);
    });
});

describe("PaperDetailPage tabs", () => {
    it("loads references and citations with provenance, links and pagination", async () => {
        const fetchMock = createPaperFetch({
            "GET /api/v1/papers/p1/references": url =>
                mockResponse(
                    citationList({
                        limit: 20,
                        offset: Number(url.searchParams.get("offset") ?? "0"),
                        total: 25
                    })
                ),
            "GET /api/v1/papers/p1/citations": () =>
                mockResponse(citationList({ items: [{ ...CITATION_ITEM, paper_id: "p4", title: "Citing Paper", source: "manual" }], total: 1 }))
        });
        const router = createTestRouter("/papers/p1");
        const wrapper = await mountWithPlugins(PaperDetailPage, { router, props: { id: "p1" }, stubs: { teleport: true } });
        await vi.waitFor(() => expect(wrapper.find('[data-testid="tab-references"]').exists()).toBe(true));
        expect(fetchMock.mock.calls.some(([url]) => String(url).includes("/references"))).toBe(false);

        await wrapper.find('[data-testid="tab-references"]').trigger("click");
        await vi.waitFor(() => expect(router.currentRoute.value.query.tab).toBe("references"));
        await vi.waitFor(() => expect(wrapper.text()).toContain("Cited Paper"));
        expect(wrapper.text()).toContain("Manually Linked Paper");
        expect(wrapper.text()).toContain("parsed");
        expect(wrapper.text()).toContain("manual");
        expect(wrapper.text()).toContain("as shown in [12]");
        expect(wrapper.findAll("a").some(link => link.attributes("href") === "/papers/p2")).toBe(true);
        expect(wrapper.text()).toContain("1–20 of 25");

        const nextButton = wrapper.findAll("button").find(button => button.text().trim() === "Next");
        await nextButton!.trigger("click");
        await vi.waitFor(() => expect(fetchMock.mock.calls.some(([url]) => String(url).includes("/references?limit=20&offset=20"))).toBe(true));

        await wrapper.find('[data-testid="tab-citations"]').trigger("click");
        await vi.waitFor(() => expect(router.currentRoute.value.query.tab).toBe("citations"));
        await vi.waitFor(() => expect(wrapper.text()).toContain("Citing Paper"));
        expect(wrapper.findAll("a").some(link => link.attributes("href") === "/papers/p4")).toBe(true);
    });

    it("renders related papers with reasons", async () => {
        createPaperFetch({
            "GET /api/v1/papers/p1/related": () =>
                mockResponse(
                    relatedList({
                        items: [
                            {
                                id: "p9",
                                title: "Related Paper",
                                year: 2019,
                                venue: "ICLR",
                                score: 0.7,
                                reasons: [
                                    { type: "citation", description: "Shares citation", detail: "both cite p4" },
                                    { type: "category", description: "Same category", detail: null }
                                ]
                            }
                        ]
                    })
                )
        });
        const router = createTestRouter("/papers/p1?tab=related");
        const wrapper = await mountWithPlugins(PaperDetailPage, { router, props: { id: "p1" }, stubs: { teleport: true } });
        await vi.waitFor(() => expect(wrapper.text()).toContain("Related Paper"));
        expect(wrapper.text()).toContain("Shares citation");
        expect(wrapper.text()).toContain("both cite p4");
        expect(wrapper.text()).toContain("Same category");
        expect(wrapper.findAll("a").some(link => link.attributes("href") === "/papers/p9")).toBe(true);
    });

    it("shows the notes count badge and paginated notes preview", async () => {
        const fetchMock = createPaperFetch({
            "GET /api/v1/notes": url => {
                const limit = Number(url.searchParams.get("limit") ?? "5");
                return mockResponse(
                    noteList({
                        limit,
                        offset: Number(url.searchParams.get("offset") ?? "0"),
                        total: 3,
                        items: [{ ...NOTE, detached_from_type: "section", detached_from_label: "Old section" }]
                    })
                );
            }
        });
        const router = createTestRouter("/papers/p1");
        const wrapper = await mountWithPlugins(PaperDetailPage, { router, props: { id: "p1" }, stubs: { teleport: true } });
        await vi.waitFor(() => expect(wrapper.find('[data-testid="notes-count"]').text()).toBe("3"));
        const previewCall = fetchMock.mock.calls.find(([url]) => String(url).startsWith("/api/v1/notes"));
        expect(previewCall?.[0]).toContain("parent=paper%3Ap1");
        expect(previewCall?.[0]).toContain("limit=5");

        await wrapper.find('[data-testid="tab-notes"]').trigger("click");
        await vi.waitFor(() => expect(router.currentRoute.value.query.tab).toBe("notes"));
        await vi.waitFor(() => expect(wrapper.text()).toContain("Attention note"));
        expect(wrapper.text()).toContain("This is a long note body about attention and transformers.");
        expect(wrapper.text()).toContain("Detached from section: Old section");
        expect(fetchMock.mock.calls.some(([url]) => String(url).includes("limit=20") && String(url).includes("offset=0"))).toBe(true);
    });
});

function citationEntry(overrides: Partial<CitationItem> = {}): CitationItem {
    return { ...CITATION_ITEM, ...overrides };
}

describe("PaperDetailPage citation list ingestion", () => {
    it("ingests a References stub from a paginated page, tracks the job and refreshes the row when it finishes", async () => {
        vi.useFakeTimers();
        vi.setSystemTime(new Date("2026-01-01T00:00:00.000Z"));
        let targetStatus: Paper["status"] = "stub";
        let currentJob = makeJob({ id: "job-p3", paper_id: "p3", state: "queued", stage: "resolve" });
        const target = makePaper({
            id: "p3",
            title: "Stub Reference",
            venue: "ICML",
            year: 2019,
            abstract: null,
            status: "stub",
            source: null,
            has_pdf: false,
            doi: "10.1000/ref3",
            arxiv_id: null,
            openalex_id: null,
            ingest_error: null,
            category_ids: [],
            rating: null
        });
        const fetchMock = createPaperFetch({
            "GET /api/v1/papers/p3": () => mockResponse({ ...target, status: targetStatus }),
            "GET /api/v1/papers/p1/references": url => {
                const offset = Number(url.searchParams.get("offset") ?? "0");
                const items =
                    offset === 20
                        ? [
                              citationEntry({
                                  paper_id: "p3",
                                  title: targetStatus === "ready" ? "Stub Reference Upgraded" : "Stub Reference",
                                  venue: "ICML",
                                  year: 2019,
                                  status: targetStatus,
                                  doi: "10.1000/ref3"
                              })
                          ]
                        : [citationEntry()];
                return mockResponse(citationList({ items, limit: 20, offset, total: 40 }));
            },
            "POST /api/v1/papers/p3/ingest": () => {
                targetStatus = "queued";
                return mockResponse({ paper_id: "p3", job_id: "job-p3", status: "queued" }, { status: 202 });
            },
            "GET /api/v1/jobs/job-p3": () => mockResponse(currentJob)
        });
        const router = createTestRouter("/papers/p1");
        const wrapper = await mountWithPlugins(PaperDetailPage, { router, props: { id: "p1" }, stubs: { teleport: true } });
        await vi.advanceTimersByTimeAsync(0);
        await flushPromises();
        await wrapper.find('[data-testid="tab-references"]').trigger("click");
        await vi.advanceTimersByTimeAsync(0);
        await flushPromises();

        const nextButton = wrapper.findAll("button").find(button => button.text().trim() === "Next");
        await nextButton!.trigger("click");
        await vi.advanceTimersByTimeAsync(0);
        await flushPromises();

        const row = wrapper.find('[data-citation-paper-id="p3"]');
        expect(row.exists()).toBe(true);
        expect(row.find('[data-testid="citation-status"]').text()).toBe("stub");
        const action = row.find('[data-testid="citation-ingest-action"]');
        expect(action.text()).toContain("Ingest");
        expect(wrapper.text()).toContain("21–40 of 40");
        expect(fetchMock.mock.calls.some(([url, init]) => url === "/api/v1/papers/p3" && (init?.method ?? "GET") === "GET")).toBe(false);

        await action.trigger("click");
        await vi.advanceTimersByTimeAsync(0);
        await flushPromises();
        expect(fetchMock.mock.calls.some(([url, init]) => url === "/api/v1/papers/p3" && (init?.method ?? "GET") === "GET")).toBe(true);
        const dialog = wrapper.find('[data-testid="targeted-ingest-dialog"]');
        expect(dialog.exists()).toBe(true);
        expect(dialog.find('[data-testid="target-paper-summary"]').text()).toContain("Stub Reference");
        expect(dialog.find('[data-testid="target-paper-summary"]').text()).toContain("10.1000/ref3");
        expect(dialog.find('[data-field="identifier"] input').element).toHaveProperty("value", "10.1000/ref3");
        expect(fetchMock.mock.calls.some(([url, init]) => url === "/api/v1/papers/p3/ingest" && init?.method === "POST")).toBe(false);

        const callCountBeforeSubmit = fetchMock.mock.calls.length;
        await dialog.find("form").trigger("submit");
        await flushPromises();
        await vi.advanceTimersByTimeAsync(0);
        await flushPromises();

        const postCall = fetchMock.mock.calls.find(([url, init]) => url === "/api/v1/papers/p3/ingest" && init?.method === "POST");
        expect(postCall?.[1]?.body).toBe(JSON.stringify({ source: "identifier", value: "10.1000/ref3" }));
        expect(wrapper.find('[data-testid="targeted-ingest-dialog"]').exists()).toBe(false);
        expect(useIngestJobs().jobIdForPaper("p3")).toBe("job-p3");
        expect(router.currentRoute.value.query.tab).toBe("references");
        expect(wrapper.text()).toContain("21–40 of 40");
        const referencesAfterSubmit = fetchMock.mock.calls.slice(callCountBeforeSubmit).filter(([url]) => String(url).includes("/papers/p1/references"));
        expect(referencesAfterSubmit.length).toBeGreaterThan(0);
        expect(referencesAfterSubmit.every(([url]) => String(url).includes("offset=20"))).toBe(true);

        const refreshedRow = wrapper.find('[data-citation-paper-id="p3"]');
        expect(refreshedRow.find('[data-testid="citation-ingest-status"]').exists()).toBe(true);
        expect(refreshedRow.find('[data-testid="citation-ingest-progress-label"]').text()).toContain("Ingesting:");
        expect(refreshedRow.find('[data-testid="citation-ingest-action"]').exists()).toBe(false);

        currentJob = makeJob({ id: "job-p3", paper_id: "p3", state: "running", stage: "parse", attempt_count: 1 });
        await vi.advanceTimersByTimeAsync(2000);
        await flushPromises();
        expect(wrapper.find('[data-citation-paper-id="p3"] [data-testid="citation-ingest-progress-label"]').text()).toContain("running");

        targetStatus = "ready";
        currentJob = makeJob({ id: "job-p3", paper_id: "p3", state: "succeeded", stage: "finalize" });
        await vi.advanceTimersByTimeAsync(2000);
        await flushPromises();
        await vi.advanceTimersByTimeAsync(0);
        await flushPromises();

        const finishedRow = wrapper.find('[data-citation-paper-id="p3"]');
        expect(finishedRow.find('[data-testid="citation-status"]').text()).toBe("ready");
        expect(finishedRow.find('[data-testid="citation-ingest-progress-label"]').exists()).toBe(false);
        expect(finishedRow.find('[data-testid="citation-ingest-state"]').text()).toBe("succeeded");
        expect(finishedRow.find('[data-testid="citation-ingest-action"]').exists()).toBe(false);
        expect(router.currentRoute.value.query.tab).toBe("references");
        expect(wrapper.text()).toContain("21–40 of 40");
        const referencesAfterFinish = fetchMock.mock.calls.slice(callCountBeforeSubmit).filter(([url]) => String(url).includes("/papers/p1/references"));
        expect(referencesAfterFinish.length).toBeGreaterThan(referencesAfterSubmit.length);
        expect(referencesAfterFinish.every(([url]) => String(url).includes("offset=20"))).toBe(true);
        wrapper.unmount();
    });

    it("ingests a Citations stub from a paginated page, tracks the job and refreshes the row in place", async () => {
        vi.useFakeTimers();
        vi.setSystemTime(new Date("2026-01-01T00:00:00.000Z"));
        let targetStatus: Paper["status"] = "stub";
        let currentJob = makeJob({ id: "job-c7", paper_id: "c7", state: "queued", stage: "resolve" });
        const target = makePaper({
            id: "c7",
            title: "Citing Stub",
            venue: "ACL",
            year: 2020,
            abstract: null,
            status: "stub",
            source: null,
            has_pdf: false,
            doi: "10.1000/cit7",
            arxiv_id: null,
            openalex_id: null,
            ingest_error: null,
            category_ids: [],
            rating: null
        });
        const fetchMock = createPaperFetch({
            "GET /api/v1/papers/c7": () => mockResponse({ ...target, status: targetStatus }),
            "GET /api/v1/papers/p1/citations": url => {
                const offset = Number(url.searchParams.get("offset") ?? "0");
                const items =
                    offset === 20
                        ? [
                              citationEntry({
                                  paper_id: "c7",
                                  title: "Citing Stub",
                                  venue: "ACL",
                                  year: 2020,
                                  status: targetStatus,
                                  doi: "10.1000/cit7",
                                  source: "manual",
                                  context: "cites p1"
                              })
                          ]
                        : [citationEntry()];
                return mockResponse(citationList({ items, limit: 20, offset, total: 40 }));
            },
            "POST /api/v1/papers/c7/ingest": () => {
                targetStatus = "queued";
                return mockResponse({ paper_id: "c7", job_id: "job-c7", status: "queued" }, { status: 202 });
            },
            "GET /api/v1/jobs/job-c7": () => mockResponse(currentJob)
        });
        const router = createTestRouter("/papers/p1?tab=citations");
        const wrapper = await mountWithPlugins(PaperDetailPage, { router, props: { id: "p1" }, stubs: { teleport: true } });
        await vi.advanceTimersByTimeAsync(0);
        await flushPromises();

        const nextButton = wrapper.findAll("button").find(button => button.text().trim() === "Next");
        await nextButton!.trigger("click");
        await vi.advanceTimersByTimeAsync(0);
        await flushPromises();

        const row = wrapper.find('[data-citation-paper-id="c7"]');
        expect(row.exists()).toBe(true);
        expect(row.find('[data-testid="citation-status"]').text()).toBe("stub");
        expect(row.find('[data-testid="citation-source"]').text()).toBe("manual");
        expect(row.find("a").attributes("href")).toBe("/papers/c7");
        expect(row.find('[data-testid="citation-ingest-action"]').text()).toContain("Ingest");
        expect(wrapper.text()).toContain("21–40 of 40");

        await row.find('[data-testid="citation-ingest-action"]').trigger("click");
        await vi.advanceTimersByTimeAsync(0);
        await flushPromises();
        const dialog = wrapper.find('[data-testid="targeted-ingest-dialog"]');
        expect(dialog.exists()).toBe(true);
        expect(dialog.find('[data-testid="target-paper-summary"]').text()).toContain("Citing Stub");
        expect(dialog.find('[data-field="identifier"] input').element).toHaveProperty("value", "10.1000/cit7");

        const callCountBeforeSubmit = fetchMock.mock.calls.length;
        await dialog.find("form").trigger("submit");
        await flushPromises();
        await vi.advanceTimersByTimeAsync(0);
        await flushPromises();

        const postCall = fetchMock.mock.calls.find(([url, init]) => url === "/api/v1/papers/c7/ingest" && init?.method === "POST");
        expect(postCall?.[1]?.body).toBe(JSON.stringify({ source: "identifier", value: "10.1000/cit7" }));
        expect(wrapper.find('[data-testid="targeted-ingest-dialog"]').exists()).toBe(false);
        expect(useIngestJobs().jobIdForPaper("c7")).toBe("job-c7");
        expect(router.currentRoute.value.query.tab).toBe("citations");
        expect(wrapper.text()).toContain("21–40 of 40");
        const citationsAfterSubmit = fetchMock.mock.calls.slice(callCountBeforeSubmit).filter(([url]) => String(url).includes("/papers/p1/citations"));
        expect(citationsAfterSubmit.length).toBeGreaterThan(0);
        expect(citationsAfterSubmit.every(([url]) => String(url).includes("offset=20"))).toBe(true);

        const refreshedRow = wrapper.find('[data-citation-paper-id="c7"]');
        expect(refreshedRow.find("a").attributes("href")).toBe("/papers/c7");
        expect(refreshedRow.find('[data-testid="citation-source"]').text()).toBe("manual");
        expect(refreshedRow.find('[data-testid="citation-ingest-progress-label"]').text()).toContain("Ingesting:");
        expect(refreshedRow.find('[data-testid="citation-ingest-action"]').exists()).toBe(false);

        currentJob = makeJob({ id: "job-c7", paper_id: "c7", state: "running", stage: "fetch", attempt_count: 1 });
        await vi.advanceTimersByTimeAsync(2000);
        await flushPromises();
        expect(wrapper.find('[data-citation-paper-id="c7"] [data-testid="citation-ingest-progress-label"]').text()).toContain("running");

        targetStatus = "ready";
        currentJob = makeJob({ id: "job-c7", paper_id: "c7", state: "succeeded", stage: "finalize" });
        await vi.advanceTimersByTimeAsync(2000);
        await flushPromises();
        await vi.advanceTimersByTimeAsync(0);
        await flushPromises();

        const finishedRow = wrapper.find('[data-citation-paper-id="c7"]');
        expect(finishedRow.find('[data-testid="citation-status"]').text()).toBe("ready");
        expect(finishedRow.find('[data-testid="citation-ingest-state"]').text()).toBe("succeeded");
        expect(finishedRow.find('[data-testid="citation-ingest-action"]').exists()).toBe(false);
        expect(router.currentRoute.value.query.tab).toBe("citations");
        expect(wrapper.text()).toContain("21–40 of 40");
        const citationsAfterFinish = fetchMock.mock.calls.slice(callCountBeforeSubmit).filter(([url]) => String(url).includes("/papers/p1/citations"));
        expect(citationsAfterFinish.length).toBeGreaterThan(citationsAfterSubmit.length);
        expect(citationsAfterFinish.every(([url]) => String(url).includes("offset=20"))).toBe(true);
        wrapper.unmount();
    });

    it("offers Change source on failed Citations rows and loads the full target paper details", async () => {
        const failed = makePaper({
            id: "p5",
            title: "Failed Citing Paper",
            status: "failed",
            source: null,
            has_pdf: false,
            doi: null,
            arxiv_id: "2101.00002",
            openalex_id: null,
            ingest_error: "Source download failed: 404"
        });
        createPaperFetch({
            "GET /api/v1/papers/p5": () => mockResponse(failed),
            "GET /api/v1/papers/p1/citations": () =>
                mockResponse(citationList({ items: [citationEntry({ paper_id: "p5", title: "Failed Citing Paper", status: "failed" })], total: 1 }))
        });
        const router = createTestRouter("/papers/p1?tab=citations");
        const wrapper = await mountWithPlugins(PaperDetailPage, { router, props: { id: "p1" }, stubs: { teleport: true } });
        await vi.waitFor(() => expect(wrapper.find('[data-citation-paper-id="p5"]').exists()).toBe(true));
        const row = wrapper.find('[data-citation-paper-id="p5"]');
        expect(row.find('[data-testid="citation-status"]').text()).toBe("failed");
        const action = row.find('[data-testid="citation-ingest-action"]');
        expect(action.text()).toContain("Change source");

        await action.trigger("click");
        await vi.waitFor(() => expect(wrapper.find('[data-testid="targeted-ingest-dialog"]').exists()).toBe(true));
        const dialog = wrapper.find('[data-testid="targeted-ingest-dialog"]');
        expect(dialog.find(".v-card-title").text()).toBe("Change source");
        expect(dialog.find('[data-testid="target-last-failure"]').text()).toContain("Source download failed: 404");
        expect(dialog.find('[data-field="identifier"] input').element).toHaveProperty("value", "2101.00002");
        expect(router.currentRoute.value.query.tab).toBe("citations");
    });

    it("loads target details before opening the dialog and retries after a detail load error", async () => {
        const target = makePaper({
            id: "p6",
            title: "Stub With Detail Error",
            status: "stub",
            source: null,
            has_pdf: false,
            doi: "10.1000/p6",
            arxiv_id: null,
            openalex_id: null,
            ingest_error: null
        });
        let resolveFirst!: (response: Response) => void;
        let attempts = 0;
        createPaperFetch({
            "GET /api/v1/papers/p6": () => {
                attempts += 1;
                if (attempts === 1) {
                    return new Promise<Response>(resolve => {
                        resolveFirst = resolve;
                    });
                }
                return mockResponse(target);
            },
            "GET /api/v1/papers/p1/references": () =>
                mockResponse(citationList({ items: [citationEntry({ paper_id: "p6", title: "Stub With Detail Error", status: "stub" })], total: 1 }))
        });
        const router = createTestRouter("/papers/p1?tab=references");
        const wrapper = await mountWithPlugins(PaperDetailPage, { router, props: { id: "p1" }, stubs: { teleport: true } });
        await vi.waitFor(() => expect(wrapper.find('[data-citation-paper-id="p6"]').exists()).toBe(true));
        await wrapper.find('[data-citation-paper-id="p6"] [data-testid="citation-ingest-action"]').trigger("click");
        await flushPromises();
        expect(wrapper.find('[data-testid="citation-target-dialog"]').exists()).toBe(true);
        expect(wrapper.find('[data-testid="citation-target-loading"]').exists()).toBe(true);
        expect(wrapper.find('[data-testid="targeted-ingest-dialog"]').exists()).toBe(false);

        resolveFirst(errorEnvelope(500, "internal_error", "Detail lookup failed"));
        await vi.waitFor(() => expect(wrapper.find('[data-testid="citation-target-error"]').exists()).toBe(true));
        expect(wrapper.find('[data-testid="citation-target-error"]').text()).toContain("Detail lookup failed");
        expect(wrapper.find('[data-testid="targeted-ingest-dialog"]').exists()).toBe(false);
        expect(router.currentRoute.value.query.tab).toBe("references");

        await wrapper.find('[data-testid="citation-target-retry"]').trigger("click");
        await vi.waitFor(() => expect(wrapper.find('[data-testid="targeted-ingest-dialog"]').exists()).toBe(true));
        expect(wrapper.find('[data-testid="target-paper-summary"]').text()).toContain("Stub With Detail Error");
        expect(wrapper.find('[data-field="identifier"] input').element).toHaveProperty("value", "10.1000/p6");
        expect(attempts).toBe(2);
    });

    it("reports an identity mismatch from a Citations row and leaves the stub action in place", async () => {
        const target = makePaper({
            id: "p4",
            title: "Citing Stub",
            status: "stub",
            source: null,
            has_pdf: false,
            doi: "10.1000/citing",
            arxiv_id: null,
            openalex_id: null,
            ingest_error: null
        });
        createPaperFetch({
            "GET /api/v1/papers/p4": () => mockResponse(target),
            "GET /api/v1/papers/p1/citations": () =>
                mockResponse(
                    citationList({ items: [citationEntry({ paper_id: "p4", title: "Citing Stub", status: "stub", doi: "10.1000/citing" })], total: 1 })
                ),
            "POST /api/v1/papers/p4/ingest": () =>
                errorEnvelope(409, "paper_conflict", "Identifiers contradict target paper p4: doi=10.1000/other", {
                    identifiers: { "doi=10.1000/other": "p4" },
                    paper_ids: ["p4"],
                    paper_id: "p4",
                    target_paper_id: "p4",
                    contradictions: { doi: { existing: "10.1000/citing", candidate: "10.1000/other" } }
                })
        });
        const router = createTestRouter("/papers/p1?tab=citations");
        const wrapper = await mountWithPlugins(PaperDetailPage, { router, props: { id: "p1" }, stubs: { teleport: true } });
        await vi.waitFor(() => expect(wrapper.find('[data-citation-paper-id="p4"]').exists()).toBe(true));
        await wrapper.find('[data-citation-paper-id="p4"] [data-testid="citation-ingest-action"]').trigger("click");
        await vi.waitFor(() => expect(wrapper.find('[data-testid="targeted-ingest-dialog"]').exists()).toBe(true));
        const dialog = wrapper.find('[data-testid="targeted-ingest-dialog"]');
        await dialog.find('[data-field="identifier"] input').setValue("10.1000/other");
        await dialog.find("form").trigger("submit");
        await vi.waitFor(() => expect(wrapper.find('[data-testid="target-identity-mismatch"]').exists()).toBe(true));
        expect(dialog.text()).toContain("Identity mismatch");
        expect(dialog.text()).toContain("left unchanged");
        expect(router.currentRoute.value.query.tab).toBe("citations");
        expect(wrapper.find('[data-citation-paper-id="p4"] [data-testid="citation-status"]').text()).toBe("stub");

        await dialog.find("[data-target-cancel]").trigger("click");
        await flushPromises();
        expect(wrapper.find('[data-testid="targeted-ingest-dialog"]').exists()).toBe(false);
        const row = wrapper.find('[data-citation-paper-id="p4"]');
        expect(row.find('[data-testid="citation-status"]').text()).toBe("stub");
        expect(row.find('[data-testid="citation-source"]').text()).toBe("parsed");
        expect(row.find("a").attributes("href")).toBe("/papers/p4");
        expect(row.find('[data-testid="citation-ingest-action"]').text()).toContain("Ingest");
        expect(router.currentRoute.value.query.tab).toBe("citations");
    });

    it("shows a terminal job failure in the row while keeping the stub actionable", async () => {
        const target = makePaper({
            id: "p2",
            title: "Stub With Failed Job",
            status: "stub",
            source: null,
            has_pdf: false,
            doi: "10.1000/worker",
            arxiv_id: null,
            openalex_id: null,
            ingest_error: null
        });
        createPaperFetch({
            "GET /api/v1/papers/p2": () => mockResponse(target),
            "GET /api/v1/papers/p1/references": () =>
                mockResponse(
                    citationList({ items: [citationEntry({ paper_id: "p2", title: "Stub With Failed Job", status: "stub", doi: "10.1000/worker" })], total: 1 })
                ),
            "POST /api/v1/papers/p2/ingest": () => mockResponse({ paper_id: "p2", job_id: "job-p2-failed", status: "queued" }, { status: 202 }),
            "GET /api/v1/jobs/job-p2-failed": () =>
                mockResponse(
                    makeJob({
                        id: "job-p2-failed",
                        paper_id: "p2",
                        state: "failed",
                        stage: "resolve",
                        last_error: "Identifiers contradict target paper p2: doi=10.1000/other"
                    })
                )
        });
        const router = createTestRouter("/papers/p1?tab=references");
        const wrapper = await mountWithPlugins(PaperDetailPage, { router, props: { id: "p1" }, stubs: { teleport: true } });
        await vi.waitFor(() => expect(wrapper.find('[data-citation-paper-id="p2"]').exists()).toBe(true));
        await wrapper.find('[data-citation-paper-id="p2"] [data-testid="citation-ingest-action"]').trigger("click");
        await vi.waitFor(() => expect(wrapper.find('[data-testid="targeted-ingest-dialog"]').exists()).toBe(true));
        await wrapper.find('[data-testid="targeted-ingest-dialog"] form').trigger("submit");
        await vi.waitFor(() => expect(wrapper.find('[data-citation-paper-id="p2"] [data-testid="citation-ingest-error"]').exists()).toBe(true));
        const row = wrapper.find('[data-citation-paper-id="p2"]');
        const error = row.find('[data-testid="citation-ingest-error"]');
        expect(error.text()).toContain("Identity mismatch");
        expect(error.text()).toContain("The paper was left unchanged.");
        expect(row.find('[data-testid="citation-status"]').text()).toBe("stub");
        expect(row.find('[data-testid="citation-ingest-action"]').text()).toContain("Ingest");
    });

    it("does not offer source changes for ready, active-status or actively-tracked rows in either list", async () => {
        useIngestJobs().track("r-tracked", "job-r", "stub");
        useIngestJobs().track("c-tracked", "job-c", "failed");
        createPaperFetch({
            "GET /api/v1/papers/p1/references": () =>
                mockResponse(
                    citationList({
                        items: [
                            citationEntry({ paper_id: "r-ready", title: "Ready Reference", status: "ready" }),
                            citationEntry({ paper_id: "r-active", title: "Active Reference", status: "queued" }),
                            citationEntry({ paper_id: "r-tracked", title: "Tracked Reference", status: "stub" })
                        ],
                        total: 3
                    })
                ),
            "GET /api/v1/papers/p1/citations": () =>
                mockResponse(
                    citationList({
                        items: [
                            citationEntry({ paper_id: "c-ready", title: "Ready Citation", status: "ready" }),
                            citationEntry({ paper_id: "c-active", title: "Active Citation", status: "parsing" }),
                            citationEntry({ paper_id: "c-tracked", title: "Tracked Citation", status: "failed" })
                        ],
                        total: 3
                    })
                ),
            "GET /api/v1/jobs/job-r": () => mockResponse(makeJob({ id: "job-r", paper_id: "r-tracked", state: "running", stage: "parse" })),
            "GET /api/v1/jobs/job-c": () => mockResponse(makeJob({ id: "job-c", paper_id: "c-tracked", state: "running", stage: "fetch" }))
        });
        const router = createTestRouter("/papers/p1?tab=references");
        const wrapper = await mountWithPlugins(PaperDetailPage, { router, props: { id: "p1" }, stubs: { teleport: true } });
        await vi.waitFor(() => expect(wrapper.find('[data-citation-paper-id="r-tracked"]').exists()).toBe(true));
        expect(wrapper.findAll('[data-testid="citation-ingest-action"]')).toHaveLength(0);
        expect(wrapper.find('[data-citation-paper-id="r-tracked"] [data-testid="citation-ingest-status"]').exists()).toBe(true);

        await wrapper.find('[data-testid="tab-citations"]').trigger("click");
        await vi.waitFor(() => expect(wrapper.find('[data-citation-paper-id="c-tracked"]').exists()).toBe(true));
        expect(wrapper.findAll('[data-testid="citation-ingest-action"]')).toHaveLength(0);
        expect(wrapper.find('[data-citation-paper-id="c-tracked"] [data-testid="citation-ingest-status"]').exists()).toBe(true);
    });
});
