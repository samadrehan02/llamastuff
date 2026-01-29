import logging
import re

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse

from app.models import Query
from app.session import get_session, reset_session
from app.intent import detect_intent, is_reset, is_sql_followup
from app.schema_access import ROLE_SCHEMA_ACCESS, build_schema_text
from app.normalization import normalize_question

from app.prompting import (
    build_prompt,
    build_feedback_prompt,
    build_chat_prompt,
)
from app.llm import (
    call_ollama_raw,
    call_chat_llm,
    call_explain_llm,
)
from app.constraints import (
    derive_constraints,
    apply_followup_constraints,
    ensure_shipping_join,
    enforce_country,
    enforce_shipping_identity,
    enforce_required_joins,
)
from app.sql_fixups import (
    clean_sql,
    fix_common_literals,
    fix_table_casing,
    qualify_country,
    qualify_simple_select,
)
from app.sql_validation import valid_sql
from app.chat import handle_chat

from router import detect_schema
from client import execute_sql

from app.memory_store import (
    store_user_fact,
    store_sql_success,
    store_sql_correction,
)

from schemas import SCHEMAS

assert isinstance(SCHEMAS, dict) and SCHEMAS, "SCHEMAS is missing or empty"

for name, schema in SCHEMAS.items():
    assert "tables" in schema, f"Schema '{name}' missing tables"
    for table, meta in schema["tables"].items():
        assert "columns" in meta, f"{name}.{table} missing columns"


app = FastAPI(title="SQL Generator")

app.mount("/static", StaticFiles(directory="static"), name="static")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

logging.basicConfig(
    filename="server_debug.log",
    level=logging.DEBUG,
    format="%(asctime)s [%(levelname)s] %(message)s",
)

@app.get("/")
def serve_ui():
    return FileResponse("static/voice.html")


@app.get("/voice")
def voice_page():
    return FileResponse("static/voice.html")


