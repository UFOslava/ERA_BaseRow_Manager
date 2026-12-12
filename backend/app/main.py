import logging
import io
import requests
import os
from flask import Flask, Response, g, jsonify, request, send_file
from flask_cors import CORS
from app.baserow_client import BaserowClient, row_cache_scope
from app import mcp_write_guard
from app import auth
from app import revision_assessment
from app.mcp_write_guard import GuardedClient
from app.baserow_init import (
    get_auth_status_summary,
    discover_baserow_schema,
    save_auth_configuration,
    combine_url_and_port,
    resolve_baserow_secrets,
    parse_url_and_port
)
from app.logger import setup_logging, get_log_level, set_log_level, get_active_log_info

logger = logging.getLogger(__name__)


class RowCacheMiddleware:
    """
    Runs each request in one row-cache scope, so a Baserow table is fetched at most once per
    request until the request writes. Background threads started by a request (the problem
    scanner) and streamed response bodies run outside the scope and read live data.
    """

    def __init__(self, wsgi_app):
        self.wsgi_app = wsgi_app

    def __call__(self, environ, start_response):
        with row_cache_scope():
            return self.wsgi_app(environ, start_response)


_AUDITED_METHODS = ("POST", "PUT", "PATCH", "DELETE")

# POST routes that only read or test, and so are not audit-logged.
_NOT_AUDITED = {
    ("POST", "/api/auth/test"),
    ("POST", "/api/bom/scan/rescan"),
    ("POST", "/api/bom/production-requirements/recalculate"),
    ("POST", "/api/bom/items/<int:item_id>/instruction-sets/<int:set_index>/export-wi"),
}


def _audit_args():
    """The request's arguments for its audit entry: URL parameters, query, JSON body, file names."""
    args = dict(request.view_args or {})
    if request.args:
        args["query"] = request.args.to_dict()
    body = request.get_json(silent=True)
    if body is not None:
        args["body"] = body
    elif request.form:
        args["form"] = request.form.to_dict()
    if request.files:
        args["files"] = [f.filename for f in request.files.values()]
    return args


