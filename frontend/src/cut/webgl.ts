import { depthOf } from "./motion";
import { FRAGMENT, VERTEX } from "./shaders";
import { WORDS, type Word } from "./words";

export type RGB = [number, number, number];

export interface Drawn {
  /** One word cut in two, or one for each side of the cut. */
  words: readonly [Word] | readonly [Word, Word];
  /** Space on each side of the word. */
  margin: number;
}

export interface Frame {
  up: number;
  down: number;
  light: number;
  shift: RGB; // up, down, slice
  flash: number;
}

export interface Look {
  plate: RGB;
  ink: RGB;
  deep: RGB;
  slice: number;
  hatch: number;
}

export interface Wall {
  /** Redraws the word. Slow, so it is only done while the cut is shut. */
  resize(size: {
    width: number;
    stage: number;
    half: number;
    rest: number;
    scale: number;
    drawn: Drawn;
  }): void;
  look(look: Look): void;
  draw(frame: Frame): void;
  destroy(): void;
}

export const PAD = 150;

/** Draws a word, or two, over a canvas. */
function paint(
  context: CanvasRenderingContext2D,
  width: number,
  height: number,
  { words, margin }: Drawn,
  perPixel: number,
) {
  context.clearRect(0, 0, width, height);
  const top = 2 * perPixel;
  const left = margin * perPixel;
  const inner = width - left * 2;
  words.forEach((word, index) => {
    const tall = words.length === 1 ? height - top * 2 : height / 2 - top * 2.5;
    const y = index === 0 ? top : height / 2 + top * 0.5;
    context.setTransform(inner / 1000, 0, 0, tall / 200, left, y);
    context.fill(new Path2D(WORDS[word]));
  });
  context.setTransform(1, 0, 0, 1, 0, 0);
}

const FAR_AWAY = 1e20;

/** Squared distance to the nearest zero, one row at a time (Felzenszwalb). */
function distances(
  grid: Float64Array,
  offset: number,
  stride: number,
  length: number,
  f: Float64Array,
  v: Uint16Array,
  z: Float64Array,
) {
  v[0] = 0;
  z[0] = -FAR_AWAY;
  z[1] = FAR_AWAY;
  f[0] = grid[offset]!;
  for (let q = 1, k = 0, s = 0; q < length; q++) {
    f[q] = grid[offset + q * stride]!;
    do {
      const r = v[k]!;
      s = (f[q]! - f[r]! + q * q - r * r) / (q - r) / 2;
    } while (s <= z[k]! && --k > -1);
    k++;
    v[k] = q;
    z[k] = s;
    z[k + 1] = FAR_AWAY;
  }
  for (let q = 0, k = 0; q < length; q++) {
    while (z[k + 1]! < q) k++;
    const r = v[k]!;
    grid[offset + q * stride] = f[r]! + (q - r) * (q - r);
  }
}

/** Distance to the outline in pixels, positive inside the letters. */
function outlineDistance(
  context: CanvasRenderingContext2D,
  width: number,
  height: number,
): Float32Array {
  const pixels = context.getImageData(0, 0, width, height).data;
  const outside = new Float64Array(width * height);
  const within = new Float64Array(width * height);
  for (let i = 0; i < outside.length; i++) {
    const a = pixels[i * 4 + 3]! / 255;
    const d = 0.5 - a;
    outside[i] = a === 1 ? 0 : a === 0 ? FAR_AWAY : Math.max(0, d) ** 2;
    within[i] = a === 1 ? FAR_AWAY : a === 0 ? 0 : Math.max(0, -d) ** 2;
  }
  const size = Math.max(width, height);
  const f = new Float64Array(size);
  const v = new Uint16Array(size);
  const z = new Float64Array(size + 1);
  for (const grid of [outside, within]) {
    for (let x = 0; x < width; x++) distances(grid, x, width, height, f, v, z);
    for (let y = 0; y < height; y++)
      distances(grid, y * width, 1, width, f, v, z);
  }
  const result = new Float32Array(outside.length);
  for (let i = 0; i < result.length; i++) {
    result[i] = Math.sqrt(within[i]!) - Math.sqrt(outside[i]!);
  }
  return result;
}

/** Takes the pixel steps out of the outline, so the bevel is smooth. */
function soften(grid: Float32Array, width: number, height: number) {
  for (const [stride, count] of [
    [1, width],
    [width, height],
  ] as const) {
    for (let start = 0; start < grid.length; start++) {
      const at = Math.floor(start / stride) % count;
      if (at !== 0) continue;
      let before = grid[start]!;
      for (let i = 1; i < count - 1; i++) {
        const here = start + i * stride;
        const now = grid[here]!;
        grid[here] = (before + now * 2 + grid[here + stride]!) / 4;
        before = now;
      }
    }
  }
}

function compile(gl: WebGL2RenderingContext): WebGLProgram {
  const program = gl.createProgram();
  for (const [type, source] of [
    [gl.VERTEX_SHADER, VERTEX],
    [gl.FRAGMENT_SHADER, FRAGMENT],
  ] as const) {
    const shader = gl.createShader(type)!;
    gl.shaderSource(shader, source);
    gl.compileShader(shader);
    gl.attachShader(program, shader);
  }
  gl.linkProgram(program);
  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) {
    throw new Error(gl.getProgramInfoLog(program) ?? "Shader error");
  }
  return program;
}

