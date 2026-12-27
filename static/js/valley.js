// The start page «Tal»: ties the flight to the scroll position. All content is in the page and works without this file.

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
const media = (query) => window.matchMedia(query).matches;
const page = $("[data-tal]");
const { base, scene, flight } = JSON.parse($("#tal-daten").textContent);
const paths = $("[data-three]").dataset;
const canvas = $("canvas", page);
const stops = $$("[data-stop]", page);
const calm = media("(prefers-reduced-motion: reduce)");
const small = media("(max-width: 56rem)");
const clamp = (value, low, high) => Math.min(Math.max(value, low), high);
const ease = (t) => 1 - (1 - t) ** 4;
const number = new Intl.NumberFormat("de-CH");
const zurich = new Intl.DateTimeFormat("de-CH", { timeZone: "Europe/Zurich", hour: "2-digit", minute: "2-digit", hourCycle: "h23" });

// Smooth curve through all points of the way (Catmull-Rom)
const curve = (points, p) => {
  const i = clamp(Math.floor(p), 0, points.length - 2);
  const t = p - i;
  const [a, b, c, d] = [points[Math.max(i - 1, 0)], points[i], points[i + 1], points[Math.min(i + 2, points.length - 1)]];
  return b.map((_, k) => 0.5 * (
    2 * b[k] + (c[k] - a[k]) * t + (2 * a[k] - 5 * b[k] + 4 * c[k] - d[k]) * t * t +
    (3 * b[k] - a[k] - 3 * c[k] + d[k]) * t ** 3
  ));
};

class Flight {
  constructor(valley) {
    this.valley = valley;
    this.eyes = flight.path.map((point) => point.eye);
    this.looks = flight.path.map((point) => point.look);
    this.rest = flight.path.map(({ clouds, water, free }) => [clouds, water, free]);
    this.ratio = Math.min(devicePixelRatio, small ? 1.75 : 2);
    this.slow = 0;
    this.stuck = 0;
    this.pointer = { x: 0, y: 0, nx: 0, ny: 0 };
    this.places = stops.map((section) => flight.path.findIndex((point) => point.stop === section.dataset.stop));
    const [e, n] = [valley.plan.bbox[0] + valley.width / 2, valley.plan.bbox[1] + valley.depth / 2];
    // LV95 to degrees, close enough for the sun
    [this.longitude, this.latitude] = [7.4386 + (e - 2600000) / 76500, 46.9511 + (n - 1200000) / 111200];
  }

  start() {
    this.resize();
    this.now = this.goal();
    this.time();
    this.profile();
    // From the whole model into the valley, once, and only if the page is still at its top.
    this.intro = calm || scrollY > innerHeight / 2 ? 1 : 0;
    addEventListener("resize", () => this.resize());
    addEventListener("scroll", () => this.wake(), { passive: true });
    document.addEventListener("visibilitychange", () => this.wake());
    if (!calm && media("(hover: hover) and (pointer: fine)")) {
      addEventListener("pointermove", (event) => {
        this.pointer.x = event.clientX / innerWidth - 0.5;
        this.pointer.y = event.clientY / innerHeight - 0.5;
        this.wake();
      }, { passive: true });
    }
    canvas.addEventListener("webglcontextlost", (event) => {
      event.preventDefault();
      this.land();
    });
    this.frame(performance.now(), true);
    page.classList.add("flying");
    this.wake();
    this.closeUps();
  }

  // Position on the way for the current scroll position: each section holds the camera while it is being read.
  goal() {
    const middle = scrollY + innerHeight / 2;
    const centres = stops.map((section) => {
      const box = section.getBoundingClientRect();
      return box.top + scrollY + (section.matches(".start") ? innerHeight / 2 : box.height / 2);
    });
    let k = centres.findIndex((centre) => centre > middle);
    if (k === 0) return this.places[0];
    if (k < 0) return this.places.at(-1);
    const t = (middle - centres[k - 1]) / (centres[k] - centres[k - 1]);
    if (calm) return this.places[t < 0.5 ? k - 1 : k];
    const held = clamp((t - 0.12) / 0.76, 0, 1);
    return this.places[k - 1] + (this.places[k] - this.places[k - 1]) * (held * held * (3 - 2 * held) * 0.7 + held * 0.3);
  }

  wake() {
    if (this.running || document.hidden) return;
    this.running = true;
    this.last = performance.now();
    requestAnimationFrame((now) => this.frame(now));
  }

