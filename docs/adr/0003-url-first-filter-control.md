# URL-first filter control with DOM fallback on fin.land.naver.com

When the chat assistant updates `SearchCriteria`, the extension applies filters to `fin.land.naver.com/map` by updating URL query parameters (`tradeTypes`, `realEstateTypes`, price/area params, etc.) and SPA state first, falling back to simulated DOM clicks/inputs only for filters not representable in the URL. Before each LLM turn, the extension reads the current URL filter parameters back into `SearchCriteria` so manual edits the user makes in Naver Land's filter bar are preserved.

## Considered Options

- **Drive every filter via simulated DOM clicks**: Brittle against popover layout changes, focus traps, and animation timing, and slower than updating URL state directly.
- **Keep chat state authoritative and ignore manual page edits**: Frustrating UX when the user tweaks a filter directly in Naver Land and the next chat message silently reverts it.
