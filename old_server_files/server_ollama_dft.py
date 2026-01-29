from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
import json, requests, re, traceback, logging, os
import sqlparse
from fastapi.middleware.cors import CORSMiddleware
from rapidfuzz import process, fuzz


logging.basicConfig(
    filename="server_debug.log",
    level=logging.DEBUG,
    format="%(asctime)s [%(levelname)s] %(message)s"
)

OLLAMA_URL = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434/api/generate")
MODEL_NAME = os.getenv("MODEL_NAME", "llama3.1")
MAX_TOKENS = 512
TEMPERATURE = 0.0
RETRY_ON_INVALID = True

app = FastAPI(title="SQL Generator")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # local testing only
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

class Query(BaseModel):
    question: str

SCHEMA_TEXT = """
Table: Customers
Columns: customer_id INTEGER, first_name TEXT, last_name TEXT, age INTEGER, country TEXT

Table: Orders
Columns: order_id INTEGER, item TEXT, amount INTEGER, customer_id INTEGER

Table: Shippings
Columns: shipping_id INTEGER, status INTEGER, status_text TEXT, customer_id INTEGER
""".strip()

logging.info("Loaded inline schema.")

SYSTEM_INSTRUCTION = (
    "You are a SQL generator. "
    "You MUST ONLY use the schema provided below. "
    "Output EXACTLY one valid SQL statement and NOTHING ELSE. "
    "DO NOT RETURN ANYTHING OTHER THAN THE SQL STATEMENT, NO EXPLANATIONS, NO INTRO, NO OUTRO. "
    "Do not invent tables or columns. "
    "Always include Customers.first_name and Customers.last_name when querying people. "
    "Ensure the SQL is syntactically correct and executable."
    "In the sql prompt, ensure that the text in quotes, eg 'india' first letter is capitalized like 'India'."
    "Make sure SQL query is syntatically correct, all the time"
    "dont be creative, but for non non personal nouns, watch out for typos"
    "If the question mentions shipping, shipment, delivery, delivered, shipped, or pending,"
    "you MUST JOIN Customers and Shippings on customer_id."
    "If a delivery state is mentioned, you MUST filter using Shippings.status_text."
    "When returning customers, ALWAYS includuplicates."
    "always make sure that the sql query is syntactically correct"
    "Only give sql queries based on the schema provided, do not invent tables or columns."
)

PROMPT_TEMPLATE = """{system}
de customer_id, first_name, last_name."
    "Use DISTINCT when joins may create 
SCHEMA:
{schema}

User question: {question}

Return ONLY one executable SQL statement.
Use table and column names EXACTLY as defined above.
"""

FEEDBACK_PROMPT = """You previously returned invalid SQL.
Reason: {error_reason}

SCHEMA:
{schema}

Rewrite the SQL to fix the issue using ONLY the schema above.
Return ONLY the corrected SQL statement.
"""

NORMALIZATION = {
    r"\bcustmer\b": "customer",
    r"\bindai\b": "India",
    r"\bcustomers\b": "customers",
    r"\bdelivered\b": "delivered",
}

SCHEMA_SYNONYMS = {
    # entities
    "customer": "customers",
    "customers": "customers",
    "custmer": "customers",
    "custumers": "customers",
    "client": "customers",
    "clients": "customers",

    "order": "orders",
    "orders": "orders",
    "purchase": "orders",

    "shipping": "shippings",
    "shipment": "shippings",
    "shiping": "shippings",
    "delivery": "shippings",

    # status
    "delivered": "delivered",
    "shipped": "shipped",
    "pending": "pending",
    "failed": "failed",
}

STATUS_CANON = {
    "delivered": "Delivered",
    "shipped": "Shipped",
    "pending": "Pending",
    "failed": "Failed",
}

COUNTRY_FIXES = {
    "india": "India",
    "indai": "India",
    "usa": "USA",
    "us": "USA",
    "uk": "UK",
}


