from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
import json, requests, re, traceback, logging, os
import sqlparse
from uuid import uuid4
from fastapi import Request, Response
from rapidfuzz import process, fuzz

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

BASE_SCHEMA = """
Table: Customers
Columns: customer_id INTEGER, first_name TEXT, last_name TEXT, age INTEGER, country TEXT

Table: Orders
Columns: order_id INTEGER, item TEXT, amount INTEGER, customer_id INTEGER

Table: Shippings
Columns: shipping_id INTEGER, status INTEGER, status_text TEXT, customer_id INTEGER
""".strip()

ROLE_SCHEMAS = {
    "admin": {
        "Customers": {"customer_id", "first_name", "last_name", "age", "country"},
        "Orders": {"order_id", "item", "amount", "customer_id"},
        "Shippings": {"shipping_id", "status", "status_text", "customer_id"},
    },

    "sales": {
        "Customers": {"customer_id", "first_name", "last_name", "country"},
        "Orders": {"order_id", "item", "customer_id"},
    },

    "ops": {
        "Customers": {"customer_id"},
        "Shippings": {"shipping_id", "status_text", "customer_id"},
    },
}

logging.basicConfig(
    filename="server_debug.log",
    level=logging.DEBUG,
    format="%(asctime)s [%(levelname)s] %(message)s"
)

OLLAMA_URL = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434/api/generate")
MODEL_NAME = os.getenv("MODEL_NAME", "deepseek-coder-v2:16b")
MAX_TOKENS = 512
TEMPERATURE = 0.0
RETRY_ON_INVALID = True

app = FastAPI(title="SQL Generator")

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
    "The country column exists ONLY in the Customers table."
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
    "NEVER use OR unless explicitly requested by the user."
    "Multiple conditions should be combined using AND by default."
    "NEVER introduce logic that broadens the result set when refining a query."
    "Follow-up queries should narrow results unless explicitly stated otherwise."
    "If the question is ambiguous or underspecified: Make the safest, most restrictive interpretation."
    "Do NOT invent business logic or thresholds."
    "Return ONLY the SQL statement."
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

Rewrite the SQL so it is valid and matches the schema.
Return ONLY the corrected SQL.
Do not use table aliases.
Always reference tables by their full table names.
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

SCHEMA_NOUNS = {
    "customer", "customers",
    "order", "orders",
    "shipping", "shippings",
    "shipment", "delivery",
    "product", "products"
}

def detect_intent(question: str) -> str:
    q = question.lower()
    return "sql" if any(n in q for n in SCHEMA_NOUNS) else "chat"

def is_explain_request(question: str) -> bool:
    q = question.lower()
    return (
        "explain" in q
        or "what does this" in q
        or "what is this" in q
        or "meaning of this" in q
    )

def extract_name(question: str) -> str | None:
    m = re.search(r"\bmy name is ([a-zA-Z]+)\b", question.lower())
    if m:
        return m.group(1).capitalize()
    return None

def is_sql_followup(question: str, prev_sql: str | None) -> bool:
    if not prev_sql:
        return False

    q = question.lower()

    pronouns = {"them", "those", "these", "they"}
    sql_actions = {
        "bought", "buy", "ordered", "order",
        "purchased", "have", "with", "from"
    }

    return any(p in q for p in pronouns) and any(a in q for a in sql_actions)


def build_schema_text(role: str) -> str:
    if role not in ROLE_SCHEMAS:
        raise HTTPException(status_code=403, detail="Invalid role")

    allowed = ROLE_SCHEMAS[role]
    out = []

    current_table = None
    for line in BASE_SCHEMA.splitlines():
        line = line.strip()
        if line.startswith("Table:"):
            table = line.split(":", 1)[1].strip()
            if table in allowed:
                current_table = table
                out.append(line)
            else:
                current_table = None
        elif line.startswith("Columns:") and current_table:
            cols = []
            for c in line.split(":", 1)[1].split(","):
                name, typ = c.strip().split()[:2]
                if name in allowed[current_table]:
                    cols.append(f"{name} {typ}")
            out.append("Columns: " + ", ".join(cols))
            out.append("")
    return "\n".join(out).strip()

