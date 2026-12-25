"""Thin wrapper around the Google Gen AI SDK that returns parsed JSON."""

from __future__ import annotations

import json
import re
from typing import Any


class LLMError(RuntimeError):
    pass


class GeminiClient:
    def __init__(self, api_key: str, model: str):
        from google import genai

        self._client = genai.Client(api_key=api_key)
        self.model = model

    def generate_json(self, prompt: str) -> dict[str, Any]:
        from google.genai import types

        # Gemini models support a native JSON response mode; Gemma models do not.
        config = None
        if self.model.startswith("gemini"):
            config = types.GenerateContentConfig(response_mime_type="application/json", temperature=0)
        try:
            response = self._client.models.generate_content(model=self.model, contents=prompt, config=config)
        except Exception as exc:  # network, auth, quota
            raise LLMError(f"LLM call failed: {exc}") from exc
        return parse_json_response(response.text or "")


def parse_json_response(text: str) -> dict[str, Any]:
    """Parse a JSON object from model output, tolerating markdown fences and surrounding prose."""
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", cleaned, re.DOTALL)
        if match:
            try:
                return json.loads(match.group(0))
            except json.JSONDecodeError:
                pass
    raise LLMError(f"LLM did not return valid JSON: {text[:300]!r}")
