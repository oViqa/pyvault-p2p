// Two bundles of fibres: lavender is you, pink is the other person. Their position always tells the true
// state of the session, so they only join after both people approved the safety code.
// The small document is the file: whole while it waits, in pieces while it travels.
// Decoration only: every state is also written in words.

const YOU = ["#A577FF", "#8B5CF6", "#C3A3FF", "#6D5BFF", "#A577FF"];
const THEM = ["#FFCCFA", "#F3A8EE", "#FFE3FC", "#D98AE8", "#FFCCFA"];
const SAMPLES = 96;
const FIBRES = 16; // on each side

// Points are fractions of the drawing area (0 to 1). Outside that range is off the screen.
const LINE = [[-.35, .56], [-.1, .56], [.16, .5], [.42, .5], [.7, .56], [1, .5], [1.35, .46]];
const ring = (turn) => Array.from({ length: 7 }, (_, i) => {
  const a = (i / 6) * 2 * Math.PI + turn;
  return [.5 + .3 * Math.cos(a), .5 + .3 * Math.sin(a)];
});
const POSES = {
  file: {
    you: [[.04, 1.3], [.1, .96], [.5, .88], [.86, .66], [.74, .14], [.2, .16], [.22, .56]],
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
    them: [[1.7, .0], [1.4, .06], [1.06, .06], [.66, .12], [.68, .44], [1.1, .46], [1.7, .4]],
  },
};
// Where the file waits, in the same fractions. While joined, it travels from `joined` to ARRIVED.
const DESK = {
  file: [.47, .46], reach: [.5, .2], apart: [.5, .9], lean: [.5, .86],
  joined: [.2, .16], closed: [.5, .5], failed: [.5, .5],
};
const ARRIVED = [.84, .16];
const [COLUMNS, ROWS] = [4, 5];
const PIECES = COLUMNS * ROWS;
const CALM = { apart: .12, lean: .25, closed: .3 }; // almost still while people compare codes

// Smooth curve led by the points (uniform B-spline: no visible corners, even in the middle of a
// change of pose). `closed` continues around the ring.
function curve(points, t, closed) {
  const n = points.length - 1;
  const at = Math.min(t * n, n - 1e-6);
  const i = Math.floor(at);
  const u = at - i;
  const get = (k) => points[closed ? (k + n) % n : Math.max(0, Math.min(n, k))];
  const [a, b, c, d] = [get(i - 1), get(i), get(i + 1), get(i + 2)];
  return [0, 1].map((k) => (a[k] * (1 - u) ** 3 + b[k] * (3 * u ** 3 - 6 * u * u + 4)
    + c[k] * (-3 * u ** 3 + 3 * u * u + 3 * u + 1) + d[k] * u ** 3) / 6);
}

const between = (v, low, high) => Math.max(low, Math.min(high, v));
const smooth = (v) => v * v * (3 - 2 * v);

