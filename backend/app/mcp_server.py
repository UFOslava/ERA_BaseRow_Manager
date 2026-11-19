"""
mcp_server.py
Model Context Protocol (MCP) Server for ERA BaseRow ERP.

Provides tools, resources, and prompt templates for interacting with:
- Item & Catalog Management (Search, inspect, create, update, lifecycle states, categories)
- Multi-tier BOM Hierarchies & Where-Used (Traverse BOM trees, assembly parents)
- Automated BOM Equilibrium & Balance Audit (Math check between BOM quantities & WI step tolling)
- Dynamic Work Instructions & Step Management (Author and inspect steps, photos, tolling)
- Quality & Problem Rule Diagnostics (Missing datasheets, missing images, broken refs)
- Inventory Stock & Requirements Analysis (Flat/nested parts requirement calculations)
"""

import os
import re
import json
import inspect
import logging
import asyncio
import threading
import functools
from datetime import date, datetime
from typing import Optional, Dict, Any, List, Union, Set
from collections import defaultdict
from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse
from app.baserow_client import (
    BaserowClient,
    row_cache_scope,
    build_children_map,
    edge_quantity,
    link_id,
    link_ids,
    evaluate_condition,
    parse_toll_map,
    serialize_toll_map,
    _extract_lifecycle_state,
    _lifecycle_state_rank
)
from app import backup_manager
from app import mcp_write_guard
from app.mcp_write_guard import GuardedClient, write_tool
from app.qi_rules import (
    DISPOSITION_OPTIONS,
    LEGACY_STATE_ALIASES,
    STATE_DEVELOPMENT,
    STATE_RELEASED,
    STATE_SUPERSEDED,
    canonical_disposition,
    canonical_state,
    is_valid_pn,
    released_date_error,
    software_version_error,
    state_requires_disposition,
)
from app import auth

# The shared MCP token from before per-agent tokens. It still works, recorded as "agent:legacy",
# until every agent has its own token. Set by create_mcp_app(); defaults to MCP_AUTH_TOKEN.
_legacy_mcp_token: Optional[str] = None


def _legacy_token() -> str:
    return (_legacy_mcp_token if _legacy_mcp_token is not None else os.getenv("MCP_AUTH_TOKEN", "")).strip()


def _mcp_auth_required(static_token: str) -> bool:
    """A credential is required once either the shared token or any agent token exists."""
    if static_token:
        return True
    try:
        return auth.get_store().has_active_agent_tokens()
    except Exception:
        logger.exception("Agent token store unavailable; requiring MCP authentication")
        return True


def _bearer(headers) -> Optional[str]:
    if not headers:
        return None
    value = headers.get("authorization") or headers.get("Authorization") or ""
    return value.split(" ", 1)[1].strip() if value.startswith("Bearer ") else None


def principal_for_tool_call(context) -> "auth.Principal":
    """Who is calling a tool: the agent behind the request's token, 'local' on stdio, else anonymous."""
    try:
        headers = context.headers if context is not None else None
    except Exception:
        headers = None
    if headers is None:
        return auth.Principal(label="local", role="admin", kind="local")
    principal = auth.resolve_mcp_token(_bearer(headers), _legacy_token())
    if principal is not None:
        return principal
    if not _mcp_auth_required(_legacy_token()):
        return auth.ANONYMOUS
    return auth.Principal(label="unauthenticated", role="", kind="anonymous")

logger = logging.getLogger(__name__)

class MCPAuthMiddleware(BaseHTTPMiddleware):
    """
    Authentication middleware for ERA MCP Server.
    Enforces Bearer token, X-API-Key, or URL query token authentication when MCP_AUTH_TOKEN is configured.
    """
    def __init__(self, app, token: Optional[str] = None, resource_metadata_url: Optional[str] = None):
        super().__init__(app)
        self.token = token.strip() if token else ""
        self.resource_metadata_url = resource_metadata_url

    async def dispatch(self, request, call_next):
        # 1. Exempt public paths
        if request.url.path.startswith("/.well-known/") or request.url.path in ("/health", "/"):
            return await call_next(request)

        # We will extract any credential (X-API-Key, ?token, or Bearer)
        provided_token = None

        auth_header = request.headers.get("Authorization")
        if auth_header and auth_header.startswith("Bearer "):
            provided_token = auth_header.split(" ", 1)[1].strip()
        
        if not provided_token:
            api_key = request.headers.get("X-API-Key")
            if api_key:
                provided_token = api_key.strip()
                
        if not provided_token:
            query_token = request.query_params.get("token") or request.query_params.get("api_key")
            if query_token:
                provided_token = query_token.strip()

        auth_required = _mcp_auth_required(self.token)

        # If a credential is required but none was provided, reject immediately.
        if auth_required and not provided_token:
            challenge = f'Bearer resource_metadata="{self.resource_metadata_url}"' if self.resource_metadata_url else 'Bearer'
            from starlette.responses import JSONResponse
            return JSONResponse(
                {"error": "Unauthorized: Invalid or missing MCP authentication token"},
                status_code=401,
                headers={"WWW-Authenticate": challenge}
            )

        # Reject a credential that is neither an active agent token nor the shared legacy token.
        if (auth_required and not self.resource_metadata_url
                and auth.resolve_mcp_token(provided_token, self.token) is None):
            from starlette.responses import JSONResponse
            return JSONResponse(
                {"error": "Unauthorized: Invalid or missing MCP authentication token"},
                status_code=401,
                headers={"WWW-Authenticate": "Bearer"}
            )
                
        if provided_token and not auth_header:
            headers = dict(request.scope["headers"])
            headers[b"authorization"] = f"Bearer {provided_token}".encode()
            request.scope["headers"] = [(k, v) for k, v in headers.items()]
            
        response = await call_next(request)
        
        # If response is 401, ensure we have the correct WWW-Authenticate header
        if response.status_code == 401:
            if self.resource_metadata_url:
                challenge = f'Bearer resource_metadata="{self.resource_metadata_url}"'
                # If there's already a WWW-Authenticate header, we don't strictly need to overwrite it unless it's missing the resource_metadata
                if "WWW-Authenticate" not in response.headers or "resource_metadata" not in response.headers["WWW-Authenticate"]:
                    response.headers["WWW-Authenticate"] = challenge
            elif "WWW-Authenticate" not in response.headers:
                response.headers["WWW-Authenticate"] = 'Bearer'
                
        return response


_TOKEN_QUERY_RE = re.compile(r"((?:^|[?&])(?:token|api_key)=)[^&\s\"']+", re.IGNORECASE)


def _redact_tokens(text: str) -> str:
    """Replace ?token= / ?api_key= values in a URL or log line with REDACTED."""
    return _TOKEN_QUERY_RE.sub(lambda m: m.group(1) + "REDACTED", text)


class RedactTokenFilter(logging.Filter):
    """Keeps URL-borne MCP credentials (?token=, ?api_key=) out of the access log."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = _redact_tokens(record.msg)
        if isinstance(record.args, tuple):
            record.args = tuple(_redact_tokens(a) if isinstance(a, str) else a for a in record.args)
        return True


def _install_token_redaction() -> None:
    access_logger = logging.getLogger("uvicorn.access")
    if not any(isinstance(f, RedactTokenFilter) for f in access_logger.filters):
        access_logger.addFilter(RedactTokenFilter())


def _log_auth_state(token: str) -> None:
    if token and token.strip():
        logger.info("MCP server authentication ENABLED (MCP_AUTH_TOKEN configured).")
    else:
        logger.warning(
            "MCP server authentication is DISABLED: MCP_AUTH_TOKEN is not set, so anyone who can "
            "reach this port can read and write the ERA database. Set MCP_AUTH_TOKEN to require a token."
        )


def _extract_revision(item: Dict[str, Any]) -> str:
    """Extract revision string from an item dict, falling back to parsing Full PN."""
    if not isinstance(item, dict):
        return ""
    rev = item.get("Revision")
    if rev is not None:
        rev_str = str(rev).strip()
        if rev_str:
            return rev_str.upper()
    full_pn = str(item.get("Full PN") or item.get("full_pn") or "").strip()
    if " rev." in full_pn.lower():
        parts = full_pn.lower().split(" rev.")
        if len(parts) > 1 and parts[-1].strip():
            return parts[-1].strip().upper()
    return ""


@functools.total_ordering
class _ItemResolutionKey:
    """Sort key for bare-Part-Number candidate resolution:
    Primary: lifecycle state rank ascending (lower rank = more current state).
    Secondary: revision ordinal descending (higher (len(rev), rev) = newer revision).
    """
    def __init__(self, item: Dict[str, Any]):
        self.state_rank = _lifecycle_state_rank(_extract_lifecycle_state(item))
        rev = _extract_revision(item)
        self.rev_key = (len(rev), rev)

    def __eq__(self, other: Any) -> bool:
        if not isinstance(other, _ItemResolutionKey):
            return NotImplemented
        return self.state_rank == other.state_rank and self.rev_key == other.rev_key

    def __lt__(self, other: Any) -> bool:
        if not isinstance(other, _ItemResolutionKey):
            return NotImplemented
        if self.state_rank != other.state_rank:
            return self.state_rank < other.state_rank
        # Higher revision ordinal wins, so it compares as "less than" in min()
        return self.rev_key > other.rev_key


def _find_item_by_pn_or_id(client: BaserowClient, identifier: str) -> Optional[Dict[str, Any]]:
    """
    Helper to locate an item row by numeric ID, exact Full PN, or Part Number.
    Exact Full PN or numeric ID is unambiguous. When a bare Part Number matches multiple
    revisions, the most current revision by lifecycle state (breaking ties by highest
    revision letter) is selected, and '_ambiguous_matches' along with '_ambiguous_selection'
    annotations are added to the result.
    """
    if not identifier:
        return None
    
    clean_id = str(identifier).strip()
    
    # Try by numeric ID first if numeric
    if clean_id.isdigit():
        try:
            item = client.get_item(int(clean_id))
            if item and not item.get("error"):
                return item
        except Exception as e:
            logger.warning(f"Row lookup of item {clean_id} failed, searching by Part Number instead: {e}")
            
    # Search all items by Full PN (exact match wins), Part Number, or Name
    try:
        items = None
        if hasattr(client, "get_items"):
            res = client.get_items()
            if isinstance(res, list):
                items = res
        if items is None and hasattr(client, "_get_all_rows") and hasattr(client, "table_bom"):
            res = client._get_all_rows(client.table_bom)
            if isinstance(res, list):
                items = res
        if not items:
            items = []
        clean_lower = clean_id.lower()

        # 1. Exact Full PN match must win over any bare-Part-Number match
        full_pn_matches = []
        for it in items:
            full_pn = str(it.get("Full PN", "")).strip().lower()
            if clean_lower == full_pn:
                full_pn_matches.append(it)
        if full_pn_matches:
            if len(full_pn_matches) == 1:
                return full_pn_matches[0]
            return min(full_pn_matches, key=lambda it: _lifecycle_state_rank(_extract_lifecycle_state(it)))

        # 2. Exact bare Part Number match
        pn_matches = []
        for it in items:
            pn = str(it.get("Part Number", "")).strip().lower()
            if clean_lower == pn:
                pn_matches.append(it)
        if pn_matches:
            if len(pn_matches) == 1:
                return pn_matches[0]
            best_item = dict(min(pn_matches, key=_ItemResolutionKey))
            min_state_rank = _lifecycle_state_rank(_extract_lifecycle_state(best_item))
            tied_state_matches = [
                m for m in pn_matches
                if _lifecycle_state_rank(_extract_lifecycle_state(m)) == min_state_rank
            ]
            tie_break = "revision" if len(tied_state_matches) > 1 else "lifecycle_state"
            ambiguous_pns = [m.get("Full PN") or f"{m.get('Part Number')} (id {m.get('id')})" for m in pn_matches]
            chosen_pn = best_item.get("Full PN") or f"{best_item.get('Part Number')} (id {best_item.get('id')})"
            best_item["_ambiguous_matches"] = ambiguous_pns
            best_item["_ambiguous_selection"] = {
                "full_pn": chosen_pn,
                "tie_break": tie_break
            }
            logger.info(
                f"Part Number '{clean_id}' matched multiple revisions: {ambiguous_pns}. "
                f"Selected '{chosen_pn}' (state: '{_extract_lifecycle_state(best_item)}', tie_break: '{tie_break}')."
            )
            return best_item

        # 3. No fuzzy fallback. An identifier must match a numeric ID, an exact Full PN,
        #    or an exact bare Part Number. A substring/name fallback would silently
        #    resolve a truncated or misspelled identifier to an unrelated item -- e.g.
        #    '55-0002' matching '55-00020' -- which is dangerous because this resolver
        #    also backs the write path (create_or_update_wi_step, update_item,
        #    deactivate/state changes). Callers that want name/category search must use
        #    search_items instead.
        logger.info(
            f"Item identifier '{clean_id}' matched no exact Part Number, Full PN, or row ID."
        )
    except Exception as e:
        logger.error(f"Error finding item '{identifier}': {e}")

    return None


def _extract_name_desc(item: Dict[str, Any]) -> tuple[Optional[str], Optional[str]]:
    """An item's single text field, 'Item description', serves as both its name and description."""
    text = item.get("Item description")
    return text, text


def _get_tree_enrichment_context(client: Any) -> tuple[Dict[int, Dict[str, Any]], Set[int]]:
    """
    Load BOM items map and the set of item IDs that have instruction sets.
    Reuses the exact logic from wi_export.py (table_bom + table_instructions).
    """
    bom_map: Dict[int, Dict[str, Any]] = {}
    items_with_instructions: Set[int] = set()

    # 1. Load BOM rows
    if hasattr(client, "table_bom") and hasattr(client, "_get_all_rows"):
        try:
            bom_rows = client._get_all_rows(client.table_bom)
            if isinstance(bom_rows, list):
                for r in bom_rows:
                    if isinstance(r, dict) and "id" in r:
                        bom_map[r["id"]] = r
        except Exception as e:
            logger.debug(f"Could not load table_bom rows: {e}")

    if not bom_map and hasattr(client, "get_items"):
        try:
            items = client.get_items()
            if isinstance(items, list):
                for r in items:
                    if isinstance(r, dict) and "id" in r:
                        bom_map[r["id"]] = r
        except Exception as e:
            logger.debug(f"Could not load items via get_items: {e}")

    # 2. Load Instruction rows
    if hasattr(client, "table_instructions") and hasattr(client, "_get_all_rows"):
        try:
            instruction_rows = client._get_all_rows(client.table_instructions)
            if isinstance(instruction_rows, list):
                for row in instruction_rows:
                    p_link = row.get("Parent Item")
                    if p_link:
                        if isinstance(p_link, list) and len(p_link) > 0:
                            first = p_link[0]
                            pid = first.get("id") if isinstance(first, dict) else first
                        elif isinstance(p_link, dict):
                            pid = p_link.get("id")
                        else:
                            pid = p_link
                        if pid is not None:
                            try:
                                items_with_instructions.add(int(pid))
                            except (ValueError, TypeError):
                                pass
        except Exception as e:
            logger.debug(f"Could not load instruction rows: {e}")

    return bom_map, items_with_instructions


def _check_is_blackbox(node: Dict[str, Any], bom_map: Dict[int, Dict[str, Any]]) -> bool:
    """Determine whether a node represents a blackbox item."""
    for key in ("blackbox", "Blackbox"):
        if key in node:
            val = node[key]
            return bool(val) if isinstance(val, bool) else str(val).strip().lower() in ("true", "1", "yes")

    node_id = node.get("id")
    if node_id is not None and node_id in bom_map:
        val = bom_map[node_id].get("Blackbox", False)
        return bool(val) if isinstance(val, bool) else str(val).strip().lower() in ("true", "1", "yes")

    return False


def _check_is_purchase_kit(node: Dict[str, Any], bom_map: Dict[int, Dict[str, Any]]) -> bool:
    """Determine whether a node represents a purchase kit item."""
    for key in ("purchase_kit", "Purchase Kit"):
        if key in node:
            val = node[key]
            return bool(val) if isinstance(val, bool) else str(val).strip().lower() in ("true", "1", "yes")

    node_id = node.get("id")
    if node_id is not None and node_id in bom_map:
        val = bom_map[node_id].get("Purchase Kit", bom_map[node_id].get("purchase_kit", False))
        return bool(val) if isinstance(val, bool) else str(val).strip().lower() in ("true", "1", "yes")

    return False


def _check_has_instructions(
    client: Any,
    item_id: Optional[int],
    items_with_instructions: Set[int],
    cache: Dict[int, bool]
) -> bool:
    """Determine whether an item has work instructions."""
    if item_id is None:
        return False
    if item_id in items_with_instructions:
        return True
    if item_id in cache:
        return cache[item_id]

    if not items_with_instructions and hasattr(client, "get_instruction_sets_for_item"):
        try:
            sets = client.get_instruction_sets_for_item(item_id)
            has_inst = bool(sets) and len(sets) > 0
            cache[item_id] = has_inst
            return has_inst
        except Exception as e:
            logger.warning(f"Could not check instruction sets of item {item_id}: {e}")

    return False


def _extract_relation_id(link_val: Any) -> Optional[int]:
    """Safely extracts a row ID from a Baserow link-to-table field value."""
    return link_id(link_val)


def _resolve_manufacturer(client: Any, mfg_input: Union[str, int]) -> Optional[List[int]]:
    """
    Resolve manufacturer name or ID to a link_row ID list.
    Returns [id] if found, None if unresolved.
    """
    if not mfg_input:
        return None
    mfgs = client.get_manufacturers() if hasattr(client, "get_manufacturers") else []
    str_val = str(mfg_input).strip()
    try:
        int_id = int(str_val)
        for m in mfgs:
            if m.get("id") == int_id:
                return [int_id]
    except ValueError:
        pass

    lower_val = str_val.lower()
    for m in mfgs:
        m_name = str(m.get("Name", "")).strip()
        if m_name.lower() == lower_val:
            return [m["id"]]
    return None


def _directory_rows(client: Any, getter_name: str) -> List[Dict[str, Any]]:
    """Fetch directory rows through a client getter, tolerating missing getters."""
    getter = getattr(client, getter_name, None)
    if not callable(getter):
        return []
    rows = getter()
    return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []


def _match_directory_row(
    rows: List[Dict[str, Any]], ref: Any, label_field: str,
    alt_label_field: Optional[str] = None
) -> Optional[Dict[str, Any]]:
    """
    Match a directory row by numeric row ID (authoritative) or exact case-insensitive label.
    Returns the row dict, or None when nothing matches.
    """
    if ref is None:
        return None
    str_val = str(ref).strip()
    if not str_val:
        return None
    try:
        int_id = int(str_val)
    except (ValueError, TypeError):
        int_id = None
    if int_id is not None:
        for r in rows:
            if r.get("id") == int_id:
                return r
    lower_val = str_val.lower()
    for field in (label_field, alt_label_field):
        if not field:
            continue
        for r in rows:
            if str(r.get(field, "") or "").strip().lower() == lower_val:
                return r
    return None


def _find_manufacturer_row(client: Any, ref: Any) -> Optional[Dict[str, Any]]:
    """Resolve a manufacturer name or row ID to its row dict."""
    return _match_directory_row(_directory_rows(client, "get_manufacturers"), ref, "Name")


def _find_supplier_row(client: Any, ref: Any) -> Optional[Dict[str, Any]]:
    """Resolve a supplier Company Name (or legacy 'Name') or row ID to its row dict."""
    return _match_directory_row(
        _directory_rows(client, "get_suppliers"), ref, "Company Name", alt_label_field="Name"
    )


def _find_contact_row(client: Any, ref: Any) -> Optional[Dict[str, Any]]:
    """Resolve a contact Name or row ID to its row dict."""
    return _match_directory_row(_directory_rows(client, "get_contacts"), ref, "Name")


def _resolve_supplier(client: Any, sup_input: Union[str, int]) -> Optional[List[int]]:
    """
    Resolve supplier name or ID to a link_row ID list.
    Returns [id] if found, None if unresolved.
    """
    row = _find_supplier_row(client, sup_input)
    return [row["id"]] if row and row.get("id") is not None else None


def _resolve_contact(client: Any, contact_input: Union[str, int]) -> Optional[List[int]]:
    """
    Resolve contact name or ID to a link_row ID list.
    Returns [id] if found, None if unresolved.
    """
    row = _find_contact_row(client, contact_input)
    return [row["id"]] if row and row.get("id") is not None else None


def _resolve_unit(client: Any, reference: Any) -> Optional[Dict[str, Any]]:
    """Resolve a unit by row id, Serial number or Alias (case-insensitive)."""
    if reference is None or str(reference).strip() == "":
        return None
    text = str(reference).strip()
    if text.isdigit() and hasattr(client, "get_unit"):
        try:
            row = client.get_unit(int(text))
            if isinstance(row, dict) and row.get("id"):
                return row
        except Exception:
            pass
    units = client.get_units() if hasattr(client, "get_units") else []
    for row in units:
        if str(row.get("Serial number") or "").strip().lower() == text.lower():
            return row
        if str(row.get("Name") or "").strip().lower() == text.lower():
            return row
        if str(row.get("Alias") or "").strip().lower() == text.lower():
            return row
    return None


def _next_unit_serial(units: List[Dict[str, Any]], unit_type: str, assigned: date) -> str:
    prefix = f"{unit_type}{assigned.strftime('%y%j')}-"
    numbers = []
    for row in units:
        serial = str(row.get("Serial number") or row.get("Name") or "").strip()
        if serial.startswith(prefix):
            suffix = serial[len(prefix):]
            if suffix.isdigit():
                numbers.append(int(suffix))
    nxt = (max(numbers) if numbers else 0) + 1
    if nxt > 9999:
        raise ValueError(f"No serial numbers left for {prefix} today.")
    return f"{prefix}{nxt:04d}"


def _resolve_link_list(
    client: Any,
    values: Any,
    resolver: Any,
) -> tuple[List[int], List[str]]:
    """
    Resolve one or many name/ID references to a de-duplicated link_row ID list.
    Returns (ids, unresolved_references).
    """
    if values is None:
        return [], []
    if isinstance(values, (str, int)) or not isinstance(values, (list, tuple, set)):
        values = [values]
    ids: List[int] = []
    unresolved: List[str] = []
    for v in values:
        if v is None or str(v).strip() == "":
            continue
        resolved = resolver(client, v)
        if not resolved:
            unresolved.append(str(v))
            continue
        for rid in resolved:
            if rid not in ids:
                ids.append(rid)
    return ids, unresolved


def _suppliers_via_manufacturer(client: Any, item: Dict[str, Any]) -> List[Dict[str, Any]]:
    """
    An item's suppliers. Items have no supplier field: they link a manufacturer, and the
    manufacturer's 'Suppliers' link lists who it is bought from (edit with update_manufacturer).
    """
    mfg_ids = set(_linked_ids(item.get("Manufacturer")))
    out: List[Dict[str, Any]] = []
    for m in _directory_rows(client, "get_manufacturers"):
        if m.get("id") not in mfg_ids:
            continue
        for sup in m.get("Suppliers") or []:
            sid = link_id(sup)
            name = sup.get("value") if isinstance(sup, dict) else None
            if sid is not None and all(o["id"] != sid for o in out):
                out.append({"id": sid, "name": name, "manufacturer": m.get("Name")})
    return out


def _item_has_field(client: Any, item: Optional[Dict[str, Any]], field: str) -> bool:
    """
    Whether the items table has a field. Baserow returns every field on a row, so a row's
    keys are the schema. Without a row, sample the first catalog row (unknown -> True).
    """
    if item is not None:
        return field in item
    rows = _directory_rows(client, "get_items")
    return field in rows[0] if rows else True


def _resolve_lifecycle_state(client: Any, lifecycle_state: str) -> tuple[Any, Optional[str]]:
    """Resolve a lifecycle state name to the State link value. Returns (value, error)."""
    state_name = lifecycle_state.strip()
    states_map = getattr(client, "states_map", {}) or {}
    candidates = [state_name]
    if state_name.lower() == "engineering use":
        # Transition only: the live DB still stores the typo 'Engineerig Use' until QI-001 is applied.
        candidates.append("Engineerig Use")
    alias = LEGACY_STATE_ALIASES.get(state_name.lower())
    if alias:
        candidates.append(alias)

    matched_key = None
    state_id = []
    for candidate in candidates:
        key = next((k for k in states_map.keys() if k.lower() == candidate.lower()), None)
        sid = client.get_state_id(candidate) if hasattr(client, "get_state_id") else []
        if sid or key:
            state_id, matched_key = sid, key
            break
    if not state_id and not matched_key:
        allowed = ", ".join(states_map.keys()) or "Development, Released, Superseded, EOL, Obsolete"
        return None, (
            f"Invalid lifecycle_state '{lifecycle_state}'. Must be one of: {allowed}."
        )
    return (state_id if state_id else (matched_key or state_name)), None


def _resolve_uom_link(value: Union[str, int]) -> tuple[Optional[List[int]], Optional[str]]:
    """Resolve a UoM name, symbol or ID to a link_row list. "" clears. Returns (value, error)."""
    if str(value).strip() == "":
        return [], None
    info = BaserowClient.uom_info_offline(value)
    if info.get("id") is None:
        return None, f"Invalid or unknown unit of measure '{value}'."
    return [info["id"]], None


