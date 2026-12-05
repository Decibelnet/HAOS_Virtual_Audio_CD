# MQTT companion and automatic CD jukebox

Enable MQTT discovery in Home Assistant, install/start a Supervisor-discoverable MQTT broker (tested with Mosquitto), and enable mqtt_companion in VACD. No broker password needs to be copied into VACD; it obtains service details through Supervisor. Restart VACD and look for the Virtual Audio CD MQTT device.

## Entities

| Name | Meaning |
|---|---|
| Drive connected | Accessible optical drive present. |
| Drive state | no_disc, tray_open, drive_not_ready, disc_ok, disconnected, error or unknown/no_info. |
| Disc present | Physical media present; may be unknown while detection is uncertain. |
| Audio CD present | Audio tracks detected. |
| Catalogue ready | Live playable catalogue published. |
| Album / Artist | Current disc metadata or generic names. |
| Audio tracks | Physical audio track count. |
| Disc duration | Total audio duration, seconds. |
| Artwork available | Genuine or generic cover served. |
| Metadata source | none, musicbrainz or generic. |
| MusicBrainz status | idle, searching, retrieved, cached, not_found, ambiguous, service_unavailable, timeout, error, disabled or busy. |
| Album ID | Diagnostic sensor: current session-specific OpenSubsonic album ID. |

The companion uses retained discovery/state and availability messages. It reconnects independently of playback and republishes discovery on Home Assistant startup. Clean shutdown availability and recovery were physically tested; abrupt network loss can delay unavailability and state transitions may be coalesced.

## Automatic playback

Requires the Home Assistant Music Assistant integration, a configured VACD OpenSubsonic music source and a Music Assistant player entity.

Find the actual entity IDs in the MQTT device page and the actual OpenSubsonic provider instance ID in your Music Assistant setup (for example, from a VACD album URI). The example below uses placeholders for the player and provider instance. Replace them and verify all sensor IDs before enabling.

```yaml
alias: VACD - Automatic CD jukebox
description: Automatically play an inserted physical audio CD
triggers:
  - trigger: state
    entity_id: binary_sensor.virtual_audio_cd_catalogue_ready
    from: "off"
    to: "on"
actions:
  - wait_template: >
      {{ is_state('binary_sensor.virtual_audio_cd_audio_cd_present', 'on')
         and states('sensor.virtual_audio_cd_album_id')
         is match('^[0-9a-f]{12}-album$') }}
    timeout: "00:00:05"
    continue_on_timeout: false
  - action: music_assistant.play_media
    target:
      entity_id: media_player.REPLACE_WITH_YOUR_PLAYER
    data:
      media_id: >
        opensubsonic--REPLACE_WITH_INSTANCE_ID://album/{{ states('sensor.virtual_audio_cd_album_id') }}
      media_type: album
      enqueue: replace
mode: restart
```

This replaces the selected player's queue; only enable it if that is the intended behaviour. Both recognised and generic discs are supported. The off-to-on trigger avoids playing on every MQTT reconnect, but a recovery from unavailable directly to on may not trigger. Very rapid disc swaps or missing MQTT transitions may also require manual playback. Do not use a static album ID, since IDs change each session.

Ejection withdraws the live catalogue but cannot flush Music Assistant's existing buffers. If adding a stop-on-eject automation, restrict it to a player actually playing VACD media so it does not interrupt unrelated sources. No automatic stop automation is enabled by VACD.