@app.post("/generate_sql")
def generate_sql(q: Query, request: Request, response: Response):
    session = get_session(request, response)

    role = q.role
    if role not in ROLE_SCHEMA_ACCESS:
        return {"intent": "error", "error": "role not allowed"}

    session["role"] = role

    question_raw = q.question.strip()
    if not question_raw:
        return {"intent": "error", "error": "empty question"}

    if is_reset(question_raw):
        preserved = session.get("facts", {}).copy()
        reset_session(request, response, preserved_facts=preserved)
        return {"intent": "reset"}

    m = re.search(r"\bmy name is ([a-zA-Z]+)\b", question_raw.lower())
    if m:
        name = m.group(1).capitalize()
        session["facts"]["name"] = name
        store_user_fact(
            user_id=session["id"],
            text=f"The user's name is {name}"
        )


    prev_sql = session.get("sql")

    intent = detect_intent(question_raw, prev_sql)

    if intent == "chat":
        session["chat_history"].append({
            "role": "user",
            "content": question_raw,
        })
        return handle_chat(session)

    if intent == "explain":
        if prev_sql:
            reply = call_explain_llm(prev_sql)
        else:
            reply = call_chat_llm(
                "Explain the concept mentioned in this question:\n"
                + question_raw
            )

        session["chat_history"].append({
            "role": "user",
            "content": question_raw,
        })
        session["chat_history"].append({
            "role": "assistant",
            "content": reply,
        })

        return {
            "intent": "explain",
            "message": reply,
        }

    schema_name = detect_schema(
        question_raw.lower(),
        session.get("schema")
    )

    if not schema_name:
        return {"intent": "error", "error": "Could not determine schema"}

    if schema_name not in ROLE_SCHEMA_ACCESS.get(role, set()):
        return {"intent": "error", "error": "schema not allowed for role"}

    if session["schema"] is None:
        session["schema"] = schema_name
    elif session["schema"] != schema_name and session["schema_locked"]:
        return {"intent": "error", "error": "cross-schema query"}

    schema_text = build_schema_text(schema_name, role)

    if not prev_sql:
        question_norm = normalize_question(question_raw)
    else:
        question_norm = question_raw

    constraints = derive_constraints(
        question_raw,
        schema_name,
        role,
        prev_sql,
    )

    is_followup = (
        prev_sql is not None
        and is_sql_followup(question_raw.lower(), prev_sql)
    )

    if is_followup:
        candidate = prev_sql

        if constraints.get("needs_shippings"):
            candidate = ensure_shipping_join(candidate)

        candidate = apply_followup_constraints(candidate, constraints)
        candidate = enforce_country(candidate, constraints.get("country"))

    attempt_sql = intent in ("sql", "ambiguous") and not is_followup

    if attempt_sql:
        prompt = build_prompt(
            question_norm,
            schema_text,
            prev_sql,
            session,
        )

        try:
            raw = call_ollama_raw(prompt)
        except Exception:
            if intent == "ambiguous":
                return handle_chat(session, question_raw)
            return {"intent": "error", "error": "LLM failure"}

        candidate = clean_sql(raw)
        candidate = fix_common_literals(candidate)
        candidate = fix_table_casing(candidate)
        candidate = qualify_country(candidate)
        candidate = enforce_country(candidate, constraints.get("country"))
        candidate = enforce_shipping_identity(candidate, question_raw, role)
        candidate = qualify_simple_select(candidate)

    if "candidate" not in locals():
        return handle_chat(session, question_raw)

    try:
        candidate = enforce_required_joins(candidate, constraints)
    except ValueError as e:
        ok = False
        reason = str(e)
    else:
        if not re.search(r"\blimit\b", candidate, re.IGNORECASE):
            candidate = candidate.rstrip(";") + " LIMIT 100;"
        ok, reason = valid_sql(candidate, schema_text)

        if not ok and intent == "ambiguous":
            return handle_chat(session, question_raw)

    if ok:
        session["sql"] = candidate
        session["schema_locked"] = True

        try:
            rows = execute_sql(candidate)
        except Exception as e:
            return {
                "intent": "error",
                "error": f"SQL execution failed: {e}",
            }

        store_sql_success(
            question=question_raw,
            sql=candidate,
            schema=schema_name,
            role=role,
        )

        return {
            "intent": "sql",
            "sql": candidate,
            "rows": rows,
        }

    feedback = build_feedback_prompt(
        reason,
        question_norm,
        schema_text,
        prev_sql,
    )

    raw2 = call_ollama_raw(feedback)

    candidate2 = clean_sql(raw2)
    candidate2 = fix_common_literals(candidate2)
    candidate2 = fix_table_casing(candidate2)
    candidate2 = qualify_country(candidate2)
    candidate2 = enforce_shipping_identity(candidate2, question_raw, role)
    candidate2 = enforce_country(candidate2, constraints.get("country"))

    try:
        candidate2 = enforce_required_joins(candidate2, constraints)
    except ValueError as e:
        return {
            "intent": "error",
            "error": f"SQL generation failed after retry: {e}",
        }

    if not re.search(r"\blimit\b", candidate2, re.IGNORECASE):
        candidate2 = candidate2.rstrip(";") + " LIMIT 100;"

    ok2, _ = valid_sql(candidate2, schema_text)

    if not ok2:
        return {
            "intent": "error",
            "error": "SQL generation failed after retry",
        }

    session["sql"] = candidate2
    session["schema_locked"] = True

    rows = execute_sql(candidate2)

    store_sql_success(
        question=question_raw,
        sql=candidate2,
        schema=schema_name,
        role=role,
    )

    store_sql_correction(
        error=reason,
        correction=candidate2,
        schema=schema_name,
    )

    return {
        "intent": "sql",
        "sql": candidate2,
        "rows": rows,
    }

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        "main:app",
        host="0.0.0.0",
        port=9000,
        reload=False,
    )
