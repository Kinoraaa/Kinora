# Kinora for LG webOS (WebOS-Chromium wrapper)

App packaging files for LG webOS TVs based on **WebOS-Chromium 1.2.36** (Chromium 159), targeting `https://kinora.com.co/`.

## Compatibility
- Tested on LG 55UN71003LB (webOS 5.0).
- Intended for webOS 3.4–11 (Developer Mode required; no root).

## Notes
- Prebuilt `*.ipk` files and `build/` outputs are excluded from Git due to size.
- Preserve upstream WebOS-Chromium BSD 3-Clause license and `licenses/` when distributing packages.
- Runs without Chromium sandbox / site isolation due to webOS kernel constraints; avoid sensitive credentials.
