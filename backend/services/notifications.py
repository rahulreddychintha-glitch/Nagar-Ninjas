from database.database import utc_now_iso


def create_notification(
    conn,
    user_id: int,
    notification_text: str,
    notification_type: str,
    actor_id: int | None = None,
    report_id: int | None = None,
) -> None:
    if actor_id is not None and actor_id == user_id and notification_type in {"like", "comment", "follow"}:
        return
    conn.execute(
        """
        INSERT INTO notifications (user_id, actor_id, report_id, notification_text, notification_type, is_read, created_at)
        VALUES (?, ?, ?, ?, ?, 0, ?)
        """,
        (user_id, actor_id, report_id, notification_text, notification_type, utc_now_iso()),
    )
