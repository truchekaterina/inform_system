"""Отдельный процесс доставки из filter_db в Registry.
Берёт уже зарегистрированные события из outbox. Потеря подтверждения может
привести к повторной отправке, поэтому реестр сверяет идентификатор и хеш.
"""
from __future__ import annotations

import signal
import time
from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid4

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from src.common.config import Settings
from src.common.contracts import MAX_CYCLE_ATTEMPTS
from src.common.db import Database
from src.common.delivery import DeliveryError, RegistryClient, SentAck, envelope_for
from src.common.logging import configure, get_logger

LEASE_SECONDS = 15
RETRY_DELAY_SECONDS = 1

log = get_logger(__name__)


@dataclass(frozen=True)
class Job:
    """Право на одну попытку с номером цикла и временным токеном владения задачей."""
    event_id: UUID
    cycle_no: int
    cycle_attempts: int
    attempt_count: int
    lease_token: UUID


@dataclass(frozen=True)
class SendResult:
    """Итог обращения к Registry: либо подтверждение, либо ошибка доставки."""

    ack: SentAck | None = None
    error: DeliveryError | None = None


class Worker:
    """Управляет попытками доставки. Причина отказа и содержимое события уже определены Filter."""
    def __init__(self, db: Database, client: RegistryClient, *,
                 lease_seconds: float = LEASE_SECONDS,
                 retry_delay_seconds: float = RETRY_DELAY_SECONDS,
                 max_cycle_attempts: int = MAX_CYCLE_ATTEMPTS) -> None:
        self._db = db
        self._client = client
        self._lease_seconds = lease_seconds
        self._retry_delay = retry_delay_seconds
        self._max_cycle = max_cycle_attempts

    def claim_next(self) -> Job | None:
        """Захватывает ровно одну задачу под lease.

        Больше одной задачи на цикл захватывать нельзя: пока Worker обрабатывает
        первую, lease остальных успевает истечь (ТЗ §11: lease 15 с).
        """
        # Блокировка строки действует только до фиксации захвата. Дальше право
        # завершить попытку подтверждает токен, пока задачу не перехватил другой процесс.
        token = uuid4()
        with self._db.transaction() as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    # SKIP LOCKED позволяет другому обработчику выбрать свободную строку.
                    # Общий номер попытки растёт даже после запуска нового цикла оператором.
                    "WITH due AS ("
                    "  SELECT event_id FROM outbox "
                    "  WHERE state IN ('pending','sending') AND cycle_attempts < %s "
                    "    AND (next_attempt_at IS NULL OR next_attempt_at <= clock_timestamp()) "
                    "    AND (lease_until IS NULL OR lease_until < clock_timestamp()) "
                    "  ORDER BY next_attempt_at NULLS FIRST, event_id "
                    "  LIMIT 1 FOR UPDATE SKIP LOCKED) "
                    "UPDATE outbox o SET state = 'sending', "
                    "  cycle_attempts = o.cycle_attempts + 1, "
                    "  attempt_count = o.attempt_count + 1, "
                    "  lease_until = clock_timestamp() + make_interval(secs => %s), "
                    "  lease_token = %s "
                    "FROM due WHERE o.event_id = due.event_id "
                    "  RETURNING o.event_id, o.cycle_no, o.cycle_attempts, o.attempt_count, "
                    "  o.lease_token",
                    (self._max_cycle, self._lease_seconds, token))
                row = cur.fetchone()
        if row is None:
            return None
        return Job(event_id=row["event_id"], cycle_no=row["cycle_no"],
                   cycle_attempts=row["cycle_attempts"], attempt_count=row["attempt_count"],
                   lease_token=row["lease_token"])

    def process_one(self) -> bool:
        """Один шаг: захват задачи, отправка и фиксация результата."""
        task = self.claim_next()
        if task is None:
            return False
        self.finish_attempt(task, self.send(task))
        return True

    def send(self, job: Job) -> SendResult:
        """Отправляет карточку в Registry; транзакция PostgreSQL при этом не удерживается."""
        card = self._load_card(job.event_id)
        if card is None:
            return SendResult(error=DeliveryError("событие исчезло из БД", permanent=True,
                                                 outcome="permanent_error"))
        call_id = uuid4()
        # Сначала сохраняем начатый вызов, затем отправляем карточку вне транзакции.
        # При потере ответа следующий вызов сохранит event_id и получит новый номер.
        self._start_attempt(call_id, job)
        try:
            envelope = envelope_for(card, job.attempt_count)
            ack = self._client.send_card(envelope)
        except DeliveryError as exc:
            self._finish_attempt(call_id, outcome=exc.outcome, status=exc.status)
            log.warning("delivery_failed event_id=%s attempt=%s", job.event_id,
                        job.attempt_count)
            return SendResult(error=exc)
        except Exception:  # noqa: BLE001 - не роняем цикл из-за одной карточки
            self._finish_attempt(call_id, outcome="temporary_error", status=None)
            log.exception("delivery_crashed event_id=%s", job.event_id)
            return SendResult(error=DeliveryError("непредвиденная ошибка доставки",
                                                 permanent=False))
        self._finish_attempt(call_id, outcome="ack_verified", status=200)
        return SendResult(ack=ack)

    def finish_attempt(self, job: Job, result: SendResult) -> bool:
        """Фиксирует результат попытки: доставлено, повтор или окончательная ошибка."""
        if result.ack is None:
            error = result.error or DeliveryError("неизвестная ошибка доставки",
                                                 permanent=False)
            self._fail(job, str(error), permanent=error.permanent)
            return False
        log.info("delivery_ok event_id=%s attempt=%s", job.event_id, job.attempt_count)
        return self._delivered(job, result.ack.payload_hash)

    def run_once(self) -> int:
        """Один цикл: восстановление просроченных lease и обработка одной задачи."""
        self.recover_expired()
        return 1 if self.process_one() else 0

    def recover_expired(self) -> int:
        """Возвращает просроченные задачи в очередь или завершает исчерпанный цикл.
        Открытые вызовы отмечает как прерванные. Поздний ответ не должен
        перезаписать результат новой попытки.
        """
        with self._db.transaction() as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    "WITH expired AS ("
                    "  SELECT event_id FROM outbox "
                    "  WHERE state = 'sending' AND lease_until < clock_timestamp() "
                    "  FOR UPDATE SKIP LOCKED) "
                    "UPDATE outbox o SET "
                    "  state = CASE WHEN o.cycle_attempts < %s THEN 'pending' ELSE 'failed' END, "
                    "  lease_until = NULL, lease_token = NULL, "
                    "  next_attempt_at = CASE WHEN o.cycle_attempts < %s "
                    "    THEN clock_timestamp() ELSE NULL END, "
                    "  last_error = COALESCE(o.last_error, 'lease expired') "
                    "FROM expired WHERE o.event_id = expired.event_id "
                    "RETURNING o.event_id, o.state", (self._max_cycle, self._max_cycle))
                rows = cur.fetchall()
                ids = [row["event_id"] for row in rows]
                if ids:
                    cur.execute(
                        "UPDATE delivery_attempts SET finished_at = clock_timestamp(), "
                        "outcome = 'interrupted' "
                        "WHERE event_id = ANY(%s) AND outcome = 'started'", (ids,))
            for row in rows:
                self._audit(conn, "delivery.lease_expired", row["event_id"],
                            {"state": row["state"]})
        if rows:
            log.warning("leases_recovered count=%s", len(rows))
        return len(rows)

    def _load_card(self, event_id: UUID) -> dict[str, Any] | None:
        """Читает исходную карточку по событию, не собирая её повторно по новой политике."""
        with self._db.transaction(readonly=True) as conn:
            row = conn.execute("SELECT card FROM security_events WHERE event_id = %s",
                               (event_id,)).fetchone()
        return row[0] if row else None


    def _start_attempt(self, call_id: UUID, job: Job) -> None:
        """Регистрирует вызов до отправки, чтобы после сбоя остался след незавершённой попытки."""
        with self._db.transaction() as conn:
            conn.execute(
                "INSERT INTO delivery_attempts (call_id, event_id, attempt_no, cycle_no, "
                "started_at, outcome) VALUES (%s, %s, %s, %s, clock_timestamp(), 'started')",
                (call_id, job.event_id, job.attempt_count, job.cycle_no))

    def _finish_attempt(self, call_id: UUID, *, outcome: str, status: int | None) -> bool:
        """Закрывает только активную попытку: прерванную историю аудита не перезаписываем."""
        with self._db.transaction() as conn:
            row = conn.execute(
                "UPDATE delivery_attempts SET finished_at = clock_timestamp(), http_status = %s, "
                "outcome = %s WHERE call_id = %s AND outcome = 'started' "
                "RETURNING call_id", (status, outcome, call_id)).fetchone()
        if row is None:
            # Попытку уже закрыл recover_expired (interrupted): поздний ответ не меняет историю.
            log.warning("late_attempt_ignored call_id=%s outcome=%s", call_id, outcome)
            return False
        return True

    def _delivered(self, job: Job, payload_hash: str) -> bool:
        """Закрывает задачу после проверки подтверждения и только для своего токена захвата."""
        with self._db.transaction() as conn:
            row = conn.execute(
                "UPDATE outbox SET state = 'delivered', delivered_at = clock_timestamp(), "
                "lease_until = NULL, lease_token = NULL, last_error = NULL, next_attempt_at = NULL "
                "WHERE event_id = %s AND lease_token = %s RETURNING event_id",
                (job.event_id, job.lease_token)).fetchone()
            if row is None:
                # Fencing: lease уже перехвачен другим Worker, состояние не меняем.
                self._audit(conn, "delivery.stale_lease", job.event_id,
                            {"attempt": job.attempt_count, "stage": "ack"})
                log.warning("stale_lease event_id=%s", job.event_id)
                return False
            self._audit(conn, "delivery.ack", job.event_id,
                        {"payload_hash": payload_hash, "attempt": job.attempt_count})
        return True

    def _fail(self, job: Job, message: str, *, permanent: bool) -> None:
        """При временной ошибке откладывает доставку. Постоянная ошибка или исчерпание
        лимита переводят задачу в failed до вмешательства оператора.
        """
        exhausted = permanent or job.cycle_attempts >= self._max_cycle
        with self._db.transaction() as conn:
            if exhausted:
                row = conn.execute(
                    "UPDATE outbox SET state = 'failed', last_error = %s, lease_until = NULL, "
                    "lease_token = NULL WHERE event_id = %s AND lease_token = %s "
                    "RETURNING event_id", (message[:500], job.event_id,
                                           job.lease_token)).fetchone()
            else:
                row = conn.execute(
                    "UPDATE outbox SET state = 'pending', last_error = %s, lease_until = NULL, "
                    "lease_token = NULL, next_attempt_at = clock_timestamp() "
                    "+ make_interval(secs => %s) WHERE event_id = %s AND lease_token = %s "
                    "RETURNING event_id", (message[:500], self._retry_delay, job.event_id,
                                           job.lease_token)).fetchone()
            if row is None:
                self._audit(conn, "delivery.stale_lease", job.event_id,
                            {"attempt": job.attempt_count, "stage": "fail"})
                log.warning("stale_lease event_id=%s", job.event_id)
                return
            self._audit(conn, "delivery.fail", job.event_id,
                        {"error": message[:500], "attempt": job.attempt_count})

    def _audit(self, conn, action: str, event_id: UUID, details: dict[str, Any]) -> None:
        """Фиксирует результат работы очереди в транзакции изменения её состояния."""
        conn.execute(
            "INSERT INTO audit_events (audit_id, created_at, actor_id, actor_type, action, "
            "target_id, outcome, details) "
            "VALUES (%s, clock_timestamp(), NULL, 'worker', %s, %s, 'success', %s)",
            (uuid4(), action, str(event_id), Jsonb(details)))


