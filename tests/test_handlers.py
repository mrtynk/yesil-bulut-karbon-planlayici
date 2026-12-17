"""Lambda akışının uçtan uca testi: DynamoDB moto ile taklit edilir, AWS Batch sahte istemciyle."""
from datetime import datetime, timedelta, timezone

import boto3
import pytest
from moto import mock_aws

from green_scheduler.carbon import ProfileProvider
from green_scheduler.handlers import planner, reaper, submit
from green_scheduler.store import Store


class FakeBatch:
    def __init__(self):
        self.jobs = {}

    def submit_job(self, **kw):
        jid = f"b-{len(self.jobs)}"
        self.jobs[jid] = {"jobId": jid, "status": "SUBMITTED", **kw}
        return {"jobId": jid}

    def describe_jobs(self, jobs):
        return {"jobs": [self.jobs[j] for j in jobs]}


@pytest.fixture
def store(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "eu-central-1")
    monkeypatch.setenv("REGIONS", "eu-central-1,eu-north-1,eu-west-3,eu-west-1")
    with mock_aws():
        ddb = boto3.client("dynamodb")
        ddb.create_table(
            TableName="jobs", BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[{"AttributeName": n, "AttributeType": "S"} for n in ("job_id", "status", "created_at")],
            KeySchema=[{"AttributeName": "job_id", "KeyType": "HASH"}],
            GlobalSecondaryIndexes=[{"IndexName": "status-index", "Projection": {"ProjectionType": "ALL"},
                                     "KeySchema": [{"AttributeName": "status", "KeyType": "HASH"},
                                                   {"AttributeName": "created_at", "KeyType": "RANGE"}]}])
        ddb.create_table(
            TableName="carbon", BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[{"AttributeName": "region", "AttributeType": "S"},
                                  {"AttributeName": "ts", "AttributeType": "S"}],
            KeySchema=[{"AttributeName": "region", "KeyType": "HASH"}, {"AttributeName": "ts", "KeyType": "RANGE"}])
        yield Store("jobs", "carbon")


def test_full_cycle(store):
    prov = ProfileProvider()
    now = prov.start + timedelta(hours=6)
    batches = {}
    clients = lambda r: batches.setdefault(r, FakeBatch())  # noqa: E731

    q = submit.handler({"experiment_id": "t", "jobs": [
        {"est_minutes": 10, "slack_hours": 6, "mode": "carbon"},
        {"est_minutes": 10, "slack_hours": 6, "mode": "baseline"},
    ]}, store=store, now=now)
    assert len(q["queued"]) == 2

    out = planner.handler(store=store, provider=prov, batch_clients=clients, now=now, sns=False)
    regions_used = {d["job_id"][:4]: d["region"] for d in out["decisions"]}
    assert regions_used["base"] == "eu-central-1"
    assert regions_used["carb"] in ("eu-north-1", "eu-west-3")  # sentetik veride en temiz bölgeler

    # Batch işleri bitmiş gibi davran
    start_ms = int(now.timestamp() * 1000) + 60_000
    for b in batches.values():
        for j in b.jobs.values():
            j.update(status="SUCCEEDED", startedAt=start_ms, stoppedAt=start_ms + 600_000)
    later = now + timedelta(minutes=20)
    planner.handler(store=store, provider=prov, batch_clients=clients, now=later, sns=False)

    done = {j["mode"]: j for j in store.scan_jobs("t")}
    assert done["carbon"]["status"] == done["baseline"]["status"] == "SUCCEEDED"
    assert done["carbon"]["emissions_g"] < done["baseline"]["emissions_g"]
    assert done["carbon"]["met_deadline"] is True
    assert abs(done["carbon"]["runtime_s"] - 600) < 1


def test_reaper_stops_only_idle_managed(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "eu-central-1")
    monkeypatch.setenv("REAPER_REGIONS", "eu-central-1")
    now = datetime.now(timezone.utc)

    class EC2:
        stopped = []

        def describe_instances(self, Filters):
            return {"Reservations": [{"Instances": [
                {"InstanceId": "i-idle", "InstanceType": "t3.micro", "LaunchTime": now - timedelta(hours=2),
                 "Tags": [{"Key": "GreenScheduler", "Value": "managed"}]},
                {"InstanceId": "i-busy", "InstanceType": "t3.micro", "LaunchTime": now - timedelta(hours=2),
                 "Tags": [{"Key": "GreenScheduler", "Value": "managed"}]},
            ]}]}

        def stop_instances(self, InstanceIds):
            self.stopped += InstanceIds

    class CW:
        def get_metric_statistics(self, Dimensions, **kw):
            cpu = 1.0 if Dimensions[0]["Value"] == "i-idle" else 60.0
            return {"Datapoints": [{"Average": cpu}] * 6}

    ec2 = EC2()
    out = reaper.handler(clients=lambda svc, r: {"ec2": ec2, "cloudwatch": CW()}[svc], now=now)
    assert ec2.stopped == ["i-idle"]
    assert out["actions"][0]["action"] == "stop"


def test_single_region_with_shadow_counterfactual(store, monkeypatch):
    """Tek bölgeye kilitli hesap: işler sadece eu-north-1'de çalışır, diğer bölgeler sadece izlenir."""
    monkeypatch.setenv("REGIONS", "eu-north-1")
    monkeypatch.setenv("HOME_REGION", "eu-north-1")
    monkeypatch.setenv("SHADOW_REGIONS", "eu-central-1,eu-west-3,eu-west-1")
    prov = ProfileProvider()
    now = prov.start + timedelta(hours=6)
    batches = {}
    clients = lambda r: batches.setdefault(r, FakeBatch())  # noqa: E731

    submit.handler({"experiment_id": "s", "jobs": [{"est_minutes": 10, "slack_hours": 1, "mode": "carbon"}]},
                   store=store, now=now)
    out = planner.handler(store=store, provider=prov, batch_clients=clients, now=now, sns=False)
    assert set(out["now_intensity"]) == {"eu-north-1", "eu-central-1", "eu-west-3", "eu-west-1"}
    assert list(batches) == ["eu-north-1"]  # başka bölgeye iş gönderilmedi

    start_ms = int(now.timestamp() * 1000)
    for j in batches["eu-north-1"].jobs.values():
        j.update(status="SUCCEEDED", startedAt=start_ms, stoppedAt=start_ms + 600_000)
    planner.handler(store=store, provider=prov, batch_clients=clients, now=now + timedelta(minutes=15), sns=False)

    job = store.scan_jobs("s")[0]
    cf = job["counterfactual_g"]
    assert set(cf) == {"eu-north-1", "eu-central-1", "eu-west-3", "eu-west-1"}
    assert cf["eu-central-1"] > job["emissions_g"]  # Frankfurt'ta çalışsaydı daha kirli olurdu
