import type {CustomLayerInterface, CustomTerrainRenderInput, Map as MapLibreMap} from 'maplibre-gl';
import type {RoadTheme} from './preview-road';
import {program, terrainTileMatrix} from './surface-distance-layer';

type Strip = {key: string; first: number; count: number; hidden?: boolean};

/** 在地形瓦片内合成一次投影。复用单通道缓冲取最大覆盖率，避免立交和桥段接头叠黑。 */
export class BridgeShadowLayer implements CustomLayerInterface {
  readonly id = 'preview-bridge-shadow';
  readonly type = 'custom';
  terrainTileRevision = 0;
  private opacity = 1;
  private draw!: WebGLProgram;
  private matrix!: WebGLUniformLocation | null;
  private blend!: WebGLProgram;
  private strength!: WebGLUniformLocation | null;
  private buffer!: WebGLBuffer;
  private vao!: WebGLVertexArrayObject;
  private mask!: WebGLTexture;
  private target!: WebGLFramebuffer;
  private width = 0;
  private height = 0;

  constructor(private readonly vertices: Float32Array, private readonly strips: Strip[]) {}

  updatePaint(theme: RoadTheme | undefined, opacity: number) {
    let changed = opacity !== this.opacity;
    this.opacity = opacity;
    for (const strip of this.strips) {
      const hidden = theme?.levels[strip.key]?.enabled === false;
      if (hidden !== strip.hidden) changed = true;
      strip.hidden = hidden;
    }
    if (changed) this.terrainTileRevision++;
  }

  onAdd(_map: MapLibreMap, gl: WebGL2RenderingContext) {
    this.draw = program(gl, `#version 300 es
      layout(location = 0) in vec4 position;
      uniform mat4 matrix;
      out vec2 shade;
      void main() {
        gl_Position = matrix * vec4(position.xy, 0.0, 1.0);
        shade = position.zw;
      }`, `#version 300 es
      precision highp float;
      in vec2 shade;
      out float mask;
      void main() { mask = shade.y * (1.0 - smoothstep(0.05, 1.0, abs(shade.x))); }`);
    this.blend = program(gl, `#version 300 es
      void main() {
        vec2 corner = vec2(gl_VertexID == 1 ? 3.0 : -1.0, gl_VertexID == 2 ? 3.0 : -1.0);
        gl_Position = vec4(corner, 0.0, 1.0);
      }`, `#version 300 es
      precision highp float;
      uniform sampler2D mask;
      uniform float strength;
      out vec4 color;
      void main() {
        float a = strength * texelFetch(mask, ivec2(gl_FragCoord.xy), 0).r;
        color = vec4(vec3(0.02, 0.04, 0.08) * a, a);
      }`);
    this.matrix = gl.getUniformLocation(this.draw, 'matrix');
    this.strength = gl.getUniformLocation(this.blend, 'strength');
    this.vao = gl.createVertexArray();
    gl.bindVertexArray(this.vao);
    this.buffer = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, this.buffer);
    gl.bufferData(gl.ARRAY_BUFFER, this.vertices, gl.STATIC_DRAW);
    gl.enableVertexAttribArray(0);
    gl.vertexAttribPointer(0, 4, gl.FLOAT, false, 16, 0);
    gl.bindVertexArray(null);
    this.mask = gl.createTexture();
    this.target = gl.createFramebuffer();
    this.width = this.height = 0;
  }

  render() {} // 只在 MapLibre 绘制地形瓦片时加入投影。

  renderToTerrainTile(gl: WebGL2RenderingContext, options: CustomTerrainRenderInput) {
    if (!this.opacity || !this.strips.some(strip => !strip.hidden)) return;
    const {width, height} = options;
    const tile = gl.getParameter(gl.FRAMEBUFFER_BINDING);
    gl.bindFramebuffer(gl.FRAMEBUFFER, this.target);
    gl.activeTexture(gl.TEXTURE0);
    gl.bindTexture(gl.TEXTURE_2D, this.mask);
    if (width !== this.width || height !== this.height) {
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.R8, width, height, 0, gl.RED, gl.UNSIGNED_BYTE, null);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.NEAREST);
      gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, this.mask, 0);
      this.width = width; this.height = height;
    }
    gl.disable(gl.CULL_FACE);
    gl.enable(gl.BLEND);
    gl.blendEquation(gl.MAX);
    gl.clearColor(0, 0, 0, 0);
    gl.clear(gl.COLOR_BUFFER_BIT);
    gl.useProgram(this.draw);
    gl.uniformMatrix4fv(this.matrix, false, terrainTileMatrix(options, .5));
    gl.bindVertexArray(this.vao);
    for (const {first, count, hidden} of this.strips) {
      if (!hidden) gl.drawArrays(gl.TRIANGLE_STRIP, first, count);
    }
    gl.bindVertexArray(null);
    gl.bindFramebuffer(gl.FRAMEBUFFER, tile);
    gl.blendEquation(gl.FUNC_ADD);
    gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
    gl.useProgram(this.blend);
    gl.uniform1f(this.strength, .15*this.opacity);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
    gl.bindTexture(gl.TEXTURE_2D, null);
  }

  onRemove(_map: MapLibreMap, gl: WebGL2RenderingContext) {
    gl.deleteProgram(this.draw);
    gl.deleteProgram(this.blend);
    gl.deleteBuffer(this.buffer);
    gl.deleteVertexArray(this.vao);
    gl.deleteTexture(this.mask);
    gl.deleteFramebuffer(this.target);
  }
}
