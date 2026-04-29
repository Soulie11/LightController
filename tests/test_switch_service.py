from __future__ import annotations

import asyncio
from datetime import timedelta

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.db import Base
from app.services.mqtt import MQTTUnavailableError
from app.services.switches import RegistrationRejectedError, SwitchService, utc_now


class FakeMQTTGateway:
    def __init__(self, accepted: bool = True, available: bool = True) -> None:
        self.accepted = accepted
        self.available = available
        self.registration_requests: list[tuple[str, str]] = []
        self.state_changes: list[tuple[str, str]] = []

    async def request_registration(self, switch_id: str, name: str) -> bool:
        if not self.available:
            raise MQTTUnavailableError("MQTT unavailable")
        self.registration_requests.append((switch_id, name))
        return self.accepted

    def publish_state_change(self, switch_id: str, state: str) -> None:
        if not self.available:
            raise MQTTUnavailableError("MQTT unavailable")
        self.state_changes.append((switch_id, state))


def make_session() -> Session:
    engine = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    return factory()


def test_switch_is_persisted_only_after_successful_registration() -> None:
    async def scenario() -> None:
        session = make_session()
        service = SwitchService(session=session, mqtt_gateway=FakeMQTTGateway(accepted=True))

        switch = await service.register_switch("Salon")
        reloaded = service.get_switch(switch.id)

        assert reloaded.name == "Salon"
        assert reloaded.state == "off"

    asyncio.run(scenario())


def test_registration_rejection_prevents_database_insert() -> None:
    async def scenario() -> None:
        session = make_session()
        service = SwitchService(session=session, mqtt_gateway=FakeMQTTGateway(accepted=False))

        try:
            await service.register_switch("Korytarz")
        except RegistrationRejectedError:
            pass
        else:
            raise AssertionError("Expected RegistrationRejectedError")

        assert service.list_switches() == []

    asyncio.run(scenario())


def test_switch_statistics_include_completed_and_current_session() -> None:
    async def scenario() -> None:
        session = make_session()
        mqtt_gateway = FakeMQTTGateway(accepted=True)
        service = SwitchService(session=session, mqtt_gateway=mqtt_gateway)

        switch = await service.register_switch("Biuro")
        service.set_switch_state(switch.id, "on")

        switch = service.get_switch(switch.id)
        switch.turned_on_at = utc_now() - timedelta(seconds=120)
        session.commit()

        stats_during_session = service.get_statistics(switch.id)
        assert stats_during_session.is_currently_on is True
        assert stats_during_session.current_session_seconds >= 120

        service.set_switch_state(switch.id, "off")
        stats_after_shutdown = service.get_statistics(switch.id)

        assert mqtt_gateway.state_changes == [(switch.id, "on"), (switch.id, "off")]
        assert stats_after_shutdown.is_currently_on is False
        assert stats_after_shutdown.completed_session_count == 1
        assert stats_after_shutdown.total_on_seconds >= 120

    asyncio.run(scenario())

