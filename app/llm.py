import json
import logging
import traceback
import requests
import re

from app.settings import (
    OLLAMA_URL,
    MODEL_NAME,
    MAX_TOKENS,
    TEMPERATURE,
)

def call_ollama_raw(prompt: str,
                    max_tokens: int = MAX_TOKENS,
                    temperature: float = TEMPERATURE) -> str:
    payload = {
        "model": MODEL_NAME,
        "prompt": prompt,
        "max_tokens": max_tokens,
        "temperature": temperature,
        "stream": False,
    }

    try:
        r = requests.post(OLLAMA_URL, json=payload, timeout=60)
        r.raise_for_status()
    except Exception as e:
        tb = traceback.format_exc()
        logging.error("Ollama HTTP error: %s\n%s", e, tb)
        raise RuntimeError(f"Ollama HTTP error: {e}")

    text = r.text
    logging.debug("OLLAMA raw text (first2k): %s", text[:2000])

    try:
        data = r.json()
    except Exception:
        # NDJSON fallback
        for line in reversed(text.splitlines()):
            try:
                data = json.loads(line)
                break
            except Exception:
                continue
        else:
            return text.strip()

    if isinstance(data, dict):
        if isinstance(data.get("response"), str):
            return data["response"]

        for k in ("text", "generated_text", "output", "result"):
            if isinstance(data.get(k), str):
                return data[k]

        if "choices" in data and data["choices"]:
            ch = data["choices"][0]
            if isinstance(ch, dict):
                if "message" in ch:
                    return ch["message"].get("content", "")
                if "text" in ch:
                    return ch["text"]

    return re.sub(r"^```(?:sql)?\s*|\s*```$", "", text).strip()


def call_chat_llm(prompt: str) -> str:
    payload = {
        "model": MODEL_NAME,
        "prompt": prompt,
        "temperature": 0.7,
        "max_tokens": 256,
        "stream": False,
    }

    r = requests.post(OLLAMA_URL, json=payload, timeout=60)
    r.raise_for_status()
    return r.json().get("response", "").strip()


def call_explain_llm(sql: str) -> str:
    payload = {
        "model": MODEL_NAME,
        "prompt": (
            "You are an expert SQL tutor. "
            "Explain the following SQL query in clear, simple terms. "
            "Do NOT rewrite the query. "
            "Do NOT add new SQL. "
            "Just explain what it does step by step.\n\n"
            f"SQL:\n{sql}"
        ),
        "temperature": 0.5,
        "max_tokens": 256,
        "stream": False,
    }

    r = requests.post(OLLAMA_URL, json=payload, timeout=60)
    r.raise_for_status()
    return r.json().get("response", "").strip()