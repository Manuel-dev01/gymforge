# Pinned by digest: every validator must execute packages on identical bytes.
FROM python:3.12-slim@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76

RUN pip install --no-cache-dir --only-binary=:all: \
        numpy==2.5.5 sympy==1.14.0 networkx==3.7 mpmath==1.3.0 \
    && pip uninstall -y pip

COPY --chmod=0444 harness.py /harness.py

# One BLAS thread: reproducible, and the harness forbids creating more.
ENV PYTHONHASHSEED=0 \
    PYTHONDONTWRITEBYTECODE=1 \
    OPENBLAS_NUM_THREADS=1 \
    OMP_NUM_THREADS=1

USER 65534:65534
WORKDIR /
# Exec form: the harness must be PID 1, which children cannot signal to death.
ENTRYPOINT ["python", "-sP", "/harness.py", "--container"]
