"""
MedRemind Doctor Dashboard
---------------------------
Streamlit app for doctors to register patients, assign a BLE device,
build medicine schedules, and review adherence history.

Data model in Firestore:

patients/{patientId}
    profile: { name, age, phone, doctorId, deviceId }
    schedule (subcollection doc "current"): { v, tz, meds: [...] }
    adherence/{eventId}: { medId, medName, scheduledAt, action, at, syncedVia }

Run:
    pip install -r requirements.txt
    streamlit run app.py

Requires a Firebase service account key. Either:
    - place serviceAccountKey.json next to this file, or
    - set FIREBASE_SERVICE_ACCOUNT_JSON env var to the JSON content, or
    - set FIREBASE_SERVICE_ACCOUNT_PATH env var to a file path.

If no credentials are found, the app runs in DEMO MODE using an in-memory
store so you can try the UI before wiring up Firebase.
"""

import os
import json
import re
import uuid
import datetime as dt

import streamlit as st
import pandas as pd
import plotly.express as px

# --------------------------------------------------------------------------
# Firebase init (falls back to in-memory demo store if no credentials found)
# --------------------------------------------------------------------------

DEMO_MODE = False

try:
    import firebase_admin
    from firebase_admin import credentials, firestore

    if not firebase_admin._apps:
        cred_obj = None
        if os.path.exists("serviceAccountKey.json"):
            cred_obj = credentials.Certificate("serviceAccountKey.json")
        elif os.environ.get("FIREBASE_SERVICE_ACCOUNT_PATH"):
            cred_obj = credentials.Certificate(os.environ["FIREBASE_SERVICE_ACCOUNT_PATH"])
        elif os.environ.get("FIREBASE_SERVICE_ACCOUNT_JSON"):
            info = json.loads(os.environ["FIREBASE_SERVICE_ACCOUNT_JSON"])
            cred_obj = credentials.Certificate(info)

        if cred_obj is not None:
            firebase_admin.initialize_app(cred_obj)
        else:
            DEMO_MODE = True

    if not DEMO_MODE:
        db = firestore.client()
except Exception:
    DEMO_MODE = True

if DEMO_MODE:
    if "demo_store" not in st.session_state:
        st.session_state.demo_store = {"patients": {}, "adherence": {}}


# --------------------------------------------------------------------------
# Data access layer — same function signatures whether Firestore or demo
# --------------------------------------------------------------------------

def list_patients():
    if DEMO_MODE:
        return st.session_state.demo_store["patients"]
    docs = db.collection("patients").stream()
    return {d.id: d.to_dict() for d in docs}


def get_patient(patient_id):
    if DEMO_MODE:
        return st.session_state.demo_store["patients"].get(patient_id)
    doc = db.collection("patients").document(patient_id).get()
    return doc.to_dict() if doc.exists else None


def create_patient(patient_id, name, age, phone, device_id, doctor_id):
    profile = {
        "name": name, "age": age, "phone": phone,
        "deviceId": device_id, "doctorId": doctor_id,
        "createdAt": dt.datetime.utcnow().isoformat(),
    }
    if DEMO_MODE:
        st.session_state.demo_store["patients"][patient_id] = {
            "profile": profile, "schedule": {"v": 0, "tz": "Asia/Kolkata", "meds": []}
        }
        return
    db.collection("patients").document(patient_id).set({"profile": profile})
    db.collection("patients").document(patient_id).collection("schedule").document("current").set(
        {"v": 0, "tz": "Asia/Kolkata", "meds": []}
    )


def get_schedule(patient_id):
    if DEMO_MODE:
        p = st.session_state.demo_store["patients"].get(patient_id, {})
        return p.get("schedule", {"v": 0, "tz": "Asia/Kolkata", "meds": []})
    doc = db.collection("patients").document(patient_id).collection("schedule").document("current").get()
    return doc.to_dict() if doc.exists else {"v": 0, "tz": "Asia/Kolkata", "meds": []}


def save_schedule(patient_id, meds, tz="Asia/Kolkata"):
    current = get_schedule(patient_id)
    new_v = current.get("v", 0) + 1
    payload = {"v": new_v, "tz": tz, "meds": meds}
    if DEMO_MODE:
        st.session_state.demo_store["patients"][patient_id]["schedule"] = payload
        return new_v
    db.collection("patients").document(patient_id).collection("schedule").document("current").set(payload)
    return new_v


def get_adherence(patient_id):
    if DEMO_MODE:
        return st.session_state.demo_store["adherence"].get(patient_id, [])
    docs = (
        db.collection("patients").document(patient_id).collection("adherence")
        .order_by("scheduledAt", direction=firestore.Query.DESCENDING)
        .limit(200).stream()
    )
    return [d.to_dict() for d in docs]


