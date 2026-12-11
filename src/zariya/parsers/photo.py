"""Photo of a parchi / bill / khata page -> transcript lines + events (Bedrock vision).
Provenance points to the transcribed line of the photo ("photo line 3")."""
from __future__ import annotations

import copy

from ..ai.bedrock import converse, image_block
from ..canonical import Dataset
from ..extract.events import EVENTS_TOOL, EXTRACT_SYSTEM, events_to_dataset, validate_events

PHOTO_TOOL = copy.deepcopy(EVENTS_TOOL)
PHOTO_TOOL["name"] = "record_photo"
PHOTO_TOOL["description"] = "Transcribe the photo line by line, then record the business events it contains."
PHOTO_TOOL["inputSchema"]["json"]["properties"]["transcript"] = {
    "type": "array", "items": {"type": "string"},
    "description": "Each handwritten/printed line exactly as written, top to bottom. Line numbers start at 1."}
PHOTO_TOOL["inputSchema"]["json"]["properties"]["doc_type"] = {
    "type": "string", "enum": ["sale_parchi", "purchase_bill", "khata_page", "payment_receipt", "stock_list", "other"]}
PHOTO_TOOL["inputSchema"]["json"]["required"] = ["transcript", "events", "doc_type"]


def read_photo(filename: str, data: bytes, ds: Dataset | None = None, hint: str = "") -> tuple[Dataset, dict]:
    fmt = filename.rsplit(".", 1)[-1].lower()
    if fmt not in ("png", "jpeg", "jpg", "webp", "gif"):
        fmt = "jpeg"
    out = converse(EXTRACT_SYSTEM + " For photos: first transcribe every line, then record events whose "
                   "source_line refers to your transcript line numbers. A sale parchi lists items sold to the "
                   "customer named at the top.",
                   [{"role": "user", "content": [image_block(data, fmt), {"text": f"<data>Photo '{filename}'. {hint}</data>"}]}],
                   tools=[PHOTO_TOOL], tool_choice="record_photo", tier="strong")
    payload = next((t["input"] for t in out["tool_uses"] if t["name"] == "record_photo"), {"transcript": [], "events": []})
    transcript = [str(x)[:300] for x in payload.get("transcript", [])][:200]
    events = validate_events(payload.get("events", []))
    lookup = {i + 1: ("", t) for i, t in enumerate(transcript)}
    ds = events_to_dataset(events, lookup, "photo", filename, ds)
    return ds, {"transcript": transcript, "doc_type": payload.get("doc_type", "other"), "events": events,
                "model": out["model"], "cached": out.get("cached", False)}
