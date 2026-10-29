// Sharing: plain links to each network's own share page (no third-party scripts
// or trackers on our pages), the phone's share sheet where there is one, and
// "Copy link". Share.html(...) gives the markup; Share.wire(el) makes it work.
//
// The icons from Font Awesome Free 6.7.2 (https://fontawesome.com), by
// Fonticons, Inc., licensed CC BY 4.0 (https://creativecommons.org/licenses/by/4.0/).
// Only the paths used here are embedded (no web font or script); credited on /about.
"use strict";

const SHARE_ICONS = {
  "whatsapp": ["0 0 448 512", "M380.9 97.1C339 55.1 283.2 32 223.9 32c-122.4 0-222 99.6-222 222 0 39.1 10.2 77.3 29.6 111L0 480l117.7-30.9c32.4 17.7 68.9 27 106.1 27h.1c122.3 0 224.1-99.6 224.1-222 0-59.3-25.2-115-67.1-157zm-157 341.6c-33.2 0-65.7-8.9-94-25.7l-6.7-4-69.8 18.3L72 359.2l-4.4-7c-18.5-29.4-28.2-63.3-28.2-98.2 0-101.7 82.8-184.5 184.6-184.5 49.3 0 95.6 19.2 130.4 54.1 34.8 34.9 56.2 81.2 56.1 130.5 0 101.8-84.9 184.6-186.6 184.6zm101.2-138.2c-5.5-2.8-32.8-16.2-37.9-18-5.1-1.9-8.8-2.8-12.5 2.8-3.7 5.6-14.3 18-17.6 21.8-3.2 3.7-6.5 4.2-12 1.4-32.6-16.3-54-29.1-75.5-66-5.7-9.8 5.7-9.1 16.3-30.3 1.8-3.7.9-6.9-.5-9.7-1.4-2.8-12.5-30.1-17.1-41.2-4.5-10.8-9.1-9.3-12.5-9.5-3.2-.2-6.9-.2-10.6-.2-3.7 0-9.7 1.4-14.8 6.9-5.1 5.6-19.4 19-19.4 46.3 0 27.3 19.9 53.7 22.6 57.4 2.8 3.7 39.1 59.7 94.8 83.8 35.2 15.2 49 16.5 66.6 13.9 10.7-1.6 32.8-13.4 37.4-26.4 4.6-13 4.6-24.1 3.2-26.4-1.3-2.5-5-3.9-10.5-6.6z"],
  "x-twitter": ["0 0 512 512", "M389.2 48h70.6L305.6 224.2 487 464H345L233.7 318.6 106.5 464H35.8L200.7 275.5 26.8 48H172.4L272.9 180.9 389.2 48zM364.4 421.8h39.1L151.1 88h-42L364.4 421.8z"],
  "facebook": ["0 0 512 512", "M512 256C512 114.6 397.4 0 256 0S0 114.6 0 256C0 376 82.7 476.8 194.2 504.5V334.2H141.4V256h52.8V222.3c0-87.1 39.4-127.5 125-127.5c16.2 0 44.2 3.2 55.7 6.4V172c-6-.6-16.5-1-29.6-1c-42 0-58.2 15.9-58.2 57.2V256h83.6l-14.4 78.2H287V510.1C413.8 494.8 512 386.9 512 256h0z"],
  "bluesky": ["0 0 512 512", "M111.8 62.2C170.2 105.9 233 194.7 256 242.4c23-47.6 85.8-136.4 144.2-180.2c42.1-31.6 110.3-56 110.3 21.8c0 15.5-8.9 130.5-14.1 149.2C478.2 298 412 314.6 353.1 304.5c102.9 17.5 129.1 75.5 72.5 133.5c-107.4 110.2-154.3-27.6-166.3-62.9l0 0c-1.7-4.9-2.6-7.8-3.3-7.8s-1.6 3-3.3 7.8l0 0c-12 35.3-59 173.1-166.3 62.9c-56.5-58-30.4-116 72.5-133.5C100 314.6 33.8 298 15.7 233.1C10.4 214.4 1.5 99.4 1.5 83.9c0-77.8 68.2-53.4 110.3-21.8z"],
  "reddit-alien": ["0 0 512 512", "M373 138.6c-25.2 0-46.3-17.5-51.9-41l0 0c-30.6 4.3-54.2 30.7-54.2 62.4l0 .2c47.4 1.8 90.6 15.1 124.9 36.3c12.6-9.7 28.4-15.5 45.5-15.5c41.3 0 74.7 33.4 74.7 74.7c0 29.8-17.4 55.5-42.7 67.5c-2.4 86.8-97 156.6-213.2 156.6S45.5 410.1 43 323.4C17.6 311.5 0 285.7 0 255.7c0-41.3 33.4-74.7 74.7-74.7c17.2 0 33 5.8 45.7 15.6c34-21.1 76.8-34.4 123.7-36.4l0-.3c0-44.3 33.7-80.9 76.8-85.5C325.8 50.2 347.2 32 373 32c29.4 0 53.3 23.9 53.3 53.3s-23.9 53.3-53.3 53.3zM157.5 255.3c-20.9 0-38.9 20.8-40.2 47.9s17.1 38.1 38 38.1s36.6-9.8 37.8-36.9s-14.7-49.1-35.7-49.1zM395 303.1c-1.2-27.1-19.2-47.9-40.2-47.9s-36.9 22-35.7 49.1c1.2 27.1 16.9 36.9 37.8 36.9s39.3-11 38-38.1zm-60.1 70.8c1.5-3.6-1-7.7-4.9-8.1c-23-2.3-47.9-3.6-73.8-3.6s-50.8 1.3-73.8 3.6c-3.9 .4-6.4 4.5-4.9 8.1c12.9 30.8 43.3 52.4 78.7 52.4s65.8-21.6 78.7-52.4z"],
  "envelope": ["0 0 512 512", "M48 64C21.5 64 0 85.5 0 112c0 15.1 7.1 29.3 19.2 38.4L236.8 313.6c11.4 8.5 27 8.5 38.4 0L492.8 150.4c12.1-9.1 19.2-23.3 19.2-38.4c0-26.5-21.5-48-48-48L48 64zM0 176L0 384c0 35.3 28.7 64 64 64l384 0c35.3 0 64-28.7 64-64l0-208L294.4 339.2c-22.8 17.1-54 17.1-76.8 0L0 176z"],
  "link": ["0 0 640 512", "M579.8 267.7c56.5-56.5 56.5-148 0-204.5c-50-50-128.8-56.5-186.3-15.4l-1.6 1.1c-14.4 10.3-17.7 30.3-7.4 44.6s30.3 17.7 44.6 7.4l1.6-1.1c32.1-22.9 76-19.3 103.8 8.6c31.5 31.5 31.5 82.5 0 114L422.3 334.8c-31.5 31.5-82.5 31.5-114 0c-27.9-27.9-31.5-71.8-8.6-103.8l1.1-1.6c10.3-14.4 6.9-34.4-7.4-44.6s-34.4-6.9-44.6 7.4l-1.1 1.6C206.5 251.2 213 330 263 380c56.5 56.5 148 56.5 204.5 0L579.8 267.7zM60.2 244.3c-56.5 56.5-56.5 148 0 204.5c50 50 128.8 56.5 186.3 15.4l1.6-1.1c14.4-10.3 17.7-30.3 7.4-44.6s-30.3-17.7-44.6-7.4l-1.6 1.1c-32.1 22.9-76 19.3-103.8-8.6C74 372 74 321 105.5 289.5L217.7 177.2c31.5-31.5 82.5-31.5 114 0c27.9 27.9 31.5 71.8 8.6 103.9l-1.1 1.6c-10.3 14.4-6.9 34.4 7.4 44.6s34.4 6.9 44.6-7.4l1.1-1.6C433.5 260.8 427 182 377 132c-56.5-56.5-148-56.5-204.5 0L60.2 244.3z"],
  "share-nodes": ["0 0 448 512", "M352 224c53 0 96-43 96-96s-43-96-96-96s-96 43-96 96c0 4 .2 8 .7 11.9l-94.1 47C145.4 170.2 121.9 160 96 160c-53 0-96 43-96 96s43 96 96 96c25.9 0 49.4-10.2 66.6-26.9l94.1 47c-.5 3.9-.7 7.8-.7 11.9c0 53 43 96 96 96s96-43 96-96s-43-96-96-96c-25.9 0-49.4 10.2-66.6 26.9l-94.1-47c.5-3.9 .7-7.8 .7-11.9s-.2-8-.7-11.9l94.1-47C302.6 213.8 326.1 224 352 224z"],
};

