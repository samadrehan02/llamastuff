from schemas import SCHEMAS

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
