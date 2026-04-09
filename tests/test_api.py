"""
Unit & integration tests for StockFlow.
Run with: pytest tests/
"""

import pytest
from decimal import Decimal
from app import create_app, db as _db
from app.models import Company, Warehouse, Product, Inventory, ProductType


@pytest.fixture(scope="session")
def app():
    app = create_app("testing")
    with app.app_context():
        _db.create_all()
        yield app
        _db.drop_all()


@pytest.fixture(scope="function")
def db(app):
    """Wrap each test in a transaction that is rolled back afterwards."""
    connection = _db.engine.connect()
    transaction = connection.begin()
    _db.session.bind = connection
    yield _db
    _db.session.remove()
    transaction.rollback()
    connection.close()


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def seed(db):
    """Create base data used across multiple tests."""
    company = Company(name="Acme Corp")
    db.session.add(company)
    db.session.flush()

    warehouse = Warehouse(company_id=company.id, name="Main Warehouse")
    db.session.add(warehouse)
    db.session.flush()

    ptype = ProductType(name="Electronics", default_low_stock_threshold=20)
    db.session.add(ptype)
    db.session.flush()

    return {"company": company, "warehouse": warehouse, "ptype": ptype}


# ---------------------------------------------------------------------------
# Part 1 — create_product
# ---------------------------------------------------------------------------

class TestCreateProduct:
    def test_creates_product_and_inventory(self, client, seed):
        resp = client.post("/api/products", json={
            "company_id": seed["company"].id,
            "warehouse_id": seed["warehouse"].id,
            "name": "Widget A",
            "sku": "WID-001",
            "price": "9.99",
            "initial_quantity": 100,
        })
        assert resp.status_code == 201
        data = resp.get_json()
        assert data["sku"] == "WID-001"
        assert data["initial_quantity"] == 100

    def test_missing_required_field_returns_422(self, client, seed):
        resp = client.post("/api/products", json={
            "company_id": seed["company"].id,
            "warehouse_id": seed["warehouse"].id,
            # 'name' omitted
            "sku": "WID-002",
            "price": "5.00",
        })
        assert resp.status_code == 422
        assert any("name" in e for e in resp.get_json()["errors"])

    def test_duplicate_sku_returns_409(self, client, seed):
        payload = {
            "company_id": seed["company"].id,
            "warehouse_id": seed["warehouse"].id,
            "name": "Widget A",
            "sku": "DUP-001",
            "price": "1.00",
        }
        client.post("/api/products", json=payload)
        resp = client.post("/api/products", json=payload)
        assert resp.status_code == 409

    def test_negative_price_returns_422(self, client, seed):
        resp = client.post("/api/products", json={
            "company_id": seed["company"].id,
            "warehouse_id": seed["warehouse"].id,
            "name": "Cheap Widget",
            "sku": "CHE-001",
            "price": "-5.00",
        })
        assert resp.status_code == 422

    def test_invalid_json_returns_400(self, client):
        resp = client.post("/api/products", data="not json",
                           content_type="application/json")
        assert resp.status_code == 400

    def test_wrong_company_warehouse_returns_404(self, client, seed, db):
        other_company = Company(name="Other Corp")
        db.session.add(other_company)
        db.session.flush()

        resp = client.post("/api/products", json={
            "company_id": other_company.id,
            "warehouse_id": seed["warehouse"].id,  # belongs to Acme, not Other
            "name": "Widget",
            "sku": "W-001",
            "price": "1.00",
        })
        assert resp.status_code == 404

    def test_sku_is_uppercased(self, client, seed):
        resp = client.post("/api/products", json={
            "company_id": seed["company"].id,
            "warehouse_id": seed["warehouse"].id,
            "name": "Widget B",
            "sku": "wid-lower",
            "price": "2.50",
        })
        assert resp.status_code == 201
        assert resp.get_json()["sku"] == "WID-LOWER"


# ---------------------------------------------------------------------------
# Part 3 — low_stock_alerts
# ---------------------------------------------------------------------------

class TestLowStockAlerts:
    def test_unknown_company_returns_404(self, client):
        resp = client.get("/api/companies/999999/alerts/low-stock")
        assert resp.status_code == 404

    def test_empty_alerts_when_stock_is_sufficient(self, client, seed, db):
        product = Product(
            company_id=seed["company"].id,
            name="Widget C",
            sku="WID-C",
            price=Decimal("10.00"),
            low_stock_threshold=5,
        )
        db.session.add(product)
        db.session.flush()

        inventory = Inventory(
            product_id=product.id,
            warehouse_id=seed["warehouse"].id,
            quantity=100,  # well above threshold
        )
        db.session.add(inventory)
        db.session.flush()

        resp = client.get(f"/api/companies/{seed['company'].id}/alerts/low-stock")
        assert resp.status_code == 200
        # No alerts — stock is sufficient
        assert resp.get_json()["total_alerts"] == 0

    def test_pagination_params_validated(self, client, seed):
        resp = client.get(
            f"/api/companies/{seed['company'].id}/alerts/low-stock?page=abc"
        )
        assert resp.status_code == 422
