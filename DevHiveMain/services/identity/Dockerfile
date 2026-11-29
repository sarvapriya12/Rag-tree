FROM python:3.12-slim

WORKDIR /workspace
COPY DevHiveMain/backend/requirements.txt DevHiveMain/backend/requirements.txt
RUN pip install --no-cache-dir -r DevHiveMain/backend/requirements.txt

COPY DevHiveMain/backend DevHiveMain/backend
COPY DevHiveMain/shared DevHiveMain/shared
COPY DevHiveMain/services/__init__.py DevHiveMain/services/__init__.py
COPY DevHiveMain/services/identity DevHiveMain/services/identity

ENV PYTHONPATH=/workspace/DevHiveMain:/workspace/DevHiveMain/shared:/workspace/DevHiveMain/backend
EXPOSE 8001
CMD ["uvicorn", "services.identity.app:app", "--host", "0.0.0.0", "--port", "8001"]
