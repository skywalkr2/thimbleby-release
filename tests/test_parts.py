"""Every test file is in exactly one part of a split run, whichever number of parts it is split in."""

from pathlib import Path

import pytest

from tests.parts import in_part

FILES = sorted(Path(__file__).parent.glob("test_*.py"))


@pytest.mark.parametrize("of", [1, 2, 4])
def test_a_split_run_leaves_no_test_file_out_and_runs_none_twice(of):
    parts = [[f for f in FILES if in_part(f, f"{which}/{of}")] for which in range(1, of + 1)]
    assert sorted(f for part in parts for f in part) == FILES
    assert min(len(part) for part in parts) > len(FILES) / of * 0.7


def test_a_part_that_does_not_exist_is_refused_never_an_empty_run_that_passes():
    with pytest.raises(ValueError):
        in_part(FILES[0], "5/4")
