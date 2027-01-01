import { isApiError } from "@/api/client";
import type { JobState, Paper, PaperStatus } from "@/api/types";

export type IngestMode = "upload" | "url" | "identifier";

export type IngestField = IngestMode | "file" | "year" | "title" | "venue" | "abstract" | "doi" | "arxiv_id" | "openalex_id";

export interface IdentifierContradiction {
    existing?: string;
    candidate?: string;
    values?: string[];
}

export interface MappedIngestError {
    title: string;
    message: string;
    fieldErrors: Partial<Record<IngestField, string>>;
    formErrors: string[];
    conflictPaperIds: string[];
    conflictIdentifiers: Record<string, string>;
    contradictions: Record<string, IdentifierContradiction>;
    identityMismatch: boolean;
    activeJobId: string | null;
    notEligible: boolean;
    notify: boolean;
    status: number | null;
}

export interface MapApiErrorOptions {
    targetPaperId?: string;
}

export function isActivePaperStatus(status: PaperStatus): boolean {
    return status === "queued" || status === "fetching" || status === "parsing" || status === "embedding";
}

export function isTargetEligibleStatus(status: PaperStatus): boolean {
    return status === "stub" || status === "failed";
}

export function isActiveJobState(state: JobState): boolean {
    return state === "queued" || state === "running" || state === "retrying";
}

export function isTerminalJobState(state: JobState): boolean {
    return state === "succeeded" || state === "failed";
}

export function isMetadataOnlyPaper(paper: Pick<Paper, "status" | "has_pdf">): boolean {
    return paper.status === "ready" && !paper.has_pdf;
}

export function formatBytes(bytes: number): string {
    if (!Number.isFinite(bytes) || bytes < 0) return "0 B";
    if (bytes < 1024) return `${Math.trunc(bytes)} B`;
    const units = ["KB", "MB", "GB", "TB"];
    let value = bytes / 1024;
    let unitIndex = 0;
    while (value >= 1024 && unitIndex < units.length - 1) {
        value /= 1024;
        unitIndex += 1;
    }
    const rounded = value >= 10 ? Math.round(value) : Math.round(value * 10) / 10;
    return `${rounded} ${units[unitIndex]}`;
}

export function formatTimestamp(iso: string | null): string {
    if (!iso) return "—";
    const timestamp = Date.parse(iso);
    if (!Number.isFinite(timestamp)) return "—";
    return new Date(timestamp).toLocaleString();
}

const DOI_PATTERN = /^10\.\d{4,9}\/\S+$/;
const ARXIV_NEW_PATTERN = /^\d{4}\.\d{4,5}$/;
const ARXIV_OLD_PATTERN = /^[a-z]+(-[a-z]+)?(\.[a-z]{2})?\/\d{7}$/;
const OPENALEX_PATTERN = /^W\d+$/;

const DOI_PREFIXES = ["https://doi.org/", "http://doi.org/", "https://dx.doi.org/", "http://dx.doi.org/", "doi:"];
const ARXIV_PREFIXES = ["https://arxiv.org/abs/", "http://arxiv.org/abs/", "https://export.arxiv.org/abs/", "http://export.arxiv.org/abs/", "arxiv:"];
const OPENALEX_PREFIXES = ["https://openalex.org/", "http://openalex.org/", "openalex:"];

function stripOnePrefix(value: string, prefixes: readonly string[]): string {
    for (const prefix of prefixes) {
        if (value.startsWith(prefix)) return value.slice(prefix.length);
    }
    return value;
}

function normalizeDoi(value: string): string | null {
    const normalized = stripOnePrefix(value.trim().toLowerCase(), DOI_PREFIXES).trim();
    return normalized || null;
}

function normalizeArxivId(value: string): string | null {
    let normalized = stripOnePrefix(value.trim().toLowerCase(), ARXIV_PREFIXES).trim();
    normalized = normalized.replace(/\/+$/, "");
    if (normalized.endsWith(".pdf")) normalized = normalized.slice(0, -4);
    normalized = normalized.replace(/v\d+$/, "");
    return normalized || null;
}

function normalizeOpenAlexId(value: string): string | null {
    let normalized = value.trim();
    const lowered = normalized.toLowerCase();
    for (const prefix of OPENALEX_PREFIXES) {
        if (lowered.startsWith(prefix)) {
            normalized = normalized.slice(prefix.length);
            break;
        }
    }
    normalized = normalized.replace(/^\/+|\/+$/g, "").toUpperCase();
    return normalized || null;
}

