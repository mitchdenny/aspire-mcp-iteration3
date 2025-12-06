"""
Weather Sync Service

This service fetches weather data from the Open-Meteo API for major cities
and stores it in the PostgreSQL database.
"""

import asyncio
import contextlib
import logging
import os
from datetime import datetime, timezone

import fastapi
import fastapi.responses
import httpx
import psycopg
import opentelemetry.instrumentation.fastapi as otel_fastapi
import opentelemetry.instrumentation.httpx as otel_httpx
import telemetry

# Weather code descriptions from Open-Meteo WMO codes
WEATHER_CODES = {
    0: "Clear sky",
    1: "Mainly clear",
    2: "Partly cloudy",
    3: "Overcast",
    45: "Fog",
    48: "Depositing rime fog",
    51: "Light drizzle",
    53: "Moderate drizzle",
    55: "Dense drizzle",
    56: "Light freezing drizzle",
    57: "Dense freezing drizzle",
    61: "Slight rain",
    63: "Moderate rain",
    65: "Heavy rain",
    66: "Light freezing rain",
    67: "Heavy freezing rain",
    71: "Slight snow fall",
    73: "Moderate snow fall",
    75: "Heavy snow fall",
    77: "Snow grains",
    80: "Slight rain showers",
    81: "Moderate rain showers",
    82: "Violent rain showers",
    85: "Slight snow showers",
    86: "Heavy snow showers",
    95: "Thunderstorm",
    96: "Thunderstorm with slight hail",
    99: "Thunderstorm with heavy hail",
}

logger = logging.getLogger(__name__)

# Global state
sync_in_progress = False
last_sync_time = None
http_client = None
db_connection_string = None


def get_db_connection_string():
    """Get PostgreSQL connection string from environment."""
    global db_connection_string
    if db_connection_string is None:
        # Aspire provides the connection string via WEATHER_URI environment variable
        db_connection_string = os.environ.get("WEATHER_URI")
        if not db_connection_string:
            # Try ConnectionStrings__weather format
            db_connection_string = os.environ.get("ConnectionStrings__weather")
        if db_connection_string:
            logger.info("Found database connection string")
        else:
            logger.warning("No database connection string found")
    return db_connection_string


async def get_http_client():
    """Get the HTTP client instance."""
    global http_client
    if http_client is None:
        http_client = httpx.AsyncClient(timeout=30.0)
    return http_client


async def fetch_weather_for_city(client: httpx.AsyncClient, city: dict) -> dict | None:
    """Fetch current weather data for a city from Open-Meteo API."""
    try:
        url = "https://api.open-meteo.com/v1/forecast"
        params = {
            "latitude": city["latitude"],
            "longitude": city["longitude"],
            "current": "temperature_2m,relative_humidity_2m,apparent_temperature,weather_code,wind_speed_10m,wind_direction_10m",
            "timezone": city.get("timezone", "auto"),
        }
        
        response = await client.get(url, params=params)
        response.raise_for_status()
        data = response.json()
        
        current = data.get("current", {})
        weather_code = current.get("weather_code", 0)
        
        return {
            "city_id": city["id"],
            "temperature": current.get("temperature_2m"),
            "feels_like": current.get("apparent_temperature"),
            "humidity": current.get("relative_humidity_2m"),
            "wind_speed": current.get("wind_speed_10m"),
            "wind_direction": current.get("wind_direction_10m"),
            "weather_code": weather_code,
            "description": WEATHER_CODES.get(weather_code, "Unknown"),
        }
    except Exception as e:
        logger.error(f"Error fetching weather for {city['name']}: {e}")
        return None


async def ensure_database_exists():
    """Create the weather database if it doesn't exist."""
    conn_str = get_db_connection_string()
    if not conn_str:
        logger.error("No database connection string for database creation")
        return False
    
    # Modify connection string to connect to postgres database instead of weather
    postgres_conn_str = conn_str.replace("/weather", "/postgres")
    
    try:
        async with await psycopg.AsyncConnection.connect(postgres_conn_str, autocommit=True) as conn:
            async with conn.cursor() as cur:
                # Check if database exists
                await cur.execute("SELECT 1 FROM pg_database WHERE datname = 'weather'")
                exists = await cur.fetchone()
                
                if not exists:
                    logger.info("Creating weather database...")
                    await cur.execute("CREATE DATABASE weather")
                    logger.info("Weather database created successfully")
                else:
                    logger.info("Weather database already exists")
        return True
    except Exception as e:
        logger.error(f"Error creating database: {e}")
        return False


