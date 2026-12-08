# One image per service:
#   docker build --build-arg SERVICE=api|payments-svc|ledger-svc|card-network sample-app
FROM python:3.12-slim
ARG SERVICE
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY *.py ./
RUN module="$(echo "${SERVICE:?build with --build-arg SERVICE=api|payments-svc|ledger-svc|card-network}" | tr - _)" \
    && test -f "$module.py" \
    && ln -s "$module.py" main.py
USER 65534:65534
EXPOSE 8080
CMD ["python", "-u", "main.py"]