export class Strands {
  #canvas;
  #ctx;
  #pose = "file";
  #progress = 0;
  #shown = 0;
  #mix = 0;
  #calm = 1;
  #round = 0;
  #floor = 0;
  #low = 0;
  #from = [...DESK.file];
  #to = [...ARRIVED];
  #side = 0; // where the file is when it is whole: 0 at #from, 1 at #to
  #way = new Array(PIECES).fill(0);
  #holds = false;
  #solid = 0;
  #seen = true;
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
    new IntersectionObserver(([entry]) => {
      this.#seen = entry.isIntersecting;
      this.#wake();
    }).observe(canvas);
    this.#resize();
  }

  // Lowest line of text on a narrow screen, in pixels: the ribbons stay below it.
  below(y) {
    this.#floor = y;
    this.#wake();
  }

  // Is there a file to show on this side?
  file(here) {
    this.#holds = here;
    this.#wake();
  }

  pose(name, part = name === "closed" ? 1 : 0) {
    if (name === this.#pose) return;
    const side = part > .5 ? 1 : 0;
    if (name === "joined" && side !== this.#side) { // same place on the screen, other end of the way
      if (side) [this.#to, this.#from] = [this.#from, [...DESK.joined]];
      else [this.#from, this.#to] = [this.#to, [...ARRIVED]];
      this.#way.fill(side);
    }
    if (name === "joined") this.#shown = part;
    else if (this.#pose === "joined") this.#side = this.#progress > .5 ? 1 : 0;
    this.#pose = name;
    this.#progress = part;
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

  // Nothing runs while the tab is hidden, the canvas out of view, or when less motion is wanted.
  #wake() {
    if (this.#still.matches) {
      this.#draw(0, true);
    } else if (!this.#frame && !document.hidden && this.#seen) {
      this.#last = performance.now();
      this.#frame = requestAnimationFrame((now) => this.#tick(now));
    }
  }

  #tick(now) {
    this.#frame = 0;
    if (document.hidden || this.#still.matches || !this.#seen) return;
    const dt = Math.min((now - this.#last) / 1000, 1 / 30);
    this.#last = now;
    this.#target().forEach((goal, i) => goal.forEach((g, k) => { // one spring per coordinate
      this.#speed[i][k] += ((g - this.#points[i][k]) * 42 - this.#speed[i][k] * 12.5) * dt;
      this.#points[i][k] += this.#speed[i][k] * dt;
    }));
    this.#draw(now, false, dt);
    this.#frame = requestAnimationFrame((t) => this.#tick(t));
  }

  #draw(now, jump, dt = 1 / 60) {
    const ctx = this.#ctx;
    const [w, h] = [this.#canvas.clientWidth, this.#canvas.clientHeight];
    const pose = POSES[this.#pose];
    if (jump) this.#points = this.#target();
    const ease = (from, to, rate) => (jump ? to : from + (to - from) * (1 - (1 - rate) ** (dt * 60))); // same speed at 60 and 120 Hz
    this.#shown = ease(this.#shown, this.#progress, .14);
    this.#mix = ease(this.#mix, pose.joined ?? 0, .06);
    this.#round = ease(this.#round, pose.closed ? 1 : 0, .07);
    this.#calm = ease(this.#calm, CALM[this.#pose] ?? 1, .05);
    this.#solid = ease(this.#solid, this.#holds ? 1 : 0, .09);
    const travels = this.#pose === "joined";
    const desk = DESK[this.#pose];
    const move = (point, goal) => point.map((v, k) => ease(v, goal[k], .07));
    if (travels || !this.#side) this.#from = move(this.#from, desk);
    if (travels || this.#side) this.#to = move(this.#to, travels ? ARRIVED : desk);
    this.#way = this.#way.map((way, i) => (travels
      ? ease(way, smooth(between((this.#shown - (i / PIECES) * .7) / .3, 0, 1)), .35)
      : ease(way, this.#side, .12)));

    // Wide screens: right of the text. Narrow screens: below it.
    const narrow = w <= 700;
    const top = Math.max(h * .6, this.#floor);
    this.#low = this.#low ? ease(this.#low, top, .1) : top;
    const area = narrow
      ? { x: 0, y: this.#low, w, h: h - this.#low - Math.min(40, h * .05) }
      : { x: w * .54, y: h * .06, w: w * .46, h: h * .9 };
    const unit = Math.min(area.w, area.h);
    const width = unit * (narrow ? .032 : .024);
    const gap = width * 1.28;
    ctx.clearRect(0, 0, w, h);
    if (area.h < 110) return; // no room left: the text matters more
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
    const wipe = (x0, y0, x1, y1, box) => {
      const fade = ctx.createLinearGradient(x0, y0, x1, y1);
      fade.addColorStop(0, "#000");
      fade.addColorStop(1, "transparent");
      ctx.globalCompositeOperation = "destination-out";
      ctx.fillStyle = fade;
      ctx.fillRect(...box);
      ctx.globalCompositeOperation = "source-over";
    };
    if (!narrow) { // the ribbons fade out before they reach the text; the ring is never that close
      const edge = area.x + w * (.12 - .11 * this.#round);
      wipe(area.x, 0, edge, 0, [0, 0, edge, h]);
    }
    this.#document(area, unit);
  }

  // The file. Each piece leaves the page on the left, crosses on the ribbons and lands in the same
  // place on the right, so what is drawn there is exactly the part that has arrived.
  #document(area, unit) {
    if (this.#solid < .01) return;
    const ctx = this.#ctx;
    const tall = unit * .17 * (.9 + .1 * this.#solid);
    const cell = [tall * .76 / COLUMNS, tall / ROWS];
    const place = ([x, y]) => [area.x + x * area.w, area.y + y * area.h];
    const [from, to] = [place(this.#from), place(this.#to)];
    ctx.globalAlpha = this.#solid;
    for (let i = 0; i < PIECES; i++) {
      const [column, row] = [i % COLUMNS, Math.floor(i / COLUMNS)];
      const way = this.#way[i];
      const flying = Math.sin(way * Math.PI);
      const sealed = flying > .1;
      const x = from[0] + (to[0] - from[0]) * way + (column - COLUMNS / 2) * cell[0];
      const y = from[1] + (to[1] - from[1]) * way + (row - ROWS / 2) * cell[1]
        + flying * area.h * (.34 + .012 * (i % 5 - 2));
      const size = 1 - .25 * flying;
      const round = tall * .07;
      ctx.fillStyle = sealed ? "#150A35" : "#F5F7FC";
      ctx.beginPath(); // round corners on the page, and a cut one at the top right
      const corner = (c, r) => (sealed ? cell[0] * .3 : column === c && row === r ? round : 0);
      ctx.roundRect(x, y, cell[0] * size + 1, cell[1] * size + 1, [
        corner(0, 0), sealed ? corner() : column === 3 && row === 0 ? cell[0] * .9 : 0,
        corner(3, ROWS - 1), corner(0, ROWS - 1),
      ]);
      ctx.fill();
      if (sealed) { // sealed
        ctx.strokeStyle = i % 2 ? "#FFCCFA" : "#C3A3FF";
        ctx.lineWidth = Math.max(1.5, unit * .005);
        ctx.stroke();
      } else if (row && (row < ROWS - 1 || column < 2)) { // a line of writing
        ctx.fillStyle = "#A577FF";
        const [start, end] = [column ? 0 : cell[0] * .7, column === 3 ? cell[0] * .3 : cell[0] + 1];
        ctx.fillRect(x + start, y + cell[1] * .28, end - start, cell[1] * .26);
      }
    }
    ctx.globalAlpha = 1;
  }

  // Parallel fibres. When joined, the two sides interleave like a zip: one band, two people.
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
    ctx.lineJoin = "round";
    const trace = (from, to, offset) => {
      ctx.beginPath();
      for (let i = from; i <= to; i++) {
        const [x, y] = [line[i][0] + normals[i][0] * offset, line[i][1] + normals[i][1] * offset];
        if (i === from) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      }
      ctx.stroke();
    };
    const band = (from, to, alpha) => {
      if (to <= from) return;
      ctx.globalAlpha = alpha;
      const step = gap * 5 / FIBRES;
      for (let k = 0; k < FIBRES; k++) {
        const own = (k - (FIBRES - 1) / 2) * step;
        const zipped = (k * 2 + side + .5 - FIBRES) * step;
        ctx.strokeStyle = colours[k % colours.length];
        ctx.lineWidth = Math.max(.8, step * (.24 + .3 * ((k * 7) % 5) / 4));
        trace(from, to, own + (zipped - own) * this.#mix);
      }
    };
    // The joined length is the progress; the rest stays as a faint track.
    if (this.#pose === "joined") {
      const joined = Math.round(last * (.2 + .6 * this.#shown)); // the visible part of the line
      band(joined, last, .2);
      band(0, joined, 1);
    } else {
      band(0, last, 1);
    }
    ctx.globalAlpha = 1;
  }
}
