"""Planlayıcı Lambda'sı. EventBridge Scheduler ile periyodik (ör. 5 dk) tetiklenir.

Her tetiklemede üç adım:
  1. Sinyal: Her aday bölgenin anlık ve tahmini karbon yoğunluğunu al, carbon_log'a yaz.
  2. Takip: Batch'e gönderilmiş işlerin durumunu sorgula; biten işin süre, enerji, salım ve
     maliyetini hesapla ve kaydet.
  3. Planlama: Kuyruktaki (QUEUED) her iş için karar ver: şimdi hangi bölgede çalıştır ya da beklet.
"""
from __future__ import annotations

import json
import logging
import os
from collections import defaultdict
from datetime import datetime, timezone

import boto3

from .. import carbon, emissions, regions
from ..planner import Job, decide
from ..store import ACTIVE, Store

log = logging.getLogger()
log.setLevel(logging.INFO)

_ssm_cache: dict[str, str] = {}


def _api_key() -> str | None:
    """Electricity Maps anahtarı kodda değil, SSM Parameter Store'da (SecureString) tutulur."""
    if os.environ.get("EM_API_KEY"):
        return os.environ["EM_API_KEY"]
    name = os.environ.get("EM_API_KEY_PARAM")
    if not name:
        return None
    if name not in _ssm_cache:
        ssm = boto3.client("ssm")
        _ssm_cache[name] = ssm.get_parameter(Name=name, WithDecryption=True)["Parameter"]["Value"]
    return _ssm_cache[name]


def collect_signals(provider: carbon.CarbonProvider, region_names: list[str], now: datetime) -> dict:
    """bölge -> [şu anki saat, sonraki saatler...] (carbon.Point listesi)."""
    signals = {}
    for r in region_names:
        zone = regions.get(r).grid_zone
        try:
            cur = provider.latest(zone, now=now)
            hour0 = now.replace(minute=0, second=0, microsecond=0)
            fc = [p for p in provider.forecast(zone, 24, now=now) if p.time > hour0]
            signals[r] = [carbon.Point(hour0, cur.intensity)] + fc
        except Exception as e:  # bir bölgenin verisi alınamazsa o bölge bu tur aday olmaz
            log.error("Karbon verisi alınamadı: %s (%s): %s", r, zone, e)
    return signals


def _parse(s: str) -> datetime:
    return datetime.fromisoformat(s)


def track_jobs(store: Store, batch_clients, now: datetime, sns=None):
    """Batch'teki işlerin durumunu güncelle; bitenlerin metriklerini hesapla."""
    by_region = defaultdict(list)
    for st in ACTIVE:
        for j in store.jobs_with_status(st):
            by_region[j["region"]].append(j)
    for region, jobs in by_region.items():
        client = batch_clients(region)
        for i in range(0, len(jobs), 100):
            chunk = {j["batch_job_id"]: j for j in jobs[i:i + 100]}
            for bj in client.describe_jobs(jobs=list(chunk))["jobs"]:
                j = chunk[bj["jobId"]]
                state = bj["status"]
                if state == "RUNNING" and j["status"] != "RUNNING":
                    store.update_job(j["job_id"], status="RUNNING",
                                     started_at=datetime.fromtimestamp(bj["startedAt"] / 1000, timezone.utc))
                elif state in ("SUCCEEDED", "FAILED"):
                    finish_job(store, j, bj, state, now)
                    if state == "FAILED" and sns and os.environ.get("SNS_TOPIC_ARN"):
                        sns.publish(TopicArn=os.environ["SNS_TOPIC_ARN"], Subject="Green scheduler: iş başarısız",
                                    Message=json.dumps({"job_id": j["job_id"], "region": region,
                                                        "reason": bj.get("statusReason")}))


def finish_job(store: Store, j: dict, bj: dict, state: str, now: datetime):
    started = datetime.fromtimestamp(bj["startedAt"] / 1000, timezone.utc) if bj.get("startedAt") else None
    stopped = datetime.fromtimestamp(bj["stoppedAt"] / 1000, timezone.utc) if bj.get("stoppedAt") else now
    fields = {"status": state, "stopped_at": stopped}
    if started:
        hours = (stopped - started).total_seconds() / 3600
        samples = store.carbon_between(j["region"], started, stopped)
        # Çalışma aralığında kayıt yoksa, gönderim anındaki değer kullanılır.
        intensity = sum(samples) / len(samples) if samples else j.get("intensity_at_start")
        energy = emissions.energy_kwh(j["vcpu"], j["memory_gb"], hours)
        fields.update(
            started_at=started,
            runtime_s=(stopped - started).total_seconds(),
            delay_s=(started - _parse(j["created_at"])).total_seconds(),
            met_deadline=stopped <= _parse(j["deadline"]),
            intensity_actual=intensity,
            energy_kwh=energy,
            emissions_g=emissions.emissions_g(energy, intensity) if intensity is not None else None,
            cost_usd=emissions.fargate_cost_usd(j["region"], j["vcpu"], j["memory_gb"], hours),
            counterfactual_g=counterfactual(store, j, started, stopped, energy),
        )
    store.update_job(j["job_id"], **fields)


