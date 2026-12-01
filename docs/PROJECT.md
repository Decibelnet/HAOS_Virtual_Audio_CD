# Virtual Audio CD — project handover

## Goal
Standalone HAOS app exposing physical audio CDs as seekable virtual WAV files through a stock Music Assistant filesystem source. No MA patches, custom MA image, HAOS host modifications or permanent audio extraction. MusicBrainz metadata, Cover Art Archive, playlist and disc lifecycle synchronisation. Transport not yet selected.

## Current milestone
Production prototype: Fast (direct libcdio, 8-sector reads) and Balanced (GStreamer cdparanoiasrc fragment mode 2). Damaged-disc tests deferred at user's request. Keep benchmark app separate. First prove virtual WAV byte-range reading and transport interoperability; retain stock MA.

## Hardware and baseline
HAOS 18.4 amd64; Slimtype eBAU108 USB drive, previously /dev/sr0 and /dev/sg1. Prior prototype: TOC 2.86 s, single sector 8.53 s, with -Z 6.95 s, first PCM 8.57–11.4 s under differing conditions. Preserve MA_CD_Provider separately.

## Test plan
First prove container build, device access and library/plugin discovery. Then compare cold/warm opens, TOC, first PCM, sequential throughput, random seeks, cross-track reads, byte consistency and damaged disc recovery. No competing drive users during testing. Record repeated timings and PCM hashes, not audio files. Distinguish spin-up from process startup. No final backend or licence selected.

## Status
0.1.0 is a diagnostic scaffold only; no performance comparison or virtual filesystem yet. Hardware validation pending.

## 0.1.0 hardware validation
User reported all ten checks PASS: both device nodes opened read-only, libcdio.so.19, libcdio_cdda.so.2, libcdio_paranoia.so.2, cdparanoia CLI, both GStreamer CD sources, appsink and Python GStreamer 1.26.2. 0.1.1 adds a direct libcdio TOC and read/seek smoke test; pending hardware validation. Hashes are raw backend bytes, not yet normalised across backends.

## 0.1.1 hardware results
Direct libcdio: open 0.006 s, TOC 0.201 s, first sector 2.611 s, repeat 0.004 s, 32-sector block 0.100 s, forward seek 0.256 s, backward seek 0.180 s. All smoke checks passed; however identical hashes at track edges suggest silence and require interior validation. No controlled backend comparison yet. 0.1.2 adds sentinel buffers, raw byte statistics, interior repeat and cross-track consistency tests. LE amplitude statistics are diagnostic only; byte order not yet independently verified.

## 0.1.2 hardware results
All integrity tests passed. Track edges were digital silence; three interior blocks had distinct hashes and nonzero data, repeated interior read matched, cross-track 32-sector read exactly equalled two 16-sector reads. Open 12 ms, TOC 206 ms, first read 2 ms but repeat 2446 ms, interior reads 213/244/190 ms, return 297 ms. Cache/spin state uncontrolled. 0.1.3 compares same interior blocks against cdparanoia CLI little-endian output, sequentially after closing libcdio. Hardware validation pending; not a controlled latency benchmark.

## 0.1.3 hardware results
All three 32-sector interior blocks exactly matched cdparanoia -r little-endian PCM (CLI returned 33 sectors; compared first 32). Direct timings 0.211/0.223/0.194 s; CLI 8.311/7.564/7.180 s. Persistent vs fresh process, not controlled cold-start timings. Direct libcdio is the leading candidate; damaged media and sustained throughput untested. 0.1.4 adds persistent libcdio-paranoia with default correction mode and bounded retries; compares the same interior blocks and a return seek. Pending hardware validation.

## 0.1.4 hardware results
Persistent libcdio-paranoia initialisation 2.531 s; first three 32-sector reads 8.190/7.267/6.767 s; return 4.133 s. All four exact PCM matches. Seek call itself below 1 ms; latency concentrated in first read. Direct reads 0.213/0.224/0.195 s; CLI 8.311/7.563/7.199 s. Direct remains leading candidate. 0.1.5 adds both GStreamer pipelines with continuous mode, flushing time seeks, bounded appsink queue and PCM comparisons. Initialisation includes preroll; pipelines can prefetch, so timings are indicative. Hardware validation pending.

