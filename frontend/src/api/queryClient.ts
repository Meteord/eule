import { QueryClient } from "@tanstack/vue-query";
import { ApiError } from "./client";

export function createQueryClient(): QueryClient {
    return new QueryClient({
        defaultOptions: {
            queries: {
                staleTime: 30_000,
                refetchOnWindowFocus: false,
                retry: (failureCount, error) => failureCount < 2 && !(error instanceof ApiError && error.status >= 400 && error.status < 500)
            },
            mutations: {
                retry: false
            }
        }
    });
}
