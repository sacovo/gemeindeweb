// The commune as a place instead of a model: sky, sun, shadows, snow, a sea of clouds and lit windows around the
// terrain of view3d-scene.js. Knows nothing about the page. Colours are linear, heights are metres.

const RAD = Math.PI / 180;

// Where the sun stands, good to about half a degree (Astronomical Almanac, low precision formula).
export function sun(date, latitude, longitude) {
  const d = date.getTime() / 864e5 - 10957.5;
  const g = (357.529 + 0.98560028 * d) * RAD;
  const l = (280.459 + 0.98564736 * d + 1.915 * Math.sin(g) + 0.02 * Math.sin(2 * g)) * RAD;
  const e = 23.439 * RAD;
  const declination = Math.asin(Math.sin(e) * Math.sin(l));
  const ascension = Math.atan2(Math.cos(e) * Math.sin(l), Math.cos(l));
  const hour = (280.46062 + 360.98564737 * d + longitude) * RAD - ascension;
  const phi = latitude * RAD;
  const height = Math.asin(
    Math.sin(phi) * Math.sin(declination) + Math.cos(phi) * Math.cos(declination) * Math.cos(hour),
  );
  const azimuth = Math.atan2(-Math.sin(hour), Math.tan(declination) * Math.cos(phi) - Math.sin(phi) * Math.cos(hour));
  return { height: height / RAD, azimuth: azimuth / RAD };
}

// Rough snow line of the northern Alps in the middle of each month. A picture of the season, not a measurement.
const SNOW = [950, 950, 1250, 1750, 2300, 2900, 3250, 3350, 3000, 2450, 1650, 1100];
export function snowLine(date) {
  const month = date.getUTCMonth() + (date.getUTCDate() - 15) / 30;
  const from = Math.floor(month);
  return SNOW[(from + 12) % 12] + (SNOW[(from + 13) % 12] - SNOW[(from + 12) % 12]) * (month - from);
}

// Light by height of the sun: zenith, horizon, glow around the sun, sunlight and its strength, light from the sky.
const LIGHT = [
  { at: -14, top: 0x0b1a38, low: 0x2b4470, glow: 0x000000, sun: 0xbccdf2, power: 1.25, air: 0x7088bd, fill: 0.62, night: 1 },
  { at: -7, top: 0x14294f, low: 0x5b6490, glow: 0x3a1c18, sun: 0xbccdf2, power: 0.6, air: 0x8794c4, fill: 0.95, night: 0.9 },
  { at: -2, top: 0x23457c, low: 0xd99a86, glow: 0xb04a20, sun: 0xff8a50, power: 0, air: 0xa9a4c8, fill: 1.4, night: 0.55 },
  { at: 2, top: 0x2a5490, low: 0xefb58a, glow: 0xd0682a, sun: 0xff9050, power: 2.9, air: 0xa8b0d8, fill: 1.35, night: 0.2 },
  { at: 9, top: 0x2960a2, low: 0xe9cfae, glow: 0x9a6430, sun: 0xffc690, power: 3.5, air: 0xb4c6ea, fill: 1.3, night: 0 },
  { at: 22, top: 0x2563ab, low: 0xb9d3e8, glow: 0x4a3c28, sun: 0xffeccf, power: 3.6, air: 0xc4d8f4, fill: 1.2, night: 0 },
  { at: 60, top: 0x1f5da8, low: 0xbcd6ea, glow: 0x302c24, sun: 0xffffff, power: 3.6, air: 0xcfe0f6, fill: 1.25, night: 0 },
];

const NOISE = `
float hash(vec2 p){p=fract(p*vec2(.1031,.1030));p+=dot(p,p.yx+33.33);return fract((p.x+p.y)*p.x);}
float noise(vec2 p){vec2 i=floor(p),f=fract(p);f=f*f*(3.-2.*f);
  return mix(mix(hash(i),hash(i+vec2(1,0)),f.x),mix(hash(i+vec2(0,1)),hash(i+vec2(1,1)),f.x),f.y);}
float fbm(vec2 p){float v=0.,a=.5;for(int i=0;i<5;i++){v+=a*noise(p);p=mat2(1.6,1.2,-1.2,1.6)*p;a*=.5;}return v;}`;

