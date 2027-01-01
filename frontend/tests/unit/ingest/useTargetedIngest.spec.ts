import { afterEach, describe, expect, it, vi } from "vitest";
import { defineComponent, h, ref } from "vue";
import { flushPromises } from "@vue/test-utils";
import { papersKeys } from "@/api/queryKeys";
import type { Paper } from "@/api/types";
import { useNotifications } from "@/composables/useNotifications";
import { useTargetedIngest } from "@/features/ingest/useTargetedIngest";
import { useIngestJobs } from "@/features/ingest/useIngestJobs";
import { errorEnvelope, mockResponse, stubFetch } from "../../helpers/fetch";
import { makePaper } from "../../helpers/fixtures";
import { createTestQueryClient, mountWithPlugins } from "../../helpers/mount";

afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
});

async function mountComposable(initialPaper: Paper) {
    const paper = ref(initialPaper);
    const queryClient = createTestQueryClient();
    const invalidateSpy = vi.spyOn(queryClient, "invalidateQueries");
    let flow!: ReturnType<typeof useTargetedIngest>;
    const Host = defineComponent({
        setup() {
            flow = useTargetedIngest(paper);
            return () => h("div", flow.blocked.value ? "blocked" : "open");
        }
    });
    const wrapper = await mountWithPlugins(Host, { queryClient });
    flow.reset();
    await flushPromises();
    return { paper, flow, queryClient, invalidateSpy, wrapper };
}

