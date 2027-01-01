import { afterEach, describe, expect, it, vi } from "vitest";
import { flushPromises } from "@vue/test-utils";
import PaperDetailPage from "@/pages/PaperDetailPage.vue";
import { closeNoteEditor, useNoteEditor } from "@/features/notes/useNoteEditor";
import type { NoteResponse } from "@/api/types";
import { CATEGORIES, FIGURE, NOTE, noteList, OUTLINE, PAPER, SECTION } from "../../helpers/fixtures";
import { errorEnvelope, mockResponse, stubFetch } from "../../helpers/fetch";
import { createTestRouter, mountWithPlugins } from "../../helpers/mount";

function parseUrl(raw: string): URL {
    return new URL(raw, "http://localhost");
}

function noteForParent(parent: string): NoteResponse {
    if (parent === "section:s1") {
        return { ...NOTE, id: "ns1", title: "Section note", parent: { type: "section", id: "s1" }, category_ids: ["c1"] };
    }
    if (parent === "figure:f1") {
        return { ...NOTE, id: "nf1", title: "Figure note", parent: { type: "figure", id: "f1" }, category_ids: ["c1"] };
    }
    return { ...NOTE, category_ids: ["c1"] };
}

function createFetch() {
    return stubFetch((rawUrl, init = {}) => {
        const url = parseUrl(rawUrl);
        const method = (init.method ?? "GET").toUpperCase();
        const key = `${method} ${url.pathname}`;
        if (key === "GET /api/v1/papers/p1") return mockResponse(PAPER);
        if (key === "GET /api/v1/categories") return mockResponse(CATEGORIES);
        if (key === "GET /api/v1/papers/p1/outline") return mockResponse(OUTLINE);
        if (key === "GET /api/v1/sections/s1") return mockResponse(SECTION);
        if (key === "GET /api/v1/figures/f1") return mockResponse(FIGURE);
        if (key === "GET /api/v1/figures/f1/image") {
            return mockResponse(undefined, { contentType: "image/png", blob: new Blob(["image"], { type: "image/png" }) });
        }
        if (key === "GET /api/v1/notes") {
            const parent = url.searchParams.get("parent") ?? "paper:p1";
            const limit = Number(url.searchParams.get("limit") ?? "20");
            const offset = Number(url.searchParams.get("offset") ?? "0");
            return mockResponse(noteList({ items: [noteForParent(parent)], limit, offset, total: 1 }));
        }
        if (key === "HEAD /api/v1/papers/p1/pdf") return mockResponse(undefined, { status: 200, contentType: "application/pdf" });
        if (key.startsWith("POST /api/v1/papers/p1/categories/")) return mockResponse(undefined, { status: 204 });
        if (key.startsWith("DELETE /api/v1/papers/p1/categories/")) return mockResponse(undefined, { status: 204 });
        return errorEnvelope(404, "not_found", "Not found");
    });
}

async function mountPaper(path: string) {
    const router = createTestRouter(path);
    const wrapper = await mountWithPlugins(PaperDetailPage, { router, props: { id: "p1" }, stubs: { teleport: true } });
    return { router, wrapper };
}

afterEach(() => {
    closeNoteEditor();
});

describe("PaperDetailPage notes integration", () => {
    it("opens the editor from the paper notes tab with a paper parent context", async () => {
        createFetch();
        const { wrapper } = await mountPaper("/papers/p1?tab=notes");
        await vi.waitFor(() => expect(wrapper.find('[data-testid="note-card-n1"]').exists()).toBe(true));
        await wrapper.find('[data-testid="new-note-button"]').trigger("click");
        expect(useNoteEditor().state.open).toBe(true);
        expect(useNoteEditor().state.mode).toBe("create");
        expect(useNoteEditor().state.context?.parent).toEqual({ type: "paper", id: "p1" });
        expect(useNoteEditor().state.context?.paperId).toBe("p1");
    });

    it("loads per-section notes lazily and opens a section-parented note editor", async () => {
        const fetchMock = createFetch();
        const { wrapper } = await mountPaper("/papers/p1");
        await vi.waitFor(() => expect(wrapper.find('[data-testid="anchor-notes-section-s1"]').exists()).toBe(true));
        expect(fetchMock.mock.calls.some(([url]) => String(url).includes("parent=section%3As1"))).toBe(false);

        const anchor = wrapper.find('[data-testid="anchor-notes-section-s1"]');
        const notesButton = anchor.findAll("button").find(button => button.text().trim() === "Notes");
        await notesButton!.trigger("click");
        await vi.waitFor(() => expect(wrapper.text()).toContain("Section note"));
        expect(fetchMock.mock.calls.some(([url]) => String(url).includes("parent=section%3As1"))).toBe(true);

        const addButton = anchor.findAll("button").find(button => button.text().trim() === "Add note");
        await addButton!.trigger("click");
        expect(useNoteEditor().state.open).toBe(true);
        expect(useNoteEditor().state.context?.parent).toEqual({ type: "section", id: "s1" });
        expect(useNoteEditor().state.context?.paperId).toBe("p1");
    });

    it("adds and removes categories on the paper from the header", async () => {
        const fetchMock = createFetch();
        const { wrapper } = await mountPaper("/papers/p1");
        await vi.waitFor(() => expect(wrapper.find('[data-testid="add-category-button"]').exists()).toBe(true));
        await wrapper.find('[data-testid="add-category-button"]').trigger("click");
        await wrapper.find('[data-testid="add-category-c2"]').trigger("click");
        await vi.waitFor(() =>
            expect(fetchMock.mock.calls.some(([url, init]) => init?.method === "POST" && url === "/api/v1/papers/p1/categories/c2")).toBe(true)
        );
        await vi.waitFor(() => expect(wrapper.find('[data-testid="category-chip-c1"] .v-chip__close').exists()).toBe(true));
        await wrapper.find('[data-testid="category-chip-c1"] .v-chip__close').trigger("click");
        await vi.waitFor(() =>
            expect(fetchMock.mock.calls.some(([url, init]) => init?.method === "DELETE" && url === "/api/v1/papers/p1/categories/c1")).toBe(true)
        );
    });

    it("shows per-figure notes in the figure dialog and opens a figure-parented editor", async () => {
        createFetch();
        const { wrapper } = await mountPaper("/papers/p1?figure=f1");
        await vi.waitFor(() => expect(wrapper.find('[data-testid="anchor-notes-figure-f1"]').exists()).toBe(true));
        const anchor = wrapper.find('[data-testid="anchor-notes-figure-f1"]');
        const addButton = anchor.findAll("button").find(button => button.text().trim() === "Add note");
        await addButton!.trigger("click");
        await flushPromises();
        expect(useNoteEditor().state.open).toBe(true);
        expect(useNoteEditor().state.context?.parent).toEqual({ type: "figure", id: "f1" });
    });
});
