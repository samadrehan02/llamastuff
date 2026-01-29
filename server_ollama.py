from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
import json, requests, re, traceback, logging, os
import sqlparse
from uuid import uuid4
from fastapi import Request, Response
from rapidfuzz import process, fuzz
from schemas import SCHEMAS
from router import detect_schema
from client import execute_sql
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from memory import (
    retrieve_user_facts,
    retrieve_sql_examples,
    retrieve_sql_corrections,
    store_sql_success,
    store_sql_correction,
    store_user_fact
)


SESSION_MEMORY = {
    # sid: {
    #   "sql": "...",
    #   "chat_history": [],   # ordered turns
    #   "facts": {},          # extracted memory (name, prefs)
    #   "ts": ...
    # }
}

SESSION_TTL = 15 * 60  # 15 minutes

import time

def cleanup_sessions():
    now = time.time()
    expired = [
        sid for sid, v in SESSION_MEMORY.items()
        if "ts" not in v or now - v["ts"] > SESSION_TTL
    ]
    for sid in expired:
        SESSION_MEMORY.pop(sid, None)

ROLE_SCHEMAS = {
    "commerce": {
        "admin": {
            "Customers": {"customer_id", "first_name", "last_name", "age", "country"},
            "Orders": {"order_id", "item", "amount", "customer_id"},
            "Shippings": {"shipping_id", "order_id", "status_text"},
        },
        "sales": {
            "Customers": {"customer_id", "first_name", "last_name", "country"},
            "Orders": {"order_id", "item", "customer_id"},
        },
        "ops": {
            "Customers": {"customer_id"},
            "Shippings": {"shipping_id", "order_id", "status_text"},
        },
    },

    "hr": {
        "admin": {
            "Employees": {"employee_id", "name", "age", "department_id"},
            "Departments": {"department_id", "department_name"},
        },
        "hr_user": {
            "Employees": {"employee_id", "name", "department_id"},
        }
    }
}

ROLE_SCHEMA_ACCESS = {
    "admin": {"commerce", "hr"},
    "sales": {"commerce"},
    "ops": {"commerce"},
    "hr_user": {"hr"},
}

logging.basicConfig(
    filename="server_debug.log",
    level=logging.DEBUG,
    format="%(asctime)s [%(levelname)s] %(message)s"
)

OLLAMA_URL = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434/api/generate")
MODEL_NAME = os.getenv("MODEL_NAME", "dolphin3:8b")
MAX_TOKENS = 512
TEMPERATURE = 0.0
RETRY_ON_INVALID = True

app = FastAPI(title="SQL Generator")
app.mount("/static", StaticFiles(directory="static"), name="static")
from fastapi.middleware.cors import CORSMiddleware

@app.get("/")
def serve_ui():
    return FileResponse("static/voice.html")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

class Query(BaseModel):
    question: str
    role: str

SYSTEM_INSTRUCTION = (
    "You are a SQL generator."
    "You MUST ONLY use the schema provided below."
    "You MUST ONLY use the tables and columns explicitly listed in the schema."
    "Do NOT invent, assume, or infer any tables, columns, aliases, or relationships not present in the schema."
    "Output EXACTLY ONE valid SQL statement and NOTHING ELSE."
    "Do NOT include explanations, comments, markdown, or code fences."
    "All table and column names MUST match the schema exactly, including capitalization."
    "Do NOT use table aliases (e.g., do NOT use C, c, T1, o, s)."
    "Always reference tables by their full table names."    
    "The generated SQL MUST be syntactically correct and executable without errors."
    "If a requested column does not exist in the schema:"
    "Rewrite the query using only available columns."
    "Do NOT guess or approximate missing columns."    
    "When the question asks to list or return customers:"
    "ALWAYS include Customers.first_name AND Customers.last_name in the SELECT clause."
    "NEVER return only customer_id unless explicitly requested."
    "When joining tables:"
    "ALWAYS use explicit JOIN syntax."
    "ALWAYS join using foreign keys defined in the schema (e.g., Customers.customer_id = Orders.customer_id)."
    "NEVER join tables without a valid ON condition."
    "When filtering by country:"
    "Always filter country using Customers.country."
    "Capitalize country names correctly (e.g., 'India', 'USA', 'UK', 'UAE')."
    "Only capitalize the first letter of a name/product/country,'RUSSIA' is wrong, 'Russia' is correct."
    "Expand abbreviations (e.g., 'us' → 'USA', 'uk' → 'UK')." 
    "When filtering by items or products:"
    "Use Orders.item."
    "Prefer LIKE with wildcards (e.g., LIKE '%laptop%') unless an exact match is explicitly required."
    "When filtering by shipping state:"
    "Use Shippings.status_text for human-readable states ('Delivered', 'Shipped', 'Dispatched')."
    "Do NOT assume numeric meanings for Shippings.status unless explicitly stated."
    "For aggregation queries (SUM, COUNT, AVG):"
    "ALWAYS include a GROUP BY clause when selecting non-aggregated columns."
    "Group ONLY by columns that appear in the SELECT clause."
    "Do NOT group by columns from multiple tables unless explicitly required."
    "For aggregation per customer:"
    "ALWAYS JOIN Customers and Orders."
    "Group by Customers.customer_id."
    "Include Customers.first_name and Customers.last_name only if grouping by customer_id."
    "Avoid ambiguous columns:"
    "Fully qualify column names when they appear in multiple tables (e.g., customer_id)."
    "Multiple conditions should be combined using AND by default."
    "NEVER introduce logic that broadens the result set when refining a query."
    "Follow-up queries should narrow results unless explicitly stated otherwise."
    "If the question is ambiguous or underspecified: Make the safest, most restrictive interpretation."
    "Do NOT invent business logic or thresholds."
    "Return ONLY the SQL statement."
    "When filtering by shipping state:"
    "If Orders are available in the schema, join Orders → Shippings using Orders.order_id = Shippings.order_id."
    "If Orders are NOT available (e.g., ops role), query Shippings directly."
    "When a query involves Orders AND shipping state:"
    "For filtering by country:"
    "Use a single equality condition unless the user explicitly uses 'or'."
    "You MUST NOT reference tables from any schema not listed above."
)

