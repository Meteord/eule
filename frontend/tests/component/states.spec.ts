import { describe, expect, it, vi } from "vitest";
import { h } from "vue";
import { ApiError } from "@/api/client";
import EmptyState from "@/components/EmptyState.vue";
import ErrorState from "@/components/ErrorState.vue";
import LoadingState from "@/components/LoadingState.vue";
import { mountWithPlugins } from "../helpers/mount";

describe("LoadingState", () => {
    it("renders a status region with the default label", async () => {
        const wrapper = await mountWithPlugins(LoadingState);
        expect(wrapper.find('[role="status"]').exists()).toBe(true);
        expect(wrapper.text()).toContain("Loading...");
    });

    it("renders a custom label", async () => {
        const wrapper = await mountWithPlugins(LoadingState, {});
        await wrapper.setProps({ label: "Loading papers..." });
        expect(wrapper.text()).toContain("Loading papers...");
    });
});

describe("ErrorState", () => {
    it("shows the ApiError message and emits retry", async () => {
        const onRetry = vi.fn();
        const wrapper = await mountWithPlugins(
            {
                render: () => h(ErrorState, { error: new ApiError(404, "not_found", "Paper not found"), onRetry })
            },
            {}
        );
        expect(wrapper.text()).toContain("Paper not found");
        expect(wrapper.text()).toContain("Something went wrong");
        const button = wrapper.get("button");
        await button.trigger("click");
        expect(onRetry).toHaveBeenCalledTimes(1);
    });

    it("supports a custom title and retryable prop", async () => {
        const wrapper = await mountWithPlugins(
            {
                render: () =>
                    h(ErrorState, {
                        error: new Error("Boom"),
                        title: "Could not load",
                        retryLabel: "Try again",
                        retryable: true,
                        onRetry: vi.fn()
                    })
            },
            {}
        );
        expect(wrapper.text()).toContain("Could not load");
        expect(wrapper.text()).toContain("Boom");
        expect(wrapper.text()).toContain("Try again");
    });

    it("does not show a retry button without a listener or retryable prop", async () => {
        const wrapper = await mountWithPlugins(
            {
                render: () => h(ErrorState, { error: new Error("Boom") })
            },
            {}
        );
        expect(wrapper.find("button").exists()).toBe(false);
    });
});

describe("EmptyState", () => {
    it("renders title, description and default slot actions", async () => {
        const wrapper = await mountWithPlugins(
            {
                render: () => h(EmptyState, { title: "No papers yet", description: "Add one from Ingest" }, () => h("button", { class: "action" }, "Add paper"))
            },
            {}
        );
        expect(wrapper.text()).toContain("No papers yet");
        expect(wrapper.text()).toContain("Add one from Ingest");
        expect(wrapper.find(".action").text()).toBe("Add paper");
    });
});
