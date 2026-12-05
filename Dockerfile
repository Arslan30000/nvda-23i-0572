FROM python:3.12-slim
WORKDIR /app
COPY requirements-mlops.txt .
RUN pip install --no-cache-dir -r requirements-mlops.txt
COPY src ./src
COPY scripts ./scripts
COPY .dvc ./.dvc
COPY dvc-storage ./dvc-storage
COPY data/raw/nvda.csv.dvc ./data/raw/nvda.csv.dvc
RUN mkdir -p artifacts /evidence && dvc config core.no_scm true && dvc pull
EXPOSE 8000
CMD ["uvicorn", "src.service:app", "--host", "0.0.0.0", "--port", "8000"]
