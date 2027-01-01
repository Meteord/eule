import { fileURLToPath, URL } from "node:url";
import vue from "@vitejs/plugin-vue";
import vuetify from "vite-plugin-vuetify";
import { defineConfig } from "vitest/config";

export default defineConfig({
    plugins: [vue(), vuetify({ autoImport: true })],
    resolve: { alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) } },
    server: {
        port: 5173,
        strictPort: true,
        proxy: {
            "/api": { target: "http://localhost:8000", changeOrigin: false }
        }
    },
    test: {
        environment: "jsdom",
        setupFiles: ["./tests/setup.ts"],
        include: ["tests/**/*.spec.ts"],
        server: {
            deps: {
                inline: ["vuetify"]
            }
        }
    }
});
