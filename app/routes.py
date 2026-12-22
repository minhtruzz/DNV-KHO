from datetime import datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation
from uuid import uuid4

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import func, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import joinedload
from werkzeug.security import generate_password_hash

from .extensions import db
from .exports import excel_response
from .models import Category, Contact, Product, StockLevel, StockMovement, User, Warehouse

bp = Blueprint("main", __name__)

LOW_STOCK_WARNING_LEVEL = Decimal("5")

MOVEMENT_LABELS = {
    "receipt": "Nhập kho",
    "issue": "Xuất kho",
    "transfer": "Chuyển kho",
    "adjustment_in": "Kiểm kê tăng",
    "adjustment_out": "Kiểm kê giảm",
}


def admin_required():
    if current_user.role != "admin":
        abort(403)


def parse_positive_quantity(value):
    try:
        original = Decimal(value)
        quantity = original.quantize(Decimal("0.001"))
    except (InvalidOperation, TypeError):
        return None
    if (
        not quantity.is_finite()
        or quantity != original
        or quantity <= 0
        or quantity > Decimal("99999999999.999")
    ):
        return None
    return quantity


def get_or_create_level(product_id, warehouse_id):
    level = StockLevel.query.filter_by(
        product_id=product_id, warehouse_id=warehouse_id
    ).with_for_update().first()
    if level is None:
        level = StockLevel(product_id=product_id, warehouse_id=warehouse_id, quantity=Decimal("0"))
        db.session.add(level)
        db.session.flush()
    return level


def movement_query_from_request():
    kind = request.args.get("kind", "")
    query = StockMovement.query
    if kind in MOVEMENT_LABELS:
        query = query.filter_by(kind=kind)
    start_text = request.args.get("start", "")
    end_text = request.args.get("end", "")
    if start_text:
        query = query.filter(StockMovement.created_at >= datetime.combine(
            datetime.strptime(start_text, "%Y-%m-%d").date(), time.min
        ))
    if end_text:
        query = query.filter(StockMovement.created_at < datetime.combine(
            datetime.strptime(end_text, "%Y-%m-%d").date() + timedelta(days=1), time.min
        ))
    return query


def inventory_query_from_request():
    query = StockLevel.query.join(Product).join(Warehouse)
    product_id = request.args.get("product_id", type=int)
    warehouse_id = request.args.get("warehouse_id", type=int)
    if product_id:
        query = query.filter(StockLevel.product_id == product_id)
    if warehouse_id:
        query = query.filter(StockLevel.warehouse_id == warehouse_id)
    return query, product_id, warehouse_id


@bp.get("/")
@login_required
def dashboard():
    total_products = Product.query.filter_by(active=True).count()
    total_warehouses = Warehouse.query.filter_by(active=True).count()
    total_quantity = db.session.query(func.coalesce(func.sum(StockLevel.quantity), 0)).scalar()
    on_hand = func.coalesce(func.sum(StockLevel.quantity), 0)
    low_stock_query = (
        db.session.query(Product, func.coalesce(func.sum(StockLevel.quantity), 0).label("on_hand"))
        .outerjoin(StockLevel, StockLevel.product_id == Product.id)
        .filter(Product.active.is_(True))
        .group_by(Product.id)
        .having((on_hand < LOW_STOCK_WARNING_LEVEL) | (on_hand < Product.min_stock))
    )
    low_stock_count = db.session.query(func.count()).select_from(low_stock_query.subquery()).scalar()
    low_stock = [
        (product, quantity, max(product.min_stock, LOW_STOCK_WARNING_LEVEL))
        for product, quantity in low_stock_query.order_by(Product.name).limit(8).all()
    ]
    recent = StockMovement.query.order_by(StockMovement.created_at.desc()).limit(8).all()
    return render_template(
        "dashboard.html",
        total_products=total_products,
        total_warehouses=total_warehouses,
        total_quantity=total_quantity,
        low_stock=low_stock,
        low_stock_count=low_stock_count,
        recent=recent,
        movement_labels=MOVEMENT_LABELS,
    )


