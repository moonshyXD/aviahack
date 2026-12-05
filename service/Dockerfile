FROM python:3.12-alpine
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN apk add --no-cache poppler-utils font-dejavu tesseract-ocr tesseract-ocr-data-rus tesseract-ocr-data-eng tesseract-ocr-data-osd
COPY service/requirements.txt /tmp/service-requirements.txt
COPY requirements.txt /tmp/agent-requirements.txt
RUN pip install --no-cache-dir -r /tmp/service-requirements.txt -r /tmp/agent-requirements.txt
COPY service /app/service
COPY agent /app/agent
COPY docs/agent /app/docs/agent
USER nobody
CMD ["python", "-m", "service"]
