from mini_kis.store import LetterStore


def test_letters_persist_across_restarts(tmp_path):
    path = tmp_path / "letters.json"
    LetterStore(path).add("P-1042", "Sehr geehrte Kollegin,\nText", external_ref="JOB-1")

    reopened = LetterStore(path)  # simulates an app restart
    letters = reopened.for_patient("P-1042")
    assert len(letters) == 1
    assert letters[0].external_ref == "JOB-1"
    assert letters[0].first_line() == "Sehr geehrte Kollegin,"


def test_letters_are_per_patient_and_newest_first(tmp_path):
    store = LetterStore(tmp_path / "letters.json")
    store.add("P-1042", "first")
    store.add("P-1043", "other patient")
    store.add("P-1042", "second")
    assert [l.text for l in store.for_patient("P-1042")] == ["second", "first"]


def test_empty_reference_is_stored_as_none(tmp_path):
    store = LetterStore(tmp_path / "letters.json")
    assert store.add("P-1042", "text", external_ref="").external_ref is None
