#!/usr/bin/env python3
"""Checks the headline filter, duplicate handling and digest layout. No network.
Run: python3 test_digest.py"""
import importlib.util
import os
from datetime import datetime, timezone
from email.utils import format_datetime

spec = importlib.util.spec_from_file_location(
    "watch", os.path.join(os.path.dirname(os.path.abspath(__file__)), "td-global-policy-watch.py"))
W = importlib.util.module_from_spec(spec)
spec.loader.exec_module(W)
NOW = format_datetime(datetime.now(timezone.utc))


def kept(t):
    return W.is_relevant(t)


def item(title, link):
    return {"title": title, "link": link, "pub_date": NOW, "source": "Outlet",
            "topic": "Adoption records", "jurisdiction": "AU"}


def test_keeps_relevant_headlines():
    for t in ("Korean adoptee goes on hunger strike to protest delayed UN visit to Korea",
              "NT child protection reforms shut out national commissioner",
              "NT reforms could permanently separate children from their families, weaken court oversight",
              "Doctor and two social workers get seven years in jail for selling a baby",
              "Survivors of England\u2019s forced adoption scandal launch charity"):
        assert kept(t), t


def test_drops_off_topic_headlines():
    for t in ("Georgia\u2019s Stray-Animal Reform Needs a Record that Follows Each Dog",
              "Egypt\u2019s Tax Reform: Turning Digital Records Into Revenue Gains",
              "Justin Fulcher on Defense Tech Adoption and Acquisition Reform",
              "Ukraine makes record EU progress but anti-corruption reforms still lag",
              "Playful Pennellville Kittens Ready for Adoption Near You"):
        assert not kept(t), t


def test_drops_adopted_meaning_passed():
    for t in ("The Senate adopted the bill extending the cap on food markups until 2027",
              "EU Pharmaceutical Package Adopted: What The Final Texts Mean For Companies",
              "The Chamber of Deputies adopted a law allowing citizenship applicants to challenge delays",
              "Confirmation hearing report adopted for culture minister nominee",
              "10 states have adopted plug-in solar \u2013 New York just said no",
              "What changes now that the European parliament has adopted PSD3?"):
        assert not kept(t), t


def test_keeps_adoption_laws_that_passed():
    for t in ("Adoption records bill adopted by the Senate",
              "Parliament adopted a law giving adoptees their birth records",
              "Boy adopted days before Christmas"):
        assert kept(t), t


def test_same_headline_counts_once_and_failures_are_counted():
    calls = []
    def fake(label, query, hl, gl):
        calls.append(1)
        return None if len(calls) == 1 else [item("Same story", f"https://x/{len(calls)}")]
    real, W.fetch_news = W.fetch_news, fake
    try:
        new, failed = W.run_news_scan({"old": {"title": "Another story - Outlet"}})
    finally:
        W.fetch_news = real
    assert len(new) == 1 and failed == 1


def test_digest_layout():
    d = W.build_digest([item("A | B [c] <b>", "https://x/1")], [], failed=2)
    assert "**1 new lead to check. No change to tracked bills.**" in d
    assert "2 of 90 news searches failed" in d
    assert "A \\| B \\[c\\] &lt;b&gt;" in d
    assert "No new leads this run" in W.build_digest([], [])
    d = W.build_digest([], [], unchecked=["SB 381 - CA adult adoptee OBC access"])
    assert "could not be checked" in d and "No change to tracked bills" not in d
    assert "Not checked this run. Last known status" in d



def test_closed_bill_is_not_fetched():
    real, save = W.fetch_ca_bill_status, W.save_json
    def boom(_):
        raise AssertionError("closed bill was fetched")
    W.fetch_ca_bill_status, W.save_json = boom, lambda *a: None
    try:
        assert W.run_bill_checks() == ([], [])
    finally:
        W.fetch_ca_bill_status, W.save_json = real, save
    assert "Died on 30 November 2026" in W.build_digest([], [])


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for t in tests:
        t()
        print("  ok ", t.__name__)
    print(f"{len(tests)}/{len(tests)} passed")
