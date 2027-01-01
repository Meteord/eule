import { reactive } from "vue";
import { formatApiError } from "@/api/client";

export type NotificationColor = "error" | "success";

export interface NotificationSnapshot {
    text: string;
    color: NotificationColor;
}

const state = reactive<{ visible: boolean; current: NotificationSnapshot | null }>({
    visible: false,
    current: null
});

function show(text: string, color: NotificationColor) {
    state.current = { text, color };
    state.visible = true;
}

export function useNotifications() {
    function notify(text: string, color: NotificationColor) {
        show(text, color);
    }

    function notifyError(error: unknown) {
        show(formatApiError(error), "error");
    }

    function notifySuccess(text: string) {
        show(text, "success");
    }

    function dismiss() {
        state.visible = false;
    }

    function reset() {
        state.visible = false;
        state.current = null;
    }

    return { state, notify, notifyError, notifySuccess, dismiss, reset };
}
