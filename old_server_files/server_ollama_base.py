print("### THIS IS THE LIVE SERVER FILE ###")

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
import json, requests, re, traceback, logging, os
import sqlparse
from fastapi.middleware.cors import CORSMiddleware
from rapidfuzz import process, fuzz

SESSION_MEMORY = {}

#Logging
logging.basicConfig(
    filename="server_debug.log",
    level=logging.DEBUG,
    format="%(asctime)s [%(levelname)s] %(message)s"
)
#Config 
OLLAMA_URL = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434/api/generate")
MODEL_NAME = os.getenv("MODEL_NAME", "llama3.1")
MAX_TOKENS = 512
TEMPERATURE = 0.0
RETRY_ON_INVALID = True

app = FastAPI(title="SQL Generator")

#for html app testing locally
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"], 
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

class Query(BaseModel):
    question: str
    session_id: str | None = None

#Schema
SCHEMA_TEXT = """
Table: Customers
Columns: customer_id INTEGER, first_name TEXT, last_name TEXT, age INTEGER, country TEXT

Table: Orders
Columns: order_id INTEGER, item TEXT, amount INTEGER, customer_id INTEGER

Table: Shippings
Columns: shipping_id INTEGER, status INTEGER, status_text TEXT, customer_id INTEGER
""".strip()


# System Prompt
SYSTEM_INSTRUCTION = (
    "You are a deterministic SQL generator.\n"

    "HARD RULES (must never be violated):\n"
    "1. Use ONLY the tables and columns present in the provided schema.\n"
    "2. Output EXACTLY ONE valid SQL statement and NOTHING ELSE.\n"
    "3. Do NOT invent, rename, or infer tables or columns.\n"
    "4. If the request cannot be answered using the schema, output:\n"
    "   SELECT 'INVALID QUESTION' AS error;\n"

    "SCHEMA USAGE RULES:\n"
    "5. When listing customers, SELECT MUST include:\n"
    "   Customers.first_name, Customers.last_name.\n"
    "6. NEVER replace customer data with order_id or shipping_id.\n"
    "7. Human-readable shipping state MUST use Shippings.status_text.\n"
    "8. Numeric status codes MUST NOT be used unless explicitly requested.\n"

    "FILTERING RULES:\n"
    "9. If a condition is mentioned (delivered, shipped, pending, country, etc.),\n"
    "   a WHERE clause enforcing that condition is MANDATORY.\n"
    "10. String comparisons must match exact values used in the data.\n"

    "JOIN RULES:\n"
    "11. Joins are allowed ONLY on valid foreign keys:\n"
    "    Customers.customer_id = Orders.customer_id\n"
    "    Customers.customer_id = Shippings.customer_id\n"
    "12. ALWAYS use explicit JOIN ... ON syntax. NEVER use implicit joins.\n"

    "SELECTION RULES:\n"
    "13. Select ONLY the columns required to answer the question.\n"
    "14. Do NOT include extra columns unless explicitly asked.\n"

    "NORMALIZATION RULES:\n"
    "15. In the final SQL result query, always capitalise the first letter of the product/country/name.\n"
    "16. Normalize country abbreviations:\n"
    "    us → USA, uk → UK, uae → UAE.\n"

    "17. Ensure the final SQL is syntactically correct and executable."

    "CRITICAL:"
    "You MUST NEVER use DELETE, UPDATE, INSERT, DROP, or ALTER."
    "Only SELECT statements are allowed."
    "CRITICAL RESTRICTIONS:"
    "You MUST NOT use SQL functions such as UPPER, LOWER, CONCAT, CASE, COALESCE,"
    "RIGHT, LEFT, SUBSTR, CAST, or any string/aggregation function unless explicitly asked."
    "Do NOT transform or format data."
    "Return raw column values only."

)

PROMPT_TEMPLATE = """{system}

SCHEMA:
{schema}

NOTE:
The user question may depend on previous conversation context.
If conditions are implied, they MUST be preserved.

User question: {question}

Return ONLY one executable SQL statement.
"""

FEEDBACK_PROMPT = """You previously returned invalid SQL.
Reason: {error_reason}

SCHEMA:
{schema}

Original question intent:
{question}

Rewrite the SQL using ONLY the schema above.
Return ONLY the corrected SQL statement.
"""

#Normalization
'''
NORMALIZATION ORDER

1. Protect literals
2. Light normalization
3. Anchor delivery terms
4. Apply schema synonyms
5. Fix typos (restricted)
6. Restore literals

'''

SCHEMA_SYNONYMS = {
    "customer": "customer",
    "customers": "customer",
    "order": "order",
    "orders": "order",
    "shipping": "shipping",
    "shipment": "shipping",
    "delivery": "shipping",
    "delivered": "Delivered",
    "pending": "Pending",
    "shipped": "Shipped"
}

SCHEMA_WORDS = set(SCHEMA_SYNONYMS.keys())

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

