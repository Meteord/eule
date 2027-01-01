import { afterEach, describe, expect, it, vi } from "vitest";
import { computed, defineComponent, h } from "vue";
import { flushPromises } from "@vue/test-utils";
import { useJob } from "@/api/jobs";
import { papersKeys } from "@/api/queryKeys";
import { useIngestJobs } from "@/features/ingest/useIngestJobs";
import { isActiveJobState } from "@/features/ingest/validation";
import { errorEnvelope, mockResponse, stubFetch } from "../../helpers/fetch";
import { makeJob } from "../../helpers/fixtures";
import { createTestQueryClient, mountWithPlugins } from "../../helpers/mount";

afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
});

function trackedJobComponent(jobId = "j1") {
    return defineComponent({
        setup() {
            const registry = useIngestJobs();
            const tracked = computed(() => registry.trackedJobForPaper("p1"));
            const polling = computed(() => {
                const entry = tracked.value;
                if (!entry || entry.missing) return false;
                return entry.state === null || isActiveJobState(entry.state);
            });
            const query = useJob(jobId, { poll: polling });
            return () =>
                h(
                    "div",
                    {
                        "data-state": query.data.value?.state ?? "none",
                        "data-stage": query.data.value?.stage ?? "",
                        "data-attempts": query.data.value?.attempt_count ?? 0,
                        "data-error": query.error.value?.message ?? ""
                    },
                    query.data.value ? `${query.data.value.state}:${query.data.value.stage}:${query.data.value.attempt_count}` : "pending"
                );
        }
    });
}

describe("ingest job registry", () => {
    it("tracks jobs per paper, reports terminal transitions once and dismisses entries", () => {
        const registry = useIngestJobs();
        registry.track("p1", "j1", "queued");
        expect(registry.jobIdForPaper("p1")).toBe("j1");
        expect(registry.activeJobs.value.map(job => job.jobId)).toEqual(["j1"]);

        expect(registry.applyJob(makeJob({ id: "j1", paper_id: "p1", state: "running", stage: "parse" }))).toBe(false);
        expect(registry.applyJob(makeJob({ id: "j1", paper_id: "p1", state: "succeeded", stage: "finalize" }))).toBe(true);
        expect(registry.applyJob(makeJob({ id: "j1", paper_id: "p1", state: "succeeded", stage: "finalize" }))).toBe(false);
        expect(registry.activeJobs.value).toEqual([]);
        expect(registry.trackedJobs.value).toHaveLength(1);

        registry.track("p1", "j2", "queued");
        expect(registry.jobIdForPaper("p1")).toBe("j2");
        expect(registry.trackedJobs.value.map(job => job.jobId)).toEqual(["j2"]);
        expect(registry.applyJob(makeJob({ id: "j1", paper_id: "p1", state: "failed" }))).toBe(false);

        registry.markMissing("j2");
        expect(registry.activeJobs.value).toEqual([]);
        expect(registry.trackedJobForPaper("p1")?.missing).toBe(true);

        registry.dismiss("p1");
        expect(registry.trackedJobs.value).toEqual([]);
    });

    it("tracks multiple active jobs independently", () => {
        const registry = useIngestJobs();
        registry.track("p1", "j1", "queued");
        registry.track("p2", "j2", "fetching");
        expect(registry.activeJobs.value).toHaveLength(2);
        registry.applyJob(makeJob({ id: "j1", paper_id: "p1", state: "succeeded" }));
        expect(registry.activeJobs.value.map(job => job.jobId)).toEqual(["j2"]);
    });
});

