# Demo Videosu Planı (8–10 dk) ve Görüşme Hazırlığı

Ödev, videonun **senin sesinle** anlatılmasını ve kodun en az bir kısmını **senin açıklamanı** istiyor. Aşağıdaki akış bir iskelet. Ezberden okumak yerine kendi cümlelerinle anlat.

## Video akışı

| Süre | Ekranda | Anlatılacak |
|---|---|---|
| 0:00–0:45 | README başlığı, karbon profilleri grafiği | Problem: aynı iş Frankfurt'ta ≈ 320, Stockholm'de ≈ 30 g/kWh. Toplu işler beklemeye ve taşınmaya uygun. |
| 0:45–2:00 | `docs/architecture.png` | Bir işin yolculuğu: submit → DynamoDB → EventBridge → planner → Electricity Maps → Batch (4 bölge) → sonuçlar. Reaper ve SNS. |
| 2:00–4:00 | VS Code: `planner.py` → `decide()` | **Kod açıklaması (zorunlu):** skor(r,k) hesabı, deadline kontrolü (`must_run`), %5 + 10 g/kWh eşikleri ve neden konduğu. Ardından `handlers/planner.py` içindeki 3 adım. |
| 4:00–5:30 | AWS konsolu | Terraform ile kurulmuş kaynaklar: Batch kuyrukları (bölge değiştirerek), Lambda, Scheduler, DynamoDB tablosu, SSM'deki şifreli anahtar. |
| 5:30–7:00 | Terminal + konsol | `run_experiment.py` çalıştır → `aws logs tail ... --follow` ile karar satırları ("şu an en iyi eu-north-1…", "3 saat sonra…") → Batch'te Stockholm'de çalışan iş. Önceden kaydedilmiş bitmiş deney sonuçlarına geç. |
| 7:00–8:00 | Reaper demosu | Boşta demo VM'nin t3.small'dan t3.micro'ya küçültülmesi, SNS e-postası. |
| 8:00–9:30 | Grafikler | Gerçek deney tablosu, çevrim dışı simülasyon (%91), CloudSim'de sürü etkisi ve kapasite rezervasyonunun etkisi. Maliyet: ≈ 0,2 $, Stockholm daha ucuz. |
| 9:30–10:00 | Cost Explorer, `terraform destroy` | Harcama özeti, kaynakların silindiği. Sınırlılıklar (sentetik simülasyon verisi, CCF tahmini). |

İpucu: Deney saatler sürebilir. Videoyu deney bittikten sonra kaydet. Canlı kısım için kısa slack'li (ör. `--slack-hours 1 --work-seconds 120`) küçük bir deney başlat.

## Görüşmede sorulabilecek sorular (5 dk Zoom)

**Neden AWS Batch + Fargate? Neden düz EC2 değil?**
Toplu iş için sunucu yönetmek gerekmiyor, boşta ücret yok, aynı iş tanımı 4 bölgede birebir çalışıyor. EC2 olsaydı her bölgede makine açık tutmak (karbon ve para israfı) veya açma/kapama mantığı yazmak gerekirdi.

**Neden Lambda + EventBridge Scheduler?**
Planlayıcı 5 dakikada bir birkaç saniye çalışıyor. Sürekli açık bir sunucu hem gereksiz maliyet hem de projenin amacına (boşta kaynak yok) aykırı. Ücretsiz katman içinde kalıyor.

**Neden DynamoDB?**
Anahtar-değer erişimi, sunucusuz, kullandıkça öde. `status-index` GSI ile bekleyen işleri tarama yapmadan sorguluyorum.

**Electricity Maps API çökerse ne olur?**
`collect_signals` o bölgeyi o tur aday listesinden çıkarır. Hiçbir bölgenin verisi yoksa `decide()` işi ev bölgesinde çalıştırır. Anahtar yoksa sentetik profile düşer. Deadline garantisi bozulmaz.

**Planlayıcı Lambda'sı çökerse ne olur?**
İşler DynamoDB'de `QUEUED` olarak kalır, kaybolmaz. Bir sonraki tetiklemede (5 dk) kaldığı yerden devam eder. Batch'e gönderilmiş işler zaten Batch'te çalışmaya devam eder. Uzun süre çökerse deadline'ı yaklaşan işler kaçabilir. Bunun için CloudWatch alarmı (Lambda Errors > 0 → SNS) eklenebilir.

**Bir bölgede Batch kuyruğu dolarsa?**
İş `RUNNABLE`'da bekler. CloudSim'de bunun deadline kaçırmaya yol açtığını gösterdim (sürü etkisi). Çözüm: kapasite rezervasyonu (CloudSim'de uyguladım, Lambda'ya taşımak gelecek çalışma).

**İş aynı anda iki kez gönderilebilir mi?**
Planlayıcının iki kopyası aynı anda çalışırsa teorik olarak evet. Çözüm: DynamoDB'de `ConditionExpression="status = QUEUED"` ile koşullu güncelleme. EventBridge Scheduler tek tetikleme yaptığı için pratikte olmuyor.

**Salımı nasıl ölçtün? AWS gerçek tüketimi veriyor mu?**
Vermiyor. Cloud Carbon Footprint katsayılarıyla enerji tahmini × işin çalıştığı aralıktaki ölçülen şebeke yoğunluğu. Tüm senaryolarda aynı model kullanıldığı için karşılaştırma adil.

**AWS Customer Carbon Footprint Tool neden farklı sonuç verir?**
Aylık özet ve 1 kg çözünürlük. Varsayılanı piyasa bazlı (yenilenebilir sertifikalar düşülmüş). Benim kullandığım değer konum bazlı.

**Marjinal ve ortalama yoğunluk farkı?**
Ortalama: şebekedeki tüm üretimin ortalaması. Marjinal: ek bir kWh'lik talebi karşılayan santralin salımı. Kaydırma kararları için marjinal daha doğru, ama veri erişimi daha kısıtlı (WattTime).

**Güvenlik?**
En az yetkili IAM, EC2 yetkisi etiket koşullu, anahtar SSM SecureString'de, inbound port yok, Budgets uyarısı, `max_vcpus` tavanı.
