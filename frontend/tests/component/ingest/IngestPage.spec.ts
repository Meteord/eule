import { describe, expect, it, vi } from "vitest";
import { flushPromises } from "@vue/test-utils";
import IngestPage from "@/pages/IngestPage.vue";
import { mockResponse, stubFetch } from "../../helpers/fetch";
import { makeJob, makePaper } from "../../helpers/fixtures";
import { mountWithPlugins } from "../../helpers/mount";

describe("IngestPage", () => {
    it("submits a URL, links to the paper, monitors the job and resets with Add another", async () => {
        let ingested = false;
        const paper = makePaper({ id: "p1", title: "New paper", status: "queued", has_pdf: false, source: "url" });
        const fetchMock = stubFetch((url, init) => {
            if (url === "/api/v1/papers/ingest" && init?.method === "POST") {
                ingested = true;
                return mockResponse({ paper_id: "p1", job_id: "j1", status: "queued" }, { status: 202 });
            }
            if (url === "/api/v1/jobs/j1") {
                return mockResponse(makeJob({ id: "j1", paper_id: "p1", state: "succeeded", stage: "finalize", finished_at: "2026-01-01T00:00:05.000Z" }));
            }
            if (url === "/api/v1/papers/p1") {
                return mockResponse(paper);
            }
            if (url.startsWith("/api/v1/papers?")) {
                return mockResponse({ items: ingested ? [paper] : [], limit: 20, offset: 0, total: ingested ? 1 : 0 });
            }
            return mockResponse({}, { status: 404 });
        });
        const wrapper = await mountWithPlugins(IngestPage, { initialRoute: "/ingest" });
        await vi.waitFor(() => expect(wrapper.text()).toContain("No papers yet"));

        const urlModeButton = wrapper.findAll("button").find(button => button.text().includes("URL"));
        await urlModeButton!.trigger("click");
        await flushPromises();
        await wrapper.find('[data-field="url"] input').setValue("https://example.org/paper.pdf");
        await wrapper.find("form").trigger("submit");
        await flushPromises();

        await vi.waitFor(() => expect(wrapper.find("[data-ingest-result]").exists()).toBe(true));
        const resultPanel = wrapper.find("[data-ingest-result]");
        expect(resultPanel.text()).toContain("New paper");
        expect(
            resultPanel
                .findAll("a")
                .find(link => link.text() === "Open paper")
                ?.attributes("href")
        ).toBe("/papers/p1");

        await vi.waitFor(() => expect(wrapper.find("[data-job-card]").exists()).toBe(true));
        expect(wrapper.find("[data-job-card]").text()).toContain("succeeded");
        expect(wrapper.find("[data-job-card]").text()).toContain("Stage: finalize");
        await vi.waitFor(() => expect(wrapper.text()).toContain("New paper"));
        expect(fetchMock.mock.calls.some(([url]) => url === "/api/v1/papers/p1")).toBe(true);

        const addAnother = wrapper.findAll("button").find(button => button.text() === "Add another");
        await addAnother!.trigger("click");
        await flushPromises();
        expect(wrapper.find("[data-ingest-result]").exists()).toBe(false);
        expect(wrapper.find('[data-field="url"]').exists()).toBe(false);
        expect(wrapper.text()).toContain("Drop a PDF here or choose a file");
    });
});
