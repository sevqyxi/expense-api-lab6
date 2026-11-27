"""OpenTelemetry (трейси й метрики) і JSON-логи з trace_id та span_id."""
import json
import logging
import os
import sys
from datetime import datetime, timezone

from opentelemetry import metrics, trace
from opentelemetry.exporter.otlp.proto.grpc.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

# як часто метрики відправляються в OTel Collector (мс)
METRIC_EXPORT_INTERVAL_MS = 10_000


def init_telemetry(service_name: str):
    resource = Resource.create({"service.name": service_name})
    # адреса OTel Collector задається в docker-compose. Без неї (тести, CI)
    # spans і метрики створюються, але нікуди не відправляються
    endpoint = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT")

    # Tracing
    tracer_provider = TracerProvider(resource=resource)
    if endpoint:
        trace_exporter = OTLPSpanExporter(endpoint=endpoint, insecure=True)
        tracer_provider.add_span_processor(BatchSpanProcessor(trace_exporter))
    trace.set_tracer_provider(tracer_provider)

    # Metrics
    metric_readers = []
    if endpoint:
        metric_exporter = OTLPMetricExporter(endpoint=endpoint, insecure=True)
        metric_readers.append(
            PeriodicExportingMetricReader(metric_exporter, export_interval_millis=METRIC_EXPORT_INTERVAL_MS)
        )
    meter_provider = MeterProvider(resource=resource, metric_readers=metric_readers)
    metrics.set_meter_provider(meter_provider)


class OTelTraceContextFilter(logging.Filter):
    """Фільтр для кореляції OpenTelemetry Trace ID у JSON-логах"""

    def filter(self, record):
        span = trace.get_current_span()
        if span and span.get_span_context().is_valid:
            ctx = span.get_span_context()
            record.trace_id = f"{ctx.trace_id:032x}"
            record.span_id = f"{ctx.span_id:016x}"
        else:
            record.trace_id = "0"
            record.span_id = "0"
        return True


class JsonFormatter(logging.Formatter):
    # один запис логу = один рядок JSON
    def __init__(self, service_name: str):
        super().__init__()
        self.service_name = service_name

    def format(self, record):
        log = {
            "timestamp": datetime.fromtimestamp(record.created, timezone.utc).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "service": self.service_name,
            "logger": record.name,
            "message": record.getMessage(),
            "trace_id": getattr(record, "trace_id", "0"),
            "span_id": getattr(record, "span_id", "0"),
        }
        if record.exc_info:
            log["exception"] = self.formatException(record.exc_info)
        return json.dumps(log, ensure_ascii=False)


def setup_logging(service_name: str):
    handler = logging.StreamHandler(sys.stdout)
    handler.addFilter(OTelTraceContextFilter())
    handler.setFormatter(JsonFormatter(service_name))

    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(logging.INFO)

    # логи uvicorn теж виводимо через JSON-обробник
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logger = logging.getLogger(name)
        logger.handlers = []
        logger.propagate = True
