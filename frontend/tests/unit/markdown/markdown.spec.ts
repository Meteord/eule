import { describe, expect, it } from "vitest";
import { plainTextPreview, renderMarkdown } from "@/features/markdown/markdown";

function dom(html: string): HTMLElement {
    const container = document.createElement("div");
    container.innerHTML = html;
    return container;
}

describe("renderMarkdown", () => {
    it("renders safe markdown constructs and tables", () => {
        const html = renderMarkdown("# Heading\n\n**bold** _em_ ~~gone~~\n\n- one\n- two\n\n| a | b |\n| - | - |\n| 1 | 2 |\n\n`code`");
        const el = dom(html);
        expect(el.querySelector("h1")?.textContent).toBe("Heading");
        expect(el.querySelector("strong")?.textContent).toBe("bold");
        expect(el.querySelector("em")?.textContent).toBe("em");
        expect(el.querySelector("s, del")?.textContent).toBe("gone");
        expect(el.querySelectorAll("li")).toHaveLength(2);
        expect(el.querySelector("table th")?.textContent).toBe("a");
        expect(el.querySelector("code")?.textContent).toBe("code");
    });

    it("escapes raw HTML and strips scripts, iframes and event handlers", () => {
        const html = renderMarkdown(
            '<script>alert("xss")</script>\n\n<img src="https://evil.example/x.png" onerror="alert(1)">\n\n<iframe src="https://evil.example"></iframe>\n\n<b>raw</b>'
        );
        const el = dom(html);
        expect(el.querySelector("script")).toBeNull();
        expect(el.querySelector("img")).toBeNull();
        expect(el.querySelector("iframe")).toBeNull();
        expect(el.querySelector("b")).toBeNull();
        expect(el.querySelector("[onerror]")).toBeNull();
        expect(html).not.toContain("<script");
        expect(el.textContent).toContain("<script>");
        expect(el.textContent).toContain("<b>raw</b>");
    });

    it("rejects javascript:, data: and vbscript: links", () => {
        const html = renderMarkdown(
            "[js](javascript:alert(1)) [data](data:text/html,<script>alert(1)</script>) [vb](vbscript:msgbox(1)) [raw](<javascript:alert(1)>)"
        );
        const el = dom(html);
        const links = Array.from(el.querySelectorAll("a"));
        for (const link of links) {
            expect(link.getAttribute("href") ?? "").not.toMatch(/^(?:javascript|data|vbscript):/i);
        }
        expect(html).not.toMatch(/href=["'](?:javascript|data|vbscript):/i);
    });

    it("adds noopener target rel to external http links and leaves relative links alone", () => {
        const html = renderMarkdown("[external](https://example.com/page) [relative](/papers/p1) [anchor](#section)");
        const el = dom(html);
        const external = el.querySelector('a[href="https://example.com/page"]');
        expect(external?.getAttribute("target")).toBe("_blank");
        expect(external?.getAttribute("rel")).toContain("noopener");
        expect(external?.getAttribute("rel")).toContain("noreferrer");
        expect(external?.getAttribute("rel")).toContain("nofollow");
        const relative = el.querySelector('a[href="/papers/p1"]');
        expect(relative?.getAttribute("target")).toBeNull();
        expect(relative?.getAttribute("rel")).toBeNull();
        const anchor = el.querySelector('a[href="#section"]');
        expect(anchor?.getAttribute("target")).toBeNull();
    });

    it("renders markdown images as plain alt text only", () => {
        const html = renderMarkdown("Before ![diagram alt](https://evil.example/tracker.png) after");
        const el = dom(html);
        expect(el.querySelector("img")).toBeNull();
        expect(html).not.toContain("tracker.png");
        expect(el.textContent).toContain("diagram alt");
    });

    it("uses the markdown link title attribute safely", () => {
        const html = renderMarkdown('[safe](https://example.com "Title")');
        const el = dom(html);
        const link = el.querySelector("a");
        expect(link?.getAttribute("title")).toBe("Title");
        expect(link?.getAttribute("rel")).toContain("noopener");
    });

    it("handles empty input", () => {
        expect(renderMarkdown("")).toBe("");
    });
});

describe("plainTextPreview", () => {
    it("strips markdown formatting and normalizes whitespace", () => {
        const preview = plainTextPreview("# Title\n\nThis is **bold** with [a link](https://example.com) and `code`.\n\n- item one\n- item two", 200);
        expect(preview).toContain("Title");
        expect(preview).toContain("This is bold with a link and code.");
        expect(preview).not.toContain("**");
        expect(preview).not.toContain("https://example.com");
        expect(preview).not.toContain("#");
        expect(preview.replace(/\s+/g, " ")).toBe(preview);
    });

    it("truncates long text with an ellipsis", () => {
        const preview = plainTextPreview("word ".repeat(100), 30);
        expect(preview.length).toBeLessThanOrEqual(30);
        expect(preview.endsWith("…")).toBe(true);
    });

    it("returns an empty string for empty input", () => {
        expect(plainTextPreview("")).toBe("");
        expect(plainTextPreview("   ")).toBe("");
    });
});
