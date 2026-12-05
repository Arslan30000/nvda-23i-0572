FROM python:3.12-slim
WORKDIR /app
COPY requirements-mlops.txt .
RUN pip install --no-cache-dir -r requirements-mlops.txt
COPY src ./src
COPY scripts ./scripts
COPY artifacts ./artifacts
COPY data/raw/nvda.csv ./data/raw/nvda.csv
RUN mkdir -p /evidence
EXPOSE 8000
CMD ["uvicorn", "src.service:app", "--host", "0.0.0.0", "--port", "8000"]
