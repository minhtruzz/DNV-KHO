import os
import re
from datetime import datetime, timezone
from decimal import Decimal

import click
from dotenv import load_dotenv
from flask import Flask
from flask_login import current_user
from flask_wtf.csrf import CSRFProtect
from sqlalchemy import create_engine
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import SQLAlchemyError
from werkzeug.security import generate_password_hash

from .extensions import db, login_manager

csrf = CSRFProtect()


def create_database(database_uri):
    url = make_url(str(database_uri))
    database_name = url.database
    if url.get_backend_name() != "mysql" or not database_name:
        raise click.ClickException("Database creation requires a MySQL URL with a database name.")
    if not re.fullmatch(r"[A-Za-z0-9_]+", database_name):
        raise click.ClickException("MYSQL_DATABASE may contain only letters, numbers, and underscores.")

    server_engine = create_engine(url.set(database=None), pool_pre_ping=True)
    try:
        quoted_name = server_engine.dialect.identifier_preparer.quote_identifier(database_name)
        with server_engine.begin() as connection:
            connection.exec_driver_sql(
                f"CREATE DATABASE IF NOT EXISTS {quoted_name} "
                "CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
            )
    except SQLAlchemyError as error:
        original_error = getattr(error, "orig", None)
        mysql_error_code = (
            original_error.args[0]
            if original_error is not None and original_error.args
            else None
        )
        if mysql_error_code == 1045:
            message = (
                "MySQL refused the login (1045). Check MYSQL_HOST, MYSQL_PORT, "
                "MYSQL_USER, and MYSQL_PASSWORD in .env. XAMPP root often has an "
                "empty password only if you have not set one."
            )
        elif mysql_error_code == 1044:
            message = (
                f"MySQL login succeeded, but this account cannot create {database_name}. "
                "Grant CREATE DATABASE permission or use an account that has it."
            )
        else:
            message = (
                f"Could not create database {database_name}. Check the MySQL server, "
                "connection settings, and database permissions."
            )
        raise click.ClickException(
            f"{message} Details: {error}"
        ) from error
    finally:
        server_engine.dispose()


def ensure_database_available(database_uri):
    database_name = make_url(str(database_uri)).database
    try:
        with db.engine.connect():
            return
    except SQLAlchemyError as error:
        original_error = getattr(error, "orig", None)
        mysql_error_code = (
            original_error.args[0]
            if original_error is not None and original_error.args
            else None
        )
        if mysql_error_code == 1049:
            create_database(database_uri)
            return
        if mysql_error_code == 1045:
            raise click.ClickException(
                "MySQL refused the login (1045). Check MYSQL_HOST, MYSQL_PORT, "
                "MYSQL_USER, and MYSQL_PASSWORD in .env."
            ) from error
        raise click.ClickException(
            f"Could not connect to database {database_name}. Check the MySQL "
            f"connection settings. Details: {error}"
        ) from error


def create_app(test_config=None):
    load_dotenv()
    app = Flask(__name__)
    app.config.from_mapping(
        SECRET_KEY=os.getenv("SECRET_KEY"),
        SQLALCHEMY_TRACK_MODIFICATIONS=False,
        DEBUG=os.getenv("FLASK_DEBUG", "false").lower() == "true",
    )
    if test_config:
        app.config.update(test_config)
    if not app.config.get("SECRET_KEY"):
        raise RuntimeError("SECRET_KEY is required. Copy .env.example to .env and set a random secret.")

    if not app.config.get("SQLALCHEMY_DATABASE_URI"):
        mysql_host = os.getenv("MYSQL_HOST", "127.0.0.1")
        query = {"charset": "utf8mb4"}
        if mysql_host not in ("127.0.0.1", "localhost"):
            query["ssl_ca"] = "/etc/ssl/certs/ca-certificates.crt"
            query["ssl_verify_cert"] = "true"

        app.config["SQLALCHEMY_DATABASE_URI"] = URL.create(
            "mysql+pymysql",
            username=os.getenv("MYSQL_USER", "root"),
            password=os.getenv("MYSQL_PASSWORD", ""),
            host=mysql_host,
            port=int(os.getenv("MYSQL_PORT", "3306")),
            database=os.getenv("MYSQL_DATABASE", "DNV_KHO"),
            query=query,
        )
        app.config["SQLALCHEMY_ENGINE_OPTIONS"] = {"pool_pre_ping": True}

    db.init_app(app)
    login_manager.init_app(app)
    csrf.init_app(app)
    login_manager.login_view = "auth.login"
    login_manager.login_message = "Vui lòng đăng nhập để tiếp tục."
    login_manager.login_message_category = "warning"

    from . import models
    from .auth import bp as auth_bp
    from .routes import bp

    app.register_blueprint(auth_bp)
    app.register_blueprint(bp)

    @app.template_filter("quantity")
    def format_quantity(value):
        number = Decimal(str(value or 0))
        return f"{number:,.3f}".rstrip("0").rstrip(".")

    @app.context_processor
    def inject_layout_values():
        return {
            "active_user": current_user,
            "now": lambda: datetime.now(timezone.utc).astimezone(),
        }

    @app.cli.command("init-db")
    def init_db_command():
        """Create the MySQL database/tables and set up the first administrator."""
        database_name = make_url(str(app.config["SQLALCHEMY_DATABASE_URI"])).database
        click.confirm(
            f"Create database/tables in {database_name} if needed?",
            abort=True,
        )
        ensure_database_available(app.config["SQLALCHEMY_DATABASE_URI"])
        db.create_all()
        if models.User.query.first():
            click.echo("Database tables are ready. An administrator already exists.")
            return
        username = click.prompt("Admin username")
        password = click.prompt("Admin password", hide_input=True, confirmation_prompt=True)
        if not username.strip():
            raise click.ClickException("Username cannot be empty.")
        if len(password) < 12:
            raise click.ClickException("Password must be at least 12 characters.")
        user = models.User(
            username=username.strip(),
            password_hash=generate_password_hash(password),
            role="admin",
        )
        db.session.add(user)
        db.session.commit()
        click.echo("Database initialized and administrator created.")

    @app.cli.command("create-database")
    def create_database_command():
        """Create the configured MySQL database without creating its tables."""
        database_name = make_url(str(app.config["SQLALCHEMY_DATABASE_URI"])).database
        click.confirm(f"Create database {database_name} if it does not exist?", abort=True)
        create_database(app.config["SQLALCHEMY_DATABASE_URI"])
        click.echo(f"Database {database_name} is ready.")

    @app.cli.command("create-user")
    @click.option("--role", type=click.Choice(["admin", "staff"]), default="staff", show_default=True)
    def create_user_command(role):
        """Create another administrator or warehouse staff account."""
        username = click.prompt("Username").strip()
        if not username or models.User.query.filter_by(username=username).first():
            raise click.ClickException("Username is empty or already exists.")
        password = click.prompt("Password", hide_input=True, confirmation_prompt=True)
        if len(password) < 12:
            raise click.ClickException("Password must be at least 12 characters.")
        db.session.add(models.User(
            username=username,
            password_hash=generate_password_hash(password),
            role=role,
        ))
        db.session.commit()
        click.echo(f"Created {role} account: {username}")

    return app
