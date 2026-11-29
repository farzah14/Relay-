FROM python:3.12-slim
WORKDIR /app
COPY deploy/websockets-15.0.1-py3-none-any.whl /tmp/
RUN printf '%s  %s\n' f7a866fbc1e97b5c617ee4116daaa09b722101d4a3c170c787450ba409f9736f /tmp/websockets-15.0.1-py3-none-any.whl \
    | sha256sum -c - \
    && pip install --no-cache-dir --no-index --no-deps /tmp/websockets-15.0.1-py3-none-any.whl
COPY --chmod=0444 relay_service.py .
USER 65534:65534
CMD ["python", "-B", "relay_service.py", "--bind", "0.0.0.0"]
