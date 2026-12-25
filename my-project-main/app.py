"""
Точка входа веб-приложения «Система бронирования гостиницы» (app.py).
Реализует авторизацию, управление профилем, разграничение прав по 3 ролям,
персонализацию данных, поиск/фильтрацию/сортировку, архивирование и восстановление номеров,
аналитику с графиками, экспорт CSV, журнал аудита и внутренние уведомления.
"""

import csv
import io
from datetime import date, timedelta
from decimal import Decimal
from flask import Flask, render_template, request, redirect, url_for, session, flash, Response

from config import Config
from modules.auth import (
    login_required, role_required, authenticate_user, mask_client_doc,
    get_all_users, get_users_stats, create_user, set_user_blocked, update_user_role,
    get_user_by_id, update_user_profile, change_user_password, ROLE_LABELS
)
from modules.rooms import (
    get_all_rooms, get_room_categories, create_room, update_room,
    archive_room, restore_room
)
from modules.clients import get_all_clients, create_client, update_client
from modules.bookings import (
    search_available_rooms, create_booking, check_in_booking,
    complete_booking, cancel_booking, get_booking_history, get_revenue_summary
)
from modules.audit import get_audit_logs
from modules.notifications import (
    get_user_notifications, get_unread_count,
    mark_notification_read, mark_all_notifications_read
)

app = Flask(__name__)
app.secret_key = Config.SECRET_KEY
app.jinja_env.filters["mask_doc"] = mask_client_doc


@app.context_processor
def inject_global_context():
    if "user_id" in session:
        return {
            "unread_notifications_count": get_unread_count(session["user_id"]),
            "role_labels": ROLE_LABELS,
        }
    return {"unread_notifications_count": 0, "role_labels": ROLE_LABELS}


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


@app.route("/profile", methods=["GET", "POST"])
@login_required
def profile():
    user_id = session["user_id"]
    if request.method == "POST":
        action = request.form.get("action")
        try:
            if action == "update_info":
                updated = update_user_profile(
                    user_id=user_id,
                    full_name=request.form["full_name"],
                    email=request.form.get("email"),
                )
                session["full_name"] = updated["full_name"]
                flash("Данные профиля обновлены.", "success")
            elif action == "change_password":
                change_user_password(
                    user_id=user_id,
                    current_password=request.form["current_password"],
                    new_password=request.form["new_password"],
                )
                flash("Пароль успешно изменён.", "success")
        except ValueError as e:
            flash(str(e), "error")
        return redirect(url_for("profile"))

    user = get_user_by_id(user_id)
    return render_template("profile.html", user=user)


@app.route("/notifications")
@login_required
def notifications_list():
    unread_only = request.args.get("unread") == "1"
    items = get_user_notifications(session["user_id"], unread_only=unread_only)
    return render_template("notifications.html", notifications=items, unread_only=unread_only)


@app.route("/notifications/<int:notif_id>/read", methods=["POST"])
@login_required
def notification_read(notif_id: int):
    mark_notification_read(notif_id, session["user_id"])
    return redirect(url_for("notifications_list"))


@app.route("/notifications/read-all", methods=["POST"])
@login_required
def notifications_read_all():
    count = mark_all_notifications_read(session["user_id"])
    flash(f"Отмечено прочитанными уведомлений: {count}.", "success")
    return redirect(url_for("notifications_list"))


