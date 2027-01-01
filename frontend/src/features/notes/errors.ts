import { getValidationErrors, isApiError } from "@/api/client";

export type NoteErrorKind = "children" | "cycle" | "self" | "not_found" | "validation" | "unknown";

export interface NoteMutationError {
    message: string;
    fieldErrors?: Record<string, string>;
    childIds?: string[];
    kind: NoteErrorKind;
}

function stringArray(value: unknown): string[] {
    return Array.isArray(value) ? value.filter((item): item is string => typeof item === "string") : [];
}

const NOTE_FIELDS = new Set(["kind", "title", "body", "parent", "citations", "links"]);

function validationFieldMessage(loc: (string | number)[]): string | null {
    const parts = loc.map(String);
    for (let index = parts.length - 1; index >= 0; index -= 1) {
        const part = parts[index];
        if (NOTE_FIELDS.has(part)) return part;
    }
    return null;
}

export function describeNoteMutationError(error: unknown): NoteMutationError {
    if (!isApiError(error)) {
        return {
            message: error instanceof Error && error.message ? error.message : "Could not save the note.",
            kind: "unknown"
        };
    }

    const details = error.details;
    const reason = typeof details.reason === "string" ? details.reason : null;

    if (error.status === 409 && error.code === "note_has_children") {
        const childIds = stringArray(details.child_ids);
        const suffix = childIds.length > 0 ? ` (${childIds.join(", ")})` : "";
        return {
            message: `This note still has child notes${suffix}. Move or delete them first.`,
            childIds,
            kind: "children"
        };
    }

    if (error.status === 409 && error.code === "note_hierarchy_cycle") {
        return {
            message: "Moving this note under that note would create a hierarchy cycle.",
            kind: "cycle"
        };
    }

    if (reason === "self_parent" || reason === "self_link") {
        return {
            message: reason === "self_parent" ? "A note cannot be its own parent." : "A note cannot link to itself.",
            fieldErrors: reason === "self_parent" ? { parent: "A note cannot be its own parent." } : { links: "A note cannot link to itself." },
            kind: "self"
        };
    }

    if (error.status === 404) {
        const target = typeof details.target === "string" ? details.target : null;
        if (target === "parent") {
            return { message: error.message || "Parent target not found.", fieldErrors: { parent: error.message }, kind: "not_found" };
        }
        if (target === "citation") {
            return { message: error.message || "Citation paper not found.", fieldErrors: { citations: error.message }, kind: "not_found" };
        }
        if (target === "linked_note") {
            return { message: error.message || "Linked note not found.", fieldErrors: { links: error.message }, kind: "not_found" };
        }
        return { message: error.message || "Note not found.", kind: "not_found" };
    }

    if (error.status === 422 && error.code === "validation_error") {
        const fieldErrors: Record<string, string> = {};
        const issues = getValidationErrors(error);
        for (const issue of issues) {
            const field = validationFieldMessage(issue.loc);
            if (field && !fieldErrors[field]) fieldErrors[field] = issue.msg;
        }
        const message = Object.keys(fieldErrors).length > 0 ? "Please check the highlighted fields." : error.message || "The note is not valid.";
        return {
            message,
            fieldErrors: Object.keys(fieldErrors).length > 0 ? fieldErrors : undefined,
            kind: "validation"
        };
    }

    return { message: error.message || "Could not save the note.", kind: "unknown" };
}
