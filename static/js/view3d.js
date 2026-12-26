// The page of the 3D view. Everything it shows also works without this file: pictures and maps are links.
// three.js and the model are only fetched after a tap on the button that names their size.

const RAD = Math.PI / 180;
const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
const data = JSON.parse($("#view3d-daten").textContent);
const media = (query) => window.matchMedia(query).matches;
const calm = () => media("(prefers-reduced-motion: reduce)");

// Pictures: change them without loading the page again

const show = (link, image, siblings) => {
  const { small, large, smallWidth, largeWidth } = link.dataset;
  image.srcset = `${data.base}${small} ${smallWidth}w, ${data.base}${large} ${largeWidth}w`;
  image.src = data.base + small;
  for (const other of siblings) other.removeAttribute("aria-current");
  link.setAttribute("aria-current", "true");
};

const still = $("[data-still]");
const directions = $$("[data-direction]");
for (const link of directions) {
  link.addEventListener("click", (event) => {
    if (event.ctrlKey || event.metaKey || event.shiftKey) return;
    event.preventDefault();
    if (viewer) return viewer.turnTo(directions.indexOf(link) * 90, link);
    show(link, $("img", still), directions);
    $("img", still).alt = $("img", still).alt.replace(/Blick von \S+\./, `Blick von ${link.textContent}.`);
    $("[data-from]", still).textContent = link.textContent;
  });
}

const years = $$("[data-year]");
const slider = $("#jahr");
const map = $(".time img");
const showYear = (index) => {
  const link = years[index];
  show(link, map, years);
  map.alt = map.alt.replace(/\d{4}$/, link.dataset.year);
  $("[data-year-now]").textContent = link.dataset.year;
  slider.value = index;
  slider.setAttribute("aria-valuetext", link.dataset.year);
};
$("[data-slide]").hidden = false;
slider.value = years.findIndex((link) => link.hasAttribute("aria-current"));
slider.setAttribute("aria-valuetext", years[slider.value].dataset.year);
slider.addEventListener("input", () => showYear(Number(slider.value)));
years.forEach((link, index) => link.addEventListener("click", (event) => {
  if (event.ctrlKey || event.metaKey || event.shiftKey) return;
  event.preventDefault();
  showYear(index);
}));

// The model

let viewer = null;
const stage = $("[data-stage]");
const dialog = $("[data-viewer]");
const opener = $("[data-open]");
const note = $("[data-note]");
const how = $("[data-how]");
const say = (text) => {
  note.textContent = text;
  note.hidden = !text;
};

class Viewer {
  constructor() {
    // A canvas whose memory was released cannot be used again.
    const old = $("canvas", dialog);
    this.canvas = old.cloneNode();
    old.replaceWith(this.canvas);
    this.scene = $("[data-scene]");
    this.stop = new AbortController();
    this.pointers = new Map();
    this.keys = new Set();
    this.frames = [];
    this.quality = 1;
    this.place = null;
    this.listen();
  }

  async open() {
    const { three, module } = $("[data-three]").dataset;
    const bar = $("progress", dialog);
    bar.value = 0;
    $("[data-wait]").hidden = false;
    const [THREE, { Relief }] = await Promise.all([import(three), import(module)]);
    if (this.stop.signal.aborted) return;
    bar.value = 0.15;
    this.relief = new Relief(THREE, this.canvas);
    await this.relief.load(data.base, data.scene, {
      signal: this.stop.signal,
      progress: (part) => (bar.value = 0.15 + part * 0.8),
    });
    if (this.stop.signal.aborted) return;
    this.labels = data.places.map((place) => {
      const element = document.createElement("span");
      element.textContent = place.name;
      $("[data-labels]").append(element);
      return { element, at: this.relief.place(place.east, place.north) };
    });
    this.size();
    this.relief.overview();
    this.relief.draw();
    $("[data-wait]").hidden = true;
    this.watch = new ResizeObserver(() => this.size());
    this.watch.observe(this.scene);
    this.ask();
  }

