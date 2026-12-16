"""Доставка очереди: успех, повтор, постоянная ошибка, аудит."""
from __future__ import annotations

from uuid import uuid4

from src.common.delivery import DeliveryError, SentAck
from src.filter.worker import Worker

from tests.integration.test_chat_repository import (
    DANGER_QUESTION,
    DANGER_TEXT,
    account,
    add_document,
    service,
)


class FakeClient:
    def __init__(self, errors: list[DeliveryError] | None = None) -> None:
        self.calls = []
        self.errors = list(errors or [])

    def send_card(self, envelope):
        self.calls.append(envelope)
        if self.errors:
            raise self.errors.pop(0)
        return SentAck(accepted_attempt=envelope["attempt_no"],
                       payload_hash=envelope["payload_hash"])


def _refusal(filter_db, owner):
    add_document(owner, body=DANGER_TEXT)
    answer = service(filter_db).ask(account(filter_db), uuid4(), DANGER_QUESTION)
    assert answer.refused is True
    with filter_db.transaction(readonly=True) as conn:
        reason = conn.execute("SELECT reason_code FROM security_events").fetchone()[0]
    assert reason == "danger_phrase"


def test_successful_delivery_marks_outbox(filter_db, owner, worker_conninfo):
    """Подтверждение реестра должно завершить задачу и оставить историю вызова."""
    from src.common.db import Database

    _refusal(filter_db, owner)
    db = Database(worker_conninfo, name="worker-test")
    db.open()
    client = FakeClient()
    try:
        assert Worker(db, client).run_once() == 1
    finally:
        db.close()
    with filter_db.transaction(readonly=True) as conn:
        state, attempts, delivered = conn.execute(
            "SELECT state, attempt_count, delivered_at FROM outbox").fetchone()
        outcomes = conn.execute("SELECT outcome FROM delivery_attempts").fetchall()
        audits = conn.execute("SELECT count(*) FROM audit_events "
                              "WHERE action = 'delivery.ack'").fetchone()[0]
    assert state == "delivered"
    assert attempts == 1
    assert delivered is not None
    assert [row[0] for row in outcomes] == ["ack_verified"]
    assert audits == 1
    assert client.calls[0]["attempt_no"] == 1


def test_temporary_error_retries_then_fails(filter_db, owner, worker_conninfo):
    """Повторяем временный сбой до исчерпания попыток цикла и проверяем состояние failed."""
    from src.common.db import Database

    _refusal(filter_db, owner)
    db = Database(worker_conninfo, name="worker-test")
    db.open()
    client = FakeClient([DeliveryError("network", permanent=False),
                         DeliveryError("network", permanent=False)])
    worker = Worker(db, client)
    try:
        worker.run_once()
        with filter_db.transaction(readonly=True) as conn:
            state, attempts = conn.execute("SELECT state, cycle_attempts FROM outbox").fetchone()
        assert state == "pending" and attempts == 1
        owner.execute("UPDATE outbox SET next_attempt_at = NULL")
        worker.run_once()
    finally:
        db.close()
    with filter_db.transaction(readonly=True) as conn:
        state, attempts, error = conn.execute(
            "SELECT state, cycle_attempts, last_error FROM outbox").fetchone()
        outcomes = [row[0] for row in conn.execute(
            "SELECT outcome FROM delivery_attempts ORDER BY attempt_no").fetchall()]
    assert state == "failed"
    assert attempts == 2
    assert error and "network" in error
    assert outcomes == ["temporary_error", "temporary_error"]


def test_permanent_error_fails_immediately(filter_db, owner, worker_conninfo):
    """Постоянная ошибка должна остановить цикл уже при первой попытке."""
    from src.common.db import Database

    _refusal(filter_db, owner)
    db = Database(worker_conninfo, name="worker-test")
    db.open()
    client = FakeClient([DeliveryError("conflict", permanent=True, status=409,
                                       outcome="permanent_error")])
    try:
        assert Worker(db, client).run_once() == 1
    finally:
        db.close()
    with filter_db.transaction(readonly=True) as conn:
        state, attempts, error = conn.execute(
            "SELECT state, cycle_attempts, last_error FROM outbox").fetchone()
        outcome = conn.execute("SELECT outcome FROM delivery_attempts").fetchone()[0]
    assert state == "failed"
    assert attempts == 1
    assert "conflict" in error
    assert outcome == "permanent_error"


