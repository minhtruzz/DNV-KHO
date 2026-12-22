from datetime import datetime, timezone
from decimal import Decimal

from flask_login import UserMixin
from sqlalchemy import CheckConstraint, UniqueConstraint
from werkzeug.security import check_password_hash

from .extensions import db, login_manager


class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(20), nullable=False, default="staff")
    active = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(
        db.DateTime, nullable=False,
        default=lambda: datetime.now(timezone.utc).replace(tzinfo=None),
    )
    __table_args__ = (
        CheckConstraint("length(trim(username)) > 0", name="ck_user_username_nonempty"),
        CheckConstraint("role IN ('admin', 'staff')", name="ck_user_role"),
    )

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)


class Category(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), unique=True, nullable=False)
    note = db.Column(db.String(255))
    products = db.relationship("Product", back_populates="category")
    __table_args__ = (CheckConstraint("length(trim(name)) > 0", name="ck_category_name_nonempty"),)


class Warehouse(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(40), unique=True, nullable=False)
    name = db.Column(db.String(120), nullable=False)
    location = db.Column(db.String(255))
    active = db.Column(db.Boolean, nullable=False, default=True)
    __table_args__ = (
        CheckConstraint("length(trim(code)) > 0", name="ck_warehouse_code_nonempty"),
        CheckConstraint("length(trim(name)) > 0", name="ck_warehouse_name_nonempty"),
    )


class Contact(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(160), nullable=False)
    kind = db.Column(db.String(20), nullable=False)
    phone = db.Column(db.String(40))
    email = db.Column(db.String(120))
    address = db.Column(db.String(255))
    active = db.Column(db.Boolean, nullable=False, default=True)
    __table_args__ = (
        CheckConstraint("kind IN ('supplier', 'customer')", name="ck_contact_kind"),
        CheckConstraint("length(trim(name)) > 0", name="ck_contact_name_nonempty"),
    )


class Product(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    sku = db.Column(db.String(80), unique=True, nullable=False)
    name = db.Column(db.String(180), nullable=False)
    unit = db.Column(db.String(40), nullable=False, default="cái")
    min_stock = db.Column(db.Numeric(14, 3), nullable=False, default=Decimal("5"))
    category_id = db.Column(db.Integer, db.ForeignKey("category.id"), nullable=True)
    active = db.Column(db.Boolean, nullable=False, default=True)
    category = db.relationship("Category", back_populates="products")
    __table_args__ = (
        CheckConstraint("min_stock >= 0 AND min_stock <= 99999999999.999", name="ck_product_min_stock_range"),
        CheckConstraint("length(trim(sku)) > 0", name="ck_product_sku_nonempty"),
        CheckConstraint("length(trim(name)) > 0", name="ck_product_name_nonempty"),
        CheckConstraint("length(trim(unit)) > 0", name="ck_product_unit_nonempty"),
    )


class StockLevel(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    product_id = db.Column(db.Integer, db.ForeignKey("product.id"), nullable=False)
    warehouse_id = db.Column(db.Integer, db.ForeignKey("warehouse.id"), nullable=False)
    quantity = db.Column(db.Numeric(14, 3), nullable=False, default=Decimal("0"))
    product = db.relationship("Product")
    warehouse = db.relationship("Warehouse")
    __table_args__ = (
        UniqueConstraint("product_id", "warehouse_id", name="uq_stock_product_warehouse"),
        CheckConstraint(
            "quantity >= 0 AND quantity <= 99999999999.999",
            name="ck_stock_quantity_range",
        ),
    )


class StockMovement(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    reference = db.Column(db.String(32), unique=True, nullable=False)
    kind = db.Column(db.String(20), nullable=False)
    product_id = db.Column(db.Integer, db.ForeignKey("product.id"), nullable=False)
    quantity = db.Column(db.Numeric(14, 3), nullable=False)
    from_warehouse_id = db.Column(db.Integer, db.ForeignKey("warehouse.id"))
    to_warehouse_id = db.Column(db.Integer, db.ForeignKey("warehouse.id"))
    contact_id = db.Column(db.Integer, db.ForeignKey("contact.id"))
    note = db.Column(db.String(500))
    created_by = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    created_at = db.Column(
        db.DateTime, nullable=False,
        default=lambda: datetime.now(timezone.utc).replace(tzinfo=None),
    )
    product = db.relationship("Product")
    from_warehouse = db.relationship("Warehouse", foreign_keys=[from_warehouse_id])
    to_warehouse = db.relationship("Warehouse", foreign_keys=[to_warehouse_id])
    contact = db.relationship("Contact")
    creator = db.relationship("User")
    __table_args__ = (
        CheckConstraint("quantity > 0", name="ck_movement_positive"),
        CheckConstraint("quantity <= 99999999999.999", name="ck_movement_quantity_max"),
        CheckConstraint(
            "kind IN ('receipt', 'issue', 'transfer', 'adjustment_in', 'adjustment_out')",
            name="ck_movement_kind",
        ),
        CheckConstraint(
            "(kind IN ('receipt', 'adjustment_in') "
            "AND from_warehouse_id IS NULL AND to_warehouse_id IS NOT NULL) OR "
            "(kind IN ('issue', 'adjustment_out') "
            "AND from_warehouse_id IS NOT NULL AND to_warehouse_id IS NULL) OR "
            "(kind = 'transfer' AND from_warehouse_id IS NOT NULL "
            "AND to_warehouse_id IS NOT NULL AND from_warehouse_id <> to_warehouse_id)",
            name="ck_movement_warehouse_direction",
        ),
    )


@login_manager.user_loader
def load_user(user_id):
    user = db.session.get(User, int(user_id))
    return user if user and user.active else None