describe("useTargetedIngest", () => {
    it("prefills the stub identifier without submitting and sends it only after confirmation", async () => {
        const fetchMock = stubFetch(() => mockResponse({ paper_id: "p1", job_id: "j1", status: "queued" }, { status: 202 }));
        const { flow, invalidateSpy } = await mountComposable(
            makePaper({ id: "p1", status: "stub", title: "Stub", doi: "10.1000/stub", arxiv_id: "2101.00001" })
        );

        expect(flow.mode.value).toBe("identifier");
        expect(flow.identifier.value).toBe("10.1000/stub");
        expect(flow.prefilled.value).toBe(true);
        expect(flow.showPrefillHint.value).toBe(true);
        expect(flow.canSubmit.value).toBe(true);
        expect(fetchMock).not.toHaveBeenCalled();

        const response = await flow.submit();
        expect(response).toEqual({ paper_id: "p1", job_id: "j1", status: "queued" });
        expect(fetchMock).toHaveBeenCalledTimes(1);
        expect(fetchMock.mock.calls[0][0]).toBe("/api/v1/papers/p1/ingest");
        expect(fetchMock.mock.calls[0][1]?.body).toBe(JSON.stringify({ source: "identifier", value: "10.1000/stub" }));
        expect(useIngestJobs().jobIdForPaper("p1")).toBe("j1");
        expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: papersKeys.lists() });
        expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: papersKeys.detail("p1") });
    });

    it("supports upload, URL and identifier source kinds with shared validation", async () => {
        const fetchMock = stubFetch(url =>
            mockResponse(
                { paper_id: url.includes("/p-url/") ? "p-url" : url.includes("/p-id/") ? "p-id" : "p-upload", job_id: "j1", status: "queued" },
                { status: 202 }
            )
        );

        const upload = await mountComposable(makePaper({ id: "p-upload", status: "stub", title: "Stub", doi: null, arxiv_id: null, openalex_id: null }));
        expect(upload.flow.mode.value).toBe("upload");
        expect(upload.flow.canSubmit.value).toBe(false);
        await upload.flow.submit();
        expect(fetchMock).not.toHaveBeenCalled();
        upload.flow.onFileSelected(new File(["%PDF-1.4"], "paper.pdf", { type: "application/pdf" }));
        expect(upload.flow.canSubmit.value).toBe(true);
        await upload.flow.submit();
        const form = fetchMock.mock.calls[0][1]?.body as FormData;
        expect(fetchMock.mock.calls[0][0]).toBe("/api/v1/papers/p-upload/ingest");
        expect(form).toBeInstanceOf(FormData);
        expect((form.get("file") as File).name).toBe("paper.pdf");

        const urlFlow = await mountComposable(makePaper({ id: "p-url", status: "stub", title: "Stub", doi: null, arxiv_id: null, openalex_id: null }));
        urlFlow.flow.mode.value = "url";
        urlFlow.flow.url.value = "ftp://example.org/paper.pdf";
        expect(urlFlow.flow.canSubmit.value).toBe(false);
        await urlFlow.flow.submit();
        expect(fetchMock).toHaveBeenCalledTimes(1);
        urlFlow.flow.url.value = "https://example.org/paper.pdf";
        expect(urlFlow.flow.canSubmit.value).toBe(true);
        await urlFlow.flow.submit();
        expect(fetchMock.mock.calls[1][0]).toBe("/api/v1/papers/p-url/ingest");
        expect(fetchMock.mock.calls[1][1]?.body).toBe(JSON.stringify({ source: "url", value: "https://example.org/paper.pdf" }));

        const idFlow = await mountComposable(makePaper({ id: "p-id", status: "stub", title: "Stub", doi: null, arxiv_id: null, openalex_id: null }));
        idFlow.flow.mode.value = "identifier";
        idFlow.flow.identifier.value = "not-an-id";
        expect(idFlow.flow.canSubmit.value).toBe(false);
        idFlow.flow.identifier.value = "https://openalex.org/W2741809807";
        await idFlow.flow.submit();
        expect(fetchMock.mock.calls[2][0]).toBe("/api/v1/papers/p-id/ingest");
        expect(fetchMock.mock.calls[2][1]?.body).toBe(JSON.stringify({ source: "identifier", value: "https://openalex.org/W2741809807" }));
    });

    it("blocks source changes for ready papers and active jobs without submitting", async () => {
        const fetchMock = stubFetch(() => mockResponse({ paper_id: "p1", job_id: "j1", status: "queued" }, { status: 202 }));

        const ready = await mountComposable(makePaper({ id: "p1", status: "ready", doi: "10.1000/ready" }));
        expect(ready.flow.blockReason.value).toBe("ineligible");
        expect(ready.flow.canSubmit.value).toBe(false);
        expect(await ready.flow.submit()).toBeNull();

        const activePaper = await mountComposable(makePaper({ id: "p1", status: "parsing", doi: "10.1000/queued" }));
        expect(activePaper.flow.blockReason.value).toBe("active");
        expect(activePaper.flow.canSubmit.value).toBe(false);

        useIngestJobs().track("p1", "active-job", "stub");
        const activeTracked = await mountComposable(makePaper({ id: "p1", status: "stub", doi: "10.1000/stub" }));
        expect(activeTracked.flow.blockReason.value).toBe("active");
        expect(activeTracked.flow.activeJobId.value).toBe("active-job");
        expect(activeTracked.flow.canSubmit.value).toBe(false);
        expect(await activeTracked.flow.submit()).toBeNull();
        expect(fetchMock).not.toHaveBeenCalled();
    });

    it("tracks an existing active job returned by a 409 active_job conflict", async () => {
        stubFetch(() =>
            errorEnvelope(409, "active_job", "Paper already has an active ingestion job", {
                paper_id: "p1",
                job_id: "existing-job"
            })
        );
        const { flow } = await mountComposable(makePaper({ id: "p1", status: "stub", doi: "10.1000/stub" }));

        expect(await flow.submit()).toBeNull();
        expect(flow.serverError.value?.title).toBe("Active ingestion job");
        expect(flow.serverError.value?.activeJobId).toBe("existing-job");
        expect(useIngestJobs().jobIdForPaper("p1")).toBe("existing-job");
        expect(flow.blockReason.value).toBe("active");
        expect(flow.canSubmit.value).toBe(false);
        expect(useNotifications().state.current?.text).toBe("Paper already has an active ingestion job");
    });

    it("keeps the target unchanged and explains identity mismatches and owner conflicts", async () => {
        stubFetch(() =>
            errorEnvelope(409, "paper_conflict", "Identifiers contradict target paper p1: doi=10.1000/other", {
                identifiers: { "doi=10.1000/other": "p1" },
                paper_ids: ["p1"],
                paper_id: "p1",
                target_paper_id: "p1",
                contradictions: { doi: { existing: "10.1000/stub", candidate: "10.1000/other" } }
            })
        );
        const mismatch = await mountComposable(makePaper({ id: "p1", status: "stub", doi: "10.1000/stub" }));
        mismatch.flow.identifier.value = "10.1000/other";
        expect(await mismatch.flow.submit()).toBeNull();
        expect(mismatch.flow.serverError.value?.identityMismatch).toBe(true);
        expect(mismatch.flow.contradictions.value).toEqual([["doi", { existing: "10.1000/stub", candidate: "10.1000/other" }]]);
        expect(mismatch.flow.conflictPaperIds.value).toEqual([]);

        stubFetch(() =>
            errorEnvelope(409, "paper_conflict", "Identifiers resolve to different papers: doi=10.1000/owned -> owner", {
                identifiers: { "doi=10.1000/owned": "owner" },
                paper_ids: ["owner"],
                paper_id: "owner",
                target_paper_id: "p1"
            })
        );
        const ownerConflict = await mountComposable(makePaper({ id: "p1", status: "stub", doi: null }));
        ownerConflict.flow.mode.value = "identifier";
        ownerConflict.flow.identifier.value = "10.1000/owned";
        expect(await ownerConflict.flow.submit()).toBeNull();
        expect(ownerConflict.flow.serverError.value?.identityMismatch).toBe(false);
        expect(ownerConflict.flow.conflictPaperIds.value).toEqual(["owner"]);
        expect(ownerConflict.flow.serverError.value?.title).toBe("Conflicting identifiers");
    });

    it("surfaces ordinary failures and allows retrying a failed paper with another source", async () => {
        let calls = 0;
        const fetchMock = stubFetch(() => {
            calls += 1;
            if (calls === 1) return errorEnvelope(500, "internal_error", "Ingestion intake failed");
            return mockResponse({ paper_id: "p1", job_id: "retry-job", status: "queued" }, { status: 202 });
        });
        const { flow } = await mountComposable(
            makePaper({ id: "p1", status: "failed", title: "Failed stub", doi: null, ingest_error: "Source download failed" })
        );

        flow.mode.value = "url";
        flow.url.value = "https://example.org/old.pdf";
        expect(await flow.submit()).toBeNull();
        expect(flow.serverError.value?.formErrors).toContain("Ingestion intake failed");
        expect(flow.blockReason.value).toBeNull();

        flow.url.value = "https://example.org/new.pdf";
        const result = await flow.submit();
        expect(result?.job_id).toBe("retry-job");
        expect(fetchMock.mock.calls[1][1]?.body).toBe(JSON.stringify({ source: "url", value: "https://example.org/new.pdf" }));
        expect(useIngestJobs().jobIdForPaper("p1")).toBe("retry-job");
    });
});