@bp.route("/products", methods=["GET", "POST"])
@login_required
def products():
    if request.method == "POST":
        sku = request.form.get("sku", "").strip()
        name = request.form.get("name", "").strip()
        unit = request.form.get("unit", "").strip()
        category_id = request.form.get("category_id") or None
        min_stock = request.form.get("min_stock", "5").strip()
        try:
            min_stock_value = Decimal(min_stock)
            rounded_min_stock = min_stock_value.quantize(Decimal("0.001"))
            if (
                not min_stock_value.is_finite()
                or rounded_min_stock != min_stock_value
                or min_stock_value < 0
                or min_stock_value > Decimal("99999999999.999")
            ):
                raise InvalidOperation
            product = Product(
                sku=sku, name=name, unit=unit or "cái",
                category_id=int(category_id) if category_id else None,
                min_stock=min_stock_value,
            )
            if not sku or not name:
                flash("Mã hàng và tên hàng là bắt buộc.", "danger")
            else:
                db.session.add(product)
                db.session.commit()
                flash("Đã thêm mặt hàng.", "success")
                return redirect(url_for("main.products"))
        except (InvalidOperation, ValueError):
            db.session.rollback()
            flash("Mức tồn tối thiểu hoặc nhóm hàng không hợp lệ.", "danger")
        except IntegrityError:
            db.session.rollback()
            flash("Mã hàng đã tồn tại hoặc nhóm hàng không hợp lệ.", "danger")
    search = request.args.get("q", "").strip()
    query = Product.query
    if search:
        query = query.filter(or_(Product.sku.ilike(f"%{search}%"), Product.name.ilike(f"%{search}%")))
    rows = query.order_by(Product.name).all()
    levels = (
        db.session.query(StockLevel.product_id, func.sum(StockLevel.quantity))
        .group_by(StockLevel.product_id)
        .all()
    )
    stock_by_product = {product_id: quantity for product_id, quantity in levels}
    return render_template(
        "products.html", products=rows, categories=Category.query.order_by(Category.name).all(),
        stock_by_product=stock_by_product, search=search,
    )


@bp.get("/products/export.xlsx")
@login_required
def export_products():
    search = request.args.get("q", "").strip()
    on_hand = func.coalesce(func.sum(StockLevel.quantity), 0)
    query = (
        db.session.query(Product, on_hand.label("on_hand"))
        .outerjoin(StockLevel, StockLevel.product_id == Product.id)
        .group_by(Product.id)
        .order_by(Product.name)
    )
    if search:
        query = query.filter(or_(Product.sku.ilike(f"%{search}%"), Product.name.ilike(f"%{search}%")))
    rows = [
        (
            product.sku,
            product.name,
            product.category.name if product.category else "",
            product.unit,
            quantity,
            product.min_stock,
            "Đang dùng" if product.active else "Đã ngừng",
        )
        for product, quantity in query.all()
    ]
    return excel_response(
        "Mat hang",
        f"mat-hang_{datetime.now():%Y%m%d_%H%M%S}.xlsx",
        ["Mã hàng", "Tên mặt hàng", "Nhóm hàng", "Đơn vị", "Tổng tồn", "Mức tối thiểu", "Trạng thái"],
        rows,
    )


@bp.post("/products/<int:product_id>/deactivate")
@login_required
def deactivate_product(product_id):
    product = db.get_or_404(Product, product_id)
    on_hand = db.session.query(func.coalesce(func.sum(StockLevel.quantity), 0)).filter_by(
        product_id=product.id
    ).scalar()
    if on_hand > 0:
        flash("Không thể ngừng mặt hàng còn tồn kho; hãy xuất hoặc chuyển hết hàng trước.", "danger")
        return redirect(url_for("main.products"))
    product.active = False
    db.session.commit()
    flash("Đã ngừng sử dụng mặt hàng.", "success")
    return redirect(url_for("main.products"))


@bp.post("/products/<int:product_id>/activate")
@login_required
def activate_product(product_id):
    product = db.get_or_404(Product, product_id)
    product.active = True
    db.session.commit()
    flash("Đã kích hoạt lại mặt hàng.", "success")
    return redirect(url_for("main.products"))


@bp.route("/products/<int:product_id>/edit", methods=["GET", "POST"])
@login_required
def edit_product(product_id):
    product = db.get_or_404(Product, product_id)
    categories_list = Category.query.order_by(Category.name).all()
    if request.method == "POST":
        sku = request.form.get("sku", "").strip()
        name = request.form.get("name", "").strip()
        unit = request.form.get("unit", "").strip() or "cái"
        category_text = request.form.get("category_id", "").strip()
        min_stock_text = request.form.get("min_stock", "").strip()
        try:
            category_id = int(category_text) if category_text else None
            min_stock = Decimal(min_stock_text)
            rounded_min_stock = min_stock.quantize(Decimal("0.001"))
            if not sku or not name or not min_stock.is_finite() or rounded_min_stock != min_stock:
                raise ValueError
            if min_stock < 0 or min_stock > Decimal("99999999999.999"):
                raise ValueError
            if category_id and not db.session.get(Category, category_id):
                raise ValueError
            product.sku = sku
            product.name = name
            product.unit = unit
            product.category_id = category_id
            product.min_stock = min_stock
            db.session.commit()
            flash("Đã cập nhật mặt hàng.", "success")
            return redirect(url_for("main.products"))
        except (InvalidOperation, ValueError):
            db.session.rollback()
            flash("Thông tin mặt hàng, nhóm hàng hoặc mức tồn không hợp lệ.", "danger")
        except IntegrityError:
            db.session.rollback()
            flash("Mã hàng đã được sử dụng.", "danger")
    return render_template(
        "edit_entity.html", entity_type="product", item=product, categories=categories_list
    )


