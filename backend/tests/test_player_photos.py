"""Player photos from Commons (chat 01, image stage 3): name matching, license judgement, the
Wikimedia client and the job. No real Wikimedia, Storage or DB is reached."""

from datetime import UTC, date, datetime
from types import SimpleNamespace

import httpx
import pytest

from app.services import player_photos as pp
from app.services.player_photos import (
    Candidate,
    FileCredit,
    PlayerNames,
    Wikimedia,
    WikimediaError,
    judge_file,
    match_player,
    name_matches,
    name_tokens,
    parse_candidates,
    sparql_for,
)


def test_name_tokens_drop_accents_case_and_punctuation():
    assert name_tokens("Mateo Kovačić") == {"mateo", "kovacic"}
    assert name_tokens("Martin Ødegaard") == {"martin", "odegaard"}
    assert name_tokens("O&apos;Reilly") == {"o", "reilly"}
    assert name_tokens(None) == set()


@pytest.mark.parametrize(
    ("player", "label"),
    [
        (PlayerNames("I. Ndiaye", "Iliman Cheikh", "Baroy Ndiaye"), "Iliman Ndiaye"),
        (PlayerNames("Álvaro Fernández", "Álvaro", "Fernández Carreras"), "Álvaro Carreras"),
        (PlayerNames("Bernardo Silva", "Bernardo", "Mota Veiga de Carvalho e Silva"),
         "Bernardo Silva"),
        (PlayerNames("M. Guéhi", "Addji Keaninkin Marc-Israel", "Guéhi"), "Marc Guéhi"),
        (PlayerNames("Rodrygo", "Rodrygo", "Silva de Goes"), "Rodrygo"),
    ],
)
def test_names_that_match(player, label):
    assert name_matches(player, [label])


def test_names_that_do_not_match():
    nunes = PlayerNames("Matheus Nunes", "Matheus Luiz", "Nunes")
    assert not name_matches(nunes, ["Matheus Pereira", "Diego Rosa"])
    assert not name_matches(PlayerNames("S. Lacey", "Shea", "Lacey"), ["Mikita Ramanaŭ"])


def test_only_a_single_namesake_born_that_day_is_matched():
    player = PlayerNames("Daniel", "Daniel", "Sousa")
    one = Candidate("Q1", {"Daniel Sousa"})
    two = Candidate("Q2", {"Daniel Sousa Brito"})
    other = Candidate("Q3", {"Ana García"})
    assert match_player(player, [one, other]) == ("matched", one)
    assert match_player(player, [one, two]) == ("ambiguous", None)
    assert match_player(player, [other]) == ("no_match", None)


def test_among_namesakes_the_only_one_with_a_photo_and_the_full_name_is_taken():
    mbappe = PlayerNames("Kylian Mbappé", "Kylian", "Mbappé Lottin")
    real = Candidate("Q21621995", {"Kylian Mbappé", "Kylian Mbappé Lottin"}, {"Mbappe.jpg"})
    empty = Candidate("Q123410299", {"Kylian Mbappé"})
    assert match_player(mbappe, [empty, real]) == ("matched", real)
    # Two namesakes with photos: we cannot tell which one is our player.
    other = Candidate("Q9", {"Kylian Mbappé"}, {"Other.jpg"})
    assert match_player(mbappe, [real, other]) == ("ambiguous", None)
    # Twins share a surname and a birthday: Tyler's photo is not Jack's.
    jack = PlayerNames("J. Fletcher", "Jack Andrew", "Davidson Fletcher")
    tyler = Candidate("Q137384640", {"Tyler Fletcher", "Tyler Robert Fletcher"}, {"Tyler.jpg"})
    twin = Candidate("Q2", {"Jack Fletcher"})
    assert match_player(jack, [tyler, twin]) == ("ambiguous", None)
    # Without a first name and surname from the provider there is no tie-break.
    assert match_player(PlayerNames("Kylian Mbappé", None, None), [empty, real])[0] == "ambiguous"


def test_sparql_asks_day_precision_footballers_and_parses_files():
    query = sparql_for([date(2000, 3, 6), date(1994, 5, 6), date(2000, 3, 6)])
    assert query.count("xsd:dateTime") == 2
    assert "wikibase:timePrecision 11" in query and "wd:Q937857" in query
    found = parse_candidates({"results": {"bindings": [
        {"p": {"value": "http://www.wikidata.org/entity/Q105956269"},
         "dob": {"value": "2000-03-06T00:00:00Z"}, "name": {"value": "Iliman Ndiaye"},
         "img": {"value": "http://commons.wikimedia.org/wiki/Special:FilePath/"
                          "Iliman%20Ndiaye%20France.jpg"}},
        {"p": {"value": "http://www.wikidata.org/entity/Q105956269"},
         "dob": {"value": "2000-03-06T00:00:00Z"}, "name": {"value": "Iliman Cheikh Ndiaye"}},
    ]}})
    item = found[date(2000, 3, 6)]["Q105956269"]
    assert item.names == {"Iliman Ndiaye", "Iliman Cheikh Ndiaye"}
    assert item.files == {"Iliman Ndiaye France.jpg"}


def page(license_code="cc-by-sa-4.0", credit="Own work", categories=(), **info):
    meta = {
        "License": {"value": license_code},
        "LicenseShortName": {"value": license_code.upper()},
        "LicenseUrl": {"value": "https://creativecommons.org/licenses/by-sa/4.0"},
        "Artist": {"value": '<a href="//commons.wikimedia.org/wiki/User:B">Bryan Berlin</a>'},
        "Credit": {"value": credit},
    }
    return {
        "title": "File:Player.jpg",
        "categories_all": list(categories),
        "imageinfo": [{
            "mime": "image/jpeg", "user": "Berlination", "extmetadata": meta,
            "descriptionurl": "https://commons.wikimedia.org/wiki/File:Player.jpg",
            "thumburl": "https://upload.wikimedia.org/thumb/120px-Player.jpg"
                        "?utm_source=commons.wikimedia.org",
            **info,
        }],
    }


