<p align="center"><img src="virtual_audio_cd/logo.png" width="220" alt="Virtual Audio CD logo"></p>

# Virtual Audio CD (VACD)

Play physical audio CDs through Music Assistant, directly from Home Assistant OS. No permanent audio extraction, no modified Music Assistant server and no host operating system modifications.

VACD reads the inserted disc on demand, presents seekable CD-quality virtual WAV tracks through a read-only OpenSubsonic interface, and withdraws the catalogue when the disc is removed. An optional MQTT companion enables automatic CD jukebox playback with Home Assistant automations.

## Features

- Native CD audio: stereo 44.1 kHz, 16-bit PCM, without lossy transcoding by VACD.
- Adaptive optical reading with a bounded in-memory PCM cache and selectable Fast, Balanced and Secure reading modes.
- Play, pause, resume, seek, skip and audibly gapless transitions on the tested system.
- Automatic disc detection, safe session replacement and USB drive recovery.
- Optional exact-disc MusicBrainz metadata and Cover Art Archive artwork, with persistent metadata/artwork caches.
- Offline generic album artwork when disc metadata is unavailable.
- Optional MQTT discovery with 13 Home Assistant entities.
- Standard Music Assistant OpenSubsonic provider; experimental WebDAV also available.

## Quick start

Requirements: Home Assistant OS on amd64, an accessible optical drive, and Music Assistant with its OpenSubsonic music provider. Stop other applications that use the same drive.

1. In Home Assistant, open **Settings → Apps → App store → ⋮ → Repositories** (older versions may call these Add-ons).
2. Add this repository: `https://github.com/Decibelnet/HAOS_Virtual_Audio_CD`.
3. Install **Virtual Audio CD**, not the development-only Audio CD Benchmark.
4. Select your optical drive, set a unique OpenSubsonic password, and save. Leave Fast and the 32 MiB cache selected initially.
5. Start VACD and inspect its log. Configure Music Assistant as described in the installation guide.
6. Insert a CD and browse the OpenSubsonic source. Optionally enable MQTT and set up automatic playback.

[![Add repository to Home Assistant](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2FDecibelnet%2FHAOS_Virtual_Audio_CD)

## Documentation

- [Installation and configuration](virtual_audio_cd/DOCS.md)
- [MQTT companion and automatic jukebox](docs/MQTT.md)
- [Troubleshooting and limitations](docs/TROUBLESHOOTING.md)
- [Technical history and validation](docs/PROJECT.md)
- [Changelog](virtual_audio_cd/CHANGELOG.md)

## Validation and scope

The v0.2.23 baseline passed 51 automated offline regression tests. Physical testing used Home Assistant OS 18.4 (amd64), Music Assistant 2.10.14 and a Slimtype eBAU108 USB optical drive. The full v0.2.22 acceptance programme passed, followed by configuration migration and recognised/unrecognised disc smoke tests on v0.2.23. Other drives, architectures, damaged discs and player combinations are not yet validated.

The OpenSubsonic interface is intended for a trusted internal network; keep optional LAN port exposure disabled. It uses token authentication over HTTP, not TLS. WebDAV is experimental and unauthenticated. Music Assistant may continue playing buffered audio after ejection; gapless playback was assessed by listening, not sample-level measurement.

## Privacy and acknowledgements

Online metadata and artwork lookup are opt-in. Enabling them sends the disc identifier/lookup information to [MusicBrainz](https://musicbrainz.org/) and relevant release information to [Cover Art Archive](https://coverartarchive.org/). Metadata and artwork can be cached locally; PCM audio is not permanently extracted by VACD. Music Assistant and players may maintain their own buffers or caches.

VACD is an independent community project, not an official Home Assistant, Music Assistant or MusicBrainz product. It uses libcdio, libdiscid, Paho MQTT and other third-party components under their respective licences. Original VACD software and documentation are available under the [MIT License](LICENSE). Third-party software and content retain their respective licences.

Report issues at [GitHub Issues](https://github.com/Decibelnet/HAOS_Virtual_Audio_CD/issues). Include versions, optical drive model, reproduction steps and sanitised logs; do not include passwords, authentication tokens or private network details.
