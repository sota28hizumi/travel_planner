# ============================================================
# 動画の音：オルゴール風の短い曲をその場で合成する（既存の曲や音源は使わないので、権利の心配がない）
# 音の計算は標準ライブラリだけ。ffmpeg で動画に合わせて圧縮する
# ============================================================
import array
import math
import wave

RATE = 22050
BEAT = 0.42  # 8分音符の長さ（秒）

# 1小節＝8つの8分音符。C – G – Am – F の分散和音に、上の旋律を1つ重ねる（数字は MIDI の音の高さ、0は休み）
CHORDS = [(48, 60, 64, 67), (43, 59, 62, 67), (45, 60, 64, 69), (41, 60, 65, 69)]
ARP = [0, 1, 2, 3, 2, 1, 2, 3]
MELODY = [
    [79, 0, 0, 76, 0, 0, 72, 0], [74, 0, 0, 0, 71, 0, 74, 0], [76, 0, 0, 72, 0, 0, 69, 0], [72, 0, 0, 0, 0, 0, 0, 0],
    [79, 0, 0, 84, 0, 0, 83, 0], [79, 0, 0, 0, 74, 0, 79, 0], [76, 0, 0, 79, 0, 0, 76, 0], [77, 0, 76, 0, 72, 0, 0, 0],
]


def _note(midi: int, gain: float, sec: float) -> array.array:
    """金属の弁をはじいたような音：高い倍音ほど早く消える"""
    f = 440 * 2 ** ((midi - 69) / 12)
    parts = [(1, 1.0, 2.2), (2, 0.32, 3.6), (3, 0.12, 6.0), (5.4, 0.07, 14.0)]
    out = array.array("f", bytes(4 * int(RATE * sec)))
    for mult, amp, decay in parts:
        w = 2 * math.pi * f * mult / RATE
        if f * mult > RATE * 0.45:
            continue
        for i in range(len(out)):
            out[i] += amp * math.sin(w * i) * math.exp(-decay * i / RATE)
    for i in range(min(60, len(out))):  # 立ち上がりの雑音を消す
        out[i] *= i / 60
    for i in range(len(out)):
        out[i] *= gain
    return out


def write_music(path: str, seconds: float) -> None:
    n = int(RATE * seconds)
    mix = array.array("f", bytes(4 * n))
    cache: dict = {}

    def play(midi: int, gain: float, at: float) -> None:
        key = (midi, gain)
        if key not in cache:
            cache[key] = _note(midi, gain, 2.0)
        start = int(at * RATE)
        for i, v in enumerate(cache[key][:max(0, n - start)]):
            mix[start + i] += v

    step, t = 0, 0.15
    while t < seconds - 1.2:  # 最後は余韻だけにする
        bar, pos = step // 8, step % 8
        play(CHORDS[bar % 4][ARP[pos]], 0.30 if pos else 0.42, t)
        m = MELODY[bar % len(MELODY)][pos]
        if m and bar >= 1:
            play(m, 0.5, t)
        step += 1
        t += BEAT
    peak = max((abs(v) for v in mix), default=1) or 1
    fade = int(RATE * min(1.8, seconds / 3))
    pcm = array.array("h", (int(max(-1, min(1, v / peak * 0.7 * min(1.0, (n - i) / fade))) * 32767) for i, v in enumerate(mix)))
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(pcm.tobytes())