PROMPT_TEMPLATE = """{system}

SCHEMA:
{schema}

User question:
{question}

Rules:
- Use ONLY the tables and columns in the schema
- Return EXACTLY ONE executable SQL statement
- No explanations, no markdown, no comments
"""

FEEDBACK_PROMPT = """You previously returned INVALID SQL.

Error:
{error_reason}

SCHEMA:
{schema}

User question:
{question}

FIX ONLY THE REPORTED ERROR, DO NOT ADD JOINS, FILTERS OR COLUMNS.
"""

SCHEMA_SYNONYMS = {
    "customer": "customers",
    "customers": "customers",
    "client": "customers",
    "clients": "customers",

    "order": "orders",
    "orders": "orders",
    "purchase": "orders",
    "purchases": "orders",

    "shipping": "shippings",
    "shipment": "shippings",
    "delivery": "shippings",
    "deliveries": "shippings",

    "state": "status",
    "status": "status",
}

STATUS_NORMALIZATION = {
    "delivered": "Delivered",
    "shipped": "Shipped",
    "pending": "Pending",
    "dispatch": "Dispatched",
    "dispatched": "Dispatched",
}

COUNTRY_NORMALIZATION = {
    "usa": "USA",
    "us": "USA",
    "u.s.a": "USA",
    "uk": "UK",
    "uae": "UAE",
}

def is_reset(question: str) -> bool:
    return question.lower().strip() in {
        "reset",
        "start over",
        "new query",
        "clear",
    }
STRONG_SQL_NOUNS = {
    "customer", "customers",
    "order", "orders",
    "shipping", "shippings",
    "shipment", "shipments",
    "employee", "employees",
    "department", "departments"
}

WEAK_SQL_WORDS = {
    "india", "usa", "uk", "age",
    "delivered", "shipped", "pending",
    "above", "below", "older", "younger"
}

SCHEMA_NOUNS = {
    "customer", "customers",
    "order", "orders",
    "shipping", "shippings", "shipment", "shipments",
    "delivery", "deliveries",
    "status", "delivered", "shipped", "pending",
    "product", "products",
    "bought", "buy", "ordered",
    "customer_id", "order_id", "shipping_id",
    "employee", "employees",
    "department", "departments",
    "employee_id", "department_id",
    "age"
}

def clean_for_intent(question: str) -> str:
    return question.lower().strip()

def detect_intent(question: str, prev_sql: str | None) -> str:
    q = question.lower().strip()

    if any(p in q for p in (
            "my name",
            "last sql",
            "schema",
            "tables",
            "columns",
            "database",
            "who am i",
            "what is my",
            "show schema",
        )):
            return "chat"
    
    if "explain" in q:
        return "explain"

    if any(p in q for p in ("how many", "average", "total", "sum", "count")) \
        and any(w in q for w in SCHEMA_NOUNS):
            return "sql"

    if q.startswith(("list ", "show ", "which ", "give ", "get ")):
        return "sql"

    if q.startswith("what ") and any(w in q for w in SCHEMA_NOUNS):
        return "sql"

    if q.startswith(("from ", "only ", "only those ", "only ones ")):
        return "sql"

    if prev_sql and is_sql_followup(q, prev_sql):
        return "sql"

    if any(w in q for w in SCHEMA_NOUNS):
        return "sql"
    
    if q in {"employees", "departments", "customers", "orders"}:
        return "sql"
    
    return "chat"