def normalize_light(text: str) -> str:
    text = text.lower()
    text = re.sub(r"[^\w\s!=<>]", " ", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()

def apply_schema_synonyms(text: str) -> str:
    tokens = text.split()
    return " ".join(SCHEMA_SYNONYMS.get(t, t) for t in tokens)

def fix_typos_restricted(text: str) -> str:
    tokens = text.split()
    fixed = []
    for t in tokens:
        match = process.extractOne(t, SCHEMA_WORDS, scorer=fuzz.ratio)
        if match and match[1] >= 85:
            fixed.append(match[0])
        else:
            fixed.append(t)
    return " ".join(fixed)

def anchor_delivery_terms(text: str) -> str:
    text = re.sub(
        r"\b(Delivered|Shipped|Dispatched)\b",
        r"shipping status \1",
        text,
        flags=re.IGNORECASE
    )
    return text

def normalize_question(question: str) -> str:
    protected_text, protected = protect_literals(question)
    normalized = normalize_light(protected_text)
    normalized = anchor_delivery_terms(normalized) 
    normalized = apply_schema_synonyms(normalized)
    normalized = fix_typos_restricted(normalized)
    final = restore_literals(normalized, protected)
    return final

FOLLOWUP_TRIGGERS = (
    "only",
    "also",
    "and",
    "with",
    "without",
    "exclude",
    "include",
    "same",
    "those",
    "them",
    "these",
    "now",
    "remove",
    "keep",
    "limit"
)

RESET_TRIGGERS = (
    "reset",
    "forget",
    "start over",
    "ignore previous",
    "clear filters",
    "clear previous",
)

FORBIDDEN_FUNCTIONS = (
    "upper(", "lower(", "concat(", "case ", "coalesce(",
    "substr(", "left(", "right(", "cast("
)

def has_forbidden_functions(sql: str) -> bool:
    s = sql.lower()
    return any(fn in s for fn in FORBIDDEN_FUNCTIONS)


def is_followup(text: str) -> bool:
    t = text.lower().strip()
    return any(t.startswith(k) for k in FOLLOWUP_TRIGGERS)

def is_reset(text: str) -> bool:
    t = text.lower()
    return any(k in t for k in RESET_TRIGGERS)


def merge_questions(previous: str, followup: str) -> str:
    return f"{previous}. Then apply this additional condition: {followup}."


# Ollama Call
def call_ollama_raw(prompt: str) -> str:
    payload = {
        "model": MODEL_NAME,
        "prompt": prompt,
        "temperature": TEMPERATURE,
        "max_tokens": MAX_TOKENS,
        "stream": False
    }
    r = requests.post(OLLAMA_URL, json=payload, timeout=60)
    r.raise_for_status()
    data = r.json()
    return data.get("response", "")

#SQL Cleanup
def clean_sql(s: str) -> str:
    s = re.sub(r"```(?:sql)?|```", "", s, flags=re.IGNORECASE)
    s = s.replace("\\n", " ").replace("/n", " ")
    s = re.sub(r"[\r\n\t]+", " ", s)
    s = re.sub(r"\s+", " ", s)
    s = s.strip().strip("'\"")

    m = re.search(r"(select|with|insert|update|delete)\b.*", s, re.IGNORECASE)
    return m.group(0).strip() if m else s

#Validation
def parse_schema_to_map(schema_text: str):
    mapping = {}
    cur = None
    for ln in schema_text.splitlines():
        ln = ln.strip()
        if ln.lower().startswith("table:"):
            cur = ln.split(":",1)[1].strip()
            mapping[cur] = set()
        elif ln.lower().startswith("columns:") and cur:
            cols = ln.split(":",1)[1]
            for c in cols.split(","):
                mapping[cur].add(c.strip().split()[0])
    return mapping

def extract_table_aliases(sql: str):
    """
    Returns a mapping of alias -> real table name
    Example: FROM Customers c JOIN Orders o → {'c': 'Customers', 'o': 'Orders'}
    """
    aliases = {}
    patterns = [
        r'FROM\s+(\w+)\s+(\w+)',
        r'JOIN\s+(\w+)\s+(\w+)'
    ]
    for pat in patterns:
        for table, alias in re.findall(pat, sql, flags=re.IGNORECASE):
            aliases[alias] = table
    return aliases


def schema_check(sql: str, table_cols: dict):
    problems = []

    aliases = extract_table_aliases(sql)

    for tbl, col in re.findall(r'(\w+)\.(\w+)', sql):
        real_table = aliases.get(tbl, tbl)

        if real_table not in table_cols:
            problems.append(f"Table {real_table} not in schema")
        elif col not in table_cols[real_table]:
            problems.append(f"Column {real_table}.{col} not in schema")

    return problems


def has_balanced_quotes(s: str) -> bool:
    return s.count("'") % 2 == 0

def valid_sql(s: str):
    if not s:
        return False, "Empty SQL"

    if not has_balanced_quotes(s):
        return False, "Unbalanced string quotes"

    try:
        if len(sqlparse.parse(s)) != 1:
            return False, "Multiple SQL statements"
    except Exception as e:
        return False, str(e)

    if has_forbidden_functions(s):
        return False, "Forbidden SQL function used"

    problems = schema_check(s, parse_schema_to_map(SCHEMA_TEXT))
    if problems:
        return False, "; ".join(problems)

    return True, ""

def enforces_customer_projection(sql: str) -> bool:
    sel = sql.lower().split("from")[0]
    return "first_name" in sel and "last_name" in sel

# Endpoint
@app.post("/generate_sql")
def generate_sql(q: Query):
    print(">>> generate_sql CALLED")
    return {"sql": "SELECT 1;"}



@app.get("/_health")
def health():
    return {"status": "ok"}


if __name__ == "__main__":
    import uvicorn
    print("Server running at http://127.0.0.1:9000")
    uvicorn.run("server_ollama:app", host="0.0.0.0", port=9000, reload=False)