@app.route("/", methods=["GET", "POST"])
@login_required
def index():
    today = date.today()
    check_in_str = request.values.get("check_in", today.isoformat())
    check_out_str = request.values.get("check_out", (today + timedelta(days=1)).isoformat())
    guests_count = int(request.values.get("guests_count", 1) or 1)
    category = request.values.get("category") or None
    max_price_raw = request.values.get("max_price")
    max_price = Decimal(max_price_raw) if max_price_raw else None
    sort_by = request.values.get("sort_by", "price_per_night")
    sort_dir = request.values.get("sort_dir", "asc")

    available_rooms = []
    clients = get_all_clients()
    categories = get_room_categories()

    try:
        check_in = date.fromisoformat(check_in_str)
        check_out = date.fromisoformat(check_out_str)
        available_rooms = search_available_rooms(
            check_in=check_in,
            check_out=check_out,
            guests_count=guests_count,
            category=category,
            max_price=max_price,
            sort_by=sort_by,
            sort_dir=sort_dir,
        )
    except ValueError as e:
        flash(str(e), "error")

    return render_template(
        "index.html",
        rooms=available_rooms,
        clients=clients,
        categories=categories,
        check_in=check_in_str,
        check_out=check_out_str,
        guests_count=guests_count,
        category=category or "",
        max_price=max_price_raw or "",
        sort_by=sort_by,
        sort_dir=sort_dir,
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
    q = request.args.get("q") or None
    status_filter = request.args.get("status") or None
    category_filter = request.args.get("category") or None
    date_from_raw = request.args.get("date_from")
    date_to_raw = request.args.get("date_to")
    sort_by = request.args.get("sort_by", "created_at")
    sort_dir = request.args.get("sort_dir", "desc")

    date_from = date.fromisoformat(date_from_raw) if date_from_raw else None
    date_to = date.fromisoformat(date_to_raw) if date_to_raw else None

    bookings = get_booking_history(
        status=status_filter,
        category=category_filter,
        date_from=date_from,
        date_to=date_to,
        search_query=q,
        sort_by=sort_by,
        sort_dir=sort_dir,
        viewer_user_id=session["user_id"],
        viewer_role=session["role"],
    )
    return render_template(
        "bookings.html",
        bookings=bookings,
        categories=get_room_categories(),
        q=q or "",
        status_filter=status_filter or "",
        category_filter=category_filter or "",
        date_from=date_from_raw or "",
        date_to=date_to_raw or "",
        sort_by=sort_by,
        sort_dir=sort_dir,
    )


@app.route("/bookings/export.csv")
@login_required
def export_filtered_bookings_csv():
    try:
        q = request.args.get("q") or None
        status_filter = request.args.get("status") or None
        category_filter = request.args.get("category") or None
        date_from = date.fromisoformat(request.args["date_from"]) if request.args.get("date_from") else None
        date_to = date.fromisoformat(request.args["date_to"]) if request.args.get("date_to") else None
        sort_by = request.args.get("sort_by", "created_at")
        sort_dir = request.args.get("sort_dir", "desc")

        bookings = get_booking_history(
            status=status_filter,
            category=category_filter,
            date_from=date_from,
            date_to=date_to,
            search_query=q,
            sort_by=sort_by,
            sort_dir=sort_dir,
            viewer_user_id=session["user_id"],
            viewer_role=session["role"],
        )

        output = io.StringIO()
        output.write("\ufeff")
        writer = csv.writer(output, delimiter=";")
        writer.writerow(["ID", "Номер", "Категория", "Клиент", "Телефон", "Заезд", "Выезд", "Гостей", "Сумма (руб.)", "Статус", "Оформил"])
        for b in bookings:
            writer.writerow([
                b["id"], b["room_number"], b["category"], b["client_name"], b["client_phone"],
                b["check_in"], b["check_out"], b["guests_count"], b["total_cost"], b["status"], b["manager_name"] or ""
            ])
        return Response(
            output.getvalue(),
            mimetype="text/csv; charset=utf-8",
            headers={"Content-Disposition": "attachment; filename=bookings_filtered.csv"},
        )
    except Exception as e:
        flash(f"Ошибка формирования CSV-файла: {e}", "error")
        return redirect(url_for("bookings_list"))


@app.route("/bookings/<int:booking_id>/<action>", methods=["POST"])
@login_required
def booking_action(booking_id: int, action: str):
    actor_id = session["user_id"]
    actor_role = session["role"]
    try:
        ok = False
        if action == "checkin":
            ok = check_in_booking(booking_id, actor_id, actor_role)
        elif action == "complete":
            ok = complete_booking(booking_id, actor_id, actor_role)
        elif action == "cancel":
            ok = cancel_booking(booking_id, actor_id, actor_role)
        flash("Статус бронирования обновлён." if ok else "Недопустимая смена статуса.", "success" if ok else "error")
    except PermissionError as e:
        flash(str(e), "error")
    return redirect(url_for("bookings_list"))


@app.route("/rooms", methods=["GET", "POST"])
@login_required
def rooms_list():
    if request.method == "POST":
        if session.get("role") not in ("manager", "admin"):
            flash("Недостаточно прав для управления номерным фондом.", "error")
            return redirect(url_for("rooms_list"))
        try:
            create_room(
                room_number=request.form["room_number"],
                category=request.form["category"],
                capacity=int(request.form["capacity"]),
                price_per_night=Decimal(request.form["price_per_night"]),
                actor_id=session["user_id"],
            )
            flash("Номер добавлен в фонд.", "success")
        except Exception as e:
            flash(str(e), "error")
        return redirect(url_for("rooms_list"))

    q = request.args.get("q") or None
    category = request.args.get("category") or None
    min_cap_raw = request.args.get("min_capacity")
    max_price_raw = request.args.get("max_price")
    archive_state = request.args.get("state", "active")
    if archive_state not in ("active", "archived", "all"):
        archive_state = "active"
    sort_by = request.args.get("sort_by", "room_number")
    sort_dir = request.args.get("sort_dir", "asc")

    rooms = get_all_rooms(
        search_query=q,
        category=category,
        min_capacity=int(min_cap_raw) if min_cap_raw else None,
        max_price=Decimal(max_price_raw) if max_price_raw else None,
        archive_state=archive_state,
        sort_by=sort_by,
        sort_dir=sort_dir,
    )
    return render_template(
        "rooms.html",
        rooms=rooms,
        categories=get_room_categories(),
        q=q or "",
        category=category or "",
        min_capacity=min_cap_raw or "",
        max_price=max_price_raw or "",
        state=archive_state,
        sort_by=sort_by,
        sort_dir=sort_dir,
    )


@app.route("/rooms/<int:room_id>/edit", methods=["POST"])
@role_required("manager", "admin")
def room_edit(room_id: int):
    try:
        update_room(
            room_id=room_id,
            room_number=request.form["room_number"],
            category=request.form["category"],
            capacity=int(request.form["capacity"]),
            price_per_night=Decimal(request.form["price_per_night"]),
            actor_id=session["user_id"],
        )
        flash("Параметры номера обновлены.", "success")
    except Exception as e:
        flash(str(e), "error")
    return redirect(url_for("rooms_list", state=request.args.get("state", "active")))


@app.route("/rooms/<int:room_id>/archive", methods=["POST"])
@role_required("manager", "admin")
def room_archive(room_id: int):
    try:
        archive_room(room_id, session["user_id"])
        flash("Номер успешно перемещён в архив.", "success")
    except Exception as e:
        flash(str(e), "error")
    return redirect(url_for("rooms_list", state=request.args.get("state", "active")))


@app.route("/rooms/<int:room_id>/restore", methods=["POST"])
@role_required("manager", "admin")
def room_restore(room_id: int):
    try:
        restore_room(room_id, session["user_id"])
        flash("Номер успешно восстановлен из архива.", "success")
    except Exception as e:
        flash(str(e), "error")
    return redirect(url_for("rooms_list", state=request.args.get("state", "archived")))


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

    q = request.args.get("q") or None
    active_filter = request.args.get("active_filter") or ""
    has_active = True if active_filter == "yes" else (False if active_filter == "no" else None)
    sort_by = request.args.get("sort_by", "full_name")
    sort_dir = request.args.get("sort_dir", "asc")

    clients = get_all_clients(
        search_query=q,
        has_active_bookings=has_active,
        sort_by=sort_by,
        sort_dir=sort_dir,
    )
    return render_template(
        "clients.html",
        clients=clients,
        q=q or "",
        active_filter=active_filter,
        sort_by=sort_by,
        sort_dir=sort_dir,
    )


@app.route("/clients/<int:client_id>/edit", methods=["POST"])
@login_required
def client_edit(client_id: int):
    try:
        update_client(
            client_id=client_id,
            full_name=request.form["full_name"],
            phone=request.form["phone"],
            email=request.form.get("email"),
            doc_number=request.form.get("doc_number"),
            actor_id=session["user_id"],
        )
        flash("Карточка клиента обновлена.", "success")
    except Exception as e:
        flash(str(e), "error")
    return redirect(url_for("clients_list"))


@app.route("/reports")
@role_required("manager", "admin")
def reports():
    today = date.today()
    date_from = date.fromisoformat(request.args.get("date_from", (today - timedelta(days=30)).isoformat()))
    date_to = date.fromisoformat(request.args.get("date_to", (today + timedelta(days=30)).isoformat()))
    summary = get_revenue_summary(date_from, date_to)
    return render_template("reports.html", summary=summary, date_from=date_from.isoformat(), date_to=date_to.isoformat())


@app.route("/reports/export.csv")
@role_required("manager", "admin")
def export_analytics_csv():
    try:
        today = date.today()
        date_from = date.fromisoformat(request.args.get("date_from", (today - timedelta(days=30)).isoformat()))
        date_to = date.fromisoformat(request.args.get("date_to", (today + timedelta(days=30)).isoformat()))
        summary = get_revenue_summary(date_from, date_to)

        output = io.StringIO()
        output.write("\ufeff")
        writer = csv.writer(output, delimiter=";")
        writer.writerow(["Аналитический отчёт гостиницы за период", f"{date_from} — {date_to}"])
        writer.writerow([])
        writer.writerow(["Показатель", "Значение"])
        writer.writerow(["Подтверждённых проживаний", summary["bookings_count"]])
        writer.writerow(["Суммарная выручка (руб.)", summary["total_revenue"]])
        writer.writerow(["Продано номеро-ночей", summary["total_nights"]])
        writer.writerow(["Средний чек (руб.)", round(float(summary["avg_check"]), 2)])
        writer.writerow(["Загруженность фонда (%)", summary["occupancy_rate"]])
        writer.writerow(["Отменённых броней", summary["cancelled_count"]])
        writer.writerow(["Доля отмен (%)", summary["cancellation_rate"]])
        writer.writerow([])
        writer.writerow(["Категория номера", "Количество броней", "Ночей", "Выручка (руб.)"])
        for row in summary["by_category"]:
            writer.writerow([row["category"], row["count"], row["nights"], row["revenue"]])

        return Response(
            output.getvalue(),
            mimetype="text/csv; charset=utf-8",
            headers={"Content-Disposition": f"attachment; filename=analytics_{date_from}_{date_to}.csv"},
        )
    except Exception as e:
        flash(f"Ошибка выгрузки аналитического отчёта: {e}", "error")
        return redirect(url_for("reports"))


@app.route("/admin", methods=["GET", "POST"])
@role_required("admin")
def admin_panel():
    if request.method == "POST":
        try:
            create_user(
                username=request.form["username"],
                plain_password=request.form["password"],
                full_name=request.form["full_name"],
                email=request.form.get("email"),
                role=request.form["role"],
                actor_id=session["user_id"],
            )
            flash("Сотрудник добавлен.", "success")
        except Exception as e:
            flash(str(e), "error")
        return redirect(url_for("admin_panel"))

    user_q = request.args.get("user_q") or None
    role_filter = request.args.get("role_filter") or None
    log_user_id = int(request.args["log_user_id"]) if request.args.get("log_user_id") else None
    log_action_filter = request.args.get("log_action") or None
    log_entity_filter = request.args.get("log_entity") or None
    log_status_filter = request.args.get("log_status") or None
    log_q = request.args.get("log_q") or None

    users = get_all_users(search_query=user_q, role_filter=role_filter)
    user_stats = get_users_stats()
    logs = get_audit_logs(
        limit=150,
        user_id=log_user_id,
        action=log_action_filter,
        entity_type=log_entity_filter,
        status=log_status_filter,
        search_query=log_q,
    )
    return render_template(
        "admin.html",
        users=users,
        user_stats=user_stats,
        logs=logs,
        user_q=user_q or "",
        role_filter=role_filter or "",
        log_user_id=log_user_id or "",
        log_action=log_action_filter or "",
        log_entity=log_entity_filter or "",
        log_status=log_status_filter or "",
        log_q=log_q or "",
    )


@app.route("/admin/users/<int:user_id>/block", methods=["POST"])
@role_required("admin")
def admin_toggle_block(user_id: int):
    try:
        block = request.form.get("block") == "1"
        set_user_blocked(user_id, block, session["user_id"])
        flash("Статус блокировки сотрудника изменён.", "success")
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