  close() {
    this.stop.abort();
    this.watch?.disconnect();
    cancelAnimationFrame(this.frame);
    clearTimeout(this.rest);
    clearTimeout(this.speech);
    this.relief?.dispose();
    this.relief = null;
    $("[data-labels]").replaceChildren();
    $("[data-now]").textContent = "";
    this.press(null);
  }

  // Drawing only happens while something moves. At rest the picture gets its full sharpness.

  size() {
    if (!this.relief || !this.scene.clientWidth) return;
    const ratio = Math.min(window.devicePixelRatio, 2) * (this.moving ? this.quality : 1);
    this.relief.resize(this.scene.clientWidth, this.scene.clientHeight, ratio);
    this.ask();
  }

  ask() {
    if (!this.frame && this.relief) this.frame = requestAnimationFrame((now) => this.draw(now));
  }

  move() {
    if (!this.moving) {
      this.moving = true;
      this.frames = [];
      if (this.quality < 1) this.size();
    }
    clearTimeout(this.rest);
    this.rest = setTimeout(() => {
      this.moving = false;
      if (this.quality < 1) this.size();
      this.describe();
    }, 220);
    this.ask();
  }

  // Slow devices get fewer pixels while the picture moves.
  measure(now) {
    if (!this.moving) return;
    this.frames.push(now);
    if (this.frames.length < 14) return;
    const mean = (now - this.frames[2]) / (this.frames.length - 3);
    this.frames = [];
    if (mean > 36 && this.quality > 0.4) {
      this.quality = Math.max(0.4, this.quality * 0.75);
      this.size();
    }
  }

  draw(now) {
    this.frame = null;
    if (!this.relief) return;
    this.measure(now);
    if (this.flight) this.fly(now);
    if (this.keys.size) this.steer(now);
    this.relief.draw();
    const { azimuth } = this.relief.view;
    $("[data-needle]").style.transform = `rotate(${azimuth}deg)`;
    this.mark();
  }

  // Names of places, nearest first: where two would overlap, the farther one waits.
  mark() {
    const { clientWidth: width, clientHeight: height } = this.scene;
    const eye = this.relief.camera.position;
    const taken = [];
    const order = [...this.labels.keys()].sort((a, b) => {
      if (a === this.place || b === this.place) return a === this.place ? -1 : 1;
      return this.relief.camera.position.distanceTo(this.labels[a].at) - eye.distanceTo(this.labels[b].at);
    });
    for (const index of order) {
      const { element, at } = this.labels[index];
      const point = this.relief.project(at);
      element.hidden = false;
      const [w, h] = [element.offsetWidth, element.offsetHeight];
      const box = point && {
        x: Math.min(Math.max(point.x * width - w / 2, 4), width - w - 4), y: point.y * height - h - 14, w, h,
      };
      const seen = box && point.x > 0 && point.x < 1 && box.y > 72 && point.y < 1 &&
        !taken.some((o) => box.x < o.x + o.w + 4 && o.x < box.x + w + 4 && box.y < o.y + o.h + 4 && o.y < box.y + h + 4) &&
        !this.relief.hidden(at);
      element.hidden = !seen;
      element.classList.toggle("here", index === this.place);
      if (!seen) continue;
      element.style.transform = `translate(${Math.round(box.x)}px,${Math.round(box.y)}px)`;
      taken.push({ ...box, index });
    }
    this.boxes = taken;
  }

  // Camera

  get view() {
    return this.relief.view;
  }

  limit() {
    const view = this.view;
    const { width, depth, whole } = this.relief;
    view.tilt = Math.min(Math.max(view.tilt, 12), 88);
    view.distance = Math.min(Math.max(view.distance, 250), whole * 1.3);
    view.x = Math.min(Math.max(view.x, -width / 2), width / 2);
    view.z = Math.min(Math.max(view.z, -depth / 2), depth / 2);
    view.azimuth = ((view.azimuth % 360) + 360) % 360;
  }

  turn(azimuth, tilt = 0) {
    this.view.azimuth += azimuth;
    this.view.tilt += tilt;
    this.changed();
  }

