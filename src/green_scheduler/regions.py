"""Aday AWS bölgeleri ve her bölgenin elektrik şebekesi (Electricity Maps zone) eşlemesi.

Fargate fiyatları AWS Price List API'den (AmazonECS, On-Demand, Linux/x86) alınmıştır.
Fiyatlar değişebilir; güncellemek için: scripts/fetch_fargate_prices.py
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class Region:
    aws_region: str          # AWS bölge kodu
    city: str                # Veri merkezinin bulunduğu şehir
    grid_zone: str           # Electricity Maps şebeke bölgesi
    vcpu_hour_usd: float     # Fargate vCPU-saat fiyatı
    gb_hour_usd: float       # Fargate GB-saat (bellek) fiyatı


REGIONS = {
    r.aws_region: r
    for r in [
        Region("eu-central-1", "Frankfurt", "DE", 0.04656, 0.00511),
        Region("eu-north-1", "Stockholm", "SE-SE3", 0.04450, 0.00490),
        Region("eu-west-3", "Paris", "FR", 0.04860, 0.00530),
        Region("eu-west-1", "Dublin", "IE", 0.04048, 0.004445),
    ]
}

# Simülasyonlardaki "her zaman tek bölge" senaryosu: Türkiye'ye en yakın büyük bölge (Frankfurt).
# Gerçek bulut kurulumunda ev bölgesi HOME_REGION ortam değişkeniyle verilir (Terraform: eu-north-1).
HOME_REGION = "eu-central-1"


def get(region: str) -> Region:
    if region not in REGIONS:
        raise KeyError(f"Bilinmeyen bölge: {region}. Tanımlı bölgeler: {list(REGIONS)}")
    return REGIONS[region]
