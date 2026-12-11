# Changelog

## 1.3.0-dev.16 — Experimental MA-informed scheduling

- Opt-in cross-track priority and provisional matching preparation request priority (Policy C).
- Provisional preference expires after 15 seconds; ambiguous queues or unavailable MA fall back to existing policy.
- Existing correction, cache and recovery window settings unchanged.

## 1.3.0-dev.15 — MA playback observation

- Optional read-only MA WebSocket observer; logs proposed request preference only.
- Existing scheduler, recovery windows and optical extraction unchanged.
- Authentication or connection failures leave audio playback operational.

## 1.3.0-dev.14 — preferred recovery window

- Increase the preferred low-reserve read window from 512 to 768 sectors when same-group competition exists and estimated reserve is below 15 seconds.
- Retain the 512-sector normal adaptive window and initial verified preparation, existing priority quotas, fairness safeguards and Fast mode behaviour.
- Physical recovery-window sweep supports the candidate; live playback validation pending.

## 1.3.0-dev.13 — initial verified playback reserve

- Prepare up to 512 first-track sectors before publishing Balanced/Secure audio, bounded by cache capacity and track length.
- Keep Fast mode and playback-aware scheduling parameters unchanged.
- Restrict OpenSubsonic stream inference to WAV audio, avoiding artwork inference warnings.
- Add startup reserve regression tests. Physical startup continuity validation pending.

## 1.3.0-dev.12 — experimental playback-aware scheduling

- Opt-in playback_priority (default false), effective only for OpenSubsonic Balanced/Secure.
- Prioritise newest inferred same-track seek using live PCM-write reserve, 16:1 / 8:1 / 4:1 dispatch quotas and 20/15/10-second age safeguards.
- Expand preferred read windows to 512 sectors when reserve is below 15 seconds and same-group competition exists.
- Preserve unrelated FIFO requests and clear preference on request termination. No automatic restoration of older preferences.
- HTTP reserve estimates remain heuristic; community testing required. Fast mode unchanged.

## 1.3.0-dev.11 — observation-only playback reserve

- Count PCM bytes after successful HTTP writes, excluding WAV headers and metadata.
- Estimate reserve from written PCM duration minus elapsed monotonic time since first PCM write and a one-second margin.
- Observe newest inferred seek per disc session, track and client, clearing preference on termination without restoring older requests.
- Emit STREAM_RESERVE every two seconds for preferred requests when read diagnostics are enabled, including during stalled transfers.
- HTTP writes do not establish actual MA buffer occupancy. Estimation remains experimental and observation-only; scheduler unchanged.
- Add reserve accounting, decay, handover and isolation regression tests.

## 1.3.0-dev.10 — observation-only stream inference

- With read diagnostics enabled, classify authenticated OpenSubsonic audio GET ranges using actual WAV header length, disc session, track, client address, active request and recent near-origin evidence.
- Log request IDs, inferred roles and completion outcomes; no credentials or client addresses logged. Recent evidence expires after 15 seconds and is bounded to 128 entries.
- No scheduler, correction, cache or playback policy changes. Classification is heuristic; multiple players behind MA remain ambiguous. Live validation pending.
- Add classifier regression tests.

## 1.3.0-dev.9 — same-track contention

- Detect repeated distant demand within a track (more than 512 sectors between dispatched request starts), alongside existing cross-track detection.
- Use a five-second competing-request safeguard when the oldest pending request belongs to the active track; retain three seconds across tracks. These are heuristics, not latency guarantees.
- Reset sector-locality history on confirmed cancellation. Preserve FIFO, cache bounds, correction and Fast mode.
- Balanced physical threshold sweep: 6/6 trials, 12/12 exact PCM matches; five-second mean throughput 123.98 sectors/s, worst request wait 5.961s. Mixed workloads, Secure mode and actual seek/resume playback remain to be validated.

## 1.3.0-dev.8 — adaptive verified scheduling

