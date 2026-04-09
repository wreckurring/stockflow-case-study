"""
Alerts Blueprint — Part 3
==========================
GET /api/companies/<company_id>/alerts/low-stock

Business rules implemented:
- "Low stock" = current quantity ≤ effective threshold for that product type.
- "Recent sales activity" = at least one 'sale' log entry in the last
  RECENT_SALES_WINDOW_DAYS days (configurable, default 30).
- Returns per-warehouse alerts (same product can alert in multiple warehouses).
- Includes the preferred supplier; falls back to any supplier if none marked preferred.
- days_until_stockout is estimated from average daily sales velocity over the window.

Assumptions documented (would confirm with product team):
A1. "Recent sales activity" window = 30 days.  
A2. A product with zero recent sales is excluded even if stock is very low,
    because there is no velocity to estimate stockout and no urgency signal.
A3. days_until_stockout is calculated as: current_stock / avg_daily_sales.
    If avg_daily_sales rounds to 0, we return None (cannot estimate).
A4. SKU-level uniqueness is per-company (not global).
A5. Pagination is added (page + per_page) because a large company could have
    thousands of alerts — returning all at once would be impractical.
A6. Inactive warehouses and inactive products are excluded.
"""

from datetime import datetime, timedelta, timezone
from flask import Blueprint, request, jsonify
from sqlalchemy import func, and_

from app import db
from app.models import (
    Company, Product, Warehouse, Inventory,
    InventoryLog, ProductSupplier, Supplier,
)

alerts_bp = Blueprint("alerts", __name__)

# Assumption A1 — configurable at module level
RECENT_SALES_WINDOW_DAYS = 30


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _sales_velocity(product_id: int, warehouse_id: int, window_days: int) -> float:
    """
    Return average units sold per day over the last `window_days` days.
    Only 'sale' and 'transfer_out' change types reduce stock.
    """
    since = datetime.now(timezone.utc) - timedelta(days=window_days)

    result = db.session.query(
        func.coalesce(func.sum(func.abs(InventoryLog.quantity_change)), 0)
    ).filter(
        InventoryLog.product_id == product_id,
        InventoryLog.warehouse_id == warehouse_id,
        InventoryLog.change_type.in_(["sale", "transfer_out"]),
        InventoryLog.created_at >= since,
    ).scalar()

    return float(result) / window_days if result else 0.0


def _preferred_supplier(product_id: int) -> dict | None:
    """
    Return a dict of supplier info for the preferred supplier of a product,
    or the first available supplier if none is marked preferred.
    Returns None if no supplier is linked.
    """
    ps = (
        ProductSupplier.query
        .join(Supplier)
        .filter(
            ProductSupplier.product_id == product_id,
            Supplier.is_active == True,
        )
        .order_by(ProductSupplier.is_preferred.desc())  # preferred first
        .first()
    )
    if not ps:
        return None

    return {
        "id": ps.supplier.id,
        "name": ps.supplier.name,
        "contact_email": ps.supplier.contact_email,
        "lead_time_days": ps.lead_time_days or ps.supplier.lead_time_days,
        "min_order_quantity": ps.min_order_quantity,
    }


def _has_recent_sales(product_id: int, warehouse_id: int, window_days: int) -> bool:
    """Return True if there is at least one sale log in the window."""
    since = datetime.now(timezone.utc) - timedelta(days=window_days)
    return db.session.query(
        InventoryLog.id
    ).filter(
        InventoryLog.product_id == product_id,
        InventoryLog.warehouse_id == warehouse_id,
        InventoryLog.change_type == "sale",
        InventoryLog.created_at >= since,
    ).limit(1).scalar() is not None


# ---------------------------------------------------------------------------
# GET /api/companies/<company_id>/alerts/low-stock
# ---------------------------------------------------------------------------

@alerts_bp.route("/companies/<int:company_id>/alerts/low-stock", methods=["GET"])
def low_stock_alerts(company_id: int):
    """
    Returns low-stock alerts for all active products and warehouses belonging
    to the given company, filtered by recent sales activity.
    """
    # --- Validate company ---
    company = Company.query.get(company_id)
    if not company:
        return jsonify({"error": "Company not found."}), 404

    # --- Pagination params ---
    try:
        page = max(1, int(request.args.get("page", 1)))
        per_page = min(100, max(1, int(request.args.get("per_page", 50))))
    except ValueError:
        return jsonify({"error": "'page' and 'per_page' must be integers."}), 422

    # --- Optional filters ---
    warehouse_filter = request.args.get("warehouse_id", type=int)

    # --- Core query: join Inventory → Product → Warehouse ---
    # We load the rows we need and filter in Python for readability.
    # For very large datasets, move velocity and threshold logic into a
    # database CTE or materialised view.
    query = (
        db.session.query(Inventory, Product, Warehouse)
        .join(Product, Inventory.product_id == Product.id)
        .join(Warehouse, Inventory.warehouse_id == Warehouse.id)
        .filter(
            Warehouse.company_id == company_id,
            Warehouse.is_active == True,
            Product.company_id == company_id,
            Product.is_active == True,
        )
    )

    if warehouse_filter:
        query = query.filter(Inventory.warehouse_id == warehouse_filter)

    inventory_rows = query.all()

    if not inventory_rows:
        return jsonify({"alerts": [], "total_alerts": 0}), 200

    # --- Build alerts ---
    alerts = []

    for inventory, product, warehouse in inventory_rows:
        threshold = product.effective_threshold()

        # Only alert if stock is at or below threshold
        if inventory.quantity > threshold:
            continue

        # Only alert if there is recent sales activity (Assumption A2)
        if not _has_recent_sales(product.id, warehouse.id, RECENT_SALES_WINDOW_DAYS):
            continue

        # Calculate days until stockout
        velocity = _sales_velocity(product.id, warehouse.id, RECENT_SALES_WINDOW_DAYS)
        if velocity > 0:
            days_until_stockout = round(inventory.quantity / velocity)
        else:
            days_until_stockout = None  # Cannot estimate (Assumption A3)

        supplier_info = _preferred_supplier(product.id)

        alerts.append({
            "product_id": product.id,
            "product_name": product.name,
            "sku": product.sku,
            "warehouse_id": warehouse.id,
            "warehouse_name": warehouse.name,
            "current_stock": inventory.quantity,
            "threshold": threshold,
            "days_until_stockout": days_until_stockout,
            "avg_daily_sales": round(velocity, 2),
            "supplier": supplier_info,
        })

    # Sort: most urgent (fewest days) first; None (unknown) sorted last
    alerts.sort(key=lambda a: (
        a["days_until_stockout"] is None,
        a["days_until_stockout"] if a["days_until_stockout"] is not None else float("inf"),
    ))

    # --- Paginate ---
    total_alerts = len(alerts)
    start = (page - 1) * per_page
    paginated = alerts[start: start + per_page]

    return jsonify({
        "company_id": company_id,
        "alerts": paginated,
        "total_alerts": total_alerts,
        "page": page,
        "per_page": per_page,
        "total_pages": (total_alerts + per_page - 1) // per_page if total_alerts else 1,
    }), 200
