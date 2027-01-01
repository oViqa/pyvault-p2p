// The first page is a film that scrolling plays forwards and backwards. Its last scene is the
// dashboard. This file only moves things: what the dashboard does is in ui.js.
// With reduced motion, or on a very low screen, everything is a plain page instead ("still").
import { clamp, createScene, eo, lerp, seg, track } from "./scene.js";

const $ = (s) => document.querySelector(s);

// Scroll position (in story units) to film time. Pauses of the film are shortened.
const STORY = [0, 2.5, 3, 10.5, 11.1, 18];
const FILM = [3.2, 5.7, 7, 14.5, 15.7, 22.6];
const END = STORY.at(-1);
const UNIT = .22; // one story unit, in window heights
export const CHAPTER = { start: 0, room: 2.7, safety: 10.8, dashboard: END };

function film(s) {
  let i = 0;
  while (i < STORY.length - 2 && s > STORY[i + 1]) i++;
  return lerp(FILM[i], FILM[i + 1], clamp((s - STORY[i]) / (STORY[i + 1] - STORY[i])));
}

// Titles resolve from left to right. Only titles: a code must never appear scrambled.
const GLYPHS = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789";
class Title {
  #lines;
  #start = null;

  constructor(element) {
    this.element = element;
    this.#lines = [...element.querySelectorAll("[data-line]")].map((line) => {
      const text = line.textContent;
      const rest = document.createElement("span");
      rest.className = "rest";
      line.textContent = "";
      line.append(document.createTextNode(text), rest);
      return { text, done: line.firstChild, rest };
    });
  }

  play(now) {
    this.#start = now;
    this.tick(now);
  }

  get playing() {
    return this.#start !== null;
  }

  finish() {
    this.#start = null;
    for (const line of this.#lines) {
      line.done.data = line.text;
      line.rest.textContent = "";
    }
  }

  tick(now) {
    if (this.#start === null) return;
    const t = (now - this.#start) / 1000;
    let busy = false;
    this.#lines.forEach(({ text, done, rest }, i) => {
      const own = t - i * .27;
      const shown = Math.floor(clamp(own / (.028 * text.length)) * text.length + 1e-4);
      busy ||= shown < text.length;
      done.data = text.slice(0, shown);
      const seed = Math.floor(t * 30);
      rest.textContent = own < 0 ? "" : [...text.slice(shown)]
        .map((c, k) => (c === " " ? c : GLYPHS[((k + shown) * 7 + seed * 13 + i * 3) % GLYPHS.length]))
        .join("");
    });
    if (!busy) this.finish();
  }
}

// A text block that arrives at one moment of the film and is pushed up and away at another.
class Block {
  #on = false;
  #since = 0;

  constructor(id, { from = -1, leave, gone, lift }) {
    this.element = $(id);
    this.titles = [...this.element.querySelectorAll(".scramble")].map((e) => new Title(e));
    this.text = this.element.querySelector(".p");
    this.from = from;
    this.leave = leave;
    this.gone = gone;
    this.lift = lift;
    this.up = track([[leave, 0], [gone + .1, 1]]);
  }