  zoom(factor) {
    this.view.distance *= factor;
    this.changed();
  }

  // Close to the ground the view follows it.
  pan(dx, dy) {
    const view = this.view;
    const scale = (2 * view.distance * Math.tan(16 * RAD)) / this.scene.clientHeight;
    const a = view.azimuth * RAD;
    const up = dy / Math.max(Math.sin(view.tilt * RAD), 0.35);
    view.x -= (dx * Math.cos(a) + up * Math.sin(a)) * scale;
    view.z += (dx * Math.sin(a) - up * Math.cos(a)) * scale;
    this.limit();
    const near = 1 - Math.min(view.distance / this.relief.whole, 1);
    view.y += (this.relief.height(view.x, view.z) - view.y) * near * 0.3;
    this.changed();
  }

  changed() {
    this.flight = null;
    this.free();
    this.limit();
    this.move();
  }

  go(target, time = 1100) {
    this.free();
    const from = { ...this.view };
    const turn = ((target.azimuth - from.azimuth + 540) % 360) - 180;
    if (calm()) {
      Object.assign(this.view, target);
      this.limit();
      return this.move();
    }
    this.flight = { from, target, turn, time, start: performance.now() };
    this.move();
  }

  fly(now) {
    const { from, target, turn, time, start } = this.flight;
    const t = Math.min(Math.max((now - start) / time, 0), 1);
    const e = t < 0.5 ? 4 * t ** 3 : 1 - (2 - 2 * t) ** 3 / 2;
    for (const key of ["x", "y", "z", "tilt"]) this.view[key] = from[key] + (target[key] - from[key]) * e;
    this.view.azimuth = from.azimuth + turn * e;
    this.view.distance = from.distance * (target.distance / from.distance) ** e;
    if (t === 1) {
      this.flight = null;
      this.limit();
    }
    this.move();
  }

  overview(azimuth) {
    this.press(null);
    const now = { ...this.view };
    const target = this.relief.overview(azimuth);
    Object.assign(this.view, now);
    this.go(target);
  }

  turnTo(azimuth, link) {
    if (!this.relief?.main) return;
    this.overview(azimuth);
    link.setAttribute("aria-current", "true");
  }

  // Once the model is turned freely, none of the four directions is the current one.
  free() {
    for (const link of directions) link.removeAttribute("aria-current");
  }

  press(index) {
    this.place = index;
    for (const button of $$("[data-place]", dialog)) {
      button.setAttribute("aria-pressed", String(Number(button.dataset.place) === index));
    }
  }

  async visit(index) {
    if (!this.relief) return;
    const { name, text, east, north, distance = 1200, azimuth = this.view.azimuth, tilt = 32 } = data.places[index];
    this.press(index);
    // On a narrow screen a little further away, so that the same width is in view.
    const narrow = Math.max(1, 0.9 / (this.scene.clientWidth / this.scene.clientHeight));
    this.go({ ...this.relief.place(east, north), azimuth, tilt, distance: distance * narrow }, 1800);
    this.tell(text ? `${name}: ${text}` : name);
    const at = this.labels[index].at;
    try {
      if (!(await this.relief.detail(at.x, at.z)) || !this.relief) return;
      data.places.forEach((place, i) => (this.labels[i].at = this.relief.place(place.east, place.north)));
      this.ask();
    } catch {
      // Without the close-up the coarser picture stays.
    }
  }

  // Words

  tell(text) {
    $("[data-now]").textContent = text;
  }

  describe() {
    if (this.place !== null || !this.relief) return;
    const names = ["Norden", "Nordwesten", "Westen", "Südwesten", "Süden", "Südosten", "Osten", "Nordosten"];
    this.tell(`Blick nach ${names[Math.round(this.view.azimuth / 45) % 8]}`);
  }

  tip(text) {
    const box = $("[data-tip]");
    box.textContent = text;
    box.hidden = false;
    clearTimeout(this.speech);
    this.speech = setTimeout(() => (box.hidden = true), 2500);
  }

