import { describe, expect, it, vi } from "vitest";
import { flushPromises } from "@vue/test-utils";
import IngestPage from "@/pages/IngestPage.vue";
import { useIngestJobs } from "@/features/ingest/useIngestJobs";
import { mockResponse, stubFetch } from "../../helpers/fetch";
import { makeJob, makePaper } from "../../helpers/fixtures";
import { mountWithPlugins } from "../../helpers/mount";

function listResponse(items: ReturnType<typeof makePaper>[], limit = 20, offset = 0) {
    return mockResponse({ items: items.slice(offset, offset + limit), limit, offset, total: items.length });
}

describe("IngestPage", () => {
    it("submits a URL, links to the paper, monitors the job and resets with Add another", async () => {
        let ingested = false;
        const paper = makePaper({ id: "p1", title: "New paper", status: "queued", has_pdf: false, source: "url" });
        const fetchMock = stubFetch((url, init) => {
            if (url === "/api/v1/papers/ingest" && init?.method === "POST") {
                ingested = true;
                return mockResponse({ paper_id: "p1", job_id: "j1", status: "queued", outcome: "created" }, { status: 202 });
            }
            if (url === "/api/v1/jobs/j1") {
                return mockResponse(makeJob({ id: "j1", paper_id: "p1", state: "succeeded", stage: "finalize", finished_at: "2026-01-01T00:00:05.000Z" }));
            }
            if (url === "/api/v1/papers/p1") {
                return mockResponse(paper);
            }
            if (url.startsWith("/api/v1/papers?")) {
                return listResponse(ingested ? [paper] : []);
            }
            return mockResponse({}, { status: 404 });
        });
        const wrapper = await mountWithPlugins(IngestPage, { initialRoute: "/ingest" });
        await vi.waitFor(() => expect(wrapper.text()).toContain("No papers yet"));

        const urlModeButton = wrapper.findAll("button").find(button => button.text().includes("URL"));
        await urlModeButton!.trigger("click");
        await flushPromises();
        await wrapper.find('[data-field="url"] input').setValue("https://example.org/paper.pdf");
        await wrapper.find("form").trigger("submit");
        await flushPromises();

        await vi.waitFor(() => expect(wrapper.find("[data-ingest-result]").exists()).toBe(true));
        const resultPanel = wrapper.find("[data-ingest-result]");
        expect(resultPanel.text()).toContain("New paper");
        expect(resultPanel.text()).toContain("Paper accepted");
        expect(
            resultPanel
                .findAll("a")
                .find(link => link.text() === "Open paper")
                ?.attributes("href")
        ).toBe("/papers/p1");

        await vi.waitFor(() => expect(wrapper.find("[data-job-card]").exists()).toBe(true));
        expect(wrapper.find("[data-job-card]").text()).toContain("succeeded");
        expect(wrapper.find("[data-job-card]").text()).toContain("Stage: finalize");
        await vi.waitFor(() => expect(wrapper.text()).toContain("New paper"));
        expect(fetchMock.mock.calls.some(([url]) => url === "/api/v1/papers/p1")).toBe(true);

        const addAnother = wrapper.findAll("button").find(button => button.text() === "Add another");
        await addAnother!.trigger("click");
        await flushPromises();
        expect(wrapper.find("[data-ingest-result]").exists()).toBe(false);
        expect(wrapper.find('[data-field="url"]').exists()).toBe(false);
        expect(wrapper.text()).toContain("Drop a PDF here or choose a file");
    });

    it("reports a continued existing paper with a link on an exact identifier match", async () => {
        const existing = makePaper({ id: "existing-1", title: "Existing Paper", status: "queued", source: "identifier" });
        const fetchMock = stubFetch((url, init) => {
            if (url === "/api/v1/papers/ingest" && init?.method === "POST") {
                return mockResponse({ paper_id: "existing-1", job_id: "j1", status: "queued", outcome: "continued" }, { status: 202 });
            }
            if (url === "/api/v1/jobs/j1") {
                return mockResponse(makeJob({ id: "j1", paper_id: "existing-1", state: "succeeded", stage: "finalize" }));
            }
            if (url === "/api/v1/papers/existing-1") {
                return mockResponse(existing);
            }
            if (url.startsWith("/api/v1/papers?")) {
                return listResponse([]);
            }
            return mockResponse({}, { status: 404 });
        });
        const wrapper = await mountWithPlugins(IngestPage, { initialRoute: "/ingest" });
        await vi.waitFor(() => expect(wrapper.find("[data-stub-summary]").exists()).toBe(true));

        const identifierButton = wrapper.findAll("button").find(button => button.text().includes("Identifier"));
        await identifierButton!.trigger("click");
        await flushPromises();
        await wrapper.find('[data-field="identifier"] input').setValue("10.1000/xyz");
        await wrapper.find("form").trigger("submit");

        await vi.waitFor(() => expect(wrapper.find("[data-ingest-result]").exists()).toBe(true));
        const result = wrapper.find("[data-ingest-result]");
        expect(result.attributes("data-ingest-outcome")).toBe("continued");
        expect(result.text()).toContain("Continued existing paper");
        expect(result.text()).not.toContain("Paper accepted");
        expect(wrapper.find("[data-continued-paper-link]").attributes("href")).toBe("/papers/existing-1");
        expect(fetchMock.mock.calls.some(([url]) => url === "/api/v1/papers/existing-1/ingest")).toBe(false);
    });

    it("creates a new paper for a title-matching upload without suggesting or attaching to a stub", async () => {
        const stub = makePaper({
            id: "stub-1",
            title: "Attention Is All You Need",
            status: "stub",
            has_pdf: false,
            source: null,
            doi: null,
            arxiv_id: null,
            openalex_id: null
        });
        const created = makePaper({ id: "new-1", title: "Attention Is All You Need", status: "queued", has_pdf: false, source: "upload" });
        let createdSubmitted = false;
        const fetchMock = stubFetch((url, init) => {
            if (url === "/api/v1/papers/ingest" && init?.method === "POST") {
                createdSubmitted = true;
                return mockResponse({ paper_id: "new-1", job_id: "j2", status: "queued", outcome: "created" }, { status: 202 });
            }
            if (url === "/api/v1/jobs/j2") {
                return mockResponse(makeJob({ id: "j2", paper_id: "new-1", state: "succeeded", stage: "finalize" }));
            }
            if (url === "/api/v1/papers/new-1") {
                return mockResponse(created);
            }
            if (url.startsWith("/api/v1/papers?")) {
                return listResponse([stub]);
            }
            return mockResponse({}, { status: 404 });
        });
        const wrapper = await mountWithPlugins(IngestPage, { initialRoute: "/ingest" });
        await vi.waitFor(() => expect(wrapper.find("[data-stub-count]").text()).toContain("1 unresolved stub"));
        expect(wrapper.find("[data-ingest-matching-note]").text()).toContain("without a matching exact identifier creates a new paper");
        expect(wrapper.find("[data-ingest-matching-note]").text()).toContain("never by title");

        const input = wrapper.find("[data-file-input]");
        Object.defineProperty(input.element, "files", {
            value: [new File(["%PDF-1.4"], "paper.pdf", { type: "application/pdf" })],
            configurable: true
        });
        await input.trigger("change");
        await flushPromises();
        await wrapper.find('[data-field="title"] input').setValue("Attention Is All You Need");
        await wrapper.find("form").trigger("submit");

        await vi.waitFor(() => expect(createdSubmitted).toBe(true));
        await vi.waitFor(() => expect(wrapper.find("[data-ingest-result]").exists()).toBe(true));
        const result = wrapper.find("[data-ingest-result]");
        expect(result.attributes("data-ingest-outcome")).toBe("created");
        expect(result.text()).toContain("Paper accepted");
        expect(result.text()).toContain("Created a new paper");
        expect(result.text()).not.toContain("Continued existing paper");
        expect(fetchMock.mock.calls.some(([url, init]) => url === "/api/v1/papers/stub-1/ingest" && init?.method === "POST")).toBe(false);
        expect(wrapper.text()).not.toContain("Did you mean");
        expect(wrapper.text()).not.toContain("Similar title");
        const post = fetchMock.mock.calls.find(([url, init]) => url === "/api/v1/papers/ingest" && init?.method === "POST");
        const form = post?.[1]?.body as FormData;
        expect(form.get("title")).toBe("Attention Is All You Need");
        expect(wrapper.find('[data-paper-row="stub-1"]').exists()).toBe(true);
    });

    it("summarizes unresolved stubs, applies the stub filter and refreshes the list and count after a row ingest completes", async () => {
        const stub1 = makePaper({ id: "s1", title: "Stub One", status: "stub", doi: "10.1000/s1", has_pdf: false, source: null });
        const stub2 = makePaper({ id: "s2", title: "Stub Two", status: "stub", doi: "10.1000/s2", has_pdf: false, source: null });
        const ready1 = makePaper({ id: "s1", title: "Stub One Upgraded", status: "ready", doi: "10.1000/s1", has_pdf: true, source: "identifier" });
        let upgraded = false;
        const fetchMock = stubFetch((url, init) => {
            if (url === "/api/v1/papers/s1/ingest" && init?.method === "POST") {
                return mockResponse({ paper_id: "s1", job_id: "j1", status: "queued" }, { status: 202 });
            }
            if (url === "/api/v1/jobs/j1") {
                upgraded = true;
                return mockResponse(makeJob({ id: "j1", paper_id: "s1", state: "succeeded", stage: "finalize" }));
            }
            if (url.startsWith("/api/v1/papers?")) {
                const params = new URL(url, "http://localhost").searchParams;
                const status = params.get("status");
                const limit = Number(params.get("limit") ?? "20");
                const offset = Number(params.get("offset") ?? "0");
                const papers = upgraded ? [ready1, stub2] : [stub1, stub2];
                const visible = status ? papers.filter(paper => paper.status === status) : papers;
                return listResponse(visible, limit, offset);
            }
            return mockResponse({}, { status: 404 });
        });
        const wrapper = await mountWithPlugins(IngestPage, { initialRoute: "/ingest", stubs: { teleport: true } });
        await vi.waitFor(() => expect(wrapper.find("[data-stub-count]").text()).toContain("2 unresolved stubs"));
        expect(wrapper.find('[data-paper-row="s1"]').exists()).toBe(true);

        await wrapper.find('[data-paper-row="s1"] [data-row-ingest-action]').trigger("click");
        await flushPromises();
        expect(wrapper.find('[data-testid="targeted-ingest-dialog"]').exists()).toBe(true);
        expect(wrapper.find('[data-field="identifier"] input').element).toHaveProperty("value", "10.1000/s1");
        await wrapper.find('[data-testid="targeted-ingest-dialog"] form').trigger("submit");

        await vi.waitFor(() => expect(useIngestJobs().jobIdForPaper("s1")).toBe("j1"));
        await vi.waitFor(() => expect(wrapper.find("[data-stub-count]").text()).toContain("1 unresolved stub"));
        await vi.waitFor(() => expect(wrapper.find('[data-paper-row="s1"] [data-status-chip]').text()).toBe("Ready"));
        expect(wrapper.find('[data-paper-row="s1"]').text()).toContain("Stub One Upgraded");
        expect(fetchMock.mock.calls.some(([url, init]) => url === "/api/v1/papers/s1/ingest" && init?.method === "POST")).toBe(true);

        const stubFilterCalls = () =>
            fetchMock.mock.calls.filter(([url]) => {
                const parsed = new URL(url, "http://localhost");
                return parsed.pathname === "/api/v1/papers" && parsed.searchParams.get("status") === "stub" && parsed.searchParams.get("limit") === "20";
            });
        const stubFilterCallsBefore = stubFilterCalls().length;
        expect(wrapper.find("[data-show-stubs]").exists()).toBe(true);
        await wrapper.find("[data-show-stubs]").trigger("click");
        await vi.waitFor(() => expect(stubFilterCalls().length).toBeGreaterThan(stubFilterCallsBefore));
        await vi.waitFor(() => expect(wrapper.find('[data-paper-row="s1"]').exists()).toBe(false));
        expect(wrapper.find('[data-paper-row="s2"]').exists()).toBe(true);
        expect(wrapper.find("[data-stub-count]").text()).toContain("1 unresolved stub");
    });
});