def build_prompt(question: str, schema_text: str, prev_sql: str | None) -> str:
    if prev_sql:
        return f"""{SYSTEM_INSTRUCTION}

SCHEMA:
{schema_text}

Previous SQL:
{prev_sql}

User instruction:
{question}

Rewrite the SQL by applying the new instruction.
Return EXACTLY ONE valid SQL statement.
"""
    else:
        return PROMPT_TEMPLATE.format(
            system=SYSTEM_INSTRUCTION,
            schema=schema_text,
            question=question.strip()
        )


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
normalize_question MUST ONLY be used for SQL intent.
NEVER apply it to chat messages.
'''

def normalize_question(question: str) -> str:
    q = question.lower()

    if "order" in q and "country" in q:
        q += " join customers"
    
    if "total" in q or "average" in q:
        if "group" not in q:
            q += " grouped by customer"

    q = re.sub(r"\bindian\b", "from India", q)
    q = re.sub(r"\bus\b", "USA", q)
    q = re.sub(r"costing exactly (\d+)", r"amount = \1", q)
    q = re.sub(r"above (\d+)", r"amount > \1", q)
    q = re.sub(r"below (\d+)", r"amount < \1", q)
    q = re.sub(r"\bbought\b", "ordered", q)
    q = re.sub(r"\bbuy\b", "order", q)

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
        "temperature": 0.3,
        "max_tokens": 256,
        "stream": False,
    }

    r = requests.post(OLLAMA_URL, json=payload, timeout=60)
    r.raise_for_status()
    data = r.json()
    return data.get("response", "").strip()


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

def valid_sql(sql: str, schema_text: str) -> tuple[bool, str]:
    if not sql or len(sql.strip()) == 0:
        return False, "Empty output"

    if has_unbalanced_quotes(sql):
        return False, "Unbalanced quotes in SQL string literal"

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
            if "(" in c:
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

def enforce_select_rules(sql: str, question: str) -> str:
    q = question.lower()

    if "shipping" in q and "customer" not in q:
        m = re.search(r"\bfrom\s+([A-Za-z_][A-Za-z0-9_]*)", sql, re.IGNORECASE)
        if not m:
            return sql

        table = m.group(1)

        return re.sub(
            r"(?i)^select\s+.*?\s+from",
            f"SELECT {table}.shipping_id, {table}.status_text FROM",
            sql,
            count=1
        )

    return sql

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

def extract_facts(text: str) -> dict:
    facts = {}

    m = re.search(r"\bmy name is ([a-zA-Z]+)\b", text.lower())
    if m:
        facts["name"] = m.group(1).capitalize()

    return facts

def build_chat_prompt(session: dict) -> str:
    parts = [
        "You are a friendly conversational assistant.",
        "You remember previous messages in this conversation.",
        "Do NOT generate SQL.",
        "Do NOT mention databases or schemas."
    ]

    if session["facts"]:
        parts.append("Known facts about the user:")
        for k, v in session["facts"].items():
            parts.append(f"- {k}: {v}")

    for msg in session["chat_history"][-10:]:
        parts.append(f"{msg['role'].capitalize()}: {msg['content']}")
    parts.append("Assistant:")

    return "\n".join(parts)

def enforce_customer_identity(sql: str, question: str) -> str:
    q = question.lower()

    if "customer" not in q:
        return sql

    if re.search(r"first_name|last_name", sql, re.IGNORECASE):
        return sql

    m = re.search(r"select\s+(.*?)\s+from", sql, re.IGNORECASE)
    if not m:
        return sql

    return re.sub(
        r"(?i)^select\s+.*?\s+from",
        "SELECT DISTINCT Customers.customer_id, Customers.first_name, Customers.last_name FROM",
        sql,
        count=1
    )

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
        "sql": None,
        "chat_history": [],
        "facts": {},
        "ts": time.time()
    }
)

    role = q.role
    if role not in ROLE_SCHEMAS:
        raise HTTPException(status_code=403, detail="Invalid role") 
       
    schema_text = build_schema_text(role)
    prev_sql = session.get("sql")

    original = q.question.strip()
    if not original:
        raise HTTPException(status_code=400, detail="Empty question")
    if is_reset(original):
        SESSION_MEMORY.pop(sid, None)
        return {"sql": "-- session reset"}
    
    session["chat_history"].append({
        "role": "user",
        "content": original
    })

    new_facts = extract_facts(original)
    if new_facts:
        session["facts"].update(new_facts)
    
    intent = detect_intent(original)
    if intent == "chat":
        if is_explain_request(original) and prev_sql:
            reply = call_explain_llm(prev_sql)
            session["chat_history"].append({
                "role":"assistant",
                "content": reply
            })
            session["ts"] = time.time()
            return {
                "message": reply,
                "intent": "explain"
            }

        if is_sql_followup(original, prev_sql):
            intent = "sql"
        else:
            prompt = build_chat_prompt(session)
            reply = call_chat_llm(prompt)
            session["chat_history"].append({
                "role": "assistant",
                "content": reply
            })
            session["ts"] = time.time()
            return {
                "message": reply,
                "intent": "chat"
            }

    question = original
    normalized = normalize_question(question)

    logging.debug("Original question: %s", original)
    logging.debug("Merged question: %s", question)
    logging.debug("Normalized question: %s", normalized)

    prompt = build_prompt(normalized, schema_text, prev_sql)

    try:
        raw = call_ollama_raw(prompt)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

    candidate = clean_sql(raw)
    candidate = fix_common_literals(candidate)
    candidate = enforce_select_rules(candidate, normalized)
    candidate = fix_table_casing(candidate)
    candidate = enforce_customer_identity(candidate, normalized)
    candidate = qualify_country(candidate)

    ok, reason = valid_sql(candidate, schema_text)
    if ok:
        session["sql"] = candidate

        session["chat_history"].append({
            "role": "assistant",
            "content": candidate
        })

        session["ts"] = time.time()

        return {"sql": candidate}


    if RETRY_ON_INVALID:
        feedback = build_feedback_prompt(reason, question, schema_text, prev_sql)
        raw2 = call_ollama_raw(feedback)

        candidate2 = clean_sql(raw2)
        candidate2 = fix_common_literals(candidate2)
        candidate2 = enforce_select_rules(candidate2, normalized)
        candidate2 = fix_table_casing(candidate2)
        candidate2 = enforce_customer_identity(candidate2, normalized)
        candidate2 = qualify_country(candidate2)

        ok2, reason2 = valid_sql(candidate2, schema_text)
        if ok2:
            session["sql"] = candidate2

            session["chat_history"].append({
                "role": "assistant",
                "content": candidate2
            })

            session["ts"] = time.time()

            return {"sql": candidate2}



    raise HTTPException(
    status_code=400,
    detail={"error": "SQL generation failed after retry"}
)

if __name__ == "__main__":
    import uvicorn
    print("Server running at http://127.0.0.1:9000 (schema-only mode)")
    uvicorn.run("server_ollama:app", host="0.0.0.0", port=9000, reload=False)