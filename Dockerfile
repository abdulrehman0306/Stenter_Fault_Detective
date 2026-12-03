# Image for the Python programs: the machine twin (Stage 2) and the OPC UA gateway (Stage 4).
# Both services use this image; docker-compose.yml picks the program.
FROM python:3.14.6-slim

# Print log lines at once instead of keeping them in a buffer.
ENV PYTHONUNBUFFERED=1

WORKDIR /app

# Packages first, in their own layer, so code changes do not reinstall them.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY settings.py .
COPY twin ./twin
COPY plc ./plc
COPY gateway ./gateway

CMD ["python", "-m", "twin.field_server"]