  // `away`: the film is only flying past this moment, so the text stays out of it.
  update(tau, now, away) {
    const on = tau >= this.from && tau < this.gone && !away;
    if (on && !this.#on && this.from > 0) {
      this.#since = now;
      for (const title of this.titles) title.play(now);
    }
    this.#on = on;
    const { style } = this.element;
    style.visibility = on ? "visible" : "hidden"; // also out of the keyboard order
    if (!on) return;
    style.opacity = 1 - seg(tau, lerp(this.leave, this.gone, .55), this.gone);
    style.transform = `translate3d(0,${-this.up(tau) * innerHeight * this.lift}px,0)`;
    if (this.from > 0) this.text.style.opacity = clamp((now - this.#since - 250) / 400);
  }

  plain() {
    for (const title of this.titles) title.finish();
    for (const e of [this.element, this.text]) e.removeAttribute("style");
  }
}

const ARRIVE = track([[19.3, 0], [20.2, 1]]);
const RISE = track([[19.3, 0], [20.2, .45], [21.4, .85], [22.6, 1]]);

export class Reel {
  #scene = createScene($("#gl"));
  #hero = new Block("#hero", { leave: 3.2, gone: 3.95, lift: .75 });
  #blocks = [
    new Block("#room", { from: 4.8, leave: 7, gone: 7.95, lift: .75 }),
    new Block("#safety", { from: 14, leave: 15.75, gone: 16.45, lift: .6 }),
  ];
  #wrap = $("#dash-wrap");
  #dash = $("#dash");
  #plain = matchMedia("(prefers-reduced-motion: reduce), (max-height: 480px)");
  still = false; // read once per layout, so that one frame never mixes the two modes
  #at = 0;
  #last = null;
  #born = null;
  #flight = null;
  #drawn = "";
  #locked = false;
  #pace = 16;
  #frames = 0;

  constructor() {
    this.#layout();
    addEventListener("resize", () => this.#layout());
    document.fonts.ready.then(() => requestAnimationFrame((now) => this.#frame(now)));
  }

  get #unit() {
    return innerHeight * UNIT;
  }

  #layout() {
    const s = this.#at;
    this.#drawn = "";
    this.still = this.#plain.matches;
    this.#scene.still = this.still;
    this.#scene.resize();
    document.documentElement.classList.toggle("still", this.still);
    if (this.still) {
      $("#track").style.height = "0";
      for (const block of [this.#hero, ...this.#blocks]) block.plain();
      this.#wrap.removeAttribute("style");
      this.#dash.removeAttribute("style");
      this.#wrap.inert = false;
      return;
    }
    $("#track").style.height = `${END * this.#unit + innerHeight}px`;
    scrollTo({ top: (this.#flight?.to ?? s) * this.#unit, behavior: "instant" }); // same scene at the new size
  }

  // Move to a chapter. The film plays on the way, in at most two seconds.
  go(to) {
    if (this.still) {
      const target = { 0: "#hero", 2.7: "#room", 10.8: "#safety" }[to] ?? "#dash-wrap";
      $(target).scrollIntoView({ behavior: "instant" });
      return;
    }
    const far = Math.abs(to - this.#at);
    if (far > .01) {
      this.#flight = { from: this.#at, to, start: null, length: Math.min(1900, 700 + far * 80) };
    }
    scrollTo({ top: to * this.#unit, behavior: "instant" });
    if (to === END) { // it may receive the focus right away
      this.#wrap.inert = false;
      this.#wrap.style.visibility = "visible";
    }
  }

  // During a session the page does not scroll away from the dashboard.
  lock(on) {
    if (on && !this.#locked) this.go(END);
    this.#locked = on;
    document.documentElement.classList.toggle("locked", on);
  }

  #frame(now) {
    requestAnimationFrame((t) => this.#frame(t));
    if (this.#plain.matches !== this.still) this.#layout(); // the setting changed while the page was open
    this.#born ??= now;
    const gap = this.#last === null ? 16.7 : now - this.#last;
    this.#last = now;
    const intro = this.still ? 9 : (now - this.#born) / 1000;
    if (this.still) {
      this.#paint(3.2, intro, 0, now, gap);
      return;
    }
    const target = scrollY / this.#unit;
    const flight = this.#flight;
    if (flight) {
      flight.start ??= now;
      const t = clamp((now - flight.start) / flight.length);
      this.#at = lerp(flight.from, flight.to, t * t * t * (t * (6 * t - 15) + 10));
      if (t === 1) this.#flight = null;
    } else {
      this.#at = target + (this.#at - target) * Math.exp(-Math.min(64, gap) / 150);
      if (Math.abs(target - this.#at) < .0004) this.#at = target;
    }
    const tau = film(this.#at);
    const goal = flight ? film(flight.to) : tau;
    this.#intro(intro, now);
    this.#hero.update(tau, now, false);
    for (const block of this.#blocks) {
      block.update(tau, now, flight && (goal < block.from || goal > block.gone));
      for (const title of block.titles) title.tick(now);
    }
    this.#raise(tau, goal);
    this.#paint(tau, intro, this.#at, now, gap);
  }

  #intro(t, now) {
    const { titles, text, element } = this.#hero;
    if (t < 3) {
      if (!titles[0].playing && t < .1) for (const title of titles) title.play(now);
      text.style.opacity = clamp((t - .9) / .4);
      const buttons = element.querySelector(".actions");
      const open = eo(clamp((t - .8) / .45));
      buttons.style.clipPath = open < 1 ? `inset(-8px ${(1 - open) * 100}% -8px -8px)` : "none";
      $("#nav").style.opacity = clamp(t / .3);
    }
    for (const title of titles) title.tick(now);
  }

  #raise(tau, goal) {
    const up = RISE(tau);
    this.#wrap.style.opacity = ARRIVE(tau);
    this.#wrap.style.visibility = tau > 19.3 || goal > 22 ? "visible" : "hidden";
    this.#wrap.inert = tau < 21 && goal < 22;
    this.#dash.style.transform = up === 1 ? "none"
      : `translate3d(0,${(1 - up) * innerHeight * .62}px,0) rotateX(${(1 - up) * 48}deg)`;
  }

  // The ring behind the dashboard does not move, so nothing is drawn again while a file travels.
  #paint(tau, intro, shift, now, gap) {
    const calm = this.still || (tau >= 18.6 && intro > 3);
    const key = calm ? `${tau}` : "";
    if (!this.#scene.ready || (key && key === this.#drawn)) return;
    this.#drawn = key;
    this.#scene.draw(tau, intro, now / 1000, shift);
    if (calm || gap > 1000) return; // a longer pause was a hidden tab
    // A slow graphics card gets a smaller picture instead of a jerky one.
    this.#pace += (Math.min(gap, 120) - this.#pace) * .1;
    if (++this.#frames > 20 && this.#pace > 24 && this.#scene.quality > .28) {
      this.#scene.quality *= .75;
      this.#frames = 0;
    }
  }
}
