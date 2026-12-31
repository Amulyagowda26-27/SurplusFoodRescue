
import streamlit as st
import sqlite3
import math
import pandas as pd
import io
import secrets
from datetime import date, datetime
from urllib.parse import quote
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError
import base64
import os

try:
    import qrcode
    QR_AVAILABLE = True
except ImportError:
    qrcode = None
    QR_AVAILABLE = False

# ==========================================
# 1. CONFIGURATION
# ==========================================

st.set_page_config(
    page_title="Surplus Food Rescue",
    page_icon="🍱",
    layout="wide"
)

DB_NAME = "food_rescue.db"

try:
    from streamlit_geolocation import streamlit_geolocation
    GPS_AVAILABLE = True
except ImportError:
    GPS_AVAILABLE = False

try:
    from geopy.geocoders import Nominatim
    GEOPY_AVAILABLE = True
except ImportError:
    Nominatim = None
    GEOPY_AVAILABLE = False

try:
    from geopy.geocoders import Photon
    PHOTON_AVAILABLE = True
except ImportError:
    Photon = None
    PHOTON_AVAILABLE = False

try:
    from gemini_agent import ask_gemini
except ImportError:
    try:
        from ai_agent import ask_food_rescue_ai as ask_gemini
    except ImportError:
        ask_gemini = None


# ==========================================
# 2. PAGE DESIGN
# ==========================================

st.markdown("""
<style>
.stApp {
    background-color: #f7faf8;
}
[data-testid="stSidebar"] {
    background-color: #123d32;
}
[data-testid="stSidebar"] * {
    color: white;
}
h1, h2 {
    color: #145c43;
}
</style>
""", unsafe_allow_html=True)


# ==========================================
# 3. DATABASE CONNECTION
# ==========================================

def get_connection():
    return sqlite3.connect(DB_NAME, timeout=30)



def create_database():

    with get_connection() as conn:

        conn.execute("""
        CREATE TABLE IF NOT EXISTS donations_v2 (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            restaurant TEXT NOT NULL,
            food TEXT NOT NULL,
            quantity REAL NOT NULL,
            food_type TEXT NOT NULL,
            city TEXT NOT NULL,
            address TEXT NOT NULL,
            latitude REAL,
            longitude REAL,
            expiry TEXT NOT NULL,
            status TEXT DEFAULT 'Available',
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
        """)

        conn.execute("""
        CREATE TABLE IF NOT EXISTS restaurants (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            contact TEXT,
            phone TEXT,
            city TEXT NOT NULL,
            address TEXT NOT NULL,
            latitude REAL,
            longitude REAL,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
        """)

        conn.execute("""
        CREATE TABLE IF NOT EXISTS ngos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            contact TEXT,
            phone TEXT,
            city TEXT NOT NULL,
            address TEXT NOT NULL,
            latitude REAL,
            longitude REAL,
            capacity REAL DEFAULT 50,
            accepted_foods TEXT DEFAULT 'All'
        )
        """)

        # Safe database upgrades
        migrations = {
            "restaurants": {
                "name": "TEXT DEFAULT ''",
                "contact": "TEXT DEFAULT ''",
                "phone": "TEXT DEFAULT ''",
                "city": "TEXT DEFAULT ''",
                "address": "TEXT DEFAULT ''",
                "latitude": "REAL",
                "longitude": "REAL",
                "created_at": "TEXT"
            },
            "ngos": {
                "name": "TEXT DEFAULT ''",
                "contact": "TEXT",
                "phone": "TEXT",
                "city": "TEXT DEFAULT ''",
                "address": "TEXT DEFAULT ''",
                "latitude": "REAL",
                "longitude": "REAL",
                "capacity": "REAL DEFAULT 50",
                "accepted_foods": "TEXT DEFAULT 'All'"
            },
            "donations_v2": {
                "restaurant": "TEXT DEFAULT ''",
                "food": "TEXT DEFAULT ''",
                "quantity": "REAL DEFAULT 0",
                "food_type": "TEXT DEFAULT 'Other'",
                "city": "TEXT DEFAULT ''",
                "address": "TEXT DEFAULT ''",
                "latitude": "REAL",
                "longitude": "REAL",
                "expiry": "TEXT DEFAULT ''",
                "status": "TEXT DEFAULT 'Available'",
                "created_at": "TEXT",
                "assigned_ngo_id": "INTEGER",
                "ngo_response": "TEXT DEFAULT 'Pending'",
                "assigned_at": "TEXT",
                "ngo_response_at": "TEXT",
                "pickup_status": "TEXT DEFAULT 'Pending'",
                "picked_up_at": "TEXT",
                "distribution_status": "TEXT DEFAULT 'Pending'",
                "distributed_at": "TEXT",
                "preparation_time": "TEXT",
                "storage_method": "TEXT DEFAULT ''",
                "storage_temperature": "REAL",
                "food_condition": "TEXT DEFAULT 'Not Checked'",
                "packaging_intact": "INTEGER DEFAULT 0",
                "hygiene_confirmed": "INTEGER DEFAULT 0",
                "appearance_ok": "INTEGER DEFAULT 0",
                "smell_ok": "INTEGER DEFAULT 0",
                "safety_status": "TEXT DEFAULT 'Needs Inspection'",
                "safety_notes": "TEXT DEFAULT ''",
                "safety_checked_at": "TEXT",
                "qr_token": "TEXT",
                "qr_verified": "INTEGER DEFAULT 0",
                "qr_verified_at": "TEXT",
                "qr_verified_by": "TEXT DEFAULT ''"
            }
        }

        for table, required in migrations.items():

            existing = {
                row[1] for row in
                conn.execute(
                    f"PRAGMA table_info({table})"
                ).fetchall()
            }

            for column, definition in required.items():

                if column not in existing:
                    conn.execute(
                        f"ALTER TABLE {table} ADD COLUMN {column} {definition}"
                    )

        # Give existing donations a unique QR token without changing their records.
        old_qr_rows = conn.execute(
            "SELECT id FROM donations_v2 WHERE qr_token IS NULL OR qr_token = ''"
        ).fetchall()
        for (old_donation_id,) in old_qr_rows:
            conn.execute(
                "UPDATE donations_v2 SET qr_token=? WHERE id=?",
                (secrets.token_urlsafe(24), old_donation_id)
            )

        conn.execute("""
            UPDATE restaurants
            SET created_at = CURRENT_TIMESTAMP
            WHERE created_at IS NULL OR created_at = ''
        """)

        # Donation tracking history
        conn.execute("""
        CREATE TABLE IF NOT EXISTS donation_tracking_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            donation_id INTEGER NOT NULL,
            tracking_status TEXT NOT NULL,
            note TEXT,
            updated_by TEXT DEFAULT 'System',
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
        """)

        # Add old donations to tracking history once
        conn.execute("""
        INSERT INTO donation_tracking_history
            (donation_id, tracking_status, note, updated_by)
        SELECT
            d.id,
            'Donation Created',
            'Existing donation added to tracking',
            'System'
        FROM donations_v2 d
        WHERE NOT EXISTS (
            SELECT 1
            FROM donation_tracking_history h
            WHERE h.donation_id = d.id
        )
        """)

        conn.execute("""
        UPDATE donations_v2
        SET ngo_response = 'Pending'
        WHERE ngo_response IS NULL OR ngo_response = ''
        """)

        conn.execute("""
        UPDATE donations_v2
        SET pickup_status = 'Pending'
        WHERE pickup_status IS NULL OR pickup_status = ''
        """)

        conn.execute("""
        UPDATE donations_v2
        SET distribution_status = 'Pending'
        WHERE distribution_status IS NULL OR distribution_status = ''
        """)

        conn.execute("""
        UPDATE donations_v2
        SET safety_status = 'Needs Inspection'
        WHERE safety_status IS NULL OR safety_status = ''
        """)

        # Restaurant reward ledger: one 10-point reward per distributed donation.
        conn.execute("""
        CREATE TABLE IF NOT EXISTS restaurant_reward_transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            donation_id INTEGER NOT NULL UNIQUE,
            restaurant_name TEXT NOT NULL,
            points INTEGER NOT NULL DEFAULT 10,
            reason TEXT DEFAULT 'Successful food donation',
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
        """)

        # Backfill rewards for donations already distributed before this feature.
        conn.execute("""
        INSERT OR IGNORE INTO restaurant_reward_transactions
            (donation_id, restaurant_name, points, reason)
        SELECT id, TRIM(restaurant), 10, 'Successful food donation'
        FROM donations_v2
        WHERE (distribution_status = 'Distributed' OR status = 'Distributed')
          AND restaurant IS NOT NULL AND TRIM(restaurant) <> ''
        """)

        # Feedback and rating records: one review per role for each donation.
        conn.execute("""
        CREATE TABLE IF NOT EXISTS donation_feedback (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            donation_id INTEGER NOT NULL,
            reviewer_role TEXT NOT NULL,
            reviewer_name TEXT NOT NULL,
            rating INTEGER NOT NULL CHECK(rating BETWEEN 1 AND 5),
            food_quality TEXT,
            delivery_experience TEXT,
            comments TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(donation_id, reviewer_role)
        )
        """)


create_database()


# ==========================================
# 4. LOCATION SEARCH SYSTEM
# ==========================================

def search_location(place):
    """Search Indian addresses with Nominatim and Photon as a fallback."""
    place = str(place or "").strip()
    if not place:
        return []
    if not GEOPY_AVAILABLE and not PHOTON_AVAILABLE:
        raise ImportError("Install geopy with: python -m pip install --upgrade geopy")

    queries = [place]
    if "india" not in place.lower():
        queries.append(f"{place}, India")
    if "karnataka" not in place.lower() and "india" not in place.lower():
        queries.append(f"{place}, Karnataka, India")

    results = []
    seen = set()
    errors = []

    # Primary provider: OpenStreetMap Nominatim.
    if GEOPY_AVAILABLE:
        try:
            geolocator = Nominatim(user_agent="surplus_food_rescue_project_2026")
            for query in queries:
                found = geolocator.geocode(
                    query, exactly_one=False, limit=5, timeout=15,
                    country_codes="in", addressdetails=True
                )
                for item in (found or []):
                    if item.latitude is None or item.longitude is None:
                        continue
                    key = (round(float(item.latitude), 5), round(float(item.longitude), 5))
                    if key not in seen:
                        seen.add(key)
                        results.append({
                            "address": str(item.address),
                            "latitude": float(item.latitude),
                            "longitude": float(item.longitude)
                        })
                if results:
                    return results
        except Exception as exc:
            errors.append(f"OpenStreetMap search: {exc}")

    # Backup provider: Photon. It is used only if Nominatim did not return results.
    if PHOTON_AVAILABLE:
        try:
            geolocator = Photon(user_agent="surplus_food_rescue_project_2026")
            for query in queries:
                found = geolocator.geocode(query, exactly_one=False, limit=5, timeout=20)
                for item in (found or []):
                    if item.latitude is None or item.longitude is None:
                        continue
                    key = (round(float(item.latitude), 5), round(float(item.longitude), 5))
                    if key not in seen:
                        seen.add(key)
                        results.append({
                            "address": str(item.address),
                            "latitude": float(item.latitude),
                            "longitude": float(item.longitude)
                        })
                if results:
                    return results
        except Exception as exc:
            errors.append(f"Backup location search: {exc}")

    if errors:
        raise Exception("Location search service could not be reached. Check your internet connection and try again. Details: " + " | ".join(errors))
    return results


def reverse_location(latitude, longitude):

    if not GEOPY_AVAILABLE:
        raise ImportError("Install geopy first.")

    geolocator = Nominatim(
        user_agent="surplus_food_rescue_project_v3"
    )

    result = geolocator.reverse(
        (latitude, longitude),
        exactly_one=True,
        timeout=20
    )

    if result:
        return str(result.address)

    return f"{latitude}, {longitude}"


def get_location_form(prefix):

    st.subheader("📍 Select Location")

    state_key = f"{prefix}_saved_location"
    results_key = f"{prefix}_location_results"
    selected_key = f"{prefix}_selected_result"

    mode = st.radio(
        "Choose location method",
        ["Search Location", "Use Current GPS"],
        horizontal=True,
        key=f"{prefix}_location_mode"
    )

    if mode == "Search Location":

        place = st.text_input(
            "Search address or landmark",
            placeholder="Example: Hassan Bus Stand, Hassan",
            key=f"{prefix}_place_search"
        )

        if st.button(
            "🔍 Search Location",
            key=f"{prefix}_search_button",
            use_container_width=True
        ):

            if not place.strip():
                st.warning("Please enter a location.")
                st.session_state[results_key] = []

            else:

                st.session_state.pop(selected_key, None)

                with st.spinner("Searching location..."):

                    try:
                        results = search_location(place)
                        st.session_state[results_key] = results

                        if results:
                            st.success(
                                f"{len(results)} location(s) found."
                            )
                        else:
                            st.warning("No location found. Try another landmark.")

                    except Exception as e:
                        st.error(f"Location error: {e}")

        results = st.session_state.get(results_key, [])

        if results:

            labels = [
                f"{i + 1}. {x['address']}"
                for i, x in enumerate(results)
            ]

            selected = st.selectbox(
                "Choose the correct result",
                labels,
                key=selected_key
            )

            item = results[labels.index(selected)]

            st.caption(
                f"Coordinates: {item['latitude']:.6f}, "
                f"{item['longitude']:.6f}"
            )

            if st.button(
                "✅ Use This Location",
                key=f"{prefix}_use_location",
                use_container_width=True
            ):

                st.session_state[state_key] = item
                st.success("Location saved.")
                st.rerun()

    else:

        if not GPS_AVAILABLE:

            st.error(
                "Install GPS package: "
                "python -m pip install streamlit-geolocation"
            )

        else:

            st.info(
                "Allow browser location access when prompted."
            )

            try:

                gps = streamlit_geolocation()

                if isinstance(gps, dict):

                    lat = gps.get("latitude")
                    lon = gps.get("longitude")

                    if lat is not None and lon is not None:

                        lat = float(lat)
                        lon = float(lon)

                        if -90 <= lat <= 90 and -180 <= lon <= 180:

                            address = reverse_location(lat, lon)

                            st.session_state[state_key] = {
                                "address": address,
                                "latitude": lat,
                                "longitude": lon
                            }

                            st.success("GPS location captured.")

            except Exception as e:
                st.error(f"GPS error: {e}")

    saved = st.session_state.get(state_key)

    if saved:

        st.success("Location selected successfully!")

        st.write("**Selected Address:**", saved["address"])

        st.caption(
            f"Latitude: {saved['latitude']:.6f} | "
            f"Longitude: {saved['longitude']:.6f}"
        )

        maps_url = (
            "https://www.google.com/maps/search/?api=1&query="
            f"{saved['latitude']},{saved['longitude']}"
        )

        st.link_button("📍 View in Google Maps", maps_url)

        if st.button(
            "🔄 Change Location",
            key=f"{prefix}_change_location"
        ):

            st.session_state.pop(state_key, None)
            st.session_state.pop(results_key, None)
            st.rerun()

        return saved

    return None


