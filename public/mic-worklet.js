// マイクの音声を PCM16 にして、メインスレッドに渡す。
// AudioContext を 16kHz で作っているので、サンプリングレートの変換はブラウザに任せる。
class MicWorklet extends AudioWorkletProcessor {
  process(inputs) {
    const ch = inputs[0]?.[0];
    if (!ch) return true;
    const out = new Int16Array(ch.length);
    for (let i = 0; i < ch.length; i++) {
      const s = Math.max(-1, Math.min(1, ch[i]));
      out[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
    }
    this.port.postMessage(out.buffer, [out.buffer]);
    return true;
  }
}
registerProcessor("mic-worklet", MicWorklet);