const SKY = `
uniform vec3 uTop,uLow,uGlow,uSun,uCloud;uniform float uNight,uSnow,uSea,uBase;uniform vec2 uSize;uniform sampler2D uInside;
vec3 air(vec3 d){
  float up=max(d.y,0.);
  vec3 c=mix(uLow,uTop,1.-exp(-up*3.6));
  float near=max(dot(d,uSun),0.);
  c+=uGlow*(pow(near,5.)*.55*exp(-up*4.)+pow(near,40.)*.7);
  return c;}
float inside(vec2 p){return texture2D(uInside,vec2(p.x/uSize.x+.5,p.y/uSize.y+.5)).r;}`;

// Air between the eye and a point, and the cloud that laps at the border below its surface.
const HAZE = `
vec3 haze(vec3 c,vec3 p){
  vec3 way=p-cameraPosition;float far=length(way);vec3 d=way/far;
  float shore=smoothstep(.92,.5,inside(p.xz));
  float sunk=smoothstep(uSea+90.,uSea-160.,p.y);
  c=mix(c,uCloud,shore*sunk);
  float thick=1.-exp(-pow(far/21000.,1.35));
  return mix(c,air(normalize(vec3(d.x,max(d.y,.015),d.z))),thick*.92);}`;

export const makeValley = (THREE, Relief) =>
  class Valley extends Relief {
    constructor(canvas, { shadow = 4096 } = {}) {
      super(THREE, canvas);
      const { scene, renderer } = this;
      for (const old of [...scene.children]) scene.remove(old);
      renderer.shadowMap.enabled = true;
      renderer.shadowMap.autoUpdate = false;
      this.uniforms = {
        uTop: { value: new THREE.Color() }, uLow: { value: new THREE.Color() }, uGlow: { value: new THREE.Color() },
        uCloud: { value: new THREE.Color() }, uShade: { value: new THREE.Color() }, uSun: { value: new THREE.Vector3(0, 1, 0) },
        uNight: { value: 0 }, uSnow: { value: 0 }, uSea: { value: 0 }, uBase: { value: 0 }, uTime: { value: 0 },
        uSize: { value: new THREE.Vector3(1, 1, 0) }, uInside: { value: null }, uPixel: { value: 1 },
      };
      this.lamp = new THREE.DirectionalLight(0xffffff, 1);
      this.lamp.castShadow = true;
      this.lamp.shadow.mapSize.set(shadow, shadow);
      this.lamp.shadow.normalBias = 26;
      this.lamp.shadow.bias = -0.0004;
      this.fill = new THREE.HemisphereLight(0xffffff, 0x34384a, 1);
      scene.add(this.lamp, this.lamp.target, this.fill);
      this.eye = new THREE.Vector3();
      this.look = new THREE.Vector3();
    }

    async open(base, file, options) {
      await this.load(base, file, options);
      if (this.disposed) return;
      const u = this.uniforms;
      u.uBase.value = this.low;
      u.uSize.value = { x: this.width * 1.2, y: this.depth * 1.2 };
      u.uInside.value = this.shore();
      const reach = Math.hypot(this.width, this.depth) / 2;
      Object.assign(this.lamp.shadow.camera, { left: -reach, right: reach, top: reach, bottom: -reach, near: 100, far: 60000 });
      this.scene.add(this.sky(), this.sea(), this.windows());
    }

    level(clouds) {
      this.uniforms.uSea.value = clouds - this.low;
    }

    // The outline once more, blurred: 1 inside the commune, 0 outside.
    shore() {
      const side = 512;
      const canvas = document.createElement("canvas");
      canvas.width = canvas.height = side;
      const pen = canvas.getContext("2d");
      pen.fillRect(0, 0, side, side);
      pen.filter = "blur(7px)";
      pen.fillStyle = "#fff";
      pen.beginPath();
      for (const ring of this.plan.outline) {
        for (let i = 0; i < ring.length; i += 2) {
          pen.lineTo(
            ((ring[i] / this.width - 0.5) / 1.2 + 0.5) * side, ((0.5 - ring[i + 1] / this.depth) / 1.2 + 0.5) * side,
          );
        }
        pen.closePath();
      }
      pen.fill("evenodd");
      const texture = new THREE.CanvasTexture(canvas);
      texture.flipY = false;
      return texture;
    }

    // Everything the parent builds gets the same air; the ground also gets snow.
    dress(material, colour = "", key = "plain") {
      material.onBeforeCompile = (shader) => {
        Object.assign(shader.uniforms, this.uniforms);
        shader.vertexShader = shader.vertexShader
          .replace("#include <common>", "#include <common>\nvarying vec3 vPlace;varying vec3 vUpward;")
          .replace("#include <begin_vertex>", "#include <begin_vertex>\nvPlace=position;vUpward=normal;");
        shader.fragmentShader = shader.fragmentShader
          .replace("#include <common>", `#include <common>\nvarying vec3 vPlace;varying vec3 vUpward;${NOISE}${SKY}${HAZE}`)
          .replace("#include <map_fragment>", `#include <map_fragment>\n${colour}`)
          .replace("#include <opaque_fragment>", "outgoingLight=haze(outgoingLight,vPlace);\n#include <opaque_fragment>");
      };
      material.customProgramCacheKey = () => key;
      return material;
    }

    surface(grid, map, bbox) {
      const mesh = super.surface(grid, map, bbox);
      mesh.castShadow = mesh.receiveShadow = true;
      this.dress(mesh.material, `
        float grain=fbm(vPlace.xz/420.)-.5;float fine=noise(vPlace.xz/23.)-.5;
        float light=dot(diffuseColor.rgb,vec3(.3,.6,.1));
        float over=vPlace.y+uBase-uSnow+grain*520.+fine*90.;
        float flatness=normalize(vUpward).y;
        float lies=smoothstep(-120.,260.,over)*smoothstep(.42,.74,flatness+fine*.16+clamp(over/9000.,0.,.16));
        float wood=smoothstep(.085,.03,light)*smoothstep(2150.,1650.,vPlace.y+uBase);
        lies*=1.-wood*.62;
        diffuseColor.rgb=pow(diffuseColor.rgb,vec3(.9))*1.12;
        diffuseColor.rgb=mix(diffuseColor.rgb,vec3(.80,.86,.95)*(.84+.42*sqrt(light)),lies*.94);`, "ground");
      return mesh;
    }

    sides() {
      const mesh = super.sides();
      mesh.material.vertexColors = false;
      // Seen from outside only. The triangles of the outline face inwards.
      mesh.material.side = THREE.BackSide;
      this.dress(mesh.material, `
        float rock=fbm(vec2(vPlace.x+vPlace.z,vPlace.y*.4)/160.);
        diffuseColor.rgb=mix(vec3(.20,.20,.21),vec3(.42,.41,.40),rock);
        diffuseColor.rgb=mix(diffuseColor.rgb,vec3(.78,.84,.93),smoothstep(.3,.55,rock)*smoothstep(-200.,300.,vPlace.y+uBase-uSnow));`, "cut");
      return mesh;
    }

    build() {
      super.build();
      const [roofs, walls] = this.houses;
      roofs.castShadow = walls.castShadow = true;
      this.dress(roofs.material, `
        float white=smoothstep(-150.,150.,vPlace.y+uBase-uSnow+(noise(vPlace.xz/9.)-.5)*160.);
        diffuseColor.rgb=mix(diffuseColor.rgb*.62,vec3(.82,.87,.95),white*.85);`, "roof");
      walls.material.emissive.set(0xffffff);
      this.dress(walls.material, "", "wall");
      const plain = walls.material.onBeforeCompile;
      walls.material.onBeforeCompile = (shader) => {
        plain(shader);
        shader.fragmentShader = shader.fragmentShader.replace("#include <emissivemap_fragment>", `
          vec2 along=vec2(vPlace.x+vPlace.z,vPlace.y)/vec2(3.2,2.8);
          vec2 pane=abs(fract(along)-.5);
          float lit=step(.52,hash(floor(along)+floor(vPlace.xz/14.)));
          float frame=smoothstep(.3,.24,pane.x)*smoothstep(.32,.26,pane.y);
          totalEmissiveRadiance=vec3(1.,.47,.13)*lit*frame*uNight*1.1;`);
      };
    }

    sky() {
      const mesh = new THREE.Mesh(new THREE.PlaneGeometry(2, 2), new THREE.ShaderMaterial({
        uniforms: this.uniforms, depthTest: false, depthWrite: false,
        vertexShader: `varying vec3 vWay;void main(){
          vec4 far=inverse(projectionMatrix)*vec4(position.xy,1.,1.);
          vWay=(inverse(viewMatrix)*vec4(far.xyz/far.w,0.)).xyz;gl_Position=vec4(position.xy,1.,1.);}`,
        fragmentShader: `varying vec3 vWay;${NOISE}${SKY}
          void main(){vec3 d=normalize(vWay);vec3 c=air(d);
            c+=pow(max(dot(d,uSun),0.),5200.)*vec3(1.,.86,.66)*(1.-uNight)*1.6;
            vec2 p=d.xz/(d.y+.35)*190.;vec2 cell=floor(p);float r=hash(cell);
            vec2 at=vec2(hash(cell+7.),hash(cell+13.))*.6+.2;
            float star=step(.965,r)*smoothstep(.13,.0,length(fract(p)-at))*(.35+.65*hash(cell+3.));
            c+=star*smoothstep(.45,1.,uNight)*smoothstep(.02,.3,d.y)*vec3(.85,.92,1.);
            c+=(hash(gl_FragCoord.xy)-.5)/300.;
            gl_FragColor=vec4(c,1.);
            #include <colorspace_fragment>
          }`,
      }));
      mesh.frustumCulled = false;
      mesh.renderOrder = -1;
      return mesh;
    }

    // The sea of clouds outside the commune. It hides that the data ends there.
    sea() {
      const geometry = new THREE.PlaneGeometry(110000, 110000, 220, 220);
      geometry.rotateX(-Math.PI / 2);
      const mesh = new THREE.Mesh(geometry, new THREE.ShaderMaterial({
        uniforms: this.uniforms, transparent: true, depthWrite: false, side: THREE.DoubleSide,
        vertexShader: `uniform float uSea,uTime;varying vec3 vPlace;${NOISE}
          void main(){vec3 p=position;p.y=uSea+(fbm(p.xz/5200.+uTime*.01)-.5)*420.;vPlace=p;
            gl_Position=projectionMatrix*viewMatrix*vec4(p,1.);}`,
        fragmentShader: `uniform vec3 uShade;uniform float uTime;varying vec3 vPlace;${NOISE}${SKY}
          float puff(vec2 p){return fbm(p/2600.+uTime*.01)+.35*fbm(p/620.-uTime*.02);}
          void main(){
            vec2 p=vPlace.xz;float h=puff(p);vec2 toward=normalize(uSun.xz+1e-4)*330.;
            float lit=clamp(.5+(h-puff(p+toward))*1.9+(h-.65)*.9,0.,1.);
            vec3 c=mix(uShade,uCloud,lit);
            vec3 way=vPlace-cameraPosition;float far=length(way);vec3 d=way/far;
            c=mix(c,air(normalize(vec3(d.x,.015,d.z))),1.-exp(-pow(far/26000.,1.6)));
            float open=1.-smoothstep(.12,.62,inside(p)+(h-.65)*.35);
            gl_FragColor=vec4(c,open);
            #include <colorspace_fragment>
          }`,
      }));
      mesh.frustumCulled = false;
      return mesh;
    }

    // One warm light per house, so that the village can be found from far away at night.
    windows() {
      const count = new Uint32Array(this.buildingData, 0, 1)[0];
      const east = new Int32Array(this.buildingData, 12, count);
      const north = new Int32Array(this.buildingData, 12 + 4 * count, count);
      const position = new Float32Array(count * 3);
      for (let i = 0; i < count; i++) {
        const [x, z] = [east[i] - this.width / 2 + 5, this.depth / 2 - north[i] - 5];
        position.set([x, this.height(x, z) + 6, z], i * 3);
      }
      const geometry = new THREE.BufferGeometry();
      geometry.setAttribute("position", new THREE.BufferAttribute(position, 3));
      const points = new THREE.Points(geometry, new THREE.ShaderMaterial({
        uniforms: this.uniforms, transparent: true, depthWrite: false, blending: THREE.AdditiveBlending,
        vertexShader: `uniform float uPixel,uNight;varying float vPower;${NOISE}
          void main(){vec4 p=viewMatrix*vec4(position,1.);float far=-p.z;
            vPower=uNight*step(.3,hash(position.xz))*(.35+.65*hash(position.zx))*smoothstep(250.,2600.,far);
            gl_PointSize=uPixel*clamp(15000./far,2.6,17.);p.xyz*=1.-min(.02,14./far);gl_Position=projectionMatrix*p;}`,
        fragmentShader: `varying float vPower;void main(){float r=length(gl_PointCoord-.5)*2.;
            float a=pow(max(1.-r,0.),2.6);gl_FragColor=vec4(vec3(1.,.5,.16)*a*vPower*1.25,1.);
            #include <colorspace_fragment>
          }`,
      }));
      points.frustumCulled = false;
      return points;
    }

    // Light for a moment in time
    shine(date, latitude, longitude) {
      const { height, azimuth } = sun(date, latitude, longitude);
      const k = Math.max(1, LIGHT.findIndex((step) => step.at >= height));
      const [a, b] = height >= LIGHT.at(-1).at ? [LIGHT.at(-1), LIGHT.at(-1)] : [LIGHT[k - 1], LIGHT[k]];
      const t = a === b ? 0 : Math.min(Math.max((height - a.at) / (b.at - a.at), 0), 1);
      const blend = (name) => new THREE.Color(a[name]).lerp(new THREE.Color(b[name]), t);
      const level = (name) => a[name] + (b[name] - a[name]) * t;
      const direction = (up, round) => new THREE.Vector3(
        Math.sin(round * RAD) * Math.cos(up * RAD), Math.sin(up * RAD), -Math.cos(round * RAD) * Math.cos(up * RAD),
      );
      const u = this.uniforms;
      const day = direction(height, azimuth);
      u.uTop.value.copy(blend("top"));
      u.uLow.value.copy(blend("low"));
      u.uGlow.value.copy(blend("glow"));
      u.uSun.value.copy(day);
      u.uNight.value = level("night");
      u.uSnow.value = snowLine(date);
      // At night a moon from the south-west: always there, so that the valley stays visible.
      const from = height > -2 ? direction(Math.max(height, 1), azimuth) : direction(38, 232);
      this.lamp.position.copy(from).multiplyScalar(30000);
      this.lamp.color.copy(blend("sun"));
      this.lamp.intensity = level("power");
      this.fill.color.copy(blend("air"));
      this.fill.intensity = level("fill");
      const cloud = blend("sun").multiplyScalar(0.12 * level("power")).add(blend("low").multiplyScalar(0.55));
      u.uCloud.value.copy(cloud);
      u.uShade.value.copy(blend("top").multiplyScalar(0.5).add(blend("low").multiplyScalar(0.32)));
      this.renderer.shadowMap.needsUpdate = true;
    }

    // LV95 coordinates to the model
    at([east, north, height]) {
      const [w, , , n] = this.plan.bbox;
      return new THREE.Vector3(east - w - this.width / 2, height - this.low, n - north - this.depth / 2);
    }

    aim() {
      if (!this.eye) return super.aim();
      const { camera, eye, look } = this;
      camera.position.copy(eye);
      if (this.main && this.within(this.main, eye.x, eye.z)) {
        camera.position.y = Math.max(eye.y, this.height(eye.x, eye.z) + 70);
      }
      camera.near = 15;
      camera.far = 120000;
      camera.lookAt(look.x, look.y, look.z);
      camera.updateProjectionMatrix();
      camera.updateMatrixWorld();
    }

    resize(width, height, ratio) {
      super.resize(width, height, ratio);
      this.uniforms.uPixel.value = ratio;
    }
  };
