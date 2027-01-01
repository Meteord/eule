import { afterEach, describe, expect, it, vi } from "vitest";
import { flushPromises } from "@vue/test-utils";
import type { Paper } from "@/api/types";
import { useNotifications } from "@/composables/useNotifications";
import TargetedIngestDialog from "@/features/ingest/components/TargetedIngestDialog.vue";
import { useIngestJobs } from "@/features/ingest/useIngestJobs";
import { errorEnvelope, mockResponse, stubFetch } from "../../helpers/fetch";
import { makeJob, makePaper } from "../../helpers/fixtures";
import { createTestRouter, mountWithPlugins } from "../../helpers/mount";

afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
});

function stubPaper(overrides: Partial<Paper> = {}): Paper {
    return makePaper({
        id: "stub-1",
        title: "Attention Stub",
        venue: "NeurIPS",
        year: 2017,
        status: "stub",
        source: null,
        has_pdf: false,
        doi: "10.1000/stub",
        arxiv_id: "1706.03762",
        openalex_id: "W123",
        ingest_error: null,
        ...overrides
    });
}

async function mountDialog(paper: Paper) {
    const router = createTestRouter(`/papers/${paper.id}`);
    const wrapper = await mountWithPlugins(TargetedIngestDialog, {
        router,
        props: { modelValue: true, paper },
        stubs: { teleport: true }
    });
    await vi.waitFor(() => expect(wrapper.find('[data-testid="targeted-ingest-dialog"]').exists()).toBe(true));
    await flushPromises();
    return wrapper;
}

async function switchMode(wrapper: Awaited<ReturnType<typeof mountDialog>>, label: string) {
    const button = wrapper.findAll("button").find(candidate => candidate.text().includes(label));
    expect(button, `mode button ${label}`).toBeDefined();
    await button!.trigger("click");
    await flushPromises();
}

function submitButton(wrapper: Awaited<ReturnType<typeof mountDialog>>) {
    return wrapper.find("[data-target-submit]");
}

async function submit(wrapper: Awaited<ReturnType<typeof mountDialog>>) {
    await wrapper.find("form").trigger("submit");
    await flushPromises();
}

