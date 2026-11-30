# Build from the repository root.
FROM python:3.10-slim-bookworm@sha256:5be5aaecb962a41567bc8041f1e9e3432cb085b037fe057f9a562630b2e4b370
COPY chatgpt_connection/requirements.lock /tmp/requirements.lock
RUN --mount=type=secret,id=mirum_ca PIP_CERT=/run/secrets/mirum_ca python -m pip install --no-cache-dir --only-binary=:all: --require-hashes --no-deps -r /tmp/requirements.lock \
    && python -m pip check \
    && groupadd --gid 10001 appuser \
    && useradd --uid 10001 --gid 10001 --no-create-home --home-dir /tmp --shell /usr/sbin/nologin appuser \
    && install -d -o 10001 -g 10001 -m 0700 /var/lib/mirum-chatgpt
COPY chatgpt_connection/*.py /app/chatgpt_connection/
RUN chmod -R a+rX /app
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1
USER 10001:10001
CMD ["python", "-m", "chatgpt_connection.server"]
