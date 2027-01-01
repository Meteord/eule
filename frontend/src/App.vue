<script setup lang="ts">
import AppShell from "@/features/shell/AppShell.vue";
import AppSnackbar from "@/features/shell/AppSnackbar.vue";
import NoteEditorHost from "@/features/notes/NoteEditorHost.vue";
</script>

<template>
    <v-app>
        <AppShell>
            <router-view />
        </AppShell>
        <NoteEditorHost />
        <AppSnackbar />
    </v-app>
</template>
