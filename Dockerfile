FROM python:3.13-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    APP_ENV=production ENABLE_DEV_AUTH=0 REPOSITORY_BACKEND=hybrid \
    DISTANCE_METHOD=walking_network REAL_CATALOG_PATH=/assets/restaurants_real.json \
    WALKING_NETWORK_PATH=/assets/default-walk.compact.json

WORKDIR /app
COPY requirements.txt requirements-routing-runtime.txt ./
RUN python -m pip install --no-cache-dir -r requirements.txt -r requirements-routing-runtime.txt
COPY main.py api_errors.py api_schemas.py config.py dependencies.py schemas.py ./
COPY repositories/ ./repositories/
COPY routers/ ./routers/
COPY services/ ./services/
COPY frontend/ ./frontend/
COPY data/excluded_restaurants.json ./data/excluded_restaurants.json
# Private runtime assets. Uploaded from the local build context, never from Git.
COPY data/routing/production-restaurant-enrichment/ai-merged/restaurants_real.json /assets/restaurants_real.json
COPY data/routing/direction-validation/default-walk.compact.json /assets/default-walk.compact.json
RUN chmod 0444 /assets/restaurants_real.json /assets/default-walk.compact.json
USER 10001:10001
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