## 0.1.5 results
All five backends matched PCM. Direct mean 0.211 s; GStreamer cdiocddasrc 0.244 s (init incl preroll 7.003 s); cdparanoiasrc 0.591 s (init 0.885 s); persistent libcdio-paranoia 7.399 s; CLI 7.685 s. Correction modes and cache state not normalised. Fixed malformed version tag before successful build. 0.1.6 compares explicit direct paranoia modes 0, 4, 5 and logs installed GStreamer settings. No final backend decision yet.

## 0.1.6 hardware results
All modes exact PCM matches. Direct mode 0 first three totals 4.071/3.636/3.400 s; mode 4 8.163/7.272/6.728 s; mode 5 8.189/7.268/6.783 s. GStreamer reports fragment (2), search overlap -1, read speed -1; totals 0.645/0.584/0.543 s. Mode flags alone may not explain differences in libraries/drive setup. 0.1.7 isolates direct fragment mode and logs GStreamer cache size. User agreed selectable extraction correction is a production requirement; actual modes/default pending damaged disc and throughput tests. Adaptive recovery only for detectable errors, not a guarantee of verified audio.

## 0.1.7 hardware results
All PCM exact matches. Direct fragment 4.071/3.606/3.371 s, return 4.040 s; GStreamer fragment 0.645/0.584/0.543 s, return 0.670 s; cache-size -1. Same nominal flag did not resolve discrepancy; underlying implementations and drive setup may differ. Direct libcdio remains provisional fast backend; GStreamer fragment is a candidate for balanced mode, not yet verified on damaged media. 0.1.8 tests sustained direct reading of three 3840-sector windows using 8/16/32/64/128-sector requests, rotated order, PCM hashes and latency percentiles. Cache state not controlled; no audio persisted. Hardware validation pending.

## 0.1.8 hardware results
First window 3840 sectors: 8/16/32-sector reads 3.81/3.83/3.83x, identical SHA256. Median latency 27.3/54.8/109.7 ms; p95 27.7/55.6/111.2 ms. 64 sectors failed immediately rc=-1; 128 and remaining trials not reached. Prior cdparanoia diagnostic reported 122880-byte DMA entry and theoretical 52 sectors; plausible transfer ceiling, unconfirmed. 0.1.9 probes 32/40/48/50/52/53/56/64 sectors with small-read reference and recovery checks, then completes three windows at 8/16/32. Failed throughput reads no longer abort remaining trials. Provisional preference 8–16 sectors for responsiveness; no production limit assumed across drives.

## 0.1.9 hardware results
52-sector (122304-byte) transfers exact match; 53/56/64 rejected immediately rc=-1; all recovery checks passed. Nine 3840-sector runs all matched within each window, 81,285,120 bytes total. Median speeds 8/16/32 sectors: 3.93/3.97/3.92x; worst p95 27.8/55.6/111.2 ms. Provisional physical block default 8 sectors; avoid hard-coding hardware maximum. 0.2.0 compares two direct 8-sector-block passes and GStreamer modes 2/4/5 over up to three ten-second interior windows. Clean baseline first, then naturally damaged media; hashes establish agreement not ground truth, cache state uncontrolled, damage may not occur in sampled windows. Hardware validation pending.

## 0.2.0 clean baseline
Direct six 750-sector windows complete, repeat matches, no reported errors; times 2.315/2.556, 2.342/2.342, 2.225/2.225 s. GStreamer fragment three complete matching windows 2.555/2.809/2.593 s, init 1.014 s. Modes 4 and 5 init 4.661/8.911 s but first sample wait expired at 5 s; inconclusive, not evidence of extraction failure. 0.2.1 treats five-second polling timeouts as waiting unless EOS/error, retains 90-second per-window deadline and 900-second subprocess limit, logs progress and reason. Repeat same clean disc before damaged media. Hardware validation pending.