def is_explain_request(question: str) -> bool:
    q = question.lower()
    return (
        "explain" in q
        or "what does this" in q
        or "what is this" in q
        or "meaning of this" in q
    )

def is_sql_followup(question: str, prev_sql: str | None) -> bool:
    if not prev_sql:
        return False

    q = question.lower().strip()

    chat_phrases = {
        "thank", "thanks", "hello", "hi", "good morning",
        "good evening", "how are you", "my name is",
        "nice to meet", "appreciate", "okay", "cool"
    }

    if any(p in q for p in chat_phrases):
        return False

    sql_modifiers = {
        "from ", "only ", "where ", "with ", "having ",
        "now ", "just ", "excluding ", "except ",
        "which of", "among", "between", "before", "after"
    }

    domain_terms = {
        "usa", "uk", "india", "uae",
        "shipped", "delivered", "pending",
        "laptop", "phone", "order", "orders",
        "older", "younger", "above", "below"
    }

    pronouns = {"them", "those", "these", "they", "ones"}

    return (
        any(q.startswith(m) for m in sql_modifiers)
        or (
            any(p in q for p in pronouns)
            and any(t in q for t in domain_terms)
            and not q.startswith(("what ", "which ", "who "))
        )
    )

def build_schema_text(schema_name: str, role: str) -> str:
    schema = SCHEMAS[schema_name]
    allowed_tables = ROLE_SCHEMAS[schema_name].get(role)
    if not allowed_tables:
        raise ValueError("role not permitted for this schema")

    out = []

    for table, meta in schema["tables"].items():
        if table not in allowed_tables:
            continue

        out.append(f"Table: {table}")
        cols = []

        for col, typ in meta["columns"].items():
            if col in allowed_tables[table]:
                cols.append(f"{col} {typ}")

        out.append("Columns: " + ", ".join(cols))
        out.append("")

    return "\n".join(out).strip()

def extract_where_clause(sql: str) -> str | None:
    """
    Returns the WHERE clause body without the word WHERE.
    """
    m = re.search(r"\bwhere\b(.*?)(\blimit\b|$)", sql, re.IGNORECASE)
    if not m:
        return None
    return m.group(1).strip()

def derive_constraints(question: str, schema_name: str, role: str, prev_sql: str | None) -> dict:
    q = question.lower()

    country = (
        "India" if "india" in q else
        "USA" if "usa" in q else
        "UK" if "uk" in q else
        None
    )

    if not country and prev_sql:
        country = extract_country_from_sql(prev_sql)

    return {
        "is_followup": bool(prev_sql),
        "needs_orders": "order" in q or (prev_sql and "Orders" in prev_sql),
        "needs_shippings": any(w in q for w in ["shipped", "delivered", "dispatched"]),
        "shipping_state": next(
            (v for k, v in STATUS_NORMALIZATION.items() if k in q),
            None
        ),
        "country": country,
    }

def enforce_country(sql: str, country: str | None) -> str:
    if not country:
        return sql

    if re.search(r"Customers\.country\s*=", sql, re.IGNORECASE):
        return sql

    if "WHERE" in sql.upper():
        return sql.replace(
            " WHERE ",
            f" WHERE Customers.country = '{country}' AND ",
            1
        )
    else:
        return sql.replace(
            " LIMIT",
            f" WHERE Customers.country = '{country}' LIMIT"
        )

def build_prompt(question: str, schema_text: str, prev_sql: str | None, session: dict) -> str:
    user_id = session.get("facts", {}).get("name", "anonymous")

    user_facts = retrieve_user_facts(user_id)
    sql_examples = retrieve_sql_examples(
        question,
        session["schema"],
        session.get("role", ""),
    )
    sql_corrections = retrieve_sql_corrections(session["schema"])

    parts = [SYSTEM_INSTRUCTION]

    if user_facts:
        parts.append("\nKNOWN USER FACTS:")
        for f in user_facts:
            parts.append(f"- {f}")

    if sql_corrections:
        parts.append("\nKNOWN SQL RULES FROM PAST CORRECTIONS:")
        for c in sql_corrections:
            parts.append(f"- {c}")

    if sql_examples:
        parts.append("\nEXAMPLES OF VALID QUERIES:")
        for ex in sql_examples:
            parts.append(ex)

    parts.append("\nSCHEMA:")
    parts.append(schema_text)

    if prev_sql:
        parts.append("\nPrevious SQL:")
        parts.append(prev_sql)

    parts.append("\nUser instruction:")
    parts.append(question)

    parts.append("\nReturn EXACTLY ONE valid SQL statement.")

    return "\n".join(parts)

def apply_followup_constraints(sql: str, constraints: dict) -> str:
    if constraints.get("shipping_state"):
        if "WHERE" in sql.upper():
            sql = sql.replace(
                " LIMIT",
                f" AND Shippings.status_text = '{constraints['shipping_state']}' LIMIT"
            )
        else:
            sql = sql.replace(
                " LIMIT",
                f" WHERE Shippings.status_text = '{constraints['shipping_state']}' LIMIT"
            )
    return sql

