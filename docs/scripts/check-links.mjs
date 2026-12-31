#!/usr/bin/env node
/**
 * Fails on internal links and #anchors that do not resolve against the built site.
 *
 * VitePress already fails the build on links to missing pages, but it does not
 * validate `#fragments` or every link in the source. This runs after
 * `vitepress build` and uses the generated HTML ids as the source of truth for
 * anchors, so it cannot drift from the real slugifier.
 *
 * Usage: pnpm build && pnpm check:links
 */
import { existsSync, readFileSync, readdirSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import MarkdownIt from "markdown-it";

const docsRoot = path.resolve(fileURLToPath(new URL("..", import.meta.url)));
const distRoot = path.join(docsRoot, ".vitepress", "dist");
const markdown = new MarkdownIt();
const EXTERNAL_SCHEME = /^[a-z][a-z0-9+.-]*:/i;

const HTML_ENTITIES = new Map([
    ["amp", "&"],
    ["lt", "<"],
    ["gt", ">"],
    ["quot", '"'],
    ["#39", "'"]
]);

function decodeEntities(value) {
    // One pass only: chained replaces would decode `&amp;#39;` twice.
    return value.replace(/&(amp|lt|gt|quot|#39);/g, (_, entity) => HTML_ENTITIES.get(entity));
}

function markdownFiles(dir) {
    return readdirSync(dir, { withFileTypes: true }).flatMap(entry => {
        if (entry.name === "node_modules" || entry.name === ".vitepress") return [];
        const full = path.join(dir, entry.name);
        if (entry.isDirectory()) return markdownFiles(full);
        return entry.name.endsWith(".md") ? [full] : [];
    });
}

/** Destinations of Markdown links and images, ignoring inline code. */
function destinations(source) {
    return markdown
        .parse(source, {})
        .flatMap(token => (token.type === "inline" ? (token.children ?? []) : []))
        .filter(token => token.type !== "code_inline")
        .flatMap(token => {
            if (token.type === "link_open") return [token.attrGet("href")];
            if (token.type === "image") return [token.attrGet("src")];
            return [];
        })
        .filter(Boolean);
}

/** Built HTML file for a resolved source path and the raw link path. */
function builtHtmlPath(resolved, pathPart) {
    let relative = path.relative(docsRoot, resolved);
    if (relative.endsWith(".md")) {
        relative = `${relative.slice(0, -3)}.html`;
    } else if (relative.endsWith(".html")) {
        // Explicit .html targets stay as they are.
    } else if (pathPart.endsWith("/") || relative === "") {
        relative = path.join(relative, "index.html");
    } else {
        relative = `${relative}.html`;
    }
    return path.join(distRoot, relative);
}

function main() {
    if (!existsSync(distRoot)) {
        console.error(`Built site not found at ${distRoot}. Run "pnpm build" first.`);
        process.exit(1);
    }

    const errors = [];
    const files = markdownFiles(docsRoot);

    for (const file of files) {
        const relativeSource = path.relative(docsRoot, file);
        for (const target of destinations(readFileSync(file, "utf8"))) {
            if (EXTERNAL_SCHEME.test(target) || target.startsWith("//")) continue;

            const hashIndex = target.indexOf("#");
            const pathPart = hashIndex >= 0 ? target.slice(0, hashIndex) : target;
            const anchor = hashIndex >= 0 ? decodeEntities(target.slice(hashIndex + 1)) : "";
            const extension = path.extname(pathPart).toLowerCase();
            if (extension && extension !== ".md" && extension !== ".html") continue;

            const resolved = pathPart === "" ? file : pathPart.startsWith("/") ? path.join(docsRoot, pathPart) : path.resolve(path.dirname(file), pathPart);
            if (!resolved.startsWith(docsRoot)) {
                errors.push(`${relativeSource}: ${target} (outside the docs tree)`);
                continue;
            }

            const built = builtHtmlPath(resolved, pathPart);
            if (!existsSync(built)) {
                errors.push(`${relativeSource}: ${target} (page not found: ${path.relative(docsRoot, built)})`);
                continue;
            }
            if (anchor && !readFileSync(built, "utf8").includes(`id="${anchor}"`)) {
                errors.push(`${relativeSource}: ${target} (anchor not found)`);
            }
        }
    }

    if (errors.length > 0) {
        console.error(`Found ${errors.length} broken internal link(s):`);
        for (const error of errors) console.error(`  ${error}`);
        process.exit(1);
    }
    console.log(`Internal links and anchors OK (${files.length} markdown files).`);
}

main();