# ==========================================
# 5. TRACKING ID AND HISTORY FUNCTIONS
# ==========================================

def tracking_code(donation_id):
    return f"FR-{int(donation_id):06d}"


def add_tracking_event(
    donation_id,
    status,
    note="",
    updated_by="Admin"
):

    with get_connection() as conn:

        conn.execute("""
        INSERT INTO donation_tracking_history
            (donation_id, tracking_status, note, updated_by)
        VALUES (?, ?, ?, ?)
        """, (
            donation_id,
            status,
            note,
            updated_by
        ))


def get_tracking_history(donation_id):

    with get_connection() as conn:

        return conn.execute("""
        SELECT tracking_status, note, updated_by, created_at
        FROM donation_tracking_history
        WHERE donation_id = ?
        ORDER BY id ASC
        """, (donation_id,)).fetchall()


# ==========================================
# FOOD SAFETY HELPERS
# ==========================================

def evaluate_food_safety(expiry_date, condition, packaging_intact,
                         hygiene_confirmed, appearance_ok, smell_ok,
                         storage_method, preparation_time):
    """Rule-based checklist; it is not a laboratory food-safety test."""
    reasons = []
    try:
        if date.fromisoformat(str(expiry_date)) < date.today():
            reasons.append("Food expiry date has passed.")
    except (TypeError, ValueError):
        reasons.append("A valid expiry date is required.")

    if condition in ["Spoiled", "Damaged", "Possibly Contaminated"]:
        reasons.append(f"Food condition marked {condition.lower()}.")
        status = "Rejected"
    elif reasons:
        status = "Rejected"
    elif condition != "Fresh":
        status = "Needs Inspection"
        reasons.append("Food condition has not been confirmed as fresh.")
    else:
        missing = []
        if not packaging_intact: missing.append("packaging check")
        if not hygiene_confirmed: missing.append("hygiene check")
        if not appearance_ok: missing.append("appearance check")
        if not smell_ok: missing.append("smell check")
        if not storage_method or storage_method == "Not specified":
            missing.append("storage method")
        if not preparation_time:
            missing.append("preparation time")
        if missing:
            status = "Needs Inspection"
            reasons.append("Complete: " + ", ".join(missing) + ".")
        else:
            status = "Approved"
            reasons.append("All required checklist fields were completed.")

    return status, " ".join(reasons)


def get_food_safety_record(donation_id):
    with get_connection() as conn:
        return conn.execute("""
            SELECT preparation_time, storage_method, storage_temperature,
                   food_condition, packaging_intact, hygiene_confirmed,
                   appearance_ok, smell_ok, safety_status, safety_notes,
                   safety_checked_at
            FROM donations_v2 WHERE id=?
        """, (donation_id,)).fetchone()


def update_food_safety_record(donation_id, data):
    with get_connection() as conn:
        conn.execute("""
            UPDATE donations_v2 SET
                preparation_time=?, storage_method=?, storage_temperature=?,
                food_condition=?, packaging_intact=?, hygiene_confirmed=?,
                appearance_ok=?, smell_ok=?, safety_status=?, safety_notes=?,
                safety_checked_at=CURRENT_TIMESTAMP
            WHERE id=?
        """, (
            data["preparation_time"], data["storage_method"],
            data["storage_temperature"], data["food_condition"],
            int(bool(data["packaging_intact"])),
            int(bool(data["hygiene_confirmed"])),
            int(bool(data["appearance_ok"])), int(bool(data["smell_ok"])),
            data["safety_status"], data["safety_notes"], donation_id
        ))
    add_tracking_event(donation_id, f"Food Safety: {data['safety_status']}", data["safety_notes"])


# ==========================================
# 6. DONATION DATABASE FUNCTIONS
# ==========================================

def create_qr_payload(donation_id, token):
    """Create the exact text encoded in a donation's QR code."""
    return f"FOODRESCUE|{int(donation_id)}|{token}"


def make_qr_image(payload):
    """Return QR image bytes, or None when the optional package is missing."""
    if not QR_AVAILABLE:
        return None
    image = qrcode.make(payload)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    buffer.seek(0)
    return buffer.getvalue()


def get_qr_record(donation_id):
    with get_connection() as conn:
        return conn.execute("""
            SELECT id, restaurant, food, quantity, food_type, expiry,
                   status, safety_status, assigned_ngo_id, ngo_response,
                   pickup_status, qr_token, qr_verified, qr_verified_at,
                   qr_verified_by
            FROM donations_v2 WHERE id=?
        """, (donation_id,)).fetchone()


def verify_donation_qr(scanned_value, verified_by="NGO"):
    """Validate QR contents and record a one-time pickup verification."""
    parts = str(scanned_value or "").strip().split("|")
    if len(parts) != 3 or parts[0] != "FOODRESCUE":
        return False, "Invalid QR format. Scan the QR generated by this project."
    try:
        donation_id = int(parts[1])
    except ValueError:
        return False, "Invalid donation number in QR code."

    record = get_qr_record(donation_id)
    if not record or not record[11]:
        return False, "Donation QR code was not found."
    if not secrets.compare_digest(str(record[11]), parts[2]):
        return False, "QR verification failed. The code does not match this donation."
    if record[12]:
        return False, f"This QR code was already verified on {record[13] or 'an earlier date'}."
    if record[7] != "Approved":
        return False, "Food safety must be Approved before QR pickup verification."
    if record[6] in ("Expired", "Cancelled"):
        return False, f"This donation is {record[6].lower()} and cannot be picked up."
    if not record[8] or record[9] != "Accepted":
        return False, "An NGO must be assigned and must accept the donation before pickup verification."
    if record[10] == "Picked Up":
        return False, "This donation is already marked as picked up."

    with get_connection() as conn:
        conn.execute("""
            UPDATE donations_v2
            SET qr_verified=1, qr_verified_at=CURRENT_TIMESTAMP,
                qr_verified_by=?, pickup_status='Picked Up',
                picked_up_at=CURRENT_TIMESTAMP
            WHERE id=? AND qr_verified=0
        """, (str(verified_by).strip() or "NGO", donation_id))
    add_tracking_event(
        donation_id, "QR Verified - Pickup Confirmed",
        f"Donation QR successfully verified by {str(verified_by).strip() or 'NGO'}. Pickup marked as Picked Up.",
        updated_by=str(verified_by).strip() or "NGO"
    )
    return True, f"QR verified successfully. {tracking_code(donation_id)} pickup is confirmed."


def save_donation(data):

    with get_connection() as conn:

        cursor = conn.execute("""
        INSERT INTO donations_v2 (
            restaurant, food, quantity, food_type,
            city, address, latitude, longitude, expiry,
            preparation_time, storage_method, storage_temperature,
            food_condition, packaging_intact, hygiene_confirmed,
            appearance_ok, smell_ok, safety_status, safety_notes,
            safety_checked_at, qr_token, qr_verified, qr_verified_by
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, '')
        """, (
            data["restaurant"],
            data["food"],
            data["quantity"],
            data["food_type"],
            data["city"],
            data["address"],
            data["latitude"],
            data["longitude"],
            data.get("expiry", data.get("expiry_date", "")),
            data.get("preparation_time", ""),
            data.get("storage_method", "Not specified"),
            data.get("storage_temperature"),
            data.get("food_condition", "Not Checked"),
            int(bool(data.get("packaging_intact", False))),
            int(bool(data.get("hygiene_confirmed", False))),
            int(bool(data.get("appearance_ok", False))),
            int(bool(data.get("smell_ok", False))),
            data.get("safety_status", "Needs Inspection"),
            data.get("safety_notes", ""),
            data.get("safety_checked_at", None),
            secrets.token_urlsafe(24)
        ))

        donation_id = cursor.lastrowid

        conn.execute("""
        INSERT INTO donation_tracking_history
            (donation_id, tracking_status, note, updated_by)
        VALUES (?, 'Donation Created', 'Food donation registered', 'System')
        """, (donation_id,))

    sms_message = f"Food Rescue: Your donation {tracking_code(donation_id)} ({data['food']}) has been registered. Safety status: {data.get('safety_status', 'Needs Inspection')}."
    return donation_id


def get_donations():

    with get_connection() as conn:

        return conn.execute("""
        SELECT
            id, restaurant, food, quantity, food_type,
            city, address, latitude, longitude,
            expiry, status, created_at
        FROM donations_v2
        ORDER BY id DESC
        """).fetchall()


def get_tracking_record(donation_id):

    with get_connection() as conn:

        return conn.execute("""
        SELECT
            d.id, d.restaurant, d.food, d.quantity,
            d.food_type, d.city, d.address, d.expiry,
            d.status, d.created_at,
            d.assigned_ngo_id, d.ngo_response,
            d.assigned_at, d.ngo_response_at,
            d.pickup_status, d.picked_up_at,
            d.distribution_status, d.distributed_at,
            n.name, n.contact, n.phone
        FROM donations_v2 d
        LEFT JOIN ngos n ON d.assigned_ngo_id = n.id
        WHERE d.id = ?
        """, (donation_id,)).fetchone()


def get_ngo_donation_records():

    with get_connection() as conn:

        return conn.execute("""
        SELECT
            d.id, d.restaurant, d.food, d.quantity,
            d.city, d.expiry, d.status,
            d.assigned_ngo_id, d.ngo_response,
            n.name, n.phone, n.contact
        FROM donations_v2 d
        LEFT JOIN ngos n ON d.assigned_ngo_id = n.id
        ORDER BY d.id DESC
        """).fetchall()


def update_status(donation_id, status):

    with get_connection() as conn:

        old = conn.execute(
            "SELECT status FROM donations_v2 WHERE id = ?",
            (donation_id,)
        ).fetchone()

        if not old or old[0] == status:
            return

        conn.execute("""
        UPDATE donations_v2
        SET status = ?
        WHERE id = ?
        """, (status, donation_id))

        if status == "Distributed":

            conn.execute("""
            UPDATE donations_v2
            SET distribution_status = 'Distributed',
                distributed_at = COALESCE(
                    distributed_at, CURRENT_TIMESTAMP
                )
            WHERE id = ?
            """, (donation_id,))

            # Award 10 points once, including updates made through Donation Management.
            conn.execute("""
                INSERT OR IGNORE INTO restaurant_reward_transactions
                    (donation_id, restaurant_name, points, reason)
                SELECT id, TRIM(restaurant), 10, 'Successful food donation'
                FROM donations_v2
                WHERE id = ? AND restaurant IS NOT NULL AND TRIM(restaurant) <> ''
            """, (donation_id,))

        elif old[0] == "Distributed" and status != "Distributed":
            conn.execute(
                "DELETE FROM restaurant_reward_transactions WHERE donation_id = ?",
                (donation_id,)
            )

        conn.execute("""
        INSERT INTO donation_tracking_history
            (donation_id, tracking_status, note, updated_by)
        VALUES (?, ?, ?, 'Admin')
        """, (
            donation_id,
            f"Donation Status: {status}",
            f"Status changed from {old[0]} to {status}"
        ))


def refresh_expired_donations():

    with get_connection() as conn:

        rows = conn.execute("""
        SELECT id
        FROM donations_v2
        WHERE expiry < ? AND status = 'Available'
        """, (str(date.today()),)).fetchall()

        for (donation_id,) in rows:

            conn.execute("""
            UPDATE donations_v2
            SET status = 'Expired'
            WHERE id = ?
            """, (donation_id,))

            conn.execute("""
            INSERT INTO donation_tracking_history
                (donation_id, tracking_status, note, updated_by)
            VALUES (?, 'Donation Expired',
                    'Expiry date has passed', 'System')
            """, (donation_id,))


refresh_expired_donations()
# ==========================================
# 6. RESTAURANT DATABASE FUNCTIONS
# ==========================================

def save_restaurant(data):
    conn = get_connection()
    cursor = conn.cursor()

    cursor.execute("""
        INSERT INTO restaurants
        (name, contact, phone, city, address, latitude, longitude)
        VALUES (?, ?, ?, ?, ?, ?, ?)
    """, (
        data["name"],
        data["contact"],
        data["phone"],
        data["city"],
        data["address"],
        data.get("latitude"),
        data.get("longitude")
    ))

    conn.commit()
    conn.close()


def get_restaurants():
    conn = get_connection()
    cursor = conn.cursor()

    cursor.execute("""
        SELECT id, name, contact, phone, city, address,
               latitude, longitude, created_at
        FROM restaurants
        ORDER BY id DESC
    """)

    rows = cursor.fetchall()
    conn.close()
    return rows


def delete_restaurants(ids):
    if not ids:
        return

    conn = get_connection()
    cursor = conn.cursor()

    placeholders = ",".join("?" for _ in ids)

    cursor.execute(
        f"DELETE FROM restaurants WHERE id IN ({placeholders})",
        tuple(ids)
    )

    conn.commit()
    conn.close()


# ==========================================
# 7. NGO DATABASE FUNCTIONS
# ==========================================

