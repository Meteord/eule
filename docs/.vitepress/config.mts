import { readdirSync, readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { defineConfig } from "vitepress";
import llmstxt from "vitepress-plugin-llms";
import { withMermaid } from "vitepress-plugin-mermaid";

// GitHub Pages project site: https://meteord.github.io/eule/
// For a custom domain set DOCS_BASE=/ and DOCS_ORIGIN=https://docs.example.com.
const origin = process.env.DOCS_ORIGIN ?? "https://meteord.github.io";
const base = process.env.DOCS_BASE ?? "/eule/";
const basePath = base === "/" ? "" : base.replace(/\/$/, "");
const siteUrl = `${origin}${basePath}`;

const docsRoot = path.resolve(fileURLToPath(new URL("..", import.meta.url)));
const adrDir = path.join(docsRoot, "adr");

// The ADR sidebar is derived from the files so a new ADR only needs to be
// added to docs/adr/ and its index table.
const adrItems = readdirSync(adrDir)
    .filter(name => /^\d{4}-.*\.md$/.test(name))
    .sort()
    .map(name => {
        const source = readFileSync(path.join(adrDir, name), "utf8");
        const heading = source.match(/^#\s+(.+)$/m)?.[1]?.trim() ?? name.replace(/\.md$/, "");
        return { text: heading, link: `/adr/${name.replace(/\.md$/, "")}` };
    });

const guideSidebar = [
    {
        text: "Using Eule",
        items: [
            { text: "Overview", link: "/guide/" },
            { text: "Papers", link: "/guide/papers" },
            { text: "Notes & annotations", link: "/guide/notes" },
            { text: "Categories & ratings", link: "/guide/categories" },
            { text: "Search", link: "/guide/search" },
            { text: "Adding papers", link: "/guide/ingest" }
        ]
    }
];

const operationsSidebar = [
    {
        text: "Operations",
        items: [
            { text: "Overview", link: "/operations/" },
            { text: "Local stack", link: "/operations/local-stack" },
            { text: "Configuration", link: "/operations/configuration" },
            { text: "Backups", link: "/operations/backups" }
        ]
    }
];

const developmentSidebar = [
    {
        text: "Development",
        items: [
            { text: "Overview", link: "/development/" },
            { text: "Frontend", link: "/development/frontend" },
            { text: "Retrieval evaluation", link: "/development/retrieval-evaluation" },
            { text: "Working on these docs", link: "/development/docs" }
        ]
    },
    {
        text: "Design",
        items: [
            { text: "Architecture", link: "/architecture" },
            { text: "Decision records", link: "/adr/" }
        ]
    }
];

const adrSidebar = [
    {
        text: "Decision records",
        items: [{ text: "Overview", link: "/adr/" }, ...adrItems]
    }
];

// Match GitHub's heading anchors (no leading underscore for numbered headings,
// no collapsed double hyphens) so #links work both in the repo and on the site.
const slugify = (str: string) =>
    str
        .normalize("NFKD")
        .replace(/[\u0300-\u036f]/g, "")
        .toLowerCase()
        .trim()
        .replace(/[^\p{L}\p{N}\s_-]/gu, "")
        .trim()
        // Deliberately not collapsed: GitHub keeps one hyphen per space, e.g.
        // "questions / follow-up" becomes "questions--follow-up".
        .replace(/ /g, "-");

// https://vitepress.dev/reference/site-config
export default withMermaid(
    defineConfig({
        title: "Eule",
        description: "Documentation for Eule, a local research knowledge base for papers, notes and figures.",
        base,
        cleanUrls: true,
        lastUpdated: true,
        head: [
            ["link", { rel: "icon", type: "image/svg+xml", href: `${base}eule.svg`, media: "(prefers-color-scheme: light)" }],
            ["link", { rel: "icon", type: "image/svg+xml", href: `${base}eule-dark.svg`, media: "(prefers-color-scheme: dark)" }]
        ],
        sitemap: {
            hostname: origin,
            // SitemapStream resolves entry URLs against the origin and drops
            // any hostname path, so prepend the base path to each entry.
            transformItems: items => items.map(item => ({ ...item, url: `${base}${item.url.replace(/^\//, "")}` }))
        },
        markdown: {
            anchor: { slugify },
            headers: { slugify },
            toc: { slugify }
        },
        themeConfig: {
            logo: {
                light: "/eule.svg",
                dark: "/eule-dark.svg"
            },
            nav: [
                { text: "Using Eule", link: "/guide/", activeMatch: "^/guide/" },
                { text: "Operations", link: "/operations/", activeMatch: "^/operations/" },
                { text: "Architecture", link: "/architecture", activeMatch: "^/architecture" },
                { text: "Development", link: "/development/", activeMatch: "^/(development|adr)/" }
            ],
            sidebar: {
                "/guide/": guideSidebar,
                "/operations/": operationsSidebar,
                "/development/": developmentSidebar,
                "/architecture": developmentSidebar,
                "/adr/": adrSidebar
            },
            outline: { level: [2, 3], label: "On this page" },
            socialLinks: [{ icon: "github", link: "https://github.com/Meteord/eule" }],
            editLink: {
                pattern: "https://github.com/Meteord/eule/blob/main/docs/:path",
                text: "Edit this page on GitHub"
            },
            search: {
                provider: "local"
            },
            docFooter: { prev: "Previous page", next: "Next page" },
            darkModeSwitchLabel: "Appearance",
            lightModeSwitchTitle: "Switch to light theme",
            darkModeSwitchTitle: "Switch to dark theme",
            sidebarMenuLabel: "Menu",
            returnToTopLabel: "Back to top",
            externalLinkIcon: true,
            lastUpdated: {
                text: "Last updated",
                formatOptions: {
                    dateStyle: "short",
                    timeStyle: "short"
                }
            }
        },
        vite: {
            optimizeDeps: {
                // mermaid 11 depends on fastdom, whose UMD build has no default
                // export. Pre-bundling it fixes dev mode (same workaround as
                // it-at-m/mucgpt).
                include: ["fastdom", "fastdom/extensions/fastdom-promised.js"]
            },
            plugins: [llmstxt({ baseUrl: siteUrl })]
        }
    })
);
