import { afterEach, describe, expect, it, vi } from "vitest";
import { h } from "vue";
import { flushPromises } from "@vue/test-utils";
import PaperStatusChip from "@/components/PaperStatusChip.vue";
import IngestJobMonitor from "@/features/ingest/components/IngestJobMonitor.vue";
import IngestResultPanel from "@/features/ingest/components/IngestResultPanel.vue";
import { useIngestJobs } from "@/features/ingest/useIngestJobs";
import { errorEnvelope, mockResponse, stubFetch } from "../../helpers/fetch";
import { makeJob, makePaper } from "../../helpers/fixtures";
import { createTestRouter, mountWithPlugins } from "../../helpers/mount";

afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
});

describe("PaperStatusChip", () => {
    it("shows a metadata-only badge only for ready papers without a PDF", async () => {
        const metadataOnly = await mountWithPlugins(PaperStatusChip, {});
        await metadataOnly.setProps({ status: "ready", hasPdf: false });
        expect(metadataOnly.text()).toContain("Ready");
        expect(metadataOnly.text()).toContain("Metadata only");

        const full = await mountWithPlugins(PaperStatusChip, {});
        await full.setProps({ status: "ready", hasPdf: true });
        expect(full.text()).toContain("Ready");
        expect(full.text()).not.toContain("Metadata only");

        const failed = await mountWithPlugins(PaperStatusChip, {});
        await failed.setProps({ status: "failed", hasPdf: false });
        expect(failed.text()).toContain("Failed");
        expect(failed.text()).not.toContain("Metadata only");

        const stub = await mountWithPlugins(PaperStatusChip, {});
        await stub.setProps({ status: "stub", hasPdf: false });
        expect(stub.text()).toContain("Stub");
    });
});

describe("IngestResultPanel", () => {
    it("shows the created paper title, status, metadata-only badge and detail link", async () => {
        stubFetch(() => mockResponse(makePaper({ id: "p1", title: "Ingested Title", status: "ready", has_pdf: false })));
        const router = createTestRouter("/ingest");
        const Host = {
            render: () => h(IngestResultPanel, { result: { paper_id: "p1", job_id: "j1", status: "queued", outcome: "created" } })
        };
        const mounted = await mountWithPlugins(Host, { router });
        await vi.waitFor(() => expect(mounted.text()).toContain("Ingested Title"));
        expect(mounted.text()).toContain("Paper accepted");
        expect(mounted.text()).toContain("Created a new paper");
        expect(mounted.text()).toContain("Ready");
        expect(mounted.text()).toContain("Metadata only");
        expect(mounted.text()).not.toContain("reused");
        const openLink = mounted.findAll("a").find(candidate => candidate.text() === "Open paper");
        expect(openLink?.attributes("href")).toBe("/papers/p1");
        const addAnother = mounted.findAll("button").find(candidate => candidate.text() === "Add another");
        await addAnother!.trigger("click");
        expect(mounted.findComponent(IngestResultPanel).emitted("add-another")).toHaveLength(1);
    });

    it("reports a continued existing paper with a link to it", async () => {
        stubFetch(() => mockResponse(makePaper({ id: "p1", title: "Existing Paper", status: "fetching", has_pdf: false })));
        const Host = {
            render: () => h(IngestResultPanel, { result: { paper_id: "p1", job_id: "j1", status: "fetching", outcome: "continued" } })
        };
        const mounted = await mountWithPlugins(Host, { router: createTestRouter("/ingest") });
        await vi.waitFor(() => expect(mounted.text()).toContain("Existing Paper"));
        expect(mounted.text()).toContain("Continued existing paper");
        expect(mounted.text()).not.toContain("Paper accepted");
        expect(mounted.find("[data-ingest-outcome]").attributes("data-ingest-outcome")).toBe("continued");
        expect(mounted.find("[data-continued-paper-link]").attributes("href")).toBe("/papers/p1");
        expect(mounted.text()).toContain("active ingestion job for this paper was reused");
    });

    it("notes when an existing active job was reused", async () => {
        stubFetch(() => mockResponse(makePaper({ id: "p1", title: "Existing", status: "fetching", has_pdf: false })));
        const Host = {
            render: () => h(IngestResultPanel, { result: { paper_id: "p1", job_id: "j1", status: "fetching", outcome: "created" } })
        };
        const wrapper = await mountWithPlugins(Host, { initialRoute: "/ingest" });
        await vi.waitFor(() => expect(wrapper.text()).toContain("Existing"));
        expect(wrapper.text()).toContain("active ingestion job for this paper was reused");
    });
});