async def ensure_schema_exists():
    """Create database schema if it doesn't exist."""
    conn_str = get_db_connection_string()
    if not conn_str:
        logger.error("No database connection string for schema creation")
        return False
    
    try:
        async with await psycopg.AsyncConnection.connect(conn_str) as conn:
            async with conn.cursor() as cur:
                # Create cities table
                await cur.execute("""
                    CREATE TABLE IF NOT EXISTS cities (
                        id SERIAL PRIMARY KEY,
                        name VARCHAR(100) NOT NULL,
                        country VARCHAR(100) NOT NULL,
                        latitude DECIMAL(9,6) NOT NULL,
                        longitude DECIMAL(9,6) NOT NULL,
                        timezone VARCHAR(50),
                        UNIQUE(name, country)
                    )
                """)
                
                # Create weather_data table
                await cur.execute("""
                    CREATE TABLE IF NOT EXISTS weather_data (
                        id SERIAL PRIMARY KEY,
                        city_id INTEGER REFERENCES cities(id) ON DELETE CASCADE,
                        temperature DECIMAL(5,2),
                        feels_like DECIMAL(5,2),
                        humidity INTEGER,
                        wind_speed DECIMAL(5,2),
                        wind_direction INTEGER,
                        weather_code INTEGER,
                        description VARCHAR(100),
                        recorded_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
                        is_current BOOLEAN DEFAULT FALSE
                    )
                """)
                
                # Create indexes
                await cur.execute("CREATE INDEX IF NOT EXISTS idx_weather_city ON weather_data(city_id)")
                await cur.execute("CREATE INDEX IF NOT EXISTS idx_weather_recorded ON weather_data(recorded_at)")
                await cur.execute("CREATE INDEX IF NOT EXISTS idx_weather_current ON weather_data(is_current) WHERE is_current = TRUE")
                
                # Insert major world cities
                await cur.execute("""
                    INSERT INTO cities (name, country, latitude, longitude, timezone) VALUES
                    ('New York', 'United States', 40.7128, -74.0060, 'America/New_York'),
                    ('Los Angeles', 'United States', 34.0522, -118.2437, 'America/Los_Angeles'),
                    ('Chicago', 'United States', 41.8781, -87.6298, 'America/Chicago'),
                    ('Houston', 'United States', 29.7604, -95.3698, 'America/Chicago'),
                    ('Miami', 'United States', 25.7617, -80.1918, 'America/New_York'),
                    ('London', 'United Kingdom', 51.5074, -0.1278, 'Europe/London'),
                    ('Paris', 'France', 48.8566, 2.3522, 'Europe/Paris'),
                    ('Berlin', 'Germany', 52.5200, 13.4050, 'Europe/Berlin'),
                    ('Rome', 'Italy', 41.9028, 12.4964, 'Europe/Rome'),
                    ('Madrid', 'Spain', 40.4168, -3.7038, 'Europe/Madrid'),
                    ('Amsterdam', 'Netherlands', 52.3676, 4.9041, 'Europe/Amsterdam'),
                    ('Vienna', 'Austria', 48.2082, 16.3738, 'Europe/Vienna'),
                    ('Tokyo', 'Japan', 35.6762, 139.6503, 'Asia/Tokyo'),
                    ('Beijing', 'China', 39.9042, 116.4074, 'Asia/Shanghai'),
                    ('Shanghai', 'China', 31.2304, 121.4737, 'Asia/Shanghai'),
                    ('Hong Kong', 'China', 22.3193, 114.1694, 'Asia/Hong_Kong'),
                    ('Singapore', 'Singapore', 1.3521, 103.8198, 'Asia/Singapore'),
                    ('Seoul', 'South Korea', 37.5665, 126.9780, 'Asia/Seoul'),
                    ('Mumbai', 'India', 19.0760, 72.8777, 'Asia/Kolkata'),
                    ('Delhi', 'India', 28.6139, 77.2090, 'Asia/Kolkata'),
                    ('Bangkok', 'Thailand', 13.7563, 100.5018, 'Asia/Bangkok'),
                    ('Sydney', 'Australia', -33.8688, 151.2093, 'Australia/Sydney'),
                    ('Melbourne', 'Australia', -37.8136, 144.9631, 'Australia/Melbourne'),
                    ('Auckland', 'New Zealand', -36.8485, 174.7633, 'Pacific/Auckland'),
                    ('Dubai', 'United Arab Emirates', 25.2048, 55.2708, 'Asia/Dubai'),
                    ('Istanbul', 'Turkey', 41.0082, 28.9784, 'Europe/Istanbul'),
                    ('Moscow', 'Russia', 55.7558, 37.6173, 'Europe/Moscow'),
                    ('Cairo', 'Egypt', 30.0444, 31.2357, 'Africa/Cairo'),
                    ('Cape Town', 'South Africa', -33.9249, 18.4241, 'Africa/Johannesburg'),
                    ('Lagos', 'Nigeria', 6.5244, 3.3792, 'Africa/Lagos'),
                    ('Nairobi', 'Kenya', -1.2921, 36.8219, 'Africa/Nairobi'),
                    ('São Paulo', 'Brazil', -23.5505, -46.6333, 'America/Sao_Paulo'),
                    ('Rio de Janeiro', 'Brazil', -22.9068, -43.1729, 'America/Sao_Paulo'),
                    ('Buenos Aires', 'Argentina', -34.6037, -58.3816, 'America/Argentina/Buenos_Aires'),
                    ('Mexico City', 'Mexico', 19.4326, -99.1332, 'America/Mexico_City'),
                    ('Toronto', 'Canada', 43.6532, -79.3832, 'America/Toronto'),
                    ('Vancouver', 'Canada', 49.2827, -123.1207, 'America/Vancouver'),
                    ('Stockholm', 'Sweden', 59.3293, 18.0686, 'Europe/Stockholm'),
                    ('Oslo', 'Norway', 59.9139, 10.7522, 'Europe/Oslo'),
                    ('Copenhagen', 'Denmark', 55.6761, 12.5683, 'Europe/Copenhagen')
                    ON CONFLICT (name, country) DO NOTHING
                """)
                
            await conn.commit()
        logger.info("Database schema ensured successfully")
        return True
    except Exception as e:
        logger.error(f"Error creating schema: {e}")
        return False


