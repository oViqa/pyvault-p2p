// Two ribbons: lavender is you, pink is the other person. Their position always tells the true
// state of the session, so they only join after both people approved the safety code.
// Decoration only: every state is also written in words.

const YOU = ["#A577FF", "#8B5CF6", "#C3A3FF", "#6D5BFF", "#A577FF"];
const THEM = ["#FFCCFA", "#F3A8EE", "#FFE3FC", "#D98AE8", "#FFCCFA"];
const SAMPLES = 96;

// Points are fractions of the drawing area (0 to 1). Outside that range is off the screen.
const LINE = [[-.35, .56], [-.1, .56], [.16, .5], [.42, .5], [.7, .56], [1, .5], [1.35, .46]];
const ring = (turn) => Array.from({ length: 7 }, (_, i) => {
  const a = (i / 6) * 2 * Math.PI + turn;
  return [.5 + .3 * Math.cos(a), .5 + .3 * Math.sin(a)];
});
const POSES = {
  home: {
    you: [[.02, 1.3], [.16, .86], [.55, .62], [.72, .34], [.5, .16], [.3, .36], [.5, .58]],
    them: [[1.35, -.12], [1.12, .1], [.98, .3], [.94, .5], [.96, .7], [1.05, .9], [1.25, 1.2]],
  },
  file: {
    you: [[.04, 1.3], [.14, .92], [.36, .74], [.62, .6], [.6, .36], [.38, .34], [.34, .54]],
    them: [[1.5, .0], [1.35, .1], [1.28, .3], [1.25, .5], [1.28, .7], [1.35, .9], [1.5, 1.1]],
  },
  reach: {
    you: [[.06, 1.3], [.12, 1.02], [.2, .8], [.32, .64], [.46, .55], [.58, .49], [.7, .45]],
    them: [[1.6, .0], [1.5, .1], [1.4, .2], [1.35, .3], [1.35, .36], [1.3, .4], [1.25, .42]],
  },
  apart: {
    you: [[-.35, .74], [-.1, .74], [.14, .7], [.42, .7], [.7, .74], [1, .7], [1.35, .66]],
    them: [[-.35, .34], [-.1, .34], [.14, .3], [.42, .3], [.7, .34], [1, .3], [1.35, .26]],
  },
  lean: {
    you: [[-.35, .7], [-.1, .68], [.14, .58], [.42, .54], [.7, .6], [1, .6], [1.35, .58]],
    them: [[-.35, .34], [-.1, .34], [.14, .3], [.42, .3], [.7, .34], [1, .3], [1.35, .26]],
  },
  joined: { you: LINE, them: LINE, joined: 1 },
  closed: { you: ring(-Math.PI / 2), them: ring(-Math.PI / 2), joined: 1, closed: true },
  failed: {
    you: [[.06, 1.3], [.08, 1.06], [.16, .88], [.3, .8], [.44, .86], [.48, 1.02], [.44, 1.3]],
    them: [[1.35, -.2], [1.12, .0], [.94, .14], [.76, .18], [.62, .1], [.6, -.06], [.68, -.3]],
  },
};
const CALM = { apart: .12, lean: .25, closed: .3 }; // almost still while people compare codes

// Smooth curve through the points (Catmull-Rom). `closed` continues around the ring.
function curve(points, t, closed) {
  const n = points.length - 1;
  const at = Math.min(t * n, n - 1e-6);
  const i = Math.floor(at);
  const u = at - i;
  const get = (k) => points[closed ? (k + n) % n : Math.max(0, Math.min(n, k))];
  const [a, b, c, d] = [get(i - 1), get(i), get(i + 1), get(i + 2)];
  return [0, 1].map((k) => .5 * (2 * b[k] + (c[k] - a[k]) * u
    + (2 * a[k] - 5 * b[k] + 4 * c[k] - d[k]) * u * u
    + (3 * b[k] - a[k] - 3 * c[k] + d[k]) * u * u * u));
}

export class Strands {
  #canvas;
  #ctx;
  #pose = "home";
  #progress = 0;
  #shown = 0;
  #mix = 0;
  #calm = 1;
  #round = 0;
  #floor = 0;
  #points;
  #speed;
  #last = 0;
  #frame = 0;
  #still = matchMedia("(prefers-reduced-motion: reduce)");

