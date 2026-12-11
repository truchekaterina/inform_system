"""Доставка событий ИБ из outbox в Registry (at-least-once + идемпотентный приём)."""
from __future__ import annotations

import signal
import time
from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid4

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from src.common.config import Settings
from src.common.db import Database
from src.common.delivery import DeliveryError, RegistryClient, envelope_for
from src.common.logging import configure, get_logger


LEASE_SECONDS = 30
MAX_CYCLE_ATTEMPTS = 2
RETRY_DELAY_SECONDS = 5

log = get_logger(__name__)


@dataclass(frozen=True)
class Job:
    event_id: UUID
    cycle_no: int
    cycle_attempts: int


class Worker:
    def __init__(self, db: Database, client: RegistryClient) -> None:
        self._db = db
        self._client = client

    def claim(self, limit: int = 10) -> list[Job]:
        token = uuid4()
        with self._db.transaction() as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    "WITH due AS ("
                    "  SELECT event_id FROM outbox "
                    "  WHERE state IN ('pending','sending') AND cycle_attempts < %s "
                    "    AND (next_attempt_at IS NULL OR next_attempt_at <= clock_timestamp()) "
                    "    AND (lease_until IS NULL OR lease_until < clock_timestamp()) "
                    "  ORDER BY next_attempt_at NULLS FIRST, event_id "
                    "  LIMIT %s FOR UPDATE SKIP LOCKED) "
                    "UPDATE outbox o SET state = 'sending', "
                    "  cycle_attempts = o.cycle_attempts + 1, "
                    "  attempt_count = o.attempt_count + 1, "
                    "  lease_until = clock_timestamp() + make_interval(secs => %s), "
                    "  lease_token = %s "
                    "FROM due WHERE o.event_id = due.event_id "
                    "RETURNING o.event_id, o.cycle_no, o.cycle_attempts",
                    (MAX_CYCLE_ATTEMPTS, limit, LEASE_SECONDS, token))
                rows = cur.fetchall()
        return [Job(event_id=row["event_id"], cycle_no=row["cycle_no"],
                    cycle_attempts=row["cycle_attempts"]) for row in rows]

    def process(self, job: Job) -> bool:
        card = self._load_card(job.event_id)
        if card is None:
            self._fail(job, "событие исчезло из БД", permanent=True)
            return False
        call_id = uuid4()
        self._start_attempt(call_id, job)
        try:
            envelope = envelope_for(card, job.cycle_attempts)
            ack = self._client.send_card(envelope)
        except DeliveryError as exc:
            self._finish_attempt(call_id, outcome=exc.outcome, status=exc.status)
            self._fail(job, str(exc), permanent=exc.permanent)
            log.warning("delivery_failed event_id=%s attempt=%s", job.event_id,
                        job.cycle_attempts)
            return False
        except Exception:  # noqa: BLE001 - не роняем цикл из-за одной карточки
            self._finish_attempt(call_id, outcome="temporary_error", status=None)
            self._fail(job, "непредвиденная ошибка доставки", permanent=False)
            log.exception("delivery_crashed event_id=%s", job.event_id)
            return False
        self._finish_attempt(call_id, outcome="ack_verified", status=200)
        self._delivered(job, ack.payload_hash)
        log.info("delivery_ok event_id=%s attempt=%s", job.event_id, job.cycle_attempts)
        return True

    def run_once(self, limit: int = 10) -> int:
        jobs = self.claim(limit)
        done = 0
        for job in jobs:
            if self.process(job):
                done += 1
        return len(jobs)

    def _load_card(self, event_id: UUID) -> dict[str, Any] | None:
        with self._db.transaction(readonly=True) as conn:
            row = conn.execute("SELECT card FROM security_events WHERE event_id = %s",
                               (event_id,)).fetchone()
        return row[0] if row else None


    def _start_attempt(self, call_id: UUID, job: Job) -> None:
        with self._db.transaction() as conn:
            conn.execute(
                "INSERT INTO delivery_attempts (call_id, event_id, attempt_no, cycle_no, "
                "started_at, outcome) VALUES (%s, %s, %s, %s, clock_timestamp(), 'started')",
                (call_id, job.event_id, job.cycle_attempts, job.cycle_no))

    def _finish_attempt(self, call_id: UUID, *, outcome: str, status: int | None) -> None:
        with self._db.transaction() as conn:
            conn.execute(
                "UPDATE delivery_attempts SET finished_at = clock_timestamp(), http_status = %s, "
                "outcome = %s WHERE call_id = %s", (status, outcome, call_id))

    def _delivered(self, job: Job, payload_hash: str) -> None:
        with self._db.transaction() as conn:
            conn.execute(
                "UPDATE outbox SET state = 'delivered', delivered_at = clock_timestamp(), "
                "lease_until = NULL, lease_token = NULL, last_error = NULL, next_attempt_at = NULL "
                "WHERE event_id = %s", (job.event_id,))
            self._audit(conn, "delivery.ack", job.event_id,
                        {"payload_hash": payload_hash, "attempt": job.cycle_attempts})

    def _fail(self, job: Job, message: str, *, permanent: bool) -> None:
        with self._db.transaction() as conn:
            if permanent or job.cycle_attempts >= MAX_CYCLE_ATTEMPTS:
                conn.execute(
                    "UPDATE outbox SET state = 'failed', last_error = %s, lease_until = NULL, "
                    "lease_token = NULL WHERE event_id = %s", (message[:500], job.event_id))
            else:
                conn.execute(
                    "UPDATE outbox SET state = 'pending', last_error = %s, lease_until = NULL, "
                    "lease_token = NULL, next_attempt_at = clock_timestamp() "
                    "+ make_interval(secs => %s) WHERE event_id = %s",
                    (message[:500], RETRY_DELAY_SECONDS, job.event_id))
            self._audit(conn, "delivery.fail", job.event_id,
                        {"error": message[:500], "attempt": job.cycle_attempts})

    def _audit(self, conn, action: str, event_id: UUID, details: dict[str, Any]) -> None:
        conn.execute(
            "INSERT INTO audit_events (audit_id, created_at, actor_id, actor_type, action, "
            "target_id, outcome, details) "
            "VALUES (%s, clock_timestamp(), NULL, 'worker', %s, %s, 'success', %s)",
            (uuid4(), action, str(event_id), Jsonb(details)))


def run_forever(settings: Settings) -> None:
    configure()
    key = settings.write_key()
    if key is None or not settings.registry_url:
        raise SystemExit("не заданы REGISTRY_URL и SERVICE_WRITE_KEY_FILE")
    db = Database(settings.require_worker_db(), name="worker")
    db.open()
    client = RegistryClient(settings.registry_url, key, ca_file=settings.ca_file)
    worker = Worker(db, client)
    stopping = {"flag": False}

    def stop(signum, frame):  # noqa: ARG001 - обработчик сигнала
        stopping["flag"] = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    log.info("worker_started")
    try:
        while not stopping["flag"]:
            processed = worker.run_once()
            if processed == 0:
                time.sleep(settings.worker_poll_seconds)
    finally:
        client.close()
        db.close()
        log.info("worker_stopped")


def main() -> None:
    run_forever(Settings.from_env())


if __name__ == "__main__":
    main()
