import { afterEach, describe, expect, it, vi } from "vitest";
import { flushPromises } from "@vue/test-utils";
import NoteTree from "@/features/notes/NoteTree.vue";
import { closeNoteEditor, useNoteEditor } from "@/features/notes/useNoteEditor";
import type { NoteResponse } from "@/api/types";
import { CATEGORIES, NOTE } from "../../helpers/fixtures";
import { errorEnvelope, mockResponse, stubFetch } from "../../helpers/fetch";
import { mountWithPlugins } from "../../helpers/mount";

function parseUrl(raw: string): URL {
    return new URL(raw, "http://localhost");
}

function noteItem(overrides: Partial<NoteResponse> = {}): NoteResponse {
    return { ...NOTE, category_ids: ["c1"], rating: 4, ...overrides };
}

function createFetch(overrides: Record<string, (url: URL, init?: RequestInit) => Response | Promise<Response>> = {}, items?: () => NoteResponse[]) {
    return stubFetch((rawUrl, init = {}) => {
        const url = parseUrl(rawUrl);
        const method = (init.method ?? "GET").toUpperCase();
        const key = `${method} ${url.pathname}`;
        if (overrides[key]) return overrides[key]!(url, init);
        if (key === "GET /api/v1/categories") return mockResponse(CATEGORIES);
        if (key === "GET /api/v1/notes") {
            const parent = url.searchParams.get("parent");
            if (parent === "note:n1") {
                return mockResponse({
                    items: [noteItem({ id: "n2", title: "Child note", parent: { type: "note", id: "n1" }, links: [], citations: [] })],
                    limit: 20,
                    offset: 0,
                    total: 1
                });
            }
            const list = items ? items() : [noteItem()];
            return mockResponse({ items: list, limit: 20, offset: 0, total: list.length });
        }
        if (key === "PUT /api/v1/notes/n1/rating") return mockResponse({ relevance: 3, created_at: "2026-01-01T00:00:00Z" });
        if (key.startsWith("POST /api/v1/notes/") && key.includes("/categories/")) return mockResponse(undefined, { status: 204 });
        if (key.startsWith("DELETE /api/v1/notes/") && key.includes("/categories/")) return mockResponse(undefined, { status: 204 });
        if (key === "GET /api/v1/notes/n2") return mockResponse(noteItem({ id: "n2", title: "Child note" }));
        return errorEnvelope(404, "not_found", "Not found");
    });
}

afterEach(() => {
    closeNoteEditor();
});

