"""Enerji, karbon salımı ve maliyet tahmini.

Yöntem Cloud Carbon Footprint (CCF) metodolojisine dayanır:
  enerji (kWh) = (vCPU * vCPU_gücü + bellek_GB * GB_gücü) * süre_saat * PUE / 1000
  salım (gCO2e) = enerji (kWh) * şebeke karbon yoğunluğu (gCO2e/kWh)

Katsayılar (CCF, AWS için):
  - vCPU başına min 0.74 W, max 3.5 W. Ortalama kullanım (u) ile doğrusal: W = min + u*(max-min)
  - Bellek: 0.392 W / GB
  - PUE (AWS): 1.135
Bu değerler bir tahmindir; gerçek tüketimi AWS paylaşmaz. Raporda bu sınırlılık belirtilmelidir.
"""
from . import regions

VCPU_MIN_W = 0.74
VCPU_MAX_W = 3.5
MEMORY_W_PER_GB = 0.392
PUE = 1.135


def energy_kwh(vcpu: float, memory_gb: float, hours: float, cpu_utilization: float = 1.0) -> float:
    """Bir işin harcadığı tahmini enerji (kWh). cpu_utilization 0..1 aralığında."""
    u = min(max(cpu_utilization, 0.0), 1.0)
    vcpu_w = VCPU_MIN_W + u * (VCPU_MAX_W - VCPU_MIN_W)
    watts = vcpu * vcpu_w + memory_gb * MEMORY_W_PER_GB
    return watts * hours * PUE / 1000.0


def emissions_g(energy: float, intensity_g_per_kwh: float) -> float:
    """Salım (gram CO2e)."""
    return energy * intensity_g_per_kwh


def fargate_cost_usd(region: str, vcpu: float, memory_gb: float, hours: float) -> float:
    """Fargate on-demand maliyeti. (Fargate dakika bazında, en az 1 dakika ücretlendirir.)"""
    r = regions.get(region)
    billed_hours = max(hours, 1 / 60)
    return (vcpu * r.vcpu_hour_usd + memory_gb * r.gb_hour_usd) * billed_hours
