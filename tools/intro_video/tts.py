# AivisSpeech（起動しておく）で台本を読み上げ、1文ずつ wav に保存する
#   python tools\intro_video\tts.py <作業フォルダ>
import json
import os
import sys
import urllib.parse
import urllib.request
import wave
from concurrent.futures import ThreadPoolExecutor

from script import LINES, SPEAKER, SPEED

BASE = "http://127.0.0.1:10101"
out = os.path.join(sys.argv[1], "voice")
os.makedirs(out, exist_ok=True)


def post(path, body=None, **q):
    req = urllib.request.Request(f"{BASE}{path}?{urllib.parse.urlencode(q)}", method="POST",
                                 data=json.dumps(body).encode() if body else b"", headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return r.read()


def voice(i):
    """1文を作る。文と設定が前と同じなら、前の音声をそのまま使う"""
    scene, text, read = LINES[i]
    path, memo = os.path.join(out, f"{i:02}.wav"), os.path.join(out, f"{i:02}.json")
    want = [read or text, SPEAKER, SPEED]
    if not (os.path.exists(path) and os.path.exists(memo) and json.load(open(memo, encoding="utf-8"))["want"] == want):
        q = json.loads(post("/audio_query", text=want[0], speaker=SPEAKER))
        q.update(speedScale=SPEED, outputSamplingRate=44100, outputStereo=False, prePhonemeLength=0.05, postPhonemeLength=0.1)
        with open(path, "wb") as f:
            f.write(post("/synthesis", q, speaker=SPEAKER))
        kana = "/".join("".join(m["text"] for m in a["moras"]) for a in q["accent_phrases"])
        json.dump({"want": want, "kana": kana}, open(memo, "w", encoding="utf-8"), ensure_ascii=False)
    with wave.open(path) as w:
        return f"{i:02} {scene:10} {w.getnframes() / w.getframerate():5.2f}s {json.load(open(memo, encoding='utf-8'))['kana']}"


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    with ThreadPoolExecutor(2) as ex:
        print("\n".join(ex.map(voice, range(len(LINES)))))
