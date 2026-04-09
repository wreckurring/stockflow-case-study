# StockFlow — Bynry Backend Engineering Intern Case Study

> **Candidate submission for the Backend Engineering Intern role at Bynry Inc.**
> All three parts are answered below with code, reasoning, and documented assumptions.

---

## Repository Structure

```
stockflow/
├── app/
│   ├── __init__.py          # Flask app factory
│   ├── models/
│   │   └── __init__.py      # All SQLAlchemy models (Part 2)
│   └── routes/
│       ├── products.py      # Fixed create_product endpoint (Part 1)
│       └── alerts.py        # Low-stock alerts endpoint (Part 3)
├── tests/
│   └── test_api.py          # Pytest test suite
├── config.py                # Dev / Test / Prod configs
├── run.py                   # Entrypoint
├── requirements.txt
└── README.md                
```

---

## Setup & Run

```bash
git clone <this-repo>
cd stockflow
python -m venv venv && source venv/bin/activate
pip install -r requirements.txt

flask --app run db init
flask --app run db migrate -m "initial schema"
flask --app run db upgrade
python run.py
```

Run tests:
```bash
pytest tests/ -v
```

---

---

# Part 1 — Code Review & Debugging

## Original Code

```python
@app.route('/api/products', methods=['POST'])
def create_product():
    data = request.json
    product = Product(
        name=data['name'],
        sku=data['sku'],
        price=data['price'],
        warehouse_id=data['warehouse_id']
    )
    db.session.add(product)
    db.session.commit()

    inventory = Inventory(
        product_id=product.id,
        warehouse_id=data['warehouse_id'],
        quantity=data['initial_quantity']
    )
    db.session.add(inventory)
    db.session.commit()

    return {"message": "Product created", "product_id": product.id}
```

## Issues Identified

### 1. No Input Validation → Crashes or Silent Bad Data
**Problem:** `data['name']` raises `KeyError` if the field is absent. No type checks
or length limits means garbage data (e.g. a 10,000-character SKU) goes straight to the DB.

**Production impact:** Any malformed request causes an unhandled exception and a
500 response with a stack trace — which leaks implementation details to callers.

**Fix:** Validate all fields before touching the database. Return 422 with a clear
error message list. See `_validate_product_payload()` in `routes/products.py`.

---

### 2. Two Separate `db.session.commit()` Calls → Broken Transactional State
**Problem:** If the first `commit()` succeeds but the second fails (e.g. DB timeout,
`initial_quantity` violates a constraint), the `Product` row is permanently written
but its `Inventory` row is not. The product exists but has no stock record.

**Production impact:** Orphaned product rows. Any subsequent query for a product's
inventory will return nothing, causing silent "0 stock" bugs or `NoneType` errors
in downstream code. Extremely hard to detect without manual DB auditing.

**Fix:** Use a single `commit()` after both objects are added. Use `db.session.flush()`
to get the auto-generated `product.id` without committing, then add the `Inventory`
row to the same transaction before the one final commit.

```python
db.session.add(product)
db.session.flush()        # product.id is now available
inventory = Inventory(product_id=product.id, ...)
db.session.add(inventory)
db.session.commit()       # ONE atomic commit
```

---

### 3. No SKU Uniqueness Check → Duplicate SKUs in Production
**Problem:** The code doesn't check whether the SKU already exists before inserting.

**Production impact:** Two products sharing a SKU break every lookup, report, and
order that uses the SKU as a reference. The business rule ("SKUs must be unique") is
entirely ignored.

**Fix:** Query for an existing product with the same `(company_id, sku)` before
inserting. Return 409 Conflict if found. Also add a `UNIQUE` constraint at the DB
level as a safety net for race conditions.

---

### 4. No Error Handling → Unhandled 500s and Exposed Stack Traces
**Problem:** Any database error, network issue, or unexpected input propagates as an
unhandled exception. Flask returns a raw 500 with the full traceback.