def create_app(db_path=None):
    setup_logging()
    logger.info("Starting up Flask application")
    app = Flask(__name__)
    auth_config = auth.AuthConfig.from_env()
    if auth_config.enabled:
        # Behind the HTTPS front door the UI and the API share one origin; no other site may call in.
        CORS(app, origins=[auth_config.public_url], expose_headers=["Content-Disposition"])
    else:
        CORS(app, expose_headers=["Content-Disposition"])
    # Sign-in and the per-request role check run before anything else (including the audit scope).
    auth.init_app(app, config=auth_config)

    @app.after_request
    def add_header(response):
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
        return response

    # Web UI writes go through the same guard as MCP writes, so each one lands in the audit log
    # (via="ui") with a change_id, its before/after values and the signed-in user.
    raw_client = BaserowClient()
    client = GuardedClient(raw_client)

    @app.before_request
    def open_ui_audit_scope():
        if request.method not in _AUDITED_METHODS or not request.path.startswith("/api/"):
            return None
        rule = request.url_rule.rule if request.url_rule is not None else request.path
        if (request.method, rule) in _NOT_AUDITED:
            return None
        g.ui_audit_token = mcp_write_guard.start_ui_scope(f"{request.method} {rule}", _audit_args())
        return None

    @app.after_request
    def close_ui_audit_scope(response):
        token = g.pop("ui_audit_token", None)
        if token is not None:
            change_id = mcp_write_guard.finish_ui_scope(token, response.status_code,
                                                        user=auth.current_principal().label)
            if change_id:
                response.headers["X-ERA-Change-Id"] = change_id
        return response

    @app.teardown_request
    def drop_ui_audit_scope(exc):
        # Only reached with a token left when the view raised and after_request did not run.
        token = g.pop("ui_audit_token", None)
        if token is not None:
            mcp_write_guard.finish_ui_scope(token, 500, user=auth.current_principal().label)

    def is_auth_configured():
        return bool(client.token and str(client.token).strip() and client.table_bom)

    # Path resolution for WI export configurations and templates
    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    wi_templates_dir = os.path.join(base_dir, "wi_templates")
    wi_config_path = os.path.join(base_dir, "wi_export_config.json")
    os.makedirs(wi_templates_dir, exist_ok=True)

    def limit_tree_nodes(tree, limit):
        count = 0
        
        def traverse(node):
            nonlocal count
            if count >= limit:
                return None
            
            count += 1
            new_node = {k: v for k, v in node.items() if k != 'children'}
            
            new_children = []
            if 'children' in node:
                for child in node['children']:
                    child_res = traverse(child)
                    if child_res is not None:
                        new_children.append(child_res)
                    else:
                        break
            new_node['children'] = new_children
            return new_node

        result = []
        for root in tree:
            root_res = traverse(root)
            if root_res is not None:
                result.append(root_res)
            else:
                break
        return result

    @app.route('/api/bom/uom', methods=['GET'])
    def get_uoms():
        try:
            data = client.get_uoms()
            return jsonify(data), 200
        except Exception as e:
            logger.error(f"Error fetching UOMs: {e}")
            return jsonify({'error': str(e)}), 500

    @app.route('/api/bom/tree', methods=['GET'])
    def get_bom_tree():
        try:
            logger.trace("GET /api/bom/tree requested")
            if not is_auth_configured():
                return jsonify({"error": "Baserow configuration is incomplete. Please configure authentication in Settings.", "auth_incomplete": True}), 503
            limit = min(int(request.args.get('limit', 10000)), 10000)
            tree = client.get_bom_tree()
            truncated_tree = limit_tree_nodes(tree, limit)
            return jsonify(truncated_tree)
        except Exception as e:
            logger.exception("Error getting BOM tree")
            return jsonify({"error": str(e)}), 500

    @app.route('/api/bom/top-level', methods=['GET'])
    def get_top_level_items():
        try:
            state = request.args.get('state', None)
            offset = int(request.args.get('offset', 0))
            limit = min(int(request.args.get('limit', 50)), 200)
            result = client.get_top_level_items(state=state, offset=offset, limit=limit)
            return jsonify(result)
        except Exception as e:
            logger.exception("Error getting top-level items")
            return jsonify({"error": str(e)}), 500


    @app.route('/api/bom/items', methods=['GET'])
    def get_items():
        try:
            search = request.args.get('search', '').strip()
            limit = min(int(request.args.get('limit', 10000)), 10000)
            logger.trace("GET /api/bom/items requested")

            if search and len(search) >= 3:
                items = client.search_items(search, limit)
            else:
                items = client.get_items()
                if limit:
                    items = items[:limit]
            # Every request runs in a row cache scope, so these full-table reads are not repeated.
            try:
                from app.tbd import tbd_by_id
                tbd_flags = tbd_by_id(
                    raw_client._get_all_rows(raw_client.table_bom),
                    raw_client._get_all_rows(raw_client.table_assembly),
                )
            except Exception:
                logger.exception("Could not work out TBD flags for the item list")
                tbd_flags = {}

            result = [{
                "id": item["id"],
                "Part Number": item.get("Part Number"),
                "Revision": item.get("Revision"),
                "Item description": item.get("Item description") or item.get("Description"),
                "Image": item.get("Image", []),
                "External PN": item.get("External PN") or item.get("External Part Number"),
                "Notes": item.get("Notes"),
                "Search helper": item.get("Search helper") or item.get("Search Helper"),
                "Manufacturer": item.get("Manufacturer", []),
                "State": item.get("State"),
                "Full PN": item.get("Full PN"),
                "Purchase UoM": item.get("Purchase UoM", []),
                "Consumption UoM": item.get("Consumption UoM", []),
                "tbd": tbd_flags.get(item["id"]) if isinstance(tbd_flags, dict) else None,
            } for item in items]
            return jsonify(result)
        except Exception as e:
            logger.exception("Error getting items")
            return jsonify({"error": str(e)}), 500

    @app.route('/api/bom/items', methods=['POST'])
    def create_item():
        try:
            data = request.json or {}
            prefix = data.get("prefix")
            description = data.get("description")
            if not prefix:
                return jsonify({"error": "Missing prefix"}), 400
            new_item = client.create_item(prefix, description)
            return jsonify(new_item)
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route('/api/bom/items/<int:item_id>', methods=['GET'])
    def get_item(item_id):
        try:
            item = client.get_item(item_id)
            return jsonify(item)
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route('/api/bom/items/<int:item_id>/export', methods=['GET'])
    def export_item_excel(item_id):
        try:
            import openpyxl
            from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
            from openpyxl.drawing.image import Image as OpenpyxlImage
            from PIL import Image as PILImage

            from app.tbd import tbd_by_id
            item = client.get_item(item_id)
            contained_items = item.get("contained_items", [])
            tbd_flags = tbd_by_id(
                raw_client._get_all_rows(raw_client.table_bom),
                raw_client._get_all_rows(raw_client.table_assembly),
            )
            tbd_fill = PatternFill(start_color="FFF2CC", end_color="FFF2CC", fill_type="solid")
            tbd_lines = 0
            
            # Create Workbook
            wb = openpyxl.Workbook()
            ws = wb.active
            ws.title = "BOM Components"
            
            # Grid lines visible
            ws.views.sheetView[0].showGridLines = True
            
            # Styles
            font_family = "Segoe UI"
            header_font = Font(name=font_family, size=11, bold=True, color="FFFFFF")
            header_fill = PatternFill(start_color="1F4E78", end_color="1F4E78", fill_type="solid") # Dark Blue
            header_align = Alignment(horizontal="center", vertical="center", wrap_text=True)
            
            data_font = Font(name=font_family, size=10)
            data_align_center = Alignment(horizontal="center", vertical="center")
            data_align_left = Alignment(horizontal="left", vertical="center")
            data_align_right = Alignment(horizontal="right", vertical="center")
            
            thin_border = Border(
                left=Side(style='thin', color='D9D9D9'),
                right=Side(style='thin', color='D9D9D9'),
                top=Side(style='thin', color='D9D9D9'),
                bottom=Side(style='thin', color='D9D9D9')
            )
            
            # Column widths
            ws.column_dimensions['A'].width = 12  # Image
            ws.column_dimensions['B'].width = 18  # ERA PN & Revision
            ws.column_dimensions['C'].width = 16  # External PN
            ws.column_dimensions['D'].width = 40  # Description
            ws.column_dimensions['E'].width = 18  # Quantity
            ws.column_dimensions['F'].width = 14  # Price
            ws.column_dimensions['G'].width = 14  # Subtotal
            
            # Set headers
            headers = ["Image", "ERA PN & Rev", "External PN", "Description", "Quantity", "Price", "Subtotal"]
            ws.append(headers)
            ws.row_dimensions[1].height = 28
            
            for col_idx in range(1, 8):
                cell = ws.cell(row=1, column=col_idx)
                cell.font = header_font
                cell.fill = header_fill
                cell.alignment = header_align
                cell.border = thin_border
                
            row_num = 2
            total_price_sum = 0.0
            has_any_price = False
            
            for child in contained_items:
                ws.row_dimensions[row_num].height = 45  # make room for image thumbnail
                
                # Format Quantity (length or PCB designator in parentheses)
                qty = child.get("quantity")
                length = child.get("length")
                pcb_symbol = child.get("pcb_symbol")
                
                qty_label = ""
                try:
                    qty_val = float(qty) if qty is not None and qty != "" else None
                except (ValueError, TypeError):
                    qty_val = None
                    
                try:
                    len_val = float(length) if length is not None and length != "" else None
                except (ValueError, TypeError):
                    len_val = None
                    
                if len_val is not None and len_val > 0:
                    if qty_val is not None:
                        qty_label = f"{int(qty_val) if qty_val.is_integer() else qty_val} ({int(len_val) if len_val.is_integer() else len_val}mm)"
                    else:
                        qty_label = f"({int(len_val) if len_val.is_integer() else len_val}mm)"
                elif pcb_symbol:
                    if qty_val is not None:
                        qty_label = f"{int(qty_val) if qty_val.is_integer() else qty_val} ({pcb_symbol})"
                    else:
                        qty_label = f"({pcb_symbol})"
                else:
                    if qty_val is not None:
                        qty_label = str(int(qty_val) if qty_val.is_integer() else qty_val)
                    else:
                        qty_label = ""
                
                # Price parsing
                price_raw = child.get("price")
                price_val = None
                if price_raw is not None and price_raw != "":
                    try:
                        price_val = float(price_raw)
                    except (ValueError, TypeError):
                        price_val = None
                # 0 is "not known yet", never "free" (see app/tbd.py)
                if price_val is not None and price_val <= 0:
                    price_val = None
                price_tbd = bool(tbd_flags.get(child.get("id"), {}).get("price"))
                
                # ERA PN & Rev
                full_pn = child.get("Full PN") or child.get("part_number") or ""
                rev = child.get("revision") or ""
                if not child.get("Full PN") and rev:
                    full_pn = f"{full_pn} Rev.{rev}"
                    
                external_pn = child.get("external_pn") or ""
                description = child.get("description") or ""
                
                # Write text columns
                ws.cell(row=row_num, column=2, value=full_pn)      # Col B
                ws.cell(row=row_num, column=3, value=external_pn)  # Col C
                ws.cell(row=row_num, column=4, value=description)  # Col D
                ws.cell(row=row_num, column=5, value=qty_label)    # Col E
                
                # Alignments
                ws.cell(row=row_num, column=2).alignment = data_align_center
                ws.cell(row=row_num, column=3).alignment = data_align_center
                ws.cell(row=row_num, column=4).alignment = data_align_left
                ws.cell(row=row_num, column=5).alignment = data_align_center
                
                # Write Price and Subtotal
                if price_val is not None:
                    ws.cell(row=row_num, column=6, value=price_val)
                    ws.cell(row=row_num, column=6).number_format = "$#,##0.00"
                    ws.cell(row=row_num, column=6).alignment = data_align_right
                    
                    # Subtotal calculation
                    q_factor = qty_val if qty_val is not None else 1.0
                    subtotal_val = price_val * q_factor
                    ws.cell(row=row_num, column=7, value=subtotal_val)
                    ws.cell(row=row_num, column=7).number_format = "$#,##0.00"
                    ws.cell(row=row_num, column=7).alignment = data_align_right
                    
                    total_price_sum += subtotal_val
                    has_any_price = True
                elif price_tbd:
                    tbd_lines += 1
                    for col_idx in (6, 7):
                        ws.cell(row=row_num, column=col_idx, value="TBD")
                        ws.cell(row=row_num, column=col_idx).alignment = data_align_center
                        ws.cell(row=row_num, column=col_idx).fill = tbd_fill
                else:
                    ws.cell(row=row_num, column=6, value="N/A")
                    ws.cell(row=row_num, column=6).alignment = data_align_center
                    ws.cell(row=row_num, column=7, value="N/A")
                    ws.cell(row=row_num, column=7).alignment = data_align_center
                    
                # Borders
                for col_idx in range(1, 8):
                    ws.cell(row=row_num, column=col_idx).font = data_font
                    ws.cell(row=row_num, column=col_idx).border = thin_border
                    
                # Image download and embedding
                images = child.get("Image", [])
                if images and isinstance(images, list):
                    img_url = images[0].get("url")
                    if img_url:
                        try:
                            # Fetch image
                            img_resp = requests.get(img_url, timeout=5)
                            if img_resp.status_code == 200:
                                img_data = io.BytesIO(img_resp.content)
                                pil_img = PILImage.open(img_data)
                                pil_img.thumbnail((45, 45))
                                
                                # Save to in-memory PNG
                                png_data = io.BytesIO()
                                pil_img.save(png_data, format="PNG")
                                png_data.seek(0)
                                
                                xl_img = OpenpyxlImage(png_data)
                                xl_img.anchor = f"A{row_num}"
                                ws.add_image(xl_img)
                        except Exception as e:
                            logger.error(f"Failed to embed image for child in export: {e}")
                            
                row_num += 1
                
            # Add Total Row
            ws.row_dimensions[row_num].height = 24
            
            # Border style for total row: top thin, bottom double
            double_bottom = Border(
                top=Side(style='thin', color='000000'),
                bottom=Side(style='double', color='000000')
            )
            
            total_label = "Total Sum"
            if tbd_lines:
                total_label = f"Total Sum (incomplete: {tbd_lines} {'line' if tbd_lines == 1 else 'lines'} with TBD price)"
            total_label_cell = ws.cell(row=row_num, column=4, value=total_label)
            total_label_cell.font = Font(name=font_family, size=10, bold=True)
            total_label_cell.alignment = Alignment(horizontal="right", vertical="center")
            total_label_cell.border = double_bottom
            
            total_val_cell = ws.cell(row=row_num, column=7)
            if has_any_price:
                total_val_cell.value = total_price_sum
                total_val_cell.number_format = "$#,##0.00"
                total_val_cell.alignment = data_align_right
            else:
                total_val_cell.value = "N/A"
                total_val_cell.alignment = data_align_center
                
            total_val_cell.font = Font(name=font_family, size=10, bold=True)
            total_val_cell.border = double_bottom
            
            # Empty border columns for the rest of total row
            for col_idx in [1, 2, 3, 5, 6]:
                ws.cell(row=row_num, column=col_idx).border = double_bottom
                
            # Save workbook to memory
            output = io.BytesIO()
            wb.save(output)
            output.seek(0)
            
            part_number = item.get("Part Number", "BOM")
            revision = item.get("Revision", "")
            filename = f"BOM_Export_{part_number}"
            if revision:
                filename += f"_Rev_{revision}"
            filename += ".xlsx"
            
            return send_file(
                output,
                mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                as_attachment=True,
                download_name=filename
            )
        except Exception as e:
            logger.exception("Error exporting BOM to Excel")
            return jsonify({"error": str(e)}), 500

    # ---- TBD prices and manufacturers: the list to work through ----
    @app.route('/api/bom/tbd', methods=['GET'])
    def get_tbd_items():
        try:
            from app.tbd import tbd_summary
            bom_rows = raw_client._get_all_rows(raw_client.table_bom)
            assembly_rows = raw_client._get_all_rows(raw_client.table_assembly)
            return jsonify(tbd_summary(bom_rows, assembly_rows))
        except Exception as e:
            logger.exception("Error listing TBD items")
            return jsonify({"error": str(e)}), 500

    # ---- Production requirements: how much of each item the production targets need ----
    from app.production_requirements import get_requirements
    app.extensions["era_requirements_client"] = raw_client

    @app.route('/api/bom/items/<int:item_id>/production-requirements', methods=['GET'])
    def get_item_production_requirements(item_id):
        try:
            return jsonify(get_requirements().for_item(item_id, raw_client))
        except Exception as e:
            logger.exception("Error reading production requirements")
            return jsonify({"error": str(e)}), 500

    @app.route('/api/bom/production-targets', methods=['GET'])
    def get_production_targets():
        try:
            return jsonify(get_requirements().summary(raw_client))
        except Exception as e:
            logger.exception("Error reading production targets")
            return jsonify({"error": str(e)}), 500

    @app.route('/api/bom/production-targets', methods=['POST'])
    def save_production_targets():
        """Set the items' Production Target field (an audited item edit).
        Body: {"item_id", "quantity"} sets one target (0 removes it), or
        {"targets": [{"item_id", "quantity"}]} replaces the whole list (targets left out are cleared)."""
        from app.production_requirements import TARGET_FIELD, parse_quantity
        try:
            body = request.get_json(silent=True) or {}
            reqs = get_requirements()
            if isinstance(body, dict) and isinstance(body.get("targets"), list):
                wanted = body["targets"]
                replace = True
            elif isinstance(body, dict) and "item_id" in body:
                wanted = [body]
                replace = False
            else:
                return jsonify({"error": "send {targets: [...]} or {item_id, quantity}"}), 400
            changes = {}
            for t in wanted:
                if not isinstance(t, dict):
                    return jsonify({"error": "each target needs item_id and quantity"}), 400
                try:
                    item_id = int(t.get("item_id"))
                except (TypeError, ValueError):
                    return jsonify({"error": "item_id must be an integer"}), 400
                qty = parse_quantity(t.get("quantity"))
                if qty is None:
                    return jsonify({"error": "quantity must be a number, 0 or more"}), 400
                changes[item_id] = qty
            if replace:
                for t in reqs.targets():
                    changes.setdefault(int(t["item_id"]), 0.0)
            current = {int(t["item_id"]): float(t["quantity"]) for t in reqs.targets()}
            for item_id, qty in changes.items():
                if current.get(item_id, 0.0) == qty:
                    continue
                client.update_item(item_id, {TARGET_FIELD: qty if qty > 0 else None})
            reqs.reset()
            reqs.start(raw_client)
            return jsonify({"status": "success",
                            "targets": [{"item_id": i, "quantity": q} for i, q in changes.items() if q > 0]})
        except Exception as e:
            logger.exception("Error saving production targets")
            return jsonify({"error": str(e)}), 500

    @app.route('/api/bom/production-requirements/recalculate', methods=['POST'])
    def recalculate_production_requirements():
        try:
            reqs = get_requirements()
            reqs.reset()
            reqs.start(raw_client)
            return jsonify({"status": "running"})
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route('/api/bom/items/<int:item_id>/inventory-report', methods=['GET'])
    def export_inventory_report(item_id):
        try:
            from app.inventory_report import generate_inventory_report
            build_qty_str = request.args.get("build_qty", "1")
            try:
                build_qty = float(build_qty_str)
                if build_qty <= 0:
                    build_qty = 1.0
            except (ValueError, TypeError):
                build_qty = 1.0

            item = client.get_item(item_id)
            full_pn = item.get("Full PN") or (
                f"{item.get('Part Number')} Rev.{item.get('Revision')}"
                if item.get("Revision") else item.get("Part Number", f"Item_{item_id}")
            )
            clean_pn = "".join(c for c in full_pn if c.isalnum() or c in (' ', '-', '_', '.')).strip()
            filename = f"{clean_pn} - Inventory Requirement Report.xlsx"

            stream = generate_inventory_report(client, item_id, target_build_qty=build_qty)
            return send_file(
                stream,
                mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                as_attachment=True,
                download_name=filename
            )
        except Exception as e:
            logger.exception("Error exporting Inventory Requirement Report to Excel")
            return jsonify({"error": str(e)}), 500


    @app.route('/api/bom/items/<int:item_id>', methods=['PATCH'])
    def update_item(item_id):
        try:
            data = request.json
            updated_item = client.update_item(item_id, data)
            return jsonify(updated_item)
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route('/api/bom/items/<int:item_id>/recategorize', methods=['POST'])
    def recategorize_item(item_id):
        try:
            data = request.json or {}
            new_prefix = data.get("new_prefix")
            if not new_prefix:
                return jsonify({"error": "Missing new_prefix"}), 400
            new_item = client.recategorize_item(item_id, new_prefix)
            return jsonify({"id": new_item["id"], "Part Number": new_item.get("Part Number")})
        except Exception as e:
            logger.exception("Error recategorizing item")
            return jsonify({"error": str(e)}), 500

    @app.route('/api/bom/items/<int:item_id>/duplicate', methods=['POST'])
    def duplicate_item_api(item_id):
        try:
            data = request.json or {}
            prefix = data.get("prefix")
            description = data.get("description")
            if not prefix:
                return jsonify({"error": "Missing prefix"}), 400
            
            dup_parents = data.get("duplicate_parents", True)
            dup_children = data.get("duplicate_children", True)
            dup_instructions = data.get("duplicate_instructions", True)
            dup_photos = data.get("duplicate_photos", True)
            
            new_item = client.duplicate_item(
                item_id, 
                prefix, 
                description,
                duplicate_parents=dup_parents,
                duplicate_children=dup_children,
                duplicate_instructions=dup_instructions,
                duplicate_photos=dup_photos
            )
            return jsonify(new_item)
        except Exception as e:
            logger.exception("Error duplicating item")
            return jsonify({"error": str(e)}), 500

    @app.route('/api/bom/items/<int:item_id>/revision-assessment', methods=['GET'])
    def get_revision_questionnaire(item_id):
        """The QI-001 revision assessment questions for this item (same payload as the MCP tool)."""
        try:
            item = client.get_item(item_id)
            if not item or item.get("error"):
                return jsonify({"error": f"Item {item_id} not found."}), 404
            return jsonify(revision_assessment.questionnaire(client, item))
        except Exception as e:
            logger.exception("Error building revision assessment")
            return jsonify({"error": str(e)}), 500

    @app.route('/api/bom/items/<int:item_id>/revision', methods=['POST'])
    def add_item_revision(item_id):
        # QI-001: every revision passes the revision assessment. The old revision becomes
        # Superseded, so the body also carries old_disposition and change_reference.
        body = request.get_json(silent=True) or {}
        try:
            item = client.get_item(item_id)
            if not item or item.get("error"):
                return jsonify({"error": f"Item {item_id} not found."}), 404
            assessment = body.get("assessment")
            if assessment is None:
                payload = revision_assessment.questionnaire(client, item)
                payload["error"] = "A revision needs the QI-001 revision assessment. Nothing was written."
                return jsonify(payload), 400
            user = mcp_write_guard.current_user()
            record, err, evaluation = revision_assessment.build_record(
                client, item, assessment, body.get("old_disposition"), body.get("change_reference"),
                via="ui", user=user,
            )
            if err:
                return jsonify({"error": err, "evaluation": evaluation}), 400
            new_item = client.add_revision(
                item_id,
                old_disposition=record["old_revision_disposition"],
                change_reference=record["change_reference"],
            )
            # Same as create_item_revision: other assemblies' WI steps follow the new revision.
            from app.mcp_server import _plan_wi_repoint
            repointed = 0
            for plan in _plan_wi_repoint(client, item_id, new_item["id"]):
                client.update_instruction(plan["step_id"], plan.pop("_patch"))
                repointed += 1
            revision_assessment.store_record(client, new_item["id"], record)
            new_item["work_instruction_steps_repointed"] = repointed
            new_item["assessment"] = {k: record[k] for k in ("result", "binding", "reason", "override")}
            return jsonify(new_item)
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        except Exception as e:
            logger.exception("Error adding item revision")
            return jsonify({"error": str(e)}), 500

    @app.route('/api/bom/scan-status', methods=['GET'])
    def get_scan_status():
        try:
            return jsonify({"status": client.scanner.status})
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route('/api/bom/rules', methods=['GET'])
    def get_rules():
        try:
            return jsonify(client.rules)
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route('/api/bom/states', methods=['GET'])
    def get_states():
        try:
            client.load_states()
            return jsonify(client.states_map)
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route('/api/bom/rules', methods=['POST'])
    def update_rules():
        try:
            data = request.json
            success = client.save_rules(data)
            if success:
                return jsonify({"status": "success", "rules": client.rules})
            else:
                return jsonify({"error": "Failed to save rules"}), 500
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route('/api/bom/templates', methods=['GET'])
    def get_templates():
        try:
            return jsonify(client.load_templates())
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route('/api/bom/templates', methods=['POST'])
    def update_templates():
        try:
            data = request.json
            success = client.save_templates(data)
            if success:
                return jsonify({"status": "success", "templates": client.load_templates()})
            else:
                return jsonify({"error": "Failed to save templates"}), 500
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route('/api/bom/problem-definitions', methods=['GET'])
    def get_problem_definitions():
        try:
            return jsonify(client.scanner.load_definitions())
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route('/api/bom/problem-definitions', methods=['POST'])
    def update_problem_definitions():
        try:
            data = request.json
            success = client.scanner.save_definitions(data)
            if success:
                client.scanner.reset()
                client.scanner.start_scan(raw_client)
                return jsonify({"status": "success", "definitions": client.scanner.load_definitions()})
            else:
                return jsonify({"error": "Failed to save problem definitions"}), 500
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route('/api/bom/problem-definitions/<string:definition_id>/count', methods=['GET'])
    def get_definition_count(definition_id):
        try:
            if client.scanner.status == "pending":
                client.scanner.start_scan(raw_client)
            count, status = client.scanner.get_problem_count(definition_id)
            if status == "not_found":
                return jsonify({"id": definition_id, "count": None, "status": "unsaved"}), 404
            return jsonify({"id": definition_id, "count": count, "status": status})
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route('/api/bom/scan/rescan', methods=['POST'])
    def trigger_rescan():
        try:
            client.scanner.reset()
            client.scanner.start_scan(raw_client)
            return jsonify({"status": "running"})
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route('/api/manufacturers', methods=['GET'])
    def get_manufacturers():
        try:
            detailed = request.args.get('detailed', 'false').lower() == 'true'
            manufacturers = client.get_manufacturers()
            if detailed:
                return jsonify(manufacturers)
            result = [{"id": m["id"], "name": m.get("Name", "Unknown")} for m in manufacturers]
            return jsonify(result)
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route('/api/manufacturers/<int:mfg_id>', methods=['GET'])
    def get_manufacturer(mfg_id):
        try:
            mfg = client.get_manufacturer(mfg_id)
            return jsonify(mfg)
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route('/api/manufacturers', methods=['POST'])
    def create_manufacturer():
        try:
            data = request.json or {}
            mfg = client.create_manufacturer(data)
            return jsonify(mfg), 201
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route('/api/manufacturers/<int:mfg_id>', methods=['PATCH', 'PUT'])
    def update_manufacturer(mfg_id):
        try:
            data = request.json or {}
            mfg = client.update_manufacturer(mfg_id, data)
            return jsonify(mfg)
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route('/api/manufacturers/<int:mfg_id>', methods=['DELETE'])
    def delete_manufacturer(mfg_id):
        try:
            client.delete_manufacturer(mfg_id)
            return jsonify({"status": "deleted"})
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route('/api/suppliers', methods=['GET'])
    def get_suppliers():
        try:
            suppliers = client.get_suppliers()
            return jsonify(suppliers)
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route('/api/suppliers/<int:supplier_id>', methods=['GET'])
    def get_supplier(supplier_id):
        try:
            supplier = client.get_supplier(supplier_id)
            return jsonify(supplier)
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route('/api/suppliers', methods=['POST'])
    def create_supplier():
        try:
            data = request.json or {}
            supplier = client.create_supplier(data)
            return jsonify(supplier), 201
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route('/api/suppliers/<int:supplier_id>', methods=['PATCH', 'PUT'])
    def update_supplier(supplier_id):
        try:
            data = request.json or {}
            supplier = client.update_supplier(supplier_id, data)
            return jsonify(supplier)
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route('/api/suppliers/<int:supplier_id>', methods=['DELETE'])
    def delete_supplier(supplier_id):
        try:
            client.delete_supplier(supplier_id)
            return jsonify({"status": "deleted"})
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route('/api/contacts', methods=['GET'])
    def get_contacts():
        try:
            supplier_id = request.args.get('supplier_id')
            contacts = client.get_contacts(supplier_id=supplier_id)
            return jsonify(contacts)
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route('/api/contacts/<int:contact_id>', methods=['GET'])
    def get_contact(contact_id):
        try:
            contact = client.get_contact(contact_id)
            return jsonify(contact)
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route('/api/contacts', methods=['POST'])
    def create_contact():
        try:
            data = request.json or {}
            contact = client.create_contact(data)
            return jsonify(contact), 201
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route('/api/contacts/<int:contact_id>', methods=['PATCH', 'PUT'])
    def update_contact(contact_id):
        try:
            data = request.json or {}
            contact = client.update_contact(contact_id, data)
            return jsonify(contact)
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route('/api/contacts/<int:contact_id>', methods=['DELETE'])
    def delete_contact(contact_id):
        try:
            client.delete_contact(contact_id)
            return jsonify({"status": "deleted"})
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route('/api/bom/upload-file', methods=['POST'])
    def upload_file():
        try:
            if 'file' not in request.files:
                return jsonify({"error": "No file part"}), 400
            file = request.files['file']
            if file.filename == '':
                return jsonify({"error": "No selected file"}), 400
            
            uploaded = client.upload_file(file.filename, file.read(), file.content_type)
            return jsonify(uploaded)
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route('/api/bom/assembly', methods=['POST'])
    def create_assembly():
        try:
            data = request.json
            parent_id = data.get("parent_id")
            child_id = data.get("child_id")
            quantity = data.get("quantity")
            length = data.get("length")
            pcb_symbol = data.get("pcb_symbol")
            uom_id = data.get("uom_id")
            
            edge = client.create_assembly(parent_id, child_id, quantity, length, pcb_symbol, uom_id)
            return jsonify(edge)
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route('/api/bom/assembly/<int:edge_id>', methods=['PATCH'])
    def update_assembly(edge_id):
        try:
            data = request.json
            quantity = data.get("quantity")
            length = data.get("length")
            pcb_symbol = data.get("pcb_symbol")
            parent_id = data.get("parent_id")
            child_id = data.get("child_id")
            uom_id = data.get("uom_id")
            
            edge = client.update_assembly(edge_id, quantity, length, pcb_symbol, parent_id, child_id, uom_id)
            return jsonify(edge)
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route('/api/bom/assembly/<int:edge_id>', methods=['DELETE'])
    def delete_assembly(edge_id):
        try:
            client.delete_assembly(edge_id)
            return jsonify({"status": "success"})
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route('/api/bom/items/<int:parent_id>/instruction-sets', methods=['GET'])
    def get_instruction_sets(parent_id):
        try:
            sets = client.get_instruction_sets_for_item(parent_id)
            return jsonify(sets)
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route('/api/bom/items/<int:parent_id>/instruction-sets/<int:set_index>', methods=['GET'])
    def get_instruction_set_details(parent_id, set_index):
        try:
            details = client.get_instruction_set_details(parent_id, set_index)
            return jsonify(details)
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route('/api/bom/items/<int:parent_id>/instruction-sets/<int:set_index>/steps', methods=['POST'])
    def create_instruction_step(parent_id, set_index):
        try:
            data = request.json or {}
            step = client.create_instruction_step(parent_id, set_index, data)
            return jsonify(step)
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route('/api/bom/instructions/<int:step_id>', methods=['PATCH'])
    def update_instruction_step(step_id):
        try:
            data = request.json or {}
            step = client.update_instruction_step(step_id, data)
            return jsonify(step)
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route('/api/bom/instructions/<int:step_id>', methods=['DELETE'])
    def delete_instruction_step(step_id):
        try:
            client.delete_instruction_step(step_id)
            return jsonify({"status": "success"})
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route('/api/bom/items/<int:parent_id>/instruction-sets/<int:set_index>/reorder', methods=['POST'])
    def reorder_instruction_steps(parent_id, set_index):
        try:
            data = request.json or {}
            step_ids = data.get("step_ids", [])
            client.reorder_instruction_steps(parent_id, set_index, step_ids)
            return jsonify({"status": "success"})
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route('/api/bom/items/<int:parent_id>/instruction-sets/<int:set_index>', methods=['DELETE'])
    def delete_instruction_set(parent_id, set_index):
        try:
            client.delete_instruction_set(parent_id, set_index)
            return jsonify({"status": "success"})
        except Exception as e:
            return jsonify({"error": str(e)}), 500


    @app.route('/api/bom/graph/<int:item_id>/children', methods=['GET'])
    def get_graph_children(item_id):
        try:
            mode = request.args.get('mode', 'structural')
            logger.trace("GET /api/bom/graph/%s/children requested (mode=%s)", item_id, mode)
            children = client.get_graph_children(item_id, mode=mode)
            return jsonify(children)
        except Exception as e:
            logger.exception("Error getting graph children for item_id=%s", item_id)
            return jsonify({"error": str(e)}), 500

    @app.route('/api/bom/graph/<int:item_id>/parents', methods=['GET'])
    def get_graph_parents(item_id):
        try:
            logger.trace("GET /api/bom/graph/%s/parents requested", item_id)
            parents = client.get_graph_parents(item_id)
            return jsonify(parents)
        except Exception as e:
            logger.exception("Error getting graph parents for item_id=%s", item_id)
            return jsonify({"error": str(e)}), 500

    @app.route('/api/logs/config', methods=['GET'])
    def get_logs_config():
        try:
            level = get_log_level()
            return jsonify({"level": level})
        except Exception as e:
            logger.exception("Error getting logs config")
            return jsonify({"error": str(e)}), 500

    @app.route('/api/logs/config', methods=['POST'])
    def update_logs_config():
        try:
            data = request.json or {}
            level = data.get("level")
            if not level:
                return jsonify({"error": "Missing level"}), 400
            set_log_level(level)
            logger.info(f"Log verbosity level updated to: {level}")
            return jsonify({"status": "success", "level": get_log_level()})
        except Exception as e:
            logger.exception("Error updating logs config")
            return jsonify({"error": str(e)}), 500

    @app.route('/api/logs/active', methods=['GET'])
    def get_active_log():
        try:
            logger.trace("Fetching active log info")
            info = get_active_log_info()
            return jsonify(info)
        except Exception as e:
            logger.exception("Error reading active log")
            return jsonify({"error": str(e)}), 500

    @app.route('/api/auth/status', methods=['GET'])
    def get_auth_status():
        try:
            status = get_auth_status_summary()
            return jsonify(status)
        except Exception as e:
            logger.exception("Error getting auth status")
            return jsonify({"error": str(e)}), 500

    @app.route('/api/auth/config', methods=['GET'])
    def get_auth_config():
        try:
            schema = discover_baserow_schema()
            return jsonify(schema)
        except Exception as e:
            logger.exception("Error getting auth config")
            return jsonify({"error": str(e)}), 500

    @app.route('/api/auth/test', methods=['POST'])
    def test_auth():
        try:
            data = request.json or {}
            host = data.get("host", "http://localhost")
            port = data.get("port", "")
            database_id = data.get("database_id")
            table_overrides = data.get("table_ids") or {}

            api_url = combine_url_and_port(host, port)
            # Stored secrets go only to the configured Baserow host, never to a host named in the request.
            token, admin_email, admin_password, secret_error = resolve_baserow_secrets(
                api_url, data.get("token"), data.get("admin_email"), data.get("admin_password")
            )
            if secret_error:
                return jsonify({"error": secret_error}), 400
            result = discover_baserow_schema(
                api_url=api_url,
                token=token,
                admin_email=admin_email,
                admin_password=admin_password,
                database_id=database_id,
                table_overrides=table_overrides
            )
            return jsonify(result)
        except Exception as e:
            logger.exception("Error testing auth config")
            return jsonify({"error": str(e)}), 500

    @app.route('/api/auth/save', methods=['POST'])
    def save_auth():
        try:
            data = request.json or {}
            res = save_auth_configuration(data)
            if not res.get("success"):
                return jsonify(res), 400
            client.reload_config()
            return jsonify(res)
        except Exception as e:
            logger.exception("Error saving auth config")
            return jsonify({"error": str(e)}), 500

    @app.route('/health', methods=['GET'])
    def health():
        return jsonify({"status": "healthy"})

    @app.route('/', methods=['GET'])
    def index():
        return "<h1>ERA BOM Backend API</h1><p>The frontend development server is running on <a href='http://localhost:3000'>http://localhost:3000</a>.</p>"


    # WI TEMPLATES ROUTES
    @app.route('/api/wi-templates', methods=['GET'])
    def list_wi_templates():
        try:
            templates = client.get_wi_templates()
            return jsonify(templates)
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route('/api/wi-templates', methods=['POST'])
    def upload_wi_template():
        try:
            if 'file' not in request.files:
                return jsonify({"error": "No file part"}), 400
            file = request.files['file']
            name = request.form.get("name", file.filename)
            if file.filename == '':
                return jsonify({"error": "No selected file"}), 400
            
            # Save file temporarily to scan
            temp_path = os.path.join(wi_templates_dir, file.filename)
            file.save(temp_path)
            
            from app.wi_export import scan_template
            import json
            scan_res = scan_template(temp_path)
            
            data = {
                "Name": name,
                "Filename": file.filename,
                "Valid": scan_res["valid"],
                "Tokens Found": json.dumps(scan_res["found"]),
                "Invalid Tokens": json.dumps(scan_res["invalid"]),
                "Approved": False
            }
            row = client.create_wi_template(data)
            return jsonify(row)
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route('/api/wi-templates/<int:template_id>', methods=['PUT'])
    def replace_wi_template(template_id):
        try:
            if 'file' not in request.files:
                return jsonify({"error": "No file part"}), 400
            file = request.files['file']
            if file.filename == '':
                return jsonify({"error": "No selected file"}), 400
            
            temp_path = os.path.join(wi_templates_dir, file.filename)
            file.save(temp_path)
            
            from app.wi_export import scan_template
            import json
            scan_res = scan_template(temp_path)
            
            data = {
                "Filename": file.filename,
                "Valid": scan_res["valid"],
                "Tokens Found": json.dumps(scan_res["found"]),
                "Invalid Tokens": json.dumps(scan_res["invalid"]),
                "Approved": False
            }
            row = client.update_wi_template(template_id, data)
            return jsonify(row)
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route('/api/wi-templates/<int:template_id>', methods=['DELETE'])
    def delete_wi_template(template_id):
        try:
            client.delete_wi_template(template_id)
            return jsonify({"success": True})
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route('/api/wi-templates/<int:template_id>/approve', methods=['POST'])
    def approve_wi_template(template_id):
        try:
            data = request.json or {}
            approved = bool(data.get("approved", True))
            row = client.update_wi_template(template_id, {"Approved": approved})
            return jsonify(row)
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route('/api/wi-templates/config', methods=['GET'])
    def get_wi_config():
        try:
            import json
            config_path = wi_config_path
            if os.path.exists(config_path):
                with open(config_path, "r", encoding="utf-8") as f:
                    return jsonify(json.load(f))
            return jsonify({"filename_pattern": "ERA_{{pn}}_Rev{{revision}}_WI"})
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route('/api/wi-templates/config', methods=['POST'])
    def save_wi_config():
        try:
            import json
            data = request.json
            with open(wi_config_path, "w", encoding="utf-8") as f:
                json.dump(data, f)
            return jsonify({"success": True})
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route('/api/bom/items/<int:item_id>/instruction-sets/<int:set_index>/export-wi', methods=['POST'])
    def export_wi(item_id, set_index):
        try:
            data = request.json
            template_id = data.get("template_id")
            
            # 1. Fetch template metadata
            templates = client.get_wi_templates()
            template = next((t for t in templates if t["id"] == int(template_id)), None)
            if not template:
                return jsonify({"error": "Template not found"}), 404
                
            is_valid = bool(template.get("Valid", False))
            is_approved = bool(template.get("Approved", False))
            if not is_valid and not is_approved:
                return jsonify({"error": "Template is not approved or valid for use"}), 400
                
            template_path = os.path.join(wi_templates_dir, template["Filename"])
            if not os.path.exists(template_path):
                return jsonify({"error": "Template file missing"}), 404
                
            # 2. Fetch data
            item = client.get_item(item_id)
            details = client.get_instruction_set_details(item_id, set_index)
            
            # 3. Render
            from app.wi_export import render_wi_document
            import json
            out_filename = "export.docx"
            out_path = os.path.join(wi_templates_dir, out_filename)
            context = render_wi_document(template_path, out_path, item, details["steps"], client=client)
            
            # 4. Determine final filename using config
            config_path = wi_config_path
            pattern = "ERA_{{pn}}_Rev{{revision}}_WI"
            if os.path.exists(config_path):
                with open(config_path, "r", encoding="utf-8") as f:
                    pattern = json.load(f).get("filename_pattern", pattern)
                    
            final_name = pattern
            for k, v in context.items():
                if isinstance(v, str):
                    final_name = final_name.replace(f"{{{{{k}}}}}", v)
            if not final_name.endswith(".docx"):
                final_name += ".docx"
                
            from flask import send_file
            return send_file(out_path, as_attachment=True, download_name=final_name)
        except Exception as e:
            logger.exception("Error exporting WI document")
            return jsonify({"error": str(e)}), 500

    # BACKUP AND RESTORE ROUTES
    @app.route('/api/backup/list', methods=['GET'])
    def get_backups():
        try:
            from app.backup_manager import list_backups
            backups = list_backups()
            return jsonify(backups)
        except Exception as e:
            logger.exception("Error listing backups")
            return jsonify({"error": str(e)}), 500

    @app.route('/api/backup/create', methods=['POST'])
    def trigger_backup():
        try:
            from app.backup_manager import create_backup
            data = request.json or {}
            backup_type = data.get("type", "manual")
            note = data.get("note", "")
            manifest = create_backup(backup_type=backup_type, custom_note=note)
            return jsonify(manifest)
        except Exception as e:
            logger.exception("Error creating backup")
            return jsonify({"error": str(e)}), 500

    @app.route('/api/backup/restore', methods=['POST'])
    def trigger_restore():
        try:
            from app.backup_manager import restore_backup
            data = request.json or {}
            backup_id = data.get("backup_id")
            if not backup_id:
                return jsonify({"error": "Missing backup_id"}), 400
            res = restore_backup(backup_id)
            client.reload_config()
            return jsonify(res)
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        except Exception as e:
            logger.exception("Error restoring backup")
            return jsonify({"error": str(e)}), 500

    @app.route('/api/backup/download/<backup_id>', methods=['GET'])
    def download_backup_zip(backup_id):
        try:
            from app.backup_manager import backup_zip_path, materialize_full_archive
            try:
                zip_path = backup_zip_path(backup_id)
            except ValueError as e:
                return jsonify({"error": str(e)}), 400
            if not os.path.exists(zip_path):
                return jsonify({"error": "Backup file not found"}), 404
            materialized_path = materialize_full_archive(backup_id)
            if os.path.abspath(materialized_path) == os.path.abspath(zip_path):
                return send_file(materialized_path, as_attachment=True, download_name=f"{backup_id}.zip")
            # materialize_full_archive wrote a temp file (incremental archive). Stream it and delete it
            # once the body is sent or the client disconnects. send_file cannot do this: its
            # passthrough response skips close callbacks, and Windows cannot unlink an open file.
            def _stream_then_delete():
                try:
                    with open(materialized_path, "rb") as f:
                        while True:
                            chunk = f.read(1024 * 1024)
                            if not chunk:
                                break
                            yield chunk
                finally:
                    try:
                        os.remove(materialized_path)
                    except OSError:
                        pass
            return Response(
                _stream_then_delete(),
                mimetype="application/zip",
                headers={
                    "Content-Disposition": f"attachment; filename={backup_id}.zip",
                    "Content-Length": str(os.path.getsize(materialized_path)),
                },
            )
        except Exception as e:
            logger.exception("Error downloading backup")
            return jsonify({"error": str(e)}), 500

    @app.route('/api/backup/<backup_id>', methods=['DELETE'])
    def delete_backup_file(backup_id):
        try:
            from app.backup_manager import delete_backup
            success = delete_backup(backup_id)
            if success:
                return jsonify({"status": "success", "backup_id": backup_id})
            return jsonify({"error": "Backup not found"}), 404
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        except Exception as e:
            logger.exception("Error deleting backup")
            return jsonify({"error": str(e)}), 500

    @app.route('/api/backup/config', methods=['GET'])
    def get_backup_schedule_config():
        try:
            from app.backup_manager import load_backup_config
            cfg = load_backup_config()
            return jsonify(cfg)
        except Exception as e:
            logger.exception("Error getting backup config")
            return jsonify({"error": str(e)}), 500

    @app.route('/api/backup/config', methods=['POST'])
    def update_backup_schedule_config():
        try:
            from app.backup_manager import save_backup_config
            data = request.json or {}
            updated = save_backup_config(data)
            return jsonify(updated)
        except Exception as e:
            logger.exception("Error updating backup config")
            return jsonify({"error": str(e)}), 500

    # Start automated backup daemon
    try:
        from app.backup_manager import backup_scheduler
        backup_scheduler.start()
    except Exception as e:
        logger.warning(f"Could not start backup scheduler daemon: {e}")

    app.wsgi_app = RowCacheMiddleware(app.wsgi_app)
    return app