## 0.2.1 clean-disc baseline
All 15 extractions completed and hashes matched within each of three 750-sector windows. Direct six times 2.315/2.555/2.372/2.342/2.196/2.196 s (mean 2.3293 s). GStreamer fragment 2.584/2.810/2.591 s (init 1.013 s); overlap 8.050/7.282/6.822 s (init 4.660 s); verify+overlap 8.078/7.267/6.800 s (init 8.955 s). Higher modes deliver almost entire window immediately following first sample, consistent with internal buffering. Ten-second effective throughput exceeds realtime in all modes but sustained throughput remains untested for higher modes. No new release needed: repeat 0.2.1 with naturally scratched or known problematic disc, preferably damage near first three track midpoints. Agreement does not establish absolute accuracy; no damaged-media benefit established yet.

## Production scope decision
User requested proceeding with Fast and Balanced without waiting for damaged media. Fast default, Balanced selectable. Secure/Maximum deferred. No claims of damaged-disc recovery. No permanent audio files. First prototype will expose read-only virtual WAVs and test transport compatibility before claiming MA integration; metadata, disc-change detection and scheduling/cache refinements follow. Preserve benchmark 0.2.1.

## Virtual Audio CD 0.1.0
Separate virtual_audio_cd app created, with Fast default and Balanced configuration, direct 8-sector reads, persistent GStreamer fragment pipeline, virtual RIFF/WAV headers and arbitrary byte-range reads. Startup self-test prints track sizes and checks first-track interior repeats, unaligned slices, header/data boundary and EOF. No filesystem transport, cache, disc-change detection or MA integration yet. Install with benchmark stopped; validate Fast first, then Balanced separately. Hardware and build validation pending. No audio written to disk.

## Virtual Audio CD 0.1.0 Fast hardware validation
User confirmed successful build/install and startup with reading_mode fast. All 16 virtual WAV sizes and durations printed; startup self-test PASS (header, unaligned ranges, repeat, header/data boundary, EOF). Interior 32-sector SHA256 cca8bcac4b310be68cdb757467b6fb73ded2a268c09a1137ad8a83e3cfa39659. No audio persisted; no network service yet. Next: same version and disc, stop app, set reading_mode balanced, save and start; compare hash. This tests first-track sample only, not complete disc extraction or filesystem integration.

## Virtual Audio CD 0.1.0 Balanced validation
Same 16 tracks and all virtual WAV self-tests PASS. Identical interior SHA256 cca8bcac4b310be68cdb757467b6fb73ded2a268c09a1137ad8a83e3cfa39659 in both modes. 0.1.1 introduces serialised sector LRU, 32 MiB default configurable 1–128 MiB (PCM payload budget, excludes Python overhead), 8-sector miss groups, cache hit/repeat and forced eviction self-tests. Cache scoped to single disc session; no hot swap, background read-ahead, priority scheduler or network exposure yet. Hardware validation pending.

## Virtual Audio CD 0.1.1 Balanced cache validation
User reported Balanced mode first; all cache and virtual WAV self-tests PASS. Forced 16-sector cache peak 37632 bytes, 24 evictions; configured cache capacity 33553632 bytes, peak 79968 bytes, 107 sector hits, 34 misses, six backend calls, zero evictions. Repeated 32-sector read cold 562.579 ms, warm 0.082 ms, no backend calls on hits. Interior PCM SHA256 unchanged from 0.1.0. Hit rate is synthetic test only. Next validate Fast with same CD and 0.1.1, then implement read-ahead/scheduling. No new version required for Fast validation.

## Virtual Audio CD 0.1.1 Fast cache validation
All tests PASS; same PCM hash and cache counters as Balanced. Application-cache miss 11.052 ms (drive cache likely warm), hit 0.115 ms. 0.1.2 adds a single speculative worker with 150-sector horizon (2 seconds), 8-sector work groups, foreground supersession and track-boundary clipping. Hardware self-test checks sequential cached audio, seek and bound. Not a full priority scheduler; in-flight optical calls cannot be preempted. No network service yet. Hardware validation pending.

