"""Состояние доставки событий в реестр."""
from src.common.db import Database


class DeliveryRepository:
    def __init__(self, db: Database) -> None:
        self._db = db

    def delivery_health(self) -> dict:
        """Сопоставляет давность сигнала Worker, ожидание очереди и результаты попыток."""
        with self._db.transaction(readonly=True) as conn:
            age, pending, last_error = conn.execute(
                "SELECT extract(epoch FROM now()-last_seen)::int, "
                "(SELECT extract(epoch FROM now()-min(e.created_at))::int FROM outbox o "
                "JOIN security_events e USING(event_id) WHERE o.state='pending'), "
                "(SELECT max(finished_at) FROM delivery_attempts WHERE outcome NOT IN "
                "('started','ack_verified')) FROM worker_heartbeat").fetchone()
        return {"heartbeat_age": age, "pending_age": pending, "last_error": last_error}

    def outbox_counts(self) -> dict[str, int]:
        """Группирует задачи по состоянию."""
        with self._db.transaction(readonly=True) as conn:
            return dict(conn.execute(
                "SELECT state, count(*) FROM outbox GROUP BY state ORDER BY state").fetchall())
