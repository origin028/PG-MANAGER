"""Phone push messages. EXPO sends through Expo's push service (the app registers Expo push tokens);
MOCK sends nothing and keeps what it would have sent, for tests. Choose with PUSH_PROVIDER."""
import json
import logging
import urllib.request
from abc import ABC, abstractmethod
from typing import Any, Dict, Optional

from app.core.config import settings

logger = logging.getLogger(__name__)
EXPO_PUSH_URL = "https://exp.host/--/api/v2/push/send"
EXPO_BATCH = 100  # Expo accepts at most 100 messages per request
DEAD = "DeviceNotRegistered"  # Expo's answer for a token that will never work again


def is_expo_token(token: str) -> bool:
    return token.startswith(("ExponentPushToken[", "ExpoPushToken["))


class PushNotificationProvider(ABC):
    @abstractmethod
    def send_many(self, messages: list[dict]) -> list[Optional[str]]:
        """Sends Expo-shaped messages ({"to", "title", "body", "data"}). Returns, per message, None when
        accepted or Expo's error code (e.g. DeviceNotRegistered). May raise when the service is unreachable."""

    def send_push(self, device_token: str, title: str, body: str, payload: Dict[str, Any]) -> bool:
        return self.send_many([{"to": device_token, "title": title, "body": body, "data": payload}])[0] is None


class MockPushProvider(PushNotificationProvider):
    sent: list[dict] = []
    dead_tokens: set[str] = set()  # tests put tokens here to play an uninstalled app

    def send_many(self, messages: list[dict]) -> list[Optional[str]]:
        MockPushProvider.sent.extend(messages)
        return [DEAD if m["to"] in MockPushProvider.dead_tokens else None for m in messages]


class ExpoPushProvider(PushNotificationProvider):
    def send_many(self, messages: list[dict]) -> list[Optional[str]]:
        out: list[Optional[str]] = []
        for i in range(0, len(messages), EXPO_BATCH):
            chunk = [{"sound": "default", "channelId": "alerts", **m} for m in messages[i:i + EXPO_BATCH]]
            req = urllib.request.Request(EXPO_PUSH_URL, data=json.dumps(chunk).encode(), method="POST",
                                         headers={"Content-Type": "application/json", "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=10) as resp:  # noqa: S310 -- fixed https address
                tickets = (json.loads(resp.read() or b"{}") or {}).get("data") or []
            for k in range(len(chunk)):
                t = tickets[k] if k < len(tickets) and isinstance(tickets[k], dict) else {}
                out.append(None if t.get("status") == "ok" else ((t.get("details") or {}).get("error") or "error"))
        return out


def get_push_provider() -> PushNotificationProvider:
    if (settings.PUSH_PROVIDER or "").strip().upper() == "EXPO" and settings.ENVIRONMENT != "test":
        return ExpoPushProvider()
    return MockPushProvider()
