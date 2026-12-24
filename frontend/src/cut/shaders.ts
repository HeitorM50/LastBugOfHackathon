export const VERTEX = `#version 300 es
in vec2 at;
void main() { gl_Position = vec4(at, 0.0, 1.0); }`;

/**
 * One rectangle, painted by distance to the cut:
 *   front   the wall with the letters standing on it, lit from the cut
 *   inside  the thickness of the wall. The letters go all the way through, so
 *           they show up here as stripes running to the vanishing point
 *   paper   left transparent, because the text there is real HTML
 */
export const FRAGMENT = `#version 300 es
precision highp float;

uniform vec2 uSize;      // canvas, in CSS pixels
uniform float uScale;    // device pixels per CSS pixel
uniform float uPad;      // canvas above the stage
uniform float uStage;    // stage height
uniform vec2 uOpen;      // opening of each half, up and down
uniform float uRest;     // opening at rest
uniform float uHalf;     // height each half was drawn for
uniform vec2 uPaper;     // half the paper left in view, up and down
uniform float uLight;    // where the light is, left to right
uniform vec3 uShift;     // up, down, and the loose slice, in pixels
uniform float uSlice;    // how much of the lower half is loose, 0 to 1
uniform float uHatch;
uniform float uFlash;
uniform vec3 uPlate;
uniform vec3 uInk;
uniform vec3 uDeep;
uniform sampler2D uWord;
uniform sampler2D uEdge; // distance to the outline, positive inside

out vec4 color;

// Narrow letters get a narrow bevel, or there would be no face left.
float bevel() { return clamp(uSize.x / 205.0, 2.4, 7.0); }

float hash(vec2 p) {
  vec3 q = fract(vec3(p.xyx) * 0.1031);
  q += dot(q, q.yzx + 33.33);
  return fract((q.x + q.y) * q.z);
}

// exp() of a very negative number breaks on some drivers.
float fall(float x) { return exp(-min(x, 30.0)); }
float bell(float x) { return fall(x * x); }

float middle() { return uStage * 0.5; }

// Where a point of the wall is in the drawing of the word.
vec2 place(vec2 p, bool up) {
  float half_ = up ? middle() - uOpen.x : middle() - uOpen.y;
  float v = up ? p.y / half_ : (p.y - middle() - uOpen.y) / half_;
  float shift = up ? uShift.x : (v < uSlice ? uShift.z : uShift.y);
  return vec2((p.x - shift) / uSize.x, up ? v * 0.5 : 0.5 + v * 0.5);
}

float edge(vec2 p, bool up) {
  vec2 at = place(p, up);
  if (at.y < 0.0 || at.y > 1.0) return -40.0;
  // Don't read the other half.
  at.y = up ? min(at.y, 0.498) : max(at.y, 0.502);
  return texture(uEdge, at).r;
}

vec3 front(vec2 p, bool up) {
  float cut = up ? middle() - uOpen.x : middle() + uOpen.y;
  float away = abs(p.y - cut);
  float open = clamp((up ? uOpen.x : uOpen.y) / max(uRest, 1.0), 0.0, 1.6);
  float power = 0.12 + 0.88 * min(open, 1.0) + 0.2 * max(open - 1.0, 0.0);

  vec2 toLight = vec2((uLight - p.x) * 0.3, cut - p.y + (up ? 24.0 : -24.0));
  vec2 dir = normalize(toLight);
  float near = fall(pow(away / (uHalf * 0.62), 1.3));
  float pool = 0.45 + 0.55 * bell((p.x - uLight) / (uSize.x * 0.34 + 90.0));
  float glow = near * pool * power;

  vec2 at = place(p, up);
  bool onWord = at.y >= 0.0 && at.y <= 1.0;
  float ink = onWord
    ? texture(uWord, vec2(at.x, up ? min(at.y, 0.499) : max(at.y, 0.501))).a
    : 0.0;

  // The wall, with the long shadows the letters throw away from the cut.
  float shade = 0.0;
  float reach = min(uHalf * 0.36, 74.0);
  for (int i = 1; i <= 16; i++) {
    float t = (float(i) - 0.5 + (hash(p * uScale) - 0.5) * 0.8) / 16.0;
    vec2 q = p + dir * t * reach;
    float onWall = smoothstep(-2.0, 10.0, up ? cut - q.y : q.y - cut);
    shade = max(shade, onWall * smoothstep(-0.5, 2.5, edge(q, up)) * pow(1.0 - t, 1.25));
  }
  vec3 wall = mix(uPlate, vec3(1.0), 0.62 * glow);
  wall = mix(wall, uDeep, shade * (0.16 + 0.4 * power * (0.45 + 0.55 * near)));

  // The letters: dark lacquer, with a bevel that catches the light.
  float e = 1.6;
  float d = edge(p, up);
  vec2 grad = vec2(
    edge(p + vec2(e, 0.0), up) - edge(p - vec2(e, 0.0), up),
    edge(p + vec2(0.0, e), up) - edge(p - vec2(0.0, e), up));
  vec2 out_ = length(grad) > 0.01 ? -normalize(grad) : vec2(0.0);
  float rim = (1.0 - smoothstep(bevel() * 0.55, bevel(), d)) * smoothstep(-0.4, 0.8, d);
  float facing = dot(out_, dir);
  float sheen = bell((p.x - uLight + (up ? -1.0 : 1.0) * away * 0.5) / 210.0);
  vec3 lacquer = uInk
    + uPlate * (0.085 * near * power + 0.1 * sheen * power * (0.35 + 0.65 * near));
  vec3 glint = mix(uPlate, vec3(1.0), 0.45);
  lacquer += glint * rim * pow(max(facing, 0.0), 2.2) * (0.1 + 0.75 * near * pool) * power;
  lacquer += uPlate * rim * 0.09;
  lacquer *= 1.0 - 0.35 * rim * max(-facing, 0.0);

  if (!up && uHatch > 0.0) {
    // Not read: only an outline and stripes.
    float period = max(7.0, uSize.x / 96.0);
    float wave = abs(fract((p.x + p.y) / period) - 0.5) * period;
    float line = clamp((wave - period * 0.24) * uScale + 0.5, 0.0, 1.0);
    float border = 1.0 - smoothstep(bevel() * 0.6, bevel() * 0.6 + 1.0 / uScale, d);
    ink *= mix(1.0, max(line, border), uHatch);
  }

  vec3 c = mix(wall, lacquer, ink);
  // The loose slice sits a little higher than the rest of the wall.
  if (!up && uSlice > 0.0) {
    float below = p.y - (cut + (middle() - uOpen.y) * uSlice);
    c = mix(c, uDeep * 0.6, (below > 0.0 ? 0.55 * fall(below / 7.0) : 0.0));
    c = mix(c, glint, below <= 0.0 && below > -1.6 ? 0.4 : 0.0);
  }
  float lip = fall(away / 1.6);
  c = mix(c, vec3(1.0), lip * 0.5 * power * (0.4 + 0.6 * pool));
  c = mix(c, vec3(1.0), uFlash * fall(away / 46.0) * 0.85);
  return c;
}

vec3 inside(vec2 p, bool up, float s, float far) {
  float depth = clamp((1.0 - s) / max(1.0 - far, 0.001), 0.0, 1.0);
  float eye = uSize.x * 0.5 + (uLight - uSize.x * 0.5) * 0.45;
  float x = eye + (p.x - eye) / s;
  float shift = up ? uShift.x : (uSlice > 0.0 ? uShift.z : uShift.y);
  float ink = texture(uWord, vec2((x - shift) / uSize.x, up ? 0.488 : 0.512)).a;
  if (!up) ink *= 1.0 - 0.55 * uHatch;
  float pool = 0.5 + 0.5 * bell((p.x - uLight) / (uSize.x * 0.3 + 90.0));
  float lit = pow(depth, 1.4) * pool;
  vec3 wall = mix(mix(uDeep, uPlate, 0.5), mix(uPlate, vec3(1.0), 0.8), lit);
  vec3 stripe = uInk + uPlate * 0.55 * lit * lit;
  return mix(wall, stripe, ink);
}

void main() {
  vec2 p = vec2(gl_FragCoord.x, uSize.y * uScale - gl_FragCoord.y) / uScale;
  p.y -= uPad;
  bool up = p.y < middle();
  float open = up ? uOpen.x : uOpen.y;
  float paper = up ? uPaper.x : uPaper.y;
  float from = abs(p.y - middle());

  float isFront = clamp((from - open) * uScale + 0.5, 0.0, 1.0);
  float isInside = clamp((from - paper) * uScale + 0.5, 0.0, 1.0);

  // The wall throws a little shade on the paper.
  float dusk = open < 1.0 ? 0.0
    : 0.2 * fall(max(paper - from, 0.0) / max(open * 0.09, 3.0));
  vec4 c = vec4(uDeep * dusk, dusk);
  float far = paper / max(open, 0.01);
  if (isInside > 0.0 && isFront < 1.0) {
    c = mix(c, vec4(inside(p, up, clamp(from / max(open, 0.01), far, 1.0), far), 1.0), isInside);
  }
  if (isFront > 0.0) c = mix(c, vec4(front(p, up), 1.0), isFront);
  c.rgb += (hash(p * uScale + 7.0) - 0.5) * 0.028 * c.a;

  // Past the stage the light fades into the page.
  float past = max(-p.y, p.y - uStage);
  float fade = 1.0 - smoothstep(0.0, uPad, past);
  color = c * fade;
}`;
