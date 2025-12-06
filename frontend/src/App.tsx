import { useState, useEffect, useRef } from 'react'
import { MapContainer, TileLayer, Marker, Popup, useMap } from 'react-leaflet'
import L from 'leaflet'
import 'leaflet/dist/leaflet.css'
import './App.css'

// Fix Leaflet default marker icon issue
delete (L.Icon.Default.prototype as unknown as { _getIconUrl?: () => string })._getIconUrl
L.Icon.Default.mergeOptions({
  iconRetinaUrl: 'https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/images/marker-icon-2x.png',
  iconUrl: 'https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/images/marker-icon.png',
  shadowUrl: 'https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/images/marker-shadow.png',
})

interface Weather {
  temperature: number | null
  feels_like: number | null
  humidity: number | null
  wind_speed: number | null
  wind_direction: number | null
  weather_code: number | null
  description: string | null
  recorded_at: string | null
}

interface City {
  id: number
  name: string
  country: string
  latitude: number
  longitude: number
  timezone: string
  weather: Weather | null
}

// Weather icons based on WMO weather codes
function getWeatherEmoji(weatherCode: number | null): string {
  if (weatherCode === null) return '❓'
  
  if (weatherCode === 0) return '☀️'
  if (weatherCode <= 3) return '⛅'
  if (weatherCode <= 48) return '🌫️'
  if (weatherCode <= 57) return '🌧️'
  if (weatherCode <= 67) return '🌧️'
  if (weatherCode <= 77) return '❄️'
  if (weatherCode <= 82) return '🌧️'
  if (weatherCode <= 86) return '🌨️'
  if (weatherCode >= 95) return '⛈️'
  return '🌤️'
}

// Temperature color based on value
function getTemperatureColor(temp: number | null): string {
  if (temp === null) return '#888'
  if (temp < 0) return '#3b82f6' // blue
  if (temp < 10) return '#06b6d4' // cyan
  if (temp < 20) return '#22c55e' // green
  if (temp < 30) return '#eab308' // yellow
  if (temp < 35) return '#f97316' // orange
  return '#ef4444' // red
}

// Create custom marker icon
function createWeatherIcon(city: City): L.DivIcon {
  const temp = city.weather?.temperature
  const emoji = getWeatherEmoji(city.weather?.weather_code ?? null)
  const color = getTemperatureColor(temp)
  
  return L.divIcon({
    className: 'weather-marker',
    html: `
      <div class="weather-marker-content" style="background: ${color}">
        <span class="weather-emoji">${emoji}</span>
        <span class="weather-temp">${temp !== null ? Math.round(temp) + '°' : '?'}</span>
      </div>
    `,
    iconSize: [50, 50],
    iconAnchor: [25, 25],
  })
}

// Component to handle map animations
function MapController({ selectedCity, cities }: { selectedCity: City | null, cities: City[] }) {
  const map = useMap()
  const isAnimatingRef = useRef(false)

  useEffect(() => {
    if (selectedCity && !isAnimatingRef.current) {
      isAnimatingRef.current = true
      map.flyTo([selectedCity.latitude, selectedCity.longitude], 10, {
        duration: 2,
        easeLinearity: 0.25,
      })
      setTimeout(() => {
        isAnimatingRef.current = false
      }, 2100)
    }
  }, [selectedCity, map])

  useEffect(() => {
    if (!selectedCity && cities.length > 0) {
      // Fit to show all cities
      const bounds = L.latLngBounds(cities.map(c => [c.latitude, c.longitude]))
      map.fitBounds(bounds, { padding: [50, 50], maxZoom: 4 })
    }
  }, [cities, selectedCity, map])

  return null
}

