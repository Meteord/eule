import { afterEach, describe, expect, it, vi } from "vitest";
import { flushPromises } from "@vue/test-utils";
import { defineComponent, h } from "vue";
import { VApp, VSelect } from "vuetify/components";
import NoteEditorDrawer from "@/features/notes/NoteEditorDrawer.vue";
import NoteEditorHost from "@/features/notes/NoteEditorHost.vue";
import { closeNoteEditor, openCreateNote, openEditNote, useNoteEditor } from "@/features/notes/useNoteEditor";
import type { NoteResponse, SearchResponse } from "@/api/types";
import { useNotifications } from "@/composables/useNotifications";
import { CATEGORIES, NOTE, NOTE_HIT, OUTLINE, PAPER, PAPER_HIT } from "../../helpers/fixtures";
import { errorEnvelope, mockResponse, stubFetch } from "../../helpers/fetch";
import { createTestRouter, mountWithPlugins } from "../../helpers/mount";

function parseUrl(raw: string): URL {
    return new URL(raw, "http://localhost");
}

function keywordResponse(url: URL): Response {
    const types = url.searchParams.get("types");
    const q = url.searchParams.get("q") ?? "";
    const hits =
        types === "paper"
            ? [
                  {
                      ...PAPER_HIT,
                      id: "p2",
                      payload: { ...PAPER_HIT.payload, paper: { id: "p2", title: "Cited Paper", year: 2020, venue: "ICML" }, section: null }
                  }
              ]
            : [{ ...NOTE_HIT, id: "n2", payload: { ...NOTE_HIT.payload, title: "Linked note n2" } }];
    return mockResponse({ query: q, mode: "keyword", top_k: 10, offset: 0, total: hits.length, hits } satisfies SearchResponse);
}

function baseHandler(overrides: Record<string, (url: URL, init?: RequestInit) => Response | Promise<Response>> = {}) {
    return stubFetch((rawUrl, init = {}) => {
        const url = parseUrl(rawUrl);
        const method = (init.method ?? "GET").toUpperCase();
        const key = `${method} ${url.pathname}`;
        if (overrides[key]) return overrides[key]!(url, init);
        if (key === "GET /api/v1/categories") return mockResponse(CATEGORIES);
        if (key === "GET /api/v1/papers/p1/outline") return mockResponse(OUTLINE);
        if (key === "GET /api/v1/search") return keywordResponse(url);
        if (key === "GET /api/v1/papers/p2") return mockResponse({ ...PAPER, id: "p2", title: "Cited Paper" });
        if (key === "GET /api/v1/notes/n2") return mockResponse({ ...NOTE, id: "n2", title: "Linked note n2" });
        if (key === "GET /api/v1/notes/n1") return mockResponse(NOTE);
        return errorEnvelope(404, "not_found", "Not found");
    });
}

function inApp(component: unknown) {
    return defineComponent({
        name: "TestAppRoot",
        render: () => h(VApp, null, { default: () => h(component as never) })
    });
}

async function mountDrawer() {
    return mountWithPlugins(inApp(NoteEditorDrawer), { stubs: { teleport: true } });
}

async function mountHost(router: ReturnType<typeof createTestRouter>) {
    return mountWithPlugins(inApp(NoteEditorHost), { router, stubs: { teleport: true } });
}

afterEach(() => {
    closeNoteEditor();
});

