# Playwright 1.65.2 artifact qualification

## Scope and status

This branch contains metadata and a local qualification tool only. Application
pins, runtime, RCC, and production configuration are unchanged. No Jarvis
installation, remote browser session, application release, deployment, or public binary
upload occurred during initial qualification. Subsequently, Josh explicitly authorized
private artifact storage. Jarvis provisioning requires separate platform approval.

The target assumption is Debian 13, Linux x86_64, CPython 3.12.11 with
`cpython-312-x86_64-linux-gnu` ABI. Jarvis architecture and ABI remain unverified.
The Playwright wheel is `py3-none-manylinux1_x86_64`, not a CP312 extension wheel.
Its native driver and the browser archives still require a compatible Linux
architecture, dynamic loader, glibc, libraries, and security policy.

Source inspected at `b6c890dfae0f951fc83cacc359197da195f0b8d5` includes
`package.yaml`, `qualification/`, and `src/linkedin/utils/tools.py:configure_browser`.
The package pins Python 3.12.11 and robocorp-browser 2.3.5, but does not directly
pin Playwright. This qualification selects the explicitly requested 1.65.2
distribution without changing dependency resolution in the application.

## Artifact identity and provenance

[manifest.json](manifest.json) records all exact archive URLs, effective URLs,
revisions, SHA-256 values, and byte sizes. [dry-run.txt](dry-run.txt) records the
official wheel's actual `install --dry-run chromium` output, with the local cache
prefix replaced by a placeholder. It requests Chromium and headless shell 1255,
version 159.0.8154.6, and FFmpeg 1013.

The official wheel came from PyPI. Its 53,474,566 bytes matched PyPI's SHA-256.
Its `playwright/driver/package/browsers.json` and bundled registry implementation
in `lib/coreBundle.js` supplied the browser versions and repository paths.
All original archives were obtained over certificate-validated HTTPS from the
dry-run URLs. Chrome redirects ended at Google's Chrome for Testing bucket;
FFmpeg ended at Microsoft's Playwright distribution endpoint. HTTPS redirects
were restricted to HTTPS. [qualification.json](qualification.json) retains the
effective-URL receipts and redirect chains.

SHA-256 values are locally measured content identities, not publisher-signed
browser checksums. No independent publisher signature or archive checksum was
verified. Every ZIP passed all member CRC checks. Archives were not modified.

## Redistribution gate

