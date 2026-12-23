"""Conservative screenplay parser for multi-character narration."""
from __future__ import annotations
import re
import unicodedata
from dataclasses import asdict, dataclass

SCENE_RE = re.compile(r"^(?:INT\.|EXT\.|INT/EXT\.|I/E\.|FADE IN:?|FADE OUT\.?|CUT TO:|DISSOLVE TO:)", re.I)
TRANSITION_RE = re.compile(r"^(?:CUT TO BLACK\.?|SMASH CUT TO:|MATCH CUT TO:|END\.)$", re.I)
INLINE_RE = re.compile(r"^([\w][\w ._'-]{0,39}?):\s*(.+)$", re.UNICODE)
PAREN_RE = re.compile(r"^\(([^)]*)\)$")
CUE_SUFFIX_RE = re.compile(r"\s+\((V\.O\.|O\.S\.|CONT'D|CONTINUED|PRE-LAP)\)$", re.I)


def clean_name(value: str) -> str:
    value = re.sub(r"\s+", " ", value.strip())
    return CUE_SUFFIX_RE.sub("", value).strip()


def _is_cue(line: str) -> bool:
    if not line or len(line) > 48 or SCENE_RE.match(line) or TRANSITION_RE.match(line):
        return False
    if line.startswith("(") or line.endswith((".", "?", "!", ",", ";")):
        return False
    if len(line.split()) <= 4 and re.fullmatch(r"[A-Z0-9][A-Z0-9 ._'()-]{0,47}", line) and re.search(r"[A-Z]", line):
        return True
    # Telugu/other non-Latin standalone speaker cues are supported. Consecutive
    # Telugu prose without screenplay formatting remains inherently ambiguous.
    letters = [ch for ch in line if ch.isalpha()]
    non_latin = bool(letters) and all(not unicodedata.name(ch, "").startswith("LATIN ") for ch in letters)
    return non_latin and 1 <= len(line.split()) <= 4 and not re.search(r"[.!?,;:]", line)


@dataclass
class Segment:
    index: int
    kind: str
    speaker: str | None
    text: str
    delivery: str | None = None
    cue: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)


def parse_screenplay(script: str) -> dict:
    if not isinstance(script, str):
        raise TypeError("script must be a string")
    lines = script.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    segments: list[Segment] = []
    speakers: list[str] = []
    active_speaker: str | None = None
    active_cue: str | None = None
    delivery: str | None = None
    dialogue: list[str] = []
    narration: list[str] = []

    def add_speaker(name: str) -> None:
        if name not in speakers:
            speakers.append(name)

    def flush_dialogue() -> None:
        nonlocal dialogue
        text = "\n".join(dialogue).strip()
        if text and active_speaker:
            segments.append(Segment(len(segments) + 1, "dialogue", active_speaker, text, delivery, active_cue))
        dialogue = []

    def flush_narration() -> None:
        nonlocal narration
        text = "\n".join(narration).strip()
        if text:
            segments.append(Segment(len(segments) + 1, "narration", "NARRATOR", text))
            add_speaker("NARRATOR")
        narration = []

    i = 0
    while i < len(lines):
        line = lines[i].strip()
        if not line:
            # In screenplay format a blank line closes the current speaker block.
            # Without this reset, following action prose can be spoken by the actor.
            if active_speaker:
                flush_dialogue()
                active_speaker = None
                active_cue = None
                delivery = None
            elif narration:
                narration.append("")
            i += 1
            continue
        if SCENE_RE.match(line):
            flush_dialogue(); flush_narration()
            active_speaker = None; active_cue = None; delivery = None
            segments.append(Segment(len(segments) + 1, "scene_heading", None, line))
            i += 1; continue
        if TRANSITION_RE.match(line):
            flush_dialogue(); flush_narration()
            active_speaker = None; active_cue = None; delivery = None
            segments.append(Segment(len(segments) + 1, "transition", None, line))
            i += 1; continue
        inline = INLINE_RE.match(line)
        if inline and _is_cue(inline.group(1)):
            flush_dialogue(); flush_narration()
            active_speaker = clean_name(inline.group(1)); active_cue = None; delivery = None
            add_speaker(active_speaker)
            dialogue.append(inline.group(2).strip()); flush_dialogue()
            active_speaker = None
            i += 1; continue
        paren = PAREN_RE.match(line)
        if paren and (active_speaker or (i + 1 < len(lines) and _is_cue(lines[i + 1].strip()))):
            delivery = paren.group(1).strip()
            i += 1; continue
        if _is_cue(line):
            next_line = next((x.strip() for x in lines[i + 1:] if x.strip()), "")
            if next_line and not SCENE_RE.match(next_line) and not TRANSITION_RE.match(next_line):
                flush_dialogue(); flush_narration()
                match = re.match(r"^(.*?)(?:\s+\((V\.O\.|O\.S\.|CONT'D|CONTINUED|PRE-LAP)\))?$", line, re.I)
                active_speaker = clean_name(match.group(1) if match else line)
                active_cue = match.group(2) if match else None
                delivery = None
                add_speaker(active_speaker)
                i += 1; continue
        if active_speaker:
            dialogue.append(line)
        else:
            narration.append(line)
        i += 1

    flush_dialogue(); flush_narration()
    return {
        "segments": [segment.to_dict() for segment in segments],
        "speakers": speakers,
        "segment_count": len(segments),
        "dialogue_count": sum(segment.kind == "dialogue" for segment in segments),
        "narration_count": sum(segment.kind == "narration" for segment in segments),
    }
