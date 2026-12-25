"""
Автоматизированные тесты системы бронирования гостиницы (tests/test_hotel_system.py).
Охватывает все этапы разработки: модели, валидацию дат, овербукинг, статусы,
поиск/фильтрацию/сортировку, аналитику, управление пользователями и ролями,
персонализацию данных, уведомления, архивирование и восстановление номеров.
"""

from datetime import date, timedelta
from decimal import Decimal
import pytest

from app import app
from seed import seed_database
from modules.auth import (
    authenticate_user, create_user, update_user_profile, change_user_password,
    set_user_blocked, update_user_role, get_all_users
)
from modules.rooms import (
    get_all_rooms, create_room, update_room, archive_room, restore_room
)
from modules.clients import create_client, get_all_clients
from modules.bookings import (
    intervals_overlap, validate_booking_dates, calculate_total_cost,
    search_available_rooms, create_booking, check_in_booking,
    complete_booking, cancel_booking, get_booking_history, get_revenue_summary
)
from modules.notifications import (
    get_user_notifications, get_unread_count, mark_all_notifications_read
)
from modules.audit import get_audit_logs


@pytest.fixture(autouse=True)
def setup_clean_db():
    seed_database(reset=True)
    yield


def _get_user_id(username: str) -> int:
    for u in get_all_users():
        if u["username"] == username:
            return u["id"]
    raise AssertionError(f"Пользователь {username} не найден")


def test_intervals_overlap_adjacent_dates():
    d1 = date.today() + timedelta(days=2)
    d2 = date.today() + timedelta(days=5)
    d3 = date.today() + timedelta(days=8)
    assert intervals_overlap(d1, d2, d2, d3) is False
    assert intervals_overlap(d1, d3, d2, d3) is True


def test_validate_dates_past_and_invalid():
    today = date.today()
    with pytest.raises(ValueError):
        validate_booking_dates(today - timedelta(days=1), today + timedelta(days=2))
    with pytest.raises(ValueError):
        validate_booking_dates(today + timedelta(days=3), today + timedelta(days=3))


def test_calculate_total_cost():
    today = date.today()
    cost = calculate_total_cost(today, today + timedelta(days=4), Decimal("3500.00"))
    assert cost == Decimal("14000.00")


def test_create_booking_and_prevent_overbooking():
    admin_id = _get_user_id("admin")
    room = create_room("501", "Люкс", 2, Decimal("9000.00"), actor_id=admin_id)
    client = create_client("Тестов Тест Тестович", "+79990000001", actor_id=admin_id)

    d_in = date.today() + timedelta(days=10)
    d_out = date.today() + timedelta(days=14)
    booking = create_booking(room["id"], client["id"], d_in, d_out, guests_count=2, actor_id=admin_id)
    assert booking["status"] == "booked"
    assert booking["total_cost"] == Decimal("36000.00")

    with pytest.raises(ValueError):
        create_booking(room["id"], client["id"], d_in + timedelta(days=1), d_out + timedelta(days=1), 1, admin_id)


def test_booking_lifecycle_statuses():
    recep_id = _get_user_id("reception1")
    room = create_room("502", "Стандарт", 2, Decimal("3000.00"), actor_id=recep_id)
    client = create_client("Гостев Пётр Иванович", "+79990000002", actor_id=recep_id)

    d_in = date.today() + timedelta(days=1)
    d_out = date.today() + timedelta(days=3)
    b = create_booking(room["id"], client["id"], d_in, d_out, 1, recep_id)

    assert complete_booking(b["id"], recep_id, "receptionist") is False
    assert check_in_booking(b["id"], recep_id, "receptionist") is True
    assert cancel_booking(b["id"], recep_id, "receptionist") is False
    assert complete_booking(b["id"], recep_id, "receptionist") is True


def test_auth_success_invalid_and_blocked():
    user = authenticate_user("admin", "admin123")
    assert user["role"] == "admin"

    with pytest.raises(ValueError):
        authenticate_user("admin", "wrong_pass")

    with pytest.raises(PermissionError):
        authenticate_user("blocked_user", "block123")


def test_profile_update_and_password_change():
    recep_id = _get_user_id("reception1")
    updated = update_user_profile(recep_id, "Волкова Анна Новая", "new_anna@hotel.ru")
    assert updated["full_name"] == "Волкова Анна Новая"

    with pytest.raises(ValueError):
        change_user_password(recep_id, "wrong_old", "newpass123")

    assert change_user_password(recep_id, "recep123", "newpass123") is True
    assert authenticate_user("reception1", "newpass123")["id"] == recep_id


