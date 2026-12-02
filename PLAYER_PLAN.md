# PLAYER FEATURE — IMPLEMENTATION PLAN

A real, in-app audio player for named files (entries). Replaces the current
stub `[ PLAY ]` button entirely; uses the existing waveform as both
visualisation and scrubber; greys itself out the moment the source wav can
no longer be found on disk.

Confirmed direction with user:

- **Backend:** QtMultimedia (`QMediaPlayer` + `QAudioOutput`) — ships with PySide6, no new deps.
- **Layout:** The existing `WaveformWidget` becomes the scrubber; a compact transport row sits beneath it. The old `[ PLAY ]` action‑bar button is deleted.
- **Missing check:** Stat the source path on entry selection AND on play press. No background polling.

---

## 1. Scope

In scope:

1. New service: `services/audio_player.py` — Qt wrapper around `QMediaPlayer`/`QAudioOutput`.
2. New widget: `ui/widgets/audio_player_widget.py` — composes the existing waveform with a play/pause button and a `mm:ss / mm:ss` time readout.
3. Edits to `ui/widgets/waveform_widget.py` — click-to-seek signal + clickable toggle.
4. Edits to `ui/widgets/action_bar.py` — remove the PLAY button (and its signal wiring).
5. Edits to `ui/widgets/main_pane.py` — replace the bare `WaveformWidget` instance with the new `AudioPlayerWidget`; route entry status into its enabled state.
6. Edits to `ui/main_window.py` — on every entry selection, re-stat the source and downgrade status to `missing` when it has vanished since reconciliation. Drop the dead `_on_play` stub.
7. QSS additions for the transport row, the play/pause button, and the disabled state.
8. Tests for the audio player service and a smoke test for scrub-seek.

Out of scope:

