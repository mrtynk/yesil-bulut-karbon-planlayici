"""SENTETİK saatlik karbon yoğunluğu profilleri üretir (28 gün, 4 şebeke bölgesi).

Bu veri GERÇEK ÖLÇÜM DEĞİLDİR. Sadece:
  - Electricity Maps anahtarı yokken sistemin uçtan uca çalışabilmesi,
  - çevrim dışı simülasyon ve CloudSim Plus deneyi
için kullanılır. Ortalamalar bu şebekelerin kabaca bilinen yıllık seviyelerine yakın seçildi
(İsveç ve Fransa düşük karbonlu; Almanya ve İrlanda yüksek), gün içi şekil ise güneş (öğlen düşüş)
ve rüzgâr (rastgele, kalıcı dalgalanma) etkisini taklit eder.

Gerçek veriyle çalışmak için: Electricity Maps'ten indirilen saatlik CSV'yi aynı formata
(timestamp_utc, zone, carbon_intensity) çevirip CARBON_PROFILE yoluyla verin.

Kullanım: python scripts/generate_synthetic_profiles.py
"""
import csv
import math
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "src" / "green_scheduler" / "data" / "carbon_profiles_synthetic.csv"
START = datetime(2026, 1, 5, tzinfo=timezone.utc)  # Pazartesi
DAYS = 28

# zone: (ortalama g/kWh, öğlen güneş düşüşü, akşam zirvesi, rüzgâr gürültüsü std (oran), alt sınır)
ZONES = {
    "DE": (350, 0.30, 0.10, 0.22, 120),
    "SE-SE3": (30, 0.00, 0.15, 0.20, 10),
    "FR": (45, 0.10, 0.35, 0.20, 15),
    "IE": (290, 0.05, 0.10, 0.30, 90),
}


def main(seed: int = 32):
    rng = random.Random(seed)
    rows = []
    for zone, (mean, solar, evening, noise_sd, floor) in ZONES.items():
        wind = 0.0
        for h in range(DAYS * 24):
            t = START + timedelta(hours=h)
            hour = t.hour
            # Güneş: 12:00 UTC civarında en büyük düşüş (gündüz 6-18 arası)
            sun = max(0.0, math.cos((hour - 12) / 6 * math.pi / 2)) if 6 <= hour <= 18 else 0.0
            # Akşam tüketim zirvesi ~18:00 UTC
            eve = math.exp(-((hour - 18) ** 2) / 6)
            # Rüzgâr: AR(1) süreç, saatler arası kalıcı
            wind = 0.92 * wind + rng.gauss(0, noise_sd * math.sqrt(1 - 0.92 ** 2))
            # Hafta sonu talep düşük
            weekend = -0.08 if t.weekday() >= 5 else 0.0
            v = mean * (1 - solar * sun + evening * eve + wind + weekend)
            rows.append((t.strftime("%Y-%m-%dT%H:%M:%SZ"), zone, round(max(floor, v), 1)))
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with open(OUT, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["timestamp_utc", "zone", "carbon_intensity"])
        w.writerows(rows)
    print(f"{len(rows)} satır yazıldı: {OUT}")


if __name__ == "__main__":
    main()
