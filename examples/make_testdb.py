"""Create a small shop database to try dbbackup on."""
import os
import random
import sqlite3
import sys

CITIES = ["Nairobi", "Mombasa", "Kisumu", "Nakuru", "Eldoret"]

SCHEMA = """
CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT, city TEXT);
CREATE TABLE products (id INTEGER PRIMARY KEY, name TEXT, price REAL);
CREATE TABLE orders (id INTEGER PRIMARY KEY,
                     customer_id INTEGER REFERENCES customers(id),
                     order_date TEXT);
CREATE TABLE order_items (id INTEGER PRIMARY KEY,
                          order_id INTEGER REFERENCES orders(id),
                          product_id INTEGER REFERENCES products(id),
                          quantity INTEGER);
CREATE INDEX orders_by_customer ON orders (customer_id);
"""


def make_db(path):
    if os.path.exists(path):
        raise SystemExit(f"{path} already exists. Delete it or choose another name.")

    random.seed(1)  # same data on every machine
    db = sqlite3.connect(path)
    db.executescript(SCHEMA)

    for i in range(1, 201):
        db.execute("INSERT INTO customers VALUES (?, ?, ?)",
                   (i, f"Customer {i}", random.choice(CITIES)))
    for i in range(1, 31):
        db.execute("INSERT INTO products VALUES (?, ?, ?)",
                   (i, f"Product {i}", random.randint(50, 5000)))
    for i in range(1, 1001):
        day = f"2026-{random.randint(1, 12):02d}-{random.randint(1, 28):02d}"
        db.execute("INSERT INTO orders VALUES (?, ?, ?)",
                   (i, random.randint(1, 200), day))
        for _ in range(random.randint(1, 5)):
            db.execute("INSERT INTO order_items (order_id, product_id, quantity) "
                       "VALUES (?, ?, ?)",
                       (i, random.randint(1, 30), random.randint(1, 10)))
    db.commit()

    for table in ["customers", "products", "orders", "order_items"]:
        count = db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
        print(f"{table}: {count} rows")
    db.close()
    print(f"Created {path}")


if __name__ == "__main__":
    make_db(sys.argv[1] if len(sys.argv) > 1 else "testshop.db")
