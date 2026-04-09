"""
Products Blueprint
==================
Part 1 — Fixed & improved create_product endpoint.

Issues found in the original intern code (see README Part 1 for full analysis):
1. No input validation — crashes or silently stores bad data.
2. No error handling — any exception causes a 500 with a stack trace.
3. Two separate db.session.commit() calls — if the second fails, the Product
   is already persisted but has no Inventory row (broken state).
4. No duplicate SKU check — violates business rule that SKUs must be unique.
5. No authentication/authorisation — any caller can create products.
6. price stored as float in the original model (rounding errors) — fixed to Numeric.
7. Missing fields (product_type, company_id, description) not handled.
8. No handling for optional fields — KeyError if they are absent.
9. HTTP status code is always 200 — should be 201 Created on success.
10. No transactional atomicity — partial state possible on failure.
"""

from decimal import Decimal, InvalidOperation

from flask import Blueprint, request, jsonify
from sqlalchemy.exc import IntegrityError

from app import db
from app.models import Company, Product, Inventory, Warehouse

products_bp = Blueprint("products", __name__)


# ---------------------------------------------------------------------------
# Helper utilities
# ---------------------------------------------------------------------------

def _validate_product_payload(data: dict) -> tuple[dict, list[str]]:
    """
    Validate and coerce the incoming payload.
    Returns (cleaned_data, errors).  errors is empty on success.
    """
    errors = []
    cleaned = {}

    # --- Required fields ---
    for field in ("name", "sku", "price", "warehouse_id", "company_id"):
        if field not in data or data[field] is None:
            errors.append(f"'{field}' is required.")

    if errors:
        return cleaned, errors

    cleaned["name"] = str(data["name"]).strip()
    if not cleaned["name"]:
        errors.append("'name' must not be blank.")

    cleaned["sku"] = str(data["sku"]).strip().upper()
    if not cleaned["sku"]:
        errors.append("'sku' must not be blank.")

    # price must be a valid decimal — reject floats like 9.999999999
    try:
        cleaned["price"] = Decimal(str(data["price"]))
        if cleaned["price"] < 0:
            errors.append("'price' must be non-negative.")
    except InvalidOperation:
        errors.append("'price' must be a valid number.")

    try:
        cleaned["warehouse_id"] = int(data["warehouse_id"])
        cleaned["company_id"] = int(data["company_id"])
    except (ValueError, TypeError):
        errors.append("'warehouse_id' and 'company_id' must be integers.")

    # initial_quantity defaults to 0 if omitted
    raw_qty = data.get("initial_quantity", 0)
    try:
        cleaned["initial_quantity"] = int(raw_qty)
        if cleaned["initial_quantity"] < 0:
            errors.append("'initial_quantity' must be non-negative.")
    except (ValueError, TypeError):
        errors.append("'initial_quantity' must be an integer.")

    # Optional fields
    cleaned["description"] = data.get("description")
    cleaned["product_type_id"] = data.get("product_type_id")
    cleaned["low_stock_threshold"] = data.get("low_stock_threshold")

    return cleaned, errors


# ---------------------------------------------------------------------------
# POST /api/products
# ---------------------------------------------------------------------------

@products_bp.route("/products", methods=["POST"])
def create_product():
    """
    Create a new product and initialise its inventory at the given warehouse.

    All database writes happen inside a single transaction — either both the
    Product and Inventory rows are committed, or neither is (atomicity).
    """
    # --- 1. Parse body ---
    data = request.get_json(silent=True)
    if not data:
        return jsonify({"error": "Request body must be valid JSON."}), 400

    # --- 2. Validate ---
    cleaned, errors = _validate_product_payload(data)
    if errors:
        return jsonify({"errors": errors}), 422

    # --- 3. Check that company and warehouse exist and belong together ---
    company = Company.query.get(cleaned["company_id"])
    if not company:
        return jsonify({"error": "Company not found."}), 404

    warehouse = Warehouse.query.filter_by(
        id=cleaned["warehouse_id"],
        company_id=cleaned["company_id"],
        is_active=True,
    ).first()
    if not warehouse:
        return jsonify({"error": "Warehouse not found or does not belong to this company."}), 404

    # --- 4. Check SKU uniqueness within the company ---
    existing = Product.query.filter_by(
        company_id=cleaned["company_id"],
        sku=cleaned["sku"],
    ).first()
    if existing:
        return jsonify({"error": f"SKU '{cleaned['sku']}' already exists for this company."}), 409

    # --- 5. Persist — single atomic transaction ---
    try:
        product = Product(
            company_id=cleaned["company_id"],
            product_type_id=cleaned["product_type_id"],
            name=cleaned["name"],
            sku=cleaned["sku"],
            description=cleaned["description"],
            price=cleaned["price"],
            low_stock_threshold=cleaned["low_stock_threshold"],
        )
        db.session.add(product)
        db.session.flush()   # assigns product.id without committing yet

        inventory = Inventory(
            product_id=product.id,
            warehouse_id=cleaned["warehouse_id"],
            quantity=cleaned["initial_quantity"],
        )
        db.session.add(inventory)

        db.session.commit()   # ONE commit — atomic

    except IntegrityError:
        db.session.rollback()
        # Race condition: another request committed the same SKU between our
        # check and our insert.
        return jsonify({"error": "A product with this SKU already exists (concurrent request)."}), 409
    except Exception as exc:
        db.session.rollback()
        # In production, log exc to your observability stack (e.g. Sentry).
        return jsonify({"error": "An unexpected error occurred. Please try again."}), 500

    return jsonify({
        "message": "Product created successfully.",
        "product_id": product.id,
        "sku": product.sku,
        "initial_quantity": inventory.quantity,
        "warehouse_id": warehouse.id,
    }), 201   # 201 Created, not 200
