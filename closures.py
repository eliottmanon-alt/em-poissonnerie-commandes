"""Pickup closure periods stored in the shared site database."""
import json
from datetime import date
from flask import jsonify, request

DEFAULT = {"revision": 0, "periods": []}
KEY = "pickup_closures"

def normalize_periods(rows):
    if not isinstance(rows, list) or len(rows) > 200:
        raise ValueError("invalid_periods")
    result = []
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("invalid_period")
        start, end = row.get("start"), row.get("end")
        if not isinstance(start, str) or not isinstance(end, str):
            raise ValueError("invalid_dates")
        a, b = date.fromisoformat(start), date.fromisoformat(end)
        if a.isoformat() != start or b.isoformat() != end or b < a:
            raise ValueError("invalid_dates")
        reason = row.get("reason", "")
        if not isinstance(reason, str) or len(reason) > 150:
            raise ValueError("invalid_reason")
        result.append({"start": start, "end": end, "reason": reason.strip()})
    return sorted(result, key=lambda x: (x["start"], x["end"], x["reason"]))

def read(store):
    with store.connect() as db:
        row = store.run(db, "SELECT payload FROM em_settings WHERE name=?", (KEY,)).fetchone()
        return json.loads(row[0]) if row else dict(DEFAULT)

def is_closed(document, day):
    return any(p["start"] <= day <= p["end"] for p in document["periods"])

def update(store, revision, periods):
    with store.connect() as db:
        # Serialize all updates, including the first; no last-writer-wins.
        if not store.url:
            db.execute("BEGIN IMMEDIATE")
        store.run(db, "INSERT INTO em_settings (name,payload) VALUES (?,?) ON CONFLICT(name) DO NOTHING",
                  (KEY, json.dumps(DEFAULT)))
        row = store.run(db, "SELECT payload FROM em_settings WHERE name=?" + (" FOR UPDATE" if store.url else ""), (KEY,)).fetchone()
        current = json.loads(row[0])
        if revision != current["revision"]:
            return None
        document = {"revision": revision + 1, "periods": periods}
        store.run(db, "UPDATE em_settings SET payload=? WHERE name=?", (json.dumps(document, ensure_ascii=False), KEY))
        return document

def register(app, store, denied):
    @app.get("/api/closures")
    def public_closures():
        document = read(store)
        return jsonify(periods=document["periods"], revision=document["revision"])

    @app.route("/api/sync/closures", methods=["GET", "PUT"])
    def sync_closures():
        rejected = denied()
        if rejected:
            return rejected
        if request.method == "GET":
            return jsonify(read(store))
        payload = request.get_json(silent=True)
        try:
            if not isinstance(payload, dict) or type(payload.get("revision")) is not int or payload["revision"] < 0:
                raise ValueError("invalid_revision")
            rows = normalize_periods(payload.get("periods"))
        except (ValueError, TypeError):
            return jsonify(ok=False, error="invalid_closures"), 400
        document = update(store, payload["revision"], rows)
        if document is None:
            return jsonify(ok=False, error="revision_conflict", message="Les fermetures ont changé. Actualisez avant de republier."), 409
        return jsonify(ok=True, **document)
