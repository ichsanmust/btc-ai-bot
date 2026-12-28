import json
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from bot.engine.scenario import MAX_SCENARIOS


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


class PlanScenarioIn(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    side: Literal["LONG", "SHORT"]
    zone_low: float = Field(gt=0)
    zone_high: float = Field(gt=0)
    confirm_price: float = Field(gt=0)
    stop_loss: float = Field(gt=0)
    take_profit: float = Field(gt=0)
    invalid_price: float = Field(gt=0)
    reason: str = ""

    @field_validator("side", mode="before")
    @classmethod
    def _upper(cls, v):
        return v.strip().upper() if isinstance(v, str) else v

    @field_validator("zone_low", "zone_high", "confirm_price", "stop_loss", "take_profit", "invalid_price", mode="before")
    @classmethod
    def _clean(cls, v):
        return _num(v)


class PlanDecision(BaseModel):
    """AI Perencana. Only REPLACE carries scenarios; whatever else an answer lists there cannot void a KEEP or NONE."""
    action: Literal["REPLACE", "KEEP", "NONE"]
    scenarios: list[PlanScenarioIn] = []
    reason: str = ""

    @model_validator(mode="before")
    @classmethod
    def _only_replace(cls, data):
        if not isinstance(data, dict) or not isinstance(data.get("action"), str):
            return data
        action = data["action"].strip().upper()
        return data | {"action": action, "scenarios": data.get("scenarios") if action == "REPLACE" else []}

    @model_validator(mode="after")
    def _count(self):
        if self.action == "REPLACE" and not 1 <= len(self.scenarios) <= MAX_SCENARIOS:
            raise ValueError(f"REPLACE wajib berisi 1 sampai {MAX_SCENARIOS} skenario")
        return self


class ManageDecision(BaseModel):
    """`reverse` (still in the prompt; FLIP is off since 2026-12-26) is ignored, so a broken one cannot void a close."""
    model_config = ConfigDict(allow_inf_nan=False)

    action: Literal["HOLD", "CLOSE_NOW", "PARTIAL_CLOSE", "TIGHTEN_SL", "RELEASE_TP"]
    new_stop_loss: float | None = None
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
        return self


class PlannerManageDecision(ManageDecision):
    action: Literal["HOLD", "CLOSE_NOW", "PARTIAL_CLOSE", "TIGHTEN_SL", "RELEASE_TP", "ADD"]
