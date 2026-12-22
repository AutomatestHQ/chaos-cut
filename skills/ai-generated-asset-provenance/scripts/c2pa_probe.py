#!/usr/bin/env python3
"""Quick, dependency-free check for an embedded C2PA / Content Credentials manifest and its key fields.
It is a strings-level probe, not a signature validator: for validation use the official c2patool (Apache-2.0/MIT) if installed.
Usage: c2pa_probe.py FILE [FILE ...]   -> prints whether a manifest is present, the generator (softwareAgent / claim_generator),
digitalSourceType, organisation names and the manifest id. Run it on the ORIGINAL and on every derivative (upscale, video)."""
import re, sys
KEYS = [b'softwareAgent', b'claim_generator', b'digitalSourceType', b'c2pa.created', b'c2pa.actions', b'trainedAlgorithmicMedia', b'urn:c2pa:', b'name']
for p in sys.argv[1:]:
    b = open(p, 'rb').read()
    has = b'c2pa' in b or b'jumb' in b
    print(f'== {p}: C2PA manifest {"PRESENT" if has else "not found"} ({len(b)} bytes)')
    if not has: continue
    strs = [s.decode('utf-8', 'replace') for s in re.findall(rb'[\x20-\x7e]{4,}', b)]
    seen = set()
    for i, s in enumerate(strs):
        if any(k.decode() in s for k in KEYS) and s not in seen:
            seen.add(s); nxt = strs[i + 1] if i + 1 < len(strs) else ''
            print(f'  {s[:120]}' + (f'  ->  {nxt[:120]}' if len(s) < 40 else ''))
