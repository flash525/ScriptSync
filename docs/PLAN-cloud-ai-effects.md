# ScriptSync (Flash525) — Cloud + AI effects plan

Date: 2026-11-28. Status: plan only, development not started.

## Goal
1. Tool runs in the cloud in the background: upload once, laptop/screen can be closed, finished video comes back.
2. CapCut-style editing (zoom in/out, transitions, camera moves, animations, auto scene transitions, dynamic effects) on the MP4 export.
3. AI decides which effect goes on which scene; free models only, with automatic model switching (same idea as the Flash AI router).
4. Laptop does almost nothing (no Whisper, no rendering, no big files kept).

## What exists today (Flash525 copy = original, unchanged)
- Pipeline: faster-whisper transcription (laptop CPU) -> rapidfuzz alignment of the numbered script -> timeline.json -> export (CapCut draft / MP4 / SRT).
- MP4 export: static images only (FFmpeg concat). No zoom, no transitions, no motion.
- CapCut export: one dissolve transition + one slow zoom-in. CapCut is not installed on this laptop.
- UI: Streamlit; work runs inside the browser session -> stops when the tab/console closes.

## Flash AI voice agent (E:\flash-ai) — what we can reuse
- `backend/app/router.py`: OpenAI-compatible multi-provider router. Picks models by tag + quality, tracks per-minute / per-day free limits, rotates usage, puts a failing model on cooldown and tries the next one (429/5xx/timeout/bad key).
- `backend/providers.yaml`: model catalog (Gemini, Groq, Cerebras, Mistral, OpenRouter auto-free, GitHub Models, HF, Zhipu, SiliconFlow).
- Keys present in `E:\flash-ai\.env`: Gemini, Groq, OpenRouter (free tier), Mistral, GitHub Models, Hugging Face (inference needs credits -> disabled), Cloudflare. Empty: Cerebras, Zhipu, SiliconFlow.
- Deploy plan `docs/DEPLOY.md`: Oracle Cloud Always Free (ARM 4 CPU / 24 GB / 200 GB) + Docker + DuckDNS. Status in that chat: user was adding a card for Oracle sign-up (pending).
- Plan: copy the router into ScriptSync (no dependency on the Flash AI app), add tags `vision` and `director`, same keys via cloud secrets.

## Models checked live on the user's keys (2026-11-28)
Vision (can look at an image):
- Gemini: gemini-3.8-flash, 3.5-flash, 3.5-flash-lite, gemma-4 (free key, daily caps).
- Mistral: mistral-small-latest, mistral-medium-3.5, ministral 3b/8b/14b (vision).
- Cloudflare Workers AI (free daily allowance): llama-4-scout-17b, mistral-small-3.1-24b, llama-3.2-11b-vision, moondream 3.1.
- OpenRouter free: google/gemma-4-26b/31b, nvidia/nemotron-3.5-super-vl.
Text "director" (script -> effect plan JSON), incl. Chinese:
- Groq: qwen/qwen3.8-27b (Alibaba), gpt-oss-120b/20b.
- GitHub Models: deepseek-v3, deepseek-r1.
- OpenRouter free: baidu/ernie-5.5-flash, nemotron, gemma.
- Possible after free sign-up: Zhipu GLM-4-Flash / GLM-4V-Flash, SiliconFlow Qwen (Chinese; check sign-up rules).
Speech-to-text in the cloud: Groq whisper-large-v3 / v3-turbo (free, much faster and more accurate than small.en on the laptop). Fallback: faster-whisper on the cloud worker.
Image -> real video (Wan 2.2 Alibaba, HunyuanVideo Tencent, CogVideoX Zhipu): need a GPU; only Kaggle free GPU (~30 h/week) is realistic. Optional, later.

## Code vs AI
| Feature | How |
|---|---|
| Zoom in/out, Ken Burns pan, push-in, drift, shake, whip-pan | Code (FFmpeg/Pillow) |
| Transitions (fade, dissolve, slide, wipe, circle, zoom, blur, pixelize ...) | Code (FFmpeg xfade) |
| Animations (pop, bounce, fade-in), animated word captions, color grade, vignette, grain, light leaks | Code |
| Punch-in on stressed words, cuts on pauses / beats | Code (Whisper word timings + audio energy) |
| Final render + audio mux | Code (FFmpeg) |
| WHERE to zoom (subject position in the picture) | AI vision (bounding box) |
| WHICH transition / zoom / animation fits each scene (mood, action, pace) | AI director (LLM on script + image description), rule-based fallback |
| WHICH visual effect (flash for shock, slow drift for calm, shake for action) | AI director picks from our effect list; code applies it |
| 2.5D parallax camera move | Optional: Depth Anything V2 on the cloud worker |
| Background blur | Not needed (user) |

AI only outputs a small JSON "edit plan" per scene; code does all rendering. If every model is out of quota, rules produce the plan -> video is always made.

## Cloud architecture
```
Laptop / phone (browser)
  | upload voice + script.docx + images, press "Make video"  (then close everything)
  v
Storage: Cloudflare R2 (10 GB free) or GitHub Release assets
  v
Job queue + worker (cloud)
  1. Transcribe   Groq Whisper  -> fallback faster-whisper
  2. Align        existing ScriptSync code
  3. Look         vision model per image (subject box, mood, shot type)   [router]
  4. Direct       LLM -> edit plan JSON per scene                          [router, rules fallback]
  5. Render       FFmpeg effects engine -> MP4 (+ SRT, + CapCut draft optional)
  6. Deliver      upload MP4, notify phone (Telegram bot / ntfy, free)
  v
Download finished video whenever convenient
```
Where the worker runs (all free):
| Platform | Use | Limits |
|---|---|---|
| Oracle Cloud Always Free (ARM 4 CPU / 24 GB / 200 GB) | Main home: always-on web UI + queue + worker (Docker) — same server as Flash AI | Card verification at sign-up; ARM capacity sometimes busy |
| GitHub Actions (private repo) | Start now, no new account: each video = one workflow run | ~2000 min/month on private repos, 6 h per job, 2-CPU runners |
| Hugging Face Space (free CPU) | Backup UI/worker | Sleeps when idle, disk wiped on restart |
| Kaggle (free GPU) | Only for optional heavy AI (image->video, depth) | ~30 GPU h/week, 12 h per run |

## Phases
1. Cloud worker on GitHub Actions + storage + notification (works without Oracle).
2. Effects engine in MP4 export (code only) + effect presets, preview in UI.
3. Model router (from Flash AI) + Groq Whisper + vision "look" + AI director with rule fallback.
4. Move UI + queue to Oracle (always-on) when the account is ready; Actions stays as backup.
5. Optional: depth parallax, Kaggle GPU image-to-video.
