from app.memory_store import (
    retrieve_sql_examples,
    retrieve_sql_corrections,
    retrieve_user_facts,
)

SYSTEM_INSTRUCTION = (
    "You are a SQL generator."
    "You MUST ONLY use the schema provided below."
    "You MUST ONLY use the tables and columns explicitly listed in the schema."
    "Do NOT invent, assume, or infer any tables, columns, aliases, or relationships."
    "Output EXACTLY ONE valid SQL statement and NOTHING ELSE."
    "Do NOT include explanations, comments, markdown, or code fences."
    "Do NOT use table aliases."
    "Always reference tables by full names."
)

FEEDBACK_PROMPT = """You previously returned INVALID SQL.

Error:
{error_reason}

SCHEMA:
{schema}

User question:
{question}

FIX ONLY THE REPORTED ERROR.
"""

def build_prompt(question, schema_text, prev_sql, session):
    parts = [SYSTEM_INSTRUCTION]

    user_id = session.get("id")
    if user_id:
        facts = retrieve_user_facts(user_id)
        if facts:
            parts.append("\nKNOWN USER FACTS:")
            for f in facts:
                parts.append(f"- {f}")

    schema = session.get("schema")
    if schema:
        corrections = retrieve_sql_corrections(schema)
        if corrections:
            parts.append("\nEXAMPLES OF CORRECTED SQL:")
            for c in corrections:
                parts.append(c)
                parts.append("")

        examples = retrieve_sql_examples(
            question,
            schema,
            session.get("role", ""),
        )
        if examples:
            parts.append("\nEXAMPLES OF VALID SQL:")
            for ex in examples:
                parts.append(ex)
                parts.append("")

    parts.append("\nSCHEMA:")
    parts.append(schema_text)

    if prev_sql:
        parts.append("\nPrevious SQL:")
        parts.append(prev_sql)

    parts.append("\nUser instruction:")
    parts.append(question)
    parts.append("\nReturn EXACTLY ONE valid SQL statement.")

    return "\n".join(parts)


def build_feedback_prompt(error_reason: str,
                          question: str,
                          schema_text: str,
                          prev_sql: str | None) -> str:
    if prev_sql:
        return f"""{SYSTEM_INSTRUCTION}

SCHEMA:
{schema_text}

Previous SQL:
{prev_sql}

The SQL was invalid for this reason:
{error_reason}

Rewrite the SQL.
Return EXACTLY ONE valid SQL statement.
"""
    return FEEDBACK_PROMPT.format(
        error_reason=error_reason,
        schema=schema_text,
        question=question.strip()
    )


def build_chat_prompt(session):
    parts = [
        "You are a conversational assistant.",
        "Answer using the conversation history below.",
        "Use known facts only if explicitly relevant.",
        "Do NOT generate SQL.",
        "If unknown, say: \"I don't know.\"",
        "",
    ]

    user_id = session.get("id")
    if user_id:
        facts = retrieve_user_facts(user_id)
        if facts:
            parts.append("Known facts:")
            for f in facts:
                parts.append(f"- {f}")
            parts.append("")

    parts.append("Conversation:")

    for msg in session["chat_history"][-10:]:
        role = "User" if msg["role"] == "user" else "Assistant"
        parts.append(f"{role}: {msg['content']}")

    if not session.get("chat_history"):
        return "You are a conversational assistant.\nUser: Hello\nAssistant:"

    parts.append("Assistant:")
    return "\n".join(parts)