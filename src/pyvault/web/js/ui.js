// The page: which screen is visible, and what it says. No protocol logic here.
// File names and error details reach the page through textContent only, never as HTML.
import { browserProblem, checkFile, Exchange } from "./client.js";
import { VaultError } from "./errors.js";
import { normalizeRoom } from "./pairing.js";
import { SAS_MS } from "./session.js";
import { CHAPTER, Reel } from "./reel.js";
import { Strands } from "./strands.js";

const $ = (id) => document.getElementById(id);
const strands = new Strands($("strands"));
const reel = new Reel();
const reduced = matchMedia("(prefers-reduced-motion: reduce)");

const POSE = {
  file: "file", room: "reach", connecting: "reach", safety: "apart",
  waiting: "lean", transfer: "joined", done: "closed", failed: "failed",
};
const SERVICE = {
  room_unavailable: ["That room isn’t open", "The code may be wrong, already used or expired. Ask them for a new one."],
  expired: ["The room expired", "Nobody joined within two minutes. Create a new room and share its code."],
  access_denied: ["The access secret is wrong", "Ask whoever runs this service for the secret, then try again."],
  rate_limited: ["Too many tries", "Wait one minute, then try again."],
  server_busy: ["The service is full", "Too many people are connected. Try again in a few minutes."],
  relay_unavailable: ["No free line right now", "The service is carrying as many transfers as it can. Try again in a few minutes."],
};
const PROBLEMS = {
  cancelled: ["Cancelled", "You stopped the exchange."],
  declined: ["You stopped it", "The codes didn’t match, so the connection was closed. Someone may be in between. Try again on another network."],
  peer_declined: ["They stopped it", "The other person refused the safety code or left. Talk to them before you try again."],
  sas_timeout: ["Time ran out", "The safety code wasn’t approved on both sides within 90 seconds."],
  authentication: ["The connection wasn’t safe", "Something on the line was changed or invalid, so it was closed."],
  protocol: ["The connection broke", "The other side sent something unexpected, so it was closed."],
  peer_aborted: ["They stopped it", "The other person cancelled the exchange."],
  lost: ["Connection lost", "The other person left, or a network dropped. Start again with a new room."],
  unreachable: ["Can’t reach the service", "Check your connection, then try again."],
  service: ["The service refused", "It gave an answer this page doesn’t understand. Try again."],
  damaged: ["The file arrived damaged", "Its fingerprint doesn’t match, so it was thrown away."],
  rejected: ["They can’t accept this file", "Its name isn’t allowed on their side, or it is too large for them."],
  peer_disk: ["They couldn’t save it", "The other computer had a problem writing the file."],
  too_large: ["This file is too large", "The web version handles one file up to 50 MiB. Use the command line for larger ones."],
  bad_name: ["This file name isn’t safe", "It contains characters that could hide what the file really is. Rename it, then try again."],
  unreadable: ["This file can’t be read", "It may have moved or changed since you chose it. Choose it again."],
  insecure: ["This page needs HTTPS", "Browsers only allow encryption on https:// pages or on this computer."],
  old_browser: ["This browser is too old", "You need Chrome or Edge 133, Firefox 130, Safari 17, or newer."],
};

let view = "home";
let chosen = null;
let current = null;
let needsSecret = false;
let savedUrl = null;
let timer = 0;

// ---------------------------------------------------------------- screens

// Screens that belong to no session: the page may scroll, and the menu works.
const OPEN = ["home", "names", "trust"];

// On a narrow screen the ribbons stay below the text.
const settle = () => {
  const text = document.querySelector(".view:not([hidden])");
  strands.below(text.offsetTop + text.offsetHeight + 20);
};

const pause = (ms) => new Promise((r) => setTimeout(r, ms));
let turn = 0;

async function show(name) {
  const mine = ++turn;
  clearInterval(timer);
  const [from, to] = [view, name].map((v) => document.querySelector(`[data-view="${v}"]`));
  view = name;
  const session = !OPEN.includes(name);
  reel.lock(session);
  $("strands").hidden = !session;
  if (session) strands.pose(POSE[name]);
  $("leave").hidden = !current && name !== "file";
  for (const tab of document.querySelectorAll("[data-tab]")) {
    tab.disabled = Boolean(current || savedUrl);
    if (tab.dataset.tab === (session ? "home" : name)) tab.setAttribute("aria-current", "page");
    else tab.removeAttribute("aria-current");
  }
  if (from !== to && !reduced.matches) {
    from.classList.add("leaving");
    await pause(200);
  }
  for (const part of document.querySelectorAll(".leaving")) part.classList.remove("leaving");
  if (mine !== turn) return;
  for (const v of document.querySelectorAll(".view")) v.hidden = v !== to;
  $("panel").scrollTop = 0;
  settle();
  const heading = to.querySelector("h1, h2");
  heading.focus({ preventScroll: true }); // never a button: an early Enter must do nothing
}