**Production impact:** Stack traces expose table names, column names, and internal
logic to any caller — a security risk. Users see cryptic errors instead of actionable
messages.

**Fix:** Wrap the DB write in `try/except`. Catch `IntegrityError` separately (for
race-condition duplicates). Roll back the session on any failure. Log the exception
to an observability tool (Sentry, Datadog). Return a user-friendly error message.

---

### 5. Wrong HTTP Status Code — Always Returns 200
**Problem:** `return {"message": "Product created", "product_id": product.id}` returns
HTTP 200 OK.

**Production impact:** REST clients (and reverse proxies) use the status code to
distinguish "retrieved existing resource" (200) from "new resource created" (201).
Returning 200 breaks clients that check `response.status_code == 201` to confirm
creation, and breaks idempotency detection in retry logic.

**Fix:** Return `jsonify({...}), 201`.

---

### 6. `price` Stored as Float → Decimal Rounding Errors
**Problem:** If `price` is typed as `Float` in the SQLAlchemy model, Python stores
`9.99` as approximately `9.989999999999999645...` in IEEE 754.

**Production impact:** Invoice totals, order aggregations, and financial reports
will have rounding errors. Regulatory/accounting issues in some jurisdictions.

**Fix:** Use `db.Column(db.Numeric(10, 2))` in the model and accept the value as
`Decimal(str(data['price']))` (string conversion avoids float imprecision on input).

---

### 7. No `company_id` Scope → Cross-Tenant Data Access
**Problem:** The product is created without being associated to a company.

**Production impact:** In a multi-tenant B2B platform, unscoped products become
visible or modifiable by other tenants — a data isolation and security failure.

**Fix:** Require `company_id` in the payload. Validate that the `warehouse_id`
belongs to that company before creating the product.

---

### 8. No Authentication / Authorisation
**Problem:** The endpoint has no auth check.

**Production impact:** Any unauthenticated caller can create products in any
company's catalogue.

**Fix:** Require a valid session token or API key. Verify the caller has write
permission for the target company (role-based access control).

---

### 9. Missing `request.get_json(silent=True)` Guard
**Problem:** `request.json` raises a `BadRequest` (400) if the `Content-Type`
header is not `application/json`, or returns `None` silently in some Flask versions.

**Fix:** Use `request.get_json(silent=True)` and check for `None` before proceeding.

---

### 10. No Handling for Optional Fields
**Problem:** Fields like `initial_quantity` are accessed with `data['initial_quantity']`
which crashes with `KeyError` if absent. The spec says some fields are optional.

**Fix:** Use `data.get('initial_quantity', 0)` with a safe default, then validate
the type explicitly.

The corrected implementation is in [`app/routes/products.py`](app/routes/products.py).

---

# Part 2 — Database Design

## Schema (SQL DDL)

