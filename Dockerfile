# Pinned by digest so every build starts from the same image; Dependabot proposes updates.
FROM python:3.15-slim@sha256:08a4c22c92b79ec821a7ad49768480039ee5b7accac3955228e75366e30abc8e

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
# No [pdf] extra: PyMuPDF is AGPL-licensed, so the published image stays Apache-2.0 only. Open PDFs fall back to HTML or the abstract.
RUN pip install --no-cache-dir ".[api]" && useradd --create-home paperbrief

USER paperbrief
WORKDIR /config
# Mount a folder holding paperbrief.yaml, profile.md and .env at /config.
ENTRYPOINT ["paperbrief"]
CMD ["run", "--config", "/config/paperbrief.yaml"]
