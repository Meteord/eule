import type { RouteRecordRaw } from "vue-router";
import CategoriesPage from "@/pages/CategoriesPage.vue";
import IngestPage from "@/pages/IngestPage.vue";
import NotFoundPage from "@/pages/NotFoundPage.vue";
import PaperDetailPage from "@/pages/PaperDetailPage.vue";
import SearchPage from "@/pages/SearchPage.vue";
import WebPageDetailPage from "@/pages/WebPageDetailPage.vue";

export const routes: RouteRecordRaw[] = [
    {
        path: "/",
        name: "search",
        component: SearchPage,
        meta: { title: "Search" }
    },
    {
        path: "/papers/:id",
        name: "paper-detail",
        component: PaperDetailPage,
        props: true,
        meta: { title: "Paper" }
    },
    {
        path: "/web-pages/:id",
        name: "web-page-detail",
        component: WebPageDetailPage,
        props: true,
        meta: { title: "Web page" }
    },
    {
        path: "/ingest",
        name: "ingest",
        component: IngestPage,
        meta: { title: "Ingest" }
    },
    {
        path: "/categories",
        name: "categories",
        component: CategoriesPage,
        meta: { title: "Categories" }
    },
    {
        path: "/:pathMatch(.*)*",
        name: "not-found",
        component: NotFoundPage,
        meta: { title: "Not found" }
    }
];
