import { describe, expect, it } from "vitest";
import { CHUNK_SAMPLES, ChunkBuffer, pcm16ToFloat32, shouldMuteMic } from "./audio";

describe("ChunkBuffer", () => {
  it("128 サンプルずつ届いた音声を 100ms ごとにまとめ、余りは次に回す", () => {
    const buf = new ChunkBuffer();
    const frames: Int16Array[] = [];
    for (let i = 0; i < 20; i++) frames.push(...buf.push(new Int16Array(128)));
    expect(frames).toHaveLength(Math.floor((128 * 20) / CHUNK_SAMPLES));
    expect(frames.every((f) => f.length === CHUNK_SAMPLES)).toBe(true);
  });
});

describe("pcm16ToFloat32", () => {
  it("リトルエンディアンの PCM16 を -1〜1 にする", () => {
    const view = new DataView(new ArrayBuffer(4));
    view.setInt16(0, 0x4000, true);
    view.setInt16(2, -0x8000, true);
    expect(Array.from(pcm16ToFloat32(view.buffer))).toEqual([0.5, -1]);
  });
});

describe("shouldMuteMic", () => {
  it("再生中と、終わってから 0.4 秒は無音を送る", () => {
    expect(shouldMuteMic(1.0, 2.0)).toBe(true);
    expect(shouldMuteMic(2.3, 2.0)).toBe(true);
    expect(shouldMuteMic(2.5, 2.0)).toBe(false);
  });
});
