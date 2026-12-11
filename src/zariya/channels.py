"""Outbound channel abstraction. Every outbound message goes through `send()`, and only after an owner
approval (the caller enforces it and passes the approval id). Today the only channel is the in-app WhatsApp
outbox ("whatsapp-sim", clearly labelled in the UI). Real WhatsApp (AWS End User Messaging Social) plugs in
here as another Channel without touching the agents."""
from __future__ import annotations

import time
from typing import Protocol

from .store import Store, new_id


class Channel(Protocol):
    key: str

    def send(self, store: Store, tenant: str, to: dict, text: str, *, approval_id: str, actor: str) -> dict: ...


class WhatsAppSim:
    """Writes the message to the tenant's outbox (nothing leaves AWS). Labelled as simulated everywhere."""
    key = "whatsapp-sim"

    def send(self, store: Store, tenant: str, to: dict, text: str, *, approval_id: str, actor: str) -> dict:
        if not approval_id:
            raise PermissionError("outbound message needs an owner approval")
        mid = new_id("M")
        msg = {"id": mid, "channel": self.key, "to": to, "text": text[:1500], "approval_id": approval_id,
               "status": "delivered (simulated)", "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        store.put(tenant, f"OUTBOX#{mid}", msg)
        store.audit(tenant, actor, "message.sent", {"channel": self.key, "to": to.get("name"), "approval": approval_id, "message": mid})
        return msg


CHANNELS: dict[str, Channel] = {"whatsapp-sim": WhatsAppSim()}


def channel(key: str = "whatsapp-sim") -> Channel:
    if key not in CHANNELS:
        raise ValueError(f"unknown channel {key}")
    return CHANNELS[key]
