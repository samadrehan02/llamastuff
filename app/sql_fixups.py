import re

def clean_sql(sql: str) -> str:
    if not sql:
        return ""

    sql = re.sub(r"```(?:sql)?|```", "", sql, flags=re.IGNORECASE)
    sql = re.sub(r"\s+", " ", sql.replace("\\n", " ")).strip()

    m = re.search(r"(select|with)\b.*", sql, re.IGNORECASE)
    if m:
        sql = m.group(0)

    if ";" in sql:
        sql = sql.split(";", 1)[0] + ";"

    return sql.strip()

def fix_table_casing(sql: str) -> str:
    return re.sub(r"\bcustomers\b", "Customers",
           re.sub(r"\borders\b", "Orders",
           re.sub(r"\bshippings\b", "Shippings", sql, flags=re.I),
           flags=re.I),
           flags=re.I)

def qualify_country(sql: str) -> str:
    return re.sub(
        r"\bwhere\s+country\b",
        "WHERE Customers.country",
        sql,
        flags=re.IGNORECASE
    )

def qualify_simple_select(sql: str) -> str:
    return re.sub(
        r"SELECT\s+department_name\s+FROM\s+Departments",
        "SELECT Departments.department_name FROM Departments",
        sql,
        flags=re.IGNORECASE
    )

def fix_common_literals(sql: str) -> str:
    return re.sub(r"(=\s*')([^']+?)\s*$", r"\1\2'", sql)
