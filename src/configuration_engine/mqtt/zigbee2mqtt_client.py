from __future__ import annotations

import errno
import json
import socket
import threading
from collections.abc import Callable
from typing import Any

import paho.mqtt.client as mqtt
from paho.mqtt.client import MQTT_ERR_SUCCESS, Client, MQTTMessage


class Zigbee2MqttClient:
    """Thin wrapper around the paho-mqtt client."""

    def __init__(
        self,
        host: str,
        port: int = 1883,
        username: str | None = None,
        password: str | None = None,
    ) -> None:
        self._client = Client(
            mqtt.CallbackAPIVersion.VERSION2,  # type: ignore[attr-defined]
        )

        if username is not None:
            self._client.username_pw_set(username, password)

        self._host = host
        self._port = port

        self._connected = threading.Event()
        self._connection_attempt = threading.Event()
        self._connection_error: str | None = None

        self._handlers: dict[str, Callable[[bytes], None]] = {}

        self._client.on_connect = self._on_connect
        self._client.on_disconnect = self._on_disconnect
        self._client.on_message = self._on_message

    def _connection_error_message(self, exc: OSError) -> str:
        """Return a user-friendly explanation of an MQTT connection error."""

        if isinstance(exc, socket.gaierror):
            explanation = (
                "The broker hostname could not be resolved. "
                "Check the hostname and DNS settings."
            )
        elif exc.errno in (errno.EHOSTUNREACH, errno.ENETUNREACH):
            explanation = (
                "The broker address is unreachable. "
                "Check the host address and network connection."
            )
        elif exc.errno in (
            errno.ECONNREFUSED,
            10061,  # Windows WSAECONNREFUSED
        ):
            explanation = (
                "The broker refused the connection. "
                "Check that MQTT is running and listening on this port."
            )
        elif exc.errno == errno.ETIMEDOUT:
            explanation = (
                "The broker did not respond before the connection timed out. "
                "Check the broker and network."
            )
        else:
            explanation = f"Network error: {exc}"

        return (
            f"Unable to connect to MQTT broker at "
            f"{self._host}:{self._port}. {explanation}"
        )

    def connect(self, timeout: float = 5.0) -> None:
        """Connect to the MQTT broker."""

        self._connection_attempt.clear()
        self._connection_error = None

        try:
            self._client.connect(
                self._host,
                self._port,
            )
            self._client.loop_start()

            if not self._connection_attempt.wait(timeout):
                raise TimeoutError(f"MQTT connection timed out after {timeout} seconds.")

            if self._connection_error is not None:
                reason = self._connection_error.casefold()

                if "not authorized" in reason or "not authorised" in reason:
                    explanation = (
                        "The broker rejected the login or authorization. "
                        "Check the MQTT username and password."
                    )
                elif "bad user name" in reason or "bad username" in reason:
                    explanation = (
                        "The broker rejected the username or password. "
                        "Check your MQTT credentials."
                    )
                else:
                    explanation = (
                        f"The broker rejected the connection: "
                        f"{self._connection_error}"
                    )

                raise ConnectionError(
                    f"Unable to connect to MQTT broker at "
                    f"{self._host}:{self._port}. {explanation}"
                )

        except OSError as exc:
            self._client.loop_stop()

            if self._connection_error is not None:
                raise

            raise ConnectionError(
                self._connection_error_message(exc)
            ) from exc

        except Exception:
            self._client.loop_stop()
            raise

    def disconnect(self) -> None:
        self._client.disconnect()
        self._client.loop_stop()

    def publish(
        self,
        topic: str,
        payload: str,
        retain: bool = False,
    ) -> None:
        if not self.is_connected:
            raise RuntimeError("MQTT client is not connected.")

        result = self._client.publish(
            topic=topic,
            payload=payload,
            retain=retain,
        )

        result.wait_for_publish()

        if not result.is_published():
            raise RuntimeError(f"Failed to publish to topic '{topic}'.")

    def subscribe(
        self,
        topic: str,
        handler: Callable[[bytes], None],
    ) -> None:
        if not self.is_connected:
            raise RuntimeError("MQTT client is not connected.")

        self._handlers[topic] = handler

        result, _ = self._client.subscribe(topic)

        if result != MQTT_ERR_SUCCESS:
            self._handlers.pop(topic, None)
            raise RuntimeError(f"Failed to subscribe to topic '{topic}'.")

    def unsubscribe(
        self,
        topic: str,
    ) -> None:
        if not self.is_connected:
            raise RuntimeError("MQTT client is not connected.")

        result, _ = self._client.unsubscribe(topic)

        if result != MQTT_ERR_SUCCESS:
            raise RuntimeError(f"Failed to unsubscribe from topic '{topic}'.")

        self._handlers.pop(topic, None)

    def _device_topic(
        self,
        device: str,
    ) -> str:
        """Return the MQTT topic for a device."""

        return f"zigbee2mqtt/{device}"

    def set_property(
        self,
        device: str,
        property_name: str,
        value: object,
        timeout: float = 45.0,
    ) -> None:
        """Set a property on a Zigbee2MQTT device."""

        topic = f"{self._device_topic(device)}/set"

        payload = json.dumps(
            {
                property_name: value,
            }
        )

        self.publish(
            topic=topic,
            payload=payload,
        )

    def _on_connect(
        self,
        client: Client,
        userdata: Any,
        flags: Any,
        reason_code: Any,
        properties: Any,
    ) -> None:
        del client, userdata, flags, properties

        if reason_code == 0:
            self._connected.set()
        else:
            self._connection_error = str(reason_code)

        self._connection_attempt.set()

    def _on_disconnect(
        self,
        client: Client,
        userdata: Any,
        flags: Any,
        reason_code: Any,
        properties: Any,
    ) -> None:
        del client, userdata, flags, reason_code, properties

        self._connected.clear()

    @property
    def is_connected(self) -> bool:
        """Return True if the MQTT client is connected."""

        return self._connected.is_set()

    def _on_message(
        self,
        client: Client,
        userdata: Any,
        message: MQTTMessage,
    ) -> None:
        del client, userdata

        handler = self._handlers.get(message.topic)

        if handler is not None:
            handler(bytes(message.payload))

    def wait_for_message(
        self,
        topic: str,
        timeout: float = 45.0,
    ) -> bytes:
        if not self.is_connected:
            raise RuntimeError("MQTT client is not connected.")

        event = threading.Event()
        payload: bytes | None = None

        def handler(message: bytes) -> None:
            nonlocal payload
            payload = message
            event.set()

        self.subscribe(topic, handler)

        try:
            if not event.wait(timeout):
                raise TimeoutError(f"Timed out waiting for '{topic}'.")

            assert payload is not None
            return payload

        finally:
            self.unsubscribe(topic)

    def request(
        self,
        request_topic: str,
        response_topic: str,
        payload: str,
        timeout: float = 5.0,
    ) -> bytes:
        if not self.is_connected:
            raise RuntimeError("MQTT client is not connected.")

        event = threading.Event()
        response: bytes | None = None

        def handler(message: bytes) -> None:
            nonlocal response
            response = message
            event.set()

        self.subscribe(response_topic, handler)

        try:
            self.publish(request_topic, payload)

            if not event.wait(timeout):
                raise TimeoutError(f"Timed out waiting for '{response_topic}'.")

            assert response is not None
            return response

        finally:
            self.unsubscribe(response_topic)
