import { mount, type VueWrapper } from "@vue/test-utils";
import { QueryClient, VueQueryPlugin } from "@tanstack/vue-query";
import { createVuetify } from "vuetify";
import type { App, Component } from "vue";
import { createMemoryHistory, createRouter, type Router } from "vue-router";
import { routes } from "@/router/routes";

export function createTestQueryClient(): QueryClient {
    return new QueryClient({
        defaultOptions: {
            queries: { retry: false },
            mutations: { retry: false }
        }
    });
}

export function createTestRouter(initialRoute = "/"): Router {
    const router = createRouter({ history: createMemoryHistory(), routes });
    void router.push(initialRoute);
    return router;
}

export interface MountOptions {
    router?: Router;
    queryClient?: QueryClient;
    initialRoute?: string;
    attachTo?: Element | string;
    props?: Record<string, unknown>;
    stubs?: Record<string, unknown>;
}

export async function mountWithPlugins(component: Component, options: MountOptions = {}): Promise<VueWrapper> {
    const router = options.router ?? createTestRouter(options.initialRoute);
    const queryClient = options.queryClient ?? createTestQueryClient();
    const vuetify = createVuetify();
    const queryPlugin = {
        install(app: App) {
            app.use(VueQueryPlugin, { queryClient });
        }
    };

    await router.isReady();
    const wrapper = mount(component, {
        attachTo: options.attachTo,
        props: options.props as Record<string, unknown> | undefined,
        global: {
            plugins: [vuetify, router, queryPlugin],
            stubs: options.stubs as Record<string, boolean | Component> | undefined
        }
    });
    return wrapper;
}
