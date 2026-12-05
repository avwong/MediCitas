FROM python:3.11-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY extract/requirements.txt /app/extract/requirements.txt
RUN pip install --no-cache-dir -r extract/requirements.txt \
    && useradd --uid 10001 --create-home extractor \
    && mkdir /data && chown extractor:extractor /data
COPY extract /app/extract
USER extractor
ENTRYPOINT ["python", "-m", "extract"]
CMD ["run"]
