// Runs on the audio thread: turns the microphone into 16-bit 16 kHz PCM, 40 ms at a time.

const RATE = 16000;
const CHUNK = 640;

class Microphone extends AudioWorkletProcessor {
  constructor() {
    super();
    this.out = new Int16Array(CHUNK);
    this.length = 0;
    this.sum = 0;
    this.count = 0;
    this.phase = 0;
  }

  process([input]) {
    for (const sample of input[0] ?? []) {
      // Average the samples that fall into one 16 kHz step.
      this.sum += sample;
      this.count++;
      this.phase += RATE;
      if (this.phase < sampleRate) continue;
      this.phase -= sampleRate;
      this.out[this.length++] = Math.max(-1, Math.min(1, this.sum / this.count)) * 32767;
      this.sum = this.count = 0;
      if (this.length === CHUNK) {
        this.port.postMessage(this.out.buffer, [this.out.buffer]);
        this.out = new Int16Array(CHUNK);
        this.length = 0;
      }
    }
    return true;
  }
}

registerProcessor("microphone", Microphone);
