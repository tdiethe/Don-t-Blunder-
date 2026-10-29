// Sharing: plain links to each network's own share page (no third-party scripts
// or trackers on our pages), the phone's share sheet where there is one, and
// "Copy link". Share.html(...) gives the markup; Share.wire(el) makes it work.
"use strict";

const Share = {
  // Absolute URL for a path on this site.
  url(path = "/") { return new URL(path, location.origin).href; },

  networks(text, url) {
    const t = encodeURIComponent(text), u = encodeURIComponent(url), both = encodeURIComponent(`${text} ${url}`);
    return [
      ["WhatsApp", `https://wa.me/?text=${both}`],
      ["X", `https://twitter.com/intent/tweet?text=${t}&url=${u}`],
      ["Facebook", `https://www.facebook.com/sharer/sharer.php?u=${u}`],
      ["Bluesky", `https://bsky.app/intent/compose?text=${both}`],
      ["Reddit", `https://www.reddit.com/submit?url=${u}&title=${t}`],
      ["Email", `mailto:?subject=${encodeURIComponent("Don't Blunder??")}&body=${both}`],
    ];
  },

  // A row of share links. ``label``: the summary text when ``collapsed``.
  html({ text, path = "/", label = "Share", collapsed = false }) {
    const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
    const url = this.url(path);
    const row = `<div class="share-row" data-share-text="${esc(text)}" data-share-url="${esc(url)}">` +
      (navigator.share ? `<button type="button" class="btn share-native">Share…</button>` : "") +
      this.networks(text, url).map(([name, href]) =>
        `<a class="btn secondary" href="${esc(href)}" target="_blank" rel="noopener">${name}</a>`).join("") +
      `<button type="button" class="btn secondary share-copy">Copy link</button>` +
      `<span class="small share-msg" aria-live="polite"></span></div>`;
    return collapsed ? `<details class="share"><summary>${esc(label)}</summary>${row}</details>` : row;
  },

  // Make the buttons in ``root`` work (call after inserting Share.html()).
  wire(root) {
    for (const row of root.querySelectorAll(".share-row")) {
      const text = row.dataset.shareText, url = row.dataset.shareUrl;
      const msg = row.querySelector(".share-msg");
      const native = row.querySelector(".share-native");
      if (native) native.onclick = () => navigator.share({ title: "Don't Blunder??", text, url }).catch(() => {});
      row.querySelector(".share-copy").onclick = async () => {
        try {
          await navigator.clipboard.writeText(url);
          msg.textContent = "Link copied.";
        } catch (_) {
          msg.textContent = url;  // no clipboard access: show it to copy by hand
        }
      };
    }
  },
};

window.Share = Share;
