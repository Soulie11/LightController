from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import LightSession, LightSwitch
from app.services.mqtt import MQTTGateway, MQTTUnavailableError


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class SwitchError(RuntimeError):
    """Base application error for switch operations."""


class SwitchNotFoundError(SwitchError):
    """Raised when a switch does not exist."""


class RegistrationRejectedError(SwitchError):
    """Raised when the simulator does not accept switch registration."""


@dataclass(slots=True)
class SwitchStatistics:
    switch_id: str
    total_on_seconds: int
    current_session_seconds: int
    completed_session_count: int
    is_currently_on: bool
    last_started_at: datetime | None


class SwitchService:
    def __init__(self, session: Session, mqtt_gateway: MQTTGateway) -> None:
        self.session = session
        self.mqtt_gateway = mqtt_gateway

    async def register_switch(self, name: str) -> LightSwitch:
        normalized_name = name.strip()
        if not normalized_name:
            raise ValueError("Nazwa włącznika nie może być pusta.")

        switch = LightSwitch(
            id=str(uuid4()),
            name=normalized_name,
            state="off",
            created_at=utc_now(),
            updated_at=utc_now(),
            turned_on_at=None,
        )

        accepted = await self.mqtt_gateway.request_registration(switch.id, switch.name)
        if not accepted:
            raise RegistrationRejectedError("Sterownik MQTT odrzucił rejestrację włącznika.")

        self.session.add(switch)
        self.session.commit()
        self.session.refresh(switch)
        return switch

    def list_switches(self) -> list[LightSwitch]:
        statement = select(LightSwitch).order_by(LightSwitch.created_at.asc())
        return list(self.session.scalars(statement))

    def get_switch(self, switch_id: str) -> LightSwitch:
        switch = self.session.get(LightSwitch, switch_id)
        if switch is None:
            raise SwitchNotFoundError(f"Nie znaleziono włącznika {switch_id}.")
        return switch

    def set_switch_state(self, switch_id: str, desired_state: str) -> LightSwitch:
        switch = self.get_switch(switch_id)
        if desired_state not in {"on", "off"}:
            raise ValueError("Dozwolone stany to 'on' albo 'off'.")

        now = utc_now()
        if switch.state == desired_state:
            switch.updated_at = now
            self.session.commit()
            self.session.refresh(switch)
            return switch

        self.mqtt_gateway.publish_state_change(switch.id, desired_state)

        if desired_state == "on":
            switch.state = "on"
            switch.turned_on_at = now
            switch.updated_at = now
        else:
            started_at = switch.turned_on_at or now
            self.session.add(
                LightSession(
                    switch_id=switch.id,
                    started_at=started_at,
                    ended_at=now,
                )
            )
            switch.state = "off"
            switch.turned_on_at = None
            switch.updated_at = now

        self.session.commit()
        self.session.refresh(switch)
        return switch

    def get_statistics(self, switch_id: str) -> SwitchStatistics:
        switch = self.get_switch(switch_id)
        return self._build_statistics(switch)

    def list_switches_with_statistics(self) -> list[tuple[LightSwitch, SwitchStatistics]]:
        switches = self.list_switches()
        return [(switch, self._build_statistics(switch)) for switch in switches]

    def _build_statistics(self, switch: LightSwitch) -> SwitchStatistics:
        sessions = list(
            self.session.scalars(
                select(LightSession).where(LightSession.switch_id == switch.id).order_by(LightSession.started_at.asc())
            )
        )
        completed_seconds = sum(
            max(0, int((session.ended_at - session.started_at).total_seconds())) for session in sessions
        )
        current_seconds = (
            max(0, int((utc_now() - switch.turned_on_at).total_seconds()))
            if switch.turned_on_at is not None
            else 0
        )
        return SwitchStatistics(
            switch_id=switch.id,
            total_on_seconds=completed_seconds + current_seconds,
            current_session_seconds=current_seconds,
            completed_session_count=len(sessions),
            is_currently_on=switch.state == "on",
            last_started_at=switch.turned_on_at,
        )

