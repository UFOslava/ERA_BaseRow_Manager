# Runs in the SANDBOX backend. Compares the sandbox tables with the backup that was restored.
import os, sys, json, zipfile, collections, requests
from app.backup_manager import backup_zip_path, resolve_backup_tables

backup_id = sys.argv[1]
API = os.environ["BASEROW_API_URL"].rstrip("/")
H = {"Authorization": "Token " + os.environ["BASEROW_TOKEN"]}
REGENERATED = {"autonumber", "uuid", "created_on", "last_modified", "created_by", "last_modified_by"}

def rows(tid):
    out, url = [], f"{API}/api/database/rows/table/{tid}/?user_field_names=true&size=200"
    while url:
        d = requests.get(url, headers=H, timeout=60).json(); out += d["results"]; url = d.get("next")
    return sorted(out, key=lambda r: r["id"])

def norm(v):
    if isinstance(v, list):
        if v and isinstance(v[0], dict) and ("visible_name" in v[0] or "url" in v[0] and "name" in v[0]):
            return sorted((x.get("visible_name"), x.get("size")) for x in v)
        if v and isinstance(v[0], dict):
            return sorted(str(x.get("value")) for x in v)
        return v
    if isinstance(v, dict) and "value" in v:
        return v["value"]
    return v

tables = resolve_backup_tables()["tables"]
name_by_tid = {int(i["id"]): n for n, i in tables.items() if i.get("id")}
report = {}
with zipfile.ZipFile(backup_zip_path(backup_id)) as zf:
    # Restore recreates rows in archive order, so the n-th archived row is the n-th restored row.
    idmap = {}
    for name, info in tables.items():
        member = f"tables/{name}.json"
        if member in zf.namelist() and info.get("id"):
            arch_ids = [r["id"] for r in json.loads(zf.read(member))["rows"]]
            idmap[name] = dict(zip(arch_ids, [r["id"] for r in rows(info["id"])]))
    for name, info in tables.items():
        member = f"tables/{name}.json"
        if member not in zf.namelist() or not info.get("id"):
            report[name] = "not in backup"; continue
        arch = json.loads(zf.read(member))["rows"]
        flist = requests.get(f"{API}/api/database/fields/table/{info['id']}/", headers=H, timeout=30).json()
        fields = {f["name"]: f["type"] for f in flist}
        link_target = {f["name"]: name_by_tid.get(f.get("link_row_table_id")) for f in flist if f["type"] == "link_row"}
        live = rows(info["id"])
        mism = collections.Counter(); examples = {}
        for a, b in zip(arch, live):
            for col, av in a.items():
                if col in ("id", "order") or fields.get(col) in REGENERATED:
                    continue
                if col not in b:
                    mism[f"{col} (field missing)"] += 1; continue
                if col in link_target:
                    tmap = idmap.get(link_target[col], {})
                    want = sorted(tmap.get(x["id"], f"unmapped:{x['id']}") for x in (av or []))
                    got = sorted(x["id"] for x in (b[col] or []))
                    if want != got:
                        mism[col] += 1
                        examples.setdefault(col, {"backup": want, "restored": got})
                    continue
                if fields.get(col) == "file":
                    want = sorted(x.get("size") for x in (av or []))
                    got = sorted(x.get("size") for x in (b[col] or []))
                    if want != got:
                        mism[col] += 1
                        examples.setdefault(col, {"backup": want, "restored": got})
                    continue
                if norm(av) != norm(b[col]):
                    mism[col] += 1
                    examples.setdefault(col, {"backup": norm(av), "restored": norm(b[col])})
        report[name] = {"backup_rows": len(arch), "restored_rows": len(live),
                        "fields_with_differences": dict(mism),
                        "examples": {k: {kk: str(vv)[:160] for kk, vv in v.items()} for k, v in list(examples.items())[:6]}}
print(json.dumps(report, indent=1, default=str))
