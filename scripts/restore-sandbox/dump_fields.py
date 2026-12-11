# Runs inside the LIVE backend container. Read-only: lists field definitions of the ERA tables.
import os, json, requests
u = os.environ["BASEROW_API_URL"].rstrip("/")
h = {"Authorization": "Token " + os.environ["BASEROW_TOKEN"]}
out = {}
for k, v in sorted(os.environ.items()):
    if k.startswith("BASEROW_TABLE_") and v.strip():
        r = requests.get(f"{u}/api/database/fields/table/{v}/", headers=h, timeout=20)
        r.raise_for_status()
        out[k] = {"table_id": int(v), "fields": r.json()}
print(json.dumps(out))
