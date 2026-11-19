"""Web Push delivery and the server's persistent application key."""
import base64
import json
import logging
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from pydantic import BaseModel, HttpUrl, field_validator
from pywebpush import WebPushException, webpush


class SubscriptionKeys(BaseModel):
    p256dh: str
    auth: str


class Subscription(BaseModel):
    endpoint: HttpUrl
    keys: SubscriptionKeys

    @field_validator("endpoint")
    @classmethod
    def push_service(cls, url: HttpUrl) -> HttpUrl:
        host = url.host or ""
        if (url.scheme == "https" and url.port == 443 and not url.username and not url.password
                and (host in {"fcm.googleapis.com", "web.push.apple.com"}
                     or host.endswith((".push.apple.com", ".push.services.mozilla.com", ".notify.windows.com")))):
            return url
        raise ValueError("Unsupported push service.")


class SubscribeRequest(BaseModel):
    job_id: str
    subscription: Subscription


TITLES = {"awaiting_choice": "Your moments are ready to pick", "done": "Your clips are ready 🎬 — download within 1 hour.",
          "error": "ClipForge couldn't finish your job"}


def vapid_keys(path: Path) -> dict[str, str]:
    if path.is_file():
        return json.loads(path.read_text())
    key = ec.generate_private_key(ec.SECP256R1())
    private = key.private_numbers().private_value.to_bytes(32, "big")
    public = key.public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
    keys = {name: base64.urlsafe_b64encode(value).rstrip(b"=").decode()
            for name, value in (("private", private), ("public", public))}
    pending = path.with_suffix(".tmp")
    pending.touch(mode=0o600)
    pending.write_text(json.dumps(keys))
    pending.replace(path)
    return keys


def deliver(subscription: dict, private: str, job_id: str, title: str) -> bool:
    """Return False only when the push service has retired the endpoint."""
    try:
        webpush(subscription_info=subscription, vapid_private_key=private,
                vapid_claims={"sub": "mailto:admin@clipforge.local"}, ttl=86400, timeout=10,
                data=json.dumps({"job_id": job_id, "title": title}))
    except WebPushException as exc:
        if exc.response is not None and exc.response.status_code in (404, 410):
            return False
        logging.warning("Push delivery failed for job %s", job_id)
    except Exception:
        logging.warning("Could not send notification for job %s", job_id)
    return True