describe("NoteEditorDrawer create", () => {
    it("validates blank titles and sends kind, markdown body, parent, citations and links", async () => {
        let createdBody: unknown;
        const fetchMock = baseHandler({
            "POST /api/v1/notes": (_url, init) => {
                createdBody = JSON.parse(String(init?.body));
                return mockResponse({ ...NOTE, id: "nnew", title: "My new note" }, { status: 201 });
            }
        });
        openCreateNote({ parent: { type: "paper", id: "p1" }, label: "Paper: Attention", paperId: "p1", paperTitle: "Attention Is All You Need" });
        const wrapper = await mountDrawer();
        await flushPromises();
        expect(wrapper.text()).toContain("New note");
        expect(wrapper.find('[data-testid="parent-option-paper-p1"]').exists()).toBe(true);

        await wrapper.find('[data-testid="note-save"]').trigger("click");
        await vi.waitFor(() => expect(wrapper.text()).toContain("Title is required."));
        expect(fetchMock.mock.calls.some(([, init]) => init?.method === "POST")).toBe(false);

        await wrapper.find('[data-testid="note-title"] input').setValue("My new note");
        await wrapper.find('[data-testid="markdown-input"] textarea').setValue("**bold** and <script>alert(1)</script>");

        const kind = wrapper.findComponent(VSelect);
        kind.vm.$emit("update:modelValue", "claim");
        await flushPromises();

        await wrapper.find('[data-testid="markdown-tab-preview"]').trigger("click");
        await flushPromises();
        expect(wrapper.find('[data-testid="markdown-preview"] strong').text()).toBe("bold");
        expect(wrapper.find('[data-testid="markdown-preview"] script').exists()).toBe(false);
        expect(wrapper.find('[data-testid="markdown-preview"]').text()).toContain("<script>alert(1)</script>");

        await wrapper.find('[data-testid="markdown-tab-write"]').trigger("click");
        await wrapper.find('[data-testid="add-citation"]').trigger("click");
        const citationInput = wrapper.find('[data-testid="citation-picker"] [data-testid="entity-picker-input"] input');
        await citationInput.setValue("p2");
        await vi.waitFor(() => expect(wrapper.find('[data-testid="picker-option-p2"]').exists()).toBe(true), { timeout: 1500 });
        await wrapper.find('[data-testid="picker-option-p2"]').trigger("click");
        expect(wrapper.find('[data-testid="citation-chip-p2"]').exists()).toBe(true);

        await wrapper.find('[data-testid="add-link"]').trigger("click");
        const linkInput = wrapper.find('[data-testid="links-editor"] [data-testid="entity-picker-input"] input');
        await linkInput.setValue("n2");
        await vi.waitFor(() => expect(wrapper.find('[data-testid="picker-option-n2"]').exists()).toBe(true), { timeout: 1500 });
        await wrapper.find('[data-testid="picker-option-n2"]').trigger("click");
        await flushPromises();

        await wrapper.find('[data-testid="note-save"]').trigger("click");
        await vi.waitFor(() => expect(createdBody).toBeDefined());
        await vi.waitFor(() => expect(useNoteEditor().state.open).toBe(false));
        expect(createdBody).toEqual({
            kind: "claim",
            title: "My new note",
            body: "**bold** and <script>alert(1)</script>",
            parent: { type: "paper", id: "p1" },
            citations: ["p2"],
            links: [{ type: "RELATED_TO", note_id: "n2" }]
        });
    });

    it("defaults the parent to the section context and posts it", async () => {
        let createdBody: unknown;
        baseHandler({
            "POST /api/v1/notes": (_url, init) => {
                createdBody = JSON.parse(String(init?.body));
                return mockResponse({ ...NOTE, id: "n2" }, { status: 201 });
            }
        });
        openCreateNote({ parent: { type: "section", id: "s1" }, label: "Section: Introduction", paperId: "p1", paperTitle: "Attention" });
        const wrapper = await mountDrawer();
        await flushPromises();
        expect(wrapper.find('[data-testid="parent-option-section-s1"]').exists()).toBe(true);
        await wrapper.find('[data-testid="note-title"] input').setValue("Section note");
        await wrapper.find('[data-testid="note-save"]').trigger("click");
        await vi.waitFor(() => expect(createdBody).toBeDefined());
        expect(createdBody).toMatchObject({ parent: { type: "section", id: "s1" }, title: "Section note" });
    });

    it("blocks self-links through the picker or client guard", async () => {
        openEditNote({ ...NOTE, links: [{ type: "RELATED_TO", note_id: "n1" }] });
        const wrapper = await mountDrawer();
        await flushPromises();
        await wrapper.find('[data-testid="note-save"]').trigger("click");
        await vi.waitFor(() => expect(wrapper.find('[data-testid="links-error"]').text()).toContain("A note cannot link to itself."));
    });
});

