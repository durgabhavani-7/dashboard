import os
import sqlite3
from datetime import date, datetime, timedelta, timezone

import pandas as pd
import plotly.express as px
import requests
import streamlit as st

APP_TITLE = "APIx | Airfare Price Monitor"
DB_PATH = "apix_fares.db"

st.set_page_config(page_title=APP_TITLE, page_icon="✈️", layout="wide")

# -------------------- DATABASE --------------------
def get_connection():
    return sqlite3.connect(DB_PATH, check_same_thread=False)

def initialize_database():
    with get_connection() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS fares (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                collection_time TEXT NOT NULL,
                source TEXT NOT NULL,
                source_type TEXT NOT NULL,
                airline TEXT,
                flight_number TEXT,
                origin TEXT NOT NULL,
                destination TEXT NOT NULL,
                travel_date TEXT NOT NULL,
                departure_time TEXT,
                arrival_time TEXT,
                total_fare REAL NOT NULL,
                currency TEXT NOT NULL DEFAULT 'INR',
                booking_lead_days INTEGER NOT NULL,
                stops INTEGER,
                offer_id TEXT
            )
        """)
        conn.commit()

def save_fares(df):
    if df.empty:
        return 0
    cols = [
        "collection_time", "source", "source_type", "airline", "flight_number",
        "origin", "destination", "travel_date", "departure_time", "arrival_time",
        "total_fare", "currency", "booking_lead_days", "stops", "offer_id"
    ]
    clean = df.copy()
    for col in cols:
        if col not in clean.columns:
            clean[col] = None
    clean = clean[cols]
    # Avoid re-inserting the same source offer in repeated imports/API responses.
    with get_connection() as conn:
        before = conn.total_changes
        for row in clean.itertuples(index=False, name=None):
            conn.execute("""
                INSERT INTO fares (
                    collection_time, source, source_type, airline, flight_number,
                    origin, destination, travel_date, departure_time, arrival_time,
                    total_fare, currency, booking_lead_days, stops, offer_id
                )
                SELECT ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
                WHERE NOT EXISTS (
                    SELECT 1 FROM fares
                    WHERE source = ? AND offer_id = ? AND travel_date = ?
                      AND origin = ? AND destination = ?
                )
            """, tuple(row) + (row[1], row[14], row[7], row[5], row[6]))
        conn.commit()
        return conn.total_changes - before

def load_fares():
    with get_connection() as conn:
        return pd.read_sql_query("SELECT * FROM fares ORDER BY collection_time DESC", conn)

initialize_database()

# -------------------- SERPAPI COLLECTION --------------------
def extract_serpapi_flights(payload, origin, destination, travel_day, lead_days):
    records = []
    collection_time = datetime.now(timezone.utc).isoformat()
    groups = []
    if isinstance(payload.get("best_flights"), list):
        groups.extend(payload["best_flights"])
    if isinstance(payload.get("other_flights"), list):
        groups.extend(payload["other_flights"])

    for idx, item in enumerate(groups):
        try:
            price = item.get("price")
            if price is None:
                continue
            flight_segments = item.get("flights") or []
            first = flight_segments[0] if flight_segments else {}
            last = flight_segments[-1] if flight_segments else {}
            airline_names = list(dict.fromkeys(
                seg.get("airline", "") for seg in flight_segments if seg.get("airline")
            ))
            flight_numbers = [
                seg.get("flight_number", "") for seg in flight_segments
                if seg.get("flight_number")
            ]
            dep = (first.get("departure_airport") or {}).get("time", "")
            arr = (last.get("arrival_airport") or {}).get("time", "")
            offer_id = "|".join(flight_numbers) or f"{origin}-{destination}-{travel_day}-{idx}-{price}"
            records.append({
                "collection_time": collection_time,
                "source": "SerpApi / Google Flights",
                "source_type": "API response (check provider freshness)",
                "airline": ", ".join(airline_names) or "Not provided",
                "flight_number": ", ".join(flight_numbers),
                "origin": origin,
                "destination": destination,
                "travel_date": str(travel_day),
                "departure_time": dep,
                "arrival_time": arr,
                "total_fare": float(price),
                "currency": "INR",
                "booking_lead_days": int(lead_days),
                "stops": max(len(flight_segments) - 1, 0),
                "offer_id": str(offer_id)
            })
        except (TypeError, ValueError, KeyError):
            continue
    return pd.DataFrame(records)

def fetch_serpapi(api_key, origin, destination, travel_day, adults=1):
    params = {
        "engine": "google_flights",
        "departure_id": origin,
        "arrival_id": destination,
        "outbound_date": str(travel_day),
        "currency": "INR",
        "hl": "en",
        "gl": "in",
        "adults": adults,
        "api_key": api_key
    }
    response = requests.get("https://serpapi.com/search.json", params=params, timeout=45)
    try:
        payload = response.json()
    except ValueError:
        raise RuntimeError(f"Provider returned a non-JSON response (HTTP {response.status_code}).")
    if response.status_code != 200 or payload.get("error"):
        raise RuntimeError(payload.get("error", f"HTTP {response.status_code}"))
    return payload

# -------------------- CSV IMPORT --------------------
REQUIRED_CSV_COLUMNS = [
    "origin", "destination", "travel_date", "total_fare", "currency"
]

def normalize_uploaded_csv(upload):
    raw = pd.read_csv(upload)
    raw.columns = [str(c).strip().lower() for c in raw.columns]
    missing = [c for c in REQUIRED_CSV_COLUMNS if c not in raw.columns]
    if missing:
        raise ValueError("Missing required CSV columns: " + ", ".join(missing))

    now = datetime.now(timezone.utc).isoformat()
    if "collection_time" not in raw:
        raw["collection_time"] = now
    if "source" not in raw:
        raw["source"] = "CSV import"
    raw["source_type"] = "Imported provider data (not verified live)"
    defaults = {
        "airline": "Not provided", "flight_number": "", "departure_time": "",
        "arrival_time": "", "booking_lead_days": None, "stops": None, "offer_id": ""
    }
    for col, value in defaults.items():
        if col not in raw:
            raw[col] = value

    raw["origin"] = raw["origin"].astype(str).str.upper().str.strip()
    raw["destination"] = raw["destination"].astype(str).str.upper().str.strip()
    raw["travel_date"] = pd.to_datetime(raw["travel_date"], errors="coerce").dt.date.astype("string")
    raw["total_fare"] = pd.to_numeric(raw["total_fare"], errors="coerce")
    raw["currency"] = raw["currency"].astype(str).str.upper().str.strip()
    raw["booking_lead_days"] = pd.to_numeric(raw["booking_lead_days"], errors="coerce")
    raw["stops"] = pd.to_numeric(raw["stops"], errors="coerce")
    raw = raw.dropna(subset=["travel_date", "total_fare", "booking_lead_days"])
    raw = raw[raw["total_fare"] > 0]
    raw["booking_lead_days"] = raw["booking_lead_days"].astype(int)
    raw["source"] = raw["source"].fillna("CSV import").astype(str)
    raw["offer_id"] = raw["offer_id"].fillna("").astype(str)
    return raw

# -------------------- APIx INDEX --------------------
def calculate_apix(data):
    """
    Prototype index:
    - Uses INR observations only.
    - Creates matched route + booking-lead-day groups.
    - Uses each group's first observed collection date as its base.
    - Daily group price is the median fare.
    - Route and lead-window weights are equal in this prototype.
    """
    if data.empty:
        return pd.DataFrame(), pd.DataFrame()

    d = data.copy()
    d = d[d["currency"].str.upper() == "INR"].copy()
    d["collection_day"] = pd.to_datetime(d["collection_time"], errors="coerce", utc=True).dt.date
    d["total_fare"] = pd.to_numeric(d["total_fare"], errors="coerce")
    d = d.dropna(subset=["collection_day", "total_fare", "booking_lead_days"])
    if d.empty:
        return pd.DataFrame(), pd.DataFrame()

    daily = (
        d.groupby(["origin", "destination", "booking_lead_days", "collection_day"], as_index=False)
         ["total_fare"].median()
         .rename(columns={"total_fare": "median_fare"})
    )
    daily = daily.sort_values("collection_day")
    daily["base_fare"] = daily.groupby(
        ["origin", "destination", "booking_lead_days"]
    )["median_fare"].transform("first")
    daily["stratum_index"] = daily["median_fare"] / daily["base_fare"] * 100

    # Average lead-window indices within each route, then average routes.
    route_daily = (
        daily.groupby(["origin", "destination", "collection_day"], as_index=False)
        ["stratum_index"].mean()
        .rename(columns={"stratum_index": "route_index"})
    )
    overall = (
        route_daily.groupby("collection_day", as_index=False)["route_index"].mean()
        .rename(columns={"route_index": "APIx"})
        .sort_values("collection_day")
    )
    return daily, overall

# -------------------- USER INTERFACE --------------------
st.title("✈️ Real-Time Airfare Price Index (APIx)")
st.caption("Collect fare observations, compare ticket prices and monitor airfare movements.")

with st.sidebar:
    st.header("Collect flight prices")
    st.caption("SerpApi / Google Flights")
    api_key = st.text_input(
        "SerpApi API key",
        value=os.getenv("SERPAPI_KEY", ""),
        type="password",
        help="Paste your key here. Do not share it or commit it to GitHub."
    )
    origin = st.text_input("Origin airport code", "DEL").strip().upper()
    destination = st.text_input("Destination airport code", "BOM").strip().upper()
    travel_day = st.date_input(
        "Travel date",
        value=date.today() + timedelta(days=30),
        min_value=date.today() + timedelta(days=1)
    )
    adults = st.number_input("Passengers", min_value=1, max_value=9, value=1, step=1)
    collect_button = st.button("Collect fares", type="primary", use_container_width=True)

    st.divider()
    st.header("Import another source")
    st.caption("Upload a provider-exported CSV using the sample column format.")
    csv_file = st.file_uploader("Upload fare CSV", type=["csv"])
    import_button = st.button("Import CSV fares", use_container_width=True)

if collect_button:
    if not api_key:
        st.error("Enter your SerpApi key in the sidebar first.")
    elif len(origin) != 3 or len(destination) != 3 or origin == destination:
        st.error("Enter two different, valid 3-letter airport codes.")
    else:
        lead = (travel_day - date.today()).days
        with st.spinner("Requesting flight offers..."):
            try:
                payload = fetch_serpapi(api_key, origin, destination, travel_day, int(adults))
                fares = extract_serpapi_flights(payload, origin, destination, travel_day, lead)
                if fares.empty:
                    st.warning("The API response contained no parsable flight offers. Inspect the raw response below.")
                    with st.expander("Provider response (first 12,000 characters)"):
                        st.code(str(payload)[:12000], language="json")
                else:
                    inserted = save_fares(fares)
                    st.success(f"Received {len(fares)} offers; saved {inserted} new observations.")
                    st.dataframe(fares, use_container_width=True, hide_index=True)
            except requests.RequestException as exc:
                st.error(f"Network error: {exc}")
            except Exception as exc:
                st.error(f"Collection failed: {exc}")

if import_button:
    if csv_file is None:
        st.warning("Choose a CSV file first.")
    else:
        try:
            imported = normalize_uploaded_csv(csv_file)
            inserted = save_fares(imported)
            st.success(f"Read {len(imported)} rows; saved {inserted} new observations.")
        except Exception as exc:
            st.error(f"CSV import failed: {exc}")

data = load_fares()

# Top metrics
m1, m2, m3, m4 = st.columns(4)
m1.metric("Fare observations", f"{len(data):,}")
m2.metric("Sources", int(data["source"].nunique()) if not data.empty else 0)
m3.metric("Routes", int((data["origin"] + "-" + data["destination"]).nunique()) if not data.empty else 0)
m4.metric("Currencies", int(data["currency"].nunique()) if not data.empty else 0)

st.subheader("Available flight ticket prices")
if data.empty:
    st.info("No fare observations yet. Collect a route using SerpApi or import a provider CSV.")
else:
    filters1, filters2, filters3 = st.columns(3)
    route_options = sorted((data["origin"] + "-" + data["destination"]).unique().tolist())
    source_options = sorted(data["source"].dropna().unique().tolist())
    currency_options = sorted(data["currency"].dropna().unique().tolist())
    selected_routes = filters1.multiselect("Routes", route_options, default=route_options)
    selected_sources = filters2.multiselect("Sources", source_options, default=source_options)
    selected_currencies = filters3.multiselect("Currency", currency_options, default=currency_options)

    view = data.copy()
    view["route"] = view["origin"] + "-" + view["destination"]
    view = view[
        view["route"].isin(selected_routes)
        & view["source"].isin(selected_sources)
        & view["currency"].isin(selected_currencies)
    ]
    display_cols = [
        "collection_time", "source", "airline", "flight_number", "origin",
        "destination", "travel_date", "departure_time", "arrival_time",
        "total_fare", "currency", "booking_lead_days", "stops"
    ]
    st.dataframe(view[display_cols], use_container_width=True, hide_index=True)

    st.subheader("Fare comparison")
    if not view.empty:
        compare = (
            view.groupby(["origin", "destination", "airline", "currency"], as_index=False)
            ["total_fare"].median()
            .sort_values("total_fare")
        )
        compare["route"] = compare["origin"] + "-" + compare["destination"]
        fig_compare = px.bar(
            compare, x="airline", y="total_fare", color="route",
            facet_col="route", title="Median observed fare by airline",
            labels={"total_fare": "Median fare", "airline": "Airline"}
        )
        st.plotly_chart(fig_compare, use_container_width=True)

st.subheader("Airfare Price Index (APIx)")
daily_index, overall_index = calculate_apix(data)
if overall_index.empty:
    st.info("APIx will appear after observations exist for INR fares with collection timestamps and booking lead days.")
else:
    latest = overall_index.iloc[-1]
    st.metric("Latest prototype APIx", f"{latest['APIx']:.2f}", help="Base period = 100. Prototype uses equal route and lead-window weights.")
    fig_index = px.line(
        overall_index, x="collection_day", y="APIx", markers=True,
        title="APIx movement over collection dates",
        labels={"collection_day": "Collection date", "APIx": "Index (base = 100)"}
    )
    fig_index.add_hline(y=100, line_dash="dash", annotation_text="Base = 100")
    st.plotly_chart(fig_index, use_container_width=True)

    with st.expander("Route and booking-window index details"):
        st.dataframe(daily_index, use_container_width=True, hide_index=True)

st.caption(
    "Research prototype only. Equal weights are illustrative, not official CPI weights. "
    "A first observation establishes a baseline; meaningful movement requires repeated collections. "
    "Cached, imported and API observations must retain their source labels and should not be treated as equally fresh."
)

with st.expander("CSV format for importing a second provider"):
    sample = pd.DataFrame([{
        "collection_time": datetime.now(timezone.utc).isoformat(),
        "source": "Provider name",
        "origin": "DEL",
        "destination": "BOM",
        "travel_date": str(date.today() + timedelta(days=30)),
        "airline": "Example Airline",
        "flight_number": "XX123",
        "departure_time": "2026-01-18 08:00",
        "arrival_time": "2026-01-18 10:10",
        "total_fare": 4500,
        "currency": "INR",
        "booking_lead_days": 30,
        "stops": 0,
        "offer_id": "provider-offer-id"
    }])
    st.dataframe(sample, use_container_width=True, hide_index=True)
    st.download_button(
        "Download CSV template",
        sample.to_csv(index=False).encode("utf-8"),
        file_name="apix_second_source_template.csv",
        mime="text/csv"
    )
