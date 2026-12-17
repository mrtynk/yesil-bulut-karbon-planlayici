# Yeşil Bulut: Karbon Farkındalıklı İş Yükü Planlama

**Bulut Bilişim Dersi · Proje 32 (Araştırma odaklı)**
**Öğrenci:** Mert Yanık · **No:** 231118070
**Bulut sağlayıcı:** Amazon Web Services (AWS) · **Çalıştırma bölgesi:** eu-north-1 (Stockholm) · **İzlenen bölgeler:** eu-central-1, eu-west-3, eu-west-1

> Bu README aynı zamanda proje raporudur (amaç, mimari, kurulum, sonuçlar, maliyet).
> **Demo videosu:** https://youtu.be/izb7xBTupDI

---

## İçindekiler
1. [Özet](#1-özet)
2. [Amaç ve motivasyon](#2-amaç-ve-motivasyon)
3. [Mimari](#3-mimari)
4. [Planlama algoritması](#4-planlama-algoritması)
5. [Karbon ve maliyet hesabı](#5-karbon-ve-maliyet-hesabı)
6. [Kurulum ve çalıştırma](#6-kurulum-ve-çalıştırma)
7. [Deney tasarımı](#7-deney-tasarımı)
8. [Sonuçlar](#8-sonuçlar)
9. [Maliyet analizi](#9-maliyet-analizi)
10. [Tartışma ve sınırlılıklar](#10-tartışma-ve-sınırlılıklar)
11. [Güvenlik](#11-güvenlik)
12. [Proje yapısı](#12-proje-yapısı)
13. [Kaynaklar](#13-kaynaklar)
14. [Yapay zekâ kullanım beyanı](#14-yapay-zekâ-kullanım-beyanı)

---

## 1. Özet

Bir veri merkezinin harcadığı elektriğin ne kadar "kirli" olduğu, bağlı olduğu şebekeye ve günün saatine göre büyük ölçüde değişir. İsveç veya Fransa şebekesinde bir kilovatsaat elektrik birkaç on gram CO₂e salıma yol açarken, Almanya veya İrlanda'da bu değer yüzlerce gramdır. Aynı şebekede bile öğlen güneş enerjisi devredeyken yoğunluk düşer, akşam zirvesinde yükselir.

Bu projede, hemen bitmesi gerekmeyen **toplu işleri** (gece raporları, veri işleme, model eğitimi) **elektriğin en temiz olduğu bölgeye ve saate** kaydıran bir planlayıcı geliştirdim. Planlayıcı serverless çalışır (EventBridge Scheduler + Lambda), bölgelerin anlık ve tahmini karbon yoğunluğunu Electricity Maps API'sinden alacak şekilde yazıldı (API artık yalnızca ücretli planda sunulduğu için gerçek deneyde, ülke ortalamalarına göre üretilmiş **sentetik** saatlik profil kullanıldı; bkz. §7), işi son teslim zamanını (deadline) kaçırmayacak şekilde **AWS Batch (Fargate)** kuyruğuna gönderir. Kod ve Terraform dört bölgeyi destekler. Ancak kullandığım AWS hesabı (yeni kayıt akışındaki "project" hesabı) hesaplamaya yalnızca **Stockholm (eu-north-1)** bölgesinde izin verdiği için gerçek bulutta işler Stockholm'de çalıştı. Frankfurt, Paris ve Dublin şebekeleri canlı olarak izlenip **karşı-olgusal** karşılaştırma yapıldı (bkz. §7.1). Ayrıca etiketli EC2 makinelerini izleyip **boşta kalanları otomatik kapatır veya küçültür**.

Sonuçlar üç seviyede karşılaştırıldı: (1) gerçek AWS deneyi, (2) aynı planlayıcı koduyla 4 haftalık çevrim dışı simülasyon, (3) kapasite ve kuyruk etkilerini görmek için CloudSim Plus ile 5000 işlik büyük ölçekli simülasyon. Simülasyonlarda, "her iş tek bölgede ve hemen" senaryosuna göre salım **yaklaşık %91 azaldı**; maliyet artmadı (aksine %3 düştü), ortalama ek bekleme 1 saatin altında kaldı. Sadece zaman kaydırmanın (veri bölge dışına çıkamıyorsa) etkisi **%11–12** oldu. Büyük ölçekte herkesin aynı "temiz" bölgeye yığılması son teslim kaçırmalarına yol açtı; planlayıcıya eklediğim **kapasite rezervasyonu** bu oranı %3,2'den %1,9'a indirdi.

## 2. Amaç ve motivasyon

Ödevde istenenler ve bu projede karşılıkları:

| İstenen | Bu projede |
|---|---|
| Toplu işlerin temiz bölge ve saate kaydırılması | `green-planner` Lambda'sı, `planner.py` algoritması |
| Bulut bölgelerinin anlık karbon yoğunluğunu sorgulayan planlayıcı | Electricity Maps `carbon-intensity/latest` ve `/forecast` |
| İşi en uygun bölgede kuyruğa alma | 4 bölgede AWS Batch (Fargate) kuyruğu, `SubmitJob` |
| Boşta kalan VM'leri kapatma veya küçültme | `green-reaper` Lambda'sı (CloudWatch CPU metriği) |
| Tek bölge / hemen çalıştırma senaryosu ile karşılaştırma | Her iş iki kez gönderilir: `mode=baseline` ve `mode=carbon` |
| Karbon, maliyet ve gecikme karşılaştırması | `collect_results.py`, `offline_sim.py` |
| Bulut fonksiyonları + zamanlayıcı | AWS Lambda + Amazon EventBridge Scheduler |
| Birden fazla bölgede AWS Batch | eu-central-1, eu-north-1, eu-west-3, eu-west-1 |
| Carbon Aware SDK veya Electricity Maps API | Electricity Maps API (sağlayıcı arayüzü değiştirilebilir) |
| Bulut karbon raporlama araçları | AWS Customer Carbon Footprint Tool (bkz. §10) |
| Büyük ölçek için CloudSim Plus simülasyonu | `simulation/cloudsim` (CloudSim Plus 8.5.7) |

**Neden AWS?** AWS Batch'in Fargate modunda sanal makine yönetmeden, saniyeler içinde konteyner iş çalıştırılabiliyor ve boşta ücret yok. Lambda, DynamoDB ve EventBridge Scheduler kullanım bazlı ücretlendirildiği için planlayıcının kendisi pratikte ücretsiz çalışıyor. AWS provider 6.x'te gelen kaynak düzeyinde `region` argümanı, Terraform ile aynı modülü dört bölgeye tek döngüyle kurmayı kolaylaştırdı.

**Neden bu bölgeler?** Simülasyonlarda ev bölgesi olarak Türkiye'ye en yakın büyük bölge olan Frankfurt (eu-central-1) seçildi. Diğer üç bölge, birbirinden çok farklı şebekeleri temsil ediyor: İsveç (hidroelektrik ve nükleer, çok düşük), Fransa (nükleer ağırlıklı, düşük), İrlanda (gaz ve rüzgâr, yüksek ve çok değişken).

## 3. Mimari

![Mimari diyagram](docs/architecture.png)

Diyagramın kaynağı: [`docs/architecture.dot`](docs/architecture.dot) (SVG: [`docs/architecture.svg`](docs/architecture.svg)).

### Bileşenler

| Bileşen | AWS servisi | Görevi |
|---|---|---|
| İş gönderme | Lambda `green-submit` | İşi `QUEUED` durumunda DynamoDB'ye yazar: tahmini süre, son teslim zamanı, vCPU/bellek, mod |
| Planlayıcı | Lambda `green-planner` | 5 dakikada bir tetiklenir: karbon sinyalini toplar, Batch işlerini takip eder, kuyruktaki işler için yer ve zaman kararı verir |
| Zamanlayıcı | EventBridge Scheduler | Planlayıcıyı 5 dk, boşta kaynak avcısını 15 dk'da bir çağırır |
| İş kuyruğu ve durum | DynamoDB `green-jobs` (+ `status-index` GSI) | İş yaşam döngüsü: `QUEUED → SUBMITTED → RUNNING → SUCCEEDED/FAILED` |
| Karbon günlüğü | DynamoDB `green-carbon-log` (TTL 60 gün) | Her tetiklemede her bölgenin yoğunluğu. İş bitince, çalıştığı aralığın ortalaması buradan hesaplanır |
| Hesaplama | AWS Batch on Fargate (çalıştırma bölgeleri) | Toplu işi konteynerde çalıştırır. `max_vcpus=4` maliyet tavanıdır |
| İş kodu | `workload/job.py` | CPU yoğun örnek iş (Monte Carlo). Base64 olarak iş tanımına gömülür, ECR gerekmez |
| Boşta kaynak avcısı | Lambda `green-reaper` + CloudWatch | `GreenScheduler=managed` etiketli EC2'lerin son 30 dk CPU'su %5 altındaysa durdurur ya da bir boy küçültür |
| Gizli anahtar | SSM Parameter Store (SecureString) | Electricity Maps API anahtarı. Kodda ve Terraform state'inde yok |
| Bildirim | SNS `green-alerts` | Başarısız iş ve boşta kaynak bildirimleri e-postaya |
| Maliyet koruması | AWS Budgets | 5 USD'nin %80'i aşılınca veya aşılması öngörülünce e-posta |
| Altyapı | Terraform (`infra/terraform`) | Tüm kaynaklar tek komutla kurulur ve silinir |

### Hesap kısıtı ve tek bölge modu
AWS'nin 2026'daki yeni kayıt akışında açılan "project" hesaplarına AWS tarafından değiştirilemeyen bir servis kontrol ilkesi (SCP, `RegionRestrictionSecurityControlPolicy`) uygulanıyor. Bu ilke hesaplama servislerine yalnızca hesabın seçili bölgesinde izin veriyor. Benim hesabımda bu bölge eu-north-1. Frankfurt'ta `terraform apply` denediğimde `ec2:DescribeVpcs ... explicit deny in a service control policy` hatası aldım. Bu yüzden sistem iki tür bölgeyle çalışıyor:
- **Çalıştırma bölgeleri** (`regions`, burada sadece eu-north-1): İşler buralarda çalıştırılır. Batch kuyruğu, iş tanımı ve VM yalnızca burada kurulur.
- **İzlenen bölgeler** (`shadow_regions`: eu-central-1, eu-west-3, eu-west-1): Bu bölgelerde kaynak kurulmaz. Planlayıcı yalnızca şebeke yoğunluklarını kaydeder. Her iş bittiğinde, "aynı iş aynı saatlerde orada çalışsaydı" salımı (`counterfactual_g`) **gerçek ölçülen yoğunlukla** hesaplanır.

Standart (advanced) bir AWS hesabında `terraform.tfvars` dosyasına `regions = ["eu-central-1", "eu-north-1", "eu-west-3", "eu-west-1"]` yazmak, sistemi kod değişikliği olmadan gerçek çok bölgeli moda geçirir.

### Bir işin yolculuğu
1. `run_experiment.py` → `green-submit` → işler `QUEUED`.
2. 5 dakika içinde `green-planner` çalışır. 4 bölgenin anlık değeri ve 24 saatlik tahmini alınır, `green-carbon-log`'a yazılır.
3. Her iş için karar verilir: **şimdi X bölgesinde çalıştır** veya **k saat bekle** (gerekçesiyle birlikte `reason` alanına yazılır).
4. "Şimdi" kararında iş o bölgedeki `green-queue` kuyruğuna gönderilir (`SUBMITTED`). Fargate görevi başlar (`RUNNING`).
5. Sonraki tetiklemelerde `DescribeJobs` ile durum izlenir. İş bitince gerçek başlangıç ve bitiş zamanından **çalışma süresi, enerji, salım, maliyet, gecikme, deadline durumu** hesaplanıp kaydedilir.

## 4. Planlama algoritması

Kaynak: [`src/green_scheduler/planner.py`](src/green_scheduler/planner.py). Bulut çağrısı içermeyen saf bir fonksiyondur. Bu sayede aynı kod Lambda'da, testlerde ve simülasyonda kullanılır.

Bir işin tahmini süresi *d* saat, son teslim zamanı *D*, şimdiki zaman *t₀* olsun. Her bölge *r* ve her başlangıç ofseti *k* (saat) için, işin çalışacağı pencerenin ortalama tahmini yoğunluğu hesaplanır:

```
skor(r, k) = ortalama( I_r(t₀+k), I_r(t₀+k+1), …, I_r(t₀+k+d−1) )      koşul: t₀ + k + d ≤ D
```

```
en_iyi_şimdi   = min_r skor(r, 0)
en_iyi_gelecek = min_{r, k≥1} skor(r, k)

eğer  son başlama zamanı bir sonraki tetiklemeden önce geliyorsa   → ŞİMDİ, en temiz bölgede çalıştır  (deadline garantisi)
eğer  en_iyi_şimdi ≤ en_iyi_gelecek · (1 + %5)
      veya en_iyi_şimdi − en_iyi_gelecek < 10 g/kWh                → ŞİMDİ çalıştır  (anlamsız beklemeyi önle)
aksi halde                                                         → BEKLE (bir sonraki tetiklemede yeniden değerlendirilir)
```

Tasarım kararları:
- **Her tetiklemede yeniden karar:** Bekleyen işin bölgesi veya saati kilitlenmez. Tahmin güncellenirse karar da güncellenir.
- **Tahmin yoksa:** Electricity Maps'in tahmin uç noktası hesabımda kapalıysa planlayıcı sadece "şu an en temiz bölge" (mekânsal) kararı verir.
- **Oransal ve mutlak eşik:** İsveç'te 30 yerine 26 g/kWh için 4 saat beklemek anlamsızdır. Bu yüzden iki eşik birlikte kullanılır (`TOLERANCE`, `MIN_SAVING_G`).
- **İzinli bölgeler:** Bir iş için `allowed_regions` verilebilir (ör. KVKK/GDPR gereği veri yalnızca Frankfurt'ta işlenebiliyorsa). O zaman sadece zamansal kaydırma yapılır.
- **Kapasite rezervasyonu (CloudSim'de):** Büyük ölçekte herkes aynı temiz bölgeye ve saate yığılırsa kuyruk oluşur. Planlayıcının bölge×saat doluluk tablosu tutması bu sorunu azaltır (bkz. §8.3).

## 5. Karbon ve maliyet hesabı

**Enerji:** AWS gerçek güç tüketimini paylaşmadığı için Cloud Carbon Footprint (CCF) metodolojisi kullanıldı ([`emissions.py`](src/green_scheduler/emissions.py)):

```
güç (W)       = vCPU × [0,74 + u × (3,5 − 0,74)] + bellek_GB × 0,392
enerji (kWh)  = güç × süre_saat × PUE(1,135) / 1000
salım (gCO₂e) = enerji × şebeke_yoğunluğu (gCO₂e/kWh)
```

İşler CPU'yu tam kullandığı için *u = 1* alındı. 1 vCPU + 2 GB'lık bir iş saatte yaklaşık **4,86 Wh** harcar.

**Şebeke yoğunluğu:** İş bittiğinde, işin **gerçekten çalıştığı aralıkta** planlayıcının topladığı ölçümlerin ortalaması kullanılır (karar anındaki tahmin değil). Böylece tahmin hatası sonuçları iyimser göstermez.

**Maliyet:** AWS Price List API'den alınan Fargate (Linux/x86, on-demand) fiyatları ([`scripts/fetch_fargate_prices.py`](scripts/fetch_fargate_prices.py), Aralık 2026):

| Bölge | Şebeke | vCPU-saat | GB-saat | 1 vCPU + 2 GB / saat |
|---|---|---|---|---|
| eu-central-1 Frankfurt | DE | 0,04656 $ | 0,00511 $ | 0,0568 $ |
| eu-north-1 Stockholm | SE-SE3 | 0,04450 $ | 0,00490 $ | 0,0543 $ |
| eu-west-3 Paris | FR | 0,04860 $ | 0,00530 $ | 0,0592 $ |
| eu-west-1 Dublin | IE | 0,04048 $ | 0,004445 $ | 0,0494 $ |

İlginç bir sonuç: en temiz bölge (Stockholm), ev bölgesinden (Frankfurt) **%4 daha ucuz**. Yani bu senaryoda karbon ve maliyet hedefleri çelişmiyor. Paris ise biraz daha pahalı.

## 6. Kurulum ve çalıştırma

Ayrıntılı, adım adım rehber: **[docs/KURULUM.md](docs/KURULUM.md)**. Kısaca:

```bash
# 0) Gereksinimler: AWS CLI v2 (aws configure), Terraform ≥ 1.6, Python ≥ 3.11, (simülasyon için) Java 21 + Maven
pip install -e ".[dev]"
python -m pytest                      # 11 test: algoritma, emisyon, Lambda akışı (moto), reaper

# 1) Altyapı
cd infra/terraform
cp terraform.tfvars.example terraform.tfvars   # alert_email değerini yaz
terraform init && terraform apply
# SNS ve Budgets e-postalarındaki onay linkine tıkla

# 2) Electricity Maps anahtarı (yoksa sistem sentetik profille "simülasyon modunda" çalışır)
aws ssm put-parameter --region eu-north-1 --name /green/electricitymaps-key \
    --type SecureString --overwrite --value <ANAHTAR>

# 3) Deney
python experiments/run_experiment.py --experiment exp1 --jobs 10 --work-seconds 300 --slack-hours 6
python experiments/collect_results.py --experiment exp1         # işler bitince

# 4) Simülasyonlar (bulut gerektirmez)
python experiments/offline_sim.py
cd simulation/cloudsim && mvn -q compile exec:java && cd ../.. && python experiments/plot_cloudsim.py

# 5) Her şeyi sil
cd infra/terraform && terraform destroy
```

## 7. Deney tasarımı

### 7.1 Gerçek bulut deneyi
- **İş seti:** 10 iş, her biri 2,5 / 5 / 7,5 dakikalık CPU yoğun Monte Carlo hesabı, 1 vCPU + 2 GB Fargate, son teslim = gönderim + 6 saat + süre.
- **İki senaryo, aynı anda:** Her iş iki kopya halinde gönderilir. `baseline` kopyası ev bölgesinde (eu-north-1) hemen çalışır. `carbon` kopyası planlayıcının kararına bırakılır: tek bölgede yalnızca **zamansal kaydırma** yapılabilir. Aynı anda gönderildikleri için iki senaryo aynı şebeke koşullarıyla karşılaştırılır.
- **Bölge seçiminin etkisi (karşı-olgusal):** Ödevdeki "her zaman tek bölge, hemen" senaryosu Frankfurt için hesaplanır. `baseline` işlerinin gerçek çalışma saatlerinde Frankfurt şebekesinin ölçülen yoğunluğu kullanılır ve iş Frankfurt'ta çalışsaydı oluşacak salım bulunur. Enerji modeli aynı kalır, değişen tek şey şebekedir. Bu bir ölçüm değil, ölçülmüş şebeke verisiyle yapılmış bir hesaptır. Raporda da böyle sunulur.
- **Boşta kaynak demosu:** Terraform, `GreenScheduler:OnIdle=downsize` etiketli bir `t3.small` açar ve hiçbir şey çalıştırmaz. 30 dakika sonra reaper makineyi `t3.micro`'ya küçültür ve e-posta gönderir.

### 7.2 Çevrim dışı simülasyon (`experiments/offline_sim.py`)
Planlayıcının **aynı** `decide()` fonksiyonu, 28 günlük saatlik profil üzerinde 15 dakikalık tetiklemelerle yeniden oynatılır. 500 iş, süre 15–120 dk, esneklik 2–12 saat. Planlayıcı tahmini %10 Gauss gürültüsüyle görür; salım ise gerçek profil değeriyle hesaplanır. Dört senaryo: tek bölge/hemen, sadece zaman, sadece bölge, zaman+bölge.

### 7.3 CloudSim Plus simülasyonu (`simulation/cloudsim`)
4 veri merkezi (AWS bölgelerini temsilen), sınırlı kapasite (DE 30, SE 12, FR 18, IE 18 eşzamanlı iş), 5000 iş, 28 gün. Her bölgenin kapasitesi space-shared zamanlayıcılı çok çekirdekli bir VM ile modellenir: çekirdekler doluysa iş kuyrukta bekler. Gerçek başlangıç ve bitiş zamanlarını CloudSim belirler. Altı senaryo: yukarıdaki dördüne ek olarak **kapasite rezervasyonlu** iki varyant.

### 7.4 Karbon verisi hakkında önemli not
Simülasyonlarda kullanılan saatlik profil ([`carbon_profiles_synthetic.csv`](src/green_scheduler/data/carbon_profiles_synthetic.csv)) **sentetiktir**, gerçek ölçüm değildir. [`scripts/generate_synthetic_profiles.py`](scripts/generate_synthetic_profiles.py) ile, bu şebekelerin kabaca bilinen ortalama seviyelerine (SE ≈ 30, FR ≈ 45, IE ≈ 290, DE ≈ 320 g/kWh) yakın olacak şekilde, güneş (öğlen düşüşü), akşam zirvesi ve rüzgâr (kalıcı rastgele dalgalanma) etkileriyle üretildi. Gerçek bulut deneyinde ise Electricity Maps'in canlı verisi kullanılır ve her kayıtta `provider` alanı hangi kaynağın kullanıldığını gösterir. Gerçek saatlik CSV ile simülasyon tekrar çalıştırılabilir: `offline_sim.py --profile gercek.csv`.

![Karbon profilleri](results/offline/01_karbon_profilleri.png)

## 8. Sonuçlar

### 8.1 Gerçek AWS deneyi (17 Aralık 2026, eu-north-1)

**Kurulum:** 10 iş × 2 senaryo = 20 Fargate işi (1 vCPU, 2 GB, 2,5–7,5 dk CPU yoğun Monte Carlo hesabı), esneklik 3 saat. Planlayıcı 5 dakikada bir çalıştı. Batch kuyruğunda aynı anda en fazla 4 iş çalışabiliyordu (`max_vcpus = 4`). Karbon sinyali sentetik profilden geldi (`"provider": "profile"`), çünkü Electricity Maps API'si ücretli. İş süreleri, maliyet ve gecikmeler ise gerçek AWS ölçümleri.

| Senaryo | İş | Başarılı | Toplam salım (g CO₂e) | Ort. yoğunluk (g/kWh) | Maliyet ($) | Ort. gecikme (dk) | Ort. çalışma (dk) | Deadline |
|---|---|---|---|---|---|---|---|---|
| Hemen (eu-north-1) | 10 | 10 | 0,169 | 35,4 | 0,054 | 7,1 | 5,92 | 10/10 |
| Karbon farkındalıklı (zaman kaydırma) | 10 | 10 | 0,167 | 35,0 | 0,053 | 22,7 | 5,90 | 10/10 |

**Karşı-olgusal karşılaştırma.** Aynı 10 iş, aynı saatlerde ve hemen, başka bir bölgede çalışsaydı oluşacak salım. Hesapta her bölgenin planlayıcının o saatlerde kaydettiği yoğunluğu kullanıldı:

| Bölge | Toplam salım (g CO₂e) | Stockholm'e göre |
|---|---|---|
| eu-west-1 Dublin | 1,402 | 9,3 kat |
| **eu-central-1 Frankfurt (ödevdeki "tek bölge, hemen")** | **1,174** | 7,8 kat |
| eu-north-1 Stockholm | 0,152 | 1 |
| eu-west-3 Paris | 0,116 | 0,76 kat |

![Bulut karşılaştırma](results/cloud/exp1/07_bulut_karsilastirma.png)
![Zaman çizelgesi](results/cloud/exp1/08_karar_zaman_cizelgesi.png)
![Karşı-olgusal](results/cloud/exp1/09_bolge_karsi_olgusal.png)

**Yorum:**
- **Bölge seçimi belirleyici.** İşler Frankfurt yerine Stockholm'de çalıştığında salım 1,174 g'dan 0,167 g'a indi. Bu, **%86 azalma** demek. Simülasyondaki %91 sonucuyla tutarlı.
- **Zaman kaydırmanın katkısı burada küçük kaldı (%0,9).** İsveç şebekesi gün içinde zaten düz ve düşük. 3 saatlik pencerede saatler arasındaki fark birkaç gram/kWh'ten ibaret. Planlayıcı karbon işlerini bir sonraki saat dilimine kadar yaklaşık 5 dakika bekletti. Zamansal kaydırma, Almanya gibi güneş ağırlıklı ve gün içinde çok değişen şebekelerde anlamlı (simülasyonda %11–12).
- **Ek gecikme 15,6 dk oldu.** Bunun yaklaşık 5 dakikası planlayıcının bilinçli beklemesi. Kalanı ise Batch kuyruğundaki 4 eşzamanlı iş sınırından geliyor: karbon işleri, önce gönderilen baseline işlerinin arkasında sıraya girdi. Tüm işler son teslim zamanından çok önce bitti.
- **Maliyet farkı yok** (0,054 $ ve 0,053 $). Aynı bölge, aynı süre.
- **Çok bölgeli hesapta en iyi seçim Paris olurdu.** Deney saatlerinde Paris şebekesi Stockholm'den de temizdi (0,116 g). Standart bir hesapta planlayıcı bu işleri Paris'e gönderirdi.

**Boşta kaynak demosu (gerçek AWS, 17.12.2026):** Reaper Lambda'sı 15 dakikada bir çalıştı ve iki adımda müdahale etti (CloudWatch günlüğü `/aws/lambda/green-reaper`):

| Saat (UTC) | Makine tipi | Son 30 dk en yüksek CPU | Eylem |
|---|---|---|---|
| 13:18 | t3.small | %4,49 | `downsize->t3.micro` (durdur, tipi küçült, yeniden başlat) |
| 14:03 | t3.micro | %0,52 | `stop` (daha küçük tip tanımlı değil, makine durduruldu) |

Son durum: `t3.micro / stopped`. Her eylem SNS konusu `green-alerts` üzerinden yayınlandı. Bu ilk turda e-posta aboneliği henüz onaylanmadığı için e-postalar ulaşmadı. Abonelik onaylandıktan sonra makine yeniden t3.small yapılıp başlatıldı. Reaper 18:33'te (UTC+3) onu tekrar t3.micro'ya küçülttü (en yüksek CPU %0,47) ve bu kez e-posta ulaştı:

![SNS e-postası](docs/screenshots/04_sns_eposta.png)

![EC2: küçültülmüş demo makinesi](docs/screenshots/03_ec2_idle_demo_t3micro.png)

**Ek: konsol ekran görüntüleri** (`docs/screenshots/`)

AWS Batch: 20 işin tamamı `Succeeded` durumunda:

![Batch işleri](docs/screenshots/01_batch_isler.png)

DynamoDB `green-jobs`: her işin bölgesi, maliyeti ve karşı-olgusal salımı:

![DynamoDB](docs/screenshots/02_dynamodb_green_jobs.png)

Planlayıcının karar kayıtları CloudWatch Logs'ta tutulur (`aws logs tail /aws/lambda/green-planner --region eu-north-1`), örnek satır §8.1'de verilmiştir.

### 8.2 Çevrim dışı simülasyon (500 iş, 28 gün, %10 tahmin hatası)

| Senaryo | Salım (kg CO₂e) | Azalma | Ort. yoğunluk (g/kWh) | Ort. bekleme | p95 bekleme | Maliyet ($) | Kaçan deadline |
|---|---|---|---|---|---|---|---|
| Tek bölge, hemen | 0,764 | – | 317,0 | 0 sa | 0 sa | 28,06 | 0 |
| Sadece zaman (DE) | 0,681 | %10,9 | 279,3 | 2,24 sa | 8,75 sa | 28,06 | 0 |
| Sadece bölge | 0,070 | %90,9 | 29,2 | 0 sa | 0 sa | 27,27 | 0 |
| **Zaman + bölge** | **0,069** | **%91,0** | **28,9** | **0,14 sa** | **0,75 sa** | **27,25** | **0** |

![Senaryo karşılaştırma](results/offline/02_senaryo_karsilastirma.png)

Gözlemler:
- **Mekânsal kaydırma baskın etki.** Bölgeler arasındaki fark (≈ 10 kat) gün içindeki farktan (≈ %30) çok daha büyük. Bu yüzden "sadece bölge" bile %90 azaltma sağlıyor.
- **Zamansal kaydırma tek başına da işe yarıyor.** Veri Frankfurt dışına çıkamıyorsa işler öğlen güneş saatlerine kayıyor (aşağıdaki grafik). Salım %11 azalıyor ama ortalama 2,2 saat bekleme gerekiyor.
- **Zaman + bölge** en düşük salımı veriyor. Ek kazanç küçük (İsveç'te gün içi fark az), ama çok az ek beklemeyle geliyor.
- **Maliyet artmıyor.** İşlerin çoğu Stockholm'e gittiği için maliyet %3 düşüyor.

![Saatlik dağılım](results/offline/03_saatlik_dagilim.png)
![Bölge dağılımı](results/offline/04_bolge_dagilimi.png)

### 8.3 CloudSim Plus (5000 iş, sınırlı kapasite)

| Senaryo | Salım (kg) | Azalma | Ort. yoğunluk | Ort. bekleme | p95 bekleme | Kaçan deadline |
|---|---|---|---|---|---|---|
| Tek bölge, hemen | 7,51 | – | 318,1 | 0,00 sa | 0,0 sa | %0,00 |
| Sadece zaman | 6,57 | %12,5 | 277,1 | 3,21 sa | 10,0 sa | %2,62 |
| Sadece zaman + kapasite | 6,59 | %12,3 | 277,6 | 3,24 sa | 10,0 sa | **%0,98** |
| Sadece bölge | 0,70 | %90,7 | 29,6 | 0,05 sa | 0,3 sa | %0,00 |
| Zaman + bölge | 0,68 | %91,0 | 28,4 | 1,07 sa | 8,0 sa | %3,16 |
| **Zaman + bölge + kapasite** | **0,68** | **%91,0** | **28,5** | **1,13 sa** | **8,0 sa** | **%1,88** |

![CloudSim karşılaştırma](results/cloudsim/05_cloudsim_karsilastirma.png)

Büyük ölçekte yeni bir sorun ortaya çıkıyor: **sürü etkisi (herding)**. Herkes aynı temiz bölgeye ve aynı temiz saate yöneldiğinde, o bölgenin kapasitesi aşılıyor. İşler kuyrukta bekliyor ve bir kısmı son teslim zamanını kaçırıyor. Bu etki birkaç işlik gerçek deneyde ve kapasite sınırı olmayan çevrim dışı simülasyonda görünmüyor. CloudSim simülasyonunun projeye asıl katkısı bunu göstermesi.

Planlayıcıya bölge×saat **kapasite rezervasyonu** eklendiğinde (doluluk %90'ı geçecekse o pencere aday olmaz), salım neredeyse hiç değişmeden kaçan deadline oranı %3,16'dan %1,88'e (zaman+bölge) ve %2,62'den %0,98'e (sadece zaman) düştü.

![Kapasite etkisi](results/cloudsim/06_kapasite_etkisi.png)

## 9. Maliyet analizi

### 9.1 Projenin kendi maliyeti (tahmini, aylık)

| Kalem | Kullanım | Tahmini maliyet |
|---|---|---|
| Lambda (planner 5 dk, reaper 15 dk, submit) | ≈ 11.500 çağrı/ay, 256 MB | Ücretsiz katman içinde (≈ 0 $) |
| EventBridge Scheduler | ≈ 11.500 çağrı/ay | Ücretsiz katman içinde (14 milyon/ay) |
| DynamoDB (on-demand) | Birkaç bin yazma/okuma | < 0,01 $ |
| SSM Parameter Store (standart) | 1 parametre | Ücretsiz |
| SNS e-posta | Birkaç bildirim | Ücretsiz katman içinde |
| CloudWatch Logs | Birkaç MB, 7–14 gün saklama | < 0,05 $ |
| AWS Batch | Ek ücret yok, Fargate ücretlendirilir | – |
| Fargate deneyi | 20 iş × ≈ 5 dk × 0,055 $/sa | ≈ 0,10 $ |
| Demo EC2 (t3.small → t3.micro, sonra durdurulur) | ≈ 1 saat | ≈ 0,03 $ |
| **Toplam** | | **≈ 0,2 $ (Budgets eşiği: 5 $)** |

**Gerçek harcama:** Cost Explorer, deneyin yapıldığı aya kadar **0,00 $** gösteriyor. Hesap Free Plan'da ve tüm kullanım ücretsiz katmana/kredilere düşüyor. Deneyin kendi ölçtüğü Fargate maliyeti 20 iş için yaklaşık **0,107 $**'dır (§8.1). Ayrıca 5 $'lık bir AWS Budgets uyarısı kurulmuştur.

![Cost Explorer](docs/screenshots/05_cost_explorer.png)

Hesap AWS **Free Plan**'da olduğu için fatura oluşamaz. Harcama, hesaba tanımlı kredilerden düşülür.

### 9.2 Karbon ve maliyet ödünleşimi
Bu dört bölge için karbon ve maliyet hedefleri aynı yönde: Stockholm hem en temiz hem ikinci en ucuz bölge. Paris temiz ama ≈ %4 pahalı. Dublin en ucuz ama kirli. Yani "en ucuz bölge" stratejisi (Dublin) karbonu azaltmaz; "en temiz bölge" stratejisi ise maliyeti artırmaz. Gerçek hayatta ek maliyet kalemleri, bölgeler arası **veri transferi** (AWS'de bölgeler arası çıkış ≈ 0,02 $/GB) ve gecikme olabilir. Bu projede iş girdisi yok, ama büyük veri işleyen işlerde planlayıcıya veri taşıma maliyeti ve karbonu da eklenmeli (bkz. §10).

## 10. Tartışma ve sınırlılıklar

1. **Sentetik simülasyon verisi.** Simülasyonlardaki mutlak sayılar sentetik profile bağlı. Yüzde azaltmanın büyüklüğü, gerçek şebekelerde de bölgeler arası farkın büyük olmasından geliyor. Gerçek veriyle teyit için Electricity Maps'in geçmiş verisi `--profile` ile verilebilir.
2. **Ortalama (average) ve marjinal yoğunluk.** Electricity Maps ortalama yoğunluk verir. Bir işin şebekeye etkisini en doğru yansıtan, marjinal yoğunluktur (WattTime). Planlayıcının sağlayıcı arayüzü (`CarbonProvider`) bunun eklenmesine izin veriyor.
3. **Enerji modeli bir tahmindir.** CCF katsayıları ortalama donanım varsayar. Gerçek Fargate donanımı, sunucu paylaşımı ve PUE bilinmiyor. Ancak tüm senaryolarda aynı model kullanıldığı için **göreli karşılaştırma** geçerli.
4. **Gömülü karbon (embodied) hesaba katılmadı.** Donanım üretim salımı her bölgede benzer kabul edildi. Bu varsayım yalnızca operasyonel salımı karşılaştırırken geçerlidir.
5. **AWS'nin kendi karbon aracıyla karşılaştırma.** AWS **Customer Carbon Footprint Tool** (Billing konsolu) salımı **aylık**, servis ve bölge bazında raporlar. Varsayılan olarak **piyasa bazlı** (yenilenebilir enerji alımları düşülmüş) değeri gösterir; filtreyle **konum bazlı** değere geçilebilir. Bu projede kullanılan Electricity Maps verisi konum bazlıdır, bu yüzden karşılaştırma konum bazlı değerle yapılmalı. Aylık veri birkaç hafta gecikmeyle yayımlanır (AWS Aralık 2025'te bu süreyi 21 güne indirdiğini duyurdu) ve panelde çözünürlük 1 kg CO₂e'dir. Bu projedeki deney birkaç gram salım ürettiği için araçta muhtemelen "0" görünür. Araç, büyük ölçekte ve uzun vadede doğrulama için uygundur, birkaç dakikalık işleri ölçmek için değil. Bu, planlayıcının kendi iş bazlı ölçümünü tutmasının da gerekçesidir.
6. **Sürü etkisi ve kapasite.** §8.3'te görüldüğü gibi, herkes aynı sinyale göre hareket ederse temiz bölge dolar. Gerçek AWS'de bu, Fargate kotası (`max_vcpus`) ve kuyruk bekleme süresi olarak görünür. Kapasite rezervasyonu Lambda planlayıcısına da taşınabilir (gelecek çalışma).
7. **Tahmin uç noktası erişimi.** Electricity Maps'in ücretsiz veya deneme erişiminde tahmin uç noktası kısıtlı olabilir. Bu durumda planlayıcı sadece mekânsal karar verir. Bu, salım azaltımının büyük kısmını yine korur (§8.2: "sadece bölge" %90,9).
8. **Tek bölgeye kilitli hesap.** Gerçek bulutta bölge kaydırma çalıştırılamadı, karşı-olgusal hesapla gösterildi. Bu hesap, gecikme ve veri transferi gibi taşıma maliyetlerini içermez. Gerçek çok bölgeli çalıştırma standart bir hesapla yapılabilir (kod hazır).
9. **Tek tetikleme gecikmesi.** Planlayıcı 5 dakikada bir çalıştığı için bir iş en fazla 5 dk ek gecikmeyle başlar. Gerekirse `green-submit` planlayıcıyı doğrudan çağırabilir.

**Gelecek çalışma:** Marjinal yoğunluk (WattTime) desteği, Lambda planlayıcısında kapasite rezervasyonu, veri transfer karbonu ve maliyeti, Spot Fargate ile maliyet düşürme, Carbon Aware SDK ile sağlayıcı soyutlaması.

## 11. Güvenlik

- **En az yetki:** Lambda rolü sadece bu projenin iki tablosuna, `green-queue`/`green-job*` Batch kaynaklarına, tek SSM parametresine ve tek SNS konusuna erişebilir. EC2 `Stop/Start/Modify` yetkisi IAM koşuluyla **sadece `GreenScheduler=managed` etiketli** makinelerle sınırlı. Böylece reaper başka bir makineyi yanlışlıkla kapatamaz.
- **Gizli anahtar kodda değil:** Electricity Maps anahtarı SSM'de SecureString (KMS ile şifreli). Terraform yalnızca `CHANGE_ME` yer tutucusunu oluşturur (`ignore_changes`). Gerçek değer state dosyasına girmez.
- **Gelen trafik yok:** Fargate güvenlik grubunda hiç inbound kural yok. Lambda'ların herkese açık URL'si yok. İşler `lambda invoke` ile, IAM kimlik bilgisiyle gönderilir.
- **Maliyet koruması:** AWS Budgets uyarısı, Batch `max_vcpus=4` tavanı, iş başına 1 saatlik zaman aşımı, log saklama süreleri (7–14 gün), karbon günlüğünde 60 günlük TTL.
- **Temizlik:** `terraform destroy` tüm kaynakları siler. Sonrasında Cost Explorer'da harcamanın durduğu kontrol edilir.

## 12. Proje yapısı

```
├── src/green_scheduler/          # Lambda paketi (Terraform bu klasörü zip'ler)
│   ├── planner.py                # karar algoritması (saf fonksiyon)
│   ├── carbon.py                 # Electricity Maps + CSV profil sağlayıcıları
│   ├── emissions.py              # enerji, salım, Fargate maliyeti
│   ├── regions.py                # bölge ↔ şebeke eşlemesi, fiyatlar
│   ├── store.py                  # DynamoDB erişimi
│   ├── handlers/{submit,planner,reaper}.py
│   └── data/carbon_profiles_synthetic.csv
├── workload/job.py               # Fargate'te çalışan örnek toplu iş
├── infra/terraform/              # tüm altyapı (4 bölge Batch modülü dahil)
├── experiments/                  # gerçek deney, sonuç toplama, çevrim dışı simülasyon, grafikler
├── simulation/cloudsim/          # CloudSim Plus (Java 21, Maven)
├── scripts/                      # sentetik profil üretimi, fiyat çekme
├── tests/                        # pytest (moto ile DynamoDB)
├── results/                      # simülasyon özetleri ve grafikler
└── docs/                         # mimari diyagram, kurulum, demo video planı
```

## 13. Kaynaklar

- Electricity Maps API dokümantasyonu: https://app.electricitymaps.com/docs (carbon-intensity/latest, carbon-intensity/forecast)
- Cloud Carbon Footprint metodolojisi: https://www.cloudcarbonfootprint.org/docs/methodology
- Green Software Foundation, Carbon Aware SDK: https://github.com/Green-Software-Foundation/carbon-aware-sdk
- AWS Batch on Fargate: https://docs.aws.amazon.com/batch/latest/userguide/fargate.html
- Amazon EventBridge Scheduler: https://docs.aws.amazon.com/scheduler/latest/UserGuide/what-is-scheduler.html
- AWS Customer Carbon Footprint Tool: https://docs.aws.amazon.com/awsaccountbilling/latest/aboutv2/ccft-overview.html
- AWS, "Carbon footprint data published within 21 days" (Aralık 2025): https://aws.amazon.com/about-aws/whats-new/2025/12/aws-reduces-publishing-time-carbon-footprint-data
- AWS Price List API: https://docs.aws.amazon.com/awsaccountbilling/latest/aboutv2/price-changes.html
- CloudSim Plus: https://cloudsimplus.org · M. C. Silva Filho vd., "CloudSim Plus: a Cloud Computing Simulation Framework Pursuing Software Engineering Principles for Improved Modularity, Extensibility and Correctness", IFIP/IEEE IM 2017.
- A. Radovanović vd., "Carbon-Aware Computing for Datacenters", IEEE Transactions on Power Systems, 2023.
- P. Wiesner vd., "Let's Wait Awhile: How Temporal Workload Shifting Can Reduce Carbon Emissions in the Cloud", ACM Middleware 2021.

## 14. Yapay zekâ kullanım beyanı

Bu projede **Claude (Anthropic)** yapay zekâ asistanı yoğun olarak kullanıldı:
- **Kod:** Planlayıcı modülleri, Lambda handler'ları, Terraform dosyaları, CloudSim Plus simülasyonu, deney betikleri ve testler yapay zekâ ile yazıldı. Kodu okudum, ana algoritmayı (`planner.py`) videoda kendim anlattım.
- **Bulut kurulumu:** Hesabımın yalnızca Stockholm bölgesine izin verdiği ortaya çıkınca, Stockholm'de çalıştırıp diğer bölgeleri karşı-olgusal olarak izleme kararını ben verdim. Kod yapay zekâ tarafından bu karara göre uyarlandı.
- **Rapor:** Bu README yapay zekâ ile yazıldı. Gerçek deney sonuçları ve ekran görüntüleri benim AWS hesabımdaki çalıştırmalardan alınmıştır.
- **Araştırma:** Electricity Maps API'si, Fargate fiyatları ve AWS karbon araçları hakkındaki bilgiler yapay zekâ ile toplandı ve kaynaklarıyla birlikte verildi.

AWS hesabının açılması, kurulumun (`terraform apply`) yapılması, deneylerin çalıştırılması, ekran görüntüleri ve demo videosu tarafımdan yapıldı.
