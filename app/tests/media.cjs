// Transport-only checks; no microphone recordings or recognition fixtures.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const code = fs.readFileSync(path.join(__dirname, '../src/library_claim/static/capture-worklet.js'), 'utf8');
for (const rate of [16000, 44100, 48000]) {
  let Processor;
  const sent = [];
  class AudioWorkletProcessor { constructor() { this.port = {postMessage: value => sent.push(value)}; } }
  vm.runInNewContext(code, {AudioWorkletProcessor, sampleRate: rate, registerProcessor: (name, value) => { Processor = value; }});
  const processor = new Processor();
  for (let offset = 0; offset < rate; offset += 128) {
    const input = new Float32Array(Math.min(128, rate - offset)).fill(.25);
    const output = new Float32Array(128).fill(1);
    processor.process([[input]], [[output]]);
    assert(output.every(value => value === 0), 'Microphone must not play back through the worklet');
  }
  const count = sent.reduce((n, buffer) => n + buffer.byteLength / 2, 0) + processor.output.length;
  assert(Math.abs(count - 16000) <= 1, `Incorrect streaming sample count at ${rate} Hz: ${count}`);
  assert(processor.input.length < 4, 'Unbounded resampler input buffer');
  for (const buffer of sent) {
    assert.equal(buffer.byteLength, 5120);
    assert(new Int16Array(buffer).every(value => value === 8192));
  }
}
console.log('Audio transport tests passed at 16, 44.1 and 48 kHz.');
