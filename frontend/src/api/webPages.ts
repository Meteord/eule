import { api } from "./client";

export type WebPageStatus = "stub" | "queued" | "fetching" | "extracting" | "embedding" | "ready" | "failed";

export interface WebPageSection {
    id: string;
    title: string;
    order: number;
    level: number | null;
    text: string;
}

export interface WebPage {
    id: string;
    url: string;
    title: string | null;
    description: string | null;
    site_name: string | null;
    author: string | null;
    published_at: string | null;
    final_url: string | null;
    canonical_url: string | null;
    language: string | null;
    fetched_at: string | null;
    status: WebPageStatus;
    ingest_error: string | null;
    has_content: boolean;
    sections: WebPageSection[];
}

export interface WebPageIngestResponse {
    page_id: string;
    job_id: string;
    status: WebPageStatus;
    outcome: string;
}

export function createWebPage(url: string): Promise<WebPageIngestResponse> {
    return api.post<WebPageIngestResponse>("/web-pages", { url });
}

export function getWebPage(id: string, signal?: AbortSignal): Promise<WebPage> {
    return api.get<WebPage>(`/web-pages/${encodeURIComponent(id)}`, { signal });
}

export function refreshWebPage(id: string): Promise<WebPageIngestResponse> {
    return api.post<WebPageIngestResponse>(`/web-pages/${encodeURIComponent(id)}/refresh`);
}

export function isActiveWebPageStatus(status: WebPageStatus): boolean {
    return ["queued", "fetching", "extracting", "embedding"].includes(status);
}
