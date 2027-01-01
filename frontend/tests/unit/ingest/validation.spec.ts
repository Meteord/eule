import { describe, expect, it } from "vitest";
import { ApiError } from "@/api/client";
import type { JobState, PaperStatus } from "@/api/types";
import {
    formatBytes,
    formatTimestamp,
    isActiveJobState,
    isActivePaperStatus,
    isMetadataOnlyPaper,
    isTerminalJobState,
    mapApiError,
    validateFile,
    validateHttpUrl,
    validateIdentifier,
    validateYear
} from "@/features/ingest/validation";

describe("validateHttpUrl", () => {
    it.each(["https://example.org/paper.pdf", "http://example.org:8000/paper.pdf?download=1"])("accepts %s", url => {
        expect(validateHttpUrl(url)).toBeNull();
        expect(validateHttpUrl(`  ${url}  `)).toBeNull();
    });

    it.each([
        ["http://example.org/paper.pdf", null],
        ["https://example.org:443/paper.pdf", null],
        ["", "URL must not be blank"],
        ["   ", "URL must not be blank"],
        ["ftp://example.org/paper.pdf", "URL scheme must be http or https"],
        ["javascript:alert(1)", "URL scheme must be http or https"],
        ["file:///tmp/paper.pdf", "URL scheme must be http or https"],
        ["https://user:pass@example.org/paper.pdf", "URL must not contain credentials"], // pragma: allowlist secret
        ["https://example.org/with space.pdf", "URL must not contain whitespace or control characters"],
        ["//example.org/paper.pdf", "URL scheme must be http or https"],
        ["not a url", "URL must not contain whitespace or control characters"],
        ["https:///missing-host.pdf", "URL must include a host"],
        ["https://example.org:99999/paper.pdf", "URL has an invalid port"],
        ["https://example.org:0/paper.pdf", "URL has an invalid port"]
    ])("validates %j", (value, expected) => {
        expect(validateHttpUrl(value)).toBe(expected);
    });
});

describe("validateIdentifier", () => {
    it.each([
        "https://doi.org/10.1000/ABC",
        "doi: 10.1000/AbC ",
        "arXiv:2101.00001v2",
        "https://arxiv.org/abs/2101.00001.pdf",
        "hep-th/9901001v1",
        "https://openalex.org/W2741809807",
        "openalex:w2741809807",
        "2101.00001",
        "W2741809807",
        "10.1000/abc"
    ])("accepts %s", raw => {
        expect(validateIdentifier(raw)).toBeNull();
    });

    it.each(["", "   "])("rejects blank identifier %j", raw => {
        expect(validateIdentifier(raw)).toBe("Identifier must not be blank");
    });

    it.each(["not-an-id", "10.12/x", "10.123", "W", "https://example.org/paper.pdf"])("rejects %j", raw => {
        expect(validateIdentifier(raw)).toBe("Identifier must be a DOI, arXiv ID or OpenAlex work ID");
    });
});

describe("validateFile and validateYear", () => {
    it("validates PDF files", () => {
        expect(validateFile(null)).toBe("Please choose a PDF file.");
        expect(validateFile(new File(["%PDF-1.4"], "paper.pdf", { type: "application/pdf" }))).toBeNull();
        expect(validateFile(new File(["content"], "paper.PDF", { type: "" }))).toBeNull();
        expect(validateFile(new File(["content"], "notes.txt", { type: "text/plain" }))).toBe("Please choose a PDF file.");
        expect(validateFile(new File([], "empty.pdf", { type: "application/pdf" }))).toBe("The PDF file is empty.");
    });

    it("validates optional years", () => {
        expect(validateYear("")).toBeNull();
        expect(validateYear("2024")).toBeNull();
        expect(validateYear(2024)).toBeNull();
        expect(validateYear("0")).toBe("Year must be an integer between 1 and 9999");
        expect(validateYear("10000")).toBe("Year must be an integer between 1 and 9999");
        expect(validateYear("2024.5")).toBe("Year must be an integer between 1 and 9999");
        expect(validateYear("abc")).toBe("Year must be an integer between 1 and 9999");
        expect(validateYear(10000)).toBe("Year must be an integer between 1 and 9999");
    });
});

