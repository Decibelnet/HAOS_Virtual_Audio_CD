# Virtual Audio CD — project handover

## Goal
Standalone HAOS app exposing physical audio CDs as seekable virtual WAV files through a stock Music Assistant filesystem source. No MA patches, custom MA image, HAOS host modifications or permanent audio extraction. MusicBrainz metadata, Cover Art Archive, playlist and disc lifecycle synchronisation. Transport not yet selected.

## Current milestone
Compare cdparanoia CLI, libcdio, libcdio-paranoia, GStreamer cdparanoiasrc and cdiocddasrc. Keep reading interface independent of filesystem transport.

## Hardware and baseline
HAOS 18.4 amd64; Slimtype eBAU108 USB drive, previously /dev/sr0 and /dev/sg1. Prior prototype: TOC 2.86 s, single sector 8.53 s, with -Z 6.95 s, first PCM 8.57–11.4 s under differing conditions. Preserve MA_CD_Provider separately.

## Test plan
First prove container build, device access and library/plugin discovery. Then compare cold/warm opens, TOC, first PCM, sequential throughput, random seeks, cross-track reads, byte consistency and damaged disc recovery. No competing drive users during testing. Record repeated timings and PCM hashes, not audio files. Distinguish spin-up from process startup. No final backend or licence selected.

## Status
0.1.0 is a diagnostic scaffold only; no performance comparison or virtual filesystem yet. Hardware validation pending.
