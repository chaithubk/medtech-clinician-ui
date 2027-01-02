# The schemas come from medtech-telemetry-contract at the commit in contract-pin.json.
FROM python:3.11-slim AS contract
WORKDIR /contract
COPY scripts/contract_schemas.py scripts/
COPY contracts/contract-pin.json contracts/
RUN python scripts/contract_schemas.py /schemas

FROM python:3.11-slim
WORKDIR /opt/medtech/clinician-ui
# setuptools and wheel only build packages, and carry known vulnerabilities.
RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir "paho-mqtt>=1.6,<2" "fastjsonschema>=2.18,<3" \
    && pip uninstall -y setuptools wheel
COPY clinician_ui ./clinician_ui
COPY --from=contract /schemas/ /usr/share/medtech/contracts/
COPY contracts/contract-pin.json /usr/share/medtech/contracts/
ENV UI_HTTP_BIND=0.0.0.0 UI_HTTP_PORT=8080 PYTHONUNBUFFERED=1
EXPOSE 8080
USER nobody
HEALTHCHECK --interval=5s --timeout=3s --start-period=5s --retries=3 \
    CMD python3 -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=2)"
CMD ["python3", "-m", "clinician_ui"]
