import { useMutation, type MutationOptions } from "@tanstack/vue-query";
import { useNotifications } from "./useNotifications";

export interface ApiMutationNotificationOptions {
    successMessage?: string;
}

export function useApiMutation<TData = unknown, TError = Error, TVariables = void, TContext = unknown>(
    options: MutationOptions<TData, TError, TVariables, TContext>,
    notification: ApiMutationNotificationOptions = {}
) {
    const { notifyError, notifySuccess } = useNotifications();
    return useMutation<TData, TError, TVariables, TContext>({
        ...options,
        onError: async (error, variables, onMutateResult, context) => {
            notifyError(error);
            await options.onError?.(error, variables, onMutateResult, context);
        },
        onSuccess: async (data, variables, onMutateResult, context) => {
            if (notification.successMessage) notifySuccess(notification.successMessage);
            await options.onSuccess?.(data, variables, onMutateResult, context);
        }
    });
}