def _build_item_payload(client: Any, item: Optional[Dict[str, Any]], **fields: Any) -> tuple[Dict[str, Any], Optional[str]]:
    """
    Translate item tool arguments (None = not provided) into a Baserow items-table payload.
    Shared by create_item, update_item and create_item_revision(overrides=...).
    Returns (payload, error).
    """
    payload: Dict[str, Any] = {}
    name = fields.get("name")
    description = fields.get("description")
    if name is not None and description is not None and str(name).strip() != str(description).strip():
        return {}, (
            "'name' and 'description' both write the single 'Item description' field, so passing "
            "both with different values would silently drop one. Pass only 'description' "
            "('name' is a deprecated alias)."
        )
    text = description if description is not None else name
    if text is not None:
        if not str(text).strip():
            return {}, "'Item description' must not be empty."
        payload["Item description"] = text

    if fields.get("lifecycle_state") is not None:
        state_val, err = _resolve_lifecycle_state(client, fields["lifecycle_state"])
        if err:
            return {}, err
        payload["State"] = state_val
    if fields.get("price_per_unit") is not None:
        payload["Price per unit"] = float(fields["price_per_unit"])
    if fields.get("external_pn") is not None:
        payload["External Part Number"] = fields["external_pn"]
    if fields.get("manufacturer") is not None:
        if fields["manufacturer"] == "":
            payload["Manufacturer"] = []
        else:
            resolved_mfg = _resolve_manufacturer(client, fields["manufacturer"])
            if not resolved_mfg:
                return {}, f"Could not resolve manufacturer '{fields['manufacturer']}'. 'Manufacturer' is a link_row field requiring a valid manufacturer name or ID."
            payload["Manufacturer"] = resolved_mfg
    if fields.get("blackbox") is not None:
        payload["Blackbox"] = bool(fields["blackbox"])
    if fields.get("purchase_kit") is not None:
        payload["Purchase Kit"] = bool(fields["purchase_kit"])
    if fields.get("notes") is not None:
        payload["Notes"] = fields["notes"]
    if fields.get("source_url") is not None:
        payload["Source URL"] = str(fields["source_url"]).strip()
    if fields.get("lot_size") is not None:
        payload["Lot Size"] = float(fields["lot_size"])

    if fields.get("sourced_by") is not None:
        wanted = str(fields["sourced_by"]).strip()
        options = client.get_select_options(client.table_bom, "Sourced By") if hasattr(client, "get_select_options") else []
        options = options if isinstance(options, list) else []
        match = next((o for o in options if str(o.get("value", "")).strip().lower() == wanted.lower()), None)
        if match is None:
            return {}, f"Invalid sourced_by '{wanted}'. Must be one of: {[o.get('value') for o in options]}."
        payload["Sourced By"] = match["id"]

    for arg, field in (("purchase_uom", "Purchase UoM"), ("consumption_uom", "Consumption UoM")):
        if fields.get(arg) is not None:
            uom_val, err = _resolve_uom_link(fields[arg])
            if err:
                return {}, err
            payload[field] = uom_val

    if fields.get("nre_cost") is not None:
        if not _item_has_field(client, item, "NRE Cost"):
            return {}, "The items table has no 'NRE Cost' field. Add a number field named 'NRE Cost' to the BOM table in Baserow first."
        payload["NRE Cost"] = float(fields["nre_cost"])

    # QI-001 traceability flags.
    for arg, field in (
        ("serialized", "Serialized"),
        ("lot_controlled", "Lot-controlled"),
        ("critical_component", "Critical component"),
    ):
        if fields.get(arg) is not None:
            payload[field] = bool(fields[arg])
    if fields.get("critical_component_list_item_no") is not None:
        payload["Critical component list item no."] = str(
            fields["critical_component_list_item_no"]
        ).strip()

    # QI-001 D-09: disposition belongs only to Superseded/EOL rows and is required there.
    requested_state = fields.get("lifecycle_state")
    effective_state = (
        canonical_state(requested_state) if requested_state is not None
        else (canonical_state(_extract_lifecycle_state(item)) if item else STATE_DEVELOPMENT)
    )
    disposition = fields.get("disposition")
    existing_disposition = (item or {}).get("Disposition")
    if disposition is not None:
        if str(disposition).strip() == "":
            payload["Disposition"] = None
        else:
            canonical = canonical_disposition(disposition)
            if canonical is None:
                return {}, (
                    f"Invalid disposition '{disposition}'. Must be one of: "
                    f"{', '.join(DISPOSITION_OPTIONS)}."
                )
            plain = canonical_disposition(disposition)
            resolver = getattr(client, "resolve_disposition", None)
            payload["Disposition"] = resolver(plain) if callable(resolver) else plain
    if state_requires_disposition(effective_state):
        supplied = str(disposition).strip() if disposition is not None else ""
        if not supplied and not existing_disposition:
            return {}, (
                f"disposition is required when the lifecycle state is '{effective_state}'. "
                f"Use one of: {', '.join(DISPOSITION_OPTIONS)}."
            )
    elif disposition not in (None, ""):
        return {}, (
            f"disposition is only allowed when the lifecycle state is 'Superseded' or 'EOL' "
            f"(this item is '{effective_state}')."
        )
    elif item is not None and requested_state is not None and existing_disposition:
        # Leaving Superseded/EOL clears a stale disposition.
        payload["Disposition"] = None

    # QI-001 revision record: release fields exist only on a Released revision.
    released_by = fields.get("released_by")
    released_date = fields.get("released_date")
    if released_by is not None:
        if not str(released_by).strip():
            return {}, "'released_by' must not be empty (omit it to leave the field unchanged)."
        payload["Released by"] = str(released_by).strip()
    if released_date is not None:
        date_err = released_date_error(released_date)
        if date_err:
            return {}, date_err
        payload["Released date"] = str(released_date).strip()
    if effective_state != STATE_RELEASED and (released_by not in (None, "") or released_date not in (None, "")):
        return {}, (
            "'released_by' and 'released_date' are only valid when the lifecycle state is 'Released'."
        )
    if effective_state == STATE_RELEASED and requested_state is not None:
        final_by = released_by if released_by is not None else (item or {}).get("Released by")
        final_date = released_date if released_date is not None else (item or {}).get("Released date")
        if not str(final_by or "").strip() or not str(final_date or "").strip():
            return {}, (
                "A revision can become 'Released' only with both 'released_by' and "
                "'released_date' set (in this call or already on the row)."
            )

    # QI-001 software version is a property of category 60 only.
    software_version = fields.get("software_version")
    if software_version is not None:
        pn = str(fields.get("part_number") or (item or {}).get("Part Number") or "").strip()
        if not pn.startswith("60-"):
            return {}, (
                "'software_version' is only valid for category 60 (Software) items; "
                f"this item's Part Number is {pn or 'unknown'}."
            )
        sw_err = software_version_error(software_version)
        if sw_err:
            return {}, sw_err
        payload["Software version"] = str(software_version).strip()

    change_reference = fields.get("change_reference")
    if change_reference is not None:
        payload["Change reference"] = str(change_reference).strip()

    return payload, None


# create_item_revision(copy_fields=...): field key -> (items-table field, value that clears it).
# add_revision copies every key except images/datasheets; listing copy_fields keeps only those named.
_REVISION_COPY_FIELDS: Dict[str, tuple] = {
    "notes": ("Notes", ""),
    "source_url": ("Source URL", ""),
    "external_pn": ("External Part Number", ""),
    "manufacturer": ("Manufacturer", []),
    "price": ("Price per unit", None),
    "lot_size": ("Lot Size", None),
    "sourced_by": ("Sourced By", None),
    "purchase_uom": ("Purchase UoM", []),
    "consumption_uom": ("Consumption UoM", []),
    "images": ("Image", None),
    "datasheets": ("Datasheet", None),
}
_REVISION_FILE_COPY_KEYS = ("images", "datasheets")

# Keys create_item_revision(overrides=...) accepts; they mirror update_item's arguments.
_ITEM_OVERRIDE_KEYS = (
    "description", "name", "lifecycle_state", "price_per_unit", "external_pn", "manufacturer",
    "blackbox", "notes", "source_url", "sourced_by", "lot_size", "purchase_uom",
    "consumption_uom", "purchase_kit", "nre_cost", "disposition",
    "change_reference", "released_by", "released_date", "software_version",
    "serialized", "lot_controlled", "critical_component", "critical_component_list_item_no",
)

_WI_LINK_FIELDS = ("Child Item", "Action Receiving Item", "Tool")


def _swap_link(link_val: Any, old_id: int, new_id: Any) -> Optional[List[Any]]:
    """Return the link list with old_id replaced by new_id, or None when old_id is absent."""
    ids = _linked_ids(link_val)
    if old_id not in ids:
        return None
    out: List[Any] = []
    for rid in ids:
        rid = new_id if rid == old_id else rid
        if rid not in out:
            out.append(rid)
    return out


def _plan_wi_repoint(client: Any, old_id: int, new_id: Any) -> List[Dict[str, Any]]:
    """
    Every WI step (outside the old revision's own instructions) that references old_id in its
    Toll Map, Tool Map, Child Item, Action Receiving Item or Tool, with the PATCH that moves it
    to new_id. Toll-map edge IDs are kept: re-pointed BOM edges keep their IDs.
    """
    plans: List[Dict[str, Any]] = []
    rows = client._get_all_rows(client.table_instructions) if hasattr(client, "table_instructions") else []
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict) or old_id in _linked_ids(row.get("Parent Item")):
            continue
        patch: Dict[str, Any] = {}
        toll_entries = parse_toll_map(row.get("Toll Map"))
        if any(e.get("item_id") == old_id for e in toll_entries):
            for e in toll_entries:
                if e.get("item_id") == old_id:
                    e["item_id"] = new_id
            patch["Toll Map"] = serialize_toll_map(toll_entries)
        try:
            tool_map = json.loads(row.get("Tool Map") or "[]")
        except (TypeError, ValueError):
            tool_map = []
        if isinstance(tool_map, list) and any(isinstance(t, dict) and t.get("id") == old_id for t in tool_map):
            patch["Tool Map"] = json.dumps([
                {**t, "id": new_id} if isinstance(t, dict) and t.get("id") == old_id else t for t in tool_map
            ])
        for field in _WI_LINK_FIELDS:
            swapped = _swap_link(row.get(field), old_id, new_id)
            if swapped is not None:
                patch[field] = swapped
        if patch:
            parent = row.get("Parent Item") or []
            parent_label = parent[0].get("value") if parent and isinstance(parent[0], dict) else None
            plans.append({
                "step_id": row.get("id"),
                "assembly": parent_label,
                "set_index": row.get("Set Index"),
                "step_order": row.get("Step Order"),
                "fields": sorted(patch.keys()),
                "_patch": patch,
            })
    return plans


# {action}, {a.N} (N-th toll-map entry) and {t.N} (N-th tool) in step descriptions.
_PLACEHOLDER_RE = re.compile(r"\{(?:action|a\.\d+|t\.\d+)\}")


def _placeholder_shift_warnings(description: str, old_ids: List[Any], new_ids: List[Any], kind: str) -> List[str]:
    """Placeholders ({a.N} / {t.N}) whose slot now refers to a different item than before."""
    warnings = []
    for n in sorted({int(m) for m in re.findall(r"\{" + kind + r"\.(\d+)\}", description or "")}):
        before = old_ids[n - 1] if n <= len(old_ids) else None
        after = new_ids[n - 1] if n <= len(new_ids) else None
        if before != after:
            warnings.append(
                f"{{{kind}.{n}}} in the description now refers to item {after} instead of {before}; "
                f"placeholders follow the order of the {'toll map' if kind == 'a' else 'tools'}."
            )
    return warnings


def _drop_unchanged_step_fields(payload: Dict[str, Any], step: Dict[str, Any]) -> Dict[str, Any]:
    """
    Remove fields an update would write with the value the step already has, so a re-save of an
    unchanged step writes nothing and a dry run lists only real changes. `step` is a formatted
    step from get_instruction_set_details.
    """
    def tool_map(raw: Any) -> Any:
        try:
            return json.loads(raw) if raw else []
        except (TypeError, ValueError):
            return raw

    rec = step.get("receiving_item")
    current = {
        "Description": step.get("description", step.get("Description")),
        "Action": step.get("action", step.get("Action")),
        "Toll Map": parse_toll_map(step.get("toll_map") or step.get("Toll Map")),
        "Tool Map": tool_map(step.get("tool_map") or step.get("Tool Map")),
        "Child Item": sorted(step.get("child_item_link_ids") or []) if "child_item_link_ids" in step else None,
        "Action Receiving Item": [rec["id"]] if isinstance(rec, dict) and rec.get("id") is not None else [],
    }
    out: Dict[str, Any] = {}
    for field, value in payload.items():
        # The step was matched by parent, set and order, so these never change on an update.
        if field in ("Parent Item", "Set Index", "Step Order"):
            continue
        if field == "Toll Map":
            if parse_toll_map(value) == current["Toll Map"]:
                continue
        elif field == "Tool Map":
            if tool_map(value) == current["Tool Map"]:
                continue
        elif field == "Child Item":
            if current["Child Item"] is not None and sorted(value) == current["Child Item"]:
                continue
        elif field in current and value == current[field]:
            continue
        out[field] = value
    return out


def _compact_wi_step(step: Dict[str, Any]) -> Dict[str, Any]:
    """
    One WI step without image/thumbnail blocks or duplicated slot lists: order, action,
    description, parts, tools, receiving item, photo names, and a Child Item sync flag.
    """
    parts = []
    for n, slot in enumerate([sl for sl in (step.get("part_slots") or []) if isinstance(sl, dict)], start=1):
        part = {
            "slot": f"a.{n}",
            "item_id": slot.get("id"),
            "edge_id": slot.get("edge_id"),
            "full_pn": slot.get("part_number"),
            "quantity": slot.get("quantity"),
            "toll": slot.get("toll", True),
        }
        if slot.get("length"):
            part["length"] = slot.get("length")
        if slot.get("uom_symbol") and slot.get("uom_symbol") != "pcs":
            part["uom"] = slot.get("uom_symbol")
        parts.append(part)
    tools = [
        {"slot": f"t.{n}", "item_id": t.get("id"), "full_pn": t.get("part_number"), "quantity": t.get("quantity")}
        for n, t in enumerate([t for t in (step.get("tool_slots") or []) if isinstance(t, dict)], start=1)
    ]
    rec = step.get("receiving_item")
    out: Dict[str, Any] = {
        "step_id": step.get("id"),
        "step_order": step.get("step_order"),
        "action": step.get("action"),
        "description": step.get("description"),
        "receiving_item": rec.get("part_number") if isinstance(rec, dict) else None,
        "parts": parts,
        "tools": tools,
        "photos": [f.get("visible_name") or f.get("name") for f in (step.get("photo") or []) if isinstance(f, dict)],
    }
    if _PLACEHOLDER_RE.search(str(step.get("description") or "")):
        from app.wi_export import evaluate_instruction_text
        out["rendered_description"] = evaluate_instruction_text(step)
    if "child_item_link_ids" in step:
        toll_ids = sorted({p["item_id"] for p in parts if p["item_id"] is not None})
        link_ids = sorted(set(step.get("child_item_link_ids") or []))
        out["child_item_in_sync"] = toll_ids == link_ids
        if toll_ids != link_ids:
            out["child_item_link_ids"] = link_ids
    return out


def _compact_balance(comparison: Any) -> List[Dict[str, Any]]:
    return [
        {
            "item_id": c.get("item_id"),
            "full_pn": c.get("part_number"),
            "required": c.get("amount_label") or c.get("required_qty"),
            "instructed": c.get("amount_label_instructed") or c.get("instructed_qty"),
            "status": c.get("discrepancy"),
        }
        for c in (comparison or []) if isinstance(c, dict)
    ]


def _normalize_tool_slots(client: Any, tools: List[Any]) -> tuple[List[Dict[str, Any]], Optional[str]]:
    """Resolve [{"id"|"part_number", "quantity"}] to Tool Map entries. Returns (entries, error)."""
    entries: List[Dict[str, Any]] = []
    for t in tools:
        if isinstance(t, (str, int)):
            t = {"part_number": t}
        if not isinstance(t, dict):
            return [], f"Invalid tool entry {t!r}: expected {{'id' or 'part_number', 'quantity'}}."
        ref = t.get("id", t.get("part_number"))
        tool_item = _find_item_by_pn_or_id(client, str(ref)) if ref is not None else None
        if not tool_item:
            return [], f"Tool '{ref}' not found."
        try:
            qty = float(t.get("quantity", 1))
        except (ValueError, TypeError):
            return [], f"Invalid quantity for tool '{ref}'."
        entries.append({"id": tool_item["id"], "quantity": int(qty) if qty.is_integer() else qty})
    return entries, None


_CATEGORY_IGNORED = (
    "'category' was ignored: Category is a read-only formula derived from the Part Number prefix."
)

# File fields that each table exposes to the file tools.
_ITEM_FILE_FIELDS = ("Datasheet", "Image")
_DOWNLOAD_DEFAULT_MAX_BYTES = 2_000_000
_DOWNLOAD_TEXT_MAX_CHARS = 60_000


def _file_summary(f: Dict[str, Any]) -> Dict[str, Any]:
    """A file-field entry without its thumbnail blocks."""
    return {
        "visible_name": f.get("visible_name"),
        "name": f.get("name"),
        "size": f.get("size"),
        "mime_type": f.get("mime_type"),
        "uploaded_at": f.get("uploaded_at"),
        "url": f.get("url"),
    }


def _is_file_list(value: Any) -> bool:
    return isinstance(value, list) and bool(value) and all(
        isinstance(v, dict) and "name" in v and ("thumbnails" in v or "mime_type" in v) for v in value
    )


def _strip_file_blocks(row: Dict[str, Any]) -> Dict[str, Any]:
    """Replace every file-field value in a row with visible names only (no URLs or thumbnails)."""
    out = {}
    for k, v in row.items():
        out[k] = [f.get("visible_name") or f.get("name") for f in v] if _is_file_list(v) else v
    return out


def _upload_to_file_field(
    client: Any,
    current_files: Any,
    filename: str,
    source_url: Optional[str],
    file_base64: Optional[str],
    replace: bool,
) -> tuple[Optional[List[Dict[str, Any]]], Optional[Dict[str, Any]], Optional[str]]:
    """
    Upload a file (by URL or base64) and build the new file-field value.
    Returns (new_field_value, uploaded_file, error).
    """
    import base64
    has_url = bool(source_url and str(source_url).strip())
    has_b64 = bool(file_base64 and str(file_base64).strip())
    if has_url == has_b64:
        return None, None, "Pass exactly one of 'source_url' or 'file_base64'."
    clean_name = (filename or "").strip()
    if not clean_name and has_url:
        clean_name = str(source_url).split("?")[0].rstrip("/").split("/")[-1]
    if not clean_name:
        return None, None, "'filename' is required with file_base64."

    if has_url:
        uploaded = client.upload_file_via_url(str(source_url).strip())
    else:
        try:
            content = base64.b64decode(str(file_base64), validate=True)
        except Exception:
            return None, None, "'file_base64' is not valid base64."
        import mimetypes
        content_type = mimetypes.guess_type(clean_name)[0] or "application/octet-stream"
        uploaded = client.upload_file(clean_name, content, content_type)
    if not isinstance(uploaded, dict) or not uploaded.get("name"):
        return None, None, f"Baserow upload returned no file name: {uploaded}"

    kept = [] if replace else [
        {"name": f["name"], "visible_name": f.get("visible_name")}
        for f in (current_files or []) if isinstance(f, dict) and f.get("name")
    ]
    kept.append({"name": uploaded["name"], "visible_name": clean_name})
    return kept, uploaded, None


def _linked_ids(link_val: Any) -> List[int]:
    """Extract every row ID from a Baserow link_row value (list of rows, single row, or id)."""
    return link_ids(link_val)


def _build_affected_items(
    items: List[Dict[str, Any]], item_ids: List[int]
) -> List[Dict[str, Any]]:
    """
    Build the affected-BOM-item payload for a directory delete.

    Captured before the delete because a deleted link_row erases the association.
    role is intentionally omitted: manufacturers, suppliers and contacts are not BOM
    graph nodes, so child/parent has no meaning for them.
    """
    by_id = {it.get("id"): it for it in items if isinstance(it, dict)}
    out: List[Dict[str, Any]] = []
    seen: Set[int] = set()
    for raw_id in item_ids:
        try:
            item_id = int(raw_id)
        except (ValueError, TypeError):
            continue
        if item_id in seen:
            continue
        seen.add(item_id)
        item = by_id.get(item_id) or {}
        name, _ = _extract_name_desc(item) if item else (None, None)
        full_pn = item.get("Full PN") or item.get("full_pn")
        if not full_pn:
            pn = item.get("Part Number") or ""
            rev = item.get("Revision") or ""
            full_pn = f"{pn} Rev.{rev}" if pn and rev else pn
        out.append({
            "id": item_id,
            "full_pn": full_pn or "",
            "name": name or ""
        })
    out.sort(key=lambda r: (r["full_pn"], r["id"]))
    return out


def _affected_items_for_manufacturer(client: Any, mfg_row: Dict[str, Any]) -> List[Dict[str, Any]]:
    """BOM items that reference a manufacturer row (its 'BOM' reverse link, unioned with item 'Manufacturer')."""
    mfg_id = mfg_row.get("id")
    item_ids = list(_linked_ids(mfg_row.get("BOM")))
    items = _directory_rows(client, "get_items")
    for it in items:
        if mfg_id is not None and mfg_id in _linked_ids(it.get("Manufacturer")):
            item_ids.append(it.get("id"))
    return _build_affected_items(items, item_ids)


def _affected_items_for_supplier(client: Any, supplier_row: Dict[str, Any]) -> List[Dict[str, Any]]:
    """
    BOM items that reference a supplier row. Items link manufacturers, not suppliers,
    so this follows the manufacturer.Suppliers link (plus an item 'Supplier' field when a
    deployment has one).
    """
    sup_id = supplier_row.get("id")
    item_ids: List[int] = []
    linked_mfg_ids: Set[int] = set()
    if sup_id is not None:
        for m in _directory_rows(client, "get_manufacturers"):
            if sup_id in _linked_ids(m.get("Suppliers")):
                linked_mfg_ids.add(m.get("id"))
    items = _directory_rows(client, "get_items")
    for it in items:
        if linked_mfg_ids.intersection(_linked_ids(it.get("Manufacturer"))):
            item_ids.append(it.get("id"))
        elif sup_id is not None and sup_id in _linked_ids(it.get("Supplier")):
            item_ids.append(it.get("id"))
    return _build_affected_items(items, item_ids)


# Default node budgets for get_bom_tree when the caller passes no max_nodes.
# A single SSE event above ~1 MiB aborts conforming clients, so the tree must be
# bounded; callers can raise max_nodes for a compact payload.
_DEFAULT_MAX_NODES_FULL = 400
_DEFAULT_MAX_NODES_COMPACT = 2000

# Baserow's maximum rows per page. Used as the candidate-pool size when a
# search also applies a category/lifecycle filter that is evaluated locally.
_SEARCH_CANDIDATE_CAP = 200


class _DefaultQuantity(float):
    """Sentinel float subclass to distinguish default quantity 1.0 from an explicitly provided quantity."""
    pass


_DEFAULT_QUANTITY = _DefaultQuantity(1.0)


class NodeCounter:
    """Tracks node count and truncation state during BOM tree projection."""
    def __init__(self, max_nodes: int):
        self.max_nodes = max_nodes
        self.count = 0
        self.truncated = False

    def can_add(self) -> bool:
        if self.max_nodes <= 0:
            return True
        if self.count < self.max_nodes:
            return True
        self.truncated = True
        return False

    def add(self):
        self.count += 1


def _enrich_and_project_node(
    client: Any,
    node: Dict[str, Any],
    depth: int,
    max_depth: int,
    compact: bool,
    counter: NodeCounter,
    bom_map: Dict[int, Dict[str, Any]],
    items_with_instructions: Set[int],
    inst_cache: Dict[int, bool],
    visited: Set[int]
) -> Optional[Dict[str, Any]]:
    if not counter.can_add():
        return None

    counter.add()
    node_id = node.get("id")

    is_bb = _check_is_blackbox(node, bom_map)
    is_pk = _check_is_purchase_kit(node, bom_map)
    raw_children = node.get("children", [])
    has_children = bool(raw_children) and isinstance(raw_children, list) and len(raw_children) > 0
    has_inst = _check_has_instructions(client, node_id, items_with_instructions, inst_cache)

    processed_children = []
    if depth < max_depth and has_children:
        curr_visited = visited | {node_id} if node_id is not None else visited
        for child in raw_children:
            child_id = child.get("id")
            if child_id is not None and child_id in visited:
                continue
            if counter.can_add():
                child_proj = _enrich_and_project_node(
                    client,
                    child,
                    depth + 1,
                    max_depth,
                    compact,
                    counter,
                    bom_map,
                    items_with_instructions,
                    inst_cache,
                    curr_visited
                )
                if child_proj is not None:
                    processed_children.append(child_proj)
            else:
                counter.truncated = True
                break
    elif has_children and depth >= max_depth and counter.max_nodes > 0:
        counter.truncated = True

    if compact:
        name = node.get("name")
        desc = node.get("description")
        if (not name or not desc) and node_id in bom_map:
            m_name, m_desc = _extract_name_desc(bom_map[node_id])
            name = name or m_name
            desc = desc or m_desc
        name = name or desc or ""
        desc = desc or name or ""

        state = node.get("state")
        if not state and node_id in bom_map:
            state = _extract_lifecycle_state(bom_map[node_id])
        if not state:
            state = "Unknown"

        qty = node.get("quantity")
        if qty is None:
            qty = 1

        proj = {
            "id": node_id,
            "part_number": node.get("part_number") or (bom_map.get(node_id, {}).get("Part Number", "") if node_id else ""),
            "name": name,
            "description": desc,
            "state": state,
            "quantity": qty,
            "blackbox": is_bb,
            "purchase_kit": is_pk,
            "has_children": has_children,
            "has_instructions": has_inst,
            "children": processed_children
        }
        return proj
    else:
        proj = dict(node)
        if "problems_count" in proj:
            proj["problems_count"] = None
        proj["blackbox"] = is_bb
        proj["purchase_kit"] = is_pk
        proj["has_children"] = has_children
        proj["has_instructions"] = has_inst
        proj["children"] = processed_children
        return proj



