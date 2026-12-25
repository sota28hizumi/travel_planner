# 紹介動画の作り方

AivisSpeech を起動し、Playwright の入った Python で、リポジトリの直下から順に実行する。ふだんの `data/` は使わず、作業フォルダの一時DBで動く。

```powershell
$W = "$env:TEMP\intro_video"
python tools\intro_video\tts.py $W        # 台本（script.py）を読み上げる
python tools\intro_video\seed.py $W       # デモデータを作る
python tools\intro_video\record.py $W     # 画面を操作して録画する（末尾に場面名を付けると、その場面だけ）
python tools\intro_video\compose.py $W docs\video
```

デモの旅は 2027-01-09 からの2日間。天気予報は16日先までなので、撮り直すときは `seed.py`・`record.py`・`photos.py` の日付を近い日に直す。
