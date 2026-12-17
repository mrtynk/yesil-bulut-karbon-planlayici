package tr.edu.yesilbulut;

import ch.qos.logback.classic.Level;
import org.cloudsimplus.brokers.DatacenterBroker;
import org.cloudsimplus.brokers.DatacenterBrokerSimple;
import org.cloudsimplus.cloudlets.Cloudlet;
import org.cloudsimplus.cloudlets.CloudletSimple;
import org.cloudsimplus.core.CloudSimPlus;
import org.cloudsimplus.datacenters.Datacenter;
import org.cloudsimplus.datacenters.DatacenterSimple;
import org.cloudsimplus.hosts.Host;
import org.cloudsimplus.hosts.HostSimple;
import org.cloudsimplus.resources.Pe;
import org.cloudsimplus.resources.PeSimple;
import org.cloudsimplus.schedulers.cloudlet.CloudletSchedulerSpaceShared;
import org.cloudsimplus.util.Log;
import org.cloudsimplus.utilizationmodels.UtilizationModelFull;
import org.cloudsimplus.vms.Vm;
import org.cloudsimplus.vms.VmSimple;

import java.io.IOException;
import java.io.PrintWriter;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.*;

/**
 * Karbon farkındalıklı iş yükü planlamanın büyük ölçekli CloudSim Plus simülasyonu.
 *
 * Gerçek bulut deneyi birkaç düzine işle yapılabilir (maliyet). Burada aynı fikir 4 veri merkezi ve
 * on binlerce iş ile 4 hafta boyunca denenir. Veri merkezleri, AWS bölgelerini temsil eder ve her
 * birinin saatlik karbon yoğunluğu aynı CSV profilinden okunur.
 *
 * Senaryolar:
 *   baseline   : her iş hemen, ev veri merkezinde (DE)
 *   temporal   : sadece DE, zamanda kaydırma
 *   spatial    : hemen, en temiz veri merkezinde
 *   carbon     : zaman + bölge (kapasiteyi bilmeyen "saf" planlayıcı)
 *   carbon_cap : zaman + bölge + kapasite rezervasyonu (bu çalışmanın önerdiği iyileştirme)
 *   temporal_cap: sadece DE, zaman kaydırma + kapasite rezervasyonu
 *
 * Python planlayıcısı her 5-15 dakikada bir yeniden karar verir; burada basitlik için karar işin
 * geldiği anda bir kez verilir (tahmin hatası eklenerek). İşlerin gerçek başlangıç/bitişi ise
 * CloudSim tarafından, VM kapasitesi ve kuyruklanma hesaba katılarak belirlenir.
 *
 * Çalıştırma: mvn -q compile exec:java -Dexec.args="[profil.csv] [iş sayısı] [çıktı klasörü]"
 */
public class CarbonAwareSimulation {

    // --- Model sabitleri (Python tarafındaki emissions.py ile aynı) ---
    static final double VCPU_W = 3.5, MEM_W_PER_GB = 0.392, MEM_GB = 2, PUE = 1.135;
    static final double JOB_WATTS = (VCPU_W + MEM_W_PER_GB * MEM_GB) * PUE;
    static final int MIPS = 1000;
    static final double FORECAST_ERROR = 0.10;
    static final double TOLERANCE = 0.05, MIN_SAVING = 10.0;

    /** Veri merkezi tanımı: ad, şebeke bölgesi, aynı anda çalışabilecek iş (VM) sayısı. */
    record Dc(String region, String zone, int vms) {}

    static final List<Dc> DCS = List.of(
            new Dc("eu-central-1", "DE", 30),     // ev bölgesi, en büyük kapasite
            new Dc("eu-north-1", "SE-SE3", 12),   // en temiz ama küçük
            new Dc("eu-west-3", "FR", 18),
            new Dc("eu-west-1", "IE", 18));

    record JobSpec(int id, int arrivalMin, int durationMin, int slackH) {}

    record Plan(int dc, int startMin) {}

    // zone -> saatlik yoğunluk
    static Map<String, double[]> profiles = new HashMap<>();
    static int hours;