@bp.post("/products/<int:product_id>/delete")
@login_required
def delete_product(product_id):
    product = db.get_or_404(Product, product_id)
    has_movements = StockMovement.query.filter_by(product_id=product.id).first() is not None
    levels = StockLevel.query.filter_by(product_id=product.id).all()
    if has_movements or any(level.quantity > 0 for level in levels):
        if any(level.quantity > 0 for level in levels):
            flash("Không thể xóa mặt hàng còn tồn kho; hãy xuất hết hàng trước.", "danger")
        else:
            product.active = False
            db.session.commit()
            flash("Mặt hàng có lịch sử giao dịch nên đã được ngừng sử dụng để giữ nguyên lịch sử.", "warning")
        return redirect(url_for("main.products"))
    for level in levels:
        db.session.delete(level)
    db.session.delete(product)
    db.session.commit()
    flash("Đã xóa mặt hàng chưa phát sinh giao dịch.", "success")
    return redirect(url_for("main.products"))


@bp.route("/categories", methods=["GET", "POST"])
@login_required
def categories():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        if not name:
            flash("Tên nhóm hàng là bắt buộc.", "danger")
        else:
            db.session.add(Category(name=name, note=request.form.get("note", "").strip()))
            try:
                db.session.commit()
                flash("Đã thêm nhóm hàng.", "success")
                return redirect(url_for("main.categories"))
            except IntegrityError:
                db.session.rollback()
                flash("Tên nhóm hàng đã tồn tại.", "danger")
    rows = Category.query.order_by(Category.name).all()
    return render_template("categories.html", categories=rows)


@bp.get("/categories/export.xlsx")
@login_required
def export_categories():
    rows = (
        db.session.query(Category, func.count(Product.id))
        .outerjoin(Product, Product.category_id == Category.id)
        .group_by(Category.id)
        .order_by(Category.name)
        .all()
    )
    return excel_response(
        "Nhom hang",
        f"nhom-hang_{datetime.now():%Y%m%d_%H%M%S}.xlsx",
        ["Tên nhóm", "Ghi chú", "Số mặt hàng"],
        [(category.name, category.note or "", count) for category, count in rows],
    )


@bp.route("/categories/<int:category_id>/edit", methods=["GET", "POST"])
@login_required
def edit_category(category_id):
    category = db.get_or_404(Category, category_id)
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        if not name:
            flash("Tên nhóm hàng là bắt buộc.", "danger")
        else:
            category.name = name
            category.note = request.form.get("note", "").strip() or None
            try:
                db.session.commit()
                flash("Đã cập nhật nhóm hàng.", "success")
                return redirect(url_for("main.categories"))
            except IntegrityError:
                db.session.rollback()
                flash("Tên nhóm hàng đã tồn tại.", "danger")
    return render_template("edit_entity.html", entity_type="category", item=category)


@bp.post("/categories/<int:category_id>/delete")
@login_required
def delete_category(category_id):
    category = db.get_or_404(Category, category_id)
    Product.query.filter_by(category_id=category.id).update(
        {Product.category_id: None}, synchronize_session=False
    )
    db.session.delete(category)
    db.session.commit()
    flash("Đã xóa nhóm hàng; các mặt hàng liên quan vẫn được giữ lại.", "success")
    return redirect(url_for("main.categories"))


@bp.route("/warehouses", methods=["GET", "POST"])
@login_required
def warehouses():
    if request.method == "POST":
        code = request.form.get("code", "").strip()
        name = request.form.get("name", "").strip()
        if not code or not name:
            flash("Mã kho và tên kho là bắt buộc.", "danger")
        else:
            db.session.add(Warehouse(
                code=code, name=name, location=request.form.get("location", "").strip()
            ))
            try:
                db.session.commit()
                flash("Đã thêm kho.", "success")
                return redirect(url_for("main.warehouses"))
            except IntegrityError:
                db.session.rollback()
                flash("Mã kho đã tồn tại.", "danger")
    rows = Warehouse.query.order_by(Warehouse.name).all()
    return render_template("warehouses.html", warehouses=rows)


