from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request, status
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.db import get_session, init_db
from app.schemas import HealthRead, SwitchCreate, SwitchRead, SwitchStateChange, SwitchStatsRead, SwitchWithStatsRead
from app.services.mqtt import MQTTGateway, MQTTUnavailableError
from app.services.switches import RegistrationRejectedError, SwitchNotFoundError, SwitchService


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)
logger = logging.getLogger(__name__)

settings = get_settings()
templates = Jinja2Templates(directory=str(settings.templates_dir))


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    mqtt_gateway = MQTTGateway(settings)
    await mqtt_gateway.start()
    app.state.mqtt_gateway = mqtt_gateway
    try:
        yield
    finally:
        await mqtt_gateway.stop()


app = FastAPI(
    title=settings.app_name,
    version="1.0.0",
    description="Symulator sterowania oświetleniem z wykorzystaniem FastAPI i MQTT.",
    lifespan=lifespan,
)
app.mount("/static", StaticFiles(directory=str(settings.static_dir)), name="static")


def get_mqtt_gateway(request: Request) -> MQTTGateway:
    return request.app.state.mqtt_gateway


def get_switch_service(
    session: Session = Depends(get_session),
    mqtt_gateway: MQTTGateway = Depends(get_mqtt_gateway),
) -> SwitchService:
    return SwitchService(session=session, mqtt_gateway=mqtt_gateway)


def to_switch_read(switch) -> SwitchRead:
    return SwitchRead.model_validate(switch)


def to_stats_read(stats) -> SwitchStatsRead:
    return SwitchStatsRead(
        switch_id=stats.switch_id,
        total_on_seconds=stats.total_on_seconds,
        current_session_seconds=stats.current_session_seconds,
        completed_session_count=stats.completed_session_count,
        is_currently_on=stats.is_currently_on,
        last_started_at=stats.last_started_at,
    )


def handle_switch_error(exc: Exception) -> HTTPException:
    if isinstance(exc, SwitchNotFoundError):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, RegistrationRejectedError):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    if isinstance(exc, MQTTUnavailableError):
        return HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc))
    if isinstance(exc, asyncio.TimeoutError):
        return HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail="Nie otrzymano potwierdzenia rejestracji po MQTT w wymaganym czasie.",
        )
    if isinstance(exc, ValueError):
        return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))
    return HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Nieznany błąd aplikacji.")


@app.get("/", response_class=HTMLResponse)
async def dashboard(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(
        "index.html",
        {
            "request": request,
            "app_name": settings.app_name,
            "mqtt_host": settings.mqtt_host,
            "mqtt_port": settings.mqtt_port,
        },
    )


@app.get("/health", response_model=HealthRead)
async def health(request: Request) -> HealthRead:
    mqtt_gateway = get_mqtt_gateway(request)
    return HealthRead(
        mqtt_connected=mqtt_gateway.is_connected,
        mqtt_library_available=mqtt_gateway.library_available,
        database_url=settings.database_url,
    )


@app.get("/api/switches", response_model=list[SwitchWithStatsRead])
async def list_switches(service: SwitchService = Depends(get_switch_service)) -> list[SwitchWithStatsRead]:
    return [
        SwitchWithStatsRead(switch=to_switch_read(switch), stats=to_stats_read(stats))
        for switch, stats in service.list_switches_with_statistics()
    ]


@app.post("/api/switches", response_model=SwitchRead, status_code=status.HTTP_201_CREATED)
async def create_switch(
    payload: SwitchCreate,
    service: SwitchService = Depends(get_switch_service),
) -> SwitchRead:
    try:
        switch = await service.register_switch(payload.name)
    except Exception as exc:  # noqa: BLE001
        raise handle_switch_error(exc) from exc
    return to_switch_read(switch)


@app.post("/api/switches/{switch_id}/state", response_model=SwitchRead)
async def change_switch_state(
    switch_id: str,
    payload: SwitchStateChange,
    service: SwitchService = Depends(get_switch_service),
) -> SwitchRead:
    try:
        switch = service.set_switch_state(switch_id, payload.state)
    except Exception as exc:  # noqa: BLE001
        raise handle_switch_error(exc) from exc
    return to_switch_read(switch)


@app.get("/api/switches/{switch_id}/stats", response_model=SwitchStatsRead)
async def get_switch_stats(
    switch_id: str,
    service: SwitchService = Depends(get_switch_service),
) -> SwitchStatsRead:
    try:
        stats = service.get_statistics(switch_id)
    except Exception as exc:  # noqa: BLE001
        raise handle_switch_error(exc) from exc
    return to_stats_read(stats)