```sql
-- Multi-tenant anchor
CREATE TABLE companies (
    id          SERIAL PRIMARY KEY,
    name        VARCHAR(255) NOT NULL,
    created_at  TIMESTAMPTZ DEFAULT now(),
    updated_at  TIMESTAMPTZ DEFAULT now()
);

-- Product categories; drives low-stock thresholds
CREATE TABLE product_types (
    id                          SERIAL PRIMARY KEY,
    name                        VARCHAR(100) NOT NULL UNIQUE,
    default_low_stock_threshold INTEGER NOT NULL DEFAULT 10
);

-- Products scoped to a company
CREATE TABLE products (
    id                   SERIAL PRIMARY KEY,
    company_id           INTEGER NOT NULL REFERENCES companies(id),
    product_type_id      INTEGER REFERENCES product_types(id),
    name                 VARCHAR(255) NOT NULL,
    sku                  VARCHAR(100) NOT NULL,
    description          TEXT,
    price                NUMERIC(10,2) NOT NULL,
    unit                 VARCHAR(50) DEFAULT 'unit',
    is_bundle            BOOLEAN NOT NULL DEFAULT FALSE,
    low_stock_threshold  INTEGER,      -- NULL = inherit from product_type
    is_active            BOOLEAN NOT NULL DEFAULT TRUE,
    created_at           TIMESTAMPTZ DEFAULT now(),
    updated_at           TIMESTAMPTZ DEFAULT now(),
    UNIQUE (company_id, sku)           -- SKU unique per company
);

-- Warehouses belonging to a company
CREATE TABLE warehouses (
    id          SERIAL PRIMARY KEY,
    company_id  INTEGER NOT NULL REFERENCES companies(id),
    name        VARCHAR(255) NOT NULL,
    location    VARCHAR(500),
    is_active   BOOLEAN NOT NULL DEFAULT TRUE,
    created_at  TIMESTAMPTZ DEFAULT now()
);

-- Current stock level: one row per (product, warehouse)
CREATE TABLE inventory (
    id           SERIAL PRIMARY KEY,
    product_id   INTEGER NOT NULL REFERENCES products(id),
    warehouse_id INTEGER NOT NULL REFERENCES warehouses(id),
    quantity     INTEGER NOT NULL DEFAULT 0 CHECK (quantity >= 0),
    updated_at   TIMESTAMPTZ DEFAULT now(),
    UNIQUE (product_id, warehouse_id)
);

-- Immutable audit trail of every stock movement
CREATE TABLE inventory_logs (
    id               SERIAL PRIMARY KEY,
    product_id       INTEGER NOT NULL REFERENCES products(id),
    warehouse_id     INTEGER NOT NULL REFERENCES warehouses(id),
    change_type      VARCHAR(20) NOT NULL
                     CHECK (change_type IN
                       ('sale','purchase','adjustment','transfer_in','transfer_out','return')),
    quantity_change  INTEGER NOT NULL,   -- negative = stock reduction
    quantity_before  INTEGER NOT NULL,
    quantity_after   INTEGER NOT NULL,
    reference_id     VARCHAR(100),       -- order/PO number etc.
    notes            TEXT,
    created_by       INTEGER REFERENCES users(id),
    created_at       TIMESTAMPTZ DEFAULT now() NOT NULL
);

-- External suppliers
CREATE TABLE suppliers (
    id              SERIAL PRIMARY KEY,
    name            VARCHAR(255) NOT NULL,
    contact_email   VARCHAR(255),
    contact_phone   VARCHAR(50),
    address         VARCHAR(500),
    lead_time_days  INTEGER DEFAULT 7,
    is_active       BOOLEAN NOT NULL DEFAULT TRUE,
    created_at      TIMESTAMPTZ DEFAULT now()
);

-- Many-to-many: products ↔ suppliers (with metadata)
CREATE TABLE product_suppliers (
    id                  SERIAL PRIMARY KEY,
    product_id          INTEGER NOT NULL REFERENCES products(id),
    supplier_id         INTEGER NOT NULL REFERENCES suppliers(id),
    unit_cost           NUMERIC(10,2),
    is_preferred        BOOLEAN NOT NULL DEFAULT FALSE,
    min_order_quantity  INTEGER DEFAULT 1,
    lead_time_days      INTEGER,          -- overrides supplier default
    UNIQUE (product_id, supplier_id)
);

-- Bundle components (self-referential)
CREATE TABLE bundle_components (
    id                   SERIAL PRIMARY KEY,
    bundle_product_id    INTEGER NOT NULL REFERENCES products(id),
    component_product_id INTEGER NOT NULL REFERENCES products(id),
    quantity             INTEGER NOT NULL DEFAULT 1,
    UNIQUE (bundle_product_id, component_product_id)
);

-- Platform users scoped to a company
CREATE TABLE users (
    id          SERIAL PRIMARY KEY,
    company_id  INTEGER NOT NULL REFERENCES companies(id),
    email       VARCHAR(255) NOT NULL UNIQUE,
    name        VARCHAR(255) NOT NULL,
    role        VARCHAR(20) NOT NULL DEFAULT 'staff'
                CHECK (role IN ('admin','manager','staff')),
    is_active   BOOLEAN DEFAULT TRUE,
    created_at  TIMESTAMPTZ DEFAULT now()
);

-- Indexes for common query patterns
CREATE INDEX idx_products_company   ON products(company_id);
CREATE INDEX idx_warehouse_company  ON warehouses(company_id);
CREATE INDEX idx_inventory_product  ON inventory(product_id);
CREATE INDEX idx_inventory_warehouse ON inventory(warehouse_id);
CREATE INDEX idx_log_product_warehouse ON inventory_logs(product_id, warehouse_id);
CREATE INDEX idx_log_created_at     ON inventory_logs(created_at);
CREATE INDEX idx_log_change_type    ON inventory_logs(change_type);
CREATE INDEX idx_ps_product         ON product_suppliers(product_id);
```

