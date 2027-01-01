import { describe, expect, it } from "vitest";
import { ApiError } from "@/api/client";
import { describeNoteMutationError } from "@/features/notes/errors";
import { describeCategoryMutationError } from "@/features/categories/errors";

describe("describeNoteMutationError", () => {
    it("maps note_has_children to a readable message with child ids", () => {
        const described = describeNoteMutationError(new ApiError(409, "note_has_children", "Note has children", { id: "n1", child_ids: ["n2", "n3"] }));
        expect(described.kind).toBe("children");
        expect(described.childIds).toEqual(["n2", "n3"]);
        expect(described.message).toContain("n2, n3");
        expect(described.message).not.toContain("[object Object]");
    });

    it("maps hierarchy cycles and self-links/self-parents", () => {
        expect(describeNoteMutationError(new ApiError(409, "note_hierarchy_cycle", "cycle", { id: "n1", parent_id: "n2" })).kind).toBe("cycle");
        const selfLink = describeNoteMutationError(new ApiError(422, "validation_error", "Invalid", { reason: "self_link" }));
        expect(selfLink.message).toBe("A note cannot link to itself.");
        expect(selfLink.fieldErrors?.links).toBeDefined();
        const selfParent = describeNoteMutationError(new ApiError(422, "validation_error", "Invalid", { reason: "self_parent" }));
        expect(selfParent.message).toBe("A note cannot be its own parent.");
        expect(selfParent.fieldErrors?.parent).toBeDefined();
    });

    it("maps missing targets and validation fields", () => {
        const linked = describeNoteMutationError(new ApiError(404, "not_found", "Linked note not found: n9", { target: "linked_note", id: "n9" }));
        expect(linked.kind).toBe("not_found");
        expect(linked.message).toContain("Linked note not found");
        expect(linked.fieldErrors?.links).toContain("Linked note not found");
        const parent = describeNoteMutationError(new ApiError(404, "not_found", "Parent target not found: p9", { target: "parent", id: "p9" }));
        expect(parent.fieldErrors?.parent).toBeDefined();
        const validation = describeNoteMutationError(
            new ApiError(422, "validation_error", "Request validation failed", {
                errors: [
                    { loc: ["body", "title"], msg: "Title is required" },
                    { loc: ["body", "links", 0, "note_id"], msg: "Linked note not found" }
                ]
            })
        );
        expect(validation.kind).toBe("validation");
        expect(validation.fieldErrors?.title).toBe("Title is required");
        expect(validation.fieldErrors?.links).toBe("Linked note not found");
    });

    it("falls back safely for unknown errors", () => {
        expect(describeNoteMutationError(new Error("Boom")).message).toBe("Boom");
        expect(describeNoteMutationError(null).message).toBe("Could not save the note.");
    });
});

describe("describeCategoryMutationError", () => {
    it("maps child conflicts", () => {
        const described = describeCategoryMutationError(
            new ApiError(409, "category_has_children", "Category has children", { id: "c1", child_ids: ["c2", "c3"] })
        );
        expect(described.kind).toBe("children");
        expect(described.childIds).toEqual(["c2", "c3"]);
        expect(described.message).toContain("c2, c3");
    });

    it("maps cycles, self parents, missing targets and validation errors", () => {
        expect(describeCategoryMutationError(new ApiError(409, "category_hierarchy_cycle", "cycle")).message).toContain("hierarchy cycle");
        const self = describeCategoryMutationError(new ApiError(422, "validation_error", "Invalid", { reason: "self_parent" }));
        expect(self.kind).toBe("self");
        expect(self.fieldErrors?.parent_id).toBeDefined();
        const missing = describeCategoryMutationError(new ApiError(404, "not_found", "Category not found: c9", { target: "category", id: "c9" }));
        expect(missing.kind).toBe("not_found");
        expect(missing.fieldErrors?.parent_id).toBeDefined();
        const validation = describeCategoryMutationError(
            new ApiError(422, "validation_error", "Request validation failed", { errors: [{ loc: ["body", "name"], msg: "Name required" }] })
        );
        expect(validation.fieldErrors?.name).toBe("Name required");
    });
});