async def sync_weather_data():
    """Sync weather data for all cities."""
    global sync_in_progress, last_sync_time
    
    if sync_in_progress:
        logger.info("Sync already in progress, skipping")
        return {"status": "skipped", "reason": "sync_in_progress"}
    
    conn_str = get_db_connection_string()
    if not conn_str:
        logger.error("No database connection string available")
        return {"status": "error", "reason": "no_database_connection"}
    
    sync_in_progress = True
    cities_updated = 0
    cities_failed = 0
    
    try:
        client = await get_http_client()
        
        async with await psycopg.AsyncConnection.connect(conn_str) as conn:
            # Fetch all cities
            async with conn.cursor() as cur:
                await cur.execute("SELECT id, name, country, latitude, longitude, timezone FROM cities")
                rows = await cur.fetchall()
                cities = [
                    {
                        "id": row[0],
                        "name": row[1],
                        "country": row[2],
                        "latitude": float(row[3]),
                        "longitude": float(row[4]),
                        "timezone": row[5],
                    }
                    for row in rows
                ]
            
            logger.info(f"Found {len(cities)} cities to sync")
            
            # Fetch weather for each city with rate limiting
            for city in cities:
                weather = await fetch_weather_for_city(client, city)
                
                if weather:
                    async with conn.cursor() as cur:
                        # Mark old current weather as not current
                        await cur.execute(
                            "UPDATE weather_data SET is_current = FALSE WHERE city_id = %s AND is_current = TRUE",
                            (city["id"],)
                        )
                        
                        # Insert new weather data
                        await cur.execute(
                            """
                            INSERT INTO weather_data 
                            (city_id, temperature, feels_like, humidity, wind_speed, wind_direction, weather_code, description, is_current, recorded_at)
                            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, TRUE, %s)
                            """,
                            (
                                weather["city_id"],
                                weather["temperature"],
                                weather["feels_like"],
                                weather["humidity"],
                                weather["wind_speed"],
                                weather["wind_direction"],
                                weather["weather_code"],
                                weather["description"],
                                datetime.now(timezone.utc),
                            )
                        )
                    await conn.commit()
                    cities_updated += 1
                    logger.info(f"Updated weather for {city['name']}, {city['country']}")
                else:
                    cities_failed += 1
                
                # Rate limiting: wait 100ms between requests to be nice to the API
                await asyncio.sleep(0.1)
            
            last_sync_time = datetime.now(timezone.utc)
            logger.info(f"Weather sync complete: {cities_updated} updated, {cities_failed} failed")
            
            return {
                "status": "success",
                "cities_updated": cities_updated,
                "cities_failed": cities_failed,
                "sync_time": last_sync_time.isoformat(),
            }
            
    except Exception as e:
        logger.error(f"Error during weather sync: {e}")
        return {"status": "error", "reason": str(e)}
    finally:
        sync_in_progress = False


