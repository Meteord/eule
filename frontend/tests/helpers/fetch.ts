import { vi } from "vitest";

export interface MockResponseOptions {
    status?: number;
    statusText?: string;
    contentType?: string | null;
    jsonError?: unknown;
    blob?: Blob;
}

const DEFAULT_STATUS_TEXT: Record<number, string> = {
    201: "Created",
    204: "No Content",
    400: "Bad Request",
    404: "Not Found",
    422: "Unprocessable Entity",
    500: "Internal Server Error",
    502: "Bad Gateway",
    503: "Service Unavailable"
};

export function mockResponse(body?: unknown, options: MockResponseOptions = {}): Response {
    const status = options.status ?? 200;
    const statusText = options.statusText ?? DEFAULT_STATUS_TEXT[status] ?? "OK";
    const contentType = options.contentType === undefined ? "application/json" : options.contentType;
    const headers: Record<string, string> = {};
    if (contentType) headers["content-type"] = contentType;

    const json = vi.fn();
    if (options.jsonError !== undefined) {
        json.mockRejectedValue(options.jsonError);
    } else if (body !== undefined) {
        json.mockResolvedValue(body);
    } else {
        json.mockRejectedValue(new SyntaxError("Unexpected end of JSON input"));
    }

    const blob = vi.fn();
    if (options.blob !== undefined) {
        blob.mockResolvedValue(options.blob);
    } else {
        blob.mockRejectedValue(new TypeError("blob is not available"));
    }

    return {
        ok: status >= 200 && status < 300,
        status,
        statusText,
        headers: { get: (name: string) => headers[name.toLowerCase()] ?? null },
        json,
        blob
    } as unknown as Response;
}

export function errorEnvelope(status: number, code: string, message: string, details: Record<string, unknown> = {}): Response {
    return mockResponse({ error: { code, message, details } }, { status });
}

export function emptyPaperList() {
    return { items: [], limit: 5, offset: 0, total: 0 };
}

export function emptyCategoryList() {
    return { items: [], total: 0 };
}

export function stubFetch(handler: (url: string, init?: RequestInit) => Response | Promise<Response>) {
    const fetchMock = vi.fn(handler);
    vi.stubGlobal("fetch", fetchMock);
    return fetchMock;
}
