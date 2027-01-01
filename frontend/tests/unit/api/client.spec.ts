import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, api, apiUrl, buildSearchParams, formatApiError, isApiError, isNotFound, isValidationError } from "@/api/client";
import { errorEnvelope, mockResponse, stubFetch } from "../../helpers/fetch";

afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
});

describe("apiUrl", () => {
    it("prefixes paths with /api/v1", () => {
        expect(apiUrl("/papers/x/pdf")).toBe("/api/v1/papers/x/pdf");
        expect(apiUrl("papers")).toBe("/api/v1/papers");
    });
});

describe("buildSearchParams", () => {
    it("skips undefined and null values and repeats array parameters", () => {
        const params = buildSearchParams({
            q: "eule",
            types: ["paper", "note"],
            limit: 5,
            offset: 0,
            debug: true,
            status: undefined,
            year: null
        });
        expect(params.toString()).toBe("q=eule&types=paper&types=note&limit=5&offset=0&debug=true");
    });
});

describe("api client", () => {
    it("performs a JSON GET and serializes the path and query", async () => {
        const fetchMock = stubFetch(() => mockResponse({ items: [], limit: 5, offset: 0, total: 0 }));

        const result = await api.get("/papers", { query: { limit: 5, offset: 0, status: undefined, year: null, category: "cat/a" } });

        expect(result).toEqual({ items: [], limit: 5, offset: 0, total: 0 });
        expect(fetchMock).toHaveBeenCalledWith(
            "/api/v1/papers?limit=5&offset=0&category=cat%2Fa",
            expect.objectContaining({
                method: "GET",
                credentials: "same-origin",
                headers: expect.objectContaining({ Accept: "application/json" })
            })
        );
    });

    it("encodes path segments", async () => {
        const fetchMock = stubFetch(() => mockResponse({}));
        await api.get(`/papers/${encodeURIComponent("a/b")}`);
        expect(fetchMock.mock.calls[0][0]).toBe("/api/v1/papers/a%2Fb");
    });

    it("serializes JSON bodies and sets the content type", async () => {
        const fetchMock = stubFetch(() => mockResponse({ id: "c1", name: "ML", description: null, parent_id: null }, { status: 201 }));

        await api.post("/categories", { name: "ML" });

        const init = fetchMock.mock.calls[0][1]!;
        expect(init.method).toBe("POST");
        expect(init.body).toBe(JSON.stringify({ name: "ML" }));
        expect(init.headers).toMatchObject({ "Content-Type": "application/json" });
    });

    it("passes FormData through without a Content-Type header", async () => {
        const fetchMock = stubFetch(() => mockResponse({ id: "p1" }, { status: 201 }));
        const form = new FormData();
        form.append("title", "A paper");

        await api.post("/papers/ingest", form);

        const init = fetchMock.mock.calls[0][1]!;
        expect(init.body).toBe(form);
        expect(init.headers).not.toHaveProperty("Content-Type");
    });

    it("resolves undefined for 204 responses", async () => {
        const json = vi.fn();
        const response = {
            ok: true,
            status: 204,
            statusText: "No Content",
            headers: { get: () => null },
            json
        } as unknown as Response;
        stubFetch(() => response);

        await expect(api.delete("/categories/c1")).resolves.toBeUndefined();
        expect(json).not.toHaveBeenCalled();
    });

    it("throws a typed ApiError for an error envelope", async () => {
        stubFetch(() => errorEnvelope(404, "not_found", "Paper not found", { id: "missing" }));

        const error = await api.get("/papers/missing").catch((caught: unknown) => caught);

        expect(error).toBeInstanceOf(ApiError);
        expect(error).toMatchObject({
            status: 404,
            code: "not_found",
            message: "Paper not found",
            details: { id: "missing" }
        });
        expect(isApiError(error)).toBe(true);
        expect(isNotFound(error)).toBe(true);
        expect(isValidationError(error)).toBe(false);
    });

    it("maps validation errors with details", async () => {
        const details = { errors: [{ loc: ["body", "name"], msg: "Field required" }] };
        stubFetch(() => errorEnvelope(422, "validation_error", "Request validation failed", details));

        await expect(api.post("/categories", { name: "" })).rejects.toMatchObject({
            status: 422,
            code: "validation_error",
            message: "Request validation failed",
            details
        });
    });

    it("falls back to http_error for non-envelope error bodies", async () => {
        stubFetch(() =>
            mockResponse("Bad Gateway", {
                status: 502,
                statusText: "Bad Gateway",
                contentType: "text/html",
                jsonError: new SyntaxError("Unexpected token <")
            })
        );

        await expect(api.get("/papers")).rejects.toMatchObject({
            status: 502,
            code: "http_error",
            message: "Request failed: 502 Bad Gateway",
            details: {}
        });
    });

    it("falls back to a status-only message when statusText is empty", async () => {
        stubFetch(() => mockResponse(undefined, { status: 500, statusText: "", contentType: null }));

        await expect(api.get("/papers")).rejects.toMatchObject({
            status: 500,
            code: "http_error",
            message: "Request failed (HTTP 500)"
        });
    });

    it("throws a network_error ApiError when fetch rejects", async () => {
        const cause = new TypeError("Failed to fetch");
        stubFetch(() => Promise.reject(cause));

        const error = await api.get("/papers").catch((caught: unknown) => caught);

        expect(error).toBeInstanceOf(ApiError);
        expect(error).toMatchObject({
            status: 0,
            code: "network_error",
            message: "Could not reach the Eule API. Is the backend running on localhost:8000?"
        });
        expect((error as ApiError).cause).toBe(cause);
    });

    it("rethrows AbortError so query cancellation works", async () => {
        const abort = Object.assign(new Error("aborted"), { name: "AbortError" });
        stubFetch(() => Promise.reject(abort));

        await expect(api.get("/papers")).rejects.toBe(abort);
    });

    it("returns undefined for non-JSON success responses", async () => {
        stubFetch(() => mockResponse("ok", { contentType: "text/plain" }));
        await expect(api.get("/health")).resolves.toBeUndefined();
    });
});

describe("formatApiError", () => {
    it("returns the ApiError message", () => {
        expect(formatApiError(new ApiError(404, "not_found", "Paper not found"))).toBe("Paper not found");
    });

    it("returns the Error message or a fallback", () => {
        expect(formatApiError(new Error("Boom"))).toBe("Boom");
        expect(formatApiError(new Error(""))).toBe("Unexpected error");
        expect(formatApiError("nope")).toBe("Unexpected error");
        expect(formatApiError(null)).toBe("Unexpected error");
    });
});
