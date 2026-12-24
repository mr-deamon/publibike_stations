from __future__ import annotations

import asyncio
import logging
from datetime import timedelta
from typing import Any

from aiohttp import ClientError
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import (
    DataUpdateCoordinator,
    UpdateFailed,
)

from .api import async_get_station_payload
from .const import (
    CONF_STATION_CITY,
    CONF_STATION_ID,
    CONF_STATION_NAME,
    DEFAULT_UPDATE_INTERVAL_SECONDS,
    DOMAIN,
)

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [Platform.SENSOR]


def _to_int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


class PublibikeCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    def __init__(
        self,
        hass: HomeAssistant,
        station_id: str,
        station_name: str,
        station_city: str,
    ) -> None:
        self._station_id = station_id
        self.station_name = station_name
        self.station_city = station_city
        super().__init__(
            hass,
            _LOGGER,
            name=f"PubliBike Station {station_name} ({station_city})",
            update_interval=timedelta(seconds=DEFAULT_UPDATE_INTERVAL_SECONDS),
        )

    async def _async_update_data(self) -> dict[str, Any]:
        try:
            payload = await async_get_station_payload(self.hass)
        except (asyncio.TimeoutError, ClientError) as err:
            raise UpdateFailed(f"Error communicating with PubliBike API: {err}") from err

        stations = payload.get("stationen") or []
        station = next(
            (
                item
                for item in stations
                if str(item.get("id") or "").strip() == self._station_id
            ),
            None,
        )
        if station is None:
            name_matches = [
                item
                for item in stations
                if (item.get("name") or "").strip() == self.station_name.strip()
            ]
            if len(name_matches) == 1:
                station = name_matches[0]
                self._station_id = str(station.get("id") or self._station_id)

        if station is None:
            raise UpdateFailed(f"Station not found in API response: {self._station_id}")

        bikes = _to_int(station.get("fahrzeuge_velo"))
        ebikes = _to_int(station.get("fahrzeuge_ebike"))
        if not station.get("aktiv"):
            state_name = "Inactive"
        elif _to_int(station.get("verfuegbar")) > 0:
            state_name = "Active"
        else:
            state_name = "Active (empty)"
        normalized_station = {
            "id": station.get("id") or self._station_id,
            "name": station.get("name") or self.station_name,
            "city": station.get("ort") or self.station_city,
            "address": station.get("adresse"),
            "zip": station.get("plz"),
            "latitude": station.get("lat"),
            "longitude": station.get("lon"),
            "capacity": None,
            "state": state_name,
        }

        normalized = {
            "raw": station,
            "counts": {
                "bikes": bikes,
                "ebikes": ebikes,
            },
            "station": normalized_station,
        }
        return normalized


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    entry_data = {**entry.data, **entry.options}
    station_id = str(entry_data[CONF_STATION_ID])
    station_name = entry_data.get(CONF_STATION_NAME, station_id)
    station_city = entry_data.get(CONF_STATION_CITY, "")

    coordinator = PublibikeCoordinator(hass, station_id, station_name, station_city)
    await coordinator.async_config_entry_first_refresh()

    hass.data.setdefault(DOMAIN, {})
    hass.data[DOMAIN][entry.entry_id] = coordinator

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)
    return unload_ok