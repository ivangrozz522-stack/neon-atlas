import re
import secrets
import time
from dataclasses import dataclass
from threading import RLock


class AtlasError(ValueError):
    """A rejected action or an unavailable desktop operation."""


@dataclass(frozen=True)
class Action:
    kind: str
    control: int | None = None
    point: tuple[int, int] | None = None
    text: str = ""


def parse_action(data):
    if not isinstance(data, dict):
        raise AtlasError("Expected one JSON action object.")
    kind = data.get("action")
    keys = set(data)
    if kind == "click" and keys == {"action", "control"}:
        control = data["control"]
        if type(control) is int and control >= 1:
            return Action(kind, control=control)
    elif kind == "click_at" and keys == {"action", "x", "y"}:
        x, y = data["x"], data["y"]
        if type(x) is int and x >= 0 and type(y) is int and y >= 0:
            return Action(kind, point=(x, y))
    elif kind == "set_text" and keys == {"action", "control", "text"}:
        control, text = data["control"], data["text"]
        if (
            type(control) is int and control >= 1 and isinstance(text, str)
            and len(text) <= 500 and all(character.isprintable() for character in text)
        ):
            return Action(kind, control=control, text=text)
    elif kind == "finish" and keys == {"action", "message"}:
        message = data["message"]
        if isinstance(message, str) and 1 <= len(message.strip()) <= 500:
            return Action(kind, text=message)
    raise AtlasError("Invalid action or arguments. Obtain a fresh snapshot and try again.")


def visible_text(text):
    return re.sub(r"[\x00-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]", " ", text)[:160]


@dataclass(frozen=True)
class Control:
    identity: tuple[int, ...]
    name: str
    role: str
    bounds: tuple[int, int, int, int]
    can_click: bool
    can_set_text: bool
    value: str | None = None

    def describe(self, number):
        description = {
            "id": number, "name": self.name, "role": self.role,
            "click": self.can_click, "set_text": self.can_set_text,
        }
        if self.value is not None:
            description["value"] = self.value
        return description


class Session:
    def __init__(self, desktop, *, allow_images=False):
        self.desktop = desktop
        self.allow_images = allow_images
        self.lock = RLock()
        self.token = None

    def observe(self, capture=False):
        with self.lock:
            self.token = None
            if capture and not self.allow_images:
                raise AtlasError("Image capture is disabled for this session.")
            title, bounds, controls = self.desktop.observe()
            image = self.desktop.screenshot(bounds) if capture else None
            self.token = secrets.token_hex(12)
            self.controls = controls
            self.title = title
            self.bounds = bounds
            self.image_size = image[1:] if image is not None else None
            self.png = image[0] if image is not None else None
            self.observed_at = time.monotonic()
            result = {
                "snapshot": self.token,
                "title": title,
                "controls": [control.describe(index) for index, control in enumerate(controls, 1)],
            }
            if self.image_size:
                result["image"] = dict(zip(("width", "height"), self.image_size))
            return result, image[0] if image is not None else None

    def perform(self, token, action, cancelled=None):
        with self.lock:
            if self.token is None or token != self.token or time.monotonic() - self.observed_at > 180:
                raise AtlasError("Snapshot is missing, expired, or already used.")
            self.token = None
            if action.kind == "click_at":
                x, y = action.point
                if not self.image_size or x >= self.image_size[0] or y >= self.image_size[1]:
                    raise AtlasError("The point must be inside the latest window image.")
                description = f"Click image pixel ({x}, {y})"
                control = None
            elif action.kind in {"click", "set_text"}:
                if not 1 <= action.control <= len(self.controls):
                    raise AtlasError("Unknown control ID.")
                control = self.controls[action.control - 1]
                if action.kind == "click":
                    if not control.can_click:
                        raise AtlasError("The control cannot be clicked.")
                    description = f"Click [{control.role}] {control.name}"
                else:
                    if not control.can_set_text:
                        raise AtlasError("The control does not allow text input.")
                    description = f"Replace text in [{control.role}] {control.name}\n\n{action.text!r}"
            else:
                raise AtlasError("Unsupported desktop action.")
            self.desktop.act(
                self.title, self.bounds, control, action, description,
                self.png if action.point is not None else None, cancelled,
            )
