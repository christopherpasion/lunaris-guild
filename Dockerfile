FROM python:3.11-slim

WORKDIR /app

# Install system dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    git \
    && rm -rf /var/lib/apt/lists/*

# Create unprivileged system group and user
RUN groupadd -g 1001 appgroup && \
    useradd -u 1001 -g appgroup -s /bin/bash -m appuser

# Copy requirements and install
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Create persistent data and backup directories
RUN mkdir -p /app/data /app/backups && \
    chown -R appuser:appgroup /app

# Copy application files (respects .dockerignore)
COPY . .
RUN chown -R appuser:appgroup /app

# Environment variables
ENV PYTHONUNBUFFERED=1
ENV DB_PATH=/app/data/onboarding.db

# Switch to unprivileged user
USER appuser

# Healthcheck verifying bot process heartbeat is actively updating within 90s
HEALTHCHECK --interval=60s --timeout=10s --start-period=30s --retries=3 \
    CMD python -c "import sys, time, os; p=os.path.join('/tmp' if os.path.exists('/tmp') else os.environ.get('TEMP', '/tmp'), 'bot_alive.heartbeat'); sys.exit(0 if os.path.exists(p) and (time.time() - os.path.getmtime(p) < 90) else 1)"

# Run the 24/7 Discord Bot
CMD ["python", "bot.py"]
