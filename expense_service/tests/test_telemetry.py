"""Тести спостережуваності: передача W3C Trace Context з HTTP у gRPC, spans, JSON-логи, метрики."""
import io
import json
import logging

import grpc
import pytest
from opentelemetry import trace
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import SpanKind

import auth
import metrics
from proto import auth_pb2_grpc
from telemetry import JsonFormatter, OTelTraceContextFilter

TRACE_ID = "4bf92f3577b34da6a3ce929d0e0e4736"
PARENT_SPAN_ID = "00f067aa0ba902b7"
VALIDATE_TOKEN = "/auth.AuthService/ValidateToken"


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
    handler.setFormatter(JsonFormatter("expense-service"))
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


def read_logs(stream):
    return [json.loads(line) for line in stream.getvalue().splitlines() if line]


def parse_traceparent(value):
    # формат W3C: 00-<trace_id 32 hex>-<span_id 16 hex>-<flags 2 hex>
    version, trace_id, span_id, flags = value.split("-")
    assert version == "00"
    assert len(trace_id) == 32 and len(span_id) == 16 and len(flags) == 2
    return trace_id, span_id


def create_global_category(client, admin):
    response = client.post("/category/global", headers=admin["headers"], json={"name": "Food"})
    assert response.status_code == 201
    return response.json()["id"]


def test_traceparent_from_http_goes_to_grpc_metadata(client, user, auth_service):
    # клієнт прислав traceparent -> Expense Service продовжує цей трейс
    # і передає його далі в User Service через gRPC metadata
    headers = {**user["headers"], "traceparent": f"00-{TRACE_ID}-{PARENT_SPAN_ID}-01"}
    assert client.get("/category", headers=headers).status_code == 200

    trace_id, span_id = parse_traceparent(auth_service.last_metadata["traceparent"])
    assert trace_id == TRACE_ID
    # батьківський span для User Service — це вже client span Expense Service
    assert span_id != PARENT_SPAN_ID
    # авторизаційна metadata з ЛР5 нікуди не зникла
    assert auth_service.last_metadata["authorization"].startswith("Bearer ")


def test_new_trace_is_started_without_incoming_traceparent(client, user, auth_service):
    assert client.get("/category", headers=user["headers"]).status_code == 200
    trace_id, _ = parse_traceparent(auth_service.last_metadata["traceparent"])
    assert trace_id != "0" * 32


def test_create_record_spans_are_in_one_trace(client, user, admin, spans):
    category_id = create_global_category(client, admin)
    spans.clear()
    response = client.post("/record", headers=user["headers"], json={"category_id": category_id, "amount": 120})
    assert response.status_code == 201

    finished = spans.get_finished_spans()
    record_span = next(span for span in finished if span.name == "create_record")
    grpc_span = next(span for span in finished if span.name == VALIDATE_TOKEN and span.kind == SpanKind.CLIENT)
    http_span = next(span for span in finished if span.kind == SpanKind.SERVER)
    # HTTP-запит, перевірка токена через gRPC і створення запису — один трейс
    trace_id = http_span.context.trace_id
    assert record_span.context.trace_id == trace_id
    assert grpc_span.context.trace_id == trace_id


def test_record_business_metrics(client, user, admin, monkeypatch):
    category_id = create_global_category(client, admin)
    created, amounts = FakeInstrument(), FakeInstrument()
    monkeypatch.setattr(metrics, "records_created", created)
    monkeypatch.setattr(metrics, "record_amount", amounts)

    client.post("/record", headers=user["headers"], json={"category_id": category_id, "amount": "250.50"})
    payload = {"jsonrpc": "2.0", "method": "create_record", "params": {"category_id": category_id, "amount": 40}, "id": 1}
    client.post("/rpc", headers=user["headers"], json=payload)

    # REST і JSON-RPC використовують ту саму логіку, тому рахуються обидва
    assert created.calls == [(1, {"role": "user"}), (1, {"role": "user"})]
    assert amounts.calls == [(250.5, None), (40.0, None)]


def test_category_metrics(client, user, admin, monkeypatch):
    categories = FakeInstrument()
    monkeypatch.setattr(metrics, "categories_created", categories)
    create_global_category(client, admin)
    client.post("/category", headers=user["headers"], json={"name": "Hobby"})
    assert categories.calls == [(1, {"type": "global"}), (1, {"type": "personal"})]


def test_grpc_client_metrics(client, user, monkeypatch):
    requests, duration = FakeInstrument(), FakeInstrument()
    monkeypatch.setattr(metrics, "grpc_client_requests", requests)
    monkeypatch.setattr(metrics, "grpc_client_duration", duration)

    assert client.get("/category", headers=user["headers"]).status_code == 200
    assert client.get("/category", headers={"Authorization": "Bearer bad"}).status_code == 401
    # User Service недоступний
    monkeypatch.setattr(auth, "_stub", auth_pb2_grpc.AuthServiceStub(grpc.insecure_channel("localhost:1")))
    assert client.get("/category", headers=user["headers"]).status_code == 503

    assert requests.calls == [
        (1, {"method": "ValidateToken", "status": "OK"}),
        (1, {"method": "ValidateToken", "status": "UNAUTHENTICATED"}),
        (1, {"method": "ValidateToken", "status": "UNAVAILABLE"}),
    ]
    assert len(duration.calls) == 3
    assert all(value >= 0 for value, _ in duration.calls)


def test_logs_are_json_with_trace_id_and_without_token(client, user, admin, log_output):
    category_id = create_global_category(client, admin)
    headers = {**user["headers"], "traceparent": f"00-{TRACE_ID}-{PARENT_SPAN_ID}-01"}
    response = client.post("/record", headers=headers, json={"category_id": category_id, "amount": 99})
    assert response.status_code == 201

    record_logs = [line for line in read_logs(log_output) if line["logger"] == "services"]
    assert len(record_logs) == 1
    line = record_logs[0]
    assert line["service"] == "expense-service"
    assert line["message"].startswith(f"Record {response.json()['id']} created for user {user['id']}")
    # лог прив'язаний до трейсу, який прийшов у traceparent
    assert line["trace_id"] == TRACE_ID
    assert len(line["span_id"]) == 16

    token = user["headers"]["Authorization"].split()[1]
    assert token not in log_output.getvalue()