def test_an_own_work_cc_by_sa_photo_is_used_with_its_full_credit():
    credit = judge_file(page())
    assert isinstance(credit, FileCredit)
    assert (credit.license_name, credit.license_version) == ("CC BY-SA", "4.0")
    assert credit.author == "Bryan Berlin" and credit.uploader == "Berlination"
    assert credit.thumb_url == "https://upload.wikimedia.org/thumb/120px-Player.jpg"
    assert credit.source_page.endswith("File:Player.jpg")
    assert judge_file(page("cc-by-3.0-de")).license_name == "CC BY"  # ported version
    cc0 = page("cc0")
    cc0["imageinfo"][0]["extmetadata"]["LicenseUrl"] = {"value": ""}
    assert judge_file(cc0).license_url == pp.CC0_URL


@pytest.mark.parametrize(
    ("changed", "reason"),
    [
        ({"license_code": "pd"}, "license not allowed"),
        ({"license_code": "cc-by-nc-sa-4.0"}, "license not allowed"),
        ({"license_code": "cc-by-nd-4.0"}, "license not allowed"),
        ({"credit": "https://www.flickr.com/photos/x/1"}, "outside source"),
        ({"credit": "YouTube", "categories": ["Category:Flickr review needed"]}, "pending"),
        ({"categories": ["Category:License review failed"]}, "doubt"),
        ({"categories": ["Category:Deletion requests December 2026"]}, "doubt"),
        ({"mime": "image/svg+xml"}, "not a photo"),
        ({"thumburl": "https://evil.example/x.jpg"}, "no thumbnail"),
    ],
)
def test_files_we_may_not_show(changed, reason):
    assert reason in judge_file(page(**changed))


def test_an_outside_source_needs_a_passed_review_and_an_author():
    reviewed = page(credit="YouTube", categories=[
        "Category:Files from external sources with reviewed licenses"])
    assert isinstance(judge_file(reviewed), FileCredit)
    vrts = page(credit="https://www.soccer.ru/galery/1", categories=[
        "Category:Items with VRTS permission confirmed"],
        thumburl="https://thumb.wikimedia.org/wikipedia/commons/thumb/1/17/K.jpg/120px-K.jpg")
    assert judge_file(vrts).thumb_url.startswith("https://thumb.wikimedia.org/")
    no_author = page()
    no_author["imageinfo"][0]["extmetadata"]["Artist"] = {"value": " "}
    assert judge_file(no_author) == "no author"
    non_free = page()
    non_free["imageinfo"][0]["extmetadata"]["NonFree"] = {"value": "true"}
    assert judge_file(non_free) == "non-free"


def test_commons_client_follows_continuation_and_names_itself(monkeypatch):
    calls: list[httpx.Request] = []
    pauses: list[float] = []
    monkeypatch.setattr(pp.time, "sleep", lambda s: pauses.append(s))

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        assert request.headers["user-agent"] == "KickTab (https://kicktab.app)"
        if "clcontinue" not in request.url.params:
            return httpx.Response(200, json={
                "continue": {"clcontinue": "1|x", "continue": "||"},
                "query": {"normalized": [{"from": "File:A_b.jpg", "to": "File:A b.jpg"}],
                          "pages": [{"title": "File:A b.jpg", "imageinfo": [{"mime": "x"}],
                                     "categories": [{"title": "Category:One"}]}]}})
        # A continued answer may carry an older revision; the first one is kept.
        return httpx.Response(200, json={"query": {"pages": [
            {"title": "File:A b.jpg", "imageinfo": [{"mime": "old"}],
             "categories": [{"title": "Category:Two"}]}]}})

    wiki = Wikimedia(transport=httpx.MockTransport(handler))
    pages = wiki.files(["A_b.jpg"])
    assert pages["A_b.jpg"]["categories_all"] == ["Category:One", "Category:Two"]
    assert pages["A_b.jpg"]["imageinfo"] == [{"mime": "x"}]
    assert calls[0].url.params["iiurlwidth"] == "120" and wiki.requests == 2
    assert pauses == [pp.CONTINUE_PAUSE]  # the continued page waits too (Codex 재검토)


def test_wikimedia_refusals_stop_without_retrying():
    wiki = Wikimedia(transport=httpx.MockTransport(lambda r: httpx.Response(429)))
    with pytest.raises(WikimediaError, match="HTTP 429"):
        wiki.candidates([date(2000, 1, 1)])
    with pytest.raises(WikimediaError):
        wiki.thumbnail("https://evil.example/x.jpg")
    assert wiki.requests == 1


def test_a_body_that_is_not_json_is_asked_once_more_then_stops_the_run(monkeypatch):
    # 2026-12-04 server run: WDQS answered a timed-out query with 200 and a cut-off body.
    from app.services import player_photos as service

    monkeypatch.setattr(service.time, "sleep", lambda s: None)
    bodies = iter([b"<html>timeout</html>", b'{"results": {"bindings": []}}'])
    reply = lambda r: httpx.Response(200, content=next(bodies))  # noqa: E731
    wiki = Wikimedia(transport=httpx.MockTransport(reply))
    assert wiki.candidates([date(2000, 1, 1)]) == {}
    assert wiki.requests == 2

    wiki = Wikimedia(transport=httpx.MockTransport(lambda r: httpx.Response(200, content=b'{"cut')))
    with pytest.raises(WikimediaError, match="not JSON"):
        wiki.candidates([date(2000, 1, 1)])
    assert wiki.requests == 2

    # The second server run: the connection broke mid-answer.
    def broken(request):
        raise httpx.RemoteProtocolError("peer closed connection", request=request)

    wiki = Wikimedia(transport=httpx.MockTransport(broken))
    with pytest.raises(WikimediaError, match="RemoteProtocolError"):
        wiki.candidates([date(2000, 1, 1)])
    assert wiki.requests == 2


