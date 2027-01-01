<script setup lang="ts">
import { watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { getNote } from "@/api/notes";
import { useNotifications } from "@/composables/useNotifications";
import NoteEditorDrawer from "./NoteEditorDrawer.vue";
import { openNoteById, useNoteEditor } from "./useNoteEditor";

const route = useRoute();
const router = useRouter();
const { notifyError } = useNotifications();
const editor = useNoteEditor();
const state = editor.state;

function queryNote(value: unknown): string | null {
    if (typeof value === "string") return value.trim() || null;
    if (Array.isArray(value)) {
        for (const item of value) {
            if (typeof item === "string" && item.trim()) return item.trim();
        }
    }
    return null;
}

function replaceNoteQuery(noteId: string | null) {
    const query: Record<string, string> = {};
    for (const [key, value] of Object.entries(route.query)) {
        if (key === "note") continue;
        if (typeof value === "string") query[key] = value;
    }
    if (noteId) query.note = noteId;
    void router.replace({ path: route.path, query });
}

async function loadNoteFromQuery(id: string) {
    if (state.open && state.mode === "edit" && state.noteId === id && (state.initialNote || state.loading)) return;
    openNoteById(id);
    try {
        const note = await getNote(id);
        if (state.noteId === id && state.open) {
            state.initialNote = note;
            if (!state.context) state.context = { parent: note.parent };
        }
    } catch (error) {
        if (state.noteId === id) {
            notifyError(error);
            editor.close();
        }
    } finally {
        if (state.noteId === id) state.loading = false;
    }
}

watch(
    () => queryNote(route.query.note),
    id => {
        if (id) void loadNoteFromQuery(id);
    },
    { immediate: true }
);

watch(
    () => [state.open, state.mode, state.noteId] as const,
    ([open, mode, noteId]) => {
        const current = queryNote(route.query.note);
        if (open && mode === "edit" && noteId) {
            if (current !== noteId) replaceNoteQuery(noteId);
        } else if (!open && current) {
            replaceNoteQuery(null);
        }
    }
);
</script>

<template>
    <NoteEditorDrawer v-if="state.open" />
</template>
