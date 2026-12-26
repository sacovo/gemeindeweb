// The model of the commune: reads the files of apps/view3d/pipeline and draws them with three.js.
// It knows nothing about the page. x runs east, z runs south, y is up, all in metres from the middle.

const RAD = Math.PI / 180;

export class Relief {
  constructor(THREE, canvas, { still = false } = {}) {
    this.T = THREE;
    this.renderer = new THREE.WebGLRenderer({ canvas, alpha: true, antialias: true, preserveDrawingBuffer: still });
    this.scene = new THREE.Scene();
    this.camera = new THREE.PerspectiveCamera(32, 1, 1, 1e5);
    // From the south-east, like the sun in the aerial images, so that both shade the same slopes.
    this.scene.add(new THREE.HemisphereLight(0xffffff, 0xa89a84, 1.9));
    const sun = new THREE.DirectionalLight(0xfff1d6, 1.9);
    sun.position.set(0.75, 1, 0.6);
    this.scene.add(sun);
    this.view = { x: 0, y: 0, z: 0, azimuth: 0, tilt: 38, distance: 1000 };
    this.details = [];
    this.disposed = false;
  }

  async load(base, file, { signal, progress = () => {} } = {}) {
    this.base = base;
    this.signal = signal;
    const plan = await (await this.get(file)).json();
    this.plan = plan;
    const [w, s, e, n] = plan.bbox;
    Object.assign(this, { width: e - w, depth: n - s, low: plan.low });
    this.bottom = -Math.max(Math.max(this.width, this.depth) * 0.012, (plan.high - plan.low) * 0.04);
    const parts = [plan.grid, plan.image, plan.buildings];
    const total = parts.reduce((sum, part) => sum + part.bytes, 0);
    let done = 0;
    const count = (part) => (value) => {
      done += part.bytes;
      progress(done / total);
      return value;
    };
    const [grid, image, buildings] = await Promise.all([
      this.grid(plan.grid, plan.bbox).then(count(plan.grid)),
      this.texture(plan.image).then(count(plan.image)),
      this.get(plan.buildings.file).then((answer) => answer.arrayBuffer()).then(count(plan.buildings)),
    ]);
    if (this.disposed) return;
    this.main = grid;
    this.buildingData = buildings;
    this.ground = this.surface(grid, image, plan.bbox);
    this.edge = this.sides();
    this.scene.add(this.ground, this.edge);
    this.build();
    this.overview(plan.start.azimuth ?? 0);
  }

  async get(file) {
    const answer = await fetch(this.base + file, { signal: this.signal });
    if (!answer.ok) throw new Error(`${file}: ${answer.status}`);
    return answer;
  }

  async texture(entry) {
    const bitmap = await createImageBitmap(await (await this.get(entry.file)).blob());
    if (this.disposed) return null;
    const texture = new this.T.Texture(bitmap);
    texture.flipY = false;
    texture.colorSpace = this.T.SRGBColorSpace;
    texture.anisotropy = Math.min(8, this.renderer.capabilities.getMaxAnisotropy());
    texture.needsUpdate = true;
    return texture;
  }

  // Terrain

  async grid({ file, rows, cols, res }, bbox) {
    const data = new Uint8Array(await (await this.get(file)).arrayBuffer());
    const n = rows * cols;
    const heights = new Float32Array(n);
    const inside = new Uint8Array(n);
    for (let i = 0, value = 0; i < n; i++) {
      value = (value + data[i] + (data[n + i] << 8)) & 0xffff;
      heights[i] = value / 10 - this.low;
      inside[i] = (data[2 * n + (i >> 3)] >> (i & 7)) & 1;
    }
    const [w, , , north] = this.plan.bbox;
    return {
      rows, cols, res, heights, inside,
      x: bbox[0] - w - this.width / 2, z: north - bbox[3] - this.depth / 2,
    };
  }

  // Height on the drawn triangles, so that nothing floats above them or sinks in.
  height(x, z, grid = null) {
    grid ??= this.details.find((d) => this.within(d.grid, x, z))?.grid ?? this.main;
    const { rows, cols, res, heights } = grid;
    const c = Math.min(Math.max((x - grid.x) / res, 0), cols - 1.001);
    const r = Math.min(Math.max((z - grid.z) / res, 0), rows - 1.001);
    const i = Math.floor(r) * cols + Math.floor(c);
    const u = c % 1;
    const v = r % 1;
    const [a, b, d, e] = [heights[i], heights[i + 1], heights[i + cols], heights[i + cols + 1]];
    return u + v < 1 ? a + u * (b - a) + v * (d - a) : e + (1 - u) * (d - e) + (1 - v) * (b - e);
  }

