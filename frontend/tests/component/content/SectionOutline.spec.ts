import { describe, expect, it } from "vitest";
import SectionOutline from "@/features/content/components/SectionOutline.vue";
import { mountWithPlugins } from "../../helpers/mount";

const SECTIONS = [
    { id: "s1", title: "Introduction", kind: "introduction" as const, order: 0, chunk_count: 2 },
    { id: "s2", title: "Methods", kind: "methods" as const, order: 1, chunk_count: 1 }
];

describe("SectionOutline", () => {
    it("labels chunk counts with pluralization and an accessible retrieval hint", async () => {
        const wrapper = await mountWithPlugins(SectionOutline, { props: { sections: SECTIONS, activeId: "s1" } });

        const firstHint = wrapper.find('[data-testid="outline-chunk-count-s1"]');
        const secondHint = wrapper.find('[data-testid="outline-chunk-count-s2"]');
        expect(firstHint.text()).toContain("2 chunks");
        expect(secondHint.text()).toContain("1 chunk");
        expect(secondHint.text()).not.toContain("chunks");
        expect(firstHint.attributes("aria-label")).toContain("Chunks are the retrieval units matched by search within a section.");
        expect(firstHint.attributes("tabindex")).toBe("0");
    });
});
