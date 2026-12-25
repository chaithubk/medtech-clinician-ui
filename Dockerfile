FROM python:3.11-slim
WORKDIR /opt/medtech/clinician-ui
RUN pip install --no-cache-dir "paho-mqtt>=1.6,<2" "fastjsonschema>=2.18,<3"
COPY clinician_ui ./clinician_ui
COPY contracts/contract-pin.json /usr/share/medtech/contracts/contract-pin.json
COPY contracts/schemas/vitals/vitals.schema.json /usr/share/medtech/contracts/schemas/vitals/vitals.schema.json
COPY contracts/schemas/predictions/ /usr/share/medtech/contracts/schemas/predictions/
COPY contracts/schemas/alarms/ /usr/share/medtech/contracts/schemas/alarms/
ENV UI_HTTP_BIND=0.0.0.0 UI_HTTP_PORT=8080 PYTHONUNBUFFERED=1
EXPOSE 8080
USER nobody
HEALTHCHECK --interval=5s --timeout=3s --start-period=5s --retries=3 \
    CMD python3 -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=2)"
CMD ["python3", "-m", "clinician_ui"]
