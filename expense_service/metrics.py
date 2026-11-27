"""Власні метрики Expense Service. У Prometheus назви стають такими:
grpc_client_requests_total, grpc_client_duration_seconds,
expense_records_created_total, expense_record_amount, expense_categories_created_total."""
from opentelemetry import metrics

meter = metrics.get_meter("expense-service")

# межі кошиків гістограми в секундах (стандартні кошики розраховані на мілісекунди)
DURATION_BUCKETS = [0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5]
# межі кошиків для сум витрат
AMOUNT_BUCKETS = [10, 50, 100, 250, 500, 1000, 2500, 5000, 10000]

# технічні метрики: виклики User Service через gRPC
grpc_client_requests = meter.create_counter(
    "grpc.client.requests", unit="{request}", description="Виклики User Service через gRPC (method, status)"
)
grpc_client_duration = meter.create_histogram(
    "grpc.client.duration",
    unit="s",
    description="Тривалість gRPC-викликів до User Service",
    explicit_bucket_boundaries_advisory=DURATION_BUCKETS,
)

# бізнес-метрики
records_created = meter.create_counter(
    "expense.records.created", unit="{record}", description="Кількість створених записів витрат"
)
record_amount = meter.create_histogram(
    "expense.record.amount", description="Суми створених витрат", explicit_bucket_boundaries_advisory=AMOUNT_BUCKETS
)
categories_created = meter.create_counter(
    "expense.categories.created", unit="{category}", description="Створені категорії (type: personal або global)"
)
