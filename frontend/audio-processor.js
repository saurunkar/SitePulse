/**
 * SitePulse AudioWorkletProcessor
 * Captures mono microphone frames at the browser AudioContext sampleRate
 * and downsamples to 16kHz 16-bit signed little-endian PCM chunks (2048 samples = 128ms).
 */
class Pcm16kCaptureProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this.targetRate = 16000;
    this.chunkSize = 2048;
    this.buffer = new Int16Array(this.chunkSize);
    this.offset = 0;
    this.resamplePos = 0;
    this.prevSample = 0;
  }

  _pushInt16(floatSample) {
    const clamped = Math.max(-1, Math.min(1, floatSample));
    this.buffer[this.offset++] = clamped < 0 ? clamped * 0x8000 : clamped * 0x7fff;
    if (this.offset >= this.chunkSize) {
      const out = this.buffer.slice(0);
      this.port.postMessage(out.buffer, [out.buffer]);
      this.offset = 0;
    }
  }

  process(inputs) {
    const input = inputs[0];
    if (!input || !input[0] || input[0].length === 0) {
      return true;
    }
    const channel = input[0];

    if (sampleRate === this.targetRate) {
      for (let i = 0; i < channel.length; i++) {
        this._pushInt16(channel[i]);
      }
      return true;
    }

    // Linear interpolation resampling from `sampleRate` (e.g. 48000) -> 16000 Hz
    const ratio = sampleRate / this.targetRate;
    while (this.resamplePos < channel.length) {
      const idx = Math.floor(this.resamplePos);
      const frac = this.resamplePos - idx;
      const s0 = idx === 0 && this.resamplePos < 1 ? this.prevSample : channel[idx];
      const s1 = idx + 1 < channel.length ? channel[idx + 1] : channel[idx];
      const interp = s0 + (s1 - s0) * frac;
      this._pushInt16(interp);
      this.resamplePos += ratio;
    }
    this.resamplePos -= channel.length;
    this.prevSample = channel[channel.length - 1];
    return true;
  }
}

registerProcessor("pcm-16k-capture", Pcm16kCaptureProcessor);