@bp.get("/warehouses/export.xlsx")
@login_required
def export_warehouses():
    rows = (
        db.session.query(
            Warehouse,
            func.count(StockLevel.id),
            func.coalesce(func.sum(StockLevel.quantity), 0),
        )
        .outerjoin(StockLevel, StockLevel.warehouse_id == Warehouse.id)
        .group_by(Warehouse.id)
        .order_by(Warehouse.name)
        .all()
    )
    return excel_response(
        "Kho",
        f"kho-luu-tru_{datetime.now():%Y%m%d_%H%M%S}.xlsx",
        ["Mã kho", "Tên kho", "Vị trí", "Số dòng tồn", "Tổng số lượng", "Trạng thái"],
        [
            (
                warehouse.code,
                warehouse.name,
                warehouse.location or "",
                count,
                total_quantity,
                "Đang hoạt động" if warehouse.active else "Đã ngừng",
            )
            for warehouse, count, total_quantity in rows
        ],
    )


@bp.route("/warehouses/<int:warehouse_id>/edit", methods=["GET", "POST"])
@login_required
def edit_warehouse(warehouse_id):
    warehouse = db.get_or_404(Warehouse, warehouse_id)
    if request.method == "POST":
        code = request.form.get("code", "").strip()
        name = request.form.get("name", "").strip()
        if not code or not name:
            flash("Mã kho và tên kho là bắt buộc.", "danger")
        else:
            warehouse.code = code
            warehouse.name = name
            warehouse.location = request.form.get("location", "").strip() or None
            try:
                db.session.commit()
                flash("Đã cập nhật kho.", "success")
                return redirect(url_for("main.warehouses"))
            except IntegrityError:
                db.session.rollback()
                flash("Mã kho đã được sử dụng.", "danger")
    return render_template("edit_entity.html", entity_type="warehouse", item=warehouse)


@bp.post("/warehouses/<int:warehouse_id>/deactivate")
@login_required
def deactivate_warehouse(warehouse_id):
    warehouse = db.get_or_404(Warehouse, warehouse_id)
    on_hand = db.session.query(func.coalesce(func.sum(StockLevel.quantity), 0)).filter_by(
        warehouse_id=warehouse.id
    ).scalar()
    if on_hand > 0:
        flash("Kho còn hàng tồn; hãy chuyển hết hàng trước khi ngừng kho.", "danger")
    else:
        warehouse.active = False
        db.session.commit()
        flash("Đã ngừng sử dụng kho.", "success")
    return redirect(url_for("main.warehouses"))


@bp.post("/warehouses/<int:warehouse_id>/activate")
@login_required
def activate_warehouse(warehouse_id):
    warehouse = db.get_or_404(Warehouse, warehouse_id)
    warehouse.active = True
    db.session.commit()
    flash("Đã kích hoạt lại kho.", "success")
    return redirect(url_for("main.warehouses"))


@bp.post("/warehouses/<int:warehouse_id>/delete")
@login_required
def delete_warehouse(warehouse_id):
    warehouse = db.get_or_404(Warehouse, warehouse_id)
    has_levels = StockLevel.query.filter_by(warehouse_id=warehouse.id).first() is not None
    on_hand = db.session.query(func.coalesce(func.sum(StockLevel.quantity), 0)).filter_by(
        warehouse_id=warehouse.id
    ).scalar()
    has_movements = StockMovement.query.filter(
        or_(
            StockMovement.from_warehouse_id == warehouse.id,
            StockMovement.to_warehouse_id == warehouse.id,
        )
    ).first() is not None
    if on_hand > 0:
        flash("Không thể xóa/ngừng kho còn hàng tồn; hãy chuyển hết hàng trước.", "danger")
    elif has_levels or has_movements:
        warehouse.active = False
        db.session.commit()
        flash("Kho đã có tồn kho hoặc lịch sử nên được ngừng sử dụng thay vì xóa.", "warning")
    else:
        db.session.delete(warehouse)
        db.session.commit()
        flash("Đã xóa kho chưa phát sinh giao dịch.", "success")
    return redirect(url_for("main.warehouses"))


