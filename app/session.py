from uuid import uuid4
import time

SESSION_STORE = {}


def get_session(request, response):
    sid = request.cookies.get("sid")

    if not sid or sid not in SESSION_STORE:
        sid = str(uuid4())
        SESSION_STORE[sid] = {
            "schema": None,
            "schema_locked": False,
            "sql": None,
            "role": None,
            "chat_history": [],
            "facts": {},
            "ts": time.time(),
        }
        response.set_cookie("sid", sid, httponly=True, samesite="lax")

    return SESSION_STORE[sid]


def reset_session(request, response, preserved_facts=None):
    """
    Clear session state but optionally preserve facts.
    """
    old_sid = request.cookies.get("sid")

    if old_sid and old_sid in SESSION_STORE:
        SESSION_STORE.pop(old_sid, None)

    new_sid = str(uuid4())

    SESSION_STORE[new_sid] = {
        "schema": None,
        "schema_locked": False,
        "sql": None,
        "role": None,
        "chat_history": [],
        "facts": preserved_facts or {},
        "ts": time.time(),
    }

    response.set_cookie("sid", new_sid, httponly=True, samesite="lax")