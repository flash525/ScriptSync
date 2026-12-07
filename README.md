# ScriptSync

ScriptSync places numbered images on a video timeline so that each one matches the voice-over. It then exports the result as a **CapCut project**, or as a finished **MP4** if the CapCut export doesn't work.

You give it three things:

- a voice-over (`.mp3`, `.wav` or `.m4a`, any length; it is built for files of about 20 minutes)
- a Word script (`.docx`) split into **Part 1, Part 2, …**
- a folder of images named by number: `1.jpg`, `2.png`, `3.jpeg`, … (image **N** belongs to Part **N**)

ScriptSync then:

1. transcribes the voice-over offline with word-level timestamps (faster-whisper);
2. finds where each part starts and ends in the audio (fuzzy matching against the script);
3. shows image N for exactly Part N's time range, with no gaps and no overlaps;
4. writes `timeline.json`, which you can review or edit, and `parts.srt`;
5. creates a **new** CapCut draft with the audio track and every image at the right time. If that fails, it renders an MP4 with FFmpeg instead.

Everything runs locally. No API keys are needed. Only the Whisper model is downloaded, once, on first use.

---

## ⭐ Quick start: ScriptSync Studio (Windows, easiest)

ScriptSync Studio is a one-screen app on top of ScriptSync. It adds:

- an optional AI voice-over made from the script (free Microsoft voices: English, Urdu, Hindi);
- a CapCut-style editor with 43 transitions, 33 effects and sound effects/background music;
- undo/redo, and a "Tell AI" box where you type what you want changed.

1. Install **Python 3.12** from <https://www.python.org/downloads/>. During setup, tick **"Add python.exe to PATH"**.
2. Download this project: the green **Code** button → **Download ZIP**. Unzip it to a folder with no special characters, e.g. `D:\ScriptSync`. If you use git instead: `git clone https://github.com/flash525/ScriptSync.git`.
3. Double-click **`Start ScriptSync Studio.bat`**.
   - The **first time** it installs everything, which takes about 10–15 minutes and needs internet.
   - After that it starts in a few seconds.
4. The browser opens at <http://localhost:8504>. Keep the black window open while you use the app; you can minimise it.
5. Upload your voice (or let the app make one from the script), the `.docx` script and the numbered images, then press **Start**.
   - When the video is ready, press **✂️ Edit video** to add transitions, effects and sounds.

**Optional free AI keys** are used for the "AI version", AI suggestions and "Tell AI". The normal video and the manual editor work without any keys. To add keys:

