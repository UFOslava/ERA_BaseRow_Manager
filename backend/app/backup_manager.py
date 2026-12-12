import os
import re
import io
import json
import time
import zipfile
import logging
import threading
import datetime
import hashlib
import shutil
import tempfile
import requests
from app.baserow_init import ERA_SCHEMA_DEFINITIONS, combine_url_and_port

logger = logging.getLogger(__name__)

# Directory where backups are stored in the backend
BACKUPS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "backups")
BACKUP_CONFIG_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "backup_config.json")

# Default scheduler config: end of workday (8:00 PM – 12:00 AM local time)
DEFAULT_CONFIG = {
    "auto_backup_enabled": True,
    "daily_backup_start_hour_local": 20, # 8:00 PM local time
    "daily_backup_end_hour_local": 24,   # 12:00 AM local time
    "retention_daily_days": 14,
    "retention_thursday_weeks": 52,
    "attachment_rehash": False
}


def get_backups_dir() -> str:
    """Ensures and returns the backups storage directory."""
    os.makedirs(BACKUPS_DIR, exist_ok=True)
    return BACKUPS_DIR


_BACKUP_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,199}$")


def backup_zip_path(backup_id: str) -> str:
    """
    Path of a backup archive inside the backups directory. Accepts the id with or without '.zip'.
    Raises ValueError for an id that is not a plain archive name (path separators, '..', etc.),
    so callers cannot reach files outside the backups directory.
    """
    clean_id = str(backup_id or "")
    if clean_id.endswith(".zip"):
        clean_id = clean_id[:-4]
    if not _BACKUP_ID_RE.match(clean_id) or ".." in clean_id:
        raise ValueError(f"Invalid backup id {backup_id!r}.")
    return os.path.join(get_backups_dir(), f"{clean_id}.zip")


def get_blobs_dir(backups_path: str = None) -> str:
    """Returns the content-addressed blobs directory."""
    path = os.path.join(backups_path or get_backups_dir(), "_blobs")
    os.makedirs(path, exist_ok=True)
    return path


def get_blob_path(sha256_hash: str, backups_path: str = None) -> str:
    """Returns the storage path for a content hash: _blobs/<prefix>/<sha256>."""
    blobs_dir = get_blobs_dir(backups_path)
    prefix = sha256_hash[:2]
    return os.path.join(blobs_dir, prefix, sha256_hash)


def get_blob_index_path(backups_path: str = None) -> str:
    """Returns the path to _blobs/index.json."""
    return os.path.join(get_blobs_dir(backups_path), "index.json")


