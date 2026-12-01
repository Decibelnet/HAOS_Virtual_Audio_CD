# Virtual Audio CD 0.1.0

Initial hardware-validation app. Stop Audio CD Benchmark and any other optical drive users before starting. Insert an audio CD. Select fast or balanced in Configuration, save and start. Check logs for virtual WAV sizes, header and byte-range self-test results. Stop before switching modes.

No permanent audio extraction, no network service, no Music Assistant integration yet. Fast uses direct libcdio in eight-sector physical requests. Balanced uses GStreamer fragment mode. Tested on ordinary audio discs only; mixed-mode discs, disc changes, concurrency, cache and damaged media require additional validation.
