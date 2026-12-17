"""Şebeke karbon yoğunluğu sağlayıcıları.

İki sağlayıcı vardır ve ikisi de aynı arayüzü sunar:
  - ElectricityMapsProvider: Electricity Maps API'sinden gerçek (canlı + tahmin) veri.
  - ProfileProvider: CSV'deki saatlik profillerden veri. API anahtarı yoksa, testlerde ve
    çevrim dışı simülasyonda kullanılır. Hangi sağlayıcının kullanıldığı her kayıtta tutulur,
    böylece raporda gerçek ve sentetik veri karıştırılmaz.
"""
from __future__ import annotations

import csv
import json
import logging
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

log = logging.getLogger(__name__)

DEFAULT_PROFILE = Path(__file__).parent / "data" / "carbon_profiles_synthetic.csv"


@dataclass
class Point:
    time: datetime              # saat başlangıcı (UTC)
    intensity: float            # gCO2e/kWh


class CarbonProvider:
    name = "base"

    def latest(self, zone: str, now: datetime | None = None) -> Point:
        raise NotImplementedError

    def forecast(self, zone: str, hours: int = 24, now: datetime | None = None) -> list[Point]:
        """Önümüzdeki saatlerin tahmini. Desteklenmiyorsa boş liste döner."""
        return []


class ElectricityMapsProvider(CarbonProvider):
    """Electricity Maps v3 API. Kimlik doğrulama 'auth-token' başlığıyla yapılır."""

    name = "electricitymaps"

    def __init__(self, api_key: str, base_url: str = "https://api.electricitymap.org/v3", timeout: float = 8.0):
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self._cache: dict[str, object] = {}

    def _get(self, path: str, **params) -> dict:
        url = f"{self.base_url}/{path}?{urllib.parse.urlencode(params)}"
        if url in self._cache:
            return self._cache[url]
        req = urllib.request.Request(url, headers={"auth-token": self.api_key})
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            data = json.loads(resp.read())
        self._cache[url] = data
        return data

    def latest(self, zone: str, now: datetime | None = None) -> Point:
        d = self._get("carbon-intensity/latest", zone=zone)
        return Point(_parse_time(d["datetime"]), float(d["carbonIntensity"]))

    def forecast(self, zone: str, hours: int = 24, now: datetime | None = None) -> list[Point]:
        try:
            d = self._get("carbon-intensity/forecast", zone=zone, horizonHours=hours)
        except urllib.error.HTTPError as e:
            # Ücretsiz/deneme planlarında tahmin uç noktası kapalı olabilir.
            # O zaman planlayıcı sadece "mekânsal" (bölge seçimi) karar verir.
            log.warning("Tahmin alınamadı (%s, HTTP %s), sadece anlık veri kullanılacak", zone, e.code)
            return []
        return [Point(_parse_time(p["datetime"]), float(p["carbonIntensity"])) for p in d.get("forecast", [])][:hours]


class ProfileProvider(CarbonProvider):
    """CSV profili: sütunlar timestamp_utc, zone, carbon_intensity (saatlik).

    'cyclic=True' iken gerçek saat, profilin uzunluğuna göre modüler olarak eşlenir; böylece
    sabit bir haftalık/aylık profil her an kullanılabilir (canlı API yerine "simülasyon modu").
    """

    name = "profile"

    def __init__(self, path: str | Path = DEFAULT_PROFILE, cyclic: bool = True):
        self.series: dict[str, list[Point]] = {}
        with open(path, newline="") as f:
            for row in csv.DictReader(f):
                self.series.setdefault(row["zone"], []).append(
                    Point(_parse_time(row["timestamp_utc"]), float(row["carbon_intensity"]))
                )
        for pts in self.series.values():
            pts.sort(key=lambda p: p.time)
        self.cyclic = cyclic
        first = next(iter(self.series.values()))
        self.start = first[0].time
        self.length = len(first)

    def _index(self, now: datetime) -> int:
        h = int((now - self.start).total_seconds() // 3600)
        if self.cyclic:
            return h % self.length
        return min(max(h, 0), self.length - 1)

    def latest(self, zone: str, now: datetime | None = None) -> Point:
        now = now or datetime.now(timezone.utc)
        p = self.series[zone][self._index(now)]
        return Point(now.replace(minute=0, second=0, microsecond=0), p.intensity)

    def forecast(self, zone: str, hours: int = 24, now: datetime | None = None) -> list[Point]:
        now = (now or datetime.now(timezone.utc)).replace(minute=0, second=0, microsecond=0)
        s = self.series[zone]
        i0 = self._index(now)
        out = []
        for k in range(hours):
            i = i0 + k
            if self.cyclic:
                i %= self.length
            elif i >= self.length:
                break
            out.append(Point(now + timedelta(hours=k), s[i].intensity))
        return out


def _parse_time(s: str) -> datetime:
    t = datetime.fromisoformat(s.replace("Z", "+00:00"))
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def from_env(api_key: str | None, base_url: str | None = None) -> CarbonProvider:
    """API anahtarı varsa gerçek veri, yoksa profil (sentetik/simülasyon) sağlayıcısı."""
    if api_key and api_key not in ("", "CHANGE_ME"):
        return ElectricityMapsProvider(api_key, base_url or "https://api.electricitymap.org/v3")
    log.warning("Electricity Maps anahtarı yok: profil (simülasyon) verisi kullanılıyor")
    return ProfileProvider()
