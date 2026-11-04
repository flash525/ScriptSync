"""Scene-by-scene player for the review screen (Streamlit custom component, v2 API).

While the voice-over plays, the image switches at every part boundary and the script text of the
current part is shown. Buttons move a boundary to the current playback time; those edits are sent
back to Python as an ``edit`` trigger: {"boundary": index, "time": seconds, "playing": bool}.
"""

from __future__ import annotations

from typing import Any, Optional

import streamlit as st

from .models import Timeline
from .preview import PreviewAssets, file_url

CSS = r"""
.ss { font-family: inherit; color: inherit; outline: none; }
.ss .stage { position: relative; background: #000; border-radius: 10px; overflow: hidden;
  margin: 0 auto; max-height: 62vh; }
.ss .stage img { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: contain; }
.ss .badge { position: absolute; left: 12px; top: 10px; background: rgba(0,0,0,.65); color: #fff;
  padding: 4px 10px; border-radius: 999px; font-size: 13px; font-weight: 600; }
.ss .badge.review { background: #b45309; }
.ss .caption { margin: 12px 2px 4px; min-height: 3.2em; }
.ss .caption .label { font-size: 12px; text-transform: uppercase; letter-spacing: .06em; opacity: .65; }
.ss .caption .text { font-size: 17px; line-height: 1.45; margin: 4px 0 0; }
.ss .controls { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin: 8px 0; }
.ss button { font: inherit; font-size: 14px; border: 1px solid rgba(128,128,128,.45); background: transparent;
  color: inherit; border-radius: 8px; padding: 6px 12px; cursor: pointer; }
.ss button:hover:not(:disabled) { border-color: #ff4b4b; color: #ff4b4b; }
.ss button:disabled { opacity: .35; cursor: default; }
.ss button.play { background: #ff4b4b; border-color: #ff4b4b; color: #fff; min-width: 84px; }
.ss button.play:hover { color: #fff; filter: brightness(1.08); }
.ss .time { font-variant-numeric: tabular-nums; font-size: 14px; opacity: .8; margin: 0 6px; }
.ss .spacer { flex: 1; }
.ss .bar { position: relative; height: 26px; border-radius: 6px; overflow: hidden; cursor: pointer;
  display: flex; background: rgba(128,128,128,.15); }
.ss .bar .seg { height: 100%; border-right: 1px solid rgba(255,255,255,.55); background: rgba(128,128,128,.35);
  font-size: 11px; display: flex; align-items: center; justify-content: center; overflow: hidden; white-space: nowrap; }
.ss .bar .seg:nth-child(even) { background: rgba(128,128,128,.22); }
.ss .bar .seg.review { background: rgba(245,158,11,.55); }
.ss .bar .seg.edited { background: rgba(59,130,246,.45); }
.ss .bar .seg.current { background: #ff4b4b; color: #fff; }
.ss .bar .head { position: absolute; top: 0; bottom: 0; width: 2px; background: currentColor; pointer-events: none; }
.ss .strip { display: flex; gap: 8px; overflow-x: auto; padding: 10px 2px 6px; scroll-behavior: smooth; }
.ss .card { flex: 0 0 132px; border: 2px solid transparent; border-radius: 8px; cursor: pointer;
  background: rgba(128,128,128,.12); padding: 4px; font-size: 12px; }
.ss .card img { width: 100%; aspect-ratio: var(--ar); object-fit: contain; background: #000; border-radius: 5px; display: block; }
.ss .card .meta { display: flex; justify-content: space-between; margin-top: 3px; opacity: .85; }
.ss .card.review { border-color: rgba(245,158,11,.8); }
.ss .card.current { border-color: #ff4b4b; }
.ss .hint { font-size: 12px; opacity: .6; margin-top: 4px; }
"""

