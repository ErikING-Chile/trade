FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

RUN addgroup --system tradebot && adduser --system --ingroup tradebot tradebot

COPY pyproject.toml README.md ./
COPY src ./src
COPY alembic.ini ./
COPY alembic ./alembic

RUN python -m pip install --upgrade pip && python -m pip install .

USER tradebot

EXPOSE 8000

CMD ["uvicorn", "trade_bot.main:app", "--host", "0.0.0.0", "--port", "8000"]