@bp.route("/contacts", methods=["GET", "POST"])
@login_required
def contacts():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        kind = request.form.get("kind", "")
        if not name or kind not in {"supplier", "customer"}:
            flash("Tên và loại đối tác hợp lệ là bắt buộc.", "danger")
        else:
            db.session.add(Contact(
                name=name, kind=kind,
                phone=request.form.get("phone", "").strip(),
                email=request.form.get("email", "").strip(),
                address=request.form.get("address", "").strip(),
            ))
            try:
                db.session.commit()
                flash("Đã thêm đối tác.", "success")
                return redirect(url_for("main.contacts"))
            except IntegrityError:
                db.session.rollback()
                flash("Thông tin đối tác không hợp lệ.", "danger")
    rows = Contact.query.order_by(Contact.name).all()
    return render_template("contacts.html", contacts=rows)


@bp.get("/contacts/export.xlsx")
@login_required
def export_contacts():
    rows = Contact.query.order_by(Contact.name).all()
    return excel_response(
        "Doi tac",
        f"doi-tac_{datetime.now():%Y%m%d_%H%M%S}.xlsx",
        ["Tên đối tác", "Loại", "Điện thoại", "Email", "Địa chỉ", "Trạng thái"],
        [
            (
                contact.name,
                "Nhà cung cấp" if contact.kind == "supplier" else "Khách hàng",
                contact.phone or "",
                contact.email or "",
                contact.address or "",
                "Đang dùng" if contact.active else "Đã ngừng",
            )
            for contact in rows
        ],
    )


@bp.route("/contacts/<int:contact_id>/edit", methods=["GET", "POST"])
@login_required
def edit_contact(contact_id):
    contact = db.get_or_404(Contact, contact_id)
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        kind = request.form.get("kind", "")
        if not name or kind not in {"supplier", "customer"}:
            flash("Tên và loại đối tác hợp lệ là bắt buộc.", "danger")
        elif (
            kind != contact.kind
            and StockMovement.query.filter_by(contact_id=contact.id).first()
        ):
            flash("Không thể đổi loại đối tác đã có lịch sử giao dịch.", "danger")
        else:
            contact.name = name
            contact.kind = kind
            contact.phone = request.form.get("phone", "").strip() or None
            contact.email = request.form.get("email", "").strip() or None
            contact.address = request.form.get("address", "").strip() or None
            try:
                db.session.commit()
                flash("Đã cập nhật đối tác.", "success")
                return redirect(url_for("main.contacts"))
            except IntegrityError:
                db.session.rollback()
                flash("Thông tin đối tác không hợp lệ.", "danger")
    return render_template("edit_entity.html", entity_type="contact", item=contact)


@bp.post("/contacts/<int:contact_id>/deactivate")
@login_required
def deactivate_contact(contact_id):
    contact = db.get_or_404(Contact, contact_id)
    contact.active = False
    db.session.commit()
    flash("Đã ngừng sử dụng đối tác.", "success")
    return redirect(url_for("main.contacts"))


@bp.post("/contacts/<int:contact_id>/activate")
@login_required
def activate_contact(contact_id):
    contact = db.get_or_404(Contact, contact_id)
    contact.active = True
    db.session.commit()
    flash("Đã kích hoạt lại đối tác.", "success")
    return redirect(url_for("main.contacts"))


@bp.post("/contacts/<int:contact_id>/delete")
@login_required
def delete_contact(contact_id):
    contact = db.get_or_404(Contact, contact_id)
    if StockMovement.query.filter_by(contact_id=contact.id).first():
        contact.active = False
        db.session.commit()
        flash("Đối tác có lịch sử giao dịch nên đã được ngừng sử dụng thay vì xóa.", "warning")
    else:
        db.session.delete(contact)
        db.session.commit()
        flash("Đã xóa đối tác chưa phát sinh giao dịch.", "success")
    return redirect(url_for("main.contacts"))


