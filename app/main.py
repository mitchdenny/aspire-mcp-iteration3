import contextlib
import datetime
import json
import logging
import os
import random

import fastapi
import fastapi.responses
import fastapi.staticfiles
import opentelemetry.instrumentation.fastapi as otel_fastapi
import opentelemetry.instrumentation.redis as otel_redis
import redis
import psycopg
import telemetry


@contextlib.asynccontextmanager
async def lifespan(app):
    telemetry.configure_opentelemetry()
    yield


app = fastapi.FastAPI(lifespan=lifespan)
otel_fastapi.FastAPIInstrumentor.instrument_app(app, exclude_spans=["send"])

# Create a global to store the Redis client.
redis_client = None
otel_redis.RedisInstrumentor().instrument()

logger = logging.getLogger(__name__)


def get_redis_client():
    """Get the Redis client instance."""
    global redis_client
    if redis_client is None:
        if cache_uri := os.environ.get("CACHE_URI"):
            try:
                redis_client = redis.from_url(
                    cache_uri,
                    socket_connect_timeout=5,
                    socket_timeout=5,
                    decode_responses=True,
                )
            except Exception as e:
                logger.warning(f"Failed to connect to Redis: {e}")
                redis_client = None
        else:
            logger.info(
                "No CACHE_URI environment variable found, Redis caching disabled"
            )
    return redis_client


def get_db_connection_string():
    """Get PostgreSQL connection string from environment."""
    # Aspire provides the connection string via WEATHER_URI environment variable
    conn_str = os.environ.get("WEATHER_URI")
    if not conn_str:
        # Try ConnectionStrings__weather format
        conn_str = os.environ.get("ConnectionStrings__weather")
    return conn_str


if not os.path.exists("static"):
    @app.get("/", response_class=fastapi.responses.HTMLResponse)
    async def root():
        """Root endpoint."""
        return "Weather API service is running. Navigate to <a href='/api/cities'>/api/cities</a> to see available cities."


@app.get("/api/cities")
async def get_cities(redis_client=fastapi.Depends(get_redis_client)):
    """Get all cities with their current weather data."""
    cache_key = "cities_weather"
    cache_ttl = 30  # 30 seconds cache duration

    # Try to get data from cache
    if redis_client:
        try:
            cached_data = redis_client.get(cache_key)
            if cached_data:
                logger.info("Returning cached cities weather data")
                return json.loads(cached_data)
        except Exception as e:
            logger.warning(f"Redis cache read error: {e}")

    conn_str = get_db_connection_string()
    if not conn_str:
        logger.error("No database connection string available")
        return {"error": "Database not configured"}

    try:
        with psycopg.connect(conn_str) as conn:
            with conn.cursor() as cur:
                cur.execute("""
                    SELECT 
                        c.id, c.name, c.country, c.latitude, c.longitude, c.timezone,
                        w.temperature, w.feels_like, w.humidity, w.wind_speed, 
                        w.wind_direction, w.weather_code, w.description, w.recorded_at
                    FROM cities c
                    LEFT JOIN weather_data w ON c.id = w.city_id AND w.is_current = TRUE
                    ORDER BY c.name
                """)
                rows = cur.fetchall()
                
                cities = []
                for row in rows:
                    city = {
                        "id": row[0],
                        "name": row[1],
                        "country": row[2],
                        "latitude": float(row[3]),
                        "longitude": float(row[4]),
                        "timezone": row[5],
                        "weather": None
                    }
                    
                    if row[6] is not None:  # Has weather data
                        city["weather"] = {
                            "temperature": float(row[6]) if row[6] else None,
                            "feels_like": float(row[7]) if row[7] else None,
                            "humidity": row[8],
                            "wind_speed": float(row[9]) if row[9] else None,
                            "wind_direction": row[10],
                            "weather_code": row[11],
                            "description": row[12],
                            "recorded_at": row[13].isoformat() if row[13] else None
                        }
                    
                    cities.append(city)
        
        # Cache the data
        if redis_client:
            try:
                redis_client.setex(cache_key, cache_ttl, json.dumps(cities))
            except Exception as e:
                logger.warning(f"Redis cache write error: {e}")
        
        return cities
        
    except Exception as e:
        logger.error(f"Database error: {e}")
        return {"error": str(e)}