function countdown(element, ms) {
  const end = performance.now() + ms;
  const tick = () => {
    const left = Math.max(0, Math.ceil((end - performance.now()) / 1000));
    element.textContent = `${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")}`;
  };
  tick();
  timer = setInterval(tick, 250);
}

function size(bytes) {
  if (bytes < 1024) return `${bytes} ${bytes === 1 ? "byte" : "bytes"}`;
  const mib = bytes / 1024 ** 2;
  return mib < 1 ? `${(bytes / 1024).toFixed(1)} KiB` : `${mib.toFixed(1)} MiB`;
}

const say = (text) => ($("live").textContent = text);

function fail(error) {
  stopAsking();
  const known = error instanceof VaultError;
  if (!known) console.error(error);
  const [title, text] = (known && error.code === "service" && Object.hasOwn(SERVICE, error.detail) && SERVICE[error.detail])
    || (known && PROBLEMS[error.code]) || ["Something went wrong", "The exchange was stopped. Try again."];
  $("failed-title").textContent = title;
  $("failed-text").textContent = text;
  $("failed-outcome").textContent = "No file was saved.";
  if (error.code === "unconfirmed") {
    $("failed-title").textContent = "Sent, but not confirmed";
    $("failed-text").textContent = "The whole file left this tab, but their answer never came back.";
    $("failed-outcome").textContent = "Ask them whether they have it before you send it again.";
  }
  strands.file(false);
  show("failed");
}

// ---------------------------------------------------------------- one exchange

const secret = () => {
  const field = document.querySelector(`[data-view="${view}"] .secret input`);
  return (needsSecret && field?.value) || null;
};

// The receiver reads the code aloud and the sender types it. The file depends on the sender's check,
// so the sender's page never shows the code: nobody can approve without hearing the other side.
// Another try gives an attacker nothing: both codes were fixed before anybody typed.
const TRIES = 3;

// Ends the question: a late click must not answer it, or hide the message that it failed.
let stopAsking = () => {};

function askSafetyCode(code, sending) {
  const [yes, no, input] = [$("sas-yes"), $("sas-no"), $("safety-input")];
  $("safety-code").textContent = sending ? "" : code;
  $("safety-shown").hidden = sending;
  $("safety-form").hidden = !sending;
  input.value = $("safety-error").textContent = "";
  $("safety-title").textContent = sending ? "Type their safety code" : "Read this code out loud";
  $("safety-text").textContent = sending
    ? "Call them or ask in person, and type the six digits that they read to you."
    : "Call them or meet in person. They type it on their side. Did they say that it matches?";
  yes.textContent = sending ? "Check the code" : "It matches";
  no.textContent = sending ? "Stop" : "It doesn’t match";
  const lock = (on) => (yes.disabled = no.disabled = input.disabled = on);
  lock(true);
  show("safety").then(() => countdown($("sas-time"), SAS_MS));
  // A click or key meant for the previous screen must not answer this question.
  const unlock = setTimeout(() => lock(false), 900);
  stopAsking = () => {
    clearTimeout(unlock);
    lock(true);
  };
  return new Promise((resolve) => {
    let left = TRIES;
    const refuse = () => {
      stopAsking();
      resolve(false);
    };
    const approve = () => {
      stopAsking();
      show("waiting");
      resolve(true);
    };
    const check = () => {
      const digits = input.value.replace(/[- ]/g, "");
      if (!/^[0-9]{6}$/.test(digits)) {
        $("safety-error").textContent = "A safety code has six digits.";
      } else if (digits === code.replace(" ", "")) {
        approve();
        return;
      } else if (--left === 0) {
        refuse();
        return;
      } else {
        $("safety-error").textContent = "That isn’t the code of this connection. Ask them to read it again. If it still differs, stop.";
      }
      input.focus();
    };
    yes.onclick = sending ? check : approve;
    no.onclick = refuse;
    $("safety-form").onsubmit = (e) => {
      e.preventDefault();
      if (!yes.disabled) check();
    };
  });
}