## Design Decisions

### Why `inventory_logs` is separate and append-only
The `inventory` table holds the *current* quantity. The `inventory_logs` table is an
immutable audit trail — rows are never updated or deleted. This gives us:
- Sales velocity calculation (how fast is stock moving?)
- Stockout estimation
- Full audit history for compliance
- Ability to replay / reconcile the current balance from logs

### Why SKU uniqueness is per-company, not global
White-label resellers often use the same SKU codes as their upstream supplier. Making
SKU unique per `(company_id, sku)` avoids cross-tenant collisions without preventing
legitimate reuse. **Assumption — would confirm with the product team.**

### Why `Numeric(10,2)` for price
IEEE 754 floats cannot represent `0.1` exactly. Financial calculations must use
`NUMERIC`/`DECIMAL` to avoid rounding errors in invoices and reports.

### Why a `product_types` table (not an enum)
Product types drive business rules (thresholds, alert logic). A DB table lets product
managers add new types without a code deploy or schema migration. An enum would require
`ALTER TYPE` every time.

### Why `low_stock_threshold` on both `product_types` and `products`
Two-level override: `product_type` sets a sensible default; individual `products` can
override it. This avoids duplicating the threshold on every product row while still
giving granular control.

### Why `is_preferred` on `product_suppliers`
A product may have multiple suppliers (redundancy, cost comparison). `is_preferred`
marks the default reorder contact so the alerts API can surface the right supplier
without requiring callers to rank them.

### Indexes rationale
- `(company_id)` on `products` and `warehouses` — almost every query is tenant-scoped.
- `(product_id, warehouse_id)` on `inventory_logs` + `created_at` — supports the
  velocity window query used by the alerts endpoint.
- Composite unique constraints double as indexes for free.

## Gaps — Questions for the Product Team

| # | Question | Why it matters |
|---|----------|---------------|
| Q1 | Should SKUs be globally unique, or per-company? | Affects the unique constraint |
| Q2 | Can a product belong to multiple companies (shared catalogue)? | May need a product catalogue table separate from company products |
| Q3 | What does "recent sales activity" mean — exactly which window and event types? | Low-stock alert filter logic |
| Q4 | Can a warehouse belong to multiple companies? (e.g., 3PL/shared fulfilment) | Changes the `company_id` FK on `warehouses` |
| Q5 | Do we need per-warehouse low-stock thresholds, or per-product is enough? | May need `threshold` column on `inventory` |
| Q6 | What happens to inventory when a product is deleted? Soft-delete only? | Determines whether we need `is_active` or hard deletes |
| Q7 | Should bundles track their own inventory, or is it derived from components? | Determines whether bundles get an `inventory` row |
| Q8 | Do we need currency support for multi-currency prices? | `price` column and conversion logic |
| Q9 | Who manages suppliers — individual companies or a platform-level admin? | Determines if `suppliers` should have a `company_id` |
| Q10 | Is there a concept of "purchase orders" separate from inventory logs? | May warrant a `purchase_orders` table |

---

---

# Part 3 — API Implementation

## Endpoint

```
GET /api/companies/{company_id}/alerts/low-stock
```

