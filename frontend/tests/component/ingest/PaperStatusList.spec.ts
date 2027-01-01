import { afterEach, describe, expect, it, vi } from "vitest";
import { flushPromises } from "@vue/test-utils";
import { VSelect } from "vuetify/components";
import PaperStatusList from "@/features/ingest/components/PaperStatusList.vue";
import { useIngestJobs } from "@/features/ingest/useIngestJobs";
import { useNotifications } from "@/composables/useNotifications";
import { errorEnvelope, mockResponse, stubFetch } from "../../helpers/fetch";
import { makeJob, makePaper } from "../../helpers/fixtures";
import { mountWithPlugins } from "../../helpers/mount";

afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
});

function listResponse(items: ReturnType<typeof makePaper>[], total = items.length, limit = 20, offset = 0) {
    return mockResponse({ items, limit, offset, total });
}

function lastUrl(fetchMock: ReturnType<typeof stubFetch>): URL {
    const call = fetchMock.mock.calls[fetchMock.mock.calls.length - 1];
    return new URL(call[0], "http://localhost");
}

describe("PaperStatusList", () => {
    it("renders the empty state without filters and omits filter params", async () => {
        const fetchMock = stubFetch(() => listResponse([]));
        const wrapper = await mountWithPlugins(PaperStatusList);
        await vi.waitFor(() => expect(wrapper.text()).toContain("No papers yet"));
        expect(wrapper.text()).toContain("Add a paper");
        expect(fetchMock.mock.calls[0][0]).toBe("/api/v1/papers?limit=20&offset=0");
    });

    it("shows a filtered empty state, sends the status filter and clears filters", async () => {
        const fetchMock = stubFetch(() => listResponse([]));
        const wrapper = await mountWithPlugins(PaperStatusList);
        await vi.waitFor(() => expect(wrapper.text()).toContain("No papers yet"));

        await wrapper.findAllComponents(VSelect)[0].vm.$emit("update:modelValue", "failed");
        await vi.waitFor(() => expect(wrapper.text()).toContain("No papers match these filters"));
        expect(lastUrl(fetchMock).searchParams.get("status")).toBe("failed");

        const clear = wrapper.findAll("button").find(button => button.text() === "Clear filters");
        await clear!.trigger("click");
        await vi.waitFor(() => expect(wrapper.text()).toContain("No papers yet"));
        expect(lastUrl(fetchMock).searchParams.has("status")).toBe(false);
    });

    it("paginates and resets page when filters or page size change", async () => {
        const papers = Array.from({ length: 20 }, (_, index) => makePaper({ id: `p${index + 1}`, title: `Paper ${index + 1}` }));
        const fetchMock = stubFetch(() => listResponse(papers, 45));
        const wrapper = await mountWithPlugins(PaperStatusList);
        await vi.waitFor(() => expect(wrapper.text()).toContain("Showing 1–20 of 45"));
        expect(lastUrl(fetchMock).searchParams.get("offset")).toBe("0");
        expect(lastUrl(fetchMock).searchParams.get("limit")).toBe("20");

        const pagination = wrapper.findComponent({ name: "VPagination" });
        pagination.vm.$emit("update:modelValue", 2);
        await vi.waitFor(() => expect(lastUrl(fetchMock).searchParams.get("offset")).toBe("20"));
        expect(wrapper.text()).toContain("Showing 21–40 of 45");

        await wrapper.findAllComponents(VSelect)[1].vm.$emit("update:modelValue", 10);
        await vi.waitFor(() => expect(lastUrl(fetchMock).searchParams.get("limit")).toBe("10"));
        expect(lastUrl(fetchMock).searchParams.get("offset")).toBe("0");

        await wrapper.find("[data-year-filter] input").setValue("2024");
        await vi.waitFor(() => expect(lastUrl(fetchMock).searchParams.get("year")).toBe("2024"));
        expect(lastUrl(fetchMock).searchParams.get("offset")).toBe("0");

        await wrapper.findAllComponents(VSelect)[0].vm.$emit("update:modelValue", "ready");
        await vi.waitFor(() => expect(lastUrl(fetchMock).searchParams.get("status")).toBe("ready"));
        expect(lastUrl(fetchMock).searchParams.get("year")).toBe("2024");
    });

    it("renders statuses, metadata-only badge, ingest errors and retry visibility", async () => {
        const papers = [
            makePaper({ id: "ready-meta", title: "Metadata only paper", status: "ready", has_pdf: false, source: "identifier", doi: "10.1000/abc" }),
            makePaper({ id: "ready-full", title: "Full paper", status: "ready", has_pdf: true, source: "upload", year: 2024, venue: "NeurIPS" }),
            makePaper({ id: "failed-1", title: "Failed paper", status: "failed", has_pdf: false, ingest_error: "Download failed" }),
            makePaper({ id: "stub-1", title: "", status: "stub", has_pdf: false, arxiv_id: "2101.00001" }),
            makePaper({ id: "queued-1", title: "Queued paper", status: "queued", has_pdf: false })
        ];
        stubFetch(() => listResponse(papers));
        const wrapper = await mountWithPlugins(PaperStatusList, { initialRoute: "/ingest" });
        await vi.waitFor(() => expect(wrapper.text()).toContain("Metadata only paper"));

        expect(wrapper.findAll("[data-metadata-only]")).toHaveLength(1);
        expect(wrapper.find('[data-paper-row="ready-meta"] [data-metadata-only]').exists()).toBe(true);
        expect(wrapper.find('[data-paper-row="ready-full"] [data-metadata-only]').exists()).toBe(false);
        expect(wrapper.find('[data-paper-row="ready-meta"] [data-status-chip]').text()).toBe("Ready");
        expect(wrapper.find('[data-paper-row="failed-1"] [data-paper-ingest-error]').text()).toContain("Download failed");
        expect(wrapper.text()).toContain("arXiv 2101.00001");
        expect(wrapper.text()).toContain("DOI: 10.1000/abc");
        expect(wrapper.find('[data-paper-row="queued-1"]').text()).toContain("Waiting for worker updates");

        const retryLabels = wrapper.findAll("button").map(button => button.text());
        expect(retryLabels).toContain("Retry");
        expect(retryLabels).toContain("Re-ingest");
        expect(wrapper.find('[data-paper-row="failed-1"]').text()).toContain("Retry");
        expect(
            wrapper
                .find('[data-paper-row="stub-1"]')
                .findAll("button")
                .some(button => button.text() === "Retry")
        ).toBe(false);
        expect(
            wrapper
                .find('[data-paper-row="queued-1"]')
                .findAll("button")
                .some(button => button.text() === "Retry")
        ).toBe(false);

        const openLink = wrapper.find('[data-paper-row="ready-full"] a');
        expect(openLink.attributes("href")).toBe("/papers/ready-full");
    });

    it("shows inline job stage/error details for tracked jobs and keeps ready papers separate on embed failure", async () => {
        const registry = useIngestJobs();
        registry.track("p1", "j1", "ready");
        const paper = makePaper({ id: "p1", title: "Embed failure paper", status: "ready", has_pdf: true, ingest_error: null });
        stubFetch(url => {
            if (url === "/api/v1/jobs/j1") {
                return mockResponse(
                    makeJob({
                        id: "j1",
                        paper_id: "p1",
                        state: "failed",
                        stage: "embed",
                        attempt_count: 1,
                        max_attempts: 3,
                        last_error: "embedding unavailable"
                    })
                );
            }
            return listResponse([paper]);
        });
        const wrapper = await mountWithPlugins(PaperStatusList);
        await vi.waitFor(() => expect(wrapper.text()).toContain("embedding unavailable"));

        const row = wrapper.find('[data-paper-row="p1"]');
        expect(row.find("[data-status-chip]").text()).toBe("Ready");
        expect(row.find("[data-row-job-state]").text()).toBe("failed");
        expect(row.find("[data-row-job-error]").text()).toContain("embedding unavailable");
        expect(row.text()).toContain("Stage: embed");
        expect(row.text()).toContain("Attempts: 1 / 3");
    });

    it("retries a failed paper via reingest, disables while pending and registers the returned job", async () => {
        let resolveReingest!: (response: Response) => void;
        const failed = makePaper({ id: "p1", title: "Failed paper", status: "failed", ingest_error: "boom" });
        const fetchMock = stubFetch((url, init) => {
            if (url === "/api/v1/jobs/j2") return mockResponse(makeJob({ id: "j2", paper_id: "p1", state: "queued" }));
            if (url === "/api/v1/papers/p1/reingest" && init?.method === "POST") {
                return new Promise<Response>(resolve => {
                    resolveReingest = resolve;
                });
            }
            return listResponse([failed]);
        });
        const wrapper = await mountWithPlugins(PaperStatusList);
        await vi.waitFor(() => expect(wrapper.text()).toContain("Failed paper"));

        const retry = wrapper
            .find('[data-paper-row="p1"]')
            .findAll("button")
            .find(button => button.text() === "Retry");
        await retry!.trigger("click");
        await vi.waitFor(() =>
            expect(
                wrapper
                    .find('[data-paper-row="p1"]')
                    .findAll("button")
                    .find(button => button.text().includes("Retry"))
                    ?.attributes("disabled")
            ).toBeDefined()
        );

        resolveReingest(mockResponse({ paper_id: "p1", job_id: "j2", status: "queued" }, { status: 202 }));
        await flushPromises();
        await vi.waitFor(() => expect(useIngestJobs().jobIdForPaper("p1")).toBe("j2"));
        const postCall = fetchMock.mock.calls.find(([url, init]) => url === "/api/v1/papers/p1/reingest" && init?.method === "POST");
        expect(postCall).toBeDefined();
        expect(postCall?.[1]?.body).toBeUndefined();
    });

    it("offers the source action only on eligible rows and ingests a stub from the library row", async () => {
        const registry = useIngestJobs();
        registry.track("stub-active", "active-job", "stub");
        const papers = [
            makePaper({ id: "stub-1", title: "Stub to ingest", status: "stub", doi: "10.1000/stub", has_pdf: false, source: null }),
            makePaper({ id: "stub-active", title: "Active stub", status: "stub", doi: "10.1000/active", has_pdf: false, source: null }),
            makePaper({ id: "failed-1", title: "Failed paper", status: "failed", has_pdf: false }),
            makePaper({ id: "ready-1", title: "Ready paper", status: "ready", has_pdf: true }),
            makePaper({ id: "queued-1", title: "Queued paper", status: "queued", has_pdf: false })
        ];
        const fetchMock = stubFetch((url, init) => {
            if (url === "/api/v1/jobs/active-job") {
                return mockResponse(makeJob({ id: "active-job", paper_id: "stub-active", state: "running", stage: "parse" }));
            }
            if (url === "/api/v1/papers/stub-1/ingest" && init?.method === "POST") {
                return mockResponse({ paper_id: "stub-1", job_id: "j1", status: "queued" }, { status: 202 });
            }
            if (url === "/api/v1/jobs/j1") {
                return mockResponse(makeJob({ id: "j1", paper_id: "stub-1", state: "running", stage: "parse", attempt_count: 1 }));
            }
            return listResponse(papers);
        });
        const wrapper = await mountWithPlugins(PaperStatusList, { initialRoute: "/ingest", stubs: { teleport: true } });
        await vi.waitFor(() => expect(wrapper.text()).toContain("Stub to ingest"));

        const stubRow = wrapper.find('[data-paper-row="stub-1"]');
        expect(stubRow.find("[data-row-ingest-action]").text()).toBe("Ingest this paper");
        expect(wrapper.find('[data-paper-row="failed-1"] [data-row-ingest-action]').text()).toBe("Change source");
        expect(wrapper.find('[data-paper-row="ready-1"] [data-row-ingest-action]').exists()).toBe(false);
        expect(wrapper.find('[data-paper-row="queued-1"] [data-row-ingest-action]').exists()).toBe(false);
        expect(wrapper.find('[data-paper-row="stub-active"] [data-row-ingest-action]').exists()).toBe(false);

        await stubRow.find("[data-row-ingest-action]").trigger("click");
        await flushPromises();
        const dialog = wrapper.find('[data-testid="targeted-ingest-dialog"]');
        expect(dialog.exists()).toBe(true);
        expect(dialog.text()).toContain("Stub to ingest");
        expect(wrapper.find('[data-field="identifier"] input').element).toHaveProperty("value", "10.1000/stub");

        await dialog.find("form").trigger("submit");
        await vi.waitFor(() => expect(registry.jobIdForPaper("stub-1")).toBe("j1"));
        await vi.waitFor(() => expect(wrapper.find('[data-paper-row="stub-1"] [data-row-job-state]').text()).toBe("running"));
        const row = wrapper.find('[data-paper-row="stub-1"]');
        expect(row.text()).toContain("Stage: parse");
        expect(row.find('[aria-label="Ingestion job in progress"]').exists()).toBe(true);
        expect(row.find("[data-row-ingest-action]").exists()).toBe(false);
        const post = fetchMock.mock.calls.find(([url, init]) => url === "/api/v1/papers/stub-1/ingest" && init?.method === "POST");
        expect(post?.[1]?.body).toBe(JSON.stringify({ source: "identifier", value: "10.1000/stub" }));
    });

    it("asks for confirmation before reingesting a ready paper", async () => {
        const ready = makePaper({ id: "p1", title: "Ready paper", status: "ready", has_pdf: true });
        const fetchMock = stubFetch((url, init) => {
            if (url === "/api/v1/jobs/j2") return mockResponse(makeJob({ id: "j2", paper_id: "p1", state: "queued" }));
            if (url === "/api/v1/papers/p1/reingest" && init?.method === "POST") {
                return mockResponse({ paper_id: "p1", job_id: "j2", status: "queued" }, { status: 202 });
            }
            return listResponse([ready]);
        });
        const wrapper = await mountWithPlugins(PaperStatusList);
        await vi.waitFor(() => expect(wrapper.text()).toContain("Ready paper"));

        const reingestButton = wrapper
            .find('[data-paper-row="p1"]')
            .findAll("button")
            .find(button => button.text() === "Re-ingest");
        await reingestButton!.trigger("click");
        await flushPromises();
        const dialogText = document.body.textContent ?? "";
        expect(dialogText).toContain("Re-ingest replaces extracted content; notes, categories, ratings and manual metadata are preserved.");
        expect(fetchMock.mock.calls.some(([url, init]) => url === "/api/v1/papers/p1/reingest" && init?.method === "POST")).toBe(false);

        const confirm = Array.from(document.body.querySelectorAll("button")).find(button => button.textContent?.trim() === "Re-ingest");
        expect(confirm).toBeDefined();
        confirm!.click();
        await flushPromises();
        await vi.waitFor(() => expect(fetchMock.mock.calls.some(([url, init]) => url === "/api/v1/papers/p1/reingest" && init?.method === "POST")).toBe(true));
    });

    it("shows an inline row error and snackbar when reingest returns 404", async () => {
        const failed = makePaper({ id: "gone", title: "Missing paper", status: "failed", has_pdf: false });
        let listCalls = 0;
        const fetchMock = stubFetch((url, init) => {
            if (url === "/api/v1/papers/gone/reingest" && init?.method === "POST") {
                return errorEnvelope(404, "not_found", "Paper not found", { id: "gone" });
            }
            listCalls += 1;
            return listResponse([failed]);
        });
        const wrapper = await mountWithPlugins(PaperStatusList);
        await vi.waitFor(() => expect(wrapper.text()).toContain("Missing paper"));
        const callsBefore = listCalls;

        const retry = wrapper
            .find('[data-paper-row="gone"]')
            .findAll("button")
            .find(button => button.text() === "Retry");
        await retry!.trigger("click");
        await vi.waitFor(() => expect(wrapper.find('[data-paper-row="gone"] [data-row-reingest-error]').text()).toBe("Paper not found"));
        expect(useNotifications().state.current).toEqual({ text: "Paper not found", color: "error" });
        await vi.waitFor(() => expect(listCalls).toBeGreaterThan(callsBefore));
        expect(fetchMock.mock.calls.some(([url, init]) => url === "/api/v1/papers/gone/reingest" && init?.method === "POST")).toBe(true);
    });
});
