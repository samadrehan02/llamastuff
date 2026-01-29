import re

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

def extract_where_clause(sql: str):
    m = re.search(r"\bwhere\b(.*?)(\blimit\b|$)", sql, re.IGNORECASE)
    return m.group(1).strip() if m else None

def extract_country_from_sql(sql: str):
    m = re.search(r"Customers\.country\s*=\s*'([^']+)'", sql, re.IGNORECASE)
    return m.group(1) if m else None