## Virtual Audio CD 0.1.2 Fast read-ahead validation
User reported all RAM cache, virtual WAV and background read-ahead self-tests PASS. PCM SHA256 unchanged. Application-cache miss 12.479 ms, repeat 0.177 ms; prefetched 32-sector request 0.424 ms. Worker processed 158 sectors, peak cached PCM 409248 bytes, seek and track-boundary test PASS. Synthetic single-disc test; not a measurement of end-to-end playback or concurrent foreground priority under load. Next repeat same version with Balanced mode, then evaluate filesystem transport and scheduler integration. No new version needed for Balanced validation.

## Virtual Audio CD 0.1.2 Balanced read-ahead validation
All cache, virtual WAV, background read-ahead, seek and boundary tests PASS. Same PCM hash as Fast; cache miss 553.059 ms, hit 0.090 ms, prefetched request 0.268 ms; 158 processed sectors, peak 409248 bytes. Both modes validated on sampled clean-disc ranges. Next investigate stock MA WebDAV provider availability on installed version before choosing transport. WebDAV is preferred if present, because HTTP range reads can expose virtual WAVs without FUSE or host mounts. SMB/NFS are alternatives. No transport implementation yet; no end-to-end playback claims.

## Virtual Audio CD 0.1.3 WebDAV prototype
User confirmed WebDAV source available in installed MA. Selected WebDAV. Prototype serves one fixed inserted disc at /cd/, TCP 8765, read-only OPTIONS/PROPFIND/GET/HEAD, single HTTP byte ranges and bounded streaming chunks, concurrent HTTP connections sharing existing serialised cache and read-ahead. No auth or TLS in this initial isolated-container test: port is not published to LAN by default; do not expose publicly. No disc-change safety yet: stop before ejecting. No metadata, full concurrency fairness, transport conformance or end-to-end hardware validation yet. MA connection via Supervisor internal app hostname (discover actual hostname) or explicitly mapped LAN port if required. Keep benchmark stopped.

## Virtual Audio CD 0.1.3 initial startup
User confirmed successful startup in Balanced mode: WebDAV ready port 8765, /cd/, 16 tracks. This validates server startup only; network discovery, HTTP range reads and MA playback not yet tested. Next obtain Supervisor app slug/hostname, test internal connectivity and configure stock MA WebDAV source. Leave host port unmapped and disc unchanged.

## Virtual Audio CD 0.1.3 Music Assistant discovery
User confirmed all 16 tracks appear in Browse after configuring stock MA WebDAV source using proposed internal URL http://5ec651ff-virtual-audio-cd:8765/cd/. Balanced mode running; no LAN port mapping requested. Directory discovery successful; actual playback, seeking and transitions remain untested. Next play Track 01 through MA and observe time to audible output, continuity and logs. Keep disc unchanged and do not update software yet.

## Virtual Audio CD 0.1.4 HTTP framing fix
First MA playback failed; MA logs show metadata PROPFIND of nonexistent unknown/[unknown] paths receiving malformed HTTP 400, leading to skipped Track 01 and no playable items. Server returned 404 before consuming XML body, then parsed XML as next request. Fix consumes bounded request body before path/depth checks and closes empty responses, adds GET range/first-data/completion/disconnect diagnostics. Missing resources remain 404. No audio engine changes. Test same Balanced configuration and disc, allow scan to finish, then retry. Concurrent drive contention and further metadata requirements remain possible; not yet validated on HAOS.

## Virtual Audio CD 0.1.4 first successful playback
User confirmed audio playback through stock Music Assistant WebDAV source in the intended Balanced test configuration (mode not independently reconfirmed), approximately four seconds to audible output, generally fine audio with one reported glitch. HTTP framing fix appears effective for playback initiation. Glitch cause unknown; no uninterrupted playback or transition validation yet. Preserve version/configuration, observe ongoing playback and collect timestamped server and MA logs if glitches recur. No new software release.

