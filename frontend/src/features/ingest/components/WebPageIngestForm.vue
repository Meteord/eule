<script setup lang="ts">
import { ref } from "vue";
import { formatApiError } from "@/api/client";
import { createWebPage } from "@/api/webPages";

const emit = defineEmits<{ success: [pageId: string]; error: [message: string] }>();
const url = ref("");
const busy = ref(false);

async function submit() {
    const value = url.value.trim();
    if (!value || busy.value) return;
    busy.value = true;
    try {
        const result = await createWebPage(value);
        url.value = "";
        emit("success", result.page_id);
    } catch (error) {
        emit("error", formatApiError(error));
    } finally {
        busy.value = false;
    }
}
</script>

<template>
    <v-card variant="outlined" class="mb-6">
        <v-card-title class="text-subtitle-1">Add web page</v-card-title>
        <v-card-text>
            <p class="text-medium-emphasis mb-3">
                Fetch one HTML page and extract its readable text and headings. JavaScript-only pages, private networks and PDFs are not accepted here. Use the
                paper URL source for a PDF.
            </p>
            <v-form @submit.prevent="submit">
                <div class="d-flex ga-2 align-start">
                    <v-text-field
                        v-model="url"
                        label="Web page URL"
                        placeholder="https://example.com/article"
                        type="url"
                        density="compact"
                        hide-details="auto"
                        :disabled="busy"
                        data-web-page-url
                    />
                    <v-btn type="submit" color="primary" :loading="busy" :disabled="!url.trim()">Add page</v-btn>
                </div>
            </v-form>
        </v-card-text>
    </v-card>
</template>
