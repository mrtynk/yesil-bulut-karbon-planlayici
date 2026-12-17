"""Boşta kalan sanal makineleri (EC2) kapatan veya küçülten Lambda.

Sadece 'GreenScheduler=managed' etiketli makinelere dokunur (yanlışlıkla başka makineyi kapatmamak için).
Son IDLE_MINUTES dakikadaki her 5 dakikalık CPU ortalaması IDLE_CPU_PERCENT'in altındaysa makine boşta sayılır.
  - Etiket 'GreenScheduler:OnIdle=downsize' ise ve daha küçük bir tip tanımlıysa: durdur, tipi küçült, tekrar başlat.
  - Aksi halde: durdur.
Her işlem SNS ile bildirilir. DRY_RUN=true iken sadece raporlar.
"""
from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timedelta, timezone

import boto3

log = logging.getLogger()
log.setLevel(logging.INFO)

# Bir boy küçük tip (aynı aile içinde)
DOWNSIZE = {
    "t3.large": "t3.medium", "t3.medium": "t3.small", "t3.small": "t3.micro",
    "t3.xlarge": "t3.large", "m5.large": "t3.large", "c5.large": "t3.medium",
}


def is_idle(cw, instance_id: str, now: datetime, minutes: int, threshold: float) -> tuple[bool, float | None]:
    stats = cw.get_metric_statistics(
        Namespace="AWS/EC2", MetricName="CPUUtilization",
        Dimensions=[{"Name": "InstanceId", "Value": instance_id}],
        StartTime=now - timedelta(minutes=minutes), EndTime=now, Period=300, Statistics=["Average"],
    )["Datapoints"]
    # Yeterli veri yoksa (yeni açılmış makine) dokunma.
    if len(stats) < max(1, minutes // 5 - 1):
        return False, None
    peak = max(p["Average"] for p in stats)
    return peak < threshold, peak


def handler(event=None, context=None, clients=None, now=None):
    now = now or datetime.now(timezone.utc)
    minutes = int(os.environ.get("IDLE_MINUTES", "30"))
    threshold = float(os.environ.get("IDLE_CPU_PERCENT", "5"))
    dry_run = os.environ.get("DRY_RUN", "false").lower() == "true"
    region_names = [r for r in os.environ.get("REAPER_REGIONS", os.environ.get("REGIONS", "")).split(",") if r]
    clients = clients or (lambda svc, r: boto3.client(svc, region_name=r))
    actions = []
    for region in region_names:
        ec2, cw = clients("ec2", region), clients("cloudwatch", region)
        res = ec2.describe_instances(Filters=[
            {"Name": "tag:GreenScheduler", "Values": ["managed"]},
            {"Name": "instance-state-name", "Values": ["running"]},
        ])
        for inst in (i for r in res["Reservations"] for i in r["Instances"]):
            iid, itype = inst["InstanceId"], inst["InstanceType"]
            launched = inst["LaunchTime"]
            if launched > now - timedelta(minutes=minutes):
                continue
            idle, peak = is_idle(cw, iid, now, minutes, threshold)
            if not idle:
                continue
            tags = {t["Key"]: t["Value"] for t in inst.get("Tags", [])}
            want_downsize = tags.get("GreenScheduler:OnIdle") == "downsize" and itype in DOWNSIZE
            act = {"region": region, "instance": iid, "type": itype, "peak_cpu": peak,
                   "action": f"downsize->{DOWNSIZE[itype]}" if want_downsize else "stop", "dry_run": dry_run}
            if not dry_run:
                ec2.stop_instances(InstanceIds=[iid])
                if want_downsize:
                    ec2.get_waiter("instance_stopped").wait(InstanceIds=[iid])
                    ec2.modify_instance_attribute(InstanceId=iid, InstanceType={"Value": DOWNSIZE[itype]})
                    ec2.start_instances(InstanceIds=[iid])
            actions.append(act)

    if actions and os.environ.get("SNS_TOPIC_ARN"):
        clients("sns", os.environ.get("AWS_REGION", region_names[0])).publish(
            TopicArn=os.environ["SNS_TOPIC_ARN"], Subject="Green scheduler: boşta kaynak bulundu",
            Message=json.dumps(actions, indent=2, default=str))
    log.info(json.dumps({"actions": actions}, default=str))
    return {"actions": actions}