@bp.route("/movements/new", methods=["GET", "POST"])
@login_required
def new_movement():
    products = Product.query.filter_by(active=True).order_by(Product.name).all()
    warehouses = Warehouse.query.filter_by(active=True).order_by(Warehouse.name).all()
    contacts = Contact.query.filter_by(active=True).order_by(Contact.name).all()
    if request.method == "POST":
        kind = request.form.get("kind", "")
        product = db.session.get(Product, request.form.get("product_id", type=int))
        quantity = parse_positive_quantity(request.form.get("quantity", ""))
        source_id = request.form.get("from_warehouse_id", type=int)
        destination_id = request.form.get("to_warehouse_id", type=int)
        contact_id = request.form.get("contact_id", type=int) or None

        if kind not in MOVEMENT_LABELS or not product or not product.active or not quantity:
            flash("Vui lòng chọn nghiệp vụ, mặt hàng và số lượng hợp lệ.", "danger")
        elif kind in {"receipt", "adjustment_in"} and not destination_id:
            flash("Hãy chọn kho nhận hàng.", "danger")
        elif kind in {"issue", "adjustment_out"} and not source_id:
            flash("Hãy chọn kho xuất hàng.", "danger")
        elif kind == "transfer" and (
            not source_id or not destination_id or source_id == destination_id
        ):
            flash("Chuyển kho cần chọn hai kho khác nhau.", "danger")
        else:
            source = db.session.get(Warehouse, source_id) if source_id else None
            destination = db.session.get(Warehouse, destination_id) if destination_id else None
            contact = db.session.get(Contact, contact_id) if contact_id else None
            needs_source = kind in {"issue", "transfer", "adjustment_out"}
            needs_destination = kind in {"receipt", "transfer", "adjustment_in"}
            if (needs_source and (not source or not source.active)) or (
                needs_destination and (not destination or not destination.active)
            ):
                flash("Kho được chọn không hợp lệ hoặc đã ngừng hoạt động.", "danger")
            elif contact_id and not contact:
                flash("Đối tác được chọn không hợp lệ.", "danger")
            elif contact and (
                (kind == "receipt" and contact.kind != "supplier")
                or (kind == "issue" and contact.kind != "customer")
            ):
                flash("Loại đối tác không phù hợp với nghiệp vụ kho đã chọn.", "danger")
            else:
                try:
                    locked_levels = {}
                    warehouse_ids = sorted(
                        warehouse_id
                        for warehouse_id in (source.id if source else None, destination.id if destination else None)
                        if warehouse_id is not None
                    )
                    for warehouse_id in warehouse_ids:
                        locked_levels[warehouse_id] = get_or_create_level(product.id, warehouse_id)

                    if kind in {"issue", "transfer", "adjustment_out"}:
                        source_level = locked_levels[source.id]
                        if source_level.quantity < quantity:
                            db.session.rollback()
                            flash("Tồn kho không đủ để thực hiện nghiệp vụ này.", "danger")
                            return redirect(url_for("main.new_movement"))
                        source_level.quantity -= quantity
                    if kind in {"receipt", "transfer", "adjustment_in"}:
                        destination_level = locked_levels[destination.id]
                        if destination_level.quantity + quantity > Decimal("99999999999.999"):
                            db.session.rollback()
                            flash("Số lượng sau giao dịch vượt giới hạn lưu trữ.", "danger")
                            return redirect(url_for("main.new_movement"))
                        destination_level.quantity += quantity

                    movement = StockMovement(
                        reference=f"WH-{datetime.now(timezone.utc):%Y%m%d}-{uuid4().hex[:8].upper()}",
                        kind=kind,
                        product=product,
                        quantity=quantity,
                        from_warehouse=source if needs_source else None,
                        to_warehouse=destination if needs_destination else None,
                        contact=contact,
                        note=request.form.get("note", "").strip() or None,
                        creator=current_user,
                    )
                    db.session.add(movement)
                    db.session.commit()
                    flash(f"Đã ghi nhận {MOVEMENT_LABELS[kind].lower()} thành công.", "success")
                    return redirect(url_for("main.movements"))
                except IntegrityError:
                    db.session.rollback()
                    flash("Dữ liệu bị trùng hoặc không hợp lệ; vui lòng thử lại.", "danger")
    return render_template(
        "movement_form.html", products=products, warehouses=warehouses, contacts=contacts,
        movement_labels=MOVEMENT_LABELS,
    )


@bp.get("/movements")
@login_required
def movements():
    try:
        query = movement_query_from_request()
    except ValueError:
        flash("Ngày lọc không hợp lệ.", "warning")
        return redirect(url_for("main.movements"))
    rows = query.order_by(StockMovement.created_at.desc()).limit(300).all()
    reversal_prefix = "Hoàn tác phiếu "
    reverted_references = {
        movement.note[len(reversal_prefix):]
        for movement in StockMovement.query.filter(
            StockMovement.note.like(f"{reversal_prefix}%")
        ).all()
        if movement.note
    }
    return render_template(
        "movements.html",
        movements=rows,
        movement_labels=MOVEMENT_LABELS,
        reverted_references=reverted_references,
        reversal_prefix=reversal_prefix,
    )