  within({ x, z, rows, cols, res }, px, pz) {
    return px >= x && pz >= z && px <= x + (cols - 1) * res && pz <= z + (rows - 1) * res;
  }

  surface(grid, map, bbox) {
    const { rows, cols, res, heights, inside } = grid;
    const number = new Int32Array(rows * cols).fill(-1);
    let count = 0;
    for (let i = 0; i < number.length; i++) if (inside[i]) number[i] = count++;
    const position = new Float32Array(count * 3);
    const uv = new Float32Array(count * 2);
    for (let i = 0; i < number.length; i++) {
      const k = number[i];
      if (k < 0) continue;
      const r = Math.floor(i / cols);
      const c = i % cols;
      position.set([grid.x + c * res, heights[i], grid.z + r * res], k * 3);
      uv.set([c / (cols - 1), r / (rows - 1)], k * 2);
    }
    const { BufferAttribute, BufferGeometry, Mesh, MeshLambertMaterial } = this.T;
    const geometry = new BufferGeometry();
    geometry.setAttribute("position", new BufferAttribute(position, 3));
    geometry.setAttribute("uv", new BufferAttribute(uv, 2));
    grid.number = number;
    geometry.setIndex(this.faces(grid));
    geometry.computeVertexNormals();
    const material = new MeshLambertMaterial({ map, alphaMap: this.cutout(bbox), alphaTest: 0.5 });
    return new Mesh(geometry, material);
  }

  // Squares that a close-up covers are left out.
  faces({ rows, cols, res, x, z, number }, holes = []) {
    const index = [];
    for (let r = 0; r < rows - 1; r++) {
      for (let c = 0; c < cols - 1; c++) {
        const i = r * cols + c;
        const [a, b, d, e] = [number[i], number[i + 1], number[i + cols], number[i + cols + 1]];
        if (a < 0 || b < 0 || d < 0 || e < 0) continue;
        if (holes.some((hole) => this.within(hole, x + (c + 0.5) * res, z + (r + 0.5) * res))) continue;
        index.push(a, d, b, b, d, e);
      }
    }
    return new this.T.BufferAttribute(new Uint32Array(index), 1);
  }

  // The border as a mask: sharper than the squares of the terrain.
  cutout([w, s, e, n]) {
    const scale = 2048 / Math.max(e - w, n - s);
    const canvas = document.createElement("canvas");
    canvas.width = Math.round((e - w) * scale);
    canvas.height = Math.round((n - s) * scale);
    const pen = canvas.getContext("2d");
    pen.fillStyle = "#fff";
    pen.beginPath();
    const [west, south] = this.plan.bbox;
    for (const ring of this.plan.outline) {
      for (let i = 0; i < ring.length; i += 2) {
        pen.lineTo((ring[i] + west - w) * scale, (n - ring[i + 1] - south) * scale);
      }
      pen.closePath();
    }
    pen.fill("evenodd");
    const texture = new this.T.CanvasTexture(canvas);
    texture.flipY = false;
    return texture;
  }

  // The cut through the ground along the border.
  sides() {
    const { BufferAttribute, BufferGeometry, Color, DoubleSide, Mesh, MeshLambertMaterial } = this.T;
    const bottom = this.bottom;
    const position = [];
    const color = [];
    const index = [];
    const top = new Color(0xb5a892);
    const deep = new Color(0x6b6255);
    for (const ring of this.plan.outline) {
      const first = position.length / 3;
      for (let i = 0; i < ring.length - 2; i += 2) {
        const [ax, an, bx, bn] = ring.slice(i, i + 4);
        const steps = Math.max(1, Math.ceil(Math.hypot(bx - ax, bn - an) / (this.details[0]?.grid ?? this.main).res));
        for (let k = 0; k < steps; k++) {
          const x = ax + ((bx - ax) * k) / steps - this.width / 2;
          const z = this.depth / 2 - (an + ((bn - an) * k) / steps);
          position.push(x, this.height(x, z), z, x, bottom, z);
          color.push(top.r, top.g, top.b, deep.r, deep.g, deep.b);
        }
      }
      const count = position.length / 3 - first;
      for (let i = 0; i < count; i += 2) {
        const next = first + ((i + 2) % count);
        index.push(first + i, first + i + 1, next, next, first + i + 1, next + 1);
      }
    }
    const geometry = new BufferGeometry();
    geometry.setAttribute("position", new BufferAttribute(new Float32Array(position), 3));
    geometry.setAttribute("color", new BufferAttribute(new Float32Array(color), 3));
    geometry.setIndex(index);
    geometry.computeVertexNormals();
    return new Mesh(geometry, new MeshLambertMaterial({ vertexColors: true, side: DoubleSide }));
  }

