import unittest
from io import BytesIO
from decimal import Decimal
from unittest.mock import MagicMock, patch

import click
from openpyxl import load_workbook
from sqlalchemy.exc import IntegrityError, OperationalError
from werkzeug.security import generate_password_hash

from app import create_app, create_database, ensure_database_available
from app.extensions import db
from app.models import Category, Contact, Product, StockLevel, StockMovement, User, Warehouse


class WarehouseWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({
            "TESTING": True,
            "SECRET_KEY": "test-secret",
            "SQLALCHEMY_DATABASE_URI": "sqlite://",
            "WTF_CSRF_ENABLED": False,
        })
        self.context = self.app.app_context()
        self.context.push()
        db.create_all()
        user = User(username="admin", password_hash=generate_password_hash("test-password"), role="admin")
        product = Product(sku="ITEM-01", name="Test item", unit="cái", min_stock=Decimal("2"))
        self.source = Warehouse(code="A", name="Kho A")
        self.destination = Warehouse(code="B", name="Kho B")
        db.session.add_all([user, product, self.source, self.destination])
        db.session.commit()
        self.product_id = product.id
        self.client = self.app.test_client()
        self.client.post("/login", data={"username": "admin", "password": "test-password"})

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        db.engine.dispose()
        self.context.pop()

    def post_movement(self, kind, quantity, from_id="", to_id=""):
        return self.client.post("/movements/new", data={
            "kind": kind,
            "product_id": self.product_id,
            "quantity": str(quantity),
            "from_warehouse_id": str(from_id),
            "to_warehouse_id": str(to_id),
        })

    def test_receipt_then_transfer_updates_both_warehouse_balances(self):
        self.post_movement("receipt", "10", to_id=self.source.id)
        self.post_movement("transfer", "3", from_id=self.source.id, to_id=self.destination.id)

        balances = {
            level.warehouse_id: level.quantity
            for level in StockLevel.query.filter_by(product_id=self.product_id).all()
        }
        self.assertEqual(balances[self.source.id], Decimal("7.000"))
        self.assertEqual(balances[self.destination.id], Decimal("3.000"))
        self.assertEqual(StockMovement.query.count(), 2)

    def test_issue_cannot_make_stock_negative(self):
        response = self.post_movement("issue", "1", from_id=self.source.id)

        self.assertEqual(response.status_code, 302)
        self.assertEqual(StockMovement.query.count(), 0)
        self.assertEqual(StockLevel.query.count(), 0)

    def test_movement_rejects_precision_beyond_supported_unit_scale(self):
        response = self.post_movement("receipt", "0.0001", to_id=self.source.id)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(StockMovement.query.count(), 0)

    def test_receipt_rejects_customer_contact(self):
        from app.models import Contact

        customer = Contact(name="Customer", kind="customer")
        db.session.add(customer)
        db.session.commit()
        response = self.client.post("/movements/new", data={
            "kind": "receipt",
            "product_id": self.product_id,
            "quantity": "1",
            "to_warehouse_id": self.destination.id,
            "contact_id": customer.id,
        })

        self.assertEqual(response.status_code, 200)
        self.assertEqual(StockMovement.query.count(), 0)

    def test_database_creator_uses_quoted_if_not_exists_statement(self):
        engine = MagicMock()
        engine.dialect.identifier_preparer.quote_identifier.return_value = "`DNV_KHO`"
        with patch("app.create_engine", return_value=engine):
            create_database("mysql+pymysql://user:secret@localhost/DNV_KHO")

        connection = engine.begin.return_value.__enter__.return_value
        statement = connection.exec_driver_sql.call_args.args[0]
        self.assertIn("CREATE DATABASE IF NOT EXISTS `DNV_KHO`", statement)
        self.assertIn("utf8mb4", statement)
        engine.dispose.assert_called_once()

    def test_database_creator_rejects_unsafe_database_names(self):
        with patch("app.create_engine") as engine_factory:
            with self.assertRaises(click.ClickException):
                create_database("mysql+pymysql://user:secret@localhost/DNV-KHO")
        engine_factory.assert_not_called()

    def test_database_creator_explains_mysql_login_failure(self):
        engine = MagicMock()
        engine.begin.side_effect = OperationalError(
            "connect", {}, Exception(1045, "Access denied")
        )
        with patch("app.create_engine", return_value=engine):
            with self.assertRaises(click.ClickException) as raised:
                create_database("mysql+pymysql://user:secret@localhost/DNV_KHO")

        self.assertIn("MySQL refused the login (1045)", str(raised.exception))
        self.assertIn("MYSQL_PASSWORD", str(raised.exception))
        engine.dispose.assert_called_once()

    def test_init_accepts_an_already_imported_database(self):
        with patch("app.create_database") as create_database_mock:
            ensure_database_available(self.app.config["SQLALCHEMY_DATABASE_URI"])

        create_database_mock.assert_not_called()

    def test_movement_database_constraint_rejects_same_warehouse_transfer(self):
        from app.models import StockMovement

        invalid_movement = StockMovement(
            reference="INVALID-TRANSFER",
            kind="transfer",
            product_id=self.product_id,
            quantity=Decimal("1"),
            from_warehouse_id=self.source.id,
            to_warehouse_id=self.source.id,
            created_by=User.query.first().id,
        )
        db.session.add(invalid_movement)
        with self.assertRaises(IntegrityError):
            db.session.commit()
        db.session.rollback()

    def test_cancel_movement_posts_reversal_and_preserves_original(self):
        self.post_movement("receipt", "5", to_id=self.source.id)
        original = StockMovement.query.first()

        response = self.client.post(f"/movements/{original.id}/cancel")

        self.assertEqual(response.status_code, 302)
        self.assertEqual(StockMovement.query.count(), 2)
        self.assertEqual(StockLevel.query.filter_by(warehouse_id=self.source.id).first().quantity, 0)
        reversal = StockMovement.query.filter_by(note=f"Hoàn tác phiếu {original.reference}").first()
        self.assertIsNotNone(reversal)
        self.client.post(f"/movements/{reversal.id}/cancel")
        self.assertEqual(StockMovement.query.count(), 2)
        self.assertEqual(StockLevel.query.filter_by(warehouse_id=self.source.id).first().quantity, 0)
        history = self.client.get("/movements")
        self.assertIn("Đã hoàn tác", history.get_data(as_text=True))
        self.assertIn("Phiếu bù", history.get_data(as_text=True))

    def test_product_edit_and_delete_preserve_transaction_history(self):
        self.post_movement("receipt", "5", to_id=self.source.id)
        self.post_movement("issue", "5", from_id=self.source.id)
        response = self.client.post(f"/products/{self.product_id}/edit", data={
            "sku": "ITEM-UPDATED",
            "name": "Updated item",
            "unit": "thùng",
            "min_stock": "4",
            "category_id": "",
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(db.session.get(Product, self.product_id).sku, "ITEM-UPDATED")

        self.client.post(f"/products/{self.product_id}/delete")

        product = db.session.get(Product, self.product_id)
        self.assertFalse(product.active)
        self.assertEqual(StockMovement.query.count(), 2)

    def test_category_edit_and_delete_unassign_products(self):
        category = Category(name="Old category")
        db.session.add(category)
        db.session.flush()
        product = db.session.get(Product, self.product_id)
        product.category_id = category.id
        db.session.commit()

        response = self.client.post(f"/categories/{category.id}/edit", data={
            "name": "New category",
            "note": "Updated",
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(db.session.get(Category, category.id).name, "New category")

        self.client.post(f"/categories/{category.id}/delete")

        self.assertIsNone(db.session.get(Product, self.product_id).category_id)
        self.assertIsNone(db.session.get(Category, category.id))

    def test_warehouse_delete_is_blocked_while_stock_remains(self):
        self.post_movement("receipt", "5", to_id=self.source.id)

        self.client.post(f"/warehouses/{self.source.id}/delete")

        self.assertTrue(db.session.get(Warehouse, self.source.id).active)
        self.assertEqual(StockLevel.query.filter_by(warehouse_id=self.source.id).first().quantity, 5)

    def test_contact_delete_deactivates_contact_with_history(self):
        supplier = Contact(name="Supplier", kind="supplier")
        db.session.add(supplier)
        db.session.commit()
        self.client.post("/movements/new", data={
            "kind": "receipt",
            "product_id": self.product_id,
            "quantity": "1",
            "to_warehouse_id": self.source.id,
            "contact_id": supplier.id,
        })

        self.client.post(f"/contacts/{supplier.id}/delete")

        self.assertFalse(db.session.get(Contact, supplier.id).active)
        self.assertEqual(StockMovement.query.filter_by(contact_id=supplier.id).count(), 1)

    def test_admin_can_create_edit_and_delete_staff_account(self):
        created = self.client.post("/users", data={
            "username": "staff-one",
            "role": "staff",
            "password": "initial-staff-password",
            "confirmation": "initial-staff-password",
        })
        staff = User.query.filter_by(username="staff-one").first()
        self.assertEqual(created.status_code, 302)
        self.assertIsNotNone(staff)

        self.client.post(f"/users/{staff.id}/edit", data={
            "username": "staff-updated",
            "role": "staff",
            "active": "1",
            "new_password": "",
        })
        self.assertIsNotNone(User.query.filter_by(username="staff-updated").first())

        self.client.post(f"/users/{staff.id}/delete")

        self.assertIsNone(db.session.get(User, staff.id))

    def test_admin_cannot_remove_last_active_admin(self):
        self.client.post(f"/users/{User.query.filter_by(username='admin').first().id}/delete")
        self.client.post(f"/users/{User.query.filter_by(username='admin').first().id}/edit", data={
            "username": "admin",
            "role": "staff",
            "active": "1",
            "new_password": "",
        })

        self.assertEqual(User.query.filter_by(active=True, role="admin").count(), 1)

    def test_login_rejects_wrong_password(self):
        self.client.post("/logout")
        response = self.client.post("/login", data={
            "username": "admin",
            "password": "wrong-password",
        })

        self.assertEqual(response.status_code, 200)
        self.assertIn("không đúng", response.get_data(as_text=True))

    def test_dnv_logo_is_used_as_favicon_and_login_logo(self):
        self.client.post("/logout")
        page = self.client.get("/login")
        image = self.client.get("/static/favicon-dnv.png")
        image_data = image.get_data()
        image.close()

        self.assertIn("favicon-dnv.png", page.get_data(as_text=True))
        self.assertEqual(image.status_code, 200)
        self.assertEqual(image.mimetype, "image/png")
        self.assertTrue(image_data.startswith(b"\x89PNG\r\n\x1a\n"))

    def test_admin_can_change_password(self):
        response = self.client.post("/account/password", data={
            "current_password": "test-password",
            "new_password": "new-secure-password",
            "confirmation": "new-secure-password",
        })

        self.assertEqual(response.status_code, 302)
        self.assertTrue(User.query.filter_by(username="admin").first().check_password("new-secure-password"))

    def test_dashboard_and_inventory_render_after_login(self):
        self.post_movement("receipt", "10", to_id=self.source.id)

        dashboard = self.client.get("/")
        inventory = self.client.get("/inventory")

        self.assertEqual(dashboard.status_code, 200)
        self.assertIn("Tổng lượng tồn", dashboard.get_data(as_text=True))
        self.assertEqual(inventory.status_code, 200)
        self.assertIn("10", inventory.get_data(as_text=True))

    def test_dashboard_warns_below_five_but_not_at_five(self):
        below = Product(sku="LOW-04", name="Below threshold", min_stock=Decimal("0"))
        at_limit = Product(sku="LIMIT-05", name="At threshold", min_stock=Decimal("0"))
        db.session.add_all([below, at_limit])
        db.session.flush()
        db.session.add_all([
            StockLevel(product_id=below.id, warehouse_id=self.source.id, quantity=Decimal("4")),
            StockLevel(product_id=at_limit.id, warehouse_id=self.source.id, quantity=Decimal("5")),
        ])
        db.session.commit()

        response = self.client.get("/")
        page = response.get_data(as_text=True)

        self.assertIn("LOW-04", page)
        self.assertNotIn("LIMIT-05", page)

    def test_new_product_form_defaults_minimum_stock_to_five(self):
        response = self.client.get("/products")

        self.assertIn('name="min_stock" type="number" min="0" step="0.001" value="5"', response.get_data(as_text=True))

    def test_management_pages_render(self):
        db.session.add_all([
            Category(name="Test category"),
            Contact(name="Test supplier", kind="supplier"),
        ])
        db.session.commit()
        for path in (
            "/products",
            f"/products/{self.product_id}/edit",
            "/categories",
            "/categories/1/edit",
            "/warehouses",
            f"/warehouses/{self.source.id}/edit",
            "/contacts",
            "/contacts/1/edit",
            "/movements/new",
            "/movements",
            "/inventory",
            "/users",
            f"/users/{User.query.filter_by(username='admin').first().id}/edit",
        ):
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 200)

    def test_movement_form_warns_before_recording_transaction(self):
        response = self.client.get("/movements/new")

        self.assertEqual(response.status_code, 200)
        self.assertIn("Bạn có chắc chắn muốn ghi nhận giao dịch này?", response.get_data(as_text=True))

    def test_operational_excel_exports_return_valid_workbooks(self):
        category = Category(name="Export category")
        supplier = Contact(name="Export supplier", kind="supplier")
        product = db.session.get(Product, self.product_id)
        product.category = category
        db.session.add_all([category, supplier])
        db.session.commit()
        self.client.post("/movements/new", data={
            "kind": "receipt",
            "product_id": self.product_id,
            "quantity": "8",
            "to_warehouse_id": self.source.id,
            "contact_id": supplier.id,
        })

        for path in (
            "/products/export.xlsx",
            "/categories/export.xlsx",
            "/warehouses/export.xlsx",
            "/contacts/export.xlsx",
            "/inventory/export.xlsx",
            "/movements/export.xlsx",
        ):
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 200)
                self.assertIn(".xlsx", response.headers["Content-Disposition"])
                workbook = load_workbook(BytesIO(response.data), read_only=True)
                self.assertGreaterEqual(workbook.active.max_row, 1)

    def test_excel_export_preserves_filters_and_untrusted_text_as_text(self):
        product = db.session.get(Product, self.product_id)
        product.sku = "=1+1"
        db.session.add(Product(sku="OTHER-01", name="Second product", unit="cái"))
        db.session.commit()

        response = self.client.get("/products/export.xlsx?q=ITEM")
        workbook = load_workbook(BytesIO(response.data), data_only=False)
        exported_sku = workbook.active["A2"]

        self.assertEqual(workbook.active.max_row, 2)
        self.assertEqual(exported_sku.value, "=1+1")
        self.assertEqual(exported_sku.data_type, "s")
        workbook.close()

    def test_movement_excel_export_applies_kind_and_date_filters(self):
        self.post_movement("receipt", "8", to_id=self.source.id)
        self.post_movement("issue", "2", from_id=self.source.id)

        response = self.client.get("/movements/export.xlsx?kind=issue&start=2000-01-01")
        workbook = load_workbook(BytesIO(response.data), read_only=True)

        self.assertEqual(workbook.active.max_row, 2)
        self.assertEqual(workbook.active["C2"].value, "Xuất kho")
        workbook.close()


if __name__ == "__main__":
    unittest.main()
