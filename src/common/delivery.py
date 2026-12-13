"""HTTP-клиент доставки карточек в Registry: TLS и служебный ключ."""
from __future__ import annotations

import asyncio
import ssl
from dataclasses import dataclass
from typing import Any

import httpx

from src.common.config import ConfigError
from src.common.contracts import Ack, CardEnvelope


class DeliveryError(Exception):
    """Сбой доставки: временный или постоянный."""

    def __init__(self, message: str, *, permanent: bool, status: int | None = None,
                 outcome: str = "temporary_error") -> None:
        super().__init__(message)
        self.permanent = permanent
        self.status = status
        self.outcome = outcome


@dataclass(frozen=True)
class SentAck:
    """Данные проверенного подтверждения, которыми Worker завершает доставку."""
    accepted_attempt: int
    payload_hash: str


async def registry_available(base_url: str | None, ca_file: str | None) -> bool:
    """Проверяет доступность реестра без отправки карточки."""
    if not base_url:
        return False
    try:
        async with asyncio.timeout(1):
            async with httpx.AsyncClient(verify=ssl.create_default_context(cafile=ca_file),
                                         follow_redirects=False) as client:
                response = await client.get(base_url.rstrip("/") + "/readyz")
                return response.status_code == 200 and response.json() == {"status": "ready"}
    except (TimeoutError, httpx.HTTPError, httpx.InvalidURL, OSError, ValueError):
        return False


class RegistryClient:
    """Выполняет HTTPS-запросы к реестру. Расписание повторов определяет Worker."""

    def __init__(self, base_url: str, service_key: bytes, *, ca_file: str | None = None,
                 timeout: float = 2.0, transport: httpx.AsyncBaseTransport | None = None) -> None:
        if not service_key:
            raise ValueError("service_key_required")
        try:
            header_key = service_key.decode("ascii")
        except UnicodeDecodeError:
            raise ConfigError(
                "служебный ключ Registry должен содержать только ASCII-символы") from None
        self._timeout = timeout
        self._runner = asyncio.Runner()
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/"), timeout=timeout,
            verify=ssl.create_default_context(cafile=ca_file), follow_redirects=False,
            headers={"X-Service-Key": header_key},
            transport=transport)

    def close(self) -> None:
        """Освобождает HTTP-клиент и ресурсы асинхронного цикла."""
        try:
            self._runner.run(self._client.aclose())
        finally:
            self._runner.close()

    def __enter__(self) -> RegistryClient:
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()

    async def _post(self, envelope: dict[str, Any]) -> httpx.Response:
        async with asyncio.timeout(self._timeout):
            return await self._client.post("/db/v1/cards", json=envelope)

    def send_card(self, envelope: dict[str, Any]) -> SentAck:
        """Отправляет конверт и различает временные и постоянные ошибки доставки.
        Успешный код HTTP требует дополнительной проверки содержимого подтверждения.
        """
        try:
            response = self._runner.run(self._post(envelope))
        except (TimeoutError, httpx.HTTPError) as exc:
            raise DeliveryError(f"transport: {exc.__class__.__name__}", permanent=False) from None
        if response.status_code in (200, 201):
            return self._verify(response, envelope)
        if response.status_code == 409:
            raise DeliveryError("конфликт карточки", permanent=True, status=409,
                                outcome="permanent_error")
        if response.status_code in (400, 401, 403, 404, 422):
            raise DeliveryError(f"отказ Registry {response.status_code}", permanent=True,
                                status=response.status_code, outcome="permanent_error")
        raise DeliveryError(f"временный отказ Registry {response.status_code}", permanent=False,
                            status=response.status_code)

    @staticmethod
    def _verify(response: httpx.Response, envelope: dict[str, Any]) -> SentAck:
        """Сверяет ответ с отправленным событием, хешем и допустимым номером попытки.
        При повторной доставке реестр может подтвердить более раннее принятие.
        """
        try:
            ack = Ack.model_validate(response.json())
        except Exception:  # noqa: BLE001 - любое расхождение контракта недопустимо
            raise DeliveryError("некорректный ack", permanent=True,
                                status=response.status_code, outcome="invalid_ack") from None
        card = envelope["card"]
        if str(ack.event_id) != str(card["event_id"]):
            raise DeliveryError("ack с чужим event_id", permanent=True,
                                status=response.status_code, outcome="invalid_ack")
        if ack.payload_hash != envelope["payload_hash"]:
            raise DeliveryError("ack с чужим payload_hash", permanent=True,
                                status=response.status_code, outcome="invalid_ack")
        if ack.attempt_no != envelope["attempt_no"] or ack.accepted_attempt > ack.attempt_no:
            raise DeliveryError("ack с некорректным номером попытки", permanent=True,
                                status=response.status_code, outcome="invalid_ack")
        return SentAck(accepted_attempt=ack.accepted_attempt, payload_hash=ack.payload_hash)


def envelope_for(card: dict[str, Any], attempt_no: int) -> dict[str, Any]:
    """Проверяет структуру конверта по общему контракту до передачи по сети."""
    from src.filter.domain.card import build_envelope

    envelope = build_envelope(card, attempt_no)
    return CardEnvelope.model_validate(envelope).model_dump(mode="json")