describe("TargetedIngestDialog", () => {
    it("shows the target paper, prefills its identifier and submits only after confirmation", async () => {
        const fetchMock = stubFetch(() => mockResponse({ paper_id: "stub-1", job_id: "j1", status: "queued" }, { status: 202 }));
        const wrapper = await mountDialog(stubPaper());

        const summary = wrapper.find('[data-testid="target-paper-summary"]');
        expect(summary.text()).toContain("Attention Stub");
        expect(summary.text()).toContain("NeurIPS · 2017");
        expect(summary.text()).toContain("10.1000/stub");
        expect(summary.text()).toContain("1706.03762");
        expect(summary.text()).toContain("W123");
        expect(summary.text()).toContain("stub-1");
        expect(wrapper.find('[data-testid="target-upgrade-note"]').text()).toContain("keeps its notes, categories, ratings, metadata and citations");
        expect(wrapper.find('[data-field="identifier"] input').element).toHaveProperty("value", "10.1000/stub");
        expect(wrapper.text()).toContain("Prefilled from this paper");
        expect(fetchMock).not.toHaveBeenCalled();

        await submit(wrapper);
        const postCalls = fetchMock.mock.calls.filter(([, init]) => init?.method === "POST");
        expect(postCalls).toHaveLength(1);
        expect(postCalls[0][0]).toBe("/api/v1/papers/stub-1/ingest");
        expect(postCalls[0][1]?.body).toBe(JSON.stringify({ source: "identifier", value: "10.1000/stub" }));
        expect(wrapper.emitted("success")?.[0]).toEqual([{ paper_id: "stub-1", job_id: "j1", status: "queued" }]);
        expect(wrapper.emitted("update:modelValue")).toContainEqual([false]);
        expect(useIngestJobs().jobIdForPaper("stub-1")).toBe("j1");
    });

    it("submits PDF uploads and validates all source kinds client-side", async () => {
        const fetchMock = stubFetch(() => mockResponse({ paper_id: "stub-1", job_id: "j1", status: "queued" }, { status: 202 }));
        const wrapper = await mountDialog(stubPaper({ doi: null, arxiv_id: null, openalex_id: null }));

        expect(wrapper.text()).toContain("No known identifiers");
        expect(submitButton(wrapper).attributes("disabled")).toBeDefined();

        await switchMode(wrapper, "URL");
        await wrapper.find('[data-field="url"] input').setValue("ftp://example.org/paper.pdf");
        await flushPromises();
        expect(wrapper.text()).toContain("URL scheme must be http or https");
        expect(submitButton(wrapper).attributes("disabled")).toBeDefined();
        await submit(wrapper);
        expect(fetchMock).not.toHaveBeenCalled();

        await switchMode(wrapper, "Identifier");
        await wrapper.find('[data-field="identifier"] input').setValue("not-an-id");
        await flushPromises();
        expect(wrapper.text()).toContain("Identifier must be a DOI, arXiv ID or OpenAlex work ID");
        expect(submitButton(wrapper).attributes("disabled")).toBeDefined();

        await switchMode(wrapper, "PDF upload");
        const input = wrapper.find("[data-file-input]");
        const file = new File(["%PDF-1.4"], "paper.pdf", { type: "application/pdf" });
        Object.defineProperty(input.element, "files", { value: [file], configurable: true });
        await input.trigger("change");
        await flushPromises();
        expect(wrapper.find("[data-selected-file]").text()).toContain("paper.pdf");
        expect(submitButton(wrapper).attributes("disabled")).toBeUndefined();

        await submit(wrapper);
        expect(fetchMock.mock.calls[0][0]).toBe("/api/v1/papers/stub-1/ingest");
        const form = fetchMock.mock.calls[0][1]?.body as FormData;
        expect(form).toBeInstanceOf(FormData);
        expect((form.get("file") as File).name).toBe("paper.pdf");
    });

    it("maps server validation and upload errors inline", async () => {
        stubFetch(() => errorEnvelope(413, "payload_too_large", "PDF exceeds maximum size of 1024 bytes", { max_bytes: 1024 }));
        const wrapper = await mountDialog(stubPaper({ doi: null, arxiv_id: null, openalex_id: null }));
        const input = wrapper.find("[data-file-input]");
        Object.defineProperty(input.element, "files", {
            value: [new File(["%PDF-1.4"], "paper.pdf", { type: "application/pdf" })],
            configurable: true
        });
        await input.trigger("change");
        await flushPromises();
        await submit(wrapper);

        expect(wrapper.find('[data-testid="target-ingest-error"]').text()).toContain("Upload too large");
        expect(wrapper.text()).toContain("PDF exceeds maximum size of 1024 bytes");
        expect(wrapper.text()).toContain("1 KB");
        expect(useNotifications().state.visible).toBe(false);
    });

    it("links identifier conflicts to the owning paper", async () => {
        stubFetch(() =>
            errorEnvelope(409, "paper_conflict", "Identifiers resolve to different papers: doi=10.1000/owned -> owner-1", {
                identifiers: { "doi=10.1000/owned": "owner-1" },
                paper_ids: ["owner-1"],
                paper_id: "owner-1",
                target_paper_id: "stub-1"
            })
        );
        const wrapper = await mountDialog(stubPaper({ doi: null, arxiv_id: null, openalex_id: null }));
        await switchMode(wrapper, "Identifier");
        await wrapper.find('[data-field="identifier"] input').setValue("10.1000/owned");
        await submit(wrapper);

        const alert = wrapper.find('[data-testid="target-ingest-error"]');
        expect(alert.text()).toContain("Conflicting identifiers");
        const link = wrapper.findAll("a").find(candidate => candidate.text() === "owner-1");
        expect(link?.attributes("href")).toBe("/papers/owner-1");
        expect(useNotifications().state.visible).toBe(true);
    });

    it("explains identity mismatches and leaves the target paper in place", async () => {
        stubFetch(() =>
            errorEnvelope(409, "paper_conflict", "Identifiers contradict target paper stub-1: doi=10.1000/other", {
                identifiers: { "doi=10.1000/other": "stub-1" },
                paper_ids: ["stub-1"],
                paper_id: "stub-1",
                target_paper_id: "stub-1",
                contradictions: { doi: { existing: "10.1000/stub", candidate: "10.1000/other" } }
            })
        );
        const wrapper = await mountDialog(stubPaper());
        await wrapper.find('[data-field="identifier"] input').setValue("10.1000/other");
        await submit(wrapper);

        const alert = wrapper.find('[data-testid="target-ingest-error"]');
        expect(alert.text()).toContain("Identity mismatch");
        expect(alert.text()).toContain("left unchanged");
        const mismatch = wrapper.find('[data-testid="target-identity-mismatch"]');
        expect(mismatch.text()).toContain("DOI: existing 10.1000/stub, supplied 10.1000/other");
        expect(wrapper.find('[data-testid="target-conflict-papers"]').exists()).toBe(false);
        expect(wrapper.find('[data-testid="target-paper-summary"]').text()).toContain("10.1000/stub");
    });

    it("shows an existing active job with progress and blocks source replacement", async () => {
        vi.useFakeTimers();
        vi.setSystemTime(new Date("2026-01-01T00:00:00.000Z"));
        const fetchMock = stubFetch(url => {
            if (url === "/api/v1/papers/stub-1/ingest") {
                return errorEnvelope(409, "active_job", "Paper already has an active ingestion job", {
                    paper_id: "stub-1",
                    job_id: "existing-job"
                });
            }
            if (url === "/api/v1/jobs/existing-job") {
                return mockResponse(
                    makeJob({
                        id: "existing-job",
                        paper_id: "stub-1",
                        state: "running",
                        stage: "fetch",
                        attempt_count: 1,
                        created_at: "2026-01-01T00:00:00.000Z",
                        started_at: "2026-01-01T00:00:01.000Z"
                    })
                );
            }
            return errorEnvelope(404, "not_found", "Not found");
        });
        const wrapper = await mountDialog(stubPaper());
        await submit(wrapper);
        expect(fetchMock.mock.calls.some(([url]) => url === "/api/v1/papers/stub-1/ingest")).toBe(true);
        expect(useIngestJobs().jobIdForPaper("stub-1")).toBe("existing-job");

        await vi.waitFor(() => expect(wrapper.text()).toContain("Active ingestion job"));
        expect(wrapper.find('[data-testid="target-active-job-alert"]').text()).toContain("existing-job");
        expect(wrapper.find('[data-testid="target-active-job-alert"]').text()).toContain("cannot be replaced");
        expect(wrapper.find('[data-testid="target-ingest-error"]').text()).toContain("not replaced");
        await vi.advanceTimersByTimeAsync(0);
        await flushPromises();
        await vi.waitFor(() => expect(wrapper.find("[data-job-card]").exists()).toBe(true));
        expect(wrapper.find("[data-job-card]").text()).toContain("running");
        expect(wrapper.find("[data-job-card]").text()).toContain("Stage: fetch");
        expect(submitButton(wrapper).attributes("disabled")).toBeDefined();
        const modeButtons = wrapper.findAll("button").filter(button => ["PDF upload", "URL", "Identifier"].some(label => button.text().includes(label)));
        expect(modeButtons.every(button => button.attributes("disabled") !== undefined)).toBe(true);
        wrapper.unmount();
    });

    it("shows the last failure for a failed paper and allows changing the source", async () => {
        const fetchMock = stubFetch(() => mockResponse({ paper_id: "stub-1", job_id: "j2", status: "queued" }, { status: 202 }));
        const wrapper = await mountDialog(
            stubPaper({
                status: "failed",
                doi: null,
                arxiv_id: null,
                openalex_id: null,
                ingest_error: "Download failed: upstream returned 404"
            })
        );

        expect(wrapper.find(".v-card-title").text()).toBe("Change source");
        const failure = wrapper.find('[data-testid="target-last-failure"]');
        expect(failure.text()).toContain("Last ingestion failure");
        expect(failure.text()).toContain("Download failed: upstream returned 404");

        await switchMode(wrapper, "URL");
        await wrapper.find('[data-field="url"] input').setValue("https://example.org/retry.pdf");
        await submit(wrapper);
        expect(fetchMock.mock.calls[0][0]).toBe("/api/v1/papers/stub-1/ingest");
        expect(fetchMock.mock.calls[0][1]?.body).toBe(JSON.stringify({ source: "url", value: "https://example.org/retry.pdf" }));
        expect(wrapper.emitted("success")).toHaveLength(1);
    });

    it("prevents source changes for ineligible and active-status papers", async () => {
        const wrapperReady = await mountDialog(stubPaper({ id: "ready-1", status: "ready", has_pdf: true }));
        expect(wrapperReady.find('[data-testid="target-ineligible-alert"]').text()).toContain("Only stub or failed papers");
        expect(wrapperReady.find("[data-target-submit]").attributes("disabled")).toBeDefined();
        expect(wrapperReady.find('[data-field="identifier"] input').attributes("disabled")).toBeDefined();
        const readyModeButtons = wrapperReady
            .findAll("button")
            .filter(button => ["PDF upload", "URL", "Identifier"].some(label => button.text().includes(label)));
        expect(readyModeButtons).toHaveLength(3);
        expect(readyModeButtons.every(button => button.attributes("disabled") !== undefined)).toBe(true);

        const wrapperActive = await mountDialog(stubPaper({ id: "active-1", status: "parsing" }));
        expect(wrapperActive.find('[data-testid="target-active-job-alert"]').text()).toContain("parsing");
        expect(wrapperActive.find("[data-target-submit]").attributes("disabled")).toBeDefined();
    });
});
