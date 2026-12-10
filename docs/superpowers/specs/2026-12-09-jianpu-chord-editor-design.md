# Jianpu Chord & Lyric Score Editor Design

**Date:** 2026-12-09
**Status:** Approved (Option 1: Embedded in `SongEditDialog` -> Chord tab)

## 1. Intent & Goals
Refactor the song editor's Chord tab (`ChordEditDialog` inside `SongEditDialog`) to present a jianpu score layout matching the Musician Screen:
- Each measure contains three aligned layers:
  1. **Chord beat slots** at the top: every beat has a rounded slot (solid border when a chord is present, dashed border when empty).
  2. **Jianpu melody notes & rests** in the middle: the visual reference baseline (pitch numbers, `0` rests, octave dots, `#`/`b` accidentals, augmentation dots, duration beams, triplets, ties, playback highlight).
  3. **Lyric band** at the bottom: a soft cream strip with lyrics aligned directly under their corresponding note/rest slots.
- **Chord interactions**:
  - Hovering over chord text shows text cursor and clicking edits inline (Enter/blur commits, empty deletes, Esc cancels).
  - Hovering over the rest of the chord box shows a move (`十字可拖动`) cursor; dragging moves the chord to another empty beat slot. Dropping onto an occupied beat slot is forbidden (no overwrite).
- **Lyric interactions**:
  - Supports multi-selection (click, `Shift+click`, `Cmd/Ctrl+click`, marquee drag) and shifting selected lyrics left/right across sequential note/rest slots (`ArrowLeft`/`ArrowRight`, toolbar buttons, or horizontal drag).
  - Rests (`0`) act as normal note slots.
  - Chinese lyrics enforce 1 character per note/rest slot; English lyrics are unrestricted (grouped per word).
  - Shifting is blocked if any target slot is out of bounds or occupied by an unselected lyric (no overwrite).
- **Synchronization & Fallback**:
  - Saving exports synchronized `ChordTimeline` (`chords.json`), `MelodyDocument` (`melody.json`), and `LyricsDocument` (`lyrics.json`).
  - Songs without `melody` or without `melody.bars` fall back to the existing beat-based `ChordEditDialog` UI.