def test_job_matches_checks_licenses_and_keeps_one_photo(monkeypatch):
    from app.sync import player_photos as job
    from app.sync.registry import JobContext

    ndiaye = SimpleNamespace(id=18592, name="I. Ndiaye", firstname="Iliman", lastname="Ndiaye",
                             birth_date=date(2000, 3, 6))
    nunes = SimpleNamespace(id=41621, name="Matheus Nunes", firstname="Matheus",
                            lastname="Nunes", birth_date=date(1998, 8, 27))
    lacey = SimpleNamespace(id=557462, name="S. Lacey", firstname="Shea", lastname="Lacey",
                            birth_date=date(2007, 4, 14))
    unknown = SimpleNamespace(id=1, name="X. Nobody", firstname="X", lastname="Nobody",
                              birth_date=date(2000, 3, 6))
    monkeypatch.setattr(job, "_targets", lambda *a: [ndiaye, nunes, lacey, unknown])
    monkeypatch.setattr(job.time, "sleep", lambda _: None)
    records: list[tuple] = []
    monkeypatch.setattr(job, "_record", lambda s, pid, status, now, **kw: records.append(
        (pid, status, kw.get("qid"), kw["credit"].file if kw.get("credit") else None)))
    saved: list[tuple] = []
    monkeypatch.setattr(job, "save_asset", lambda session, storage, **kw: saved.append(
        (kw["kind"], kw["subject"], kw["content_type"])) or SimpleNamespace(stored=True))
    monkeypatch.setattr(job, "ImageStorage", lambda: SimpleNamespace(
        ensure_bucket=lambda: False, close=lambda: None))

    class FakeWiki:
        requests = 3

        def candidates(self, dates):
            return {
                date(2000, 3, 6): {"Q1": Candidate("Q1", {"Iliman Ndiaye"}, {"Ndiaye.jpg"})},
                date(1998, 8, 27): {"Q2": Candidate("Q2", {"Matheus Nunes"}, {"Nunes.jpg"})},
                date(2007, 4, 14): {"Q3": Candidate("Q3", {"Shea Lacey"})},
            }

        def files(self, names):
            good, bad = page(), page("cc-by-nc-4.0")
            good["title"], bad["title"] = "File:Ndiaye.jpg", "File:Nunes.jpg"
            return {"Ndiaye.jpg": good, "Nunes.jpg": bad}

        def thumbnail(self, url):
            return b"jpeg", "image/jpeg"

        def depictions(self, names):
            return {}

        def originals(self, names):
            return {}

        def close(self):
            pass

    monkeypatch.setattr(job, "Wikimedia", FakeWiki)
    monkeypatch.setattr(job, "_collect_names", lambda *a: 0)  # tested on its own below
    session = SimpleNamespace(commit=lambda: None)
    ctx = JobContext(session=session, params={})
    job.sync_player_photos(ctx)

    assert sorted(records) == [
        (1, "no_match", None, None),
        (18592, "matched", "Q1", "Ndiaye.jpg"),
        (41621, "no_photo", "Q2", None),  # non-commercial license refused
        (557462, "no_photo", "Q3", None),  # no image on Wikidata
    ]
    assert saved == [("player_photo", "18592", "image/jpeg")]
    assert ctx.other_api_requests == 3


def test_a_refusal_midway_keeps_the_photos_of_the_dates_already_asked(monkeypatch):
    # 2026-12-04: WDQS 429 on the 23rd query used to lose every photo found before it.
    from app.sync import player_photos as job
    from app.sync.registry import JobContext, JobPartialFailure

    first = SimpleNamespace(id=7, name="A. First", firstname="Ann", lastname="First",
                            birth_date=date(1998, 1, 1))
    second = SimpleNamespace(id=8, name="B. Second", firstname="Ben", lastname="Second",
                             birth_date=date(1999, 1, 1))
    monkeypatch.setattr(job, "_targets", lambda *a: [first, second])
    monkeypatch.setattr(job, "DATES_PER_QUERY", 1)
    monkeypatch.setattr(job.time, "sleep", lambda _: None)
    records: list[tuple] = []
    monkeypatch.setattr(job, "_record", lambda s, pid, status, now, **kw: records.append(
        (pid, status)))
    monkeypatch.setattr(job, "save_asset", lambda session, storage, **kw: SimpleNamespace(
        stored=True))
    monkeypatch.setattr(job, "ImageStorage", lambda: SimpleNamespace(
        ensure_bucket=lambda: False, close=lambda: None))

    class FakeWiki:
        requests = 0

        def candidates(self, dates):
            if dates != [date(1998, 1, 1)]:
                raise WikimediaError("query.wikidata.org: HTTP 429")
            return {date(1998, 1, 1): {"Q7": Candidate("Q7", {"Ann First"}, {"First.jpg"})}}

        def files(self, names):
            good = page()
            good["title"] = "File:First.jpg"
            return {"First.jpg": good}

        def thumbnail(self, url):
            return b"jpeg", "image/jpeg"

        def depictions(self, names):
            return {}

        def close(self):
            pass

    monkeypatch.setattr(job, "Wikimedia", FakeWiki)
    with pytest.raises(JobPartialFailure, match="HTTP 429"):
        job.sync_player_photos(JobContext(session=SimpleNamespace(commit=lambda: None),
                                          params={}))
    assert records == [(7, "matched")]


def test_author_signatures_are_trimmed():
    assert pp.author_text('<a href="x">Steindy</a> (<a href="y">talk</a>) 19:34, 2 June 2013 '
                          "(UTC)") == "Steindy"
    assert pp.author_text("Jeollo von VfB-exklusiv.de") == "Jeollo von VfB-exklusiv.de"
    assert pp.author_text("User:Zafer") == "Zafer"


