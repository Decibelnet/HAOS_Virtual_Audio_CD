# Virtual Audio CD — installation and configuration

## Requirements

- Home Assistant OS on amd64 (the only packaged architecture currently).
- An accessible optical drive exposed as a Linux `/dev/srN` block device. USB Slimtype eBAU108 has been physically validated.
- Music Assistant with the OpenSubsonic source. Official unmodified Music Assistant 2.10.14 was tested.
- Optional: Home Assistant MQTT integration and a Supervisor-discoverable MQTT broker, such as the Mosquitto broker app.
- Optional: Internet access for MusicBrainz and Cover Art Archive.

Stop Audio CD Benchmark and other software accessing the drive. No host modifications or disabled protection mode should be needed for the tested setup.

## Install and start

Add `https://github.com/Decibelnet/HAOS_Virtual_Audio_CD` in the Home Assistant app store repository menu. Install Virtual Audio CD.

Connect the optical drive before starting. In Configuration select its stable USB device alias if available (or the correct `/dev/srN`). Do not select a hard disk. Automatic selection only succeeds when exactly one accessible optical drive is visible inside the app; explicit selection is recommended.

Set a unique, nonempty OpenSubsonic password, save and start. The app starts with an empty catalogue if no disc is present. Startup is manual by default; enable Start on boot if desired. A selected drive missing at startup may prevent Supervisor from starting the container. Reconnect it first.

## Configuration

| Setting | Default | Purpose |
|---|---|---|
| optical_device | unset | Optical drive or stable alias; select explicitly when possible. |
| presentation_protocol | opensubsonic | Recommended; WebDAV is experimental and unauthenticated. |
| sonic_username | cd | OpenSubsonic username. |
| sonic_password | empty | Set a unique password before starting OpenSubsonic. |
| reading_mode | fast | Fast (default): direct adaptive reading; Balanced: GStreamer paranoia mode 6; Secure: GStreamer paranoia mode 255 for stronger correction. Stronger correction may increase read latency and cannot repair audio already recorded incorrectly. |
| cache_size_mib | 32 | PCM cache limit, 1–128 MiB; not a total process memory limit. |
| auto_metadata | false | Allow online exact-disc MusicBrainz lookup. |
| preferred_country | none | Preferred MusicBrainz release country. UK (GB) falls back to Europe (XE), then Worldwide (XW). |
| prefer_standalone | true | Prefer standalone single-disc albums over multi-disc collections when verified recording identities agree. |
| auto_artwork | false | Allow cover art lookup; requires auto_metadata. |
| fallback_artwork | true | Bundled offline artwork for generic discs with no metadata. |
| mqtt_companion | false | Optional Home Assistant discovery and read-only states. |

Dynamic disc handling and adaptive scheduling are internal. Diagnostic options are no longer exposed. Configuration errors are logged before hardware/network initialisation. Changes require restarting the app. Do not share actual passwords.

## Music Assistant setup

1. Open Music Assistant → Settings → Music Sources → Add music source → OpenSubsonic.
2. Enter the VACD internal hostname as the server URL, prefixed with `http://`, and port `8765` in the separate port field. Find the hostname using the VACD app information or `ha apps info <installed-slug>` in a Home Assistant terminal. A tested example is `http://5ec651ff-virtual-audio-cd`; use the hostname reported by your installation, not a guessed one. If the client has a single URL field, append `:8765`.
3. Enter the same username and password as VACD. Leave API key and additional path blank and legacy authentication disabled.
4. Disable library synchronisation for this transient source (all available library-sync categories). Browse the source rather than permanently adding CD tracks to the library.
5. Save the source. Insert a CD, browse the live album, and choose Play album or an individual track.

Leave the VACD host port blank/disabled in Network configuration for internal HAOS access. Do not forward it to the Internet. Token authentication does not encrypt HTTP. If an external Music Assistant instance must access VACD, network isolation and access protection require separate configuration and have not been validated here.

Each insertion creates new session identifiers. Old library entries, favourites or saved playlists can retain expired identifiers; remove stale mappings from Music Assistant if necessary. The catalogue is empty when no audio disc is present. Do not remove unrelated music library entries.

## Metadata, artwork and privacy

Enable auto_metadata and auto_artwork for online identification. Exact disc matches are preferred; missing, ambiguous or unavailable results fall back to generic names. A known album without cover art may have no image; the bundled Unknown Artist cover is intended for generic discs only. Artwork available in MQTT means a cover is served, whether genuine or fallback.

Disc IDs and TOC-related lookup data are sent to MusicBrainz; release identifiers are used for Cover Art Archive. Metadata and artwork caches reside under the app's /data directory. The bounded PCM cache is in RAM, and VACD creates no permanent audio files. Other software may buffer audio separately.

When multiple verified MusicBrainz releases match an inserted disc, VACD can use the preferred release country and standalone album preference to resolve ambiguity. Conflicting recording identities remain subject to the existing safeguards. Metadata caches are isolated by preference settings, allowing identification to be reconsidered when configuration changes. The selected release may not represent the exact physical pressing.

## Optional MQTT and jukebox

Enable mqtt_companion when a supported broker is available. Home Assistant MQTT discovery should create a Virtual Audio CD device. See the [MQTT guide](https://github.com/Decibelnet/HAOS_Virtual_Audio_CD/blob/main/docs/MQTT.md) for the automation and entity descriptions. Audio playback does not depend on MQTT.

## Limitations and help

See [troubleshooting](https://github.com/Decibelnet/HAOS_Virtual_Audio_CD/blob/main/docs/TROUBLESHOOTING.md). Only the tested amd64 hardware/software combination is validated. WebDAV remains experimental; use OpenSubsonic for live CD browsing. Music Assistant can continue playing previously buffered audio after ejection. Fast mode does not implement full secure-ripping error correction. Balanced and Secure provide stronger read correction, but damaged discs are not certified.

Report issues with sanitised logs and version/drive details at the project GitHub repository.
