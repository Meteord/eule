<script setup lang="ts">
defineProps<{ id: string }>();
</script>

<template>
    <section>
        <h1 class="text-h4 mb-2">Paper</h1>
        <p class="text-medium-emphasis">
            Paper ID: <code>{{ id }}</code>
        </p>
        <p class="mb-4">The reader, metadata editing, notes and citations arrive in #71.</p>
        <v-btn variant="text" :to="{ name: 'search' }">Back to Search</v-btn>
    </section>
</template>
