import { getValidationErrors, isApiError } from "@/api/client";

export type CategoryErrorKind = "children" | "cycle" | "self" | "not_found" | "validation" | "unknown";

export interface CategoryMutationError {
    message: string;
    fieldErrors?: Record<string, string>;
    childIds?: string[];
    kind: CategoryErrorKind;
}

function stringArray(value: unknown): string[] {
    return Array.isArray(value) ? value.filter((item): item is string => typeof item === "string") : [];
}

export function describeCategoryMutationError(error: unknown): CategoryMutationError {
    if (!isApiError(error)) {
        return {
            message: error instanceof Error && error.message ? error.message : "Could not update categories.",
            kind: "unknown"
        };
    }

    const details = error.details;
    const reason = typeof details.reason === "string" ? details.reason : null;

    if (error.status === 409 && error.code === "category_has_children") {
        const childIds = stringArray(details.child_ids);
        const suffix = childIds.length > 0 ? ` (${childIds.join(", ")})` : "";
        return {
            message: `This category still has child categories${suffix}. Delete or move them first.`,
            childIds,
            kind: "children"
        };
    }

    if (error.status === 409 && error.code === "category_hierarchy_cycle") {
        return {
            message: "Moving this category there would create a hierarchy cycle.",
            kind: "cycle"
        };
    }

    if (reason === "self_parent") {
        return {
            message: "A category cannot be its own parent.",
            fieldErrors: { parent_id: "A category cannot be its own parent." },
            kind: "self"
        };
    }

    if (error.status === 404) {
        const target = typeof details.target === "string" ? details.target : null;
        if (target === "category") {
            return { message: error.message || "Category not found.", fieldErrors: { parent_id: error.message }, kind: "not_found" };
        }
        return { message: error.message || "Category not found.", kind: "not_found" };
    }

    if (error.status === 422 && error.code === "validation_error") {
        const fieldErrors: Record<string, string> = {};
        for (const issue of getValidationErrors(error)) {
            const parts = issue.loc.map(String);
            const field = ["name", "description", "parent_id"].find(candidate => parts.includes(candidate));
            if (field && !fieldErrors[field]) fieldErrors[field] = issue.msg;
        }
        const message = Object.keys(fieldErrors).length > 0 ? "Please check the highlighted fields." : error.message || "The category is not valid.";
        return {
            message,
            fieldErrors: Object.keys(fieldErrors).length > 0 ? fieldErrors : undefined,
            kind: "validation"
        };
    }

    return { message: error.message || "Could not update categories.", kind: "unknown" };
}