def heartbeat(db: Database) -> None:
    """Обновляет признак работы цикла даже при пустой очереди."""
    with db.transaction() as conn:
        conn.execute("UPDATE worker_heartbeat SET last_seen=clock_timestamp()")


def run_forever(settings: Settings) -> None:
    """Открывает соединения Worker, обслуживает очередь и завершает цикл по сигналу."""
    configure()
    key = settings.write_key()
    if key is None or not settings.registry_url:
        raise SystemExit("не заданы REGISTRY_URL и SERVICE_WRITE_KEY_FILE")
    db = Database(settings.require_worker_db(), name="worker")
    db.open()
    client = RegistryClient(settings.registry_url, key, ca_file=settings.ca_file)
    worker = Worker(db, client, lease_seconds=settings.worker_lease_seconds,
                    retry_delay_seconds=settings.worker_retry_delay_seconds,
                    max_cycle_attempts=settings.worker_max_cycle_attempts)
    worker.recover_expired()
    stopping = {"flag": False}

    def stop(signum, frame):  # noqa: ARG001 - обработчик сигнала
        stopping["flag"] = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    log.info("worker_started")
    next_signal = 0.0
    try:
        while not stopping["flag"]:
            processed = worker.run_once()
            if time.monotonic() >= next_signal:
                heartbeat(db)
                next_signal = time.monotonic() + 10
            if processed == 0:
                time.sleep(settings.worker_poll_seconds)
    finally:
        client.close()
        db.close()
        log.info("worker_stopped")


def main() -> None:
    """Запускает обработчик с настройками и правами отдельной роли Worker."""
    run_forever(Settings.from_env())


if __name__ == "__main__":
    main()
