import { describe, expect, it } from "vitest";
import { flushPromises } from "@vue/test-utils";
import { h } from "vue";
import { RouterView } from "vue-router";
import IngestPage from "@/pages/IngestPage.vue";
import NotFoundPage from "@/pages/NotFoundPage.vue";
import { mockResponse, stubFetch } from "../helpers/fetch";
import { createTestRouter, mountWithPlugins } from "../helpers/mount";

describe("placeholder pages", () => {
    it("renders the ingest page", async () => {
        stubFetch(() => mockResponse({ items: [], limit: 20, offset: 0, total: 0 }));
        const wrapper = await mountWithPlugins(IngestPage);
        await flushPromises();
        expect(wrapper.text()).toContain("Add papers");
        expect(wrapper.text()).toContain("PDF upload");
        expect(wrapper.text()).toContain("Your library");
    });

    it("renders the not-found page", async () => {
        const wrapper = await mountWithPlugins(NotFoundPage);
        expect(wrapper.text()).toContain("Page not found");
        expect(wrapper.text()).toContain("Back to Search");
    });

    it("renders the route placeholder for an unknown path", async () => {
        const router = createTestRouter("/does-not-exist");
        const wrapper = await mountWithPlugins(
            {
                render: () => h(RouterView)
            },
            { router }
        );
        await flushPromises();
        expect(wrapper.text()).toContain("Page not found");
    });
});
