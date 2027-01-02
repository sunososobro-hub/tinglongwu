"""#2409: labels that stay on one line. Synthetic unit vectors only."""
import math

from tinglongwu.gui.core import SpeakerColors, speaker_initial, speaker_text
from tinglongwu.speakers import UNKNOWN, SpeakerBook, SpeakerClusterer

LONG, SHORT = 5.0, 1.5


def _at(cos: float, axis: int = 1) -> list[float]:
    """A unit vector whose cosine with [1, 0, 0] is `cos`."""
    v = [cos, 0.0, 0.0]
    v[axis] = math.sqrt(1 - cos * cos)
    return v


def test_short_line_that_matches_nobody_is_a_marked_guess():
    c = SpeakerClusterer(new_seconds=2.0)
    assert c.assign([1, 0, 0], SHORT) == "說話者1"  # the first speaker of a session is still opened
    before = list(c._sums[0])
    assert c.assign(_at(0.3), SHORT) == "說話者1?"
    assert c.assign([0, 1, 0], 0.5) == "說話者1?"  # an unembedded line repeats the previous answer
    assert c.assign([0, 1, 0], SHORT) == UNKNOWN  # too far from everyone to guess
    assert (c.count, c._sums[0]) == (1, before)  # the guess changes no cluster
    assert c.assign([0, 1, 0], LONG) == "說話者2"


def test_guess_follows_its_speaker_through_names_merges_and_colours():
    b, colors = SpeakerBook(), SpeakerColors()
    b.rename("說話者2?", "Alice")  # typed on a guessed line
    assert (b.display("說話者2"), b.display("說話者2?")) == ("Alice", "Alice?")
    b.merge("說話者2", "說話者1", auto=True)
    assert b.resolve("說話者2?") == "說話者1?"
    assert speaker_text(b, "說話者2?", "Speaker {}".format) == "Alice?"
    assert speaker_text(b, "說話者3?", "Speaker {}".format) == "Speaker 3?"
    assert speaker_initial(b, "說話者3?") == "3"
    assert colors.color("說話者3?") == colors.color("說話者3")


def test_idle_one_line_cluster_is_folded_into_the_solid_one():
    c = SpeakerClusterer(fold_threshold=0.45, solid_lines=3, fold_after=2)
    assert c.assign(_at(0.5), LONG) == "說話者1"  # one person, first heard far from their usual voice
    for _ in range(3):
        c.assign([1, 0, 0], LONG)
    assert c.count == 1
    assert c.kept("說話者1") == "說話者2"  # the solid cluster keeps its label
    assert c.merge_edges() == [("說話者1", "說話者2")]


def test_cluster_below_the_fold_threshold_stays():
    c = SpeakerClusterer(fold_threshold=0.45, fold_after=2)
    c.assign(_at(0.3), LONG)
    for _ in range(6):
        c.assign([1, 0, 0], LONG)
    assert c.count == 2


def test_two_solid_clusters_are_not_folded():
    c = SpeakerClusterer(fold_threshold=0.45, fold_after=1)
    for _ in range(3):
        c.assign([1, 0, 0], LONG)
    for _ in range(3):
        c.assign(_at(0.5), LONG)
    for _ in range(3):
        c.assign([1, 0, 0], LONG)
    assert c.count == 2


def test_automatic_merge_never_drops_one_of_two_names():
    b = SpeakerBook()
    b.rename("說話者2", "Alice")
    b.rename("說話者1", "Bob")
    b.merge("說話者2", "說話者1", auto=True)
    assert (b.display("說話者2"), b.display("說話者1")) == ("Alice", "Bob")
    b.merge("說話者2", "說話者1")  # the user's own merge still joins them
    assert b.display("說話者2") == "Bob"