  // Buildings: the file holds roofs, the walls are let down from their edges.
  build() {
    const { BufferAttribute, BufferGeometry, DoubleSide, Mesh, MeshLambertMaterial } = this.T;
    for (const mesh of this.houses ?? []) this.remove(mesh);
    const [count, points, triangles] = new Uint32Array(this.buildingData, 0, 3);
    let at = 12;
    const take = (Type, n) => {
      const part = new Type(this.buildingData, at, n);
      at += part.byteLength;
      return part;
    };
    const [east, north] = [take(Int32Array, count), take(Int32Array, count)];
    const [sizes, faces] = [take(Uint16Array, count), take(Uint16Array, count)];
    const [px, pn, ph] = [take(Uint16Array, points), take(Uint16Array, points), take(Uint16Array, points)];
    const [fa, fb, fc] = [take(Uint16Array, triangles), take(Uint16Array, triangles), take(Uint16Array, triangles)];
    const roof = new Float32Array(points * 3);
    const roofIndex = new Uint32Array(triangles * 3);
    const wall = [];
    const wallIndex = [];
    for (let b = 0, p = 0, f = 0; b < count; b++) {
      let [x0, x1, n0, n1] = [Infinity, -Infinity, Infinity, -Infinity];
      for (let i = p; i < p + sizes[b]; i++) {
        x0 = Math.min(x0, px[i]);
        x1 = Math.max(x1, px[i]);
        n0 = Math.min(n0, pn[i]);
        n1 = Math.max(n1, pn[i]);
      }
      const ox = east[b] - this.width / 2;
      const oz = this.depth / 2 - north[b];
      const ground = this.height(ox + (x0 + x1) / 4, oz - (n0 + n1) / 4);
      for (let i = p; i < p + sizes[b]; i++) {
        roof.set([ox + px[i] / 2, ground + ph[i] / 2, oz - pn[i] / 2], i * 3);
      }
      const edges = new Set();
      for (let i = f; i < f + faces[b]; i++) {
        const [a, c, d] = [fa[i], fb[i], fc[i]];
        roofIndex.set([p + a, p + c, p + d], i * 3);
        edges.add(a * 65536 + c).add(c * 65536 + d).add(d * 65536 + a);
      }
      const foot = new Map();
      const corner = (i) => {
        if (!foot.has(i)) {
          foot.set(i, wall.length / 3);
          const [x, y, z] = roof.subarray((p + i) * 3, (p + i) * 3 + 3);
          wall.push(x, y, z, x, ground - 4, z);
        }
        return foot.get(i);
      };
      for (const edge of edges) {
        const a = Math.floor(edge / 65536);
        const c = edge % 65536;
        if (edges.has(c * 65536 + a)) continue;
        const [i, j] = [corner(a), corner(c)];
        wallIndex.push(i, i + 1, j, j, i + 1, j + 1);
      }
      p += sizes[b];
      f += faces[b];
    }
    const make = (position, index, color) => {
      const geometry = new BufferGeometry();
      geometry.setAttribute("position", new BufferAttribute(position, 3));
      geometry.setIndex(new BufferAttribute(index, 1));
      return new Mesh(geometry, new MeshLambertMaterial({ color, flatShading: true, side: DoubleSide }));
    };
    this.houses = [
      make(roof, roofIndex, 0xb39682),
      make(new Float32Array(wall), new Uint32Array(wallIndex), 0xe9e1d4),
    ];
    this.scene.add(...this.houses);
  }

  // The finer image and terrain around a place, if there is one that is not here yet.
  async detail(x, z) {
    const [w, , , n] = this.plan.bbox;
    const entry = this.plan.details.find(({ bbox, used }) => {
      const [left, top] = [bbox[0] - w - this.width / 2, n - bbox[3] - this.depth / 2];
      return !used && x >= left && z >= top && x <= left + bbox[2] - bbox[0] && z <= top + bbox[3] - bbox[1];
    });
    if (!entry) return false;
    entry.used = true;
    try {
      const [grid, map] = await Promise.all([this.grid(entry.grid, entry.bbox), this.texture(entry.image)]);
      if (this.disposed) return false;
      const mesh = this.surface(grid, map, entry.bbox);
      this.details.push({ grid, mesh });
      this.ground.geometry.setIndex(this.faces(this.main, this.details.map((d) => d.grid)));
      this.remove(this.edge);
      this.edge = this.sides();
      this.scene.add(mesh, this.edge);
      this.build();
      return true;
    } catch (error) {
      entry.used = false;
      throw error;
    }
  }

  // Camera

