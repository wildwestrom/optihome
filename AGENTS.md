Always build code cleanly, modularly, and with proper architecture and separation of concerns. Never simply bolt on a feature because I asked for it. If you can’t find an easy way to build it naturally, and you'd recommend a refactor to make the whole thing cleanly, stop your work ahead of time and say so.

## Agent skills

### Issue tracker

Issues are tracked as local markdown files under `.scratch/<feature>/`. See `docs/agents/issue-tracker.md`.

### Triage labels

Default five triage labels (`needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`). See `docs/agents/triage-labels.md`.

### Domain docs

Lean spec in `spec/`; ADRs in `docs/adr/`. See `docs/agents/domain.md`.

## API Info

API stuff in `.env`

Variables:
- Naver Client ID: `X-NCP-APIGW-API-KEY-ID`
- Naver Client Secret: `X-NCP-APIGW-API-KEY`
- TypeSafe AI: `TYPESAFE_API_KEY`
- Gemini: `GEMINI_API_KEY`
- Anthropic: `ANTHROPIC_API_KEY`
- TravelTime Application ID: `TRAVELTIME_APP_ID`
- TravelTime API Key: `TRAVELTIME_API_KEY`
