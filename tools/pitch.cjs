// Owner only. The listener receives [start_ms, end_ms, rounded_pitch] triples.
const fs = require("node:fs");
global.window = {};
require("../static/vocal-guide.js");
const pcm = fs.readFileSync(process.argv[2]);
const samples = new Float32Array(pcm.buffer, pcm.byteOffset, pcm.length / 4);
const { bars } = window.JapaneseVocalGuide.extractVocalPitchContourFromMono(samples, 12000);
process.stdout.write(JSON.stringify(bars.map(({start, end, midi}) =>
  [Math.round(start * 1000), Math.round(end * 1000), midi])));
