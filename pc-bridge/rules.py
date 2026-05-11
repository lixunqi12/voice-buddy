"""
Hardcoded keyword rules. Run BEFORE the LLM.

If a rule matches the user's transcript, the bridge skips the LLM call
entirely and either:
  - speaks a fixed reply (Match.text via TTS), and/or
  - tells the client to play a local audio file (Match.play_file).

This file ships with ZERO real rules — it's a hook point for you to add
your own personal triggers. See the commented example at the bottom.

Useful primitives for writing rules:
  - `pypinyin` to do phonetic fuzzy matching (handles Whisper's wild
    Chinese romanization variants — same sound, different characters)
  - `is_confirm` / `is_cancel` for voice confirmation flows
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable, Optional


@dataclass
class Match:
    text: str = ""                   # if set, TTS this short reply
    play_file: Optional[str] = None  # absolute path for client to play (any
                                     # format ffmpeg can decode: mp3/m4a/wav/...)


# ============================================================
# Add your rules here. Each rule is a function taking the
# Whisper transcript string and returning either a `Match` or
# `None` (fall through to LLM).
# ============================================================
RULES: list[Callable[[str], Optional[Match]]] = []


def match(transcript: str) -> Optional[Match]:
    """Return the first matching rule's action, or None for fall-through to LLM."""
    for rule in RULES:
        m = rule(transcript)
        if m:
            return m
    return None


# ============================================================
# Auto-load private rules from `rules_local.py` if it exists.
# That file is .gitignored so personal triggers never get committed.
# Just create pc-bridge/rules_local.py with `RULES = [my_rule, ...]`.
# ============================================================
try:
    import rules_local  # type: ignore
    extra = getattr(rules_local, "RULES", [])
    if extra:
        RULES.extend(extra)
        print(f"[rules] loaded {len(extra)} rule(s) from rules_local.py")
except ImportError:
    pass


# ============================================================
# Confirm / cancel detection (used by the tool-calling layer)
# ============================================================
_CONFIRM_RE = re.compile(
    r"^\s*(?:确认|确定|可以|好的?|是的?|对的?|没问题|行|嗯+|yes|y|ok|okay|sure|do it|go(?: ahead)?)"
    r"[\s,.。!！?？]*\s*$",
    re.I,
)
_CANCEL_RE = re.compile(
    r"^\s*(?:取消|不要?|不用|算了|停|否|cancel|stop|no|n|nope|abort)"
    r"[\s,.。!！?？]*\s*$",
    re.I,
)


def is_confirm(transcript: str) -> bool:
    return bool(_CONFIRM_RE.match(transcript.strip()))


def is_cancel(transcript: str) -> bool:
    return bool(_CANCEL_RE.match(transcript.strip()))


# ============================================================
# Example rule (commented). Uncomment to enable, or adapt to your needs.
# ============================================================
#
# import os
# from pathlib import Path
# from pypinyin import pinyin, Style
#
# _AUDIO_DIR = Path(os.environ.get("MY_AUDIO_DIR", "."))
# _idx = [0]
#
# def _to_pinyin(text: str) -> str:
#     return "".join(p[0] for p in pinyin(text, style=Style.NORMAL)).lower()
#
# def _try_my_trigger(transcript: str) -> Optional[Match]:
#     """When user says a specific phrase (any phonetic variant), cycle through
#     numbered .m4a files in MY_AUDIO_DIR."""
#     py = _to_pinyin(transcript)
#     if "yourphonetictrigger" not in py:
#         return None
#     files = sorted([p for p in _AUDIO_DIR.glob("*.m4a")
#                     if re.match(r"^\d+$", p.stem)],
#                    key=lambda p: int(p.stem))
#     if not files:
#         return Match(text="没找到音频文件")
#     i = _idx[0] % len(files)
#     _idx[0] = (i + 1) % len(files)
#     return Match(play_file=str(files[i]))
#
# RULES.append(_try_my_trigger)
