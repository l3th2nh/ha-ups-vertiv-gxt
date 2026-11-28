"""Uu tien cho UPS chay bang chinh pack cua no khi dien luoi dat tien.

Y tuong: ban ngay he mat troi du dung nen dien "luoi" gan nhu mien phi - cu de
o cam BAT, UPS vua chay vua sac day pack. Ban dem he mat troi het, nha phai mua
dien that - luc do CAT o cam de UPS song bang pack, den khi pack can thi noi
lai luoi.

Hai cho phai lam dung, neu khong thi hoac mat dien tai hoac tu lua minh:

1. Nguong phai doc theo DIEN AP, khong phai phan tram. UPS tinh phan tram bang
   mot bo dem thoi gian theo mo hinh chi-axit (do duoc: no di len 1% moi 143
   giay), con pack o day la LiFePO4 24S co duong cong rat phang. Con so phan
   tram cua UPS khong dung voi pack nay.

2. Khong bao gio cat o cam khi UPS khong the chay pin. Co `g` (tu tat khi khong
   tai) bat len la UPS tat sau vai giay; dang bao loi cung vay. Cat o cam luc
   do la cho tai rot.
"""

from __future__ import annotations

import logging
from datetime import datetime, time, timedelta

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.event import (
    async_call_later,
    async_track_state_change_event,
    async_track_time_interval,
)
from homeassistant.util import dt as dt_util

from .alerts import (
    DEFAULT_CONFIG,
    PACK_SOC_ENTITY,
    resolve_entities,
    send_notification,
)
from .buttons import UPS_POWER_SUFFIX, find_by_suffix
from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

# Nhip danh gia. Du nhanh de bat moc gio va nguong dien ap, du cham de khong
# lam gi nang. Cac thay doi quan trong con duoc bat ngay qua state change.
TICK = timedelta(seconds=60)

# Sau khi bat o cam vi het pin, cho bay nhieu giay roi moi kiem tra xem dien
# luoi co that su ve khong. O cam Matter mat vai giay moi doi trang thai.
GRID_CHECK_AFTER = 45

# Dien ap dau vao duoi muc nay thi coi nhu KHONG co dien luoi
NO_GRID_VOLTS = 150.0


def _parse_hhmm(text: str, default: time) -> time:
    try:
        h, m = str(text).split(":")
        return time(int(h), int(m))
    except (ValueError, AttributeError):
        return default


