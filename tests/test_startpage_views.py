"""The starting window's three views are drawn by the server side with no script: what a person sees while the app
updates itself, and the failed-update screen with its reason and its three choices (design 11.7)."""

import pytest

from engine import brandmark, startpage
from engine.sides import words_sheet

WORDS = {k: str(v) for k, v in words_sheet().items() if k.startswith("desktop.")}


def test_the_update_view_lists_the_five_steps_in_order_with_the_running_version():
    html = startpage.page(WORDS, "0.1.0", view="update")
    assert 'data-view="update"' in html and "Updating Thimbleby" in html and "Version 0.1.0" in html
    order = [html.index(WORDS[f"desktop.update.step.{n}"]) for n in ("copy", "download", "check", "install", "open")]
    assert order == sorted(order)


def test_the_failed_view_names_the_version_still_running_the_reason_and_three_choices():
    html = startpage.page(WORDS, "0.1.0", view="failed", reason="The download stopped <b>early</b>.")
    assert 'data-view="failed"' in html and "Still on 0.1.0" in html
    assert "The update didn&#x27;t finish, so nothing changed." in html or "didn't finish" in html
    assert "The download stopped &lt;b&gt;early&lt;/b&gt;." in html  # never raw markup
    for button in ("failed-copy", "failed-open", "failed-again"):
        assert f'id="{button}"' in html


def test_the_view_for_work_that_is_not_back_yet_shows_try_again_and_quit_and_hides_the_way_on_to_the_app():
    """H5-28, H2: the screen while the copy of the work can't be put back after a rolled-back update."""
    html = startpage.page(WORDS, "0.1.0", view="unrestored", reason=WORDS["desktop.update.unrestored.text"])
    assert 'data-view="unrestored"' in html and "Still on 0.1.0" in html
    assert html.count(">Quit</button>") == 1 and 'id="failed-quit"' in html and 'api().choose("quit")' in html
    assert 'body[data-view="unrestored"] #failed-open { display:none; }' in html
    assert 'body[data-view="unrestored"] #failed-quit { display:inline-block; }' in html
    assert "#failed-quit { display:none; }" in html  # and Quit is not on the failed-update screen
    for button in ("failed-copy", "failed-again"):
        assert f'id="{button}"' in html


def test_an_unknown_view_is_refused():
    with pytest.raises(ValueError):
        startpage.page(WORDS, view="other")


def test_the_dot_sits_in_the_top_right_corner_and_leaves_the_rest_of_the_mark_alone():
    plain = brandmark.render(brandmark.mark_svg(), 64, template=False)
    dotted = brandmark.with_dot(plain, template=False)
    assert dotted.size == plain.size and dotted.getpixel((56, 8)) != plain.getpixel((56, 8))
    assert dotted.getpixel((8, 56)) == plain.getpixel((8, 56))
    flat = brandmark.render(brandmark.mark_svg(), 44, template=True)
    marked = brandmark.with_dot(flat, template=True)
    assert marked.getpixel((38, 6))[3] > 200  # a solid dot in the template


def test_the_couldnt_start_page_says_where_to_send_the_details_when_the_build_has_an_address():
    address = "help@example.com"
    html = startpage.page(WORDS, "0.1.0", facts={"feedback_to": address})
    said = WORDS["desktop.details_to"].format(address=address)
    # The page that says it couldn't start and the one that says it couldn't update both offer to copy the details.
    for section in ("problem", "failed"):
        inside = html.split(f'<section id="{section}"')[1].split("</section>")[0]
        assert said in inside


def test_a_build_with_no_address_to_write_to_names_none():
    # The address the app posts reports to is not one a person can write to, so it is never offered as one.
    for facts in ({}, {"feedback_to": None}, {"feedback_to": " "}, {"report_to": "reports.example.com/api"}):
        html = startpage.page(WORDS, "0.1.0", facts=facts)
        assert 'class="msg to"' not in html and "{{" not in html and "example.com" not in html


def test_a_build_with_no_address_to_write_to_names_the_makers_site_its_reports_go_to():
    """S-1993: with no address, the person is sent to the form on the makers' site, never to the app's own posting
    address, which a person can't open."""
    facts = {"feedback_to": None, "report_to": "https" + "://makers.example.com/api/report"}
    html = startpage.page(WORDS, "0.1.0", facts=facts)
    said = WORDS["desktop.details_to_site"].format(site="https" + "://makers.example.com")
    for section in ("problem", "failed"):
        inside = html.split(f'<section id="{section}"')[1].split("</section>")[0]
        assert said in inside
    assert "api/report" not in html
    # An address to write to comes first, and an address on this computer is no site.
    both = startpage.page(WORDS, "0.1.0", facts={**facts, "feedback_to": "help@example.com"})
    assert "help@example.com" in both and "makers.example.com" not in both
    local = startpage.page(WORDS, "0.1.0", facts={"report_to": "http" + "://127.0.0.1:9/api/report"})
    assert 'class="msg to"' not in local
    # The build as shipped names one or the other.
    assert 'class="msg to"' in startpage.page(WORDS, "0.1.0")
