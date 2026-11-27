# ✈️ AI Travel Agent

An agent that researches a destination on the web and writes a day-by-day itinerary with sources.

```bash
pip install -r requirements.txt
streamlit run app.py
```

## How it works
```
form input ──► agent loop ──► web_search("Lisbon food March") ──► results
                   ▲                                              │
                   └──────────────── tool message ◄───────────────┘
              (repeats 2–4×, then writes the itinerary)
```
- `agent.py` holds all the logic. It has no UI, so it's testable and reusable.
- `app.py` is only the Streamlit form. The `on_tool_call` callback streams each search into the status box so you can watch the agent think.
- Web search uses DuckDuckGo through `ddgs` (free, no key). That is the only part that needs internet.

## Try it yourself
- Add a `get_weather(city, month)` tool.
- Add a "Refine" chat box under the itinerary ("make day 2 more relaxed") that continues the same `messages`.
- Use foundations/03 to output the itinerary as JSON, then render it as cards.
