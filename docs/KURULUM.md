# Kurulum ve Çalıştırma Rehberi (adım adım)

Bu rehber, sıfırdan bir AWS hesabıyla sistemi kurup deneyi çalıştırmak ve sonra her şeyi silmek için gereken adımları anlatır. Tahmini süre: kurulum 30 dk, deney 1–6 saat (çoğu bekleme), silme 10 dk. Tahmini maliyet: < 0,5 $.

## 0. Gereksinimler

| Araç | Sürüm | Kontrol |
|---|---|---|
| AWS hesabı | Yeni hesaplarda 100–200 $ kredi var | – |
| AWS CLI | v2 | `aws --version` |
| Terraform | ≥ 1.6 | `terraform version` |
| Python | ≥ 3.11 | `python --version` |
| Java + Maven (sadece CloudSim için) | 21 + 3.9 | `java -version`, `mvn -v` |
| Graphviz (sadece diyagramı yeniden çizmek için) | – | `dot -V` |

> **Yeni kayıt akışındaki "project" hesapları:** Bu hesaplarda hesaplama yalnızca tek bölgede yapılabiliyor (bkz. README §3). Terraform varsayılanları buna göre ayarlı: işler `eu-north-1`'de çalışır, diğer bölgeler sadece izlenir. Hesabının bölgesi farklıysa `terraform.tfvars`'a `home_region = "..."` ve `regions = ["..."]` ekle.
>
> **Hesap planı:** AWS yeni hesaplarda "Free Plan" ve "Paid Plan" seçeneği sunuyor. Free Plan'da bazı servisler kısıtlı olabilir. AWS Batch/Fargate kullanılamazsa hesabı Paid Plan'a yükselt: krediler yine kullanılır, Budgets uyarısı da sürprizleri önler.

## 1. AWS kimlik bilgileri

1. AWS konsolunda **IAM → Users → Create user** (ör. `mert-cli`). Ders projesi için `AdministratorAccess` ilkesi pratik, ama proje bitince kullanıcıyı sil.
2. **Security credentials → Create access key → CLI**.
3. Terminalde:
   ```bash
   aws configure          # Access key, Secret key, region: eu-north-1, output: json
   aws sts get-caller-identity
   ```

## 2. Kodu hazırla ve testleri çalıştır

```bash
git clone <depo-adresi> && cd <depo>
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
python -m pytest -v                                    # 11 test geçmeli
```

## 3. Altyapıyı kur (Terraform)

```bash
cd infra/terraform
cp terraform.tfvars.example terraform.tfvars
# terraform.tfvars içinde alert_email = "kendi@e-postan" yaz
terraform init
terraform plan            # ≈ 40 kaynak oluşturulacak
terraform apply           # "yes"
```

Kurulumdan sonra:
- E-postana gelen **AWS Notification - Subscription Confirmation** mesajındaki linke tıkla (SNS).
- `terraform output` çıktısını not al.

Kurulanlar: 4 bölgede Batch (compute environment + job queue + job definition + log group + security group), 2 DynamoDB tablosu, 3 Lambda, 2 EventBridge Scheduler, SNS, Budgets, SSM parametresi, IAM rolleri ve demo EC2 makinesi.

> **Not:** İlk kurulumda AWS Batch servis bağlantılı rolü (`AWSServiceRoleForBatch`) otomatik oluşur. Bir bölgede hata alırsan `terraform apply`'ı tekrar çalıştır.

## 4. Electricity Maps API anahtarı

1. https://app.electricitymaps.com adresinden hesap aç. Ücretsiz erişim kişisel ve akademik kullanım için. Öğrenci olduğunu belirterek akademik erişim isteyebilir veya deneme anahtarı kullanabilirsin.
2. Anahtarı SSM'e yaz (kodda veya Git'te **asla** tutma):
   ```bash
   aws ssm put-parameter --region eu-north-1 --name /green/electricitymaps-key \
       --type SecureString --overwrite --value "ANAHTARIN"
   ```
3. Kontrol: Planlayıcı logunda `"provider": "electricitymaps"` görünmeli:
   ```bash
   aws logs tail /aws/lambda/green-planner --region eu-north-1 --since 10m
   ```

Anahtar yoksa veya geçersizse planlayıcı çökmez. Sentetik profille (`"provider": "profile"`) çalışmaya devam eder. Raporda bunu belirtmen gerekir.

