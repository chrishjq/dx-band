# Jianpu Chord & Lyric Score Editor Implementation Plan

**Spec:** [2026-12-09-jianpu-chord-editor-design.md](../specs/2026-12-09-jianpu-chord-editor-design.md)

## Tasks
1. **Pure Python Domain Model** (`src/dxband/lyrics/jianpu_score_editor.py`, `tests/unit/test_jianpu_score_editor.py`)
   - `EditorNoteSlot`, `EditorBeat`, `EditorBar`, `EditorLyricUnit`, `JianpuScoreEditorState`, `build_jianpu_editor_state`.
   - Mutations: `set_beat_chord`, `move_chord`, `shift_lyrics`, `undo`, `redo`.
   - Export: `to_payload(mode)` and `export_documents() -> (ChordTimeline, MelodyDocument, LyricsDocument)`.
2. **Interactive Jianpu Editor HTML/JS** (`src/dxband/resources/jianpu_editor/index.html`) + resource registration (`src/dxband/resource_paths.py`, `scripts/check_open_source_resources.py`, `docs/resource_license_inventory.md`).
3. **Qt Integration** (`src/dxband/ui/widgets/jianpu_score_editor_widget.py`, `src/dxband/ui/dialogs/chord_edit_dialog.py`, `src/dxband/ui/dialogs/song_edit_dialog.py`) + UI tests (`tests/ui/test_chord_edit_dialog.py`, `tests/ui/test_song_edit_dialog.py`).
4. **Verification**: `check_open_source_resources.py`, `pytest`, `ruff`, `mypy`.
