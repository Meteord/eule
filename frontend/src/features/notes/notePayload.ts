import type { NoteKind, NoteLink, NoteLinkType, NoteParent, NoteUpdateRequest, NoteResponse, NoteCreateRequest } from "@/api/types";

export interface NoteFormState {
    kind: NoteKind;
    title: string;
    body: string;
    parent: NoteParent;
    citations: string[];
    links: NoteLink[];
}

export interface NoteFormErrors {
    title?: string;
    parent?: string;
    links?: string;
    citations?: string;
}

export function uniqueStrings(values: string[]): string[] {
    const seen = new Set<string>();
    const result: string[] = [];
    for (const value of values) {
        if (!value || seen.has(value)) continue;
        seen.add(value);
        result.push(value);
    }
    return result;
}

export function uniqueLinks(links: NoteLink[]): NoteLink[] {
    const seen = new Set<string>();
    const result: NoteLink[] = [];
    for (const link of links) {
        if (!link.note_id) continue;
        const key = `${link.type}:${link.note_id}`;
        if (seen.has(key)) continue;
        seen.add(key);
        result.push({ type: link.type, note_id: link.note_id });
    }
    return result;
}

function sameParent(a: NoteParent, b: NoteParent): boolean {
    return a.type === b.type && a.id === b.id;
}

function sameSet(a: string[], b: string[]): boolean {
    const left = new Set(a);
    const right = new Set(b);
    if (left.size !== right.size) return false;
    for (const item of left) {
        if (!right.has(item)) return false;
    }
    return true;
}

function linkKey(link: NoteLink): string {
    return `${link.type}:${link.note_id}`;
}

function sameLinks(a: NoteLink[], b: NoteLink[]): boolean {
    const left = new Set(a.map(linkKey));
    const right = new Set(b.map(linkKey));
    if (left.size !== right.size) return false;
    for (const item of left) {
        if (!right.has(item)) return false;
    }
    return true;
}

export function validateNoteForm(form: NoteFormState, currentNoteId?: string): NoteFormErrors {
    const errors: NoteFormErrors = {};
    if (!form.title.trim()) errors.title = "Title is required.";
    const title = form.title.trim();
    if (title.length > 300) errors.title = "Title must be at most 300 characters.";
    if (!form.parent || !form.parent.id) errors.parent = "Choose a parent for this note.";
    if (currentNoteId && form.parent?.type === "note" && form.parent.id === currentNoteId) {
        errors.parent = "A note cannot be its own parent.";
    }
    if (currentNoteId && form.links.some(link => link.note_id === currentNoteId)) {
        errors.links = "A note cannot link to itself.";
    }
    return errors;
}

export function hasFormErrors(errors: NoteFormErrors): boolean {
    return Boolean(errors.title || errors.parent || errors.links);
}

export function buildCreatePayload(form: NoteFormState): NoteCreateRequest {
    return {
        kind: form.kind,
        title: form.title.trim(),
        body: form.body,
        parent: { type: form.parent.type, id: form.parent.id },
        citations: uniqueStrings(form.citations),
        links: uniqueLinks(form.links)
    };
}

export function buildUpdatePayload(initial: NoteResponse, form: NoteFormState, confirmReattach = false): NoteUpdateRequest {
    const payload: NoteUpdateRequest = {};

    if (form.kind !== initial.kind) payload.kind = form.kind;
    const title = form.title.trim();
    if (title !== initial.title) payload.title = title;
    if (form.body !== initial.body) payload.body = form.body;

    const parentChanged = !sameParent(form.parent, initial.parent);
    const needsReattachConfirm = initial.detached_from_type !== null && !parentChanged;
    if (parentChanged || (confirmReattach && needsReattachConfirm)) {
        payload.parent = { type: form.parent.type, id: form.parent.id };
    }

    const citations = uniqueStrings(form.citations);
    if (!sameSet(citations, initial.citations)) payload.citations = citations;

    const links = uniqueLinks(form.links);
    if (!sameLinks(links, initial.links)) payload.links = links;

    return payload;
}

export function allowedLinkTypes(): NoteLinkType[] {
    return ["SUPPORTS", "CONTRADICTS", "REFINES", "RELATED_TO"];
}

export function noteKindLabel(kind: NoteKind): string {
    switch (kind) {
        case "claim":
            return "Claim";
        case "annotation":
            return "Annotation";
        case "summary":
            return "Summary";
        default:
            return "Note";
    }
}
