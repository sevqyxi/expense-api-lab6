"""Тести спостережуваності: W3C Trace Context через gRPC, spans, JSON-логи з trace_id, метрики."""
import io
import json
import logging
import os
import time

import grpc
import pytest
from opentelemetry import trace
from opentelemetry.instrumentation.grpc import client_interceptor
from opentelemetry.instrumentation.grpc.grpcext import intercept_channel
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import SpanKind

import metrics
from proto import auth_pb2, auth_pb2_grpc
from telemetry import JsonFormatter, OTelTraceContextFilter

GRPC_ADDRESS = f"localhost:{os.environ['USER_SERVICE_GRPC_PORT']}"
VALIDATE_TOKEN = "/auth.AuthService/ValidateToken"
USER_EXISTS = "/auth.AuthService/UserExists"
# приклад заголовка traceparent: версія-trace_id-span_id-прапорці
TRACE_ID = "4bf92f3577b34da6a3ce929d0e0e4736"
PARENT_SPAN_ID = "00f067aa0ba902b7"
PASSWORD = "Secret12345"

tracer = trace.get_tracer(__name__)


@pytest.fixture(scope="session")
def span_exporter(app_client):
    # main.py вже встановив TracerProvider, додаємо до нього збір spans у пам'ять
    exporter = InMemorySpanExporter()
    trace.get_tracer_provider().add_span_processor(SimpleSpanProcessor(exporter))
    return exporter


@pytest.fixture
def spans(span_exporter):
    span_exporter.clear()
    return span_exporter


@pytest.fixture
def log_output():
    # окремий обробник з тим самим форматом, що й у сервісі, але пише в StringIO
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.addFilter(OTelTraceContextFilter())
    handler.setFormatter(JsonFormatter("user-service"))
    root = logging.getLogger()
    old_level = root.level
    root.setLevel(logging.INFO)
    root.addHandler(handler)
    yield stream
    root.removeHandler(handler)
    root.setLevel(old_level)


class FakeInstrument:
    # замінює Counter/Histogram і запам'ятовує, що в нього записали
    def __init__(self):
        self.calls = []

    def add(self, value, attributes=None):
        self.calls.append((value, attributes))

    record = add


def bearer(token):
    return ("authorization", f"Bearer {token}")


def token_of(user):
    return user["headers"]["Authorization"].split()[1]


def read_logs(stream):
    return [json.loads(line) for line in stream.getvalue().splitlines() if line]


def find_span(exporter, name, kind, timeout=2.0):
    # server span завершується в потоці gRPC-сервера, тому трохи чекаємо
    deadline = time.time() + timeout
    while time.time() < deadline:
        for span in exporter.get_finished_spans():
            if span.name == name and span.kind == kind:
                return span
        time.sleep(0.05)
    raise AssertionError(f"Span {name} ({kind}) not found")


def test_grpc_call_continues_trace_of_caller(spans, user):
    # клієнт з OTel-перехоплювачем, як у Expense Service
    channel = grpc.insecure_channel(GRPC_ADDRESS)
    stub = auth_pb2_grpc.AuthServiceStub(intercept_channel(channel, client_interceptor()))
    token = token_of(user)

    with tracer.start_as_current_span("expense-request") as parent:
        response = stub.ValidateToken(auth_pb2.ValidateTokenRequest(token=token), metadata=(bearer(token),))
    channel.close()
    assert response.is_valid is True

    parent_context = parent.get_span_context()
    client_span = find_span(spans, VALIDATE_TOKEN, SpanKind.CLIENT)
    server_span = find_span(spans, VALIDATE_TOKEN, SpanKind.SERVER)
    # усі три spans в одному трейсі: parent -> gRPC client -> gRPC server
    assert client_span.context.trace_id == parent_context.trace_id
    assert server_span.context.trace_id == parent_context.trace_id
    assert client_span.parent.span_id == parent_context.span_id
    assert server_span.parent.span_id == client_span.context.span_id


