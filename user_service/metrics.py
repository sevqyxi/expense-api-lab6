"""Власні метрики User Service. У Prometheus назви стають такими:
user_registrations_total, user_logins_total, user_password_hash_duration_seconds."""
from opentelemetry import metrics

meter = metrics.get_meter("user-service")

# межі кошиків гістограми в секундах (стандартні кошики розраховані на мілісекунди)
DURATION_BUCKETS = [0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5]

# бізнес-метрики
user_registrations = meter.create_counter(
    "user.registrations", unit="{user}", description="Кількість зареєстрованих користувачів"
)
user_logins = meter.create_counter(
    "user.logins", unit="{login}", description="Спроби входу (result: success або failure)"
)

# технічна метрика: скільки часу займає Argon2 (хешування або перевірка пароля)
password_hash_duration = meter.create_histogram(
    "user.password.hash.duration",
    unit="s",
    description="Тривалість операцій Argon2",
    explicit_bucket_boundaries_advisory=DURATION_BUCKETS,
)
