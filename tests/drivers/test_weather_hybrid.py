"""
Unit tests for the Hybrid Weather Driver (METAR live station + Open-Meteo forecast).
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from smarthome.drivers.weather.open_meteo import OpenMeteoWeatherDevice


def test_hybrid_weather_uses_nearest_physical_station():
    # Generic synthetic coordinates
    dev = OpenMeteoWeatherDevice(
        device_id="weather_outdoor",
        name="Outdoor Weather",
        latitude=10.0,
        longitude=20.0,
    )

    open_meteo_mock = {
        "current": {"temperature_2m": 7.2, "relative_humidity_2m": 88.0},
        "hourly": {"temperature_2m": [7.0, 6.8, 6.5, 6.0, 5.5]},
    }

    # Two physical stations: Station FAR1 (~150km away) and Station NEAR (~15km away)
    aviation_mock = [
        {
            "icaoId": "FAR1",
            "lat": 11.5,
            "lon": 21.5,
            "temp": 4.0,
            "dewp": 3.0,
        },
        {
            "icaoId": "NEAR",
            "lat": 10.1,
            "lon": 20.1,
            "temp": 2.0,
            "dewp": 2.0,
        },
    ]

    def mock_requests_get(url: str, *args, **kwargs):
        mock_resp = MagicMock()
        mock_resp.ok = True
        mock_resp.status_code = 200
        if "api.open-meteo.com" in url:
            mock_resp.json.return_value = open_meteo_mock
        elif "aviationweather.gov" in url:
            mock_resp.json.return_value = aviation_mock
        return mock_resp

    with patch("requests.get", side_effect=mock_requests_get):
        ok = dev.refresh(force=True)
        assert ok is True

    # Real physical ground temperature from closest station (NEAR) must override model
    assert dev.temperature_celsius == 2.0
    assert dev.humidity_percent == 100.0  # dew point 2.0 at temp 2.0 is 100% RH
    assert dev.station_source == "Physical (NEAR)"
    assert dev.status_flags == ("Physical (NEAR)",)

    # Near-term forecast is anchored to the live METAR offset (2.0 - 7.2 = -5.2°C, decaying over 6h)
    # and min_forecast_temperature(12) never exceeds current observed temp.
    assert dev.hourly_temperature_forecast_celsius == (1.8, 2.5, 3.0, 3.4, 3.8)
    assert dev.min_forecast_temperature(12) == 1.8


def test_metar_bias_anchoring_decays_to_raw_model_after_six_hours():
    dev = OpenMeteoWeatherDevice(
        device_id="weather_outdoor",
        name="Outdoor Weather",
        latitude=0.0,
        longitude=0.0,
    )

    # Model thinks it is 6.2°C rising to 9.0°C, while METAR measures 0.0°C (local frost/fog).
    open_meteo_mock = {
        "current": {"temperature_2m": 6.2, "relative_humidity_2m": 85.0},
        "hourly": {"temperature_2m": [6.2, 6.8, 7.6, 7.8, 8.0, 8.4, 8.8, 9.0]},
    }
    aviation_mock = [
        {"icaoId": "NEAR", "lat": 0.05, "lon": 0.05, "temp": 0.0, "dewp": 0.0},
    ]

    def mock_requests_get(url: str, *args, **kwargs):
        mock_resp = MagicMock()
        mock_resp.ok = True
        mock_resp.status_code = 200
        mock_resp.json.return_value = (
            open_meteo_mock if "api.open-meteo.com" in url else aviation_mock
        )
        return mock_resp

    with patch("requests.get", side_effect=mock_requests_get):
        assert dev.refresh(force=True) is True

    hourly = dev.hourly_temperature_forecast_celsius
    # Hour 0 anchored to 0.0°C; hours 6+ unshifted (8.8°C, 9.0°C)
    assert hourly[0] == 0.0
    assert hourly[3] == 4.7
    assert hourly[6] == 8.8
    assert hourly[7] == 9.0
    # 12h min is clamped to at most the live observed temperature (0.0°C)
    assert dev.min_forecast_temperature(12) == 0.0


def test_hybrid_weather_falls_back_to_open_meteo_when_metar_fails():
    dev = OpenMeteoWeatherDevice(
        device_id="weather_outdoor",
        name="Outdoor Weather",
        latitude=0.0,
        longitude=0.0,
    )

    open_meteo_mock = {
        "current": {"temperature_2m": 12.5, "relative_humidity_2m": 65.0},
        "hourly": {"temperature_2m": [12.0, 11.5, 11.0]},
    }

    def mock_requests_get(url: str, *args, **kwargs):
        mock_resp = MagicMock()
        if "api.open-meteo.com" in url:
            mock_resp.ok = True
            mock_resp.status_code = 200
            mock_resp.json.return_value = open_meteo_mock
            return mock_resp
        else:
            # Aviation weather fails (e.g. 500 error or network issue)
            mock_resp.ok = False
            mock_resp.status_code = 500
            return mock_resp

    with patch("requests.get", side_effect=mock_requests_get):
        ok = dev.refresh(force=True)
        assert ok is True

    # Falls back gracefully to Open-Meteo model values
    assert dev.temperature_celsius == 12.5
    assert dev.humidity_percent == 65.0
    assert dev.station_source == "Open-Meteo Model"
    assert dev.status_flags == ("Open-Meteo Model",)
    assert dev.min_forecast_temperature(3) == 11.0


def test_hybrid_weather_uses_metar_when_open_meteo_fails():
    dev = OpenMeteoWeatherDevice(
        device_id="weather_outdoor",
        name="Outdoor Weather",
        latitude=0.0,
        longitude=0.0,
    )

    aviation_mock = [
        {
            "icaoId": "NEAR",
            "lat": 0.1,
            "lon": 0.1,
            "temp": 3.5,
            "dewp": 1.5,
        }
    ]

    def mock_requests_get(url: str, *args, **kwargs):
        mock_resp = MagicMock()
        if "api.open-meteo.com" in url:
            raise ConnectionError("Open-Meteo down")
        mock_resp.ok = True
        mock_resp.status_code = 200
        mock_resp.json.return_value = aviation_mock
        return mock_resp

    with patch("requests.get", side_effect=mock_requests_get):
        ok = dev.refresh(force=True)
        assert ok is True

    assert dev.is_online is True
    assert dev.temperature_celsius == 3.5
    assert dev.station_source == "Physical (NEAR)"
    assert dev.humidity_percent is not None
    assert dev.min_forecast_temperature(12) is None


def test_hybrid_weather_both_fail_and_update_location():
    dev = OpenMeteoWeatherDevice(
        device_id="weather_outdoor",
        name="Outdoor Weather",
        latitude=0.0,
        longitude=0.0,
    )

    def mock_fail(url: str, *args, **kwargs):
        mock_resp = MagicMock()
        mock_resp.ok = True
        mock_resp.status_code = 200
        # Open-Meteo returns payload without current temp/rh, aviation returns empty
        mock_resp.json.return_value = {} if "open-meteo" in url else []
        return mock_resp

    dev._is_online = True
    with patch("requests.get", side_effect=mock_fail):
        ok = dev.refresh(force=True)
        assert ok is False
    assert dev.is_online is False

    assert dev.update_location(10.0, 20.0, "Weather Station (New City)") is True
    assert dev.update_location(10.0, 20.0, "Weather Station (New City)") is False
