# Runs in the SANDBOX only. Builds an empty copy of the ERA tables and fields in the sandbox Baserow.
import json, sys, time, secrets, requests
from app.baserow_init import ERA_SCHEMA_DEFINITIONS

API = "http://sb-baserow"
live = json.load(open("/work/live_fields.json"))
name_by_env = {d["env_var"]: n for n, d in ERA_SCHEMA_DEFINITIONS.items()}

def wait_up():
    for _ in range(120):
        try:
            if requests.get(f"{API}/api/_health/", timeout=5).status_code == 200:
                return
        except Exception:
            pass
        time.sleep(5)
    sys.exit("sandbox Baserow did not come up")

wait_up()
pw = secrets.token_urlsafe(18)
r = requests.post(f"{API}/api/user/", json={"name": "sandbox", "email": "sandbox@example.com", "password": pw, "authenticate": True}, timeout=60)
r.raise_for_status()
jwt = r.json()["access_token"]
H = {"Authorization": f"JWT {jwt}"}
ws = requests.post(f"{API}/api/workspaces/", headers=H, json={"name": "Sandbox"}, timeout=30).json()["id"]
db = requests.post(f"{API}/api/applications/workspace/{ws}/", headers=H, json={"type": "database", "name": "ERA sandbox"}, timeout=30).json()["id"]

def call(method, path, **kw):
    r = requests.request(method, f"{API}{path}", headers=H, timeout=120, **kw)
    if r.status_code >= 400:
        raise RuntimeError(f"{method} {path} -> {r.status_code} {r.text[:400]}")
    return r.json() if r.text else {}

# 1. Tables (Baserow creates a default primary field, two extra fields and two rows).
live_to_sb_table, sb_table_by_env, primary_of = {}, {}, {}
for env, info in live.items():
    t = call("POST", f"/api/database/tables/database/{db}/", json={"name": name_by_env.get(env, env)})
    live_to_sb_table[info["table_id"]] = t["id"]
    sb_table_by_env[env] = t["id"]
    for f in call("GET", f"/api/database/fields/table/{t['id']}/"):
        if f["primary"]:
            primary_of[t["id"]] = f["id"]
        else:
            call("DELETE", f"/api/database/fields/{f['id']}/")
    rows = call("GET", f"/api/database/rows/table/{t['id']}/?size=200")["results"]
    for row in rows:
        call("DELETE", f"/api/database/rows/table/{t['id']}/{row['id']}/")

DROP = {"id", "table_id", "order", "primary", "read_only", "immutable_type", "immutable_properties",
        "database_join_field", "db_index", "field_constraints", "error", "nullable", "formula_type",
        "array_formula_type", "available_collaborators", "link_row_related_field_id",
        "link_row_table", "link_row_related_field", "link_row_limit_selection_view"}
PLAIN_LAST = {"formula", "lookup", "count", "rollup"}
live_field_by_id, sb_field_by_live_id = {}, {}
for env, info in live.items():
    for f in info["fields"]:
        live_field_by_id[f["id"]] = (env, f)

def payload(f):
    p = {k: v for k, v in f.items() if k not in DROP and v is not None}
    if "select_options" in p:
        p["select_options"] = [{"value": o["value"], "color": o["color"]} for o in p["select_options"]]
    return p

def apply(env, f, primary=False):
    sb_tid = sb_table_by_env[env]
    p = payload(f)
    if f["type"] == "link_row":
        target = live_to_sb_table.get(f["link_row_table_id"])
        if target is None:
            return "skip: links to a table outside the ERA set"
        p["link_row_table_id"] = target
        p.pop("link_row_limit_selection_view_id", None)
    if f["type"] in ("count", "rollup") or (f["type"] == "lookup" and f.get("through_field_id")):
        for k in ("through_field_id", "target_field_id"):
            if p.get(k) is not None:
                if p[k] not in sb_field_by_live_id:
                    return "retry"
                p[k] = sb_field_by_live_id[p[k]]
    if primary:
        res = call("PATCH", f"/api/database/fields/{primary_of[sb_tid]}/", json=p)
    else:
        res = call("POST", f"/api/database/fields/table/{sb_tid}/", json=p)
    sb_field_by_live_id[f["id"]] = res["id"]
    if f["type"] == "link_row" and f.get("link_row_related_field_id"):
        # The reverse side was created together with this field; match it by name.
        rel_live = live_field_by_id.get(f["link_row_related_field_id"])
        if rel_live:
            for g in call("GET", f"/api/database/fields/table/{res['link_row_table_id']}/"):
                if g["id"] == res.get("link_row_related_field_id"):
                    if g["name"] != rel_live[1]["name"]:
                        call("PATCH", f"/api/database/fields/{g['id']}/", json={"name": rel_live[1]["name"]})
                    sb_field_by_live_id[rel_live[1]["id"]] = g["id"]
    return "ok"

report = {"skipped": [], "failed": []}
pending = [(env, f) for env, info in live.items() for f in info["fields"]]
pending.sort(key=lambda ef: (ef[1]["type"] in PLAIN_LAST or ef[1]["primary"], ef[1]["type"] != "link_row"))
for _round in range(6):
    nxt = []
    for env, f in pending:
        if f["id"] in sb_field_by_live_id:
            continue
        try:
            res = apply(env, f, primary=f["primary"])
        except RuntimeError as e:
            res = f"error: {e}"
        if res == "retry" or (res.startswith("error") and _round < 5):
            nxt.append((env, f)); last = res; continue
        if res.startswith("skip"):
            report["skipped"].append(f"{env}.{f['name']}: {res}")
        elif res.startswith("error"):
            report["failed"].append(f"{env}.{f['name']} ({f['type']}): {res}")
    pending = nxt
    if not pending:
        break
for env, f in pending:
    report["failed"].append(f"{env}.{f['name']} ({f['type']}): unresolved")

tok = call("POST", "/api/database/tokens/", json={"name": "sandbox", "workspace": ws})
with open("/work/sandbox.env", "w") as fh:
    fh.write(f"BASEROW_API_URL={API}\nBASEROW_TOKEN={tok['key']}\nBASEROW_DATABASE_ID={db}\n")
    for env, tid in sb_table_by_env.items():
        fh.write(f"{env}={tid}\n")
print(json.dumps({"tables": sb_table_by_env, **report}, indent=1))
