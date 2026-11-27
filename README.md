# Лабораторна робота №6

**Дисципліна:** Технології розроблення серверних компонентів

**Тема:** Спостережуваність (Observability)

## Мета роботи

Інтегрувати OpenTelemetry в мікросервісну систему для трасування запитів, збору метрик та структурованого логування.

## Опис роботи

Лабораторна робота є продовженням ЛР №5. До наявних мікросервісів User Service та Expense Service додано засоби спостережуваності.

Реалізовано:

- наскрізне трасування запитів між мікросервісами;
- передачу контексту трасування через gRPC;
- збір технічних та бізнес-метрик;
- відображення трасувань у Jaeger;
- збір метрик у Prometheus;
- візуалізацію метрик у Grafana;
- автоматичне завантаження дашборду Grafana;
- структуроване JSON-логування з trace_id та span_id.

## Використані технології

- Python 3.12
- FastAPI
- PostgreSQL
- gRPC
- OpenTelemetry
- Jaeger
- Prometheus
- Grafana
- Docker Compose
- Pytest
- Bruno

## Структура проєкту

- `user_service/` — мікросервіс користувачів.
- `expense_service/` — мікросервіс витрат.
- `proto/` — опис gRPC-контракту.
- `monitoring/` — конфігурація засобів спостережуваності.
- `bruno_collection/` — колекція запитів для тестування.
- `docker-compose.yaml` — конфігурація контейнерів.
- `requirements.txt` — залежності проєкту.

У кожному мікросервісі додано файли `telemetry.py` для налаштування OpenTelemetry та логування і `metrics.py` для створення метрик.

## Запуск проєкту

Створити файл змінних оточення:

```bash
cp .env.example .env
```

У файлі `.env` задати власний JWT_SECRET_KEY довжиною не менше 32 символів.

Запустити контейнери:

```bash
docker compose up -d --build
```

Перевірити стан контейнерів:

```bash
docker compose ps
```

Створити тестового адміністратора:

```bash
docker compose exec user-service python create_user.py admin Admin12345 --role admin
```

Адреси сервісів:

- User Service — http://localhost:8000
- Expense Service — http://localhost:8001
- Jaeger — http://localhost:16686
- Prometheus — http://localhost:9090
- Grafana — http://localhost:3000

Для входу в Grafana за замовчуванням використовуються логін `admin` та пароль `admin`.

Зупинка контейнерів:

```bash
docker compose down
```

## Трасування запитів

Для трасування використовується OpenTelemetry. Інформація про запити передається до OpenTelemetry Collector, а потім до Jaeger.

Під час gRPC-викликів між Expense Service та User Service передається контекст трасування. Завдяки цьому операції обох мікросервісів можна переглянути в межах одного трасування.

Для перевірки необхідно виконати запити через Bruno, відкрити Jaeger, вибрати `expense-service` та натиснути Find Traces.

## Метрики

Для збору метрик використовується Prometheus.

Реалізовано два основні типи метрик:

- Counter — підрахунок кількості подій.
- Histogram — розподіл числових значень, наприклад тривалості запитів або сум витрат.

Приклади реалізованих метрик:

- `expense_records_created_total` — кількість створених записів витрат.
- `grpc_client_requests_total` — кількість gRPC-викликів.
- `grpc_client_duration_seconds` — тривалість gRPC-викликів.
- `expense_record_amount` — суми витрат.
- `user_registrations_total` — кількість реєстрацій.
- `user_logins_total` — кількість спроб входу.

Перевірити підключення OpenTelemetry Collector можна за адресою http://localhost:9090/targets.

Для перегляду метрик необхідно ввести їхню назву в полі запиту Prometheus.

## Grafana

Для візуалізації метрик створено дашборд Expense API — Observability.

На дашборді відображаються:

- кількість створених витрат;
- середня сума витрат;
- кількість реєстрацій та спроб входу;
- кількість HTTP та gRPC-запитів;
- тривалість виконання запитів;
- помилки запитів.

Дашборд та джерела даних завантажуються автоматично під час запуску Grafana.

JSON-файл дашборду зберігається в `monitoring/grafana/dashboards/expense_dashboard.json`.

Для експорту дашборду використовується Export → Export as code → Classic.

Автоматичне завантаження перевірено після заміни JSON-файлу експортованою версією та перезапуску Grafana:

```bash
docker compose restart grafana
```

## JSON-логування

В обох мікросервісах реалізовано логування у форматі JSON.

Логи містять час події, рівень логування, назву сервісу, повідомлення, trace_id та span_id.

Для перегляду логів:

```bash
docker compose logs expense-service
docker compose logs user-service
```

За значенням trace_id з логу можна знайти відповідне трасування в Jaeger.

## Тестування через Bruno

Для перевірки API використовується колекція запитів із папки `bruno_collection`.

Необхідно відкрити колекцію, вибрати середовище Local та запустити запити через Run Collection.

Після виконання запитів у Jaeger, Prometheus та Grafana з'являються дані.

## Автоматичне тестування

Для запуску тестів використовується Pytest.

Створення та активація віртуального оточення:

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Генерація gRPC-файлів:

```bash
python -m grpc_tools.protoc -I. --python_out=. --grpc_python_out=. proto/auth.proto
```

Для виконання тестів необхідні запущені контейнери баз даних.

Запуск тестів:

```bash
(cd user_service && python -m pytest -q)
(cd expense_service && python -m pytest -q)
```

Результати тестування:

- User Service — 54 успішні тести.
- Expense Service — 67 успішних тестів.
- Загалом — 121 успішний тест, зокрема 14 нових тестів спостережуваності.

## Висновок

У ході лабораторної роботи реалізовано спостережуваність мікросервісної системи за допомогою OpenTelemetry. Налаштовано наскрізне трасування запитів, збір та візуалізацію метрик, структуроване логування й автоматичне завантаження дашборду Grafana. Працездатність системи перевірено за допомогою Bruno та автоматичних тестів.