# Cloud par video banana (laptop band ho sakta hai)

## Kaise chalta hai
1. **ScriptSync** bilkul pehle ki tarah video banata hai (us ka code nahi badla).
2. **Enhancer** saath saath sirf dekhta rehta hai: kya ban gaya, kya baqi hai. Woh kuch nahi chhedta.
   Status `output/enhancer_status.json` aur GitHub Actions ke log mein nazar aata hai.
3. Video **poori tayyar** ho jaye to AI us video ko dekhta hai (har scene ki tasveer + script) aur faisla karta hai:
   transition, zoom in/out, pan, punch-in, pop, shake, color look.
4. Code yeh effects laga kar **enhanced video** render karta hai.
5. Dono videos (original + enhanced), subtitles aur report **GitHub Releases** mein aa jati hain.

Sab kuch GitHub ke servers par hota hai. Laptop par kuch nahi chalta.

## Nayi video kaise dein
GitHub par repo kholein → **Add file → Upload files** → yeh folder upload karein:

```
jobs/<video-ka-naam>/
    voice.mp3            (ya wav/m4a — 25 MB se chhoti behtar: mp3 use karein)
    script.docx          (numbered parts)
    images/1.png, 2.png, ...
    settings.txt         (optional: model=small  lang=ur   — Urdu/Hindi ke liye)
```
Commit karte hi kaam shuru. Actions tab mein progress, Releases mein tayyar video.
Dobara chalana ho: Actions → "Make video (cloud)" → Run workflow → job ka naam.

## AI models (free, khud badalte hain)
`enhancer/models.yaml` — pehle tasveer dekhne wale models (Gemini, Mistral, Zhipu GLM-4V, SiliconFlow Qwen-VL,
Cloudflare Llama-4, OpenRouter Gemma), phir sirf text wale (Qwen, DeepSeek, ERNIE, GPT-OSS).
Koi model fail ya limit khatam → agla. Sab fail → rules se edit (video phir bhi banti hai).
Keys repo ke **Settings → Secrets → Actions** mein hain.

## Laptop par (optional)
```
python -m enhancer enhance --out <scriptsync output folder>
```
