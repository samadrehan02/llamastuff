from app.prompting import build_chat_prompt
from app.llm import call_chat_llm
import time


def handle_chat(session: dict):
    prompt = build_chat_prompt(session)
    reply = call_chat_llm(prompt)

    session["chat_history"].append({
        "role": "assistant",
        "content": reply,
    })
    session["ts"] = time.time()

    return {
        "intent": "chat",
        "message": reply,
        "sql": None,
        "rows": None,
    }