def counterfactual(store: Store, j: dict, started: datetime, stopped: datetime, energy: float) -> dict:
    """Aynı iş, aynı saatlerde diğer bölgelerde çalışsaydı salım (g) ne olurdu?

    Hesap gerçek ölçülen şebeke yoğunluğuyla yapılır; sadece işin yeri varsayımsaldır.
    Tek bölgeye kısıtlı hesaplarda bölge seçiminin etkisini göstermek için kullanılır.
    """
    out = {}
    for r in (j.get("counterfactual_at_start") or {}):
        samples = store.carbon_between(r, started, stopped)
        if samples:
            out[r] = emissions.emissions_g(energy, sum(samples) / len(samples))
    return out


def plan_jobs(store: Store, signals: dict, batch_clients, now: datetime, cfg: dict) -> list[dict]:
    decisions = []
    for j in store.jobs_with_status("QUEUED"):
        job = Job(job_id=j["job_id"], est_minutes=j["est_minutes"], submitted_at=_parse(j["created_at"]),
                  deadline=_parse(j["deadline"]), vcpu=j["vcpu"], memory_gb=j["memory_gb"], mode=j["mode"],
                  allowed_regions=j.get("allowed_regions"))
        exec_signals = {r: signals[r] for r in cfg["regions"] if r in signals}
        d = decide(job, now, exec_signals, cfg["home_region"], cfg["tick_minutes"], cfg["tolerance"], cfg["min_saving"])
        decisions.append({"job_id": job.job_id, "action": d.action, "region": d.region, "reason": d.reason})
        if d.action == "wait":
            store.update_job(job.job_id, planned_start=d.planned_start, planned_region=d.region, reason=d.reason)
            continue
        resp = batch_clients(d.region).submit_job(
            jobName=job.job_id,
            jobQueue=cfg["job_queue"],
            jobDefinition=cfg["job_definition"],
            containerOverrides={
                "environment": [{"name": "WORK_SECONDS", "value": str(int(j["work_seconds"]))},
                                {"name": "JOB_ID", "value": job.job_id}],
                "resourceRequirements": [{"type": "VCPU", "value": str(job.vcpu).rstrip("0").rstrip(".")},
                                         {"type": "MEMORY", "value": str(int(job.memory_gb * 1024))}],
            },
            tags={"Project": "green-scheduler", "Mode": job.mode},
        )
        home = signals.get(cfg["home_region"])
        store.update_job(job.job_id, status="SUBMITTED", region=d.region, batch_job_id=resp["jobId"],
                         dispatched_at=now, reason=d.reason,
                         intensity_at_start=signals[d.region][0].intensity if d.region in signals else None,
                         home_intensity_at_start=home[0].intensity if home else None,
                         # Karşı-olgusal: aynı anda diğer bölgelerde çalışsaydı şebeke yoğunluğu ne olurdu
                         counterfactual_at_start={r: p[0].intensity for r, p in signals.items()})
    return decisions


def handler(event=None, context=None, store=None, provider=None, batch_clients=None, now=None, sns=None):
    now = now or datetime.now(timezone.utc)
    store = store or Store()
    region_names = [r for r in os.environ.get("REGIONS", ",".join(regions.REGIONS)).split(",") if r]
    # SHADOW_REGIONS: işlerin çalıştırılmadığı, sadece karbon sinyali izlenen bölgeler (karşılaştırma için)
    shadow = [r for r in os.environ.get("SHADOW_REGIONS", "").split(",") if r and r not in region_names]
    cfg = {
        "home_region": os.environ.get("HOME_REGION", regions.HOME_REGION),
        "regions": region_names,
        "tick_minutes": int(os.environ.get("TICK_MINUTES", "5")),
        "tolerance": float(os.environ.get("TOLERANCE", "0.05")),
        "min_saving": float(os.environ.get("MIN_SAVING_G", "10")),
        "job_queue": os.environ.get("JOB_QUEUE", "green-queue"),
        "job_definition": os.environ.get("JOB_DEFINITION", "green-job"),
    }
    if provider is None:
        provider = carbon.from_env(_api_key(), os.environ.get("EM_BASE_URL"))
    if batch_clients is None:
        cache = {}
        batch_clients = lambda r: cache.setdefault(r, boto3.client("batch", region_name=r))  # noqa: E731
    sns = sns if sns is not None else (boto3.client("sns") if os.environ.get("SNS_TOPIC_ARN") else None)

    signals = collect_signals(provider, region_names + shadow, now)
    for r, pts in signals.items():
        store.log_carbon(r, now, pts[0].intensity, provider.name, regions.get(r).grid_zone)

    track_jobs(store, batch_clients, now, sns)
    decisions = plan_jobs(store, signals, batch_clients, now, cfg)

    summary = {"provider": provider.name,
               "now_intensity": {r: p[0].intensity for r, p in signals.items()},
               "decisions": decisions}
    log.info(json.dumps(summary, ensure_ascii=False, default=str))
    return summary