describe("NoteTree", () => {
    it("renders notes, rates, adds/removes categories and expands subnotes lazily", async () => {
        const fetchMock = createFetch();
        const wrapper = await mountWithPlugins(NoteTree, {
            props: { parent: { type: "paper", id: "p1" }, categories: CATEGORIES.items, paperId: "p1", paperTitle: "Attention Is All You Need" },
            stubs: { teleport: true }
        });
        await vi.waitFor(() => expect(wrapper.find('[data-testid="note-card-n1"]').exists()).toBe(true));
        expect(wrapper.text()).toContain("Attention note");
        expect(wrapper.text()).toContain("This is a long note body about attention and transformers.");
        expect(fetchMock.mock.calls.some(([url]) => String(url).includes("parent=paper%3Ap1"))).toBe(true);

        await wrapper.find('[data-testid="note-n1-rating-3"]').trigger("click");
        await vi.waitFor(() => {
            const call = fetchMock.mock.calls.find(([, init]) => init?.method === "PUT");
            expect(call?.[0]).toBe("/api/v1/notes/n1/rating");
            expect(call?.[1]?.body).toBe(JSON.stringify({ relevance: 3 }));
        });

        await wrapper.find('[data-testid="add-category-button"]').trigger("click");
        await wrapper.find('[data-testid="add-category-c2"]').trigger("click");
        await vi.waitFor(() =>
            expect(fetchMock.mock.calls.some(([url, init]) => init?.method === "POST" && url === "/api/v1/notes/n1/categories/c2")).toBe(true)
        );

        await vi.waitFor(() => expect(wrapper.find('[data-testid="category-chip-c1"] .v-chip__close').exists()).toBe(true));
        await wrapper.find('[data-testid="category-chip-c1"] .v-chip__close').trigger("click");
        await vi.waitFor(() =>
            expect(fetchMock.mock.calls.some(([url, init]) => init?.method === "DELETE" && url === "/api/v1/notes/n1/categories/c1")).toBe(true)
        );

        expect(fetchMock.mock.calls.some(([url]) => String(url).includes("parent=note%3An1"))).toBe(false);
        await wrapper.find('[data-testid="toggle-subnotes-n1"]').trigger("click");
        await vi.waitFor(() => expect(wrapper.find('[data-testid="note-card-n2"]').exists()).toBe(true));
        expect(wrapper.text()).toContain("Child note");
        expect(fetchMock.mock.calls.some(([url]) => String(url).includes("parent=note%3An1"))).toBe(true);
    });

    it("shows detached context and opens the editor on reattach", async () => {
        const detached = noteItem({
            detached_from_type: "section",
            detached_from_id: "s9",
            detached_from_label: "Old section",
            detached_from_snapshot: "Old section snapshot"
        });
        createFetch({}, () => [detached]);
        const wrapper = await mountWithPlugins(NoteTree, {
            props: { parent: { type: "paper", id: "p1" }, categories: CATEGORIES.items, paperId: "p1" },
            stubs: { teleport: true }
        });
        await vi.waitFor(() => expect(wrapper.find('[data-testid="detached-alert"]').exists()).toBe(true));
        expect(wrapper.find('[data-testid="detached-alert"]').text()).toContain("Detached from section: Old section");
        expect(wrapper.find('[data-testid="detached-alert"]').text()).toContain("Old section snapshot");
        await wrapper.find('[data-testid="reattach-button"]').trigger("click");
        expect(useNoteEditor().state.open).toBe(true);
        expect(useNoteEditor().state.mode).toBe("edit");
        expect(useNoteEditor().state.noteId).toBe("n1");
    });

    it("deletes a leaf note and invalidates the tree", async () => {
        let deleted = false;
        const fetchMock = createFetch(
            {
                "DELETE /api/v1/notes/n1": () => {
                    deleted = true;
                    return mockResponse(undefined, { status: 204 });
                }
            },
            () => (deleted ? [] : [noteItem()])
        );
        const wrapper = await mountWithPlugins(NoteTree, {
            props: { parent: { type: "paper", id: "p1" }, categories: CATEGORIES.items, paperId: "p1" },
            stubs: { teleport: true }
        });
        await vi.waitFor(() => expect(wrapper.find('[data-testid="note-card-n1"]').exists()).toBe(true));
        await wrapper.find('[data-testid="delete-note-n1"]').trigger("click");
        await flushPromises();
        await wrapper.find('[data-testid="confirm-delete-note"]').trigger("click");
        await vi.waitFor(() => expect(fetchMock.mock.calls.some(([url, init]) => init?.method === "DELETE" && url === "/api/v1/notes/n1")).toBe(true));
        await vi.waitFor(() => expect(wrapper.find('[data-testid="note-card-n1"]').exists()).toBe(false));
    });

    it("shows the 409 child error and keeps the note when deletion is blocked", async () => {
        const fetchMock = createFetch({
            "DELETE /api/v1/notes/n1": () => errorEnvelope(409, "note_has_children", "Note has children", { id: "n1", child_ids: ["n2", "n3"] })
        });
        const wrapper = await mountWithPlugins(NoteTree, {
            props: { parent: { type: "paper", id: "p1" }, categories: CATEGORIES.items, paperId: "p1" },
            stubs: { teleport: true }
        });
        await vi.waitFor(() => expect(wrapper.find('[data-testid="note-card-n1"]').exists()).toBe(true));
        await wrapper.find('[data-testid="delete-note-n1"]').trigger("click");
        await flushPromises();
        await wrapper.find('[data-testid="confirm-delete-note"]').trigger("click");
        await vi.waitFor(() => expect(wrapper.find('[data-testid="note-delete-error"]').text()).toContain("n2, n3"));
        expect(wrapper.find('[data-testid="note-card-n1"]').exists()).toBe(true);
        expect(fetchMock.mock.calls.some(([url]) => String(url).includes("parent=note%3An1"))).toBe(false);
    });
});
