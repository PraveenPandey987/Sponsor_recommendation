import pytest

from scripts.pilot_restore import check_snapshot, seed, snapshot


@pytest.mark.django_db
def test_rehearsal_snapshot_captures_corrected_review_and_closed_outcome(tmp_path):
    seed(tmp_path)
    before = snapshot()
    check_snapshot(before, before)
    assert len(before["slots"]) == 3
    assert before["report"]["true_requests"] == 3
    assert before["report"]["overall"]["pass_rate"]["numerator"] == 1
    assert before["corrections"]
    changed = {**before, "slots": before["slots"][1:]}
    with pytest.raises(ValueError, match="slots"):
        check_snapshot(before, changed)