def test_commons_batches_never_name_more_than_fifty_files():
    from app.sync.player_photos import _file_batches

    matched = [(i, Candidate(f"Q{i}", files={f"{i}-{n}.jpg" for n in range(i % 15)}))
               for i in range(200)]
    batches = _file_batches(matched)
    assert [p for batch in batches for p in batch] == matched
    assert all(sum(min(len(c.files), 10) for _, c in batch) <= 50 for batch in batches)


def test_korean_names_come_from_label_aliases_and_redirects():
    found = pp.parse_names({"results": {"bindings": [
        {"p": {"value": "http://www.wikidata.org/entity/Q28967995"},
         "label": {"value": "엘링 홀란"}, "alias": {"value": "엘링 홀란드"},
         "en": {"value": "Erling Haaland"}, "enAlias": {"value": "Erling Braut Haaland"},
         "article": {"value": "https://ko.wikipedia.org/wiki/%EC%97%98%EB%A7%81_%ED%99%80%EB%9E%80"}},
        {"p": {"value": "http://www.wikidata.org/entity/Q1"}},
    ]}})
    item = found["Q28967995"]
    assert item.label == "엘링 홀란" and item.article == "엘링 홀란"
    # English full names too: API-Football gives "E. Haaland".
    assert item.names == {"엘링 홀란", "엘링 홀란드", "Erling Haaland", "Erling Braut Haaland"}
    assert found["Q1"].names == set() and found["Q1"].label is None
    assert pp.clean_alias("김민재 (1996년생 축구 선수)") == "김민재"
    assert "wikibase" not in pp.names_sparql(["Q2", "Q1"]) and "wd:Q1 wd:Q2" in pp.names_sparql(
        ["Q2", "Q1"])


def test_redirects_follow_continuation(monkeypatch):
    pauses: list[float] = []
    monkeypatch.setattr(pp.time, "sleep", lambda s: pauses.append(s))

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "ko.wikipedia.org"
        if "rdcontinue" not in request.url.params:
            first = {"title": "엘링 홀란", "redirects": [{"title": "엘링 할란드"}]}
            return httpx.Response(200, json={"continue": {"rdcontinue": "1", "continue": "||"},
                                             "query": {"pages": [first]}})
        return httpx.Response(200, json={"query": {"pages": [
            {"title": "엘링 홀란", "redirects": [{"title": "엘링 홀란드"}]}]}})

    wiki = Wikimedia(transport=httpx.MockTransport(handler))
    assert wiki.redirects(["엘링 홀란"]) == {"엘링 홀란": ["엘링 할란드", "엘링 홀란드"]}
    assert wiki.requests == 2 and pauses == [pp.CONTINUE_PAUSE]


def test_names_step_stores_one_row_per_spelling_and_marks_the_label(monkeypatch):
    from app.sync import player_photos as job

    executed: list = []

    class Session:
        def execute(self, statement):
            executed.append(statement)
            if "FROM player_photos" in str(statement) and "SELECT" in str(statement):
                return [(1100, "Q28967995"), (1101, "Q28967995"), (7, "Q7")]
            return None

        def commit(self):
            pass

    class FakeWiki:
        def item_names(self, qids):
            names = {"엘링 홀란", "엘링 홀란드"}
            return {"Q28967995": pp.ItemNames("엘링 홀란", names, "엘링 홀란")}

        def redirects(self, titles):
            assert titles == ["엘링 홀란"]
            return {"엘링 홀란": ["엘링 할란드", "엘링홀란 (축구)"]}

    monkeypatch.setattr(job.time, "sleep", lambda _: None)
    stored: list[tuple] = []
    monkeypatch.setattr(job, "_store_names", lambda s, pid, names: stored.append(
        (pid, names.label, sorted(names.names))))
    assert job._collect_names(Session(), FakeWiki(), datetime(2026, 12, 1, tzinfo=UTC), {}) == 3
    spellings = ["엘링 할란드", "엘링 홀란", "엘링 홀란드", "엘링홀란 (축구)"]
    assert stored[0] == (1100, "엘링 홀란", spellings)
    assert stored[1][0] == 1101 and stored[2] == (7, None, [])
    assert any(str(s).startswith("UPDATE player_photos") for s in executed)


def test_store_names_dedupes_spellings_and_keeps_the_label():
    from app.sync import player_photos as job

    executed: list = []
    session = SimpleNamespace(execute=lambda st: executed.append(st))
    job._store_names(session, 1100, pp.ItemNames(
        "엘링 홀란", {"엘링 홀란", "엘링홀란", "엘링 할란드", "엘링 홀란 (축구)"}))
    rows = executed[1].compile().params
    values = sorted((v for k, v in rows.items() if k.startswith("alias")), key=str)
    labels = [v for k, v in rows.items() if k.startswith("is_label")]
    assert values == ["엘링 할란드", "엘링 홀란"] and sorted(labels) == [False, True]


@pytest.mark.parametrize("artist", ["Unknown author", "unknown", "Anonymous", "N/A", "작자 미상"])
def test_an_unknown_author_cannot_be_credited(artist):
    file = page()
    file["imageinfo"][0]["extmetadata"]["Artist"] = {"value": artist}
    assert judge_file(file) == "no author"
    file["imageinfo"][0]["extmetadata"]["Artist"] = {"value": "Nathan Smith"}
    assert isinstance(judge_file(file), FileCredit)


def test_unreviewed_is_not_a_review_and_the_source_page_is_required():
    unreviewed = page(credit="https://www.flickr.com/photos/x/1",
                      categories=["Category:Unreviewed files from Flickr"])
    assert judge_file(unreviewed) == pp.REVIEW_PENDING  # still refused, a review is pending
    vague = page(credit="https://www.flickr.com/photos/x/1",
                 categories=["Category:Files reviewed elsewhere"])
    assert "outside source" in judge_file(vague)
    passed = page(credit="https://www.flickr.com/photos/x/1",
                  categories=["Category:Flickr images reviewed by FlickreviewR 2"])
    assert isinstance(judge_file(passed), FileCredit)
    no_page = page()
    no_page["imageinfo"][0]["descriptionurl"] = ""
    assert judge_file(no_page) == "no source page"
    elsewhere = page()
    elsewhere["imageinfo"][0]["descriptionurl"] = "https://evil.example/File:Player.jpg"
    assert judge_file(elsewhere) == "no source page"