@bp.get("/movements/export.xlsx")
@login_required
def export_movements():
    try:
        rows = (
            movement_query_from_request()
            .options(
                joinedload(StockMovement.product),
                joinedload(StockMovement.from_warehouse),
                joinedload(StockMovement.to_warehouse),
                joinedload(StockMovement.contact),
                joinedload(StockMovement.creator),
            )
            .order_by(StockMovement.created_at.desc())
            .all()
        )
    except ValueError:
        flash("Ngày lọc không hợp lệ.", "warning")
        return redirect(url_for("main.movements"))
    return excel_response(
        "Lich su giao dich",
        f"lich-su-giao-dich_{datetime.now():%Y%m%d_%H%M%S}.xlsx",
        [
            "Mã phiếu", "Ngày giờ", "Nghiệp vụ", "Mã hàng", "Tên mặt hàng",
            "Kho đi", "Kho đến", "Số lượng", "Đơn vị", "Đối tác", "Ghi chú", "Người tạo",
        ],
        [
            (
                movement.reference,
                movement.created_at,
                MOVEMENT_LABELS[movement.kind],
                movement.product.sku,
                movement.product.name,
                movement.from_warehouse.name if movement.from_warehouse else "",
                movement.to_warehouse.name if movement.to_warehouse else "",
                movement.quantity,
                movement.product.unit,
                movement.contact.name if movement.contact else "",
                movement.note or "",
                movement.creator.username,
            )
            for movement in rows
        ],
    )


@bp.post("/movements/<int:movement_id>/cancel")
@login_required
def cancel_movement(movement_id):
    admin_required()
    movement = db.get_or_404(StockMovement, movement_id)
    reversal_note = f"Hoàn tác phiếu {movement.reference}"
    if movement.note and movement.note.startswith("Hoàn tác phiếu "):
        flash("Không thể hoàn tác phiếu bù; hãy tạo phiếu kho mới nếu cần điều chỉnh tiếp.", "warning")
        return redirect(url_for("main.movements"))
    if StockMovement.query.filter_by(note=reversal_note).first():
        flash("Phiếu này đã được hoàn tác trước đó.", "warning")
        return redirect(url_for("main.movements"))

    if movement.kind in {"receipt", "adjustment_in"}:
        source_id, destination_id = movement.to_warehouse_id, None
        reversal_kind = "adjustment_out"
    elif movement.kind in {"issue", "adjustment_out"}:
        source_id, destination_id = None, movement.from_warehouse_id
        reversal_kind = "adjustment_in"
    else:
        source_id, destination_id = movement.to_warehouse_id, movement.from_warehouse_id
        reversal_kind = "transfer"

    try:
        locked_levels = {}
        warehouse_ids = sorted(
            warehouse_id for warehouse_id in (source_id, destination_id)
            if warehouse_id is not None
        )
        for warehouse_id in warehouse_ids:
            locked_levels[warehouse_id] = get_or_create_level(
                movement.product_id, warehouse_id
            )

        if source_id is not None:
            source_level = locked_levels[source_id]
            if source_level.quantity < movement.quantity:
                db.session.rollback()
                flash("Không thể hoàn tác vì kho đã xuất hoặc chuyển bớt số hàng này.", "danger")
                return redirect(url_for("main.movements"))
            source_level.quantity -= movement.quantity
        if destination_id is not None:
            destination_level = locked_levels[destination_id]
            if destination_level.quantity + movement.quantity > Decimal("99999999999.999"):
                db.session.rollback()
                flash("Không thể hoàn tác vì số tồn sẽ vượt giới hạn lưu trữ.", "danger")
                return redirect(url_for("main.movements"))
            destination_level.quantity += movement.quantity

        reversal = StockMovement(
            reference=f"RV-{datetime.now(timezone.utc):%Y%m%d}-{uuid4().hex[:8].upper()}",
            kind=reversal_kind,
            product_id=movement.product_id,
            quantity=movement.quantity,
            from_warehouse_id=source_id,
            to_warehouse_id=destination_id,
            contact_id=movement.contact_id,
            note=reversal_note,
            created_by=current_user.id,
        )
        db.session.add(reversal)
        db.session.commit()
        flash(
            f"Đã hoàn tác phiếu {movement.reference} bằng phiếu {reversal.reference}; "
            "phiếu gốc vẫn được giữ trong lịch sử.",
            "success",
        )
    except IntegrityError:
        db.session.rollback()
        flash("Không thể hoàn tác phiếu; dữ liệu đã thay đổi, vui lòng tải lại và thử lại.", "danger")
    return redirect(url_for("main.movements"))


@bp.get("/inventory")
@login_required
def inventory():
    query, product_id, warehouse_id = inventory_query_from_request()
    rows = query.order_by(Warehouse.name, Product.name).all()
    return render_template(
        "inventory.html", levels=rows,
        products=Product.query.filter_by(active=True).order_by(Product.name).all(),
        warehouses=Warehouse.query.filter_by(active=True).order_by(Warehouse.name).all(),
        selected_product=product_id, selected_warehouse=warehouse_id,
        warning_threshold=LOW_STOCK_WARNING_LEVEL,
    )


