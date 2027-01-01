import { afterEach, describe, expect, it, vi } from "vitest";
import { flushPromises } from "@vue/test-utils";
import IngestForm from "@/features/ingest/components/IngestForm.vue";
import { useIngestJobs } from "@/features/ingest/useIngestJobs";
import { useNotifications } from "@/composables/useNotifications";
import { errorEnvelope, mockResponse, stubFetch } from "../../helpers/fetch";
import { mountWithPlugins } from "../../helpers/mount";

afterEach(() => {
    vi.restoreAllMocks();
});

async function chooseFile(wrapper: Awaited<ReturnType<typeof mountWithPlugins>>, file: File) {
    const input = wrapper.find("[data-file-input]");
    Object.defineProperty(input.element, "files", { value: [file], configurable: true });
    await input.trigger("change");
    await flushPromises();
}

function dropFiles(wrapper: Awaited<ReturnType<typeof mountWithPlugins>>, files: File[]) {
    const zone = wrapper.find("[data-drop-zone]");
    const event = new Event("drop", { bubbles: true, cancelable: true });
    Object.defineProperty(event, "dataTransfer", { value: { files }, configurable: true });
    zone.element.dispatchEvent(event);
}

async function switchMode(wrapper: Awaited<ReturnType<typeof mountWithPlugins>>, label: string) {
    const button = wrapper.findAll("button").find(candidate => candidate.text().includes(label));
    expect(button, `mode button ${label}`).toBeDefined();
    await button!.trigger("click");
    await flushPromises();
}

