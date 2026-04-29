from __future__ import annotations

import asyncio
import json
import logging
import threading
from datetime import datetime, timezone
from typing import Any

from app.config import Settings

try:
    import paho.mqtt.client as mqtt
except ModuleNotFoundError:  # pragma: no cover - exercised implicitly in local env without paho
    mqtt = None


logger = logging.getLogger(__name__)


class MQTTUnavailableError(RuntimeError):
    """Raised when the MQTT client is not available or disconnected."""


class MQTTGateway:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._loop: asyncio.AbstractEventLoop | None = None
        self._pending_registrations: dict[str, asyncio.Future[bool]] = {}
        self._pending_lock = threading.Lock()
        self._connected_event = threading.Event()
        self._library_available = mqtt is not None
        self._client = None

        if mqtt is not None:
            self._client = mqtt.Client(
                mqtt.CallbackAPIVersion.VERSION2,
                client_id=self.settings.web_client_id,
            )
            self._client.enable_logger(logger)
            self._client.reconnect_delay_set(min_delay=1, max_delay=5)
            self._client.on_connect = self._on_connect
            self._client.on_disconnect = self._on_disconnect
            self._client.on_message = self._on_message

    @property
    def library_available(self) -> bool:
        return self._library_available

    @property
    def is_connected(self) -> bool:
        return self._connected_event.is_set()

    async def start(self) -> None:
        self._loop = asyncio.get_running_loop()
        if self._client is None:
            logger.warning("MQTT disabled because paho-mqtt is not installed.")
            return

        logger.info(
            "Connecting MQTT client to %s:%s",
            self.settings.mqtt_host,
            self.settings.mqtt_port,
        )
        self._client.connect_async(
            self.settings.mqtt_host,
            self.settings.mqtt_port,
            self.settings.mqtt_keepalive,
        )
        self._client.loop_start()

    async def stop(self) -> None:
        if self._client is None:
            return

        self._client.loop_stop()
        self._client.disconnect()
        self._connected_event.clear()

    async def request_registration(self, switch_id: str, name: str) -> bool:
        self._ensure_connected()
        assert self._loop is not None

        payload = json.dumps(
            {
                "switch_id": switch_id,
                "name": name,
                "requested_at": datetime.now(timezone.utc).isoformat(),
            }
        )
        future = self._loop.create_future()

        with self._pending_lock:
            self._pending_registrations[switch_id] = future

        try:
            result = self._client.publish(self.settings.mqtt_register_topic, payload, qos=1)
            if result.rc != mqtt.MQTT_ERR_SUCCESS:
                raise MQTTUnavailableError(
                    f"MQTT publish failed while registering switch {switch_id}: rc={result.rc}"
                )
            return await asyncio.wait_for(
                future,
                timeout=self.settings.mqtt_registration_timeout_seconds,
            )
        finally:
            with self._pending_lock:
                self._pending_registrations.pop(switch_id, None)

    def publish_state_change(self, switch_id: str, state: str) -> None:
        self._ensure_connected()
        payload = json.dumps(
            {
                "switch_id": switch_id,
                "state": state,
                "requested_at": datetime.now(timezone.utc).isoformat(),
            }
        )
        result = self._client.publish(self.settings.command_topic(switch_id), payload, qos=1)
        if result.rc != mqtt.MQTT_ERR_SUCCESS:
            raise MQTTUnavailableError(
                f"MQTT publish failed while setting state for switch {switch_id}: rc={result.rc}"
            )

    def _ensure_connected(self) -> None:
        if self._client is None or not self.is_connected:
            raise MQTTUnavailableError(
                "Brak połączenia z brokerem MQTT albo biblioteka paho-mqtt nie jest zainstalowana."
            )

    def _on_connect(self, client: Any, userdata: Any, flags: Any, reason_code: Any, properties: Any) -> None:
        if reason_code == 0:
            logger.info("Connected to MQTT broker, subscribing to registration acknowledgements.")
            client.subscribe(self.settings.mqtt_register_ack_topic, qos=1)
            self._connected_event.set()
            return

        self._connected_event.clear()
        logger.error("MQTT connection failed with reason code %s", reason_code)

    def _on_disconnect(self, client: Any, userdata: Any, flags: Any, reason_code: Any, properties: Any) -> None:
        self._connected_event.clear()
        logger.warning("Disconnected from MQTT broker with reason code %s", reason_code)

    def _on_message(self, client: Any, userdata: Any, message: Any) -> None:
        if message.topic != self.settings.mqtt_register_ack_topic:
            return

        try:
            payload = json.loads(message.payload.decode("utf-8"))
            switch_id = payload["switch_id"]
            accepted = bool(payload.get("accepted", False))
        except (KeyError, json.JSONDecodeError, UnicodeDecodeError) as exc:
            logger.warning("Ignoring invalid MQTT acknowledgement payload: %s", exc)
            return

        with self._pending_lock:
            future = self._pending_registrations.get(switch_id)

        if future is None or self._loop is None:
            logger.info("Received registration ACK for unknown switch %s", switch_id)
            return

        self._loop.call_soon_threadsafe(self._resolve_future, future, accepted)

    @staticmethod
    def _resolve_future(future: asyncio.Future[bool], accepted: bool) -> None:
        if not future.done():
            future.set_result(accepted)

