# MedRemind — doctor dashboard (Streamlit)

Doctor-facing web app: register patients, bind a device ID, build medicine
schedules, review adherence. Writes/reads Firestore under the schema the
Android app and ESP32-S3 device both consume.

## Setup

```bash
pip install -r requirements.txt
```

### Connect to Firestore (recommended)

1. In Firebase Console → Project settings → Service accounts → **Generate
   new private key**. Downloads a JSON file.
2. Place it as `serviceAccountKey.json` next to `app.py`
   (or set `FIREBASE_SERVICE_ACCOUNT_PATH` / `FIREBASE_SERVICE_ACCOUNT_JSON`
   env vars instead — useful for deployment, e.g. Streamlit Community Cloud
   secrets).
3. **Never commit `serviceAccountKey.json`** — add it to `.gitignore`.

### Run without Firebase (demo mode)

Just run it — if no credentials are found the app falls back to an
in-memory store so you can try the UI immediately. Data resets on refresh.

```bash
streamlit run app.py
```

## Firestore schema

```
patients/{patientId}
  profile: { name, age, phone, deviceId, doctorId, createdAt }
  schedule/current: { v, tz, meds: [
      { id, name, dose, times: ["08:00","20:00"], days: [1,1,1,1,1,1,1],
        color, start, end,
        slot,    // dispenser container 1-4 (one medicine per container)
        count }  // pills dropped per dose (1-4)
  ] }
  adherence/{eventId}: { medId, medName, scheduledAt, action, at, syncedVia }
```

`v` is a monotonically increasing version counter. The Android app watches
`schedule/current` with a realtime listener; when `v` changes it pushes the
new schedule to the paired device over BLE. The device compares its own
stored `v` (in NVS) and only rewrites flash if it differs — the doctor
never needs to know sync happened.

## Firestore security rules (starting point)

```
rules_version = '2';
service cloud.firestore {
  match /databases/{database}/documents {
    match /patients/{patientId} {
      allow read, write: if request.auth != null
        && resource.data.profile.doctorId == request.auth.uid;
      match /schedule/{doc} {
        allow read: if request.auth != null;
        allow write: if request.auth != null; // tighten to doctor role in production
      }
      match /adherence/{eventId} {
        allow read: if request.auth != null;
        allow create: if true; // device/app writes adherence events
      }
    }
  }
}
```

Tighten before any real clinical use — bind writes to a custom claim
(`role: "doctor"`) rather than trusting any authenticated user.

## Deploying

Cheapest path: [Streamlit Community Cloud](https://streamlit.io/cloud) —
push this folder to a GitHub repo, add `serviceAccountKey.json` contents as
a secret (`FIREBASE_SERVICE_ACCOUNT_JSON`), deploy. For anything
IRB/clinical, self-host behind your existing Caddy/Docker stack instead
(same pattern as your Vasaari infra) so patient data doesn't leave your
own server.