    public static void main(String[] args) throws IOException {
        Log.setLevel(Level.OFF);
        System.setOut(new java.io.PrintStream(System.out, true, java.nio.charset.StandardCharsets.UTF_8));
        Path profile = Path.of(args.length > 0 ? args[0] : "../../src/green_scheduler/data/carbon_profiles_synthetic.csv");
        int nJobs = args.length > 1 ? Integer.parseInt(args[1]) : 5000;
        Path out = Path.of(args.length > 2 ? args[2] : "../../results/cloudsim");
        Files.createDirectories(out);
        loadProfiles(profile);

        List<JobSpec> jobs = generateJobs(nJobs, new Random(32));
        String[] scenarios = {"baseline", "temporal", "temporal_cap", "spatial", "carbon", "carbon_cap"};

        try (PrintWriter summary = new PrintWriter(out.resolve("summary.csv").toFile());
             PrintWriter perJob = new PrintWriter(out.resolve("jobs.csv").toFile())) {
            summary.println("scenario,jobs,emissions_kg,reduction_pct,avg_intensity,avg_wait_h,p95_wait_h,deadline_miss,miss_pct,sim_seconds");
            perJob.println("scenario,job_id,region,arrival_min,planned_start_min,start_min,finish_min,deadline_min,intensity,emissions_g");
            double base = -1;
            System.out.printf("%d iş, %d gün, profil=%s%n", nJobs, hours / 24, profile.getFileName());
            System.out.printf("%-11s %9s %8s %9s %9s %7s %8s%n", "senaryo", "kgCO2e", "azalma%", "g/kWh", "bekleme", "p95", "kaçan%");
            for (String sc : scenarios) {
                long t0 = System.currentTimeMillis();
                Result r = run(sc, jobs, new Random(7));
                if (base < 0) base = r.emissionsKg;
                double red = 100 * (1 - r.emissionsKg / base);
                summary.printf(Locale.ROOT, "%s,%d,%.4f,%.2f,%.2f,%.3f,%.3f,%d,%.2f,%.1f%n", sc, r.n, r.emissionsKg, red,
                        r.avgIntensity, r.avgWaitH, r.p95WaitH, r.misses, 100.0 * r.misses / r.n,
                        (System.currentTimeMillis() - t0) / 1000.0);
                for (String line : r.rows) perJob.println(sc + "," + line);
                System.out.printf(Locale.ROOT, "%-11s %9.2f %8.1f %9.1f %8.2fs %6.1fs %8.2f%n", sc, r.emissionsKg, red,
                        r.avgIntensity, r.avgWaitH, r.p95WaitH, 100.0 * r.misses / r.n);
            }
        }
        System.out.println("Sonuçlar: " + out.toAbsolutePath().normalize());
    }

    // ------------------------------------------------------------------ veri
    static void loadProfiles(Path csv) throws IOException {
        Map<String, List<Double>> tmp = new LinkedHashMap<>();
        List<String> lines = Files.readAllLines(csv);
        for (String l : lines.subList(1, lines.size())) {
            String[] p = l.split(",");
            tmp.computeIfAbsent(p[1], k -> new ArrayList<>()).add(Double.parseDouble(p[2]));
        }
        tmp.forEach((z, v) -> profiles.put(z, v.stream().mapToDouble(Double::doubleValue).toArray()));
        hours = profiles.values().iterator().next().length;
    }

    /** Gerçek yoğunluk (dakika cinsinden zaman). Profil sonu aşılırsa son değer kullanılır. */
    static double intensityAt(String zone, double minute) {
        double[] p = profiles.get(zone);
        return p[Math.min((int) (minute / 60), p.length - 1)];
    }

    /** [start, end) dakika aralığının dakika ağırlıklı ortalama gerçek yoğunluğu. */
    static double avgIntensity(String zone, double start, double end) {
        double sum = 0, t = start;
        while (t < end - 1e-9) {
            double next = Math.min(end, (Math.floor(t / 60) + 1) * 60);
            sum += intensityAt(zone, t) * (next - t);
            t = next;
        }
        return sum / (end - start);
    }

    static List<JobSpec> generateJobs(int n, Random rnd) {
        int[] durations = {15, 30, 45, 60, 90, 120};
        int[] slacks = {2, 4, 6, 8, 12};
        int horizon = (hours - 48) * 60;
        List<JobSpec> jobs = new ArrayList<>();
        for (int i = 0; i < n; i++) {
            int arrival = rnd.nextInt(horizon / 15) * 15;
            jobs.add(new JobSpec(i, arrival, durations[rnd.nextInt(durations.length)], slacks[rnd.nextInt(slacks.length)]));
        }
        jobs.sort(Comparator.comparingInt(JobSpec::arrivalMin));
        return jobs;
    }

