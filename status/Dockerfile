FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY status_service ./status_service
COPY static ./static

EXPOSE 8080
CMD ["uvicorn", "status_service.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8080"]
