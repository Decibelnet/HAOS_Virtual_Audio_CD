# Virtual Audio CD

Play physical audio CDs directly through Music Assistant using an optical drive connected to Home Assistant OS. VACD presents seekable virtual WAV tracks through OpenSubsonic; audio is read on demand, not permanently ripped to disk.

Select an accessible optical drive, set your OpenSubsonic password, start the app and add the OpenSubsonic source to Music Assistant. Optional MusicBrainz lookup, album artwork and MQTT discovery are available.

See the **Documentation** tab for installation, configuration and setup instructions. OpenSubsonic is the recommended protocol. WebDAV is experimental and unauthenticated; leave optional LAN port exposure disabled.

Tested on amd64 HAOS with a Slimtype eBAU108 USB drive. Other hardware is not yet validated.
