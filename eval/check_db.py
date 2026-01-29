import sqlite3
import os

DB_PATH = os.path.join(os.path.dirname(__file__), "test.db")

conn = sqlite3.connect(DB_PATH)
cur = conn.cursor()

print("\n--- TABLES ---")
cur.execute("SELECT name FROM sqlite_master WHERE type='table'")
for row in cur.fetchall():
    print(row[0])

print("\n--- SAMPLE QUERIES ---")

queries = {
    "Customers from India":
        "SELECT Customers.first_name, Customers.last_name FROM Customers WHERE Customers.country = 'India';",

    "Delivered orders":
        """
        SELECT Orders.item, Shippings.status_text
        FROM Orders
        JOIN Shippings ON Orders.order_id = Shippings.order_id
        WHERE Shippings.status_text = 'Delivered';
        """,

    "Employees older than 30":
        "SELECT Employees.name FROM Employees WHERE Employees.age > 30;",

    "Employees with departments":
        """
        SELECT Employees.name, Departments.department_name
        FROM Employees
        JOIN Departments ON Employees.department_id = Departments.department_id;
        """
}

for title, sql in queries.items():
    print(f"\n{title}")
    cur.execute(sql)
    for row in cur.fetchall():
        print(row)

conn.close()
print("\n✅ DB sanity check complete")