def normalize_question(q: str) -> str:
    q = q.strip().lower()

    # protect quoted text
    q, literals = protect_literals(q)

    # tokenize
    tokens = re.findall(r"[a-zA-Z_]+|\S", q)

    vocab = set(SCHEMA_SYNONYMS.keys())

    normalized = []
    for tok in tokens:
        if tok.isalpha():
            tok = fuzzy_fix_token(tok, vocab)

            # canonicalize schema terms
            if tok in SCHEMA_SYNONYMS:
                tok = SCHEMA_SYNONYMS[tok]

            # fix country names
            if tok in COUNTRY_FIXES:
                tok = COUNTRY_FIXES[tok]

            # normalize status words
            if tok in STATUS_CANON:
                tok = STATUS_CANON[tok].lower()

        normalized.append(tok)

    q = " ".join(normalized)

    # restore quoted literals
    q = restore_literals(q, literals)

    # collapse whitespace
    q = re.sub(r"\s+", " ", q).strip()

    return q



def build_prompt(question: str) -> str:
    return PROMPT_TEMPLATE.format(
        system=SYSTEM_INSTRUCTION,
        schema=SCHEMA_TEXT,
        question=question.strip()
    )

def build_feedback_prompt(error_reason: str) -> str:
    return f"""
Your previous SQL was invalid.

ERROR:
{error_reason}

YOU MUST FOLLOW THESE RULES:
- Use ONLY tables and columns from the schema
- If shipping/delivery is mentioned, JOIN Customers and Shippings
- Use status_text for delivery state
- Include customer_id, first_name, last_name for customer queries
- Return ONE valid SQL statement only

SCHEMA:
{SCHEMA_TEXT}
"""

def protect_literals(text: str):
    literals = {}
    idx = 0

    def repl(m):
        nonlocal idx
        key = f"__LIT_{idx}__"
        literals[key] = m.group(0)
        idx += 1
        return key

    text = re.sub(r"'[^']*'", repl, text)
    text = re.sub(r'"[^"]*"', repl, text)
    return text, literals


def restore_literals(text: str, literals: dict):
    for k, v in literals.items():
        text = text.replace(k, v)
    return text

def fuzzy_fix_token(token: str, vocab: set, threshold=88):
    if token in vocab:
        return token

    match, score, _ = process.extractOne(
        token, vocab, scorer=fuzz.ratio
    ) or (None, 0, None)

    return match if score >= threshold else token