def test_a_lone_namesake_must_carry_the_players_own_name():
    jack = PlayerNames("J. Fletcher", "Jack Andrew", "Davidson Fletcher")
    tyler = Candidate("Q137384640", {"Tyler Fletcher", "Tyler Robert Fletcher"}, {"T.jpg"})
    assert match_player(jack, [tyler]) == ("no_match", None)  # only Tyler was found
    jack_item = Candidate("Q1", {"Jack Fletcher"}, {"J.jpg"})
    assert match_player(jack, [jack_item]) == ("matched", jack_item)
    # A shown name with no initial, a mononym and a surname-only provider name still match.
    koke = PlayerNames("Koke", "Jorge", "Resurrección Merodio")
    assert match_player(koke, [Candidate("Q2", {"Koke"})])[0] == "matched"
    no_first = PlayerNames("E. Haaland", None, None)
    assert match_player(no_first, [Candidate("Q3", {"Erling Haaland"})])[0] == "matched"
    assert match_player(no_first, [Candidate("Q4", {"Astrid Haaland"})])[0] == "no_match"


def test_negative_wording_is_never_taken_as_own_work_or_a_review():
    # Codex 지적 N1 (2차): words inside a negative phrase are not a pass.
    not_own = page(credit="Not own work. Source: https://www.flickr.com/photos/x/1")
    assert "outside source" in judge_file(not_own)
    not_reviewed = page(credit="https://www.flickr.com/photos/x/1",
                        categories=["Category:Files not reviewed by a license reviewer"])
    assert judge_file(not_reviewed) == pp.REVIEW_PENDING
    own = page(credit="Own work, cropped by the uploader")
    assert isinstance(judge_file(own), FileCredit)


def test_commons_own_work_templates_count_as_own_work():
    # {{Self-photographed}} / {{Own}} in any language open the credit with `int-own-work`.
    for credit in ('<span class="int-own-work">Self-photographed</span>',
                   '<span class="int-own-work" lang="de">Eigenes Werk</span>'):
        assert isinstance(judge_file(page(credit=credit)), FileCredit)
    # The span elsewhere in the credit is not enough.
    later = page(credit='Cropped from <span class="int-own-work">Own work</span> by someone else')
    assert "outside source" in judge_file(later)


# --- 2026-12-04: more players, same accuracy (crops of reviewed originals, Codex 검토 반영) ----

def test_the_one_original_of_a_crop_is_read_from_its_page():
    full = "Ben White 2018 full.jpg"
    assert pp.extracted_from("{{Extracted from|1=Ben White 2018 full.jpg}}") == full
    assert pp.extracted_from("{{extracted from|File:kerkez_2023.png|x}}") == "Kerkez 2023.png"
    assert pp.extracted_from("{{Cropped|1=A.jpg}} {{ExtractedFrom|a.jpg}}") == "A.jpg"  # aliases
    assert pp.extracted_from("|source={{own}}") is None
    # A comment never names the original, and two different originals name none.
    hidden = "<!-- {{Extracted from|Old.jpg}} -->"
    assert pp.extracted_from(hidden + "{{Extracted from|New.jpg}}") == "New.jpg"
    assert pp.extracted_from(hidden) is None
    assert pp.extracted_from("{{Extracted from|A.jpg}}{{Extracted from|B.jpg}}") is None


REVIEWED = ["Category:Flickr images reviewed by FlickreviewR 2"]


def credited(author="Bryan Berlin", **kw):
    result = page(**kw)
    result["imageinfo"][0]["extmetadata"]["Artist"] = {"value": author}
    return result


def test_a_crop_is_covered_by_its_reviewed_original_only():
    reviewed = page(credit="Flickr", categories=REVIEWED)
    crop = page(credit="https://www.flickr.com/photos/x/1")
    assert judge_file(crop) == pp.OUTSIDE_UNREVIEWED
    taken = pp.judge_crop(crop, reviewed)
    assert isinstance(taken, FileCredit)
    assert taken.original_page.endswith("File:Player.jpg")  # the evidence is kept
    # The crop's own pending review is covered too; a failed one never is.
    pending = page(credit="Flickr", categories=["Category:License review needed"])
    assert judge_file(pending) == pp.REVIEW_PENDING
    assert isinstance(pp.judge_crop(pending, reviewed), FileCredit)
    assert "doubt" in pp.judge_crop(page(categories=["Category:License review failed"]), reviewed)
    assert "original refused" in pp.judge_crop(crop, page(credit="https://www.flickr.com/x"))


def test_a_crop_keeps_the_full_license_and_the_photographers_credit():
    reviewed = page(credit="Flickr", categories=REVIEWED)
    differs = "license differs from original"
    assert pp.judge_crop(page("cc-by-2.0", credit="Flickr"), reviewed) == differs
    # The same version ported to another country is another license.
    ported = page("cc-by-sa-3.0-de", categories=REVIEWED)
    assert pp.judge_crop(page("cc-by-sa-3.0", credit="Flickr"), ported) == differs
    # Only the person who cropped it is credited: the photographer is missing.
    cropper_only = credited("Cropper", credit="Flickr")
    assert pp.judge_crop(cropper_only, reviewed) == "original author not credited"
    both = credited("Bryan Berlin, cropped by Cropper", credit="Flickr")
    assert isinstance(pp.judge_crop(both, reviewed), FileCredit)


def depicting(title, *qids):
    return {"title": f"File:{title}", "statements": {"P180": [
        {"mainsnak": {"datavalue": {"value": {"id": q}}}} for q in qids]}}


