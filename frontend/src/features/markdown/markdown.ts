import MarkdownIt from "markdown-it";
import type { MarkdownIt as MarkdownItInstance, Token } from "markdown-it";
import DOMPurify from "dompurify";

const ALLOWED_TAGS = [
    "p",
    "br",
    "strong",
    "em",
    "del",
    "s",
    "code",
    "pre",
    "blockquote",
    "ul",
    "ol",
    "li",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "a",
    "hr",
    "table",
    "thead",
    "tbody",
    "tr",
    "th",
    "td"
];

const ALLOWED_URI_REGEXP = /^(?:(?:https?|mailto):|\/(?!\/)|#|\.{1,2}\/)/i;

function escapeHtml(value: string): string {
    return value.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;").replace(/'/g, "&#39;");
}

export function createMarkdownIt(): MarkdownItInstance {
    const md = new MarkdownIt({
        html: false,
        linkify: true,
        breaks: false,
        typographer: false
    });

    // Remote images are not allowed in v1: render alt text only.
    md.renderer.rules.image = (tokens, idx) => {
        const token = tokens[idx];
        const alt = token?.content ?? "";
        return escapeHtml(alt);
    };

    return md;
}

const markdown = createMarkdownIt();

export function renderMarkdown(source: string): string {
    const raw = markdown.render(source ?? "");
    const sanitized = DOMPurify.sanitize(raw, {
        ALLOWED_TAGS,
        ALLOWED_ATTR: ["href", "title"],
        ALLOWED_URI_REGEXP,
        ALLOW_DATA_ATTR: false,
        FORBID_TAGS: ["img", "script", "style", "iframe", "object", "embed", "form", "input", "button", "textarea", "select", "svg", "math"],
        FORBID_ATTR: ["style", "srcset", "onerror", "onclick", "onload"]
    }) as unknown as string;

    if (typeof document === "undefined") return sanitized;

    const template = document.createElement("template");
    template.innerHTML = sanitized;
    template.content.querySelectorAll("a").forEach(anchor => {
        const href = anchor.getAttribute("href") ?? "";
        if (/^https?:\/\//i.test(href)) {
            anchor.setAttribute("target", "_blank");
            anchor.setAttribute("rel", "noopener noreferrer nofollow");
        }
    });
    return template.innerHTML;
}

function inlineText(token: Token): string {
    if (!token.children) return token.content;
    const parts: string[] = [];
    for (const child of token.children) {
        if (child.type === "text" || child.type === "code_inline") {
            parts.push(child.content);
        } else if (child.type === "image") {
            parts.push(child.content);
        } else if (child.type === "softbreak" || child.type === "hardbreak") {
            parts.push(" ");
        } else if (child.type === "code_block" || child.type === "fence") {
            parts.push(child.content);
        }
    }
    return parts.join("");
}

export function plainTextPreview(source: string, maxLength = 200): string {
    const trimmed = (source ?? "").trim();
    if (!trimmed) return "";
    const tokens = markdown.parse(trimmed, {});
    const parts: string[] = [];
    for (const token of tokens) {
        if (token.type === "inline") {
            parts.push(inlineText(token));
        } else if (token.type === "fence" || token.type === "code_block") {
            parts.push(token.content);
        } else if (token.type === "list_item_open") {
            parts.push(" ");
        }
    }
    const text = parts.join(" ").replace(/\s+/g, " ").trim();
    if (text.length <= maxLength) return text;
    if (maxLength <= 1) return "…".slice(0, maxLength);
    return `${text.slice(0, maxLength - 1).trimEnd()}…`;
}
