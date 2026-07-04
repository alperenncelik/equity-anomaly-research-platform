# HANDOFF — PEAD edge + exposure cap (2026-07-01)

Yeni chat'e devir notu. Bu dosyayı oku, kaldığımız yerden devam et. Dil: Türkçe
(kod/commit/komutlar İngilizce). Disiplin her şeyden önce: pre-registration, no
fabrication, additive değişiklik.

---

## 0) NEREDE KALDIK (tek cümle)

Broad-universe (455 isim) PEAD walk-forward, **gross exposure cap eklenince GO ✅**.
Kod yazıldı ama **commit'siz**. Sıradaki 3 iş: (1) diversified sizing koşusu, (2)
commit, (3) market-adjusted testler (boğa-mı-drift-mi). Komutlar aşağıda §7.

---

## 1) PROJE BAĞLAMI

`hedge_fund` = paper-first sistematik trading platformu. Pipeline: pure-quant
stratejiler → LLM reasoning (precomputed FeatureSet üstünde) → kural-bazlı risk →
insan Telegram onayı → Alpaca paper broker → journal + günlük rapor. LangGraph +
Redis checkpoint. Canlı 7/24 Hetzner VPS'te (128.140.47.75). Kurallar: CLAUDE.md.

Non-negotiable: additive (rewrite değil), no fabricated/LLM numbers, native float /
JSON-safe state, DI, config `config/settings.py` üstünden, `git mv`, tek mantıksal
değişiklik/commit, `make test` + `make lint` yeşil.

---

## 2) EDGE ARAŞTIRMA YOLCULUĞU (özet + verdict'ler)

Amaç: "trading logic'in gerçekten edge'i var mı?" sorusunu backtest + walk-forward
ile dürüstçe cevaplamak. Pre-registered eşikler, goalpost oynatmadan.

- **Pairs trading → NO EDGE.** 20 elle-seçilmiş çift, z-score mean reversion. Net
  −4.15%; zararın ~%90'ı tek çiftten (NVDA/AMD kointegrasyon kırıldı). Risk overlay
  zararı yarıladı ama coint_break trade'lerin 2/3'ünde whipsaw → kök neden pair
  SEÇİMİ. Walk-forward OOS −1.97%, IS de negatif (overfit değil, edge yok). Hafıza:
  `pairs-no-edge-verdict`.
- **Stat-arb (PCA residual reversal) → NO-GO.** ~455 isim, günlük residual reversal.
  Phase 0 gross ~flat (PF 0.99), walk-forward OOS gross Sharpe −0.72, IS pozitif
  fold'lar OOS'ta çöktü (klasik overfit). Günlük likit large-cap residual reversal
  arbitraj olmuş. Rafa kalktı. Hafıza: `stat-arb-direction`.
- **PEAD (post-earnings drift) → GO.** Asıl edge kaynağı. EPS surprise = (actual −
  consensus)/|consensus|. Aşağıda detay.

Hedef mimari (kullanıcının isteği): **PEAD = ana sinyal (long-tilted)** → sentiment +
residual = FİLTRE (her biri OOS'u İYİLEŞTİRMELİ yoksa düşer) → volatility = position
sizing → risk engine = portföy yönetimi → ML meta-labeling = hangi PEAD sinyalleri
kaliteli. Önce base edge'i kanıtla, sonra üstüne filtre/ML koy.

---

## 3) PEAD SONUÇLARI

### 3a) İlk (31 isim) walk-forward → GO
Hafıza `pead-edge-verdict`: net Sharpe 1.11, PF 1.73, 6/7 pencere pozitif, DD −7.9%,
beta 0.01, alfa +10.9%. Long-driven (short kaybediyor). Caveat: 31 survivor küçük
örneklem → geniş evrende doğrula.

### 3b) Broad universe (455 isim, data/statarb_universe.txt) → baseline NO-GO
train 252d / test 126d / step 126d. Stitched OOS:
- net Sharpe 0.99, PF 1.40, 6/7 pozitif, alfa +84.9%, beta −0.10.
- **Max DD −79.4% ❌** → NO-GO. Ama sebep edge değil: **avg gross exposure %1527
  (~15x kaldıraç)**. Fixed-notional overlapping book 455 isimde şişmiş. Hem +531%
  getiri hem −79% DD bundan.
- Çıktı: `pead_wf_wide.json` / `.png`.

### 3c) Exposure cap (1.5×) eklenince → GO ✅
`--max-gross-exposure 1.5`. Stitched OOS:
- Gross exposure %139 (15.3x → 1.4x), **Max DD −20.9% ✓** (eşik ≤%25).
- net Sharpe 0.96, PF 1.46, **7/7 pencere pozitif (100%)**, beta −0.01, alfa +14.2%.
- 4 ön-kayıtlı eşiğin hepsi PASS → **GO**.
- Çıktı: `pead_wf_wide_capped.json` / `.png`.

Baseline vs capped:

| | baseline | capped 1.5× |
|---|---|---|
| gross exposure | 1527% | 139% |
| net Sharpe | 0.99 | 0.96 |
| profit factor | 1.40 | 1.46 |
| max DD | −79.4% ❌ | −20.9% ✓ |
| pozitif pencere | 6/7 | 7/7 |
| net getiri | +531% | +60% |
| round-trips | 5046 | 544 |

**Parametre stabilitesi:** hold=40 dört fold'da baskın (canlı default hold=10 ÇOK
KISA; drift ufku ~40, klasik ~60'a yakın). threshold=0.05 beş fold'da stabil.

---

## 4) AÇIK CAVEAT'LER (overselling yok)

1. **Hard cap "küçült"ten çok "atla" yapıyor:** round-trip 5046 → 544. 1.5× gross +
   %10 bacak ≈ ~15 eşzamanlı slot; kalanı ilk-gelen-ilk-girer atlıyor → SEÇİM etkisi
   + AZ çeşitlendirme. DD'nin ~%8 değil %21 olmasının sebebi bu (153 yerine ~15
   isme yığılma). Daha iyi sizing: gross bütçesini tüm isimlere yay (küçük
   per-position notional) = §7 iş 1.
