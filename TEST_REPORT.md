# Отчёт о тестировании (TEST_REPORT.md)

## Сводка результатов
- **Инструмент тестирования:** `pytest 8.2.2`
- **Всего автоматизированных тестов:** 15 (`tests/test_hotel_system.py`)
- **Статус выполнения:** 15 PASSED / 0 FAILED

## Перечень проверенных сценариев
| № | Тест | Проверяемый сценарий | Результат |
| :-: | :--- | :--- | :---: |
| 1 | `test_intervals_overlap_adjacent_dates` | Смежные даты выезда/заезда в один день не конфликтуют; пересечение блокируется | PASSED |
| 2 | `test_validate_dates_past_and_invalid` | Запрет бронирования задним числом и при выезде <= заезда | PASSED |
| 3 | `test_calculate_total_cost` | Корректный расчёт итоговой стоимости за количество ночей | PASSED |
| 4 | `test_create_booking_and_prevent_overbooking` | Создание брони и блокировка двойного бронирования (овербукинга) | PASSED |
| 5 | `test_booking_lifecycle_statuses` | Жизненный цикл статусов `booked -> checked_in -> completed` и запрет неверных переходов | PASSED |
| 6 | `test_auth_success_invalid_and_blocked` | Успешный вход, отказ при неверном пароле, отказ заблокированному пользователю | PASSED |
| 7 | `test_profile_update_and_password_change` | Редактирование профиля и смена пароля с проверкой старого пароля | PASSED |
| 8 | `test_protect_last_active_admin` | Защита последнего активного администратора от блокировки и смены роли | PASSED |
| 9 | `test_data_personalization_for_receptionist` | Персонализация броней для `receptionist` и запрет изменения чужой брони | PASSED |
| 10 | `test_notifications_creation_and_mark_read` | Автоматическое создание уведомлений при событиях и счётчик непрочитанных | PASSED |
| 11 | `test_archive_and_restore_room_success` | Успешное архивирование номера, скрытие из поиска, запрет брони и восстановление | PASSED |
| 12 | `test_archive_room_blocked_by_active_booking` | Запрет архивирования номера при наличии активных бронирований | PASSED |
| 13 | `test_double_archive_and_restore_active_room_errors` | Запрет повторного архивирования и восстановления уже активного номера | PASSED |
| 14 | `test_archive_preserves_booking_history_and_analytics` | Сохранение истории броней и финансовой аналитики после архивации номера | PASSED |
| 15 | `test_web_rbac_receptionist_cannot_archive_room` | Проверка серверного разграничения прав (HTTP 403 при попытке архивации от стойки) | PASSED |
