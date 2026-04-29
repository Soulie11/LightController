from __future__ import annotations

import json
import logging
import signal
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from app.config import get_settings

try:
    import paho.mqtt.client as mqtt
except ModuleNotFoundError as exc:  # pragma: no cover - depends on local runtime
    raise SystemExit(
        "Biblioteka paho-mqtt nie jest zainstalowana. Uruchom 'pip install -r requirements.txt'."
    ) from exc


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)
logger = logging.getLogger("lighting-simulator")


def utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass(slots=True)
class LightingControllerSimulator:
    known_switches: dict[str, str] = field(default_factory=dict)
    switch_states: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.settings = get_settings()
        self.stop_event = threading.Event()
        self.client = mqtt.Client(
            mqtt.CallbackAPIVersion.VERSION2,
            client_id=self.settings.simulator_client_id,
        )
        self.client.enable_logger(logger)
        self.client.on_connect = self._on_connect
        self.client.on_message = self._on_message

    def start(self) -> None:
        logger.info(
            "Starting simulator, connecting to MQTT broker at %s:%s",
            self.settings.mqtt_host,
            self.settings.mqtt_port,
        )
        self.client.connect(self.settings.mqtt_host, self.settings.mqtt_port, self.settings.mqtt_keepalive)
        self.client.loop_start()

    def stop(self) -> None:
        logger.info("Stopping simulator.")
        self.client.loop_stop()
        self.client.disconnect()
        self.stop_event.set()

    def run_forever(self) -> None:
        self.start()
        logger.info("Simulator is ready. Press Ctrl+C to stop.")
        self.stop_event.wait()

    def _on_connect(self, client: Any, userdata: Any, flags: Any, reason_code: Any, properties: Any) -> None:
        if reason_code != 0:
            logger.error("Simulator failed to connect to broker, reason code=%s", reason_code)
            return

        logger.info("Simulator connected. Subscribing to MQTT topics.")
        client.subscribe(self.settings.mqtt_register_topic, qos=1)
        client.subscribe(self.settings.command_topic_wildcard, qos=1)

    def _on_message(self, client: Any, userdata: Any, message: Any) -> None:
        try:
            payload = json.loads(message.payload.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            logger.warning("Ignoring invalid payload on topic %s: %s", message.topic, exc)
            return

        if message.topic == self.settings.mqtt_register_topic:
            self._handle_registration(payload)
            return

        if message.topic.endswith("/set"):
            self._handle_state_change(payload)

    def _handle_registration(self, payload: dict[str, Any]) -> None:
        switch_id = str(payload.get("switch_id", "")).strip()
        name = str(payload.get("name", "")).strip() or "Bez nazwy"
        if not switch_id:
            logger.warning("Received registration without switch_id: %s", payload)
            return

        self.known_switches[switch_id] = name
        self.switch_states.setdefault(switch_id, "off")
        logger.info("Registered switch '%s' with id=%s", name, switch_id)

        ack_payload = json.dumps(
            {
                "switch_id": switch_id,
                "name": name,
                "accepted": True,
                "processed_at": utc_iso(),
                "message": "registered",
            }
        )
        self.client.publish(self.settings.mqtt_register_ack_topic, ack_payload, qos=1)

    def _handle_state_change(self, payload: dict[str, Any]) -> None:
        switch_id = str(payload.get("switch_id", "")).strip()
        requested_state = str(payload.get("state", "")).strip().lower()
        switch_name = self.known_switches.get(switch_id)

        if not switch_name:
            logger.warning("Ignoring command for unknown switch id=%s", switch_id)
            return

        if requested_state not in {"on", "off"}:
            logger.warning("Ignoring unsupported state '%s' for switch %s", requested_state, switch_id)
            return

        self.switch_states[switch_id] = requested_state
        logger.info(
            "Simulated state change: switch='%s' id=%s -> %s",
            switch_name,
            switch_id,
            requested_state.upper(),
        )


def main() -> None:
    simulator = LightingControllerSimulator()

    def stop_handler(signum: int, frame: Any) -> None:  # noqa: ARG001
        simulator.stop()

    signal.signal(signal.SIGINT, stop_handler)
    signal.signal(signal.SIGTERM, stop_handler)
    simulator.run_forever()


if __name__ == "__main__":
    main()

