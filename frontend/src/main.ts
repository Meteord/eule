import { createApp } from "vue";
import { VueQueryPlugin } from "@tanstack/vue-query";
import "@fontsource/roboto/300.css";
import "@fontsource/roboto/400.css";
import "@fontsource/roboto/500.css";
import "@fontsource/roboto/700.css";
import "@mdi/font/css/materialdesignicons.css";
import "vuetify/styles";
import "./styles/main.css";
import App from "./App.vue";
import { createQueryClient } from "./api/queryClient";
import { vuetify } from "./plugins/vuetify";
import router from "./router";

const app = createApp(App);
app.use(vuetify);
app.use(router);
app.use(VueQueryPlugin, { queryClient: createQueryClient() });
app.mount("#app");
