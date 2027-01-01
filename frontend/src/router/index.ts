import { createRouter, createWebHistory } from "vue-router";
import { routes } from "./routes";

export const router = createRouter({
    history: createWebHistory(import.meta.env.BASE_URL),
    routes,
    scrollBehavior: () => ({ top: 0 })
});

router.afterEach(to => {
    const title = typeof to.meta.title === "string" ? to.meta.title : undefined;
    document.title = title ? `${title} · Eule` : "Eule";
});

export default router;