def test_envelope_contains_card_from_db(filter_db, owner, worker_conninfo):
    from src.common.canonical import payload_hash
    from src.common.db import Database

    _refusal(filter_db, owner)
    db = Database(worker_conninfo, name="worker-test")
    db.open()
    client = FakeClient()
    try:
        Worker(db, client).run_once()
    finally:
        db.close()
    envelope = client.calls[0]
    assert envelope["schema_version"] == 2
    assert envelope["card"]["reason_code"] == "danger_phrase"
    assert envelope["payload_hash"] == payload_hash(envelope["card"])


def test_stale_lease_cannot_overwrite_state(filter_db, owner, worker_conninfo):
    """Чужой lease (fencing): старый Worker не меняет состояние задачи."""
    from src.common.db import Database

    _refusal(filter_db, owner)
    db = Database(worker_conninfo, name="worker-test")
    db.open()
    worker = Worker(db, FakeClient())
    try:
        job = worker.claim_next()
        assert job is not None
        owner.execute("UPDATE outbox SET lease_token = %s", (uuid4(),))
        result = worker.send(job)
        assert worker.finish_attempt(job, result) is False
    finally:
        db.close()
    with filter_db.transaction(readonly=True) as conn:
        state, delivered = conn.execute("SELECT state, delivered_at FROM outbox").fetchone()
        stale = conn.execute("SELECT count(*) FROM audit_events "
                             "WHERE action = 'delivery.stale_lease'").fetchone()[0]
    assert state == "sending"
    assert delivered is None
    assert stale == 1


def test_expired_lease_is_recovered(filter_db, owner, worker_conninfo):
    """Имитируем потерю обработчика и проверяем восстановление просроченного захвата."""
    from src.common.db import Database

    _refusal(filter_db, owner)
    db = Database(worker_conninfo, name="worker-test")
    db.open()
    client = FakeClient()
    worker = Worker(db, client)
    try:
        job = worker.claim_next()
        assert job is not None
        owner.execute(
            "INSERT INTO delivery_attempts (call_id, event_id, attempt_no, cycle_no, "
            "started_at, outcome) VALUES (%s, %s, 99, 1, clock_timestamp(), 'started')",
            (uuid4(), job.event_id))
        owner.execute("UPDATE outbox SET lease_until = clock_timestamp() - interval '1 second'")
        assert worker.recover_expired() == 1
        with filter_db.transaction(readonly=True) as conn:
            state, cycle_attempts = conn.execute(
                "SELECT state, cycle_attempts FROM outbox").fetchone()
            outcome = conn.execute(
                "SELECT outcome FROM delivery_attempts WHERE attempt_no = 99").fetchone()[0]
        assert state == "pending"
        assert cycle_attempts == 1
        assert outcome == "interrupted"
        assert worker.run_once() == 1
    finally:
        db.close()
    with filter_db.transaction(readonly=True) as conn:
        state, attempt_no = conn.execute(
            "SELECT o.state, d.attempt_no FROM outbox o "
            "JOIN delivery_attempts d ON d.event_id = o.event_id "
            "WHERE d.attempt_no <> 99 ORDER BY d.attempt_no DESC LIMIT 1").fetchone()
    assert state == "delivered"
    assert attempt_no == 2


def test_crashed_job_is_claimable_again(filter_db, owner, worker_conninfo):
    from src.common.db import Database

    _refusal(filter_db, owner)
    db = Database(worker_conninfo, name="worker-test")
    db.open()
    worker = Worker(db, FakeClient())
    try:
        assert worker.claim_next() is not None
        owner.execute("UPDATE outbox SET lease_until = clock_timestamp() - interval '1 second'")
        assert worker.claim_next() is not None  # вторая попытка цикла
        owner.execute("UPDATE outbox SET lease_until = clock_timestamp() - interval '1 second'")
        assert worker.recover_expired() == 1
        assert worker.claim_next() is None  # обе попытки цикла исчерпаны
    finally:
        db.close()


def test_run_once_processes_single_job(filter_db, owner, worker_conninfo):
    """За одну итерацию захватывается одна задача: lease не истекает до сетевого вызова."""
    from src.common.db import Database

    _refusal(filter_db, owner)
    _refusal(filter_db, owner)
    db = Database(worker_conninfo, name="worker-test")
    db.open()
    try:
        assert Worker(db, FakeClient()).run_once() == 1
    finally:
        db.close()
    with filter_db.transaction(readonly=True) as conn:
        states = [row[0] for row in conn.execute(
            "SELECT state FROM outbox ORDER BY state").fetchall()]
    assert states == ["delivered", "pending"]


