FROM python:3.12-slim
WORKDIR /demo
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY requirements.txt ./
RUN python -m pip install --disable-pip-version-check --no-cache-dir -r requirements.txt
COPY bootstrap.py verify.py ./
COPY service/ ./service/
COPY fixtures/ ./fixtures/
COPY tests/ ./tests/
COPY docs/openapi.json ./docs/openapi.json
RUN chmod -R a+rX,go-w /demo
USER 10001:10001
CMD ["python","-B","-m","uvicorn","service.main:app","--host","0.0.0.0","--port","8198","--workers","1","--no-access-log"]
