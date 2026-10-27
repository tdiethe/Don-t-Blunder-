// The Suggestions page: remembers which of our pages you came from.
"use strict";

const $ = (id) => document.getElementById(id);

// Only our own pages (the referrer is same-origin with our Referrer-Policy).
let from = "";
try {
  const ref = new URL(document.referrer);
  if (ref.origin === location.origin && ref.pathname !== "/feedback") from = ref.pathname + ref.hash;
} catch (_) {}
if (from) $("back").href = from;

// "Problem with this puzzle?" links pass the puzzle's number along.
const puzzleId = new URLSearchParams(location.search).get("puzzle");
if (puzzleId && /^\d+$/.test(puzzleId)) {
  $("message").value = `Puzzle #${puzzleId}: `;
  $("message").placeholder = "What's wrong with it? e.g. a better move the engine missed, a wrong position…";
  from = `/puzzle/${puzzleId}`;  // recorded with the report, so admins can open the puzzle
}

$("feedback-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  $("feedback-error").hidden = true;
  $("send").disabled = true;
  try {
    const res = await fetch("/api/feedback", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message: $("message").value, contact: $("contact").value, page: from }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : "That didn't send. Please try again.");
    $("feedback-form").hidden = true;
    $("thanks").hidden = false;
  } catch (err) {
    $("feedback-error").textContent = err.message;
    $("feedback-error").hidden = false;
    $("send").disabled = false;
  }
});

Account.load().then((a) => a.render($("account")));