def test_late_completion_cannot_rewrite_interrupted_attempt(filter_db, owner, worker_conninfo):
    """Поздний ответ Worker не меняет историю попытки, закрытой как interrupted."""
    from src.common.db import Database

    _refusal(filter_db, owner)
    db = Database(worker_conninfo, name="worker-test")
    db.open()
    worker = Worker(db, FakeClient())
    try:
        job = worker.claim_next()
        assert job is not None
        call_id = uuid4()
        worker._start_attempt(call_id, job)
        owner.execute("UPDATE outbox SET lease_until = clock_timestamp() - interval '1 second'")
        assert worker.recover_expired() == 1
        with filter_db.transaction(readonly=True) as conn:
            interrupted_at = conn.execute(
                "SELECT finished_at FROM delivery_attempts WHERE call_id = %s",
                (call_id,)).fetchone()[0]
        assert worker._finish_attempt(call_id, outcome="ack_verified", status=200) is False
    finally:
        db.close()
    with filter_db.transaction(readonly=True) as conn:
        outcome, finished_at = conn.execute(
            "SELECT outcome, finished_at FROM delivery_attempts WHERE call_id = %s",
            (call_id,)).fetchone()
    assert outcome == "interrupted"
    assert finished_at == interrupted_at



def test_retry_keeps_attempt_numbers(filter_db, owner, worker_conninfo, operator_conninfo, monkeypatch):
    """Новый цикл после ручного повтора не должен перезаписать номера старых вызовов."""
    from argparse import Namespace

    from src.common.db import Database
    from src.filter import cli

    _refusal(filter_db, owner)
    db = Database(worker_conninfo, name="worker-test")
    client = FakeClient([DeliveryError("network", permanent=False)] * 3)
    worker = Worker(db, client, retry_delay_seconds=0)
    db.open()
    try:
        worker.run_once()
        worker.run_once()
        operator = Database(operator_conninfo, name="operator-test")
        operator.open()
        monkeypatch.setattr(cli, "_db", lambda: operator)
        event_id = owner.execute("SELECT event_id FROM outbox").fetchone()[0]
        assert cli.cmd_outbox(Namespace(action="retry", event_id=str(event_id))) == 0
        assert owner.execute("SELECT 1 FROM audit_events WHERE action='delivery.retry'").fetchone()
        worker.run_once()
        worker.run_once()
    finally:
        db.close()
    assert [call["attempt_no"] for call in client.calls] == [1, 2, 3, 4]
    assert len({call["payload_hash"] for call in client.calls}) == 1


def test_filter_to_registry(filter_db, owner, worker_conninfo, registry_conninfo,
                            registry_owner, tmp_path):
    """Прослеживаем доставку от зарегистрированного события до записи в тестовом реестре."""
    from fastapi.testclient import TestClient
    from src.common.db import Database
    from src.common.delivery import RegistryClient
    from src.filter.repositories.delivery import DeliveryRepository
    from src.filter.worker import heartbeat
    from src.registry.app import create_app

    from tests.system.test_registry import BASE, WRITE, make_settings

    _refusal(filter_db, owner)
    event = owner.execute("SELECT event_id FROM security_events").fetchone()[0]
    db = Database(worker_conninfo, name="worker-test")
    db.open()
    try:
        heartbeat(db)
        health = DeliveryRepository(filter_db).delivery_health()
        assert health["heartbeat_age"] < 45 and health["pending_age"] is not None
        with TestClient(create_app(make_settings(tmp_path, registry_conninfo)), base_url=BASE) as api:
            class LocalClient:
                def send_card(self, envelope):
                    first = api.post("/db/v1/cards", json=envelope, headers=WRITE)
                    assert first.status_code == 201
                    assert api.post("/db/v1/cards", json=envelope, headers=WRITE).status_code == 200
                    return RegistryClient._verify(first, envelope)

            assert Worker(db, LocalClient()).run_once() == 1
        assert registry_owner.execute("SELECT count(*) FROM cards WHERE event_id=%s",
                                      (event,)).fetchone() == (1,)
        assert owner.execute("SELECT state FROM outbox").fetchone() == ("delivered",)
        owner.execute("UPDATE worker_heartbeat SET last_seen=now()-interval '46 seconds'")
        assert DeliveryRepository(filter_db).delivery_health()["heartbeat_age"] > 45
    finally:
        db.close()


def test_two_workers_claim_one_delivery(filter_db, owner, worker_conninfo):
    from concurrent.futures import ThreadPoolExecutor

    from src.common.db import Database

    _refusal(filter_db, owner)
    db = Database(worker_conninfo, name="worker-test")
    db.open()
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: Worker(db, FakeClient()).run_once(), range(2)))
        assert sorted(results) == [0, 1]
        assert owner.execute("SELECT count(*) FROM delivery_attempts").fetchone()[0] == 1
    finally:
        db.close()
