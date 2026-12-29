// The audio context resamples to 16 kHz. Only the first mono input is recorded.
// Never connect microphone audio to the output.
class Microphone extends AudioWorkletProcessor {
  constructor() {
    super();
    this.samples = new Int16Array(1024);
    this.count = 0;
    this.port.onmessage = () => {
      if (this.count) this.port.postMessage(this.samples.slice(0, this.count));
      this.port.postMessage(null);
      this.finished = true;
    };
  }
  process(inputs) {
    if (this.finished) return false;
    const channel = inputs[0][0];
    if (channel) {
      for (const sample of channel) {
        this.samples[this.count++] = Math.max(-32768, Math.min(32767, sample * 32768));
        if (this.count === this.samples.length) {
          this.port.postMessage(this.samples);
          this.count = 0;
        }
      }
    }
    return true;
  }
}
registerProcessor('ask-microphone', Microphone);