describe("useJob polling", () => {
    it("polls queued -> running -> retrying -> succeeded, then stops and invalidates paper queries", async () => {
        vi.useFakeTimers();
        vi.setSystemTime(new Date("2026-01-01T00:00:00.000Z"));
        const registry = useIngestJobs();
        registry.track("p1", "j1", "queued");

        const responses = [
            makeJob({ id: "j1", paper_id: "p1", state: "queued", stage: "resolve", attempt_count: 0, created_at: "2026-01-01T00:00:00.000Z" }),
            makeJob({
                id: "j1",
                paper_id: "p1",
                state: "running",
                stage: "parse",
                attempt_count: 1,
                created_at: "2026-01-01T00:00:00.000Z",
                started_at: "2026-01-01T00:00:01.000Z"
            }),
            makeJob({
                id: "j1",
                paper_id: "p1",
                state: "retrying",
                stage: "embed",
                attempt_count: 1,
                last_error: "temporary upstream error",
                created_at: "2026-01-01T00:00:00.000Z",
                started_at: "2026-01-01T00:00:01.000Z",
                next_attempt_at: "2026-01-01T00:00:14.000Z"
            }),
            makeJob({
                id: "j1",
                paper_id: "p1",
                state: "succeeded",
                stage: "finalize",
                attempt_count: 2,
                created_at: "2026-01-01T00:00:00.000Z",
                started_at: "2026-01-01T00:00:01.000Z",
                finished_at: "2026-01-01T00:00:15.000Z"
            })
        ];
        let index = 0;
        const fetchMock = stubFetch(() => {
            const body = responses[Math.min(index, responses.length - 1)];
            index += 1;
            return mockResponse(body);
        });
        const queryClient = createTestQueryClient();
        const invalidateSpy = vi.spyOn(queryClient, "invalidateQueries");
        const wrapper = await mountWithPlugins(trackedJobComponent(), { queryClient });

        await vi.advanceTimersByTimeAsync(0);
        await flushPromises();
        expect(fetchMock).toHaveBeenCalledTimes(1);
        expect(wrapper.text()).toBe("queued:resolve:0");

        await vi.advanceTimersByTimeAsync(2000);
        await flushPromises();
        expect(fetchMock).toHaveBeenCalledTimes(2);
        expect(wrapper.text()).toBe("running:parse:1");

        await vi.advanceTimersByTimeAsync(2000);
        await flushPromises();
        expect(fetchMock).toHaveBeenCalledTimes(3);
        expect(wrapper.text()).toBe("retrying:embed:1");
        expect(wrapper.find("[data-error]").attributes("data-error")).toBe("");
        expect(registry.trackedJobForPaper("p1")?.state).toBe("retrying");

        // Next retry is 10s after fake now 00:00:04 (+500ms) => 10500ms.
        await vi.advanceTimersByTimeAsync(10000);
        await flushPromises();
        expect(fetchMock).toHaveBeenCalledTimes(3);
        await vi.advanceTimersByTimeAsync(500);
        await flushPromises();
        expect(fetchMock).toHaveBeenCalledTimes(4);
        expect(wrapper.text()).toBe("succeeded:finalize:2");

        expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: papersKeys.lists() });
        expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: papersKeys.detail("p1") });

        const callsAfterTerminal = fetchMock.mock.calls.length;
        const invalidationsAfterTerminal = invalidateSpy.mock.calls.length;
        await vi.advanceTimersByTimeAsync(30000);
        await flushPromises();
        expect(fetchMock.mock.calls.length).toBe(callsAfterTerminal);
        expect(invalidateSpy.mock.calls.length).toBe(invalidationsAfterTerminal);
    });

    it("stops polling on 404 and marks the tracked job missing", async () => {
        vi.useFakeTimers();
        vi.setSystemTime(new Date("2026-01-01T00:00:00.000Z"));
        const registry = useIngestJobs();
        registry.track("p1", "missing-job", "queued");
        const fetchMock = stubFetch(() => errorEnvelope(404, "not_found", "Job not found", { id: "missing-job" }));
        const wrapper = await mountWithPlugins(trackedJobComponent("missing-job"));

        await vi.advanceTimersByTimeAsync(0);
        await flushPromises();
        expect(fetchMock).toHaveBeenCalledTimes(1);
        expect(registry.trackedJobForPaper("p1")?.missing).toBe(true);
        expect(wrapper.find("[data-error]").attributes("data-error")).toBe("Job not found");

        await vi.advanceTimersByTimeAsync(20000);
        await flushPromises();
        expect(fetchMock).toHaveBeenCalledTimes(1);
    });

    it("stops polling after unmount", async () => {
        vi.useFakeTimers();
        vi.setSystemTime(new Date("2026-01-01T00:00:00.000Z"));
        const registry = useIngestJobs();
        registry.track("p1", "j1", "queued");
        const fetchMock = stubFetch(() => mockResponse(makeJob({ id: "j1", paper_id: "p1", state: "running", created_at: "2026-01-01T00:00:00.000Z" })));
        const wrapper = await mountWithPlugins(trackedJobComponent());

        await vi.advanceTimersByTimeAsync(0);
        await flushPromises();
        expect(fetchMock).toHaveBeenCalledTimes(1);

        wrapper.unmount();
        await vi.advanceTimersByTimeAsync(15000);
        await flushPromises();
        expect(fetchMock).toHaveBeenCalledTimes(1);
    });
});
