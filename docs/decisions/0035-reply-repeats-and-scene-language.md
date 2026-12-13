# 0035. Repeated reply sentences and banter language

Date: 2026-12-13
Status: Accepted (amends the "Repetition" point of ADR 0026)

## Context

A Spanish Fallout: New Vegas session (2026-12-13) showed two faults in what the LLM wrote:

- Megumin answered a fight event by copying Ruslana's previous remark word for word. ADR 0026
  rejects near-duplicate banter scenes, but remarks and replies stream sentence by sentence,
  so they got no rejection at all.
- A banter scene gave Ruslana a whole line in Russian. The scene prompt named the language only
  by its code ("session language es"), and her persona mixes in Russian expressions.

## Decision

1. **Repeated sentences are dropped, not spoken.** Each streamed reply sentence with at least
   `repeat_min_words` (4) content words is checked against the lines and sentences of the last
   45 minutes (the same Jaccard ≥ 0.6 test as scenes). A repeat is not yielded, is cut from the
   history record, and is logged as a `repeat_dropped` transcript event. A reply whose every
   sentence repeats says nothing. Streaming and first-audio latency are unchanged.
2. **The banter prompt names the language** ("Spanish", from the language catalog) and says a
   foreign catchphrase may be a word or short phrase, never a whole line.
3. **Script check for scenes.** The language catalog lists the Unicode scripts each language is
   written in (`scripts`, data in `languages.yaml`, user-overridable). A scene with a line whose
   letters are mostly in other scripts is dropped. Languages without `scripts` skip the check.

## Consequences

- Silence still beats repetition (ADR 0026); a dropped first sentence means the rest of the
  reply starts mid-thought, which is rare and short.
- Short stock phrases ("Another clean win.") may recur on purpose.
- Replies are not script-checked: they stream, and the persona prompt already says
  "Always reply in <language>".
- Script detection uses the first word of each letter's Unicode name, so `cjk`, `hiragana`,
  `latin`, `cyrillic` and so on are the names to use in `scripts`.

## Who agreed

- Commander: asked for both fixes after the session review.
