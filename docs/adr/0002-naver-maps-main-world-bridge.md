# Native Naver Maps overlay and passive fetch interception via MAIN-world bridge

A lightweight `MAIN`-world script accesses `fin.land.naver.com`'s live `naver.maps.Map` instance (via React fiber context `mainMap.map`) to draw isochrone polygons natively with `new naver.maps.Polygon(...)`, and passively intercepts `fin.land.naver.com`'s own `fetch` responses for listing/complex payloads so the isolated content script receives exact coordinates and structured fields (maintenance fee, floor, description, complex peers) without issuing extra requests. Turf.js handles client-side polygon intersection and point-in-polygon math before coordinates are passed to Naver Maps.

## Considered Options

- **Synced SVG/Canvas overlay over the map container**: Fragile against zoom/pan animations and projection math when `window.naver.maps.Polygon` is already available natively on the page.
- **DOM scraping only**: Simpler, but cannot recover exact listing coordinates for out-of-isochrone dimming or fields hidden until a listing detail panel is opened. DOM text parsing is kept only as a fallback for trap badges.

## Consequences

- Accessing `mainMap.map` via React fiber internals and correlating intercepted `fetch` payloads to DOM cards are coupled to `fin.land.naver.com`'s frontend bundle and may need selector/hook adjustments if Naver ships a major rewrite.
