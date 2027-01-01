import { describe, expect, it } from "vitest";
import { ingestPaperTarget } from "@/api/ingest";
import { ApiError } from "@/api/client";
import { isIdentityMismatchMessage, mapApiError } from "@/features/ingest/validation";
import { mockResponse, stubFetch } from "../../helpers/fetch";

describe("ingestPaperTarget", () => {
    it("posts JSON and multipart sources to the encoded paper ingest endpoint", async () => {
        const fetchMock = stubFetch(() => mockResponse({ paper_id: "p/1", job_id: "j1", status: "queued" }, { status: 202 }));

        await ingestPaperTarget("p/1", { mode: "identifier", value: "  arXiv:2101.00001  " });
        expect(fetchMock.mock.calls[0][0]).toBe("/api/v1/papers/p%2F1/ingest");
        expect(fetchMock.mock.calls[0][1]?.body).toBe(JSON.stringify({ source: "identifier", value: "arXiv:2101.00001" }));

        await ingestPaperTarget("p/1", {
            mode: "upload",
            file: new File(["%PDF-1.4"], "paper.pdf", { type: "application/pdf" }),
            metadata: { title: "Uploaded" }
        });
        expect(fetchMock.mock.calls[1][0]).toBe("/api/v1/papers/p%2F1/ingest");
        const form = fetchMock.mock.calls[1][1]?.body as FormData;
        expect(form).toBeInstanceOf(FormData);
        expect((form.get("file") as File).name).toBe("paper.pdf");
        expect(form.get("title")).toBe("Uploaded");
    });
});

describe("targeted mapApiError", () => {
    it("links identifiers owned by another paper without treating them as a mismatch", () => {
        const error = new ApiError(409, "paper_conflict", "Identifiers resolve to different papers: doi=10.1000/owned -> owner", {
            identifiers: { "doi=10.1000/owned": "owner" },
            paper_ids: ["owner"],
            paper_id: "owner",
            target_paper_id: "target"
        });
        const mapped = mapApiError(error, "identifier", { targetPaperId: "target" });
        expect(mapped.title).toBe("Conflicting identifiers");
        expect(mapped.identityMismatch).toBe(false);
        expect(mapped.conflictPaperIds).toEqual(["owner"]);
        expect(mapped.conflictIdentifiers).toEqual({ "doi=10.1000/owned": "owner" });
        expect(mapped.formErrors[0]).toContain("Identifiers resolve to different papers");
    });

    it("maps contradictions with the target to an identity mismatch and keeps explanations", () => {
        const error = new ApiError(409, "paper_conflict", "Identifiers contradict target paper target: doi=10.1000/other", {
            identifiers: { "doi=10.1000/other": "target" },
            paper_ids: ["target"],
            paper_id: "target",
            target_paper_id: "target",
            contradictions: { doi: { existing: "10.1000/existing", candidate: "10.1000/other" } }
        });
        const mapped = mapApiError(error, "identifier", { targetPaperId: "target" });
        expect(mapped.title).toBe("Identity mismatch");
        expect(mapped.identityMismatch).toBe(true);
        expect(mapped.conflictPaperIds).toEqual([]);
        expect(mapped.conflictIdentifiers).toEqual({});
        expect(mapped.contradictions).toEqual({ doi: { existing: "10.1000/existing", candidate: "10.1000/other" } });
        expect(mapped.formErrors.join(" ")).toContain("The paper was left unchanged");
    });

    it("maps active job, ineligible target and runtime mismatch messages", () => {
        const active = mapApiError(new ApiError(409, "active_job", "Paper already has an active ingestion job", { paper_id: "p1", job_id: "j9" }), "url", {
            targetPaperId: "p1"
        });
        expect(active.title).toBe("Active ingestion job");
        expect(active.activeJobId).toBe("j9");
        expect(active.identityMismatch).toBe(false);

        const ineligible = mapApiError(
            new ApiError(409, "paper_not_eligible", "Only stub or failed papers can be targeted for ingestion", {
                paper_id: "p1",
                status: "ready"
            }),
            "url",
            { targetPaperId: "p1" }
        );
        expect(ineligible.notEligible).toBe(true);
        expect(ineligible.title).toBe("Paper cannot be ingested");

        expect(isIdentityMismatchMessage("Identifiers contradict target paper p1: doi=10.1000/other")).toBe(true);
        expect(isIdentityMismatchMessage("Identifiers resolve to different papers: doi=10.1000/x -> p2")).toBe(true);
        expect(isIdentityMismatchMessage("Download failed")).toBe(false);
        expect(isIdentityMismatchMessage(null)).toBe(false);
    });
});
