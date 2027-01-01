import { afterEach, describe, expect, it, vi } from "vitest";
import { defineComponent, h, ref } from "vue";
import type { IdentifierLookupResponse, Paper } from "@/api/types";
import { useIdentifierLookup } from "@/features/ingest/useIdentifierLookup";
import { errorEnvelope, mockResponse, stubFetch } from "../../helpers/fetch";
import { makePaper } from "../../helpers/fixtures";
import { mountWithPlugins } from "../../helpers/mount";

afterEach(() => {
    vi.restoreAllMocks();
});

const LOOKUP_RESPONSE: IdentifierLookupResponse = {
    provider: "openalex",
    items: [
        {
            title: "Attention Is All You Need",
            authors: ["Ashish Vaswani", "Noam Shazeer"],
            year: 2017,
            venue: "NeurIPS",
            doi: "10.1000/abc",
            arxiv_id: "1706.03762",
            openalex_id: "W2741809807"
        }
    ]
};

async function mountComposable(initialPaper: Paper) {
    const paper = ref(initialPaper);
    let lookup!: ReturnType<typeof useIdentifierLookup>;
    const Host = defineComponent({
        setup() {
            lookup = useIdentifierLookup(paper);
            return () => h("div", lookup.status.value);
        }
    });
    const wrapper = await mountWithPlugins(Host);
    return { paper, lookup, wrapper };
}

function stubLookupPaper(overrides: Partial<Paper> = {}): Paper {
    return makePaper({
        id: "stub-1",
        title: "Attention Is All You Need",
        status: "stub",
        doi: null,
        arxiv_id: null,
        openalex_id: null,
        ...overrides
    });
}

describe("useIdentifierLookup", () => {
    it("loads candidates for a stub without identifiers without sending an ingest request", async () => {
        let resolveFetch!: (response: Response) => void;
        const fetchMock = stubFetch(
            () =>
                new Promise<Response>(resolve => {
                    resolveFetch = resolve;
                })
        );
        const { lookup } = await mountComposable(stubLookupPaper());

        expect(lookup.canLookup.value).toBe(true);
        const pending = lookup.lookup();
        expect(lookup.status.value).toBe("loading");
        expect(fetchMock).toHaveBeenCalledTimes(1);
        expect(fetchMock.mock.calls[0][0]).toBe("/api/v1/papers/stub-1/identifier-candidates");
        expect(fetchMock.mock.calls[0][1]?.method).toBe("GET");

        resolveFetch(mockResponse(LOOKUP_RESPONSE));
        await pending;

        expect(lookup.status.value).toBe("loaded");
        expect(lookup.provider.value).toBe("openalex");
        expect(lookup.candidates.value).toEqual(LOOKUP_RESPONSE.items);
        expect(fetchMock).toHaveBeenCalledTimes(1);
    });

    it("allows failed papers and requires a title, an eligible status and no existing identifier", async () => {
        const fetchMock = stubFetch(() => mockResponse(LOOKUP_RESPONSE));
        const failed = await mountComposable(stubLookupPaper({ status: "failed" }));
        expect(failed.lookup.canLookup.value).toBe(true);
        expect(failed.lookup.needsTitle.value).toBe(false);

        const noTitle = await mountComposable(stubLookupPaper({ title: "   " }));
        expect(noTitle.lookup.canLookup.value).toBe(false);
        expect(noTitle.lookup.needsTitle.value).toBe(true);
        await noTitle.lookup.lookup();
        expect(fetchMock).not.toHaveBeenCalled();

        const identified = await mountComposable(stubLookupPaper({ doi: "10.1000/existing" }));
        expect(identified.lookup.hasIdentifiers.value).toBe(true);
        expect(identified.lookup.canLookup.value).toBe(false);
        await identified.lookup.lookup();
        expect(fetchMock).not.toHaveBeenCalled();

        const ready = await mountComposable(stubLookupPaper({ status: "ready" }));
        expect(ready.lookup.canLookup.value).toBe(false);
    });

    it("handles empty results and retryable rate-limit errors, and ignores stale responses after reset", async () => {
        let resolveFirst!: (response: Response) => void;
        let calls = 0;
        stubFetch(() => {
            calls += 1;
            if (calls === 1) {
                return new Promise<Response>(resolve => {
                    resolveFirst = resolve;
                });
            }
            if (calls === 2) {
                return errorEnvelope(429, "lookup_rate_limited", "OpenAlex rate limit reached. Try again in a moment.", {
                    provider: "openalex",
                    retryable: true
                });
            }
            return mockResponse({ provider: "openalex", items: [] });
        });
        const { lookup } = await mountComposable(stubLookupPaper());

        const first = lookup.lookup();
        lookup.reset();
        resolveFirst(mockResponse(LOOKUP_RESPONSE));
        await first;
        expect(lookup.status.value).toBe("idle");
        expect(lookup.candidates.value).toEqual([]);

        await lookup.lookup();
        expect(lookup.status.value).toBe("error");
        expect(lookup.error.value?.title).toBe("Rate limit reached");
        expect(lookup.error.value?.retryable).toBe(true);
        expect(lookup.error.value?.code).toBe("lookup_rate_limited");

        await lookup.lookup();
        expect(lookup.status.value).toBe("loaded");
        expect(lookup.candidates.value).toEqual([]);
        expect(lookup.error.value).toBeNull();
    });
});
