"""Edit styles: how far the AI may go.

"subtle" is the default: keeps the original look (no colour change, no vignette),
slow continuous camera moves that never crop the subject out, mostly cuts and soft
crossfades. The AI decides WHERE and WHICH; the style limits HOW MUCH.
"""

STYLES = {
    "subtle": {
        "label": "Subtle — clean, professional (recommended)",
        "zoom": (0.035, 0.075),          # total zoom change over a scene (3.5% .. 7.5%)
        "motions": ["zoom_in", "zoom_out", "pan_left", "pan_right", "drift"],
        "transitions": ["cut", "crossfade", "dip_black"],
        "seconds": {"crossfade": 0.45, "dip_black": 0.9},
        "dip_share": 0.12,               # at most this share of scenes may dip to black
        "punch": 0.03, "punch_gap": 18.0, "punch_secs": (0.35, 1.2, 0.9),
        "pop": 0.0, "shake": 0.0, "grade": 0.0, "vignette": 0.0,
    },
    "cinematic": {
        "label": "Cinematic — deeper moves, film feel",
        "zoom": (0.05, 0.11),
        "motions": ["zoom_in", "zoom_out", "pan_left", "pan_right", "pan_up", "pan_down", "push_in_fast", "drift"],
        "transitions": ["cut", "crossfade", "dip_black", "zoom_through", "flash"],
        "seconds": {"crossfade": 0.6, "dip_black": 1.0, "zoom_through": 0.5, "flash": 0.3},
        "dip_share": 0.18,
        "punch": 0.045, "punch_gap": 9.0, "punch_secs": (0.25, 0.9, 0.7),
        "pop": 0.0, "shake": 0.5, "grade": 0.5, "vignette": 0.08,
    },
    "energetic": {
        "label": "Energetic — fast, punchy (shorts / reels)",
        "zoom": (0.06, 0.14),
        "motions": ["zoom_in", "zoom_out", "pan_left", "pan_right", "pan_up", "pan_down", "push_in_fast", "drift"],
        "transitions": ["cut", "crossfade", "dip_black", "flash", "slide_left", "slide_right", "wipe", "zoom_through",
                        "whip", "circle"],
        "seconds": {"crossfade": 0.5, "dip_black": 0.7, "flash": 0.3, "slide_left": 0.45, "slide_right": 0.45,
                    "wipe": 0.5, "zoom_through": 0.45, "whip": 0.32, "circle": 0.6},
        "dip_share": 0.2,
        "punch": 0.07, "punch_gap": 3.5, "punch_secs": (0.14, 0.6, 0.6),
        "pop": 1.0, "shake": 1.0, "grade": 1.0, "vignette": 0.12,
    },
}

DEFAULT = "subtle"

# when the AI picks something the style does not allow, use the nearest allowed choice
MOTION_FALLBACK = {"push_in_fast": "zoom_in", "pan_up": "zoom_out", "pan_down": "zoom_in", "static": "drift",
                   "drift": "zoom_in"}
TRANSITION_FALLBACK = {"flash": "crossfade", "slide_left": "cut", "slide_right": "cut", "wipe": "crossfade",
                       "zoom_through": "crossfade", "whip": "cut", "circle": "crossfade", "dip_black": "crossfade"}


def get(name: str | None) -> dict:
    return STYLES.get((name or DEFAULT).lower(), STYLES[DEFAULT])


def fit_motion(m: str, style: dict) -> str:
    seen = set()
    while m not in style["motions"] and m not in seen:
        seen.add(m)
        m = MOTION_FALLBACK.get(m, "zoom_in")
    return m if m in style["motions"] else style["motions"][0]


def fit_transition(t: str, style: dict) -> str:
    seen = set()
    while t not in style["transitions"] and t not in seen:
        seen.add(t)
        t = TRANSITION_FALLBACK.get(t, "crossfade")
    return t if t in style["transitions"] else "cut"