- Balanced and Secure retain FIFO demand ordering and 128-sector base windows, expanding up to 512 sectors after repeated cross-track contention; capacity remains bounded.
- Yield expanded speculative windows after the base window when the oldest pending request has waited three seconds. This is a scheduling heuristic, not a guaranteed latency limit.
- Confirmed disconnects abandon speculative reading after demanded bytes are copied and reset contention history; native operations are not forcibly interrupted. Failed socket probes are treated as unknown state.
- Fast mode, optical correction settings, RAM allocation and metadata unchanged.
- Standalone physical overlap tests on the tested Slimtype drive and Leonard Cohen disc: 24/24 PCM window matches, longer trials reduced mean seeks by 75–79%. Corrected socket-pair switching benchmark: 12/12 trials passed, cancellation-aware first-data latency 2.040–2.120 seconds. Full HTTP and Music Assistant listening validation pending.
- Add offline adaptive scheduler regression coverage.

## 1.3.0-dev.7 — opt-in paranoia cache model

- Add independent `paranoia_cache_sectors` option for Balanced and Secure; -1 preserves automatic sizing, explicit choices 300, 600, 900 and 1200 sectors.
- Set and verify the GStreamer cache-size property before PLAYING; log the selected model. Fast mode, RAM cache, correction flags, scheduler and cancellation unchanged.
- Standalone GStreamer benchmarks matched 40/40 sampled PCM windows on the Tracy Chapman CD; 300 sectors reduced first-audio and sequential stalls by approximately 72%. A separate CD-R boundary benchmark yielded 24 consistent samples with no reported optical errors.
- Drive analysis on two discs measured 32-sector random access cache and 176–178-sector read-ahead on the tested Slimtype eBAU108. Smaller models remain experimental and may compromise verification on other drives; damaged-media recovery and live playback validation pending.
- Add offline configuration and pipeline regression tests.

## 1.3.0-dev.6 — direct GStreamer startup

- Start verified GStreamer pipelines directly in PLAYING, avoiding a redundant initial seek only for the first read at the audio origin.
- Preserve accurate time-based seeks, both correction profiles, disc preparation, scheduler and cancellation policy.
- Invalidate the expected position before reads/seeks; failed initial reads cannot reuse the startup shortcut.
- Report initial sample latency separately from seek and sequential timings (`gst_startup_to_sample`).
- Add offline startup and failure-path regression tests. Standalone benchmarks matched 20/20 sampled PCM windows across two discs and two correction profiles; production hardware validation pending.

## 1.3.0-dev.5 — conservative stream cancellation

- Balanced and Secure HTTP reads detect definitive socket hangup/error while waiting for scheduler requests.
- Remove disconnected queued requests; release disconnected handlers waiting for active reads without interrupting the native read or its forward window.
- Preserve valid concurrent streams, TCP half-close semantics, cache policy and correction profiles. Fast mode unchanged.
- Add cancellation diagnostics and offline regression tests. TCP FIN alone may not establish that the peer has stopped receiving; physical validation pending.

## 1.3.0-dev.4 — restore verified scheduling baseline

- Restore dev.2 non-interruptible forward windows for all production modes after dev.3 physical testing exposed seek amplification and playback failures.
- Retain verified reader preparation and opt-in diagnostic instrumentation.
- Add sustained competing-stream scheduler regression with a simulated seek penalty and exact PCM checks.
- Retain experimental interruptible policy only for comparative offline tests; no production configuration exposes it.
- Abandoned HTTP stream cancellation is not yet implemented; physical validation pending.

## 1.3.0-dev.3 — interruptible verified read-ahead

- Balanced and Secure yield speculative forward filling to pending distant or cached FIFO requests after all demanded bytes are delivered.
- Preserve contiguous fill for nearby requests within the current window to avoid unnecessary seeks.
- Bound the final demanded read to its exact sector range; retain cached sectors and existing correction profiles.
- Record read_ahead_yield events and remaining window sectors in diagnostics. Fast scheduling unchanged.
- Physical validation pending.

## 1.3.0-dev.2 — verified reader preparation

- Prepare the first verified audio window before catalogue publication in Balanced and Secure modes using the existing guarded scheduler and RAM cache.
- Retain accurate initial seek; no unverified preroll data or sector-address assumptions.
- Log preparation duration and sector count; existing diagnostics retained.
- Fast mode and error-correction profiles unchanged. Catalogue availability may be delayed by preparation; physical validation pending.