def normalize_time(t):
    """'8:5' -> '08:05'; returns None if not a real 24h time (e.g. '12:89')."""
    m = re.fullmatch(r"(\d{1,2}):(\d{1,2})", t.strip())
    if not m:
        return None
    h, mi = int(m.group(1)), int(m.group(2))
    if h > 23 or mi > 59:
        return None
    return f"{h:02d}:{mi:02d}"


DAY_LABELS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
COLOR_CHOICES = {
    "Teal": "#1D9E75", "Coral": "#D85A30", "Blue": "#378ADD",
    "Amber": "#BA7517", "Purple": "#7F77DD", "Pink": "#D4537E",
}

# --------------------------------------------------------------------------
# UI
# --------------------------------------------------------------------------

st.set_page_config(page_title="MedRemind — Doctor Dashboard", layout="wide")

if DEMO_MODE:
    st.warning(
        "Running in DEMO MODE (no Firebase credentials found — data is in-memory "
        "and resets on refresh). Add serviceAccountKey.json to connect to Firestore.",
        icon="⚠️",
    )

st.title("MedRemind — doctor dashboard")

# hardcoded doctor id for now — replace with real auth (Firebase Auth) later
DOCTOR_ID = st.sidebar.text_input("Doctor ID", value="doc_001")

tab_patients, tab_schedule, tab_adherence = st.tabs(
    ["Patients", "Medicine schedule", "Adherence"]
)

# ---- Patients tab --------------------------------------------------------
with tab_patients:
    st.subheader("Register a new patient")
    with st.form("new_patient"):
        col1, col2 = st.columns(2)
        with col1:
            name = st.text_input("Patient name")
            age = st.number_input("Age", min_value=0, max_value=120, value=60)
        with col2:
            phone = st.text_input("Phone")
            device_id = st.text_input("Device ID (BLE MAC address, e.g. AA:BB:CC:DD:EE:FF)")
        submitted = st.form_submit_button("Register patient")
        if submitted:
            if not name or not device_id:
                st.error("Name and device ID are required.")
            else:
                pid = "p_" + uuid.uuid4().hex[:8]
                create_patient(pid, name, age, phone, device_id, DOCTOR_ID)
                st.success(f"Registered {name} — patient ID: {pid}")
                st.rerun()

    st.subheader("Registered patients")
    patients = list_patients()
    if not patients:
        st.info("No patients yet.")
    else:
        rows = []
        for pid, p in patients.items():
            prof = p.get("profile", {})
            rows.append({
                "Patient ID": pid, "Name": prof.get("name"), "Age": prof.get("age"),
                "Phone": prof.get("phone"), "Device ID": prof.get("deviceId"),
            })
        st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)

