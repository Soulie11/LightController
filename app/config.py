from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path


@dataclass(slots=True)
class Settings:
    app_name: str = os.getenv("APP_NAME", "Light Controller")
    database_url: str = os.getenv("DATABASE_URL", "sqlite:///./light_controller.db")
    mqtt_host: str = os.getenv("MQTT_HOST", "127.0.0.1")
    mqtt_port: int = int(os.getenv("MQTT_PORT", "1883"))
    mqtt_keepalive: int = int(os.getenv("MQTT_KEEPALIVE", "60"))
    mqtt_register_topic: str = os.getenv(
        "MQTT_REGISTER_TOPIC", "light-controller/switches/register"
    )
    mqtt_register_ack_topic: str = os.getenv(
        "MQTT_REGISTER_ACK_TOPIC", "light-controller/switches/register/ack"
    )
    mqtt_command_topic_prefix: str = os.getenv(
        "MQTT_COMMAND_TOPIC_PREFIX", "light-controller/switches"
    )
    mqtt_registration_timeout_seconds: float = float(
        os.getenv("MQTT_REGISTRATION_TIMEOUT_SECONDS", "5.0")
    )
    project_root: Path = Path(__file__).resolve().parent.parent

    @property
    def templates_dir(self) -> Path:
        return self.project_root / "app" / "templates"

    @property
    def static_dir(self) -> Path:
        return self.project_root / "app" / "static"

    @property
    def simulator_client_id(self) -> str:
        return os.getenv("MQTT_SIMULATOR_CLIENT_ID", "light-controller-simulator")

    @property
    def web_client_id(self) -> str:
        return os.getenv("MQTT_WEB_CLIENT_ID", "light-controller-web")

    def command_topic(self, switch_id: str) -> str:
        return f"{self.mqtt_command_topic_prefix}/{switch_id}/set"

    @property
    def command_topic_wildcard(self) -> str:
        return f"{self.mqtt_command_topic_prefix}/+/set"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()