def call_ollama_raw(prompt: str, max_tokens=MAX_TOKENS, temperature=TEMPERATURE) -> str:
    payload = {
        "model": MODEL_NAME,
        "prompt": prompt,
        "max_tokens": max_tokens,
        "temperature": temperature,
        "stream": False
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
        # fallback for NDJSON / weird output
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        for ln in reversed(lines):
            try:
                data = json.loads(ln)
                break
            except Exception:
                continue
        else:
            return text

    if isinstance(data, dict):
        for k in ("response", "text", "generated_text", "output", "result"):
            if k in data and isinstance(data[k], str):
                return data[k]

        if "choices" in data and data["choices"]:
            ch = data["choices"][0]
            if isinstance(ch, dict):
                if "message" in ch:
                    return ch["message"].get("content", "")
                if "text" in ch:
                    return ch["text"]

    return text

def clean_sql(s: str) -> str:
    if not s:
        return ""

    s = re.split(
        r"```|Here is|This query|Explanation:|I apologize|The correct SQL",
        s,
        flags=re.IGNORECASE
    )[0]

    s = s.replace("\\n", " ").replace("/n", " ")
    s = re.sub(r"[\r\n\t]+", " ", s)
    s = re.sub(r"\s+", " ", s).strip()

    s = re.sub(
        r"\bLIKE\s+%([^%]+)%",
        r"LIKE '%\1%'",
        s,
        flags=re.IGNORECASE
    )

    s = re.sub(
        r"\bstatus\s*(=|IN)\s*\(([^)]*)\)",
        lambda m: m.group(0).replace("status", "status_text")
        if any(x in m.group(2).lower() for x in ["delivered", "shipped", "pending", "failed"])
        else m.group(0),
        s,
        flags=re.IGNORECASE
    )

    s = re.sub(r"(['\"])([A-Za-z ]+)$", r"\1\2\1", s)

    s = re.sub(r"%'", "%", s)
    s = re.sub(r"'%", "%", s)

    if ";" in s:
        s = s.split(";", 1)[0]

    m = re.search(r"\b(select|with|insert|update|delete)\b.*", s, re.IGNORECASE)
    if m:
        s = m.group(0)

    return s.strip()

def clean_sql(s: str) -> str:
    if not s:
        return ""

    s = re.split(
        r"```|Here is|This query|Explanation:|I apologize|The correct SQL",
        s,
        flags=re.IGNORECASE
    )[0]

    s = s.replace("\\n", " ").replace("/n", " ")
    s = re.sub(r"[\r\n\t]+", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    s = re.sub(
        r"\bLIKE\s+%?\s*'?(.*?)'?\s*%?",
        r"LIKE '%\1%'",
        s,
        flags=re.IGNORECASE
    )

    s = re.sub(
        r"\bstatus\s*(=|IN)\s*(\([^)]+\)|'[^']+')",
        lambda m: m.group(0).replace("status", "status_text")
        if any(x in m.group(0).lower() for x in ["delivered", "shipped", "pending", "failed"])
        else m.group(0),
        s,
        flags=re.IGNORECASE
    )

    s = re.sub(r"(['\"])([A-Za-z ]+)$", r"\1\2\1", s)

    s = re.sub(r"%'", "%", s)
    s = re.sub(r"'%", "%", s)

    if ";" in s:
        s = s.split(";", 1)[0]

    m = re.search(r"\b(select|with|insert|update|delete)\b.*", s, re.IGNORECASE)
    if m:
        s = m.group(0)

    return s.strip()

def ensure_customer_identity(sql: str, question: str) -> str:
    q = question.lower()
    s = sql.lower()

    # Only enforce when intent is to LIST customers
    customer_intent = any(
        phrase in q
        for phrase in [
            "list customers",
            "show customers",
            "customers from",
            "customers who",
            "customers with",
            "customers living",
        ]
    )

    if not customer_intent:
        return sql  # DO NOTHING

    required = ["customer_id", "first_name", "last_name"]

    # Already compliant
    if all(col in s for col in required):
        return sql

    # Find SELECT ... FROM
    m = re.search(r"(select\s+)(.*?)(\s+from\s+.*)", sql, re.IGNORECASE)
    if not m:
        return sql

    # Replace SELECT list
    new_sql = (
        "SELECT DISTINCT Customers.customer_id, "
        "Customers.first_name, Customers.last_name"
        + m.group(3)
    )

    return new_sql


def parse_schema_to_map(schema_text: str):
    mapping = {}
    lines = [ln.strip() for ln in schema_text.splitlines() if ln.strip()]
    cur_table = None

    for ln in lines:
        if ln.lower().startswith("table:"):
            cur_table = ln.split(":", 1)[1].strip()
            mapping[cur_table] = set()
        elif ln.lower().startswith("columns:") and cur_table:
            cols = ln.split(":", 1)[1]
            cols = [c.strip().split()[0].strip(",") for c in cols.split(",")]
            mapping[cur_table].update(cols)

    return mapping

def extract_table_aliases(sql: str):
    """
    Returns mapping: alias -> real_table (both lowercased)
    """
    alias_map = {}

    for match in re.finditer(
        r"\b(from|join)\s+([A-Za-z_][A-Za-z0-9_]*)(?:\s+as)?\s+([A-Za-z_][A-Za-z0-9_]*)",
        sql,
        re.IGNORECASE,
    ):
        table = match.group(2).lower()
        alias = match.group(3).lower()
        alias_map[alias] = table

    return alias_map


def resolve_aliases(sql: str):
    alias_map = {}
    for m in re.finditer(r"\b(from|join)\s+(\w+)\s+(\w+)\b", sql, re.IGNORECASE):
        table, alias = m.group(2), m.group(3)
        alias_map[alias.lower()] = table
    return alias_map

def schema_check(sql: str, table_cols: dict):
    problems = []

    table_cols_lc = {
        tbl.lower(): {c.lower() for c in cols}
        for tbl, cols in table_cols.items()
    }

    alias_map = extract_table_aliases(sql)

    matches = re.findall(
        r'([A-Za-z_][A-Za-z0-9_]*)\.([A-Za-z_][A-Za-z0-9_]*)',
        sql
    )

    for tbl, col in matches:
        real_tbl = alias_map.get(tbl.lower(), tbl.lower())

        if real_tbl not in table_cols_lc:
            problems.append(f"Table {real_tbl} not in schema")
        elif col.lower() not in table_cols_lc[real_tbl]:
            problems.append(f"Column {real_tbl}.{col} not in schema")

    return problems




def intent_check(sql: str, question: str):
    q = question.lower()
    s = sql.lower()

    # Customer queries must return identity columns
    if "customer" in q:
    # Queries that are aggregations or superlatives don't need full identity columns
        if not any(
            w in q for w in [
                "count", "number", "how many",
                "oldest", "youngest",
                "maximum", "minimum", "highest", "lowest",
                "average", "avg", "sum", "total"
            ]
        ):
            if "customer_id" not in s:
                return False, "Missing required column: customer_id"
        
    SHIPPING_KEYWORDS = {"shipping", "shipment", "delivery"}
    STATUS_KEYWORDS = {"delivered", "shipped", "pending", "failed"}

    has_shipping_intent = any(w in q for w in SHIPPING_KEYWORDS | STATUS_KEYWORDS)
    has_status_intent = any(w in q for w in STATUS_KEYWORDS)

    if has_shipping_intent:
        if "exists" not in s and re.search(r"\bjoin\s+shippings\b", s) is None:
            return False, "Missing JOIN with Shippings"

    if has_status_intent:
        if "status_text" not in s and not re.search(r"\bstatus\s*(=|in)\b", s):
            return False, "Missing status filter"

    return True, ""


def valid_sql(s: str, question: str):
    if not s:
        return False, "Empty output"

    t = s.strip().lower()
    if ";" in t and t.count(";") > 1:
        return False, "Multiple statements detected"

    if not t.startswith(("select", "insert", "update", "delete", "with")):
        return False, "Invalid SQL verb"

    try:
        parsed = sqlparse.parse(s)
        if len(parsed) != 1:
            return False, "Multiple or invalid statements"
    except Exception as e:
        return False, f"SQL parse error: {e}"

    table_cols = parse_schema_to_map(SCHEMA_TEXT)
    problems = schema_check(s, table_cols)
    if problems:
        return False, "Schema mismatch: " + "; ".join(problems)
    
    ok, reason = intent_check(s, question)
    if not ok:
        return False, f"Intent Mismatch: {reason}"

    return True, ""

@app.post("/generate_sql")
def generate_sql(q: Query):
    raw_question = q.question.strip()
    if not raw_question:
        raise HTTPException(status_code=400, detail="Empty question")
    
    question = normalize_question(raw_question)

    prompt = build_prompt(question)
    logging.debug("Prompt:\n%s", prompt)

    raw = call_ollama_raw(prompt)
    candidate = clean_sql(raw)

    candidate = ensure_customer_identity(candidate, question)

    ok, reason = valid_sql(candidate, question)
    if ok:
        return {"sql": candidate}

    if RETRY_ON_INVALID:
        feedback = build_feedback_prompt(reason)
        raw2 = call_ollama_raw(feedback)
        candidate2 = clean_sql(raw2)

        ok2, reason2 = valid_sql(candidate2, question)
        if ok2:
            return {"sql": candidate2}

        raise HTTPException(
            status_code=400,
            detail={
                "error": "Both initial and retry SQL invalid",
                "initial": {"raw": raw, "candidate": candidate, "reason": reason},
                "retry": {"raw": raw2, "candidate": candidate2, "reason": reason2},
            },
        )

    raise HTTPException(status_code=400, detail={"error": "Invalid SQL", "reason": reason})

@app.get("/_health")
def health():
    return {"status": "ok"}

@app.get("/generate_sql")
def generate_sql_get(question: str):
    return generate_sql(Query(question=question))

if __name__ == "__main__":
    import uvicorn
    print("Server running at http://127.0.0.1:9000 (inline-schema mode)")
    uvicorn.run("server_ollama:app", host="0.0.0.0", port=9000, reload=False)