# Troubleshooting and known limitations

## App will not start

- For OpenSubsonic, set a nonempty username and password. Check the exact configuration error in the log.
- Connect the selected optical drive before starting. If Supervisor rejects the selected device, reconnect it or select the correct optical alias. Refresh the browser if its device list is stale.
- Select an optical drive, not another block device. Stop other applications using the drive.
- Start with Fast; try Balanced or Secure for difficult discs. Retired diagnostic switches remain unavailable. Stronger correction cannot repair defects already recorded in the audio.
- Enable auto_metadata if auto_artwork is enabled.

## Music Assistant cannot connect

Use the actual internal VACD hostname, port 8765, matching credentials, token authentication (legacy authentication off), and no API key or extra path. Check that VACD is running. The internal hostname is not necessarily resolvable from your PC or a separate server. Leave LAN port exposure disabled for the tested HAOS setup.

## Old disc or missing tracks in Music Assistant

VACD uses a live catalogue and new IDs for each disc session. Disable library sync for this source and remove stale VACD library mappings if they obscure live Browse results. Navigate back to the source root and browse again. WebDAV clients can retain directory listings; OpenSubsonic is recommended.

An enhanced CD with a supported trailing data session exposes only verified audio tracks. Data-only media produce no playable catalogue. Unusual mixed-mode layouts are not broadly validated.

## Generic metadata or missing artwork

Enable automatic metadata and, optionally, automatic artwork. Exact disc matches can be absent or ambiguous. Service failures and timeouts fall back to generic tracks. The generic cover is bundled locally and requires no network; it is not used as genuine artwork for a recognised album. Check MusicBrainz status in MQTT or logs. Cached matches may work during outages. Metadata lookup can add several seconds before the catalogue becomes ready; do not expect instant publication on uncached discs.

## Playback delays, skipping or ejection

Initial audio can take a few seconds while the optical drive seeks/spins up. Subsequent cached reads can be faster. Actual latency varies by media, drive, network, and player. Music Assistant may keep playing buffered audio after eject, USB removal or VACD shutdown; VACD rejects stale session requests but does not control the player's buffer. Stop playback manually if needed.

Hot unplug/reconnect was validated while the app was running. Starting with the selected drive missing can fail at the Supervisor mapping stage. Native optical I/O can block cleanup until the underlying read returns. Damaged media and full error correction are not validated.

## MQTT missing or unavailable

Check MQTT integration, broker app and mqtt_companion. VACD retries broker-service failures; playback is independent of MQTT. Entity discovery is retained and republished on Home Assistant birth. See the [MQTT guide](MQTT.md) for automation caveats. Normal shutdown and recovery were confirmed on the tested system.

## Security and scope

- Tested HAOS 18.4 amd64, official MA 2.10.14, Slimtype eBAU108 USB drive. Other drive/controller models, architectures, client versions and players may behave differently.
- OpenSubsonic is a limited read-only live-disc adapter, not a general-purpose Subsonic music server. Favourites are session-local. Lyrics and other unsupported content are not provided.
- WebDAV is experimental and unauthenticated. OpenSubsonic uses token authentication over HTTP, not TLS. Keep both on a trusted internal network, do not expose publicly.
- Gapless operation was assessed by listening to a continuously mixed CD, not sample-level laboratory measurements. Fast mode is not a secure-ripping verifier.
- Bounded queues/cache and configuration checks have been tested, but this is not a formal security audit. Native device calls and external network calls may exceed cooperative deadlines.
- No permanent PCM extraction by VACD; Music Assistant and players may buffer/cache independently.
- The metadata and artwork cache may persist across app restarts. Genuine online artwork remains third-party content.

For a report include VACD/HAOS/MA versions, optical drive model, relevant settings (without secrets), disc type, exact steps and sanitised logs. Avoid posting credentials, tokens or identifying network information.
