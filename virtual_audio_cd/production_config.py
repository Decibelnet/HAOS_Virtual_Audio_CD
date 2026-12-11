"""Validate configuration before opening hardware or starting network services."""
DEFAULTS=dict(presentation_protocol="opensubsonic",reading_mode="fast",scheduler="adaptive",
              cache_size_mib=32,paranoia_cache_sectors=-1,dynamic_webdav=True,sonic_username="cd",sonic_password="",
              auto_metadata=False,auto_artwork=False,mqtt_companion=False,fallback_artwork=True,
              preferred_country="none",prefer_standalone=True,read_diagnostics=False,playback_priority=False,ma_observe=False,ma_scheduling=False,ma_url='',ma_token='')
DIAGNOSTICS=("metadata_test","session_test","disc_state_test","concurrent_test","integrity_test","wav_tag_test")

def validate_development_options(raw):
    if not isinstance(raw,dict):
        raise ValueError("Configuration must be a mapping")
    opts={**DEFAULTS,**dict.fromkeys(DIAGNOSTICS,False),**raw}
    for key in ("dynamic_webdav","auto_metadata","auto_artwork","mqtt_companion","fallback_artwork","prefer_standalone","read_diagnostics","playback_priority","ma_observe","ma_scheduling",*DIAGNOSTICS):
        if type(opts[key]) is not bool:
            raise ValueError(key+" must be true or false")
    for key,allowed in (("presentation_protocol",("webdav","opensubsonic")),
                        ("preferred_country",("none","GB","XE","US","DE","FR","JP","CA","AU","XW")),
                        ("reading_mode",("fast","balanced","secure")),("scheduler",("legacy","batched","adaptive"))):
        if opts[key] not in allowed:
            raise ValueError("Invalid "+key)
    if type(opts["cache_size_mib"]) is not int or not 1<=opts["cache_size_mib"]<=128:
        raise ValueError("cache_size_mib must be an integer from 1 to 128")
    if type(opts["paranoia_cache_sectors"]) is not int or opts["paranoia_cache_sectors"] not in (-1,300,600,900,1200):
        raise ValueError("paranoia_cache_sectors must be -1, 300, 600, 900 or 1200")
    selected=[key for key in DIAGNOSTICS if opts[key]]
    if len(selected)>1:
        raise ValueError("Enable only one diagnostic test at a time")
    device=opts.get("optical_device")
    if device is not None and not isinstance(device,str):
        raise ValueError("Select an optical device in configuration")
    dynamic=opts["dynamic_webdav"] or opts["presentation_protocol"]=="opensubsonic"
    if not selected or selected==["wav_tag_test"]:
        if dynamic and opts["scheduler"]!="adaptive":
            raise ValueError("Dynamic playback requires scheduler: adaptive")
        if opts["presentation_protocol"]=="opensubsonic":
            if opts["wav_tag_test"]:
                raise ValueError("WAV tag test requires WebDAV")
            for key,limit in (("sonic_username",128),("sonic_password",1024)):
                value=opts[key]
                if not isinstance(value,str) or not value.strip() or len(value)>limit or any(ord(ch)<32 or ord(ch)==127 or 0xD800<=ord(ch)<=0xDFFF for ch in value):
                    raise ValueError("Set a valid non-empty "+key+" in the app configuration")
        if opts["auto_artwork"] and not opts["auto_metadata"]:
            raise ValueError("auto_artwork requires auto_metadata")
        if opts["wav_tag_test"] and not dynamic:
            raise ValueError("WAV tag test requires dynamic_webdav")
        if not dynamic and (opts["auto_metadata"] or opts["mqtt_companion"]):
            raise ValueError("Metadata and MQTT companion require dynamic playback")
    return opts


# The production entry point never honours retired diagnostic or scheduler
# settings, even if Supervisor preserves them in an upgraded options.json.
PUBLIC_OPTIONS=frozenset(("optical_device","presentation_protocol","sonic_username",
                          "sonic_password","reading_mode","cache_size_mib","paranoia_cache_sectors",
                          "auto_metadata","auto_artwork","fallback_artwork","mqtt_companion",
                          "preferred_country","prefer_standalone","read_diagnostics","playback_priority","ma_observe","ma_scheduling","ma_url","ma_token"))
RETIRED_OPTIONS=frozenset((*DIAGNOSTICS,"dynamic_webdav","scheduler"))

def validate_options(raw):
    """Validate the public options and enforce the proven production path."""
    if not isinstance(raw,dict):
        raise ValueError("Configuration must be a mapping")
    public={key:value for key,value in raw.items() if key in PUBLIC_OPTIONS}
    return validate_development_options(public)
