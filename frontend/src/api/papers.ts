import { api } from "./client";
import { papersKeys } from "./queryKeys";
import type { PaperListParams, PaperListResponse, PapersParams } from "./types";

export { papersKeys };

export function listPapers(params: PaperListParams = {}, signal?: AbortSignal): Promise<PaperListResponse> {
    const query: PapersParams = {};
    if (params.limit !== undefined) query.limit = params.limit;
    if (params.offset !== undefined) query.offset = params.offset;
    if (params.status !== undefined && params.status !== null) query.status = params.status;
    if (params.year !== undefined && params.year !== null) query.year = params.year;
    if (params.category !== undefined && params.category !== null) query.category = params.category;
    return api.get<PaperListResponse>("/papers", { query, signal });
}
