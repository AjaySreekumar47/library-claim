// Streaming sample-rate conversion for transport only, unrelated to recognition tuning.
class SweepMicrophone extends AudioWorkletProcessor {
  constructor() { super(); this.input = []; this.position = 0; this.output = []; }
  process(inputs, outputs) {
    for (const channel of outputs[0] || []) channel.fill(0);
    const chunk = inputs[0]?.[0];
    if (!chunk) return true;
    this.input.push(...chunk);
    const step = sampleRate / 16000;
    while (this.position + 1 < this.input.length) {
      const index = Math.floor(this.position), fraction = this.position - index;
      const sample = this.input[index] * (1 - fraction) + this.input[index + 1] * fraction;
      this.output.push(Math.round(Math.max(-1, Math.min(1, sample)) * (sample < 0 ? 32768 : 32767)));
      this.position += step;
    }
    const used = Math.min(Math.floor(this.position), this.input.length - 1);
    this.input.splice(0, used); this.position -= used;
    if (this.output.length >= 2560) {
      const pcm = new Int16Array(this.output.splice(0, 2560));
      this.port.postMessage(pcm.buffer, [pcm.buffer]);
    }
    return true;
  }
}
registerProcessor('sweep-microphone', SweepMicrophone);
