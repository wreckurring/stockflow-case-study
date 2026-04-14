"""
StockFlow Database Models
=========================
Designed to support:
- Multi-warehouse inventory tracking
- Supplier relationship management
- Inventory change audit trail
- Bundle/composite products
- Company-level multi-tenancy
"""

from datetime import datetime, timezone
from app import db


class Company(db.Model):
    """
    Top-level tenant. All data is scoped to a company.
    """
    __tablename__ = "companies"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(255), nullable=False)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))
    updated_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))

    warehouses = db.relationship("Warehouse", back_populates="company", lazy="dynamic")
    products = db.relationship("Product", back_populates="company", lazy="dynamic")

    def __repr__(self):
        return f"<Company {self.name}>"





























































































wegwg





































asegse







































\\































































wvev






















































































































































































fwe























































class Warehouse(db.Model):
    """
    Physical or logical storage location belonging to a company.
    """
    __tablename__ = "warehouses"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"), nullable=False)
    name = db.Column(db.String(255), nullable=False)
    location = db.Column(db.String(500))  # address or geo coords
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))

    company = db.relationship("Company", back_populates="warehouses")
    inventory_records = db.relationship("Inventory", back_populates="warehouse", lazy="dynamic")

    __table_args__ = (
        db.Index("idx_warehouse_company", "company_id"),
    )

    def __repr__(self):
        return f"<Warehouse {self.name}>"























































class Supplier(db.Model):
    """
    External supplier who provides products.
    A supplier can supply products to multiple companies.
    """
    __tablename__ = "suppliers"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(255), nullable=False)
    contact_email = db.Column(db.String(255))
    contact_phone = db.Column(db.String(50))
    address = db.Column(db.String(500))
    lead_time_days = db.Column(db.Integer, default=7)  # typical reorder lead time
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))

    product_suppliers = db.relationship("ProductSupplier", back_populates="supplier")

    def __repr__(self):
        return f"<Supplier {self.name}>"


class ProductType(db.Model):
    """
    Classifies products (e.g. Electronics, Perishable, Raw Material).
    Drives low-stock thresholds and other business rules.
    """
    __tablename__ = "product_types"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False, unique=True)
    # Default low-stock threshold for products of this type.
    # Can be overridden at the individual product level.
    default_low_stock_threshold = db.Column(db.Integer, default=10, nullable=False)

    products = db.relationship("Product", back_populates="product_type")

    def __repr__(self):
        return f"<ProductType {self.name}>"


class Product(db.Model):
    """
    A product catalogue entry scoped to a company.

    Design decisions:
    - SKU is unique per company (not globally) to support white-label resellers.
      Ask product team: should SKUs be globally unique?
    - price uses Numeric for exact decimal arithmetic (avoids float rounding).
    - is_bundle flag drives the bundle_components relationship.
    - low_stock_threshold can override the product_type default.
    """
    __tablename__ = "products"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"), nullable=False)
    product_type_id = db.Column(db.Integer, db.ForeignKey("product_types.id"), nullable=True)

    name = db.Column(db.String(255), nullable=False)
    sku = db.Column(db.String(100), nullable=False)
    description = db.Column(db.Text)
    price = db.Column(db.Numeric(10, 2), nullable=False)  # exact decimal
    unit = db.Column(db.String(50), default="unit")       # e.g. "kg", "litre", "unit"
    is_bundle = db.Column(db.Boolean, default=False, nullable=False)
    # Per-product override; NULL means use product_type.default_low_stock_threshold
    low_stock_threshold = db.Column(db.Integer, nullable=True)
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))
    updated_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))

    company = db.relationship("Company", back_populates="products")
    product_type = db.relationship("ProductType", back_populates="products")
    inventory_records = db.relationship("Inventory", back_populates="product", lazy="dynamic")
    product_suppliers = db.relationship("ProductSupplier", back_populates="product")
    # Self-referential for bundles
    bundle_components = db.relationship(
        "BundleComponent",
        foreign_keys="BundleComponent.bundle_product_id",
        back_populates="bundle_product",
    )

    __table_args__ = (
        # SKU unique within a company
        db.UniqueConstraint("company_id", "sku", name="uq_product_company_sku"),
        db.Index("idx_product_company", "company_id"),
    )

    def effective_threshold(self):
        """Return the applicable low-stock threshold for this product."""
        if self.low_stock_threshold is not None:
            return self.low_stock_threshold
        if self.product_type:
            return self.product_type.default_low_stock_threshold
        return 10  # system-wide fallback

    def __repr__(self):
        return f"<Product {self.sku}>"


