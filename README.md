# VHD NDW closures - FIELD053 A8A

Diagnostic pilot only, no route authorization. Sources: https://opendata.ndw.nu/ (NDW; derived by VanHappenDriver, not endorsed by NDW). General open data terms: https://docs.ndw.nu/algemeen/data-gebruiksvoorwaarden/ (CC0 unless otherwise specified). Verify dataset-specific conditions before production redistribution.

The manual workflow reads three public feeds and writes a compact candidate-only ZIP as a temporary Actions artifact. No Android source, graphs, GPS data, credentials, permanent live feed, scheduling or routing integration. No raw feed is uploaded. All records retain routing_authorized=false. Age limits 15 minutes for current feeds and 60 minutes for planning are pilot acceptance thresholds only.

Run manually in Actions -> FIELD053 A8A - NDW diagnostic pilot -> Run workflow. Download the artifact (outer ZIP contains report ZIP). For local or Oracle use: python3 generate.py --out output ; for a historical fixture: python3 generate.py --replay /path/to/verified-capture.zip --out output. Output directory must be new. No external Python dependencies.

Next stages: verify GitHub run; resolve direction/conflict and freshness policy; test a scheduled publication and HTTPS delivery; integrate in DEBUG only, then approve production separately. Schedule target 15 minutes; GitHub does not guarantee punctuality. Do not treat artifact as a reliable runtime endpoint.

## A8B scheduled diagnostic refresh

The existing workflow refreshes at minutes 7, 22, 37, 52 UTC, with manual dispatch retained. After validation it updates only `latest.json.gz` on the separate `ndw-data` branch, with a single GitHub Contents API update. A failed generation or validation leaves the last published file unchanged; consumers MUST check timestamps and must not interpret a stale snapshot as absence of closures. URL (only available after successful publication): https://raw.githubusercontent.com/vanhapapp-stack/vhd-ndw-closures/ndw-data/latest.json.gz .

Diagnostic only; routing authorization remains false at snapshot and record level. No Android changes. The generator stays portable to Oracle. The data branch retains commit history during the pilot; review its growth before long-term use. Schedule is best effort, not a road-safety service or real-time guarantee. Disable the workflow in Actions to stop the pilot. Verify dataset-specific redistribution terms before production use.
