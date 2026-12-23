/** Runs on the audio thread: turns microphone sound into 16 kHz, 16-bit chunks of 40 ms. */
const RATE = 16000;
const CHUNK = 640;

class Capture extends AudioWorkletProcessor {
  constructor() {
    super();
    this.step = sampleRate / RATE;
    this.sum = 0;
    this.count = 0;
    this.next = this.step;
    this.seen = 0;
    this.chunk = new Int16Array(CHUNK);
    this.filled = 0;
  }

  process([input]) {
    const samples = input[0];
    if (!samples) return true;
    for (const sample of samples) {
      // Averaging the samples in each step also filters out sound the lower rate cannot carry.
      this.sum += sample;
      this.count += 1;
      this.seen += 1;
      if (this.seen < this.next) continue;
      const value = Math.max(-1, Math.min(1, this.sum / this.count));
      this.next += this.step;
      this.sum = this.count = 0;
      this.chunk[this.filled] = value * 32767;
      this.filled += 1;
      if (this.filled === CHUNK) {
        this.port.postMessage(this.chunk.slice().buffer);
        this.filled = 0;
      }
    }
    return true;
  }
}

registerProcessor('capture', Capture);