@bp.get("/inventory/export.xlsx")
@login_required
def export_inventory():
    query, _, _ = inventory_query_from_request()
    rows = (
        query.options(joinedload(StockLevel.product), joinedload(StockLevel.warehouse))
        .order_by(Warehouse.name, Product.name)
        .all()
    )
    return excel_response(
        "Ton kho",
        f"bao-cao-ton-kho_{datetime.now():%Y%m%d_%H%M%S}.xlsx",
        [
            "Mã hàng", "Mặt hàng", "Nhóm hàng", "Mã kho", "Kho",
            "Tồn kho", "Đơn vị", "Ngưỡng cảnh báo", "Trạng thái",
        ],
        [
            (
                level.product.sku,
                level.product.name,
                level.product.category.name if level.product.category else "",
                level.warehouse.code,
                level.warehouse.name,
                level.quantity,
                level.product.unit,
                max(level.product.min_stock, LOW_STOCK_WARNING_LEVEL),
                "Tồn thấp"
                if level.quantity < LOW_STOCK_WARNING_LEVEL or level.quantity < level.product.min_stock
                else "Ổn định",
            )
            for level in rows
        ],
    )


@bp.route("/users", methods=["GET", "POST"])
@login_required
def users():
    admin_required()
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        confirmation = request.form.get("confirmation", "")
        role = request.form.get("role", "staff")
        if not username or role not in {"admin", "staff"}:
            flash("Tên đăng nhập và vai trò hợp lệ là bắt buộc.", "danger")
        elif len(password) < 12:
            flash("Mật khẩu phải có ít nhất 12 ký tự.", "danger")
        elif password != confirmation:
            flash("Mật khẩu xác nhận không khớp.", "danger")
        else:
            db.session.add(User(
                username=username,
                password_hash=generate_password_hash(password),
                role=role,
            ))
            try:
                db.session.commit()
                flash("Đã tạo tài khoản.", "success")
                return redirect(url_for("main.users"))
            except IntegrityError:
                db.session.rollback()
                flash("Tên đăng nhập đã tồn tại.", "danger")
    return render_template("users.html", users=User.query.order_by(User.username).all())


@bp.route("/users/<int:user_id>/edit", methods=["GET", "POST"])
@login_required
def edit_user(user_id):
    admin_required()
    user = db.get_or_404(User, user_id)
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        role = request.form.get("role", "")
        active = request.form.get("active") == "1"
        new_password = request.form.get("new_password", "")
        if not username or role not in {"admin", "staff"}:
            flash("Tên đăng nhập và vai trò hợp lệ là bắt buộc.", "danger")
        elif new_password and len(new_password) < 12:
            flash("Mật khẩu mới phải có ít nhất 12 ký tự.", "danger")
        elif (
            user.role == "admin"
            and user.active
            and (role != "admin" or not active)
            and User.query.filter_by(role="admin", active=True).count() <= 1
        ):
            flash("Không thể hạ quyền hoặc khóa quản trị viên hoạt động cuối cùng.", "danger")
        else:
            user.username = username
            user.role = role
            user.active = active
            if new_password:
                user.password_hash = generate_password_hash(new_password)
            try:
                db.session.commit()
                flash("Đã cập nhật tài khoản.", "success")
                return redirect(url_for("main.users"))
            except IntegrityError:
                db.session.rollback()
                flash("Tên đăng nhập đã được sử dụng.", "danger")
    return render_template("edit_entity.html", entity_type="user", item=user)


@bp.post("/users/<int:user_id>/delete")
@login_required
def delete_user(user_id):
    admin_required()
    user = db.get_or_404(User, user_id)
    if user.id == current_user.id:
        flash("Không thể xóa chính tài khoản đang đăng nhập.", "danger")
    elif (
        user.role == "admin"
        and user.active
        and User.query.filter_by(role="admin", active=True).count() <= 1
    ):
        flash("Không thể xóa quản trị viên hoạt động cuối cùng.", "danger")
    elif StockMovement.query.filter_by(created_by=user.id).first():
        user.active = False
        db.session.commit()
        flash("Tài khoản đã tạo phiếu nên được khóa để giữ nguyên lịch sử.", "warning")
    else:
        db.session.delete(user)
        db.session.commit()
        flash("Đã xóa tài khoản.", "success")
    return redirect(url_for("main.users"))