/** Throws when the browser can't draw it. The caller has a flat version. */
export function createWall(canvas: HTMLCanvasElement): Wall {
  const gl = canvas.getContext("webgl2", {
    alpha: true,
    antialias: false,
    depth: false,
    failIfMajorPerformanceCaveat: true,
  });
  if (!gl) throw new Error("No WebGL2");
  const program = compile(gl);
  gl.useProgram(program);

  gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
  gl.bufferData(
    gl.ARRAY_BUFFER,
    new Float32Array([-1, -1, 3, -1, -1, 3]),
    gl.STATIC_DRAW,
  );
  const at = gl.getAttribLocation(program, "at");
  gl.enableVertexAttribArray(at);
  gl.vertexAttribPointer(at, 2, gl.FLOAT, false, 0, 0);

  const texture = (unit: number, name: string) => {
    gl.activeTexture(gl.TEXTURE0 + unit);
    gl.bindTexture(gl.TEXTURE_2D, gl.createTexture());
    for (const [key, value] of [
      [gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE],
      [gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE],
      [gl.TEXTURE_MIN_FILTER, gl.LINEAR],
      [gl.TEXTURE_MAG_FILTER, gl.LINEAR],
    ] as const) {
      gl.texParameteri(gl.TEXTURE_2D, key, value);
    }
    gl.uniform1i(gl.getUniformLocation(program, name), unit);
  };
  texture(0, "uWord");
  texture(1, "uEdge");

  const names = new Map<string, WebGLUniformLocation | null>();
  const set = (name: string, ...values: number[]) => {
    if (!names.has(name)) names.set(name, gl.getUniformLocation(program, name));
    const where = names.get(name) ?? null;
    if (values.length === 1) gl.uniform1f(where, values[0]!);
    else if (values.length === 2) gl.uniform2f(where, values[0]!, values[1]!);
    else gl.uniform3f(where, values[0]!, values[1]!, values[2]!);
  };

  const large = document.createElement("canvas");
  const largePen = large.getContext("2d")!;
  const small = document.createElement("canvas");
  const smallPen = small.getContext("2d", { willReadFrequently: true })!;
  let painted = "";

  return {
    resize({ width, stage, half, rest, scale, drawn }) {
      const height = stage + PAD * 2;
      const w = Math.round(width * scale);
      const h = Math.round(height * scale);
      if (canvas.width !== w || canvas.height !== h) {
        canvas.width = w;
        canvas.height = h;
        gl.viewport(0, 0, w, h);
      }
      set("uSize", width, height);
      set("uScale", scale);
      set("uPad", PAD);
      set("uStage", stage);
      set("uHalf", half);
      set("uRest", rest);

      const key = [drawn.words.join("|"), drawn.margin, w, half].join();
      if (key === painted) return;
      painted = key;
      // Sharp, for the shape of the letters.
      const sharp = Math.min(scale, 4096 / width);
      large.width = Math.round(width * sharp);
      large.height = Math.round(half * 2 * sharp);
      paint(largePen, large.width, large.height, drawn, sharp);
      gl.activeTexture(gl.TEXTURE0);
      gl.texImage2D(
        gl.TEXTURE_2D,
        0,
        gl.RGBA,
        gl.RGBA,
        gl.UNSIGNED_BYTE,
        large,
      );
      // Small, for the light: how far each point is from the outline.
      const coarse = Math.min(1, 640 / width);
      small.width = Math.round(width * coarse);
      small.height = Math.round(half * 2 * coarse);
      paint(smallPen, small.width, small.height, drawn, coarse);
      const edges = outlineDistance(smallPen, small.width, small.height);
      for (let i = 0; i < 3; i++) soften(edges, small.width, small.height);
      for (let i = 0; i < edges.length; i++) {
        edges[i] = Math.max(-40, Math.min(40, edges[i]! / coarse));
      }
      gl.activeTexture(gl.TEXTURE1);
      gl.texImage2D(
        gl.TEXTURE_2D,
        0,
        gl.R16F,
        small.width,
        small.height,
        0,
        gl.RED,
        gl.FLOAT,
        edges,
      );
    },
    look({ plate, ink, deep, slice, hatch }) {
      set("uPlate", ...plate);
      set("uInk", ...ink);
      set("uDeep", ...deep);
      set("uSlice", slice);
      set("uHatch", hatch);
    },
    draw({ up, down, light, shift, flash }) {
      set("uOpen", up, down);
      set("uLight", light);
      set("uShift", ...shift);
      set("uFlash", flash);
      set(
        "uPaper",
        Math.max(up - depthOf(up), 0),
        Math.max(down - depthOf(down), 0),
      );
      gl.drawArrays(gl.TRIANGLES, 0, 3);
    },
    destroy() {
      gl.getExtension("WEBGL_lose_context")?.loseContext();
    },
  };
}