# ---- Schedule tab ---------------------------------------------------------
with tab_schedule:
    patients = list_patients()
    if not patients:
        st.info("Register a patient first.")
    else:
        options = {f"{p['profile']['name']} ({pid})": pid for pid, p in patients.items()}
        chosen_label = st.selectbox("Select patient", list(options.keys()))
        pid = options[chosen_label]

        schedule = get_schedule(pid)
        st.caption(f"Current schedule version: v{schedule.get('v', 0)} · timezone {schedule.get('tz', 'Asia/Kolkata')}")

        if "meds_editor" not in st.session_state or st.session_state.get("meds_editor_pid") != pid:
            st.session_state.meds_editor = list(schedule.get("meds", []))
            st.session_state.meds_editor_pid = pid

        st.subheader("Medicines")

        for i, med in enumerate(st.session_state.meds_editor):
            with st.expander(f"{med.get('name', 'New medicine')} — {', '.join(med.get('times', []))}", expanded=False):
                c1, c2, c3 = st.columns([2, 1, 1])
                with c1:
                    med["name"] = st.text_input("Name", value=med.get("name", ""), key=f"name_{i}")
                    med["dose"] = st.text_input("Dose", value=med.get("dose", ""), key=f"dose_{i}")
                with c2:
                    times_str = st.text_input(
                        "Times (comma-separated, 24h HH:MM)",
                        value=", ".join(med.get("times", [])), key=f"times_{i}",
                    )
                    entered = [t.strip() for t in times_str.split(",") if t.strip()]
                    med["times"] = [normalize_time(t) for t in entered if normalize_time(t)]
                    invalid = [t for t in entered if not normalize_time(t)]
                    if invalid:
                        st.error(f"Invalid time(s), not saved: {', '.join(invalid)} — use 24h HH:MM (00:00–23:59)")
                    # Dispenser: which physical container holds this medicine,
                    # and how many pills to drop per dose.
                    med["slot"] = int(st.selectbox(
                        "Container (dispenser)", [1, 2, 3, 4],
                        index=min(max(int(med.get("slot", i + 1 if i < 4 else 1)), 1), 4) - 1,
                        key=f"slot_{i}",
                    ))
                    med["count"] = int(st.number_input(
                        "Pills per dose", min_value=1, max_value=4, step=1,
                        value=min(max(int(med.get("count", 1)), 1), 4), key=f"count_{i}",
                    ))
                with c3:
                    color_name = st.selectbox(
                        "Color", list(COLOR_CHOICES.keys()),
                        index=list(COLOR_CHOICES.values()).index(med.get("color", "#1D9E75"))
                        if med.get("color") in COLOR_CHOICES.values() else 0,
                        key=f"color_{i}",
                    )
                    med["color"] = COLOR_CHOICES[color_name]

                day_flags = med.get("days", [1] * 7)
                cols = st.columns(7)
                new_days = []
                for d_i, d_label in enumerate(DAY_LABELS):
                    with cols[d_i]:
                        checked = st.checkbox(d_label, value=bool(day_flags[d_i]), key=f"day_{i}_{d_i}")
                        new_days.append(1 if checked else 0)
                med["days"] = new_days

                d1, d2 = st.columns(2)
                with d1:
                    med["start"] = st.date_input(
                        "Start date",
                        value=dt.date.fromisoformat(med["start"]) if med.get("start") else dt.date.today(),
                        key=f"start_{i}",
                    ).isoformat()
                with d2:
                    has_end = st.checkbox("Has end date", value=bool(med.get("end")), key=f"hasend_{i}")
                    if has_end:
                        med["end"] = st.date_input(
                            "End date",
                            value=dt.date.fromisoformat(med["end"]) if med.get("end") else dt.date.today(),
                            key=f"end_{i}",
                        ).isoformat()
                    else:
                        med["end"] = None

                if not med.get("id"):
                    med["id"] = "m_" + uuid.uuid4().hex[:6]

                if st.button("Remove this medicine", key=f"remove_{i}"):
                    st.session_state.meds_editor.pop(i)
                    st.rerun()

        if st.button("+ Add medicine"):
            st.session_state.meds_editor.append({
                "id": "m_" + uuid.uuid4().hex[:6], "name": "", "dose": "",
                "times": [], "days": [1] * 7, "color": "#1D9E75",
                "start": dt.date.today().isoformat(), "end": None,
            })
            st.rerun()

        st.divider()
        if st.button("Save schedule to Firestore", type="primary"):
            clean_meds = [m for m in st.session_state.meds_editor if m.get("name") and m.get("times")]
            # One container holds one medicine: refuse to save duplicates.
            slots = [m.get("slot") for m in clean_meds]
            dupes = sorted({s for s in slots if slots.count(s) > 1})
            if len(clean_meds) > 4:
                st.error("The dispenser has 4 containers — at most 4 medicines.")
            elif dupes:
                st.error(f"Container {', '.join(map(str, dupes))} is assigned to more than one medicine.")
            else:
                new_v = save_schedule(pid, clean_meds)
                st.success(f"Saved. Schedule is now v{new_v} — the dispenser picks it up over Wi-Fi within 5 minutes.")

# ---- Adherence tab ---------------------------------------------------------
with tab_adherence:
    patients = list_patients()
    if not patients:
        st.info("Register a patient first.")
    else:
        options = {f"{p['profile']['name']} ({pid})": pid for pid, p in patients.items()}
        chosen_label = st.selectbox("Select patient", list(options.keys()), key="adherence_patient")
        pid = options[chosen_label]

        events = get_adherence(pid)
        if not events:
            st.info("No adherence events recorded yet for this patient.")
        else:
            df = pd.DataFrame(events)
            # Don't let one malformed event (e.g. "12:89" from an invalid
            # schedule time) crash the page: parse leniently, report, skip.
            raw = df["scheduledAt"].astype(str)
            df["scheduledAt"] = pd.to_datetime(raw, format="%Y-%m-%dT%H:%M:%S", errors="coerce")
            bad = df["scheduledAt"].isna()
            if bad.any():
                st.warning(
                    f"Skipped {int(bad.sum())} event(s) with an invalid scheduledAt: "
                    + ", ".join(sorted(set(raw[bad])))
                )
                df = df[~bad].copy()
            if df.empty:
                st.info("No valid adherence events to show.")
                st.stop()
            df["date"] = df["scheduledAt"].dt.date

            c1, c2, c3 = st.columns(3)
            taken = (df["action"] == "taken").sum()
            missed = (df["action"] == "missed").sum()
            total = len(df)
            c1.metric("Doses taken", int(taken))
            c2.metric("Doses missed", int(missed))
            c3.metric("Adherence rate", f"{(taken/total*100):.0f}%" if total else "—")

            daily = df.groupby(["date", "action"]).size().reset_index(name="count")
            fig = px.bar(
                daily, x="date", y="count", color="action", barmode="stack",
                color_discrete_map={"taken": "#1D9E75", "missed": "#E24B4A", "snoozed": "#BA7517"},
                title="Adherence over time",
            )
            st.plotly_chart(fig, use_container_width=True)

            st.subheader("Event log")
            st.dataframe(
                df[["medName", "scheduledAt", "action", "at", "syncedVia"]]
                .sort_values("scheduledAt", ascending=False),
                use_container_width=True, hide_index=True,
            )