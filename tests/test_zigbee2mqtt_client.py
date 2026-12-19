from __future__ import annotations

import errno
import socket
import threading

import pytest

from configuration_engine.mqtt.zigbee2mqtt_client import Zigbee2MqttClient


class FakePublishResult:
    def wait_for_publish(self) -> None:
        pass

    def is_published(self) -> bool:
        return True


class FakeMqttClient:
    def __init__(self) -> None:
        self.on_connect = None
        self.on_disconnect = None
        self.on_message = None
        self.subscriptions: list[str] = []
        self.unsubscriptions: list[str] = []
        self.subscribed = threading.Event()
        self.respond_to_publish = True

    def subscribe(
        self,
        topic: str,
    ) -> tuple[int, int]:
        self.subscriptions.append(topic)
        self.subscribed.set()
        return 0, 1

    def unsubscribe(
        self,
        topic: str,
    ) -> tuple[int, int]:
        self.unsubscriptions.append(topic)
        return 0, 1

    def publish(
        self,
        topic: str,
        payload: str,
        retain: bool = False,
    ) -> FakePublishResult:
        self.published_topic = topic
        self.published_payload = payload
        self.published_retain = retain

        if self.respond_to_publish:
            message = type(
                "Message",
                (),
                {
                    "topic": "zigbee2mqtt/test-device",
                    "payload": b'{"state":"ON"}',
                },
            )()

            self.on_message(
                self,
                None,
                message,
            )

        return FakePublishResult()


def test_wait_for_message_receives_payload() -> None:
    client = Zigbee2MqttClient("localhost")

    fake = FakeMqttClient()
    client._client = fake
    client._connected.set()

    def send_message() -> None:
        fake.subscribed.wait()

        message = type(
            "Message",
            (),
            {
                "topic": "zigbee2mqtt/test-device",
                "payload": b'{"state":"ON"}',
            },
        )()

        client._on_message(
            fake,
            None,
            message,
        )

    thread = threading.Thread(target=send_message)
    thread.start()

    payload = client.wait_for_message(
        "zigbee2mqtt/test-device",
        timeout=1.0,
    )

    thread.join()

    assert payload == b'{"state":"ON"}'
    assert fake.subscriptions == ["zigbee2mqtt/test-device"]
    assert fake.unsubscriptions == ["zigbee2mqtt/test-device"]


def test_wait_for_message_unsubscribes_on_timeout() -> None:
    client = Zigbee2MqttClient("localhost")

    fake = FakeMqttClient()
    client._client = fake
    client._connected.set()

    with pytest.raises(
        TimeoutError,
        match="Timed out waiting for 'zigbee2mqtt/test-device'.",
    ):
        client.wait_for_message(
            "zigbee2mqtt/test-device",
            timeout=0.01,
        )

    assert fake.subscriptions == ["zigbee2mqtt/test-device"]
    assert fake.unsubscriptions == ["zigbee2mqtt/test-device"]


def test_request_publishes_and_receives_response() -> None:
    client = Zigbee2MqttClient("localhost")

    fake = FakeMqttClient()
    client._client = fake
    fake.on_message = client._on_message
    client._connected.set()

    response = client.request(
        request_topic="zigbee2mqtt/test-device/get",
        response_topic="zigbee2mqtt/test-device",
        payload='{"state":""}',
        timeout=1.0,
    )

    assert response == b'{"state":"ON"}'
    assert fake.subscriptions == ["zigbee2mqtt/test-device"]
    assert fake.unsubscriptions == ["zigbee2mqtt/test-device"]
    assert fake.published_topic == "zigbee2mqtt/test-device/get"
    assert fake.published_payload == '{"state":""}'
    assert fake.published_retain is False


