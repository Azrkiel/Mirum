ARG MIRUM_BASE=mirum-stage4-regressions:local
FROM ${MIRUM_BASE}
USER root
COPY scikit_fem-11.0.0-py3-none-any.whl /tmp/
COPY debian-additions.lock /tmp/
RUN echo 'cc9f2f2ab0f608f228a72f1eb53e0efb93c900991aad0ca355d9355b5034fe5f  /tmp/scikit_fem-11.0.0-py3-none-any.whl' | sha256sum -c - \
    && python -m pip install --no-index --no-deps /tmp/scikit_fem-11.0.0-py3-none-any.whl \
    && rm /tmp/scikit_fem-11.0.0-py3-none-any.whl \
    && apt-get update \
    && xargs -r apt-get install -y --no-install-recommends < /tmp/debian-additions.lock \
    && rm -rf /var/lib/apt/lists/* /tmp/debian-additions.lock
USER 10001:10001
ENV PYTHONPATH=/workspace:/workspace/backend:/usr/lib/python3/dist-packages \
    PYTHONDONTWRITEBYTECODE=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 \
    CCX_NPROC_EQUATION_SOLVER=1 CCX_NPROC_STIFFNESS=1 CCX_NPROC_RESULTS=1
