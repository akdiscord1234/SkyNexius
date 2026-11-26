"""Speech output for the advisories, with a mute toggle.

Uses Qt's text-to-speech (the platform engine: SAPI on Windows, say on macOS,
speech-dispatcher on Linux) so the portal needs no extra dependency. The engine
is created lazily, on the first thing that is actually spoken, so a headless
test or a machine without a speech engine never pays for it.

The advisory audio is part of the demonstration: the pilot hears "you are
predicted number two behind N456" while the same text appears in the portal.
Muting stops the audio without stopping the advisories themselves.
"""
from __future__ import annotations

from PyQt6.QtCore import QObject, pyqtSignal

try:                                    # pragma: no cover - platform dependent
    from PyQt6.QtTextToSpeech import QTextToSpeech
except ImportError:                     # pragma: no cover
    QTextToSpeech = None


class Speaker(QObject):
    """Speaks advisory text, with a mute toggle and a status line."""

    #: Emitted whenever a phrase is actually sent to the engine.
    spoken = pyqtSignal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.muted = False
        self._engine = None
        self._error = ''
        self._tried = False
        self._last = ''

    # ------------------------------------------------------------------
    # Engine
    # ------------------------------------------------------------------
    def _ensure_engine(self):
        """Create the platform engine on first use; remember why it failed."""
        if self._tried:
            return self._engine
        self._tried = True
        if QTextToSpeech is None:
            self._error = 'QtTextToSpeech is not installed'
            return None
        try:
            if not QTextToSpeech.availableEngines():
                self._error = 'no speech engine available'
                return None
            self._engine = QTextToSpeech(self)
            # A CTAF pace is slower than the default; this is close to it.
            self._engine.setRate(-0.1)
        except Exception as error:      # a broken engine must not break the UI
            self._error = str(error)
            self._engine = None
        return self._engine

    @property
    def available(self) -> bool:
        """True when a speech engine could be created."""
        return self._ensure_engine() is not None

    @property
    def status(self) -> str:
        """One line for the status bar; never creates the engine."""
        if self._tried and self._engine is None:
            return f'speech unavailable ({self._error or "no engine"})'
        return 'speech muted' if self.muted else 'speech on'

    # ------------------------------------------------------------------
    # Output
    # ------------------------------------------------------------------
    def set_muted(self, muted: bool) -> None:
        """Mute or unmute; muting also stops whatever is being spoken."""
        self.muted = bool(muted)
        if self.muted and self._engine is not None:
            self._engine.stop()

    def say(self, text: str, dedupe: bool = True) -> bool:
        """Speak ``text``; return True when it was actually sent to the engine.

        ``dedupe`` suppresses an immediate repeat of the same phrase, which is
        what the advisory stream would otherwise produce every refresh.
        """
        text = (text or '').strip()
        if not text or self.muted:
            return False
        engine = self._ensure_engine()
        if engine is None:
            return False
        if dedupe and text == self._last:
            return False
        self._last = text
        engine.say(text)
        self.spoken.emit(text)
        return True

    def stop(self) -> None:
        """Stop the current phrase."""
        if self._engine is not None:
            self._engine.stop()
