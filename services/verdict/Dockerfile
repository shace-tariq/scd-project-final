# M11 Verdict Engine. Build from the repository root:
#   docker build -f services/verdict/Dockerfile -t verdict:$(git rev-parse --short HEAD) .
FROM python:3.12.16-slim-trixie AS build
WORKDIR /build
COPY services/verdict/requirements.txt .
RUN pip install --no-cache-dir --prefix=/install -r requirements.txt
COPY libs/common /build/libs/common
RUN pip install --no-cache-dir --no-deps --prefix=/install /build/libs/common

FROM python:3.12.16-slim-trixie
# Pick up Debian security fixes released after the base image was built (keeps the CI scan green).
RUN apt-get update && apt-get upgrade -y --no-install-recommends && rm -rf /var/lib/apt/lists/*
RUN useradd --create-home --uid 10001 app
WORKDIR /app
COPY --from=build /install /usr/local
COPY services/verdict/verdict_engine ./verdict_engine
COPY config/verdict.yaml ./config/verdict.yaml
ENV VERDICT_CONFIG=/app/config/verdict.yaml PYTHONUNBUFFERED=1
USER 10001
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s CMD python -c "import urllib.request;urllib.request.urlopen('http://localhost:8000/health')"
CMD ["uvicorn", "verdict_engine.main:app", "--host", "0.0.0.0", "--port", "8000"]
