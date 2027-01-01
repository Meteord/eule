<script setup lang="ts">
import AppShell from "@/features/shell/AppShell.vue";
import AppSnackbar from "@/features/shell/AppSnackbar.vue";
</script>

<template>
    <v-app>
        <AppShell>
            <router-view />
        </AppShell>
        <AppSnackbar />
    </v-app>
</template>
