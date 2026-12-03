# Pinned by digest so every build starts from the same image; Dependabot proposes updates.
FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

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
