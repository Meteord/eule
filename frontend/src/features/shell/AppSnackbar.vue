<script setup lang="ts">
import { useNotifications } from "@/composables/useNotifications";

const { state, dismiss } = useNotifications();
</script>

<template>
    <v-snackbar v-model="state.visible" :color="state.current?.color" :timeout="6000" location="bottom right">
        {{ state.current?.text }}
        <template #actions>
            <v-btn variant="text" @click="dismiss">Dismiss</v-btn>
        </template>
    </v-snackbar>
</template>