  frame(now, once = false) {
    // The clock of a frame may be a little behind performance.now().
    const step = clamp((now - (this.last ?? now)) / 1000, 0, 0.1);
    this.last = now;
    const goal = this.goal();
    this.now = calm ? goal : this.now + (goal - this.now) * (1 - Math.exp(-step * 4.5));
    const pointer = this.pointer;
    pointer.nx += (pointer.x - pointer.nx) * (1 - Math.exp(-step * 3));
    pointer.ny += (pointer.y - pointer.ny) * (1 - Math.exp(-step * 3));
    if (this.intro < 1) this.intro = Math.min(1, this.intro + step / 3.6);
    this.place();
    if (!this.landed) this.valley.draw();
    this.mark();
    if (once) return;
    this.pace(step);
    const moving = Math.abs(goal - this.now) > 0.0004 || this.intro < 1 ||
      Math.abs(pointer.x - pointer.nx) + Math.abs(pointer.y - pointer.ny) > 0.002;
    // Nothing moves: no frame, no battery.
    this.running = moving && !document.hidden;
    if (this.running) requestAnimationFrame((next) => this.frame(next));
  }

  place() {
    const { valley, pointer } = this;
    const eye = valley.at(curve(this.eyes, this.now));
    const look = valley.at(curve(this.looks, this.now));
    if (this.intro < 1) {
      const t = ease(this.intro);
      eye.lerp(valley.at(this.eyes[0]).add({ x: -9000, y: 7500, z: 9000 }), 1 - t);
      look.lerp({ x: 0, y: 1200, z: 0 }, 1 - t);
    }
    // The gaze follows the pointer a little.
    const far = eye.distanceTo(look);
    const [dx, dz] = [(look.x - eye.x) / far, (look.z - eye.z) / far];
    look.add({ x: -dz * pointer.nx * far * 0.07, y: -pointer.ny * far * 0.035, z: dx * pointer.nx * far * 0.07 });
    const i = clamp(Math.floor(this.now), 0, this.rest.length - 2);
    const part = this.now - i;
    const soft = part * part * (3 - 2 * part);
    const [clouds, water, free] = this.rest[i].map((value, k) => value + (this.rest[i + 1][k] - value) * (k === 1 ? part : soft));
    this.water = water;
    valley.level(clouds);
    // Move the picture to the side that the text leaves free, on phones upwards.
    const { clientWidth: width, clientHeight: height } = canvas;
    if (small) valley.camera.setViewOffset(width, height, 0, height * 0.17 * Math.abs(free), width, height);
    else valley.camera.setViewOffset(width, height, -width * 0.15 * free, 0, width, height);
    valley.eye.copy(eye);
    valley.look.copy(look);
  }

  // Fewer pixels on devices that cannot keep up. Where that is not enough, the picture returns: a slow flight
  // would also slow down typing and scrolling.
  pace(step) {
    this.stuck = step > 0.08 ? this.stuck + 1 : 0;
    this.slow = step > 0.024 ? this.slow + (step > 0.08 ? 4 : 1) : Math.max(0, this.slow - 0.5);
    if (this.slow > 14 && this.ratio > 0.8) {
      this.slow = 0;
      this.ratio = Math.max(0.8, this.ratio * 0.8);
      this.resize();
    } else if (this.stuck > 12 && this.ratio <= 0.8) this.land();
  }

  land() {
    this.landed = true;
    page.classList.remove("flying");
    $("[data-light]").hidden = true;
  }

  resize() {
    const { clientWidth: width, clientHeight: height } = canvas;
    // On upright screens the view is wider, or only a slice of the valley would fit.
    this.valley.camera.fov = width < height ? 58 : 42;
    this.valley.resize(width, height, this.ratio);
    this.wake();
  }

  // The finer terrain, one after the other, starting with the village. Phones get only that: half a megabyte each.
  async closeUps() {
    if (navigator.connection?.saveData) return;
    const spots = (small ? ["dorf"] : ["dorf", "termine", "politik"]).map((stop) => flight.path.find((point) => point.stop === stop).look);
    for (const spot of spots) {
      await new Promise((done) => (window.requestIdleCallback ?? setTimeout)(done, { timeout: 4000 }));
      if (this.landed) return;
      const { x, z } = this.valley.at(spot);
      if (await this.valley.detail(x, z).catch(() => false)) {
        this.valley.renderer.shadowMap.needsUpdate = true;
        this.wake();
      }
    }
  }

  // Time of day

