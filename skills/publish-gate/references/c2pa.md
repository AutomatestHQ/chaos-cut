# C2PA content credentials (optional)

- Tooling: `c2patool` (open source, Content Authenticity Initiative). **Not installed on the box or the GPU workstation.** The gate runs it only when the manifest claims c2pa in `ai.embedded_provenance.methods` and it is on PATH; if it is not installed the claim is a WARN (cannot verify here).
- Signing needs a certificate the owner must obtain; unsigned or test-signed manifests are not trusted by verifiers. Open decision.
- The XMP digitalSourceType mark written by `embed_provenance.py` is the baseline and works without any certificate.
- Re-encoding (including YouTube's) can strip the manifest; survival is unknown.