class BundleComponent(db.Model):
    """
    Represents a component product inside a bundle.
    e.g. Bundle "Starter Kit" contains 2× "Widget A" and 1× "Manual".
    """
    __tablename__ = "bundle_components"

    id = db.Column(db.Integer, primary_key=True)
    bundle_product_id = db.Column(db.Integer, db.ForeignKey("products.id"), nullable=False)
    component_product_id = db.Column(db.Integer, db.ForeignKey("products.id"), nullable=False)
    quantity = db.Column(db.Integer, nullable=False, default=1)

    bundle_product = db.relationship("Product", foreign_keys=[bundle_product_id], back_populates="bundle_components")
    component_product = db.relationship("Product", foreign_keys=[component_product_id])

    __table_args__ = (
        db.UniqueConstraint("bundle_product_id", "component_product_id", name="uq_bundle_component"),
    )


class Inventory(db.Model):
    """
    Current stock level for a product at a specific warehouse.
    One row per (product, warehouse) pair.

    Why separate from Product:
    - A product can exist in multiple warehouses with different quantities.
    - Allows warehouse-specific reorder thresholds in the future.
    """
    __tablename__ = "inventory"

    id = db.Column(db.Integer, primary_key=True)
    product_id = db.Column(db.Integer, db.ForeignKey("products.id"), nullable=False)
    warehouse_id = db.Column(db.Integer, db.ForeignKey("warehouses.id"), nullable=False)
    quantity = db.Column(db.Integer, nullable=False, default=0)
    updated_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))

    product = db.relationship("Product", back_populates="inventory_records")
    warehouse = db.relationship("Warehouse", back_populates="inventory_records")

    __table_args__ = (
        db.UniqueConstraint("product_id", "warehouse_id", name="uq_inventory_product_warehouse"),
        db.Index("idx_inventory_product", "product_id"),
        db.Index("idx_inventory_warehouse", "warehouse_id"),
        db.CheckConstraint("quantity >= 0", name="ck_inventory_non_negative"),
    )

    def __repr__(self):
        return f"<Inventory product={self.product_id} warehouse={self.warehouse_id} qty={self.quantity}>"


class InventoryLog(db.Model):
    """
    Immutable audit trail of every inventory change.
    Enables: velocity calculation, sales activity detection, compliance.

    Design decision: append-only — rows are never updated or deleted.
    """
    __tablename__ = "inventory_logs"

    id = db.Column(db.Integer, primary_key=True)
    product_id = db.Column(db.Integer, db.ForeignKey("products.id"), nullable=False)
    warehouse_id = db.Column(db.Integer, db.ForeignKey("warehouses.id"), nullable=False)
    change_type = db.Column(
        db.Enum("sale", "purchase", "adjustment", "transfer_in", "transfer_out", "return", name="change_type_enum"),
        nullable=False,
    )
    quantity_change = db.Column(db.Integer, nullable=False)   # negative = stock out
    quantity_before = db.Column(db.Integer, nullable=False)
    quantity_after = db.Column(db.Integer, nullable=False)
    reference_id = db.Column(db.String(100))   # order ID, PO number, etc.
    notes = db.Column(db.Text)
    created_by = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc), nullable=False)

    __table_args__ = (
        db.Index("idx_log_product_warehouse", "product_id", "warehouse_id"),
        db.Index("idx_log_created_at", "created_at"),
        db.Index("idx_log_change_type", "change_type"),
    )


class ProductSupplier(db.Model):
    """
    Many-to-many relationship between products and suppliers,
    with additional metadata like unit cost and whether this is the
    preferred (primary) supplier.
    """
    __tablename__ = "product_suppliers"

    id = db.Column(db.Integer, primary_key=True)
    product_id = db.Column(db.Integer, db.ForeignKey("products.id"), nullable=False)
    supplier_id = db.Column(db.Integer, db.ForeignKey("suppliers.id"), nullable=False)
    unit_cost = db.Column(db.Numeric(10, 2))   # supplier's price to us
    is_preferred = db.Column(db.Boolean, default=False, nullable=False)
    min_order_quantity = db.Column(db.Integer, default=1)
    lead_time_days = db.Column(db.Integer)     # overrides supplier.lead_time_days if set

    product = db.relationship("Product", back_populates="product_suppliers")
    supplier = db.relationship("Supplier", back_populates="product_suppliers")

    __table_args__ = (
        db.UniqueConstraint("product_id", "supplier_id", name="uq_product_supplier"),
        db.Index("idx_ps_product", "product_id"),
    )


class User(db.Model):
    """
    Platform user scoped to a company.
    Minimal definition here — extend with auth as needed.
    """
    __tablename__ = "users"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id"), nullable=False)
    email = db.Column(db.String(255), nullable=False, unique=True)
    name = db.Column(db.String(255), nullable=False)
    role = db.Column(db.Enum("admin", "manager", "staff", name="user_role_enum"), default="staff")
    is_active = db.Column(db.Boolean, default=True)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))