2. **%25'e marj dar (%21).** 2× kapaklasak DD ~%28 olup KALABİLİRDİ. GO kapak
   seviyesine biraz duyarlı.
3. **Short capped'te +%6'ya döndü** (PF 1.06, Sharpe 0.19) → küçük, muhtemelen
   kapasite-seçim artefaktı. Fazla okuma. Long taşıyor (Sharpe 1.08, PF 1.70, +%80).
4. **Hâlâ tek rejim (2022-2026 boğa).** Boğa-mı-gerçek-drift-mi kapanmadı → §7 iş 3.
   Beta −0.01/−0.10 lehe kanıt ama tek boğa rejiminde test edildi.
5. **EODHD 'estimate' kısmen revize olabilir** → hafif look-ahead riski, bir tık
   iskonto et.

---

## 5) BU OTURUMDA YAZILAN KOD (commit'siz, working tree'de)

Gross exposure cap — additive, default uncapped (mevcut davranış korunur):
- `config/settings.py`: `pead_max_gross_exposure: float | None = None` (yeni alan).
- `peadbt/engine.py`: constructor param `max_gross_exposure`; open loop'ta running
  gross cap — yeni entry'yi kalan headroom'a küçültür, yer yoksa atlar
  (`skip_gross_cap`); `_open` notional param aldı; round-trip'e `entry_notional`
  eklendi; summary'ye `max_gross_exposure` + `gross_cap_full` skip sayacı + not.
- `peadbt/walkforward.py`: `max_gross_exposure` threading (constructor + `_run`);
  `_exposure` artık gerçek `entry_notional`'dan hesaplıyor (uncapped'te birebir
  eski davranış).
- `scripts/backtest_pead_wf.py`: `--max-gross-exposure` flag'i.
- `tests/test_peadbt.py`: 2 yeni test —
  `test_gross_exposure_cap_sizes_down_and_skips` (tam→headroom'a küçült→dolunca atla)
  ve `test_uncapped_default_opens_full_notional` (regresyon: default değişmedi).

py_compile OK. `make test` + `make lint` kullanıcının laptop'ında koşulmalı (sandbox'ta
proje deps yok). Not: kullanıcı `make test` çıktısını henüz paylaşmadı — commit'ten
önce yeşil olduğunu doğrula.

---

## 6) DİSİPLİN (her adımda)

- Pre-registered eşikler SABİT (net Sharpe>0.3, PF>1.05, %pozitif>60, maxDD≤0.25).
  Eşikleri sonuç görünce DEĞİŞTİRME. Stratejiyi iyileştirip aynı eşiklerle tekrar
  test etmek meşru (goalpost oynatma DEĞİL) — cap eklemek buydu.
- No fabrication: eksik veri → dışla, asla tahmin etme. actual==0 placeholder atlanır,
  |surprise|>1.0 artefakt atlanır.
- Additive, native float / JSON-safe, DI, config üstünden.

---

## 7) SIRADAKİ İŞLER (kullanıcı "sırayla 1→2→3" dedi)

Kullanıcı bunları **Claude Code**'a yapıştıracak. Prompt'lar hazır:

### İŞ 1 — Diversified sizing koşusu (kod yok, sadece run + karşılaştır)
Hard cap yerine per-position notional'ı düşür (tüm isimler kalsın, küçük olsun),
~1.5× gross hedefi → notional_pct ≈ 0.01. Pure scale-invariant delever; beklenti
Sharpe/PF/%pozitif ≈ baseline, DD ~%8 (daha geniş marj, tam çeşitlendirme).