## 1.3.0-dev.1 — playback diagnostics

- Opt-in Audio read diagnostics setting, disabled by default.
- Cumulative queue wait, request wait, full-request cache hits/misses, physical read timing and sectors, GStreamer initialization, seek-to-first-sample and sequential read timing, HTTP first-data/read timing and concurrent audio streams.
- No change to scheduler policy, cache capacity, optical error correction or playback protocol. Timing instrumentation may introduce small overhead when enabled.
- Balanced-mode physical validation pending.

## 1.2.1 — startup reliability

- Initialize Python typing and metadata recovery before starting the MQTT companion worker to address a suspected intermittent import race on startup.
- Add fresh-process startup-order regression coverage for 32 and 64 MiB cache settings.
- No changes to audio reading, caching or metadata selection. Automated regression workflow #144 passed. On 7 December 2026, repeated physical restarts with MQTT enabled, 32 and 64 MiB cache settings and configuration changes all passed; metadata and playback performance were confirmed unchanged. The suspected import race was not independently reproduced.

## 1.2.0 — metadata selection improvements

- Added preferred MusicBrainz release country selection.
- Added optional standalone album preference, enabled by default.
- Added UK, Europe and Worldwide regional fallback logic.
- Preserved verified recording identity safeguards.
- Added preference-aware persistent metadata caching.
- Integrated preferences into initial and background metadata lookups.
- Added 18 offline regression tests.
- No changes to the audio reading engine.
- Physical validation on 7 December 2026: Leonard Cohen's The Future selected the European release with GB and standalone preference enabled; disabling standalone preference selected The Collection (disc 4). Restoring the preference recovered the cached album and artwork. Tracy Chapman identification and playback controls passed regression testing on the tested system.
- Offline regression workflow passed for the development build; other discs and hardware combinations remain subject to normal validation.

## 1.1.0 — metadata recovery and selectable reading correction

- Background MusicBrainz metadata recovery, with Retry-After handling.
- Revised catalogue identifiers refresh recovered metadata while preserving existing session streaming aliases.
- Selectable Fast, Balanced and Secure reading modes; Fast remains the default.
- Lazy GStreamer verified readers integrated with adaptive scheduling and optical error logging.
- Hardware testing reported responsive playback controls with stronger correction. The observed CD-R audio glitch remained unchanged; a recording defect is suspected but not proven. Recovery effectiveness on damaged discs remains unverified.

## 1.0.0 — first stable release

Based on the validated 0.2.23 baseline. MIT licence, release documentation, setup guides and known limitations. No playback-engine changes from 0.2.23.

## 0.2.23

- Simplified public configuration from 18 to 10 options.
- Removed six diagnostic switches plus scheduler and dynamic_webdav from public schema.
- Enforced Fast/adaptive dynamic playback internally; retired switches ignored in production.
- Existing tested settings retained through HAOS upgrade.
- 51 automated tests passed; recognised and unrecognised CD catalogue, artwork, MQTT and jukebox smoke tests passed.

## 0.2.22

- Production defaults, early credential/configuration validation, original logo/icon and bundled generic artwork.
- 49 automated tests passed; eight end-to-end physical acceptance scenarios completed.
- Invalid empty password rejection and recovery confirmed.

## 0.2.18–0.2.21

- HTTP request/connection limits, token authentication validation, lifecycle and queue hardening.
- Metadata/cache validation, bounded artwork reads, stale-result isolation.
- MQTT reconnect, discovery replay and shutdown reliability.

## Earlier milestones

- 0.2.15–0.2.17: MQTT companion, diagnostic album ID, automatic jukebox, non-audio/media recovery.
- 0.2.8–0.2.14: OpenSubsonic, enhanced-CD boundaries, exact-match metadata selection and optical drive discovery.
- 0.2.0–0.2.7: live disc sessions, dynamic WebDAV, metadata tags/cache and artwork.
- 0.1.x: optical read benchmarks, virtual WAV ranges, adaptive reading and RAM cache.

See [project history](https://github.com/Decibelnet/HAOS_Virtual_Audio_CD/blob/main/docs/PROJECT.md) for detailed evidence.
