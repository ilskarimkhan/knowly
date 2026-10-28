"""Third synthetic witness. Never use this experiment to authorize real restore."""

import os

from tools.deletion_checkpoint_lab import Checkpoint


def _separate(journal, checkpoint, witness):
    paths = [journal.path, checkpoint.path, witness.path]
    if any(os.path.samefile(paths[i], paths[j]) for i in range(3) for j in range(i)):
        raise ValueError("Journal, checkpoint and witness must be different files")
    if checkpoint.journal_id != witness.anchor.journal_id:
        raise ValueError("Checkpoint and witness refer to different journals")


class Witness:
    def __init__(self, path, key, journal_id):
        self.anchor = Checkpoint(path, key, journal_id)

    @property
    def path(self):
        return self.anchor.path

    def initialize(self):
        self.anchor.initialize()

    def verify(self, journal, checkpoint):
        _separate(journal, checkpoint, self)
        witness = self.anchor.read()
        if checkpoint.read() != witness:
            raise ValueError("Checkpoint differs from witness")
        return journal.verify(witness)

    def accept(self, journal, checkpoint, previous, candidate):
        _separate(journal, checkpoint, self)
        if checkpoint.read() != candidate:
            raise ValueError("Checkpoint differs from proposed head")
        # Verify the full journal before recording this candidate. This still
        # cannot establish that a real-world deletion was ever recorded.
        journal.verify(candidate)
        return self.anchor.advance(previous, candidate)
