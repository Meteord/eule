import { afterEach, vi } from "vitest";
import { enableAutoUnmount } from "@vue/test-utils";
import { useNotifications } from "@/composables/useNotifications";
import { resetIngestJobs } from "@/features/ingest/useIngestJobs";

enableAutoUnmount(afterEach);

class ResizeObserverStub {
    observe() {}
    unobserve() {}
    disconnect() {}
}

globalThis.ResizeObserver = ResizeObserverStub as unknown as typeof ResizeObserver;

const noop = () => {};

Object.defineProperty(window, "matchMedia", {
    writable: true,
    value: (query: string) => ({
        matches: false,
        media: query,
        onchange: null,
        addListener: noop,
        removeListener: noop,
        addEventListener: noop,
        removeEventListener: noop,
        dispatchEvent: () => false
    })
});

Object.defineProperty(window, "scrollTo", {
    writable: true,
    value: noop
});

Object.defineProperty(URL, "createObjectURL", {
    writable: true,
    configurable: true,
    value: () => "blob:mock-url"
});

Object.defineProperty(URL, "revokeObjectURL", {
    writable: true,
    configurable: true,
    value: () => {}
});

if (!("visualViewport" in window)) {
    Object.defineProperty(window, "visualViewport", {
        writable: true,
        value: {
            addEventListener: noop,
            removeEventListener: noop,
            width: 1024,
            height: 768,
            scale: 1
        }
    });
}

afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    useNotifications().reset();
    resetIngestJobs();
});
