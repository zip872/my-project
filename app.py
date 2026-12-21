"""
Точка входа веб-приложения «Система бронирования гостиницы» (app.py).
"""

import csv
import io
from datetime import date, timedelta
from decimal import Decimal
from flask import Flask, render_template, request, redirect, url_for, session, flash, Response

from config import Config
from modules.auth import (
    login_required, role_required, authenticate_user, mask_client_doc,
    get_all_users, create_user, set_user_blocked, update_user_role
)
from modules.rooms import get_all_rooms, create_room, toggle_room_active
from modules.clients import get_all_clients, create_client
from modules.bookings import (
    search_available_rooms, create_booking, check_in_booking,
    complete_booking, cancel_booking, get_booking_history, get_revenue_summary
)
from modules.audit import get_audit_logs

app = Flask(__name__)
app.secret_key = Config.SECRET_KEY
app.jinja_env.filters["mask_doc"] = mask_client_doc


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        try:
            user = authenticate_user(request.form["username"], request.form["password"])
            session["user_id"] = user["id"]
            session["username"] = user["username"]
            session["full_name"] = user["full_name"]
            session["role"] = user["role"]
            return redirect(url_for("index"))
        except (ValueError, PermissionError) as e:
            flash(str(e), "error")
    return render_template("login.html")


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.route("/", methods=["GET", "POST"])
@login_required
def index():
    today = date.today()
    check_in_str = request.values.get("check_in", today.isoformat())
    check_out_str = request.values.get("check_out", (today + timedelta(days=1)).isoformat())
    guests_count = int(request.values.get("guests_count", 1))

    available_rooms = []
    clients = get_all_clients()

    try:
        check_in = date.fromisoformat(check_in_str)
        check_out = date.fromisoformat(check_out_str)
        available_rooms = search_available_rooms(check_in, check_out, guests_count)
    except ValueError as e:
        flash(str(e), "error")

    return render_template(
        "index.html",
        rooms=available_rooms,
        clients=clients,
        check_in=check_in_str,
        check_out=check_out_str,
        guests_count=guests_count,
    )


@app.route("/bookings/create", methods=["POST"])
@login_required
def book_room():
    try:
        create_booking(
            room_id=int(request.form["room_id"]),
            client_id=int(request.form["client_id"]),
            check_in=date.fromisoformat(request.form["check_in"]),
            check_out=date.fromisoformat(request.form["check_out"]),
            guests_count=int(request.form["guests_count"]),
            actor_id=session["user_id"],
        )
        flash("Бронирование успешно создано.", "success")
    except Exception as e:
        flash(f"Ошибка бронирования: {e}", "error")
    return redirect(url_for("bookings_list"))


@app.route("/bookings")
@login_required
def bookings_list():
    status_filter = request.args.get("status") or None
    bookings = get_booking_history(status=status_filter)
    return render_template("bookings.html", bookings=bookings, status_filter=status_filter)


@app.route("/bookings/<int:booking_id>/<action>", methods=["POST"])
@login_required
def booking_action(booking_id: int, action: str):
    actor_id = session["user_id"]
    ok = False
    if action == "checkin":
        ok = check_in_booking(booking_id, actor_id)
    elif action == "complete":
        ok = complete_booking(booking_id, actor_id)
    elif action == "cancel":
        ok = cancel_booking(booking_id, actor_id)

    flash("Статус обновлён." if ok else "Недопустимая смена статуса.", "success" if ok else "error")
    return redirect(url_for("bookings_list"))


@app.route("/rooms", methods=["GET", "POST"])
@login_required
def rooms_list():
    if request.method == "POST" and session.get("role") in ("manager", "admin"):
        try:
            create_room(
                room_number=request.form["room_number"],
                category=request.form["category"],
                capacity=int(request.form["capacity"]),
                price_per_night=Decimal(request.form["price_per_night"]),
                actor_id=session["user_id"],
            )
            flash("Номер добавлен.", "success")
        except Exception as e:
            flash(str(e), "error")
        return redirect(url_for("rooms_list"))

    return render_template("rooms.html", rooms=get_all_rooms())


@app.route("/rooms/<int:room_id>/toggle", methods=["POST"])
@role_required("manager", "admin")
def room_toggle(room_id: int):
    is_active = request.form.get("is_active") == "1"
    toggle_room_active(room_id, is_active, session["user_id"])
    return redirect(url_for("rooms_list"))


@app.route("/clients", methods=["GET", "POST"])
@login_required
def clients_list():
    if request.method == "POST":
        try:
            create_client(
                full_name=request.form["full_name"],
                phone=request.form["phone"],
                email=request.form.get("email"),
                doc_number=request.form.get("doc_number"),
                actor_id=session["user_id"],
            )
            flash("Клиент зарегистрирован.", "success")
        except Exception as e:
            flash(str(e), "error")
        return redirect(url_for("clients_list"))

    q = request.args.get("q")
    return render_template("clients.html", clients=get_all_clients(q), q=q or "")


@app.route("/reports")
@role_required("manager", "admin")
def reports():
    today = date.today()
    date_from = date.fromisoformat(request.args.get("date_from", today.replace(day=1).isoformat()))
    date_to = date.fromisoformat(request.args.get("date_to", (today + timedelta(days=30)).isoformat()))
    summary = get_revenue_summary(date_from, date_to)
    return render_template("reports.html", summary=summary, date_from=date_from.isoformat(), date_to=date_to.isoformat())


@app.route("/reports/export.csv")
@role_required("manager", "admin")
def export_bookings_csv():
    bookings = get_booking_history()
    output = io.StringIO()
    output.write("\ufeff")
    writer = csv.writer(output, delimiter=";")
    writer.writerow(["ID", "Номер", "Категория", "Клиент", "Телефон", "Заезд", "Выезд", "Гостей", "Сумма", "Статус", "Оформил"])
    for b in bookings:
        writer.writerow([
            b["id"], b["room_number"], b["category"], b["client_name"], b["client_phone"],
            b["check_in"], b["check_out"], b["guests_count"], b["total_cost"], b["status"], b["manager_name"] or ""
        ])
    return Response(
        output.getvalue(),
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": "attachment; filename=bookings_report.csv"},
    )


@app.route("/admin", methods=["GET", "POST"])
@role_required("admin")
def admin_panel():
    if request.method == "POST":
        try:
            create_user(
                username=request.form["username"],
                plain_password=request.form["password"],
                full_name=request.form["full_name"],
                role=request.form["role"],
                actor_id=session["user_id"],
            )
            flash("Сотрудник добавлен.", "success")
        except Exception as e:
            flash(str(e), "error")
        return redirect(url_for("admin_panel"))

    return render_template("admin.html", users=get_all_users(), logs=get_audit_logs(100))


@app.route("/admin/users/<int:user_id>/block", methods=["POST"])
@role_required("admin")
def admin_toggle_block(user_id: int):
    try:
        block = request.form.get("block") == "1"
        set_user_blocked(user_id, block, session["user_id"])
        flash("Статус блокировки изменён.", "success")
    except ValueError as e:
        flash(str(e), "error")
    return redirect(url_for("admin_panel"))


@app.route("/admin/users/<int:user_id>/role", methods=["POST"])
@role_required("admin")
def admin_change_role(user_id: int):
    try:
        update_user_role(user_id, request.form["role"], session["user_id"])
        flash("Роль сотрудника обновлена.", "success")
    except ValueError as e:
        flash(str(e), "error")
    return redirect(url_for("admin_panel"))


if __name__ == "__main__":
    app.run(debug=True)