JS = r"""
function fmt(t) {
  t = Math.max(0, t || 0);
  const m = Math.floor(t / 60), s = t - m * 60;
  return m + ":" + (s < 10 ? "0" : "") + s.toFixed(1);
}

function build(root) {
  const el = document.createElement("div");
  el.className = "ss";
  el.tabIndex = 0;
  el.innerHTML = `
    <div class="stage"><img class="frame" alt=""><div class="badge"></div></div>
    <div class="caption"><div class="label"></div><p class="text"></p></div>
    <div class="controls">
      <button data-a="prev" title="Previous scene">⏮ Prev</button>
      <button data-a="play" class="play">▶ Play</button>
      <button data-a="next" title="Next scene">Next ⏭</button>
      <span class="time"></span>
      <span class="spacer"></span>
      <button data-a="mark-this" title="Move the start of the scene you are watching to this moment">⟵ This scene starts here</button>
      <button data-a="mark-next" title="Start the next scene at this moment">Next scene starts here ⟶</button>
    </div>
    <div class="bar"><div class="head"></div></div>
    <div class="strip"></div>
    <div class="hint">Space = play / pause · ← → = 2 seconds · click the bar or a scene to jump · orange = check this scene · blue = edited</div>
    <audio preload="auto"></audio>`;
  root.appendChild(el);

  const q = (s) => el.querySelector(s);
  const p = {
    el, audio: q("audio"), img: q("img.frame"), badge: q(".badge"), label: q(".caption .label"),
    text: q(".caption .text"), time: q(".time"), bar: q(".bar"), head: q(".bar .head"), strip: q(".strip"),
    playBtn: q('[data-a="play"]'), scenes: [], current: -1, duration: 0, resumeToken: null, send: null,
  };

  p.sceneAt = (t) => {
    const s = p.scenes;
    let lo = 0, hi = s.length - 1, ans = 0;
    while (lo <= hi) { const mid = (lo + hi) >> 1; if (s[mid].start <= t + 1e-4) { ans = mid; lo = mid + 1; } else hi = mid - 1; }
    return ans;
  };

  p.show = (i) => {
    if (!p.scenes.length) return;
    const sc = p.scenes[i];
    if (i !== p.current || p.img.getAttribute("src") !== sc.img) {
      p.img.src = sc.img;
      p.badge.textContent = "Scene " + sc.label + (sc.review ? "  ·  check this" : "");
      p.badge.classList.toggle("review", !!sc.review);
      p.label.textContent = "Scene " + sc.label + "  ·  " + fmt(sc.start) + " – " + fmt(sc.end)
        + "  ·  confidence " + Math.round(sc.conf * 100) + "%";
      p.text.textContent = sc.text;
      p.bar.querySelectorAll(".seg").forEach((n, k) => n.classList.toggle("current", k === i));
      p.strip.querySelectorAll(".card").forEach((n, k) => n.classList.toggle("current", k === i));
      const card = p.strip.children[i];
      if (card) p.strip.scrollLeft = card.offsetLeft - p.strip.clientWidth / 2 + card.clientWidth / 2;
      p.current = i;
    }
    q('[data-a="mark-this"]').disabled = i === 0;
    q('[data-a="mark-next"]').disabled = i >= p.scenes.length - 1;
  };

  p.tick = () => {
    const t = p.audio.currentTime;
    p.time.textContent = fmt(t) + " / " + fmt(p.duration);
    p.head.style.left = (100 * t / (p.duration || 1)) + "%";
    p.show(p.sceneAt(t));
  };
  const loop = () => { p.tick(); if (!p.audio.paused) requestAnimationFrame(loop); };

  p.seek = (t) => { p.audio.currentTime = Math.min(Math.max(0, t), p.duration); p.tick(); };
  p.audio.addEventListener("play", () => { p.playBtn.textContent = "⏸ Pause"; requestAnimationFrame(loop); });
  p.audio.addEventListener("pause", () => { p.playBtn.textContent = "▶ Play"; p.tick(); });
  p.audio.addEventListener("seeked", p.tick);
  p.audio.addEventListener("loadedmetadata", p.tick);

  const mark = (boundary) => {
    if (!p.send || boundary < 1 || boundary >= p.scenes.length) return;
    p.send("edit", { boundary, time: p.audio.currentTime, playing: !p.audio.paused, nonce: Date.now() });
  };

  el.addEventListener("click", (e) => {
    const b = e.target.closest("button");
    if (!b) return;
    const a = b.dataset.a, i = p.current;
    if (a === "play") p.audio.paused ? p.audio.play() : p.audio.pause();
    else if (a === "prev") p.seek(p.audio.currentTime - p.scenes[i].start > 1.0 ? p.scenes[i].start : p.scenes[Math.max(0, i - 1)].start);
    else if (a === "next" && i + 1 < p.scenes.length) p.seek(p.scenes[i + 1].start);
    else if (a === "mark-this") mark(i);
    else if (a === "mark-next") mark(i + 1);
  });
  p.bar.addEventListener("click", (e) => {
    const r = p.bar.getBoundingClientRect();
    p.seek((e.clientX - r.left) / r.width * p.duration);
  });
  p.strip.addEventListener("click", (e) => {
    const card = e.target.closest(".card");
    if (card) p.seek(p.scenes[+card.dataset.i].start + 0.001);
  });
  el.addEventListener("keydown", (e) => {
    if (e.code === "Space") { e.preventDefault(); p.audio.paused ? p.audio.play() : p.audio.pause(); }
    else if (e.code === "ArrowLeft") { e.preventDefault(); p.seek(p.audio.currentTime - 2); }
    else if (e.code === "ArrowRight") { e.preventDefault(); p.seek(p.audio.currentTime + 2); }
  });

  p.update = (d) => {
    p.scenes = d.scenes;
    p.duration = d.duration;
    const ar = d.width + " / " + d.height;
    q(".stage").style.aspectRatio = ar;
    q(".stage").style.maxWidth = "calc(62vh * " + (d.width / d.height) + ")";
    el.style.setProperty("--ar", ar);

    const bar = p.bar;
    bar.querySelectorAll(".seg").forEach((n) => n.remove());
    const strip = p.strip;
    strip.innerHTML = "";
    d.scenes.forEach((sc, k) => {
      const seg = document.createElement("div");
      seg.className = "seg" + (sc.review ? " review" : "") + (sc.edited ? " edited" : "");
      seg.style.flex = "0 0 " + (100 * (sc.end - sc.start) / d.duration) + "%";
      seg.textContent = sc.label;
      seg.title = "Scene " + sc.label + " · " + fmt(sc.start);
      bar.insertBefore(seg, p.head);

      const card = document.createElement("div");
      card.className = "card" + (sc.review ? " review" : "");
      card.dataset.i = k;
      card.innerHTML = `<img loading="lazy" alt=""><div class="meta"><b></b><span></span></div>`;
      card.querySelector("img").src = sc.img;
      card.querySelector("b").textContent = (sc.review ? "⚠ " : "") + sc.label;
      card.querySelector("span").textContent = fmt(sc.start);
      strip.appendChild(card);
    });
    d.scenes.forEach((sc) => { const im = new Image(); im.src = sc.img; });  // preload for instant switching

    const resume = () => {
      if (d.resume && d.resume.token !== p.resumeToken) {
        p.resumeToken = d.resume.token;
        p.audio.currentTime = d.resume.time;
        if (d.resume.playing) p.audio.play().catch(() => {});
      }
      p.current = -1;
      p.tick();
    };
    if (p.audio.getAttribute("src") !== d.audio) {
      p.audio.src = d.audio;
      p.audio.addEventListener("loadedmetadata", resume, { once: true });
    } else resume();
  };
  return p;
}

export default function (component) {
  const { data, parentElement, setTriggerValue } = component;
  let p = parentElement.__scriptsyncPlayer;
  if (!p || !p.el.isConnected) {
    p = build(parentElement);
    parentElement.__scriptsyncPlayer = p;
  }
  p.send = setTriggerValue;
  if (data) p.update(data);
}
"""

_component = st.components.v2.component("scriptsync_scene_player", css=CSS, js=JS)


def scene_player(timeline: Timeline, assets: PreviewAssets, static_serving: bool,
                 resume: Optional[dict[str, Any]] = None, key: str = "scene_player") -> Optional[dict[str, Any]]:
    """Render the player; return an edit event ({"boundary", "time", "playing"}) or None."""
    frame_urls = {path: file_url(frame, static_serving) for path, frame in assets.frames.items()}
    scenes = [{
        "label": f"{s.part_index}" + (f".{s.sub_index + 1}" if s.sub_index else ""),
        "start": s.start,
        "end": s.end,
        "img": frame_urls[s.image_path],
        "text": s.text,
        "conf": s.confidence,
        "review": s.needs_review,
        "edited": "edited in review" in s.note,
    } for s in timeline.segments]
    data = {
        "audio": file_url(assets.audio, static_serving),
        "duration": timeline.duration,
        "width": assets.width,
        "height": assets.height,
        "scenes": scenes,
        "resume": resume,
    }
    result = _component(key=key, data=data, on_edit_change=lambda: None)
    return getattr(result, "edit", None)
