import { reactive } from "vue";
import type { NoteParent, NoteResponse } from "@/api/types";

export interface NoteEditorContext {
    parent: NoteParent;
    label?: string;
    paperId?: string;
    paperTitle?: string;
}

export interface NoteEditorState {
    open: boolean;
    mode: "create" | "edit";
    noteId: string | undefined;
    initialNote: NoteResponse | undefined;
    context: NoteEditorContext | undefined;
    loading: boolean;
}

const state = reactive<NoteEditorState>({
    open: false,
    mode: "create",
    noteId: undefined,
    initialNote: undefined,
    context: undefined,
    loading: false
});

export function openCreateNote(context: NoteEditorContext) {
    state.open = true;
    state.mode = "create";
    state.noteId = undefined;
    state.initialNote = undefined;
    state.context = context;
    state.loading = false;
}

export function openEditNote(note: NoteResponse, context?: NoteEditorContext) {
    state.open = true;
    state.mode = "edit";
    state.noteId = note.id;
    state.initialNote = note;
    state.context = context ?? { parent: note.parent };
    state.loading = false;
}

export function openNoteById(id: string, context?: NoteEditorContext) {
    state.open = true;
    state.mode = "edit";
    state.noteId = id;
    state.initialNote = undefined;
    state.context = context;
    state.loading = true;
}

export function closeNoteEditor() {
    state.open = false;
    state.mode = "create";
    state.noteId = undefined;
    state.initialNote = undefined;
    state.context = undefined;
    state.loading = false;
}

export function useNoteEditor() {
    return {
        state,
        openCreate: openCreateNote,
        openEdit: openEditNote,
        openById: openNoteById,
        close: closeNoteEditor
    };
}