// Files that can run code when somebody opens them. The list cannot be complete.
const RUNS = /\.(exe|msi|bat|cmd|com|scr|pif|ps1|vbs|vbe|js|jse|wsf|hta|lnk|jar|reg|iso|img|dll|cpl|msc|apk|app|dmg|pkg|sh|run|desktop|docm|xlsm|pptm|html?|svg)$/i;

function makeView(sending) {
  let start = 0;
  let queued = null;
  let spoken = 0;
  const paint = () => {
    const [done, total] = queued;
    queued = null;
    const part = total ? done / total : 1;
    const percent = Math.floor(part * 100);
    $("percent").textContent = `${percent}%`;
    $("bar").setAttribute("aria-valuenow", percent);
    $("bar").firstElementChild.style.transform = `translateX(${(part - 1) * 100}%)`;
    strands.progress(part);
    const speed = done / Math.max(.05, (performance.now() - start) / 1000);
    $("transfer-detail").textContent = `${size(done)} of ${size(total)}, ${size(speed)} per second`;
    if (percent >= spoken + 10) {
      spoken = percent - (percent % 10);
      say(`${spoken} percent`);
    }
  };
  return {
    room(code, seconds) {
      $("room-code").textContent = `${code.slice(0, 3)}-${code.slice(3)}`;
      $("copy-room").textContent = "Copy room code";
      show("room").then(() => countdown($("room-time"), seconds * 1000));
    },
    paired() {
      $("connecting-title").textContent = "Connected";
      $("connecting-text").textContent = "Agreeing on keys that only your two browsers will have.";
      show("connecting");
    },
    askSafetyCode: (code) => askSafetyCode(code, sending),
    started(file) {
      start = performance.now();
      strands.file(true);
      $("transfer-title").textContent = sending ? "Sending" : "Receiving";
      $("transfer-name").textContent = file ? file.name : "";
      if (!file || sending) {
        $("transfer-detail").textContent = "";
        $("percent").textContent = "0%";
        $("bar").firstElementChild.style.transform = "translateX(-100%)";
        show("transfer");
      }
    },
    progress(done, total) { // at most one repaint per frame, however fast data arrives
      if (!queued) requestAnimationFrame(() => current && paint());
      queued = [done, total];
    },
  };
}

async function exchange(sending, work) {
  if (current) return; // a double click must not start a second session over the first
  const access = secret();
  strands.file(sending); // the receiver has nothing to show yet
  const mine = (current = new Exchange({
    base: `${location.protocol === "https:" ? "wss" : "ws"}://${location.host}`,
    access,
    view: makeView(sending),
  }));
  $("connecting-title").textContent = "Connecting";
  $("connecting-text").textContent = sending ? "Opening a room for the two of you." : "Looking for their room.";
  show("connecting");
  try {
    const result = await work(mine);
    current = null;
    finish(sending, result);
  } catch (error) {
    current = null;
    fail(error);
  }
}

function finish(sending, result) {
  const save = $("save");
  save.hidden = sending;
  $("digest").textContent = result.digest;
  $("done-warning").textContent = "";
  if (sending) {
    $("done-title").textContent = "They have it";
    $("done-text").textContent = `${chosen.name} arrived complete, and their browser or computer verified it.`;
  } else {
    savedUrl = URL.createObjectURL(new Blob([result.bytes], { type: "application/octet-stream" }));
    save.href = savedUrl;
    save.download = result.name;
    $("done-title").textContent = "Received and verified";
    $("done-warning").textContent = RUNS.test(result.name)
      ? "Careful: this kind of file can run programs on your computer. Open it only if you asked for it."
      : "Verified means unchanged, not harmless: nobody scanned this file. Open it only if you expected it.";
    $("done-text").textContent = `${result.name}, ${size(result.bytes.length)}. `
      + (result.acknowledged ? "It is still only in this tab, so save it now." : "Tell them it arrived: the confirmation didn’t reach them.");
  }
  chosen = null;
  show("done");
}

// ---------------------------------------------------------------- input

function choose(file) {
  if (!file || current) return;
  try {
    checkFile(file);
  } catch (error) {
    fail(error);
    return;
  }
  chosen = file;
  strands.file(true);
  $("file-name").textContent = file.name;
  $("file-size").textContent = size(file.size);
  show("file");
}

function home() {
  if (savedUrl) URL.revokeObjectURL(savedUrl);
  savedUrl = null;
  $("save").removeAttribute("href");
  chosen = null;
  $("picker").value = "";
  $("room-input").value = $("join-error").textContent = "";
  loadStats();
  return show("home");
}

