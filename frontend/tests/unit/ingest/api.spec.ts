import { afterEach, describe, expect, it, vi } from "vitest";
import { ingestPaper, reingestPaper } from "@/api/ingest";
import { fetchJob, jobPollInterval } from "@/api/jobs";
import { listPapers } from "@/api/papers";
import { papersKeys } from "@/api/queryKeys";
import type { JobResponse } from "@/api/types";
import { mockResponse, stubFetch } from "../../helpers/fetch";
import { makeJob } from "../../helpers/fixtures";

afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
});

describe("ingest API payloads", () => {
    it("sends multipart uploads with the file field, non-empty metadata and no explicit Content-Type", async () => {
        const fetchMock = stubFetch(() => mockResponse({ paper_id: "p1", job_id: "j1", status: "queued", outcome: "created" }, { status: 202 }));

        const result = await ingestPaper({
            mode: "upload",
            file: new File(["%PDF-1.4"], "paper.pdf", { type: "application/pdf" }),
            metadata: {
                title: "  A title  ",
                venue: "    ",
                year: 2024,
                abstract: "",
                doi: "10.1000/abc"
            }
        });

        expect(result).toEqual({ paper_id: "p1", job_id: "j1", status: "queued", outcome: "created" });
        const [url, init] = fetchMock.mock.calls[0];
        expect(url).toBe("/api/v1/papers/ingest");
        expect(init?.method).toBe("POST");
        expect(init?.headers).not.toHaveProperty("Content-Type");
        expect(init?.body).toBeInstanceOf(FormData);
        const form = init?.body as FormData;
        const file = form.get("file") as File;
        expect(file.name).toBe("paper.pdf");
        expect(form.get("title")).toBe("A title");
        expect(form.get("year")).toBe("2024");
        expect(form.get("doi")).toBe("10.1000/abc");
        expect(form.has("venue")).toBe(false);
        expect(form.has("abstract")).toBe(false);
    });

    it("sends trimmed JSON bodies for URL and identifier modes", async () => {
        const fetchMock = stubFetch(url => mockResponse({ paper_id: url.includes("reingest") ? "p1" : "p2", job_id: "j2", status: "queued" }, { status: 202 }));

        await ingestPaper({ mode: "url", value: "  https://example.org/paper.pdf  " });
        expect(fetchMock.mock.calls[0][0]).toBe("/api/v1/papers/ingest");
        expect(fetchMock.mock.calls[0][1]?.body).toBe(JSON.stringify({ source: "url", value: "https://example.org/paper.pdf" }));
        expect(fetchMock.mock.calls[0][1]?.headers).toMatchObject({ "Content-Type": "application/json" });

        await ingestPaper({ mode: "identifier", value: "  doi:10.1000/abc " });
        expect(fetchMock.mock.calls[1][1]?.body).toBe(JSON.stringify({ source: "identifier", value: "doi:10.1000/abc" }));

        await reingestPaper("p/1");
        expect(fetchMock.mock.calls[2][0]).toBe("/api/v1/papers/p%2F1/reingest");
        expect(fetchMock.mock.calls[2][1]?.method).toBe("POST");
        expect(fetchMock.mock.calls[2][1]?.body).toBeUndefined();
    });
});

describe("jobs and papers API calls", () => {
    it("fetches a job by encoded id", async () => {
        const fetchMock = stubFetch(() => mockResponse(makeJob()));
        const job = await fetchJob("job/1");
        expect(job.id).toBe("job-1");
        expect(fetchMock.mock.calls[0][0]).toBe("/api/v1/jobs/job%2F1");
    });

    it("lists papers with only defined query params", async () => {
        const fetchMock = stubFetch(() => mockResponse({ items: [], limit: 20, offset: 0, total: 0 }));
        await listPapers({ limit: 20, offset: 40, status: "failed", year: 2024 });
        const url = new URL(fetchMock.mock.calls[0][0], "http://localhost");
        expect(url.pathname).toBe("/api/v1/papers");
        expect(url.searchParams.get("limit")).toBe("20");
        expect(url.searchParams.get("offset")).toBe("40");
        expect(url.searchParams.get("status")).toBe("failed");
        expect(url.searchParams.get("year")).toBe("2024");

        await listPapers({ limit: 10, offset: 0, status: null, year: null });
        const second = new URL(fetchMock.mock.calls[1][0], "http://localhost");
        expect(second.searchParams.has("status")).toBe(false);
        expect(second.searchParams.has("year")).toBe(false);
    });

    it("builds stable normalized papers query keys", () => {
        expect(papersKeys.list({ limit: 20, offset: 0 })).toEqual(papersKeys.list({ limit: 20, offset: 0, status: null, year: null }));
        expect(papersKeys.list({ limit: 2, offset: 0, status: "failed", year: 2024 })).toEqual([
            "papers",
            "list",
            { limit: 2, offset: 0, status: "failed", year: 2024 }
        ]);
    });
});

describe("jobPollInterval", () => {
    const now = Date.parse("2026-01-01T00:00:30.000Z");

    it("stops polling for terminal or missing jobs", () => {
        expect(jobPollInterval(null, now)).toBe(false);
        expect(jobPollInterval(makeJob({ state: "succeeded" }), now)).toBe(false);
        expect(jobPollInterval(makeJob({ state: "failed" }), now)).toBe(false);
    });

    it("uses age-based backoff for queued and running jobs", () => {
        const base: Partial<JobResponse> = { created_at: "2026-01-01T00:00:00.000Z" };
        expect(jobPollInterval(makeJob({ ...base, state: "queued" }), Date.parse("2026-01-01T00:00:30.000Z"))).toBe(2000);
        expect(jobPollInterval(makeJob({ ...base, state: "running" }), Date.parse("2026-01-01T00:02:00.000Z"))).toBe(5000);
        expect(jobPollInterval(makeJob({ ...base, state: "running" }), Date.parse("2026-01-01T00:11:00.000Z"))).toBe(10000);
        expect(
            jobPollInterval(
                makeJob({ state: "running", created_at: "2026-01-01T00:00:00.000Z", started_at: "2026-01-01T00:09:30.000Z" }),
                Date.parse("2026-01-01T00:10:00.000Z")
            )
        ).toBe(2000);
    });

    it("schedules retrying jobs just after next_attempt_at within sane bounds", () => {
        expect(jobPollInterval(makeJob({ state: "retrying", next_attempt_at: "2026-01-01T00:00:40.000Z" }), Date.parse("2026-01-01T00:00:30.000Z"))).toBe(
            10500
        );
        expect(jobPollInterval(makeJob({ state: "retrying", next_attempt_at: "2026-01-01T00:00:29.000Z" }), Date.parse("2026-01-01T00:00:30.000Z"))).toBe(2000);
        expect(jobPollInterval(makeJob({ state: "retrying", next_attempt_at: "2026-01-01T00:05:00.000Z" }), Date.parse("2026-01-01T00:00:30.000Z"))).toBe(
            15000
        );
        expect(jobPollInterval(makeJob({ state: "retrying", next_attempt_at: null, created_at: "2026-01-01T00:00:10.000Z" }), now)).toBe(2000);
        expect(jobPollInterval(makeJob({ state: "queued", created_at: "not-a-date" }), now)).toBe(2000);
    });
});
