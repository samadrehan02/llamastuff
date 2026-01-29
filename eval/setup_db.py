import sqlite3
import os

DB_PATH = os.path.join(os.path.dirname(__file__), "test.db")

if os.path.exists(DB_PATH):
    os.remove(DB_PATH)

conn = sqlite3.connect(DB_PATH)
cur = conn.cursor()

# ---------------- COMMERCE ----------------

cur.executescript("""
CREATE TABLE Customers (
    customer_id INTEGER PRIMARY KEY,
    first_name TEXT,
    last_name TEXT,
    age INTEGER,
    country TEXT
);

CREATE TABLE Orders (
    order_id INTEGER PRIMARY KEY,
    item TEXT,
    amount INTEGER,
    customer_id INTEGER,
    FOREIGN KEY (customer_id) REFERENCES Customers(customer_id)
);

CREATE TABLE Shippings (
    shipping_id INTEGER PRIMARY KEY,
    order_id INTEGER,
    status_text TEXT,
    FOREIGN KEY (order_id) REFERENCES Orders(order_id)
);
""")

# Customers
cur.executemany(
    "INSERT INTO Customers VALUES (?, ?, ?, ?, ?)",
    [
        (1, "Aarav", "Sharma", 28, "India"),
        (2, "Emily", "Clark", 35, "USA"),
        (3, "Jonas", "Schmidt", 45, "Germany"),
    ]
)

# Orders
cur.executemany(
    "INSERT INTO Orders VALUES (?, ?, ?, ?)",
    [
        (1, "Laptop", 90000, 1),
        (2, "Office Chair", 12000, 1),
        (3, "Monitor", 30000, 2),
    ]
)

# Shippings
cur.executemany(
    "INSERT INTO Shippings VALUES (?, ?, ?)",
    [
        (1, 1, "Delivered"),
        (2, 2, "Shipped"),
        (3, 3, "Dispatched"),
    ]
)

# ---------------- HR ----------------

cur.executescript("""
CREATE TABLE Departments (
    department_id INTEGER PRIMARY KEY,
    department_name TEXT
);

CREATE TABLE Employees (
    employee_id INTEGER PRIMARY KEY,
    name TEXT,
    age INTEGER,
    department_id INTEGER,
    FOREIGN KEY (department_id) REFERENCES Departments(department_id)
);
""")

# Departments
cur.executemany(
    "INSERT INTO Departments VALUES (?, ?)",
    [
        (1, "Engineering"),
        (2, "HR"),
        (3, "Finance"),
    ]
)

# Employees
cur.executemany(
    "INSERT INTO Employees VALUES (?, ?, ?, ?)",
    [
        (1, "Rohit", 29, 1),
        (2, "Ananya", 34, 2),
        (3, "Vikram", 41, 1),
        (4, "Meera", 26, 3),
    ]
)

conn.commit()
conn.close()

print("✅ test.db created successfully")
