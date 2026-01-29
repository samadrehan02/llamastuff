import re
from typing import Optional

def is_reset(question: str) -> bool:
    return question.lower().strip() in {
        "reset",
        "start over",
        "new query",
        "clear",
    }

ACK_PHRASES = {
    "thanks", "thank you", "thx",
    "ok", "okay", "cool", "got it",
    "nice", "great", "awesome",
    "understood", "sounds good",
}

def is_acknowledgement(q: str) -> bool:
    return q in ACK_PHRASES or any(q.startswith(p) for p in ACK_PHRASES)

IDENTITY_PATTERNS = [
    r"^my name is\b",
    r"^i am\b",
    r"^i'm\b",
    r"^my age is\b",
    r"^i live in\b",
]

def is_identity_statement(q: str) -> bool:
    return any(re.match(p, q) for p in IDENTITY_PATTERNS)


SQL_STARTERS = (
    "list ",
    "show ",
    "get ",
    "give ",
    "which ",
    "who ",
    "how many ",
    "count ",
    "total ",
    "average ",
    "select ",
)

SCHEMA_NOUNS = {
    "customer", "customers",
    "order", "orders",
    "shipping", "shippings", "shipment", "shipments",
    "delivery", "deliveries",
    "status", "delivered", "shipped", "pending",
    "product", "products",
    "employee", "employees",
    "department", "departments",
    "age",
}

def is_sql_followup(question: str, prev_sql: Optional[str]) -> bool:
    if not prev_sql:
        return False

    q = question.lower().strip()

    if is_acknowledgement(q):
        return False

    if is_identity_statement(q):
        return False

    pronouns = {"them", "those", "these", "they", "ones"}
    return any(p in q for p in pronouns)

def detect_intent(question: str, prev_sql: Optional[str]) -> str:
    q = question.lower().strip()

    if is_acknowledgement(q):
        return "chat"

    if is_identity_statement(q):
        return "chat"

    if (
        "explain" in q
        or "what does this" in q
        or "meaning of this" in q
    ):
        return "explain"

    if prev_sql and is_sql_followup(q, prev_sql):
        return "sql"

    if q.startswith(SQL_STARTERS):
        return "sql"

    if any(noun in q for noun in SCHEMA_NOUNS):
        return "sql"

    return "chat"