    // ------------------------------------------------------------------ planlama
    static List<Plan> plan(String sc, List<JobSpec> jobs, Random rnd) {
        int home = 0;
        List<Integer> allowed = switch (sc) {
            case "baseline", "temporal", "temporal_cap" -> List.of(home);
            default -> List.of(0, 1, 2, 3);
        };
        boolean shiftTime = sc.startsWith("temporal") || sc.startsWith("carbon");
        boolean capAware = sc.endsWith("_cap");
        // Kapasite rezervasyonu: veri merkezi x saat -> o saatte planlanan iş-dakikası
        double[][] reserved = new double[DCS.size()][hours + 48];

        List<Plan> plans = new ArrayList<>();
        for (JobSpec j : jobs) {
            if (sc.equals("baseline")) {
                plans.add(new Plan(home, j.arrivalMin()));
                continue;
            }
            int hour0 = j.arrivalMin() / 60;
            int durH = (int) Math.ceil(j.durationMin() / 60.0);
            int latestStart = j.arrivalMin() + j.slackH() * 60;
            // Tahmin = gerçek değer + %10 gürültü (ilk saat hariç: anlık ölçüm)
            double[][] fc = new double[DCS.size()][];
            for (int d : allowed) {
                fc[d] = new double[25];
                for (int k = 0; k < 25; k++) {
                    double v = intensityAt(DCS.get(d).zone(), (hour0 + k) * 60);
                    fc[d][k] = k == 0 ? v : Math.max(1, v * (1 + rnd.nextGaussian() * FORECAST_ERROR));
                }
            }
            int bestNowDc = -1, bestDc = -1, bestK = 0;
            double bestNow = Double.MAX_VALUE, best = Double.MAX_VALUE;
            for (int d : allowed) {
                int maxK = shiftTime ? Math.min(24 - durH, (latestStart - j.arrivalMin()) / 60) : 0;
                for (int k = 0; k <= maxK; k++) {
                    if (capAware && !fits(reserved[d], hour0 + k, durH, j.durationMin(), DCS.get(d).vms())) continue;
                    double s = 0;
                    for (int h = 0; h < durH; h++) s += fc[d][k + h];
                    s /= durH;
                    if (k == 0 && s < bestNow) { bestNow = s; bestNowDc = d; }
                    if (s < best) { best = s; bestDc = d; bestK = k; }
                }
            }
            Plan p;
            if (bestDc < 0) {
                p = new Plan(home, j.arrivalMin());          // hiçbir yer uygun değil: ev bölgesi, hemen
            } else if (bestK == 0 || (bestNowDc >= 0 && (bestNow <= best * (1 + TOLERANCE) || bestNow - best < MIN_SAVING))) {
                p = new Plan(bestNowDc >= 0 ? bestNowDc : bestDc, bestNowDc >= 0 ? j.arrivalMin() : j.arrivalMin() + bestK * 60);
            } else {
                p = new Plan(bestDc, j.arrivalMin() + bestK * 60);
            }
            if (capAware) reserve(reserved[p.dc()], p.startMin() / 60, durH, j.durationMin());
            plans.add(p);
        }
        return plans;
    }

    static boolean fits(double[] res, int h0, int durH, int minutes, int vms) {
        double perHour = Math.min(60, minutes);
        for (int h = h0; h < h0 + durH; h++) if (res[h] + perHour > vms * 60 * 0.9) return false; // %90 doluluk sınırı
        return true;
    }

    static void reserve(double[] res, int h0, int durH, int minutes) {
        double left = minutes;
        for (int h = h0; h < h0 + durH && left > 0; h++) {
            res[h] += Math.min(60, left);
            left -= 60;
        }
    }

    // ------------------------------------------------------------------ simülasyon
    static class Result {
        int n, misses;
        double emissionsKg, avgIntensity, avgWaitH, p95WaitH;
        List<String> rows = new ArrayList<>();
    }