const Share = {
  // Absolute URL for a path on this site.
  url(path = "/") { return new URL(path, location.origin).href; },

  // [name, icon, href]
  networks(text, url) {
    const t = encodeURIComponent(text), u = encodeURIComponent(url), both = encodeURIComponent(`${text} ${url}`);
    return [
      ["WhatsApp", "whatsapp", `https://wa.me/?text=${both}`],
      ["X", "x-twitter", `https://twitter.com/intent/tweet?text=${t}&url=${u}`],
      ["Facebook", "facebook", `https://www.facebook.com/sharer/sharer.php?u=${u}`],
      ["Bluesky", "bluesky", `https://bsky.app/intent/compose?text=${both}`],
      ["Reddit", "reddit-alien", `https://www.reddit.com/submit?url=${u}&title=${t}`],
      ["Email", "envelope", `mailto:?subject=${encodeURIComponent("Don't Blunder??")}&body=${both}`],
    ];
  },

  icon(name) {
    const [viewBox, d] = SHARE_ICONS[name];
    return `<svg viewBox="${viewBox}" aria-hidden="true" focusable="false"><path fill="currentColor" d="${d}"/></svg>`;
  },

  // A row of share links. ``label``: the summary text when ``collapsed``.
  html({ text, path = "/", label = "Share", collapsed = false }) {
    const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
    const url = this.url(path);
    const button = (cls, label, icon) => `class="share-btn ${cls}" title="${label}" aria-label="${label}">${this.icon(icon)}`;
    const row = `<div class="share-row" data-share-text="${esc(text)}" data-share-url="${esc(url)}">` +
      (navigator.share ? `<button type="button" ${button("share-native", "Share…", "share-nodes")}</button>` : "") +
      this.networks(text, url).map(([name, icon, href]) =>
        `<a href="${esc(href)}" target="_blank" rel="noopener" ${button(`net-${icon}`, name === "Email" ? "Share by email" : `Share on ${name}`, icon)}</a>`).join("") +
      `<button type="button" ${button("share-copy", "Copy link", "link")}</button>` +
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