def build_feedback_prompt(error_reason: str, question: str, schema_text: str, prev_sql: str | None):
    if prev_sql:
        return f"""{SYSTEM_INSTRUCTION}

SCHEMA:
{schema_text}

Previous SQL:
{prev_sql}

The SQL was invalid for this reason:
{error_reason}

Rewrite the SQL by applying the user instruction.
Return EXACTLY ONE valid SQL statement.
"""
    else:
        return FEEDBACK_PROMPT.format(
            error_reason=error_reason,
            schema=schema_text,
            question=question.strip()
        )

def call_ollama_raw(prompt: str, max_tokens=MAX_TOKENS, temperature=TEMPERATURE) -> str:
    payload = {"model": MODEL_NAME, "prompt": prompt, "max_tokens": max_tokens, "temperature": temperature, "stream": False}
    try:
        r = requests.post(OLLAMA_URL, json=payload, timeout=60)
        r.raise_for_status()
    except Exception as e:
        tb = traceback.format_exc()
        logging.error("Ollama HTTP error: %s\n%s", e, tb)
        raise RuntimeError(f"Ollama HTTP error: {e}")

    text = r.text
    logging.debug("OLLAMA raw text (first2k): %s", text[:2000])

    data = None
    try:
        data = r.json()
    except Exception as ex:
        logging.debug("r.json() failed: %s — attempting NDJSON parse", ex)
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        for ln in reversed(lines):
            try:
                data = json.loads(ln)
                logging.debug("Parsed JSON from NDJSON.")
                break
            except Exception:
                continue

    if isinstance(data, dict):
        if "response" in data and isinstance(data["response"], str):
            return data["response"]
        for k in ("text", "generated_text", "output", "result"):
            if k in data and isinstance(data[k], str):
                return data[k]
        if "choices" in data and isinstance(data["choices"], list) and len(data["choices"])>0:
            ch = data["choices"][0]
            if isinstance(ch, dict):
                if "message" in ch and isinstance(ch["message"], dict):
                    return ch["message"].get("content") or ch["message"].get("text") or str(data)
                if "text" in ch:
                    return ch["text"]
        return str(data)

    raw = re.sub(r"^```(?:sql)?\s*|\s*```$", "", text, flags=re.IGNORECASE).strip()
    return raw

def clean_sql(s: str) -> str:
    if not s:
        return ""

    s = re.sub(r"```(?:sql)?|```", "", s, flags=re.IGNORECASE)
    s = s.replace("\\n", " ")
    s = s.replace("/n", " ")
    s = re.sub(r"[\r\n\t]+", " ", s)
    s = re.sub(r"\s+", " ", s)
    s = s.strip().strip("'\"")
    m = re.search(r"(select|with)\b.*", s, re.IGNORECASE)
    if m:
        s = m.group(0)

    if ";" in s:
        s = s.split(";", 1)[0] + ";"

    return s.strip()

def fix_table_casing(sql: str) -> str:
    replacements = {
        r"\bcustomers\b": "Customers",
        r"\borders\b": "Orders",
        r"\bshippings\b": "Shippings",
    }
    for pat, rep in replacements.items():
        sql = re.sub(pat, rep, sql, flags=re.IGNORECASE)
    return sql

def qualify_simple_select(sql: str) -> str:
    return re.sub(
        r"SELECT\s+department_name\s+FROM\s+Departments",
        "SELECT Departments.department_name FROM Departments",
        sql,
        flags=re.IGNORECASE
    )

def protect_literals(text: str):
    protected = {}
    counter = 0

    def repl(match):
        nonlocal counter
        key = f"__LIT_{counter}__"
        protected[key] = match.group(0)
        counter += 1
        return key

    text = re.sub(r"'[^']*'", repl, text)
    text = re.sub(r'"[^"]*"', repl, text)
    return text, protected

def restore_literals(text: str, protected: dict):
    for k, v in protected.items():
        text = text.replace(k, v)
    return text

def has_unbalanced_quotes(s: str) -> bool:
    return s.count("'") % 2 != 0 or s.count('"') % 2 != 0

def ensure_shipping_join(sql: str) -> str:
    if re.search(r"\bJOIN\s+Shippings\b", sql, re.IGNORECASE):
        return sql

    m = re.search(r"\bFROM\s+Customers\b", sql, re.IGNORECASE)
    if not m:
        return sql

    insert_pos = m.end()

    return (
        sql[:insert_pos]
        + " JOIN Orders ON Customers.customer_id = Orders.customer_id "
          "JOIN Shippings ON Orders.order_id = Shippings.order_id"
        + sql[insert_pos:]
    )