for (const button of document.querySelectorAll("#go-send, #change-file, #choose")) {
  button.onclick = () => $("picker").click();
}
$("picker").onchange = (e) => {
  choose(e.target.files[0]);
  e.target.value = "";
};
$("create-room").onclick = () => exchange(true, (x) => x.send(chosen));

// The dashboard, from anywhere on the page. A running session or an unsaved file always stays.
async function open(name = "home") {
  reel.go(CHAPTER.dashboard);
  if (!current && !savedUrl && view !== name) await (name === "home" ? home() : show(name));
}
$("go-dashboard").onclick = () => open();
$("go-receive").onclick = () => open().then(() => {
  $("panel").scrollTop = $("join-form").offsetTop - 16; // on a phone it is below the other card
  $("room-input").focus({ preventScroll: true });
});
for (const button of document.querySelectorAll("[data-open]")) button.onclick = () => open(button.dataset.open);
for (const tab of document.querySelectorAll("[data-tab]")) tab.onclick = () => open(tab.dataset.tab);
for (const button of document.querySelectorAll("[data-go]")) {
  button.onclick = () => OPEN.includes(view) && reel.go(CHAPTER[button.dataset.go]);
}
$("go-account").onclick = () => $("account").showModal();
$("account").onclose = () => $("account").returnValue && open();
$("room-input").oninput = (e) => { // 739412 becomes 739-412 while typing at the end
  const digits = e.target.value.replace(/\D/g, "").slice(0, 6);
  if (e.target.selectionStart === e.target.value.length) {
    e.target.value = digits.length > 3 ? `${digits.slice(0, 3)}-${digits.slice(3)}` : digits;
  }
  $("join-error").textContent = "";
};
$("join-form").onsubmit = (e) => {
  e.preventDefault();
  const code = $("room-input").value;
  try {
    normalizeRoom(code);
  } catch {
    $("join-error").textContent = "A room code has six digits, like 739-412.";
    $("room-input").focus();
    return;
  }
  exchange(false, (x) => x.receive(code));
};
$("copy-room").onclick = async () => {
  try {
    await navigator.clipboard.writeText($("room-code").textContent);
    $("copy-room").textContent = "Copied";
    say("Room code copied");
  } catch {
    $("copy-room").textContent = "Select the code to copy it";
  }
};
$("leave").onclick = () => (current ? current.cancel() : home());
for (const button of document.querySelectorAll(".again")) button.onclick = home;
$("brand").onclick = (e) => {
  e.preventDefault();
  if (!current && !savedUrl) home().then(() => reel.go(CHAPTER.start)); // never lose a transfer or an unsaved file to a stray click
};

let depth = 0;
const canDrop = (e) => !current && !savedUrl && e.dataTransfer?.types.includes("Files");
addEventListener("dragenter", (e) => {
  depth++;
  document.body.classList.toggle("dragging", canDrop(e));
});
addEventListener("dragleave", () => {
  if (--depth <= 0) document.body.classList.remove("dragging");
});
addEventListener("dragover", (e) => e.preventDefault());
addEventListener("drop", (e) => {
  e.preventDefault(); // otherwise the browser would leave the page and open the file
  depth = 0;
  document.body.classList.remove("dragging");
  if (canDrop(e)) choose(e.dataTransfer.files[0]);
});
addEventListener("beforeunload", (e) => {
  if (current || savedUrl) e.preventDefault();
});
$("save").onclick = () => say("Saving");

// ---------------------------------------------------------------- start

async function loadStats() {
  try {
    const stats = await (await fetch("/api/stats")).json();
    $("kept").hidden = stats.status === "off";
    $("stats").hidden = stats.status !== "ok";
    $("stats-off").hidden = stats.status === "ok";
    if (stats.status !== "ok") return;
    $("stat-total").textContent = stats.total;
    $("stat-finished").textContent = stats.outcomes.finished;
    $("stat-recent").textContent = stats.recent;
  } catch {
    $("stats").hidden = $("kept").hidden = true;
  }
}

addEventListener("resize", settle);

async function start() {
  loadStats();
  document.fonts.ready.then(settle);
  const problem = await browserProblem();
  if (problem) {
    fail(new VaultError(problem));
    return;
  }
  const info = await (await fetch("/api/info")).json();
  needsSecret = info.access_required === true;
  for (const label of document.querySelectorAll(".secret")) label.hidden = !needsSecret;
}
start().catch(fail);