describe("NoteEditorDrawer edit and error handling", () => {
    it("sends only changed fields and shows mapped 409 cycle errors without closing", async () => {
        let patchBody: unknown;
        baseHandler({
            "PATCH /api/v1/notes/n1": (_url, init) => {
                patchBody = JSON.parse(String(init?.body));
                return errorEnvelope(409, "note_hierarchy_cycle", "Cycle", { id: "n1", parent_id: "n2" });
            }
        });
        openEditNote(NOTE);
        const wrapper = await mountDrawer();
        await flushPromises();
        await wrapper.find('[data-testid="note-title"] input').setValue("Renamed note");
        await wrapper.find('[data-testid="note-save"]').trigger("click");
        await vi.waitFor(() => expect(patchBody).toEqual({ title: "Renamed note" }));
        await vi.waitFor(() => expect(wrapper.find('[data-testid="note-editor-error"]').text()).toContain("hierarchy cycle"));
        expect(useNoteEditor().state.open).toBe(true);
        expect((wrapper.find('[data-testid="note-title"] input').element as HTMLInputElement).value).toBe("Renamed note");
    });

    it("maps 422 self_link and 404 linked_note errors to the links field", async () => {
        baseHandler({
            "PATCH /api/v1/notes/n1": () => errorEnvelope(422, "validation_error", "Invalid", { reason: "self_link" })
        });
        openEditNote(NOTE);
        const wrapper = await mountDrawer();
        await flushPromises();
        await wrapper.find('[data-testid="note-title"] input').setValue("Changed");
        await wrapper.find('[data-testid="note-save"]').trigger("click");
        await vi.waitFor(() => expect(wrapper.find('[data-testid="links-error"]').text()).toContain("A note cannot link to itself."));
        expect(wrapper.find('[data-testid="note-editor-error"]').text()).toContain("A note cannot link to itself.");
        expect(useNoteEditor().state.open).toBe(true);

        closeNoteEditor();
        baseHandler({
            "PATCH /api/v1/notes/n1": () => errorEnvelope(404, "not_found", "Linked note not found: n9", { target: "linked_note", id: "n9" })
        });
        openEditNote(NOTE);
        const second = await mountDrawer();
        await flushPromises();
        await second.find('[data-testid="note-title"] input').setValue("Changed again");
        await second.find('[data-testid="note-save"]').trigger("click");
        await vi.waitFor(() => expect(second.find('[data-testid="links-error"]').text()).toContain("Linked note not found"));
        expect(useNoteEditor().state.open).toBe(true);
    });

    it("does not send parent on normal edits but sends it on explicit reattach confirmation", async () => {
        const bodies: unknown[] = [];
        baseHandler({
            "PATCH /api/v1/notes/n1": (_url, init) => {
                bodies.push(JSON.parse(String(init?.body)));
                return mockResponse({ ...NOTE, detached_from_type: null });
            }
        });
        const detached: NoteResponse = {
            ...NOTE,
            detached_from_type: "section",
            detached_from_id: "s9",
            detached_from_label: "Old section",
            detached_from_snapshot: "Old section snapshot"
        };

        openEditNote(detached);
        const wrapper = await mountDrawer();
        await flushPromises();
        expect(wrapper.find('[data-testid="detached-alert"]').text()).toContain("Old section");
        await wrapper.find('[data-testid="note-title"] input').setValue("Edited title");
        await wrapper.find('[data-testid="note-save"]').trigger("click");
        await vi.waitFor(() => expect(bodies).toHaveLength(1));
        expect(bodies[0]).toEqual({ title: "Edited title" });
        await vi.waitFor(() => expect(useNoteEditor().state.open).toBe(false));

        openEditNote(detached);
        const second = await mountDrawer();
        await flushPromises();
        await second.find('[data-testid="note-title"] input').setValue("Edited title");
        const checkbox = second.find('[data-testid="confirm-reattach"] input');
        expect(checkbox.exists()).toBe(true);
        await checkbox.setValue(true);
        await flushPromises();
        await second.find('[data-testid="note-save"]').trigger("click");
        await vi.waitFor(() => expect(bodies).toHaveLength(2));
        expect(bodies[1]).toEqual({ title: "Edited title", parent: { type: "paper", id: "p1" } });
    });
});

describe("NoteEditorHost deep links", () => {
    it("loads a note from ?note= and opens the editor", async () => {
        baseHandler();
        const router = createTestRouter("/papers/p1?note=n1");
        await mountHost(router);
        await vi.waitFor(() => expect(useNoteEditor().state.open).toBe(true));
        expect(useNoteEditor().state.noteId).toBe("n1");
        expect(useNoteEditor().state.initialNote?.title).toBe("Attention note");
        expect(router.currentRoute.value.query.note).toBe("n1");
    });

    it("shows an error and clears ?note= for a missing note", async () => {
        baseHandler({
            "GET /api/v1/notes/missing": () => errorEnvelope(404, "not_found", "Note not found", { id: "missing" })
        });
        const router = createTestRouter("/?note=missing");
        await mountHost(router);
        await vi.waitFor(() => expect(useNotifications().state.current?.text).toBe("Note not found"));
        expect(useNoteEditor().state.open).toBe(false);
        await vi.waitFor(() => expect(router.currentRoute.value.query.note).toBeUndefined());
    });

    it("syncs the route query when editing a note and clears it on close", async () => {
        const router = createTestRouter("/papers/p1?tab=notes");
        await mountHost(router);
        openEditNote(NOTE);
        await vi.waitFor(() => expect(router.currentRoute.value.query.note).toBe("n1"));
        expect(router.currentRoute.value.query.tab).toBe("notes");
        closeNoteEditor();
        await vi.waitFor(() => expect(router.currentRoute.value.query.note).toBeUndefined());
        expect(router.currentRoute.value.query.tab).toBe("notes");
    });
});