## Virtual Audio CD 0.1.4 Balanced sustained playback
User confirmed recurring estimated 50–100 ms breaks/glitches throughout Track 01. Server logs show initial probe GET ranges 0 and 44 onward, client disconnects, then complete PCM transfer of 56048160 bytes in 74.071 s (317.73 s audio, ~4.29x realtime). No reported backend read errors or malformed HTTP responses. Correct byte count and average throughput do not prove PCM integrity or absence of stalls. Next controlled comparison: stop playback, restart Virtual Audio CD 0.1.4 in Fast mode with same disc, same MA player and track, observe glitches especially after full transfer. No code change. If persistent, obtain MA playback logs and compare sustained PCM/range integrity across backends; consider GStreamer seek rounding and read-ahead interactions, player buffering and disc imperfections.

## Virtual Audio CD 0.1.4 Fast sustained playback comparison
User reported fewer and much shorter glitches in Fast, continuing after WebDAV transfer completion. Full 56048160-byte PCM transfer in 75.400 s (~4.21x realtime), initial first-data 2.754 s, no reported backend errors. Balanced 74.071 s. Post-transfer glitches argue against ongoing optical latency as immediate cause but do not rule out corrupted delivered PCM or downstream buffering/player issues. Next isolate downstream playback using known-good non-CD media on same MA player, then compare alternate player if available and perform end-to-end streaming PCM hash verification with independent reference if needed. No code change yet.

## Virtual Audio CD 0.1.5 end-to-end integrity diagnostic
User confirmed known-good 44.1 kHz 16-bit FLAC plays perfectly on same MA player; general player fault less likely but source-specific pipeline still possible. Opt-in integrity_test runs two sequential direct libcdio references and complete HTTP range GET from offset 44 in each Fast and Balanced mode through production cache/read-ahead/WebDAV on loopback only, one reader at a time. SHA256 full PCM and one-second blocks, no audio files. Compare mismatch locations and repeat reference consistency. No simultaneous MA probes simulated; matching hashes do not establish absolute correctness or rule out concurrency-specific glitches. Normal mode unchanged except refactored server factory. Hardware/build validation pending. Stop MA playback and disable diagnostic after testing.

## Virtual Audio CD 0.1.5 full-track integrity results
All four complete Track 01 PCM reads matched SHA256 725a4ba464eb8349777257652c4cb137ad74ee466fda8ddf6c59b6322b914bd2; 56048160 bytes each, 318 blocks, zero mismatches in each of three comparisons. Direct reference 79.511 s; Fast WebDAV 77.320 s; Balanced WebDAV 77.311 s. Isolated single-client sequential delivery validated, not concurrent MA probing or downstream audio. Next restore normal Fast service (integrity_test false), test same track on a different MA player if available, and capture MA debug logs including stream/FFmpeg/player pipeline. No software change. Consider actual concurrent probe+stream hash instrumentation if player comparison and logs do not isolate fault.

## Virtual Audio CD 0.1.5 glitch-free playback
User reported initial return from diagnostic mode failed because HA configuration did not apply first time; resolved after settings applied. User changed MA player settings to 'no rate change' and FLAC 44.1 kHz 16-bit, then reported faultless CD playback. This strongly implicates downstream audio processing/delivery, but resampling alone is not proven because both settings changed together. Retain working player settings and normal service (integrity_test false); next test pause/resume, then seeking and track transitions separately. No application code changes needed for this result. Balanced playback with these settings not yet confirmed.

## Virtual Audio CD 0.1.5 playback controls
User confirmed Chrome web player pause effectively stops stream; resume functional but ~10 s audible latency. Resume-related log had range starting at PCM byte 44, immediate first data, but request attribution uncertain. Seek test audible latency ~1 s; actual HTTP 206 range=32810444-56048203 corresponds to 186 s (3:06) PCM offset, first data 0.091 s, proving direct byte-range seek in MA. May be cached; not a cold optical seek benchmark. Next test manual track skip and automatic transition with current Fast mode and native-rate FLAC player settings. No app changes.