def test_another_persons_photo_on_the_players_item_is_refused():
    saliakas = PlayerNames("M. Saliakas", "Manolis", "Saliakas")
    people = {"Q26953132": {"Chris Willock"}, "Q2": {"Background Player"}}
    # Wikidata gave Saliakas 'Chris Willock.jpg', which depicts Chris Willock.
    assert pp.depicts_someone_else({"Q26953132"}, people, "Q1", "Chris Willock.jpg", saliakas)
    assert pp.depicts_someone_else({"Q26953132"}, people, "Q1", "ChrisWillock2015.jpg", saliakas)
    # People in the background of a photo named after nobody, a file naming our player in
    # full, a file that also depicts him and generic values are all kept.
    assert not pp.depicts_someone_else({"Q2"}, people, "Q1", "Salzburg v Sturm 56.jpg", saliakas)
    assert not pp.depicts_someone_else({"Q26953132"}, people, "Q1",
                                       "Chris Willock and Manolis Saliakas.jpg", saliakas)
    assert not pp.depicts_someone_else({"Q1", "Q26953132"}, people, "Q1", "Chris Willock.jpg",
                                       saliakas)
    assert not pp.depicts_someone_else({"Q937857"}, people, "Q1", "Chris Willock.jpg", saliakas)


def test_a_shared_surname_does_not_hide_another_persons_photo():
    # Codex 검토: 'Tyler Fletcher.jpg' must not pass as Jack Fletcher's photo.
    jack = PlayerNames("J. Fletcher", "Jack", "Fletcher")
    people = {"Q137384640": {"Tyler Fletcher"}}
    assert pp.depicts_someone_else({"Q137384640"}, people, "Q1", "Tyler Fletcher.jpg", jack)
    assert not pp.depicts_someone_else({"Q137384640"}, people, "Q1",
                                       "Jack and Tyler Fletcher.jpg", jack)


def test_commons_answers_are_parsed_for_crops_redirects_depicts_and_people():
    def handler(request: httpx.Request) -> httpx.Response:
        params = request.url.params
        if params.get("prop") == "revisions":
            return httpx.Response(200, json={"query": {
                "normalized": [{"from": "File:A_b.jpg", "to": "File:A b.jpg"}],
                "pages": [{"title": "File:A b.jpg", "revisions": [{"slots": {"main": {
                    "content": "{{Extracted from|1=A full.jpg}}"}}}]}]}})
        if params.get("prop") == "imageinfo|categories":
            assert params["redirects"] == "1"
            return httpx.Response(200, json={"query": {
                "redirects": [{"from": "File:Old.jpg", "to": "File:New.jpg"}],
                "pages": [{"title": "File:New.jpg", "imageinfo": [{"mime": "image/jpeg"}]}]}})
        if params.get("sites") == "commonswiki":
            return httpx.Response(200, json={"entities": {
                "M5": depicting("A b.jpg", "Q7"), "-1": {"title": "File:Gone.jpg", "missing": ""}}})
        return httpx.Response(200, json={"entities": {
            "Q7": {"labels": {"en": {"value": "Chris Willock"}},
                   "claims": {"P31": [{"mainsnak": {"datavalue": {"value": {"id": "Q5"}}}}]}},
            "Q8": {"labels": {}, "claims": {"P31": [
                {"mainsnak": {"datavalue": {"value": {"id": "Q476028"}}}}]}}}})

    wiki = Wikimedia(transport=httpx.MockTransport(handler))
    assert wiki.originals(["A_b.jpg"]) == {"A_b.jpg": "A full.jpg"}
    assert wiki.files(["Old.jpg"])["Old.jpg"]["title"] == "File:New.jpg"  # a renamed file
    assert wiki.depictions(["A b.jpg", "Gone.jpg"]) == {"A b.jpg": {"Q7"}}
    assert wiki.people(["Q7", "Q8"]) == {"Q7": {"Chris Willock"}}


def _job_env(monkeypatch, players, stored=True):
    from app.sync import player_photos as job

    monkeypatch.setattr(job, "_targets", lambda *a, **kw: players)
    monkeypatch.setattr(job.time, "sleep", lambda _: None)
    records: list[tuple] = []
    monkeypatch.setattr(job, "_record", lambda s, pid, status, now, **kw: records.append(
        (pid, status, kw["credit"].file if kw.get("credit") else None, kw.get("note"))))
    saved: list[dict] = []
    monkeypatch.setattr(job, "save_asset", lambda session, storage, **kw: saved.append(kw)
                        or SimpleNamespace(stored=stored))
    monkeypatch.setattr(job, "ImageStorage", lambda: SimpleNamespace(
        ensure_bucket=lambda: False, close=lambda: None))
    monkeypatch.setattr(job, "_collect_names", lambda *a: 0)
    return job, records, saved


def named(title, **kw):
    result = page(**kw)
    result["title"] = f"File:{title}"
    result["imageinfo"][0]["descriptionurl"] = f"https://commons.wikimedia.org/wiki/File:{title}"
    return result


FLICKR = "https://www.flickr.com/photos/x/1"


class BatchWiki:
    """White's crop of a reviewed original; Saliakas's item also carries Willock's photo; in
    the same batch Willock is our own player (Codex 검토: the batch's players are people too)."""

    requests = 0
    known = {"Ben White 2018.jpg": named("Ben White 2018.jpg", credit=FLICKR),
             "BHA v Nantes 34.jpg": named("BHA v Nantes 34.jpg", credit="Flickr",
                                          categories=REVIEWED),
             "Chris Willock.jpg": named("Chris Willock.jpg"),
             "Saliakas.jpg": named("Saliakas.jpg")}

    def candidates(self, dates):
        return {date(1997, 10, 8): {"Q1": Candidate("Q1", {"Ben White"}, {"Ben White 2018.jpg"})},
                date(1996, 9, 12): {"Q2": Candidate("Q2", {"Manolis Saliakas"},
                                                    {"Chris Willock.jpg", "Saliakas.jpg"})},
                date(1998, 2, 20): {"Q3": Candidate("Q3", {"Chris Willock"}, {"Willock 2.jpg"})}}

    def files(self, names):
        return {n: self.known[n] for n in names if n in self.known}

    def depictions(self, names):
        return {"Chris Willock.jpg": {"Q3"}}

    def people(self, qids):
        assert "Q3" in qids  # asked although Q3 is a player of this batch
        return {"Q3": {"Chris Willock"}}

    def originals(self, names):
        return {n: "BHA v Nantes 34.jpg" for n in names if n == "Ben White 2018.jpg"}

    def thumbnail(self, url):
        return b"jpeg", "image/jpeg"

    def close(self):
        pass


