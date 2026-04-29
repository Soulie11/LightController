from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class SwitchCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)


class SwitchRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    state: Literal["on", "off"]
    created_at: datetime
    updated_at: datetime
    turned_on_at: datetime | None


class SwitchStateChange(BaseModel):
    state: Literal["on", "off"]


class SwitchStatsRead(BaseModel):
    switch_id: UUID
    total_on_seconds: int
    current_session_seconds: int
    completed_session_count: int
    is_currently_on: bool
    last_started_at: datetime | None


class SwitchWithStatsRead(BaseModel):
    switch: SwitchRead
    stats: SwitchStatsRead


class HealthRead(BaseModel):
    mqtt_connected: bool
    mqtt_library_available: bool
    database_url: str

