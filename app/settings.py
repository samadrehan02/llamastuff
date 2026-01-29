import os

OLLAMA_URL = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434/api/generate")
MODEL_NAME = os.getenv("MODEL_NAME", "dolphin3:8b")

MAX_TOKENS = 512
TEMPERATURE = 0.0

RETRY_ON_INVALID = True

SESSION_TTL = 15 * 60  # 15 minutes