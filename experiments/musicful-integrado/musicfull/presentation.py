"""Display-only session timing; no persistence or GUI scheduling."""

from time import monotonic


def format_duration(seconds):
    """Format elapsed/estimated seconds as MM:SS, or HH:MM:SS after an hour."""
    if seconds is None:
        return '—'
    total = max(0, int(seconds))
    hours, remainder = divmod(total, 3600)
    minutes, seconds = divmod(remainder, 60)
    if hours:
        return f'{hours:02d}:{minutes:02d}:{seconds:02d}'
    return f'{minutes:02d}:{seconds:02d}'


class SessionTiming:
    """Estimate a run using only downloads observed after its initial sample.

    The first sample may include files restored from an interrupted task. Those
    files establish the baseline and never contribute to the current rate.
    """

    def __init__(self, clock=monotonic):
        self._clock = clock
        self.reset()

    def reset(self):
        self.running = False
        self._started_at = None
        self._frozen_elapsed = 0.0
        self._baseline = None
        self.downloaded = 0
        self.target = 0

    def start(self):
        self.reset()
        self._started_at = self._clock()
        self.running = True

    def observe(self, downloaded, target):
        if (isinstance(downloaded, bool) or not isinstance(downloaded, int) or downloaded < 0
                or isinstance(target, bool) or not isinstance(target, int) or target < 0):
            raise ValueError('Download count and target must be nonnegative integers.')
        if self._baseline is None:
            self._baseline = downloaded
        self.downloaded, self.target = downloaded, target

    def stop(self):
        if self.running:
            self._frozen_elapsed = self.elapsed
            self.running = False

    @property
    def elapsed(self):
        if not self.running:
            return self._frozen_elapsed
        return max(0.0, self._clock() - self._started_at)

    @property
    def eta(self):
        if not self.running or self._baseline is None:
            return None
        new_downloads = self.downloaded - self._baseline
        elapsed = self.elapsed
        if new_downloads < 2 or elapsed <= 0:
            return None
        remaining = max(0, self.target - self.downloaded)
        return remaining * elapsed / new_downloads

    @property
    def elapsed_text(self):
        return format_duration(self.elapsed)

    @property
    def eta_text(self):
        return format_duration(self.eta)
