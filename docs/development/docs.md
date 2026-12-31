---
title: Working on these docs
description: How the VitePress documentation site is built, previewed and deployed.
---

# Working on these docs

This site is a [VitePress](https://vitepress.dev/) project rooted in `docs/`. The Markdown files in `docs/` are both the repository documentation and the pages of the site: `architecture.md` is served at `/architecture`, ADRs under `/adr/`, and the sections `guide/`, `operations/` and `development/` live next to them. The site is English-only.

## Commands

Run from `docs/` (pnpm only, like the SPA):

```bash
pnpm install
pnpm dev           # http://localhost:5174/eule/ — 5174 avoids the SPA's 5173
pnpm build         # static site in .vitepress/dist; fails on dead links
pnpm check:links   # after a build: validates #anchors and links in markdown
pnpm lint          # prettier --check
pnpm fix           # prettier --write
pnpm check:docs    # build + check:links
```

`pnpm install` may warn about ignored build scripts for `esbuild`; the package.json allows it via `pnpm.onlyBuiltDependencies`, so a normal install works. `docs/node_modules`, `.vitepress/cache` and `.vitepress/dist` are gitignored.

## Layout and configuration

- `docs/.vitepress/config.mts` — site title, `base`, nav, sidebars, search, edit links, Mermaid and `llms.txt` plugin.
- `docs/.vitepress/theme/` — default theme plus `style.css` (brand colors, dark/light-only image helper classes).
- `docs/public/` — static assets served from the site root (`eule.svg` for light backgrounds, `eule-dark.svg` for dark ones).
- `docs/scripts/check-links.mjs` — checks internal links and `#anchors` against the built HTML.

## Adding a page

1. Create the Markdown file in the right section directory, with a first-level heading (and optional frontmatter `title`/`description`).
2. Add it to the matching sidebar array in `config.mts` (`guideSidebar`, `operationsSidebar`, `developmentSidebar`).
3. Use relative links ending in `.md` (e.g. `../architecture.md#section`) so links work both in VitePress and when browsing the repo on GitHub. `pnpm check:links` verifies pages and anchors.
4. Run `pnpm build` and `pnpm check:links`, then `pnpm lint` (or `pnpm fix`).

## Diagrams and images

Fenced `mermaid` blocks render as diagrams through `vitepress-plugin-mermaid` — no extra setup. For theme-specific images, append a class: `![Overview](./diagram.png){.light-only}` is shown only in light mode and `.dark-only` only in dark mode. Remember the pre-commit `check-added-large-files` limit of 1 MB per file.

## ADRs

The ADR sidebar is generated in `config.mts` from the `NNNN-*.md` files in `docs/adr/`, so a new ADR only needs to be added to the files and the index table in `docs/adr/index.md` (see the process in [ADR 0001](../adr/0001-record-architecture-decisions.md)). The index is served at `/adr/`.

## Generated agent files

`vitepress-plugin-llms` generates `/llms.txt`, `/llms-full.txt` and per-page Markdown files in the build output, so coding agents can consume the docs without scraping HTML.

## Deployment

GitHub Actions (`.github/workflows/docs.yml`) builds and checks the site on pull requests touching `docs/**`, and on pushes to `main` deploys the built site to GitHub Pages at `https://meteord.github.io/eule/`. The `base` in the config defaults to `/eule/`; for a custom domain set `DOCS_BASE=/` and `DOCS_ORIGIN=https://your.domain` (used for the sitemap and `llms.txt` base URL). Pages must be enabled once in the repository settings with **Source: GitHub Actions**.
