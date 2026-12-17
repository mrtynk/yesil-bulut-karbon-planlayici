"""Karbon farkındalıklı planlama kararı (saf fonksiyonlar: bulut çağrısı yok, kolay test edilir).

Fikir: Toplu bir iş genelde hemen bitmek zorunda değildir; bir son teslim zamanı (deadline) vardır.
Bu esneklik iki şekilde kullanılır:
  1. Mekânsal kaydırma: işi şebekesi daha temiz olan bölgede çalıştırmak.
  2. Zamansal kaydırma: işi, son teslim zamanını kaçırmadan, elektriğin daha temiz olacağı saate ertelemek.

Algoritma (her planlayıcı tetiklemesinde, bekleyen her iş için):
  - Her bölge r ve her olası başlangıç saati k için (now+k, işin bitişi deadline'ı geçmeyecek şekilde)
    işin çalışacağı saatlerin ortalama tahmini yoğunluğu hesaplanır: skor(r, k).
  - En düşük skorlu (r, k) seçilir. k = 0 ise iş hemen r bölgesine gönderilir, değilse beklenir.
  - Gereksiz beklemeyi önlemek için: şu anki en iyi skor, gelecekteki en iyi skordan en fazla
    %tolerance kadar ya da min_saving g/kWh'ten az kötüyse iş hemen çalıştırılır.
  - Son başlama zamanı geldiyse (bir sonraki tetiklemede geç kalınacaksa) iş, o anki en temiz
    bölgede mutlaka başlatılır. Böylece deadline garantisi korunur.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from .carbon import Point


@dataclass
class Job:
    job_id: str
    est_minutes: float
    submitted_at: datetime
    deadline: datetime
    vcpu: float = 1.0
    memory_gb: float = 2.0
    mode: str = "carbon"                 # "carbon" veya "baseline"
    allowed_regions: list[str] | None = None


@dataclass
class Decision:
    action: str                          # "run" veya "wait"
    region: str
    planned_start: datetime
    expected_intensity: float            # seçilen pencerenin ortalama tahmini yoğunluğu
    reason: str
    candidates: dict = field(default_factory=dict)  # bölge -> şu anki yoğunluk (rapor için)


def window_average(points: list[Point], start: int, length: int) -> float | None:
    """points[start : start+length] ortalaması; yeterli tahmin yoksa None."""
    if start + length > len(points):
        return None
    return sum(p.intensity for p in points[start:start + length]) / length


def decide(
    job: Job,
    now: datetime,
    signals: dict[str, list[Point]],
    home_region: str,
    tick_minutes: int = 15,
    tolerance: float = 0.05,
    min_saving: float = 10.0,
) -> Decision:
    """signals: bölge -> [şu anki saat, +1 saat, ...] yoğunluk listesi (en az 1 eleman)."""
    current = {r: pts[0].intensity for r, pts in signals.items() if pts}

    if job.mode == "baseline":
        return Decision("run", home_region, now, current.get(home_region, math.nan),
                        "baseline: her zaman ev bölgesi ve hemen", current)

    regions = [r for r in (job.allowed_regions or signals.keys()) if signals.get(r)]
    if not regions:
        return Decision("run", home_region, now, math.nan, "karbon verisi yok: ev bölgesine düş", current)

    duration_h = max(1, math.ceil(job.est_minutes / 60))
    latest_start = job.deadline - timedelta(minutes=job.est_minutes)

    # Son başlama zamanı bir sonraki tetiklemeden önce mi? O zaman bekleme şansı yok.
    must_run = now + timedelta(minutes=tick_minutes) > latest_start

    best_now_region, best_now = None, math.inf
    best_future = (None, 0, math.inf)  # (bölge, k, skor)
    for r in regions:
        pts = signals[r]
        # Tahmin yoksa (tek nokta) pencere = şu anki değer.
        now_score = window_average(pts, 0, duration_h) if len(pts) >= duration_h else pts[0].intensity
        if now_score < best_now:
            best_now_region, best_now = r, now_score
        if must_run:
            continue
        k = 1
        while now + timedelta(hours=k) <= latest_start:
            s = window_average(pts, k, duration_h)
            if s is None:
                break
            if s < best_future[2]:
                best_future = (r, k, s)
            k += 1

    if must_run:
        return Decision("run", best_now_region, now, best_now,
                        "son başlama zamanı geldi: şu an en temiz bölgede çalıştır", current)

    fr, fk, fs = best_future
    # Beklemek ancak hem oransal (%tolerance) hem mutlak (min_saving g/kWh) anlamlı kazanç varsa yapılır.
    if fr is None or best_now <= fs * (1 + tolerance) or best_now - fs < min_saving:
        return Decision("run", best_now_region, now, best_now,
                        f"şu an en iyi (ileride en iyi {fs:.0f} g/kWh)" if fr else "tahmin yok: anlık en temiz bölge",
                        current)
    return Decision("wait", fr, now + timedelta(hours=fk), fs,
                    f"{fk} saat sonra {fr} bölgesi daha temiz ({fs:.0f} < {best_now:.0f} g/kWh)", current)