    static Result run(String sc, List<JobSpec> jobs, Random rnd) {
        List<Plan> plans = plan(sc, jobs, rnd);
        CloudSimPlus sim = new CloudSimPlus();

        // Her bölge = 1 veri merkezi. Bölgenin kapasitesi (aynı anda çalışabilecek iş sayısı) tek bir
        // büyük VM'in çekirdek sayısıyla modellenir; space-shared zamanlayıcı sayesinde çekirdekler
        // doluysa yeni iş kuyrukta bekler (gerçek AWS Batch kuyruğu gibi).
        List<Datacenter> dcs = new ArrayList<>();
        List<Vm> regionVm = new ArrayList<>();
        Map<Vm, Datacenter> vmDc = new IdentityHashMap<>(); // VM id'leri gönderimde değiştiği için kimlik tabanlı
        for (Dc d : DCS) {
            List<Pe> pes = new ArrayList<>();
            for (int p = 0; p < d.vms(); p++) pes.add(new PeSimple(MIPS));
            Host host = new HostSimple(d.vms() * 4096L, 100_000, 10_000_000, pes);
            Datacenter dc = new DatacenterSimple(sim, List.of(host));
            dc.setName(d.region());
            dcs.add(dc);
            Vm vm = new VmSimple(MIPS, d.vms(), new CloudletSchedulerSpaceShared());
            vm.setRam(d.vms() * 2048L).setBw(1000).setSize(10_000);
            regionVm.add(vm);
            vmDc.put(vm, dc);
        }

        DatacenterBroker broker = new DatacenterBrokerSimple(sim);
        broker.setDatacenterMapper((last, vm) -> vmDc.get(vm)); // her VM kendi bölgesine
        broker.submitVmList(regionVm);

        List<Cloudlet> cloudlets = new ArrayList<>();
        Map<Cloudlet, Integer> idx = new IdentityHashMap<>();
        for (int i = 0; i < jobs.size(); i++) {
            JobSpec j = jobs.get(i);
            Plan p = plans.get(i);
            Cloudlet c = new CloudletSimple((long) j.durationMin() * 60 * MIPS, 1, new UtilizationModelFull());
            c.setUtilizationModelRam(new org.cloudsimplus.utilizationmodels.UtilizationModelDynamic(0.0));
            c.setUtilizationModelBw(new org.cloudsimplus.utilizationmodels.UtilizationModelDynamic(0.0));
            c.setSubmissionDelay(p.startMin() * 60.0);
            broker.bindCloudletToVm(c, regionVm.get(p.dc()));
            cloudlets.add(c);
            idx.put(c, i);
        }
        broker.submitCloudletList(cloudlets);
        sim.start();

        Result r = new Result();
        double totalG = 0, sumI = 0;
        List<Double> waits = new ArrayList<>();
        for (Cloudlet c : broker.getCloudletFinishedList()) {
            int i = idx.get(c);
            JobSpec j = jobs.get(i);
            Plan p = plans.get(i);
            Dc d = DCS.get(p.dc());
            // Kuyrukta bekleme süresi enerji harcamaz: gerçek çalışma = bitiş - iş süresi
            double finish = c.getFinishTime() / 60, start = finish - j.durationMin();
            double deadline = j.arrivalMin() + j.slackH() * 60 + j.durationMin();
            double ci = avgIntensity(d.zone(), start, finish);
            double g = JOB_WATTS * (finish - start) / 60 / 1000 * ci;
            totalG += g;
            sumI += ci;
            waits.add((start - j.arrivalMin()) / 60);
            if (finish > deadline + 1.0) r.misses++; // 1 dk: simülasyon zaman adımı toleransı
            r.rows.add(String.format(Locale.ROOT, "%d,%s,%d,%d,%.1f,%.1f,%.0f,%.1f,%.3f",
                    j.id(), d.region(), j.arrivalMin(), p.startMin(), start, finish, deadline, ci, g));
        }
        r.n = waits.size();
        r.emissionsKg = totalG / 1000;
        r.avgIntensity = sumI / r.n;
        Collections.sort(waits);
        r.avgWaitH = waits.stream().mapToDouble(Double::doubleValue).average().orElse(0);
        r.p95WaitH = waits.get((int) (0.95 * (waits.size() - 1)));
        if (r.n != jobs.size()) System.out.printf("UYARI: %s senaryosunda %d/%d is bitti%n", sc, r.n, jobs.size());
        return r;
    }
}
