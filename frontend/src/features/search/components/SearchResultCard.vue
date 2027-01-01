<script setup lang="ts">
import { computed, ref } from "vue";
import type { RouteLocationRaw } from "vue-router";
import type { SearchHit } from "@/api/types";
import FigureDialog from "@/features/content/components/FigureDialog.vue";
import LazyContentImage from "@/features/content/components/LazyContentImage.vue";
import SearchDebugDetails from "./SearchDebugDetails.vue";

const props = defineProps<{
    hit: SearchHit;
    debug: boolean;
}>();

const figureDialogId = ref<string | null>(null);

const typeLabel = computed(() => {
    if (props.hit.type === "paper") return "Paper";
    if (props.hit.type === "web_page") return "Web page";
    if (props.hit.type === "note") return "Note";
    return "Figure";
});

function paperRoute(paperId: string, query?: Record<string, string>): RouteLocationRaw {
    return { name: "paper-detail", params: { id: paperId }, query };
}

const paperLink = computed<RouteLocationRaw | null>(() => {
    if (props.hit.type !== "paper") return null;
    const sectionId = props.hit.payload.section?.id;
    return paperRoute(props.hit.id, sectionId ? { section: sectionId } : undefined);
});

function figureRoute(figureId: string, paperId: string): RouteLocationRaw {
    return paperRoute(paperId, { tab: "reader", figure: figureId });
}

function contextRoute(paperId: string): RouteLocationRaw {
    return paperRoute(paperId, { tab: "notes" });
}

function noteRoute(): RouteLocationRaw {
    if (props.hit.type !== "note") return { name: "search" };
    if (props.hit.payload.paper) {
        return paperRoute(props.hit.payload.paper.id, { note: props.hit.id });
    }
    return { name: "search", query: { note: props.hit.id } };
}
</script>

<template>
    <v-card variant="outlined" class="mb-3" :data-hit-type="hit.type" :data-hit-id="hit.id">
        <v-card-text>
            <div class="d-flex align-start ga-3">
                <div v-if="hit.type === 'figure'" class="flex-shrink-0" style="width: 140px">
                    <LazyContentImage :url="hit.payload.image_url" :alt="hit.payload.label ?? hit.payload.caption ?? 'Figure thumbnail'" height="90px" />
                </div>
                <div class="flex-grow-1 min-width-0">
                    <div class="d-flex align-center flex-wrap ga-2 mb-1">
                        <v-chip size="x-small" color="secondary" variant="flat">{{ typeLabel }}</v-chip>
                        <template v-if="hit.type === 'paper'">
                            <router-link v-if="paperLink" :to="paperLink" class="text-subtitle-1 font-weight-medium text-decoration-none">
                                {{ hit.payload.paper.title || "Untitled paper" }}
                            </router-link>
                            <span v-else class="text-subtitle-1 font-weight-medium">{{ hit.payload.paper.title || "Untitled paper" }}</span>
                        </template>
                        <template v-else-if="hit.type === 'web_page'">
                            <router-link
                                :to="{ name: 'web-page-detail', params: { id: hit.id } }"
                                class="text-subtitle-1 font-weight-medium text-decoration-none"
                            >
                                {{ hit.payload.web_page.title || hit.payload.web_page.url || "Untitled web page" }}
                            </router-link>
                        </template>
                        <template v-else-if="hit.type === 'note'">
                            <router-link :to="noteRoute()" class="text-subtitle-1 font-weight-medium text-decoration-none">
                                {{ hit.payload.title || "Untitled note" }}
                            </router-link>
                            <v-chip v-if="hit.payload.kind" size="x-small" variant="outlined">{{ hit.payload.kind }}</v-chip>
                        </template>
                        <template v-else>
                            <router-link
                                v-if="hit.payload.paper"
                                :to="figureRoute(hit.id, hit.payload.paper.id)"
                                class="text-subtitle-1 font-weight-medium text-decoration-none"
                            >
                                {{ hit.payload.label || hit.payload.caption || "Untitled figure" }}
                            </router-link>
                            <button
                                v-else
                                type="button"
                                class="text-subtitle-1 font-weight-medium text-primary bg-transparent border-0 pa-0"
                                @click="figureDialogId = hit.id"
                            >
                                {{ hit.payload.label || hit.payload.caption || "Untitled figure" }}
                            </button>
                        </template>
                    </div>

                    <div class="text-body-2 text-medium-emphasis mb-1">
                        <template v-if="hit.type === 'paper'">
                            <span v-if="hit.payload.paper.year !== null">{{ hit.payload.paper.year }}</span>
                            <span v-if="hit.payload.paper.year !== null && hit.payload.paper.venue"> · </span>
                            <span v-if="hit.payload.paper.venue">{{ hit.payload.paper.venue }}</span>
                            <span v-if="hit.payload.section" class="ml-2">
                                <v-chip size="x-small" variant="outlined">
                                    {{ hit.payload.section.title || hit.payload.section.kind || "Section" }}
                                </v-chip>
                            </span>
                        </template>
                        <template v-else-if="hit.type === 'web_page'">
                            <span>Web page</span>
                            <span v-if="hit.payload.web_page.url"> · {{ hit.payload.web_page.url }}</span>
                            <span v-if="hit.payload.section" class="ml-2">
                                <v-chip size="x-small" variant="outlined">{{ hit.payload.section.title || "Section" }}</v-chip>
                            </span>
                        </template>
                        <template v-else-if="hit.type === 'note'">
                            <span>Note · {{ hit.payload.kind || "note" }}</span>
                            <template v-if="hit.payload.paper">
                                <span> · </span>
                                <router-link :to="contextRoute(hit.payload.paper.id)" class="text-decoration-none">
                                    {{ hit.payload.paper.title || "Untitled paper" }}
                                </router-link>
                                <span v-if="hit.payload.paper.year !== null"> ({{ hit.payload.paper.year }})</span>
                            </template>
                            <span v-else> · Standalone note</span>
                        </template>
                        <template v-else>
                            <span v-if="hit.payload.page !== null">Page {{ hit.payload.page }}</span>
                            <template v-if="hit.payload.paper">
                                <span v-if="hit.payload.page !== null"> · </span>
                                <router-link :to="figureRoute(hit.id, hit.payload.paper.id)" class="text-decoration-none">
                                    {{ hit.payload.paper.title || "Untitled paper" }}
                                </router-link>
                            </template>
                        </template>
                    </div>

                    <p v-if="hit.type === 'figure' && hit.payload.caption" class="text-body-2 mb-1">{{ hit.payload.caption }}</p>
                    <p v-if="hit.snippet" class="text-body-2 mb-0" style="white-space: pre-wrap">{{ hit.snippet }}</p>
                </div>
            </div>
            <SearchDebugDetails v-if="debug" :hit="hit" />
        </v-card-text>
    </v-card>

    <FigureDialog :figure-id="figureDialogId" @close="figureDialogId = null" />
</template>