  time() {
    const input = $("#tageszeit");
    const asked = new Date(new URLSearchParams(location.search).get("zeit") ?? NaN);
    const now = Number.isNaN(asked.getTime()) ? new Date() : asked;
    const [hours, minutes] = zurich.format(now).split(":").map(Number);
    const midnight = now.getTime() - (hours * 60 + minutes) * 60000;
    const show = (date) => {
      const [h, m] = zurich.format(date).split(":");
      $("[data-light] output").textContent = `${h}.${m}`;
      input.setAttribute("aria-valuetext", `${h}.${m} Uhr`);
      this.valley.shine(date, this.latitude, this.longitude);
      this.wake();
    };
    input.value = hours * 60 + minutes;
    input.addEventListener("input", () => show(new Date(midnight + input.value * 60000)));
    $("[data-light]").hidden = false;
    show(now);
  }

  // The height of the ground along the water, as on a hiking map. Every section gets the same width.

  profile() {
    const { valley, places, rest } = this;
    const points = flight.water.map((point) => [...point, 0]);
    const steps = 400;
    const heights = Array.from({ length: steps + 1 }, (_, i) => {
      const { x, z } = valley.at(curve(points, (i / steps) * (points.length - 1)));
      return valley.height(x, z) + valley.low;
    });
    // Water does not flow uphill: small bumps come from the coarse grid.
    for (let i = 1; i <= steps; i++) heights[i] = Math.min(heights[i], heights[i - 1]);
    this.ground = (water) => heights[Math.round(clamp(water / (points.length - 1), 0, 1) * steps)];
    const waters = places.map((place) => rest[place][1]);
    const last = waters.length - 1;
    const waterAt = (x) => {
      const s = x * waters.length - 0.5;
      if (s <= 0) return waters[0] * (1 + 2 * s);
      if (s >= last) return waters[last];
      return waters[Math.floor(s)] + (waters[Math.floor(s) + 1] - waters[Math.floor(s)]) * (s % 1);
    };
    this.across = (water) => {
      const k = waters.findIndex((value) => value >= water);
      if (k <= 0) return 0.5 / waters.length;
      return (k - 0.5 + (water - waters[k - 1]) / (waters[k] - waters[k - 1])) / waters.length;
    };
    const [high, low] = [heights[0], heights.at(-1)];
    this.down = (height) => 8 + (1 - (height - low) / (high - low)) * 80;
    const line = Array.from({ length: 201 }, (_, i) => `${i * 5} ${this.down(this.ground(waterAt(i / 200))).toFixed(1)}`).join("L");
    const svg = $("[data-profile] svg");
    svg.setAttribute("viewBox", "0 0 1000 100");
    $(".line", svg).setAttribute("d", `M${line}`);
    $(".under", svg).setAttribute("d", `M0 100L${line}L1000 100Z`);
    for (const name of ["profile", "height"]) $(`[data-${name}]`).hidden = false;
    $("[data-course]").classList.add("live");
  }

  mark() {
    const height = this.ground(this.water);
    const here = $("[data-here]");
    here.style.setProperty("left", `${this.across(this.water) * 100}%`);
    here.style.setProperty("top", `${this.down(height)}%`);
    $("[data-height] b").textContent = number.format(Math.round(height));
    const nearest = this.places.reduce((best, place, i) => (Math.abs(place - this.now) < Math.abs(this.places[best] - this.now) ? i : best), 0);
    if (nearest === this.nearest) return;
    this.nearest = nearest;
    for (const link of $$("[data-course] a")) {
      if (link.hash === `#${stops[nearest].id}`) link.setAttribute("aria-current", "true");
      else link.removeAttribute("aria-current");
    }
  }
}

async function open() {
  try {
    const [THREE, { Relief }, { makeValley }] = await Promise.all([
      import(paths.three), import(paths.relief), import(paths.scene),
    ]);
    const valley = new (makeValley(THREE, Relief))(canvas, { shadow: small ? 2048 : 4096 });
    await valley.open(base, scene);
    new Flight(valley).start();
  } catch (error) {
    // The picture stays, and so does the whole page.
    console.info("Kein 3D-Flug:", error);
  }
}

const connection = navigator.connection;
const able = (() => {
  const test = document.createElement("canvas").getContext("webgl2");
  test?.getExtension("WEBGL_lose_context")?.loseContext();
  return Boolean(test);
})();
if (able && (connection?.saveData || /(^|-)[23]g$/.test(connection?.effectiveType ?? ""))) {
  const button = $("[data-load]");
  button.hidden = false;
  button.addEventListener("click", () => {
    button.hidden = true;
    open();
  });
} else if (able) open();