## Virtual Audio CD 0.1.5 manual track skipping
User initially had only Track 01 in MA queue; adding Track 02 enabled Next. Manual skip succeeded with approximately four seconds until Track 02 audible; Track 01 audio stopped immediately rather than continuing through transition. Next test automatic transition with two adjacent tracks queued, preferably seek near end then allow natural completion. Current Fast/native-rate FLAC settings unchanged. No WebDAV timing log for this skip; cause of transition latency not established.

## Virtual Audio CD 0.1.5 automatic transition investigation
First seek-near-end transition failed, ~400 ms interruptions and Track 01 restarted. WebDAV overlapping Track 01/02 transfers: Track 01 tail 9302160 bytes/66.655s (~0.79x), Track 02 partial 3604480 bytes/38.149s (~0.54x), timeout. HTTP elapsed includes client backpressure; physical seek contention plausible but not proven. Second test transitioned to Track 02 with repeated ~400ms interruptions, progress bar ahead and ~20s jump. MA debug: 22:29:34.858 next-track buffer created, 22:29:36.120 Track 01 reused 28s buffer at seek_ms=260000; first Track 02 chunk 11.20s, ready 18.12s; 22:30:45.961 Track 02 analysis read failed 'Source stalled: no audio for 20s'; 22:30:49.541 Track 01 flow finished; 22:30:50.575 Track 02 existing buffer invalid, replacement created, first chunk 0.42s and ready 1.14s. Cannot assert analysis failure caused buffer invalidation without more detail. Chrome pause explicitly STOP and clears two buffers. Need matching Virtual Audio CD log 22:29:30–22:31:10 to distinguish overlapping reads, drive latency and downstream backpressure; then design controlled concurrent benchmark and scheduling improvements. No software changes.

## Correlated WebDAV automatic transition evidence
Matching server log 22:29:29–22:31 shows overlapping Track 01 and 02 requests, Track 02 first-data delay 7.381s on GET at 22:29:38, Track 01 tail 14594160 bytes/83.433s (~0.99x), Track 02 preload connection 2162688 bytes/73.893s (~0.166x), client disconnected around transition. After Track 01 ends, Track 02 first-data 0.025–0.274s and MA replacement buffer ready 1.14s. Additional full Track 01 transfer completed in 155.237s, indicating other concurrent work. HTTP timings include client backpressure, so not direct optical timings. Next controlled concurrent workload plus instrument physical read durations, lock wait and socket write durations before scheduling changes. Keep v0.1.5 working baseline, no configuration change required.

## Virtual Audio CD 0.1.6 controlled concurrent benchmark results
Fast, 32 MiB cache, serial vs concurrent current 30s tail/next 30s head/2s probe. Serial rates 4.29x/4.42x/2.78x; concurrent 0.89x/0.87x/0.28x. All six PCM comparisons PASS. Noncontiguous backend calls 2 vs 176, time 0.412 vs 24.441s; contiguous 686 vs 511 calls, time 14.442 vs 10.757s. Cache lock wait cumulative 0.002 vs 40.207s (overlapping thread times), max 0 vs 1.402s. HTTP data read max 0.291 vs 1.630s, p95 0.085 vs 0.969s. Socket writes 0.031 vs 0.047s cumulative. No cache evictions, peak ~11.3 MB. Controlled reproduction confirms noncontiguous backend access and contention, not socket backpressure or exhausted cache in this workload. Next design bounded contiguous read batching with fair scheduling, cache-hit access independent of physical I/O lock, demand-aware prefetch; benchmark same workloads and preserve PCM correctness, cancellation and random seeks. No scheduler change yet. Diagnostic approximates MA, not exact real-time consumption. Retain 0.1.6 as baseline.