function hasWhitespaceOrControl(value: string): boolean {
    for (const character of value) {
        const code = character.codePointAt(0) ?? 0;
        if (/\s/.test(character) || code < 32 || code === 127) return true;
    }
    return false;
}

export function validateHttpUrl(value: string): string | null {
    const url = value.trim();
    if (!url) return "URL must not be blank";
    if (hasWhitespaceOrControl(url)) return "URL must not contain whitespace or control characters";

    const schemeMatch = /^([a-zA-Z][a-zA-Z0-9+.-]*):/.exec(url);
    if (!schemeMatch) return "URL scheme must be http or https";
    const scheme = schemeMatch[1].toLowerCase();
    if (scheme !== "http" && scheme !== "https") return "URL scheme must be http or https";

    const rest = url.slice(schemeMatch[0].length);
    if (!rest.startsWith("//")) return "URL must include a host";
    const authority = rest.slice(2).split(/[/?#]/, 1)[0] ?? "";
    if (!authority) return "URL must include a host";
    if (authority.includes("@")) return "URL must not contain credentials";

    let parsed: URL;
    try {
        parsed = new URL(url);
    } catch {
        if (/:\/\/[^/?#]*:[^/?#]*/.test(url)) return "URL has an invalid port";
        return "URL must be a valid http or https URL";
    }
    if (parsed.protocol.toLowerCase() !== `${scheme}:`) return "URL scheme must be http or https";
    if (parsed.username !== "" || parsed.password !== "") return "URL must not contain credentials";
    if (!parsed.hostname) return "URL must include a host";
    if (parsed.port !== "") {
        const port = Number(parsed.port);
        if (!Number.isInteger(port) || port < 1 || port > 65535) return "URL has an invalid port";
    }
    return null;
}

export function validateIdentifier(value: string): string | null {
    const text = value.trim();
    if (!text) return "Identifier must not be blank";
    const lowered = text.toLowerCase();

    const doiCandidate = normalizeDoi(text);
    const looksLikeDoi =
        lowered.startsWith("doi:") ||
        lowered.startsWith("https://doi.org/") ||
        lowered.startsWith("http://doi.org/") ||
        lowered.startsWith("https://dx.doi.org/") ||
        lowered.startsWith("http://dx.doi.org/") ||
        lowered.startsWith("10.");
    if (looksLikeDoi && doiCandidate && DOI_PATTERN.test(doiCandidate)) return null;

    const arxivCandidate = normalizeArxivId(text);
    const looksLikeArxiv =
        lowered.startsWith("arxiv:") ||
        lowered.includes("arxiv.org/") ||
        (arxivCandidate !== null && (ARXIV_NEW_PATTERN.test(arxivCandidate) || ARXIV_OLD_PATTERN.test(arxivCandidate)));
    if (looksLikeArxiv && arxivCandidate && (ARXIV_NEW_PATTERN.test(arxivCandidate) || ARXIV_OLD_PATTERN.test(arxivCandidate))) return null;

    const openalexCandidate = normalizeOpenAlexId(text);
    const looksLikeOpenAlex =
        lowered.startsWith("openalex:") || lowered.includes("openalex.org/") || (openalexCandidate !== null && OPENALEX_PATTERN.test(openalexCandidate));
    if (looksLikeOpenAlex && openalexCandidate && OPENALEX_PATTERN.test(openalexCandidate)) return null;

    return "Identifier must be a DOI, arXiv ID or OpenAlex work ID";
}

export function validateFile(file: File | null | undefined): string | null {
    if (!file) return "Please choose a PDF file.";
    if (file.size <= 0) return "The PDF file is empty.";
    const isPdf = file.type === "application/pdf" || /\.pdf$/i.test(file.name);
    if (!isPdf) return "Please choose a PDF file.";
    return null;
}

export function validateYear(value: string | number | null | undefined): string | null {
    if (value === null || value === undefined) return null;
    if (typeof value === "number") {
        return Number.isInteger(value) && value >= 1 && value <= 9999 ? null : "Year must be an integer between 1 and 9999";
    }
    const trimmed = value.trim();
    if (!trimmed) return null;
    if (!/^\d+$/.test(trimmed)) return "Year must be an integer between 1 and 9999";
    const parsed = Number(trimmed);
    return Number.isInteger(parsed) && parsed >= 1 && parsed <= 9999 ? null : "Year must be an integer between 1 and 9999";
}

function getValidationErrors(details: Record<string, unknown>): { loc: unknown[]; msg: string }[] {
    const raw = details.errors;
    if (!Array.isArray(raw)) return [];
    const result: { loc: unknown[]; msg: string }[] = [];
    for (const entry of raw) {
        if (typeof entry !== "object" || entry === null) continue;
        const record = entry as Record<string, unknown>;
        const msg = typeof record.msg === "string" ? record.msg : null;
        if (!msg) continue;
        const loc = Array.isArray(record.loc) ? record.loc : [];
        result.push({ loc, msg });
    }
    return result;
}

function mapFieldName(lastSegment: unknown, mode: IngestMode): IngestField | null {
    const name = typeof lastSegment === "string" ? lastSegment : typeof lastSegment === "number" ? String(lastSegment) : "";
    if (!name) return null;
    if (name === "file" || name === "pdf") return "file";
    if (name === "value") return mode === "url" ? "url" : "identifier";
    if (name === "url" || name === "identifier") return name;
    if (name === "year" || name === "title" || name === "venue" || name === "abstract" || name === "doi" || name === "arxiv_id" || name === "openalex_id")
        return name;
    return null;
}

function conflictIdentifiersFrom(details: Record<string, unknown>): Record<string, string> {
    const raw = details.identifiers;
    if (typeof raw !== "object" || raw === null || Array.isArray(raw)) return {};
    const result: Record<string, string> = {};
    for (const [key, value] of Object.entries(raw)) {
        if (typeof value === "string") result[key] = value;
    }
    return result;
}

function conflictPaperIdsFrom(details: Record<string, unknown>): string[] {
    const raw = details.paper_ids;
    if (!Array.isArray(raw)) return [];
    return raw.filter((item): item is string => typeof item === "string");
}

function contradictionsFrom(details: Record<string, unknown>): Record<string, IdentifierContradiction> {
    const raw = details.contradictions;
    if (typeof raw !== "object" || raw === null || Array.isArray(raw)) return {};
    const result: Record<string, IdentifierContradiction> = {};
    for (const [key, value] of Object.entries(raw)) {
        if (typeof value !== "object" || value === null || Array.isArray(value)) continue;
        const record = value as Record<string, unknown>;
        const entry: IdentifierContradiction = {};
        if (typeof record.existing === "string") entry.existing = record.existing;
        if (typeof record.candidate === "string") entry.candidate = record.candidate;
        if (Array.isArray(record.values)) {
            entry.values = record.values.filter((item): item is string => typeof item === "string");
        }
        if (entry.existing !== undefined || entry.candidate !== undefined || entry.values !== undefined) {
            result[key] = entry;
        }
    }
    return result;
}

export function isIdentityMismatchMessage(message: string | null | undefined): boolean {
    if (!message) return false;
    return /identifiers (?:contradict target paper|resolve to different papers)/i.test(message);
}

export function mapApiError(error: unknown, mode: IngestMode, options: MapApiErrorOptions = {}): MappedIngestError {
    if (!isApiError(error)) {
        const message = "Could not reach the API. Is the backend running?";
        return {
            title: "Request failed",
            message,
            fieldErrors: {},
            formErrors: [message],
            conflictPaperIds: [],
            conflictIdentifiers: {},
            contradictions: {},
            identityMismatch: false,
            activeJobId: null,
            notEligible: false,
            notify: true,
            status: null
        };
    }

    const fieldErrors: Partial<Record<IngestField, string>> = {};
    const formErrors: string[] = [];
    let conflictPaperIds: string[] = [];
    let conflictIdentifiers: Record<string, string> = {};
    let contradictions: Record<string, IdentifierContradiction> = {};
    let identityMismatch = false;
    let activeJobId: string | null = null;
    let notEligible = false;
    let title = error.message;
    let notify = true;

    if (error.status === 413) {
        title = "Upload too large";
        const maxBytes = typeof error.details.max_bytes === "number" ? error.details.max_bytes : null;
        const suffix = maxBytes !== null ? ` Maximum size is ${formatBytes(maxBytes)}.` : "";
        fieldErrors.file = `${error.message}${suffix}`;
        notify = false;
    } else if (error.status === 422) {
        notify = false;
        const validationErrors = getValidationErrors(error.details);
        for (const entry of validationErrors) {
            const lastSegment = entry.loc.length > 0 ? entry.loc[entry.loc.length - 1] : undefined;
            const field = mapFieldName(lastSegment, mode);
            if (field) {
                fieldErrors[field] = fieldErrors[field] ? `${fieldErrors[field]} ${entry.msg}` : entry.msg;
            } else {
                formErrors.push(entry.msg);
            }
        }
        if (formErrors.length === 0 && Object.keys(fieldErrors).length === 0) {
            formErrors.push(error.message);
        }
    } else if (error.status === 409 && error.code === "paper_conflict") {
        const targetPaperId = options.targetPaperId;
        const parsedContradictions = contradictionsFrom(error.details);
        const rawPaperIds = conflictPaperIdsFrom(error.details);
        const rawConflictIdentifiers = conflictIdentifiersFrom(error.details);
        contradictions = parsedContradictions;
        identityMismatch =
            Object.keys(parsedContradictions).length > 0 ||
            (targetPaperId !== undefined && rawPaperIds.length > 0 && rawPaperIds.every(paperId => paperId === targetPaperId));
        if (targetPaperId !== undefined) {
            conflictPaperIds = rawPaperIds.filter(paperId => paperId !== targetPaperId);
            conflictIdentifiers = Object.fromEntries(Object.entries(rawConflictIdentifiers).filter(([, paperId]) => paperId !== targetPaperId));
            const ownerFromDetails = typeof error.details.paper_id === "string" ? error.details.paper_id : null;
            if (!identityMismatch && conflictPaperIds.length === 0 && ownerFromDetails && ownerFromDetails !== targetPaperId) {
                conflictPaperIds = [ownerFromDetails];
            }
        } else {
            conflictPaperIds = rawPaperIds;
            conflictIdentifiers = rawConflictIdentifiers;
        }
        if (identityMismatch) {
            title = "Identity mismatch";
            if (targetPaperId !== undefined) {
                formErrors.push("The source does not match this paper's existing identifiers. The paper was left unchanged.");
            }
        } else {
            title = "Conflicting identifiers";
        }
        formErrors.unshift(error.message);
        notify = true;
    } else if (error.status === 409 && error.code === "active_job") {
        title = "Active ingestion job";
        activeJobId = typeof error.details.job_id === "string" ? error.details.job_id : null;
        formErrors.push(error.message);
        notify = true;
    } else if (error.status === 409 && error.code === "paper_not_eligible") {
        title = "Paper cannot be ingested";
        notEligible = true;
        formErrors.push(error.message);
        notify = true;
    } else if (error.status === 404) {
        title = "Paper not found";
        formErrors.push(error.message);
        notify = true;
    } else if (error.status === 415) {
        title = "Unsupported request";
        formErrors.push(error.message);
        notify = true;
    } else if (error.status === 0 || error.code === "network_error") {
        title = "Request failed";
        formErrors.push(error.message);
        notify = true;
    } else {
        formErrors.push(error.message);
        notify = true;
    }

    if (formErrors.length === 0 && Object.keys(fieldErrors).length === 0) {
        formErrors.push(error.message);
    }

    return {
        title,
        message: error.message,
        fieldErrors,
        formErrors,
        conflictPaperIds,
        conflictIdentifiers,
        contradictions,
        identityMismatch,
        activeJobId,
        notEligible,
        notify,
        status: error.status
    };
}

export function paperDisplayTitle(paper: Pick<Paper, "title" | "doi" | "arxiv_id" | "openalex_id" | "external_ids">): string {
    if (paper.title && paper.title.trim()) return paper.title;
    if (paper.doi) return `DOI ${paper.doi}`;
    if (paper.arxiv_id) return `arXiv ${paper.arxiv_id}`;
    if (paper.openalex_id) return `OpenAlex ${paper.openalex_id}`;
    const sourceUrl = paper.external_ids?.source_url;
    if (typeof sourceUrl === "string" && sourceUrl) return sourceUrl;
    return "Untitled paper";
}

export function jobStateColor(state: JobState): string {
    switch (state) {
        case "queued":
            return "info";
        case "running":
            return "primary";
        case "retrying":
            return "warning";
        case "succeeded":
            return "success";
        case "failed":
        default:
            return "error";
    }
}

export function paperStatusColor(status: PaperStatus): string {
    switch (status) {
        case "stub":
            return "grey";
        case "queued":
        case "fetching":
        case "parsing":
        case "embedding":
            return "info";
        case "ready":
            return "success";
        case "failed":
        default:
            return "error";
    }
}
