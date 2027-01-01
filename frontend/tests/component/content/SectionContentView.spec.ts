import { describe, expect, it } from "vitest";
import SectionContentView from "@/features/content/components/SectionContentView.vue";
import { makeSection } from "../../helpers/fixtures";
import { mountWithPlugins } from "../../helpers/mount";

describe("SectionContentView", () => {
    it("shows reconstructed text by default and toggles to chunks", async () => {
        const wrapper = await mountWithPlugins(SectionContentView, { props: { section: makeSection() } });

        expect(wrapper.find('[data-testid="section-view-toggle"]').exists()).toBe(true);
        expect(wrapper.find('[data-testid="section-text"]').exists()).toBe(true);
        expect(wrapper.find('[data-testid="section-chunks"]').exists()).toBe(false);

        await wrapper.find('[data-testid="section-view-chunks"]').trigger("click");

        expect(wrapper.find('[data-testid="section-text"]').exists()).toBe(false);
        expect(wrapper.find('[data-testid="section-chunks"]').exists()).toBe(true);
        expect(wrapper.findAll('[data-testid="chunk-card"]')).toHaveLength(2);

        await wrapper.find('[data-testid="section-view-text"]').trigger("click");

        expect(wrapper.find('[data-testid="section-text"]').exists()).toBe(true);
        expect(wrapper.find('[data-testid="section-chunks"]').exists()).toBe(false);
    });

    it("hides the toggle when a section has no chunks", async () => {
        const wrapper = await mountWithPlugins(SectionContentView, {
            props: { section: makeSection({ text: "Only text.", chunks: [] }) }
        });

        expect(wrapper.find('[data-testid="section-view-toggle"]').exists()).toBe(false);
        expect(wrapper.find('[data-testid="section-text"]').text()).toContain("Only text.");
        expect(wrapper.find('[data-testid="section-chunks"]').exists()).toBe(false);
    });

    it("keeps the no-text state for empty sections", async () => {
        const wrapper = await mountWithPlugins(SectionContentView, {
            props: { section: makeSection({ text: "", chunks: [] }) }
        });

        expect(wrapper.find('[data-testid="section-view-toggle"]').exists()).toBe(false);
        expect(wrapper.text()).toContain("This section has no text.");
    });

    it("resets to the text view when the active section changes", async () => {
        const wrapper = await mountWithPlugins(SectionContentView, { props: { section: makeSection() } });
        await wrapper.find('[data-testid="section-view-chunks"]').trigger("click");
        expect(wrapper.find('[data-testid="section-chunks"]').exists()).toBe(true);

        await wrapper.setProps({
            section: makeSection({
                id: "s2",
                title: "Methods",
                kind: "methods",
                order: 1,
                text: "Methods paragraph.",
                chunks: [{ id: "ch-m1", order: 0, text: "Methods paragraph.", token_count: 2, char_start: 0, char_end: 18 }]
            })
        });

        expect(wrapper.find('[data-testid="section-text"]').exists()).toBe(true);
        expect(wrapper.find('[data-testid="section-chunks"]').exists()).toBe(false);
        expect(wrapper.find('[data-testid="section-view-toggle"]').exists()).toBe(true);
    });
});