- Volume slider, keyboard shortcuts, looping, playback rate. (Spec didn't ask for them. Spacebar play/pause is on the existing roadmap in `PLAN.md §6` and can be added later.)
- Word-level karaoke highlighting in the transcript view. (Future work.)
- Real-time peaks regeneration. (Already cached.)

---

## 2. Architecture overview

```
                  ┌──────────────────────────────────┐
                  │      AudioPlayerWidget           │
                  │ ┌──────────────────────────────┐ │
                  │ │       WaveformWidget         │◀┼─── click ──▶ seek
                  │ │ (existing; +clicked_fraction)│ │
                  │ └──────────────────────────────┘ │
                  │ ┌──────────────────────────────┐ │
                  │ │ [ ▶ PLAY ]      00:00/12:43  │ │
                  │ └──────────────────────────────┘ │
                  └─────────────┬────────────────────┘
                                │ owns
                                ▼
                  ┌──────────────────────────────────┐
                  │       AudioPlayer (QObject)      │
                  │  QMediaPlayer + QAudioOutput     │
                  │  state_changed / position /      │
                  │  duration / error                │
                  └──────────────────────────────────┘
```

`MainPane` no longer holds a bare `WaveformWidget` — it holds an
`AudioPlayerWidget` whose `.waveform` attribute is the same widget
instance, so existing peak-loading code keeps working.

---

## 3. New file: `tp_transcriber/services/audio_player.py`

Thin, headless wrapper. No Qt widget code lives here — only signals, slots,
and lifecycle. This keeps it unit-testable without instantiating UI.

```python
class AudioPlayer(QObject):
    state_changed     = Signal(str)   # "stopped" | "playing" | "paused"
    position_changed  = Signal(int)   # ms
    duration_changed  = Signal(int)   # ms
    error_occurred    = Signal(str)

    def __init__(self, parent=None): ...
    def set_source(self, path: Path | None) -> None: ...
    def play(self) -> None: ...        # if state == stopped, seek(0) first
    def pause(self) -> None: ...
    def stop(self) -> None: ...
    def toggle(self) -> None: ...
    def seek(self, ms: int) -> None: ...

    @property
    def state(self) -> str: ...
    @property
    def position_ms(self) -> int: ...
    @property
    def duration_ms(self) -> int: ...
```

Implementation notes:

- Internally owns `QMediaPlayer` + `QAudioOutput`. The audio-output object
  MUST be retained on `self` — if it falls out of scope, audio is silently
  muted on some Qt builds.
- Maps `QMediaPlayer.PlaybackState` → string ("stopped"/"playing"/"paused")
  so the rest of the app never imports Qt enums.
- Hooks `mediaStatusChanged`: when status is `EndOfMedia`, calls
  `self._player.stop()`, emits `state_changed("stopped")`, and emits
  `position_changed(0)`. Subsequent `play()` therefore restarts from the
  start (requirement: "When done playing, it should stop. Pressing play
  again should restart it.").
- `play()` checks: if current state is "stopped" *and* position is at end-
  of-media, seek to 0 before resuming. Belt-and-braces.
- `error_occurred` is wired from `QMediaPlayer.errorOccurred`.

---

## 4. New file: `tp_transcriber/ui/widgets/audio_player_widget.py`

Composes the **existing** `WaveformWidget` with a transport row.

```python
class AudioPlayerWidget(QWidget):
    # Public surface — what MainPane talks to:
    @property
    def waveform(self) -> WaveformWidget: ...   # so existing peak loaders keep working

    def set_source(self, path: Path | None) -> None: ...
    def set_duration_hint(self, seconds: float | None) -> None: ...   # initial readout before media loads
    def set_enabled_playback(self, enabled: bool) -> None: ...        # greys the whole strip
    def clear(self) -> None: ...

    # Signals
    source_missing = Signal()   # emitted when play pressed but file disappeared
```

Layout:

```
┌────────────────────────────────────────────────┐
│           WaveformWidget (80px tall)           │  ← click anywhere to seek
├────────────────────────────────────────────────┤
│ [ ▶ PLAY ]                       00:00 / 12:43 │  ← 32px transport row
└────────────────────────────────────────────────┘
```

The play-button label flips between `▶ PLAY` and `❚❚ PAUSE`. The time
readout is JetBrains Mono 12px, `mm:ss / mm:ss`.

Internal wiring (all inside the widget — `MainWindow` does NOT see any of
this):

```
WaveformWidget.clicked_fraction(f)  ─▶ AudioPlayer.seek(f * duration_ms)
PlayPauseButton.clicked             ─▶ _on_toggle()
    _on_toggle():
        if source missing on disk:
            self.set_enabled_playback(False)
            self.source_missing.emit()
            return
        self._player.toggle()

AudioPlayer.position_changed(ms)    ─▶ waveform.set_progress(ms / duration)
                                    ─▶ time label "mm:ss / mm:ss"
AudioPlayer.duration_changed(ms)    ─▶ update total in time label
AudioPlayer.state_changed("...")    ─▶ flip button label / glyph
                                       on "stopped": waveform.set_progress(0)
AudioPlayer.error_occurred(msg)     ─▶ set_enabled_playback(False)
                                       (MainPane re-emits to status bar)
```

`set_enabled_playback(False)`:

- Disables the play/pause button (greys out via existing `QPushButton:disabled` QSS).
- Calls `waveform.set_clickable(False)` so scrubbing is dead.
- Sets the time label to `--:-- / --:--` and applies a `[disabled="true"]` property so QSS dims it.
- Stops any in-flight playback.

---

## 5. Edits: `tp_transcriber/ui/widgets/waveform_widget.py`

Two small additions:

```python
clicked_fraction = Signal(float)     # 0.0–1.0

def set_clickable(self, on: bool) -> None:
    self._clickable = on
    self.setCursor(Qt.CursorShape.PointingHandCursor if on else Qt.CursorShape.ArrowCursor)
    self.setProperty("clickable", "true" if on else "false")
    self.style().unpolish(self); self.style().polish(self)

def mousePressEvent(self, event):
    if not self._clickable or self.width() == 0:
        return
    f = max(0.0, min(1.0, event.position().x() / self.width()))
    self.clicked_fraction.emit(f)
```

Default `_clickable = False` — backwards compatible with everywhere the
widget is used today.

---

## 6. Edits: `tp_transcriber/ui/widgets/action_bar.py`

Remove the `[ PLAY ]` button entirely.

- Drop `self._btn_play` and its row entry.
- Update `_VISIBILITY` table from 3-tuples to 2-tuples `(transcribe, rename)`.
- Drop `play_clicked` signal from `ActionBar` (the `AudioPlayerWidget` owns playback now; no other widget should emit `play_clicked` from this surface).
- Update docstring.

`MainPane.play_clicked` signal stays on `MainPane` only if useful for the status bar; otherwise it's also removed. Plan: remove it. `MainPane` exposes `audio_player.source_missing` directly via a new signal `playback_source_missing`, which `MainWindow` can wire to the status bar.

---

## 7. Edits: `tp_transcriber/ui/widgets/main_pane.py`

- Replace `self._waveform = WaveformWidget(self)` with `self._player = AudioPlayerWidget(self)`.
- Anywhere the old code did `self._waveform.<method>()`, route through the player:
  - `self._waveform.clear()` → `self._player.clear()`
  - `self._waveform.set_progress(0.0)` → no longer needed; player owns this.
  - The background `_WaveformLoader.peaks_ready` slot now calls `self._player.waveform.set_peaks(peaks)`.
- `show_entry()`:
  - Compute `candidate = Path(entry.source_dir) / entry.source_filename`.
  - If `entry.status == "missing"` OR `not candidate.exists()`: call `self._player.set_enabled_playback(False)`, `self._player.set_source(None)`, `self._player.set_duration_hint(entry.duration_sec)`. Still load the waveform peaks if available (cached); skip the loader if the source is gone.
  - Else: `self._player.set_enabled_playback(True)`, `self._player.set_source(candidate)`, `self._player.set_duration_hint(entry.duration_sec)`. Kick off the peak loader as before.
- `show_file()` / `show_empty()`: `self._player.clear()` + `set_enabled_playback(False)`. The player widget is on the entry page only; it's safe to leave hidden.
- Forward `self._player.source_missing` → `MainPane.playback_source_missing` (new signal).
- Remove the `play_clicked` signal and its forwarding from this file.

The `waveform` property on `MainPane` is retained for back-compat but
returns `self._player.waveform`.

---

## 8. Edits: `tp_transcriber/ui/main_window.py`

1. **On-select existence check** — helper:

   ```python
   def _refresh_entry_status_against_disk(self, entry):
       if entry is None or entry.id is None:
           return entry
       candidate = Path(entry.source_dir) / entry.source_filename
       new_status = "linked" if candidate.exists() else "missing"
       if new_status != entry.status:
           entry = dataclasses.replace(entry, status=new_status)
           self._store.update_status(entry.id, new_status)
           # Update the sidebar glyph immediately
           self._sidebar.set_entries(self._store.list_all())
       return entry
   ```

   Called from both `_on_entry_selected` and `_on_file_selected` (when the latter routes to an existing entry).

2. **Wire `playback_source_missing`** to the status bar:

   ```python
   self._main_pane.playback_source_missing.connect(
       lambda: self._set_status("Source missing — cannot play.", error=True)
   )
   ```

3. **Delete `_on_play`** and its `_main_pane.play_clicked` connection (the signal is gone).

4. Do NOT change reconciliation, scanning, or transcription flows. The on-select stat is purely additive.

---

## 9. QSS additions (`ui/theme/style.qss`)

```qss
/* ---- AudioPlayerWidget ---- */
QWidget#AudioPlayer {
    background-color: transparent;
}

QWidget#PlayerTransport {
    background-color: transparent;
}

/* Play / pause button — slightly wider than a regular action button so
   the glyph + label sit comfortably. Square-ish, sharp, 1px hairline. */
QPushButton#PlayPauseButton {
    min-width: 110px;
    padding: 6px 14px;
    letter-spacing: 2px;
}

QPushButton#PlayPauseButton:disabled {
    color: #5A5A6E;
    border: 1px solid #2A2A3A;
}

/* Time readout: mm:ss / mm:ss in JetBrains Mono */
QLabel#PlayerTime {
    color: #8B8B9E;
    font-family: "JetBrains Mono", "Cascadia Mono", monospace;
    font-size: 12px;
    letter-spacing: 1px;
    background-color: transparent;
    border: none;
    padding: 0 6px;
}

QLabel#PlayerTime[disabled="true"] {
    color: #5A5A6E;
}

/* The waveform itself stays cyan as before; disabled state just keeps the
   border dim so it reads as "not interactive". The bars themselves are
   already dimmed when there's no progress. */
WaveformWidget[clickable="false"] {
    border: 1px solid #2A2A3A;
}
```

---

## 10. Tests (`tests/test_audio_player.py`)

- `test_state_machine_play_pause_stop` — set source to a tiny fixture WAV (3-frame sine generated at test setup), `play()`, assert `state_changed("playing")` fired, `pause()`, assert "paused", `stop()`, assert "stopped".
- `test_replay_after_end_of_media` — drive `EndOfMedia` directly via the QMediaPlayer's `mediaStatusChanged` signal; assert player ends up at position 0 and state "stopped"; `play()` again and assert position resumes growing from 0.
- `test_seek_clamps_to_duration` — call `seek(duration_ms + 5000)`; expect position ≤ duration.
- Mark all tests `@pytest.mark.skipif(no audio device)` so CI without an audio sink doesn't fail.

`tests/test_audio_player_widget.py` (smoke):

- Construct widget, set a dummy duration, send a `clicked_fraction(0.5)` from the waveform, assert the player got a `seek` call near 50 % of duration. Use a mock `AudioPlayer`.

---

## 11. Risk / open questions

- **QMediaPlayer + .wav reliability** — PLAN.md flagged this. If it bites in practice, we have a clean fallback: swap the internals of `services/audio_player.py` for `sounddevice` + a `QTimer` position clock — the rest of the app sees the same signals. The widget-level contract is unchanged.
- **Position polling cadence** — `QMediaPlayer.positionChanged` fires roughly every 1000 ms by default. For a smooth scrubber we can set `setNotifyInterval(50)` (or its Qt6 equivalent: `audioOutput.setBufferSize` doesn't apply; use a 50 ms QTimer that polls `position()` while playing). Decision: spin a `QTimer(50ms)` only while state is "playing", stop it on pause/stop.
- **Wayland / native audio** — same audio backend that already works for the rest of Qt apps on this user's system. Nothing exotic.
- **Concurrency with the transcriber** — playback while transcribing is fine: openai-whisper reads the file from disk; QMediaPlayer reads it from disk; no conflict.

---

## 12. Verification

After implementation:

1. `python -m py_compile` every changed file → no syntax errors.
2. Run the existing test suite (`pytest tests/`) → unchanged tests still pass; new tests pass on a machine with an audio device.
3. Manually open the app:
   - Add a wav, transcribe it, click the entry → player appears, time `00:00 / mm:ss`, PLAY enabled, waveform reactive.
   - Click PLAY → audio plays, button shows PAUSE, progress line crawls right, time updates.
   - Click somewhere on the waveform → playback jumps there.
   - Let it run to the end → button returns to PLAY, progress resets, second click on PLAY replays from start.
   - Move the source wav out of the directory in Finder/Explorer, click the entry again → player is greyed, status bar can show "Source missing — cannot play" if user clicked PLAY before the on-select check ran.
4. Visual: confirm sharp 90° corners, 1px hairlines, ACCENT on hover only, disabled = `TEXT_MUTE`.

---

## 13. Phasing

This will land as one cohesive set of edits in a single pass:

1. `services/audio_player.py`
2. `widgets/waveform_widget.py` — click-to-seek + clickable flag
3. `widgets/audio_player_widget.py`
4. `widgets/action_bar.py` — drop PLAY
5. `widgets/main_pane.py` — host the player widget; new `playback_source_missing` signal
6. `ui/main_window.py` — on-select stat helper; drop dead `_on_play`
7. `ui/theme/style.qss` — add new rules
8. tests under `tests/`
9. Eyeball harness at the bottom of `main_pane.py` updated to exercise an enabled and a disabled player

End state: every requirement from the brief satisfied, no dead PLAY button, missing-source greys correctly, and the player visual is anchored to the wav drawing per the user's preferred layout.
