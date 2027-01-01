import { describe, expect, it, vi } from "vitest";
import { flushPromises } from "@vue/test-utils";
import App from "@/App.vue";
import { emptyCategoryList, emptyPaperList, mockResponse, stubFetch } from "../helpers/fetch";
import { createTestRouter, mountWithPlugins } from "../helpers/mount";

describe("AppShell", () => {
    it("renders navigation links and navigates between placeholder pages", async () => {
        stubFetch(url => {
            if (url.startsWith("/api/v1/papers")) return mockResponse(emptyPaperList());
            if (url === "/api/v1/categories") return mockResponse(emptyCategoryList());
            return mockResponse({}, { status: 404 });
        });
        const router = createTestRouter("/");
        const wrapper = await mountWithPlugins(App, { router });
        await flushPromises();

        const labels = wrapper.findAll("a").map(link => link.text().trim());
        expect(labels).toEqual(expect.arrayContaining(["Eule", "Search", "Ingest", "Categories"]));
        expect(wrapper.text()).toContain("Search");
        expect(wrapper.text()).toContain("Search papers, notes and figures");

        const clickNav = async (label: string) => {
            const link = wrapper.findAll("a").find(candidate => candidate.text().trim() === label);
            expect(link, `nav link ${label}`).toBeDefined();
            await link!.trigger("click", { button: 0 });
            await flushPromises();
        };

        await clickNav("Ingest");
        await vi.waitFor(() => expect(router.currentRoute.value.name).toBe("ingest"));
        expect(wrapper.text()).toContain("Add papers");

        await clickNav("Categories");
        await vi.waitFor(() => expect(router.currentRoute.value.name).toBe("categories"));
        expect(wrapper.text()).toContain("Category tree");

        await clickNav("Search");
        await vi.waitFor(() => expect(router.currentRoute.value.name).toBe("search"));
        expect(wrapper.text()).toContain("Search papers, notes and figures");
    });
});