def _batch_players():
    return [SimpleNamespace(id=1, name="B. White", firstname="Benjamin", lastname="White",
                            birth_date=date(1997, 10, 8)),
            SimpleNamespace(id=2, name="M. Saliakas", firstname="Manolis", lastname="Saliakas",
                            birth_date=date(1996, 9, 12)),
            SimpleNamespace(id=3, name="C. Willock", firstname="Chris", lastname="Willock",
                            birth_date=date(1998, 2, 20))]


def test_job_takes_a_crops_reviewed_original_and_refuses_another_persons_photo(monkeypatch):
    from app.sync.registry import JobContext

    job, records, saved = _job_env(monkeypatch, _batch_players())
    monkeypatch.setattr(job, "Wikimedia", BatchWiki)
    job.sync_player_photos(JobContext(session=SimpleNamespace(commit=lambda: None), params={}))

    assert sorted(records)[:2] == [
        (1, "matched", "Ben White 2018.jpg",  # the crop with its own credit, original kept
         "원본 검수: https://commons.wikimedia.org/wiki/File:BHA v Nantes 34.jpg"),
        (2, "matched", "Saliakas.jpg", None),  # not Willock's photo, though it sorts first
    ]
    assert all(kw["replace"] and kw["replace_blocked"] == job.AUDIT_REASON for kw in saved)


def test_a_credit_is_recorded_only_with_its_stored_file(monkeypatch):
    from app.sync.registry import JobContext

    job, records, _ = _job_env(monkeypatch, _batch_players()[:1], stored=False)
    monkeypatch.setattr(job, "Wikimedia", BatchWiki)
    job.sync_player_photos(JobContext(session=SimpleNamespace(commit=lambda: None), params={}))
    assert records == [(1, "no_photo", None, "image asset not replaced (taken down or kept)")]


def test_audit_withdraws_only_the_active_file_it_checked_and_asks_again(monkeypatch):
    from app.sync import player_photos as job
    from app.sync.registry import JobContext

    monkeypatch.setattr(job.time, "sleep", lambda _: None)
    row = lambda pid, qid, file, name, first, last: SimpleNamespace(  # noqa: E731
        player_id=pid, wikidata_qid=qid, commons_file=file, name=name, firstname=first,
        lastname=last, sha256=f"sha{pid}")
    rows = [row(2, "Q2", "Chris Willock.jpg", "M. Saliakas", "Manolis", "Saliakas"),
            row(3, "Q3", "Salzburg v Sturm 56.jpg", "K. Adeyemi", "Karim", "Adeyemi"),
            row(4, "Q4", "Chris Willock.jpg", "X. Other", "Xavi", "Other")]
    withdrawn, records, asked = [], [], []
    # Player 4's file was taken down by a person meanwhile: the conditional take-down fails.
    monkeypatch.setattr(job, "withdraw_asset", lambda s, kind, subject, sha, reason, now:
                        withdrawn.append((subject, sha, reason)) or subject != "4")
    monkeypatch.setattr(job, "_record",
                        lambda s, pid, status, now, **kw: records.append((pid, status)))
    monkeypatch.setattr(job, "_targets",
                        lambda s, params, now, also=(): asked.append(list(also)) or [])
    monkeypatch.setattr(job, "_collect_names", lambda *a: 0)
    wiki = SimpleNamespace(
        requests=0, close=lambda: None,
        files=lambda names: {n: {"title": f"File:{n}"} for n in names},
        depictions=lambda names: {"Chris Willock.jpg": {"Q26953132"},
                                  "Salzburg v Sturm 56.jpg": {"Q33129609"}},
        people=lambda qids: {"Q26953132": {"Chris Willock"}, "Q33129609": {"Brenden Aaronson"}})
    monkeypatch.setattr(job, "Wikimedia", lambda: wiki)
    session = SimpleNamespace(commit=lambda: None,
                              execute=lambda q: SimpleNamespace(all=lambda: rows))
    job.sync_player_photos(JobContext(session=session, params={"audit": "1"}))

    assert withdrawn == [("2", "sha2", job.AUDIT_REASON), ("4", "sha4", job.AUDIT_REASON)]
    assert records == [(2, "no_photo")]  # player 4 left as the person left it
    assert asked == [[], [2]]  # the withdrawn player is asked again in the same run


# --- 2026-12-04: Codex 교차 검토 반영 --------------------------------------------------------

def test_a_label_without_latin_letters_is_no_match_and_no_error():
    player = PlayerNames("T. Yamada", "Taro", "Yamada")
    assert not pp.depicts_someone_else({"Q9"}, {"Q9": {"山田太郎"}}, "Q1", "Yamada.jpg", player)
    assert not pp.depicts_someone_else({"Q9"}, {"Q9": {"--"}}, "Q1", "Yamada.jpg", player)


def test_wikitext_that_is_never_run_names_no_original():
    tpl = "{{Extracted from|Old.jpg}}"
    for hidden in (f"<nowiki >{tpl}</nowiki>", f"<NOWIKI class='x'>{tpl}</nowiki >",
                   f"<pre>{tpl}</pre>", f"<!-- {tpl}", f"<nowiki>{tpl}"):
        assert pp.extracted_from(hidden) is None, hidden
    # A self-closing nowiki hides nothing after it.
    assert pp.extracted_from(f"<nowiki/>{tpl}") == "Old.jpg"
    assert pp.extracted_from(f"<pre>{tpl}</pre>{{{{Extracted from|New.jpg}}}}") == "New.jpg"


