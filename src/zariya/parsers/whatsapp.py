"""WhatsApp chat export parser (Android + iOS formats, multi-line messages, system lines)."""
from __future__ import annotations

import re
from dataclasses import dataclass

from ..canonical import Dataset
from ..cleaning.normalize import parse_date
from ..extract.events import events_to_dataset, llm_extract, rule_extract

# Android: 12/10/2026, 9:15 pm - Rashid Bhai: message   (also 12/10/26 21:15 - ...)
_ANDROID = re.compile(r"^(?P<d>\d{1,2}/\d{1,2}/\d{2,4}),?\s+(?P<t>\d{1,2}:\d{2}(?::\d{2})?\s*(?:[ap]\.?m\.?)?)\s+-\s+(?P<rest>.*)$", re.I)
# iOS: [12/10/2026, 9:15:23 PM] Rashid Bhai: message
_IOS = re.compile(r"^\u200e?\[(?P<d>\d{1,2}/\d{1,2}/\d{2,4}),?\s+(?P<t>[\d:]+\s*(?:[AP]M)?)\]\s+(?P<rest>.*)$", re.I)
_SYSTEM_HINTS = ("end-to-end encrypted", "created group", "added", "left", "changed the subject", "<media omitted>",
                 "image omitted", "this message was deleted", "missed voice call", "joined using")


@dataclass
class ChatMessage:
    line_no: int
    date: str | None
    time: str
    sender: str
    text: str


def parse_chat(text: str) -> list[ChatMessage]:
    msgs: list[ChatMessage] = []
    for i, raw in enumerate(text.splitlines(), start=1):
        line = raw.replace("\u202f", " ").replace("\u200e", "").rstrip()
        m = _ANDROID.match(line) or _IOS.match(line)
        if m:
            rest = m.group("rest")
            if ": " not in rest:
                continue  # system line
            sender, body = rest.split(": ", 1)
            if any(h in body.lower() for h in _SYSTEM_HINTS):
                continue
            d = m.group("d")
            parts = d.split("/")
            iso = parse_date(d, None) if len(parts[2]) == 4 else parse_date(d, None)
            msgs.append(ChatMessage(i, iso, m.group("t"), sender.strip(), body.strip()))
        elif msgs and line.strip():
            msgs[-1].text += "\n" + line.strip()  # multi-line continuation
    return msgs


def migrate_chat(filename: str, text: str, ds: Dataset | None = None, use_llm: bool = True,
                 owner_hint: str = "") -> Dataset:
    msgs = parse_chat(text)
    ds = ds or Dataset()
    lookup = {m.line_no: (m.date or "2026-12-01", f"{m.sender}: {m.text}") for m in msgs}
    lines = [(m.line_no, f"[{m.date}] {m.sender}: {m.text}") for m in msgs]
    events: list[dict] = []
    if use_llm:
        for start in range(0, len(lines), 60):
            chunk = lines[start:start + 60]
            try:
                events.extend(llm_extract(chunk, f"WhatsApp chat export '{filename}'. {owner_hint}"))
            except Exception as e:  # network / model failure -> rule-based fallback for this chunk
                ds.warnings.append(f"LLM extraction failed for lines {chunk[0][0]}-{chunk[-1][0]}: {e}; used rules")
                events.extend(rule_extract([(n, t.split(": ", 1)[-1]) for n, t in chunk]))
    else:
        events = rule_extract([(m.line_no, m.text) for m in msgs])
    # a customer writing "maine 5000 bhej diye" -> party is the sender
    by_line = {m.line_no: m for m in msgs}
    for e in events:
        if not e.get("party") and e.get("source_line") in by_line:
            e["party"] = by_line[e["source_line"]].sender
    return events_to_dataset(events, lookup, "whatsapp", filename, ds)
