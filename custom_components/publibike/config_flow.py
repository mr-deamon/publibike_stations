from __future__ import annotations

from typing import Any, Dict, List, Optional

import aiohttp
import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import HomeAssistant, callback
from homeassistant.data_entry_flow import FlowResult

from .api import async_get_station_payload
from .const import (
    CONF_STATION_CITY,
    CONF_STATION_DETAILS_URL,
    CONF_STATION_ID,
    CONF_STATION_NAME,
    DOMAIN,
)


async def _fetch_all_stations(hass: HomeAssistant) -> List[Dict[str, Any]]:
    payload = await async_get_station_payload(hass)

    stations: List[Dict[str, Any]] = []
    for item in payload.get("stationen") or []:
        station_id = str(item.get("id") or "").strip()
        if not station_id:
            continue
        stations.append(
            {
                "id": station_id,
                "name": (item.get("name") or "").strip() or station_id,
                "address": (item.get("adresse") or "").strip(),
                "city": (item.get("ort") or "").strip(),
                "details_url": None,
            }
        )

    return stations


def _entry_title(station: Dict[str, Any]) -> str:
    name = (station.get("name") or "").strip() or str(station.get("id") or "")
    city = (station.get("city") or "").strip()
    if city:
        return f"{name} ({city})"
    return name


def _station_is_configured(
    hass: HomeAssistant,
    station: Dict[str, Any],
    exclude_entry_id: str | None = None,
) -> bool:
    station_id = str(station["id"])
    station_name = (station.get("name") or "").strip()
    for entry in hass.config_entries.async_entries(DOMAIN):
        if entry.entry_id == exclude_entry_id:
            continue
        entry_data = {**entry.data, **entry.options}
        if str(entry_data.get(CONF_STATION_ID, "")) == station_id:
            return True
        if station_name and (entry_data.get(CONF_STATION_NAME) or "").strip() == station_name:
            return True
    return False


def _search_matches(stations: List[Dict[str, Any]], query: str) -> List[Dict[str, Any]]:
    q = query.strip().casefold()
    if not q:
        return []
    # Prioritize exact name match, then substring in name/address/city
    exact = [s for s in stations if (s.get("name") or "").strip().casefold() == q]
    if exact:
        return exact
    return [
        s
        for s in stations
        if q in (s.get("name") or "").casefold()
        or q in (s.get("address") or "").casefold()
        or q in (s.get("city") or "").casefold()
    ]


class PublibikeConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self._matches: List[Dict[str, Any]] = []
        self._last_query: str | None = None

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> PublibikeOptionsFlowHandler:
        return PublibikeOptionsFlowHandler()

    async def async_step_user(self, user_input: Optional[Dict[str, Any]] = None) -> FlowResult:
        errors: Dict[str, str] = {}

        if user_input is not None:
            query = user_input["station_name"]
            self._last_query = query
            try:
                stations = await _fetch_all_stations(self.hass)
            except aiohttp.ClientError:
                errors["base"] = "cannot_connect"
            else:
                matches = _search_matches(stations, query)
                if not matches:
                    errors["base"] = "no_stations_found"
                elif len(matches) == 1:
                    station = matches[0]
                    if _station_is_configured(self.hass, station):
                        return self.async_abort(reason="already_configured")
                    title = _entry_title(station)
                    return self.async_create_entry(
                        title=title,
                        data={
                            CONF_STATION_ID: station["id"],
                            CONF_STATION_NAME: station.get("name") or str(station["id"]),
                            CONF_STATION_CITY: station.get("city") or "",
                            CONF_STATION_DETAILS_URL: station.get("details_url"),
                        },
                    )
                else:
                    # Multiple matches, go to selection step
                    self._matches = matches
                    return await self.async_step_select_station()

        schema = vol.Schema(
            {
                vol.Required(
                    "station_name",
                    default=self._last_query or "",
                ): str
            }
        )
        return self.async_show_form(
            step_id="user",
            data_schema=schema,
            errors=errors,
            description_placeholders={},
        )

    async def async_step_select_station(self, user_input: Optional[Dict[str, Any]] = None) -> FlowResult:
        # Build user-friendly option labels mapped to IDs
        options_map: Dict[str, str] = {}
        for s in self._matches:
            sid = str(s.get("id"))
            city = (s.get("city") or "").strip()
            name = (s.get("name") or "").strip() or sid
            label = f"{name} — {city} (#{sid})" if city else f"{name} (#{sid})"
            options_map[label] = sid

        if user_input is not None:
            chosen_label = user_input["station_id"]
            chosen_key = options_map.get(chosen_label)
            station = next(
                (
                    s
                    for s in self._matches
                    if str(s.get("id")) == chosen_key
                ),
                None,
            )
            if station is None:
                # go back to search if something went wrong
                return await self.async_step_user()
            if _station_is_configured(self.hass, station):
                return self.async_abort(reason="already_configured")
            title = _entry_title(station)
            return self.async_create_entry(
                title=title,
                data={
                    CONF_STATION_ID: station["id"],
                    CONF_STATION_NAME: station.get("name") or str(station["id"]),
                    CONF_STATION_CITY: station.get("city") or "",
                    CONF_STATION_DETAILS_URL: station.get("details_url"),
                },
            )

        data_schema = vol.Schema(
            {
                # Use vol.In for a widely-supported dropdown
                vol.Required("station_id"): vol.In(list(options_map.keys()))
            }
        )
        return self.async_show_form(step_id="select_station", data_schema=data_schema)

    async def async_step_import(self, user_input: Dict[str, Any]) -> FlowResult:
        # Not used; no YAML import
        return await self.async_step_user()