def fix_common_literals(sql: str) -> str:
    """
    Only fix clearly dangling quotes at END of literal.
    Never touch valid quoted strings.
    """

    sql = re.sub(
        r"(=\s*')([^'\n]+?)\s*$",
        r"\1\2'",
        sql,
        flags=re.IGNORECASE
    )

    sql = re.sub(
        r"(=\s*')([^']+?)\s+(AND|OR)\b",
        r"\1\2' \3",
        sql,
        flags=re.IGNORECASE
    )

    sql = re.sub(
        r"(LIKE\s*')(%?[^'\n]+?)\s*$",
        r"\1\2'",
        sql,
        flags=re.IGNORECASE
    )

    return sql
'''
IMPORTANT:
normalize_question MUST ONLY be used AFTER intent == "sql".
NEVER apply it to chat messages.
'''

def normalize_question(question: str, role:str) -> str:
    q = question.lower()

    q = re.sub(r"\bindian\b", "from India", q)
    q = re.sub(r"\bus\b", "USA", q)
    q = re.sub(r"\bbought\b", "ordered", q)
    q = re.sub(r"\bbuy\b", "order", q)
    q = re.sub(r"\bchairs\b", "chair", q)
    q = re.sub(r"\bfrm\b", "from", q)
    q = re.sub(r"\bcustmers\b", "customers", q)
    q = re.sub(r"\bfrm\b", "from", q)
    q = re.sub(r"\bindai\b", "India", q)
    q = re.sub(r"older than (\d+)", r"age > \1", q)
    q = re.sub(r"shipped shipping", "shipping shipped", q)
    q = re.sub(r"under age of (\d+)", r"age < \1", q)
    q = re.sub(r"under the age of (\d+)", r"age < \1", q)
    q = re.sub(r"below age (\d+)", r"age < \1", q)
    q = re.sub(r"younger than (\d+)", r"age < \1", q)

    q, protected = protect_literals(q)

    tokens = re.findall(r"\w+|\W+", q)
    normalized = []

    for tok in tokens:
        if not tok.isalpha():
            normalized.append(tok)
            continue

        if tok in SCHEMA_SYNONYMS:
            normalized.append(SCHEMA_SYNONYMS[tok])
            continue

        match, score, _ = process.extractOne(
            tok,
            SCHEMA_SYNONYMS.keys(),
            scorer=fuzz.ratio
        ) or (None, 0, None)

        if score >= 85:
            normalized.append(SCHEMA_SYNONYMS[match])
        else:
            normalized.append(tok)

    q = "".join(normalized)

    for k, v in STATUS_NORMALIZATION.items():
        q = re.sub(rf"\b{k}\b", v, q, flags=re.IGNORECASE)

    for k, v in COUNTRY_NORMALIZATION.items():
        q = re.sub(rf"\b{k}\b", v, q, flags=re.IGNORECASE)

    q = restore_literals(q, protected)

    return q.strip()

def qualify_country(sql: str) -> str:
    return re.sub(
        r"\bwhere\s+country\b",
        "WHERE Customers.country",
        sql,
        flags=re.IGNORECASE
    )

def call_chat_llm(full_prompt: str) -> str:
    payload = {
        "model": MODEL_NAME,
        "prompt": full_prompt,
        "temperature": 0.7,
        "max_tokens": 256,
        "stream": False,
    }

    r = requests.post(OLLAMA_URL, json=payload, timeout=60)
    r.raise_for_status()
    data = r.json()
    return data.get("response", "").strip()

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
    data = r.json()
    return data.get("response", "").strip()

def enforce_shipping_identity(sql: str, question: str, role: str) -> str:
    if role != "ops":
        return sql

    q = question.lower()
    shipping_intent = any(
        phrase in q
        for phrase in [
            "list shipped",
            "list shipping",
            "list shipments",
            "shipped orders",
            "shipped shipping",
        ]
    )

    if not shipping_intent:
        return sql

    if re.search(r"shipping_id|order_id", sql, re.IGNORECASE):
        return sql

    return re.sub(
        r"(?i)^select\s+.*?\s+from",
        "SELECT Shippings.shipping_id, Shippings.order_id, Shippings.status_text FROM",
        sql,
        count=1
    )

def has_table_alias(sql: str) -> bool:
    """
    Detect real aliases like:
      FROM Customers c
      JOIN Orders o

    Ignore SQL keywords like WHERE, ON, GROUP, etc.
    """
    keywords = {
        "where", "join", "on", "group", "order",
        "limit", "inner", "left", "right", "full",
        "cross", "union"
    }

    for m in re.finditer(
        r"\b(from|join)\s+([A-Za-z_][A-Za-z0-9_]*)\s+([A-Za-z_][A-Za-z0-9_]*)\b",
        sql,
        re.IGNORECASE
    ):
        alias = m.group(3).lower()
        if alias not in keywords:
            return True

    return False

