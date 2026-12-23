// 单位树高，水平轴为东、北。树干略低于地面，覆盖 DEM 网格插值误差。
export function treeModel(form: number): Float32Array {
  const out: number[] = [];
  function ring(z: number, r: number, shift = 0, n = 7) {
    return Array.from({length: n}, (_, i) => {
      const a = i * 2 * Math.PI / n + shift;
      return [Math.cos(a) * r, Math.sin(a) * r, z];
    });
  }
  function tri(a: number[], b: number[], c: number[], trunk = 0) {
    out.push(...a, trunk, ...b, trunk, ...c, trunk);
  }
  function loft(rows: number[][][], trunk = 0) {
    for (let i = 1; i < rows.length; i++) {
      const a = rows[i-1], b = rows[i];
      for (let k = 0; k < a.length; k++) {
        const l = (k+1) % a.length;
        if (a[k][0] || a[k][1]) tri(a[k], a[l], b[k], trunk);
        if (b[k][0] || b[k][1]) tri(b[k], a[l], b[l], trunk);
      }
    }
  }
  loft([ring(-.07, .023, 0, 5), ring(form === 3 ? .85 : .53, .014, 0, 5)], 1);
  if (form === 2) {
    for (const [z, r, top] of [[.21, .235, .78], [.46, .175, 1]]) {
      loft([ring(z-.04, 0), ring(z, r), ring(top, 0)]);
    }
  } else if (form === 3) {
    for (let k = 0; k < 9; k++) {
      const a = k*2.39996, u = Math.cos(a), v = Math.sin(a), s = k%2 ? .92 : 1;
      const tip = [.36*u, .36*v, s-.16], left = [.19*u+.06*v, .19*v-.06*u, s-.04];
      const right = [.19*u-.06*v, .19*v+.06*u, s-.04], mid = [.16*u, .16*v, s], base = [0, 0, .84];
      tri(base, left, mid); tri(base, mid, right); tri(mid, left, tip); tri(mid, tip, right);
    }
  } else {
    const r = form === 1 ? .33 : .269;
    loft([ring(.28, 0), ring(.39, r*.87), ring(.64, r, .4), ring(.89, r*.68), ring(1, 0, .35)]);
  }
  return new Float32Array(out);
}

export const treeVertex = `#version 300 es
layout(location=0) in vec4 vertex;
layout(location=1) in vec4 tree;
layout(location=2) in float seed;
uniform mat4 matrix;
uniform int form;
out vec3 color;
out vec3 surface;
void main() {
  float r = seed * 6.28318;
  vec2 offset = mat2(cos(r), sin(r), -sin(r), cos(r)) * vertex.xy;
  surface = vec3(offset * (.85 + seed * .27), vertex.z);
  vec3 leaf = mix(vec3(.25,.53,.36), vec3(.65,.78,.38), seed*.84);
  if (form == 2) leaf = mix(vec3(.16,.39,.30), vec3(.36,.63,.43), seed);
  if (form == 3) leaf = vec3(.42,.70,.38);
  color = vertex.w == 1. ? vec3(.49,.36,.25) : leaf;
  gl_Position = matrix * vec4(tree.xyz + surface * vec3(1.,-1.,1.) * tree.w, 1.);
}`;

export const treeFragment = `#version 300 es
precision highp float;
in vec3 color;
in vec3 surface;
uniform float treeOpacity;
out vec4 pixel;
void main() {
  vec3 n = normalize(cross(dFdx(surface), dFdy(surface)));
  float light = .83 + .30 * dot(n, normalize(vec3(-.5,.35,.82)));
  pixel = vec4(color * light * treeOpacity, treeOpacity);
}`;