function App() {
  const [cities, setCities] = useState<City[]>([])
  const [selectedCity, setSelectedCity] = useState<City | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [useCelsius, setUseCelsius] = useState(true)

  useEffect(() => {
    fetchCities()
    // Refresh weather data every minute
    const interval = setInterval(fetchCities, 60000)
    return () => clearInterval(interval)
  }, [])

  const fetchCities = async () => {
    try {
      const response = await fetch('/api/cities')
      if (!response.ok) throw new Error(`HTTP error! status: ${response.status}`)
      const data = await response.json()
      if (Array.isArray(data)) {
        setCities(data)
      } else if (data.error) {
        throw new Error(data.error)
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to fetch cities')
      console.error('Error fetching cities:', err)
    } finally {
      setLoading(false)
    }
  }

  const handleCityClick = (city: City) => {
    setSelectedCity(city)
  }

  const handleBackToWorld = () => {
    setSelectedCity(null)
  }

  const formatTemp = (temp: number | null): string => {
    if (temp === null) return 'N/A'
    if (useCelsius) return `${Math.round(temp)}°C`
    return `${Math.round(temp * 9/5 + 32)}°F`
  }

  const formatTime = (isoString: string | null): string => {
    if (!isoString) return 'N/A'
    return new Date(isoString).toLocaleTimeString(undefined, {
      hour: '2-digit',
      minute: '2-digit',
    })
  }

  const getWindDirection = (degrees: number | null): string => {
    if (degrees === null) return 'N/A'
    const directions = ['N', 'NE', 'E', 'SE', 'S', 'SW', 'W', 'NW']
    return directions[Math.round(degrees / 45) % 8]
  }

  return (
    <div className="app-container">
      {/* Header */}
      <header className="map-header">
        <div className="header-left">
          <h1>🌍 World Weather Map</h1>
          {selectedCity && (
            <button className="back-button" onClick={handleBackToWorld}>
              ← Back to World View
            </button>
          )}
        </div>
        <div className="header-right">
          <div className="temp-toggle">
            <button 
              className={useCelsius ? 'active' : ''} 
              onClick={() => setUseCelsius(true)}
            >
              °C
            </button>
            <button 
              className={!useCelsius ? 'active' : ''} 
              onClick={() => setUseCelsius(false)}
            >
              °F
            </button>
          </div>
          <button className="refresh-button" onClick={fetchCities} disabled={loading}>
            🔄 {loading ? 'Loading...' : 'Refresh'}
          </button>
        </div>
      </header>

      {error && (
        <div className="error-banner">
          ⚠️ {error}
          <button onClick={fetchCities}>Retry</button>
        </div>
      )}

      {/* Map */}
      <div className="map-wrapper">
        <MapContainer
          center={[20, 0]}
          zoom={2}
          className="map-container"
          zoomControl={true}
          scrollWheelZoom={true}
        >
          <TileLayer
            attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
            url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
          />
          <MapController selectedCity={selectedCity} cities={cities} />
          
          {cities.map((city) => (
            <Marker
              key={city.id}
              position={[city.latitude, city.longitude]}
              icon={createWeatherIcon(city)}
              eventHandlers={{
                click: () => handleCityClick(city),
              }}
            >
              <Popup className="city-popup" maxWidth={300}>
                <div className="popup-content">
                  <h3>{city.name}, {city.country}</h3>
                  {city.weather ? (
                    <>
                      <div className="popup-weather-main">
                        <span className="popup-emoji">{getWeatherEmoji(city.weather.weather_code)}</span>
                        <span className="popup-temp" style={{ color: getTemperatureColor(city.weather.temperature) }}>
                          {formatTemp(city.weather.temperature)}
                        </span>
                      </div>
                      <p className="popup-description">{city.weather.description}</p>
                      <div className="popup-details">
                        <div className="detail-row">
                          <span>🌡️ Feels like:</span>
                          <span>{formatTemp(city.weather.feels_like)}</span>
                        </div>
                        <div className="detail-row">
                          <span>💧 Humidity:</span>
                          <span>{city.weather.humidity !== null ? `${city.weather.humidity}%` : 'N/A'}</span>
                        </div>
                        <div className="detail-row">
                          <span>💨 Wind:</span>
                          <span>
                            {city.weather.wind_speed !== null 
                              ? `${city.weather.wind_speed} km/h ${getWindDirection(city.weather.wind_direction)}`
                              : 'N/A'}
                          </span>
                        </div>
                        <div className="detail-row">
                          <span>🕐 Updated:</span>
                          <span>{formatTime(city.weather.recorded_at)}</span>
                        </div>
                      </div>
                    </>
                  ) : (
                    <p className="no-weather">Weather data not available</p>
                  )}
                </div>
              </Popup>
            </Marker>
          ))}
        </MapContainer>
      </div>

      {/* Selected City Detail Panel */}
      {selectedCity && selectedCity.weather && (
        <div className="city-detail-panel">
          <div className="detail-header">
            <div className="detail-location">
              <h2>{selectedCity.name}</h2>
              <p>{selectedCity.country}</p>
            </div>
            <div className="detail-weather-icon">
              {getWeatherEmoji(selectedCity.weather.weather_code)}
            </div>
          </div>
          
          <div className="detail-temperature">
            <span 
              className="temp-large"
              style={{ color: getTemperatureColor(selectedCity.weather.temperature) }}
            >
              {formatTemp(selectedCity.weather.temperature)}
            </span>
            <span className="temp-description">{selectedCity.weather.description}</span>
          </div>
          
          <div className="detail-stats">
            <div className="stat">
              <span className="stat-icon">🌡️</span>
              <div className="stat-content">
                <span className="stat-label">Feels Like</span>
                <span className="stat-value">{formatTemp(selectedCity.weather.feels_like)}</span>
              </div>
            </div>
            <div className="stat">
              <span className="stat-icon">💧</span>
              <div className="stat-content">
                <span className="stat-label">Humidity</span>
                <span className="stat-value">
                  {selectedCity.weather.humidity !== null ? `${selectedCity.weather.humidity}%` : 'N/A'}
                </span>
              </div>
            </div>
            <div className="stat">
              <span className="stat-icon">💨</span>
              <div className="stat-content">
                <span className="stat-label">Wind Speed</span>
                <span className="stat-value">
                  {selectedCity.weather.wind_speed !== null 
                    ? `${selectedCity.weather.wind_speed} km/h`
                    : 'N/A'}
                </span>
              </div>
            </div>
            <div className="stat">
              <span className="stat-icon">🧭</span>
              <div className="stat-content">
                <span className="stat-label">Wind Direction</span>
                <span className="stat-value">{getWindDirection(selectedCity.weather.wind_direction)}</span>
              </div>
            </div>
          </div>
          
          <div className="detail-footer">
            <span>📍 {selectedCity.latitude.toFixed(4)}, {selectedCity.longitude.toFixed(4)}</span>
            <span>🕐 Updated: {formatTime(selectedCity.weather.recorded_at)}</span>
          </div>
        </div>
      )}

      {/* City List Sidebar */}
      <aside className="city-sidebar">
        <h3>Cities ({cities.length})</h3>
        <div className="city-list">
          {cities.map((city) => (
            <button
              key={city.id}
              className={`city-item ${selectedCity?.id === city.id ? 'selected' : ''}`}
              onClick={() => handleCityClick(city)}
            >
              <span className="city-weather-icon">{getWeatherEmoji(city.weather?.weather_code ?? null)}</span>
              <div className="city-info">
                <span className="city-name">{city.name}</span>
                <span className="city-country">{city.country}</span>
              </div>
              <span 
                className="city-temp"
                style={{ color: getTemperatureColor(city.weather?.temperature ?? null) }}
              >
                {city.weather?.temperature !== null && city.weather?.temperature !== undefined
                  ? formatTemp(city.weather.temperature)
                  : '—'}
              </span>
            </button>
          ))}
        </div>
      </aside>

      {/* Footer */}
      <footer className="map-footer">
        <span>Data from Open-Meteo API</span>
        <span>•</span>
        <span>Map © OpenStreetMap contributors</span>
        <span>•</span>
        <a href="https://aspire.dev" target="_blank" rel="noopener noreferrer">
          Powered by .NET Aspire
        </a>
      </footer>
    </div>
  )
}

export default App
