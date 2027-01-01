// The first page is a film that scrolling plays forwards and backwards. Its last scene is the
// dashboard. This file only moves things: what the dashboard does is in ui.js.
// With reduced motion, or on a very low screen, everything is a plain page instead ("still").
import { clamp, createScene, eo, lerp, seg, track } from "./scene.js";

const $ = (s) => document.querySelector(s);

// Scroll position (in story units) to film time. The film slows down where there is text to read.
const PACE = [
  [-2, 1.2], [0, 3.2], [2.5, 5.7], [4.3, 7], [6.9, 9.6], [10.1, 12.2], [12.3, 14.4], [14.3, 15.6],
  [15.9, 17], [18.3, 18.3], [20.1, 19.9], [22.3, 21.3], [25.9, 25.4], [28, 27.5],
];
const END = 25.9;
const UNIT = .22; // one story unit, in window heights
const film = track(PACE);
export const CHAPTER = { start: 0, room: 3.6, key: 9.2, safety: 13.6, sealed: 17.4, whole: 21.4, dashboard: END };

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

const ARRIVE = track([[22.1, 0], [23, 1]]);
// It lies flat just before the end, because browsers round the last scroll position.
const RISE = track([[22.1, 0], [23, .45], [24.2, .85], [25.3, 1]]);

export class Reel {
  #scene = createScene($("#gl"));
  #hero = new Block("#hero", { leave: 3.2, gone: 3.95, lift: .75 });
  #blocks = [
    new Block("#room", { from: 4.8, leave: 7, gone: 7.95, lift: .75 }),
    new Block("#key", { from: 10.2, leave: 12.2, gone: 13, lift: .3 }),
    new Block("#safety", { from: 14, leave: 15.5, gone: 16.1, lift: .6 }),
    new Block("#sealed", { from: 16.7, leave: 18.3, gone: 19, lift: .3 }),
    new Block("#whole", { from: 19.6, leave: 21.3, gone: 22, lift: .6 }),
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
      const name = Object.keys(CHAPTER).find((key) => CHAPTER[key] === to);
      $({ start: "#hero", dashboard: "#dash-wrap" }[name] ?? `#${name}`).scrollIntoView({ behavior: "instant" });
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
    this.#wrap.style.visibility = tau > 22.1 || goal > 25 ? "visible" : "hidden";
    this.#wrap.inert = tau < 23.8 && goal < 25;
    this.#dash.style.transform = up === 1 ? "none"
      : `translate3d(0,${(1 - up) * innerHeight * .62}px,0) rotateX(${(1 - up) * 48}deg)`;
  }

  // The ring behind the dashboard does not move, so nothing is drawn again while a file travels.
  #paint(tau, intro, shift, now, gap) {
    const calm = this.still || (tau >= 23 && intro > 3);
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
