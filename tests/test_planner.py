from datetime import datetime, timedelta, timezone

from green_scheduler.carbon import Point, ProfileProvider
from green_scheduler.emissions import energy_kwh, emissions_g, fargate_cost_usd
from green_scheduler.planner import Job, decide

NOW = datetime(2026, 1, 5, 6, 0, tzinfo=timezone.utc)


def series(values):
    return [Point(NOW + timedelta(hours=i), v) for i, v in enumerate(values)]


def job(**kw):
    base = dict(job_id="j", est_minutes=30, submitted_at=NOW, deadline=NOW + timedelta(hours=8))
    base.update(kw)
    return Job(**base)


def test_baseline_always_home_and_now():
    d = decide(job(mode="baseline"), NOW, {"eu-central-1": series([400]), "eu-north-1": series([20])}, "eu-central-1")
    assert (d.action, d.region, d.planned_start) == ("run", "eu-central-1", NOW)


def test_spatial_shift_picks_cleanest_region():
    sig = {"eu-central-1": series([400] * 10), "eu-north-1": series([30] * 10), "eu-west-3": series([50] * 10)}
    d = decide(job(), NOW, sig, "eu-central-1")
    assert (d.action, d.region) == ("run", "eu-north-1")


def test_temporal_shift_waits_for_cleaner_hour():
    # Sadece Almanya'ya izin var (veri egemenliği). 4 saat sonra güneşle yoğunluk düşüyor.
    sig = {"eu-central-1": series([400, 390, 350, 300, 200, 210, 380, 400, 400])}
    d = decide(job(allowed_regions=["eu-central-1"]), NOW, sig, "eu-central-1")
    assert d.action == "wait"
    assert d.planned_start == NOW + timedelta(hours=4)


def test_deadline_forces_run():
    sig = {"eu-central-1": series([400, 100, 100])}
    j = job(allowed_regions=["eu-central-1"], deadline=NOW + timedelta(minutes=40))
    d = decide(j, NOW, sig, "eu-central-1", tick_minutes=15)
    assert d.action == "run"


def test_never_waits_past_deadline():
    sig = {"eu-central-1": series([400, 390, 380, 10, 10, 10])}
    j = job(allowed_regions=["eu-central-1"], deadline=NOW + timedelta(hours=2, minutes=30))
    d = decide(j, NOW, sig, "eu-central-1")
    # 3. saatteki temiz pencere deadline'dan sonra bittiği için seçilmemeli
    assert d.action == "run" or d.planned_start + timedelta(minutes=30) <= j.deadline


def test_tolerance_avoids_pointless_wait():
    sig = {"eu-central-1": series([100, 98, 97])}
    d = decide(job(allowed_regions=["eu-central-1"]), NOW, sig, "eu-central-1", tolerance=0.05)
    assert d.action == "run"


def test_no_forecast_falls_back_to_spatial():
    sig = {"eu-central-1": series([400]), "eu-west-3": series([60])}
    d = decide(job(), NOW, sig, "eu-central-1")
    assert (d.action, d.region) == ("run", "eu-west-3")


def test_emissions_and_cost():
    e = energy_kwh(vcpu=1, memory_gb=2, hours=1)          # (3.5 + 0.784) W * 1.135
    assert abs(e - 0.004862) < 1e-5
    assert abs(emissions_g(e, 400) - 1.945) < 1e-2
    assert abs(fargate_cost_usd("eu-central-1", 1, 2, 1) - (0.04656 + 2 * 0.00511)) < 1e-9


def test_profile_provider_cyclic():
    p = ProfileProvider()
    a = p.latest("DE", now=p.start)
    b = p.latest("DE", now=p.start + timedelta(hours=p.length))
    assert a.intensity == b.intensity
    assert len(p.forecast("DE", 24, now=p.start)) == 24
