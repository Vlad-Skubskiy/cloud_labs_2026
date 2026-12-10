FROM python:3.12.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

RUN useradd --system --uid 1000 --no-create-home appuser

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY --chown=appuser:appuser emulator.py local_receiver.py sensors.json ./

USER appuser

# той самий образ запускає і локальний приймач: docker run ... python local_receiver.py
CMD ["python", "emulator.py"]