Public redistribution of this exact set is **not cleared**. Josh subsequently
authorized private artifact-only storage for his personal experiment. The
[private release](https://github.com/joshyorko/playwright-artifacts-private/releases/tag/playwright-1.65.2-linux-x86_64)
contains the unchanged archives and manifest. Repository visibility was verified
as private before upload. This does not grant public redistribution rights. A GitHub source-code license does not establish
redistribution permission for Chrome for Testing binaries.

The full Chrome archive contains `chrome-linux64/WidevineCdm/LICENSE`. That notice
prohibits use or distribution of the Widevine software without a separate Google
license agreement. Do not publicly upload this original archive under an assumption that
Chromium's source license covers the entire binary bundle. Removing components
would change the exact original artifact and is outside this qualification.

The headless shell includes `LICENSE.headless_shell`, with Chromium and bundled
third-party notices. Binary redistribution requires retention of the applicable
copyright notices, conditions, disclaimers, and other component obligations.
This task did not clear all component rights or Chrome for Testing product terms.

FFmpeg includes `COPYING.LGPLv2.1`. Distribution requires the license and applicable
copyright notices plus satisfaction of LGPL source availability and modification
requirements. A ZIP license file alone does not establish that the matching-source
obligations have been met. No FFmpeg redistribution was performed.

Primary references checked on 2026-12-01:

- [Google Chrome additional terms](https://www.google.com/chrome/terms/) apply to executable Chrome and refer to Google terms and component terms.
- [Google terms, software section](https://policies.google.com/terms) restrict distribution, subject to applicable open source terms.
- [Chrome for Testing documentation](https://developer.chrome.com/blog/chrome-for-testing/) describes the test binaries, not a blanket redistribution grant.
- [Chrome for Testing repository](https://github.com/GoogleChromeLabs/chrome-for-testing) documents upstream artifacts.

Notice digests are in the qualification receipt. Preserve original embedded
notices if a separately authorized repository is established. Rights clearance
must cover every original archive and intended recipients before any upload.

## Repository path contract

[Playwright's artifact repository model](https://playwright.dev/python/docs/browsers#download-from-artifact-repository)
sets `PLAYWRIGHT_DOWNLOAD_HOST` to a base URL. The pinned registry appends these
paths to that base, without the official FFmpeg mirror's `dbazure/download/playwright`
prefix:

```text
builds/cft/159.0.8154.6/linux64/chrome-linux64.zip
builds/cft/159.0.8154.6/linux64/chrome-headless-shell-linux64.zip
builds/ffmpeg/1013/ffmpeg-linux.zip
```

`PLAYWRIGHT_CHROMIUM_DOWNLOAD_HOST` takes precedence for the two Chromium
artifacts; the generic host also covers FFmpeg. Keep both consistent.

GitHub releases expose flat asset names below `releases/download/<tag>/`.
That base alone cannot satisfy these nested paths. If separate redistribution
rights are established, an artifact-only private release could hold unchanged
ZIPs as staging assets. An authorized local provisioning step would verify the
manifest and materialize the nested layout in an existing approved artifact
repository. It would not make the release URL a compatible download host.
The approved private artifact release now provides staging assets. No proxy or
remote service implementing the nested path layout was created.

## Local qualification result

The disposable dev-host repository bound only to `127.0.0.1` and served original
archives at the exact appended paths. The documented installer completed normal
extraction, with three HTTP 200 requests and no upstream fallback downloads.
The first attempt encountered a local inherited-proxy authority mismatch. The
tool adds only loopback to `NO_PROXY` for the local repository test.

Robocorp 2.3.5 source and its actual `browsers_path` functions verified:

- Default Linux cache: `~/.robocorp/playwright`.
- Isolated cache: `$RCC_HOLOTREE_SPACE_ROOT/robocorp/playwright`.
- `ROBOCORP_HOME` does not select these paths in this version.
- `robocorp.browser._context.playwright` overrides `PLAYWRIGHT_BROWSERS_PATH`
  with the selected Robocorp path. A plain CLI install into `~/.cache/ms-playwright`
  does not populate that cache automatically.

The test installed into a disposable home at the default Robocorp path and
verified `.links`, `chromium-1255`, `chromium_headless_shell-1255`, and `ffmpeg-1013`.
The isolated path contract was checked; a separate isolated RCC installation was
not run. No actual RCC or Actions Runtime integration acceptance is claimed.

Headless shell launched with `chromium_sandbox=True`, filled an inline HTML input,
and verified DOM output with external page requests denied. Full Chrome launch
was blocked by `process_singleton_posix.cc:297`, `socket(): Operation not permitted`.
No sandbox flag, kernel policy, host packages, or security setting was weakened.
The Bluefin host used Playwright's unsupported-OS fallback `ubuntu24.04-x64`.
These results do not qualify Debian 13, Jarvis, or production.

## Repeat on an authorized development host

Use an existing CPython 3.12 Linux x86_64 environment containing exactly
`playwright==1.65.2` and `robocorp-browser==2.3.5`. Obtain the manifest's original
archives through an authorized route. Do not run this on Jarvis without separate
platform-approved provisioning.

```sh
python docs/playwright-artifacts/qualify.py /path/to/verified-original-archives
```

The tool verifies SHA-256, size, and ZIP integrity before serving anything. It
creates a disposable loopback repository and Robocorp cache, runs the normal
installer, then tests headless shell and full Chrome with sandboxing enabled.
A launch restriction produces a nonzero exit. The server, extracted browsers,
temporary home, and cache are removed on exit. The input archives remain the
caller's responsibility. Do not use Python's `-O` mode, which disables assertions.

Task download archives, dependencies, and scratch logs were deleted after the
receipt was recorded. Only this small branch's documentation, manifest, receipt,
and qualification tool remain. Private browser storage is available at the release linked above. Jarvis platform
approval and authenticated repository access remain separate requirements. The
release URL is not a compatible installer host.

## Download the private staging assets

On an authorized machine with GitHub access to the private repository, use an
existing authenticated GitHub CLI session. Do not place a token in this document
or in the public branch.

```sh
gh release download playwright-1.65.2-linux-x86_64 --repo joshyorko/playwright-artifacts-private --dir /path/to/private-staging
```

Verify the downloaded archives against `manifest.json` before use. The local
qualification command above verifies hashes and materializes the matching nested
paths automatically. It remains a development-host experiment, not a Jarvis
provisioning instruction. `storage.json` records the private release asset IDs,
byte sizes, and GitHub-computed digests verified after upload.