def create_mcp_server(client: Optional[BaserowClient] = None) -> MCPServer:
    """
    Creates and configures the ERA ERP MCPServer with all tools, resources, and prompts.
    """
    if client is None:
        client = BaserowClient()
    # Every write goes through the guard: dry_run previews and the audit log hook in here.
    raw_client = client
    client = GuardedClient(raw_client)

    server = MCPServer(
        name="ERA-ERP-MCP",
        instructions=(
            "ERA BaseRow ERP MCP Server. Interact with manufacturing Bills of Materials, the part "
            "catalog, Work Instructions (WIs), tolling quantities, BOM equilibrium balance, and "
            "inventory requirements.\n"
            "Conventions:\n"
            "- Part numbers look like '<2-digit category prefix>-<5 digits>' (e.g. '40-00000'); "
            "prefixes run 10..99 (10 Raw Material, 20 Mechanical COTS, 30 Mechanical Custom, "
            "40 Electrical COTS, 50 Electrical Custom, 55 Assemblies & Kits, 60 Software, "
            "70 Packaging & Labeling, 80 Products, 90 Tooling & Fixtures, 99 Prototype).\n"
            "- Tools that take 'part_number_or_id' accept a Part Number, a Full PN with revision "
            "(e.g. '40-00000 Rev.A'), or the numeric row ID. The same Part Number can exist on "
            "several rows at different revisions: these are distinct items, so prefer the ID or "
            "Full PN when revisions matter.\n"
            "- An item's 'Category' is a read-only formula derived from the Part Number prefix; it "
            "cannot be set directly. Its 'State' is a link to the lifecycle-state table.\n"
            "- On success a tool returns JSON. On failure it returns {\"error\": \"...\"} and never "
            "raises. Check for the 'error' key before using a result.\n"
            "- Every write tool accepts dry_run=true, which writes nothing and returns the planned "
            "writes with a before/after diff. A real write returns a 'change_id'; list_changes shows "
            "the audit log and revert_change(change_id, confirm=true) undoes one change without a "
            "backup restore."
        )
    )

    # Tool name -> accepted argument names, for rejecting unknown arguments (see call_tool below).
    tool_params: Dict[str, Set[str]] = {}

    def tool(*args, **kwargs):
        """server.tool() that runs each call in one row-cache scope: a table is fetched at most once per call until a write."""
        register = server.tool(*args, **kwargs)

        def decorator(fn):
            tool_params[fn.__name__] = set(inspect.signature(fn).parameters)
            @functools.wraps(fn)
            def cached_call(*a, **k):
                with row_cache_scope():
                    return fn(*a, **k)
            return register(cached_call)
        return decorator

    # =========================================================================
    # TOOLS - ITEM & CATALOG MANAGEMENT
    # =========================================================================

    @tool()
    def search_items(query: str = "", category: str = "", lifecycle_state: str = "", limit: int = 50) -> str:
        """
        Search for items/parts in the ERA ERP database by query string, category name, or lifecycle state.

        Args:
            query: Keyword for a full-text search across the item text fields (Part Number, Item description, External Part Number, Notes). A query shorter than 3 characters uses a local substring match on Part Number / name / description instead.
            category: Optional category filter matching as a case-insensitive substring of the category name (e.g. 'Electrical COTS', 'Mechanical COTS', 'Assemblies & Kits').
            lifecycle_state: Optional lifecycle state filter matching as a case-insensitive substring (e.g. 'Development', 'Released').
            limit: Maximum number of items to return (default 50).
        """
        try:
            try:
                limit = int(limit)
            except (ValueError, TypeError):
                limit = 50
            if limit <= 0:
                return json.dumps({"count": 0, "items": []}, indent=2)

            if query and len(query) >= 3:
                # When a category/lifecycle filter is also applied, scan the full candidate
                # page (Baserow's 200-row page cap) before filtering, otherwise a small
                # `limit` starves matches that fall outside the first `limit` rows and the
                # tool silently under-reports (e.g. limit=5 returned 3 of 24 real matches).
                fetch_limit = _SEARCH_CANDIDATE_CAP if (category or lifecycle_state) else limit
                items = client.search_items(query, limit=fetch_limit)
            else:
                items = client.get_items()

            results = []
            for it in items:
                # Category filter
                cat_val = it.get("Category")
                cat_name = cat_val.get("value", "") if isinstance(cat_val, dict) else str(cat_val or "")
                if category and category.lower() not in cat_name.lower():
                    continue

                # Lifecycle state filter
                state_name = _extract_lifecycle_state(it)
                if lifecycle_state and lifecycle_state.lower() not in state_name.lower():
                    continue

                # Text filter if short query
                name, desc = _extract_name_desc(it)
                if query and len(query) < 3:
                    text_blob = f"{it.get('Part Number', '')} {name or ''} {desc or ''}".lower()
                    if query.lower() not in text_blob:
                        continue

                results.append({
                    "id": it.get("id"),
                    "part_number": it.get("Part Number"),
                    "revision": it.get("Revision"),
                    "full_pn": it.get("Full PN"),
                    "name": name,
                    "description": desc,
                    "category": cat_name,
                    "lifecycle_state": state_name,
                    "blackbox": it.get("Blackbox", False),
                    "purchase_kit": bool(it.get("Purchase Kit", False) or it.get("purchase_kit", False)),
                    "price_per_unit": it.get("Price per unit"),
                    "external_pn": it.get("External Part Number"),
                    "manufacturer": it.get("Manufacturer")
                })
                if len(results) >= limit:
                    break

            return json.dumps({"count": len(results), "items": results}, indent=2)
        except Exception as e:
            logger.exception("MCP tool 'search_items' failed")
            return json.dumps({"error": f"Failed to search items: {str(e)}"})

    @tool()
    def get_item_details(part_number_or_id: str) -> str:
        """
        Get complete metadata and relationship details for a specific item/part by Part Number (e.g. '40-00000'), Full PN (e.g. '40-00000 Rev.A'), or Baserow Row ID.
        Exact Full PN or numeric ID is unambiguous, while a bare Part Number picks the most current revision (annotating _ambiguous_matches and _ambiguous_selection when multiple revisions exist).

        Purchase Kits (`purchase_kit`):
        Includes `purchase_kit: bool` indicating whether this item is a purchase kit. Purchase kits are
        ordered as a single purchased unit rather than ordering their sub-components individually. When a kit
        is received into inventory, its children increment as untracked stock at their assembly quantities.
        Consequently, children of a purchase kit legitimately have no unit price (not a data gap).

        Important note on `child_components_count`:
        `child_components_count` reports the raw count of direct assembly graph edges (all immediate child
        relationship rows in the database assembly table). It is NOT the BOM tree depth-1 count and does NOT
        reflect whether those children are subassemblies or terminal components. An item with 18 child edges
        may actually be composed of complex multi-tier subassemblies that contain further children. Do NOT
        assume `child_components_count` is a list of flat leaf parts. To inspect the true hierarchical
        assembly tree, always use `get_bom_tree`.

        Args:
            part_number_or_id: The Part Number (e.g. '40-00000'), Full PN ('40-00000 Rev.A'), or numeric row ID of the item. Exact Full PN / numeric ID is unambiguous; a bare Part Number picks the most current revision.
        """
        try:
            item = _find_item_by_pn_or_id(client, part_number_or_id)
            if not item:
                return json.dumps({"error": f"Item '{part_number_or_id}' not found in BOM catalog."})
            
            # Enrich with where-used summary & WI summary
            item_id = item.get("id")
            parents = client.get_graph_parents(item_id) if hasattr(client, "get_graph_parents") else []
            children = client.get_graph_children(item_id) if hasattr(client, "get_graph_children") else []
            
            name, desc = _extract_name_desc(item)
            cat_val = item.get("Category")
            cat_name = cat_val.get("value", "") if isinstance(cat_val, dict) else str(cat_val or "")
            summary = {
                "id": item.get("id"),
                "part_number": item.get("Part Number"),
                "revision": item.get("Revision"),
                "full_pn": item.get("Full PN"),
                "name": name,
                "description": desc,
                "category": cat_name,
                "lifecycle_state": _extract_lifecycle_state(item),
                "blackbox": item.get("Blackbox", False),
                "purchase_kit": bool(item.get("Purchase Kit", False) or item.get("purchase_kit", False)),
                "price_per_unit": item.get("Price per unit"),
                "lot_size": item.get("Lot Size"),
                "nre_cost": item.get("NRE Cost"),
                "external_pn": item.get("External Part Number"),
                "manufacturer": item.get("Manufacturer"),
                "suppliers_via_manufacturer": _suppliers_via_manufacturer(client, item),
                "source_url": item.get("Source URL"),
                "notes": item.get("Notes"),
                "child_components_count": len(children),
                "child_components_description": (
                    "Raw count of direct assembly table edges (immediate child relations). "
                    "Not the BOM tree depth-1 count; use get_bom_tree for hierarchy."
                ),
                "used_in_assemblies_count": len(parents),
                "has_photos": bool(item.get("Image")),
                "has_datasheets": bool(item.get("Datasheet"))
            }
            if "_ambiguous_matches" in item:
                summary["_ambiguous_matches"] = item["_ambiguous_matches"]
            if "_ambiguous_selection" in item:
                summary["_ambiguous_selection"] = item["_ambiguous_selection"]
            return json.dumps(summary, indent=2)
        except Exception as e:
            logger.exception("MCP tool 'get_item_details' failed")
            return json.dumps({"error": f"Failed to get item details: {str(e)}"})

    @tool()
    @write_tool("create_item")
    def create_item(
        part_number: str,
        name: str = "",
        category: str = "",
        description: str = "",
        lifecycle_state: str = STATE_DEVELOPMENT,
        price_per_unit: Optional[float] = None,
        external_pn: str = "",
        manufacturer: str = "",
        blackbox: bool = False,
        source_url: Optional[str] = None,
        sourced_by: Optional[str] = None,
        lot_size: Optional[float] = None,
        purchase_uom: Optional[str] = None,
        consumption_uom: Optional[str] = None,
        purchase_kit: Optional[bool] = None,
        nre_cost: Optional[float] = None,
        disposition: Optional[str] = None,
        change_reference: Optional[str] = None,
        released_by: Optional[str] = None,
        released_date: Optional[str] = None,
        software_version: Optional[str] = None,
        serialized: Optional[bool] = None,
        lot_controlled: Optional[bool] = None,
        critical_component: Optional[bool] = None,
        critical_component_list_item_no: Optional[str] = None,
        dry_run: bool = False
    ) -> str:
        """
        Create a new item/component in the ERA ERP catalog.

        The item has ONE text field, 'Item description'. Pass it as 'description' (preferred) or
        'name' (deprecated alias); passing both with different values is an error.

        Args:
            part_number: Unique part number in '<prefix>-<5 digits>' format (e.g., '40-00000').
            name: Deprecated alias of 'description'.
            category: Not settable: Category is a read-only formula derived from the Part Number prefix (choose the prefix via part_number). Accepted for backwards compatibility; a non-empty value is ignored and reported in 'warnings'.
            description: The item description (written to 'Item description').
            lifecycle_state: Initial state, one of the values returned by list_item_lifecycle_states (currently: Development, Released, Superseded, EOL, Obsolete). Default 'Development'. Unknown values are rejected.
            price_per_unit: Price of one purchase lot (USD).
            external_pn: Manufacturer or vendor part number.
            manufacturer: Manufacturer name or ID (link_row).
            blackbox: Whether this assembly should be treated as an indivisible blackbox in BOM explosions.
            source_url: Product/purchase page URL (written to 'Source URL'; "" clears).
            sourced_by: One of the 'Sourced By' options (e.g. 'Purchased by ERA', 'Produced by Contractor', 'TBD').
            lot_size: Pieces bought for one 'Price per unit' (the stored price is per purchase lot).
            purchase_uom: Purchase unit of measure: name, symbol or ID (e.g. 'pcs', 'm'); "" clears.
            consumption_uom: Consumption unit of measure: name, symbol or ID; "" clears.
            purchase_kit: Whether the item is bought as a kit whose children arrive untracked.
            nre_cost: One-off NRE cost. Works only if the items table has an 'NRE Cost' field, otherwise an error explains this.
            disposition: Only for Superseded/EOL rows: Use up, Rework, Scrap, Return to supplier, Hold. Required for those two states, rejected for every other state.
            change_reference: CR/PR/ECO number or short reason plus the date (revisions after A require it).
            released_by: Person who released the design; only with lifecycle_state 'Released', and then released_date is required too.
            released_date: Release date (YYYY-MM-DD); see released_by.
            software_version: Software version YYYY.MM.DD; category 60 (Software) items only.
            serialized: Whether each unit carries its own serial number.
            lot_controlled: Whether incoming material is tracked by lot.
            critical_component: Whether the part is on the critical-component list.
            critical_component_list_item_no: The critical-component list item number.
            dry_run: When true nothing is written; the response lists the writes with a before/after diff.
        """
        if not is_valid_pn(part_number):
            return json.dumps({
                "error": (
                    f"Invalid part_number '{part_number}'. Use '<prefix>-<5 digits>' "
                    "(prefix 10/20/30/40/50/55/60/70/80/90/99, at least five digits, "
                    "leading zeros kept; six or more digits after 99999)."
                )
            })
        try:
            payload, err = _build_item_payload(
                client, None,
                name=name.strip() if name else None,
                description=description.strip() if description else None,
                lifecycle_state=lifecycle_state or None,
                price_per_unit=price_per_unit,
                external_pn=external_pn.strip() if external_pn else None,
                manufacturer=manufacturer or None,
                source_url=source_url, sourced_by=sourced_by, lot_size=lot_size,
                purchase_uom=purchase_uom, consumption_uom=consumption_uom,
                purchase_kit=purchase_kit, nre_cost=nre_cost,
                disposition=disposition, change_reference=change_reference,
                released_by=released_by, released_date=released_date,
                software_version=software_version, part_number=part_number,
                serialized=serialized, lot_controlled=lot_controlled,
                critical_component=critical_component,
                critical_component_list_item_no=critical_component_list_item_no,
            )
            if err:
                return json.dumps({"error": err})
            if not payload.get("Item description"):
                return json.dumps({"error": "'description' (or its alias 'name') is required."})
            payload["Part Number"] = part_number.strip()
            payload["Blackbox"] = bool(blackbox)

            created = client.create_bom_item(payload)
            result: Dict[str, Any] = {
                "message": f"Successfully created item '{part_number}'",
                "item": created
            }
            if category:
                result["warnings"] = [_CATEGORY_IGNORED]
            return json.dumps(result, indent=2)
        except Exception as e:
            logger.exception("MCP tool 'create_item' failed")
            return json.dumps({"error": f"Failed to create item: {str(e)}"})

    @tool()
    @write_tool("update_item")
    def update_item(
        part_number_or_id: str,
        name: Optional[str] = None,
        description: Optional[str] = None,
        category: Optional[str] = None,
        lifecycle_state: Optional[str] = None,
        price_per_unit: Optional[float] = None,
        external_pn: Optional[str] = None,
        manufacturer: Optional[str] = None,
        blackbox: Optional[bool] = None,
        notes: Optional[str] = None,
        source_url: Optional[str] = None,
        sourced_by: Optional[str] = None,
        lot_size: Optional[float] = None,
        purchase_uom: Optional[str] = None,
        consumption_uom: Optional[str] = None,
        purchase_kit: Optional[bool] = None,
        nre_cost: Optional[float] = None,
        disposition: Optional[str] = None,
        change_reference: Optional[str] = None,
        released_by: Optional[str] = None,
        released_date: Optional[str] = None,
        software_version: Optional[str] = None,
        serialized: Optional[bool] = None,
        lot_controlled: Optional[bool] = None,
        critical_component: Optional[bool] = None,
        critical_component_list_item_no: Optional[str] = None,
        dry_run: bool = False
    ) -> str:
        """
        Update fields of an existing item in the ERA ERP catalog. Arguments left as None keep their current value.
        Exact Full PN or numeric ID is unambiguous, while a bare Part Number picks the most current revision (annotating _ambiguous_matches when multiple revisions exist).

        The item has ONE text field, 'Item description'. Set it with 'description' (preferred) or
        'name' (deprecated alias); passing both with different values is an error.
        To attach a datasheet or image use upload_item_file.

        Args:
            part_number_or_id: Part Number, Full PN, or Row ID of the item to update. Exact Full PN / numeric ID is unambiguous; a bare Part Number picks the most current revision.
            name: Deprecated alias of 'description'.
            description: New 'Item description'.
            category: Not settable: Category is a read-only formula derived from the Part Number prefix. A non-empty value is ignored and reported in 'warnings'.
            lifecycle_state: New lifecycle state, one of the values returned by list_item_lifecycle_states (unknown values rejected).
            price_per_unit: New price of one purchase lot.
            external_pn: New external part number.
            manufacturer: New manufacturer name or ID (link_row); "" clears.
            blackbox: New blackbox flag.
            notes: Engineering notes.
            source_url: Product/purchase page URL (written to 'Source URL'; "" clears).
            sourced_by: One of the 'Sourced By' options (e.g. 'Purchased by ERA', 'Produced by Contractor', 'TBD').
            lot_size: Pieces bought for one 'Price per unit' (the stored price is per purchase lot).
            purchase_uom: Purchase unit of measure: name, symbol or ID (e.g. 'pcs', 'm'); "" clears.
            consumption_uom: Consumption unit of measure: name, symbol or ID; "" clears.
            purchase_kit: Whether the item is bought as a kit whose children arrive untracked.
            nre_cost: One-off NRE cost. Works only if the items table has an 'NRE Cost' field, otherwise an error explains this.
            disposition: Only for Superseded/EOL rows: Use up, Rework, Scrap, Return to supplier, Hold. Required for those two states, rejected for every other state.
            change_reference: CR/PR/ECO number or short reason plus the date.
            released_by: Person who released the design; only with lifecycle_state 'Released', and then released_date is required too.
            released_date: Release date (YYYY-MM-DD); see released_by.
            software_version: Software version YYYY.MM.DD; category 60 (Software) items only.
            serialized: Whether each unit carries its own serial number.
            lot_controlled: Whether incoming material is tracked by lot.
            critical_component: Whether the part is on the critical-component list.
            critical_component_list_item_no: The critical-component list item number.
            dry_run: When true nothing is written; the response lists the writes with a before/after diff.
        """
        try:
            item = _find_item_by_pn_or_id(client, part_number_or_id)
            if not item:
                return json.dumps({"error": f"Item '{part_number_or_id}' not found."})

            item_id = item["id"]
            payload, err = _build_item_payload(
                client, item,
                name=name, description=description, lifecycle_state=lifecycle_state,
                price_per_unit=price_per_unit, external_pn=external_pn,
                manufacturer=manufacturer, blackbox=blackbox, notes=notes,
                source_url=source_url, sourced_by=sourced_by, lot_size=lot_size,
                purchase_uom=purchase_uom, consumption_uom=consumption_uom,
                purchase_kit=purchase_kit, nre_cost=nre_cost,
                disposition=disposition, change_reference=change_reference,
                released_by=released_by, released_date=released_date,
                software_version=software_version,
                serialized=serialized, lot_controlled=lot_controlled,
                critical_component=critical_component,
                critical_component_list_item_no=critical_component_list_item_no,
                part_number=item.get("Part Number"),
            )
            if err:
                return json.dumps({"error": err})

            warnings = [_CATEGORY_IGNORED] if category else []
            if not payload:
                result: Dict[str, Any] = {"message": "No fields provided to update.", "item": item}
                if warnings:
                    result["warnings"] = warnings
                return json.dumps(result)

            updated = client.update_item(item_id, payload)
            result = {
                "message": f"Successfully updated item #{item_id} ({item.get('Part Number')})",
                "updated_fields": list(payload.keys()),
                "item": updated
            }
            if warnings:
                result["warnings"] = warnings
            return json.dumps(result, indent=2)
        except Exception as e:
            logger.exception("MCP tool 'update_item' failed")
            return json.dumps({"error": f"Failed to update item: {str(e)}"})

    @tool()
    @write_tool("create_item_revision")
    def create_item_revision(
        part_number_or_id: str,
        old_disposition: str = "",
        change_reference: str = "",
        repoint_work_instructions: bool = True,
        copy_fields: Optional[List[str]] = None,
        overrides: Optional[Dict[str, Any]] = None,
        dry_run: bool = False,
        old_state: Optional[str] = None
    ) -> str:
        """
        Create a new revision of an item, replacing the old revision.

        Owner semantics:
        - When a new revision arrives, it replaces the old one. The old revision is retired
          and its parent assembly edges move to the new revision.
        - The old revision always becomes "Superseded", with `old_disposition` recording what
          happens to its stock (D-09: Use up, Rework, Scrap, Return to supplier, Hold).
        - Parent BOM edges where the old revision was used as a component (child) are
          re-pointed to the new revision row so the old revision appears in no parent BOM.
        - The new revision inherits a copy of the old revision's child assembly edges
          with their Measurement UoM preserved. The old revision retains its own child edges
          as a historical record of what it contained.
        - With repoint_work_instructions (default true), every work-instruction step of other
          assemblies that references the old revision (Toll Map, Child Item, Action Receiving
          Item, Tool, Tool Map) is moved to the new revision; toll-map edge IDs are kept. The
          old revision's OWN instructions are not copied to the new revision.

        Identity & Revision Resolution:
        - Exact Full PN or numeric ID is unambiguous; a bare Part Number picks the most
          current revision by lifecycle state (annotating _ambiguous_matches when multiple revisions exist).

        Args:
            part_number_or_id: Part Number (e.g. '40-00127'), Full PN (e.g. '40-00127 Rev.A'),
                               or numeric Row ID of the item to revise.
            old_disposition: Required. What happens to the old revision's stock: "Use up",
                       "Rework", "Scrap", "Return to supplier" or "Hold".
            change_reference: CR/PR/ECO number or short reason plus the date. Required whenever
                       the generated revision is not "A" (every revision after the first).
            old_state: Deprecated and ignored; the old revision is always "Superseded".
            repoint_work_instructions: Move WI step references from the old to the new revision (default true).
            copy_fields: Which old-revision fields the new revision keeps. None (default) keeps notes,
                         source_url, external_pn, manufacturer, price, lot_size, sourced_by,
                         purchase_uom and consumption_uom, and copies no files. When a list is given,
                         only the named keys are kept (the others are cleared); add "images" and/or
                         "datasheets" to copy the old files. Use [] for a revision from a different
                         manufacturer part.
            overrides: Fields to set on the new revision in the same call, with update_item's argument
                       names (e.g. {"description": ..., "external_pn": ..., "manufacturer": ...,
                       "source_url": ..., "price_per_unit": ..., "lifecycle_state": ...}). Applied after copy_fields.
            dry_run: When true nothing is written; the response previews the revision, edges and WI steps.

        Returns:
            JSON with action, old/new item details, repointed edge count, copied child edge count,
            work_instruction_steps_repointed (every WI step touched), applied fields and message.
        """
        canonical_old_disposition = canonical_disposition(old_disposition)
        if not str(old_disposition or "").strip() or canonical_old_disposition is None:
            return json.dumps({
                "ok": False,
                "error": (
                    "old_disposition is required: the old revision becomes 'Superseded' and "
                    f"needs a disposition, one of: {', '.join(DISPOSITION_OPTIONS)}."
                )
            })
        if old_state is not None and str(old_state).strip() != STATE_SUPERSEDED:
            logger.warning(
                "create_item_revision(old_state=%r) is deprecated and ignored; "
                "the old revision is always set to 'Superseded'.", old_state,
            )

        try:
            item = _find_item_by_pn_or_id(client, part_number_or_id)
            if not item:
                return json.dumps({
                    "ok": False,
                    "error": f"Item '{part_number_or_id}' not found."
                })

            # Validate copy_fields and overrides before anything is written.
            if copy_fields is not None:
                unknown = [k for k in copy_fields if k not in _REVISION_COPY_FIELDS]
                if unknown:
                    return json.dumps({
                        "ok": False,
                        "error": f"Unknown copy_fields {unknown}. Allowed: {list(_REVISION_COPY_FIELDS)}."
                    })
            overrides = overrides or {}
            unknown_ovr = [k for k in overrides if k not in _ITEM_OVERRIDE_KEYS]
            if unknown_ovr:
                return json.dumps({
                    "ok": False,
                    "error": f"Unknown overrides {unknown_ovr}. Allowed: {list(_ITEM_OVERRIDE_KEYS)}."
                })
            override_payload, err = _build_item_payload(client, item, **overrides)
            if err:
                return json.dumps({"ok": False, "error": err})

            old_id = item["id"]
            old_full_pn = item.get("Full PN") or (
                f"{item.get('Part Number')} Rev.{item.get('Revision', '')}"
                if item.get("Revision") else item.get("Part Number", f"Item #{old_id}")
            )

            plan = client.plan_revision(old_id) if hasattr(client, "plan_revision") else {}
            next_rev = str(plan.get("next_revision") or "").strip()
            change_reference = str(change_reference or "").strip()
            if next_rev and next_rev != "A" and not change_reference:
                return json.dumps({
                    "ok": False,
                    "error": (
                        f"change_reference is required for revision {next_rev} "
                        "(every revision after A): give a CR/PR/ECO number or a short reason, plus the date."
                    )
                })

            new_item = client.add_revision(
                old_id,
                old_disposition=canonical_old_disposition,
                change_reference=change_reference,
                old_state=old_state,
            )
            if not new_item or not isinstance(new_item, dict):
                return json.dumps({
                    "ok": False,
                    "error": f"Failed to create new revision for item '{part_number_or_id}'."
                })

            new_id = new_item.get("id")
            new_rev = new_item.get("Revision", "")
            new_full_pn = new_item.get("Full PN") or (
                f"{new_item.get('Part Number')} Rev.{new_rev}"
                if new_rev else new_item.get("Part Number", f"Item #{new_id}")
            )

            edges_repointed = int(new_item.get("edges_repointed", new_item.get("_edges_repointed", 0)))
            children_copied = int(new_item.get("children_copied", new_item.get("_children_copied", 0)))

            # Field carry-over and overrides go in one PATCH on the new revision.
            new_payload: Dict[str, Any] = {}
            if copy_fields is not None:
                for key, (field, cleared) in _REVISION_COPY_FIELDS.items():
                    if key in _REVISION_FILE_COPY_KEYS:
                        if key in copy_fields and item.get(field):
                            new_payload[field] = mcp_write_guard.to_writable(item.get(field))
                    elif key not in copy_fields and field in item:
                        new_payload[field] = cleared
            new_payload.update(override_payload)
            if new_payload:
                client.update_item(new_id, new_payload)

            wi_steps: List[Dict[str, Any]] = []
            if repoint_work_instructions:
                for plan in _plan_wi_repoint(client, old_id, new_id):
                    client.update_instruction(plan["step_id"], plan.pop("_patch"))
                    wi_steps.append(plan)

            old_info: Dict[str, Any] = {
                "id": old_id,
                "full_pn": old_full_pn,
                "state": STATE_SUPERSEDED,
                "disposition": canonical_old_disposition,
            }
            if "_ambiguous_matches" in item:
                old_info["_ambiguous_matches"] = item["_ambiguous_matches"]

            new_info: Dict[str, Any] = {
                "id": new_id,
                "full_pn": new_full_pn,
                "revision": new_rev
            }

            result: Dict[str, Any] = {
                "ok": True,
                "action": "revised",
                "old": old_info,
                "new": new_info,
                "edges_repointed": edges_repointed,
                "children_copied": children_copied,
                "work_instruction_steps_repointed": wi_steps,
                "new_revision_fields_set": sorted(new_payload.keys()),
                "message": (
                    f"Created revision {new_rev} ({new_full_pn}) replacing {old_full_pn}. "
                    f"Repointed {edges_repointed} parent edge(s), copied {children_copied} child edge(s), "
                    f"repointed {len(wi_steps)} work-instruction step(s). "
                    f"Old revision retired to '{STATE_SUPERSEDED}' with disposition "
                    f"'{canonical_old_disposition}'."
                )
            }
            if "_ambiguous_matches" in item:
                result["_ambiguous_matches"] = item["_ambiguous_matches"]

            return json.dumps(result, indent=2)
        except Exception as e:
            logger.exception("MCP tool 'create_item_revision' failed")
            return json.dumps({
                "ok": False,
                "error": f"Failed to revise item '{part_number_or_id}': {str(e)}"
            })

    # =========================================================================
    # TOOLS - BOM HIERARCHY & WHERE-USED
    # =========================================================================

    @tool()
    def get_bom_tree(
        part_number_or_id: str = "",
        max_depth: int = 10,
        compact: bool = False,
        max_nodes: int = 0
    ) -> str:
        """
        Retrieve the multi-tier nested Bill of Materials (BOM) assembly hierarchy for an assembly or top-level assemblies.

        Hierarchy & Enrichment rules:
        - Returns the assembly hierarchy tree.
        - Only nodes with `has_children: true` are assemblies. Nodes with `has_children: false` are terminal leaf components/parts.
        - Each node in both full and compact mode is enriched with:
          - `blackbox: bool`: True if the assembly is a sealed or purchased unit that hides internal BOM explosion.
          - `purchase_kit: bool`: True if this item is a purchase kit. A purchase kit is ordered as one unit for procurement, while its children arrive and increment in inventory as untracked stock.
          - `has_children: bool`: True if this item contains sub-components or subassemblies (i.e. is an assembly).
          - `has_instructions: bool`: True if standard operating Work Instructions exist for this assembly.

        Args:
            part_number_or_id: Optional Part Number or ID of the root assembly. If empty, returns top-level trees.
            max_depth: Maximum hierarchy depth to traverse (default 10).
            compact: When true, omits heavy per-node metadata (edge_id, uom_id, search_helper, pcb_symbol, parent_id, image/datasheet fields) and returns only core fields (part_number, name, description, state, quantity, blackbox, purchase_kit, has_children, has_instructions, children).
            max_nodes: When > 0, caps total emitted nodes across the tree to prevent payload truncation. The root result will include `"truncated": true` and `"node_count": <n>`. Never silently truncates.
        """
        try:
            tree = client.get_bom_tree()
            bom_map, items_with_instructions = _get_tree_enrichment_context(client)
            inst_cache: Dict[int, bool] = {}
            # Transport safety: a single SSE event above ~1 MiB makes conforming clients
            # abort the stream, so an unbounded full-metadata tree is not deliverable.
            # When the caller passes no max_nodes, apply a safe budget and report the
            # truncation instead of silently dropping data (the historical `[:10]` root
            # slice, which contradicted the "never silently truncates" contract).
            effective_max_nodes = max_nodes if max_nodes > 0 else (
                _DEFAULT_MAX_NODES_COMPACT if compact else _DEFAULT_MAX_NODES_FULL
            )
            counter = NodeCounter(effective_max_nodes)

            if not part_number_or_id:
                emitted_trees = []
                for root in tree:
                    if counter.can_add():
                        p_root = _enrich_and_project_node(
                            client, root, 0, max_depth, compact, counter,
                            bom_map, items_with_instructions, inst_cache, set()
                        )
                        if p_root is not None:
                            emitted_trees.append(p_root)
                    else:
                        counter.truncated = True
                        break

                result: Dict[str, Any] = {
                    "root_count": len(tree),
                    "roots_returned": len(emitted_trees),
                    "bom_tree": emitted_trees
                }
                # Report truncation honestly. The historical `emitted_trees[:10]` cap
                # silently dropped every root past the tenth while the docstring
                # promised it "never silently truncates". Use max_nodes to bound the
                # payload deliberately.
                if max_nodes > 0 or counter.truncated:
                    result["truncated"] = counter.truncated
                    result["node_count"] = counter.count
                return json.dumps(result, indent=2)

            target = _find_item_by_pn_or_id(client, part_number_or_id)
            if not target:
                return json.dumps({"error": f"Assembly '{part_number_or_id}' not found."})

            target_id = target["id"]
            if target_id not in bom_map:
                bom_map[target_id] = target

            def find_subtree(nodes):
                for n in nodes:
                    if n.get("id") == target_id:
                        return n
                    sub = find_subtree(n.get("children", []))
                    if sub:
                        return sub
                return None

            subtree = find_subtree(tree)
            if not subtree:
                # Build localized tree from graph children
                children = client.get_graph_children(target_id) if hasattr(client, "get_graph_children") else []
                name, desc = _extract_name_desc(target)
                subtree = {
                    "id": target_id,
                    "part_number": target.get("Part Number"),
                    "revision": target.get("Revision", ""),
                    "name": name,
                    "description": desc,
                    "purchase_kit": bool(target.get("Purchase Kit", False) or target.get("purchase_kit", False)),
                    "blackbox": bool(target.get("Blackbox", False)),
                    "children": children
                }

            proj = _enrich_and_project_node(
                client, subtree, 0, max_depth, compact, counter,
                bom_map, items_with_instructions, inst_cache, set()
            )
            if proj is None:
                proj = {}

            if max_nodes > 0:
                proj["truncated"] = counter.truncated
                proj["node_count"] = counter.count

            return json.dumps(proj, indent=2)
        except Exception as e:
            logger.exception("MCP tool 'get_bom_tree' failed")
            return json.dumps({"error": f"Failed to get BOM tree: {str(e)}"})

    @tool()
    def find_assemblies_missing_instructions(part_number_or_id: str = "", max_depth: int = 10) -> str:
        """
        Traverse the tree of assembly children under the specified root (or all top-level assemblies)
        down to the furthest assemblies, and list all assemblies that are non-blackbox, have children,
        and lack work instructions.

        Blackbox Rule:
        - If an item is marked as a blackbox (blackbox=True), it represents a sealed or purchased unit.
        - Blackbox items are excluded from the result list.
        - Crucially, the subtrees of blackbox items are NOT traversed (a blackbox hides its internal structure).

        Assembly & Instruction Rule:
        - Only items with `has_children: true` are assemblies. Terminal/leaf parts (`has_children: false`) are ignored.
        - Only assemblies that do NOT have work instructions (`has_instructions: false`) are returned.
        - Each matching assembly is returned with: part_number, name, revision, id, and depth.

        Args:
            part_number_or_id: Optional Part Number or Row ID of the root assembly. If empty, traverses all top-level assemblies.
            max_depth: Maximum hierarchy depth to traverse (default 10).
        """
        try:
            tree = client.get_bom_tree()
            bom_map, items_with_instructions = _get_tree_enrichment_context(client)
            inst_cache: Dict[int, bool] = {}

            target = None
            if part_number_or_id:
                target = _find_item_by_pn_or_id(client, part_number_or_id)
                if not target:
                    return json.dumps({"error": f"Assembly '{part_number_or_id}' not found."})

                target_id = target["id"]

                def find_subtree(nodes):
                    for n in nodes:
                        if n.get("id") == target_id:
                            return n
                        sub = find_subtree(n.get("children", []))
                        if sub:
                            return sub
                    return None

                root_node = find_subtree(tree)
                if not root_node:
                    children = client.get_graph_children(target_id) if hasattr(client, "get_graph_children") else []
                    name, desc = _extract_name_desc(target)
                    root_node = {
                        "id": target_id,
                        "part_number": target.get("Part Number"),
                        "revision": target.get("Revision", ""),
                        "name": name,
                        "description": desc,
                        "children": children
                    }
                roots = [root_node]
            else:
                roots = tree

            missing_assemblies: List[Dict[str, Any]] = []
            seen_assembly_ids: Set[Any] = set()

            def traverse(node: Dict[str, Any], depth: int, branch_visited: Set[int]):
                node_id = node.get("id")

                # Blackbox check:
                # "Blackbox items are excluded and their subtrees are NOT traversed (a blackbox hides its internals)."
                is_bb = _check_is_blackbox(node, bom_map)
                if is_bb:
                    return

                raw_children = node.get("children", [])
                has_children = bool(raw_children) and isinstance(raw_children, list) and len(raw_children) > 0
                has_inst = _check_has_instructions(client, node_id, items_with_instructions, inst_cache)

                # Assembly check:
                # "assemblies that are non-blackbox and have children but no work instructions"
                if has_children and not has_inst:
                    dedup_key = node_id if node_id is not None else node.get("part_number")
                    if dedup_key not in seen_assembly_ids:
                        seen_assembly_ids.add(dedup_key)
                        name = node.get("name")
                        if not name:
                            name, _ = _extract_name_desc(node)
                        if not name and node_id in bom_map:
                            name, _ = _extract_name_desc(bom_map[node_id])
                        
                        rev = node.get("revision")
                        if rev is None and node_id in bom_map:
                            rev = bom_map[node_id].get("Revision", "")

                        missing_assemblies.append({
                            "part_number": node.get("part_number") or (bom_map.get(node_id, {}).get("Part Number", "") if node_id else ""),
                            "name": name or "",
                            "revision": str(rev or ""),
                            "id": node_id,
                            "depth": depth
                        })

                # Traverse children if depth < max_depth
                if depth < max_depth and has_children:
                    curr_branch = branch_visited | {node_id} if node_id is not None else branch_visited
                    for child in raw_children:
                        cid = child.get("id")
                        if cid is not None and cid in branch_visited:
                            continue
                        traverse(child, depth + 1, curr_branch)

            for r in roots:
                traverse(r, depth=0, branch_visited=set())

            return json.dumps({
                "root": target.get("Part Number") if target else "ALL",
                "count": len(missing_assemblies),
                "assemblies": missing_assemblies
            }, indent=2)
        except Exception as e:
            logger.exception("MCP tool 'find_assemblies_missing_instructions' failed")
            return json.dumps({"error": f"Failed to find assemblies missing instructions: {str(e)}"})

    @tool()
    def get_where_used(part_number_or_id: str) -> str:
        """
        Find all parent assemblies that use or contain this specific component (Where-Used Analysis).

        Args:
            part_number_or_id: Part Number or Row ID of the child component.
        """
        try:
            item = _find_item_by_pn_or_id(client, part_number_or_id)
            if not item:
                return json.dumps({"error": f"Item '{part_number_or_id}' not found."})

            item_id = item["id"]
            parents = client.get_graph_parents(item_id) if hasattr(client, "get_graph_parents") else []
            name, _ = _extract_name_desc(item)
            return json.dumps({
                "component": {
                    "id": item_id,
                    "part_number": item.get("Part Number"),
                    "name": name
                },
                "used_in_count": len(parents),
                "parent_assemblies": parents
            }, indent=2)
        except Exception as e:
            logger.exception("MCP tool 'get_where_used' failed")
            return json.dumps({"error": f"Failed to get parent assemblies: {str(e)}"})

    @tool()
    @write_tool("create_bom_edge")
    def create_bom_edge(
        parent_part_number_or_id: str,
        child_part_number_or_id: str,
        quantity: float = _DEFAULT_QUANTITY,
        length: float = 0.0,
        pcb_symbol: str = "",
        uom_id: str = "",
        dry_run: bool = False
    ) -> str:
        """
        Create, update, or return an existing assembly BOM edge between a parent assembly and a child component.

        Identity & Revision Resolution:
        - Parent and child items are resolved via _find_item_by_pn_or_id. Exact Full PN or numeric ID is
          unambiguous, while a bare Part Number resolves to the most current revision (annotating
          _ambiguous_matches when multiple revisions exist).

        Edge Creation & Validation Rules:
        - Refuses self-referencing edges where parent and child are the same item.
        - Refuses edges where the child is already an ancestor of the parent (cycle guard), stating which item is the ancestor.
        - Unit validation: validates that the effective unit (explicit uom_id, or child's Consumption UoM -> Purchase UoM)
          matches the child item's unit category (Unit to Unit, Length to Length, Volume to Volume). Returns an error with
          hint on mismatch. Reports effective uom in result.
        - Combining rule: two (parent, child) edges combine only when both are count/PCS, or both are non-count in the
          same category with equal converted measurement (e.g. 100 cm == 1000 mm). Differing measurements (e.g. 100 mm vs 150 mm)
          are distinct edges and are created as separate edges.
        - If a duplicate edge already exists: returns the existing edge_id with action 'existing', unless quantity was
          passed explicitly (in which case it updates the existing edge and reports action 'updated').

        Args:
            parent_part_number_or_id: Part Number, Full PN, or Row ID of the parent assembly.
            child_part_number_or_id: Part Number, Full PN, or Row ID of the child component.
            quantity: Quantity of the child item in the parent assembly (default 1.0).
            length: Measurement/length value for bulk/raw items (default 0.0).
            pcb_symbol: PCB reference designator(s) (e.g. 'R1, R2' or 'N/A').
            uom_id: Unit of Measure name, symbol, or ID (e.g. 'mm', 'pcs', 'cm').
            dry_run: When true nothing is written; the response lists the writes with a before/after diff.
        """
        try:
            parent_item = _find_item_by_pn_or_id(client, parent_part_number_or_id)
            if not parent_item:
                return json.dumps({
                    "ok": False,
                    "error": f"Parent item '{parent_part_number_or_id}' not found in BOM catalog.",
                    "message": f"Parent item '{parent_part_number_or_id}' not found in BOM catalog."
                }, indent=2)

            child_item = _find_item_by_pn_or_id(client, child_part_number_or_id)
            if not child_item:
                return json.dumps({
                    "ok": False,
                    "error": f"Child item '{child_part_number_or_id}' not found in BOM catalog.",
                    "message": f"Child item '{child_part_number_or_id}' not found in BOM catalog."
                }, indent=2)

            parent_id = parent_item["id"]
            child_id = child_item["id"]

            p_name, _ = _extract_name_desc(parent_item)
            c_name, _ = _extract_name_desc(child_item)

            parent_info: Dict[str, Any] = {
                "part_number": parent_item.get("Part Number", ""),
                "name": p_name or ""
            }
            if "_ambiguous_matches" in parent_item:
                parent_info["_ambiguous_matches"] = parent_item["_ambiguous_matches"]

            child_info: Dict[str, Any] = {
                "part_number": child_item.get("Part Number", ""),
                "name": c_name or ""
            }
            if "_ambiguous_matches" in child_item:
                child_info["_ambiguous_matches"] = child_item["_ambiguous_matches"]

            # 1. Refuse when parent == child
            if parent_id == child_id:
                return json.dumps({
                    "ok": False,
                    "error": f"Cannot create self-referencing BOM edge: parent and child are the same item '{parent_info['part_number']}' (#{parent_id}).",
                    "message": f"Cannot create self-referencing BOM edge: parent and child are the same item '{parent_info['part_number']}' (#{parent_id})."
                }, indent=2)

            try:
                qty_float = float(quantity)
            except (ValueError, TypeError):
                return json.dumps({
                    "ok": False,
                    "error": f"Invalid quantity '{quantity}'. Must be a valid number.",
                    "message": f"Invalid quantity '{quantity}'. Must be a valid number."
                }, indent=2)

            try:
                length_float = float(length) if length is not None and str(length).strip() != "" else 0.0
            except (ValueError, TypeError):
                length_float = 0.0

            # 2. Fetch existing assembly edges
            assembly_rows = []
            if hasattr(client, "_get_all_rows") and hasattr(client, "table_assembly"):
                try:
                    res = client._get_all_rows(client.table_assembly)
                    if isinstance(res, list):
                        assembly_rows = res
                except Exception as e:
                    logger.debug(f"Could not load assembly rows: {e}")

            # 3. Cycle guard: Refuse when child is already an ancestor of parent
            parents_of = defaultdict(list)
            for edge in assembly_rows:
                p = _extract_relation_id(edge.get("Item"))
                c = _extract_relation_id(edge.get("Contains"))
                if p is not None and c is not None:
                    parents_of[c].append(p)

            queue = [parent_id]
            visited = {parent_id}
            is_ancestor = False

            while queue:
                curr = queue.pop(0)
                for p in parents_of.get(curr, []):
                    if p == child_id:
                        is_ancestor = True
                        break
                    if p not in visited:
                        visited.add(p)
                        queue.append(p)
                if is_ancestor:
                    break

            if is_ancestor:
                return json.dumps({
                    "ok": False,
                    "error": f"Cannot create BOM edge: child item '{child_info['part_number']}' (#{child_id}) is already an ancestor of parent '{parent_info['part_number']}' (#{parent_id}) (cycle detected).",
                    "message": f"Cannot create BOM edge: child item '{child_info['part_number']}' (#{child_id}) is already an ancestor of parent '{parent_info['part_number']}' (#{parent_id}) (cycle detected)."
                }, indent=2)

            # 4. Resolve effective UoM and validate unit compatibility (Defect 1)
            child_uom = BaserowClient.get_part_uom_offline(child_item)
            has_explicit_uom = bool(uom_id and str(uom_id).strip())

            if has_explicit_uom:
                parsed_uom = BaserowClient.uom_info_offline(uom_id)
                if parsed_uom.get("id") is None:
                    err_msg = f"Invalid or unknown unit of measure '{uom_id}'."
                    return json.dumps({
                        "ok": False,
                        "error": err_msg,
                        "message": err_msg
                    }, indent=2)
                effective_uom = parsed_uom
                resolved_uom_id = effective_uom.get("id")
            elif child_uom is not None:
                effective_uom = child_uom
                resolved_uom_id = child_uom.get("id")
            else:
                effective_uom = BaserowClient.uom_info_offline(3)  # default Piece (count)
                resolved_uom_id = None

            # Unit validation: Check category compatibility
            if child_uom is not None and has_explicit_uom:
                eff_cat = str(effective_uom.get("category", "")).strip().capitalize()
                child_cat = str(child_uom.get("category", "")).strip().capitalize()
                eff_is_count = bool(effective_uom.get("is_count", False)) or eff_cat.lower() == "unit"
                child_is_count = bool(child_uom.get("is_count", False)) or child_cat.lower() == "unit"

                is_mismatch = False
                if eff_is_count != child_is_count:
                    is_mismatch = True
                elif eff_cat.lower() != child_cat.lower():
                    is_mismatch = True

                if is_mismatch:
                    child_pn = child_info.get("part_number") or str(child_id)
                    child_name = child_uom.get("name", "")
                    child_sym = child_uom.get("symbol", "")
                    eff_name = effective_uom.get("name") or str(uom_id)
                    err_msg = (
                        f"Unit category mismatch: unit '{eff_name}' is category '{eff_cat}', "
                        f"but child item '{child_pn}' uses category '{child_cat}' "
                        f"(uses unit '{child_name}', symbol '{child_sym}')."
                    )
                    return json.dumps({
                        "ok": False,
                        "error": err_msg,
                        "message": err_msg
                    }, indent=2)

            report_uom = None
            if has_explicit_uom or child_uom is not None:
                report_uom = {
                    "id": effective_uom.get("id"),
                    "name": effective_uom.get("name"),
                    "symbol": effective_uom.get("symbol"),
                    "category": effective_uom.get("category")
                }

            # 5. Check if matching combinable edge already exists (Defect 2 combining rule)
            existing_edge = None
            for edge in assembly_rows:
                p = _extract_relation_id(edge.get("Item"))
                c = _extract_relation_id(edge.get("Contains"))
                if p == parent_id and c == child_id:
                    existing_uom = None
                    if hasattr(client, "resolve_edge_uom"):
                        try:
                            res = client.resolve_edge_uom(edge, child_item)
                            if isinstance(res, dict):
                                existing_uom = res
                        except Exception as e:
                            logger.debug(f"Edge UoM resolution failed, trying the next resolver: {e}")
                    if not existing_uom:
                        existing_uom = BaserowClient.resolve_edge_uom_offline(edge, child_item)

                    meas_raw = edge.get("Measurement")
                    if BaserowClient.are_edges_combinable(effective_uom, length_float, existing_uom, meas_raw):
                        existing_edge = edge
                        break

            if existing_edge is not None:
                existing_edge_id = existing_edge.get("id")
                existing_qty = float(edge_quantity(existing_edge))

                l_raw = existing_edge.get("Measurement")
                try:
                    existing_len = float(l_raw) if l_raw is not None and str(l_raw).strip() != "" else 0.0
                except (ValueError, TypeError):
                    existing_len = 0.0

                explicit_quantity = not isinstance(quantity, _DefaultQuantity)
                if not explicit_quantity:
                    res_dict = {
                        "ok": True,
                        "action": "existing",
                        "edge_id": existing_edge_id,
                        "parent": parent_info,
                        "child": child_info,
                        "quantity": existing_qty,
                        "length": existing_len,
                        "message": f"BOM edge already exists between parent '{parent_info['part_number']}' and child '{child_info['part_number']}' with edge_id #{existing_edge_id}."
                    }
                    if report_uom is not None:
                        res_dict["uom"] = report_uom
                    return json.dumps(res_dict, indent=2)
                else:
                    # Update existing edge
                    update_kwargs: Dict[str, Any] = {"quantity": qty_float}
                    if length_float > 0:
                        update_kwargs["length"] = length_float
                    if pcb_symbol:
                        update_kwargs["pcb_symbol"] = pcb_symbol
                    if resolved_uom_id is not None:
                        update_kwargs["uom_id"] = resolved_uom_id

                    client.update_assembly(existing_edge_id, **update_kwargs)
                    res_dict = {
                        "ok": True,
                        "action": "updated",
                        "edge_id": existing_edge_id,
                        "parent": parent_info,
                        "child": child_info,
                        "quantity": qty_float,
                        "length": length_float if length_float > 0 else existing_len,
                        "message": f"Updated existing assembly edge #{existing_edge_id} between '{parent_info['part_number']}' and '{child_info['part_number']}' with quantity {qty_float}."
                    }
                    if report_uom is not None:
                        res_dict["uom"] = report_uom
                    return json.dumps(res_dict, indent=2)

            # 6. Create new distinct edge
            symbol_val = pcb_symbol if pcb_symbol else "N/A"
            created_res = client.create_assembly(
                parent_id=parent_id,
                child_id=child_id,
                quantity=qty_float,
                length=length_float,
                pcb_symbol=symbol_val,
                uom_id=resolved_uom_id
            )
            new_edge_id = created_res.get("id") if isinstance(created_res, dict) else created_res

            res_dict = {
                "ok": True,
                "action": "created",
                "edge_id": new_edge_id,
                "parent": parent_info,
                "child": child_info,
                "quantity": qty_float,
                "length": length_float,
                "message": f"Successfully created BOM edge #{new_edge_id} from '{parent_info['part_number']}' to '{child_info['part_number']}'."
            }
            if report_uom is not None:
                res_dict["uom"] = report_uom
            return json.dumps(res_dict, indent=2)
        except Exception as e:
            logger.exception("MCP tool 'create_bom_edge' failed")
            return json.dumps({
                "ok": False,
                "error": f"Failed to create BOM edge: {str(e)}",
                "message": f"Failed to create BOM edge: {str(e)}"
            }, indent=2)

    @tool()
    @write_tool("delete_bom_edge")
    def delete_bom_edge(edge_id: str, dry_run: bool = False) -> str:
        """
        Delete an assembly BOM edge from the database.

        Args:
            edge_id: The Row ID of the assembly edge to delete.
            dry_run: When true nothing is written; the response lists the writes with a before/after diff.
        """
        try:
            clean_id = str(edge_id).strip()
            try:
                int_edge_id = int(clean_id)
            except (ValueError, TypeError):
                return json.dumps({
                    "ok": False,
                    "error": f"Invalid edge_id '{edge_id}'. Must be a valid integer ID.",
                    "message": f"Invalid edge_id '{edge_id}'. Must be a valid integer ID."
                }, indent=2)

            assembly_rows = []
            if hasattr(client, "_get_all_rows") and hasattr(client, "table_assembly"):
                try:
                    res = client._get_all_rows(client.table_assembly)
                    if isinstance(res, list):
                        assembly_rows = res
                except Exception as e:
                    logger.debug(f"Could not load assembly rows: {e}")

            edge_row = None
            for r in assembly_rows:
                if r.get("id") == int_edge_id or str(r.get("id")) == clean_id:
                    edge_row = r
                    break

            if not edge_row:
                return json.dumps({
                    "ok": False,
                    "error": f"Assembly edge #{edge_id} not found.",
                    "message": f"Assembly edge #{edge_id} not found."
                }, indent=2)

            pid = _extract_relation_id(edge_row.get("Item"))
            cid = _extract_relation_id(edge_row.get("Contains"))

            parent_item = _find_item_by_pn_or_id(client, str(pid)) if pid else None
            child_item = _find_item_by_pn_or_id(client, str(cid)) if cid else None

            p_name, _ = _extract_name_desc(parent_item) if parent_item else (None, None)
            c_name, _ = _extract_name_desc(child_item) if child_item else (None, None)

            parent_info: Dict[str, Any] = {
                "part_number": (parent_item.get("Part Number") if parent_item else "") or (f"ID-{pid}" if pid else ""),
                "name": p_name or ""
            }
            child_info: Dict[str, Any] = {
                "part_number": (child_item.get("Part Number") if child_item else "") or (f"ID-{cid}" if cid else ""),
                "name": c_name or ""
            }

            client.delete_assembly(int_edge_id)

            return json.dumps({
                "ok": True,
                "action": "deleted",
                "edge_id": int_edge_id,
                "parent": parent_info,
                "child": child_info,
                "message": f"Successfully deleted assembly edge #{int_edge_id} ({parent_info['part_number']} -> {child_info['part_number']})."
            }, indent=2)
        except Exception as e:
            logger.exception("MCP tool 'delete_bom_edge' failed")
            return json.dumps({
                "ok": False,
                "error": f"Failed to delete BOM edge #{edge_id}: {str(e)}",
                "message": f"Failed to delete BOM edge #{edge_id}: {str(e)}"
            }, indent=2)

    # =========================================================================
    # TOOLS - BOM EQUILIBRIUM & QUALITY PROBLEM SCANNER
    # =========================================================================

    @tool()
    @write_tool("scan_bom_duplicates")
    def scan_bom_duplicates(
        part_number_or_id: str = "",
        apply: bool = False,
        dry_run: bool = False
    ) -> str:
        """
        Scan BOM relations for multi-edge duplicate relations, placement splits, and distinct measurements.
        Optionally apply patches to combine duplicates/placement splits while keeping distinct measurements untouched.

        Args:
            part_number_or_id: Part Number or Row ID of the assembly to scan. If empty, scans all relations.
            apply: When True (and dry_run is false), merges true_duplicate and placement_split groups by patching the lowest edge ID and deleting others, then re-fetching to verify. Never modifies distinct_measure groups.
            dry_run: When true nothing is written; the response lists the writes with a before/after diff.
        """
        try:
            from collections import defaultdict

            assembly_rows = client._get_all_rows(client.table_assembly)
            bom_rows = client._get_all_rows(client.table_bom)
            bom_map = {r["id"]: r for r in bom_rows}

            target = None
            if part_number_or_id:
                clean_id = str(part_number_or_id).strip()
                if clean_id.isdigit():
                    target = bom_map.get(int(clean_id))
                if not target:
                    target = _find_item_by_pn_or_id(client, part_number_or_id)

                if not target:
                    return json.dumps({"error": f"Assembly '{part_number_or_id}' not found."})

                target_id = target["id"]
                subtree_parent_ids = set()

                def collect_subtree(curr_id):
                    if curr_id in subtree_parent_ids:
                        return
                    subtree_parent_ids.add(curr_id)
                    for edge in assembly_rows:
                        p_id = _extract_relation_id(edge.get("Item"))
                        c_id = _extract_relation_id(edge.get("Contains"))
                        if p_id == curr_id and c_id:
                            collect_subtree(c_id)

                collect_subtree(target_id)
                assembly_rows = [
                    e for e in assembly_rows
                    if _extract_relation_id(e.get("Item")) in subtree_parent_ids
                ]

            by_pair = defaultdict(list)
            for edge in assembly_rows:
                pid = _extract_relation_id(edge.get("Item"))
                cid = _extract_relation_id(edge.get("Contains"))
                if pid and cid:
                    by_pair[(pid, cid)].append(edge)

            multi_edge_pairs = {pair: edges for pair, edges in by_pair.items() if len(edges) > 1}

            raw_groups = []
            for (pid, cid), edge_list in multi_edge_pairs.items():
                p_part = bom_map.get(pid, {})
                c_part = bom_map.get(cid, {})
                p_pn = p_part.get("Part Number") or str(pid)
                c_pn = c_part.get("Part Number") or str(cid)

                edges_info = []
                converted_values = set()
                designators_set = set()
                sum_qty = 0

                for e in edge_list:
                    uom_info = None
                    if hasattr(client, "resolve_edge_uom"):
                        try:
                            res_uom = client.resolve_edge_uom(e, c_part)
                            if isinstance(res_uom, dict):
                                uom_info = res_uom
                        except Exception as e:
                            logger.debug(f"Edge UoM resolution failed, trying the next resolver: {e}")
                    if not uom_info:
                        try:
                            res_uom = BaserowClient.resolve_edge_uom(client, e, c_part)
                            if isinstance(res_uom, dict):
                                uom_info = res_uom
                        except Exception as e:
                            logger.debug(f"Edge UoM resolution failed, trying the next resolver: {e}")
                    if not uom_info:
                        # No live client available: resolve from the static UoM table.
                        # Never construct a real BaserowClient() here -- it would bypass
                        # the injected client and issue live HTTP that stalls on retry
                        # backoff whenever the caller passes a mock/fake.
                        try:
                            uom_info = BaserowClient.resolve_edge_uom_offline(e, c_part)
                        except Exception:
                            uom_info = {"multiplier": 1.0, "is_count": True, "symbol": "pcs"}

                    try:
                        mult = float(uom_info.get("multiplier", 1.0))
                    except (ValueError, TypeError):
                        mult = 1.0
                    is_count = bool(uom_info.get("is_count", True))
                    uom_sym = str(uom_info.get("symbol") or "pcs")

                    amount = edge_quantity(e)

                    meas_raw = e.get("Measurement")
                    try:
                        meas = float(meas_raw) if (meas_raw is not None and str(meas_raw).strip() != "") else 0.0
                    except (ValueError, TypeError):
                        meas = 0.0

                    conv = 0.0 if is_count else round(meas * mult, 6)
                    converted_values.add(conv)

                    pcb_sym = str(e.get("PCB Symbol") or "").strip()
                    if pcb_sym and pcb_sym.upper() != "N/A":
                        for p in pcb_sym.split(","):
                            cleaned = p.strip()
                            if cleaned and cleaned.upper() != "N/A":
                                designators_set.add(cleaned)

                    sum_qty += amount
                    edges_info.append({
                        "id": e["id"],
                        "amount": amount,
                        "measurement": meas,
                        "uom": uom_sym,
                        "pcb_symbol": pcb_sym
                    })

                designators_list = sorted(list(designators_set))

                if len(converted_values) > 1:
                    classification = "distinct_measure"
                    action = "keep_separate"
                elif len(designators_list) > 0:
                    classification = "placement_split"
                    action = "merge"
                else:
                    classification = "true_duplicate"
                    action = "merge"

                raw_groups.append({
                    "parent_pn": p_pn,
                    "child_pn": c_pn,
                    "edges": edges_info,
                    "sum_qty": sum_qty,
                    "designators": designators_list,
                    "classification": classification,
                    "action": action,
                    "_pid": pid,
                    "_cid": cid
                })

            raw_groups.sort(key=lambda g: (g["parent_pn"], g["child_pn"]))

            verified_list = []
            if apply:
                for g in raw_groups:
                    if g["classification"] == "distinct_measure":
                        continue

                    pid = g["_pid"]
                    cid = g["_cid"]
                    pre_sum = g["sum_qty"]
                    lowest_edge_id = min(e["id"] for e in g["edges"])
                    other_edge_ids = [e["id"] for e in g["edges"] if e["id"] != lowest_edge_id]
                    comma_designators = ", ".join(g["designators"]) if g["designators"] else "N/A"

                    try:
                        client.update_assembly(lowest_edge_id, quantity=pre_sum, pcb_symbol=comma_designators)
                        for eid in other_edge_ids:
                            client.delete_assembly(eid)
                        g["action"] = "merged"
                    except Exception as exc:
                        verified_list.append({
                            "parent_pn": g["parent_pn"],
                            "child_pn": g["child_pn"],
                            "surviving_edge_id": lowest_edge_id,
                            "deleted_edge_ids": other_edge_ids,
                            "pre_sum_qty": pre_sum,
                            "post_sum_qty": None,
                            "merged_group_gone": False,
                            "quantity_unchanged": False,
                            "status": "failed",
                            "error": str(exc)
                        })

                # Re-fetch relation table and re-run scan verification (nothing was merged on a dry run)
                refetched_rows = client._get_all_rows(client.table_assembly)
                for g in (raw_groups if not dry_run else []):
                    if g["classification"] == "distinct_measure":
                        continue
                    if any(v["parent_pn"] == g["parent_pn"] and v["child_pn"] == g["child_pn"] and v["status"] == "failed" for v in verified_list):
                        continue

                    pid = g["_pid"]
                    cid = g["_cid"]
                    pre_sum = g["sum_qty"]
                    lowest_edge_id = min(e["id"] for e in g["edges"])
                    other_edge_ids = [e["id"] for e in g["edges"] if e["id"] != lowest_edge_id]

                    remaining = [
                        e for e in refetched_rows
                        if _extract_relation_id(e.get("Item")) == pid and _extract_relation_id(e.get("Contains")) == cid
                    ]
                    post_sum = float(sum(edge_quantity(e) for e in remaining))

                    if post_sum.is_integer():
                        post_sum_val = int(post_sum)
                    else:
                        post_sum_val = post_sum

                    group_gone = (len(remaining) == 1 and remaining[0]["id"] == lowest_edge_id)
                    qty_unchanged = (float(pre_sum) == float(post_sum))

                    if group_gone and qty_unchanged:
                        verified_list.append({
                            "parent_pn": g["parent_pn"],
                            "child_pn": g["child_pn"],
                            "surviving_edge_id": lowest_edge_id,
                            "deleted_edge_ids": other_edge_ids,
                            "pre_sum_qty": pre_sum,
                            "post_sum_qty": post_sum_val,
                            "merged_group_gone": True,
                            "quantity_unchanged": True,
                            "status": "verified"
                        })
                    else:
                        verified_list.append({
                            "parent_pn": g["parent_pn"],
                            "child_pn": g["child_pn"],
                            "surviving_edge_id": lowest_edge_id,
                            "deleted_edge_ids": other_edge_ids,
                            "pre_sum_qty": pre_sum,
                            "post_sum_qty": post_sum_val,
                            "merged_group_gone": group_gone,
                            "quantity_unchanged": qty_unchanged,
                            "status": "failed",
                            "error": f"Post-verification mismatch: group_gone={group_gone}, qty_unchanged={qty_unchanged}"
                        })

            final_groups = []
            for g in raw_groups:
                final_groups.append({
                    "parent_pn": g["parent_pn"],
                    "child_pn": g["child_pn"],
                    "edges": g["edges"],
                    "sum_qty": g["sum_qty"],
                    "designators": g["designators"],
                    "classification": g["classification"],
                    "action": g["action"]
                })

            totals = {
                "true_duplicate": sum(1 for g in final_groups if g["classification"] == "true_duplicate"),
                "placement_split": sum(1 for g in final_groups if g["classification"] == "placement_split"),
                "distinct_measure": sum(1 for g in final_groups if g["classification"] == "distinct_measure"),
                "total": len(final_groups)
            }

            result = {
                "totals": totals,
                "groups": final_groups
            }
            if apply:
                result["verified"] = verified_list

            return json.dumps(result, indent=2)
        except Exception as e:
            logger.exception("MCP tool 'scan_bom_duplicates' failed")
            return json.dumps({"error": f"Failed to scan BOM duplicates: {str(e)}"})

    @tool()
    def audit_bom_balance(part_number_or_id: str) -> str:
        """
        Audit the mathematical BOM equilibrium / balance for an assembly: compares declared BOM child
        quantities against the tolling quantities consumed across all Work Instruction (WI) steps.

        Identity & Revision Resolution:
        - Full PN = Part Number + ' Rev.' + Revision is the unique item identity; a bare Part Number can
          exist on several rows at different revisions as distinct items.
        - Exact Full PN or numeric ID is unambiguous; a bare Part Number picks the most current revision
          by lifecycle state (annotating _ambiguous_matches when multiple revisions exist).

        Toll Resolution Order:
        - A step's toll entry is matched to the parent's BOM child by edge_id, then by item_id, then by
          Part Number; anything matching none of these is reported in discrepancies with reason 'orphan_toll_entry'.

        Semantics & Return Fields:
        - required: summed 'Amount of Times' from the BOM across the non-blackbox subtree.
        - tolled: sum of Toll Map entries with toll: true over the set's steps (supports all stored formats).
        - variance: tolled - required (0 is balanced).
        - bom_equilibrium_balanced: True iff every instruction set is balanced and at least one set exists.
        - discrepancies: Genuine quantity mismatches (status 'OVER_TOLLED' or 'UNDER_TOLLED') and orphan toll
          entries. Each entry carries: part_id, part_number, revision, full_pn, required_bom_qty,
          tolled_wi_qty, variance, status.
        - stale_revision_references: Toll entries resolving to a different revision row than the parent's
          BOM child. Each entry has: parent, bom_child, tolled_row (all Full PN), part_number, quantity,
          step_number. This is a data inconsistency (toll map authored against an older revision) reported
          for cleanup and does NOT make the set unbalanced.
        - includes per-step has_photo reporting.

        Args:
            part_number_or_id: Part Number, Full PN, or Row ID of the assembly to audit. Exact Full PN /
                numeric ID is unambiguous; a bare Part Number picks the most current revision.
        """
        try:
            target = _find_item_by_pn_or_id(client, part_number_or_id)
            if not target:
                return json.dumps({"error": f"Assembly '{part_number_or_id}' not found."})

            pid = target["id"]
            bom_rows = client._get_all_rows(client.table_bom)
            assembly_rows = client._get_all_rows(client.table_assembly)
            instruction_rows = client._get_all_rows(client.table_instructions)
            
            bom_map = {r["id"]: r for r in bom_rows}

            # Map assembly relations (parent -> children) and edge_id -> child row
            parent_to_children = build_children_map(assembly_rows)
            edge_to_child = {}
            for edge in assembly_rows:
                cid = link_id(edge.get("Contains"))
                if edge.get("id") is not None and cid is not None:
                    edge_to_child[int(edge["id"])] = cid

            # Map instructions
            parent_to_instruction_sets = {}
            for row in instruction_rows:
                parent_item_id = link_id(row.get("Parent Item"))
                if parent_item_id:
                    s_raw = row.get("Set Index")
                    try:
                        s_idx = int(float(s_raw)) if s_raw is not None and str(s_raw).strip() != "" else 1
                    except (ValueError, TypeError):
                        s_idx = 1
                    parent_to_instruction_sets.setdefault(parent_item_id, {}).setdefault(s_idx, []).append(row)

            # Calculate required totals
            items_with_instructions = set(parent_to_instruction_sets.keys())
            required_totals = {}

            def traverse(current_id, current_multiplier, visited):
                if current_id in visited:
                    return
                rels = parent_to_children.get(current_id, [])
                for rel in rels:
                    cid = rel["child_id"]
                    qty = rel["quantity"] * current_multiplier
                    child_part = bom_map.get(cid, {})
                    is_blackbox = bool(child_part.get("Blackbox", False))
                    has_inst = cid in items_with_instructions
                    child_has_children = bool(parent_to_children.get(cid))
                    if child_has_children and not is_blackbox and not has_inst:
                        traverse(cid, qty, visited | {current_id})
                    else:
                        required_totals[cid] = required_totals.get(cid, 0) + qty

            traverse(pid, 1, set())

            # Index parent's BOM children by Part Number for revision matching
            pn_to_bom_children = defaultdict(list)
            for cid in required_totals.keys():
                c_part = bom_map.get(cid) or (client.get_item(cid) if hasattr(client, "get_item") else {})
                c_pn = c_part.get("Part Number")
                if c_pn:
                    pn_to_bom_children[str(c_pn).strip().lower()].append(cid)
            for k in pn_to_bom_children:
                pn_to_bom_children[k].sort(
                    key=lambda cid: _lifecycle_state_rank(
                        _extract_lifecycle_state(bom_map.get(cid) or {})
                    )
                )

            # Pre-compute parent Full PN
            p_pn = target.get("Part Number", "")
            p_rev = target.get("Revision") or ""
            parent_full_pn = target.get("Full PN") or (f"{p_pn} Rev.{p_rev}" if p_rev else p_pn)

            sets_dict = parent_to_instruction_sets.get(pid, {})
            num_sets = len(sets_dict)

            audit_sets = []
            if num_sets > 0:
                for s_idx, set_steps in sorted(sets_dict.items(), key=lambda x: x[0]):
                    instructed_totals = {}
                    orphan_totals = {}
                    stale_references = []
                    steps_detail = []
                    has_missing_photos = False

                    # Sort steps by Step Order
                    set_steps.sort(key=lambda x: int(float(x.get("Step Order") or 0)))

                    for s in set_steps:
                        photos = s.get("Photo") or s.get("Photos") or []
                        has_photo = bool(photos) and len(photos) > 0
                        if not has_photo:
                            has_missing_photos = True

                        step_ord = s.get("Step Order")
                        try:
                            step_num = int(float(step_ord)) if step_ord is not None and str(step_ord).strip() != "" else None
                        except (ValueError, TypeError):
                            step_num = step_ord

                        toll_map_str = s.get("Toll Map")
                        toll_items = []
                        if toll_map_str:
                            for entry in parse_toll_map(toll_map_str):
                                is_toll = entry.get("toll", True)
                                if not is_toll:
                                    continue
                                raw_item_id = entry.get("item_id")
                                edge_id = entry.get("edge_id")
                                q_num = float(entry.get("qty", 1.0))

                                # 1. Resolve each toll entry to the parent's actual BOM child in order:
                                # a. edge_id (when present) -> that BOM edge's child row
                                resolved_cid = None
                                if edge_id is not None:
                                    try:
                                        edge_child = edge_to_child.get(int(edge_id))
                                        if edge_child in required_totals:
                                            resolved_cid = edge_child
                                    except (ValueError, TypeError):
                                        pass

                                # b. else item_id if that row IS one of the parent's BOM children
                                if resolved_cid is None and raw_item_id is not None:
                                    try:
                                        iid = int(raw_item_id)
                                        if iid in required_totals:
                                            resolved_cid = iid
                                    except (ValueError, TypeError):
                                        pass

                                # c. else match by Part Number against the parent's BOM children
                                if resolved_cid is None and raw_item_id is not None:
                                    try:
                                        iid = int(raw_item_id)
                                        raw_part = bom_map.get(iid) or (client.get_item(iid) if hasattr(client, "get_item") else {})
                                        raw_pn = str(raw_part.get("Part Number", "")).strip().lower()
                                        if raw_pn and raw_pn in pn_to_bom_children:
                                            resolved_cid = pn_to_bom_children[raw_pn][0]
                                    except (ValueError, TypeError):
                                        pass

                                # Record toll step detail
                                toll_items.append({"part_id": raw_item_id, "quantity": q_num})

                                # 2. Aggregate quantity onto resolved BOM child or track orphan
                                if resolved_cid is not None:
                                    instructed_totals[resolved_cid] = instructed_totals.get(resolved_cid, 0) + q_num
                                    # 3. Emit stale revision reference if resolved row differs from tolled row
                                    if raw_item_id is not None and int(raw_item_id) != resolved_cid:
                                        bom_child_part = bom_map.get(resolved_cid) or (client.get_item(resolved_cid) if hasattr(client, "get_item") else {})
                                        bom_child_pn = bom_child_part.get("Part Number", "")
                                        bom_child_rev = bom_child_part.get("Revision") or ""
                                        bom_child_full = bom_child_part.get("Full PN") or (f"{bom_child_pn} Rev.{bom_child_rev}" if bom_child_rev else bom_child_pn)

                                        tolled_part = bom_map.get(int(raw_item_id)) or (client.get_item(int(raw_item_id)) if hasattr(client, "get_item") else {})
                                        tolled_pn = tolled_part.get("Part Number", "")
                                        tolled_rev = tolled_part.get("Revision") or ""
                                        tolled_full = tolled_part.get("Full PN") or (f"{tolled_pn} Rev.{tolled_rev}" if tolled_rev else tolled_pn)

                                        stale_references.append({
                                            "parent": parent_full_pn,
                                            "bom_child": bom_child_full,
                                            "tolled_row": tolled_full,
                                            "part_number": bom_child_pn or tolled_pn,
                                            "quantity": q_num,
                                            "step_number": step_num
                                        })
                                else:
                                    # 4. Genuine orphan toll entry
                                    if raw_item_id is not None:
                                        orphan_id = int(raw_item_id)
                                        orphan_totals[orphan_id] = orphan_totals.get(orphan_id, 0) + q_num

                        step_title_val = s.get("Action", "")

                        steps_detail.append({
                            "step_id": s.get("id"),
                            "step_number": step_num,
                            "title": step_title_val,
                            "has_photo": has_photo,
                            "tolled_items": toll_items
                        })

                    # Compare required vs instructed
                    component_discrepancies = []
                    is_set_balanced = True

                    # Check BOM requirements
                    for cid in sorted(required_totals.keys()):
                        req_q = required_totals.get(cid, 0)
                        inst_q = instructed_totals.get(cid, 0)
                        c_part = bom_map.get(cid, {})
                        c_pn = c_part.get("Part Number", f"ID-{cid}")
                        # A part number can exist on more than one row (different revisions),
                        # and those rows are distinct items with independent balances. Always
                        # report the revision too, or two rows sharing a PN read as contradictions.
                        c_rev = c_part.get("Revision") or ""
                        c_full_pn = c_part.get("Full PN") or (f"{c_pn} Rev.{c_rev}" if c_rev else c_pn)
                        
                        variance = round(inst_q - req_q, 4)
                        if abs(variance) > 0.0001:
                            is_set_balanced = False
                            status = "OVER_TOLLED" if variance > 0 else "UNDER_TOLLED"
                            component_discrepancies.append({
                                "part_id": cid,
                                "part_number": c_pn,
                                "revision": c_rev,
                                "full_pn": c_full_pn,
                                "required_bom_qty": req_q,
                                "tolled_wi_qty": inst_q,
                                "variance": variance,
                                "status": status
                            })

                    # Check orphan toll entries
                    for orphan_id in sorted(orphan_totals.keys()):
                        is_set_balanced = False
                        o_part = bom_map.get(orphan_id, {}) or (client.get_item(orphan_id) if hasattr(client, "get_item") else {})
                        o_pn = o_part.get("Part Number", f"ID-{orphan_id}")
                        o_rev = o_part.get("Revision") or ""
                        o_full_pn = o_part.get("Full PN") or (f"{o_pn} Rev.{o_rev}" if o_rev else o_pn)
                        o_qty = orphan_totals[orphan_id]
                        component_discrepancies.append({
                            "part_id": orphan_id,
                            "part_number": o_pn,
                            "revision": o_rev,
                            "full_pn": o_full_pn,
                            "required_bom_qty": 0,
                            "tolled_wi_qty": o_qty,
                            "variance": round(o_qty, 4),
                            "status": "OVER_TOLLED",
                            "reason": "orphan_toll_entry"
                        })

                    audit_sets.append({
                        "set_index": s_idx,
                        "step_count": len(set_steps),
                        "has_missing_photos": has_missing_photos,
                        "is_balanced": is_set_balanced,
                        "discrepancies": component_discrepancies,
                        "stale_revision_references": stale_references,
                        "steps": steps_detail
                    })

            overall_balanced = (num_sets > 0) and all(s["is_balanced"] for s in audit_sets)
            all_discrepancies = []
            all_stale_references = []
            for s in audit_sets:
                all_discrepancies.extend(s["discrepancies"])
                all_stale_references.extend(s["stale_revision_references"])

            audit_target_name, _ = _extract_name_desc(target)
            result = {
                "assembly": {
                    "id": pid,
                    "part_number": target.get("Part Number"),
                    "name": audit_target_name
                },
                "bom_equilibrium_balanced": overall_balanced,
                "instruction_sets_count": num_sets,
                "discrepancies": all_discrepancies,
                "stale_revision_references": all_stale_references,
                "sets": audit_sets
            }
            if not overall_balanced:
                if num_sets == 0:
                    result["reason"] = "no_instruction_sets"
                else:
                    result["reason"] = "unbalanced_instruction_sets"

            return json.dumps(result, indent=2)
        except Exception as e:
            logger.exception("MCP tool 'audit_bom_balance' failed")
            return json.dumps({"error": f"Failed to audit BOM balance: {str(e)}"})

    # =========================================================================
    # TOOLS - WORK INSTRUCTIONS (WI) & TOLLING
    # =========================================================================

    @tool()
    def get_work_instructions(part_number_or_id: str, set_index: int = 0, compact: bool = True) -> str:
        """
        Retrieve step-by-step Work Instructions (WIs) and tolling mappings for an assembly.

        Compact mode (default) returns per step only: step_id, step_order, action, description
        (plus rendered_description when it uses {action} / {a.N} / {t.N} placeholders; each part
        and tool carries its placeholder label in 'slot'),
        receiving_item, parts [{item_id, edge_id, full_pn, quantity, toll, length?, uom?}] (length
        and uom only when set),
        tools [{item_id, full_pn, quantity}], photo names and child_item_in_sync (false when the
        step's 'Child Item' link no longer matches the parts in its toll map), plus a compact
        balance table [{item_id, full_pn, required, instructed, status}].

        Args:
            part_number_or_id: Part Number, Full PN or Row ID of the parent assembly.
            set_index: Instruction set index (default 0). If 0 and only set 1+ exists, falls back to the first available set.
            compact: Default true. Pass false for the full payload (image/thumbnail blocks, part_slots, child_items, comparison rows).
        """
        try:
            target = _find_item_by_pn_or_id(client, part_number_or_id)
            if not target:
                return json.dumps({"error": f"Assembly '{part_number_or_id}' not found."})

            parent_id = target["id"]
            sets = client.get_instruction_sets_for_item(parent_id)
            effective_set = set_index
            if sets and set_index == 0 and not any(s.get("set_index") == 0 for s in sets):
                effective_set = sets[0].get("set_index", 0)
            details = client.get_instruction_set_details(parent_id, effective_set)
            wi_target_name, _ = _extract_name_desc(target)
            assembly = {
                "id": parent_id,
                "part_number": target.get("Part Number"),
                "full_pn": target.get("Full PN"),
                "name": wi_target_name
            }

            steps_list = []
            if isinstance(details, list):
                steps_list = details
            elif isinstance(details, dict):
                steps_list = details.get("steps", [])

            if compact:
                return json.dumps({
                    "assembly": assembly,
                    "available_sets": [
                        {"set_index": st.get("set_index"), "name": st.get("name"), "step_count": st.get("step_count")}
                        for st in (sets or []) if isinstance(st, dict)
                    ],
                    "current_set_index": effective_set,
                    "steps": [_compact_wi_step(st) for st in steps_list if isinstance(st, dict)],
                    "balance": _compact_balance(details.get("comparison") if isinstance(details, dict) else None),
                })

            for s in steps_list:
                if isinstance(s, dict):
                    toll_map_str = s.get("toll_map") or s.get("Toll Map")
                    tolled = []
                    if toll_map_str:
                        for entry in parse_toll_map(toll_map_str):
                            if entry.get("toll", True):
                                try:
                                    qty = float(entry.get("qty", 1.0))
                                except (ValueError, TypeError):
                                    qty = 1.0
                                tolled.append({
                                    "part_id": entry.get("item_id"),
                                    "quantity": qty
                                })
                    s["tolled_items"] = tolled

            return json.dumps({
                "assembly": assembly,
                "available_sets": sets,
                "current_set_index": effective_set,
                "steps": details
            }, indent=2)
        except Exception as e:
            logger.exception("MCP tool 'get_work_instructions' failed")
            return json.dumps({"error": f"Failed to get work instructions: {str(e)}"})

    def _resolve_wi_set(parent_id: int, set_index: int) -> tuple[int, List[Dict[str, Any]]]:
        """Effective set index (0 falls back to the first existing set) and its steps."""
        sets = client.get_instruction_sets_for_item(parent_id) if hasattr(client, "get_instruction_sets_for_item") else []
        effective_set = set_index
        if sets and set_index == 0 and not any(st.get("set_index") == 0 for st in sets):
            effective_set = sets[0].get("set_index", 1)
        details = client.get_instruction_set_details(parent_id, effective_set)
        if isinstance(details, dict):
            steps = details.get("steps", [])
        elif isinstance(details, list):
            steps = details
        else:
            steps = []
        return effective_set, [st for st in steps if isinstance(st, dict)]

    def _step_order(step: Dict[str, Any]) -> Optional[int]:
        s_order = step.get("step_order")
        if s_order is None or s_order == "":
            s_order = step.get("Step Order")
        try:
            return int(float(s_order))
        except (ValueError, TypeError):
            return None

    @tool()
    @write_tool("create_or_update_wi_step")
    def create_or_update_wi_step(
        assembly_pn_or_id: str,
        step_number: int,
        instruction_text: Optional[str] = None,
        step_title: str = "",
        set_index: int = 0,
        tolling_items: Optional[List[Dict[str, Any]]] = None,
        tools: Optional[List[Dict[str, Any]]] = None,
        receiving_item: Optional[str] = None,
        photo_url: Optional[str] = None,
        photo_base64: Optional[str] = None,
        photo_filename: str = "",
        replace_photo: bool = False,
        dry_run: bool = False
    ) -> str:
        """
        Create or update a Work Instruction (WI) step for an assembly item.
        Parameter mappings: step_number maps to 'Step Order', step_title maps to 'Action', instruction_text maps to 'Description', set_index maps to 'Set Index'.
        Arguments left as None (or "" for step_title) keep the step's current value.

        'Child Item' is kept in sync automatically: whenever tolling_items is passed, the step's
        Child Item link is rewritten to exactly the items in the toll map. Re-sending a step's
        tolling_items therefore also repairs a stale Child Item link.

        Placeholders in instruction_text: {action} is the step title, {a.N} the N-th entry of
        tolling_items and {t.N} the N-th entry of tools (both 1-based). They follow list ORDER,
        so reordering tolling_items or tools changes what {a.N} / {t.N} print; the response
        carries a 'warnings' entry when that happens. get_work_instructions shows each slot's
        label (a.1, t.1) and the rendered_description.

        Args:
            assembly_pn_or_id: Part Number, Full PN or Row ID of the parent assembly.
            step_number: Step sequence number (written to 'Step Order').
            instruction_text: Step markdown or descriptive instruction text (written to 'Description'). Required when creating a step.
            step_title: Short step summary/action (written to 'Action', e.g. 'Mount PCB onto Chassis').
            set_index: Instruction set index (written to 'Set Index', default 0).
            tolling_items: Parts used in this step. Accepts canonical [{'edge_id':..., 'item_id':..., 'qty':..., 'length':..., 'toll': True}] or legacy [{'id':..., 'quantity':..., 'toll': True}]. Stored in canonical form; also rewrites 'Child Item'.
            tools: Tools used in this step: [{'id' or 'part_number': ..., 'quantity': 1}]. Writes 'Tool' and 'Tool Map'. None keeps the current tools, [] clears them.
            receiving_item: Part Number, Full PN or Row ID written to 'Action Receiving Item'; "" clears.
            photo_url: Public URL of a step photo; Baserow fetches it into the step's 'Photo' field.
            photo_base64: Base64 content of a step photo (use with photo_filename) instead of photo_url.
            photo_filename: File name shown for the uploaded photo.
            replace_photo: When true the uploaded photo replaces the existing photos instead of being appended.
            dry_run: When true nothing is written; the response lists the writes with a before/after diff.
        """
        try:
            target = _find_item_by_pn_or_id(client, assembly_pn_or_id)
            if not target:
                return json.dumps({"error": f"Assembly '{assembly_pn_or_id}' not found."})

            parent_id = target["id"]
            effective_set, existing_steps = _resolve_wi_set(parent_id, set_index)

            matched_step = None
            for st in existing_steps:
                if _step_order(st) == int(step_number):
                    matched_step = st
                    break

            if matched_step is None and instruction_text is None:
                return json.dumps({"error": "'instruction_text' is required when creating a new step."})

            payload: Dict[str, Any] = {
                "Parent Item": [parent_id],
                "Step Order": step_number,
                "Set Index": effective_set
            }
            if instruction_text is not None:
                payload["Description"] = instruction_text
            if step_title:
                payload["Action"] = step_title

            if tolling_items is not None:
                entries = parse_toll_map(json.dumps(tolling_items))
                if len(entries) != len(tolling_items):
                    return json.dumps({
                        "error": "Every tolling_items entry needs an 'item_id' (canonical) or 'id' (legacy)."
                    })
                known_ids = {it.get("id") for it in _directory_rows(client, "get_items")}
                unknown = [e["item_id"] for e in entries if known_ids and e["item_id"] not in known_ids]
                if unknown:
                    return json.dumps({"error": f"tolling_items reference unknown item IDs {unknown}."})
                payload["Toll Map"] = serialize_toll_map(entries)
                child_ids: List[int] = []
                for e in entries:
                    if e["item_id"] not in child_ids:
                        child_ids.append(e["item_id"])
                payload["Child Item"] = child_ids

            if tools is not None:
                tool_entries, err = _normalize_tool_slots(client, tools)
                if err:
                    return json.dumps({"error": err})
                payload["Tool Map"] = json.dumps(tool_entries)
                payload["Tool"] = [t["id"] for t in tool_entries]

            if receiving_item is not None:
                if str(receiving_item).strip() == "":
                    payload["Action Receiving Item"] = []
                else:
                    rec = _find_item_by_pn_or_id(client, receiving_item)
                    if not rec:
                        return json.dumps({"error": f"Receiving item '{receiving_item}' not found."})
                    payload["Action Receiving Item"] = [rec["id"]]

            uploaded_photo = None
            if photo_url or photo_base64:
                current_photos = (matched_step or {}).get("photo") or (matched_step or {}).get("Photo") or []
                photos, uploaded_photo, err = _upload_to_file_field(
                    client, current_photos, photo_filename, photo_url, photo_base64, replace_photo
                )
                if err:
                    return json.dumps({"error": err})
                payload["Photo"] = photos

            if matched_step:
                step_id = matched_step["id"]
                description = payload.get("Description", matched_step.get("description") or "")
                placeholder_warnings = []
                if "Toll Map" in payload:
                    placeholder_warnings += _placeholder_shift_warnings(
                        description,
                        [p.get("id") for p in matched_step.get("part_slots") or [] if isinstance(p, dict)]
                        or [e["item_id"] for e in parse_toll_map(matched_step.get("toll_map"))],
                        [e["item_id"] for e in parse_toll_map(payload["Toll Map"])],
                        "a",
                    )
                if "Tool Map" in payload:
                    placeholder_warnings += _placeholder_shift_warnings(
                        description,
                        [t.get("id") for t in matched_step.get("tool_slots") or [] if isinstance(t, dict)],
                        [t["id"] for t in json.loads(payload["Tool Map"])],
                        "t",
                    )
                payload = _drop_unchanged_step_fields(payload, matched_step)
                if not payload:
                    return json.dumps({
                        "message": f"Step #{step_number} (ID: {step_id}) already matches; nothing to update.",
                        "updated_fields": []
                    })
                updated = client.update_instruction(step_id, payload)
                result = {
                    "message": f"Updated Step #{step_number} (ID: {step_id}) for {target.get('Part Number')}",
                    "updated_fields": sorted(payload.keys()),
                    "step": updated
                }
                if placeholder_warnings:
                    result["warnings"] = placeholder_warnings
            else:
                created = client.create_instruction(payload)
                result = {
                    "message": f"Created Step #{step_number} for {target.get('Part Number')}",
                    "step": created
                }
            if uploaded_photo:
                result["uploaded_photo"] = _file_summary(uploaded_photo)
            return json.dumps(result, indent=2)
        except Exception as e:
            logger.exception("MCP tool 'create_or_update_wi_step' failed")
            return json.dumps({"error": f"Failed to create/update WI step: {str(e)}"})

    @tool()
    @write_tool("delete_wi_step")
    def delete_wi_step(
        assembly_pn_or_id: str,
        step_number: int,
        set_index: int = 0,
        dry_run: bool = False
    ) -> str:
        """
        Delete one Work Instruction step and renumber the following steps of the same set
        (their 'Step Order' moves down by one so the sequence has no gap).

        Args:
            assembly_pn_or_id: Part Number, Full PN or Row ID of the parent assembly.
            step_number: 'Step Order' of the step to delete.
            set_index: Instruction set index (default 0, which falls back to the first existing set).
            dry_run: When true nothing is written; the response lists the delete and renumbering.
        """
        try:
            target = _find_item_by_pn_or_id(client, assembly_pn_or_id)
            if not target:
                return json.dumps({"ok": False, "error": f"Assembly '{assembly_pn_or_id}' not found."})
            effective_set, steps = _resolve_wi_set(target["id"], set_index)
            victim = next((st for st in steps if _step_order(st) == int(step_number)), None)
            if victim is None:
                return json.dumps({
                    "ok": False,
                    "error": f"Step #{step_number} not found in set {effective_set} of {target.get('Part Number')}."
                })

            client.delete_instruction_step(victim["id"])
            renumbered = []
            for st in sorted(steps, key=lambda x: _step_order(x) or 0):
                order = _step_order(st)
                if order is not None and order > int(step_number):
                    client.update_instruction(st["id"], {"Step Order": order - 1})
                    renumbered.append({"step_id": st["id"], "from": order, "to": order - 1})

            return json.dumps({
                "ok": True,
                "action": "deleted",
                "deleted_step_id": victim["id"],
                "set_index": effective_set,
                "renumbered": renumbered,
                "message": (
                    f"Deleted step #{step_number} (ID {victim['id']}) of {target.get('Part Number')} set "
                    f"{effective_set}; renumbered {len(renumbered)} following step(s)."
                )
            }, indent=2)
        except Exception as e:
            logger.exception("MCP tool 'delete_wi_step' failed")
            return json.dumps({"ok": False, "error": f"Failed to delete WI step: {str(e)}"})

    # =========================================================================
    # TOOLS - INVENTORY & STOCK REQUIREMENTS
    # =========================================================================

    @tool()
    def get_inventory_summary(part_number_or_id: str = "", target_build_qty: float = 1.0) -> str:
        """
        Calculate inventory requirements and component demand for building target quantity of an assembly.
        Reads 'Amount of Times' from assembly relations. Blackbox items stop the explosion: the blackbox
        item itself is reported in required parts, but its internal children are not exploded.

        Component Demand vs. Procurement (Purchase Kits):
        - Returns the raw component demand (every terminal child, kits exploded into their children).
        - Kit children (`purchase_kit` items exploded into their sub-parts) are expected to have no unit price;
          a $0 / 0 unit price on a kit child is by design and is NOT a data-quality problem.
        - For procurement, the purchase kit lines themselves are what get ordered (not the individual children).
          When a kit is received, its child components increment in inventory as untracked stock at their
          assembly amount.
        - To view items grouped by kit for purchasing, inspect the `purchase_kit` flag on items/BOM nodes
          or refer to the generated XLSX inventory report (`inventory_report.py`), which collapses kit children
          into their parent kit lines.

        Price semantics (stored vs. computed):
        - The stored `Price per unit` field on an item is the FULL PRICE OF ONE PURCHASE LOT, not a
          per-piece price. `Lot Size` is how many pieces that price buys (defaults to 1 when unset).
        - These two conventions are both valid and serve different purposes: full (lot) price is what gets
          paid when purchasing; per-piece price is what an assembly estimate needs.
        - Each line therefore reports BOTH, and the estimate uses the per-piece figure:
            `lot_price`   - stored full lot price (use for purchasing)
            `lot_size`    - pieces per lot
            `unit_price`  - computed `lot_price / lot_size` (use for assembly cost)
            `subtotal_cost` - `unit_price * required_quantity`
        - `total_estimated_unit_bom_cost` sums `subtotal_cost`, i.e. it is a per-piece-based estimate.
          Verify `lot_size` on high-value lines before quoting a purchasing total.

        Args:
            part_number_or_id: Part Number or Row ID of the assembly to build.
            target_build_qty: Target quantity of assemblies to produce (default 1.0).
        """
        try:
            if not part_number_or_id:
                # Return general top level items summary
                top_items = client.get_top_level_items(limit=20)
                return json.dumps({
                    "summary": "Top-level production assemblies available for build calculation",
                    "assemblies": top_items
                }, indent=2)

            target = _find_item_by_pn_or_id(client, part_number_or_id)
            if not target:
                return json.dumps({"error": f"Assembly '{part_number_or_id}' not found."})

            try:
                target_build_qty = float(target_build_qty)
            except (ValueError, TypeError):
                return json.dumps({"error": "target_build_qty must be a number."})
            if target_build_qty <= 0:
                return json.dumps({
                    "error": f"target_build_qty must be greater than 0 (got {target_build_qty:g})."
                })

            item_id = target["id"]

            # Compute requirements
            bom_rows = client._get_all_rows(client.table_bom)
            assembly_rows = client._get_all_rows(client.table_assembly)
            bom_map = {r["id"]: r for r in bom_rows}

            parent_to_children = build_children_map(assembly_rows)

            flat_requirements = {}

            def explode(current_id, current_qty):
                rels = parent_to_children.get(current_id, [])
                if not rels:
                    flat_requirements[current_id] = flat_requirements.get(current_id, 0) + current_qty
                    return

                part = bom_map.get(current_id, {})
                if bool(part.get("Blackbox", False)):
                    flat_requirements[current_id] = flat_requirements.get(current_id, 0) + current_qty
                    return

                for rel in rels:
                    explode(rel["child_id"], rel["quantity"] * current_qty)

            explode(item_id, target_build_qty)

            # Group flat requirements by Part Number to aggregate across revisions
            pn_groups = defaultdict(list)
            for cid, qty in flat_requirements.items():
                c_part = bom_map.get(cid, {})
                pn = c_part.get("Part Number")
                key = str(pn).strip() if pn else f"ID-{cid}"
                pn_groups[key].append((cid, qty, c_part))

            exploded_list = []
            total_est_cost = 0.0
            for pn_key, entries in pn_groups.items():
                sorted_entries = sorted(
                    entries,
                    key=lambda e: _lifecycle_state_rank(_extract_lifecycle_state(e[2]))
                )
                rep_cid, _, rep_part = sorted_entries[0]
                total_qty = sum(e[1] for e in entries)

                # Stored "Price per unit" is the FULL price of one purchase lot, not a
                # per-piece price (convention: full price for purchasing, per-piece for
                # assembly estimates). Expose both so the caller can choose:
                #   lot_price / lot_size -> per-piece cost used for the assembly estimate.
                raw_price = rep_part.get("Price per unit")
                try:
                    lot_price = float(raw_price) if raw_price is not None and str(raw_price).strip() != "" else 0.0
                except (ValueError, TypeError):
                    lot_price = 0.0

                raw_lot = rep_part.get("Lot Size")
                try:
                    lot_size = float(raw_lot) if raw_lot is not None and str(raw_lot).strip() != "" else 1.0
                except (ValueError, TypeError):
                    lot_size = 1.0
                if lot_size <= 0:
                    lot_size = 1.0

                p_unit = lot_price / lot_size
                subtotal = p_unit * total_qty
                total_est_cost += subtotal

                rep_name, _ = _extract_name_desc(rep_part)
                line = {
                    "part_id": rep_cid,
                    "part_number": rep_part.get("Part Number"),
                    "name": rep_name,
                    "category": rep_part.get("Category"),
                    "required_quantity": total_qty,
                    "unit_price": round(p_unit, 6),
                    "lot_price": round(lot_price, 5),
                    "lot_size": lot_size,
                    "subtotal_cost": round(subtotal, 4)
                }
                if len(entries) > 1:
                    collapsed = []
                    for e in sorted_entries:
                        fpn = e[2].get("Full PN") or (f"{e[2].get('Part Number')} Rev.{e[2].get('Revision')}" if e[2].get("Revision") else e[2].get("Part Number"))
                        if fpn and fpn not in collapsed:
                            collapsed.append(fpn)
                    line["collapsed_revisions"] = collapsed

                exploded_list.append(line)

            inv_target_name, _ = _extract_name_desc(target)
            return json.dumps({
                "assembly": {
                    "id": item_id,
                    "part_number": target.get("Part Number"),
                    "name": inv_target_name,
                    "target_build_qty": target_build_qty
                },
                "total_unique_terminal_parts": len(exploded_list),
                "total_estimated_unit_bom_cost": round(total_est_cost, 2),
                "required_parts": exploded_list
            }, indent=2)
        except Exception as e:
            logger.exception("MCP tool 'get_inventory_summary' failed")
            return json.dumps({"error": f"Failed to compute inventory summary: {str(e)}"})

    # =========================================================================
    # TOOLS - REFERENCE DATA & METADATA
    # =========================================================================

    @tool()
    def list_pn_categories() -> str:
        """
        List all defined Part Number (PN) categories. Returns a mapping of 2-digit category prefix to {name, color}.
        """
        try:
            rules = client.rules if hasattr(client, "rules") else []
            return json.dumps({"categories": rules}, indent=2)
        except Exception as e:
            logger.exception("MCP tool 'list_pn_categories' failed")
            return json.dumps({"error": f"Failed to list PN categories: {str(e)}"})

    @tool()
    def list_item_lifecycle_states() -> str:
        """
        List the authoritative item lifecycle states from the database (QI-001: Development, Released, Superseded, EOL, Obsolete).
        """
        try:
            states = client.states_map if hasattr(client, "states_map") and client.states_map else {}
            return json.dumps({"lifecycle_states": states}, indent=2)
        except Exception as e:
            logger.exception("MCP tool 'list_item_lifecycle_states' failed")
            return json.dumps({"error": f"Failed to list lifecycle states: {str(e)}"})

    @tool()
    def list_manufacturers_and_suppliers(compact: bool = True) -> str:
        """
        List all registered manufacturers and suppliers in the directory.

        Args:
            compact: Default true: file fields (Logo) are reduced to their file names, without URLs or thumbnail blocks. Pass false for the raw rows.
        """
        try:
            mfgs = client.get_manufacturers() if hasattr(client, "get_manufacturers") else []
            sups = client.get_suppliers() if hasattr(client, "get_suppliers") else []
            if compact:
                mfgs = [_strip_file_blocks(r) for r in mfgs if isinstance(r, dict)]
                sups = [_strip_file_blocks(r) for r in sups if isinstance(r, dict)]
            return json.dumps({
                "manufacturers_count": len(mfgs),
                "manufacturers": mfgs,
                "suppliers_count": len(sups),
                "suppliers": sups
            }, indent=2)
        except Exception as e:
            logger.exception("MCP tool 'list_manufacturers_and_suppliers' failed")
            return json.dumps({"error": f"Failed to list manufacturers and suppliers: {str(e)}"})

    # =========================================================================
    # TOOLS - DIRECTORY: MANUFACTURERS, SUPPLIERS & CONTACTS
    # =========================================================================

    @tool()
    def list_manufacturers(query: str = "", compact: bool = True) -> str:
        """
        List manufacturers in the directory (optionally filtered).

        Args:
            query: Optional case-insensitive substring matched against Name, Website and Notes.
            compact: Default true: file fields (Logo) are reduced to their file names, without URLs or thumbnail blocks. Pass false for the raw rows.
        """
        try:
            rows = _directory_rows(client, "get_manufacturers")
            q = (query or "").strip().lower()
            if q:
                rows = [
                    r for r in rows
                    if q in str(r.get("Name", "") or "").lower()
                    or q in str(r.get("Website", "") or "").lower()
                    or q in str(r.get("Notes", "") or "").lower()
                ]
            if compact:
                rows = [_strip_file_blocks(r) for r in rows]
            return json.dumps({"count": len(rows), "manufacturers": rows}, indent=2)
        except Exception as e:
            logger.exception("MCP tool 'list_manufacturers' failed")
            return json.dumps({"error": f"Failed to list manufacturers: {str(e)}"})

    @tool()
    @write_tool("create_manufacturer")
    def create_manufacturer(
        name: str,
        notes: str = "",
        website: str = "",
        suppliers: Optional[List[str]] = None,
        dry_run: bool = False
    ) -> str:
        """
        Create a manufacturer row in the directory.

        Args:
            name: Manufacturer name (required).
            notes: Optional free-text notes.
            website: Optional website URL.
            suppliers: Optional list of supplier names or row IDs linked in 'Suppliers' (link_row). Unresolved references are rejected rather than silently dropped.
            dry_run: When true nothing is written; the response lists the writes with a before/after diff.
        """
        try:
            clean_name = (name or "").strip()
            if not clean_name:
                return json.dumps({"error": "Manufacturer 'name' is required."})

            payload: Dict[str, Any] = {"Name": clean_name}
            if notes:
                payload["Notes"] = notes
            if website and website.strip():
                payload["Website"] = website.strip()
            if suppliers is not None:
                sup_ids, unresolved = _resolve_link_list(client, suppliers, _resolve_supplier)
                if unresolved:
                    return json.dumps({
                        "error": f"Could not resolve supplier(s) {unresolved}. 'Suppliers' is a link_row field requiring valid supplier names or IDs."
                    })
                payload["Suppliers"] = sup_ids

            created = client.create_manufacturer(payload)
            return json.dumps({
                "message": f"Successfully created manufacturer '{clean_name}'",
                "manufacturer": created
            }, indent=2)
        except Exception as e:
            logger.exception("MCP tool 'create_manufacturer' failed")
            return json.dumps({"error": f"Failed to create manufacturer: {str(e)}"})

    @tool()
    @write_tool("update_manufacturer")
    def update_manufacturer(
        manufacturer: str,
        name: Optional[str] = None,
        notes: Optional[str] = None,
        website: Optional[str] = None,
        suppliers: Optional[List[str]] = None,
        dry_run: bool = False
    ) -> str:
        """
        Update fields of an existing manufacturer.

        Args:
            manufacturer: Manufacturer name or numeric row ID of the manufacturer to update.
            name: New manufacturer name (or None to keep current).
            notes: New notes (or None to keep current).
            website: New website URL (or None to keep current).
            suppliers: New 'Suppliers' link_row list of supplier names or row IDs; pass [] or "" to clear (or None to keep current). Unresolved references are rejected.
            dry_run: When true nothing is written; the response lists the writes with a before/after diff.
        """
        try:
            mfg_row = _find_manufacturer_row(client, manufacturer)
            if not mfg_row:
                return json.dumps({"error": f"Manufacturer '{manufacturer}' not found."})
            mfg_id = mfg_row.get("id")

            payload: Dict[str, Any] = {}
            if name is not None:
                clean_name = (name or "").strip()
                if not clean_name:
                    return json.dumps({"error": "Manufacturer 'name' cannot be empty."})
                payload["Name"] = clean_name
            if notes is not None:
                payload["Notes"] = notes
            if website is not None:
                payload["Website"] = website.strip() if isinstance(website, str) else website
            if suppliers is not None:
                if isinstance(suppliers, str) and not suppliers.strip():
                    payload["Suppliers"] = []
                else:
                    sup_ids, unresolved = _resolve_link_list(client, suppliers, _resolve_supplier)
                    if unresolved:
                        return json.dumps({
                            "error": f"Could not resolve supplier(s) {unresolved}. 'Suppliers' is a link_row field requiring valid supplier names or IDs."
                        })
                    payload["Suppliers"] = sup_ids

            if not payload:
                return json.dumps({"message": "No fields provided to update.", "manufacturer": mfg_row})

            updated = client.update_manufacturer(mfg_id, payload)
            return json.dumps({
                "message": f"Successfully updated manufacturer #{mfg_id} ({mfg_row.get('Name')})",
                "updated_fields": list(payload.keys()),
                "manufacturer": updated
            }, indent=2)
        except Exception as e:
            logger.exception("MCP tool 'update_manufacturer' failed")
            return json.dumps({"error": f"Failed to update manufacturer: {str(e)}"})

    @tool()
    @write_tool("delete_manufacturer")
    def delete_manufacturer(manufacturer: str, dry_run: bool = False) -> str:
        """
        Hard-delete a manufacturer row from the directory. This is irreversible: there is no
        archive layer and no refusal gate.

        The BOM items that referenced the manufacturer are captured BEFORE the delete
        (the link_row association is unrecoverable once the row is gone) and returned as
        affected_items. 'role' is omitted: a manufacturer is not a BOM graph node, so
        child/parent has no meaning here.

        Args:
            manufacturer: Manufacturer name or numeric row ID to delete.
            dry_run: When true nothing is written; the response lists the writes with a before/after diff.
        """
        try:
            mfg_row = _find_manufacturer_row(client, manufacturer)
            if not mfg_row:
                return json.dumps({
                    "ok": False,
                    "error": f"Manufacturer '{manufacturer}' not found."
                }, indent=2)
            mfg_id = mfg_row.get("id")

            affected_items = _affected_items_for_manufacturer(client, mfg_row)

            client.delete_manufacturer(mfg_id)

            return json.dumps({
                "ok": True,
                "action": "deleted",
                "manufacturer": {"id": mfg_id, "name": mfg_row.get("Name", "")},
                "affected_items": affected_items,
                "affected_count": len(affected_items),
                "message": (
                    f"Hard-deleted manufacturer #{mfg_id} ({mfg_row.get('Name', '')}). "
                    f"{len(affected_items)} BOM item(s) referenced it and lost the link."
                )
            }, indent=2)
        except Exception as e:
            logger.exception("MCP tool 'delete_manufacturer' failed")
            return json.dumps({
                "ok": False,
                "error": f"Failed to delete manufacturer '{manufacturer}': {str(e)}"
            }, indent=2)

    @tool()
    def list_suppliers(query: str = "", compact: bool = True) -> str:
        """
        List suppliers in the directory (optionally filtered).

        Args:
            query: Optional case-insensitive substring matched against Company Name, URL and Notes.
            compact: Default true: file fields (Logo) are reduced to their file names, without URLs or thumbnail blocks. Pass false for the raw rows.
        """
        try:
            rows = _directory_rows(client, "get_suppliers")
            q = (query or "").strip().lower()
            if q:
                rows = [
                    r for r in rows
                    if q in str(r.get("Company Name", "") or "").lower()
                    or q in str(r.get("URL", "") or "").lower()
                    or q in str(r.get("Notes", "") or "").lower()
                ]
            if compact:
                rows = [_strip_file_blocks(r) for r in rows]
            return json.dumps({"count": len(rows), "suppliers": rows}, indent=2)
        except Exception as e:
            logger.exception("MCP tool 'list_suppliers' failed")
            return json.dumps({"error": f"Failed to list suppliers: {str(e)}"})

    @tool()
    @write_tool("create_supplier")
    def create_supplier(
        company_name: str,
        notes: str = "",
        online_store: bool = False,
        url: str = "",
        imports_from: Optional[List[str]] = None,
        contacts: Optional[List[str]] = None,
        dry_run: bool = False
    ) -> str:
        """
        Create a supplier row in the directory.

        Args:
            company_name: Supplier company name (required; stored in 'Company Name').
            notes: Optional free-text notes.
            online_store: Whether this supplier is an online store (boolean).
            url: Optional supplier URL.
            imports_from: Optional list of manufacturer names or row IDs linked in 'Imports From' (link_row).
            contacts: Optional list of contact names or row IDs linked in 'Contacts' (link_row).
            dry_run: When true nothing is written; the response lists the writes with a before/after diff.
        """
        try:
            clean_name = (company_name or "").strip()
            if not clean_name:
                return json.dumps({"error": "Supplier 'company_name' is required."})

            payload: Dict[str, Any] = {
                "Company Name": clean_name,
                "Online Store": bool(online_store)
            }
            if notes:
                payload["Notes"] = notes
            if url and url.strip():
                payload["URL"] = url.strip()
            if imports_from is not None:
                mfg_ids, unresolved = _resolve_link_list(client, imports_from, _resolve_manufacturer)
                if unresolved:
                    return json.dumps({
                        "error": f"Could not resolve manufacturer(s) {unresolved}. 'Imports From' is a link_row field requiring valid manufacturer names or IDs."
                    })
                payload["Imports From"] = mfg_ids
            if contacts is not None:
                contact_ids, unresolved = _resolve_link_list(client, contacts, _resolve_contact)
                if unresolved:
                    return json.dumps({
                        "error": f"Could not resolve contact(s) {unresolved}. 'Contacts' is a link_row field requiring valid contact names or IDs."
                    })
                payload["Contacts"] = contact_ids

            created = client.create_supplier(payload)
            return json.dumps({
                "message": f"Successfully created supplier '{clean_name}'",
                "supplier": created
            }, indent=2)
        except Exception as e:
            logger.exception("MCP tool 'create_supplier' failed")
            return json.dumps({"error": f"Failed to create supplier: {str(e)}"})

    @tool()
    @write_tool("update_supplier")
    def update_supplier(
        supplier: str,
        company_name: Optional[str] = None,
        notes: Optional[str] = None,
        online_store: Optional[bool] = None,
        url: Optional[str] = None,
        imports_from: Optional[List[str]] = None,
        contacts: Optional[List[str]] = None,
        dry_run: bool = False
    ) -> str:
        """
        Update fields of an existing supplier.

        Args:
            supplier: Supplier Company Name or numeric row ID of the supplier to update.
            company_name: New company name (or None to keep current).
            notes: New notes (or None to keep current).
            online_store: New online-store flag (or None to keep current).
            url: New URL (or None to keep current).
            imports_from: New 'Imports From' link_row list of manufacturer names or row IDs; pass [] or "" to clear (or None to keep current).
            contacts: New 'Contacts' link_row list of contact names or row IDs; pass [] or "" to clear (or None to keep current).
            dry_run: When true nothing is written; the response lists the writes with a before/after diff.
        """
        try:
            sup_row = _find_supplier_row(client, supplier)
            if not sup_row:
                return json.dumps({"error": f"Supplier '{supplier}' not found."})
            sup_id = sup_row.get("id")

            payload: Dict[str, Any] = {}
            if company_name is not None:
                clean_name = (company_name or "").strip()
                if not clean_name:
                    return json.dumps({"error": "Supplier 'company_name' cannot be empty."})
                payload["Company Name"] = clean_name
            if notes is not None:
                payload["Notes"] = notes
            if online_store is not None:
                payload["Online Store"] = bool(online_store)
            if url is not None:
                payload["URL"] = url.strip() if isinstance(url, str) else url
            if imports_from is not None:
                if isinstance(imports_from, str) and not imports_from.strip():
                    payload["Imports From"] = []
                else:
                    mfg_ids, unresolved = _resolve_link_list(client, imports_from, _resolve_manufacturer)
                    if unresolved:
                        return json.dumps({
                            "error": f"Could not resolve manufacturer(s) {unresolved}. 'Imports From' is a link_row field requiring valid manufacturer names or IDs."
                        })
                    payload["Imports From"] = mfg_ids
            if contacts is not None:
                if isinstance(contacts, str) and not contacts.strip():
                    payload["Contacts"] = []
                else:
                    contact_ids, unresolved = _resolve_link_list(client, contacts, _resolve_contact)
                    if unresolved:
                        return json.dumps({
                            "error": f"Could not resolve contact(s) {unresolved}. 'Contacts' is a link_row field requiring valid contact names or IDs."
                        })
                    payload["Contacts"] = contact_ids

            if not payload:
                return json.dumps({"message": "No fields provided to update.", "supplier": sup_row})

            updated = client.update_supplier(sup_id, payload)
            return json.dumps({
                "message": f"Successfully updated supplier #{sup_id} ({sup_row.get('Company Name')})",
                "updated_fields": list(payload.keys()),
                "supplier": updated
            }, indent=2)
        except Exception as e:
            logger.exception("MCP tool 'update_supplier' failed")
            return json.dumps({"error": f"Failed to update supplier: {str(e)}"})

    @tool()
    @write_tool("delete_supplier")
    def delete_supplier(supplier: str, dry_run: bool = False) -> str:
        """
        Hard-delete a supplier row from the directory. This is irreversible: there is no
        archive layer and no refusal gate.

        Before the delete, the BOM items that referenced the supplier are captured and
        returned as affected_items. Items carry a 'Manufacturer' link row, not a supplier
        one, so the affected set is every item whose manufacturer lists this supplier in
        its 'Suppliers' link (plus any item 'Supplier' link if the deployment has one).
        Also returned: the manufacturer rows and contact rows that were linked to it.
        'role' is omitted: suppliers are not BOM graph nodes.

        Args:
            supplier: Supplier Company Name or numeric row ID to delete.
            dry_run: When true nothing is written; the response lists the writes with a before/after diff.
        """
        try:
            sup_row = _find_supplier_row(client, supplier)
            if not sup_row:
                return json.dumps({
                    "ok": False,
                    "error": f"Supplier '{supplier}' not found."
                }, indent=2)
            sup_id = sup_row.get("id")

            affected_items = _affected_items_for_supplier(client, sup_row)

            linked_manufacturers = [
                {"id": m.get("id"), "name": m.get("Name", "")}
                for m in _directory_rows(client, "get_manufacturers")
                if sup_id is not None and sup_id in _linked_ids(m.get("Suppliers"))
            ]
            linked_contacts = [
                {"id": c.get("id"), "name": c.get("Name", "")}
                for c in _directory_rows(client, "get_contacts")
                if sup_id is not None and sup_id in _linked_ids(c.get("Suppliers"))
            ]

            client.delete_supplier(sup_id)

            return json.dumps({
                "ok": True,
                "action": "deleted",
                "supplier": {"id": sup_id, "name": sup_row.get("Company Name", "")},
                "affected_items": affected_items,
                "affected_count": len(affected_items),
                "affected_manufacturers": linked_manufacturers,
                "affected_contacts": linked_contacts,
                "message": (
                    f"Hard-deleted supplier #{sup_id} ({sup_row.get('Company Name', '')}). "
                    f"{len(affected_items)} BOM item(s) referenced it through their manufacturer."
                )
            }, indent=2)
        except Exception as e:
            logger.exception("MCP tool 'delete_supplier' failed")
            return json.dumps({
                "ok": False,
                "error": f"Failed to delete supplier '{supplier}': {str(e)}"
            }, indent=2)

    @tool()
    def list_contacts(supplier: str = "", active_only: bool = False, query: str = "") -> str:
        """
        List contacts in the directory (optionally filtered by supplier, active flag and text).

        Args:
            supplier: Optional supplier Company Name or row ID; only contacts linked to that supplier are returned.
            active_only: When true, only contacts with Active = true are returned.
            query: Optional case-insensitive substring matched against Name, Email and Notes.
        """
        try:
            rows = _directory_rows(client, "get_contacts")
            if supplier:
                sup_row = _find_supplier_row(client, supplier)
                if not sup_row:
                    return json.dumps({"error": f"Supplier '{supplier}' not found."})
                sup_id = sup_row.get("id")
                rows = [c for c in rows if sup_id in _linked_ids(c.get("Suppliers"))]
            if active_only:
                rows = [c for c in rows if bool(c.get("Active"))]
            q = (query or "").strip().lower()
            if q:
                rows = [
                    c for c in rows
                    if q in str(c.get("Name", "") or "").lower()
                    or q in str(c.get("Email", "") or "").lower()
                    or q in str(c.get("Notes", "") or "").lower()
                ]
            return json.dumps({"count": len(rows), "contacts": rows}, indent=2)
        except Exception as e:
            logger.exception("MCP tool 'list_contacts' failed")
            return json.dumps({"error": f"Failed to list contacts: {str(e)}"})

    @tool()
    @write_tool("create_contact")
    def create_contact(
        name: str,
        email: str = "",
        phone: str = "",
        active: bool = True,
        notes: str = "",
        suppliers: Optional[List[str]] = None,
        dry_run: bool = False
    ) -> str:
        """
        Create a contact row in the directory.

        Args:
            name: Contact full name (required).
            email: Optional email address.
            phone: Optional phone number (stored in 'Phone number').
            active: Whether the contact is active (default true).
            notes: Optional free-text notes.
            suppliers: Optional list of supplier Company Names or row IDs linked in 'Suppliers' (link_row). Unresolved references are rejected.
            dry_run: When true nothing is written; the response lists the writes with a before/after diff.
        """
        try:
            clean_name = (name or "").strip()
            if not clean_name:
                return json.dumps({"error": "Contact 'name' is required."})

            payload: Dict[str, Any] = {"Name": clean_name, "Active": bool(active)}
            if email and email.strip():
                payload["Email"] = email.strip()
            if phone and str(phone).strip():
                payload["Phone number"] = str(phone).strip()
            if notes:
                payload["Notes"] = notes
            if suppliers is not None:
                sup_ids, unresolved = _resolve_link_list(client, suppliers, _resolve_supplier)
                if unresolved:
                    return json.dumps({
                        "error": f"Could not resolve supplier(s) {unresolved}. 'Suppliers' is a link_row field requiring valid supplier names or IDs."
                    })
                payload["Suppliers"] = sup_ids

            created = client.create_contact(payload)
            return json.dumps({
                "message": f"Successfully created contact '{clean_name}'",
                "contact": created
            }, indent=2)
        except Exception as e:
            logger.exception("MCP tool 'create_contact' failed")
            return json.dumps({"error": f"Failed to create contact: {str(e)}"})

    @tool()
    @write_tool("update_contact")
    def update_contact(
        contact: str,
        name: Optional[str] = None,
        email: Optional[str] = None,
        phone: Optional[str] = None,
        active: Optional[bool] = None,
        notes: Optional[str] = None,
        suppliers: Optional[List[str]] = None,
        dry_run: bool = False
    ) -> str:
        """
        Update fields of an existing contact.

        Args:
            contact: Contact Name or numeric row ID of the contact to update.
            name: New contact name (or None to keep current).
            email: New email (or None to keep current).
            phone: New phone number (or None to keep current).
            active: New active flag (or None to keep current).
            notes: New notes (or None to keep current).
            suppliers: New 'Suppliers' link_row list of supplier names or row IDs; pass [] or "" to clear (or None to keep current).
            dry_run: When true nothing is written; the response lists the writes with a before/after diff.
        """
        try:
            contact_row = _find_contact_row(client, contact)
            if not contact_row:
                return json.dumps({"error": f"Contact '{contact}' not found."})
            contact_id = contact_row.get("id")

            payload: Dict[str, Any] = {}
            if name is not None:
                clean_name = (name or "").strip()
                if not clean_name:
                    return json.dumps({"error": "Contact 'name' cannot be empty."})
                payload["Name"] = clean_name
            if email is not None:
                payload["Email"] = email.strip() if isinstance(email, str) else email
            if phone is not None:
                payload["Phone number"] = str(phone).strip() if phone is not None else ""
            if active is not None:
                payload["Active"] = bool(active)
            if notes is not None:
                payload["Notes"] = notes
            if suppliers is not None:
                if isinstance(suppliers, str) and not suppliers.strip():
                    payload["Suppliers"] = []
                else:
                    sup_ids, unresolved = _resolve_link_list(client, suppliers, _resolve_supplier)
                    if unresolved:
                        return json.dumps({
                            "error": f"Could not resolve supplier(s) {unresolved}. 'Suppliers' is a link_row field requiring valid supplier names or IDs."
                        })
                    payload["Suppliers"] = sup_ids

            if not payload:
                return json.dumps({"message": "No fields provided to update.", "contact": contact_row})

            updated = client.update_contact(contact_id, payload)
            return json.dumps({
                "message": f"Successfully updated contact #{contact_id} ({contact_row.get('Name')})",
                "updated_fields": list(payload.keys()),
                "contact": updated
            }, indent=2)
        except Exception as e:
            logger.exception("MCP tool 'update_contact' failed")
            return json.dumps({"error": f"Failed to update contact: {str(e)}"})

    @tool()
    @write_tool("delete_contact")
    def delete_contact(contact: str, dry_run: bool = False) -> str:
        """
        Hard-delete a contact row from the directory. This is irreversible: there is no
        archive layer and no refusal gate.

        Contacts are not referenced by BOM items (they attach to suppliers, and items link
        manufacturers), so affected_items is empty and affected_count is 0. The supplier
        rows that were linked to the contact are captured before the delete and returned in
        affected_suppliers. 'role' is omitted: contacts are not BOM graph nodes.

        Args:
            contact: Contact Name or numeric row ID to delete.
            dry_run: When true nothing is written; the response lists the writes with a before/after diff.
        """
        try:
            contact_row = _find_contact_row(client, contact)
            if not contact_row:
                return json.dumps({
                    "ok": False,
                    "error": f"Contact '{contact}' not found."
                }, indent=2)
            contact_id = contact_row.get("id")

            affected_suppliers = [
                {"id": s.get("id"), "name": s.get("Company Name", "")}
                for s in _directory_rows(client, "get_suppliers")
                if contact_id is not None and contact_id in _linked_ids(s.get("Contacts"))
            ]

            client.delete_contact(contact_id)

            return json.dumps({
                "ok": True,
                "action": "deleted",
                "contact": {"id": contact_id, "name": contact_row.get("Name", "")},
                "affected_items": [],
                "affected_count": 0,
                "affected_suppliers": affected_suppliers,
                "message": (
                    f"Hard-deleted contact #{contact_id} ({contact_row.get('Name', '')}). "
                    f"No BOM item references contacts; {len(affected_suppliers)} supplier(s) were linked."
                )
            }, indent=2)
        except Exception as e:
            logger.exception("MCP tool 'delete_contact' failed")
            return json.dumps({
                "ok": False,
                "error": f"Failed to delete contact '{contact}': {str(e)}"
            }, indent=2)

    # =========================================================================
    # TOOLS - APPROVED MANUFACTURERS (QI-001 D-07)
    # =========================================================================

    _APPROVED_STATUSES = ("Approved", "Alternate", "Not approved")

    @tool()
    def list_approved_manufacturers(part_number_or_id: str) -> str:
        """
        List the approved-manufacturer rows for one item revision.

        A row records one approved manufacturer and its MPN for a specific item revision,
        plus the suppliers that source it. The legacy item fields 'Manufacturer' and
        'External Part Number' are read-only during the QI-001 migration.

        Args:
            part_number_or_id: Item Part Number, Full PN or row ID.
        """
        try:
            item = _find_item_by_pn_or_id(client, part_number_or_id)
            if not item:
                return json.dumps({"error": f"Item '{part_number_or_id}' not found."})
            rows = client.get_approved_manufacturers(item["id"])
            return json.dumps({
                "item": {
                    "id": item["id"],
                    "full_pn": item.get("Full PN"),
                    "part_number": item.get("Part Number"),
                    "revision": item.get("Revision"),
                },
                "count": len(rows),
                "approved_manufacturers": rows,
            }, indent=2, default=str)
        except Exception as e:
            logger.exception("MCP tool 'list_approved_manufacturers' failed")
            return json.dumps({"error": f"Failed to list approved manufacturers: {str(e)}"})

    @tool()
    @write_tool("add_approved_manufacturer")
    def add_approved_manufacturer(
        part_number_or_id: str,
        manufacturer: str,
        mpn: str = "",
        suppliers: Optional[List[Any]] = None,
        status: str = "Approved",
        evaluation_reference: str = "",
        source_url: str = "",
        dry_run: bool = False
    ) -> str:
        """
        Approve a manufacturer (and its MPN) for a specific item revision.

        Args:
            part_number_or_id: Item Part Number, Full PN or row ID.
            manufacturer: Manufacturer name or row ID.
            mpn: The manufacturer's full ordering code, including suffixes.
            suppliers: One or more supplier names or row IDs that source this MPN.
            status: Approved (default), Alternate or Not approved.
            evaluation_reference: Certificate/test-lab reference for critical components.
            source_url: Manufacturer product page for this MPN.
            dry_run: When true nothing is written; the response previews the write.
        """
        try:
            item = _find_item_by_pn_or_id(client, part_number_or_id)
            if not item:
                return json.dumps({"error": f"Item '{part_number_or_id}' not found."})
            mfg_ids = _resolve_manufacturer(client, manufacturer)
            if not mfg_ids:
                return json.dumps({"error": f"Could not resolve manufacturer '{manufacturer}'."})
            canonical_status = next((s for s in _APPROVED_STATUSES if s.lower() == str(status).strip().lower()), None)
            if canonical_status is None:
                return json.dumps({"error": f"Invalid status '{status}'. Must be one of: {', '.join(_APPROVED_STATUSES)}."})
            supplier_ids, unresolved = _resolve_link_list(client, suppliers or [], _resolve_supplier)
            if unresolved:
                return json.dumps({"error": f"Could not resolve supplier(s): {unresolved}."})

            wanted_mpn = str(mpn or "").strip().lower()
            for row in client.get_approved_manufacturers(item["id"]):
                same_mfg = any(
                    (v.get("id") if isinstance(v, dict) else v) == mfg_ids[0]
                    for v in (row.get("Manufacturer") or [])
                )
                if same_mfg and str(row.get("MPN") or "").strip().lower() == wanted_mpn:
                    return json.dumps({
                        "error": "This item already has that manufacturer and MPN.",
                        "existing_row_id": row.get("id"),
                    })

            payload = {
                "Name": f"{item.get('Full PN') or item.get('Part Number')} / {manufacturer} / {mpn}".strip(" /"),
                "Item": [item["id"]],
                "Manufacturer": mfg_ids,
                "MPN": str(mpn or "").strip(),
                "Suppliers": supplier_ids,
                "Status": canonical_status,
                "Evaluation reference": str(evaluation_reference or "").strip(),
                "Source URL": str(source_url or "").strip(),
            }
            created = client.create_approved_manufacturer(payload)
            return json.dumps({
                "ok": True,
                "message": f"Approved {manufacturer} for {item.get('Full PN') or item.get('Part Number')}.",
                "approved_manufacturer": created,
            }, indent=2, default=str)
        except Exception as e:
            logger.exception("MCP tool 'add_approved_manufacturer' failed")
            return json.dumps({"error": f"Failed to add approved manufacturer: {str(e)}"})

    @tool()
    @write_tool("update_approved_manufacturer")
    def update_approved_manufacturer(
        row_id: str,
        mpn: Optional[str] = None,
        suppliers: Optional[List[Any]] = None,
        status: Optional[str] = None,
        evaluation_reference: Optional[str] = None,
        source_url: Optional[str] = None,
        dry_run: bool = False
    ) -> str:
        """
        Update one approved-manufacturer row (by its row ID).

        Args:
            row_id: Approved Manufacturers row ID.
            mpn: New manufacturer ordering code.
            suppliers: Replacement supplier list (empty list clears).
            status: Approved, Alternate or Not approved.
            evaluation_reference: Certificate/test-lab reference.
            source_url: Manufacturer product page.
            dry_run: When true nothing is written; the response previews the write.
        """
        payload: Dict[str, Any] = {}
        if mpn is not None:
            payload["MPN"] = str(mpn).strip()
        if suppliers is not None:
            supplier_ids, unresolved = _resolve_link_list(client, suppliers, _resolve_supplier)
            if unresolved:
                return json.dumps({"error": f"Could not resolve supplier(s): {unresolved}."})
            payload["Suppliers"] = supplier_ids
        if status is not None:
            canonical_status = next((s for s in _APPROVED_STATUSES if s.lower() == str(status).strip().lower()), None)
            if canonical_status is None:
                return json.dumps({"error": f"Invalid status '{status}'. Must be one of: {', '.join(_APPROVED_STATUSES)}."})
            payload["Status"] = canonical_status
        if evaluation_reference is not None:
            payload["Evaluation reference"] = str(evaluation_reference).strip()
        if source_url is not None:
            payload["Source URL"] = str(source_url).strip()
        if not payload:
            return json.dumps({"message": "No fields provided to update."})
        try:
            updated = client.update_approved_manufacturer(row_id, payload)
            return json.dumps({
                "ok": True,
                "message": f"Updated approved manufacturer #{row_id}.",
                "updated_fields": list(payload),
                "approved_manufacturer": updated,
            }, indent=2, default=str)
        except Exception as e:
            logger.exception("MCP tool 'update_approved_manufacturer' failed")
            return json.dumps({"error": f"Failed to update approved manufacturer: {str(e)}"})

    # =========================================================================
    # TOOLS - UNITS, UNIT CONFIGURATION & UNIT EVENTS (QI-001 D-16)
    # =========================================================================

    _UNIT_TYPES = ("X", "P", "C", "D", "S", "R")
    _UNIT_STATUSES = ("In build", "In test", "At test lab", "Delivered", "Returned", "Retired")
    _UNIT_EVENT_TYPES = ("build", "test", "rework", "repair", "software update",
                         "refurbishment", "shipment", "return", "cut-in")

    def _parse_date(value: Any, field: str) -> tuple[Optional[date], Optional[str]]:
        if value is None or str(value).strip() == "":
            return None, None
        try:
            return date.fromisoformat(str(value).strip()), None
        except ValueError:
            return None, f"Invalid {field} {value!r}: use YYYY-MM-DD."

    @tool()
    @write_tool("create_unit")
    def create_unit(
        item: str,
        type: str,
        alias: str = "",
        assigned_date: Optional[str] = None,
        status: str = "In build",
        location_owner: str = "",
        parent_unit: Optional[str] = None,
        replaces: Optional[str] = None,
        dry_run: bool = False
    ) -> str:
        """
        Create a serialized unit of an item revision and generate its serial number.

        Serial format is <T>YYDDD-NNNN: T is the type letter, YY/DDD the assigned date, and
        NNNN the next number of that type and day.

        Args:
            item: Part Number, Full PN or row ID of the product/serialized subassembly.
            type: X, P, C, D, S or R. Fixed after creation.
            alias: Legacy or friendly number (e.g. '0004').
            assigned_date: YYYY-MM-DD; defaults to today and must match the serial's date part.
            status: In build (default), In test, At test lab, Delivered, Returned, Retired.
            location_owner: ERA, test lab name or customer.
            parent_unit: Serial number or row ID of the unit this one is fitted to.
            replaces: Serial number or row ID of the unit this one replaces.
            dry_run: When true nothing is written; the response previews the write.
        """
        unit_type = str(type).strip().upper()
        if unit_type not in _UNIT_TYPES:
            return json.dumps({"error": f"Invalid type '{type}'. Must be one of {list(_UNIT_TYPES)}."})
        if status not in _UNIT_STATUSES:
            return json.dumps({"error": f"Invalid status '{status}'. Must be one of {list(_UNIT_STATUSES)}."})
        try:
            target = _find_item_by_pn_or_id(client, item)
            if not target:
                return json.dumps({"error": f"Item '{item}' not found."})
            assigned, date_err = _parse_date(assigned_date, "assigned_date")
            if date_err:
                return json.dumps({"error": date_err})
            assigned = assigned or date.today()
            serial = _next_unit_serial(client.get_units(), unit_type, assigned)
            parent = None
            if parent_unit:
                parent = _resolve_unit(client, parent_unit)
                if not parent:
                    return json.dumps({"error": f"Parent unit '{parent_unit}' not found."})
            replaced = None
            if replaces:
                replaced = _resolve_unit(client, replaces)
                if not replaced:
                    return json.dumps({"error": f"Replaced unit '{replaces}' not found."})
            payload = {
                "Name": serial,
                "Serial number": serial,
                "Type": unit_type,
                "Alias": str(alias or "").strip(),
                "Item": [target["id"]],
                "Assigned date": assigned.isoformat(),
                "Status": status,
                "Location / owner": str(location_owner or "").strip(),
                "Parent unit": [parent["id"]] if parent else [],
                "Replaces": [replaced["id"]] if replaced else [],
            }
            created = client.create_unit(payload)
            return json.dumps({
                "ok": True,
                "serial_number": serial,
                "assigned_date": assigned.isoformat(),
                "unit": created,
            }, indent=2, default=str)
        except Exception as e:
            logger.exception("MCP tool 'create_unit' failed")
            return json.dumps({"error": f"Failed to create unit: {str(e)}"})

    @tool()
    def get_unit(sn: str) -> str:
        """
        Read one unit with its configuration as built and its current configuration.

        'configuration_as_built' is the set of configuration rows valid on the unit's
        Assigned date; 'configuration_current' is the set still valid today.

        Args:
            sn: Serial number (or numeric row ID / alias) of the unit.
        """
        try:
            unit = _resolve_unit(client, sn)
            if not unit:
                return json.dumps({"error": f"Unit '{sn}' not found."})
            rows = client.get_unit_configurations(unit["id"])
            assigned, _ = _parse_date(unit.get("Assigned date"), "Assigned date")
            as_of = assigned or date.today()
            today = date.today()

            def valid_on(row, day):
                start, _ = _parse_date(row.get("Valid from"), "Valid from")
                end, _ = _parse_date(row.get("Valid to"), "Valid to")
                if start and start > day:
                    return False
                if end and end < day:
                    return False
                return True

            as_built = [r for r in rows if valid_on(r, as_of)]
            current = [r for r in rows if valid_on(r, today)]
            return json.dumps({
                "unit": unit,
                "configuration_as_built": as_built,
                "configuration_current": current,
                "events": client.get_unit_events(unit["id"]),
            }, indent=2, default=str)
        except Exception as e:
            logger.exception("MCP tool 'get_unit' failed")
            return json.dumps({"error": f"Failed to read unit: {str(e)}"})

    @tool()
    @write_tool("add_unit_configuration")
    def add_unit_configuration(
        unit: str,
        item: str,
        serial: str = "",
        software_version: str = "",
        deviation: str = "",
        valid_from: Optional[str] = None,
        valid_to: Optional[str] = None,
        dry_run: bool = False
    ) -> str:
        """
        Add one row to a unit's configuration history.

        Rows are never overwritten: a change closes the previous row with Valid to and adds
        a new row. Valid from defaults to today; Valid to must not be before Valid from.

        Args:
            unit: Serial number or row ID of the unit.
            item: Part Number, Full PN or row ID of the main assembly/part.
            serial: Serial / manufacturer SN / lot of this configuration item.
            software_version: YYYY.MM.DD; category 60 items only.
            deviation: Any approved deviation from the released design.
            valid_from: YYYY-MM-DD (default today).
            valid_to: YYYY-MM-DD (optional; empty means still current).
            dry_run: When true nothing is written; the response previews the write.
        """
        try:
            unit_row = _resolve_unit(client, unit)
            if not unit_row:
                return json.dumps({"error": f"Unit '{unit}' not found."})
            item_row = _find_item_by_pn_or_id(client, item)
            if not item_row:
                return json.dumps({"error": f"Item '{item}' not found."})
            if software_version:
                if not str(item_row.get("Part Number") or "").startswith("60-"):
                    return json.dumps({"error": "'software_version' is only valid for category 60 (Software) items."})
                sw_err = software_version_error(software_version)
                if sw_err:
                    return json.dumps({"error": sw_err})
            start, start_err = _parse_date(valid_from, "valid_from")
            end, end_err = _parse_date(valid_to, "valid_to")
            if start_err or end_err:
                return json.dumps({"error": start_err or end_err})
            start = start or date.today()
            if end and end < start:
                return json.dumps({"error": "valid_to must not be before valid_from."})
            full_pn = item_row.get("Full PN") or item_row.get("Part Number")
            payload = {
                "Name": f"{unit_row.get('Serial number') or unit_row.get('Name')} / {full_pn}",
                "Unit": [unit_row["id"]],
                "Item": [item_row["id"]],
                "Serial / manufacturer SN / lot": str(serial or "").strip(),
                "Software version": str(software_version or "").strip(),
                "Deviation": str(deviation or "").strip(),
                "Valid from": start.isoformat(),
                "Valid to": end.isoformat() if end else None,
            }
            created = client.create_unit_configuration(payload)
            return json.dumps({"ok": True, "configuration": created}, indent=2, default=str)
        except Exception as e:
            logger.exception("MCP tool 'add_unit_configuration' failed")
            return json.dumps({"error": f"Failed to add unit configuration: {str(e)}"})

    @tool()
    @write_tool("add_unit_event")
    def add_unit_event(
        unit: str,
        type: str,
        date: Optional[str] = None,
        description: str = "",
        author: str = "",
        reference: str = "",
        dry_run: bool = False
    ) -> str:
        """
        Append one event to a unit's history.

        Args:
            unit: Serial number or row ID of the unit.
            type: build, test, rework, repair, software update, refurbishment, shipment,
                  return or cut-in.
            date: YYYY-MM-DD (default today).
            description: What happened.
            author: Who recorded it.
            reference: Test report, PR, etc.
            dry_run: When true nothing is written; the response previews the write.
        """
        if type not in _UNIT_EVENT_TYPES:
            return json.dumps({"error": f"Invalid event type '{type}'. Must be one of {list(_UNIT_EVENT_TYPES)}."})
        try:
            unit_row = _resolve_unit(client, unit)
            if not unit_row:
                return json.dumps({"error": f"Unit '{unit}' not found."})
            when, date_err = _parse_date(date, "date")
            if date_err:
                return json.dumps({"error": date_err})
            when = when or datetime.now().date()
            payload = {
                "Name": f"{unit_row.get('Serial number') or unit_row.get('Name')} / {type} / {when.isoformat()}",
                "Unit": [unit_row["id"]],
                "Date": when.isoformat(),
                "Type": type,
                "Description": description or "",
                "Author": author or "",
                "Reference": reference or "",
            }
            created = client.create_unit_event(payload)
            return json.dumps({"ok": True, "event": created}, indent=2, default=str)
        except Exception as e:
            logger.exception("MCP tool 'add_unit_event' failed")
            return json.dumps({"error": f"Failed to add unit event: {str(e)}"})

    @tool()
    def list_units(filter: str = "", status: str = "", type: str = "", limit: int = 100) -> str:
        """
        List units with optional text and enum filters.

        Args:
            filter: Case-insensitive substring over serial, alias, item and location/owner.
            status: Exact unit status.
            type: Exact unit type (X/P/C/D/S/R).
            limit: Maximum rows (default 100).
        """
        try:
            try:
                limit = max(1, min(int(limit), 200))
            except (TypeError, ValueError):
                limit = 100
            needle = (filter or "").strip().lower()
            out = []
            for row in client.get_units():
                if status and str(row.get("Status") or "") != status:
                    continue
                if type and str(row.get("Type") or "") != type:
                    continue
                blob = " ".join(str(row.get(k) or "") for k in (
                    "Serial number", "Alias", "Location / owner", "Name",
                )).lower()
                if needle and needle not in blob:
                    continue
                out.append(row)
                if len(out) >= limit:
                    break
            return json.dumps({"count": len(out), "units": out}, indent=2, default=str)
        except Exception as e:
            logger.exception("MCP tool 'list_units' failed")
            return json.dumps({"error": f"Failed to list units: {str(e)}"})

    # =========================================================================
    # TOOLS - FILE ATTACHMENTS (DATASHEETS, IMAGES, LOGOS)
    # =========================================================================

    def _check_item_file_field(field: str) -> Optional[str]:
        if field not in _ITEM_FILE_FIELDS:
            return f"Invalid field '{field}'. Must be one of {list(_ITEM_FILE_FIELDS)}."
        return None

    def _match_file(files: Any, file_name: str) -> Optional[Dict[str, Any]]:
        wanted = (file_name or "").strip()
        for f in files or []:
            if isinstance(f, dict) and wanted and wanted in (f.get("name"), f.get("visible_name")):
                return f
        return None

    @tool()
    def list_item_files(part_number_or_id: str) -> str:
        """
        List the files attached to an item's 'Datasheet' and 'Image' fields: visible name,
        stored name, size, MIME type, upload date and URL (no thumbnail blocks).

        Args:
            part_number_or_id: Part Number, Full PN or Row ID of the item.
        """
        try:
            item = _find_item_by_pn_or_id(client, part_number_or_id)
            if not item:
                return json.dumps({"error": f"Item '{part_number_or_id}' not found."})
            return json.dumps({
                "item": {"id": item.get("id"), "full_pn": item.get("Full PN")},
                **{
                    field: [_file_summary(f) for f in (item.get(field) or []) if isinstance(f, dict)]
                    for field in _ITEM_FILE_FIELDS
                }
            }, indent=2)
        except Exception as e:
            logger.exception("MCP tool 'list_item_files' failed")
            return json.dumps({"error": f"Failed to list item files: {str(e)}"})

    @tool()
    @write_tool("upload_item_file")
    def upload_item_file(
        part_number_or_id: str,
        field: str,
        filename: str = "",
        source_url: Optional[str] = None,
        file_base64: Optional[str] = None,
        replace: bool = False,
        dry_run: bool = False
    ) -> str:
        """
        Attach a file to an item's 'Datasheet' or 'Image' field. Pass exactly one of source_url
        (Baserow downloads the public URL itself) or file_base64. The file is appended to the
        field unless replace is true. Images uploaded as base64 are normalized to PNG.

        Args:
            part_number_or_id: Part Number, Full PN or Row ID of the item.
            field: 'Datasheet' or 'Image'.
            filename: Name shown for the file. Defaults to the last part of source_url; required with file_base64.
            source_url: Public URL of the file (e.g. a manufacturer PDF).
            file_base64: Base64-encoded file content.
            replace: When true the new file replaces every file currently in the field.
            dry_run: When true nothing is uploaded or written; the response lists the planned writes.
        """
        try:
            err = _check_item_file_field(field)
            if err:
                return json.dumps({"error": err})
            item = _find_item_by_pn_or_id(client, part_number_or_id)
            if not item:
                return json.dumps({"error": f"Item '{part_number_or_id}' not found."})
            files, uploaded, err = _upload_to_file_field(
                client, item.get(field), filename, source_url, file_base64, replace
            )
            if err:
                return json.dumps({"error": err})
            client.update_item(item["id"], {field: files})
            return json.dumps({
                "ok": True,
                "message": f"Attached '{files[-1]['visible_name']}' to {field} of {item.get('Full PN') or item.get('Part Number')}.",
                "file": {**_file_summary(uploaded), "visible_name": files[-1]["visible_name"]},
                "field_file_count": len(files)
            }, indent=2)
        except Exception as e:
            logger.exception("MCP tool 'upload_item_file' failed")
            return json.dumps({"error": f"Failed to upload item file: {str(e)}"})

    @tool()
    @write_tool("remove_item_file")
    def remove_item_file(part_number_or_id: str, field: str, file_name: str, dry_run: bool = False) -> str:
        """
        Detach one file from an item's 'Datasheet' or 'Image' field.

        Args:
            part_number_or_id: Part Number, Full PN or Row ID of the item.
            field: 'Datasheet' or 'Image'.
            file_name: The file's visible name or stored name (see list_item_files).
            dry_run: When true nothing is written; the response shows the field before and after.
        """
        try:
            err = _check_item_file_field(field)
            if err:
                return json.dumps({"error": err})
            item = _find_item_by_pn_or_id(client, part_number_or_id)
            if not item:
                return json.dumps({"error": f"Item '{part_number_or_id}' not found."})
            current = [f for f in (item.get(field) or []) if isinstance(f, dict)]
            victim = _match_file(current, file_name)
            if victim is None:
                return json.dumps({
                    "error": f"No file '{file_name}' in {field}. Present: {[f.get('visible_name') for f in current]}."
                })
            remaining = [
                {"name": f["name"], "visible_name": f.get("visible_name")}
                for f in current if f is not victim
            ]
            client.update_item(item["id"], {field: remaining})
            return json.dumps({
                "ok": True,
                "message": f"Removed '{victim.get('visible_name')}' from {field} of {item.get('Full PN') or item.get('Part Number')}.",
                "remaining": [f["visible_name"] for f in remaining]
            }, indent=2)
        except Exception as e:
            logger.exception("MCP tool 'remove_item_file' failed")
            return json.dumps({"error": f"Failed to remove item file: {str(e)}"})

    @tool()
    def download_item_file(
        part_number_or_id: str,
        file_name: str,
        as_text: bool = True,
        max_bytes: int = _DOWNLOAD_DEFAULT_MAX_BYTES
    ) -> str:
        """
        Read a file attached to an item (Datasheet or Image).

        With as_text (default) a PDF is returned as extracted text (capped at about 60k characters)
        and text files as text; other types fall back to base64. With as_text=false the raw
        content is returned as base64. Files larger than max_bytes are refused rather than cut.

        Args:
            part_number_or_id: Part Number, Full PN or Row ID of the item.
            file_name: The file's visible name or stored name (see list_item_files).
            as_text: Extract text from PDFs / text files instead of returning base64 (default true).
            max_bytes: Size limit for the download (default 2,000,000 bytes).
        """
        import base64
        try:
            item = _find_item_by_pn_or_id(client, part_number_or_id)
            if not item:
                return json.dumps({"error": f"Item '{part_number_or_id}' not found."})
            found = None
            for field in _ITEM_FILE_FIELDS:
                found = _match_file(item.get(field), file_name)
                if found:
                    break
            if not found or not found.get("url"):
                names = [f.get("visible_name") for fld in _ITEM_FILE_FIELDS for f in (item.get(fld) or []) if isinstance(f, dict)]
                return json.dumps({"error": f"No file '{file_name}' on this item. Present: {names}."})
            size = found.get("size")
            if isinstance(size, int) and size > max_bytes:
                return json.dumps({
                    "error": f"'{found.get('visible_name')}' is {size} bytes, above max_bytes={max_bytes}. Raise max_bytes to read it."
                })
            content, truncated = client.download_file(found["url"], max_bytes)
            if truncated:
                return json.dumps({"error": f"'{found.get('visible_name')}' is larger than max_bytes={max_bytes}."})

            mime = found.get("mime_type") or ""
            result: Dict[str, Any] = {"file": _file_summary(found)}
            is_pdf = mime == "application/pdf" or str(found.get("name", "")).lower().endswith(".pdf")
            try:
                from pypdf import PdfReader
            except ImportError:
                PdfReader = None
            if as_text and is_pdf and PdfReader is None:
                result["note"] = "PDF text extraction is unavailable (pypdf not installed); returning base64."
            if as_text and is_pdf and PdfReader is not None:
                import io
                reader = PdfReader(io.BytesIO(content))
                text = "\n\n".join((page.extract_text() or "") for page in reader.pages)
                result.update({
                    "encoding": "text",
                    "page_count": len(reader.pages),
                    "text_truncated": len(text) > _DOWNLOAD_TEXT_MAX_CHARS,
                    "content": text[:_DOWNLOAD_TEXT_MAX_CHARS],
                })
            elif as_text and mime.startswith("text/"):
                text = content.decode("utf-8", errors="replace")
                result.update({
                    "encoding": "text",
                    "text_truncated": len(text) > _DOWNLOAD_TEXT_MAX_CHARS,
                    "content": text[:_DOWNLOAD_TEXT_MAX_CHARS],
                })
            else:
                result.update({"encoding": "base64", "content": base64.b64encode(content).decode("ascii")})
            return json.dumps(result, indent=2)
        except Exception as e:
            logger.exception("MCP tool 'download_item_file' failed")
            return json.dumps({"error": f"Failed to download item file: {str(e)}"})

    @tool()
    @write_tool("upload_directory_logo")
    def upload_directory_logo(
        kind: str,
        name_or_id: str,
        filename: str = "",
        source_url: Optional[str] = None,
        file_base64: Optional[str] = None,
        replace: bool = True,
        dry_run: bool = False
    ) -> str:
        """
        Set the 'Logo' of a manufacturer or supplier. Pass exactly one of source_url or file_base64.

        Args:
            kind: 'manufacturer' or 'supplier'.
            name_or_id: Manufacturer Name / supplier Company Name, or the row ID.
            filename: Name shown for the file. Defaults to the last part of source_url; required with file_base64.
            source_url: Public URL of the logo image.
            file_base64: Base64-encoded image content.
            replace: Default true: the new logo replaces the current one. False appends it.
            dry_run: When true nothing is uploaded or written; the response lists the planned writes.
        """
        try:
            k = (kind or "").strip().lower()
            if k == "manufacturer":
                row = _find_manufacturer_row(client, name_or_id)
                label = row.get("Name") if row else None
            elif k == "supplier":
                row = _find_supplier_row(client, name_or_id)
                label = row.get("Company Name") if row else None
            else:
                return json.dumps({"error": "kind must be 'manufacturer' or 'supplier'."})
            if not row:
                return json.dumps({"error": f"{k.capitalize()} '{name_or_id}' not found."})
            files, uploaded, err = _upload_to_file_field(
                client, row.get("Logo"), filename, source_url, file_base64, replace
            )
            if err:
                return json.dumps({"error": err})
            if k == "manufacturer":
                client.update_manufacturer(row["id"], {"Logo": files})
            else:
                client.update_supplier(row["id"], {"Logo": files})
            return json.dumps({
                "ok": True,
                "message": f"Set logo '{files[-1]['visible_name']}' on {k} '{label}'.",
                "file": {**_file_summary(uploaded), "visible_name": files[-1]["visible_name"]}
            }, indent=2)
        except Exception as e:
            logger.exception("MCP tool 'upload_directory_logo' failed")
            return json.dumps({"error": f"Failed to upload logo: {str(e)}"})

    # =========================================================================
    # TOOLS - CHANGE AUDIT LOG & REVERT
    # =========================================================================

    @tool()
    def list_changes(limit: int = 20, tool: str = "", part_number_or_id: str = "") -> str:
        """
        List recent writes made through this MCP server, newest first. Every write tool call is
        recorded once in an append-only audit log with a change_id, the tool arguments and the
        before/after value of each field it wrote.

        Args:
            limit: Maximum entries to return (default 20).
            tool: Optional tool-name filter (e.g. 'update_item').
            part_number_or_id: Optional filter: only changes that wrote this item's row.
        """
        try:
            entries = mcp_write_guard.read_audit_log()
            reverted = {e.get("reverts"): e.get("change_id") for e in entries if e.get("reverts")}
            row_filter = None
            if part_number_or_id:
                it = _find_item_by_pn_or_id(client, part_number_or_id)
                if not it:
                    return json.dumps({"error": f"Item '{part_number_or_id}' not found."})
                row_filter = it["id"]
            out = []
            for e in reversed(entries):
                if e.get("reverts"):
                    continue
                if tool and e.get("tool") != tool:
                    continue
                if row_filter is not None and not any(
                    w.get("table") == str(getattr(client, "table_bom", "")) and row_filter in (w.get("row_id"), w.get("new_row_id"))
                    for w in e.get("writes", [])
                ):
                    continue
                summary = mcp_write_guard.summarize_entry(e)
                summary["reverted_by"] = reverted.get(e.get("change_id"))
                out.append(summary)
                if len(out) >= max(1, int(limit)):
                    break
            return json.dumps({
                "audit_log": mcp_write_guard.audit_log_path(),
                "count": len(out),
                "changes": out
            }, indent=2, default=str)
        except Exception as e:
            logger.exception("MCP tool 'list_changes' failed")
            return json.dumps({"error": f"Failed to list changes: {str(e)}"})

    @tool()
    def revert_change(change_id: str, confirm: bool = False) -> str:
        """
        Undo one logged change (see list_changes) without a full backup restore. Field updates
        get their before values back, created rows are deleted, and a revision is unwound (parent
        edges re-pointed to the old row, the new row and its copied child edges deleted, old state
        restored). Deleted rows cannot be brought back this way; those writes are reported as skipped.
        Changes made after this one to the same fields are overwritten by the before values.

        Args:
            change_id: The change_id returned by the write tool or shown by list_changes.
            confirm: Must be true to write. Without it the tool only shows what it would undo.
        """
        try:
            entries = mcp_write_guard.read_audit_log()
            entry = next((e for e in entries if e.get("change_id") == change_id and not e.get("reverts")), None)
            if entry is None:
                return json.dumps({"ok": False, "error": f"Change '{change_id}' not found in the audit log."})
            already = next((e for e in entries if e.get("reverts") == change_id), None)
            if already is not None:
                return json.dumps({"ok": False, "error": f"Change '{change_id}' was already reverted by {already.get('change_id')}."})
            if confirm is not True:
                return json.dumps({
                    "ok": False,
                    "requires_confirmation": True,
                    "change": mcp_write_guard.summarize_entry(entry),
                    "message": "Pass confirm=True to undo these writes."
                }, indent=2, default=str)
            result = mcp_write_guard.revert_entry(raw_client, entry)
            revert_id = f"rev_{change_id}"
            mcp_write_guard.mark_reverted(change_id, revert_id, result)
            return json.dumps({
                "ok": not result["skipped"] or bool(result["reverted"]),
                "action": "reverted",
                "change_id": change_id,
                "revert_change_id": revert_id,
                **result
            }, indent=2, default=str)
        except Exception as e:
            logger.exception("MCP tool 'revert_change' failed")
            return json.dumps({"ok": False, "error": f"Failed to revert change '{change_id}': {str(e)}"})

    # =========================================================================
    # TOOLS - BACKUP & RESTORE MANAGEMENT
    # =========================================================================

    @tool()
    def list_backups() -> str:
        """
        List all available Baserow database backup archives.

        Read-only operation. Returns a list of backup archives sorted with newest first,
        including backup ID, creation timestamp, file size in bytes, and a summary of row/table
        counts when available.
        """
        try:
            raw_backups = backup_manager.list_backups()
            backups = []
            for b in raw_backups:
                b_id = b.get("backup_id") or b.get("id") or ""
                created = b.get("created") or b.get("timestamp") or b.get("created_at_display") or ""

                size_bytes = b.get("size_bytes")
                if size_bytes is None and isinstance(b.get("metrics"), dict):
                    size_bytes = b["metrics"].get("archive_size_bytes")
                if size_bytes is None:
                    size_bytes = b.get("size", 0)

                entry = {
                    "id": b_id,
                    "created": created,
                    "size_bytes": size_bytes or 0,
                }

                summary = b.get("summary")
                metrics = b.get("metrics")
                if not summary and isinstance(metrics, dict):
                    total_rows = metrics.get("total_rows_count")
                    total_tables = metrics.get("total_tables_count")
                    if total_rows is None and "table_row_counts" in metrics and isinstance(metrics["table_row_counts"], dict):
                        total_rows = sum(metrics["table_row_counts"].values())
                    if total_tables is None and "table_row_counts" in metrics and isinstance(metrics["table_row_counts"], dict):
                        total_tables = len(metrics["table_row_counts"])

                    if total_rows is not None and total_tables is not None:
                        summary = f"{total_rows} rows across {total_tables} tables"
                    elif total_rows is not None:
                        summary = f"{total_rows} rows"

                if summary is not None and str(summary).strip():
                    entry["summary"] = str(summary).strip()

                backups.append(entry)

            return json.dumps({
                "ok": True,
                "count": len(backups),
                "backups": backups
            }, indent=2)
        except Exception as e:
            logger.exception("MCP tool 'list_backups' failed")
            return json.dumps({
                "ok": False,
                "error": f"Failed to list backups: {str(e)}"
            }, indent=2)

    @tool()
    def create_backup(
        backup_type: str = "manual",
        custom_note: str = ""
    ) -> str:
        """
        Create a full ZIP archive backup of the ERA BaseRow database.

        Archives all database tables, downloads file/photo attachments, computes metrics,
        and saves the archive to the backups directory. The Baserow URL and credentials come
        from the server's environment only; they are never tool arguments.

        Args:
            backup_type: Backup type tag (e.g. 'manual', 'daily', 'safety_pre_restore'). Defaults to 'manual'.
            custom_note: Optional note or description attached to the backup manifest.
        """
        try:
            res = backup_manager.create_backup(
                backup_type=backup_type,
                custom_note=custom_note
            )
            if not isinstance(res, dict):
                return json.dumps({
                    "ok": False,
                    "error": "Backup manager returned invalid response."
                }, indent=2)

            if res.get("ok") is False or "error" in res:
                return json.dumps({
                    "ok": False,
                    "error": res.get("error", "Backup creation failed.")
                }, indent=2)

            backup_id = res.get("backup_id") or res.get("id") or ""
            size_bytes = 0
            if isinstance(res.get("metrics"), dict):
                size_bytes = res["metrics"].get("archive_size_bytes", 0)
            if not size_bytes:
                size_bytes = res.get("size_bytes", 0)

            return json.dumps({
                "ok": True,
                "action": "created",
                "backup_id": backup_id,
                "size_bytes": size_bytes,
                "message": f"Backup '{backup_id}' created successfully ({size_bytes} bytes)."
            }, indent=2)
        except Exception as e:
            logger.exception("MCP tool 'create_backup' failed")
            return json.dumps({
                "ok": False,
                "error": f"Failed to create backup: {str(e)}"
            }, indent=2)

    @tool()
    def restore_backup(backup_id: str, confirm: bool = False) -> str:
        """
        Restore the ERA BaseRow database from a previously created backup archive.

        WARNING: DESTRUCTIVE OPERATION.
        Restoring a backup permanently overwrites live database tables and relations with the contents of the archive.
        Any live modifications made since the backup was taken will be lost.
        This tool requires explicit confirmation: you MUST set confirm=True to proceed with the restoration.
        If confirm is not True, the restoration will NOT be executed.

        Args:
            backup_id: The ID of the backup archive to restore (e.g. 'backup_2026-09-21_12-00-00_manual').
            confirm: Safety confirmation flag. Must be explicitly True to execute the restore. Defaults to False.
        """
        try:
            clean_backup_id = str(backup_id).strip() if backup_id else ""
            if not clean_backup_id:
                return json.dumps({
                    "ok": False,
                    "error": "Missing backup_id. You must specify the backup ID to restore."
                }, indent=2)

            if confirm is not True:
                return json.dumps({
                    "ok": False,
                    "error": f"Confirmation required. Restoring backup '{clean_backup_id}' will overwrite live Baserow database tables and data. Pass confirm=True to proceed.",
                    "requires_confirmation": True
                }, indent=2)

            res = backup_manager.restore_backup(clean_backup_id)
            if isinstance(res, dict) and (res.get("ok") is False or res.get("success") is False or "error" in res):
                return json.dumps({
                    "ok": False,
                    "error": res.get("error", f"Failed to restore backup '{clean_backup_id}'.")
                }, indent=2)

            return json.dumps({
                "ok": True,
                "action": "restored",
                "backup_id": clean_backup_id,
                "message": f"Successfully restored backup '{clean_backup_id}'."
            }, indent=2)
        except Exception as e:
            logger.exception("MCP tool 'restore_backup' failed")
            return json.dumps({
                "ok": False,
                "error": f"Failed to restore backup '{clean_backup_id}': {str(e)}"
            }, indent=2)

    # =========================================================================
    # RESOURCES
    # =========================================================================

    @server.resource("era://items/{part_number}")
    def item_resource(part_number: str) -> str:
        """Provides direct JSON metadata for an item by Part Number."""
        return get_item_details(part_number)

    @server.resource("era://bom/{part_number}")
    def bom_resource(part_number: str) -> str:
        """Provides direct JSON BOM hierarchy tree for an assembly."""
        return get_bom_tree(part_number)

    @server.resource("era://wi/{part_number}")
    def wi_resource(part_number: str) -> str:
        """Provides direct JSON Work Instructions for an assembly."""
        return get_work_instructions(part_number)

    @server.resource("era://inventory/{part_number}")
    def inventory_resource(part_number: str) -> str:
        """Provides direct JSON inventory requirement explosion for an assembly."""
        return get_inventory_summary(part_number)

    @server.resource("era://categories")
    def categories_resource() -> str:
        """Provides list of PN category configurations."""
        return list_pn_categories()

    @server.resource("era://states")
    def states_resource() -> str:
        """Provides list of item lifecycle states."""
        return list_item_lifecycle_states()

    # =========================================================================
    # PROMPTS
    # =========================================================================

    @server.prompt()
    def audit_bom_balance(part_number: str) -> str:
        """
        Interactive audit prompt to verify BOM equilibrium and diagnose tolling discrepancies for an assembly.
        """
        return (
            f"Please conduct an in-depth BOM balance audit for assembly '{part_number}'.\n"
            f"1. Use the `audit_bom_balance` tool to inspect child components and Work Instruction tolling.\n"
            f"2. Identify any over-tolled or under-tolled parts.\n"
            f"3. Verify whether all instruction steps include required assembly photos.\n"
            f"4. Recommend specific step modifications to restore full BOM equilibrium."
        )

    @server.prompt()
    def create_assembly_wi(part_number: str) -> str:
        """
        Prompt template to guide authoring standard operating Work Instructions for an assembly.
        """
        return (
            f"Please assist in creating or refining Work Instructions for assembly '{part_number}'.\n"
            f"1. Call `get_bom_tree` or `get_item_details` to understand all sub-components and fasteners.\n"
            f"2. Draft logical, step-by-step assembly instructions covering prep, mechanical mounting, wiring/routing, and QA test.\n"
            f"3. Allocate the appropriate tolling quantities per step using `create_or_update_wi_step`.\n"
            f"4. Run `audit_bom_balance` to guarantee zero component leakage."
        )

    # The SDK drops arguments a tool does not declare, so a misspelt parameter (or one from a
    # stale client-side schema) used to look like "No fields provided to update". Reject them.
    sdk_call_tool = server.call_tool

    async def call_tool_rejecting_unknown_args(name, arguments, context=None):
        principal = principal_for_tool_call(context)
        denial = auth.mcp_tool_denial(principal, name, arguments, mcp_write_guard.read_audit_log)
        if denial and server._tool_manager.get_tool(name) is not None:
            logger.info("MCP tool %s refused for %s (role %s)", name, principal.label, principal.role)
            registered = server._tool_manager.get_tool(name)
            return registered.fn_metadata.convert_result(json.dumps({"error": denial}))
        allowed = tool_params.get(name)
        unknown = sorted(set(arguments or {}) - allowed) if allowed is not None else []
        if unknown:
            registered = server._tool_manager.get_tool(name)
            return registered.fn_metadata.convert_result(json.dumps({
                "error": (
                    f"Unknown argument(s) {unknown} for tool '{name}'. Valid arguments: {sorted(allowed)}. "
                    "If the valid list looks different from your tool schema, your client's tool list is "
                    "stale: reconnect the MCP server to refresh it."
                )
            }))
        user_token = mcp_write_guard.set_current_user(principal.label)
        try:
            return await sdk_call_tool(name, arguments, context)
        finally:
            mcp_write_guard.reset_current_user(user_token)

    server.call_tool = call_tool_rejecting_unknown_args

    return server