  place(east, north) {
    const [w, , , n] = this.plan.bbox;
    const x = east - w - this.width / 2;
    const z = n - north - this.depth / 2;
    return { x, y: this.height(x, z), z };
  }

  resize(width, height, ratio) {
    this.renderer.setPixelRatio(ratio);
    this.renderer.setSize(width, height, false);
    this.camera.aspect = width / height;
    this.camera.updateProjectionMatrix();
  }

  aim() {
    const { x, y, z, azimuth, tilt, distance } = this.view;
    const [a, t] = [azimuth * RAD, tilt * RAD];
    const position = this.camera.position;
    position.set(
      x + distance * Math.sin(a) * Math.cos(t), y + distance * Math.sin(t), z + distance * Math.cos(a) * Math.cos(t),
    );
    // Never into the mountain.
    if (this.within(this.main, position.x, position.z)) {
      position.y = Math.max(position.y, this.height(position.x, position.z) + distance * 0.05);
    }
    this.camera.near = Math.max(1, distance * 0.02);
    this.camera.far = distance + 2.5 * Math.max(this.width, this.depth);
    this.camera.lookAt(x, y, z);
    this.camera.updateProjectionMatrix();
    this.camera.updateMatrixWorld();
  }

  // The whole commune, as large as the frame allows.
  overview(azimuth = this.view.azimuth, tilt = this.plan.start.tilt ?? 36) {
    const points = [];
    for (const ring of this.plan.outline) {
      const step = Math.max(2, 2 * Math.floor(ring.length / 240));
      for (let i = 0; i < ring.length; i += step) {
        const [x, z] = [ring[i] - this.width / 2, this.depth / 2 - ring[i + 1]];
        points.push(new this.T.Vector3(x, this.height(x, z, this.main), z), new this.T.Vector3(x, this.bottom, z));
      }
    }
    const middle = (this.plan.high - this.low) / 3;
    Object.assign(this.view, { x: 0, y: middle, z: 0, azimuth, tilt, distance: 2.4 * Math.max(this.width, this.depth) });
    const flat = new this.T.Vector3();
    for (let round = 0; round < 8; round++) {
      this.aim();
      let [left, right, low, high] = [1, -1, 1, -1];
      for (const point of points) {
        flat.copy(point).project(this.camera);
        [left, right] = [Math.min(left, flat.x), Math.max(right, flat.x)];
        [low, high] = [Math.min(low, flat.y), Math.max(high, flat.y)];
      }
      const half = this.view.distance * Math.tan((this.camera.fov / 2) * RAD);
      const side = ((left + right) / 2) * half * this.camera.aspect;
      const up = ((low + high) / 2) * half;
      const a = azimuth * RAD;
      this.view.x += side * Math.cos(a) - (up / Math.sin(tilt * RAD)) * Math.sin(a);
      this.view.z += -side * Math.sin(a) - (up / Math.sin(tilt * RAD)) * Math.cos(a);
      this.view.distance *= Math.max((right - left) / 1.9, (high - low) / 1.84);
    }
    this.whole = this.view.distance;
    this.aim();
    return { ...this.view };
  }

  // Where a point of the model is on the canvas, from 0 to 1, or null behind the camera.
  project({ x, y, z }) {
    const point = new this.T.Vector3(x, y, z).project(this.camera);
    return point.z < 1 ? { x: (point.x + 1) / 2, y: (1 - point.y) / 2 } : null;
  }

  // Is a mountain in between?
  hidden({ x, y, z }) {
    const eye = this.camera.position;
    for (let i = 1; i < 40; i++) {
      const t = i / 40;
      const [px, pz] = [eye.x + (x - eye.x) * t, eye.z + (z - eye.z) * t];
      if (!this.within(this.main, px, pz)) continue;
      const column = Math.round((px - this.main.x) / this.main.res);
      const row = Math.round((pz - this.main.z) / this.main.res);
      if (!this.main.inside[row * this.main.cols + column]) continue;
      if (this.height(px, pz, this.main) > eye.y + (y - eye.y) * t + 5) return true;
    }
    return false;
  }

  draw() {
    this.aim();
    this.renderer.render(this.scene, this.camera);
  }

  remove(mesh) {
    this.scene.remove(mesh);
    mesh.geometry.dispose();
    for (const map of [mesh.material.map, mesh.material.alphaMap]) {
      map?.dispose();
      map?.image?.close?.();
    }
    mesh.material.dispose();
  }

  dispose() {
    this.disposed = true;
    for (const mesh of this.scene.children.filter((child) => child.isMesh)) this.remove(mesh);
    this.renderer.dispose();
    this.renderer.forceContextLoss();
    this.main = this.buildingData = this.houses = null;
    this.details = [];
  }
}