def test_protect_last_active_admin():
    admin_id = _get_user_id("admin")
    with pytest.raises(ValueError):
        set_user_blocked(admin_id, True, admin_id)
    with pytest.raises(ValueError):
        update_user_role(admin_id, "manager", admin_id)


def test_data_personalization_for_receptionist():
    recep1_id = _get_user_id("reception1")
    recep2_id = _get_user_id("reception2")
    manager_id = _get_user_id("manager")

    r1_bookings = get_booking_history(viewer_user_id=recep1_id, viewer_role="receptionist")
    all_bookings = get_booking_history(viewer_user_id=manager_id, viewer_role="manager")

    assert len(r1_bookings) > 0
    assert len(all_bookings) > len(r1_bookings)
    assert all(b["created_by"] == recep1_id for b in r1_bookings)

    foreign = [b for b in all_bookings if b["created_by"] == recep2_id and b["status"] == "booked"][0]
    with pytest.raises(PermissionError):
        cancel_booking(foreign["id"], actor_id=recep1_id, actor_role="receptionist")


def test_notifications_creation_and_mark_read():
    recep_id = _get_user_id("reception1")
    manager_id = _get_user_id("manager")

    mark_all_notifications_read(manager_id)
    assert get_unread_count(manager_id) == 0

    room = create_room("503", "Комфорт", 2, Decimal("5000.00"), actor_id=manager_id)
    client = create_client("Уведомленцев Илья", "+79990000003", actor_id=recep_id)
    create_booking(room["id"], client["id"], date.today() + timedelta(days=5), date.today() + timedelta(days=7), 1, recep_id)

    assert get_unread_count(manager_id) >= 1
    notifs = get_user_notifications(manager_id, unread_only=True)
    assert any(n["event_type"] == "BOOKING_CREATED" for n in notifs)


def test_archive_and_restore_room_success():
    manager_id = _get_user_id("manager")
    room = create_room("504", "Люкс", 2, Decimal("8800.00"), actor_id=manager_id)

    archived = archive_room(room["id"], actor_id=manager_id)
    assert archived["is_active"] is False
    assert archived["archived_at"] is not None

    active_rooms = get_all_rooms(archive_state="active")
    assert all(r["id"] != room["id"] for r in active_rooms)

    archived_rooms = get_all_rooms(archive_state="archived")
    assert any(r["id"] == room["id"] for r in archived_rooms)

    client = get_all_clients()[0]
    with pytest.raises(ValueError):
        create_booking(room["id"], client["id"], date.today() + timedelta(days=2), date.today() + timedelta(days=4), 1, manager_id)

    restored = restore_room(room["id"], actor_id=manager_id)
    assert restored["is_active"] is True
    assert restored["archived_at"] is None


def test_archive_room_blocked_by_active_booking():
    manager_id = _get_user_id("manager")
    room = create_room("505", "Комфорт", 2, Decimal("5200.00"), actor_id=manager_id)
    client = get_all_clients()[0]
    create_booking(room["id"], client["id"], date.today() + timedelta(days=3), date.today() + timedelta(days=5), 1, manager_id)

    with pytest.raises(ValueError):
        archive_room(room["id"], actor_id=manager_id)


def test_double_archive_and_restore_active_room_errors():
    manager_id = _get_user_id("manager")
    room = create_room("506", "Стандарт", 2, Decimal("3300.00"), actor_id=manager_id)

    with pytest.raises(ValueError):
        restore_room(room["id"], actor_id=manager_id)

    archive_room(room["id"], actor_id=manager_id)
    with pytest.raises(ValueError):
        archive_room(room["id"], actor_id=manager_id)


def test_archive_preserves_booking_history_and_analytics():
    manager_id = _get_user_id("manager")
    today = date.today()
    summary_before = get_revenue_summary(today - timedelta(days=30), today + timedelta(days=30))

    room_101 = [r for r in get_all_rooms(archive_state="active") if r["room_number"] == "101"][0]
    for b in get_booking_history(room_id=room_101["id"]):
        if b["status"] == "booked":
            cancel_booking(b["id"], manager_id, "manager")
        elif b["status"] == "checked_in":
            complete_booking(b["id"], manager_id, "manager")

    archive_room(room_101["id"], actor_id=manager_id)

    summary_after = get_revenue_summary(today - timedelta(days=30), today + timedelta(days=30))
    assert summary_after["total_revenue"] == summary_before["total_revenue"]
    assert len(get_booking_history(room_id=room_101["id"])) >= 1


def test_web_rbac_receptionist_cannot_archive_room():
    client = app.test_client()
    client.post("/login", data={"username": "reception1", "password": "recep123"})
    room = get_all_rooms(archive_state="active")[0]
    resp = client.post(f"/rooms/{room['id']}/archive")
    assert resp.status_code == 403
