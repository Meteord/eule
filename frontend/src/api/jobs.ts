import { computed, toValue, type MaybeRefOrGetter } from "vue";
import { useQuery, useQueryClient } from "@tanstack/vue-query";
import { api, isNotFound } from "./client";
import { jobsKeys, papersKeys } from "./queryKeys";
import type { JobResponse } from "./types";
import { useIngestJobs } from "@/features/ingest/useIngestJobs";
import { isTerminalJobState } from "@/features/ingest/validation";

export { jobsKeys };

export function fetchJob(jobId: string, signal?: AbortSignal): Promise<JobResponse> {
    return api.get<JobResponse>(`/jobs/${encodeURIComponent(jobId)}`, { signal });
}

export function jobPollInterval(job: JobResponse | null | undefined, nowMs: number): number | false {
    if (!job || isTerminalJobState(job.state)) return false;

    if (job.state === "retrying") {
        if (job.next_attempt_at) {
            const nextAttemptMs = Date.parse(job.next_attempt_at);
            if (Number.isFinite(nextAttemptMs)) {
                const delay = nextAttemptMs - nowMs + 500;
                return Math.min(15000, Math.max(2000, delay));
            }
        }
    }

    if (job.state === "queued" || job.state === "running" || job.state === "retrying") {
        const baseIso = job.started_at ?? job.created_at;
        const baseMs = Date.parse(baseIso);
        if (!Number.isFinite(baseMs)) return 2000;
        const age = Math.max(0, nowMs - baseMs);
        if (age < 60_000) return 2000;
        if (age < 600_000) return 5000;
        return 10000;
    }

    return false;
}

export interface JobHookOptions {
    poll?: MaybeRefOrGetter<boolean>;
}

export function useJob(jobId: MaybeRefOrGetter<string>, options: JobHookOptions = {}) {
    const resolvedId = computed(() => toValue(jobId));
    const queryClient = useQueryClient();
    const registry = useIngestJobs();
    const polling = computed(() => (options.poll === undefined ? true : Boolean(toValue(options.poll))));

    return useQuery<JobResponse, Error>({
        queryKey: computed(() => jobsKeys.detail(resolvedId.value)),
        queryFn: async ({ signal }) => {
            const id = resolvedId.value;
            try {
                const job = await fetchJob(id, signal);
                const becameTerminal = registry.applyJob(job);
                if (becameTerminal) {
                    void queryClient.invalidateQueries({ queryKey: papersKeys.lists() });
                    void queryClient.invalidateQueries({ queryKey: papersKeys.detail(job.paper_id) });
                }
                return job;
            } catch (error) {
                if (isNotFound(error)) {
                    registry.markMissing(id);
                }
                throw error;
            }
        },
        enabled: computed(() => resolvedId.value.length > 0),
        staleTime: computed(() => (polling.value ? 0 : Infinity)),
        refetchInterval: query => {
            if (!polling.value) return false;
            return jobPollInterval(query.state.data, Date.now());
        },
        refetchIntervalInBackground: false,
        refetchOnWindowFocus: computed(() => polling.value)
    });
}
