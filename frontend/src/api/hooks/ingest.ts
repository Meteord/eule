import { useMutation, useQueryClient } from "@tanstack/vue-query";
import { useApiMutation } from "@/composables/useApiMutation";
import { ingestPaper, reingestPaper } from "../ingest";
import { papersKeys } from "../queryKeys";
import type { IngestInput, PaperIngestResponse } from "../types";
import { useIngestJobs } from "@/features/ingest/useIngestJobs";

export function useIngestPaper() {
    const queryClient = useQueryClient();
    const registry = useIngestJobs();
    return useMutation<PaperIngestResponse, Error, IngestInput>({
        mutationFn: input => ingestPaper(input),
        retry: false,
        onSuccess: async response => {
            registry.track(response.paper_id, response.job_id, response.status);
            await Promise.all([
                queryClient.invalidateQueries({ queryKey: papersKeys.lists() }),
                queryClient.invalidateQueries({ queryKey: papersKeys.detail(response.paper_id) })
            ]);
        }
    });
}

export function useReingestPaper() {
    const queryClient = useQueryClient();
    const registry = useIngestJobs();
    return useApiMutation<PaperIngestResponse, Error, string>({
        mutationFn: paperId => reingestPaper(paperId),
        retry: false,
        onSuccess: async response => {
            registry.track(response.paper_id, response.job_id, response.status);
            await Promise.all([
                queryClient.invalidateQueries({ queryKey: papersKeys.lists() }),
                queryClient.invalidateQueries({ queryKey: papersKeys.detail(response.paper_id) })
            ]);
        }
    });
}