def enforce_required_joins(sql: str, constraints: dict) -> str:
    if "Shippings." in sql:
        if "Orders" in sql and not re.search(
            r"Orders\.order_id\s*=\s*Shippings\.order_id",
            sql,
            re.IGNORECASE
        ):
            raise ValueError("Invalid Orders → Shippings join")

    return sql

def valid_sql(sql: str, schema_text: str, original_question: str) -> tuple[bool, str]:
    t = sql.strip().lower()

    if not sql or len(sql.strip()) == 0:
        return False, "Empty output"
    
    if re.search(r"\bYEAR\b", sql, re.IGNORECASE):
        return False, "Unsupported function YEAR()"

    if re.search(r"\bShippings\.status\b", sql, re.IGNORECASE):
        return False, "Column Shippings.status does not exist (use status_text)"
    
    if re.search(
        r"Customers\.customer_id\s*=\s*Shippings\.",
        sql,
        re.IGNORECASE
    ):
        return False, "Invalid join: Customers cannot join directly to Shippings"

    if has_unbalanced_quotes(sql):
        return False, "Unbalanced quotes in SQL string literal"
    
    if re.search(r"SUM\s*\(\s*Orders\.item\s*\)", sql):
        return False, "Invalid aggregation on Orders.item"

    t = sql.strip().lower()

    if ";" in t and t.count(";") > 1:
        return False, "Multiple statements detected"

    if not t.startswith(("select", "insert", "update", "delete", "with")):
        return False, "Does not start with a valid SQL verb"

    try:
        parsed = sqlparse.parse(sql)
        if len(parsed) != 1:
            return False, "Parsing produced multiple statements or failed"
    except Exception as e:
        return False, f"SQL parse error: {e}"

    if has_table_alias(sql):
        return False, "Table aliases are not allowed"
    select_match = re.search(r"\bselect\s+(.*?)\s+from\b", sql, re.IGNORECASE)
    
    if select_match:
        select_part = select_match.group(1)
        cols = [c.strip() for c in select_part.split(",")]
        for c in cols:
            if "(" in c or c.isdigit():
                continue
            if "." not in c:
                return False, f"Unqualified column in SELECT: {c}"

    table_cols = parse_schema_to_map(schema_text)
    problems = schema_check(sql, table_cols)

    if re.search(r"\bwhere\s+country\b", sql, re.IGNORECASE):
        problems.append("Country must be referenced as Customers.country")

    if problems:
        return False, "Schema mismatch: " + "; ".join(problems)

    return True, ""

def parse_schema_to_map(schema_text: str):
    mapping = {}
    lines = [ln.strip() for ln in schema_text.splitlines() if ln.strip()]
    cur_table = None
    for ln in lines:
        if ln.lower().startswith("table:"):
            cur_table = ln.split(":",1)[1].strip()
            mapping[cur_table] = set()
        elif ln.lower().startswith("columns:") and cur_table:
            cols = ln.split(":",1)[1]
            cols = [c.strip().split()[0].strip(",") for c in cols.split(",") if c.strip()]
            mapping[cur_table].update(cols)
    return mapping

def schema_check(sql: str, table_cols: dict):
    problems = []

    for tbl, col in re.findall(
        r'([A-Za-z_][A-Za-z0-9_]*)\.([A-Za-z_][A-Za-z0-9_]*)',
        sql
    ):
        if tbl not in table_cols:
            problems.append(f"Table {tbl} not in schema")
            continue

        if col not in table_cols[tbl]:
            problems.append(f"Column {tbl}.{col} not in schema")

    return problems

def extract_country_from_sql(sql: str) -> str | None:
    m = re.search(
        r"Customers\.country\s*=\s*'([^']+)'",
        sql,
        re.IGNORECASE
    )
    return m.group(1) if m else None

def extract_facts(text: str) -> dict:
    facts = {}

    m = re.search(r"\bmy name is ([a-zA-Z]+)\b", text.lower())
    if m:
        facts["name"] = m.group(1).capitalize()

    return facts

def build_chat_prompt(session: dict) -> str:
    parts = [
        "You are a conversational assistant.",
        "Answer using the conversation history below as primary context.",
        "Do NOT generate SQL.",
        "If the answer cannot be reasonably inferred, say: \"I don't know.\"",
        "Do NOT mention databases or schemas.",
        "",
    ]

    user_id = session.get("facts", {}).get("name", "anonymous")
    facts = retrieve_user_facts(user_id)

    if facts:
        parts.append("Known facts you remember:")
        for f in facts:
            parts.append(f"- {f}")
        parts.append("")

    parts.append("Conversation:")

    for msg in session["chat_history"][-10:]:
        role = "User" if msg["role"] == "user" else "Assistant"
        parts.append(f"{role}: {msg['content']}")

    parts.append("Assistant:")
    return "\n".join(parts)