```
peadbt/ içinde gross exposure cap zaten var (commit'siz). Hard cap kitabı ~15 isme
sıkıştırıyor (544 trade, az çeşitlendirme). Tüm pozisyonları tutup her birini
küçülten diversified delever'ı test et:

set -a; source .env; set +a
python scripts/backtest_pead_wf.py --start 2022-01-01 --end 2026-06-30 --universe-file data/statarb_universe.txt --notional-pct 0.01 --out pead_wf_wide_diversified.png --json pead_wf_wide_diversified.json

Sonra üç koşuyu yan yana göster (net Sharpe / PF / max DD / %pozitif / avg gross /
round-trips): pead_wf_wide.json (baseline), pead_wf_wide_capped.json (hard cap),
pead_wf_wide_diversified.json (diversified). Kod/eşik DEĞİŞTİRME, sadece raporla.
```

### İŞ 2 — Doğrula + commit
```
Working tree'de commit'siz duran gross-exposure-cap işini doğrula ve commit et.
Dosyalar: config/settings.py, peadbt/engine.py, peadbt/walkforward.py,
scripts/backtest_pead_wf.py, tests/test_peadbt.py.
1. make test ve make lint geçmeli (hata → muhafazakâr düzelt, eşik/davranış
   değiştirme).
2. git diff: additive mi? (default uncapped davranış korunuyor; sadece offline
   peadbt; canlı/pipeline dokunulmamış).
3. Sadece bu dosyaları tek commit:
   feat(peadbt): add gross exposure cap to event-driven PEAD backtest
   (gövde: bound gross exposure to N× capital; marginal entries sized to headroom
   else skipped; entry_notional; WF exposure recon; tests. 455-name WF passes all
   pre-registered thresholds at 1.5x: net Sharpe 0.96, PF 1.46, DD -20.9%, 7/7.)
4. .env/venv/*.db/*.png/*.json COMMIT ETME. git log -1 + git status göster.
```

### İŞ 3 — Market-adjusted testler (boğa-mı-drift-mi kapat)
```
Amaç: PEAD long edge gerçek idiyosinkratik drift mi yoksa boğa betası mı (2022-2026
boğa). OFFLINE additive analiz (canlı/pipeline yok, no fabrication, native float,
testli; peadbt.events + disk-cache fiyat sağlayıcı reuse). 455 isim, aynı tarih.

İki teşhis:
1. Düşen-piyasa ayrımı: OOS günlük getirileri SPY işaretine göre koşullandır
   (SPY-yukarı vs SPY-aşağı gün; ve SPY-negatif vs pozitif AY). Piyasa düşerken kitap
   para kazanıyor mu?
2. Event-başına CAR: her event'in tutma penceresinde abnormal getiri = event
   getiri − aynı pencere SPY getiri (market-adjusted; kolaysa trailing-beta versiyonu).
   Yön (long/short) + hold'a göre ortalama CAR. Piyasa çıkınca hâlâ pozitif drift var mı?

Dev-only script (scripts/pead_market_adjusted.py + küçük modül), yazdırılan rapor +
opsiyonel --json. Eşik ön-kayıtlama YOK (teşhis, gate değil). Sentetik fiyatlı
network-free test. make test + make lint yeşil, sonra 2022-01-01→2026-06-30 raporu.
Walk-forward verdict mantığını değiştirme.
```

Not: Komutlar `source venv/bin/activate` sonrası çalışır (macOS'ta çıplak `python`
yok). Cache dolu (462k dosya), koşular hızlı (cache hit).

---

## 8) CANLI SİSTEM DURUMU (bilgi)

- Schedule (US/Eastern; İtalya = ET+6): 06:00 pipeline (mesaj yok), **08:30 onay
  mesajı = 14:30 İtalya** (koşulsuz her gün), 12:00 midday (18:00), 15:30 closing
  (21:30). Canlı risk monitörü her 60s (piyasa saatinde) — stop-loss/drawdown/exit
  alarmları. scheduler.py.
- `/status` verisi DOĞRU (AMD ~$575 gerçek — 2026 AI rallisi; benim Mayıs-2025
  cutoff'um yanılttı). İki snapshot farkı = uzatılmış-seans fiyat oynaması, tutarlı.
- **PEAD çıkışı SÜRE bazlı** (pead_max_hold_days=10), fiyat take-profit YOK. Pairs
  çıkışı z-reversion/blow-out/coint-break. Loss tarafı: live_monitor stop/drawdown.
- Bugünkü brief flag'leri (araştırmayla çelişen, dikkat): NVDA/AMD [pairs] hâlâ açık
  (edge yok dediğimiz çift); JFROF [pead] SHORT (short kaybediyor + JFROF muhtemelen
  OTC ticker-mapping hatası, JFrog = FROG). Kullanıcıya ❌ önerdim.
- Housekeeping (acil değil): Telegram bot token rotate, httpx log WARNING, Docker log
  rotation, DST-aware live_risk_loop, datetime.utcnow() deprecation.

---

## 9) HAFIZA DOSYALARI (memory/)

- `pairs-no-edge-verdict` — pairs NO edge.
- `stat-arb-direction` — stat-arb NO-GO, PEAD'e pivot.
- `pead-edge-verdict` — PEAD GO (31 isim). **GÜNCELLENMELİ**: broad-universe capped
  GO sonucu + hold=40 bulgusu + concentration caveat eklenmeli (İŞ 2/3 sonrası).