describe("status and format helpers", () => {
    it("classifies paper and job statuses", () => {
        const activePapers: PaperStatus[] = ["queued", "fetching", "parsing", "embedding"];
        const inactivePapers: PaperStatus[] = ["stub", "ready", "failed"];
        for (const status of activePapers) expect(isActivePaperStatus(status)).toBe(true);
        for (const status of inactivePapers) expect(isActivePaperStatus(status)).toBe(false);

        const activeJobs: JobState[] = ["queued", "running", "retrying"];
        const terminalJobs: JobState[] = ["succeeded", "failed"];
        for (const state of activeJobs) {
            expect(isActiveJobState(state)).toBe(true);
            expect(isTerminalJobState(state)).toBe(false);
        }
        for (const state of terminalJobs) {
            expect(isActiveJobState(state)).toBe(false);
            expect(isTerminalJobState(state)).toBe(true);
        }
    });

    it("distinguishes metadata-only ready papers from ready papers with a PDF", () => {
        expect(isMetadataOnlyPaper({ status: "ready", has_pdf: false })).toBe(true);
        expect(isMetadataOnlyPaper({ status: "ready", has_pdf: true })).toBe(false);
        expect(isMetadataOnlyPaper({ status: "failed", has_pdf: false })).toBe(false);
    });

    it("formats bytes and timestamps safely", () => {
        expect(formatBytes(512)).toBe("512 B");
        expect(formatBytes(1024)).toBe("1 KB");
        expect(formatBytes(1536)).toBe("1.5 KB");
        expect(formatBytes(52428800)).toBe("50 MB");
        expect(formatTimestamp(null)).toBe("—");
        expect(formatTimestamp("not-a-date")).toBe("—");
        expect(formatTimestamp("2026-01-01T00:00:00Z")).not.toBe("—");
    });
});

describe("mapApiError", () => {
    it("maps a 422 URL field error inline without notifying", () => {
        const error = new ApiError(422, "validation_error", "Invalid URL", {
            errors: [{ loc: ["body", "value"], msg: "URL scheme must be http or https", type: "value_error" }]
        });
        const mapped = mapApiError(error, "url");
        expect(mapped.title).toBe("Invalid URL");
        expect(mapped.fieldErrors.url).toBe("URL scheme must be http or https");
        expect(mapped.formErrors).toEqual([]);
        expect(mapped.notify).toBe(false);
    });

    it("maps 422 status and file errors by field", () => {
        const identifierError = new ApiError(422, "validation_error", "Invalid identifier", {
            errors: [{ loc: ["body", "value"], msg: "Identifier must be a DOI" }]
        });
        expect(mapApiError(identifierError, "identifier").fieldErrors.identifier).toBe("Identifier must be a DOI");

        const fileError = new ApiError(422, "validation_error", "Invalid PDF upload", {
            errors: [{ loc: ["body", "file"], msg: "File must start with %PDF-" }]
        });
        expect(mapApiError(fileError, "upload").fieldErrors.file).toBe("File must start with %PDF-");

        const yearError = new ApiError(422, "validation_error", "Request validation failed", {
            errors: [{ loc: ["body", "year"], msg: "Input should be less than or equal to 9999" }]
        });
        expect(mapApiError(yearError, "upload").fieldErrors.year).toBe("Input should be less than or equal to 9999");

        const bodyError = new ApiError(422, "validation_error", "Provide a PDF file, a URL or an identifier", {
            errors: [{ loc: ["body"], msg: "Provide multipart field 'file', 'url' or 'identifier'" }]
        });
        const mapped = mapApiError(bodyError, "upload");
        expect(mapped.formErrors).toEqual(["Provide multipart field 'file', 'url' or 'identifier'"]);
        expect(mapped.notify).toBe(false);
    });

    it("maps a 413 upload error using details.max_bytes", () => {
        const error = new ApiError(413, "payload_too_large", "PDF exceeds maximum size of 50 MiB", { max_bytes: 52428800 });
        const mapped = mapApiError(error, "upload");
        expect(mapped.notify).toBe(false);
        expect(mapped.fieldErrors.file).toContain("PDF exceeds maximum size of 50 MiB");
        expect(mapped.fieldErrors.file).toContain("50 MB");
    });

    it("maps a 409 paper conflict with conflicting paper links", () => {
        const error = new ApiError(409, "paper_conflict", "Identifiers match different papers", {
            identifiers: { doi: "p1", arxiv_id: "p2" },
            paper_ids: ["p1", "p2"]
        });
        const mapped = mapApiError(error, "upload");
        expect(mapped.title).toBe("Conflicting identifiers");
        expect(mapped.conflictPaperIds).toEqual(["p1", "p2"]);
        expect(mapped.conflictIdentifiers).toEqual({ doi: "p1", arxiv_id: "p2" });
        expect(mapped.notify).toBe(true);
        expect(mapped.formErrors).toEqual(["Identifiers match different papers"]);
    });

    it("maps network and unexpected errors with a generic message", () => {
        const mapped = mapApiError(new TypeError("Failed to fetch"), "url");
        expect(mapped.formErrors).toEqual(["Could not reach the API. Is the backend running?"]);
        expect(mapped.notify).toBe(true);
        expect(mapped.status).toBeNull();

        const networkApiError = new ApiError(0, "network_error", "Could not reach the Eule API. Is the backend running on localhost:8000?");
        expect(mapApiError(networkApiError, "url").formErrors[0]).toContain("Could not reach the Eule API");
    });
});