  constructor(canvas) {
    this.#canvas = canvas;
    this.#ctx = canvas.getContext("2d");
    this.#points = this.#target();
    this.#speed = this.#points.map(() => [0, 0]);
    new ResizeObserver(() => this.#resize()).observe(canvas);
    document.addEventListener("visibilitychange", () => this.#wake());
    this.#still.addEventListener("change", () => this.#wake());
    addEventListener("scroll", () => this.#wake(), { passive: true });
    this.#resize();
  }

  // Lowest line of text on a narrow screen, in pixels. The ribbons stay below it.
  below(y) {
    this.#floor = y;
    this.#wake();
  }

  pose(name) {
    this.#pose = name;
    if (name !== "joined") this.#progress = name === "closed" ? 1 : 0;
    this.#wake();
  }

  progress(part) {
    this.#progress = part;
    this.#wake();
  }

  #target() {
    const { you, them } = POSES[this.#pose];
    return [...you, ...them].map((p) => [...p]);
  }

  #resize() {
    const { clientWidth: w, clientHeight: h } = this.#canvas;
    const density = Math.min(devicePixelRatio || 1, 1.5);
    this.#canvas.width = Math.round(w * density);
    this.#canvas.height = Math.round(h * density);
    this.#ctx.setTransform(density, 0, 0, density, 0, 0);
    this.#draw(performance.now(), true);
    this.#wake();
  }

  // Nothing runs while the tab is hidden, scrolled away, or when less motion is wanted.
  #wake() {
    if (this.#still.matches) {
      this.#draw(0, true);
    } else if (!this.#frame && !document.hidden && scrollY < innerHeight) {
      this.#last = performance.now();
      this.#frame = requestAnimationFrame((now) => this.#tick(now));
    }
  }

  #tick(now) {
    this.#frame = 0;
    if (document.hidden || this.#still.matches || scrollY >= innerHeight) return;
    const dt = Math.min((now - this.#last) / 1000, 1 / 30);
    this.#last = now;
    this.#target().forEach((goal, i) => goal.forEach((g, k) => { // one spring per coordinate
      this.#speed[i][k] += ((g - this.#points[i][k]) * 46 - this.#speed[i][k] * 12) * dt;
      this.#points[i][k] += this.#speed[i][k] * dt;
    }));
    this.#draw(now, false);
    this.#frame = requestAnimationFrame((t) => this.#tick(t));
  }

  #draw(now, jump) {
    const ctx = this.#ctx;
    const [w, h] = [this.#canvas.clientWidth, this.#canvas.clientHeight];
    const pose = POSES[this.#pose];
    if (jump) this.#points = this.#target();
    const ease = (from, to, rate) => (jump ? to : from + (to - from) * rate);
    this.#shown = ease(this.#shown, this.#progress, .14);
    this.#mix = ease(this.#mix, pose.joined ?? 0, .06);
    this.#round = ease(this.#round, pose.closed ? 1 : 0, .07);
    this.#calm = ease(this.#calm, CALM[this.#pose] ?? 1, .05);

    // Wide screens: right of the text. Narrow screens: below it.
    const narrow = w <= 860;
    const area = narrow
      ? { x: 0, y: Math.max(h * .66, this.#floor), w, h: h - Math.max(h * .66, this.#floor) }
      : { x: w * .54, y: h * .06, w: w * .46, h: h * .9 };
    const unit = Math.min(area.w, area.h);
    const width = unit * (narrow ? .032 : .024);
    const gap = width * 1.28;
    ctx.clearRect(0, 0, w, h);
    if (area.h < 110) return; // no room left: the text matters more
    if (!narrow) { // never draw over the text
      ctx.save();
      ctx.beginPath();
      ctx.rect(area.x - w * .005, 0, w, h);
      ctx.clip();
    }
    const time = now / 1000;
    for (const side of [0, 1]) {
      const points = this.#points.slice(side * 7, side * 7 + 7);
      const line = [];
      for (let i = 0; i <= SAMPLES; i++) {
        const t = i / SAMPLES;
        let [x, y] = curve(points, t, pose.closed);
        const wave = Math.sin(t * (pose.closed ? 2 * Math.PI * 2 : 7) + time * .7 + side * 1.9 * (1 - this.#mix));
        y += wave * .014 * this.#calm;
        const turn = t * 2 * Math.PI - Math.PI / 2;
        const circle = [
          area.x + area.w / 2 + Math.cos(turn) * unit * .31,
          area.y + area.h / 2 + Math.sin(turn) * unit * .31,
        ];
        const free = [area.x + x * area.w, area.y + y * area.h];
        line.push(free.map((v, k) => v + (circle[k] - v) * this.#round));
      }
      this.#ribbon(line, side ? THEM : YOU, side, width, gap);
    }
    if (!narrow) ctx.restore();
  }

  // Five parallel lines. When joined, the two sides interleave like a zip: one band, two people.
  #ribbon(line, colours, side, width, gap) {
    const ctx = this.#ctx;
    const last = line.length - 1;
    const normals = line.map((_, i) => {
      const ring = this.#round > .9 && (i === 0 || i === last);
      const [a, b] = ring
        ? [line[last - 1], line[1]]
        : [line[Math.max(0, i - 1)], line[Math.min(last, i + 1)]];
      const [dx, dy] = [b[0] - a[0], b[1] - a[1]];
      const size = Math.hypot(dx, dy) || 1;
      return [-dy / size, dx / size];
    });
    ctx.lineWidth = width;
    ctx.lineJoin = "round";
    colours.forEach((colour, k) => {
      const own = (k - 2) * gap;
      const zipped = (k * 2 + side - 4.5) * gap;
      const offset = own + (zipped - own) * this.#mix;
      const trace = (from, to, alpha) => {
        if (to <= from) return;
        ctx.globalAlpha = alpha;
        ctx.strokeStyle = colour;
        ctx.beginPath();
        for (let i = from; i <= to; i++) {
          const [x, y] = [line[i][0] + normals[i][0] * offset, line[i][1] + normals[i][1] * offset];
          if (i === from) ctx.moveTo(x, y);
          else ctx.lineTo(x, y);
        }
        ctx.stroke();
      };
      // The joined length is the progress; the rest stays as a faint track.
      const joined = Math.round(last * (.2 + .6 * this.#shown)); // the visible part of the line
      const cut = this.#pose === "joined" ? joined : last;
      trace(cut, last, .2);
      trace(0, cut, 1);
    });
    ctx.globalAlpha = 1;
  }
}
