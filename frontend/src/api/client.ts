import type { SearchParams, SearchResponse } from "./types";

export const API_BASE = "/api/v1";

export type QueryValue = string | number | boolean | null | undefined | readonly (string | number | boolean)[];

export type QueryParams = Record<string, QueryValue>;

export interface RequestOptions {
    query?: QueryParams;
    signal?: AbortSignal;
    headers?: Record<string, string>;
}

export class ApiError extends Error {
    constructor(
        public readonly status: number,
        public readonly code: string,
        message: string,
        public readonly details: Record<string, unknown> = {},
        options?: { cause?: unknown }
    ) {
        super(message, options);
        this.name = "ApiError";
    }
}

export function isApiError(error: unknown): error is ApiError {
    return error instanceof ApiError;
}

export function isNotFound(error: unknown): boolean {
    return isApiError(error) && error.status === 404;
}

export function isValidationError(error: unknown): boolean {
    return isApiError(error) && error.status === 422;
}

export function formatApiError(error: unknown): string {
    if (error instanceof ApiError) return error.message;
    if (error instanceof Error) return error.message || "Unexpected error";
    return "Unexpected error";
}

export function apiUrl(path: string): string {
    return `${API_BASE}${path.startsWith("/") ? path : `/${path}`}`;
}

export interface ValidationIssue {
    loc: (string | number)[];
    msg: string;
    type?: string;
}

export function getValidationErrors(error: unknown): ValidationIssue[] {
    if (!isApiError(error)) return [];
    const raw = error.details.errors;
    if (!Array.isArray(raw)) return [];
    const issues: ValidationIssue[] = [];
    for (const item of raw) {
        if (typeof item !== "object" || item === null) continue;
        const record = item as Record<string, unknown>;
        if (typeof record.msg !== "string") continue;
        const loc = Array.isArray(record.loc) ? record.loc.filter((part): part is string | number => typeof part === "string" || typeof part === "number") : [];
        issues.push({ loc, msg: record.msg, type: typeof record.type === "string" ? record.type : undefined });
    }
    return issues;
}

export function getFieldErrors(error: unknown): Record<string, string[]> {
    const result: Record<string, string[]> = {};
    for (const issue of getValidationErrors(error)) {
        const last = issue.loc[issue.loc.length - 1];
        if (typeof last !== "string") continue;
        const field = last === "value_error" ? String(issue.loc[issue.loc.length - 2] ?? "") : last;
        if (!field) continue;
        (result[field] ??= []).push(issue.msg);
    }
    return result;
}

export function buildSearchParams(query?: QueryParams): URLSearchParams {
    const params = new URLSearchParams();
    if (!query) return params;
    for (const [key, value] of Object.entries(query)) {
        if (value === undefined || value === null) continue;
        if (Array.isArray(value)) {
            for (const item of value) {
                params.append(key, String(item));
            }
        } else {
            params.append(key, String(value));
        }
    }
    return params;
}

