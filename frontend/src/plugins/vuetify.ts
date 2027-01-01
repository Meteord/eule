import { createVuetify } from "vuetify";
import { aliases, mdi } from "vuetify/iconsets/mdi";

export const vuetify = createVuetify({
    icons: {
        defaultSet: "mdi",
        aliases,
        sets: { mdi }
    },
    theme: {
        defaultTheme: "light",
        themes: {
            light: {
                colors: {
                    primary: "#8c5a16",
                    secondary: "#5b6b7a",
                    error: "#c62828",
                    success: "#2e7d32",
                    info: "#0277bd",
                    warning: "#ed6c02"
                }
            },
            dark: {
                colors: {
                    primary: "#e2a85c",
                    secondary: "#94a3b8",
                    error: "#ef5350",
                    success: "#66bb6a",
                    info: "#42a5f5",
                    warning: "#ffb74d"
                }
            }
        }
    },
    defaults: {
        VBtn: { density: "comfortable" },
        VTextField: { density: "comfortable", variant: "outlined" }
    }
});
