<script setup lang="ts">
const navItems = [
    { label: "Search", to: { name: "search" } },
    { label: "Ingest", to: { name: "ingest" } },
    { label: "Categories", to: { name: "categories" } }
] as const;
</script>

<template>
    <v-app-bar color="primary" density="comfortable" flat>
        <v-app-bar-title>
            <router-link to="/" class="text-decoration-none text-white">Eule</router-link>
        </v-app-bar-title>
        <v-btn v-for="item in navItems" :key="item.label" :to="item.to" variant="text">
            {{ item.label }}
        </v-btn>
    </v-app-bar>
    <v-main>
        <v-container class="py-6">
            <slot />
        </v-container>
    </v-main>
</template>
