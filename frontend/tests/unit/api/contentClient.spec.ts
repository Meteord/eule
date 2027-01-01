import { describe, expect, it } from "vitest";
import { ApiError, api, fetchContentBlob, getFieldErrors, getValidationErrors, headPaperPdf, isContentUrl, search } from "@/api/client";
import { errorEnvelope, mockResponse, stubFetch } from "../../helpers/fetch";

describe("search client", () => {
    it("serializes query params and omits undefined filters", async () => {
        const fetchMock = stubFetch(() => mockResponse({ query: "attention", mode: "hybrid", top_k: 10, offset: 20, total: 20, hits: [] }));
        await search({
            q: "attention",
            types: ["paper", "note"],
            top_k: 10,
            offset: 20,
            category: "c1",
            year_from: 2015,
            year_to: 2020,
            author: "vaswani",
            paper_id: "p1",
            section_kind: "introduction",
            debug: true
        });
        const url = new URL(fetchMock.mock.calls[0][0], "http://localhost");
        expect(url.pathname).toBe("/api/v1/search");
        expect(url.searchParams.get("q")).toBe("attention");
        expect(url.searchParams.getAll("types")).toEqual(["paper", "note"]);
        expect(url.searchParams.get("top_k")).toBe("10");
        expect(url.searchParams.get("offset")).toBe("20");
        expect(url.searchParams.get("category")).toBe("c1");
        expect(url.searchParams.get("year_from")).toBe("2015");
        expect(url.searchParams.get("year_to")).toBe("2020");
        expect(url.searchParams.get("author")).toBe("vaswani");
        expect(url.searchParams.get("paper_id")).toBe("p1");
        expect(url.searchParams.get("section_kind")).toBe("introduction");
        expect(url.searchParams.get("debug")).toBe("true");
    });

    it("preserves explicit null in PATCH bodies and omits absent fields", async () => {
        const fetchMock = stubFetch(() => mockResponse({ id: "p1" }));
        await api.patch("/papers/p1", { title: null });
        expect(fetchMock.mock.calls[0][1]?.body).toBe(JSON.stringify({ title: null }));
        expect(JSON.parse(fetchMock.mock.calls[0][1]?.body as string)).not.toHaveProperty("venue");
    });

    it("throws the API error envelope for a 502 embedding error", async () => {
        stubFetch(() => errorEnvelope(502, "embedding_error", "Query embedding failed for space 'text'", { space: "text" }));
        await expect(search({ q: "attention" })).rejects.toMatchObject({
            status: 502,
            code: "embedding_error",
            message: "Query embedding failed for space 'text'"
        });
    });
});

describe("headPaperPdf", () => {
    it("resolves on a successful HEAD without reading a body", async () => {
        const fetchMock = stubFetch(() => mockResponse(undefined, { status: 200, contentType: "application/pdf" }));
        await expect(headPaperPdf("p/1")).resolves.toBeUndefined();
        expect(fetchMock).toHaveBeenCalledWith("/api/v1/papers/p%2F1/pdf", expect.objectContaining({ method: "HEAD", credentials: "same-origin" }));
    });

    it("parses the error envelope for missing blobs", async () => {
        stubFetch(() => errorEnvelope(404, "not_found", "PDF not available"));
        await expect(headPaperPdf("p1")).rejects.toMatchObject({ status: 404, code: "not_found", message: "PDF not available" });
    });
});

describe("fetchContentBlob", () => {
    it("fetches a content URL as a Blob", async () => {
        const blob = new Blob(["image"], { type: "image/png" });
        stubFetch(() => mockResponse(undefined, { contentType: "image/png", blob }));
        await expect(fetchContentBlob("/api/v1/figures/f1/image")).resolves.toBe(blob);
    });

    it("parses error envelopes for missing content", async () => {
        stubFetch(() => errorEnvelope(502, "blob_store_error", "Blob storage read failed"));
        const error = await fetchContentBlob("/api/v1/figures/f1/image").catch((caught: unknown) => caught);
        expect(error).toBeInstanceOf(ApiError);
        expect(error).toMatchObject({ status: 502, code: "blob_store_error", message: "Blob storage read failed" });
    });

    it("rejects non-API and traversal URLs before fetching", async () => {
        const fetchMock = stubFetch(() => mockResponse({}));
        expect(isContentUrl("https://example.com/a.png")).toBe(false);
        expect(isContentUrl("/api/v1/../blob")).toBe(false);
        expect(isContentUrl("/api/v1/figures/f1/image")).toBe(true);
        await expect(fetchContentBlob("/blobs/abc")).rejects.toMatchObject({ code: "invalid_content_url" });
        await expect(fetchContentBlob("https://example.com/a.png")).rejects.toMatchObject({ code: "invalid_content_url" });
        expect(fetchMock).not.toHaveBeenCalled();
    });

    it("maps network failures to a safe ApiError", async () => {
        stubFetch(() => Promise.reject(new TypeError("Failed to fetch")));
        await expect(fetchContentBlob("/api/v1/figures/f1/image")).rejects.toMatchObject({ status: 0, code: "network_error" });
    });
});

describe("validation error helpers", () => {
    it("extracts issues and maps fields", () => {
        const error = new ApiError(422, "validation_error", "Request validation failed", {
            errors: [
                { loc: ["body", "title"], msg: "String should have at least 1 character" },
                { loc: ["body", "year"], msg: "Input should be less than or equal to 9999" }
            ]
        });
        expect(getValidationErrors(error)).toHaveLength(2);
        expect(getFieldErrors(error)).toEqual({
            title: ["String should have at least 1 character"],
            year: ["Input should be less than or equal to 9999"]
        });
        expect(getValidationErrors(new Error("plain"))).toEqual([]);
    });
});