def test_grpc_server_reads_w3c_traceparent_from_metadata(spans, user):
    # заголовок traceparent передаємо вручну: сервер має продовжити саме цей трейс
    channel = grpc.insecure_channel(GRPC_ADDRESS)
    stub = auth_pb2_grpc.AuthServiceStub(channel)
    token = token_of(user)
    metadata = (bearer(token), ("traceparent", f"00-{TRACE_ID}-{PARENT_SPAN_ID}-01"))
    stub.ValidateToken(auth_pb2.ValidateTokenRequest(token=token), metadata=metadata)
    channel.close()

    server_span = find_span(spans, VALIDATE_TOKEN, SpanKind.SERVER)
    assert server_span.context.trace_id == int(TRACE_ID, 16)
    assert server_span.parent.span_id == int(PARENT_SPAN_ID, 16)
    assert server_span.parent.is_remote is True


def test_rbac_denial_is_recorded_in_grpc_span(spans, user):
    # відмова перехоплювача RBAC тепер відбувається всередині gRPC span
    channel = grpc.insecure_channel(GRPC_ADDRESS)
    stub = auth_pb2_grpc.AuthServiceStub(channel)
    metadata = (bearer(token_of(user)), ("traceparent", f"00-{TRACE_ID}-{PARENT_SPAN_ID}-01"))
    with pytest.raises(grpc.RpcError) as error:
        stub.UserExists(auth_pb2.UserExistsRequest(user_id=user["id"]), metadata=metadata)
    channel.close()
    assert error.value.code() == grpc.StatusCode.PERMISSION_DENIED

    server_span = find_span(spans, USER_EXISTS, SpanKind.SERVER)
    assert server_span.context.trace_id == int(TRACE_ID, 16)
    # код відмови записаний у span (для сервера PERMISSION_DENIED не рахується помилкою span)
    assert server_span.attributes["rpc.grpc.status_code"] == grpc.StatusCode.PERMISSION_DENIED.value[0]


def test_password_hashing_span_is_inside_request_trace(client, spans):
    response = client.post("/register", json={"username": "carol", "password": PASSWORD})
    assert response.status_code == 201

    hash_span = find_span(spans, "argon2.hash", SpanKind.INTERNAL)
    request_spans = [
        span for span in spans.get_finished_spans()
        if span.kind == SpanKind.SERVER and span.context.trace_id == hash_span.context.trace_id
    ]
    # span хешування належить трейсу HTTP-запиту POST /register
    assert len(request_spans) == 1


def test_logs_are_json_with_trace_id_and_without_secrets(client, log_output):
    assert client.post("/register", json={"username": "dave", "password": PASSWORD}).status_code == 201
    response = client.post("/login", json={"username": "dave", "password": PASSWORD})
    assert response.status_code == 200
    token = response.json()["access_token"]

    logs = [line for line in read_logs(log_output) if line["logger"] == "main"]
    assert [line["message"] for line in logs] == ["User 1 registered", "User 1 logged in"]
    for line in logs:
        assert line["service"] == "user-service"
        assert line["level"] == "INFO"
        assert len(line["trace_id"]) == 32 and line["trace_id"] != "0" * 32
        assert len(line["span_id"]) == 16
    # два різні запити -> два різні трейси
    assert logs[0]["trace_id"] != logs[1]["trace_id"]

    # пароль і JWT у логи не потрапляють
    text = log_output.getvalue()
    assert PASSWORD not in text
    assert token not in text


def test_log_outside_request_has_zero_trace_id(log_output):
    logging.getLogger("test").info("No active span")
    line = read_logs(log_output)[-1]
    assert line["message"] == "No active span"
    assert line["trace_id"] == "0"
    assert line["span_id"] == "0"


def test_registration_and_login_metrics(client, monkeypatch):
    registrations, logins, hash_duration = FakeInstrument(), FakeInstrument(), FakeInstrument()
    monkeypatch.setattr(metrics, "user_registrations", registrations)
    monkeypatch.setattr(metrics, "user_logins", logins)
    monkeypatch.setattr(metrics, "password_hash_duration", hash_duration)

    client.post("/register", json={"username": "erin", "password": PASSWORD})
    client.post("/login", json={"username": "erin", "password": "WrongPass1"})
    client.post("/login", json={"username": "erin", "password": PASSWORD})

    assert registrations.calls == [(1, None)]
    assert logins.calls == [(1, {"result": "failure"}), (1, {"result": "success"})]
    # хешування при реєстрації + дві перевірки пароля
    operations = [attributes["operation"] for _, attributes in hash_duration.calls]
    assert operations == ["hash", "verify", "verify"]
    assert all(value > 0 for value, _ in hash_duration.calls)
