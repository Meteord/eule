import { describe, expect, it, vi } from "vitest";
import { defineComponent, h } from "vue";
import { ApiError } from "@/api/client";
import { useApiMutation } from "@/composables/useApiMutation";
import { useNotifications } from "@/composables/useNotifications";
import { mountWithPlugins } from "../../helpers/mount";

describe("useApiMutation", () => {
    it("shows the ApiError envelope message and calls the custom onError after notifying", async () => {
        const seenInOnError: (string | undefined)[] = [];
        const onError = vi.fn(() => {
            seenInOnError.push(useNotifications().state.current?.text);
        });
        let mutation!: ReturnType<typeof useApiMutation<unknown, Error, void>>;

        const TestComponent = defineComponent({
            setup() {
                mutation = useApiMutation<unknown, Error, void>({
                    mutationFn: async () => {
                        throw new ApiError(422, "validation_error", "Name must not be blank", { errors: [] });
                    },
                    onError
                });
                return () => h("div");
            }
        });

        await mountWithPlugins(TestComponent);
        await expect(mutation.mutateAsync()).rejects.toBeInstanceOf(ApiError);

        const { state } = useNotifications();
        expect(state.visible).toBe(true);
        expect(state.current).toEqual({ text: "Name must not be blank", color: "error" });
        expect(onError).toHaveBeenCalledTimes(1);
        expect(seenInOnError).toEqual(["Name must not be blank"]);
    });

    it("shows the configured success message and still calls the custom onSuccess", async () => {
        const onSuccess = vi.fn();
        let mutation!: ReturnType<typeof useApiMutation<number, Error, void>>;

        const TestComponent = defineComponent({
            setup() {
                mutation = useApiMutation<number, Error, void>(
                    {
                        mutationFn: async () => 42,
                        onSuccess
                    },
                    { successMessage: "Saved" }
                );
                return () => h("div");
            }
        });

        await mountWithPlugins(TestComponent);
        await expect(mutation.mutateAsync()).resolves.toBe(42);

        const { state } = useNotifications();
        expect(state.visible).toBe(true);
        expect(state.current).toEqual({ text: "Saved", color: "success" });
        expect(onSuccess).toHaveBeenCalledTimes(1);
        expect(onSuccess.mock.calls[0][0]).toBe(42);
    });

    it("does not show a success notification when no success message is configured", async () => {
        let mutation!: ReturnType<typeof useApiMutation<string, Error, string>>;

        const TestComponent = defineComponent({
            setup() {
                mutation = useApiMutation<string, Error, string>({ mutationFn: async value => value });
                return () => h("div");
            }
        });

        await mountWithPlugins(TestComponent);
        await expect(mutation.mutateAsync("ok")).resolves.toBe("ok");
        expect(useNotifications().state.visible).toBe(false);
    });
});
