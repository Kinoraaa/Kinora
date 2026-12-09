import { BACKGROUND_BLUE, BATCH_SIZE, fragmentSource, vertexSource } from './scene.js';

function compile(gl, type, source) {
  const shader = gl.createShader(type);
  gl.shaderSource(shader, source);
  gl.compileShader(shader);
  if (gl.getShaderParameter(shader, gl.COMPILE_STATUS)) return shader;
  const message = gl.getShaderInfoLog(shader);
  gl.deleteShader(shader);
  throw new Error(message);
}

export function createWebGLRenderer(canvas) {
  const gl = canvas.getContext('webgl', {
    alpha: false, antialias: false, depth: false, stencil: false, powerPreference: 'low-power'
  });
  if (!gl) return null;

  const vertex = compile(gl, gl.VERTEX_SHADER, vertexSource);
  const fragment = compile(gl, gl.FRAGMENT_SHADER, fragmentSource);
  const program = gl.createProgram();
  gl.attachShader(program, vertex);
  gl.attachShader(program, fragment);
  gl.linkProgram(program);
  gl.deleteShader(vertex);
  gl.deleteShader(fragment);
  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) {
    const message = gl.getProgramInfoLog(program);
    gl.deleteProgram(program);
    throw new Error(message);
  }

  gl.useProgram(program);
  const vertices = gl.createBuffer();
  gl.bindBuffer(gl.ARRAY_BUFFER, vertices);
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]), gl.STATIC_DRAW);
  const position = gl.getAttribLocation(program, 'a_position');
  gl.enableVertexAttribArray(position);
  gl.vertexAttribPointer(position, 2, gl.FLOAT, false, 0, 0);
  gl.uniform1i(gl.getUniformLocation(program, 'u_canvas'), 0);
  const ratio = gl.getUniformLocation(program, 'u_ratio');

  const count = gl.getUniformLocation(program, 'u_count');
  const marks = gl.getUniformLocation(program, 'u_marks[0]');
  const markValues = new Float32Array(4 * BATCH_SIZE);

  function target() {
    const texture = gl.createTexture();
    gl.bindTexture(gl.TEXTURE_2D, texture);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.NEAREST);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.NEAREST);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, canvas.width, canvas.height, 0, gl.RGBA, gl.UNSIGNED_BYTE, null);
    const framebuffer = gl.createFramebuffer();
    gl.bindFramebuffer(gl.FRAMEBUFFER, framebuffer);
    gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, texture, 0);
    if (gl.checkFramebufferStatus(gl.FRAMEBUFFER) !== gl.FRAMEBUFFER_COMPLETE) {
      gl.deleteFramebuffer(framebuffer);
      gl.deleteTexture(texture);
      throw new Error('Could not allocate the flower drawing buffer.');
    }
    return { texture, framebuffer };
  }

  let read;
  let write;
  gl.disable(gl.DITHER);
  gl.clearColor(0, 0, BACKGROUND_BLUE, 1);

  function draw(destination, markCount) {
    gl.bindFramebuffer(gl.FRAMEBUFFER, destination);
    gl.bindTexture(gl.TEXTURE_2D, read.texture);
    gl.uniform1i(count, markCount);
    gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
  }

  function clear() {
    gl.bindFramebuffer(gl.FRAMEBUFFER, read.framebuffer);
    gl.clear(gl.COLOR_BUFFER_BIT);
  }

  function dropTargets() {
    for (const layer of [read, write]) {
      if (!layer) continue;
      gl.deleteFramebuffer(layer.framebuffer);
      gl.deleteTexture(layer.texture);
    }
    read = write = undefined;
  }

  return {
    resize(width, height) {
      dropTargets();
      canvas.width = width;
      canvas.height = height;
      const shortEdge = Math.min(width, height);
      gl.uniform2f(ratio, width / shortEdge, height / shortEdge);
      gl.viewport(0, 0, width, height);
      read = target();
      write = target();
    },
    clear,
    paint(queue) {
      for (let offset = 0; offset < queue.length; offset += BATCH_SIZE) {
        const limit = Math.min(BATCH_SIZE, queue.length - offset);
        for (let index = 0; index < limit; index++) {
          markValues.set(queue[offset + index], index * 4);
        }
        gl.uniform4fv(marks, markValues);
        draw(write.framebuffer, limit);
        [read, write] = [write, read];
      }
      draw(null, 0);
    },
    destroy() {
      dropTargets();
      gl.deleteBuffer(vertices);
      gl.deleteProgram(program);
    },
  };
}
