import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, field_validator, model_validator


def parse_json_object(text: str) -> dict:
    """First balanced {...} object in text (tolerates prose and ``` fences)."""
    start = text.find("{")
    while start != -1:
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
                    try:
                        obj = json.loads(text[start:i + 1])
                    except ValueError:
                        break
                    if isinstance(obj, dict):
                        return obj
                    break
        start = text.find("{", start + 1)
    raise ValueError("no JSON object found")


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
    reason: str = ""

    @field_validator("action", mode="before")
    @classmethod
    def _upper(cls, v):
        return v.strip().upper() if isinstance(v, str) else v

    @field_validator("entry", "stop_loss", "take_profit", mode="before")
    @classmethod
    def _clean(cls, v):
        return _num(v)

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
