FROM python:3.12.8-slim
WORKDIR /app
COPY src ./src
COPY tests ./tests
ENV PYTHONPATH=/app/src
CMD ["python", "-m", "yubi_bond"]
