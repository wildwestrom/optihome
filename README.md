# OptiHome

Conversational housing search assistant for Korea, built as a pure client-side Chromium Manifest V3 browser extension targeting `fin.land.naver.com`.

## Features

- **Shadow DOM assistant on Naver Land**: Mounts a collapsible bottom-right chat bubble inside an isolated Shadow DOM on `fin.land.naver.com`.
- **Native Naver Maps & `MAIN`-world bridge**: Communicates between the Shadow DOM UI, isolated content script, `MAIN`-world bridge, and background service worker.
- **Client-side API key management**: Stores API credentials in `chrome.storage.local`, pre-seeded from `.env` in development builds and inspectable/overridable at runtime via the extension's Options page.
- **Formal Lean 4 domain specification**: Core housing, budget, commute, trap detection, and search criteria rules are specified and proved in `spec/`.

## Prerequisites

1. **Node.js & npm**: Node.js 22+ (or use `nix develop` / `direnv allow` with `flake.nix`). Install dependencies from the repository root:
   ```bash
   npm install
   ```

2. **Environment variables (for dev pre-seeding)**: Create a `.env` file in the repository root with your API credentials:
   - `ANTHROPIC_API_KEY` *(primary chat model: Claude Haiku 5.5)*
   - `GEMINI_API_KEY` *(fallback chat model: Gemini 4 Hydrogen)*
   - `TRAVELTIME_APP_ID` and `TRAVELTIME_API_KEY`
   - `X-NCP-APIGW-API-KEY-ID` and `X-NCP-APIGW-API-KEY` *(Naver Geocoding)*

## Build & Load in Chromium

Build the unpacked Manifest V3 extension into `dist/`:

- **Development build** *(pre-seeds `.env` API keys into `chrome.storage.local`)*:
  ```bash
  npm run build:dev
  ```
- **Watch mode** *(rebuilds on file changes in development mode)*:
  ```bash
  npm run dev
  ```
- **Production build** *(omits `.env` keys from the bundle)*:
  ```bash
  npm run build
  ```

To load the extension in Chromium / Chrome:
1. Open `chrome://extensions` and enable **Developer mode**.
2. Click **Load unpacked** and select the `dist/` directory.
3. Open `https://fin.land.naver.com/map` to see the collapsible **OptiHome** bubble in the bottom-right corner.
4. Click **Settings** in the bubble (or open the extension's Options page) to inspect or override API keys at runtime.

## Development & Testing

```bash
npm run typecheck
npm test
cd spec && lake build
```

## Project Structure

- `public/manifest.json` — Chromium Manifest V3 extension manifest.
- `scripts/` — Multi-target Vite MV3 build script (`build.mjs`) and `.env` dev-seed loader (`envSeed.mjs`).
- `src/shared/` — Shared configuration (`config/apiKeys.ts`) and typed messaging contracts (`messaging/protocol.ts`, `messaging/bridgeClient.ts`).
- `src/background/` — MV3 background service worker and message router.
- `src/main-world/` — `MAIN`-world bridge script running on `fin.land.naver.com`.
- `src/content/` — Isolated content script, Shadow DOM host, coordinator, and collapsible React chat bubble UI.
- `src/options/` — Extension Options/Settings page for inspecting and overriding API keys.
- `docs/adr/` — Architecture Decision Records.
- `spec/` — Formal Lean 4 domain specification.

## Spec Reading Order

The core domain model lives in `spec/Spec/`, read in dependency order:

1. `spec/Spec/Lemma.lean` — Helper `lemma` macro for proof plumbing.
2. `spec/Spec/Housing.lean` — Housing building categories (`HousingType`), deal structures (`Deal`), lease durations (`LeaseTerm`), and unit scopes (`UnitScope`).
3. `spec/Spec/Budget.lean` — Floor space (`FloorSpace`), spending caps (`Budget`), live listings (`Listing`), lease-term classification (`classifyLeaseTerm`), unit-scope classification (`effectiveMonthlyCost240`, `classifyUnitScope`), and budget matching (`Budget.matches`).
4. `spec/Spec/Commute.lean` — Transport modes (`TransportMode`), required vs. preferred commute constraints (`Priority`, `CommuteConstraint`), and reachability filtering (`isReachable`, `filterReachable`).
5. `spec/Spec/Trap.lean` — Floor categories (`FloorKind`), listing traps (`Trap`), and trap detection (`isSubstandardFloor`, `isHighMaintenanceFee`, `detectTraps`).
6. `spec/Spec/Criteria.lean` — Canonical search state (`SearchCriteria`) and incremental multi-turn patching (`FieldPatch`, `BudgetPatch`, `CommutePatch`, `CriteriaPatch`).

## License

MIT — see [LICENSE](LICENSE).
