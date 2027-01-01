<script setup lang="ts">
import type { FigureAnchor } from "@/api/types";
import LazyContentImage from "./LazyContentImage.vue";

defineProps<{ figures: FigureAnchor[] }>();
const emit = defineEmits<{ open: [id: string] }>();
</script>

<template>
    <section v-if="figures.length > 0" class="mt-5" data-testid="figure-anchors">
        <h2 class="text-subtitle-1 mb-2">Figures</h2>
        <v-row dense>
            <v-col v-for="figure in figures" :key="figure.id" cols="12" sm="6" md="4">
                <v-card
                    variant="outlined"
                    class="h-100 figure-anchor-card"
                    hover
                    :data-testid="`figure-anchor-${figure.id}`"
                    tabindex="0"
                    @click="emit('open', figure.id)"
                    @keydown.enter="emit('open', figure.id)"
                >
                    <v-card-text class="pa-3">
                        <LazyContentImage :url="figure.image_url" :alt="figure.caption ?? figure.label ?? 'Figure'" height="120px" />
                        <div class="text-body-2 font-weight-medium mt-2">{{ figure.label || "Figure" }}</div>
                        <div v-if="figure.caption" class="text-caption text-medium-emphasis mt-1">{{ figure.caption }}</div>
                        <div v-if="figure.page !== null" class="text-caption text-medium-emphasis mt-1">Page {{ figure.page }}</div>
                    </v-card-text>
                </v-card>
            </v-col>
        </v-row>
    </section>
</template>

<style scoped>
.figure-anchor-card {
    cursor: pointer;
}
</style>