describe("IngestForm", () => {
    it("accepts a PDF from the file picker, shows it and clears it", async () => {
        const wrapper = await mountWithPlugins(IngestForm);
        const file = new File(["%PDF-1.4"], "paper.pdf", { type: "application/pdf" });
        await chooseFile(wrapper, file);

        expect(wrapper.find("[data-selected-file]").text()).toContain("paper.pdf");
        expect(wrapper.find("[data-selected-file]").text()).toContain("8 B");
        const submit = wrapper.find("[data-submit]");
        expect(submit.attributes("disabled")).toBeUndefined();

        await wrapper
            .findAll("button")
            .find(button => button.attributes("aria-label") === "Remove selected file")!
            .trigger("click");
        await flushPromises();
        expect(wrapper.find("[data-selected-file]").exists()).toBe(false);
        expect(wrapper.find("[data-submit]").attributes("disabled")).toBeDefined();
    });

    it("rejects multiple files, non-PDF files and dropped files with inline errors", async () => {
        const wrapper = await mountWithPlugins(IngestForm);
        const pdf = new File(["%PDF-1.4"], "paper.pdf", { type: "application/pdf" });

        dropFiles(wrapper, [pdf, new File(["%PDF-1.4"], "two.pdf", { type: "application/pdf" })]);
        await flushPromises();
        expect(wrapper.text()).toContain("Only one PDF can be uploaded at a time");
        expect(wrapper.find("[data-selected-file]").exists()).toBe(false);

        dropFiles(wrapper, [new File(["hello"], "notes.txt", { type: "text/plain" })]);
        await flushPromises();
        expect(wrapper.text()).toContain("Please choose a PDF file.");

        dropFiles(wrapper, [pdf]);
        await flushPromises();
        expect(wrapper.find("[data-selected-file]").text()).toContain("paper.pdf");
    });

    it("submits an upload with metadata, disables controls while pending and emits success", async () => {
        let resolveFetch!: (response: Response) => void;
        const fetchMock = stubFetch(
            () =>
                new Promise<Response>(resolve => {
                    resolveFetch = resolve;
                })
        );
        const wrapper = await mountWithPlugins(IngestForm);
        const file = new File(["%PDF-1.4"], "paper.pdf", { type: "application/pdf" });
        await chooseFile(wrapper, file);
        await wrapper.find('[data-field="title"] input').setValue("Uploaded title");
        await wrapper.find('[data-field="venue"] input').setValue("   ");
        await wrapper.find('[data-field="year"] input').setValue("2024");

        await wrapper.find("form").trigger("submit");
        await flushPromises();
        expect(fetchMock).toHaveBeenCalledTimes(1);
        const [url, init] = fetchMock.mock.calls[0];
        expect(url).toBe("/api/v1/papers/ingest");
        const form = init?.body as FormData;
        expect(form).toBeInstanceOf(FormData);
        expect((form.get("file") as File).name).toBe("paper.pdf");
        expect(form.get("title")).toBe("Uploaded title");
        expect(form.get("year")).toBe("2024");
        expect(form.has("venue")).toBe(false);

        expect(wrapper.find("[data-submit]").attributes("disabled")).toBeDefined();
        expect(wrapper.find("[data-submit]").text()).toContain("Submitting");
        expect(wrapper.find('[aria-label="Submitting ingestion request"]').exists()).toBe(true);

        resolveFetch(mockResponse({ paper_id: "p1", job_id: "j1", status: "queued", outcome: "created" }, { status: 202 }));
        await flushPromises();
        expect(wrapper.emitted("success")?.[0]).toEqual([{ paper_id: "p1", job_id: "j1", status: "queued", outcome: "created" }]);
        expect(useIngestJobs().jobIdForPaper("p1")).toBe("j1");
    });

    it("validates URL mode client-side and maps server 422 field errors inline", async () => {
        const fetchMock = stubFetch(() =>
            errorEnvelope(422, "validation_error", "Invalid URL", {
                errors: [{ loc: ["body", "value"], msg: "URL scheme must be http or https", type: "value_error" }]
            })
        );
        const wrapper = await mountWithPlugins(IngestForm);
        await switchMode(wrapper, "URL");

        await wrapper.find('[data-field="url"] input').setValue("ftp://example.org/paper.pdf");
        await flushPromises();
        expect(wrapper.text()).toContain("URL scheme must be http or https");
        expect(wrapper.find("[data-submit]").attributes("disabled")).toBeDefined();

        await wrapper.find('[data-field="url"] input').setValue("https://example.org/paper.pdf");
        await flushPromises();
        expect(wrapper.find("[data-submit]").attributes("disabled")).toBeUndefined();
        await wrapper.find("form").trigger("submit");
        await flushPromises();

        expect(fetchMock.mock.calls[0][1]?.body).toBe(JSON.stringify({ source: "url", value: "https://example.org/paper.pdf" }));
        expect(wrapper.text()).toContain("Invalid URL");
        expect(wrapper.text()).toContain("URL scheme must be http or https");
        expect(useNotifications().state.visible).toBe(false);
    });

    it("validates identifiers and submits trimmed JSON bodies", async () => {
        const fetchMock = stubFetch(() => mockResponse({ paper_id: "p2", job_id: "j2", status: "queued", outcome: "continued" }, { status: 202 }));
        const wrapper = await mountWithPlugins(IngestForm);
        await switchMode(wrapper, "Identifier");

        await wrapper.find('[data-field="identifier"] input').setValue("not-an-id");
        await flushPromises();
        expect(wrapper.text()).toContain("Identifier must be a DOI, arXiv ID or OpenAlex work ID");
        expect(wrapper.find("[data-submit]").attributes("disabled")).toBeDefined();

        await wrapper.find('[data-field="identifier"] input').setValue("  https://doi.org/10.1000/ABC  ");
        await flushPromises();
        await wrapper.find("form").trigger("submit");
        await flushPromises();
        expect(fetchMock.mock.calls[0][1]?.body).toBe(JSON.stringify({ source: "identifier", value: "https://doi.org/10.1000/ABC" }));
        expect(wrapper.emitted("success")?.[0]).toEqual([{ paper_id: "p2", job_id: "j2", status: "queued", outcome: "continued" }]);
    });

    it("maps a 413 upload error to the file field with the server max_bytes", async () => {
        stubFetch(() => errorEnvelope(413, "payload_too_large", "PDF exceeds maximum size of 1024 bytes", { max_bytes: 1024 }));
        const wrapper = await mountWithPlugins(IngestForm);
        await chooseFile(wrapper, new File(["%PDF-1.4"], "paper.pdf", { type: "application/pdf" }));
        await wrapper.find("form").trigger("submit");
        await flushPromises();

        expect(wrapper.text()).toContain("Upload too large");
        expect(wrapper.text()).toContain("PDF exceeds maximum size of 1024 bytes");
        expect(wrapper.text()).toContain("1 KB");
        expect(useNotifications().state.visible).toBe(false);
    });

    it("renders a 409 conflict with links to conflicting papers and a snackbar", async () => {
        stubFetch(() =>
            errorEnvelope(409, "paper_conflict", "Identifiers match different papers", {
                identifiers: { doi: "p9" },
                paper_ids: ["p9"]
            })
        );
        const wrapper = await mountWithPlugins(IngestForm, { initialRoute: "/ingest" });
        await switchMode(wrapper, "URL");
        await wrapper.find('[data-field="url"] input').setValue("https://example.org/paper.pdf");
        await wrapper.find("form").trigger("submit");
        await flushPromises();

        expect(wrapper.text()).toContain("Conflicting identifiers");
        expect(wrapper.text()).toContain("Identifiers match different papers");
        const link = wrapper.findAll("a").find(candidate => candidate.text() === "p9");
        expect(link?.attributes("href")).toBe("/papers/p9");
        expect(useNotifications().state.visible).toBe(true);
        expect(useNotifications().state.current).toMatchObject({ text: "Identifiers match different papers", color: "error" });
    });

    it("maps network failures to a form alert and snackbar", async () => {
        stubFetch(() => Promise.reject(new TypeError("Failed to fetch")));
        const wrapper = await mountWithPlugins(IngestForm);
        await switchMode(wrapper, "URL");
        await wrapper.find('[data-field="url"] input').setValue("https://example.org/paper.pdf");
        await wrapper.find("form").trigger("submit");
        await flushPromises();

        expect(wrapper.text()).toContain("Request failed");
        expect(wrapper.text()).toContain("Could not reach the Eule API");
        expect(useNotifications().state.visible).toBe(true);
    });

    it("resets the form when reset is exposed", async () => {
        const wrapper = await mountWithPlugins(IngestForm);
        await switchMode(wrapper, "URL");
        await wrapper.find('[data-field="url"] input').setValue("https://example.org/paper.pdf");
        (wrapper.vm as unknown as { reset: () => void }).reset();
        await flushPromises();
        expect(wrapper.find('[data-field="url"]').exists()).toBe(false);
        expect(wrapper.text()).toContain("PDF upload");
        expect(wrapper.find("[data-submit]").attributes("disabled")).toBeDefined();
    });
});
