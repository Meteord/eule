import { computed, reactive } from "vue";
import type { JobResponse, JobState, PaperStatus } from "@/api/types";
import { isActiveJobState, isTerminalJobState } from "./validation";

export interface TrackedJob {
    paperId: string;
    jobId: string;
    state: JobState | null;
    paperStatus: PaperStatus | null;
    updatedAt: number;
    dismissed?: boolean;
    missing?: boolean;
}

const MAX_TRACKED_JOBS = 100;
const TERMINAL_TTL_MS = 30 * 60 * 1000;

const jobs = reactive(new Map<string, TrackedJob>());

function isEntryActive(entry: TrackedJob): boolean {
    return !entry.missing && (entry.state === null || isActiveJobState(entry.state));
}

function prune() {
    const now = Date.now();
    for (const [paperId, entry] of jobs) {
        const terminal = entry.missing || (entry.state !== null && isTerminalJobState(entry.state));
        if (terminal && now - entry.updatedAt > TERMINAL_TTL_MS) {
            jobs.delete(paperId);
        }
    }
    if (jobs.size <= MAX_TRACKED_JOBS) return;
    const removable = [...jobs.values()].filter(entry => !isEntryActive(entry)).sort((a, b) => a.updatedAt - b.updatedAt);
    for (const entry of removable) {
        if (jobs.size <= MAX_TRACKED_JOBS) break;
        jobs.delete(entry.paperId);
    }
    if (jobs.size > MAX_TRACKED_JOBS) {
        const oldest = [...jobs.values()].sort((a, b) => a.updatedAt - b.updatedAt);
        for (const entry of oldest) {
            if (jobs.size <= MAX_TRACKED_JOBS) break;
            jobs.delete(entry.paperId);
        }
    }
}

function track(paperId: string, jobId: string, paperStatus: PaperStatus | null = null) {
    if (!paperId || !jobId) return;
    prune();
    jobs.set(paperId, {
        paperId,
        jobId,
        state: null,
        paperStatus,
        updatedAt: Date.now(),
        dismissed: false,
        missing: false
    });
}

function applyJob(job: JobResponse): boolean {
    const entry = jobs.get(job.paper_id);
    if (!entry || entry.jobId !== job.id) return false;
    const wasActive = entry.state === null || isActiveJobState(entry.state);
    const becameTerminal = wasActive && isTerminalJobState(job.state);
    entry.state = job.state;
    entry.updatedAt = Date.now();
    return becameTerminal;
}

function markMissing(jobId: string) {
    for (const entry of jobs.values()) {
        if (entry.jobId === jobId) {
            entry.missing = true;
            entry.updatedAt = Date.now();
            return;
        }
    }
}

function dismiss(paperId: string) {
    const entry = jobs.get(paperId);
    if (entry) entry.dismissed = true;
}

function jobIdForPaper(paperId: string): string | null {
    return jobs.get(paperId)?.jobId ?? null;
}

function trackedJobForPaper(paperId: string): TrackedJob | null {
    return jobs.get(paperId) ?? null;
}

export function resetIngestJobs() {
    jobs.clear();
}

const trackedJobs = computed<TrackedJob[]>(() => {
    const entries = [...jobs.values()].filter(entry => !entry.dismissed);
    return entries.sort((a, b) => {
        const aActive = isEntryActive(a) ? 0 : 1;
        const bActive = isEntryActive(b) ? 0 : 1;
        if (aActive !== bActive) return aActive - bActive;
        return b.updatedAt - a.updatedAt;
    });
});

const activeJobs = computed<TrackedJob[]>(() => trackedJobs.value.filter(entry => isEntryActive(entry)));

export function useIngestJobs() {
    return {
        track,
        applyJob,
        markMissing,
        dismiss,
        jobIdForPaper,
        trackedJobForPaper,
        isActive: isEntryActive,
        trackedJobs,
        activeJobs
    };
}
