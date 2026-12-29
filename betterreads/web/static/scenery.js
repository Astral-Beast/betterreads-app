"use strict";
// A quiet moving picture behind each page: a dripping leaf, a puddle, a dune or
// a waterfall.
// Every scene is worked out from the clock alone, so it carries on where it was
// when the reader opens another page, and there is nothing to keep between frames.
(() => {
  const { PI, sin, cos, min, max, exp, floor } = Math;
  const TAU = 2 * PI;
  const FRAME = 1000 / 30; // Half the usual rate looks the same here and saves battery.
  const KEY = "scenery";

  const still = matchMedia("(prefers-reduced-motion: reduce)");
  const canvas = document.createElement("canvas");
  canvas.className = "scenery";
  canvas.setAttribute("aria-hidden", "true");
  const ctx = canvas.getContext("2d");
  let width = 0;
  let height = 0;

  const clamp = (n, low = 0, high = 1) => min(high, max(low, n));
  const ease = (n) => n * n * (3 - 2 * n);
  // The same number always gives the same "random" answer from 0 to 1.
  const chance = (n) => { const x = sin(n * 127.1 + 311.7) * 43758.5453; return x - floor(x); };

  function fill(colour, alpha) { ctx.globalAlpha = alpha; ctx.fillStyle = colour; ctx.fill(); }
  function stroke(colour, alpha, thickness = 1) {
    ctx.globalAlpha = alpha; ctx.strokeStyle = colour; ctx.lineWidth = thickness; ctx.stroke();
  }
  function trace(points) {
    ctx.beginPath();
    for (const [x, y] of points) ctx.lineTo(x, y);
  }

  // --- A leaf that gathers water and lets it drip -------------------------

  const GRAVITY = 900;

  function bead(x, y, r, stretch, ink) {
    ctx.beginPath();
    ctx.moveTo(x, y - r * stretch);
    ctx.bezierCurveTo(x + r * .5, y - r * .6, x + r, y - r * .3, x + r, y + r * .15);
    ctx.arc(x, y + r * .15, r, 0, PI);
    ctx.bezierCurveTo(x - r, y - r * .3, x - r * .5, y - r * .6, x, y - r * stretch);
    fill(ink.water, .55);
    stroke(ink.deep, .7);
    ctx.beginPath();
    ctx.ellipse(x - r * .35, y - r * .1, r * .2, r * .32, .5, 0, TAU);
    fill(ink.light, .95);
  }

  function drawLeaf(t, ink, leaf) {
    const { x, y, length, angle, side, period } = leaf;
    const slide = period * .5;
    const release = period * .68;
    const now = (t + leaf.offset) % period;
    const since = now - release; // Seconds since the drop let go.

    // The drop's weight bends the leaf, which springs back when it falls.
    const load = since < 0 ? ease(clamp(now / release)) : exp(-2.2 * since) * cos(8 * since);
    const turn = angle + side * (.05 * load + .025 * sin(t * .7 + leaf.offset) + .012 * sin(t * 1.9));
    const c = cos(turn);
    const s = sin(turn);
    const place = (u, v) => { // u runs along the leaf, v across it from edge to edge.
      const half = length * .27 * sin(PI * u ** .78) ** .85 * (1 - .22 * u);
      const px = length * u;
      const py = side * length * .16 * u * u + v * half;
      return [x + px * c - py * s, y + px * s + py * c];
    };
    const line = (from, to, v) => Array.from({ length: 33 }, (_, i) => place(from + (to - from) * i / 32, v));
    const middle = line(0, 1, 0);

    for (const v of [-1, 1]) {
      trace([...line(0, 1, v), ...middle.slice().reverse()]);
      ctx.closePath();
      fill(ink.leaf, v === side ? .5 : .34);
      trace(line(0, 1, v));
      stroke(ink.stem, .55);
      ctx.beginPath();
      for (let u = .1; u < .84; u += .105) {
        ctx.moveTo(...place(u, 0));
        ctx.quadraticCurveTo(...place(u + .07, v * .4), ...place(min(u + .15, .97), v * .9));
      }
      stroke(ink.stem, .4);
    }
    const stem = [x - c * length * .4, y - s * length * .4 - length * .06];
    ctx.beginPath();
    ctx.moveTo(...stem);
    ctx.quadraticCurveTo(x - c * length * .15, y - s * length * .15, x, y);
    for (const point of middle) ctx.lineTo(...point);
    stroke(ink.stem, .7, 2);

    const size = clamp(length / 42, 4, 8);
    for (const [u, v, r] of [[.24, .5, .6], [.4, -.55, .85], [.52, .42, .5], [.66, -.35, .6], [.33, -.2, .4], [.74, .4, .38]]) {
      const [bx, by] = place(u, v);
      bead(bx, by, size * r, 1.05, ink);
    }

    const [tipX, tipY] = place(1, 0);
    if (since < 0) {
      const along = clamp(now / slide);
      const swell = ease(clamp((now - slide) / (release - slide)));
      const [dx, dy] = place(.3 + .7 * along ** 2.2, 0);
      bead(dx, dy + swell * size, size * (.45 + .3 * along + .25 * swell) * clamp(now * 2), 1.05 + swell * .8, ink);
      return;
    }
    const floorY = height - 84; // Just above the tabs.
    const fall = tipY + size + GRAVITY * since * since / 2;
    if (fall < floorY) return bead(tipX, fall, size, 1.9, ink);
    const landed = since - Math.sqrt(2 * max(0, floorY - tipY - size) / GRAVITY);
    for (const late of [0, .22]) {
      const age = landed - late;
      if (age <= 0 || age > 1.3) continue;
      ctx.beginPath();
      ctx.ellipse(tipX, floorY, 34 * age ** .7, 9 * age ** .7, 0, 0, TAU);
      stroke(ink.deep, .7 * (1 - age / 1.3), 1.4);
    }
  }

  function leaf(t, ink) {
    const length = min(width * .74, height * .46, 440);
    drawLeaf(t, ink, { x: width * 1.02, y: height * .1, length, angle: PI * .74, side: -1, period: 6.4, offset: 0 });
    drawLeaf(t, ink, { x: -width * .02, y: height * .5, length: length * .62, angle: PI * .2, side: 1, period: 8.3, offset: 3.1 });
  }

  // --- Rain ripples in a puddle -------------------------------------------

  function puddle(t, ink) {
    const cx = width * .48;
    const cy = height * .6;
    const rx = width * .43;
    const ry = min(height * .27, rx * .85);
    const shore = (scale) => Array.from({ length: 97 }, (_, i) => {
      const a = TAU * i / 96;
      const r = scale * (1 + .07 * sin(2 * a + 1) + .055 * sin(3 * a + 2.4) + .025 * sin(5 * a));
      return [cx + rx * r * cos(a), cy + ry * r * sin(a)];
    });

    trace(shore(1.035));
    fill(ink.deep, .16);
    trace(shore(1));
    const water = ctx.createLinearGradient(0, cy - ry, 0, cy + ry);
    water.addColorStop(0, ink.water);
    water.addColorStop(1, ink.shallow);
    fill(water, .42);
    stroke(ink.deep, .4);

    ctx.save();
    ctx.clip();
    const every = 1.7;
    const life = 6;
    const latest = floor(t / every);
    const drops = [];
    for (let n = latest - 4; n <= latest + 1; n++) {
      const a = TAU * chance(n);
      const r = .72 * Math.sqrt(chance(n + .5));
      drops.push({ age: t - n * every, x: cx + rx * r * cos(a), y: cy + ry * r * sin(a), size: .7 + .6 * chance(n + .25) });
    }
    for (const { age, x, y, size } of drops) {
      for (let ring = 0; ring < 4; ring++) {
        const old = age - ring * .42;
        if (old <= 0 || age > life) continue;
        const r = 40 * size * old ** .85;
        const strength = (1 - age / life) ** 1.4 * (1 - ring * .17) * clamp(old * 5);
        ctx.beginPath();
        ctx.ellipse(x, y, r, r * .46, 0, 0, TAU);
        stroke(ink.deep, .75 * strength, 1.6);
        ctx.beginPath();
        ctx.ellipse(x, y + 1.6, r + 1.6, (r + 1.6) * .46, 0, 0, TAU);
        stroke(ink.light, .8 * strength, 1.4);
      }
    }
    ctx.restore();

    for (const { age, x, y, size } of drops) {
      if (age > -.4 && age < 0) bead(x, y + age * 700, 3.4 * size, 2.6, ink);
    }
  }

  // --- Wind lifting sand off a dune ---------------------------------------

  const gust = (t) => clamp(.55 + .3 * sin(t * .55) + .25 * sin(t * 1.27 + 1));

  function drawDune(t, ink, dune) {
    const { x: px, y: py, alpha } = dune;
    const drop = height - py;
    const ridge = (x) => x < px
      ? py + drop * .62 * ((px - x) / (width * .95)) ** 1.25
      : py + drop * .8 * ((x - px) / (width * .95)) ** .88;
    const outline = (from, to) => Array.from({ length: 41 }, (_, i) => {
      const x = from + (to - from) * i / 40;
      return [x, ridge(x)];
    });

    trace([[0, height], ...outline(0, px), ...outline(px, width), [width, height]]);
    fill(ink.sand, .42 * alpha);

    // The side away from the light, behind a crest that winds down to the ground.
    ctx.beginPath();
    ctx.moveTo(px, py);
    ctx.bezierCurveTo(px + width * .1, py + drop * .3, px - width * .22, py + drop * .5, px + width * .02, height);
    ctx.lineTo(width, height);
    for (const point of outline(width, px)) ctx.lineTo(...point);
    fill(ink.shade, .32 * alpha);

    // Ripples the wind has combed into the near side.
    ctx.beginPath();
    for (let n = 1; n < 9; n++) {
      const down = drop * (.06 + n * .1);
      const end = px - width * (.03 + .012 * n);
      for (let i = 0; i <= 24; i++) {
        const x = end * i / 24;
        const y = ridge(x) + down * (.55 + .45 * i / 24) + 3 * sin(x / 23 + n * 2);
        if (i) ctx.lineTo(x, y); else ctx.moveTo(x, y);
      }
    }
    stroke(ink.shade, .35 * alpha);

    // A haze of the finest sand trails from the peak and swells with each gust.
    const haze = ctx.createLinearGradient(px, 0, px + dune.reach * .6, 0);
    haze.addColorStop(0, ink.grain);
    haze.addColorStop(1, ink.grain + "00");
    for (let n = 0; n < 4; n++) {
      const wind = gust(t - .3 * n);
      const far = dune.reach * (.3 + .1 * n) * (.5 + .6 * wind);
      const rise = dune.reach * (.02 + .035 * n) * (1 + .3 * sin(t * .8 + n * 2));
      ctx.beginPath();
      ctx.moveTo(px - dune.reach * .03, ridge(px - dune.reach * .03));
      ctx.bezierCurveTo(px + far * .3, py - rise * 1.6, px + far * .6, py - rise * .4, px + far, py - rise);
      ctx.bezierCurveTo(px + far * .7, py + far * .12, px + far * .3, py + far * .1, px, py);
      fill(haze, .16 * wind * alpha);
    }

    // Loose sand streams along the top, lifts at the peak and thins out downwind.
    const paths = [new Path2D(), new Path2D(), new Path2D(), new Path2D()];
    for (let i = 0; i < dune.grains; i++) {
      const life = 1.8 + 2.4 * chance(i);
      const clock = t / life + chance(i + .3);
      const turn = floor(clock);
      const age = clock - turn;
      const dice = i * 3.7 + turn % 997;
      const wind = gust(t - age * life);
      if (chance(dice) > .25 + .75 * wind) continue;
      const lift = chance(dice + .1);
      const speed = (.16 + .24 * chance(dice + .2)) * dune.reach * (.45 + .75 * wind);
      const startX = px + (chance(dice + .4) ** 2 * -1.1 + .12) * dune.reach * .32;
      const x = startX + speed * age * life;
      const y = ridge(startX) - 1
        - lift * lift * dune.reach * .24 * sin(PI * .72 * age)
        + (1 - lift) * dune.reach * .13 * age
        + 5 * age * sin(t * 2.3 + i);
      const fade = clamp(age * 9) * (1 - age);
      const size = .7 + .9 * chance(dice + .6);
      paths[min(3, floor(fade * 4))].rect(x, y, size + speed * .015, size);
    }
    ctx.fillStyle = ink.grain;
    paths.forEach((path, n) => { ctx.globalAlpha = (.2 + .25 * n) * alpha; ctx.fill(path); });
  }

  function dunes(t, ink) {
    const reach = min(width, 900);
    const grains = floor(clamp(width * 1.1, 380, 800));
    drawDune(t + 40, ink, { x: width * .86, y: height * .56, alpha: .5, reach: reach * .7, grains: floor(grains / 3) });
    drawDune(t, ink, { x: width * .4, y: height * .63, alpha: 1, reach, grains });
  }

  // --- A waterfall ---------------------------------------------------------

  // Each edge is [across, down]: across from the cliff's foot (0) to the screen's
  // edge (1), and down from the lip of the fall (0) to the pool (1).
  const CLIFFS = {
    left: [[.44, -.03], [.27, -.04], [.25, .03], [.17, .04], [.15, .2], [.05, .21], [.03, .47], [-.06, .48], [-.08, .77], [-.17, .78], [-.2, 1.02]],
    right: [[.7, -.04], [.79, -.05], [.81, -.14], [.91, -.15], [.93, -.25], [1.05, -.26]],
  };

  function waterfall(t, ink) {
    const span = min(width * .66, 520);
    const top = height * .24;
    const foot = height * .8;
    const deep = foot - top;
    const at = ([across, down]) => [width - span * (1 - across), top + deep * down];
    const left = CLIFFS.left.map(at);
    const right = CLIFFS.right.map(at);

    // The rock, with a darker cleft behind the water.
    trace([...left.slice().reverse(), at([.465, .02]), at([.675, .02]), ...right, at([1.05, 1.02])]);
    fill(ink.rock, .36);
    trace([at([.42, .02]), at([.465, .02]), at([.675, .02]), at([.73, .02]), at([.79, .3]), at([.77, .6]), at([.84, 1.02]), at([.26, 1.02]), at([.36, .62]), at([.33, .3])]);
    fill(ink.crag, .33);
    ctx.beginPath();
    for (const [a, b, c] of [[.2, .1, .3], [.13, .3, .55], [.05, .56, .9], [.27, .36, .8], [.89, 0, .4], [.95, .2, .75], [.87, .55, .95]]) {
      ctx.moveTo(...at([a, b]));
      ctx.lineTo(...at([a - .025, b + (c - b) * .45]));
      ctx.lineTo(...at([a + .015, c]));
    }
    stroke(ink.crag, .5);
    // The pool, with rings spreading from where the water lands.
    const [cx] = at([.57, 0]);
    const poolX = span * .8;
    const poolY = min(height * .07, span * .16);
    ctx.beginPath();
    ctx.ellipse(cx, foot + poolY * .55, poolX, poolY, 0, 0, TAU);
    fill(ink.water, .5);
    stroke(ink.deep, .4);
    ctx.save();
    ctx.clip();
    for (let ring = 0; ring < 5; ring++) {
      const age = (t / 6 + ring / 5) % 1;
      ctx.beginPath();
      ctx.ellipse(cx, foot + poolY * .2, span * (.16 + .66 * age), poolY * (.2 + .85 * age), 0, 0, TAU);
      stroke(ink.light, .6 * (1 - age) * clamp(age * 6), 1.4);
    }
    ctx.restore();

    // The water: a pale sheet with brighter threads that speed up as they fall.
    const edge = (across, down) => { // across runs from -1 to 1 over the fall.
      const spread = .1 + .035 * down + .012 * sin(down * 9 + 1) * down;
      return at([.57 + across * spread + .006 * sin(t * 1.3 + down * 5) * down, down]);
    };
    const side = (across) => Array.from({ length: 21 }, (_, i) => edge(across, i / 20 * 1.03 - .01));
    const lip = Array.from({ length: 9 }, (_, i) => edge(1 - i / 4, -.01 - .016 * sin(PI * i / 8)));
    trace([...side(-1), ...side(1).reverse(), ...lip]);
    const sheet = ctx.createLinearGradient(0, top, 0, foot);
    sheet.addColorStop(0, ink.water);
    sheet.addColorStop(1, ink.shallow);
    fill(sheet, .75);
    const threads = [new Path2D(), new Path2D(), new Path2D()];
    for (let i = 0; i < 64; i++) {
      const across = (chance(i + .1) * 2 - 1) * .95;
      const clock = t / (1.5 + .9 * chance(i + .2)) + chance(i + .3);
      const age = clock % 1;
      const start = age * (.35 + .65 * age); // Slow over the lip, faster below.
      const end = min(1, start + .05 + .15 * age);
      const path = threads[i % 3];
      path.moveTo(...edge(across, start));
      path.lineTo(...edge(across, (start + end) / 2));
      path.lineTo(...edge(across, end));
    }
    threads.forEach((path, n) => {
      ctx.globalAlpha = .25 + .15 * n;
      ctx.strokeStyle = ink.light;
      ctx.lineWidth = .8 + .5 * n;
      ctx.stroke(path);
    });

    // Mist rolls up from the foot of the fall and thins away.
    for (let i = 0; i < 9; i++) {
      const age = (t / (5 + 2 * chance(i)) + i / 9) % 1;
      const sway = chance(i + .4) * 2 - 1;
      const x = cx + span * sway * (.1 + .2 * age);
      const y = foot - deep * .16 * age * (.5 + chance(i + .6));
      const r = span * (.07 + .11 * age);
      const puff = ctx.createRadialGradient(x, y, 0, x, y, r);
      puff.addColorStop(0, ink.light);
      puff.addColorStop(1, ink.light + "00");
      ctx.beginPath();
      ctx.arc(x, y, r, 0, TAU);
      fill(puff, .22 * sin(PI * age));
    }
  }

  // --- Showing it ---------------------------------------------------------

  const INKS = {
    light: {
      leaf: "#3f9a72", stem: "#1f6b50", water: "#6fb3c4", shallow: "#a9d3d6", deep: "#2b7488", light: "#ffffff",
      sand: "#d9b26f", shade: "#a97b3c", grain: "#94652a",
      rock: "#7d949c", crag: "#4f6a74",
    },
    dark: {
      leaf: "#3c8f6b", stem: "#7fd0ab", water: "#3f8296", shallow: "#2a5a68", deep: "#8ccbdc", light: "#e2f6fa",
      sand: "#a08250", shade: "#3d2f1a", grain: "#ecc98a",
      rock: "#4a6068", crag: "#263840",
    },
  };
  const SCENES = { leaf, puddle, dunes, waterfall };
  const scene = SCENES[document.body.dataset.scene];
  const wanted = () => localStorage.getItem(KEY) !== "off";
  let waiting = 0;
  let last = 0;
  let settling = 0;

  function draw(t) {
    ctx.clearRect(0, 0, width, height);
    scene(t, INKS[document.documentElement.dataset.theme]);
    ctx.globalAlpha = 1;
  }

  function tick(now) {
    waiting = requestAnimationFrame(tick); // Browsers stop calling this while the page is hidden.
    if (now - last < FRAME - 4) return;
    last = now;
    draw(Date.now() / 1000 % 86400);
  }

  function start() {
    cancelAnimationFrame(waiting);
    if (still.matches) return draw(3.6); // One picture, for readers who asked for less motion.
    last = 0;
    tick(performance.now() + FRAME);
  }

  // Runs after layout and before painting, so a stretched picture is never seen.
  function fit() {
    if (!canvas.isConnected || (canvas.clientWidth === width && canvas.clientHeight === height)) return;
    width = canvas.clientWidth;
    height = canvas.clientHeight;
    const scale = min(devicePixelRatio || 1, 2);
    canvas.width = width * scale;
    canvas.height = height * scale;
    ctx.setTransform(scale, 0, 0, scale, 0, 0);
    start();
    // Phones can change the page's size while it opens. Appear once that is over.
    clearTimeout(settling);
    settling = setTimeout(() => canvas.classList.add("ready"), 120);
  }

  function refresh() {
    if (!wanted()) {
      cancelAnimationFrame(waiting);
      return canvas.remove();
    }
    if (!canvas.isConnected) document.body.prepend(canvas);
    fit();
    start();
  }

  still.addEventListener("change", refresh);
  addEventListener("themechange", refresh);
  new ResizeObserver(fit).observe(canvas);
  addEventListener("pageshow", (event) => { if (event.persisted) refresh(); });
  refresh();

  const choice = document.getElementById("scenery");
  if (choice) {
    choice.checked = wanted();
    choice.addEventListener("change", () => {
      localStorage.setItem(KEY, choice.checked ? "on" : "off");
      refresh();
    });
  }
})();