  // Input. On the page one finger only turns the model, and swiping up or down still scrolls the page.
  // In the large view the model takes every gesture.

  get large() {
    return dialog.matches(":modal");
  }

  listen() {
    const on = (target, type, handler, options = {}) =>
      target.addEventListener(type, handler, { signal: this.stop.signal, ...options });
    const canvas = this.canvas;
    on(canvas, "pointerdown", (event) => {
      if (!this.relief) return;
      this.pointers.set(event.pointerId, [event.clientX, event.clientY]);
      canvas.setPointerCapture(event.pointerId);
      this.tap = this.pointers.size === 1 && [event.clientX, event.clientY];
    });
    // The names let every gesture through to the model. A tap that did not move still finds them.
    on(canvas, "pointerup", (event) => {
      if (!this.tap || Math.hypot(event.clientX - this.tap[0], event.clientY - this.tap[1]) > 6) return;
      const area = canvas.getBoundingClientRect();
      const [x, y] = [event.clientX - area.left, event.clientY - area.top];
      const hit = this.boxes?.find((b) => x > b.x - 6 && x < b.x + b.w + 6 && y > b.y - 6 && y < b.y + b.h + 14);
      if (hit) this.visit(hit.index);
    });
    on(canvas, "pointermove", (event) => {
      const last = this.pointers.get(event.pointerId);
      if (!last || !this.relief) return;
      const [x, y] = [event.clientX, event.clientY];
      const [dx, dy] = [x - last[0], y - last[1]];
      if (this.pointers.size === 2) {
        const other = [...this.pointers.entries()].find(([id]) => id !== event.pointerId)[1];
        const before = [last[0] - other[0], last[1] - other[1]];
        const after = [x - other[0], y - other[1]];
        this.zoom(Math.hypot(...before) / Math.max(Math.hypot(...after), 1));
        const twist = Math.atan2(after[1], after[0]) - Math.atan2(before[1], before[0]);
        this.turn(Math.atan2(Math.sin(twist), Math.cos(twist)) / RAD);
        this.pan(dx / 2, dy / 2);
        this.press(null);
      } else if (event.shiftKey || event.buttons === 2) {
        this.pan(dx, dy);
        this.press(null);
      } else {
        this.turn(-dx * 0.3, event.pointerType === "touch" && !this.large ? 0 : dy * 0.25);
      }
      this.pointers.set(event.pointerId, [x, y]);
    });
    for (const type of ["pointerup", "pointercancel", "lostpointercapture"]) {
      on(canvas, type, (event) => this.pointers.delete(event.pointerId));
    }
    // Two fingers belong to the model, not to the page.
    for (const type of ["touchstart", "touchmove"]) {
      on(canvas, type, (event) => event.touches.length > 1 && event.cancelable && event.preventDefault(), {
        passive: false,
      });
    }
    on(canvas, "contextmenu", (event) => event.preventDefault());
    on(canvas, "wheel", (event) => {
      if (!this.relief) return;
      if (!this.large && !event.ctrlKey && !event.metaKey) {
        return this.tip("Zum Vergrössern Ctrl halten oder die Grossansicht öffnen.");
      }
      event.preventDefault();
      const lines = event.deltaMode ? 30 : 1;
      this.zoom(Math.exp(Math.min(Math.max(event.deltaY * lines, -120), 120) * (event.ctrlKey ? 0.006 : 0.002)));
    }, { passive: false });
    on(canvas, "keydown", (event) => {
      if (!this.relief || event.ctrlKey || event.metaKey || event.altKey) return;
      if (event.key === "0" || event.key === "Home") this.overview();
      else if (/^(Arrow|[+=-]$)/.test(event.key)) {
        if (!this.keys.size) this.last = performance.now() - 40;
        this.keys.add(event.key);
        this.move();
      } else return;
      event.preventDefault();
    });
    on(window, "keyup", (event) => this.keys.delete(event.key));
    on(canvas, "blur", () => this.keys.clear());
    on(canvas, "webglcontextlost", () => this.relief && leave("Das Gerät hat das 3D-Modell beendet, wohl weil der Speicher knapp ist."));
  }