# =============================================================================
# RUNNER HELPERS
# =============================================================================

def create_mcp_sse_app(
    server: MCPServer,
    host: str = "127.0.0.1",
    auth_token: Optional[str] = None,
    enable_dns_rebinding_protection: bool = False
) -> Starlette:
    """
    Creates and configures the Starlette SSE application with authentication middleware.
    """
    token = auth_token if auth_token is not None else os.getenv("MCP_AUTH_TOKEN", "")
    sec = TransportSecuritySettings(enable_dns_rebinding_protection=enable_dns_rebinding_protection)
    starlette_app = server.sse_app(
        host=host,
        transport_security=sec
    )
    if token and token.strip():
        starlette_app.add_middleware(MCPAuthMiddleware, token=token.strip())
    _log_auth_state(token)
    _install_token_redaction()
    return starlette_app


def create_mcp_app(
    server: MCPServer,
    host: str = "127.0.0.1",
    auth_token: Optional[str] = None,
    enable_dns_rebinding_protection: bool = False
) -> Starlette:
    """
    Creates a unified Starlette application hosting both SSE and StreamableHTTP transports.
    Also hosts health endpoints.
    """
    global _legacy_mcp_token
    token = auth_token if auth_token is not None else os.getenv("MCP_AUTH_TOKEN", "")
    _legacy_mcp_token = (token or "").strip()
    sec = TransportSecuritySettings(enable_dns_rebinding_protection=enable_dns_rebinding_protection)
    _log_auth_state(token)
    _install_token_redaction()

    sse = server.sse_app(host=host, transport_security=sec)
    streamable = server.streamable_http_app(streamable_http_path="/mcp", transport_security=sec, host=host)

    from starlette.routing import Mount, Route
    from starlette.responses import PlainTextResponse

    async def health(request):
        return PlainTextResponse("OK")

    # Merge routes rather than nesting Mount("/") twice: the first mount would
    # otherwise capture every path and /mcp would never be reached.
    sse_paths = {getattr(r, "path", None) for r in sse.routes}
    merged_routes = list(sse.routes)
    for r in streamable.routes:
        if getattr(r, "path", None) not in sse_paths:
            merged_routes.append(r)
    merged_routes.append(Route("/health", health))
    


    import contextlib

    @contextlib.asynccontextmanager
    async def unified_lifespan(app):
        # The streamable app needs its session-manager lifespan; the SSE app has none.
        async with streamable.router.lifespan_context(streamable):
            yield

    unified_app = Starlette(routes=merged_routes, lifespan=unified_lifespan)

    # Flattening the routes into a new Starlette app drops the middleware that
    # sse_app() installed -- notably the SDK's AuthenticationMiddleware, which is
    # what populates scope["user"]. Without it the SDK's RequireAuthMiddleware
    # rejects every request with 401 "Authentication required", even when a
    # valid token is presented.
    # Re-apply them, preserving outer->inner order (add_middleware prepends).
    for m in reversed(sse.user_middleware):
        unified_app.add_middleware(m.cls, **m.kwargs)

    unified_app.add_middleware(MCPAuthMiddleware, token=token, resource_metadata_url=None)
    
    from starlette.middleware.cors import CORSMiddleware
    unified_app.add_middleware(
        CORSMiddleware,
        allow_origin_regex=".*",
        allow_methods=["GET", "POST", "OPTIONS", "HEAD", "DELETE"],
        allow_headers=["*"],
        expose_headers=["WWW-Authenticate", "Mcp-Session-Id", "Content-Type"],
        max_age=86400,
    )
    return unified_app


