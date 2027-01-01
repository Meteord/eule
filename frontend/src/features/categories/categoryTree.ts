import type { CategoryTreeNode } from "@/api/types";

export interface FlatCategory {
    id: string;
    name: string;
    depth: number;
    path: string;
}

export interface FlatCategoryNode extends FlatCategory {
    node: CategoryTreeNode;
    parentId: string | null;
}

export function flattenTree(nodes: CategoryTreeNode[], depth = 0, parentPath = "", parentId: string | null = null): FlatCategoryNode[] {
    const result: FlatCategoryNode[] = [];
    for (const node of nodes) {
        const path = parentPath ? `${parentPath} / ${node.name}` : node.name;
        result.push({ id: node.id, name: node.name, depth, path, node, parentId });
        if (node.children.length > 0) {
            result.push(...flattenTree(node.children, depth + 1, path, node.id));
        }
    }
    return result;
}

export function flattenCategoryTree(nodes: CategoryTreeNode[], depth = 0, parentPath = ""): FlatCategory[] {
    return flattenTree(nodes, depth, parentPath).map(({ id, name, depth: itemDepth, path }) => ({ id, name, depth: itemDepth, path }));
}

export function findNode(nodes: CategoryTreeNode[], id: string): CategoryTreeNode | null {
    for (const node of nodes) {
        if (node.id === id) return node;
        const child = findNode(node.children, id);
        if (child) return child;
    }
    return null;
}

export function findPath(nodes: CategoryTreeNode[], id: string): CategoryTreeNode[] {
    for (const node of nodes) {
        if (node.id === id) return [node];
        const childPath = findPath(node.children, id);
        if (childPath.length > 0) return [node, ...childPath];
    }
    return [];
}

export function ancestorIds(nodes: CategoryTreeNode[], id: string): string[] {
    const path = findPath(nodes, id);
    return path.slice(0, -1).map(node => node.id);
}

export function descendantIds(node: CategoryTreeNode): string[] {
    const result: string[] = [];
    const visit = (children: CategoryTreeNode[]) => {
        for (const child of children) {
            result.push(child.id);
            visit(child.children);
        }
    };
    visit(node.children);
    return result;
}

export function categoryNameMap(nodes: CategoryTreeNode[]): Map<string, string> {
    const map = new Map<string, string>();
    const visit = (items: CategoryTreeNode[]) => {
        for (const node of items) {
            map.set(node.id, node.name);
            visit(node.children);
        }
    };
    visit(nodes);
    return map;
}