def save_ngo(data):
    conn = get_connection()
    cursor = conn.cursor()

    cursor.execute("""
        INSERT INTO ngos
        (name, contact, phone, city, address,
         latitude, longitude, capacity, accepted_foods)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        data["name"],
        data["contact"],
        data["phone"],
        data["city"],
        data["address"],
        data.get("latitude"),
        data.get("longitude"),
        data["capacity"],
        data["accepted_foods"]
    ))

    conn.commit()
    conn.close()


def update_ngo(ngo_id, data):
    conn = get_connection()
    cursor = conn.cursor()

    cursor.execute("""
        UPDATE ngos
        SET name=?, contact=?, phone=?, city=?, address=?,
            latitude=?, longitude=?, capacity=?, accepted_foods=?
        WHERE id=?
    """, (
        data["name"],
        data["contact"],
        data["phone"],
        data["city"],
        data["address"],
        data.get("latitude"),
        data.get("longitude"),
        data["capacity"],
        data["accepted_foods"],
        ngo_id
    ))

    conn.commit()
    conn.close()


def delete_ngos(ids):
    if not ids:
        return

    conn = get_connection()
    cursor = conn.cursor()

    placeholders = ",".join("?" for _ in ids)

    # Keep donations and their tracking history.
    # Remove assignments to deleted NGOs.
    cursor.execute(
        f"""
        UPDATE donations_v2
        SET assigned_ngo_id=NULL,
            ngo_response='Pending',
            assigned_at=NULL,
            ngo_response_at=NULL
        WHERE assigned_ngo_id IN ({placeholders})
        """,
        tuple(ids)
    )

    cursor.execute(
        f"DELETE FROM ngos WHERE id IN ({placeholders})",
        tuple(ids)
    )

    conn.commit()
    conn.close()


def get_ngos():
    conn = get_connection()
    cursor = conn.cursor()

    cursor.execute("""
        SELECT id, name, contact, phone, city, address,
               latitude, longitude, capacity, accepted_foods
        FROM ngos
        ORDER BY id DESC
    """)

    rows = cursor.fetchall()
    conn.close()
    return rows


# ==========================================
# 8. DISTANCE AND NEAREST NGO FUNCTIONS
# ==========================================

def calculate_distance(lat1, lon1, lat2, lon2):
    if None in (lat1, lon1, lat2, lon2):
        return None

    try:
        lat1 = float(lat1)
        lon1 = float(lon1)
        lat2 = float(lat2)
        lon2 = float(lon2)

        radius = 6371

        lat_difference = math.radians(lat2 - lat1)
        lon_difference = math.radians(lon2 - lon1)

        a = (
            math.sin(lat_difference / 2) ** 2
            + math.cos(math.radians(lat1))
            * math.cos(math.radians(lat2))
            * math.sin(lon_difference / 2) ** 2
        )

        c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))

        return radius * c

    except (ValueError, TypeError):
        return None


def find_matching_ngos(latitude, longitude, food_type=None):
    ngos = get_ngos()
    matching = []

    for ngo in ngos:
        distance = calculate_distance(
            latitude,
            longitude,
            ngo[6],
            ngo[7]
        )

        accepted_foods = str(ngo[9] or "").lower()

        if food_type:
            if "all" not in accepted_foods:
                if food_type.lower() not in accepted_foods:
                    continue

        if distance is not None:
            matching.append({
                "id": ngo[0],
                "name": ngo[1],
                "contact": ngo[2],
                "phone": ngo[3],
                "city": ngo[4],
                "address": ngo[5],
                "distance": round(distance, 2),
                "capacity": ngo[8],
                "accepted_foods": ngo[9],
                "latitude": ngo[6],
                "longitude": ngo[7]
            })

    matching.sort(key=lambda x: x["distance"])

    return matching


def get_donation_priority(expiry_value):
    """Return a transparent urgency label based on the expiry date."""
    try:
        days_left = (date.fromisoformat(str(expiry_value)) - date.today()).days
    except (TypeError, ValueError):
        return 0, "Expiry date unavailable", "Unknown"

    if days_left <= 0:
        return 100, "Expired / expires today", "Critical"
    if days_left == 1:
        return 90, "Expires tomorrow", "High"
    if days_left <= 3:
        return 70, f"Expires in {days_left} days", "High"
    if days_left <= 7:
        return 40, f"Expires in {days_left} days", "Medium"
    return 15, f"Expires in {days_left} days", "Normal"


def get_smart_ngo_recommendations(donation):
    """Rank NGOs using distance, food compatibility and available capacity.

    This is an explainable rule-based recommendation, not a trained ML model.
    NGO capacity is treated as the registered capacity because live inventory
    tracking is not currently part of this project.
    """
    donation_id = donation[0]
    quantity = float(donation[3] or 0)
    food_type = str(donation[4] or "").strip().lower()
    latitude, longitude = donation[7], donation[8]
    safety = get_food_safety_record(donation_id)

    if not safety or safety[8] != "Approved":
        return [], "Food safety approval is required before recommendations."
    if donation[10] in ["Expired", "Cancelled"]:
        return [], "Expired or cancelled donations cannot be recommended."
    if latitude is None or longitude is None:
        return [], "Donation GPS coordinates are missing."

    candidates = find_matching_ngos(latitude, longitude, food_type)
    ranked = []
    for ngo in candidates:
        try:
            capacity = float(ngo.get("capacity") or 0)
        except (TypeError, ValueError):
            capacity = 0
        if capacity < quantity:
            continue

        # Higher score means a more suitable match: proximity + capacity fit.
        distance_score = max(0, 50 * (1 - min(ngo["distance"], 50) / 50))
        capacity_score = 30 if capacity >= quantity else 0
        food_score = 20  # candidate already passed accepted-food compatibility
        score = round(distance_score + capacity_score + food_score, 1)
        ngo["recommendation_score"] = score
        ngo["capacity_fit"] = f"{capacity:g} kg capacity for {quantity:g} kg donation"
        ngo["recommendation_reason"] = (
            f"Accepts {food_type or 'this food type'}; enough registered capacity; "
            f"{ngo['distance']} km away."
        )
        ranked.append(ngo)

    ranked.sort(key=lambda item: (-item["recommendation_score"], item["distance"]))
    if not ranked:
        return [], "No NGO currently matches food type, GPS and registered capacity."
    return ranked, ""


def directions_url(latitude, longitude):
    if latitude is None or longitude is None:
        return None

    return (
        "https://www.google.com/maps/dir/?api=1"
        f"&destination={latitude},{longitude}"
    )


# ==========================================
# 9. NGO ASSIGNMENT AND RESPONSE
# ==========================================

def assign_ngo_to_donation(donation_id, ngo_id):
    conn = get_connection()
    cursor = conn.cursor()

    cursor.execute(
        "SELECT name FROM ngos WHERE id=?",
        (ngo_id,)
    )
    ngo = cursor.fetchone()

    if not ngo:
        conn.close()
        return False

    cursor.execute("SELECT safety_status, status FROM donations_v2 WHERE id=?", (donation_id,))
    donation_check = cursor.fetchone()
    if not donation_check or donation_check[0] != "Approved" or donation_check[1] in ["Expired", "Cancelled"]:
        conn.close()
        return False

    cursor.execute("""
        UPDATE donations_v2
        SET assigned_ngo_id=?,
            ngo_response='Pending',
            assigned_at=CURRENT_TIMESTAMP,
            ngo_response_at=NULL
        WHERE id=?
    """, (ngo_id, donation_id))

    if cursor.rowcount > 0:
        conn.commit()
        conn.close()

        add_tracking_event(
            donation_id,
            "NGO Assigned",
            f"Donation assigned to {ngo[0]}"
        )
        return True

    conn.close()
    return False


def update_ngo_response(donation_id, response):
    if response not in ["Accepted", "Rejected"]:
        return False

    conn = get_connection()
    cursor = conn.cursor()

    cursor.execute("""
        SELECT ngo_response
        FROM donations_v2
        WHERE id=?
    """, (donation_id,))

    row = cursor.fetchone()

    if not row:
        conn.close()
        return False

    old_response = row[0]

    if old_response == response:
        conn.close()
        return True

    cursor.execute("""
        UPDATE donations_v2
        SET ngo_response=?,
            ngo_response_at=CURRENT_TIMESTAMP
        WHERE id=?
    """, (response, donation_id))

    conn.commit()
    conn.close()

    add_tracking_event(
        donation_id,
        f"NGO {response}",
        f"NGO response updated to {response}"
    )
    return True


# ==========================================
# 10. PICKUP STATUS
# ==========================================

def update_pickup_status(donation_id, status):
    if status not in ["Pending", "Picked Up"]:
        return False

    conn = get_connection()
    cursor = conn.cursor()

    cursor.execute("""
        SELECT pickup_status
        FROM donations_v2
        WHERE id=?
    """, (donation_id,))

    row = cursor.fetchone()

    if not row:
        conn.close()
        return False

    if row[0] == status:
        conn.close()
        return True

    if status == "Picked Up":
        cursor.execute("""
            UPDATE donations_v2
            SET pickup_status=?,
                picked_up_at=CURRENT_TIMESTAMP
            WHERE id=?
        """, (status, donation_id))
    else:
        cursor.execute("""
            UPDATE donations_v2
            SET pickup_status=?,
                picked_up_at=NULL
            WHERE id=?
        """, (status, donation_id))

    conn.commit()
    conn.close()

    add_tracking_event(
        donation_id,
        f"Pickup {status}",
        f"Pickup status changed to {status}"
    )

    return True


# ==========================================
# 11. DISTRIBUTION STATUS
# ==========================================

def update_distribution_status(donation_id, status):
    if status not in ["Pending", "Distributed"]:
        return False

    conn = get_connection()
    cursor = conn.cursor()

    cursor.execute("""
        SELECT pickup_status, distribution_status, status
        FROM donations_v2
        WHERE id=?
    """, (donation_id,))

    row = cursor.fetchone()

    if not row:
        conn.close()
        return False

    pickup_status = row[0]
    old_distribution = row[1]
    overall_status = row[2]

    if status == "Distributed" and pickup_status != "Picked Up":
        conn.close()
        return False

    if old_distribution == status:
        conn.close()
        return True

    if status == "Distributed":
        cursor.execute("""
            UPDATE donations_v2
            SET distribution_status=?,
                distributed_at=CURRENT_TIMESTAMP,
                status='Distributed'
            WHERE id=?
        """, (status, donation_id))
        cursor.execute("SELECT restaurant FROM donations_v2 WHERE id=?", (donation_id,))
        restaurant_row = cursor.fetchone()
        restaurant_name = (restaurant_row[0] or "").strip() if restaurant_row else ""
        if restaurant_name:
            cursor.execute("""
                INSERT OR IGNORE INTO restaurant_reward_transactions
                    (donation_id, restaurant_name, points, reason)
                VALUES (?, ?, 10, 'Successful food donation')
            """, (donation_id, restaurant_name))
    else:
        # If an administrator reverses a distribution, reverse its reward too.
        cursor.execute(
            "DELETE FROM restaurant_reward_transactions WHERE donation_id=?",
            (donation_id,)
        )
        cursor.execute("""
            UPDATE donations_v2
            SET distribution_status=?,
                distributed_at=NULL
            WHERE id=?
        """, (status, donation_id))

        # Do not automatically reverse Expired or Cancelled donations.
        if overall_status == "Distributed":
            cursor.execute("""
                UPDATE donations_v2
                SET status='Available'
                WHERE id=?
            """, (donation_id,))

    conn.commit()
    conn.close()

    add_tracking_event(
        donation_id,
        f"Distribution {status}",
        f"Distribution status changed to {status}"
    )

    return True


# ==========================================
# 12. GET DONATION TRACKING INFORMATION
# ==========================================

def get_tracking_id(donation_id):
    return tracking_code(donation_id)


def get_donation_by_tracking_id(code):
    code = str(code).strip().upper()

    if not code.startswith("FR-"):
        return None

    try:
        donation_id = int(code.replace("FR-", ""))
    except ValueError:
        return None

    return get_tracking_record(donation_id)


def get_tracking_history_for_donation(donation_id):
    return get_tracking_history(donation_id)


# ==========================================
# 13. DELETE DONATIONS WITH TRACKING HISTORY
# ==========================================

def delete_donations(ids):
    if not ids:
        return

    conn = get_connection()
    cursor = conn.cursor()

    placeholders = ",".join("?" for _ in ids)

    # Delete tracking history first.
    cursor.execute(
        f"""
        DELETE FROM donation_tracking_history
        WHERE donation_id IN ({placeholders})
        """,
        tuple(ids)
    )

    # Then delete donations.
    cursor.execute(
        f"""
        DELETE FROM donations_v2
        WHERE id IN ({placeholders})
        """,
        tuple(ids)
    )

    conn.commit()
    conn.close()


# ==========================================
# 14. DASHBOARD HELPER FUNCTIONS
# ==========================================

def get_tracking_counts():
    conn = get_connection()
    cursor = conn.cursor()

    cursor.execute("""
        SELECT
            COUNT(*),
            SUM(CASE WHEN ngo_response='Accepted' THEN 1 ELSE 0 END),
            SUM(CASE WHEN ngo_response='Rejected' THEN 1 ELSE 0 END),
            SUM(CASE WHEN pickup_status='Pending' THEN 1 ELSE 0 END),
            SUM(CASE WHEN pickup_status='Picked Up' THEN 1 ELSE 0 END),
            SUM(CASE WHEN distribution_status='Distributed' THEN 1 ELSE 0 END)
        FROM donations_v2
    """)

    row = cursor.fetchone()
    conn.close()

    return tuple(value or 0 for value in row)
    # ==========================================
# 15. APPLICATION STARTUP
# ==========================================


# ==========================================
# 14A. PDF REPORT GENERATOR
# ==========================================

def generate_project_pdf_report():
    """Create a downloadable PDF report from the current SQLite records."""
    try:
        from reportlab.lib import colors
        from reportlab.lib.enums import TA_CENTER
        from reportlab.lib.pagesizes import A4, landscape
        from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
        from reportlab.lib.units import mm
        from reportlab.platypus import (
            SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, PageBreak
        )
        from xml.sax.saxutils import escape
    except ImportError:
        return None

    donations = get_donations()
    restaurants = get_restaurants()
    ngos = get_ngos()
    tracking = get_tracking_counts()

    safety_statuses = {}
    for donation in donations:
        safety = get_food_safety_record(donation[0])
        status = (safety[8] if safety and safety[8] else "Needs Inspection")
        safety_statuses[status] = safety_statuses.get(status, 0) + 1

    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer, pagesize=landscape(A4),
        rightMargin=12*mm, leftMargin=12*mm,
        topMargin=14*mm, bottomMargin=14*mm
    )
    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(
        name="ReportTitle", parent=styles["Title"],
        alignment=TA_CENTER, textColor=colors.HexColor("#145c43"),
        fontSize=21, leading=25, spaceAfter=6
    ))
    styles.add(ParagraphStyle(
        name="SmallCell", parent=styles["BodyText"], fontSize=7,
        leading=9, wordWrap="CJK"
    ))
    styles.add(ParagraphStyle(
        name="SectionHeading", parent=styles["Heading2"],
        textColor=colors.HexColor("#145c43"), spaceBefore=8, spaceAfter=6
    ))

    def cell(value):
        value = "" if value is None else str(value)
        return Paragraph(escape(value), styles["SmallCell"])

    def make_table(headers, rows, widths):
        data = [[cell(h) for h in headers]]
        data.extend([[cell(v) for v in row] for row in rows])
        if len(data) == 1:
            data.append([cell("No records available") for _ in headers])
        table = Table(data, colWidths=widths, repeatRows=1, hAlign="LEFT")
        table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#145c43")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#cbd5d1")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 5),
            ("RIGHTPADDING", (0, 0), (-1, -1), 5),
            ("TOPPADDING", (0, 0), (-1, -1), 4),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1),
             [colors.white, colors.HexColor("#f1f6f3")]),
        ]))
        return table

    story = [
        Paragraph("SURPLUS FOOD RESCUE SYSTEM", styles["ReportTitle"]),
        Paragraph("Project Activity and Management Report", styles["Heading2"]),
        Paragraph("Generated on: " + datetime.now().strftime("%d-%m-%Y %I:%M %p"), styles["Normal"]),
        Spacer(1, 8),
        Paragraph("1. Project Summary", styles["SectionHeading"]),
    ]

    summary_rows = [
        ["Total donations", len(donations), "Registered restaurants", len(restaurants)],
        ["Registered NGOs", len(ngos), "Available donations", sum(1 for d in donations if d[10] == "Available")],
        ["Distributed donations", sum(1 for d in donations if d[10] == "Distributed"), "Expired donations", sum(1 for d in donations if d[10] == "Expired")],
        ["NGO accepted", tracking[1], "NGO rejected", tracking[2]],
        ["Pending pickup", tracking[3], "Picked up", tracking[4]],
        ["Distribution tracking records", tracking[5], "Total tracking records", tracking[0]],
    ]
    story.append(make_table(["Metric", "Value", "Metric", "Value"], summary_rows,
                            [65*mm, 25*mm, 65*mm, 25*mm]))

    story += [Paragraph("2. Food Safety Summary", styles["SectionHeading"])]
    safety_rows = [[status, count] for status, count in sorted(safety_statuses.items())]
    story.append(make_table(["Food safety status", "Number of donations"], safety_rows,
                            [90*mm, 45*mm]))

    story += [PageBreak(), Paragraph("3. Donation Records", styles["SectionHeading"])]
    donation_rows = []
    for d in donations:
        safety = get_food_safety_record(d[0])
        safety_status = safety[8] if safety and safety[8] else "Needs Inspection"
        donation_rows.append([
            tracking_code(d[0]), d[1], d[2], d[3], d[4], d[5], d[9], d[10], safety_status
        ])
    story.append(make_table(
        ["Tracking ID", "Restaurant", "Food", "Qty", "Food type", "City", "Expiry", "Status", "Safety"],
        donation_rows,
        [25*mm, 34*mm, 30*mm, 15*mm, 24*mm, 24*mm, 22*mm, 22*mm, 25*mm]
    ))

    story += [Spacer(1, 10), Paragraph("4. Registered Restaurants", styles["SectionHeading"])]
    restaurant_rows = [[r[1], r[2], r[3], r[4], r[5]] for r in restaurants]
    story.append(make_table(["Restaurant", "Contact person", "Phone", "City", "Address"],
                            restaurant_rows, [38*mm, 30*mm, 28*mm, 25*mm, 100*mm]))

    story += [PageBreak(), Paragraph("5. Registered NGOs", styles["SectionHeading"])]
    ngo_rows = [[n[1], n[2], n[3], n[4], n[8], n[9], n[5]] for n in ngos]
    story.append(make_table(
        ["NGO", "Contact person", "Phone", "City", "Capacity", "Accepted food", "Address"],
        ngo_rows, [35*mm, 28*mm, 27*mm, 24*mm, 20*mm, 42*mm, 75*mm]
    ))

    story += [Spacer(1, 12), Paragraph("6. Report Notes", styles["SectionHeading"])]
    story.append(Paragraph(
        "This report is generated from the records currently saved in the project's local SQLite database. "
        "Food safety checklist status is an administrative screening record and does not replace professional "
        "inspection or applicable food-safety requirements.", styles["BodyText"]
    ))

    def add_page_number(canvas, document):
        canvas.saveState()
        canvas.setFont("Helvetica", 8)
        canvas.setFillColor(colors.grey)
        canvas.drawRightString(landscape(A4)[0] - 12*mm, 7*mm,
                               "Page %s" % document.page)
        canvas.restoreState()

    doc.build(story, onFirstPage=add_page_number, onLaterPages=add_page_number)
    return buffer.getvalue()

create_database()

# ==========================================
# LANGUAGE SUPPORT: ENGLISH / KANNADA
# ==========================================
LANGUAGE_TEXT = {
    "English": {
        "Dashboard": "Dashboard",
        "Restaurant Donation": "Restaurant Donation",
        "Food Safety Records": "Food Safety Records",
        "Restaurant Registration": "Restaurant Registration",
        "NGO Registration": "NGO Registration",
        "Find Nearest NGO": "Find Nearest NGO",
        "Smart Recommendations": "Smart Recommendations",
        "NGO Acceptance / Rejection": "NGO Acceptance / Rejection",
        "Donation Tracking": "Donation Tracking",
        "Feedback & Ratings": "Feedback & Ratings",
        "QR Verification": "QR Verification",
        "Donation Management": "Donation Management",
        "PDF Reports": "PDF Reports",
        "AI Assistant": "AI Assistant",
        "Navigate": "Navigate",
        "Choose Language": "Choose Language",
        "Surplus Food Rescue System": "Surplus Food Rescue System",
        "Surplus Food Rescue Dashboard": "Surplus Food Rescue Dashboard",
        "Reducing food waste. Feeding people.": "Reducing food waste. Feeding people.",
        "Restaurant Food Donation": "Restaurant Food Donation",
        "Food Safety Records": "Food Safety Records",
        "Restaurant Registration": "Restaurant Registration",
        "NGO Registration": "NGO Registration",
        "Smart Food Rescue Recommendations": "Smart Food Rescue Recommendations",
        "NGO Acceptance / Rejection": "NGO Acceptance / Rejection",
        "Donation Tracking": "Donation Tracking",
        "Feedback and Ratings": "Feedback and Ratings",
        "QR Donation Verification": "QR Donation Verification",
        "Donation Management": "Donation Management",
        "Project PDF Reports": "Project PDF Reports",
        "Food Rescue Assistant": "Food Rescue Assistant",
        "Find Nearest NGO": "Find Nearest NGO"
    },
    "ಕನ್ನಡ": {
        "Dashboard": "ಮುಖಪುಟ",
        "Restaurant Donation": "ರೆಸ್ಟೋರೆಂಟ್ ಆಹಾರ ದಾನ",
        "Food Safety Records": "ಆಹಾರ ಸುರಕ್ಷತಾ ದಾಖಲೆಗಳು",
        "Restaurant Registration": "ರೆಸ್ಟೋರೆಂಟ್ ನೋಂದಣಿ",
        "NGO Registration": "ಎನ್‌ಜಿಒ ನೋಂದಣಿ",
        "Find Nearest NGO": "ಹತ್ತಿರದ ಎನ್‌ಜಿಒ ಹುಡುಕಿ",
        "Smart Recommendations": "ಸ್ಮಾರ್ಟ್ ಶಿಫಾರಸುಗಳು",
        "NGO Acceptance / Rejection": "ಎನ್‌ಜಿಒ ಸ್ವೀಕಾರ / ನಿರಾಕರಣೆ",
        "Donation Tracking": "ದಾನ ಟ್ರ್ಯಾಕಿಂಗ್",
        "Feedback & Ratings": "ಪ್ರತಿಕ್ರಿಯೆ ಮತ್ತು ರೇಟಿಂಗ್",
        "QR Verification": "ಕ್ಯೂಆರ್ ಪರಿಶೀಲನೆ",
        "Donation Management": "ದಾನ ನಿರ್ವಹಣೆ",
        "PDF Reports": "ಪಿಡಿಎಫ್ ವರದಿಗಳು",
        "AI Assistant": "ಎಐ ಸಹಾಯಕ",
        "Navigate": "ವಿಭಾಗ ಆಯ್ಕೆಮಾಡಿ",
        "Choose Language": "ಭಾಷೆ ಆಯ್ಕೆಮಾಡಿ",
        "Surplus Food Rescue System": "ಉಳಿದ ಆಹಾರ ರಕ್ಷಣೆ ವ್ಯವಸ್ಥೆ",
        "Surplus Food Rescue Dashboard": "ಉಳಿದ ಆಹಾರ ರಕ್ಷಣೆ ಡ್ಯಾಶ್‌ಬೋರ್ಡ್",
        "Reducing food waste. Feeding people.": "ಆಹಾರ ವ್ಯರ್ಥವನ್ನು ಕಡಿಮೆ ಮಾಡಿ. ಜನರಿಗೆ ಆಹಾರ ಒದಗಿಸಿ.",
        "Restaurant Food Donation": "ರೆಸ್ಟೋರೆಂಟ್ ಆಹಾರ ದಾನ",
        "Food Safety Records": "ಆಹಾರ ಸುರಕ್ಷತಾ ದಾಖಲೆಗಳು",
        "Restaurant Registration": "ರೆಸ್ಟೋರೆಂಟ್ ನೋಂದಣಿ",
        "NGO Registration": "ಎನ್‌ಜಿಒ ನೋಂದಣಿ",
        "Smart Food Rescue Recommendations": "ಸ್ಮಾರ್ಟ್ ಆಹಾರ ರಕ್ಷಣೆ ಶಿಫಾರಸುಗಳು",
        "NGO Acceptance / Rejection": "ಎನ್‌ಜಿಒ ಸ್ವೀಕಾರ / ನಿರಾಕರಣೆ",
        "Donation Tracking": "ದಾನ ಟ್ರ್ಯಾಕಿಂಗ್",
        "Feedback and Ratings": "ಪ್ರತಿಕ್ರಿಯೆ ಮತ್ತು ರೇಟಿಂಗ್",
        "QR Donation Verification": "ಕ್ಯೂಆರ್ ದಾನ ಪರಿಶೀಲನೆ",
        "Donation Management": "ದಾನ ನಿರ್ವಹಣೆ",
        "Project PDF Reports": "ಯೋಜನೆಯ ಪಿಡಿಎಫ್ ವರದಿಗಳು",
        "Food Rescue Assistant": "ಆಹಾರ ರಕ್ಷಣೆ ಸಹಾಯಕ",
        "Find Nearest NGO": "ಹತ್ತಿರದ ಎನ್‌ಜಿಒ ಹುಡುಕಿ"
    }
}


# Additional Indian language translations. Untranslated detailed form text
# safely falls back to English through tr().
_ADDITIONAL_LANGUAGES = {
    "हिंदी": {
        "Dashboard": "डैशबोर्ड", "Restaurant Donation": "रेस्तरां खाद्य दान",
        "Food Safety Records": "खाद्य सुरक्षा रिकॉर्ड", "Restaurant Registration": "रेस्तरां पंजीकरण",
        "NGO Registration": "एनजीओ पंजीकरण", "Find Nearest NGO": "निकटतम एनजीओ खोजें",
        "Smart Recommendations": "स्मार्ट सुझाव", "NGO Acceptance / Rejection": "एनजीओ स्वीकृति / अस्वीकृति",
        "Donation Tracking": "दान ट्रैकिंग", "Feedback & Ratings": "प्रतिक्रिया और रेटिंग",
        "QR Verification": "क्यूआर सत्यापन", "Donation Management": "दान प्रबंधन",
        "PDF Reports": "पीडीएफ रिपोर्ट", "AI Assistant": "एआई सहायक",
        "Navigate": "मेनू चुनें", "Choose Language": "भाषा चुनें",
        "Surplus Food Rescue System": "अतिरिक्त भोजन बचाव प्रणाली",
        "Surplus Food Rescue Dashboard": "अतिरिक्त भोजन बचाव डैशबोर्ड",
        "Reducing food waste. Feeding people.": "खाद्य बर्बादी कम करें। लोगों को भोजन दें।",
        "Restaurant Food Donation": "रेस्तरां खाद्य दान", "Smart Food Rescue Recommendations": "स्मार्ट खाद्य बचाव सुझाव",
        "Feedback and Ratings": "प्रतिक्रिया और रेटिंग", "QR Donation Verification": "क्यूआर दान सत्यापन",
        "Project PDF Reports": "परियोजना पीडीएफ रिपोर्ट", "Food Rescue Assistant": "खाद्य बचाव सहायक"
    },
    "తెలుగు": {
        "Dashboard": "డాష్‌బోర్డ్", "Restaurant Donation": "రెస్టారెంట్ ఆహార విరాళం",
        "Food Safety Records": "ఆహార భద్రత రికార్డులు", "Restaurant Registration": "రెస్టారెంట్ నమోదు",
        "NGO Registration": "ఎన్‌జీఓ నమోదు", "Find Nearest NGO": "సమీప ఎన్‌జీఓను కనుగొనండి",
        "Smart Recommendations": "స్మార్ట్ సూచనలు", "NGO Acceptance / Rejection": "ఎన్‌జీఓ ఆమోదం / తిరస్కరణ",
        "Donation Tracking": "విరాళాల ట్రాకింగ్", "Feedback & Ratings": "అభిప్రాయం మరియు రేటింగ్‌లు",
        "QR Verification": "క్యూఆర్ ధృవీకరణ", "Donation Management": "విరాళాల నిర్వహణ",
        "PDF Reports": "పిడిఎఫ్ నివేదికలు", "AI Assistant": "ఏఐ సహాయకుడు",
        "Navigate": "మెనూను ఎంచుకోండి", "Choose Language": "భాషను ఎంచుకోండి",
        "Surplus Food Rescue System": "మిగులు ఆహార రక్షణ వ్యవస్థ",
        "Surplus Food Rescue Dashboard": "మిగులు ఆహార రక్షణ డాష్‌బోర్డ్",
        "Reducing food waste. Feeding people.": "ఆహార వృథాను తగ్గించండి. ప్రజలకు ఆహారం అందించండి.",
        "Restaurant Food Donation": "రెస్టారెంట్ ఆహార విరాళం", "Smart Food Rescue Recommendations": "స్మార్ట్ ఆహార రక్షణ సూచనలు",
        "Feedback and Ratings": "అభిప్రాయం మరియు రేటింగ్‌లు", "QR Donation Verification": "క్యూఆర్ విరాళ ధృవీకరణ",
        "Project PDF Reports": "ప్రాజెక్ట్ పిడిఎఫ్ నివేదికలు", "Food Rescue Assistant": "ఆహార రక్షణ సహాయకుడు"
    },
    "தமிழ்": {
        "Dashboard": "முகப்புப் பலகை", "Restaurant Donation": "உணவக உணவு நன்கொடை",
        "Food Safety Records": "உணவுப் பாதுகாப்புப் பதிவுகள்", "Restaurant Registration": "உணவகப் பதிவு",
        "NGO Registration": "தொண்டு நிறுவனம் பதிவு", "Find Nearest NGO": "அருகிலுள்ள தொண்டு நிறுவனத்தைக் கண்டறி",
        "Smart Recommendations": "சிறந்த பரிந்துரைகள்", "NGO Acceptance / Rejection": "தொண்டு நிறுவனம் ஏற்றல் / நிராகரித்தல்",
        "Donation Tracking": "நன்கொடை கண்காணிப்பு", "Feedback & Ratings": "கருத்துகள் மற்றும் மதிப்பீடுகள்",
        "QR Verification": "QR சரிபார்ப்பு", "Donation Management": "நன்கொடை மேலாண்மை",
        "PDF Reports": "PDF அறிக்கைகள்", "AI Assistant": "AI உதவியாளர்",
        "Navigate": "பக்கத்தைத் தேர்ந்தெடுக்கவும்", "Choose Language": "மொழியைத் தேர்ந்தெடுக்கவும்",
        "Surplus Food Rescue System": "உபரி உணவு மீட்பு அமைப்பு",
        "Surplus Food Rescue Dashboard": "உபரி உணவு மீட்பு முகப்புப் பலகை",
        "Reducing food waste. Feeding people.": "உணவு வீணாவதைக் குறைப்போம். மக்களுக்கு உணவளிப்போம்.",
        "Restaurant Food Donation": "உணவக உணவு நன்கொடை", "Smart Food Rescue Recommendations": "சிறந்த உணவு மீட்பு பரிந்துரைகள்",
        "Feedback and Ratings": "கருத்துகள் மற்றும் மதிப்பீடுகள்", "QR Donation Verification": "QR நன்கொடை சரிபார்ப்பு",
        "Project PDF Reports": "திட்ட PDF அறிக்கைகள்", "Food Rescue Assistant": "உணவு மீட்பு உதவியாளர்"
    },
    "മലയാളം": {
        "Dashboard": "ഡാഷ്ബോർഡ്", "Restaurant Donation": "റസ്റ്റോറന്റ് ഭക്ഷ്യദാനം",
        "Food Safety Records": "ഭക്ഷ്യസുരക്ഷാ രേഖകൾ", "Restaurant Registration": "റസ്റ്റോറന്റ് രജിസ്ട്രേഷൻ",
        "NGO Registration": "എൻജിഒ രജിസ്ട്രേഷൻ", "Find Nearest NGO": "അടുത്തുള്ള എൻജിഒ കണ്ടെത്തുക",
        "Smart Recommendations": "സ്മാർട്ട് നിർദ്ദേശങ്ങൾ", "NGO Acceptance / Rejection": "എൻജിഒ അംഗീകാരം / നിരസിക്കൽ",
        "Donation Tracking": "ദാന ട്രാക്കിംഗ്", "Feedback & Ratings": "അഭിപ്രായങ്ങളും റേറ്റിംഗുകളും",
        "QR Verification": "ക്യുആർ പരിശോധന", "Donation Management": "ദാന നിയന്ത്രണം",
        "PDF Reports": "പിഡിഎഫ് റിപ്പോർട്ടുകൾ", "AI Assistant": "എഐ സഹായി",
        "Navigate": "വിഭാഗം തിരഞ്ഞെടുക്കുക", "Choose Language": "ഭാഷ തിരഞ്ഞെടുക്കുക",
        "Surplus Food Rescue System": "മിച്ചഭക്ഷണ രക്ഷാ സംവിധാനം",
        "Surplus Food Rescue Dashboard": "മിച്ചഭക്ഷണ രക്ഷാ ഡാഷ്ബോർഡ്",
        "Reducing food waste. Feeding people.": "ഭക്ഷ്യ പാഴാക്കൽ കുറയ്ക്കുക. ആളുകൾക്ക് ഭക്ഷണം നൽകുക.",
        "Restaurant Food Donation": "റസ്റ്റോറന്റ് ഭക്ഷ്യദാനം", "Smart Food Rescue Recommendations": "സ്മാർട്ട് ഭക്ഷ്യരക്ഷാ നിർദ്ദേശങ്ങൾ",
        "Feedback and Ratings": "അഭിപ്രായങ്ങളും റേറ്റിംഗുകളും", "QR Donation Verification": "ക്യുആർ ദാന പരിശോധന",
        "Project PDF Reports": "പ്രോജക്റ്റ് പിഡിഎഫ് റിപ്പോർട്ടുകൾ", "Food Rescue Assistant": "ഭക്ഷ്യരക്ഷാ സഹായി"
    },
    "मराठी": {
        "Dashboard": "डॅशबोर्ड", "Restaurant Donation": "रेस्टॉरंट अन्नदान",
        "Food Safety Records": "अन्न सुरक्षा नोंदी", "Restaurant Registration": "रेस्टॉरंट नोंदणी",
        "NGO Registration": "एनजीओ नोंदणी", "Find Nearest NGO": "जवळची एनजीओ शोधा",
        "Smart Recommendations": "स्मार्ट शिफारसी", "NGO Acceptance / Rejection": "एनजीओ स्वीकृती / नकार",
        "Donation Tracking": "दान ट्रॅकिंग", "Feedback & Ratings": "अभिप्राय आणि रेटिंग",
        "QR Verification": "क्यूआर पडताळणी", "Donation Management": "दान व्यवस्थापन",
        "PDF Reports": "पीडीएफ अहवाल", "AI Assistant": "एआय सहाय्यक",
        "Navigate": "विभाग निवडा", "Choose Language": "भाषा निवडा",
        "Surplus Food Rescue System": "अतिरिक्त अन्न बचाव प्रणाली",
        "Surplus Food Rescue Dashboard": "अतिरिक्त अन्न बचाव डॅशबोर्ड",
        "Reducing food waste. Feeding people.": "अन्नाची नासाडी कमी करा. लोकांना अन्न द्या.",
        "Restaurant Food Donation": "रेस्टॉरंट अन्नदान", "Smart Food Rescue Recommendations": "स्मार्ट अन्न बचाव शिफारसी",
        "Feedback and Ratings": "अभिप्राय आणि रेटिंग", "QR Donation Verification": "क्यूआर दान पडताळणी",
        "Project PDF Reports": "प्रकल्प पीडीएफ अहवाल", "Food Rescue Assistant": "अन्न बचाव सहाय्यक"
    }
}
LANGUAGE_TEXT.update(_ADDITIONAL_LANGUAGES)

st.sidebar.title("🍱 Surplus Food Rescue")
language = st.sidebar.selectbox("Choose Language / ಭಾಷೆ ಆಯ್ಕೆಮಾಡಿ", list(LANGUAGE_TEXT.keys()), key="app_language")
translations = LANGUAGE_TEXT[language]
def tr(value):
    return translations.get(value, value)

# ==========================================
# BASIC ROLE-BASED LOGIN
# Configure credentials in Streamlit Cloud -> App -> Settings -> Secrets.
# This provides role-based navigation for a project demonstration; it is not
# a substitute for per-user database isolation or production identity management.
# ==========================================
try:
    AUTH_CONFIG = st.secrets.get("auth", {})
except Exception:
    AUTH_CONFIG = {}
ROLE_CREDENTIALS = {
    "Admin": (str(AUTH_CONFIG.get("admin_username", "")), str(AUTH_CONFIG.get("admin_password", ""))),
    "Restaurant": (str(AUTH_CONFIG.get("restaurant_username", "")), str(AUTH_CONFIG.get("restaurant_password", ""))),
    "NGO": (str(AUTH_CONFIG.get("ngo_username", "")), str(AUTH_CONFIG.get("ngo_password", ""))),
}
configured_roles = {role: pair for role, pair in ROLE_CREDENTIALS.items() if pair[0] and pair[1]}

if not configured_roles:
    st.title("🔐 Surplus Food Rescue Login Setup")
    st.warning("Login credentials are not configured yet. Add the following under Streamlit Cloud → App settings → Secrets, then restart the app.")
    secrets_example = "[auth]\\nadmin_username = \\\"admin\\\"\\nadmin_password = \\\"CHANGE_TO_A_STRONG_PASSWORD\\\"\\nrestaurant_username = \\\"restaurant\\\"\\nrestaurant_password = \\\"CHANGE_TO_A_STRONG_PASSWORD\\\"\\nngo_username = \\\"ngo\\\"\\nngo_password = \\\"CHANGE_TO_A_STRONG_PASSWORD\\\""
    st.code(secrets_example.replace("\\n", "\n").replace("\\\"", "\""), language="toml")
    st.stop()

if st.session_state.get("authenticated"):
    st.sidebar.success(f"Signed in: {st.session_state.get('login_role', 'User')}")
    if st.sidebar.button("Log out", use_container_width=True):
        for key in ("authenticated", "login_role", "login_username"):
            st.session_state.pop(key, None)
        st.rerun()
else:
    st.title("🔐 Surplus Food Rescue Login")
    st.write("Sign in with your assigned project role to continue.")
    with st.form("project_login_form"):
        username_input = st.text_input("Username")
        password_input = st.text_input("Password", type="password")
        login_clicked = st.form_submit_button("Login", type="primary", use_container_width=True)
    if login_clicked:
        matched_role = None
        for role_name, (expected_user, expected_password) in configured_roles.items():
            if secrets.compare_digest(username_input.strip(), expected_user) and secrets.compare_digest(password_input, expected_password):
                matched_role = role_name
                break
        if matched_role:
            st.session_state["authenticated"] = True
            st.session_state["login_role"] = matched_role
            st.session_state["login_username"] = username_input.strip()
            st.rerun()
        else:
            st.error("Invalid username or password.")
    st.stop()

all_menu = [
    "Dashboard", "Restaurant Donation", "Food Safety Records",
    "Restaurant Registration", "NGO Registration", "Find Nearest NGO",
    "Smart Recommendations", "NGO Acceptance / Rejection",
    "Donation Tracking", "Feedback & Ratings", "Restaurant Rewards",
    "QR Verification", "Donation Management", "PDF Reports", "AI Assistant"
]
role_menu = {
    "Admin": all_menu,
    "Restaurant": ["Dashboard", "Restaurant Donation", "Restaurant Registration", "Donation Tracking", "Feedback & Ratings", "Restaurant Rewards"],
    "NGO": ["Dashboard", "NGO Registration", "Find Nearest NGO", "Smart Recommendations", "NGO Acceptance / Rejection", "Donation Tracking", "Feedback & Ratings", "QR Verification"]
}
menu = role_menu.get(st.session_state.get("login_role"), ["Dashboard"])
selected_page = st.sidebar.radio(tr("Navigate"), [tr(item) for item in menu])
page = menu[[tr(item) for item in menu].index(selected_page)]

st.sidebar.divider()
st.sidebar.caption(tr("Surplus Food Rescue System"))


# ==========================================
# 16. COMMON DISPLAY FUNCTIONS
# ==========================================

def show_metric(label, value):
    st.metric(label, value)


def show_location_map(latitude, longitude):
    if latitude is not None and longitude is not None:
        try:
            st.map(pd.DataFrame({
                "latitude": [float(latitude)],
                "longitude": [float(longitude)]
            }))
        except Exception:
            st.info("Map location is unavailable.")


def show_tracking_details(record):
    if not record:
        st.warning("Donation tracking details not found.")
        return

    st.subheader("Donation Information")

    # Tracking record is expected to contain donation details
    # and assigned NGO information from Part 1.
    st.write("**Tracking ID:**", tracking_code(record[0]))
    st.write("**Restaurant:**", record[1])
    st.write("**Food:**", record[2])
    st.write("**Quantity:**", record[3])
    st.write("**Food Type:**", record[4])
    st.write("**City:**", record[5])
    st.write("**Address:**", record[6])
    st.write("**Expiry Date:**", record[7])
    st.write("**Overall Status:**", record[8])
    st.write("**Created At:**", record[9])
    safety = get_food_safety_record(record[0])
    if safety:
        st.write("**Food Safety Status:**", safety[8] or "Needs Inspection")
        st.write("**Safety Notes:**", safety[9] or "No notes")


# ==========================================
# 17. DASHBOARD
# ==========================================

if page == "Dashboard":

    st.title("🍱 " + tr("Surplus Food Rescue Dashboard"))
    st.write("Manage surplus food donations and connect them with NGOs.")

    donations = get_donations()
    restaurants = get_restaurants()
    ngos = get_ngos()

    total_donations = len(donations)
    total_restaurants = len(restaurants)
    total_ngos = len(ngos)

    available = sum(1 for d in donations if d[10] == "Available")
    distributed = sum(1 for d in donations if d[10] == "Distributed")
    expired = sum(1 for d in donations if d[10] == "Expired")

    tracking_counts = get_tracking_counts()

    col1, col2, col3 = st.columns(3)

    with col1:
        show_metric("Total Donations", total_donations)

    with col2:
        show_metric("Restaurants", total_restaurants)

    with col3:
        show_metric("Registered NGOs", total_ngos)

    col4, col5, col6 = st.columns(3)

    with col4:
        show_metric("Available Donations", available)

    with col5:
        show_metric("Distributed Donations", distributed)

    with col6:
        show_metric("Expired Donations", expired)

    st.divider()
    st.subheader("Donation Tracking Summary")

    col1, col2, col3 = st.columns(3)

    with col1:
        show_metric("NGO Accepted", tracking_counts[1])

    with col2:
        show_metric("NGO Rejected", tracking_counts[2])

    with col3:
        show_metric("Pending Pickup", tracking_counts[3])

    col4, col5, col6 = st.columns(3)

    with col4:
        show_metric("Picked Up", tracking_counts[4])

    with col5:
        show_metric("Distributed", tracking_counts[5])

    with col6:
        show_metric("Total Tracking Records", tracking_counts[0])

    st.divider()
    st.subheader("Recent Donations")

    if donations:
        recent_data = []

        for d in donations[:10]:
            recent_data.append({
                "Tracking ID": tracking_code(d[0]),
                "Restaurant": d[1],
                "Food": d[2],
                "Quantity": d[3],
                "City": d[5],
                "Expiry": d[9],
                "Status": d[10]
            })

        st.dataframe(
            pd.DataFrame(recent_data),
            use_container_width=True,
            hide_index=True
        )
    else:
        st.info("No donations registered yet.")


# ==========================================
# 18. RESTAURANT DONATION
# ==========================================

elif page == "Restaurant Donation":

    st.title("🍲 " + tr("Restaurant Food Donation"))
    st.write("Complete the food details and safety checklist before submitting.")

    restaurants = get_restaurants()

    if not restaurants:
        st.warning("Please register a restaurant first.")
        st.info("Open Restaurant Registration from the sidebar.")
    else:
        restaurant_options = {f"{r[1]} - {r[4]}": r for r in restaurants}
        selected_restaurant = st.selectbox("Select Registered Restaurant", list(restaurant_options.keys()))
        restaurant = restaurant_options[selected_restaurant]

        st.write("**Restaurant:**", restaurant[1])
        st.write("**Contact Person:**", restaurant[2])
        st.write("**Phone:**", restaurant[3])
        st.write("**City:**", restaurant[4])
        st.write("**Address:**", restaurant[5])

        with st.form("donation_form"):
            food_name = st.text_input("Food Name")
            quantity = st.number_input("Quantity (kg)", min_value=0.1, step=0.5)
            food_type = st.selectbox("Food Type", ["Cooked Food", "Raw Food", "Packed Food", "Bakery Items", "Other"])
            expiry_date = st.date_input("Food Expiry Date", min_value=date.today())

            st.markdown("### Food Safety Verification")
            st.caption("Complete these checks honestly. This checklist supports screening; it cannot guarantee food safety or replace a qualified inspection.")
            preparation_time = st.text_input("Preparation date and time", placeholder="Example: 15-12-2026, 10:30 AM")
            storage_method = st.selectbox("How was the food stored?", ["Not specified", "Refrigerated", "Frozen", "Hot holding", "Room temperature", "Dry storage"])
            storage_temperature = st.number_input("Storage temperature (°C), if known", min_value=-40.0, max_value=100.0, value=0.0, step=0.5, help="Enter the measured temperature. Do not guess; requirements depend on food type and handling guidance.")
            food_condition = st.selectbox("Food condition", ["Fresh", "Not Checked", "Spoiled", "Damaged", "Possibly Contaminated"])
            packaging_intact = st.checkbox("Packaging / food containers are clean and intact")
            hygiene_confirmed = st.checkbox("Food was handled hygienically")
            appearance_ok = st.checkbox("No visible mould, pests or unusual appearance")
            smell_ok = st.checkbox("No unusual or unpleasant smell")

            submitted = st.form_submit_button("Verify Safety and Submit Donation", use_container_width=True)

            if submitted:
                if not food_name.strip():
                    st.error("Please enter the food name.")
                else:
                    safety_status, safety_notes = evaluate_food_safety(
                        expiry_date, food_condition, packaging_intact,
                        hygiene_confirmed, appearance_ok, smell_ok,
                        storage_method, preparation_time
                    )
                    donation_data = {
                        "restaurant": restaurant[1], "food": food_name.strip(),
                        "quantity": quantity, "food_type": food_type,
                        "city": restaurant[4], "address": restaurant[5],
                        "latitude": restaurant[6], "longitude": restaurant[7],
                        "expiry": str(expiry_date),
                        "preparation_time": preparation_time.strip(),
                        "storage_method": storage_method,
                        "storage_temperature": storage_temperature,
                        "food_condition": food_condition,
                        "packaging_intact": packaging_intact,
                        "hygiene_confirmed": hygiene_confirmed,
                        "appearance_ok": appearance_ok, "smell_ok": smell_ok,
                        "safety_status": safety_status, "safety_notes": safety_notes,
                        "safety_checked_at": None
                    }
                    donation_id = save_donation(donation_data)
                    if donation_id:
                        with get_connection() as conn:
                            conn.execute("UPDATE donations_v2 SET safety_checked_at=CURRENT_TIMESTAMP WHERE id=?", (donation_id,))
                        add_tracking_event(donation_id, f"Food Safety: {safety_status}", safety_notes)
                        if safety_status == "Approved":
                            st.success("Safety checklist completed. Donation is marked Approved and can proceed to NGO assignment.")
                        elif safety_status == "Rejected":
                            st.error("Donation rejected by the safety screening. It cannot be assigned to an NGO.")
                        else:
                            st.warning("Donation saved as Needs Inspection. Complete verification before NGO assignment.")
                        st.info(f"Tracking ID: {tracking_code(donation_id)}")
                        st.write("**Safety notes:**", safety_notes)


# ==========================================
# FOOD SAFETY RECORDS
# ==========================================

elif page == "Food Safety Records":
    st.title("🛡️ " + tr("Food Safety Records"))
    donations = get_donations()
    if not donations:
        st.info("No food donations have been registered.")
    else:
        safety_rows = []
        for d in donations:
            safety = get_food_safety_record(d[0])
            if safety:
                safety_rows.append({
                    "Tracking ID": tracking_code(d[0]), "Food": d[2],
                    "Restaurant": d[1], "Expiry": d[9],
                    "Food Condition": safety[3], "Storage": safety[1],
                    "Safety Status": safety[8], "Notes": safety[9]
                })
        st.dataframe(pd.DataFrame(safety_rows), use_container_width=True, hide_index=True)
        st.caption("Legacy donations may show Needs Inspection until their safety details are reviewed.")

        st.divider()
        st.subheader("Review or Update a Donation's Safety Record")
        review_options = {f"{tracking_code(d[0])} - {d[2]} - {d[1]}": d for d in donations}
        review_label = st.selectbox("Select donation to review", list(review_options.keys()))
        review_donation = review_options[review_label]
        existing_safety = get_food_safety_record(review_donation[0])
        with st.form("food_safety_review_form"):
            prep_value = st.text_input("Preparation date and time", value=(existing_safety[0] or "") if existing_safety else "")
            storage_choices = ["Not specified", "Refrigerated", "Frozen", "Hot holding", "Room temperature", "Dry storage"]
            old_storage = existing_safety[1] if existing_safety else "Not specified"
            storage_value = st.selectbox("Storage method", storage_choices, index=storage_choices.index(old_storage) if old_storage in storage_choices else 0)
            temp_value = st.number_input("Measured storage temperature (°C), if known", min_value=-40.0, max_value=100.0, value=float(existing_safety[2] or 0.0) if existing_safety else 0.0, step=0.5)
            condition_choices = ["Fresh", "Not Checked", "Spoiled", "Damaged", "Possibly Contaminated"]
            old_condition = existing_safety[3] if existing_safety else "Not Checked"
            condition_value = st.selectbox("Food condition", condition_choices, index=condition_choices.index(old_condition) if old_condition in condition_choices else 1)
            package_value = st.checkbox("Packaging / containers clean and intact", value=bool(existing_safety[4]) if existing_safety else False)
            hygiene_value = st.checkbox("Hygienic handling confirmed", value=bool(existing_safety[5]) if existing_safety else False)
            appearance_value = st.checkbox("No visible mould, pests or unusual appearance", value=bool(existing_safety[6]) if existing_safety else False)
            smell_value = st.checkbox("No unusual or unpleasant smell", value=bool(existing_safety[7]) if existing_safety else False)
            review_submit = st.form_submit_button("Save Safety Review", use_container_width=True)
            if review_submit:
                review_status, review_notes = evaluate_food_safety(
                    review_donation[9], condition_value, package_value,
                    hygiene_value, appearance_value, smell_value,
                    storage_value, prep_value
                )
                update_food_safety_record(review_donation[0], {
                    "preparation_time": prep_value, "storage_method": storage_value,
                    "storage_temperature": temp_value, "food_condition": condition_value,
                    "packaging_intact": package_value, "hygiene_confirmed": hygiene_value,
                    "appearance_ok": appearance_value, "smell_ok": smell_value,
                    "safety_status": review_status, "safety_notes": review_notes
                })
                if review_status == "Approved":
                    st.success("Safety record approved. NGO assignment is now allowed.")
                elif review_status == "Rejected":
                    st.error("Safety record rejected. NGO assignment remains blocked.")
                else:
                    st.warning("More inspection is required. NGO assignment remains blocked.")
                st.rerun()


# ==========================================
# 19. RESTAURANT REGISTRATION
# ==========================================

elif page == "Restaurant Registration":

    st.title("🏪 " + tr("Restaurant Registration"))
    st.write("Enter restaurant details and select its address using the location search.")

    # Location selector must be outside st.form so search results can be selected.
    selected_location = get_location_form("restaurant_registration")

    with st.form("restaurant_registration"):
        name = st.text_input("Restaurant Name")
        contact = st.text_input("Contact Person")
        phone = st.text_input("Phone Number")
        city = st.text_input("City")

        if selected_location:
            st.info("Selected address: " + selected_location["address"])
        else:
            st.warning("Search for an address or landmark above and click 'Use This Location'.")

        submitted = st.form_submit_button(
            "Register Restaurant", use_container_width=True
        )

        if submitted:
            if not all([name.strip(), contact.strip(), phone.strip(), city.strip()]):
                st.error("Please fill in the restaurant name, contact person, phone number and city.")
            elif not selected_location:
                st.error("Please search and select the restaurant location above before registering.")
            else:
                save_restaurant({
                    "name": name.strip(),
                    "contact": contact.strip(),
                    "phone": phone.strip(),
                    "city": city.strip(),
                    "address": selected_location["address"],
                    "latitude": selected_location["latitude"],
                    "longitude": selected_location["longitude"]
                })
                st.success("Restaurant registered successfully with GPS coordinates!")
                st.session_state.pop("restaurant_registration_saved_location", None)
                st.session_state.pop("restaurant_registration_location_results", None)
                st.rerun()

    st.divider()
    st.subheader("Registered Restaurants")
    restaurants = get_restaurants()

    if restaurants:
        restaurant_table = pd.DataFrame([
            {"ID": r[0], "Restaurant": r[1], "Contact": r[2],
             "Phone": r[3], "City": r[4], "Address": r[5]}
            for r in restaurants
        ])
        st.dataframe(restaurant_table, use_container_width=True, hide_index=True)

        selected_ids = st.multiselect(
            "Select restaurants to delete", options=[r[0] for r in restaurants],
            format_func=lambda x: next((r[1] for r in restaurants if r[0] == x), str(x))
        )
        if st.button("🗑️ Delete Selected Restaurants"):
            if selected_ids:
                delete_restaurants(selected_ids)
                st.success("Selected restaurants deleted.")
                st.rerun()
            else:
                st.warning("Select at least one restaurant.")
    else:
        st.info("No restaurants registered yet.")


# ==========================================
# 20. NGO REGISTRATION
# ==========================================

elif page == "NGO Registration":

    st.title("🤝 " + tr("NGO Registration"))
    ngos = get_ngos()

    action = st.radio(
        "Choose Action", ["Register New NGO", "Edit Existing NGO"],
        horizontal=True, key="ngo_registration_action"
    )

    selected_ngo = None
    if action == "Edit Existing NGO":
        if not ngos:
            st.warning("No NGOs are registered.")
        else:
            ngo_options = {f"{n[1]} - {n[4]}": n for n in ngos}
            selected_name = st.selectbox("Select NGO", list(ngo_options.keys()))
            selected_ngo = ngo_options[selected_name]

    if action == "Register New NGO" or selected_ngo:
        default_name = selected_ngo[1] if selected_ngo else ""
        default_contact = selected_ngo[2] if selected_ngo else ""
        default_phone = selected_ngo[3] if selected_ngo else ""
        default_city = selected_ngo[4] if selected_ngo else ""
        default_capacity = float(selected_ngo[8] or 0) if selected_ngo else 0.0
        default_foods = selected_ngo[9] if selected_ngo else "All"

        location_prefix = "ngo_edit_" + str(selected_ngo[0]) if selected_ngo else "ngo_registration"
        location_state_key = f"{location_prefix}_saved_location"
        if selected_ngo and location_state_key not in st.session_state:
            st.session_state[location_state_key] = {
                "address": selected_ngo[5],
                "latitude": selected_ngo[6],
                "longitude": selected_ngo[7]
            } if selected_ngo[6] is not None and selected_ngo[7] is not None else None

        selected_location = get_location_form(location_prefix)

        with st.form("ngo_registration"):
            name = st.text_input("NGO Name", value=default_name)
            contact = st.text_input("Contact Person", value=default_contact)
            phone = st.text_input("Phone Number", value=default_phone)
            city = st.text_input("City", value=default_city)
            if selected_location:
                st.info("Selected address: " + selected_location["address"])
            else:
                st.warning("Search and select the NGO address above.")

            capacity = st.number_input(
                "Food Capacity (kg)", min_value=0.0,
                value=default_capacity, step=1.0
            )
            valid_foods = ["All", "Cooked Food", "Raw Food", "Packed Food", "Bakery Items", "Other"]
            accepted_foods = st.multiselect(
                "Accepted Food Types", valid_foods,
                default=[x.strip() for x in str(default_foods).split(",") if x.strip() in valid_foods]
            )
            submitted = st.form_submit_button("Save NGO Details", use_container_width=True)

            if submitted:
                if not all([name.strip(), contact.strip(), phone.strip(), city.strip()]):
                    st.error("Please fill in all required fields.")
                elif not selected_location:
                    st.error("Please search and select the NGO location above before saving.")
                elif not accepted_foods:
                    st.error("Select at least one accepted food type.")
                else:
                    ngo_data = {
                        "name": name.strip(), "contact": contact.strip(),
                        "phone": phone.strip(), "city": city.strip(),
                        "address": selected_location["address"],
                        "latitude": selected_location["latitude"],
                        "longitude": selected_location["longitude"],
                        "capacity": capacity,
                        "accepted_foods": ", ".join(accepted_foods)
                    }
                    if selected_ngo:
                        update_ngo(selected_ngo[0], ngo_data)
                        st.success("NGO details updated.")
                    else:
                        save_ngo(ngo_data)
                        st.success("NGO registered successfully!")
                    st.session_state.pop(location_state_key, None)
                    st.session_state.pop(f"{location_prefix}_location_results", None)
                    st.rerun()

    st.divider()
    st.subheader("Registered NGOs")
    ngos = get_ngos()
    if ngos:
        ngo_table = pd.DataFrame([
            {"ID": n[0], "NGO Name": n[1], "Contact": n[2], "Phone": n[3],
             "City": n[4], "Address": n[5], "Capacity (kg)": n[8],
             "Accepted Foods": n[9]}
            for n in ngos
        ])
        st.dataframe(ngo_table, use_container_width=True, hide_index=True)
        selected_ids = st.multiselect(
            "Select NGOs to delete", options=[n[0] for n in ngos],
            format_func=lambda x: next((n[1] for n in ngos if n[0] == x), str(x))
        )
        if st.button("🗑️ Delete Selected NGOs"):
            if selected_ids:
                delete_ngos(selected_ids)
                st.success("Selected NGOs deleted.")
                st.rerun()
            else:
                st.warning("Select at least one NGO.")
    else:
        st.info("No NGOs registered yet.")


# ==========================================
# 21. FIND NEAREST NGO
# ==========================================

elif page == "Find Nearest NGO":

    st.title("📍 " + tr("Find Nearest NGO"))

    donations = get_donations()

    if not donations:
        st.info("No donations are available.")
    else:

        donation_options = {
            f"{tracking_code(d[0])} - {d[1]} - {d[2]}": d
            for d in donations
        }

        selected_donation_name = st.selectbox(
            "Select Donation",
            list(donation_options.keys())
        )

        donation = donation_options[selected_donation_name]
        safety_record = get_food_safety_record(donation[0])

        if not safety_record or safety_record[8] != "Approved":
            st.error("This donation has not passed food safety verification. NGO matching is blocked.")
        elif donation[7] is None or donation[8] is None:
            st.warning(
                "This donation does not have saved GPS coordinates. "
                "Nearest NGO distance cannot be calculated."
            )
        else:

            matching_ngos = find_matching_ngos(
                donation[7],
                donation[8],
                donation[4]
            )

            if matching_ngos:

                st.success(f"{len(matching_ngos)} matching NGOs found.")

                for ngo in matching_ngos:

                    with st.container(border=True):

                        st.subheader(ngo["name"])
                        st.write("**City:**", ngo["city"])
                        st.write("**Address:**", ngo["address"])
                        st.write("**Phone:**", ngo["phone"])
                        st.write("**Distance:**", f'{ngo["distance"]} km')
                        st.write("**Capacity:**", ngo["capacity"], "kg")

                        map_url = directions_url(
                            ngo.get("latitude"),
                            ngo.get("longitude")
                        )

                        if map_url:
                            st.link_button(
                                "Get Directions",
                                map_url
                            )

            else:
                st.warning(
                    "No matching NGOs with saved GPS coordinates were found."
                )


# ==========================================
# 22. SMART FOOD AND NGO RECOMMENDATIONS
# ==========================================

elif page == "Smart Recommendations":

    st.title("🧠 " + tr("Smart Food Rescue Recommendations"))
    st.caption("Rule-based recommendations using expiry, food type, distance and registered NGO capacity.")
    st.info("This version uses explainable rules, not a trained AI/ML model. NGO capacity is the registered capacity, not live available stock.")

    all_donations = get_donations()
    if not all_donations:
        st.info("No donations are available yet.")
    else:
        priority_rows = []
        for item in all_donations:
            urgency_score, urgency_text, urgency_level = get_donation_priority(item[9])
            safety_row = get_food_safety_record(item[0])
            safety_value = safety_row[8] if safety_row else "Needs Inspection"
            tracking_row = get_tracking_record(item[0])
            assigned_id = tracking_row[10] if tracking_row else None
            priority_rows.append({
                "Tracking ID": tracking_code(item[0]),
                "Food": item[2],
                "Quantity (kg)": item[3],
                "Expiry Priority": urgency_level,
                "Expiry": urgency_text,
                "Food Safety": safety_value,
                "NGO Assignment": "Assigned" if assigned_id else "Not assigned",
                "Priority Score": urgency_score
            })

        st.subheader("1. Food donation priority")
        st.write("Donations with less time before expiry are shown with higher priority.")
        priority_df = pd.DataFrame(priority_rows).sort_values(
            by=["Priority Score", "Tracking ID"], ascending=[False, True]
        )
        st.dataframe(priority_df.drop(columns=["Priority Score"]), use_container_width=True, hide_index=True)

        eligible = [d for d in all_donations if d[10] not in ["Expired", "Cancelled"]]
        if eligible:
            st.divider()
            st.subheader("2. Best NGO and distribution recommendation")
            donation_choices = {
                f"{tracking_code(d[0])} - {d[2]} - {d[3]} kg": d
                for d in eligible
            }
            selected_label = st.selectbox("Choose a donation", list(donation_choices.keys()))
            selected_donation = donation_choices[selected_label]
            urgency_score, urgency_text, urgency_level = get_donation_priority(selected_donation[9])
            st.write(f"**Food priority:** {urgency_level} — {urgency_text}")
            st.write(f"**Quantity:** {selected_donation[3]} kg | **Food type:** {selected_donation[4]}")

            recommendations, recommendation_error = get_smart_ngo_recommendations(selected_donation)
            if recommendation_error:
                st.warning(recommendation_error)
            else:
                st.success(f"{len(recommendations)} suitable NGO recommendation(s) found.")
                selected_recommendation = None
                for rank, ngo in enumerate(recommendations[:5], start=1):
                    with st.container(border=True):
                        st.subheader(f"#{rank} {ngo['name']} — Match score: {ngo['recommendation_score']}/100")
                        st.write(f"**Distance:** {ngo['distance']} km")
                        st.write(f"**Capacity fit:** {ngo['capacity_fit']}")
                        st.write(f"**Accepted food:** {ngo['accepted_foods']}")
                        st.caption(ngo['recommendation_reason'])
                        map_link = directions_url(ngo.get("latitude"), ngo.get("longitude"))
                        if map_link:
                            st.link_button("Get Directions", map_link, key=f"smart_map_{selected_donation[0]}_{ngo['id']}")
                selected_recommendation = recommendations[0]
                st.success(f"Top recommendation: {selected_recommendation['name']}")
                current_tracking = get_tracking_record(selected_donation[0])
                current_ngo_id = current_tracking[10] if current_tracking else None
                if current_ngo_id:
                    st.info("This donation already has an NGO assigned. Review it in NGO Acceptance / Rejection or Donation Tracking.")
                elif st.button("Assign donation to top recommended NGO", key=f"smart_assign_{selected_donation[0]}"):
                    if assign_ngo_to_donation(selected_donation[0], selected_recommendation["id"]):
                        st.success(f"Donation assigned to {selected_recommendation['name']}. NGO response is pending.")
                        st.rerun()
                    else:
                        st.error("Assignment could not be completed. Check food safety and donation status.")
        else:
            st.info("No active donations are available for recommendations.")


# ==========================================
# 23. NGO ACCEPTANCE / REJECTION
# ==========================================

elif page == "NGO Acceptance / Rejection":

    st.title("🤝 " + tr("NGO Acceptance / Rejection"))

    st.info(
        "This page is an administrator-managed simulation. "
        "It does not provide separate NGO login accounts."
    )

    donations = get_donations()
    ngos = get_ngos()

    if not donations:
        st.info("No donations available.")
    elif not ngos:
        st.warning("Register an NGO first.")
    else:

        donation_options = {
            f"{tracking_code(d[0])} - {d[1]} - {d[2]}": d
            for d in donations
        }

        selected_name = st.selectbox(
            "Select Donation",
            list(donation_options.keys())
        )

        donation = donation_options[selected_name]

        record = get_tracking_record(donation[0])

        st.write("**Food:**", donation[2])
        st.write("**Quantity:**", donation[3])
        st.write("**City:**", donation[5])
        st.write("**Tracking ID:**", tracking_code(donation[0]))
        safety_record = get_food_safety_record(donation[0])
        safety_status = safety_record[8] if safety_record else "Needs Inspection"
        st.write("**Food Safety Status:**", safety_status)
        if safety_status != "Approved":
            st.warning("Complete and pass Food Safety Verification before assigning an NGO.")

        current_ngo_id = None

        if record and len(record) > 10:
            current_ngo_id = record[10]

        ngo_options = {
            f"{n[1]} - {n[4]}": n[0]
            for n in ngos
        }

        selected_ngo_label = st.selectbox(
            "Assign NGO",
            list(ngo_options.keys())
        )

        selected_ngo_id = ngo_options[selected_ngo_label]

        if st.button("Assign NGO", use_container_width=True):

            success = assign_ngo_to_donation(
                donation[0],
                selected_ngo_id
            )

            if success:
                st.success("NGO assigned successfully.")
                st.rerun()
            else:
                st.error("Unable to assign NGO.")

        st.divider()
        st.subheader("Update NGO Response")

        response = st.radio(
            "NGO Response",
            ["Accepted", "Rejected"],
            horizontal=True
        )

        if st.button("Save NGO Response", use_container_width=True):

            if update_ngo_response(donation[0], response):
                st.success(f"NGO response saved: {response}")
                st.rerun()
            else:
                st.error("Unable to update response.")


# ==========================================
# 23. DONATION TRACKING
# ==========================================

elif page == "Donation Tracking":

    st.title("🔎 " + tr("Donation Tracking"))

    st.write(
        "Enter your donation Tracking ID to check its progress."
    )

    tracking_search = st.text_input(
        "Enter Tracking ID",
        placeholder="Example: FR-000001"
    )

    donations = get_donations()

    selected_donation_id = None

    if donations:

        donation_options = {
            f"{tracking_code(d[0])} - {d[1]} - {d[2]}": d[0]
            for d in donations
        }

        selected_label = st.selectbox(
            "Or select a donation",
            ["Choose a donation"] + list(donation_options.keys())
        )

        if selected_label != "Choose a donation":
            selected_donation_id = donation_options[selected_label]

    if st.button("Track Donation", use_container_width=True):

        if tracking_search.strip():
            record = get_donation_by_tracking_id(tracking_search)
        elif selected_donation_id:
            record = get_tracking_record(selected_donation_id)
        else:
            record = None

        st.session_state["tracking_result"] = record

    record = st.session_state.get("tracking_result")

    if record:

        st.divider()

        donation_id = record[0]

        show_tracking_details(record)

        st.divider()
        st.subheader("📱 Donation QR Code")
        qr_record = get_qr_record(donation_id)
        if qr_record and qr_record[11]:
            if QR_AVAILABLE:
                qr_bytes = make_qr_image(create_qr_payload(donation_id, qr_record[11]))
                if qr_bytes:
                    st.image(qr_bytes, width=220, caption=f"QR for {tracking_code(donation_id)}")
                    st.download_button(
                        "Download Donation QR Code",
                        data=qr_bytes,
                        file_name=f"{tracking_code(donation_id)}_QR.png",
                        mime="image/png",
                        key=f"download_qr_{donation_id}"
                    )
                st.caption("The NGO can scan this QR with a phone camera, then enter the scanned text in the QR Verification page of this app.")
            else:
                st.warning("Install the QR package to display QR codes: pip install qrcode[pil]")
            st.write("**QR verification status:**", "Verified" if qr_record[12] else "Not yet verified")
            if qr_record[13]:
                st.write("**Verified at:**", qr_record[13])
                st.write("**Verified by:**", qr_record[14] or "NGO")

        st.divider()
        st.subheader("Current Progress")

        conn = get_connection()
        cursor = conn.cursor()

        cursor.execute("""
            SELECT
                d.assigned_ngo_id,
                d.ngo_response,
                d.assigned_at,
                d.ngo_response_at,
                d.pickup_status,
                d.picked_up_at,
                d.distribution_status,
                d.distributed_at,
                n.name,
                n.phone
            FROM donations_v2 d
            LEFT JOIN ngos n ON d.assigned_ngo_id=n.id
            WHERE d.id=?
        """, (donation_id,))

        tracking = cursor.fetchone()
        conn.close()

        if tracking:

            col1, col2 = st.columns(2)

            with col1:
                st.write("**Assigned NGO:**", tracking[8] or "Not assigned")
                st.write("**NGO Phone:**", tracking[9] or "Not available")
                st.write("**NGO Response:**", tracking[1] or "Pending")
                st.write("**Assigned At:**", tracking[2] or "Not assigned")

            with col2:
                st.write("**Response Time:**", tracking[3] or "Not updated")
                st.write("**Pickup Status:**", tracking[4] or "Pending")
                st.write("**Pickup Time:**", tracking[5] or "Not picked up")
                st.write("**Distribution Status:**", tracking[6] or "Pending")
                st.write("**Distribution Time:**", tracking[7] or "Not distributed")

        st.divider()
        st.subheader("Update Tracking Progress")

        st.caption(
            "These controls are for the administrator to update donation progress."
        )

        if tracking:

            if tracking[0] is not None:

                pickup_choice = st.selectbox(
                    "Pickup Status",
                    ["Pending", "Picked Up"],
                    index=1 if tracking[4] == "Picked Up" else 0
                )

                if st.button("Update Pickup Status"):

                    if update_pickup_status(donation_id, pickup_choice):
                        st.success("Pickup status updated.")
                        st.rerun()
                    else:
                        st.error("Unable to update pickup status.")

                distribution_choice = st.selectbox(
                    "Distribution Status",
                    ["Pending", "Distributed"],
                    index=1 if tracking[6] == "Distributed" else 0
                )

                if st.button("Update Distribution Status"):

                    success = update_distribution_status(
                        donation_id,
                        distribution_choice
                    )

                    if success:
                        st.success("Distribution status updated.")
                        st.rerun()
                    else:
                        st.warning(
                            "The donation must be marked Picked Up before it can be marked Distributed."
                        )

            else:
                st.info("Assign an NGO before updating pickup and distribution.")

        st.divider()
        st.subheader("Donation Tracking History")

        history = get_tracking_history_for_donation(donation_id)

        if history:

            for event in history:

                st.markdown(
                    f"**{event[0]}**  \n"
                    f"{event[1] or ''}  \n"
                    f"<small>{event[3] or ''}</small>",
                    unsafe_allow_html=True
                )

                st.divider()

        else:
            st.info("No tracking history available.")

    elif tracking_search.strip():
        st.warning("Tracking ID not found. Please check and try again.")


# ==========================================
# FEEDBACK AND RATINGS
# ==========================================

elif page == "Feedback & Ratings":

    st.title("⭐ " + tr("Feedback and Ratings"))
    st.write("Restaurants and NGOs can share feedback after a donation is completed.")

    with get_connection() as conn:
        completed = conn.execute("""
            SELECT d.id, d.restaurant, d.food, n.name
            FROM donations_v2 d
            LEFT JOIN ngos n ON n.id = d.assigned_ngo_id
            WHERE d.distribution_status = 'Distributed'
            ORDER BY d.id DESC
        """).fetchall()

    if not completed:
        st.info("No completed donations are available for feedback yet. Mark a donation as Distributed in Donation Tracking first.")
    else:
        donation_labels = {
            f"{tracking_code(row[0])} | {row[1]} | {row[2]}": row[0]
            for row in completed
        }
        selected_feedback = st.selectbox("Select completed donation", list(donation_labels.keys()))
        donation_id = donation_labels[selected_feedback]
        selected_row = next(row for row in completed if row[0] == donation_id)

        role = st.selectbox("Who is submitting feedback?", ["NGO", "Restaurant"])
        default_reviewer = selected_row[3] if role == "NGO" else selected_row[1]
        reviewer_name = st.text_input("Your name / organization", value=default_reviewer or "")

        with get_connection() as conn:
            already_submitted = conn.execute(
                "SELECT id FROM donation_feedback WHERE donation_id=? AND reviewer_role=?",
                (donation_id, role)
            ).fetchone()

        if already_submitted:
            st.warning(f"Feedback from the {role} for this donation has already been submitted.")
        else:
            with st.form("donation_feedback_form"):
                rating = st.select_slider("Overall rating", options=[1, 2, 3, 4, 5], value=5, format_func=lambda x: "⭐" * x + f" ({x}/5)")
                food_quality = st.selectbox("Food quality", ["Excellent", "Good", "Average", "Poor"])
                delivery_experience = st.selectbox("Pickup / delivery experience", ["Excellent", "Good", "Average", "Poor"])
                comments = st.text_area("Comments or suggestions", placeholder="Share your experience...")
                submitted = st.form_submit_button("Submit Feedback", use_container_width=True)

            if submitted:
                if not reviewer_name.strip():
                    st.error("Please enter your name or organization.")
                else:
                    try:
                        with get_connection() as conn:
                            conn.execute("""
                                INSERT INTO donation_feedback
                                (donation_id, reviewer_role, reviewer_name, rating, food_quality, delivery_experience, comments)
                                VALUES (?, ?, ?, ?, ?, ?, ?)
                            """, (donation_id, role, reviewer_name.strip(), int(rating), food_quality, delivery_experience, comments.strip()))
                        st.success("Thank you! Your feedback has been saved.")
                        st.rerun()
                    except sqlite3.IntegrityError:
                        st.warning("Feedback for this donation and role already exists.")

    st.divider()
    st.subheader("Feedback Summary")
    with get_connection() as conn:
        summary = conn.execute("""
            SELECT COUNT(*), AVG(rating) FROM donation_feedback
        """).fetchone()
        reviews = conn.execute("""
            SELECT f.reviewer_name, f.reviewer_role, f.rating, f.food_quality,
                   f.delivery_experience, f.comments, f.created_at,
                   d.restaurant, d.food, d.id
            FROM donation_feedback f
            JOIN donations_v2 d ON d.id = f.donation_id
            ORDER BY f.id DESC
        """).fetchall()

    metric1, metric2 = st.columns(2)
    metric1.metric("Total reviews", summary[0] or 0)
    metric2.metric("Average rating", f"{summary[1]:.1f} / 5" if summary[1] is not None else "No ratings yet")

    if reviews:
        for review in reviews:
            with st.container(border=True):
                st.markdown(f"**{review[0]}** · {review[1]} · {'⭐' * int(review[2])} ({review[2]}/5)")
                st.caption(f"Donation: {tracking_code(review[9])} | {review[7]} — {review[8]} | {review[6]}")
                st.write(f"**Food quality:** {review[3]}  |  **Delivery:** {review[4]}")
                if review[5]:
                    st.write(review[5])
    else:
        st.info("No feedback has been submitted yet.")


# ==========================================
# QR CODE VERIFICATION
# ==========================================

elif page == "Restaurant Rewards":

    st.title("🏆 Restaurant Reward Points")
    st.write("Restaurants earn 10 points whenever one of their donations is successfully marked Distributed.")
    st.caption("Points are awarded once per donation when its distribution is marked Distributed. Existing distributed donations are included automatically. If a donation is changed back from Distributed, its points are reversed.")
    st.info("To earn points: open Donation Tracking or Donation Management and mark the donation as Distributed. The donation must be marked Picked Up first when using Donation Tracking.")

    conn = get_connection()
    rewards_df = pd.read_sql_query("""
        SELECT restaurant_name AS Restaurant,
               SUM(points) AS Points,
               COUNT(*) AS Successful_Donations
        FROM restaurant_reward_transactions
        GROUP BY restaurant_name
        ORDER BY Points DESC, restaurant_name ASC
    """, conn)
    total_points = conn.execute("SELECT COALESCE(SUM(points), 0) FROM restaurant_reward_transactions").fetchone()[0]
    total_rewarded_donations = conn.execute("SELECT COUNT(*) FROM restaurant_reward_transactions").fetchone()[0]
    conn.close()

    c1, c2 = st.columns(2)
    c1.metric("Total Reward Points", int(total_points or 0))
    c2.metric("Rewarded Donations", int(total_rewarded_donations or 0))

    st.subheader("🏅 Restaurant Leaderboard")
    if not rewards_df.empty:
        rewards_df.index = range(1, len(rewards_df) + 1)
        rewards_df.index.name = "Rank"
        st.dataframe(rewards_df, use_container_width=True)
        st.bar_chart(rewards_df.set_index("Restaurant")["Points"])

        st.subheader("Restaurant Reward Details")
        selected_restaurant = st.selectbox("Choose a restaurant", rewards_df["Restaurant"].tolist())
        conn = get_connection()
        detail_df = pd.read_sql_query("""
            SELECT t.donation_id AS Donation_ID,
                   d.food AS Food,
                   d.quantity AS Quantity,
                   t.points AS Points_Earned,
                   t.created_at AS Reward_Date
            FROM restaurant_reward_transactions t
            LEFT JOIN donations_v2 d ON d.id=t.donation_id
            WHERE t.restaurant_name=?
            ORDER BY t.created_at DESC
        """, conn, params=(selected_restaurant,))
        conn.close()
        st.dataframe(detail_df, use_container_width=True, hide_index=True)
    else:
        st.info("No reward points yet. Complete a donation by marking it Distributed in Donation Tracking to award the restaurant 10 points.")


elif page == "QR Verification":

    st.title("📱 " + tr("QR Donation Verification"))
    st.write("Scan the donation QR code using your phone camera, then paste the scanned text below.")
    st.info("A valid QR confirms the donation record and records pickup. Food safety approval and NGO acceptance are required first.")

    if not QR_AVAILABLE:
        st.warning("QR image generation needs the optional package. Install it in your terminal: pip install qrcode[pil]")

    verified_by = st.text_input("NGO / person verifying pickup", value="NGO")
    scanned_qr = st.text_area(
        "Paste scanned QR content",
        placeholder="Example format: FOODRESCUE|12|secure-token",
        height=90
    )

    if st.button("Verify QR and Confirm Pickup", type="primary", use_container_width=True):
        if not scanned_qr.strip():
            st.error("Please scan the QR code and paste its content.")
        else:
            success, message = verify_donation_qr(scanned_qr, verified_by)
            if success:
                st.success(message)
                st.rerun()
            else:
                st.error(message)

    st.divider()
    st.subheader("Donation verification status")
    with get_connection() as conn:
        qr_rows = conn.execute("""
            SELECT id, restaurant, food, safety_status, ngo_response,
                   pickup_status, qr_verified, qr_verified_at, qr_verified_by
            FROM donations_v2 ORDER BY id DESC LIMIT 100
        """).fetchall()
    if qr_rows:
        qr_df = pd.DataFrame(qr_rows, columns=[
            "Donation ID", "Restaurant", "Food", "Food Safety",
            "NGO Response", "Pickup Status", "QR Verified",
            "Verified At", "Verified By"
        ])
        qr_df["Tracking ID"] = qr_df["Donation ID"].apply(tracking_code)
        st.dataframe(qr_df[["Tracking ID", "Restaurant", "Food", "Food Safety", "NGO Response", "Pickup Status", "QR Verified", "Verified At", "Verified By"]], use_container_width=True, hide_index=True)
    else:
        st.info("No donations are available for QR verification yet.")


# ==========================================
# 24. DONATION MANAGEMENT
# ==========================================

elif page == "Donation Management":

    st.title("📋 " + tr("Donation Management"))

    donations = get_donations()

    if donations:

        status_filter = st.selectbox(
            "Filter by Status",
            ["All", "Available", "Distributed", "Expired", "Cancelled"]
        )

        filtered_donations = donations

        if status_filter != "All":
            filtered_donations = [
                d for d in donations if d[10] == status_filter
            ]

        table_data = []

        for d in filtered_donations:

            record = get_tracking_record(d[0])

            ngo_name = "Not assigned"
            ngo_response = "Pending"
            pickup = "Pending"
            distribution = "Pending"

            if record:
                conn = get_connection()
                cursor = conn.cursor()

                cursor.execute("""
                    SELECT n.name, d.ngo_response,
                           d.pickup_status, d.distribution_status
                    FROM donations_v2 d
                    LEFT JOIN ngos n ON d.assigned_ngo_id=n.id
                    WHERE d.id=?
                """, (d[0],))

                tracking_info = cursor.fetchone()
                conn.close()

                if tracking_info:
                    ngo_name = tracking_info[0] or "Not assigned"
                    ngo_response = tracking_info[1] or "Pending"
                    pickup = tracking_info[2] or "Pending"
                    distribution = tracking_info[3] or "Pending"

            table_data.append({
                "Tracking ID": tracking_code(d[0]),
                "Restaurant": d[1],
                "Food": d[2],
                "Quantity": d[3],
                "City": d[5],
                "Expiry": d[9],
                "Status": d[10],
                "Food Safety": (get_food_safety_record(d[0]) or (None,)*11)[8] or "Needs Inspection",
                "Assigned NGO": ngo_name,
                "NGO Response": ngo_response,
                "Pickup": pickup,
                "Distribution": distribution
            })

        st.dataframe(
            pd.DataFrame(table_data),
            use_container_width=True,
            hide_index=True
        )

        st.divider()
        st.subheader("Update Donation Status")

        donation_options = {
            f"{tracking_code(d[0])} - {d[1]} - {d[2]}": d[0]
            for d in filtered_donations
        }

        if donation_options:

            selected_donation = st.selectbox(
                "Select Donation",
                list(donation_options.keys())
            )

            new_status = st.selectbox(
                "New Status",
                ["Available", "Distributed", "Expired", "Cancelled"]
            )

            if st.button("Update Donation Status"):
                selected_id = donation_options[selected_donation]
                safety_row = get_food_safety_record(selected_id)
                if new_status == "Distributed":
                    with get_connection() as conn:
                        progress = conn.execute("SELECT pickup_status FROM donations_v2 WHERE id=?", (selected_id,)).fetchone()
                    if not safety_row or safety_row[8] != "Approved":
                        st.error("Food safety approval is required before distribution.")
                    elif not progress or progress[0] != "Picked Up":
                        st.error("Mark the donation as Picked Up before distribution.")
                    else:
                        update_status(selected_id, new_status)
                        st.success("Donation status updated.")
                        st.rerun()
                else:
                    update_status(selected_id, new_status)
                    st.success("Donation status updated.")
                    st.rerun()

        st.divider()
        st.subheader("Delete Donations")

        selected_ids = st.multiselect(
            "Select donations to delete",
            options=[d[0] for d in donations],
            format_func=lambda x: next(
                (
                    f"{tracking_code(d[0])} - {d[1]} - {d[2]}"
                    for d in donations if d[0] == x
                ),
                str(x)
            )
        )

        if st.button("🗑️ Delete Selected Donations"):

            if selected_ids:
                delete_donations(selected_ids)
                st.success("Selected donations and their tracking history deleted.")
                st.rerun()
            else:
                st.warning("Select at least one donation.")

    else:
        st.info("No donations available.")


# ==========================================
# 25. PDF REPORTS
# ==========================================

elif page == "PDF Reports":

    st.title("📄 " + tr("Project PDF Reports"))
    st.write(
        "Generate a downloadable PDF using the latest information saved in your "
        "Surplus Food Rescue database."
    )

    donations = get_donations()
    restaurants = get_restaurants()
    ngos = get_ngos()
    tracking_counts = get_tracking_counts()

    c1, c2, c3 = st.columns(3)
    c1.metric("Total Donations", len(donations))
    c2.metric("Restaurants", len(restaurants))
    c3.metric("Registered NGOs", len(ngos))

    st.caption(
        "The PDF includes project summary, donation details, food-safety status, "
        "restaurant registrations, NGO registrations and tracking totals."
    )

    if st.button("Generate PDF Report", type="primary"):
        pdf_data = generate_project_pdf_report()
        if pdf_data is None:
            st.error("PDF library is not installed. Open the terminal and run: pip install reportlab")
        else:
            st.session_state["food_rescue_pdf_report"] = pdf_data
            st.success("Your PDF report is ready.")

    if st.session_state.get("food_rescue_pdf_report"):
        st.download_button(
            label="⬇️ Download Surplus Food Rescue Report (PDF)",
            data=st.session_state["food_rescue_pdf_report"],
            file_name="Surplus_Food_Rescue_Project_Report.pdf",
            mime="application/pdf"
        )


# ==========================================
# 26. AI ASSISTANT
# ==========================================

elif page == "AI Assistant":

    st.title("🤖 " + tr("Food Rescue Assistant"))

    st.write(
        "Ask questions about food donation, food safety, "
        "NGO registration and surplus food rescue."
    )

    st.info(
        "This is a basic assistant interface. "
        "Connect your Gemini API function if you want AI-generated answers."
    )

    question = st.text_area(
        "Enter your question",
        placeholder="How can I donate surplus food?"
    )

    if st.button("Submit Question"):

        if question.strip():

            st.write("**Your Question:**")
            st.write(question)

            st.write("**Suggested Guidance:**")
            st.write(
                "Register your restaurant, add the surplus food donation, "
                "and use the nearest NGO section to identify an organisation "
                "that may be able to collect it."
            )

        else:
            st.warning("Please enter a question.")


# ==========================================
# 26. FOOTER
# ==========================================

st.sidebar.divider()
st.sidebar.caption("🍱 Surplus Food Rescue")
st.sidebar.caption(tr("Reducing food waste. Feeding people."))