@contextlib.asynccontextmanager
async def lifespan(app):
    """Application lifespan handler."""
    telemetry.configure_opentelemetry()
    
    # Wait for database to be ready
    logger.info("Waiting for postgres to be ready...")
    await asyncio.sleep(3)
    
    # First ensure the database exists (retry a few times if needed)
    for attempt in range(10):
        logger.info(f"Ensuring database exists (attempt {attempt + 1})...")
        if await ensure_database_exists():
            break
        await asyncio.sleep(2)
    else:
        logger.error("Failed to create database after 10 attempts")
    
    # Then ensure schema exists (retry a few times if needed)
    for attempt in range(5):
        logger.info(f"Ensuring database schema exists (attempt {attempt + 1})...")
        if await ensure_schema_exists():
            break
        await asyncio.sleep(2)
    else:
        logger.error("Failed to create database schema after 5 attempts")
    
    # Initial sync
    logger.info("Starting initial weather sync...")
    await sync_weather_data()
    
    # Start background sync task
    async def background_sync():
        while True:
            await asyncio.sleep(300)  # Sync every 5 minutes
            logger.info("Starting scheduled weather sync...")
            await sync_weather_data()
    
    task = asyncio.create_task(background_sync())
    
    yield
    
    # Cleanup
    task.cancel()
    global http_client
    if http_client:
        await http_client.aclose()


app = fastapi.FastAPI(lifespan=lifespan)
otel_fastapi.FastAPIInstrumentor.instrument_app(app, exclude_spans=["send"])
otel_httpx.HTTPXClientInstrumentor().instrument()


@app.get("/health", response_class=fastapi.responses.PlainTextResponse)
async def health_check():
    """Health check endpoint."""
    conn_str = get_db_connection_string()
    if conn_str:
        try:
            async with await psycopg.AsyncConnection.connect(conn_str) as conn:
                async with conn.cursor() as cur:
                    await cur.execute("SELECT 1")
            return "Healthy"
        except Exception as e:
            logger.error(f"Health check failed: {e}")
            return fastapi.responses.PlainTextResponse("Unhealthy", status_code=503)
    return "Healthy"


@app.get("/api/sync")
async def trigger_sync():
    """Trigger a manual weather sync."""
    result = await sync_weather_data()
    return result


@app.get("/api/status")
async def get_status():
    """Get sync status."""
    return {
        "sync_in_progress": sync_in_progress,
        "last_sync_time": last_sync_time.isoformat() if last_sync_time else None,
    }


@app.get("/")
async def root():
    """Root endpoint."""
    return {"service": "weather-sync", "status": "running"}
