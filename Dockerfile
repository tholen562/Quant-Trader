FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
# .env, secrets/ and data/ are mounted at run time, never baked into the image
CMD ["python", "-m", "qt", "run"]