function isRecord(value: unknown): value is Record<string, unknown> {
    return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isErrorEnvelope(value: unknown): value is { error: { code: string; message: string; details?: Record<string, unknown> } } {
    if (!isRecord(value) || !isRecord(value.error)) return false;
    const { code, message, details } = value.error;
    if (typeof code !== "string" || typeof message !== "string") return false;
    return details === undefined || isRecord(details);
}

function isAbortError(error: unknown): boolean {
    return typeof error === "object" && error !== null && "name" in error && (error as { name?: unknown }).name === "AbortError";
}

function hasHeader(headers: Record<string, string>, name: string): boolean {
    const target = name.toLowerCase();
    return Object.keys(headers).some(key => key.toLowerCase() === target);
}

async function parseErrorResponse(response: Response): Promise<ApiError> {
    const fallbackMessage = response.statusText ? `Request failed: ${response.status} ${response.statusText}` : `Request failed (HTTP ${response.status})`;
    let body: unknown;
    try {
        body = await response.json();
    } catch {
        body = undefined;
    }
    if (isErrorEnvelope(body)) {
        return new ApiError(response.status, body.error.code, body.error.message, body.error.details ?? {});
    }
    return new ApiError(response.status, "http_error", fallbackMessage);
}

async function request<T>(method: string, path: string, body?: unknown, options: RequestOptions = {}): Promise<T> {
    const params = buildSearchParams(options.query).toString();
    const url = `${apiUrl(path)}${params ? `?${params}` : ""}`;
    const headers: Record<string, string> = { Accept: "application/json", ...options.headers };
    let requestBody: BodyInit | undefined;

    if (body !== undefined && body !== null) {
        const isFormData = typeof FormData !== "undefined" && body instanceof FormData;
        const isUrlSearchParams = typeof URLSearchParams !== "undefined" && body instanceof URLSearchParams;
        const isBlob = typeof Blob !== "undefined" && body instanceof Blob;
        if (isFormData || isUrlSearchParams || isBlob || typeof body === "string") {
            requestBody = body as BodyInit;
        } else {
            if (!hasHeader(headers, "content-type")) headers["Content-Type"] = "application/json";
            requestBody = JSON.stringify(body);
        }
    }

    let response: Response;
    try {
        response = await fetch(url, {
            method,
            headers,
            body: requestBody,
            signal: options.signal,
            credentials: "same-origin"
        });
    } catch (error) {
        if (isAbortError(error)) throw error;
        throw new ApiError(0, "network_error", "Could not reach the Eule API. Is the backend running on localhost:8000?", {}, { cause: error });
    }

    if (!response.ok) {
        throw await parseErrorResponse(response);
    }

    if (response.status === 204) {
        return undefined as T;
    }

    const contentType = response.headers.get("content-type") ?? "";
    if (!contentType.includes("application/json")) {
        return undefined as T;
    }

    return (await response.json()) as T;
}

export const api = {
    get<T>(path: string, options?: RequestOptions): Promise<T> {
        return request<T>("GET", path, undefined, options);
    },
    post<T>(path: string, body?: unknown, options?: RequestOptions): Promise<T> {
        return request<T>("POST", path, body, options);
    },
    patch<T>(path: string, body?: unknown, options?: RequestOptions): Promise<T> {
        return request<T>("PATCH", path, body, options);
    },
    put<T>(path: string, body?: unknown, options?: RequestOptions): Promise<T> {
        return request<T>("PUT", path, body, options);
    },
    delete(path: string, options?: RequestOptions): Promise<void> {
        return request<void>("DELETE", path, undefined, options);
    }
};

export function search(params: SearchParams, signal?: AbortSignal): Promise<SearchResponse> {
    return api.get<SearchResponse>("/search", { query: params, signal });
}

export async function headPaperPdf(id: string, signal?: AbortSignal): Promise<void> {
    let response: Response;
    try {
        response = await fetch(apiUrl(`/papers/${encodeURIComponent(id)}/pdf`), {
            method: "HEAD",
            headers: { Accept: "application/pdf" },
            signal,
            credentials: "same-origin"
        });
    } catch (error) {
        if (isAbortError(error)) throw error;
        throw new ApiError(0, "network_error", "Could not reach the Eule API. Is the backend running on localhost:8000?", {}, { cause: error });
    }
    if (!response.ok) {
        throw await parseErrorResponse(response);
    }
}

export function isContentUrl(url: string): boolean {
    return (
        typeof url === "string" && url.startsWith(`${API_BASE}/`) && !url.startsWith("//") && !url.includes("\\") && !url.includes("..") && !/[\r\n]/.test(url)
    );
}

export async function fetchContentBlob(url: string, signal?: AbortSignal): Promise<Blob> {
    if (!isContentUrl(url)) {
        throw new ApiError(400, "invalid_content_url", "Content URL is not a valid Eule API content endpoint");
    }
    let response: Response;
    try {
        response = await fetch(url, {
            headers: { Accept: "image/*,application/octet-stream" },
            signal,
            credentials: "same-origin"
        });
    } catch (error) {
        if (isAbortError(error)) throw error;
        throw new ApiError(0, "network_error", "Could not reach the Eule API. Is the backend running on localhost:8000?", {}, { cause: error });
    }
    if (!response.ok) {
        throw await parseErrorResponse(response);
    }
    return response.blob();
}
