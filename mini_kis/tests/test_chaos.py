import pytest

from mini_kis.chaos import Chaos


def run_actions(chaos: Chaos, n: int = 50) -> list:
    return [(chaos.delay_s(), chaos.maybe_popup(), chaos.save_fails()) for _ in range(n)]


def test_same_seed_gives_same_events():
    assert run_actions(Chaos("high", seed=42)) == run_actions(Chaos("high", seed=42))


def test_different_seed_gives_different_events():
    assert run_actions(Chaos("high", seed=1)) != run_actions(Chaos("high", seed=2))


def test_off_means_no_chaos():
    for delay, popup, fails in run_actions(Chaos("off", seed=7)):
        assert delay == 0 and popup is None and not fails


def test_high_produces_popups_and_failures():
    events = run_actions(Chaos("high", seed=42), n=200)
    assert any(popup for _, popup, _ in events)
    assert any(fails for _, _, fails in events)


def test_unknown_level_is_rejected():
    with pytest.raises(ValueError):
        Chaos("extreme")