def test_request_unsubscribes_on_timeout() -> None:
    client = Zigbee2MqttClient("localhost")

    fake = FakeMqttClient()
    fake.respond_to_publish = False
    client._client = fake
    fake.on_message = client._on_message
    client._connected.set()

    with pytest.raises(
        TimeoutError,
        match="Timed out waiting for 'zigbee2mqtt/test-device'.",
    ):
        client.request(
            request_topic="zigbee2mqtt/test-device/get",
            response_topic="zigbee2mqtt/test-device",
            payload='{"state":""}',
            timeout=0.01,
        )

    assert fake.subscriptions == ["zigbee2mqtt/test-device"]
    assert fake.unsubscriptions == ["zigbee2mqtt/test-device"]
    assert fake.published_topic == "zigbee2mqtt/test-device/get"
    assert fake.published_payload == '{"state":""}'


def test_wait_for_message_receives_message_during_subscribe() -> None:
    client = Zigbee2MqttClient("localhost")

    fake = FakeMqttClient()
    client._client = fake
    client._connected.set()

    original_subscribe = fake.subscribe

    def subscribe_and_respond(
        topic: str,
    ) -> tuple[int, int]:
        result = original_subscribe(topic)

        message = type(
            "Message",
            (),
            {
                "topic": topic,
                "payload": b'{"devices":["new-device"]}',
            },
        )()

        client._on_message(
            fake,
            None,
            message,
        )

        return result

    fake.subscribe = subscribe_and_respond

    payload = client.wait_for_message(
        "zigbee2mqtt/bridge/devices",
        timeout=1.0,
    )

    assert payload == b'{"devices":["new-device"]}'
    assert fake.subscriptions == ["zigbee2mqtt/bridge/devices"]
    assert fake.unsubscriptions == ["zigbee2mqtt/bridge/devices"]


@pytest.mark.parametrize(
    ("error_number", "expected_message"),
    [
        (
            errno.EHOSTUNREACH,
            "broker address is unreachable",
        ),
        (
            errno.ENETUNREACH,
            "broker address is unreachable",
        ),
        (
            errno.ECONNREFUSED,
            "broker refused the connection",
        ),
        (
            errno.ETIMEDOUT,
            "connection timed out",
        ),
    ],
)
def test_connect_translates_network_errors(
    error_number: int,
    expected_message: str,
) -> None:
    client = Zigbee2MqttClient("192.168.1.41", port=1883)

    fake = FakeMqttClient()
    fake.loop_stop = lambda: None

    original_error = OSError(error_number, "Original OS error")

    def fail_connect(host: str, port: int) -> None:
        raise original_error

    fake.connect = fail_connect
    client._client = fake

    with pytest.raises(ConnectionError) as exc_info:
        client.connect()

    assert "192.168.1.41:1883" in str(exc_info.value)
    assert expected_message in str(exc_info.value).casefold()
    assert exc_info.value.__cause__ is original_error


def test_connect_translates_dns_errors() -> None:
    client = Zigbee2MqttClient("invalid-hostname.example")

    fake = FakeMqttClient()
    fake.loop_stop = lambda: None

    original_error = socket.gaierror(
        socket.EAI_NONAME,
        "Name or service not known",
    )

    def fail_connect(host: str, port: int) -> None:
        raise original_error

    fake.connect = fail_connect
    client._client = fake

    with pytest.raises(ConnectionError) as exc_info:
        client.connect()

    assert "invalid-hostname.example:1883" in str(exc_info.value)
    assert "hostname could not be resolved" in str(exc_info.value)
    assert exc_info.value.__cause__ is original_error


def test_connect_reports_broker_authentication_rejection() -> None:
    client = Zigbee2MqttClient(
        "192.168.1.11",
        port=1883,
        username="test-user",
        password="test-password",
    )

    fake = FakeMqttClient()

    def start_loop() -> None:
        client._on_connect(
            fake,
            None,
            None,
            "Not authorized",
            None,
        )

    fake.connect = lambda host, port: None
    fake.loop_start = start_loop
    fake.loop_stop = lambda: None

    client._client = fake

    with pytest.raises(ConnectionError) as exc_info:
        client.connect()

    message = str(exc_info.value)

    assert "192.168.1.11:1883" in message
    assert "rejected the login or authorization" in message
    assert "username and password" in message
