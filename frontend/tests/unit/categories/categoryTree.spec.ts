import { describe, expect, it } from "vitest";
import type { CategoryTreeNode } from "@/api/types";
import { ancestorIds, categoryNameMap, descendantIds, findNode, findPath, flattenCategoryTree, flattenTree } from "@/features/categories/categoryTree";

const TREE: CategoryTreeNode[] = [
    {
        id: "c1",
        name: "Machine Learning",
        description: "ML",
        parent_id: null,
        children: [
            {
                id: "c2",
                name: "Transformers",
                description: null,
                parent_id: "c1",
                children: [{ id: "c4", name: "Attention", description: null, parent_id: "c2", children: [] }]
            },
            { id: "c3", name: "CNNs", description: null, parent_id: "c1", children: [] }
        ]
    },
    { id: "c5", name: "Systems", description: null, parent_id: null, children: [] }
];

describe("category tree helpers", () => {
    it("flattens in backend order with depth and path", () => {
        expect(flattenTree(TREE).map(item => [item.id, item.depth, item.path])).toEqual([
            ["c1", 0, "Machine Learning"],
            ["c2", 1, "Machine Learning / Transformers"],
            ["c4", 2, "Machine Learning / Transformers / Attention"],
            ["c3", 1, "Machine Learning / CNNs"],
            ["c5", 0, "Systems"]
        ]);
        expect(flattenCategoryTree(TREE)[2]).toEqual({ id: "c4", name: "Attention", depth: 2, path: "Machine Learning / Transformers / Attention" });
    });

    it("finds nodes, paths, ancestors and descendants", () => {
        expect(findNode(TREE, "c4")?.name).toBe("Attention");
        expect(findNode(TREE, "missing")).toBeNull();
        expect(findPath(TREE, "c4").map(node => node.id)).toEqual(["c1", "c2", "c4"]);
        expect(findPath(TREE, "missing")).toEqual([]);
        expect(ancestorIds(TREE, "c4")).toEqual(["c1", "c2"]);
        expect(descendantIds(findNode(TREE, "c1")!)).toEqual(["c2", "c4", "c3"]);
        expect(categoryNameMap(TREE).get("c4")).toBe("Attention");
    });
});
