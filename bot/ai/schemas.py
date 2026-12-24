import json
import math
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, field_validator, model_validator


_THINK = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)


def _balanced_end(text: str, start: int) -> int | None:
    """Index of the '}' closing the '{' at `start`, or None."""
    depth, in_str, esc = 0, False, False
    for i in range(start, len(text)):
        ch = text[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
        elif ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return i
    return None


def parse_json_object(text: str) -> dict:
    """Last top-level {...} object in text (tolerates prose, ``` fences and <think> blocks)."""
    text = _THINK.sub("", text)
    found = None
    start = text.find("{")
    while start != -1:
        end = _balanced_end(text, start)
        obj = None
        if end is not None:
            try:
                obj = json.loads(text[start:end + 1])
            except ValueError:
                pass
        if isinstance(obj, dict):
            found = obj
            start = text.find("{", end + 1)  # skip its nested objects
        else:
            start = text.find("{", start + 1)
    if found is None:
        raise ValueError("no JSON object found")
    return found


def _num(v):
    if isinstance(v, str):
        s = v.strip().replace(",", "").replace(" ", "")
        return None if s == "" or s.lower() in ("null", "none") else s
    return v


class EntryDecision(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    action: Literal["LONG", "SHORT", "NO_TRADE"]
    entry: float | None = None
    stop_loss: float | None = None
    take_profit: float | None = None
    # Level dasar SL. Tidak wajib di sini: yang kosong atau salah ditolak dan dicatat kode (sl_level_invalid).
    sl_level: str | None = None
    sl_level_price: float | None = None
    reason: str = ""

    @field_validator("action", mode="before")
    @classmethod
    def _upper(cls, v):
        return v.strip().upper() if isinstance(v, str) else v

    @field_validator("sl_level", mode="before")
    @classmethod
    def _level_name(cls, v):
        return v.strip().lower() or None if isinstance(v, str) else None

    @field_validator("entry", "stop_loss", "take_profit", mode="before")
    @classmethod
    def _clean(cls, v):
        return _num(v)

    @field_validator("sl_level_price", mode="before")
    @classmethod
    def _level_price(cls, v):
        """Isi yang bukan angka jadi None: NO_TRADE dan CLOSE_NOW + reverse tidak boleh gagal karena field ini."""
        try:
            x = float(_num(v))
        except (TypeError, ValueError):
            return None
        return x if math.isfinite(x) else None

    @model_validator(mode="after")
    def _levels(self):
        if self.action != "NO_TRADE":
            for name in ("entry", "stop_loss", "take_profit"):
                v = getattr(self, name)
                if v is None or v <= 0:
                    raise ValueError(f"{name} wajib dan > 0 untuk {self.action}")
        return self


class ManageDecision(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    action: Literal["HOLD", "CLOSE_NOW", "PARTIAL_CLOSE", "TIGHTEN_SL", "RELEASE_TP"]
    new_stop_loss: float | None = None
    reverse: EntryDecision | None = None
    reason: str = ""

    @field_validator("action", mode="before")
    @classmethod
    def _upper(cls, v):
        return v.strip().upper() if isinstance(v, str) else v

    @field_validator("new_stop_loss", mode="before")
    @classmethod
    def _clean(cls, v):
        return _num(v)

    @model_validator(mode="after")
    def _rules(self):
        if self.action == "TIGHTEN_SL" and (self.new_stop_loss is None or self.new_stop_loss <= 0):
            raise ValueError("new_stop_loss wajib untuk TIGHTEN_SL")
        if self.reverse is not None and self.reverse.action == "NO_TRADE":
            self.reverse = None
        if self.reverse is not None and self.action != "CLOSE_NOW":
            raise ValueError("reverse hanya boleh bersama CLOSE_NOW")
        return self