@app.get("/api/cities/{city_id}")
async def get_city(city_id: int, redis_client=fastapi.Depends(get_redis_client)):
    """Get a specific city with its weather data."""
    cache_key = f"city_{city_id}"
    cache_ttl = 30

    if redis_client:
        try:
            cached_data = redis_client.get(cache_key)
            if cached_data:
                return json.loads(cached_data)
        except Exception as e:
            logger.warning(f"Redis cache read error: {e}")

    conn_str = get_db_connection_string()
    if not conn_str:
        return {"error": "Database not configured"}

    try:
        with psycopg.connect(conn_str) as conn:
            with conn.cursor() as cur:
                cur.execute("""
                    SELECT 
                        c.id, c.name, c.country, c.latitude, c.longitude, c.timezone,
                        w.temperature, w.feels_like, w.humidity, w.wind_speed, 
                        w.wind_direction, w.weather_code, w.description, w.recorded_at
                    FROM cities c
                    LEFT JOIN weather_data w ON c.id = w.city_id AND w.is_current = TRUE
                    WHERE c.id = %s
                """, (city_id,))
                row = cur.fetchone()
                
                if not row:
                    raise fastapi.HTTPException(status_code=404, detail="City not found")
                
                city = {
                    "id": row[0],
                    "name": row[1],
                    "country": row[2],
                    "latitude": float(row[3]),
                    "longitude": float(row[4]),
                    "timezone": row[5],
                    "weather": None
                }
                
                if row[6] is not None:
                    city["weather"] = {
                        "temperature": float(row[6]) if row[6] else None,
                        "feels_like": float(row[7]) if row[7] else None,
                        "humidity": row[8],
                        "wind_speed": float(row[9]) if row[9] else None,
                        "wind_direction": row[10],
                        "weather_code": row[11],
                        "description": row[12],
                        "recorded_at": row[13].isoformat() if row[13] else None
                    }
        
        if redis_client:
            try:
                redis_client.setex(cache_key, cache_ttl, json.dumps(city))
            except Exception as e:
                logger.warning(f"Redis cache write error: {e}")
        
        return city
        
    except fastapi.HTTPException:
        raise
    except Exception as e:
        logger.error(f"Database error: {e}")
        return {"error": str(e)}


@app.get("/api/weatherforecast")
async def weather_forecast(redis_client=fastapi.Depends(get_redis_client)):
    """Weather forecast endpoint - legacy endpoint for compatibility."""
    cache_key = "weatherforecast"
    cache_ttl = 5  # 5 seconds cache duration

    # Try to get data from cache.
    if redis_client:
        try:
            cached_data = redis_client.get(cache_key)
            if cached_data:
                logger.info("Returning cached weather forecast data")
                return json.loads(cached_data)
        except Exception as e:
            logger.warning(f"Redis cache read error: {e}")

    # Generate fresh data if not in cache or cache unavailable.
    summaries = [
        "Freezing",
        "Bracing",
        "Chilly",
        "Cool",
        "Mild",
        "Warm",
        "Balmy",
        "Hot",
        "Sweltering",
        "Scorching",
    ]

    forecast = []
    for index in range(1, 6):  # Range 1 to 5 (inclusive)
        temp_c = random.randint(-20, 55)
        forecast_date = datetime.datetime.now() + datetime.timedelta(days=index)
        forecast_item = {
            "date": forecast_date.isoformat(),
            "temperatureC": temp_c,
            "temperatureF": int(temp_c * 9 / 5) + 32,
            "summary": random.choice(summaries),
        }
        forecast.append(forecast_item)

    # Cache the data
    if redis_client:
        try:
            redis_client.setex(cache_key, cache_ttl, json.dumps(forecast))
        except Exception as e:
            logger.warning(f"Redis cache write error: {e}")

    return forecast


@app.get("/health", response_class=fastapi.responses.PlainTextResponse)
async def health_check(redis_client=fastapi.Depends(get_redis_client)):
    """Health check endpoint."""
    if redis_client:
        redis_client.ping()
    
    # Also check database connection
    conn_str = get_db_connection_string()
    if conn_str:
        try:
            with psycopg.connect(conn_str) as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT 1")
        except Exception as e:
            logger.error(f"Database health check failed: {e}")
            return fastapi.responses.PlainTextResponse("Unhealthy", status_code=503)
    
    return "Healthy"


# Serve static files directly from root, if the "static" directory exists
if os.path.exists("static"):
    app.mount(
        "/",
        fastapi.staticfiles.StaticFiles(directory="static", html=True),
        name="static"
    )