def run_mcp_stdio(client: Optional[BaserowClient] = None) -> None:
    """Runs the MCP server over standard input/output (stdio transport)."""
    server = create_mcp_server(client)
    server.run(transport="stdio")


def run_mcp_sse(
    host: str = "127.0.0.1",
    port: int = 8001,
    client: Optional[BaserowClient] = None,
    auth_token: Optional[str] = None
) -> None:
    """Runs the unified MCP server (SSE and StreamableHTTP) with authentication support."""
    import uvicorn
    server = create_mcp_server(client)

    app = create_mcp_app(
        server, 
        host=host, 
        auth_token=auth_token
    )

    config = uvicorn.Config(
        app,
        host=host,
        port=port,
        log_level=server.settings.log_level.lower(),
    )
    uvicorn_server = uvicorn.Server(config)
    asyncio.run(uvicorn_server.serve())


def start_mcp_background(
    host: str = "127.0.0.1",
    port: int = 8001,
    client: Optional[BaserowClient] = None,
    auth_token: Optional[str] = None
) -> threading.Thread:
    """
    Starts the unified MCP server in a background daemon thread.
    Returns the started Thread object.
    """
    def _runner():
        run_mcp_sse(host=host, port=port, client=client, auth_token=auth_token)

    thread = threading.Thread(
        target=_runner,
        name="ERA-MCP-Server-Thread",
        daemon=True
    )
    thread.start()
    logger.info(f"ERA MCP Server (SSE+StreamableHTTP) started in background on http://{host}:{port}")
    return thread
