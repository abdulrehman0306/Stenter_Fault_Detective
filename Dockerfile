# Image for the Python programs (Stage 2: the machine twin).
FROM python:3.14.6-slim

# Print log lines at once instead of keeping them in a buffer.
ENV PYTHONUNBUFFERED=1

WORKDIR /app

# Packages first, in their own layer, so code changes do not reinstall them.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY settings.py .
COPY twin ./twin

CMD ["python", "-m", "twin.field_server"]
