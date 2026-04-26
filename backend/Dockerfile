FROM python:3.12-slim

# system deps for GeoDjango / GDAL / PROJ / Postgres client
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential gcc g++ \
    gdal-bin libgdal-dev \
    proj-bin libproj-dev \
    libpq-dev \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
# start dev server (migrations can run later from compose)
CMD ["python", "manage.py", "runserver", "0.0.0.0:8000"]
