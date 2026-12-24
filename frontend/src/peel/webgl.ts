import type { Roll } from "./geometry";
import {
  shadeFragment,
  shadeVertex,
  sheetFragment,
  sheetVertex,
} from "./shaders";

export { printLabel } from "./print";

export interface Frame extends Roll {
  size: [number, number];
  view: [number, number];
  offset: [number, number];
}

const CORNER = 30;

/** Draws the label and its shadow. Throws when WebGL2 is not available. */
export function createRenderer(canvas: HTMLCanvasElement) {
  const context = canvas.getContext("webgl2", {
    alpha: true,
    antialias: true,
    powerPreference: "low-power",
  });
  if (!context) throw new Error("No WebGL2");
  const gl = context;

  function program(vertex: string, fragment: string) {
    const linked = gl.createProgram();
    for (const [type, source] of [
      [gl.VERTEX_SHADER, vertex],
      [gl.FRAGMENT_SHADER, fragment],
    ] as const) {
      const shader = gl.createShader(type);
      if (!shader) throw new Error("No shader");
      gl.shaderSource(shader, source);
      gl.compileShader(shader);
      gl.attachShader(linked, shader);
    }
    gl.bindAttribLocation(linked, 0, "g");
    gl.linkProgram(linked);
    if (!gl.getProgramParameter(linked, gl.LINK_STATUS)) {
      throw new Error(gl.getProgramInfoLog(linked) ?? "Shader error");
    }
    return linked;
  }

  // A flat grid of points from 0 to 1. The vertex shader bends it.
  function grid(columns: number, rows: number) {
    const points = new Float32Array((columns + 1) * (rows + 1) * 2);
    const indexes = new Uint32Array(columns * rows * 6);
    let at = 0;
    for (let y = 0; y <= rows; y++) {
      for (let x = 0; x <= columns; x++) {
        points[at++] = x / columns;
        points[at++] = y / rows;
      }
    }
    at = 0;
    for (let y = 0; y < rows; y++) {
      for (let x = 0; x < columns; x++) {
        const a = y * (columns + 1) + x;
        const b = a + columns + 1;
        indexes.set([a, b, a + 1, b, b + 1, a + 1], at);
        at += 6;
      }
    }
    const array = gl.createVertexArray();
    gl.bindVertexArray(array);
    gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
    gl.bufferData(gl.ARRAY_BUFFER, points, gl.STATIC_DRAW);
    gl.enableVertexAttribArray(0);
    gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);
    gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, gl.createBuffer());
    gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, indexes, gl.STATIC_DRAW);
    return { array, count: indexes.length };
  }

  const shade = program(shadeVertex, shadeFragment);
  const sheet = program(sheetVertex, sheetFragment);
  const flat = grid(1, 1);
  const paper = grid(24, 420);
  const texture = gl.createTexture();
  const maxSize = Math.min(
    gl.getParameter(gl.MAX_TEXTURE_SIZE) as number,
    gl.getParameter(gl.MAX_RENDERBUFFER_SIZE) as number,
    8192,
  );
  gl.enable(gl.BLEND);
  gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);

  function draw(
    used: WebGLProgram,
    mesh: ReturnType<typeof grid>,
    frame: Frame,
  ) {
    gl.useProgram(used);
    const at = (name: string) => gl.getUniformLocation(used, name);
    gl.uniform2f(at("size"), ...frame.size);
    gl.uniform2f(at("view"), ...frame.view);
    gl.uniform2f(at("off"), ...frame.offset);
    gl.uniform2f(at("dir"), ...frame.dir);
    gl.uniform1f(at("fold"), frame.fold);
    gl.uniform1f(at("rmax"), frame.radius);
    gl.uniform1f(at("thick"), frame.thickness);
    gl.uniform1f(at("radius"), CORNER);
    gl.bindVertexArray(mesh.array);
    gl.drawElements(gl.TRIANGLES, mesh.count, gl.UNSIGNED_INT, 0);
  }

  return {
    /** Longest side, in pixels, that a picture of the label can have. */
    maxSize,
    resize(width: number, height: number, scale: number) {
      canvas.width = Math.round(width * scale);
      canvas.height = Math.round(height * scale);
      gl.viewport(0, 0, canvas.width, canvas.height);
    },
    setLabel(picture: HTMLCanvasElement) {
      gl.bindTexture(gl.TEXTURE_2D, texture);
      gl.texImage2D(
        gl.TEXTURE_2D,
        0,
        gl.RGBA,
        gl.RGBA,
        gl.UNSIGNED_BYTE,
        picture,
      );
      gl.generateMipmap(gl.TEXTURE_2D);
      gl.texParameteri(
        gl.TEXTURE_2D,
        gl.TEXTURE_MIN_FILTER,
        gl.LINEAR_MIPMAP_LINEAR,
      );
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    },
    render(frame: Frame) {
      gl.clearColor(0, 0, 0, 0);
      gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
      gl.disable(gl.DEPTH_TEST);
      draw(shade, flat, frame);
      gl.enable(gl.DEPTH_TEST);
      draw(sheet, paper, frame);
    },
    dispose() {
      gl.getExtension("WEBGL_lose_context")?.loseContext();
    },
  };
}
