"""Functional check of fixed apps on hand-made answers."""

from scalesight.verify.functional import differences, fits, shape

ORIGINAL = shape(b'[{"id": 1, "name": "a", "bio": null, "tags": [{"t": "x"}]}]')


def test_dropped_fields_pass_but_added_renamed_or_retyped_ones_do_not():
    assert fits(shape(b'[{"id": 2, "tags": [{"t": "y"}]}]'), ORIGINAL)
    assert fits(shape(b'[{"id": 2, "bio": "now text"}]'), ORIGINAL)
    assert not fits(shape(b'[{"id": "2"}]'), ORIGINAL)
    assert not fits(shape(b'[{"identifier": 2}]'), ORIGINAL)
    assert not fits(shape(b'{"items": [{"id": 2}]}'), ORIGINAL)


def test_a_list_that_had_items_must_still_have_them_and_text_answers_must_stay_text():
    assert not fits(shape(b"[]"), ORIGINAL)
    assert fits(shape(b"ok"), shape(b"fine")) and shape(b"ok") == "text"


def test_differences_name_the_endpoint_and_the_reason():
    original = {"GET /a": [200, ORIGINAL], "GET /b": [200, "text"], "GET /c": [404, "text"]}
    fixed = {"GET /a": [500, "text"], "GET /c": [404, "text"]}
    assert differences(fixed, original) == ["GET /a: status 500, was 200", "GET /b: no longer answered"]