describe("IngestJobMonitor and JobProgressCard", () => {
    it("renders stage, state, attempts, next attempt and last error for a retrying job", async () => {
        vi.useFakeTimers();
        vi.setSystemTime(new Date("2026-01-01T00:00:05.000Z"));
        const registry = useIngestJobs();
        registry.track("p1", "j1", "fetching");
        stubFetch(() =>
            mockResponse(
                makeJob({
                    id: "j1",
                    paper_id: "p1",
                    state: "retrying",
                    stage: "embed",
                    attempt_count: 1,
                    max_attempts: 3,
                    last_error: "temporary upstream error",
                    created_at: "2026-01-01T00:00:00.000Z",
                    started_at: "2026-01-01T00:00:01.000Z",
                    next_attempt_at: "2026-01-01T00:00:14.000Z"
                })
            )
        );
        const wrapper = await mountWithPlugins(IngestJobMonitor, { initialRoute: "/ingest" });
        await vi.advanceTimersByTimeAsync(0);
        await flushPromises();

        expect(wrapper.text()).toContain("Ingestion jobs");
        expect(wrapper.find("[data-job-state]").text()).toBe("retrying");
        const currentStage = wrapper.find('[data-current-stage="true"]');
        expect(currentStage.text()).toBe("embed");
        expect(wrapper.find("[data-job-attempts]").text()).toBe("1 / 3");
        expect(wrapper.find("[data-job-error]").text()).toContain("temporary upstream error");
        expect(wrapper.find("[data-next-attempt]").text()).toContain("Next attempt at:");
        expect(wrapper.text()).toContain("Stage: embed");
        const openLink = wrapper.findAll("a").find(candidate => candidate.text() === "Open paper");
        expect(openLink?.attributes("href")).toBe("/papers/p1");
        expect(wrapper.findAll("button").some(button => button.text() === "Dismiss")).toBe(false);
        wrapper.unmount();
    });

    it("stops polling a terminal job and dismisses the card", async () => {
        vi.useFakeTimers();
        vi.setSystemTime(new Date("2026-01-01T00:00:00.000Z"));
        const registry = useIngestJobs();
        registry.track("p1", "j1", "embedding");
        const fetchMock = stubFetch(() =>
            mockResponse(
                makeJob({
                    id: "j1",
                    paper_id: "p1",
                    state: "succeeded",
                    stage: "finalize",
                    attempt_count: 2,
                    finished_at: "2026-01-01T00:00:01.000Z"
                })
            )
        );
        const wrapper = await mountWithPlugins(IngestJobMonitor);
        await vi.advanceTimersByTimeAsync(0);
        await flushPromises();

        expect(wrapper.find("[data-job-state]").text()).toBe("succeeded");
        expect(wrapper.find('[data-current-stage="true"]').text()).toBe("finalize");
        const calls = fetchMock.mock.calls.length;
        await vi.advanceTimersByTimeAsync(20000);
        await flushPromises();
        expect(fetchMock.mock.calls.length).toBe(calls);

        const dismiss = wrapper.findAll("button").find(button => button.text() === "Dismiss");
        expect(dismiss).toBeDefined();
        await dismiss!.trigger("click");
        await flushPromises();
        expect(wrapper.text()).not.toContain("Ingestion jobs");
        expect(wrapper.find("[data-job-card]").exists()).toBe(false);
    });

    it("polls two active jobs independently", async () => {
        vi.useFakeTimers();
        vi.setSystemTime(new Date("2026-01-01T00:00:00.000Z"));
        const registry = useIngestJobs();
        registry.track("p1", "j1", "queued");
        registry.track("p2", "j2", "queued");
        const fetchMock = stubFetch(url => {
            if (url === "/api/v1/jobs/j1") {
                return mockResponse(makeJob({ id: "j1", paper_id: "p1", state: "succeeded", stage: "finalize" }));
            }
            return mockResponse(
                makeJob({ id: "j2", paper_id: "p2", state: "running", stage: "parse", attempt_count: 1, created_at: "2026-01-01T00:00:00.000Z" })
            );
        });
        const wrapper = await mountWithPlugins(IngestJobMonitor);
        await vi.advanceTimersByTimeAsync(0);
        await flushPromises();
        expect(fetchMock.mock.calls.filter(([url]) => url === "/api/v1/jobs/j1")).toHaveLength(1);
        expect(fetchMock.mock.calls.filter(([url]) => url === "/api/v1/jobs/j2")).toHaveLength(1);

        await vi.advanceTimersByTimeAsync(2000);
        await flushPromises();
        expect(fetchMock.mock.calls.filter(([url]) => url === "/api/v1/jobs/j1")).toHaveLength(1);
        expect(fetchMock.mock.calls.filter(([url]) => url === "/api/v1/jobs/j2")).toHaveLength(2);
        expect(wrapper.findAll("[data-job-card]")).toHaveLength(2);
        wrapper.unmount();
    });

    it("shows a non-fatal notice for a missing job and stops polling", async () => {
        vi.useFakeTimers();
        vi.setSystemTime(new Date("2026-01-01T00:00:00.000Z"));
        const registry = useIngestJobs();
        registry.track("p1", "missing", "queued");
        const fetchMock = stubFetch(() => errorEnvelope(404, "not_found", "Job not found", { id: "missing" }));
        const wrapper = await mountWithPlugins(IngestJobMonitor);
        await vi.advanceTimersByTimeAsync(0);
        await flushPromises();

        expect(wrapper.find("[data-job-notice]").text()).toContain("Job not found");
        expect(registry.trackedJobForPaper("p1")?.missing).toBe(true);
        await vi.advanceTimersByTimeAsync(15000);
        await flushPromises();
        expect(fetchMock).toHaveBeenCalledTimes(1);
    });
});