### Query Parameters

| Param | Type | Default | Description |
|-------|------|---------|-------------|
| `page` | int | 1 | Page number |
| `per_page` | int | 50 | Results per page (max 100) |
| `warehouse_id` | int | — | Filter to a specific warehouse |

### Example Response

```json
{
  "company_id": 1,
  "alerts": [
    {
      "product_id": 123,
      "product_name": "Widget A",
      "sku": "WID-001",
      "warehouse_id": 456,
      "warehouse_name": "Main Warehouse",
      "current_stock": 5,
      "threshold": 20,
      "days_until_stockout": 12,
      "avg_daily_sales": 0.42,
      "supplier": {
        "id": 789,
        "name": "Supplier Corp",
        "contact_email": "orders@supplier.com",
        "lead_time_days": 7,
        "min_order_quantity": 50
      }
    }
  ],
  "total_alerts": 1,
  "page": 1,
  "per_page": 50,
  "total_pages": 1
}
```

## Implementation Notes

The full implementation is in [`app/routes/alerts.py`](app/routes/alerts.py).

### How `days_until_stockout` is calculated
```
velocity  = total_units_sold_in_window / window_days
days_left = current_stock / velocity
```
If velocity is 0 (no sales in the window), `days_until_stockout` is `null` — we cannot
estimate. This is surfaced to the caller rather than hiding it with a fake number.

### How the low-stock threshold is resolved (two-level override)
```
product.low_stock_threshold   # set explicitly on this product?
  → if NULL: product_type.default_low_stock_threshold
    → if NULL: system default (10)
```

### Why pagination is included
A large company with 500 SKUs across 10 warehouses could generate 5,000 alert rows.
Returning all at once would time out or exhaust memory. Pagination with a 100-row cap
per page keeps response times predictable.

### Alerts sorted by urgency
Alerts are sorted by `days_until_stockout` ascending (most urgent first). Alerts where
velocity is 0 (unknown urgency) sort to the end.

## Documented Assumptions

| ID | Assumption | Where used |
|----|-----------|------------|
| A1 | "Recent sales activity" window = 30 days | `RECENT_SALES_WINDOW_DAYS` constant |
| A2 | Products with zero sales in the window are excluded from alerts | `_has_recent_sales()` |
| A3 | `days_until_stockout` is `null` when velocity = 0 | `_sales_velocity()` |
| A4 | SKU uniqueness is per-company | `uq_product_company_sku` constraint |
| A5 | Preferred supplier is surfaced; falls back to any active supplier | `_preferred_supplier()` |
| A6 | Inactive products and warehouses are excluded | `.filter(is_active == True)` |
| A7 | Bundle products follow the same threshold logic as regular products | `effective_threshold()` |

## Edge Cases Handled

| Edge Case | Handling |
|-----------|---------|
| Company does not exist | 404 |
| Company has no warehouses | Returns `{"alerts": [], "total_alerts": 0}` |
| Product has no supplier | `"supplier": null` in response |
| Stock exactly equals threshold | Included in alerts (`quantity <= threshold`) |
| Concurrent reads during stock update | Read-only query; no locking needed here |
| `page`/`per_page` non-integer | 422 with error message |
| `per_page` > 100 | Capped at 100 silently |

---

## What I Would Add Given More Time

1. **Authentication middleware** — JWT or session-based auth with company-scoped
   access control on every endpoint.
2. **Caching** — Cache the alerts response (Redis, 60-second TTL) since it is
   read-heavy and the underlying data changes infrequently.
3. **Background job** — Compute and store velocity in a nightly job rather than
   recalculating on every request for large catalogues.
4. **Webhook / notification system** — Push alerts to Slack or email when new
   low-stock events are detected, rather than requiring polling.
5. **OpenAPI spec** — Auto-generate with `flask-smorest` or `flasgger` for
   self-documenting, testable API docs.
6. **Rate limiting** — Prevent abuse of the alerts endpoint with Flask-Limiter.