def test_a_photographer_in_another_script_is_credited_when_kept():
    reviewed = credited("山田太郎", credit="Flickr", categories=REVIEWED)
    kept = credited("山田太郎, cropped by Cropper", credit="Flickr")
    assert isinstance(pp.judge_crop(kept, reviewed), FileCredit)
    dropped = credited("Cropper", credit="Flickr")
    assert pp.judge_crop(dropped, reviewed) == "original author not credited"


class RedirectWiki(BatchWiki):
    """Saliakas's item names 'Old.jpg', moved to 'Chris Willock.jpg': its depicts live under
    the new name only."""

    known = {"Old.jpg": named("Chris Willock.jpg")}

    def candidates(self, dates):
        return {date(1996, 9, 12): {"Q2": Candidate("Q2", {"Manolis Saliakas"}, {"Old.jpg"})}}

    def depictions(self, names):
        return {"Chris Willock.jpg": {"Q3"}} if "Chris Willock.jpg" in set(names) else {}

    def people(self, qids):
        return {"Q3": {"Chris Willock"}}

    def originals(self, names):
        return {}


def test_a_moved_file_is_checked_under_its_current_name(monkeypatch):
    from app.sync.registry import JobContext

    job, records, saved = _job_env(monkeypatch, _batch_players()[1:2])
    monkeypatch.setattr(job, "Wikimedia", RedirectWiki)
    job.sync_player_photos(JobContext(session=SimpleNamespace(commit=lambda: None), params={}))
    assert [r[:3] for r in records] == [(2, "no_photo", None)]
    assert saved == []


def test_recheck_ambiguous_still_asks_the_players_the_audit_withdrew():
    from app.sync import player_photos as job

    asked = []
    session = SimpleNamespace(execute=lambda q: [(7,), (8,)],
                              scalars=lambda q: asked.append(q) or [])
    job._targets(session, {"recheck": "ambiguous"}, datetime(2026, 12, 4, tzinfo=UTC), also=[8])
    sql = str(asked[0].compile(compile_kwargs={"literal_binds": True}))
    assert "status = 'ambiguous' OR players.id IN (8)" in sql


# --- 2026-12-04: Codex 재검토 반영 ------------------------------------------------------------

def test_a_file_named_after_another_person_in_their_own_script_is_refused():
    john = PlayerNames("J. Smith", "John", "Smith")
    people = {"Q9": {"山田太郎"}}
    assert pp.depicts_someone_else({"Q9"}, people, "Q1", "山田太郎.jpg", john)
    assert pp.depicts_someone_else({"Q9"}, people, "Q1", "山田 太郎 2020.jpg", john)
    # Not named in the file, or our player named in full: kept.
    assert not pp.depicts_someone_else({"Q9"}, people, "Q1", "Match 2020.jpg", john)
    assert not pp.depicts_someone_else({"Q9"}, people, "Q1", "山田太郎 and John Smith.jpg", john)


def test_every_part_of_the_original_author_must_stay_credited():
    def crop_of(original, crop):
        reviewed = credited(original, credit="Flickr", categories=REVIEWED)
        return pp.judge_crop(credited(crop, credit="Flickr"), reviewed)

    refused = "original author not credited"
    assert crop_of("山田太郎 / John Smith", "John Smith") == refused
    assert crop_of("山田太郎 / Agency", "Agency") == refused
    assert crop_of("A. Smith", "B. Smith") == refused
    both = crop_of("山田太郎 / John Smith", "John Smith, 山田太郎 (cropped)")
    assert isinstance(both, FileCredit)
    assert isinstance(crop_of("José Pérez", "Jose Perez, cropped by X"), FileCredit)
    assert isinstance(crop_of("A. Smith", "A. Smith / Cropper"), FileCredit)


def test_a_self_closing_nowiki_with_spaces_hides_nothing():
    assert pp.extracted_from("<nowiki / >{{Extracted from|Visible.jpg}}") == "Visible.jpg"
    assert pp.extracted_from("<nowiki class='a/b'>{{Extracted from|Hidden.jpg}}</nowiki>") is None


def test_audit_checks_a_moved_file_under_its_new_name_and_counts_a_gone_one(monkeypatch):
    from app.sync import player_photos as job

    monkeypatch.setattr(job.time, "sleep", lambda _: None)
    rows = [SimpleNamespace(player_id=2, wikidata_qid="Q2", commons_file="Old.jpg",
                            name="M. Saliakas", firstname="Manolis", lastname="Saliakas",
                            sha256="sha2"),
            SimpleNamespace(player_id=5, wikidata_qid="Q5", commons_file="Gone.jpg",
                            name="X. Gone", firstname="Xavi", lastname="Gone", sha256="sha5")]
    withdrawn = []
    monkeypatch.setattr(job, "withdraw_asset", lambda s, kind, subject, sha, reason, now:
                        withdrawn.append(subject) or True)
    monkeypatch.setattr(job, "_record", lambda *a, **kw: None)
    wiki = SimpleNamespace(
        files=lambda names: {"Old.jpg": {"title": "File:Chris Willock.jpg"},
                             "Gone.jpg": {"title": "File:Gone.jpg", "missing": True}},
        depictions=lambda names: ({"Chris Willock.jpg": {"Q7"}}
                                  if "Chris Willock.jpg" in set(names) else {}),
        people=lambda qids: {"Q7": {"Chris Willock"}})
    session = SimpleNamespace(commit=lambda: None,
                              execute=lambda q: SimpleNamespace(all=lambda: rows))
    counts = __import__("collections").defaultdict(int)
    assert job._audit_kept(session, wiki, datetime(2026, 12, 4, tzinfo=UTC), {}, counts) == [2]
    assert withdrawn == ["2"] and counts["audit_unchecked"] == 1
