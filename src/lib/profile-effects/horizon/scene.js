/*! @license
MIT License

Copyright (c) Ksenia Kondrashova — Draw With WebGL Flowers [1]
https://codepen.io/ksenia-k/pen/poOMpzx

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
*/
// Adapted from Draw With WebGL Flowers [1] by Ksenia Kondrashova.
// https://codepen.io/ksenia-k/pen/poOMpzx — MIT, see LICENSE.

export const BATCH_SIZE = 16;
export const BACKGROUND_BLUE = .15;

export const vertexSource = `
attribute vec2 a_position;
varying vec2 v_uv;

void main() {
    v_uv = (a_position + 1.) * .5;
    gl_Position = vec4(a_position, 0., 1.);
}
`;

export const fragmentSource = `
#ifdef GL_FRAGMENT_PRECISION_HIGH
precision highp float;
#else
precision mediump float;
#endif

uniform sampler2D u_canvas;
uniform vec2 u_ratio;
uniform int u_count;
uniform vec4 u_marks[${BATCH_SIZE}];
varying vec2 v_uv;

float randomValue(vec2 n) {
    return fract(sin(dot(n, vec2(12.9898, 4.1414))) * 43758.5453);
}

float noise(vec2 n) {
    const vec2 d = vec2(0., 1.);
    vec2 b = floor(n), f = smoothstep(vec2(0.), vec2(1.), fract(n));
    return mix(mix(randomValue(b), randomValue(b + d.yx), f.x),
               mix(randomValue(b + d.xy), randomValue(b + d.yy), f.x), f.y);
}

float petalShape(float radial, float angle, float petals, float grain, float size,
                 float outline, float thickness, float roughness, float offset) {
    float sector = abs(sin(angle * .5 * petals + offset)) + thickness * .5;
    float edge = radial + roughness * sin(angle * 13. + 15. * grain);
    return 1. - smoothstep(0., size * sector, outline * edge);
}

vec3 flower(vec3 base, vec2 cursor, vec2 seed) {
    float scale = 4. + 18. * seed.x;
    float radial = length(cursor) * scale;
    if (radial > 1.75) return base;

    float grain = noise(v_uv);
    float angle = atan(cursor.y, cursor.x);
    float petals = 5. + floor(seed.x * 4.);
    float bloom = petalShape(radial, angle, petals, grain, 1., .96, 1., .15, 0.);
    float mask = petalShape(radial, angle, petals, grain, 1.05, 1.07, 1., .15, 0.);
    float center = petalShape(radial, angle, petals, grain, .15, 1., 2., .1, 1.9);
    vec3 color = vec3(.7 + seed.y, .8 * seed.y, 2.9 + seed.x * .6);
    return base * (1. - mask) + color * bloom - vec3(.6 * center);
}

void main() {
    vec3 color = texture2D(u_canvas, v_uv).rgb;

    for (int i = 0; i < ${BATCH_SIZE}; i++) {
        if (i >= u_count) break;
        vec4 mark = u_marks[i];
        vec2 cursor = (v_uv - mark.xy) * u_ratio;
        color = flower(color, cursor, mark.zw);
        color = clamp(color, vec3(0., 0., ${BACKGROUND_BLUE}), vec3(1., 1., .4));
    }

    gl_FragColor = vec4(color, 1.);
}
`;
