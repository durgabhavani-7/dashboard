# APIx Airfare Price Monitor

## Files
- `app.py`: Streamlit application
- `requirements.txt`: Python dependencies

## Run locally
1. Install Python 3.10 or newer.
2. Open a terminal in this folder.
3. Run:
   ```bash
   pip install -r requirements.txt
   streamlit run app.py
   ```
4. Paste your SerpApi key in the sidebar.

## Run in Google Colab
In a Colab cell:
```python
!pip install -r requirements.txt
!streamlit run app.py &>/content/apix_streamlit.log &
```
Expose the Streamlit port using a tunneling service approved for your environment, or run locally. Do not put API keys in shared notebooks.

## Second data source
The app imports a second provider's CSV. This is intentional: only connect an API after its current documentation, access permissions, price freshness, and Indian route coverage have been verified. Imported data is labelled as imported, not live.

Required CSV columns:
`origin,destination,travel_date,total_fare,currency,booking_lead_days`

Optional columns:
`collection_time,source,airline,flight_number,departure_time,arrival_time,stops,offer_id`

## APIx methodology
This is an educational prototype. It calculates median fare by route, booking-lead-day stratum, and collection date. Each stratum is indexed to its first observed median (base = 100); stratum indices are averaged within route, then routes are equally averaged. Equal weighting is illustrative and is not an official CPI methodology. Use consistent fare definitions, route/date/cabin/passenger/trip conditions, and defensible official weights before making policy claims.

## Important
- SerpApi free-plan quota and access can change; check your account's current plan.
- API results may have provider-specific freshness or coverage limitations.
- Never expose API keys in screenshots, GitHub, or public notebooks.
