import { describe, expect, it, vi } from "vitest";
import CategoryChips from "@/features/papers/components/CategoryChips.vue";
import { useNotifications } from "@/composables/useNotifications";
import { CATEGORIES } from "../../helpers/fixtures";
import { errorEnvelope, mockResponse, stubFetch } from "../../helpers/fetch";
import { mountWithPlugins } from "../../helpers/mount";

describe("CategoryChips membership", () => {
    it("adds and removes categories on a paper with 204 responses", async () => {
        const fetchMock = stubFetch((_url, init = {}) => {
            const method = (init.method ?? "GET").toUpperCase();
            if (method === "POST" || method === "DELETE") return mockResponse(undefined, { status: 204 });
            return errorEnvelope(404, "not_found", "Not found");
        });
        const wrapper = await mountWithPlugins(CategoryChips, {
            props: {
                categoryIds: ["c1"],
                categories: CATEGORIES.items,
                target: { type: "paper", id: "p1" }
            },
            stubs: { teleport: true }
        });
        expect(wrapper.find('[data-testid="category-chip-c1"]').text()).toContain("Machine Learning");

        await wrapper.find('[data-testid="add-category-button"]').trigger("click");
        await wrapper.find('[data-testid="add-category-c2"]').trigger("click");
        await vi.waitFor(() => {
            const call = fetchMock.mock.calls.find(([, init]) => init?.method === "POST");
            expect(call?.[0]).toBe("/api/v1/papers/p1/categories/c2");
            expect(call?.[1]?.body).toBeUndefined();
        });

        await vi.waitFor(() => expect(wrapper.find('[data-testid="category-chip-c1"] .v-chip__close').exists()).toBe(true));
        await wrapper.find('[data-testid="category-chip-c1"] .v-chip__close').trigger("click");
        await vi.waitFor(() =>
            expect(fetchMock.mock.calls.some(([url, init]) => init?.method === "DELETE" && url === "/api/v1/papers/p1/categories/c1")).toBe(true)
        );
    });

    it("adds and removes categories on a note and surfaces membership errors", async () => {
        const fetchMock = stubFetch((_url, init = {}) => {
            const method = (init.method ?? "GET").toUpperCase();
            if (method === "POST") return errorEnvelope(404, "not_found", "Note not found", { target: "note", id: "n1" });
            if (method === "DELETE") return mockResponse(undefined, { status: 204 });
            return errorEnvelope(404, "not_found", "Not found");
        });
        const wrapper = await mountWithPlugins(CategoryChips, {
            props: {
                categoryIds: ["c1"],
                categories: CATEGORIES.items,
                target: { type: "note", id: "n1" }
            }
        });
        await wrapper.find('[data-testid="add-category-button"]').trigger("click");
        await wrapper.find('[data-testid="add-category-c2"]').trigger("click");
        await vi.waitFor(() =>
            expect(fetchMock.mock.calls.some(([url, init]) => init?.method === "POST" && url === "/api/v1/notes/n1/categories/c2")).toBe(true)
        );
        await vi.waitFor(() => expect(useNotifications().state.current?.text).toBe("Note not found"));
        await wrapper.find('[data-testid="category-chip-c1"] .v-chip__close').trigger("click");
        await vi.waitFor(() =>
            expect(fetchMock.mock.calls.some(([url, init]) => init?.method === "DELETE" && url === "/api/v1/notes/n1/categories/c1")).toBe(true)
        );
    });

    it("renders read-only chips without controls when no target is supplied", async () => {
        const wrapper = await mountWithPlugins(CategoryChips, {
            props: { categoryIds: ["unknown"], categories: CATEGORIES.items }
        });
        const chip = wrapper.find('[data-testid="category-chip-unknown"]');
        expect(chip.text()).toContain("unknown");
        expect(chip.classes().some(name => name.includes("warning"))).toBe(true);
        expect(wrapper.find('[data-testid="add-category-button"]').exists()).toBe(false);
        expect(wrapper.find(".v-chip__close").exists()).toBe(false);
    });
});