  // As long as a key is held.
  steer(now) {
    const time = Math.min((now - this.last) / 1000, 0.1);
    this.last = now;
    const held = (...keys) => keys.some((key) => this.keys.has(key));
    this.turn(
      (held("ArrowLeft") - held("ArrowRight")) * 70 * time, (held("ArrowUp") - held("ArrowDown")) * 40 * time,
    );
    this.zoom(Math.exp((held("-") - held("+", "=")) * 1.2 * time));
  }

  act(name) {
    if (!this.relief) return;
    const { azimuth, distance } = this.view;
    if (name === "left") this.go({ ...this.view, azimuth: azimuth + 45 }, 500);
    if (name === "right") this.go({ ...this.view, azimuth: azimuth - 45 }, 500);
    if (name === "in") this.go({ ...this.view, distance: Math.max(distance / 1.6, 250) }, 400);
    if (name === "out") this.go({ ...this.view, distance: distance * 1.6 }, 400);
    if (name === "north") this.go({ ...this.view, azimuth: 0 }, 600);
    if (name === "reset") this.overview(data.start ?? 0);
  }
}

// One dialog element: part of the page, or on top of it with the focus kept inside.
const resize = (large) => {
  const button = $('[data-do="size"]');
  dialog.close();
  if (large) dialog.showModal();
  else dialog.show();
  button.textContent = large ? "Verkleinern" : "Grossansicht";
  button.setAttribute("aria-pressed", String(large));
  button.focus();
  viewer?.size();
};

const leave = (reason = "") => {
  if (!viewer) return;
  viewer.close();
  viewer = null;
  for (const link of directions) {
    link.toggleAttribute("aria-current", $("img", still).src.endsWith(link.dataset.small));
    if (link.hasAttribute("aria-current")) link.setAttribute("aria-current", "true");
  }
  dialog.close();
  still.hidden = false;
  how.hidden = true;
  opener.hidden = false;
  say(reason);
};

const enter = async () => {
  say("");
  viewer = new Viewer();
  const mine = viewer;
  dialog.style.minHeight = `${stage.offsetHeight}px`;
  still.hidden = true;
  opener.hidden = true;
  how.hidden = false;
  dialog.show();
  $("canvas", dialog).focus({ preventScroll: true });
  try {
    await mine.open();
    $("canvas", dialog).focus({ preventScroll: true });
  } catch (error) {
    if (viewer !== mine) return;
    console.error(error);
    leave("Das 3D-Modell liess sich nicht laden. Die Bilder und Karten auf dieser Seite zeigen dasselbe.");
    $("[data-start]").focus();
  } finally {
    dialog.style.minHeight = "";
  }
};

$("[data-start]").addEventListener("click", enter);
dialog.addEventListener("click", (event) => {
  const button = event.target.closest("button");
  if (!button || !viewer) return;
  if (button.dataset.place) return viewer.visit(Number(button.dataset.place));
  if (button.dataset.do === "size") return resize(!viewer.large);
  if (button.dataset.do === "close") {
    leave();
    return $("[data-start]").focus();
  }
  viewer.act(button.dataset.do);
});
// Escape leads from the large view back to the page.
dialog.addEventListener("cancel", (event) => {
  event.preventDefault();
  resize(false);
});
window.addEventListener("pagehide", () => leave());

const canDraw = () => {
  try {
    return Boolean(document.createElement("canvas").getContext("webgl2"));
  } catch {
    return false;
  }
};

if (canDraw() && "HTMLDialogElement" in window && "createImageBitmap" in window) {
  opener.hidden = false;
  const thrifty = navigator.connection?.saveData || media("(prefers-reduced-data: reduce)");
  if (thrifty || calm()) {
    // The pictures are the answer for these visitors. The model stays possible, but steps back.
    $("[data-start]").classList.add("button", "quiet");
    say(thrifty ? "Ihr Gerät spart Daten. Die Bilder zeigen dasselbe." : "Die Bilder zeigen dasselbe ohne Bewegung.");
  }
}