1. Copy `.env.example` to `.env` in the same folder.
2. Paste one or more free keys into `.env`. A [Gemini key](https://aistudio.google.com/apikey) or a [Groq key](https://console.groq.com/keys) is enough.
3. Never share your `.env` file.

**More sounds (optional):** the app has 16 built-in cinematic sounds (whooshes, riser, boom, heartbeat, drone, …). To add your own sound library, put a `catalog.json` library in a `sound-library` folder next to the app, or set `SCRIPTSYNC_SOUND_LIB`.

---

## 1. Installation

### Python
Install **Python 3.10 or newer** from python.org. On Windows, tick *"Add python.exe to PATH"* during setup.

```powershell
git clone https://github.com/muhammadikram56/Single-Click-Video-Editor-.git
cd Single-Click-Video-Editor-
python -m venv .venv
.\.venv\Scripts\activate            # macOS/Linux: source .venv/bin/activate
pip install -e ".[ui]"              # or: pip install -r requirements.txt
```

### FFmpeg
You don't need to install anything extra. ScriptSync uses `ffmpeg` from your PATH if it finds one; otherwise it uses the copy bundled with the `imageio-ffmpeg` package. To install a system copy anyway:

* Windows: `winget install Gyan.FFmpeg`
* macOS: `brew install ffmpeg`

### Check your setup
```powershell
scriptsync doctor
```
This shows the FFmpeg version, whether Whisper will run on the GPU or CPU, the pyJianYingDraft version, your CapCut version, and the CapCut drafts folder it detected.

### GPU (optional)
If you have an NVIDIA GPU with CUDA 12 and cuDNN 9, transcription uses it automatically (float16). Otherwise it runs on the CPU with int8 quantization.

---

## 2. Preparing your files

### Script (`.docx`)
Put each part under a heading line:

```
Part 1:
The ocean covers most of the planet...

Part 2:
Clouds form when water vapour cools...
```

* These headings are recognised, upper or lower case: `Part 1`, `Part 1:`, `PART 1 -`, `Scene 1`, `Section 1`, `Chapter 1`. A bare `1.` or `1)` at the start of a line counts only when it is the next expected number, so a numbered list inside a part is not mistaken for a heading.
* The text can be on the same line (`Part 3: Rain falls…`) or on the lines below.
* Lines before `Part 1` (a title, for example) are ignored.
* The heading itself is never matched against the audio.
* Other layouts:
  * `--parts-mode paragraph`: every paragraph is one part.
  * `--parts-mode separator --separator "---"`: parts are separated by a line containing only `---`.
* Write the script exactly as it is spoken. Small differences such as typos, skipped words or "vapour" vs "vapor" are fine.
* Urdu, Hindi and Arabic text, including right-to-left scripts, is normalized correctly.

### Images
* Name images by part number: `1.jpg`, `02.png`, `img_3.jpeg`, `Image 4.webp` and `scene-5.bmp` all work. The **last number** in the name is used.
* Images are sorted numerically, so `10` comes after `9`.
* To show **several images in one part**, name them `3_a.jpg`, `3_b.jpg`, … The part's time is split evenly between them.
* Missing images, extra images (with no matching part) and duplicates (for example `2.jpg` and `2 (1).jpg`) are reported.
* `--missing-image` decides what happens when a part has no image:
  * `previous` (default): keep showing the previous image.
  * `black`: show a black frame.
  * `error`: stop.

---

## 3. Usage

### One command: align and export to CapCut
```powershell
scriptsync run --audio voice.mp3 --script script.docx --images .\images --language en --out .\output --export capcut
```
The first time you export to CapCut, ScriptSync asks you to confirm the drafts folder and remembers your answer in `~/.scriptsync/state.yaml`. Open CapCut afterwards (restart it if it was running) and the new project appears as `ScriptSync_<audio name>_<date>_<time>`.

### Review first, export later
```powershell
scriptsync align  --audio voice.mp3 --script script.docx --images .\images --out .\output
# check the table: parts flagged "!" have low confidence; edit output\timeline.json if needed
scriptsync export .\output\timeline.json --target capcut     # or mp4, srt
```
`export` never re-transcribes. If an edit you make leaves small gaps or overlaps, they are repaired automatically: each image runs until the next one starts.

### Website (recommended)
On Windows, double-click **`Start ScriptSync.bat`** (it opens http://localhost:8502), or run `scriptsync ui` on any system (it opens http://localhost:8501). Keep the terminal window open while you use it.

1. **Upload** the voice-over, the script and all the images, then press **Match images to the voice**.
2. **Scene player:** press **Play**. Each image appears exactly while its script part is spoken, and the current script line is shown under the image.
   * Click the coloured bar or a scene card to jump to that point. Space plays/pauses, and the ← → keys jump 2 seconds.
   * Scenes in orange need checking; scenes in blue have been edited.
   * If an image changes too early or too late, pause at the right moment and press **This scene starts here** or **Next scene starts here**. The change is saved immediately.
3. **Scene list:** a table where you can type exact start/end times or choose a different image for any scene.
4. Press **Export to CapCut** (or **Render MP4** / **Export SRT**).

Each upload gets its own folder in `output\`. Reopen it later with **Open a saved project** in the sidebar.

### Common flags
| Flag | Meaning |
|---|---|
| `--language en` | Voice-over language (`en`, `ur`, `hi`, `ar`, … or `auto`). |
| `--model medium` | Whisper model: `tiny`, `base`, `small`, `medium` (default), `large-v3`. For English, `small.en` or `medium.en` are faster and just as accurate. |
| `--parts-mode heading` | `heading`, `paragraph` or `separator`. |
| `--confidence-threshold 0.7` | Parts below this confidence are flagged for review. |
| `--fit-mode fit` | `fit` (black bars), `fill` (crop) or `blur-background`. |
| `--resolution 1920x1080` | Use `1080x1920` for vertical 9:16 video. |
| `--transitions / --no-transitions` | Cross-dissolve between images (CapCut). Off by default. |
| `--zoom` / `--subtitles` | Ken Burns zoom / subtitle track (CapCut). Off by default. |
| `--capcut-drafts-dir PATH` | CapCut drafts folder. |
| `--start-at-first-word` | Part 1 starts at the first spoken word instead of 0:00. |
| `--missing-image previous` | `previous`, `black` or `error`. |
| `--register` | Also add the draft to CapCut's project list (see Troubleshooting). |

All settings can also go in a `config.yaml`; see [config.example.yaml](config.example.yaml). Command-line flags override environment variables (`SCRIPTSYNC_MODEL=small.en`) and `.env`, which override `config.yaml`.

### Outputs (in `--out`)
| File | What it is |
|---|---|
| `timeline.json` | Every segment: part, start, end, image, confidence, text, needs_review. You can edit it by hand. |
| `parts.srt` | One subtitle per part, importable into any editor. |
| `<audio>.mp4` / `<audio>.srt` | Written by the MP4 export or the fallback. |
| `<audio file>.<model>.<lang>.words.json` | Transcript cache, saved **next to the audio**. Delete it to force a new transcription. |

---

## 4. Quick start with the sample

The `samples/` folder contains a 34-second voice-over, a 5-part script and 5 coloured images:

```powershell
scriptsync run --audio samples\voice.wav --script samples\script.docx --images samples\images --model base.en --export mp4 --out output
```
Open `output\voice.mp4`: each coloured number appears exactly while its sentence is spoken. To regenerate the samples (they use the offline Windows/macOS text-to-speech voice), run `python samples/make_samples.py`.

---

## 5. Changing the CapCut drafts folder

* Find it in CapCut: **Settings → Draft location** (shown under *Global settings → Save to*).
* Defaults that are detected automatically:
  * Windows: `%LOCALAPPDATA%\CapCut\User Data\Projects\com.lveditor.draft`
  * macOS: `~/Movies/CapCut/User Data/Projects/com.lveditor.draft`
* To change it for one run, use `--capcut-drafts-dir "D:\CapCut Drafts"`.
* To change it permanently, set `capcut_drafts_dir:` in `config.yaml`, or delete `~/.scriptsync/state.yaml` and you'll be asked again.

ScriptSync **never modifies or overwrites existing projects**. Every export creates a new folder with a unique, timestamped name. If an export fails part-way, only that new folder is deleted. By default the audio and images are copied into the draft (`ScriptSync_media/`), so moving the originals later doesn't break the project.

---

## 6. How alignment works

1. The transcript and the script are normalized: Unicode NFKC, lowercase, punctuation removed, apostrophes dropped (`don't` → `dont`), and non-Latin letters and combining marks kept.
2. The parts are processed **in order**, and the search **never goes backwards**. For each part, a window of 75 to 125% of the part's word count slides over the transcript, starting where the previous part ended, and each position is scored with rapidfuzz. A small distance penalty stops a phrase that repeats later in the audio from pulling the match forward.
3. **Anchors**: the first and last 8 words of the part are matched separately to pin down exact boundaries. A stutter at the start ("Rivers Rivers carry…") is included in the part.
4. **Confidence** (0 to 1) combines the start-anchor, end-anchor and whole-span scores, and is reduced when the matched span is much longer or shorter than the part. Parts below the threshold (default 0.70) are flagged.
5. A part the narrator **skipped** is detected (the next part fits that spot better), and its boundaries are interpolated from its neighbours by word count. It is then flagged.
6. Start times are forced to increase strictly. Each part ends exactly where the next one starts, and the last part ends at the audio duration.
7. Optional: `--whisperx` refines each start time with WhisperX forced alignment of the script text (`pip install whisperx`; this downloads PyTorch, which is large).

Times are converted to CapCut microseconds **once per boundary**, and the same integer is shared by both neighbouring segments, so rounding can never create gaps. The MP4 export snaps boundaries to video frames.

---

## 7. Known limitations

* **CapCut format changes.** The draft is written with pyJianYingDraft 0.3.0. It has been tested to produce valid drafts, but CapCut changes its format often. As of CapCut 9.6, `draft_content.json` is still plain JSON, which this approach needs. If a future CapCut version encrypts drafts or refuses to open them, use the MP4 export or `parts.srt`.
* **CapCut must be restarted** to see a new draft. A few versions only list drafts that are in their index; see `--register` below.
* **Numbers and abbreviations** read differently from how they are written ("twenty" vs "20", "Dr." vs "doctor") lower the confidence slightly. This is usually harmless.
* **Large changes made while recording** (ad-libbed paragraphs, reordered parts) cause interpolated or low-confidence parts. Fix them in the review screen.
* **Transcription speed.** Whisper `medium` on a CPU takes roughly 0.5 to 1× real time (10 to 20 minutes for a 20-minute file). `small.en` is about 3× faster with nearly the same alignment quality, and a GPU is much faster. The transcript is cached, so reruns are instant.
* **CapCut effects.** Transitions and zoom are applied only in the CapCut export. The MP4 fallback uses plain cuts.
* **OCR fallback** (`ocr_fallback: true`) needs Tesseract installed plus `pip install pytesseract`.

---

## 8. Troubleshooting

| Problem | Fix |
|---|---|
| `Could not find any parts` | Your headings aren't recognised. Check they read `Part 1:` etc., or use `--parts-mode paragraph`. |
| `not a valid .docx` | Re-save the file from Word as *Word Document (.docx)*. Old `.doc` files aren't supported. |
| `FFmpeg was not found` | Run `pip install imageio-ffmpeg`, or install FFmpeg and open a new terminal. |
| Many parts flagged | Check `--language`. Try a bigger model (`--model medium.en` or `large-v3`), and check the script matches the recording. |
| The first image starts too early or too late | By default Part 1 starts at 0:00. Use `--start-at-first-word` to start it at the first spoken word instead. |
| Draft doesn't appear in CapCut | Restart CapCut. Check `scriptsync doctor` shows the folder CapCut uses (*Settings → Draft location*). If it still doesn't appear, **close CapCut** and export again with `--register`: this adds the draft to CapCut's `root_meta_info.json`, after saving a timestamped backup next to it. |
| CapCut export failed | The error names the pyJianYingDraft and CapCut versions, and an MP4 is rendered automatically. Report both versions when asking for help. |
| `TypeError: open() got an unexpected keyword argument 'metadata_errors'` | PyAV is too new for faster-whisper. Run `pip install "av==15.1.0"`. |
| Slow first run | The Whisper model is downloading (`medium` is about 1.5 GB). Later runs use the local copy. |
| Windows symlink warning from Hugging Face | Harmless. ScriptSync suppresses it. |

---

## 9. Development

```powershell
pip install -e ".[ui,dev]"
pytest                       # all tests (the integration test transcribes samples/ with base.en)
pytest -m "not integration"  # fast unit tests only
```

Project layout:

```
scriptsync/
  cli.py            Typer CLI (run, align, export, ui, doctor)
  config.py         defaults + config.yaml / .env / env vars
  models.py         Part, Word, PartMatch, Segment, Timeline (pydantic)
  text.py           Unicode-aware normalization
  script_parser.py  docx -> parts (heading / paragraph / separator)
  transcriber.py    faster-whisper with word timestamps + JSON cache
  aligner.py        sequential fuzzy alignment with anchors and confidence
  images.py         numbered image scan, mapping report, frame rendering
  timeline.py       build / validate / repair timeline, microsecond conversion
  pipeline.py       orchestration shared by CLI and UI
  media.py          ffmpeg discovery, audio duration
  exporters/        capcut.py, ffmpeg_render.py, srt.py
  review_ui.py      Streamlit review screen
  scene_player.py   scene-by-scene player component for the review screen
  preview.py        browser-friendly audio and frames for the player
tests/              unit, CLI, UI and integration tests
samples/            short sample project + generator
```

---

## License

[MIT](LICENSE). ScriptSync is an independent project and is not affiliated with CapCut.