def load_blob_index(backups_path: str = None) -> dict:
    """Loads _blobs/index.json or returns empty dict."""
    idx_path = get_blob_index_path(backups_path)
    if os.path.exists(idx_path):
        try:
            with open(idx_path, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    return data
        except Exception as e:
            logger.warning(f"Failed to read blob index {idx_path}: {e}")
    return {}


def save_blob_index(blob_index: dict, backups_path: str = None) -> None:
    """Saves mapping to _blobs/index.json."""
    idx_path = get_blob_index_path(backups_path)
    try:
        with open(idx_path, "w", encoding="utf-8") as f:
            json.dump(blob_index, f, indent=2, ensure_ascii=False)
    except Exception as e:
        logger.error(f"Failed to save blob index {idx_path}: {e}")


def get_blob_store_bytes_total(backups_path: str = None) -> int:
    """Calculates total size in bytes of all stored blobs (excluding index.json)."""
    blobs_dir = get_blobs_dir(backups_path)
    total_bytes = 0
    for root, _, files in os.walk(blobs_dir):
        if os.path.abspath(root) == os.path.abspath(blobs_dir):
            continue
        for f in files:
            fp = os.path.join(root, f)
            try:
                total_bytes += os.path.getsize(fp)
            except OSError:
                pass
    return total_bytes


def load_backup_config() -> dict:
    """Loads backup configuration or returns default."""
    if os.path.exists(BACKUP_CONFIG_FILE):
        try:
            with open(BACKUP_CONFIG_FILE, "r", encoding="utf-8") as f:
                return {**DEFAULT_CONFIG, **json.load(f)}
        except Exception as e:
            logger.warning(f"Failed to load {BACKUP_CONFIG_FILE}: {e}")
    return DEFAULT_CONFIG.copy()


def save_backup_config(config: dict) -> dict:
    """Saves backup configuration."""
    merged = {**DEFAULT_CONFIG, **config}
    try:
        with open(BACKUP_CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(merged, f, indent=2)
    except Exception as e:
        logger.error(f"Failed to write {BACKUP_CONFIG_FILE}: {e}")
    return merged


def fetch_all_table_rows(api_url: str, auth_headers: dict, table_id: str) -> list:
    """Fetches all rows from a Baserow table using pagination."""
    rows = []
    page_url = f"{api_url.rstrip('/')}/api/database/rows/table/{table_id}/?user_field_names=true&size=200"
    
    while page_url:
        resp = requests.get(page_url, headers=auth_headers, timeout=20)
        resp.raise_for_status()
        data = resp.json()
        rows.extend(data.get("results", []))
        page_url = data.get("next")
    
    return rows


def download_attachment(file_url: str, timeout: int = 15) -> bytes:
    """Downloads an attachment file from URL."""
    resp = requests.get(file_url, timeout=timeout)
    resp.raise_for_status()
    return resp.content


AUDIT_LOG_ARCHIVE_NAME = "audit/audit_log.jsonl"


def read_audit_log_snapshot() -> tuple:
    """
    Snapshot of the live write audit log for a backup archive: (bytes, entry_count).
    Returns (None, 0) when the audit log is disabled or does not exist yet. A trailing line
    without a newline (an append still in progress) is left out so the copy holds whole entries.
    """
    from app.mcp_write_guard import audit_log_path
    path = audit_log_path()
    if not path or not os.path.exists(path):
        return None, 0
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError as e:
        logger.warning(f"Could not read audit log '{path}' for backup: {e}")
        return None, 0
    if data and not data.endswith(b"\n"):
        data = data[: data.rfind(b"\n") + 1]
    entry_count = sum(1 for line in data.splitlines() if line.strip())
    return data, entry_count


def resolve_backup_tables() -> dict:
    """
    The ERA tables a backup reads and a restore writes, from the configured table ids
    (BASEROW_TABLE_* env vars, else the built-in defaults): {"tables": {name: {id, env_var}}}.

    Deliberately no discovery by table name and no admin login: a second database holding
    tables with the same names (a duplicate made for a restore test, say) must never be
    backed up or wiped in place of the configured one, and the database token is enough
    to read and write rows.
    """
    tables = {}
    for table_name, definition in ERA_SCHEMA_DEFINITIONS.items():
        if definition.get("backup") is False:
            continue  # derived data that the app rebuilds (Production Requirements)
        env_var = definition.get("env_var")
        configured = (os.getenv(env_var) or "").strip() if env_var else ""
        table_id = configured or str(definition.get("default_id") or "").strip()
        tables[table_name] = {"id": table_id or None, "env_var": env_var}
    return {"tables": tables}


def create_backup(
    api_url: str = None,
    token: str = None,
    admin_email: str = None,
    admin_password: str = None,
    backup_type: str = "manual",
    custom_note: str = ""
) -> dict:
    """
    Creates an incremental ZIP archive backup of the Baserow database.
    Stores rows in tables/*.json and attachment metadata in attachments/index.json.
    Attachment bodies are content-addressed and stored once in _blobs/.

    Uses only the database token. admin_email and admin_password are accepted for backward
    compatibility and ignored. If a table cannot be read the archive is still written, but
    the manifest marks it incomplete and lists the error; restore leaves such tables alone.
    """
    api_url = (api_url or os.getenv("BASEROW_API_URL", "http://localhost:7070")).rstrip("/")
    token = token or os.getenv("BASEROW_TOKEN", "")
    backups_path = get_backups_dir()
    blobs_dir = get_blobs_dir(backups_path)

    config = load_backup_config()
    attachment_rehash = config.get("attachment_rehash", False)
    blob_index = load_blob_index(backups_path)

    now_local = datetime.datetime.now().astimezone()
    timestamp_str = now_local.strftime("%Y-%m-%d_%H-%M-%S")
    day_name = now_local.strftime("%A")
    is_thursday = (now_local.weekday() == 3) # 3 is Thursday (Monday=0)

    backup_id = f"backup_{timestamp_str}_{backup_type}"
    zip_filename = f"{backup_id}.zip"
    zip_path = os.path.join(backups_path, zip_filename)

    # Auth headers
    headers = {"Authorization": f"Token {token}", "Content-Type": "application/json"}
    
    schema = resolve_backup_tables()
    backup_errors = []

    tables_data = {}
    table_row_counts = {}
    attachments_index = []
    seen_safe_keys = set()
    new_blobs_count = 0
    reused_blobs_count = 0

    bom_items_count = 0
    instruction_steps_count = 0

    for table_name, table_info in schema.get("tables", {}).items():
        table_id = table_info.get("id")
        if not table_id:
            # Optional tables without a built-in id (e.g. Approved Manufacturers before the
            # QI-001 migration) are skipped: the app cannot use them either until configured.
            logger.info(f"Backup skips '{table_name}': no table id configured ({table_info.get('env_var')}).")
            continue
        try:
            rows = fetch_all_table_rows(api_url, headers, str(table_id))
            tables_data[table_name] = {
                "table_id": table_id,
                "env_var": table_info.get("env_var"),
                "rows_count": len(rows),
                "rows": rows
            }
            table_row_counts[table_name] = len(rows)

            if table_name == "BOM":
                bom_items_count = len(rows)
            elif table_name == "Assembly Instructions":
                instruction_steps_count = len(rows)

            # Find attachments in this table
            for row in rows:
                for col_name, val in row.items():
                    if isinstance(val, list):
                        for item in val:
                            if isinstance(item, dict) and item.get("url") and item.get("name"):
                                file_url = item["url"]
                                file_name = item["name"]
                                safe_key = f"{table_name}_{row.get('id', 'r')}_{file_name}"
                                if safe_key in seen_safe_keys:
                                    continue
                                seen_safe_keys.add(safe_key)

                                cached_entry = blob_index.get(file_url)
                                cached_hash = cached_entry.get("hash") if cached_entry else None
                                cached_blob_path = get_blob_path(cached_hash, backups_path) if cached_hash else None

                                if (not attachment_rehash) and cached_entry and cached_blob_path and os.path.exists(cached_blob_path):
                                    reused_blobs_count += 1
                                    att_size = cached_entry.get("size", os.path.getsize(cached_blob_path))
                                    attachments_index.append({
                                        "safe_key": safe_key,
                                        "name": file_name,
                                        "url": file_url,
                                        "hash": cached_hash,
                                        "size": att_size
                                    })
                                else:
                                    try:
                                        file_bytes = download_attachment(file_url)
                                        att_hash = hashlib.sha256(file_bytes).hexdigest()
                                        att_size = len(file_bytes)
                                        blob_path = get_blob_path(att_hash, backups_path)

                                        if os.path.exists(blob_path):
                                            reused_blobs_count += 1
                                        else:
                                            os.makedirs(os.path.dirname(blob_path), exist_ok=True)
                                            with open(blob_path, "wb") as bf:
                                                bf.write(file_bytes)
                                            new_blobs_count += 1

                                        now_iso = now_local.isoformat()
                                        first_seen = cached_entry.get("first_seen", now_iso) if cached_entry else now_iso
                                        blob_index[file_url] = {
                                            "hash": att_hash,
                                            "size": att_size,
                                            "name": file_name,
                                            "first_seen": first_seen
                                        }

                                        attachments_index.append({
                                            "safe_key": safe_key,
                                            "name": file_name,
                                            "url": file_url,
                                            "hash": att_hash,
                                            "size": att_size
                                        })
                                    except Exception as e:
                                        logger.warning(f"Could not download attachment {file_url}: {e}")
                                        backup_errors.append({"table": table_name, "row_id": row.get("id"), "attachment": file_name, "error": str(e)})
        except Exception as e:
            logger.error(f"Error archiving table '{table_name}' (ID {table_id}): {e}")
            backup_errors.append({"table": table_name, "error": str(e)})
            tables_data[table_name] = {
                "table_id": table_id,
                "env_var": table_info.get("env_var"),
                "error": str(e),
                "rows_count": 0,
                "rows": []
            }
            table_row_counts[table_name] = 0

    # Persist updated blob index
    save_blob_index(blob_index, backups_path)

    total_rows = sum(table_row_counts.values())
    retention_tag = "52_weeks_thursday" if is_thursday else "14_days"
    total_attachment_count = len(attachments_index)
    audit_log_bytes, audit_log_entries = read_audit_log_snapshot()
    blob_store_bytes = get_blob_store_bytes_total(backups_path)

    manifest = {
        "backup_id": backup_id,
        "filename": zip_filename,
        "timestamp": now_local.isoformat(),
        "created_at_display": now_local.strftime("%Y-%m-%d %H:%M:%S"),
        "day_of_week": day_name,
        "is_thursday": is_thursday,
        "backup_type": backup_type,
        "retention_policy": retention_tag,
        "note": custom_note,
        # False when any table could not be read: the archive is not a full copy.
        "complete": not any("attachment" not in e for e in backup_errors),
        "errors": backup_errors,
        "storage_format": "incremental-v1",
        "metrics": {
            "bom_items_count": bom_items_count,
            "instruction_steps_count": instruction_steps_count,
            "images_count": total_attachment_count,
            "total_tables_count": len(tables_data),
            "total_rows_count": total_rows,
            "table_row_counts": table_row_counts,
            "archive_size_bytes": 0,
            "attachment_count": total_attachment_count,
            "attachment_new_blobs": new_blobs_count,
            "attachment_reused_blobs": reused_blobs_count,
            "blob_store_bytes_total": blob_store_bytes,
            "storage_format": "incremental-v1",
            "audit_log_included": audit_log_bytes is not None,
            "audit_log_entries": audit_log_entries
        },
        "schema_snapshot": schema.get("tables", {})
    }

    # Build thin ZIP archive
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zip_file:
        # 1. Write tables JSON
        for tname, tcontent in tables_data.items():
            zip_file.writestr(f"tables/{tname}.json", json.dumps(tcontent, indent=2, ensure_ascii=False))
        
        # 2. Write attachments metadata index (NO bodies)
        zip_file.writestr("attachments/index.json", json.dumps(attachments_index, indent=2, ensure_ascii=False))
        
        # 3. Write a snapshot of the write audit log (who changed what, for revert and forensics)
        if audit_log_bytes is not None:
            zip_file.writestr(AUDIT_LOG_ARCHIVE_NAME, audit_log_bytes)

        # 4. Write manifest.json
        manifest_bytes = json.dumps(manifest, indent=2, ensure_ascii=False).encode("utf-8")
        zip_file.writestr("manifest.json", manifest_bytes)

    archive_size = os.path.getsize(zip_path)
    manifest["metrics"]["archive_size_bytes"] = archive_size

    if not manifest["complete"]:
        logger.error(f"Backup {zip_filename} is INCOMPLETE: {[e for e in backup_errors if 'attachment' not in e]}")
    logger.info(f"Backup created successfully: {zip_filename} ({archive_size} bytes, {total_rows} rows, {total_attachment_count} attachments, new_blobs={new_blobs_count}, reused={reused_blobs_count})")
    return manifest


def read_backup_manifest(zip_path: str) -> dict:
    """Reads manifest.json from a backup ZIP archive."""
    try:
        with zipfile.ZipFile(zip_path, "r") as zip_file:
            namelist = zip_file.namelist()
            if "manifest.json" in namelist:
                content = zip_file.read("manifest.json").decode("utf-8")
                data = json.loads(content)
                if not isinstance(data, dict):
                    data = {}
                if "metrics" not in data or not isinstance(data["metrics"], dict):
                    data["metrics"] = {}
                data["metrics"]["archive_size_bytes"] = os.path.getsize(zip_path)
                
                # Detect storage_format for backwards compatibility
                if "storage_format" not in data:
                    data["storage_format"] = "incremental-v1" if ("attachments/index.json" in namelist) else "legacy"
                if "storage_format" not in data["metrics"]:
                    data["metrics"]["storage_format"] = data["storage_format"]
                return data
    except Exception as e:
        logger.warning(f"Error reading manifest from {zip_path}: {e}")
    
    # Fallback manifest from filename
    fname = os.path.basename(zip_path)
    fallback_storage_format = "legacy"
    try:
        with zipfile.ZipFile(zip_path, "r") as zip_file:
            if "attachments/index.json" in zip_file.namelist():
                fallback_storage_format = "incremental-v1"
    except Exception:
        pass

    return {
        "backup_id": fname.replace(".zip", ""),
        "filename": fname,
        "timestamp": datetime.datetime.fromtimestamp(os.path.getmtime(zip_path), datetime.timezone.utc).isoformat(),
        "created_at_display": datetime.datetime.fromtimestamp(os.path.getmtime(zip_path), datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
        "day_of_week": "Unknown",
        "is_thursday": False,
        "backup_type": "manual",
        "retention_policy": "14_days",
        "storage_format": fallback_storage_format,
        "metrics": {
            "bom_items_count": 0,
            "instruction_steps_count": 0,
            "images_count": 0,
            "total_tables_count": 0,
            "total_rows_count": 0,
            "archive_size_bytes": os.path.getsize(zip_path),
            "storage_format": fallback_storage_format
        }
    }


def list_backups() -> list:
    """Returns a list of all backup archives sorted by timestamp newest first."""
    backups_path = get_backups_dir()
    results = []
    
    for fname in os.listdir(backups_path):
        if fname.endswith(".zip"):
            full_path = os.path.join(backups_path, fname)
            manifest = read_backup_manifest(full_path)
            results.append(manifest)
    
    # Sort descending by timestamp
    results.sort(key=lambda x: x.get("timestamp", ""), reverse=True)
    return results


def delete_backup(backup_id: str) -> bool:
    """Deletes a specific backup zip file."""
    zip_path = backup_zip_path(backup_id)
    if os.path.exists(zip_path):
        os.remove(zip_path)
        logger.info(f"Deleted backup archive: {backup_id}.zip")
        return True
    return False


def prune_orphan_blobs(backups_path: str = None) -> list:
    """
    Deletes any blob not referenced by any surviving artifact's attachments/index.json.
    Cleans up orphaned entries from _blobs/index.json and empty directories.
    Returns list of pruned blob paths.
    """
    backups_path = backups_path or get_backups_dir()
    blobs_dir = os.path.join(backups_path, "_blobs")
    if not os.path.exists(blobs_dir):
        return []

    # 1. Collect all hashes referenced by any surviving backup zip
    referenced_hashes = set()
    for fname in os.listdir(backups_path):
        if fname.endswith(".zip"):
            zpath = os.path.join(backups_path, fname)
            try:
                with zipfile.ZipFile(zpath, "r") as zf:
                    if "attachments/index.json" in zf.namelist():
                        raw = zf.read("attachments/index.json").decode("utf-8")
                        att_list = json.loads(raw)
                        for item in att_list:
                            h = item.get("hash")
                            if h:
                                referenced_hashes.add(h)
            except Exception as e:
                logger.warning(f"Could not read attachments index from {fname}: {e}")

    # 2. Prune blobs that are not referenced
    pruned_paths = []
    pruned_hashes = set()

    for root, dirs, files in os.walk(blobs_dir):
        if os.path.abspath(root) == os.path.abspath(blobs_dir):
            continue
        for file in files:
            blob_hash = file
            blob_path = os.path.join(root, file)
            if blob_hash not in referenced_hashes:
                try:
                    os.remove(blob_path)
                    pruned_paths.append(blob_path)
                    pruned_hashes.add(blob_hash)
                    logger.info(f"Pruned orphan blob: {blob_path}")
                except Exception as e:
                    logger.warning(f"Failed to remove orphan blob {blob_path}: {e}")

    # 3. Clean empty prefix subdirectories
    for d in os.listdir(blobs_dir):
        subdir = os.path.join(blobs_dir, d)
        if os.path.isdir(subdir):
            try:
                if not os.listdir(subdir):
                    os.rmdir(subdir)
            except Exception:
                pass

    # 4. Clean _blobs/index.json
    index_file = os.path.join(blobs_dir, "index.json")
    if os.path.exists(index_file) and pruned_hashes:
        try:
            with open(index_file, "r", encoding="utf-8") as f:
                blob_index = json.load(f)
            updated_index = {
                url: meta for url, meta in blob_index.items()
                if meta.get("hash") not in pruned_hashes
            }
            with open(index_file, "w", encoding="utf-8") as f:
                json.dump(updated_index, f, indent=2, ensure_ascii=False)
        except Exception as e:
            logger.warning(f"Failed to update blob index after prune {index_file}: {e}")

    return pruned_paths


# Only backups the tool takes by itself are pruned. Any other type (manual, milestone_*,
# safety_pre_<migration>, ...) is a deliberate snapshot and stays until a person deletes it.
AUTO_PRUNED_BACKUP_TYPES = {"daily", "safety_pre_restore"}


def apply_retention_policy(backups_path: str = None) -> list:
    """
    Applies retention pruning:
    - Retains Thursday backups for 52 weeks (364 days).
    - Retains all other consecutive daily backups for 14 days.
    - Prunes only automatic backups (daily, safety_pre_restore); manual and milestone
      backups stay until a person deletes them.
    - Prunes unreferenced orphan blobs from the blob store.
    Returns list of pruned filenames.
    """
    backups_path = backups_path or get_backups_dir()
    config = load_backup_config()
    daily_retention_days = config.get("retention_daily_days", 14)
    thursday_retention_weeks = config.get("retention_thursday_weeks", 52)
    thursday_retention_days = thursday_retention_weeks * 7

    now = datetime.datetime.now(datetime.timezone.utc)
    pruned = []

    for fname in os.listdir(backups_path):
        if not fname.endswith(".zip"):
            continue
        full_path = os.path.join(backups_path, fname)
        manifest = read_backup_manifest(full_path)
        
        ts_str = manifest.get("timestamp")
        if not ts_str:
            continue
        # A manifest without a type predates typed backups and keeps the old rule (pruned).
        if manifest.get("backup_type", "daily") not in AUTO_PRUNED_BACKUP_TYPES:
            continue  # manual and milestone backups (e.g. before a migration): only a person deletes them
        
        try:
            created_at = datetime.datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
            age_days = (now - created_at).total_seconds() / 86400.0

            is_thursday = manifest.get("is_thursday", False)
            if not is_thursday and created_at.weekday() == 3:
                is_thursday = True

            max_allowed_age = thursday_retention_days if is_thursday else daily_retention_days

            if age_days > max_allowed_age:
                os.remove(full_path)
                pruned.append({
                    "filename": fname,
                    "age_days": round(age_days, 1),
                    "is_thursday": is_thursday,
                    "reason": f"Exceeded {max_allowed_age} days retention"
                })
                logger.info(f"Pruned old backup {fname} (age: {round(age_days, 1)} days, thursday={is_thursday})")
        except Exception as e:
            logger.warning(f"Could not parse timestamp for pruning {fname}: {e}")

    # Prune unreferenced blobs from blob store
    prune_orphan_blobs(backups_path)

    return pruned


def is_attachment_field(val) -> bool:
    """
    Detects if a column value represents an attachment field:
    A list where every non-empty element is a dict with 'url' and 'name'
    and does not match the linked relation shape ('id' and 'value').
    """
    if not isinstance(val, list) or not val:
        return False
    non_empty = [item for item in val if item]
    if not non_empty:
        return False
    for item in non_empty:
        if not isinstance(item, dict):
            return False
        if not (item.get("url") and item.get("name")):
            return False
        if "id" in item and "value" in item:
            return False
    return True


def fetch_link_targets(api_url: str, auth_headers: dict, table_id, table_names_by_id: dict) -> dict:
    """
    Maps each link-row field of a live table to the name of the table it links to:
    {field_name: target_table_name}. Fields whose target is not a known table are left out.
    Returns None when the field list cannot be read.
    """
    try:
        resp = requests.get(f"{api_url}/api/database/fields/table/{table_id}/", headers=auth_headers, timeout=10)
        if resp.status_code != 200:
            logger.warning(f"Could not read fields of table {table_id}: HTTP {resp.status_code}")
            return None
        targets = {}
        for field in resp.json():
            if field.get("type") == "link_row" and field.get("link_row_table_id") is not None:
                target = table_names_by_id.get(str(field["link_row_table_id"]))
                if target:
                    targets[field.get("name")] = target
        return targets
    except Exception as e:
        logger.warning(f"Could not read fields of table {table_id}: {e}")
        return None


# Field types Baserow computes or sets itself; sending them back on row create fails or is ignored.
READ_ONLY_FIELD_TYPES = {
    "formula", "lookup", "count", "rollup", "autonumber", "uuid", "created_on", "last_modified",
    "created_by", "last_modified_by", "password",
}


def fetch_field_types(api_url: str, auth_headers: dict, table_id) -> dict:
    """{field_name: field_type} of a live table, or None when the field list cannot be read."""
    try:
        resp = requests.get(f"{api_url}/api/database/fields/table/{table_id}/", headers=auth_headers, timeout=10)
        if resp.status_code != 200:
            return None
        return {f.get("name"): f.get("type") for f in resp.json() if isinstance(f, dict)}
    except Exception:
        return None


def split_row_for_restore(row: dict, field_types: dict = None):
    """
    Splits an archived row into (plain values, link fields, attachment fields) for restore.
    With the live field types known, select values are sent by their option text (option ids
    differ between Baserow instances and a select dict is rejected), multiple selects as a list
    of option texts, and read-only fields are dropped. Unknown columns fall back to the shape
    of the value.
    """
    plain, links, files = {}, {}, {}
    field_types = field_types or {}
    for col, val in row.items():
        if col in ("id", "order", "Full PN", "Search helper", "Search Helper"):
            continue  # Read-only / auto-calculated
        ftype = field_types.get(col)
        if ftype in READ_ONLY_FIELD_TYPES:
            continue
        if ftype == "single_select":
            plain[col] = val.get("value") if isinstance(val, dict) else val
        elif ftype == "multiple_select":
            plain[col] = [o.get("value") if isinstance(o, dict) else o for o in (val or [])]
        elif ftype == "link_row":
            if val:
                links[col] = val
        elif ftype == "file":
            if val and is_attachment_field(val):
                files[col] = val
        elif ftype is not None:
            plain[col] = val
        # Unknown column: decide by the shape of the value.
        elif isinstance(val, list) and val and isinstance(val[0], dict) and "id" in val[0] and "value" in val[0]:
            links[col] = val
        elif is_attachment_field(val):
            files[col] = val
        elif isinstance(val, dict) and "id" in val and "value" in val:
            plain[col] = val.get("value")
        else:
            plain[col] = val
    return plain, links, files


def restore_backup(backup_id: str, api_url: str = None, token: str = None) -> dict:
    """
    Safe in-place restore:
    1. Creates a safety backup of existing live data first.
    2. Clears existing rows from Baserow tables.
    3. Recreates rows and cross-table link relations from the archive.
    4. Restores attachment bodies and links them to recreated rows.
    Handles both legacy full ZIPs and incremental-v1 thin ZIPs.

    The live audit log is never replaced by the archived copy: it keeps the full history,
    including writes made after the backup, and the safety backup holds a copy of it as it
    was just before the restore. Restored rows get new Baserow row ids, so audit entries
    recorded before a restore describe rows that no longer exist and cannot be reverted.
    """
    api_url = (api_url or os.getenv("BASEROW_API_URL", "http://localhost:7070")).rstrip("/")
    token = token or os.getenv("BASEROW_TOKEN", "")
    backups_path = get_backups_dir()
    zip_path = backup_zip_path(backup_id)
    clean_id = os.path.basename(zip_path)[:-4]

    if not os.path.exists(zip_path):
        raise FileNotFoundError(f"Backup archive {clean_id}.zip not found.")

    # 1. Create safety backup first
    logger.info(f"Creating safety pre-restore backup before restoring {clean_id}...")
    safety_manifest = create_backup(
        api_url=api_url,
        token=token,
        backup_type="safety_pre_restore",
        custom_note=f"Automatic safety backup before restoring {clean_id}"
    )
    if safety_manifest.get("complete") is False:
        raise RuntimeError(
            f"Restore cancelled: the safety backup {safety_manifest.get('backup_id')} could not read every table "
            f"({[e for e in safety_manifest.get('errors', []) if 'attachment' not in e]}). Nothing was changed."
        )

    headers = {"Authorization": f"Token {token}", "Content-Type": "application/json"}

    # 2. Open ZIP and read contents
    with zipfile.ZipFile(zip_path, "r") as zip_file:
        manifest = json.loads(zip_file.read("manifest.json").decode("utf-8"))
        is_incremental = (manifest.get("storage_format") == "incremental-v1") or ("attachments/index.json" in zip_file.namelist())
        archived_audit_entries = None
        if AUDIT_LOG_ARCHIVE_NAME in zip_file.namelist():
            archived_audit_entries = sum(1 for line in zip_file.read(AUDIT_LOG_ARCHIVE_NAME).splitlines() if line.strip())
        logger.info(f"Restoring backup {clean_id} (storage_format={'incremental-v1' if is_incremental else 'legacy'})...")

        attachments_index = []
        index_by_url = {}
        index_by_safe_key = {}
        if is_incremental and "attachments/index.json" in zip_file.namelist():
            try:
                attachments_index = json.loads(zip_file.read("attachments/index.json").decode("utf-8"))
                for att in attachments_index:
                    u = att.get("url")
                    sk = att.get("safe_key")
                    if u and u not in index_by_url:
                        index_by_url[u] = att
                    if sk and sk not in index_by_safe_key:
                        index_by_safe_key[sk] = att
            except Exception as e:
                logger.warning(f"Could not read attachments/index.json from {zip_path}: {e}")

        tables_to_restore = {}
        for item in zip_file.namelist():
            if item.startswith("tables/") and item.endswith(".json"):
                tname = item.replace("tables/", "").replace(".json", "")
                tdata = json.loads(zip_file.read(item).decode("utf-8"))
                tables_to_restore[tname] = tdata

        # Map table names to the configured live table IDs (never discovered by name)
        live_tables = resolve_backup_tables().get("tables", {})

        # A table the backup could not read holds no rows: restoring it would empty the live table.
        skipped_tables = {}
        for tname, tdata in list(tables_to_restore.items()):
            if isinstance(tdata, dict) and tdata.get("error"):
                skipped_tables[tname] = f"not in this backup (it failed to read: {tdata['error']})"
                logger.warning(f"Not restoring '{tname}': the backup could not read it ({tdata['error']}). Live rows left as they are.")
                del tables_to_restore[tname]

        restored_counts = {}

        # 3. For each table, clear existing rows then insert backup rows
        # Link row fields to populate in second pass
        link_fields_second_pass = []
        attachment_fields_to_restore = []

        # Table restoration order (independent lookup tables first, then BOM, then dependent relation tables)
        table_order = [
            "PN Categories",
            "States",
            "Manufacturers",
            "Contacts",
            "Suppliers",
            "WI Templates",
            "BOM",
            "Assembly",
            "Assembly Instructions"
        ]

        sorted_tables = [t for t in table_order if t in tables_to_restore]
        # Add any remaining tables
        for t in tables_to_restore:
            if t not in sorted_tables:
                sorted_tables.append(t)

        # Pass 1: Clear & Create basic row content
        row_id_map = {} # { (table_name, old_id): new_id }

        for tname in sorted_tables:
            tdata = tables_to_restore[tname]
            live_table_info = live_tables.get(tname)
            if not live_table_info or not live_table_info.get("id"):
                logger.warning(f"Skipping restore for '{tname}': live table ID unresolved.")
                continue

            live_table_id = live_table_info["id"]
            rows = tdata.get("rows", [])
            restored_counts[tname] = 0

            # Fetch and delete existing live rows
            try:
                existing_rows = fetch_all_table_rows(api_url, headers, str(live_table_id))
                for erow in existing_rows:
                    erow_id = erow.get("id")
                    if erow_id:
                        requests.delete(f"{api_url}/api/database/rows/table/{live_table_id}/{erow_id}/", headers=headers, timeout=10)
            except Exception as e:
                logger.warning(f"Error clearing rows in live table '{tname}': {e}")

            # Insert rows from backup
            field_types = fetch_field_types(api_url, headers, live_table_id)
            for row in rows:
                old_id = row.get("id")
                cleaned_row, second_pass_row, attachment_fields_row = split_row_for_restore(row, field_types)

                try:
                    create_resp = requests.post(
                        f"{api_url}/api/database/rows/table/{live_table_id}/?user_field_names=true",
                        headers=headers,
                        json=cleaned_row,
                        timeout=15
                    )
                    if create_resp.status_code in (200, 201):
                        new_row = create_resp.json()
                        new_id = new_row.get("id")
                        if old_id and new_id:
                            row_id_map[(tname, old_id)] = new_id
                        if second_pass_row and new_id:
                            link_fields_second_pass.append({
                                "table_name": tname,
                                "live_table_id": live_table_id,
                                "new_row_id": new_id,
                                "link_fields": second_pass_row
                            })
                        if attachment_fields_row and new_id:
                            attachment_fields_to_restore.append({
                                "table_name": tname,
                                "live_table_id": live_table_id,
                                "old_row_id": old_id,
                                "new_row_id": new_id,
                                "attachment_fields": attachment_fields_row
                            })
                        restored_counts[tname] += 1
                    else:
                        logger.warning(f"Failed creating row in '{tname}': {create_resp.text}")
                except Exception as e:
                    logger.error(f"Error inserting row into '{tname}': {e}")

        # Pass 2: Resolve linked rows relations with new mapped IDs.
        # Row ids are only unique within a table, so each link field is resolved against the
        # table it points to (e.g. BOM row 5 and Manufacturers row 5 are different rows).
        table_names_by_id = {str(info.get("id")): name for name, info in live_tables.items() if info.get("id")}
        link_targets_by_table = {}
        unresolved_links = 0
        for item in link_fields_second_pass:
            live_table_id = item["live_table_id"]
            new_row_id = item["new_row_id"]
            link_updates = {}
            if live_table_id not in link_targets_by_table:
                link_targets_by_table[live_table_id] = fetch_link_targets(api_url, headers, live_table_id, table_names_by_id)
            link_targets = link_targets_by_table[live_table_id]

            for col, linked_objs in item["link_fields"].items():
                target_table = link_targets.get(col) if link_targets else None
                new_linked_ids = []
                for l_obj in linked_objs:
                    old_l_id = l_obj.get("id")
                    if link_targets is None:
                        # Field list unreadable: only trust an id that exists in exactly one restored table.
                        candidates = [nid for (tn, oid), nid in row_id_map.items() if oid == old_l_id]
                        mapped_id = candidates[0] if len(candidates) == 1 else None
                    elif not target_table:
                        # Not a link to an ERA table (e.g. a multiple-select option): ids are kept.
                        mapped_id = old_l_id
                    elif target_table not in restored_counts:
                        mapped_id = old_l_id  # target table was not cleared, so its old row ids still hold
                    else:
                        mapped_id = row_id_map.get((target_table, old_l_id))
                    if mapped_id:
                        new_linked_ids.append(mapped_id)
                    else:
                        unresolved_links += 1
                        logger.warning(f"Could not resolve link '{col}' -> row {old_l_id} (target table {target_table or 'unknown'}) for row {new_row_id} in table {live_table_id}; link dropped.")
                if new_linked_ids:
                    link_updates[col] = new_linked_ids

            if link_updates:
                try:
                    requests.patch(
                        f"{api_url}/api/database/rows/table/{live_table_id}/{new_row_id}/?user_field_names=true",
                        headers=headers,
                        json=link_updates,
                        timeout=15
                    )
                except Exception as e:
                    logger.warning(f"Error updating linked relation for row {new_row_id} in table {live_table_id}: {e}")

        # Pass 3: Restore attachments (upload bodies and update file fields)
        attachments_restored = 0
        attachments_by_table = {}

        for item in attachment_fields_to_restore:
            tname = item["table_name"]
            live_table_id = item["live_table_id"]
            old_row_id = item["old_row_id"]
            new_row_id = row_id_map.get((tname, old_row_id), item["new_row_id"])
            if not new_row_id:
                logger.warning(f"Skipping attachment restore for row {old_row_id} in '{tname}': new row ID not found.")
                continue

            for col, file_list in item["attachment_fields"].items():
                uploaded_files = []
                for f_item in file_list:
                    if not isinstance(f_item, dict):
                        continue
                    file_url = f_item.get("url")
                    file_name = f_item.get("name")
                    if not file_name and not file_url:
                        continue

                    safe_key = f"{tname}_{old_row_id}_{file_name}" if file_name else None
                    file_bytes = None

                    if is_incremental:
                        # Match archive index entry by url first, else by safe_key
                        att_entry = None
                        if file_url and file_url in index_by_url:
                            att_entry = index_by_url[file_url]
                        elif safe_key and safe_key in index_by_safe_key:
                            att_entry = index_by_safe_key[safe_key]

                        if att_entry and att_entry.get("hash"):
                            att_hash = att_entry["hash"]
                            blob_file = get_blob_path(att_hash, backups_path)
                            if os.path.exists(blob_file):
                                try:
                                    with open(blob_file, "rb") as bf:
                                        file_bytes = bf.read()
                                except Exception as e:
                                    logger.warning(f"Error reading blob {blob_file} for {safe_key}: {e}")
                            else:
                                logger.warning(f"Blob file missing at {blob_file} for attachment {safe_key} (hash {att_hash})")
                        else:
                            logger.warning(f"Attachment index entry not found for url={file_url}, safe_key={safe_key}")
                    else:
                        # Legacy: read bytes from ZIP entry attachments/<table>_<old_id>_<name>
                        zip_entry = f"attachments/{safe_key}" if safe_key else None
                        if zip_entry and zip_entry in zip_file.namelist():
                            try:
                                file_bytes = zip_file.read(zip_entry)
                            except Exception as e:
                                logger.warning(f"Error reading legacy zip entry {zip_entry}: {e}")
                        else:
                            logger.warning(f"Legacy zip entry {zip_entry} not found in archive")

                    if file_bytes is None:
                        continue

                    upload_name = file_name or (att_entry.get("name") if (is_incremental and att_entry) else "attachment")
                    upload_url = f"{api_url}/api/user-files/upload-file/"
                    upload_headers = {"Authorization": f"Token {token}"}
                    files_payload = {"file": (upload_name, file_bytes)}

                    try:
                        upload_resp = requests.post(
                            upload_url,
                            headers=upload_headers,
                            files=files_payload,
                            timeout=30
                        )
                        if upload_resp.status_code in (200, 201):
                            file_obj = upload_resp.json()
                            # Keep the name people see (e.g. "Datasheet.pdf"); without it Baserow
                            # shows the new storage name of the uploaded copy.
                            uploaded_files.append({
                                "name": file_obj.get("name"),
                                "visible_name": f_item.get("visible_name") or file_obj.get("original_name") or upload_name,
                            })
                        else:
                            logger.warning(f"Upload failed for {upload_name} in table '{tname}': {upload_resp.status_code} {upload_resp.text}")
                    except Exception as e:
                        logger.warning(f"Exception during upload of {upload_name} in table '{tname}': {e}")

                if uploaded_files:
                    patch_url = f"{api_url}/api/database/rows/table/{live_table_id}/{new_row_id}/?user_field_names=true"
                    try:
                        patch_resp = requests.patch(
                            patch_url,
                            headers=headers,
                            json={col: uploaded_files},
                            timeout=15
                        )
                        if patch_resp.status_code in (200, 201):
                            attachments_restored += len(uploaded_files)
                            attachments_by_table[tname] = attachments_by_table.get(tname, 0) + len(uploaded_files)
                        else:
                            logger.warning(f"Failed to PATCH row {new_row_id} with restored attachments in table '{tname}': {patch_resp.status_code} {patch_resp.text}")
                    except Exception as e:
                        logger.warning(f"Exception during PATCH of row {new_row_id} with restored attachments in table '{tname}': {e}")

        logger.info(f"Restore of backup {backup_id} completed successfully. Counts: {restored_counts}, attachments_restored: {attachments_restored}")
        return {
            "success": True,
            "restored_backup_id": backup_id,
            "safety_backup": safety_manifest,
            "restored_counts": restored_counts,
            "attachments_restored": attachments_restored,
            "attachments_by_table": attachments_by_table,
            "audit_log_entries_in_backup": archived_audit_entries,
            "unresolved_links": unresolved_links,
            "skipped_tables": skipped_tables
        }


def materialize_full_archive(backup_id: str, dest_path: str = None) -> str:
    """
    Assembles a self-contained ZIP (tables + real attachment bodies read from blob store).
    For legacy archives, returns as-is or copies to dest_path.
    For incremental-v1 archives, populates attachments/<safe_key> with real bytes.
    Returns path to materialized ZIP.
    """
    backups_path = get_backups_dir()
    src_zip_path = backup_zip_path(backup_id)
    clean_id = os.path.basename(src_zip_path)[:-4]

    if not os.path.exists(src_zip_path):
        raise FileNotFoundError(f"Backup archive {clean_id}.zip not found.")

    with zipfile.ZipFile(src_zip_path, "r") as src_zf:
        namelist = src_zf.namelist()
        manifest_data = {}
        if "manifest.json" in namelist:
            try:
                manifest_data = json.loads(src_zf.read("manifest.json").decode("utf-8"))
            except Exception:
                pass

        is_incremental = (manifest_data.get("storage_format") == "incremental-v1") or ("attachments/index.json" in namelist)

        if not is_incremental:
            # Legacy full ZIP
            if dest_path is None or os.path.abspath(dest_path) == os.path.abspath(src_zip_path):
                return src_zip_path
            os.makedirs(os.path.dirname(os.path.abspath(dest_path)), exist_ok=True)
            shutil.copyfile(src_zip_path, dest_path)
            return dest_path

        # Incremental archive: assemble self-contained ZIP at dest_path
        if dest_path is None:
            fd, dest_path = tempfile.mkstemp(prefix=f"{clean_id}_materialized_", suffix=".zip")
            os.close(fd)
        else:
            os.makedirs(os.path.dirname(os.path.abspath(dest_path)), exist_ok=True)

        attachments_index = []
        if "attachments/index.json" in namelist:
            try:
                attachments_index = json.loads(src_zf.read("attachments/index.json").decode("utf-8"))
            except Exception as e:
                logger.warning(f"Failed to read attachments/index.json from {src_zip_path}: {e}")

        with zipfile.ZipFile(dest_path, "w", zipfile.ZIP_DEFLATED) as out_zf:
            # Copy all entries from src_zf except attachments/index.json and manifest.json
            for item in src_zf.infolist():
                if item.filename in ("attachments/index.json", "manifest.json"):
                    continue
                out_zf.writestr(item.filename, src_zf.read(item.filename))

            # Materialize attachment bodies from blob store
            for att in attachments_index:
                safe_key = att.get("safe_key")
                att_hash = att.get("hash")
                if not safe_key or not att_hash:
                    continue
                blob_file = get_blob_path(att_hash, backups_path)
                if os.path.exists(blob_file):
                    with open(blob_file, "rb") as bf:
                        blob_bytes = bf.read()
                    out_zf.writestr(f"attachments/{safe_key}", blob_bytes)
                else:
                    logger.warning(f"Blob file missing for {safe_key} (hash {att_hash}) at {blob_file}")

            # Write manifest into materialized ZIP
            mat_manifest = dict(manifest_data)
            mat_manifest["storage_format"] = "full"
            if "metrics" in mat_manifest and isinstance(mat_manifest["metrics"], dict):
                mat_manifest["metrics"] = dict(mat_manifest["metrics"])
                mat_manifest["metrics"]["storage_format"] = "full"
            out_zf.writestr("manifest.json", json.dumps(mat_manifest, indent=2, ensure_ascii=False).encode("utf-8"))

    return dest_path


# Background automated backup scheduler
class BackupSchedulerDaemon:
    def __init__(self, check_interval_seconds: int = 3600):
        self.check_interval = check_interval_seconds
        self._thread = None
        self._stop_event = threading.Event()
        self._last_backup_date = None
        self._last_attempt = None
        self.retry_interval = 3600  # an incomplete daily backup is retried at most once an hour

    def start(self):
        if self._thread is None or not self._thread.is_alive():
            self._stop_event.clear()
            self._thread = threading.Thread(target=self._run_loop, daemon=True, name="BackupScheduler")
            self._thread.start()
            logger.info("BackupSchedulerDaemon background thread started.")

    def stop(self):
        self._stop_event.set()
        if self._thread:
            self._thread.join(timeout=3)
            logger.info("BackupSchedulerDaemon background thread stopped.")

    def run_once(self, now_local: datetime.datetime = None) -> bool:
        """One scheduler check. Returns True if it took a backup."""
        config = load_backup_config()
        if not config.get("auto_backup_enabled", True):
            return False
        now_local = now_local or datetime.datetime.now().astimezone()
        today_str = now_local.strftime("%Y-%m-%d")
        start_hour = config.get("daily_backup_start_hour_local", 20)  # 8:00 PM local
        end_hour = config.get("daily_backup_end_hour_local", 24)      # 12:00 AM local

        in_window = (start_hour <= now_local.hour < end_hour) if end_hour < 24 else (now_local.hour >= start_hour)
        if not in_window:
            return False
        if self._last_attempt is not None and time.monotonic() - self._last_attempt < self.retry_interval:
            return False

        # Only a complete scheduled backup counts: a manual or safety backup taken in the
        # morning does not cover the day's later changes, and an incomplete one is retried.
        existing_today = any(
            b.get("timestamp", "").startswith(today_str)
            and b.get("backup_type") == "daily"
            and b.get("complete", True)
            for b in list_backups()
        )
        if existing_today:
            return False

        self._last_attempt = time.monotonic()
        logger.info(f"Triggering automated end-of-workday backup for {today_str} (local time: {now_local.strftime('%H:%M:%S')})...")
        create_backup(backup_type="daily", custom_note="Automated scheduled daily backup (end of workday)")
        self._last_backup_date = today_str
        apply_retention_policy()
        return True

    def _run_loop(self):
        # Initial wait of 10s after startup
        time.sleep(10)
        while not self._stop_event.is_set():
            try:
                self.run_once()
            except Exception as e:
                logger.error(f"Error in BackupScheduler loop: {e}")

            # Sleep in intervals (check every 5 minutes / 300s) to allow quick exit
            sleep_duration = min(self.check_interval, 300)
            for _ in range(sleep_duration // 5):
                if self._stop_event.is_set():
                    break
                time.sleep(5)


# Global scheduler instance
backup_scheduler = BackupSchedulerDaemon()
