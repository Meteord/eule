import { describe, expect, it } from "vitest";
import type { SectionChunk } from "@/api/types";
import SectionChunkList from "@/features/content/components/SectionChunkList.vue";
import { mountWithPlugins } from "../../helpers/mount";

const CHUNKS: SectionChunk[] = [
    { id: "ch1", order: 0, text: "alpha beta gamma", token_count: 3, char_start: 0, char_end: 16 },
    { id: "ch2", order: 1, text: "beta gamma delta", token_count: 3, char_start: 6, char_end: 22 },
    { id: "ch3", order: 2, text: "omega", token_count: 1, char_start: 25, char_end: 30 }
];

describe("SectionChunkList", () => {
    it("renders ordered chunks with tokens, spans, text and overlap markers", async () => {
        const wrapper = await mountWithPlugins(SectionChunkList, { props: { chunks: CHUNKS } });

        expect(wrapper.find('[data-testid="chunks-summary"]').text()).toBe("3 chunks · 1–3 tokens · 37 chars spanned");
        const cards = wrapper.findAll('[data-testid="chunk-card"]');
        expect(cards).toHaveLength(3);

        expect(cards[0].find('[data-testid="chunk-position"]').text()).toBe("Chunk 1 of 3");
        expect(cards[0].find('[data-testid="chunk-tokens"]').text()).toBe("3 tokens");
        expect(cards[0].find('[data-testid="chunk-span"]').text()).toBe("[0, 16)");
        expect(cards[0].find('[data-testid="chunk-overlap"]').exists()).toBe(false);
        expect(cards[0].find('[data-testid="chunk-no-overlap"]').exists()).toBe(false);
        expect(cards[0].find('[data-testid="chunk-overlap-text"]').exists()).toBe(false);
        expect(cards[0].find('[data-testid="chunk-text"]').text()).toBe("alpha beta gamma");

        expect(cards[1].find('[data-testid="chunk-position"]').text()).toBe("Chunk 2 of 3");
        expect(cards[1].find('[data-testid="chunk-span"]').text()).toBe("[6, 22)");
        expect(cards[1].find('[data-testid="chunk-overlap"]').text()).toBe("10 chars overlap with previous");
        expect(cards[1].find('[data-testid="chunk-overlap-text"]').text()).toBe("beta gamma");
        expect(cards[1].find('[data-testid="chunk-text"]').text()).toBe("beta gamma delta");

        expect(cards[2].find('[data-testid="chunk-no-overlap"]').text()).toBe("No overlap with previous");
        expect(cards[2].find('[data-testid="chunk-overlap-text"]').exists()).toBe(false);
        expect(cards[2].find('[data-testid="chunk-gap"]').text()).toContain("3 whitespace characters between chunks");
        expect(cards[2].find('[data-testid="chunk-text"]').text()).toBe("omega");
    });

    it("renders a single chunk without overlap controls", async () => {
        const wrapper = await mountWithPlugins(SectionChunkList, { props: { chunks: [CHUNKS[0]] } });

        expect(wrapper.find('[data-testid="chunks-summary"]').text()).toBe("1 chunk · 3 tokens · 16 chars spanned");
        expect(wrapper.findAll('[data-testid="chunk-card"]')).toHaveLength(1);
        expect(wrapper.find('[data-testid="chunk-overlap"]').exists()).toBe(false);
        expect(wrapper.find('[data-testid="chunk-no-overlap"]').exists()).toBe(false);
    });

    it("renders chunk markup as plain text", async () => {
        const wrapper = await mountWithPlugins(SectionChunkList, {
            props: {
                chunks: [{ id: "ch1", order: 0, text: "<b>bold</b>", token_count: 1, char_start: 0, char_end: 11 }]
            }
        });

        expect(wrapper.find('[data-testid="chunk-text"] b').exists()).toBe(false);
        expect(wrapper.find('[data-testid="chunk-text"]').text()).toBe("<b>bold</b>");
    });
});