class PublibikeOptionsFlowHandler(config_entries.OptionsFlowWithReload):
    def __init__(self) -> None:
        self._matches: List[Dict[str, Any]] = []
        self._last_query: str | None = None

    async def async_step_init(self, user_input: Optional[Dict[str, Any]] = None) -> FlowResult:
        return await self.async_step_search()

    async def async_step_search(self, user_input: Optional[Dict[str, Any]] = None) -> FlowResult:
        errors: Dict[str, str] = {}
        if user_input is not None:
            query = user_input["station_name"]
            self._last_query = query
            try:
                stations = await _fetch_all_stations(self.hass)
            except aiohttp.ClientError:
                errors["base"] = "cannot_connect"
            else:
                matches = _search_matches(stations, query)
                if not matches:
                    errors["base"] = "no_stations_found"
                elif len(matches) == 1:
                    return await self._finish_with_station(matches[0])
                else:
                    self._matches = matches
                    return await self.async_step_pick()

        schema = vol.Schema(
            {vol.Required("station_name", default=self._last_query or ""): str}
        )
        return self.async_show_form(step_id="search", data_schema=schema, errors=errors)

    async def async_step_pick(self, user_input: Optional[Dict[str, Any]] = None) -> FlowResult:
        # Build user-friendly option labels mapped to IDs
        options_map: Dict[str, str] = {}
        for s in self._matches:
            sid = str(s.get("id"))
            city = (s.get("city") or "").strip()
            name = (s.get("name") or "").strip() or sid
            label = f"{name} — {city} (#{sid})" if city else f"{name} (#{sid})"
            options_map[label] = sid

        if user_input is not None:
            label = user_input["station_id"]
            station_key = options_map.get(label)
            station = next(
                (
                    s
                    for s in self._matches
                    if str(s.get("id")) == station_key
                ),
                None,
            )
            if station:
                return await self._finish_with_station(station)
            return await self.async_step_search()

        schema = vol.Schema(
            {
                vol.Required("station_id"): vol.In(list(options_map.keys()))
            }
        )
        return self.async_show_form(step_id="pick", data_schema=schema)

    async def _finish_with_station(self, station: Dict[str, Any]) -> FlowResult:
        station_id = str(station["id"])
        if _station_is_configured(self.hass, station, self.config_entry.entry_id):
            return self.async_abort(reason="already_configured")

        self.hass.config_entries.async_update_entry(
            self.config_entry, title=_entry_title(station)
        )
        data = {
            CONF_STATION_ID: station_id,
            CONF_STATION_NAME: station.get("name") or str(station["id"]),
            CONF_STATION_CITY: station.get("city") or "",
            CONF_STATION_DETAILS_URL: station.get("details_url"),
        }
        return self.async_create_entry(title="", data=data)