class UpsSolarEngine:
    """Bat/tat o cam theo khung gio va theo dien ap pack."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self._unsub_state = None
        self._unsub_tick = None
        self._watching: list[str] = []
        # Dem dien da bat vi pack can - giu den sang hom sau, tru khi nguoi
        # dung chon cho cat lai sau khi sac day.
        self._grid_latched = False
        self._nogrid_notified = False

    @property
    def cfg(self) -> dict:
        stored = self.hass.data.get(DOMAIN, {}).get("config") or {}
        return {**DEFAULT_CONFIG, **stored}

    # ------------------------------------------------------------ vong doi ---
    def start(self) -> None:
        self._unsub_tick = async_track_time_interval(self.hass, self._on_tick, TICK)
        self.refresh_tracking()

    def stop(self) -> None:
        for unsub in (self._unsub_state, self._unsub_tick):
            if unsub:
                unsub()
        self._unsub_state = None
        self._unsub_tick = None
        self._watching = []

    def refresh_tracking(self) -> None:
        ents = resolve_entities(self.hass)
        if not ents:
            return
        ups_sw = find_by_suffix(self.hass, "switch", UPS_POWER_SUFFIX)
        watch = [e for e in (ents.get("battery_voltage"), ents.get("on_battery"),
                             ups_sw) if e]
        if watch == self._watching and self._unsub_state:
            return
        if self._unsub_state:
            self._unsub_state()
        self._watching = watch
        if watch:
            self._unsub_state = async_track_state_change_event(
                self.hass, watch, self._on_state
            )

    @callback
    def _on_state(self, _event) -> None:
        self.hass.async_create_task(self._evaluate())

    async def _on_tick(self, _now) -> None:
        await self._evaluate()

    # -------------------------------------------------------------- doc so ---
    def _num(self, entity_id: str | None):
        if not entity_id:
            return None
        st = self.hass.states.get(entity_id)
        if st is None or st.state in ("", "unknown", "unavailable"):
            return None
        try:
            return float(st.state)
        except ValueError:
            return None

    def _is_day(self, cfg: dict) -> bool:
        now = dt_util.now().time()
        a = _parse_hhmm(cfg.get("solar_day_start"), time(8, 0))
        b = _parse_hhmm(cfg.get("solar_day_end"), time(18, 0))
        if a <= b:
            return a <= now < b
        return now >= a or now < b          # khung gio vat qua nua dem

    def _blocked(self, cfg: dict) -> str | None:
        """Ly do KHONG duoc cat o cam, hoac None neu cat duoc."""
        ents = resolve_entities(self.hass)
        if not ents:
            return "chua thay entity cua UPS"
        fault = self.hass.states.get(ents.get("fault", ""))
        if fault is None or fault.state == "unavailable":
            return "khong doc duoc trang thai UPS"
        if fault.state == "on":
            return "UPS dang bao loi"
        flags = self.hass.states.get(
            find_by_suffix(self.hass, "sensor", "_flags_raw") or ""
        )
        if flags is not None and flags.state not in ("unknown", "unavailable"):
            on_part = flags.state.split("D")[0]
            if "g" in on_part[1:]:
                return "co 'g' dang bat - UPS se tu tat khi tai nho"
        if self._low_pack(cfg):
            return "pack da duoi nguong"
        if self._pack_soc() is None and self._num(ents.get("battery_voltage")) is None:
            return "khong doc duoc trang thai pack"
        return None

    def _pack_soc(self):
        """Phan tram tu bo dem coulomb. None neu chua co."""
        st = self.hass.states.get(PACK_SOC_ENTITY)
        if st is None or st.state in ("", "unknown", "unavailable"):
            return None
        try:
            return float(st.state)
        except ValueError:
            return None

    def _low_pack(self, cfg: dict) -> bool:
        """Pack da duoi nguong chua.

        Uu tien bo dem coulomb; chi khi no chua san sang moi quay ve dien ap.
        Dien ap mot minh khong du: duong cong LiFePO4 phang den muc 1 V sut do
        tai da bien thanh ~40% sai so bieu kien.
        """
        soc = self._pack_soc()
        if soc is not None:
            return soc <= float(cfg.get("solar_batt_soc_on") or 30)
        volts = self._num(resolve_entities(self.hass).get("battery_voltage"))
        if volts is None:
            return False
        return volts <= float(cfg.get("solar_batt_v_on") or 77.3)

    # ------------------------------------------------------------- quyet dinh -
    async def _evaluate(self) -> None:
        cfg = self.cfg
        if not cfg.get("solar_enabled"):
            return
        plug = (cfg.get("plug_entity") or "").strip()
        if not plug or self.hass.states.get(plug) is None:
            return

        ups_sw = find_by_suffix(self.hass, "switch", UPS_POWER_SUFFIX)
        ups = self.hass.states.get(ups_sw) if ups_sw else None
        # UPS dang tat thi khong dinh vao gi ca: luc do o cam con la duong duy
        # nhat de sac pack trong che do standby.
        if ups is None or ups.state != "on":
            if self._grid_latched:
                self._grid_latched = False
            return

        plug_on = self.hass.states.get(plug).state == "on"
        ents = resolve_entities(self.hass)
        volts = self._num(ents.get("battery_voltage")) if ents else None

        if self._is_day(cfg):
            # Ban ngay: mat troi ganh, cu de o cam bat cho pack day len.
            self._grid_latched = False
            self._nogrid_notified = False
            if not plug_on:
                await self._set_plug(plug, True, "ban ngay - sac bang dien mat troi")
            return

        # --- ban dem ---
        soc = self._pack_soc()
        soc_off = float(cfg.get("solar_batt_soc_off") or 80)
        v_off = float(cfg.get("solar_batt_v_off") or 81.0)

        if self._low_pack(cfg) and not plug_on:
            self._grid_latched = True
            noi_do = (f"pack con {soc:.0f}%" if soc is not None
                      else f"pack con {volts:.1f} V")
            await self._set_plug(plug, True, f"{noi_do}, noi lai luoi")
            self._schedule_grid_check(cfg)
            return

        if self._grid_latched:
            # Da noi luoi vi can pack. Mac dinh giu den sang; chi cat lai neu
            # nguoi dung chon, va chi khi da sac len qua nguong tren.
            day = (soc >= soc_off) if soc is not None else (
                volts is not None and volts >= v_off)
            if cfg.get("solar_night_recut") and day:
                self._grid_latched = False
                day_do = (f"{soc:.0f}%" if soc is not None else f"{volts:.1f} V")
                await self._set_plug(plug, False, f"pack da sac len {day_do}")
            return

        if plug_on:
            why = self._blocked(cfg)
            if why:
                _LOGGER.debug("UPS: chua cat o cam - %s", why)
                return
            await self._set_plug(plug, False, "ban dem - chuyen sang chay pack")

    async def _set_plug(self, plug: str, on: bool, why: str) -> None:
        _LOGGER.info("UPS: %s o cam (%s)", "bat" if on else "cat", why)
        await self.hass.services.async_call(
            "homeassistant", "turn_on" if on else "turn_off",
            {"entity_id": plug}, blocking=False,
        )

    # ------------------------------------------- bao khi khong co dien luoi ---
    def _schedule_grid_check(self, cfg: dict) -> None:
        if not cfg.get("solar_notify_nogrid") or self._nogrid_notified:
            return
        async_call_later(self.hass, GRID_CHECK_AFTER, self._check_grid)

    async def _check_grid(self, _now) -> None:
        cfg = self.cfg
        ents = resolve_entities(self.hass)
        if not ents:
            return
        vin = self._num(ents.get("input_voltage"))
        if vin is None or vin >= NO_GRID_VOLTS:
            return
        self._nogrid_notified = True
        _LOGGER.warning("UPS: da noi lai o cam nhung KHONG co dien luoi (%.0f V)", vin)
        await send_notification(
            self.hass, cfg.get("service", ""),
            "⚠️ Pack UPS sắp cạn mà không có điện lưới",
            "Đã bật lại ổ cắm vì pack xuống dưới ngưỡng, nhưng đầu vào UPS vẫn "
            f"không có điện ({vin:.0f} V). Tải sẽ mất điện khi pack cạn hẳn.",
            "ups_nogrid", "#f44336",
        )
