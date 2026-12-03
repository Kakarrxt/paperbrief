FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
RUN pip install --no-cache-dir ".[api,pdf]" && useradd --create-home paperbrief

USER paperbrief
WORKDIR /config
# Mount a folder holding paperbrief.yaml, profile.md and .env at /config.
ENTRYPOINT ["paperbrief"]
CMD ["run", "--config", "/config/paperbrief.yaml"]
