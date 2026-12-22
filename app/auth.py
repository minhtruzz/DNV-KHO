from urllib.parse import urlsplit

from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required, login_user, logout_user
from werkzeug.security import generate_password_hash

from .extensions import db
from .models import User

bp = Blueprint("auth", __name__)


@bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("main.dashboard"))
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        user = User.query.filter_by(username=username, active=True).first()
        if user and user.check_password(password):
            login_user(user)
            next_url = request.args.get("next")
            if (
                next_url
                and next_url.startswith("/")
                and not next_url.startswith("//")
                and "\\" not in next_url
                and not urlsplit(next_url).netloc
            ):
                return redirect(next_url)
            return redirect(url_for("main.dashboard"))
        flash("Tên đăng nhập hoặc mật khẩu không đúng.", "danger")
    return render_template("login.html")


@bp.post("/logout")
def logout():
    logout_user()
    flash("Bạn đã đăng xuất.", "success")
    return redirect(url_for("auth.login"))


@bp.route("/account/password", methods=["GET", "POST"])
@login_required
def change_password():
    if request.method == "POST":
        current_password = request.form.get("current_password", "")
        new_password = request.form.get("new_password", "")
        confirmation = request.form.get("confirmation", "")
        if not current_user.check_password(current_password):
            flash("Mật khẩu hiện tại không đúng.", "danger")
        elif len(new_password) < 12:
            flash("Mật khẩu mới phải có ít nhất 12 ký tự.", "danger")
        elif new_password != confirmation:
            flash("Mật khẩu xác nhận không khớp.", "danger")
        elif current_user.check_password(new_password):
            flash("Mật khẩu mới phải khác mật khẩu hiện tại.", "danger")
        else:
            current_user.password_hash = generate_password_hash(new_password)
            db.session.commit()
            flash("Đã đổi mật khẩu thành công.", "success")
            return redirect(url_for("main.dashboard"))
    return render_template("password_change.html")