**Anahtarın erişebildiği bölgeleri kontrol et:** Ücretsiz planda tek bölge veya sınırlı uç nokta olabilir. Hızlı test:
```bash
for z in DE SE-SE3 FR IE; do
  curl -s -H "auth-token: ANAHTARIN" "https://api.electricitymap.org/v3/carbon-intensity/latest?zone=$z"; echo
done
```
Bir bölge hata veriyorsa o bölge planlayıcıda o tur aday olmaz (log'da görünür). Tahmin uç noktası kapalıysa planlayıcı sadece bölge seçimi yapar.

## 5. Deneyi çalıştır

### 5.1 Ana deney (baseline ve karbon farkındalıklı)
```bash
python experiments/run_experiment.py --experiment exp1 --jobs 10 --work-seconds 300 --slack-hours 6
```
- 20 iş kuyruğa alınır (10 baseline + 10 carbon).
- Planlayıcı 5 dakikada bir çalışır. İzlemek için:
  ```bash
  aws logs tail /aws/lambda/green-planner --region eu-north-1 --follow
  ```
  Her tetiklemede bölgelerin yoğunluğu ve her iş için karar (`run`/`wait` ve gerekçesi) yazılır. **Demo videosu için ideal görüntü.**
- AWS konsolunda **Batch → Jobs** sayfasında (bölge: Stockholm) işleri gör.

İşlerin hepsi bitince (en geç 6 saat + süre):
```bash
python experiments/collect_results.py --experiment exp1
```
Çıktılar `results/cloud/exp1/` altında: `jobs.csv`, `summary.csv`, `07_bulut_karsilastirma.png`, `08_karar_zaman_cizelgesi.png`. README §8.1'e ekle.

### 5.2 Karşı-olgusal bölge karşılaştırması
`collect_results.py` ayrıca `counterfactual.csv` ve `09_bolge_karsi_olgusal.png` üretir. Bunlar, aynı işler aynı saatlerde Frankfurt, Paris veya Dublin'de çalışsaydı oluşacak salımı gösterir. Hesapta o bölgelerin gerçek ölçülen şebeke yoğunluğu kullanılır. Tek bölgeye kilitli hesapta bölge seçiminin etkisi bu şekilde gösterilir.

### 5.3 Boşta kaynak demosu
Terraform'un açtığı `green-idle-demo` (t3.small) makinesinde hiçbir şey çalışmıyor. Yaklaşık 35–45 dakika sonra:
- `aws logs tail /aws/lambda/green-reaper --region eu-north-1` → `"action": "downsize->t3.micro"`
- SNS e-postası: "Green scheduler: boşta kaynak bulundu"
- EC2 konsolunda instance type `t3.micro` olmuş olmalı.
Sadece durdurma davranışını görmek için `terraform.tfvars`'a `idle_demo_vm_on_idle = "stop"` ekleyip `terraform apply`.

Reaper'ı hemen tetiklemek için (beklemeden):
```bash
aws lambda invoke --region eu-north-1 --function-name green-reaper out.json && cat out.json
```

### 5.4 Elle iş gönderme ve planlayıcıyı tetikleme
```bash
aws lambda invoke --region eu-north-1 --function-name green-submit \
  --cli-binary-format raw-in-base64-out \
  --payload '{"experiment_id":"deneme","jobs":[{"est_minutes":3,"work_seconds":180,"slack_hours":2,"mode":"carbon"}]}' out.json
aws lambda invoke --region eu-north-1 --function-name green-planner out.json && cat out.json
```

## 6. Simülasyonlar (bulut gerekmez)

```bash
python experiments/offline_sim.py                    # results/offline/
cd simulation/cloudsim
mvn -q compile exec:java                             # results/cloudsim/ (5000 iş, ≈ 5 sn)
mvn -q compile exec:java -Dexec.args="../../src/green_scheduler/data/carbon_profiles_synthetic.csv 3000 ../../results/cloudsim"
cd ../.. && python experiments/plot_cloudsim.py
```
> CloudSim'de iş sayısı çok artırılırsa (ör. 10.000+) kuyruklar uzadığı için simülasyon dakikalar sürebilir.

Gerçek karbon verisiyle tekrar etmek için saatlik CSV'yi `timestamp_utc,zone,carbon_intensity` formatına getir ve `--profile` ile ver.

## 7. Ekran görüntüleri (rapor eki için kontrol listesi)

`docs/screenshots/` klasörüne:
- [ ] Batch → Job queues (`green-queue`)
- [ ] Batch → Jobs: Stockholm'de SUCCEEDED olmuş bir carbon işi
- [ ] Lambda → green-planner → Monitor → Logs (karar satırları)
- [ ] DynamoDB → green-jobs → Explore items
- [ ] EventBridge → Scheduler → Schedules
- [ ] EC2: idle-demo makinesinin küçültülmüş hali + SNS e-postası
- [ ] Budgets → green-monthly
- [ ] Cost Explorer: servis bazlı günlük harcama (harcama özeti)
- [ ] (varsa) Billing → Customer Carbon Footprint Tool

## 8. Her şeyi sil (önemli!)

```bash
cd infra/terraform
terraform destroy          # "yes"
```
Sonra kontrol et:
- EC2 → Instances: `green-idle-demo` silinmiş (terminated).
- Batch: compute environment yok.
- CloudWatch → Log groups: `/aws/lambda/green-*` ve `/aws/batch/green` silinmiş.
- Ertesi gün Cost Explorer'da harcamanın durduğunu gör.
- CLI için oluşturduğun IAM kullanıcısının access key'ini sil veya devre dışı bırak.

## Sık karşılaşılan sorunlar

| Sorun | Çözüm |
|---|---|
| İşler `RUNNABLE`'da takılı | Bölgede default VPC/public subnet yok veya Fargate kotası 0. VPC konsolunda "Create default VPC" yap, Service Quotas'ta Fargate vCPU kotasını kontrol et. |
| `CannotPullContainerError` | Güvenlik grubu çıkışına veya `assignPublicIp=ENABLED`'a dokunma. Subnet'in internet gateway'i olmalı (default VPC'de var). |
| Planlayıcı logunda `HTTP 401/403` | API anahtarı yanlış ya da o zone için yetkin yok. SSM değerini kontrol et. |
| `AccessDeniedException` (Lambda → Batch) | `terraform apply`'ı tekrar çalıştır. IAM yayılması birkaç saniye sürebilir. |
| Reaper hiçbir şey yapmıyor | Makine 30 dk'dan yeni ya da CloudWatch'ta henüz 5 dakikalık veri yok. Bekle veya `IDLE_MINUTES`'i düşür. |
