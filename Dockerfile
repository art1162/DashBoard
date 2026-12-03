FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && adduser --disabled-password --gecos "" school \
    && install -d -o school -g school /app/instance \
    && touch /app/instance/.volume-root \
    && chown school:school /app/instance/.volume-root

COPY *.py ./
COPY assets/ ./assets/
COPY data/ ./data/
COPY deploy/serve.py ./deploy/serve.py
COPY portal/ ./portal/
COPY widgets/ ./widgets/
USER school