@app.post("/generate_sql")
def generate_sql(q: Query, request: Request, response: Response):
    cleanup_sessions()

    sid = request.cookies.get("sid")
    if not sid:
        sid = str(uuid4())
        response.set_cookie(
            key="sid",
            value=sid,
            httponly=True,
            samesite="lax"
        )
    session = SESSION_MEMORY.setdefault(
        sid,
        {
            "schema": None,
            "schema_locked": False,
            "sql": None,
            "sql_questions": [],
            "sql_constraints":{},
            "chat_history": [],
            "facts": {},
            "ts": time.time()
        }
    )

    prev_sql = session.get("sql")

    role = q.role
    if role not in ROLE_SCHEMA_ACCESS:
        return {
            "intent": "error",
            "error": "role not allowed"
        }
    session["role"] = role

    original = q.question

    if not isinstance(original, str):
        return {
            "intent": "error",
            "error": "Could not determine schema for query"
        }
    
    original = q.question.strip()
    if not original:
        return {
            "intent": "error",
            "error": "Could not determine schema for query"
        }

    new_facts = extract_facts(original)
    if new_facts:
        session["facts"].update(new_facts)

        for k, v in new_facts.items():
            store_user_fact(
                user_id=v,               
                text=f"The user's {k} is {v}"
            )

    
    if is_reset(original):
        preserved_facts = session.get("facts", {}).copy()

        SESSION_MEMORY.pop(sid, None)
        response.delete_cookie("sid")

        new_sid = str(uuid4())
        response.set_cookie(key="sid", value=new_sid, httponly=True, samesite="lax")

        SESSION_MEMORY[new_sid] = {
            "schema": None,
            "schema_locked": False,
            "sql": None,
            "sql_questions": [],
            "sql_constraints": {},
            "chat_history": [],
            "facts": preserved_facts,
            "ts": time.time()
        }

        return {"intent": "reset"}

    ql = original.lower()
    if role == "ops":
        if "order" in ql or "orders" in ql:
            ql = "list shippings"
            original = "list shippings"

    if not prev_sql and ql.startswith(("only ", "from ")):
        if any(w in ql for w in ("shipped", "delivered", "dispatched")):
            original = "list shippings " + original
        elif "order" in ql:
            original = "list orders " + original
        else:
            original = "list customers " + original

    intent = detect_intent(original, prev_sql)

    if intent == "sql":
        if "customer" in original.lower() and "employee" in original.lower():
            return {
                "intent": "error",
                "error": "cross-schema query"
            }
    ql = original.lower()

    if intent == "sql":
        if any(w in ql for w in ("employee", "employees", "department", "departments")):
            schema_name = "hr"
        elif any(w in ql for w in ("customer", "customers", "order", "orders",
                                "shipping", "shipped", "delivered")):
            schema_name = "commerce"
        else:
            schema_name = detect_schema(ql, session["schema"])

    if intent == "chat":
        session["chat_history"].append({
            "role":"user",
            "content": original
        })
        prompt = build_chat_prompt(session)
        reply = call_chat_llm(prompt)

        session["chat_history"].append({
            "role": "assistant",
            "content": reply
        })
        session["ts"] = time.time()

        return {
            "intent": "chat",
            "message": reply,
            "sql": None,
            "rows": None
        }

    if intent == "sql":
        schema_name = detect_schema(
            original.lower(),
            session["schema"]
        )

    if intent == "explain":
        if prev_sql:
            reply = call_explain_llm(prev_sql)
        else:
            reply = call_chat_llm(
                "Explain the concept mentioned in this question:\n" + original
            )

        session["chat_history"].append({
            "role": "assistant",
            "content": reply
        })
        session["ts"] = time.time()

        return {
            "intent": "explain",
            "message": reply
        }

    if intent == "sql" and not prev_sql:
        if re.search(r"\b(they|them|those|ones)\b", original.lower()):
            return {
                "intent": "error",
                "error": "no previous sql"
            }

    if intent == "sql":
        if not prev_sql:
            session["sql_questions"] = []
        session["sql_questions"].append(original)

    if session["schema"] is None:
        session["schema"] = schema_name
    elif session["schema"] != schema_name and session["schema_locked"]:
        return {
            "intent": "error",
            "error": "Could not determine schema for query"
        }

    if prev_sql and session["schema_locked"]:
        if session["schema"] != schema_name:
            return {
                "intent": "error",
                "error": "cross-schema query"
            }

    question = original

    logging.debug("Original question: %s", original)
    logging.debug("Merged question: %s", question)

    if intent == "sql" and not prev_sql:
        normalized = normalize_question(original, role)
    else:
        normalized = original
            
    if not schema_name or schema_name not in ROLE_SCHEMA_ACCESS.get(role, set()):
        return {
            "intent": "error",
            "error": "Could not determine schema for query"
        }

    schema_text = build_schema_text(schema_name, role)
    
    prompt = build_prompt(normalized, schema_text, prev_sql, session)
    
    logging.debug("Normalized question: %s", normalized)

    constraints = derive_constraints(original, schema_name, role, prev_sql)

    is_followup = (
        prev_sql is not None
        and is_sql_followup(original.strip().lower(), prev_sql)
    )

    if is_followup:
        candidate = session["sql"]

        if constraints.get("needs_shippings"):
            candidate = ensure_shipping_join(candidate)

        candidate = apply_followup_constraints(candidate, constraints)
        candidate = enforce_country(candidate, constraints.get("country"))

    if not is_followup:
        try:
            raw = call_ollama_raw(prompt)
        except Exception:
            return {"intent": "error", "error": "Could not determine schema"}

    if not is_followup:
        candidate = clean_sql(raw)
        candidate = fix_common_literals(candidate)
        candidate = fix_table_casing(candidate)
        candidate = qualify_country(candidate)
        candidate = enforce_country(candidate, constraints.get("country"))
        candidate = enforce_shipping_identity(candidate, original, role)
        candidate = qualify_simple_select(candidate)

    if not re.search(r"\bcount\s*\(", candidate, re.IGNORECASE):
        if (
            re.search(r"FROM Customers JOIN Orders", candidate, re.IGNORECASE)
            or re.search(r"FROM Orders JOIN Customers", candidate, re.IGNORECASE)
        ):
            if not re.search(r"\bDISTINCT\b", candidate, re.IGNORECASE):
                candidate = candidate.replace("SELECT", "SELECT DISTINCT", 1)

    force_retry = False
    try:
        candidate = enforce_required_joins(candidate, constraints)
    except ValueError as e:
        force_retry = True
        reason = str(e)

    if not is_followup and not re.search(r"\blimit\b", candidate, re.IGNORECASE):
        candidate = candidate.rstrip(";") + " LIMIT 100;"

    ok, reason = valid_sql(candidate, schema_text, original)
    if force_retry:
        ok = False
    if ok:
        session["sql"] = candidate
        session["ts"] = time.time()

        try:
            rows = execute_sql(candidate)
            store_sql_success(
                question=original,
                sql=candidate,
                schema=schema_name,
                role=role
            )
            if not session["schema_locked"]:
                session["schema_locked"] = True

        except Exception as e:
            return {
                "intent": "error",
                "error": f"SQL execution failed: {e}"
            }
    
        return {
            "intent": "sql",
            "sql": candidate,
            "rows": rows
        }
    
    if RETRY_ON_INVALID:
        feedback = build_feedback_prompt(reason, question, schema_text, prev_sql)
        raw2 = call_ollama_raw(feedback)

        candidate2 = clean_sql(raw2)
        candidate2 = fix_common_literals(candidate2)
        candidate2 = fix_table_casing(candidate2)
        candidate2 = qualify_country(candidate2)
        candidate2 = enforce_shipping_identity(candidate2, original, role)
        candidate2 = enforce_country(candidate2, constraints.get("country"))

        if prev_sql and is_sql_followup(original.lower(), prev_sql):
            prev_where = extract_where_clause(prev_sql)
            if prev_where:
                if re.search(r"\bwhere\b", candidate2, re.IGNORECASE):
                    candidate2 = re.sub(
                        r"\bwhere\b",
                        f"WHERE {prev_where} AND ",
                        candidate2,
                        count=1,
                        flags=re.IGNORECASE
                    )
                else:
                    candidate2 = candidate2.replace(
                        " LIMIT",
                        f" WHERE {prev_where} LIMIT"
                    )

        try:
            candidate2 = enforce_required_joins(candidate2, constraints)
        except ValueError as e:
            return {
                "intent": "error",
                "error": f"SQL generation failed after retry: {e}"
            }

        candidate2 = qualify_simple_select(candidate2)

        if not re.search(r"\blimit\b", candidate2, re.IGNORECASE):
            candidate2 = candidate2.rstrip(";") + " LIMIT 100;"

        ok2, reason2 = valid_sql(candidate2, schema_text, original)
        if ok2:
            session["sql"] = candidate2
            session["ts"] = time.time()

            rows = execute_sql(candidate2)

            store_sql_success(
                question=original,
                sql=candidate2,
                schema=schema_name,
                role=role
            )

            store_sql_correction(
                error=reason,
                correction=candidate2,
                schema=schema_name
            )

            if not session["schema_locked"]:
                session["schema_locked"] = True

            return {
                "intent": "sql",
                "sql": candidate2,
                "rows": rows
            }
        return {
            "intent": "error",
            "error": "SQL generation failed after retry"
        }


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        "server_ollama:app",
        host="0.0.0.0",
        port=9000,
        reload=False
    )

@app.get("/voice")
def voice_page():
    return FileResponse("static/voice.html")