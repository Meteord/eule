import { afterEach, describe, expect, it, vi } from "vitest";
import { defineComponent, h } from "vue";
import { flushPromises } from "@vue/test-utils";
import { usePapers } from "@/api/hooks/papers";
import type { PapersListKeyParams } from "@/api/queryKeys";
import { mockResponse, stubFetch } from "../../helpers/fetch";
import { makePaper } from "../../helpers/fixtures";
import { mountWithPlugins } from "../../helpers/mount";

afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
});

function listComponent(params: PapersListKeyParams = { limit: 20, offset: 0, status: null, year: null }) {
    return defineComponent({
        setup() {
            const query = usePapers(params);
            return () => h("div", query.data.value?.items.map(paper => `${paper.id}:${paper.status}`).join(",") ?? "");
        }
    });
}

describe("usePapers polling", () => {
    it("polls while the visible page has active statuses and stops once all are terminal", async () => {
        vi.useFakeTimers();
        const active = makePaper({ id: "p1", status: "parsing" });
        const ready = makePaper({ id: "p1", status: "ready" });
        let call = 0;
        const fetchMock = stubFetch(() => {
            call += 1;
            return mockResponse({ items: [call === 1 ? active : ready], limit: 20, offset: 0, total: 1 });
        });
        const wrapper = await mountWithPlugins(listComponent());

        await vi.advanceTimersByTimeAsync(0);
        await flushPromises();
        expect(fetchMock).toHaveBeenCalledTimes(1);
        expect(wrapper.text()).toBe("p1:parsing");

        await vi.advanceTimersByTimeAsync(4000);
        await flushPromises();
        expect(fetchMock).toHaveBeenCalledTimes(2);
        expect(wrapper.text()).toBe("p1:ready");

        await vi.advanceTimersByTimeAsync(20000);
        await flushPromises();
        expect(fetchMock).toHaveBeenCalledTimes(2);
    });

    it("does not poll when the visible page has no active papers", async () => {
        vi.useFakeTimers();
        const fetchMock = stubFetch(() => mockResponse({ items: [makePaper({ id: "p1", status: "ready" })], limit: 20, offset: 0, total: 1 }));
        await mountWithPlugins(listComponent());
        await vi.advanceTimersByTimeAsync(0);
        await flushPromises();
        expect(fetchMock).toHaveBeenCalledTimes(1);
        await vi.advanceTimersByTimeAsync(12000);
        await flushPromises();
        expect(fetchMock).toHaveBeenCalledTimes(1);
    });

    it("sends explicit status and year query params and omits null filters", async () => {
        const fetchMock = stubFetch(() => mockResponse({ items: [], limit: 10, offset: 20, total: 0 }));
        const wrapper = await mountWithPlugins(listComponent({ limit: 10, offset: 20, status: "failed", year: 2024 }));
        await flushPromises();
        const first = new URL(fetchMock.mock.calls[0][0], "http://localhost");
        expect(first.searchParams.get("limit")).toBe("10");
        expect(first.searchParams.get("offset")).toBe("20");
        expect(first.searchParams.get("status")).toBe("failed");
        expect(first.searchParams.get("year")).toBe("2024");
        wrapper.unmount();

        const fetchMock2 = stubFetch(() => mockResponse({ items: [], limit: 20, offset: 0, total: 0 }));
        await mountWithPlugins(listComponent({ limit: 20, offset: 0, status: null, year: null }));
        await flushPromises();
        const second = new URL(fetchMock2.mock.calls[0][0], "http://localhost");
        expect(second.searchParams.has("status")).toBe(false);
        expect(second.searchParams.has("year")).toBe(false);
    });
});
