import sqlite3
from datetime import datetime

# ==========================================
# DATABASE CONFIGURATION
# ==========================================

DB_NAME = "surplus_food_rescue_v2.db"


# ==========================================
# DATABASE CONNECTION
# ==========================================

def connect_db():

    conn = sqlite3.connect(DB_NAME)

    conn.row_factory = sqlite3.Row

    conn.execute("PRAGMA foreign_keys = ON")

    return conn


# ==========================================
# CREATE DATABASE TABLES
# ==========================================

def create_tables():

    conn = connect_db()

    cursor = conn.cursor()

    # RESTAURANTS TABLE
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS restaurants (

            id INTEGER PRIMARY KEY AUTOINCREMENT,

            name TEXT NOT NULL,

            contact TEXT,

            phone TEXT,

            address TEXT NOT NULL,

            latitude REAL NOT NULL,

            longitude REAL NOT NULL,

            created_at TEXT

        )
    """)

    # NGOS TABLE
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS ngos (

            id INTEGER PRIMARY KEY AUTOINCREMENT,

            name TEXT NOT NULL,

            contact TEXT,

            phone TEXT,

            address TEXT NOT NULL,

            capacity REAL NOT NULL,

            latitude REAL NOT NULL,

            longitude REAL NOT NULL,

            created_at TEXT

        )
    """)

    # FOOD DONATIONS TABLE
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS donations (

            id INTEGER PRIMARY KEY AUTOINCREMENT,

            restaurant_id INTEGER NOT NULL,

            food_name TEXT NOT NULL,

            quantity_kg REAL NOT NULL,

            packets INTEGER NOT NULL,

            address TEXT NOT NULL,

            latitude REAL NOT NULL,

            longitude REAL NOT NULL,

            status TEXT DEFAULT 'Available',

            created_at TEXT,

            FOREIGN KEY (restaurant_id)
                REFERENCES restaurants(id)

        )
    """)

    conn.commit()

    conn.close()


# ==========================================
# ADD RESTAURANT
# ==========================================

def add_restaurant(
    name,
    contact,
    phone,
    address,
    lat,
    lon
):

    conn = connect_db()

    conn.execute("""
        INSERT INTO restaurants
        (
            name,
            contact,
            phone,
            address,
            latitude,
            longitude,
            created_at
        )

        VALUES (?, ?, ?, ?, ?, ?, ?)

    """, (
        name,
        contact,
        phone,
        address,
        lat,
        lon,
        datetime.now().isoformat()
    ))

    conn.commit()

    conn.close()


# ==========================================
# ADD NGO
# ==========================================

def add_ngo(
    name,
    contact,
    phone,
    address,
    capacity,
    lat,
    lon
):

    conn = connect_db()

    conn.execute("""
        INSERT INTO ngos
        (
            name,
            contact,
            phone,
            address,
            capacity,
            latitude,
            longitude,
            created_at
        )

        VALUES (?, ?, ?, ?, ?, ?, ?, ?)

    """, (
        name,
        contact,
        phone,
        address,
        capacity,
        lat,
        lon,
        datetime.now().isoformat()
    ))

    conn.commit()

    conn.close()


# ==========================================
# GET ALL RESTAURANTS
# ==========================================

def get_restaurants():

    conn = connect_db()

    rows = conn.execute("""
        SELECT *
        FROM restaurants
        ORDER BY id DESC
    """).fetchall()

    conn.close()

    return [dict(row) for row in rows]


# ==========================================
# GET ALL NGOS
# ==========================================

def get_ngos():

    conn = connect_db()

    rows = conn.execute("""
        SELECT *
        FROM ngos
        ORDER BY id DESC
    """).fetchall()

    conn.close()

    return [dict(row) for row in rows]


# ==========================================
# ADD FOOD DONATION
# ==========================================

def add_donation(
    restaurant_id,
    food_name,
    quantity_kg,
    packets
):

    conn = connect_db()

    restaurant = conn.execute("""
        SELECT
            address,
            latitude,
            longitude

        FROM restaurants

        WHERE id = ?

    """, (restaurant_id,)).fetchone()

    if restaurant is None:

        conn.close()

        raise ValueError("Restaurant not found.")

    conn.execute("""
        INSERT INTO donations
        (
            restaurant_id,
            food_name,
            quantity_kg,
            packets,
            address,
            latitude,
            longitude,
            status,
            created_at
        )

        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)

    """, (
        restaurant_id,
        food_name,
        quantity_kg,
        packets,
        restaurant["address"],
        restaurant["latitude"],
        restaurant["longitude"],
        "Available",
        datetime.now().isoformat()
    ))

    conn.commit()

    conn.close()


# ==========================================
# GET ALL FOOD DONATIONS
# ==========================================

def get_donations():

    conn = connect_db()

    rows = conn.execute("""
        SELECT
            donations.*,

            restaurants.name AS restaurant_name

        FROM donations

        JOIN restaurants

        ON donations.restaurant_id = restaurants.id

        ORDER BY donations.id DESC

    """).fetchall()

    conn.close()

    return [dict(row) for row in rows]


# ==========================================
# UPDATE DONATION STATUS
# ==========================================

def update_donation_status(
    donation_id,
    status
):

    allowed_statuses = [
        "Available",
        "Accepted",
        "Collected"
    ]

    if status not in allowed_statuses:

        raise ValueError("Invalid donation status.")

    conn = connect_db()

    conn.execute("""
        UPDATE donations

        SET status = ?

        WHERE id = ?

    """, (
        status,
        donation_id
    ))

    conn.commit()

    conn.close()


# ==========================================
# DATABASE TEST
# ==========================================

def test_database():

    conn = connect_db()

    cursor = conn.cursor()

    cursor.execute("""
        SELECT name
        FROM sqlite_master
        WHERE type = 'table'
    """)

    tables = cursor.fetchall()

    conn.close()

    return [row["name"] for row in tables]