# Dependency provisioning (operator guide)

Design and rationale: `docs/decisions/ADR-0008-dependency-acquisition.md`. Everything here is operator-controlled; the model can only choose a catalog capability and pass arguments.

## Where things live
- **Catalog:** `<state-dir>/capabilities.json` (IDE service). It must be outside the workspace, owned by you, and not world-writable. It is loaded when a run starts in `edit`/`execute` mode with the `sandbox` or `trusted-local` backend.
- **Cache:** `<state-dir>/<workspace-id>-tools/<key>/`. Each entry holds `tool/` (venv, `node_modules` prefix or extracted archive) and `ready.json`, the manifest of every installed file with its sha256.

## Catalog format (version 2)
```json
{
  "version": 2,
  "policy": {"online": false, "origins": ["https://files.pythonhosted.org"]},
  "capabilities": {"image.crop": ["pngcrop", "system-convert"]},
  "tools": {
    "pngcrop": {
      "install": "wheel", "executable": "pngcrop",
      "package": {"ecosystem": "pypi", "name": "pngcrop", "version": "1.0"},
      "artifacts": [{"source": "/opt/approved-wheels/pngcrop-1.0-py3-none-any.whl", "sha256": "<64 hex>"}],
      "platforms": ["any"], "smoke": {"argv": ["--self-test"], "exit": 0, "output": "self-test ok"},
      "license": "MIT"
    },
    "system-convert": {"install": "installed", "executable": "convert", "smoke": {"argv": ["-version"], "output": "ImageMagick"}}
  }
}
```

**Tool fields:**
- `install`: `installed` | `wheel` | `npm` | `archive`.
- `package.ecosystem`: `pypi` | `npm` | `archive`, matching `install`.
- `artifacts`: the complete closure. Each needs `source` (an absolute local path outside the workspace, or an https URL) and `sha256` or `sha512` (hex). `file` is optional and defaults to the URL or path basename.
- `platforms`: `any` or tags such as `linux-x86_64`, `darwin-arm64`, `win32-amd64`.
- `smoke`: `argv` (defaults to `["--version"]`), `exit`, and optional `output` text that must appear.
- `path`: archives only; the executable's path inside the archive.
- `approved`: required `true` for remote artifacts.

**Policy:**
- `online`: allows downloads at all.
- `origins`: exact `scheme://host[:port]` origins allowed for downloads. Only the maintainer-approved public origins `https://pypi.org`, `https://files.pythonhosted.org` and `https://registry.npmjs.org` (plus loopback test servers) are accepted. Redirects are followed only to listed https origins (at most 5); anything else is `NETWORK_BLOCKED`.

v0.2 catalogs (`{"name": {"entrypoint", "wheels": [{"path", "sha256"}]}}`) are still accepted.

## Commands (operator only, never exposed to the model)
```bash
# Resolve an exact, hash-pinned closure from an index you approve; prints a tool entry with "approved": false for review.
python -m agent_harness.capabilities lock-pypi --registry https://pypi.org/simple --executable <exe> '<name>==<version>'
python -m agent_harness.capabilities lock-npm  --registry https://registry.npmjs.org --executable <exe> '<name>@<version>'
# Remove cache entries no catalog tool uses and unpublished leftovers (entries in use are skipped).
python -m agent_harness.capabilities gc --catalog <catalog> --cache <cache dir> --workspace <workspace>
```
`lock-*` contacts the registry you name, from your machine. Signatures are verified before the entry is printed. This needs `pip install "agent-harness[signatures]"`; without it, the command fails unless you pass `--no-verify-signatures`, which is recorded in the entry.
- **npm:** every artifact's registry signature must verify with a registry key valid at publish time, or the command fails (`VERIFICATION_FAILED`). The result is recorded as `"signature": {"type": "npm-registry", "keyid": …}`.
- **PyPI:** for each wheel, the index's PEP 691 JSON must list the locked sha256. If it publishes PEP 740 provenance, every attestation must verify (Sigstore) for this file, and the publisher identity is recorded for your review, e.g. `{"kind": "GitHub", "repository": "pypa/sampleproject", "workflow": "release.yml"}`. Wheels with no provenance are marked `"status": "none published"`; decide whether that is acceptable before setting `approved`. Verification fetches Sigstore's trust root over the network.

## What the model sees
- `run_capability(capability, argv)`: resolves the capability (installed tool, verified cache, approved alternative, then provisioning) and runs it.
- `run_command(argv)`: if `argv[0]` cannot be executed and exactly matches a catalog `executable`, that tool is provisioned and the command runs once more. No other failure triggers provisioning.

| Code | Meaning |
|---|---|
| `INSTALL_REQUIRED` | Remote artifacts need approval; the error carries the proposal (source, version, digests, license) |
| `NETWORK_BLOCKED` | Origin not in `policy.origins`; nothing was downloaded |
| `NETWORK_ERROR` | Download failed or exceeded its deadline; staging removed |
| `PACKAGE_UNAVAILABLE` | Artifact missing (404/410 or missing local file) |
| `INCOMPATIBLE_PLATFORM` | Tool or wheel tags do not match this host/interpreter |
| `VERIFICATION_FAILED` | Digest mismatch, incomplete closure, unsafe archive, wrong package identity or failed smoke test |
| `DENIED` | Backend `disabled`/`docker`, or an artifact path outside approved locations |
| `TIMEOUT` | Install step or lock wait exceeded its limit |

## Tested scope
Linux x86_64: wheels, npm tarballs and tar archives with the trusted-local and sandbox backends; lock/download against local HTTP registries.
Public registries (2026-12-09, `docs/evidence/phase3-registry/`):
- `sampleproject==4.0.0` plus `peppercorn` 0.6 from PyPI. PEP 740 verified for sampleproject; none published for peppercorn.
- `semver@7.6.3` from npm, with the registry signature verified.
Both were provisioned and run in the bubblewrap sandbox; the second run came from the verified cache.
macOS and Windows: the CI matrix passes (run 48305849304). The sandbox backend is Linux-only, so there, provisioning was exercised with trusted-local and POSIX-shell fixtures were skipped.

**Known limitations:**
- **Provenance:** npm provenance attestations are not verified.
- **Project dependencies:** installing the target project's own dependencies is not implemented. By maintainer decision, it waits for the Phase 4 egress policy.
